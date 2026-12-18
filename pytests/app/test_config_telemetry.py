"""Acceptance tests for U12: two environments, single-port static/REST/SSE, JSON logs, and OTel (U-P3-T01, T02)."""

from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path

import httpx
import pytest
import uvicorn
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import SecretStr
from sqlalchemy import text

from stackhand.app.api import create_app
from stackhand.app.config import (
    DEFAULT_GPU_HOURLY_RATE_USD,
    DEFAULT_PHOENIX_OTLP_ENDPOINT,
    AppRuntimeConfig,
    build_client_config,
    build_stand_config,
    close_logger_handlers,
    configure_json_file_logger,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import (
    LangGraphSessionRunner,
    WorkScriptStep,
    build_scripted_work_graph,
)
from stackhand.app.journal import INTERNAL_ERROR_USER_MESSAGE, JournalStore
from stackhand.app.replay import BuildIdentity, ManifestIdentity, export_observations_bundle
from stackhand.app.servers import TransportCredentials
from stackhand.app.telemetry import TelemetryRecorder, sanitize_span_attributes


def _build_test_static_dir(root: Path) -> Path:
    static_dir = root / "static-dist"
    assets_dir = static_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    (static_dir / "index.html").write_text(
        "<!doctype html><html><head><title>Stackhand UI</title></head>"
        "<body><div id='app'>Stackhand Client</div><script src='/assets/app.js'></script></body></html>\n",
        encoding="utf-8",
    )
    (assets_dir / "app.js").write_text(
        "console.log('stackhand-static-asset-ready');\n",
        encoding="utf-8",
    )
    return static_dir


async def test_u_p3_t01_client_single_port_static_rest_sse_and_zero_telemetry(
    tmp_path: Path,
) -> None:
    """U-P3-T01: Single 127.0.0.1 uvicorn process serves static + REST + SSE in client mode with zero telemetry."""
    # Client config strictly forbids tracing, Phoenix endpoint, Phoenix API key, and external judge.
    with pytest.raises(ValueError):
        AppRuntimeConfig(env="client", tracing_enabled=True)
    with pytest.raises(ValueError):
        AppRuntimeConfig(env="client", phoenix_otlp_endpoint=DEFAULT_PHOENIX_OTLP_ENDPOINT)
    with pytest.raises(ValueError):
        AppRuntimeConfig(env="client", phoenix_api_key=SecretStr("phx-secret"))
    with pytest.raises(ValueError):
        AppRuntimeConfig(env="client", external_judge_allowed=True)
    with pytest.raises(ValueError):
        TelemetryRecorder(env="client", enabled=True)
    with pytest.raises(ValueError):
        TelemetryRecorder(env="client", enabled=False, span_exporter=InMemorySpanExporter())

    static_dir = _build_test_static_dir(tmp_path)
    db_path = tmp_path / "client.sqlite"
    log_path = tmp_path / "logs" / "client-app.jsonl"
    cfg = build_client_config(
        host="127.0.0.1",
        port=0,
        db_url=f"sqlite:///{db_path}",
        static_dir=static_dir,
        log_file=log_path,
    )
    assert cfg.env == "client"
    assert cfg.host == "127.0.0.1"
    assert cfg.tracing_enabled is False
    assert cfg.phoenix_otlp_endpoint is None
    assert cfg.phoenix_api_key is None
    assert cfg.external_judge_allowed is False
    assert cfg.gpu_hourly_rate_usd == DEFAULT_GPU_HOURLY_RATE_USD

    # Refuses passing an enabled TelemetryRecorder into a client app.
    stand_recorder = TelemetryRecorder(
        env="eval",
        enabled=True,
        span_exporter=InMemorySpanExporter(),
    )
    try:
        with pytest.raises(ValueError):
            create_app(config=cfg, telemetry=stand_recorder)
    finally:
        stand_recorder.shutdown()

    runner = LangGraphSessionRunner(
        work_graph=build_scripted_work_graph(
            steps=[
                WorkScriptStep(
                    action="reply_wait_prompt",
                    status_text="Проверяю сервер…",
                    text="Диск / занят на 42 %.",
                ),
            ]
        )
    )
    app = create_app(config=cfg, runner=runner)
    services = app.state.services
    assert services.telemetry is not None
    assert services.telemetry.is_enabled is False
    assert services.telemetry.exporter_count == 0
    assert services.telemetry.tracer_provider is None
    assert services.telemetry.phoenix_otlp_endpoint is None

    # Confirm client trace context managers are strictly no-op.
    with services.telemetry.trace_model_call(
        session_id="s-noop",
        role="orchestrator",
        turn_id="t-1",
        model_call_id="mc-1",
        attempt_no=1,
    ) as m_ctx:
        assert m_ctx.trace_id is None
        assert m_ctx.span_id is None
        assert m_ctx.is_active is False

    # Serve static UI, REST, and SSE over ONE single local 127.0.0.1 uvicorn port.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(16)
    sock.setblocking(False)
    port = int(sock.getsockname()[1])

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    )
    serve_task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.02)
        assert server.started

        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5.0) as client:
            # 1. Static HTML root & JS asset on same port
            html_res = await client.get("/")
            assert html_res.status_code == 200
            assert "text/html" in html_res.headers["content-type"]
            assert "Stackhand Client" in html_res.text

            js_res = await client.get("/assets/app.js")
            assert js_res.status_code == 200
            assert "stackhand-static-asset-ready" in js_res.text

            # 2. REST endpoint & OpenAPI on same port (never intercepted by StaticFiles)
            srv_res = await client.get("/servers")
            assert srv_res.status_code == 200
            assert srv_res.headers["cache-control"] == "no-store"
            assert srv_res.json() == []

            missing_srv_res = await client.get("/servers/does-not-exist")
            assert missing_srv_res.status_code == 404
            assert missing_srv_res.json() == {"code": "server_not_found"}

            openapi_res = await client.get("/openapi.json")
            assert openapi_res.status_code == 200
            assert openapi_res.json()["info"]["title"] == "Stackhand Public API"

            # 3. Create work session + submit prompt + stream SSE on same port
            create_res = await client.post(
                "/sessions",
                json={"mode": "work", "command_id": "cmd-t01-create"},
            )
            assert create_res.status_code == 200
            sid = create_res.json()["session_id"]

            snap_res = await client.get(f"/sessions/{sid}")
            assert snap_res.status_code == 200
            wait_id = snap_res.json()["pending"]["id"]

            prompt_res = await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "cmd-t01-prompt",
                    "input": {"kind": "prompt", "wait_id": wait_id, "text": "Проверь диск"},
                },
            )
            assert prompt_res.status_code == 200

            seen_events: list[tuple[int, str, dict[str, object]]] = []
            async with client.stream("GET", f"/sessions/{sid}/events") as sse_res:
                assert sse_res.status_code == 200
                assert sse_res.headers["content-type"].startswith("text/event-stream")
                cur_id: int | None = None
                cur_event: str | None = None
                async for line in sse_res.aiter_lines():
                    if line.startswith("id: "):
                        cur_id = int(line[4:])
                    elif line.startswith("event: "):
                        cur_event = line[7:]
                    elif line.startswith("data: "):
                        assert cur_id is not None and cur_event is not None
                        payload = json.loads(line[6:])
                        seen_events.append((cur_id, cur_event, payload))
                        if cur_event == "message" and payload.get("speaker") == "assistant":
                            break

            assert any(
                ev_type == "message" and data.get("text") == "Диск / занят на 42 %."
                for _seq, ev_type, data in seen_events
            )
            assert services.telemetry.exporter_count == 0
    finally:
        server.should_exit = True
        await asyncio.wait_for(serve_task, timeout=5.0)
        sock.close()
        services.engine.dispose()


def _run_t02_scenario_for_env(
    tmp_path: Path,
    *,
    env: str,
    canary_pem: str,
    canary_marker: str,
) -> tuple[list[dict[str, object]], int, Path | None]:
    """Execute model + tool calls with transport-only SSH canary, then real SQLite write failure."""
    sub_dir = tmp_path / env
    sub_dir.mkdir(parents=True, exist_ok=True)
    db_path = sub_dir / f"{env}.sqlite"
    log_path = sub_dir / f"{env}.jsonl"

    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    logger = configure_json_file_logger(log_path, logger_name=f"stackhand.test.t02.{env}")

    exporter = InMemorySpanExporter()
    if env == "client":
        cfg = build_client_config(db_url=f"sqlite:///{db_path}", log_file=log_path)
        telemetry = TelemetryRecorder.from_config(cfg)
    else:
        cfg = build_stand_config(
            db_url=f"sqlite:///{db_path}",
            log_file=log_path,
            phoenix_api_key=SecretStr("SYNTHETIC-PHOENIX-KEY-T02"),
        )
        telemetry = TelemetryRecorder.from_config(cfg, span_exporter=exporter)

    store = JournalStore(engine, env=cfg.env, fallback_logger=logger)
    sid = f"sess-t02-{env}"

    # Canary SSH key lives strictly inside TransportCredentials (SSH transport boundary).
    transport_creds = TransportCredentials(
        ip="192.0.2.50",
        user="ops-t02",
        _ssh_key=SecretStr(canary_pem),
    )

    bundle_dir: Path | None = None
    try:
        store.open_session(sid, mode="work", ts="2026-10-27T10:00:00Z")

        # 1. Traced model call (also pass dirty attrs to verify span attribute scrubber).
        with telemetry.trace_model_call(
            session_id=sid,
            role="local",
            turn_id="turn-1",
            model_call_id="mc-t02-1",
            attempt_no=1,
            model="qwen3-27b",
            run_id="run-t02-1",
            attributes={
                "ssh_key": canary_pem,
                "transport.private_key": canary_marker,
                "phoenix_api_key": SecretStr("SYNTHETIC-PHOENIX-KEY-T02"),
                "creds": transport_creds,
                "safe_note": f"ok {canary_pem}",
            },
        ) as m_ctx:
            store.record_model_started(
                sid,
                role="local",
                turn_id="turn-1",
                model_call_id="mc-t02-1",
                attempt_no=1,
                model_input={"messages": [{"role": "user", "content": "Проверь /"}]},
                sent_http_json={"model": "qwen3-27b"},
                model="qwen3-27b",
                run_id="run-t02-1",
                trace_id=m_ctx.trace_id,
                span_id=m_ctx.span_id,
                ts="2026-10-27T10:00:01Z",
            )
            store.record_model_finished(
                sid,
                role="local",
                turn_id="turn-1",
                model_call_id="mc-t02-1",
                attempt_no=1,
                status="ok",
                elapsed_ns=500_000_000,
                expected_tool=True,
                format_valid=True,
                output={"tool_calls": [{"id": "call-t02-1", "name": "host.now_resources", "args": {}}]},
                run_id="run-t02-1",
                trace_id=m_ctx.trace_id,
                span_id=m_ctx.span_id,
                ts="2026-10-27T10:00:01.500000Z",
            )

        # 2. Traced handle call using transport_creds ONLY at SSH transport boundary.
        with telemetry.trace_tool_call(
            session_id=sid,
            call_id="call-t02-1",
            tool_name="host.now_resources",
            run_id="run-t02-1",
            model_call_id="mc-t02-1",
            server_id="srv-t02",
            attributes={
                "host": transport_creds.ip,
                "conn-ssh-key": transport_creds.get_ssh_key(),
            },
        ) as t_ctx:
            assert canary_marker in transport_creds.get_ssh_key()
            store.record_tool_finished(
                sid,
                call_id="call-t02-1",
                name="host.now_resources",
                args={},
                outcome="ok",
                result={
                    "data": [{"cpu_pct": 12}],
                    "observed_at": "2026-10-27T10:00:02Z",
                    "warnings": [],
                    "truncated": False,
                },
                role="local",
                turn_id="turn-1",
                run_id="run-t02-1",
                model_call_id="mc-t02-1",
                server_id="srv-t02",
                trace_id=t_ctx.trace_id,
                span_id=t_ctx.span_id,
                ts="2026-10-27T10:00:02Z",
            )

        # Export stand bundle before injecting SQLite failure.
        if env == "eval":
            manifest = ManifestIdentity(
                run_id="run-t02-eval",
                test_id="main/e2e/info/05-disk-usage-1c",
                test_hash="a" * 64,
                variant="default",
                repeat=1,
                build=BuildIdentity(
                    ollama_version="0.40.21",
                    model_name="qwen3-27b",
                    model_digest="sha256:1111",
                    modelfile_hash="m" * 64,
                    prompt_hashes={"local": "p" * 64},
                    dataset_version="0.5",
                    dataset_hash="d" * 64,
                ),
            )
            bundle_dir = sub_dir / "observations"
            export_observations_bundle(
                store,
                scope_keys=[("session", sid)],
                manifest=manifest,
                output_dir=bundle_dir,
            )

        # Verify correlation in stand mode vs None in client mode BEFORE breaking SQLite.
        events_before = store.list_events(scope_kind="session", scope_id=sid)
        model_ev = next(e for e in events_before if e.kind == "model.finished")
        tool_ev = next(e for e in events_before if e.kind == "tool.finished")

        spans = list(exporter.get_finished_spans())
        if env == "client":
            assert len(spans) == 0
            assert telemetry.is_enabled is False
            assert telemetry.exporter_count == 0
            assert model_ev.trace_id is None and model_ev.span_id is None
            assert tool_ev.trace_id is None and tool_ev.span_id is None
        else:
            assert len(spans) == 2
            span_pairs = {
                (f"{s.context.trace_id:032x}", f"{s.context.span_id:016x}")
                for s in spans
                if s.context is not None
            }
            assert (model_ev.trace_id, model_ev.span_id) in span_pairs
            assert (tool_ev.trace_id, tool_ev.span_id) in span_pairs
            for s in spans:
                attrs_json = json.dumps(dict(s.attributes or {}), ensure_ascii=False)
                assert canary_marker not in attrs_json
                assert canary_pem not in attrs_json
                assert "SYNTHETIC-PHOENIX-KEY-T02" not in attrs_json
                assert "ssh_key" not in attrs_json
                assert "conn-ssh-key" not in attrs_json

        # Also check zero canary leakage across every stored SQLite event row.
        for ev in events_before:
            row_dump = json.dumps(ev.payload, ensure_ascii=False)
            assert canary_marker not in row_dump
            assert canary_pem not in row_dump

        # 3. Inject REAL SQLite write failure (drop journal_events table so commit fails).
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE feedback_records"))
            conn.execute(text("DROP TABLE model_dispatch_validations"))
            conn.execute(text("DROP TABLE journal_events"))

        outcome = store.record_system_error_safe(
            scope_kind="session",
            scope_id=sid,
            step="persist_turn_outcome",
            detail=f"SQLite write failed while persisting turn ({canary_pem})",
            exception_type="OperationalError",
            context={"conn_ssh_key": canary_pem, "server_id": "srv-t02"},
        )
        assert outcome.persisted is False
        assert outcome.logged_to_fallback is True
        assert outcome.user_message == INTERNAL_ERROR_USER_MESSAGE
        assert outcome.storage_error is not None

        # Also emit an exception through a stand span containing PEM to verify span exception scrubbing.
        if env == "eval":
            with pytest.raises(RuntimeError), telemetry.trace_tool_call(
                session_id=sid,
                call_id="call-t02-err",
                tool_name="host.now_resources",
            ):
                raise RuntimeError(f"SSH failure leaked {canary_pem}")
            err_spans = list(exporter.get_finished_spans())
            last_span = err_spans[-1]
            ev_dump = json.dumps(
                [dict(e.attributes or {}) for e in last_span.events],
                ensure_ascii=False,
            )
            assert canary_marker not in ev_dump
            assert canary_pem not in ev_dump
            assert "SSH failure leaked" not in ev_dump
            assert "RuntimeError" in ev_dump
            assert "unhandled_exception" in ev_dump

        close_logger_handlers(logger)
        raw_log_text = log_path.read_text(encoding="utf-8")
        assert canary_marker not in raw_log_text
        assert canary_pem not in raw_log_text
        assert "SYNTHETIC-PHOENIX-KEY-T02" not in raw_log_text

        parsed_lines = [json.loads(line) for line in raw_log_text.splitlines() if line.strip()]
        assert len(parsed_lines) >= 1
        assert parsed_lines[0]["event"] == "system.error.fallback"
        assert parsed_lines[0]["step"] == "persist_turn_outcome"
        assert parsed_lines[0]["reason_code"] == "storage_unavailable"
        assert parsed_lines[0]["fallback"] is True
        assert "seq" not in parsed_lines[0]
        assert "cause" not in parsed_lines[0]
        assert "detail" not in parsed_lines[0]
        assert "SQLite write failed" not in raw_log_text

        if bundle_dir is not None:
            for artifact in bundle_dir.iterdir():
                text_body = artifact.read_text(encoding="utf-8")
                assert canary_marker not in text_body
                assert canary_pem not in text_body
                assert "SYNTHETIC-PHOENIX-KEY-T02" not in text_body

        return parsed_lines, len(spans), bundle_dir
    finally:
        telemetry.shutdown()
        close_logger_handlers(logger)
        engine.dispose()


def test_u_p3_t02_traced_calls_sqlite_failure_json_log_and_zero_ssh_canary_leakage(
    tmp_path: Path,
) -> None:
    """U-P3-T02: Model+tool tracing, real SQLite failure JSON fallback, and zero SSH canary leakage."""
    canary_marker = "CANARY-SSH-KEY-U-P3-T02-99e4"
    canary_pem = (
        f"-----BEGIN OPENSSH PRIVATE KEY-----\n{canary_marker}\n"
        "-----END OPENSSH PRIVATE KEY-----"
    )

    client_logs, client_spans, client_bundle = _run_t02_scenario_for_env(
        tmp_path,
        env="client",
        canary_pem=canary_pem,
        canary_marker=canary_marker,
    )
    assert client_spans == 0
    assert client_bundle is None
    assert client_logs[0]["env"] == "client"
    assert client_logs[0]["step"] == "persist_turn_outcome"

    stand_logs, stand_spans, stand_bundle = _run_t02_scenario_for_env(
        tmp_path,
        env="eval",
        canary_pem=canary_pem,
        canary_marker=canary_marker,
    )
    assert stand_spans == 2
    assert stand_bundle is not None and (stand_bundle / "observations.jsonl").is_file()
    assert stand_logs[0]["env"] == "eval"
    assert stand_logs[0]["step"] == "persist_turn_outcome"

    # Direct unit verification of sanitize_span_attributes strict allowlist & secret dropping.
    scrubbed = sanitize_span_attributes(
        {
            "ssh_key": canary_marker,
            "conn-ssh-key": canary_pem,
            "phoenix_api_key": SecretStr("phx-token"),
            "nested": {"private_key": canary_marker, "ok": "val"},
            "msg": f"prefix {canary_pem} suffix",
            "stackhand.step": "ssh_connect",
        }
    )
    assert "ssh_key" not in scrubbed
    assert "conn-ssh-key" not in scrubbed
    assert "phoenix_api_key" not in scrubbed
    assert "nested" not in scrubbed
    assert "msg" not in scrubbed
    assert canary_marker not in json.dumps(scrubbed)
    assert "phx-token" not in json.dumps(scrubbed)
    assert scrubbed == {"stackhand.step": "ssh_connect"}

    # Untrusted raw `extra` & `exc_info` MUST degrade to constant-code `log.rejected` (0 raw bytes!).
    extra_log = tmp_path / "extra.jsonl"
    extra_logger = configure_json_file_logger(extra_log, logger_name="stackhand.test.t02.extra")
    try:
        try:
            raise ValueError(f"boom with {canary_pem}")
        except ValueError:
            extra_logger.exception(
                "unhandled transport error",
                extra={
                    "event": "transport.error",
                    "step": "ssh_connect",
                    "ssh_key": canary_marker,
                    "phoenix_api_key": SecretStr("phx-secret"),
                },
            )
    finally:
        close_logger_handlers(extra_logger)

    extra_raw = extra_log.read_text(encoding="utf-8")
    assert canary_marker not in extra_raw
    assert canary_pem not in extra_raw
    assert "phx-secret" not in extra_raw
    assert "unhandled transport error" not in extra_raw
    assert "boom with" not in extra_raw
    rec = json.loads(extra_raw.strip())
    assert rec["event"] == "log.rejected"
    assert rec["reason_code"] == "log_projection_failed"
    assert "ssh_key" not in rec
    assert "exception" not in rec
