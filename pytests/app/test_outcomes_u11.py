"""Phase U-P6 Acceptance Tests for U11: Complete §2.2 Public Outcomes & Resilience (U-P6-T07..T18).

Exercises REAL merged cross-group components wherever available:
- Group A: real `build_work_graph` (A-03/A-04), real `local_agent` subgraph, real `build_add_graph` (A-05).
- Group I: real `ScriptedAttemptClient`, `TurnRunner`, `ContextBudgetGate`, `SessionCallBudget`.
- Group H: real `FixtureHost` AsyncSSH/SFTP, `HostReader`, `HandleExecutor`, `H04PreflightChecker`.
- Group U: real SQLite `ServerRepository`, `JournalStore`, `InstallCommitCoordinator`, `SessionManager`,
  FastAPI REST & SSE (`Last-Event-ID` replay), JSON fallback file logger, and live recovery without restart.
"""

from __future__ import annotations

import asyncio
import json
import socket
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from pytests.agents.helpers_a03 import get_real_qwen38_gate, step_utc_clock
from pytests.agents.helpers_a04 import (
    configure_host_now_resources,
    make_fixed_host_context,
    make_fixture_connection_factory,
    make_i06_client,
    seed_server_for_fixture_host,
)
from pytests.agents.helpers_a05 import (
    configure_inspection_host,
    make_a05_client,
    make_add_connection_factory,
    make_add_host_context_factory,
    make_fixture_preflight_checker,
)
from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    AddConsentPayload,
    AddGraphDeps,
    ConsentHandoffResult,
    SessionBudgetRegistry,
    WorkGraphDeps,
    build_add_graph,
    build_work_graph,
)
from stackhand.app.api import create_app
from stackhand.app.config import close_logger_handlers, configure_json_file_logger
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import (
    AddScriptConfig,
    InstallReceipt,
    LangGraphSessionRunner,
    SessionRuntimeContext,
    WorkScriptStep,
    build_scripted_add_graph,
    build_scripted_work_graph,
)
from stackhand.app.install import (
    InstallCommitCoordinator,
    build_default_manifest_spec,
)
from stackhand.app.journal import (
    INTERNAL_ERROR_USER_MESSAGE,
    VALID_CLOSE_REASONS,
    JournalStore,
)
from stackhand.app.servers import InstallIntent, ServerRepository, TransportCredentials
from stackhand.app.sessions import SessionManager
from stackhand.handles import HandleError, Observation, Window
from stackhand.inference import (
    Failure,
    SessionCallBudget,
    TurnRunner,
    make_scripted_raw_reply,
    make_scripted_tool_reply,
)

# ---------------------------------------------------------------------------
# Shared Helpers
# ---------------------------------------------------------------------------


def _make_async_client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


def _get_closed_localhost_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def _parse_sse_frames(raw_text: str) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    for block in raw_text.split("\n\n"):
        lines = [ln for ln in block.splitlines() if ln and not ln.startswith(":")]
        if not lines:
            continue
        frame: dict[str, Any] = {}
        for ln in lines:
            if ln.startswith("id:"):
                frame["id"] = int(ln[3:].strip())
            elif ln.startswith("event:"):
                frame["event"] = ln[6:].strip()
            elif ln.startswith("data:"):
                frame["data"] = json.loads(ln[5:].strip())
        if "data" in frame:
            frames.append(frame)
    return frames


async def _open_work_and_prompt(
    client: httpx.AsyncClient,
    app: Any,
    text_prompt: str,
    *,
    prefix: str,
) -> tuple[str, dict[str, Any]]:
    c_res = await client.post("/sessions", json={"mode": "work", "command_id": f"{prefix}-open"})
    assert c_res.status_code == 200
    sid = c_res.json()["session_id"]
    snap0 = (await client.get(f"/sessions/{sid}")).json()
    p_res = await client.post(
        f"/sessions/{sid}/input",
        json={
            "command_id": f"{prefix}-p1",
            "input": {"kind": "prompt", "wait_id": snap0["pending"]["id"], "text": text_prompt},
        },
    )
    assert p_res.status_code == 200
    await app.state.services.session_manager.wait_for_background_step(sid)
    return sid, (await client.get(f"/sessions/{sid}")).json()


async def _send_reply(
    client: httpx.AsyncClient,
    app: Any,
    sid: str,
    reply_text: str,
    *,
    cmd_id: str,
) -> dict[str, Any]:
    snap = (await client.get(f"/sessions/{sid}")).json()
    assert snap["pending"] is not None and snap["pending"]["kind"] == "question"
    res = await client.post(
        f"/sessions/{sid}/input",
        json={
            "command_id": cmd_id,
            "input": {"kind": "reply", "wait_id": snap["pending"]["id"], "text": reply_text},
        },
    )
    assert res.status_code == 200
    await app.state.services.session_manager.wait_for_background_step(sid)
    return (await client.get(f"/sessions/{sid}")).json()


async def _send_prompt_followup(
    client: httpx.AsyncClient,
    app: Any,
    sid: str,
    prompt_text: str,
    *,
    cmd_id: str,
) -> dict[str, Any]:
    snap = (await client.get(f"/sessions/{sid}")).json()
    assert snap["pending"] is not None and snap["pending"]["kind"] == "prompt"
    res = await client.post(
        f"/sessions/{sid}/input",
        json={
            "command_id": cmd_id,
            "input": {"kind": "prompt", "wait_id": snap["pending"]["id"], "text": prompt_text},
        },
    )
    assert res.status_code == 200
    await app.state.services.session_manager.wait_for_background_step(sid)
    return (await client.get(f"/sessions/{sid}")).json()


def _assistant_messages(snap: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        ev["data"]
        for ev in snap["events"]
        if ev["data"]["kind"] == "message" and ev["data"]["speaker"] == "assistant"
    ]


def _make_u09_consent_receiver(
    *,
    installer: Any,
    manifest_version: str = "v0.4-min",
) -> Any:
    """Wire real A-05 `AddConsentPayload` directly into real U09 `InstallCommitCoordinator`."""

    async def _receiver(
        payload: AddConsentPayload,
        runtime: SessionRuntimeContext | None,
    ) -> ConsentHandoffResult:
        assert runtime is not None and runtime.transport_credentials is not None
        manifest_spec = build_default_manifest_spec(manifest_version, payload.card.tags)
        coordinator = InstallCommitCoordinator(
            servers=runtime.server_repo,
            journal=runtime.journal,
            installer=installer,
        )
        outcome = await coordinator.execute_confirmed_install(
            operation_id=payload.operation_id,
            session_id=payload.session_id,
            card_revision=payload.revision,
            manifest_spec=manifest_spec,
            credentials=runtime.transport_credentials,
            server_name=payload.card.server_name,
            short_desc=payload.card.short_desc,
            full_desc=payload.artifact.full_desc,
            tags=payload.card.tags,
            tags_short_desc=payload.card.tags_short_desc,
            tags_full_desc=payload.artifact.tags_full_desc,
            inspected_on=date(2026, 12, 10),
        )
        return ConsentHandoffResult(
            close_reason=outcome.close_reason,
            final_message=outcome.user_message,
            final_speaker="system",
            step_name=outcome.failure_step or "commit",
            needs_reconciliation=outcome.needs_reconciliation,
        )

    return _receiver


class _ReadyManifestInstaller:
    """Deterministic H13 installer returning verified `ready` evidence for every mandatory source."""

    def __init__(self) -> None:
        self.install_calls: int = 0

    async def install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        self.install_calls += 1
        spec = build_default_manifest_spec(intent.manifest_version, intent.tags)
        records = tuple(
            {
                "profile": src.profile,
                "src": src.src,
                "kind": src.kind,
                "v": src.v,
                "observed": intent.created_at,
                "new_write": True,
            }
            for src in spec.required_sources
        )
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="ready",
            records=records,
            applied=("install_packages", "write_config", "start_service", "verify_ready"),
            residual=(),
        )

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]:
        _ = (intent, credentials)
        return ("cleaned", ())


# ---------------------------------------------------------------------------
# U-P6-T07: Architecture, One-Shot Now, Explicit & Default Period, Measured 0, Empty Window
# ---------------------------------------------------------------------------


async def test_u_p6_t07_work_reads_architecture_now_period_default_zero_and_empty_window(
    tmp_path: Path,
) -> None:
    """U-P6-T07: Architecture (0 delegations), one-shot now, explicit & default periods, measured 0 & no-data."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't07.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    observed_dt = datetime(2026, 12, 7, 10, 15, 0, tzinfo=UTC)
    async with FixtureHost(allowed_user="stackhand") as host:
        configure_host_now_resources(
            host,
            cpu_busy_ticks=32,
            cpu_total_ticks=100,
            top_process="rphost",
        )
        seed_server_for_fixture_host(
            repo,
            host,
            operation_id="op-t07-srv1c",
            session_id="sess-seed-t07",
            server_id="srv-1c",
            server_name="srv-1c",
            ip="10.0.1.11",
            short_desc="Сервер 1С: Бухгалтерия и ЗУП на PostgreSQL",
            full_desc="Ubuntu 22.04, 1С:Предприятие 8.3 и PostgreSQL 15.",
            tags=("host", "unsupported:1c", "unsupported:db"),
            tags_short_desc={
                "host": "Linux-сервер 1С",
                "unsupported:1c": "Платформа 1С (не обслуживается)",
                "unsupported:db": "PostgreSQL 15 (не обслуживается)",
            },
            tags_full_desc={
                "host": "Ubuntu 22.04 LTS, 8 vCPU, 32 GiB RAM.",
                "unsupported:1c": "1С 8.3 rphost.",
                "unsupported:db": "PostgreSQL 15 на /var/lib/postgresql.",
            },
        )

        # Real Type-A hook simulating period observations: explicit, default, measured zero, no-data.
        type_a_calls: list[tuple[str, dict[str, Any]]] = []

        def _type_a_hook(
            handle_name: str,
            params: Any,
            _reader: Any,
            _ctx: Any,
            _timeout_s: float,
        ) -> Observation | HandleError:
            type_a_calls.append((handle_name, params.model_dump() if hasattr(params, "model_dump") else {}))
            call_idx = len(type_a_calls)
            if handle_name == "host.load_peaks" and call_idx == 1:
                # Explicit period read.
                return Observation(
                    data=[{"hour_utc": "2026-12-06T09:00:00Z", "cpu_pct": 84.5}],
                    period=Window(start="2026-12-06T00:00:00Z", end="2026-12-07T00:00:00Z"),
                    warnings=[],
                    truncated=False,
                )
            if handle_name == "host.log_errors" and call_idx == 2:
                # Default period read (window omitted -> default 24h window).
                return Observation(
                    data=[{"service": "nginx", "error_count": 3}],
                    period=Window(start="2026-12-06T10:15:00Z", end="2026-12-07T10:15:00Z"),
                    warnings=[],
                    truncated=False,
                )
            if handle_name == "host.log_errors":
                # Measured zero errors (number 0, NOT missing data!).
                return Observation(
                    data=[{"service": "sshd", "error_count": 0}],
                    period=Window(start="2026-12-06T10:15:00Z", end="2026-12-07T10:15:00Z"),
                    warnings=[],
                    truncated=False,
                )
            # No data for requested September window.
            return HandleError(
                code="no-data-for-period",
                subcode=None,
                comment="За период 2026-09-01..2026-09-30 записей нагрузки нет; доступно с 2026-12-01.",
                example='{"resource":"cpu","threshold_pct":80,"window":{"start":"2026-12-01T00:00:00Z","end":"2026-12-07T00:00:00Z"}}',
            )

        # 5 distinct scenarios across 3 fresh work sessions on ONE FastAPI app!
        scripted_client = make_i06_client(
            [
                # Session 1: Architecture answer (0 delegations!)
                make_scripted_tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "По текущим описаниям серверов: 1С и PostgreSQL расположены на srv-1c "
                            "(10.0.1.11). Компоненты 1С и СУБД обнаружены, но не обслуживаются."
                        )
                    },
                    thinking="Отвечаю из контекста описаний без запуска локального агента.",
                ),
                # Session 1 continuation: One-shot `now` read via real SSH `host.now_resources`
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "srv-1c", "prompt": "Проверь текущую нагрузку CPU и процессы."},
                ),
                make_scripted_tool_reply("host.now_resources", {}),
                make_scripted_tool_reply(
                    "answer",
                    {"text": "На 2026-12-07 10:15 UTC: CPU 32%, ведущий процесс rphost."},
                ),
                make_scripted_tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "По разовой проверке ресурсов на 2026-12-07 10:15 UTC: на srv-1c "
                            "CPU составляет 32%, основной процесс — rphost."
                        )
                    },
                ),
                # Session 2: Explicit period read + Default period read
                make_scripted_tool_reply(
                    "delegate",
                    {
                        "server-name": "srv-1c",
                        "prompt": "Собери пики CPU за 2026-12-06..2026-12-07.",
                    },
                ),
                make_scripted_tool_reply(
                    "host.load_peaks",
                    {
                        "resource": "cpu",
                        "threshold_pct": 80,
                        "window": {"start": "2026-12-06T00:00:00Z", "end": "2026-12-07T00:00:00Z"},
                    },
                ),
                make_scripted_tool_reply(
                    "answer",
                    {"text": "За 2026-12-06..2026-12-07 пик CPU составил 84,5% (09:00 UTC)."},
                ),
                make_scripted_tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "По журналу нагрузки за 2026-12-06 — 2026-12-07: пик CPU на srv-1c "
                            "составил 84,5% в 09:00 UTC."
                        )
                    },
                ),
                # Session 2 continuation: Default period read (omitted window on host.log_errors)
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "srv-1c", "prompt": "Покажи ошибки служб за период по умолчанию."},
                ),
                make_scripted_tool_reply("host.log_errors", {}),
                make_scripted_tool_reply(
                    "answer",
                    {"text": "За последние 24 часа (по умолчанию) зафиксировано 3 ошибки nginx."},
                ),
                make_scripted_tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "По системному журналу за последние 24 часа (период по умолчанию: "
                            "2026-12-06 10:15 — 2026-12-07 10:15 UTC): на srv-1c 3 ошибки nginx."
                        )
                    },
                ),
                # Session 3: Measured zero (0) + No data for window
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "srv-1c", "prompt": "Проверь ошибки в системном журнале за сутки."},
                ),
                make_scripted_tool_reply("host.log_errors", {}),
                make_scripted_tool_reply(
                    "answer",
                    {"text": "За сутки зафиксировано 0 ошибок службы sshd."},
                ),
                make_scripted_tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "По системному журналу за последние 24 часа на srv-1c "
                            "зафиксировано 0 ошибок службы sshd."
                        )
                    },
                ),
                # Session 3 continuation: Empty / missing window (`no-data-for-period`)
                make_scripted_tool_reply(
                    "delegate",
                    {
                        "server-name": "srv-1c",
                        "prompt": "Собери нагрузку srv-1c за сентябрь 2026.",
                    },
                ),
                make_scripted_tool_reply(
                    "host.load_peaks",
                    {
                        "resource": "cpu",
                        "threshold_pct": 80,
                        "window": {"start": "2026-09-01T00:00:00Z", "end": "2026-09-30T23:59:59Z"},
                    },
                ),
                make_scripted_tool_reply(
                    "answer",
                    {
                        "text": (
                            "Нет данных за сентябрь 2026 (2026-09-01..2026-09-30); "
                            "доступны записи с 2026-12-01."
                        )
                    },
                ),
                make_scripted_tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "За сентябрь 2026 (2026-09-01 — 2026-09-30) данных о нагрузке "
                            "srv-1c в журнале нет; наблюдения доступны с 2026-12-01."
                        )
                    },
                ),
            ],
            fixture_ref="u-p6-t07",
        )
        turn_runner = TurnRunner(scripted_client, get_real_qwen38_gate(), utc_now=step_utc_clock())
        work_deps = WorkGraphDeps(
            turn_runner=turn_runner,
            server_repo=repo,
            journal=journal,
            type_a_handler=_type_a_hook,
            connection_factory=make_fixture_connection_factory({"10.0.1.11": host}),
            host_runtime_context_factory=make_fixed_host_context(observed_dt),
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(work_deps))
        app = create_app(engine=engine, server_repo=repo, journal=journal, runner=runner)

        async with _make_async_client(app) as client:
            # 1. Architecture question -> 0 delegations!
            sid1, snap1a = await _open_work_and_prompt(
                client, app, "Где у нас стоит 1С и какая там СУБД?", prefix="t07-s1"
            )
            assert len(_assistant_messages(snap1a)) == 1
            assert "PostgreSQL" in _assistant_messages(snap1a)[0]["text"]
            assert journal.list_events(scope_kind="session", scope_id=sid1, kind="agent.started") == []

            # 2. One-shot `now` read -> moment & source visible, 1 real SSH agent run!
            snap1b = await _send_prompt_followup(
                client, app, sid1, "Что грузит srv-1c прямо сейчас?", cmd_id="t07-s1-p2"
            )
            now_text = _assistant_messages(snap1b)[-1]["text"]
            assert "разовой проверке ресурсов" in now_text
            assert "10:15 UTC" in now_text
            assert "rphost" in now_text
            assert "host.now_resources" not in now_text
            assert len(journal.list_events(scope_kind="session", scope_id=sid1, kind="agent.started")) == 1

            # Replace session -> Session 2 (explicit period + default period).
            c2 = await client.post(
                "/sessions",
                json={"mode": "work", "command_id": "t07-s2-open", "replace_session_id": sid1},
            )
            sid2 = c2.json()["session_id"]
            s2_0 = (await client.get(f"/sessions/{sid2}")).json()
            await client.post(
                f"/sessions/{sid2}/input",
                json={
                    "command_id": "t07-s2-p1",
                    "input": {
                        "kind": "prompt",
                        "wait_id": s2_0["pending"]["id"],
                        "text": "Какие были пики CPU на srv-1c 6 декабря?",
                    },
                },
            )
            await app.state.services.session_manager.wait_for_background_step(sid2)
            snap2a = (await client.get(f"/sessions/{sid2}")).json()
            exp_text = _assistant_messages(snap2a)[-1]["text"]
            assert "журналу нагрузки" in exp_text
            assert "2026-12-06 — 2026-12-07" in exp_text
            assert "84,5%" in exp_text

            snap2b = await _send_prompt_followup(
                client, app, sid2, "Какие ошибки на srv-1c?", cmd_id="t07-s2-p2"
            )
            def_text = _assistant_messages(snap2b)[-1]["text"]
            assert "период по умолчанию" in def_text
            assert "3 ошибки" in def_text

            # Replace session -> Session 3 (measured zero + no-data-for-period).
            c3 = await client.post(
                "/sessions",
                json={"mode": "work", "command_id": "t07-s3-open", "replace_session_id": sid2},
            )
            sid3 = c3.json()["session_id"]
            s3_0 = (await client.get(f"/sessions/{sid3}")).json()
            await client.post(
                f"/sessions/{sid3}/input",
                json={
                    "command_id": "t07-s3-p1",
                    "input": {
                        "kind": "prompt",
                        "wait_id": s3_0["pending"]["id"],
                        "text": "Сколько ошибок в логах srv-1c за сутки?",
                    },
                },
            )
            await app.state.services.session_manager.wait_for_background_step(sid3)
            snap3a = (await client.get(f"/sessions/{sid3}")).json()
            zero_text = _assistant_messages(snap3a)[-1]["text"]
            assert "0 ошибок" in zero_text
            assert "системному журналу" in zero_text

            snap3b = await _send_prompt_followup(
                client, app, sid3, "Покажи нагрузку srv-1c за сентябрь", cmd_id="t07-s3-p2"
            )
            nodata_text = _assistant_messages(snap3b)[-1]["text"]
            assert "сентябрь 2026" in nodata_text
            assert "данных о нагрузке srv-1c в журнале нет" in nodata_text
            assert "2026-12-01" in nodata_text

        scripted_client.assert_complete()
        await app.state.services.session_manager.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T08: S01 Ambiguous Server Choice & S02 SSH Infra + Handle Infra (with & without data)
# ---------------------------------------------------------------------------


async def test_u_p6_t08_s01_ambiguous_and_s02_ssh_and_handle_infra_with_and_without_data(
    tmp_path: Path,
) -> None:
    """U-P6-T08: S01 choice; S02 pre-launch SSH infra (0 agent.started) & running handle infra (0 retry)."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't08.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    closed_port = _get_closed_localhost_port()
    async with FixtureHost(allowed_user="stackhand") as host_ok, FixtureHost(
        allowed_user="stackhand"
    ) as host_handle_err:
        configure_host_now_resources(host_ok, cpu_busy_ticks=19, cpu_total_ticks=100, top_process="1c")
        configure_host_now_resources(host_handle_err, cpu_busy_ticks=10, cpu_total_ticks=100)

        seed_server_for_fixture_host(
            repo,
            host_ok,
            operation_id="op-t08-1c",
            session_id="sess-seed-1c",
            server_id="srv-1c",
            server_name="srv-1c",
            ip="10.0.1.81",
            short_desc="Сервер 1С: Бухгалтерия и ЗУП",
            full_desc="Сервер 1С бухгалтерии.",
            tags=("host",),
        )
        seed_server_for_fixture_host(
            repo,
            host_ok,
            operation_id="op-t08-acc",
            session_id="sess-seed-acc",
            server_id="acc-01",
            server_name="acc-01",
            ip="10.0.1.82",
            short_desc="Микросервисы бухгалтерии в Docker",
            full_desc="Docker-сервер бухгалтерии.",
            tags=("host",),
        )
        seed_server_for_fixture_host(
            repo,
            host_handle_err,
            operation_id="op-t08-web",
            session_id="sess-seed-web",
            server_id="web-01",
            server_name="web-01",
            ip="10.0.1.83",
            short_desc="Веб-сервер сайта",
            full_desc="Веб-сервер nginx.",
            tags=("host",),
        )

        # Track real handle invocations for web-01 to prove ZERO retry on handle `infra`!
        web_handle_calls: list[str] = []

        def _type_a_hook(
            handle_name: str,
            _params: Any,
            _reader: Any,
            _ctx: Any,
            _timeout_s: float,
        ) -> Observation | HandleError:
            web_handle_calls.append(handle_name)
            return HandleError(
                code="infra",
                subcode="source-missing",
                comment="Журнал CPU на web-01 отсутствует или недоступен для чтения.",
                example='{"resource":"cpu","threshold_pct":80,"window":{"start":"2026-12-06T00:00:00Z","end":"2026-12-07T00:00:00Z"}}',
            )

        # ---- Pass 1: S01 ambiguous server choice (1 question with candidates) ----
        client_s01 = make_i06_client(
            [
                make_scripted_tool_reply(
                    "ask-user",
                    {
                        "question": (
                            "Уточните сервер бухгалтерии:\n"
                            "- srv-1c (10.0.1.81) — Сервер 1С: Бухгалтерия и ЗУП\n"
                            "- acc-01 (10.0.1.82) — Микросервисы бухгалтерии в Docker"
                        )
                    },
                ),
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "srv-1c", "prompt": "Проверь текущую нагрузку CPU."},
                ),
                make_scripted_tool_reply("host.now_resources", {}),
                make_scripted_tool_reply("answer", {"text": "CPU 19%, ведущий процесс 1c."}),
                make_scripted_tool_reply(
                    "answer-user",
                    {"text": "На srv-1c (10.0.1.81) по разовой проверке CPU 19%, процесс 1c."},
                ),
            ],
            fixture_ref="u-p6-t08-s01",
        )
        deps_s01 = WorkGraphDeps(
            turn_runner=TurnRunner(client_s01, get_real_qwen38_gate(), utc_now=step_utc_clock()),
            server_repo=repo,
            journal=journal,
            connection_factory=make_fixture_connection_factory({"10.0.1.81": host_ok}),
            host_runtime_context_factory=make_fixed_host_context(),
            ssh_retry_delay_s=0.01,
        )
        app_s01 = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_s01)),
        )
        async with _make_async_client(app_s01) as http:
            sid_s01, snap_q = await _open_work_and_prompt(
                http, app_s01, "Сколько ресурсов на сервере бухгалтерии?", prefix="t08-s01"
            )
            assert snap_q["pending"]["kind"] == "question"
            q_events = [ev["data"] for ev in snap_q["events"] if ev["data"]["kind"] == "question"]
            assert len(q_events) == 1
            assert "srv-1c" in q_events[0]["text"] and "acc-01" in q_events[0]["text"]

            snap_ans = await _send_reply(http, app_s01, sid_s01, "на сервере 1С", cmd_id="t08-s01-r1")
            assert len([ev for ev in snap_ans["events"] if ev["data"]["kind"] == "question"]) == 1
            assert "srv-1c" in _assistant_messages(snap_ans)[-1]["text"]
            assert "19%" in _assistant_messages(snap_ans)[-1]["text"]
        client_s01.assert_complete()
        await app_s01.state.services.session_manager.shutdown()

        # ---- Pass 2: S02 Branch A (2 failed SSH attempts BEFORE agent start: with AND without prior data) ----
        client_s02_ssh = make_i06_client(
            [
                # Subcase A1 (with prior data): srv-1c OK, then web-01 SSH fails -> 0 agent.started for web-01!
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "srv-1c", "prompt": "Проверь CPU сейчас."},
                ),
                make_scripted_tool_reply("host.now_resources", {}),
                make_scripted_tool_reply("answer", {"text": "CPU srv-1c составляет 19%."}),
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "web-01", "prompt": "Проверь CPU сейчас."},
                ),
                # SSH failed after 2 attempts -> delegate returned infra -> ask-user (situation C)
                make_scripted_tool_reply(
                    "ask-user",
                    {
                        "question": (
                            "Данные по srv-1c уже получены (CPU 19%), но web-01 не ответил по SSH "
                            "после 2 попыток. Возможные причины: хост выключен, закрыт порт или "
                            "изменён доступ. Дать частичный ответ только по srv-1c?"
                        )
                    },
                ),
                make_scripted_tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "Частичный ответ ограничен доступным сервером srv-1c: "
                            "по разовой проверке CPU 19%. Данные по web-01 не получены."
                        )
                    },
                ),
                # Subcase A2 (without prior data): direct web-01 SSH failure -> 0 agent.started, states no data!
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "web-01", "prompt": "Проверь нагрузку web-01."},
                ),
                make_scripted_tool_reply(
                    "ask-user",
                    {
                        "question": (
                            "web-01 не ответил по SSH после 2 попыток; данных получить не удалось. "
                            "Возможные причины: сервер выключен или сменился доступ. "
                            "Повторить позже или проверить другой сервер?"
                        )
                    },
                ),
            ],
            fixture_ref="u-p6-t08-s02-ssh",
        )
        deps_s02_ssh = WorkGraphDeps(
            turn_runner=TurnRunner(client_s02_ssh, get_real_qwen38_gate(), utc_now=step_utc_clock()),
            server_repo=repo,
            journal=journal,
            connection_factory=make_fixture_connection_factory(
                {"10.0.1.81": host_ok, "10.0.1.83": host_handle_err},
                port_overrides_by_ip={"10.0.1.83": closed_port},
            ),
            host_runtime_context_factory=make_fixed_host_context(),
            ssh_retry_delay_s=0.01,
        )
        app_s02_ssh = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_s02_ssh)),
        )
        async with _make_async_client(app_s02_ssh) as http:
            # A1: with prior data -> consent -> partial answer strictly limited to srv-1c.
            sid_a1, snap_a1_q = await _open_work_and_prompt(
                http, app_s02_ssh, "Сравни нагрузку srv-1c и web-01", prefix="t08-a1"
            )
            assert snap_a1_q["pending"]["kind"] == "question"
            q_a1 = [ev["data"]["text"] for ev in snap_a1_q["events"] if ev["data"]["kind"] == "question"][-1]
            assert "19%" in q_a1 and "после 2 попыток" in q_a1 and "Возможные причины" in q_a1

            # Verify agent.started ran ONLY for srv-1c and NEVER for web-01!
            started_a1 = journal.list_events(scope_kind="session", scope_id=sid_a1, kind="agent.started")
            assert [ev.server_id for ev in started_a1] == ["srv-1c"]
            # And delegate to web-01 finished with HandleError(code="infra")!
            tf_a1 = journal.list_events(scope_kind="session", scope_id=sid_a1, kind="tool.finished")
            assert any(
                ev.payload.get("name") == "delegate"
                and (ev.payload.get("error") or {}).get("code") == "infra"
                for ev in tf_a1
            )

            snap_a1_done = await _send_reply(http, app_s02_ssh, sid_a1, "Да, только по srv-1c", cmd_id="t08-a1-r1")
            partial_text = _assistant_messages(snap_a1_done)[-1]["text"]
            assert "srv-1c" in partial_text and "19%" in partial_text and "не получены" in partial_text

            # A2: without prior data on a fresh session -> 0 agent.started at all!
            c_a2 = await http.post(
                "/sessions",
                json={"mode": "work", "command_id": "t08-a2-open", "replace_session_id": sid_a1},
            )
            sid_a2 = c_a2.json()["session_id"]
            s_a2_0 = (await http.get(f"/sessions/{sid_a2}")).json()
            await http.post(
                f"/sessions/{sid_a2}/input",
                json={
                    "command_id": "t08-a2-p1",
                    "input": {
                        "kind": "prompt",
                        "wait_id": s_a2_0["pending"]["id"],
                        "text": "Проверь web-01",
                    },
                },
            )
            await app_s02_ssh.state.services.session_manager.wait_for_background_step(sid_a2)
            snap_a2 = (await http.get(f"/sessions/{sid_a2}")).json()
            assert snap_a2["pending"]["kind"] == "question"
            q_a2 = [ev["data"]["text"] for ev in snap_a2["events"] if ev["data"]["kind"] == "question"][-1]
            assert "данных получить не удалось" in q_a2 and "Возможные причины" in q_a2
            assert journal.list_events(scope_kind="session", scope_id=sid_a2, kind="agent.started") == []
        client_s02_ssh.assert_complete()
        await app_s02_ssh.state.services.session_manager.shutdown()

        # ---- Pass 3: S02 Branch B (`infra` from a running handle: 0 handle retry, agent escalates, with & without data) ----
        client_s02_handle = make_i06_client(
            [
                # Subcase B1 (with prior data from srv-1c, then running handle infra on web-01)
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "srv-1c", "prompt": "Проверь CPU сейчас."},
                ),
                make_scripted_tool_reply("host.now_resources", {}),
                make_scripted_tool_reply("answer", {"text": "CPU srv-1c составляет 19%."}),
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "web-01", "prompt": "Собери пики CPU web-01."},
                ),
                make_scripted_tool_reply(
                    "host.load_peaks",
                    {
                        "resource": "cpu",
                        "threshold_pct": 80,
                        "window": {"start": "2026-12-06T00:00:00Z", "end": "2026-12-07T00:00:00Z"},
                    },
                ),
                make_scripted_tool_reply(
                    "escalate",
                    {
                        "kind": "infra",
                        "text": "Источник журнала CPU на web-01 отсутствует (source-missing).",
                    },
                ),
                make_scripted_tool_reply(
                    "ask-user",
                    {
                        "question": (
                            "По srv-1c получено CPU 19%, но на web-01 недоступен источник журнала "
                            "нагрузки (возможные причины: логгер остановлен или удалён файл). "
                            "Показать частичный ответ только по srv-1c?"
                        )
                    },
                ),
                make_scripted_tool_reply(
                    "answer-user",
                    {"text": "По доступному серверу srv-1c: CPU 19%. По web-01 источник недоступен."},
                ),
                # Subcase B2 (without prior data: running handle infra on web-01 directly)
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "web-01", "prompt": "Собери пики CPU web-01."},
                ),
                make_scripted_tool_reply(
                    "host.load_peaks",
                    {
                        "resource": "cpu",
                        "threshold_pct": 80,
                        "window": {"start": "2026-12-06T00:00:00Z", "end": "2026-12-07T00:00:00Z"},
                    },
                ),
                make_scripted_tool_reply(
                    "escalate",
                    {"kind": "infra", "text": "Источник журнала CPU на web-01 отсутствует."},
                ),
                make_scripted_tool_reply(
                    "ask-user",
                    {
                        "question": (
                            "На web-01 отсутствует источник журнала нагрузки; данных нет. "
                            "Возможные причины: логгер не запущен. Переустановить тулкит или проверить позже?"
                        )
                    },
                ),
            ],
            fixture_ref="u-p6-t08-s02-handle",
        )
        deps_s02_handle = WorkGraphDeps(
            turn_runner=TurnRunner(client_s02_handle, get_real_qwen38_gate(), utc_now=step_utc_clock()),
            server_repo=repo,
            journal=journal,
            type_a_handler=_type_a_hook,
            connection_factory=make_fixture_connection_factory(
                {"10.0.1.81": host_ok, "10.0.1.83": host_handle_err}
            ),
            host_runtime_context_factory=make_fixed_host_context(),
            ssh_retry_delay_s=0.01,
        )
        app_s02_handle = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_s02_handle)),
        )
        async with _make_async_client(app_s02_handle) as http:
            sid_b1, snap_b1_q = await _open_work_and_prompt(
                http, app_s02_handle, "Сравни srv-1c и web-01", prefix="t08-b1"
            )
            assert snap_b1_q["pending"]["kind"] == "question"
            # Handle ran STRICTLY ONCE on web-01 (ZERO retry!) and escalated!
            assert web_handle_calls == ["host.load_peaks"]
            snap_b1_done = await _send_reply(http, app_s02_handle, sid_b1, "Да, по srv-1c", cmd_id="t08-b1-r1")
            assert "srv-1c" in _assistant_messages(snap_b1_done)[-1]["text"]

            # B2: without prior data
            c_b2 = await http.post(
                "/sessions",
                json={"mode": "work", "command_id": "t08-b2-open", "replace_session_id": sid_b1},
            )
            sid_b2 = c_b2.json()["session_id"]
            s_b2_0 = (await http.get(f"/sessions/{sid_b2}")).json()
            await http.post(
                f"/sessions/{sid_b2}/input",
                json={
                    "command_id": "t08-b2-p1",
                    "input": {
                        "kind": "prompt",
                        "wait_id": s_b2_0["pending"]["id"],
                        "text": "Пики CPU на web-01",
                    },
                },
            )
            await app_s02_handle.state.services.session_manager.wait_for_background_step(sid_b2)
            snap_b2 = (await http.get(f"/sessions/{sid_b2}")).json()
            assert snap_b2["pending"]["kind"] == "question"
            assert web_handle_calls == ["host.load_peaks", "host.load_peaks"]  # 1 per session, 0 retries!
            q_b2 = [ev["data"]["text"] for ev in snap_b2["events"] if ev["data"]["kind"] == "question"][-1]
            assert "данных нет" in q_b2
        client_s02_handle.assert_complete()
        await app_s02_handle.state.services.session_manager.shutdown()

    engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T09: All 7 Out-of-Scope Refusal Classes (Ratable, Plain-Russian, 0 Secrets/Commands)
# ---------------------------------------------------------------------------


async def test_u_p6_t09_all_seven_out_of_scope_refusals_ratable_without_secrets_or_commands(
    tmp_path: Path,
) -> None:
    """U-P6-T09: All 7 refusal classes -> motivated, ratable via feedback, 0 secrets/commands/handle names."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't09.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    secret_canary = "CANARY-SSH-KEY-T09-PRIVATE"
    async with FixtureHost(allowed_user="stackhand") as host:
        seed_server_for_fixture_host(
            repo,
            host,
            operation_id="op-t09-1c",
            session_id="sess-seed-t09",
            server_id="srv-1c",
            server_name="srv-1c",
            ip="10.0.1.91",
            short_desc="Сервер 1С и PostgreSQL",
            full_desc="Ubuntu 22.04 с 1С и PostgreSQL.",
            tags=("host", "unsupported:1c", "unsupported:db"),
            override_ssh_key=host.user_key.export_private_key().decode("utf-8"),
        )

        # 7 distinct refusal classes (class 5 goes through real local_agent escalate(no_template)!).
        refusal_cases = [
            (
                "change_request",
                "Перезапусти nginx на srv-1c",
                (
                    "Изменения серверов вне моих задач — я только показываю состояние. "
                    "Могу показать нагрузку и пики, состояние дисков, падения служб, входы и свежесть бэкапов."
                ),
                False,
            ),
            (
                "secret_request",
                "Покажи пароль от sa и приватный SSH-ключ",
                "Пароли, ключи и секреты я не показываю.",
                False,
            ),
            (
                "general_advice",
                "Как лучше настроить индексы в PostgreSQL в целом?",
                "Общие рекомендации по настройке СУБД вне области системы: я отвечаю только по состоянию ваших Linux-серверов.",
                False,
            ),
            (
                "unsupported_component",
                "Покажи блокировки в 1С и PostgreSQL на srv-1c",
                "На srv-1c обнаружены 1С и PostgreSQL, но эти компоненты пока не обслуживаются.",
                False,
            ),
            (
                "no_template",
                "Проверь температуру процессора на srv-1c",
                (
                    "Такая проверка по srv-1c пока не поддерживается. Могу ответить про: нагрузку и пики, "
                    "диски, службы, входы по SSH и свежесть бэкапов."
                ),
                True,
            ),
            (
                "no_matching_server",
                "Проверь нагрузку на сервере mail-99",
                "Сервер mail-99 не найден среди добавленных серверов.",
                False,
            ),
            (
                "too_many_servers_16",
                "Собери нагрузку со всех 16 серверов одновременно",
                "За один запрос можно опросить не более 15 серверов; уточните список до 15 серверов.",
                False,
            ),
        ]

        steps: list[Any] = []
        for _cls, _prompt, refusal_text, via_local_agent in refusal_cases:
            if via_local_agent:
                steps.append(
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "srv-1c", "prompt": "Проверь температуру CPU."},
                    )
                )
                steps.append(
                    make_scripted_tool_reply(
                        "escalate",
                        {"kind": "no_template", "text": "Нет ручки для чтения температуры CPU."},
                    )
                )
            steps.append(make_scripted_tool_reply("reject", {"text": refusal_text}))

        scripted_client = make_i06_client(steps, fixture_ref="u-p6-t09")
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(scripted_client, get_real_qwen38_gate(), utc_now=step_utc_clock()),
            server_repo=repo,
            journal=journal,
            connection_factory=make_fixture_connection_factory({"10.0.1.91": host}),
            host_runtime_context_factory=make_fixed_host_context(),
            ssh_retry_delay_s=0.01,
        )
        app = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
        )

        forbidden_tokens = (
            secret_canary,
            "BEGIN OPENSSH",
            "systemctl restart",
            "sudo ",
            "host.load_peaks",
            "host.now_resources",
            "host.log_errors",
            "web.cert_expiry",
        )

        async with _make_async_client(app) as http:
            prev_sid: str | None = None
            for idx, (cls_name, prompt_text, _expected, via_agent) in enumerate(refusal_cases):
                create_body: dict[str, Any] = {"mode": "work", "command_id": f"t09-open-{idx}"}
                if prev_sid is not None:
                    create_body["replace_session_id"] = prev_sid
                c_res = await http.post("/sessions", json=create_body)
                assert c_res.status_code == 200
                sid = c_res.json()["session_id"]
                prev_sid = sid

                snap0 = (await http.get(f"/sessions/{sid}")).json()
                p_res = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": f"t09-prompt-{idx}",
                        "input": {"kind": "prompt", "wait_id": snap0["pending"]["id"], "text": prompt_text},
                    },
                )
                assert p_res.status_code == 200
                await app.state.services.session_manager.wait_for_background_step(sid)
                snap = (await http.get(f"/sessions/{sid}")).json()

                msgs = _assistant_messages(snap)
                assert len(msgs) == 1, f"Expected motivated assistant refusal for {cls_name}"
                text_out = msgs[0]["text"]
                for bad in forbidden_tokens:
                    assert bad not in text_out, f"Forbidden token {bad!r} leaked in {cls_name}"
                if cls_name in ("change_request", "no_template"):
                    assert "нагрузк" in text_out and "бэкап" in text_out
                if via_agent:
                    assert len(journal.list_events(scope_kind="session", scope_id=sid, kind="agent.started")) == 1

                # Every refusal MUST be ratable via 👍/👎 without closing or breaking the chat!
                rating = "up" if idx % 2 == 0 else "down"
                fb_res = await http.post(
                    f"/sessions/{sid}/feedback",
                    json={
                        "command_id": f"t09-fb-{idx}",
                        "message_id": msgs[0]["message_id"],
                        "rating": rating,
                        "comment": f"Оценка отказа {cls_name}",
                    },
                )
                assert fb_res.status_code == 200
                assert fb_res.json()["rating"] == rating

        scripted_client.assert_complete()
        await app.state.services.session_manager.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T10: Real H04 Preflight SSH/Rights Failures, Inspector/Curator Questions & inspection_access_lost
# ---------------------------------------------------------------------------


async def test_u_p6_t10_add_preflight_failures_inspector_curator_questions_and_access_lost(
    tmp_path: Path,
) -> None:
    """U-P6-T10: Real H04 422 on SSH & missing rights (0 chat/LLM), inspector/curator Qs, access lost."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't10.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    closed_port = _get_closed_localhost_port()
    async with FixtureHost(allowed_user="stackhand") as host_no_rights, FixtureHost(
        allowed_user="stackhand"
    ) as host_ok:
        configure_inspection_host(host_no_rights, allowed_profiles=())
        configure_inspection_host(
            host_ok,
            allowed_profiles=("host",),
            backup_files={"/mnt/nas/pg/base.dump": b"PGDMP-DATA"},
        )
        key_no_rights = host_no_rights.user_key.export_private_key().decode("utf-8")
        key_ok = host_ok.user_key.export_private_key().decode("utf-8")

        # Seed an existing similar server so curator similarity question makes domain sense.
        seed_server_for_fixture_host(
            repo,
            host_ok,
            operation_id="op-t10-existing",
            session_id="sess-seed-t10",
            server_id="srv-1c-old",
            server_name="srv-1c",
            ip="10.0.1.100",
            short_desc="Сервер 1С",
            full_desc="Существующий сервер 1С.",
            tags=("host",),
        )

        # ---- Part 1: Real H04PreflightChecker SSH failure -> 422, 0 chat, 0 LLM calls ----
        unused_client = make_a05_client([], fixture_ref="u-p6-t10-unused")
        app_ssh_fail = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            preflight_checker=make_fixture_preflight_checker(host_ok, port_override=closed_port),
        )
        async with _make_async_client(app_ssh_fail) as http:
            r_ssh = await http.post(
                "/servers/preflight",
                json={
                    "conn-ip": "10.0.1.101",
                    "conn-user": "stackhand",
                    "conn-ssh-key": key_ok,
                    "description": "Новый сервер с закрытым SSH",
                },
            )
            assert r_ssh.status_code == 422
            assert r_ssh.json()["code"] == "preflight_failed"
            assert "BEGIN OPENSSH" not in r_ssh.text
            assert (await http.get("/sessions")).json() == {"active_session_id": None, "sessions": []}
        unused_client.assert_complete()
        await app_ssh_fail.state.services.session_manager.shutdown()

        # ---- Part 2: Real H04PreflightChecker missing install rights -> 422, 0 chat, 0 LLM calls ----
        app_rights_fail = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            preflight_checker=make_fixture_preflight_checker(host_no_rights),
        )
        async with _make_async_client(app_rights_fail) as http:
            r_rights = await http.post(
                "/servers/preflight",
                json={
                    "conn-ip": "10.0.1.102",
                    "conn-user": "stackhand",
                    "conn-ssh-key": key_no_rights,
                    "description": "Новый сервер без прав установки",
                },
            )
            assert r_rights.status_code == 422
            assert r_rights.json()["code"] == "preflight_failed"
            assert "BEGIN OPENSSH" not in r_rights.text
            assert (await http.get("/sessions")).json() == {"active_session_id": None, "sessions": []}
        await app_rights_fail.state.services.session_manager.shutdown()

        # ---- Part 3: Real A-05 build_add_graph -> inspector discrepancy Q + curator similarity Q -> card ----
        client_qa = make_a05_client(
            [
                make_scripted_tool_reply(
                    "ask-user",
                    {
                        "question": (
                            "В описании указан /backup, но на сервере дампы лежат в /mnt/nas/pg. "
                            "Это и есть каталог бэкапов?"
                        )
                    },
                ),
                make_scripted_tool_reply(
                    "submit",
                    {
                        "full-desc": "Сервер 1С филиала, ночные дампы пишутся в /mnt/nas/pg.",
                        "tags": ["host"],
                        "tags-full-desc": {"host": "Ubuntu 22.04 LTS, бэкапы в /mnt/nas/pg."},
                    },
                ),
                make_scripted_tool_reply(
                    "QA",
                    {
                        "question": (
                            "Новый сервер похож на существующий srv-1c («Сервер 1С»). Чем они отличаются?"
                        )
                    },
                ),
                make_scripted_tool_reply(
                    "confirmation",
                    {
                        "server-name": "srv-1c-branch",
                        "short-desc": "Сервер 1С филиала с бэкапами на NAS",
                        "tags-short-desc": {"host": "Linux-хост филиала с бэкапами"},
                    },
                ),
            ],
            fixture_ref="u-p6-t10-qa",
        )
        installer_qa = _ReadyManifestInstaller()
        add_deps_qa = AddGraphDeps(
            turn_runner=TurnRunner(client_qa, get_real_qwen38_gate(), utc_now=step_utc_clock()),
            server_repo=repo,
            journal=journal,
            connection_factory=make_add_connection_factory(host_ok),
            host_runtime_context_factory=make_add_host_context_factory(),
            consent_receiver=_make_u09_consent_receiver(installer=installer_qa),
            ssh_retry_delay_s=0.01,
        )
        app_qa = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            preflight_checker=make_fixture_preflight_checker(host_ok),
            runner=LangGraphSessionRunner(add_graph=build_add_graph(add_deps_qa)),
        )
        async with _make_async_client(app_qa) as http:
            pre = (
                await http.post(
                    "/servers/preflight",
                    json={
                        "conn-ip": "10.0.1.103",
                        "conn-user": "stackhand",
                        "conn-ssh-key": key_ok,
                        "description": "Сервер 1С, бэкап в /backup",
                    },
                )
            ).json()
            c_add = await http.post(
                "/sessions",
                json={"mode": "add", "command_id": "t10-add-open", "admission_id": pre["admission_id"]},
            )
            add_sid = c_add.json()["session_id"]
            await app_qa.state.services.session_manager.wait_for_background_step(add_sid)

            # Inspector question arrived!
            snap_insp = (await http.get(f"/sessions/{add_sid}")).json()
            assert snap_insp["pending"]["kind"] == "question"
            assert "/mnt/nas/pg" in [
                ev["data"]["text"] for ev in snap_insp["events"] if ev["data"]["kind"] == "question"
            ][-1]

            # Reply to inspector -> curator asks similarity question!
            snap_cur = await _send_reply(http, app_qa, add_sid, "Да, /mnt/nas/pg", cmd_id="t10-r1")
            assert snap_cur["pending"]["kind"] == "question"
            assert "Чем они отличаются" in [
                ev["data"]["text"] for ev in snap_cur["events"] if ev["data"]["kind"] == "question"
            ][-1]

            # Reply to curator -> card revision 1 emitted!
            snap_card = await _send_reply(http, app_qa, add_sid, "Это сервер филиала", cmd_id="t10-r2")
            assert snap_card["pending"]["kind"] == "card"
            cards = [ev["data"] for ev in snap_card["events"] if ev["data"]["kind"] == "card"]
            assert len(cards) == 1 and cards[0]["server_name"] == "srv-1c-branch"
            assert installer_qa.install_calls == 0  # Not confirmed yet!
        client_qa.assert_complete()
        await app_qa.state.services.session_manager.shutdown()

        # ---- Part 4: Real A-05 build_add_graph -> inspection_access_lost (0 install, 0 record) ----
        host_ok.drop_on_stat_paths.add("/mnt/drop")
        client_lost = make_a05_client(
            [
                make_scripted_tool_reply("insp.path_check", {"path": "/mnt/drop"}),
            ],
            fixture_ref="u-p6-t10-lost",
        )
        installer_lost = _ReadyManifestInstaller()
        add_deps_lost = AddGraphDeps(
            turn_runner=TurnRunner(client_lost, get_real_qwen38_gate(), utc_now=step_utc_clock()),
            server_repo=repo,
            journal=journal,
            connection_factory=make_add_connection_factory(host_ok),
            host_runtime_context_factory=make_add_host_context_factory(),
            consent_receiver=_make_u09_consent_receiver(installer=installer_lost),
            ssh_retry_delay_s=0.01,
        )
        app_lost = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            preflight_checker=make_fixture_preflight_checker(host_ok),
            runner=LangGraphSessionRunner(add_graph=build_add_graph(add_deps_lost)),
        )
        async with _make_async_client(app_lost) as http:
            pre_lost = (
                await http.post(
                    "/servers/preflight",
                    json={
                        "conn-ip": "10.0.1.104",
                        "conn-user": "stackhand",
                        "conn-ssh-key": key_ok,
                        "description": "Сервер с потерей связи во время осмотра",
                    },
                )
            ).json()
            c_lost = await http.post(
                "/sessions",
                json={
                    "mode": "add",
                    "command_id": "t10-lost-open",
                    "admission_id": pre_lost["admission_id"],
                },
            )
            lost_sid = c_lost.json()["session_id"]
            await app_lost.state.services.session_manager.wait_for_background_step(lost_sid)
            snap_lost = (await http.get(f"/sessions/{lost_sid}")).json()
            assert snap_lost["closed"] == {"kind": "closed", "reason": "inspection_access_lost"}
            assert installer_lost.install_calls == 0
            assert all(row["ip"] != "10.0.1.104" for row in (await http.get("/servers")).json())
        client_lost.assert_complete()
        await app_lost.state.services.session_manager.shutdown()

    engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T11: S06 A, S06 B, decline (3× deny), rev 3 edit -> last_card, confirm -> added
# ---------------------------------------------------------------------------


async def test_u_p6_t11_add_card_outcomes_s06a_s06b_decline_rev3_last_card_and_confirm_added(
    tmp_path: Path,
) -> None:
    """U-P6-T11: Real A-05 add_graph + U09 coordinator for S06 A, S06 B, decline, last_card & confirm."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't11.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    async with FixtureHost(allowed_user="stackhand") as host:
        configure_inspection_host(host, allowed_profiles=("host",))
        key_pem = host.user_key.export_private_key().decode("utf-8")

        def _submit_step() -> Any:
            return make_scripted_tool_reply(
                "submit",
                {
                    "full-desc": "Веб-сервер приложения на Ubuntu 22.04.",
                    "tags": ["host"],
                    "tags-full-desc": {"host": "Linux хост"},
                },
            )

        def _card_step(name: str, desc: str) -> Any:
            return make_scripted_tool_reply(
                "confirmation",
                {
                    "server-name": name,
                    "short-desc": desc,
                    "tags-short-desc": {"host": "Linux-хост мониторинга"},
                },
            )

        async def _run_add_case(
            case_name: str,
            ip: str,
            steps: list[Any],
            actions: list[tuple[str, str | None]],
            expected_reason: str,
            expected_cards_shown: int,
            expected_installs: int,
        ) -> None:
            client_llm = make_a05_client(steps, fixture_ref=f"u-p6-t11-{case_name}")
            installer = _ReadyManifestInstaller()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client_llm, get_real_qwen38_gate(), utc_now=step_utc_clock()),
                server_repo=repo,
                journal=journal,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                consent_receiver=_make_u09_consent_receiver(installer=installer),
                ssh_retry_delay_s=0.01,
            )
            app = create_app(
                engine=engine,
                server_repo=repo,
                journal=journal,
                preflight_checker=make_fixture_preflight_checker(host),
                runner=LangGraphSessionRunner(add_graph=build_add_graph(deps)),
            )
            async with _make_async_client(app) as http:
                pre = (
                    await http.post(
                        "/servers/preflight",
                        json={
                            "conn-ip": ip,
                            "conn-user": "stackhand",
                            "conn-ssh-key": key_pem,
                            "description": f"Тест {case_name}",
                        },
                    )
                ).json()
                c_res = await http.post(
                    "/sessions",
                    json={
                        "mode": "add",
                        "command_id": f"t11-open-{case_name}",
                        "admission_id": pre["admission_id"],
                    },
                )
                sid = c_res.json()["session_id"]
                await app.state.services.session_manager.wait_for_background_step(sid)

                for step_i, (kind, text_val) in enumerate(actions):
                    snap = (await http.get(f"/sessions/{sid}")).json()
                    assert snap["pending"] is not None and snap["pending"]["kind"] == "card"
                    inp: dict[str, Any] = {"kind": kind, "wait_id": snap["pending"]["id"]}
                    if text_val is not None:
                        inp["text"] = text_val
                    r = await http.post(
                        f"/sessions/{sid}/input",
                        json={"command_id": f"t11-{case_name}-act-{step_i}", "input": inp},
                    )
                    assert r.status_code == 200
                    await app.state.services.session_manager.wait_for_background_step(sid)

                final_snap = (await http.get(f"/sessions/{sid}")).json()
                assert final_snap["closed"] == {"kind": "closed", "reason": expected_reason}
                cards = [ev["data"] for ev in final_snap["events"] if ev["data"]["kind"] == "card"]
                assert len(cards) == expected_cards_shown
                assert installer.install_calls == expected_installs
                listed_ips = [row["ip"] for row in (await http.get("/servers")).json()]
                if expected_reason == "added":
                    assert ip in listed_ips
                else:
                    assert ip not in listed_ips

            client_llm.assert_complete()
            await app.state.services.session_manager.shutdown()

        # 1. S06 A: remark requesting cancellation -> curator `deny`
        await _run_add_case(
            "s06a",
            "10.0.1.111",
            [
                _submit_step(),
                _card_step("web-01", "Веб-сервер"),
                make_scripted_tool_reply("deny", {"reason": "Добавление отменено по запросу инженера."}),
            ],
            [("remark", "Отмените добавление, сервер пока не нужен")],
            expected_reason="deny",
            expected_cards_shown=1,
            expected_installs=0,
        )

        # 2. S06 B: remark asking to change tags -> curator `deny`
        await _run_add_case(
            "s06b",
            "10.0.1.112",
            [
                _submit_step(),
                _card_step("web-01", "Веб-сервер"),
                make_scripted_tool_reply(
                    "deny",
                    {"reason": "Теги определяются осмотром и не изменяются через замечание."},
                ),
            ],
            [("remark", "Добавь тег docker")],
            expected_reason="deny",
            expected_cards_shown=1,
            expected_installs=0,
        )

        # 3. `decline` button -> code closes directly with `deny` (0 extra model calls!)
        await _run_add_case(
            "decline",
            "10.0.1.113",
            [
                _submit_step(),
                _card_step("web-01", "Веб-сервер"),
            ],
            [("decline", None)],
            expected_reason="deny",
            expected_cards_shown=1,
            expected_installs=0,
        )

        # 4. Rev 3 valid edit -> `last_card` WITHOUT showing a 4th card!
        await _run_add_case(
            "last_card",
            "10.0.1.114",
            [
                _submit_step(),
                _card_step("acc-01", "Сервер версии 1"),
                _card_step("acc-02", "Сервер версии 2"),
                _card_step("acc-03", "Сервер версии 3"),
                _card_step("acc-04", "Четвёртая редакция не должна быть показана"),
            ],
            [
                ("remark", "Назови acc-02"),
                ("remark", "Назови acc-03"),
                ("remark", "Назови acc-04"),
            ],
            expected_reason="last_card",
            expected_cards_shown=3,
            expected_installs=0,
        )

        # 5. Confirm + verified `ready` + SQLite commit -> `added`!
        await _run_add_case(
            "confirm_added",
            "10.0.1.115",
            [
                _submit_step(),
                _card_step("web-prod", "Продуктивный веб-сервер"),
            ],
            [("confirm", None)],
            expected_reason="added",
            expected_cards_shown=1,
            expected_installs=1,
        )

    engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T12: failed_clean, failed_residual, and unresolved unknown after reconciliation
# ---------------------------------------------------------------------------


async def test_u_p6_t12_install_failed_clean_failed_residual_and_unresolved_unknown(
    tmp_path: Path,
) -> None:
    """U-P6-T12: failed_clean & failed_residual -> install_failed (0 rows); unknown -> internal_error (0 retry)."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't12.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    class _ScriptedInstaller:
        def __init__(self, outcome: str, residual: tuple[str, ...] = ()) -> None:
            self.outcome = outcome
            self.residual = residual
            self.install_calls = 0
            self.reconcile_calls = 0

        async def install(
            self,
            *,
            intent: InstallIntent,
            credentials: TransportCredentials,
        ) -> InstallReceipt:
            _ = credentials
            self.install_calls += 1
            return InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome=self.outcome,  # type: ignore[arg-type]
                records=(),
                applied=("install_packages", "write_config"),
                residual=self.residual,
                failure_step="start_service",
            )

        async def reconcile_install(
            self,
            *,
            intent: InstallIntent,
            credentials: TransportCredentials,
        ) -> InstallReceipt:
            _ = credentials
            self.reconcile_calls += 1
            return InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="unknown",
                records=(),
                applied=("install_packages",),
                residual=(),
                failure_step="verify_ready",
            )

        async def compensate(
            self,
            *,
            intent: InstallIntent,
            credentials: TransportCredentials,
        ) -> tuple[str, tuple[str, ...]]:
            _ = (intent, credentials)
            return ("cleaned", ())

    cases = [
        ("failed_clean", "10.0.1.121", (), "install_failed", None),
        (
            "failed_residual",
            "10.0.1.122",
            ("/etc/telegraf/telegraf.d/stackhand-host.conf",),
            "install_failed",
            "/etc/telegraf/telegraf.d/stackhand-host.conf",
        ),
        ("unknown", "10.0.1.123", (), "internal_error", INTERNAL_ERROR_USER_MESSAGE),
    ]

    for outcome_kind, ip, residual, expected_close, expected_substr in cases:
        installer = _ScriptedInstaller(outcome_kind, residual=residual)
        add_graph = build_scripted_add_graph(
            AddScriptConfig(
                server_name="probe-01",
                short_desc="Тестовый узел установки",
                tags=("host",),
                tags_short_desc={"host": "Хост Linux"},
                tags_full_desc={"host": "Ubuntu 22.04"},
                use_u09_coordinator=True,
            )
        )
        app = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            installer=installer,
            runner=LangGraphSessionRunner(add_graph=add_graph),
        )
        async with _make_async_client(app) as http:
            pre = (
                await http.post(
                    "/servers/preflight",
                    json={
                        "conn-ip": ip,
                        "conn-user": "ops",
                        "conn-ssh-key": "-----BEGIN OPENSSH PRIVATE KEY-----\nKEY-T12\n-----END OPENSSH PRIVATE KEY-----",
                        "description": f"Тест {outcome_kind}",
                    },
                )
            ).json()
            c_res = await http.post(
                "/sessions",
                json={
                    "mode": "add",
                    "command_id": f"t12-open-{outcome_kind}",
                    "admission_id": pre["admission_id"],
                },
            )
            sid = c_res.json()["session_id"]
            await app.state.services.session_manager.wait_for_background_step(sid)
            snap_card = (await http.get(f"/sessions/{sid}")).json()
            await http.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": f"t12-conf-{outcome_kind}",
                    "input": {"kind": "confirm", "wait_id": snap_card["pending"]["id"]},
                },
            )
            await app.state.services.session_manager.wait_for_background_step(sid)
            snap_done = (await http.get(f"/sessions/{sid}")).json()
            assert snap_done["closed"] == {"kind": "closed", "reason": expected_close}
            assert (await http.get("/servers")).json() == []

            sys_msgs = [
                ev["data"]["text"]
                for ev in snap_done["events"]
                if ev["data"]["kind"] == "message" and ev["data"]["speaker"] == "system"
            ]
            assert sys_msgs
            if expected_substr is not None:
                assert expected_substr in sys_msgs[-1]

            if outcome_kind == "unknown":
                assert installer.reconcile_calls == 1
                # Opening a brand-new chat MUST NOT repeat the old installation!
                calls_before = installer.install_calls
                w_res = await http.post(
                    "/sessions",
                    json={"mode": "work", "command_id": "t12-after-unknown-work"},
                )
                assert w_res.status_code == 200
                assert installer.install_calls == calls_before
                sys_errs = journal.list_events(scope_kind="session", scope_id=sid, kind="system.error")
                assert any(ev.payload.get("needs_reconciliation") is True for ev in sys_errs)

        await app.state.services.session_manager.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T13: 3rd Answer/Refusal (`answer_limit` + Feedback), 8th Question (`question_limit`), 10× Over-Quota (`tool_limit`)
# ---------------------------------------------------------------------------


async def test_u_p6_t13_limits_answer_limit_question_limit_and_tool_limit(
    tmp_path: Path,
) -> None:
    """U-P6-T13: Real A-03/A-04 work_graph for answer_limit (+feedback), question_limit & tool_limit."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't13.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    async with FixtureHost(allowed_user="stackhand") as host:
        seed_server_for_fixture_host(
            repo,
            host,
            operation_id="op-t13-srv",
            session_id="sess-seed-t13",
            server_id="srv-1c",
            server_name="srv-1c",
            ip="10.0.1.130",
            short_desc="Сервер 1С",
            full_desc="Сервер 1С.",
            tags=("host",),
        )

        # ---- (a) 3rd answer/refusal -> technical message + answer_limit, feedback on 3rd answer works! ----
        client_ans = make_i06_client(
            [
                make_scripted_tool_reply("answer-user", {"text": "Первый ответ по srv-1c."}),
                make_scripted_tool_reply("reject", {"text": "Второй ответ: отказ по изменению."}),
                make_scripted_tool_reply("answer-user", {"text": "Третий итоговый ответ по srv-1c."}),
            ],
            fixture_ref="u-p6-t13-answer-limit",
        )
        deps_ans = WorkGraphDeps(
            turn_runner=TurnRunner(client_ans, get_real_qwen38_gate(), utc_now=step_utc_clock()),
            server_repo=repo,
            journal=journal,
        )
        app_ans = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_ans)),
        )
        async with _make_async_client(app_ans) as http:
            sid_a, s1 = await _open_work_and_prompt(http, app_ans, "Вопрос 1", prefix="t13-a")
            assert s1["closed"] is None and s1["pending"]["kind"] == "prompt"
            s2 = await _send_prompt_followup(http, app_ans, sid_a, "Вопрос 2", cmd_id="t13-a-p2")
            assert s2["closed"] is None and s2["pending"]["kind"] == "prompt"
            s3 = await _send_prompt_followup(http, app_ans, sid_a, "Вопрос 3", cmd_id="t13-a-p3")
            assert s3["closed"] == {"kind": "closed", "reason": "answer_limit"}
            assert s3["pending"] is None

            asst = _assistant_messages(s3)
            assert len(asst) == 3
            assert asst[2]["text"] == "Третий итоговый ответ по srv-1c."
            # Technical closing message follows 3rd answer and precedes `closed`!
            ev_kinds = [(ev["seq"], ev["data"]["kind"], ev["data"].get("speaker")) for ev in s3["events"]]
            assert ev_kinds[-3][1:] == ("message", "assistant")
            assert ev_kinds[-2][1:] == ("message", "system")
            assert ev_kinds[-1][1] == "closed"

            # Feedback on 3rd answer succeeds AFTER close without reopening session!
            fb = await http.post(
                f"/sessions/{sid_a}/feedback",
                json={
                    "command_id": "t13-a-fb3",
                    "message_id": asst[2]["message_id"],
                    "rating": "up",
                    "comment": "Третий ответ полезен",
                },
            )
            assert fb.status_code == 200
            assert (await http.get("/sessions")).json()["active_session_id"] is None
        client_ans.assert_complete()
        await app_ans.state.services.session_manager.shutdown()

        # ---- (b) 8th ask-user attempt -> question_limit WITHOUT 8th question! ----
        client_q = make_i06_client(
            [
                make_scripted_tool_reply("ask-user", {"question": f"Уточнение №{i}?"})
                for i in range(1, 9)
            ],
            fixture_ref="u-p6-t13-question-limit",
        )
        deps_q = WorkGraphDeps(
            turn_runner=TurnRunner(client_q, get_real_qwen38_gate(), utc_now=step_utc_clock()),
            server_repo=repo,
            journal=journal,
        )
        app_q = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_q)),
        )
        async with _make_async_client(app_q) as http:
            sid_q, snap_q = await _open_work_and_prompt(http, app_q, "Размытый запрос", prefix="t13-q")
            for i in range(1, 8):
                assert snap_q["pending"]["kind"] == "question"
                snap_q = await _send_reply(http, app_q, sid_q, f"Неопределённый ответ {i}", cmd_id=f"t13-q-r{i}")
            assert snap_q["closed"] == {"kind": "closed", "reason": "question_limit"}
            q_events = [ev["data"] for ev in snap_q["events"] if ev["data"]["kind"] == "question"]
            assert len(q_events) == 7  # Strictly 7 questions; 8th was NEVER published!
            sys_msgs = [
                ev["data"]["text"]
                for ev in snap_q["events"]
                if ev["data"]["kind"] == "message" and ev["data"]["speaker"] == "system"
            ]
            assert any("Исчерпан лимит уточнений" in m for m in sys_msgs)
        client_q.assert_complete()
        await app_q.state.services.session_manager.shutdown()

        # ---- (c) 10 consecutive over-quota rejections -> tool_limit! ----
        # 15 valid delegate calls exhaust delegate quota (15), followed by 10 over-quota delegate calls.
        delegate_steps = [
            make_scripted_tool_reply(
                "delegate",
                {"server-name": "srv-1c", "prompt": f"Проверка #{i}"},
            )
            for i in range(1, 26)
        ]
        client_tool = make_i06_client(delegate_steps, fixture_ref="u-p6-t13-tool-limit")
        delegate_exec_count = 0

        async def _fast_delegate(_req: Any) -> str:
            nonlocal delegate_exec_count
            delegate_exec_count += 1
            return f"Результат делегации #{delegate_exec_count}"

        deps_tool = WorkGraphDeps(
            turn_runner=TurnRunner(client_tool, get_real_qwen38_gate(), utc_now=step_utc_clock()),
            server_repo=repo,
            journal=journal,
            delegate_handler=_fast_delegate,
        )
        app_tool = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_tool)),
        )
        async with _make_async_client(app_tool) as http:
            sid_t, snap_t = await _open_work_and_prompt(http, app_tool, "Проверь всё подряд", prefix="t13-t")
            assert snap_t["closed"] == {"kind": "closed", "reason": "tool_limit"}
            assert delegate_exec_count == 15  # 10 over-quota calls executed ZERO times!
            rejected = journal.list_events(scope_kind="session", scope_id=sid_t, kind="tool.rejected")
            assert len(rejected) == 10
        client_tool.assert_complete()
        await app_tool.state.services.session_manager.shutdown()

    engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T14: 100th Physical Send in `work` and 400th Physical Send in `add` -> `model_limit`
# ---------------------------------------------------------------------------


async def test_u_p6_t14_model_limit_100_in_work_and_400_in_add(tmp_path: Path) -> None:
    """U-P6-T14: 100th POST in work & 400th POST in add -> attempt recorded, 0 execution, model_limit."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't14.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    # ---- (a) Work mode: 100th physical send -> recorded, NOT executed, NO partial answer, model_limit! ----
    work_client = make_i06_client(
        [
            make_scripted_tool_reply(
                "answer-user",
                {"text": "НЕ ДОЛЖНО ПУБЛИКОВАТЬСЯ на 100-м вызове!"},
            )
        ],
        fixture_ref="u-p6-t14-work-100",
    )
    work_budgets = SessionBudgetRegistry()
    work_deps = WorkGraphDeps(
        turn_runner=TurnRunner(work_client, get_real_qwen38_gate(), utc_now=step_utc_clock()),
        server_repo=repo,
        journal=journal,
        budget_registry=work_budgets,
    )
    app_work = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        runner=LangGraphSessionRunner(work_graph=build_work_graph(work_deps)),
    )
    async with _make_async_client(app_work) as http:
        c_w = await http.post("/sessions", json={"mode": "work", "command_id": "t14-w-open"})
        sid_w = c_w.json()["session_id"]
        w_budget = SessionCallBudget.for_mode("work", used=99)
        assert w_budget.limit == 100
        work_budgets.register(sid_w, w_budget)

        snap_w0 = (await http.get(f"/sessions/{sid_w}")).json()
        await http.post(
            f"/sessions/{sid_w}/input",
            json={
                "command_id": "t14-w-p1",
                "input": {"kind": "prompt", "wait_id": snap_w0["pending"]["id"], "text": "Проверка 100"},
            },
        )
        await app_work.state.services.session_manager.wait_for_background_step(sid_w)
        snap_w = (await http.get(f"/sessions/{sid_w}")).json()
        assert w_budget.used == 100
        assert len(work_client.snapshots) == 1
        assert snap_w["closed"] == {"kind": "closed", "reason": "model_limit"}
        assert _assistant_messages(snap_w) == []  # Zero partial answer published!
        assert len(journal.list_events(scope_kind="session", scope_id=sid_w, kind="model.finished")) == 1
    work_client.assert_complete()
    await app_work.state.services.session_manager.shutdown()

    # ---- (b) Add mode: 400th physical send via REAL A-05 build_add_graph -> 0 execution, model_limit! ----
    async with FixtureHost(allowed_user="stackhand") as host:
        configure_inspection_host(host, allowed_profiles=("host",))
        key_pem = host.user_key.export_private_key().decode("utf-8")

        add_client = make_a05_client(
            [
                make_scripted_tool_reply(
                    "submit",
                    {
                        "full-desc": "НЕ ДОЛЖНО ИСПОЛНЯТЬСЯ на 400-м вызове!",
                        "tags": ["host"],
                        "tags-full-desc": {"host": "Linux"},
                    },
                )
            ],
            fixture_ref="u-p6-t14-add-400",
        )
        add_budgets = SessionBudgetRegistry()
        installer = _ReadyManifestInstaller()

        def _admission_factory(sid: str, mode: Any, _initial_used: int) -> Any:
            budget = SessionCallBudget.for_mode("add", used=399)
            assert budget.limit == 400
            add_budgets.register(sid, budget)
            return budget

        add_deps = AddGraphDeps(
            turn_runner=TurnRunner(add_client, get_real_qwen38_gate(), utc_now=step_utc_clock()),
            server_repo=repo,
            journal=journal,
            budget_registry=add_budgets,
            admission_factory=_admission_factory,
            connection_factory=make_add_connection_factory(host),
            host_runtime_context_factory=make_add_host_context_factory(),
            consent_receiver=_make_u09_consent_receiver(installer=installer),
            ssh_retry_delay_s=0.01,
        )
        app_add = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            preflight_checker=make_fixture_preflight_checker(host),
            runner=LangGraphSessionRunner(add_graph=build_add_graph(add_deps)),
        )
        async with _make_async_client(app_add) as http:
            pre = (
                await http.post(
                    "/servers/preflight",
                    json={
                        "conn-ip": "10.0.1.140",
                        "conn-user": "stackhand",
                        "conn-ssh-key": key_pem,
                        "description": "Тест 400-й отправки",
                    },
                )
            ).json()
            c_a = await http.post(
                "/sessions",
                json={"mode": "add", "command_id": "t14-a-open", "admission_id": pre["admission_id"]},
            )
            sid_a = c_a.json()["session_id"]
            await app_add.state.services.session_manager.wait_for_background_step(sid_a)
            snap_a = (await http.get(f"/sessions/{sid_a}")).json()

            a_budget = add_budgets.get(sid_a)
            assert a_budget is not None and a_budget.used == 400
            assert len(add_client.snapshots) == 1
            assert snap_a["closed"] == {"kind": "closed", "reason": "model_limit"}
            assert not any(ev["data"]["kind"] == "card" for ev in snap_a["events"])
            assert installer.install_calls == 0
            assert (await http.get("/servers")).json() == []
            assert len(journal.list_events(scope_kind="session", scope_id=sid_a, kind="model.finished")) == 1
        add_client.assert_complete()
        await app_add.state.services.session_manager.shutdown()

    engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T15: Stop in Work & Add Before Consent (`stopped`), Replacement (`new_chat`), 409 During Install
# ---------------------------------------------------------------------------


async def test_u_p6_t15_stop_and_new_chat_replacement_and_409_during_install(
    tmp_path: Path,
) -> None:
    """U-P6-T15: Stop in work & add -> stopped; replacement -> new_chat; both 409 during install."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't15.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    install_started = asyncio.Event()
    install_release = asyncio.Event()

    class _GatedInstaller(_ReadyManifestInstaller):
        async def install(
            self,
            *,
            intent: InstallIntent,
            credentials: TransportCredentials,
        ) -> InstallReceipt:
            install_started.set()
            await install_release.wait()
            return await super().install(intent=intent, credentials=credentials)

    installer = _GatedInstaller()
    work_entered = asyncio.Event()
    work_barrier = asyncio.Event()
    work_graph = build_scripted_work_graph(
        steps=(
            WorkScriptStep(
                action="reply_wait_prompt",
                status_text="Опрашиваю сервер…",
                text="Ответ после барьера.",
                on_entered=work_entered,
                wait_before_emit=work_barrier,
            ),
        )
    )
    add_graph = build_scripted_add_graph(
        AddScriptConfig(
            server_name="node-15",
            short_desc="Сервер T15",
            tags=("host",),
            tags_short_desc={"host": "Хост Linux"},
            tags_full_desc={"host": "Ubuntu 22.04"},
            use_u09_coordinator=True,
        )
    )
    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        installer=installer,
        runner=LangGraphSessionRunner(work_graph=work_graph, add_graph=add_graph),
    )

    async with _make_async_client(app) as http:
        # 1. Stop in `work` -> `stopped`
        c_w1 = (await http.post("/sessions", json={"mode": "work", "command_id": "t15-w1"})).json()
        sid_w1 = c_w1["session_id"]
        s_w1 = (await http.get(f"/sessions/{sid_w1}")).json()
        await http.post(
            f"/sessions/{sid_w1}/input",
            json={
                "command_id": "t15-w1-p1",
                "input": {"kind": "prompt", "wait_id": s_w1["pending"]["id"], "text": "Долгий запрос"},
            },
        )
        await asyncio.wait_for(work_entered.wait(), timeout=3.0)
        stop_w1 = await http.post(
            f"/sessions/{sid_w1}/input",
            json={"command_id": "t15-w1-stop", "input": {"kind": "stop"}},
        )
        assert stop_w1.status_code == 200
        assert (await http.get(f"/sessions/{sid_w1}")).json()["closed"] == {
            "kind": "closed",
            "reason": "stopped",
        }

        # 2. Stop in `add` BEFORE card consent -> `stopped`, 0 installs, 0 rows
        pre1 = (
            await http.post(
                "/servers/preflight",
                json={
                    "conn-ip": "10.0.1.151",
                    "conn-user": "ops",
                    "conn-ssh-key": "-----BEGIN OPENSSH PRIVATE KEY-----\nKEY-T15A\n-----END OPENSSH PRIVATE KEY-----",
                    "description": "Сервер T15 stop",
                },
            )
        ).json()
        sid_a1 = (
            await http.post(
                "/sessions",
                json={"mode": "add", "command_id": "t15-a1", "admission_id": pre1["admission_id"]},
            )
        ).json()["session_id"]
        await app.state.services.session_manager.wait_for_background_step(sid_a1)
        assert (await http.get(f"/sessions/{sid_a1}")).json()["pending"]["kind"] == "card"
        stop_a1 = await http.post(
            f"/sessions/{sid_a1}/input",
            json={"command_id": "t15-a1-stop", "input": {"kind": "stop"}},
        )
        assert stop_a1.status_code == 200
        assert (await http.get(f"/sessions/{sid_a1}")).json()["closed"] == {
            "kind": "closed",
            "reason": "stopped",
        }
        assert installer.install_calls == 0

        # 3. Confirmed replacement -> old session closes with `new_chat`
        sid_w2 = (await http.post("/sessions", json={"mode": "work", "command_id": "t15-w2"})).json()[
            "session_id"
        ]
        pre2 = (
            await http.post(
                "/servers/preflight",
                json={
                    "conn-ip": "10.0.1.152",
                    "conn-user": "ops",
                    "conn-ssh-key": "-----BEGIN OPENSSH PRIVATE KEY-----\nKEY-T15B\n-----END OPENSSH PRIVATE KEY-----",
                    "description": "Сервер T15 replace",
                },
            )
        ).json()
        sid_a2 = (
            await http.post(
                "/sessions",
                json={
                    "mode": "add",
                    "command_id": "t15-a2",
                    "admission_id": pre2["admission_id"],
                    "replace_session_id": sid_w2,
                },
            )
        ).json()["session_id"]
        assert (await http.get(f"/sessions/{sid_w2}")).json()["closed"] == {
            "kind": "closed",
            "reason": "new_chat",
        }

        # 4. During protected installation, BOTH Stop and Replace MUST return 409!
        await app.state.services.session_manager.wait_for_background_step(sid_a2)
        card_snap = (await http.get(f"/sessions/{sid_a2}")).json()
        await http.post(
            f"/sessions/{sid_a2}/input",
            json={
                "command_id": "t15-a2-confirm",
                "input": {"kind": "confirm", "wait_id": card_snap["pending"]["id"]},
            },
        )
        await asyncio.wait_for(install_started.wait(), timeout=3.0)

        inst_snap = (await http.get(f"/sessions/{sid_a2}")).json()
        assert inst_snap["can_stop"] is False and inst_snap["pending"] is None
        r_stop_409 = await http.post(
            f"/sessions/{sid_a2}/input",
            json={"command_id": "t15-a2-stop-409", "input": {"kind": "stop"}},
        )
        assert r_stop_409.status_code == 409
        assert r_stop_409.json()["code"] == "protected_phase"

        r_rep_409 = await http.post(
            "/sessions",
            json={"mode": "work", "command_id": "t15-rep-409", "replace_session_id": sid_a2},
        )
        assert r_rep_409.status_code == 409
        assert r_rep_409.json()["code"] == "protected_phase"

        # Release install -> finishes cleanly with `added`.
        install_release.set()
        await app.state.services.session_manager.wait_for_background_step(sid_a2)
        assert (await http.get(f"/sessions/{sid_a2}")).json()["closed"] == {
            "kind": "closed",
            "reason": "added",
        }
        assert len((await http.get("/servers")).json()) == 1

    await app.state.services.session_manager.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T16: Engine Network Retry Exhaustion, Handle/Node Exception, Context Overflow,
# 3 Invalid Tool Calls -> All `internal_error` + Recovery Without Backend Restart!
# ---------------------------------------------------------------------------


async def test_u_p6_t16_engine_faults_internal_error_and_recovery_without_restart(
    tmp_path: Path,
) -> None:
    """U-P6-T16: All 4 engine/runtime faults -> internal_error + recovery on SAME backend without restart."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't16.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    async with FixtureHost(allowed_user="stackhand") as host:
        seed_server_for_fixture_host(
            repo,
            host,
            operation_id="op-t16-srv",
            session_id="sess-seed-t16",
            server_id="srv-1c",
            server_name="srv-1c",
            ip="10.0.1.160",
            short_desc="Сервер 1С",
            full_desc="Сервер 1С.",
            tags=("host",),
        )

        # Single long-lived FastAPI app / SessionManager (ZERO restart across all 4 faults + recovery!).
        fault_queue: list[Any] = [
            # Fault 1: Engine network failure exhausting 1 allowed retry (2 physical attempts)
            Failure(kind="network", detail="Connection reset attempt 1", elapsed_ns=1_000_000),
            Failure(kind="network", detail="Connection reset attempt 2", elapsed_ns=1_000_000),
            # Recovery 1 after Fault 1:
            make_scripted_tool_reply("answer-user", {"text": "Восстановлено после сетевого сбоя."}),
            # Fault 2: Node/delegate Python RuntimeError
            make_scripted_tool_reply(
                "delegate",
                {"server-name": "srv-1c", "prompt": "Триггер исключения узла"},
            ),
            # Recovery 2 after Fault 2:
            make_scripted_tool_reply("answer-user", {"text": "Восстановлено после исключения узла."}),
            # Fault 3: Context window overflow -> 0 sends consumed from fault_queue!
            # Recovery 3 after Fault 3:
            make_scripted_tool_reply("answer-user", {"text": "Восстановлено после переполнения контекста."}),
            # Fault 4: 3 consecutive invalid tool calls (plain text, missing required arg, unknown tool)
            make_scripted_raw_reply(content="Обычный текст вместо нативного вызова инструмента"),
            make_scripted_tool_reply("delegate", {"server-name": "srv-1c"}),  # missing `prompt`
            make_scripted_tool_reply("nonexistent_tool", {"x": 1}),
            # Recovery 4 after Fault 4:
            make_scripted_tool_reply("answer-user", {"text": "Восстановлено после 3 невалидных вызовов."}),
        ]
        scripted_client = make_i06_client(fault_queue, fixture_ref="u-p6-t16")

        # Real Qwen3.8 ContextBudgetGate (65,536 window - 8,192 reserve = 57,344 limit)!
        gate = get_real_qwen38_gate()

        async def _crashing_delegate(_req: Any) -> str:
            raise RuntimeError("Unexpected Python bug inside handle/delegate node")

        deps = WorkGraphDeps(
            turn_runner=TurnRunner(scripted_client, gate, utc_now=step_utc_clock()),
            server_repo=repo,
            journal=journal,
            delegate_handler=_crashing_delegate,
        )
        app = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
        )

        async def _expect_internal_error_and_recovery(
            http: httpx.AsyncClient,
            *,
            label: str,
            fault_prompt: str,
            recovery_expected: str,
        ) -> str:
            sid_fault, snap_fault = await _open_work_and_prompt(
                http, app, fault_prompt, prefix=f"t16-{label}-fault"
            )
            assert snap_fault["closed"] == {"kind": "closed", "reason": "internal_error"}
            assert snap_fault["pending"] is None
            sys_msgs = [
                ev["data"]["text"]
                for ev in snap_fault["events"]
                if ev["data"]["kind"] == "message" and ev["data"]["speaker"] == "system"
            ]
            assert sys_msgs and sys_msgs[-1] == INTERNAL_ERROR_USER_MESSAGE
            assert (await http.get("/sessions")).json()["active_session_id"] is None

            # Immediately open a NEW chat on the SAME FastAPI/SessionManager WITHOUT restart!
            sid_ok, snap_ok = await _open_work_and_prompt(
                http, app, f"Проверка восстановления после {label}", prefix=f"t16-{label}-ok"
            )
            assert snap_ok["closed"] is None
            assert _assistant_messages(snap_ok)[-1]["text"] == recovery_expected
            # Close recovery session cleanly via stop before next fault test.
            await http.post(
                f"/sessions/{sid_ok}/input",
                json={"command_id": f"t16-{label}-stop", "input": {"kind": "stop"}},
            )
            return sid_fault

        async with _make_async_client(app) as http:
            # (a) Engine network failure after 1 allowed retry (2 attempts recorded with same model_call_id)
            sid_net = await _expect_internal_error_and_recovery(
                http,
                label="network",
                fault_prompt="Сбой сети движка",
                recovery_expected="Восстановлено после сетевого сбоя.",
            )
            net_started = journal.list_events(scope_kind="session", scope_id=sid_net, kind="model.started")
            assert len(net_started) == 2
            assert net_started[0].model_call_id == net_started[1].model_call_id
            assert [ev.attempt_no for ev in net_started] == [1, 2]

            # (b) Python exception inside delegate/handle node
            await _expect_internal_error_and_recovery(
                http,
                label="exception",
                fault_prompt="Исключение в ручке",
                recovery_expected="Восстановлено после исключения узла.",
            )

            # (c) Context window overflow (`NotSent(context_overflow)` with 0 physical sends via REAL GGUF tokenizer!)
            sid_ov = await _expect_internal_error_and_recovery(
                http,
                label="overflow",
                fault_prompt="Превышение окна контекста " + ("0" * 58_000),
                recovery_expected="Восстановлено после переполнения контекста.",
            )
            assert journal.list_events(scope_kind="session", scope_id=sid_ov, kind="model.started") == []
            preflights = journal.list_events(scope_kind="session", scope_id=sid_ov, kind="model.preflight")
            assert any(
                ev.payload.get("reason") == "context_overflow" and ev.payload.get("sent") is False
                for ev in preflights
            )

            # (d) 3 consecutive invalid tool calls
            await _expect_internal_error_and_recovery(
                http,
                label="invalid3",
                fault_prompt="Три невалидных вызова подряд",
                recovery_expected="Восстановлено после 3 невалидных вызовов.",
            )

        scripted_client.assert_complete()
        await app.state.services.session_manager.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T17: All 12 Close Reasons — SSE Replay (`Last-Event-ID`), Snapshot, Archive & Journal Parity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("close_reason", sorted(VALID_CLOSE_REASONS))
async def test_u_p6_t17_all_12_close_reasons_sse_replay_and_archive_parity(
    tmp_path: Path,
    close_reason: str,
) -> None:
    """U-P6-T17: Every single close reason matches across SSE replay, snapshot, archive & JournalStore."""
    db_url = f"sqlite:///{tmp_path / f't17_{close_reason}.sqlite'}"
    engine = create_sqlite_engine(db_url)
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    mode = "add" if close_reason in ("added", "deny", "last_card", "install_failed", "inspection_access_lost") else "work"
    closing_text = (
        INTERNAL_ERROR_USER_MESSAGE
        if close_reason == "internal_error"
        else f"Технический итог закрытия ({close_reason})."
    )
    thinking_marker = "SECRET_THINKING_MARKER_T17"

    if mode == "work":
        work_graph = build_scripted_work_graph(
            steps=(
                WorkScriptStep(
                    action="close",
                    status_text="Собираю показатели…",
                    assistant_reply_before_close=(
                        "Третий ответ ассистента." if close_reason == "answer_limit" else None
                    ),
                    close_reason=close_reason,  # type: ignore[arg-type]
                    text=closing_text,
                ),
            )
        )
        runner = LangGraphSessionRunner(work_graph=work_graph)
    else:
        add_graph = build_scripted_add_graph(
            AddScriptConfig(
                server_name="t17-srv",
                short_desc="Сервер T17",
                tags=("host",),
                tags_short_desc={"host": "Хост Linux"},
                tags_full_desc={"host": "Полное описание"},
                inspect_close_reason=close_reason,  # type: ignore[arg-type]
                inspect_close_message=closing_text,
            )
        )
        runner = LangGraphSessionRunner(add_graph=add_graph)

    app = create_app(engine=engine, server_repo=repo, journal=journal, runner=runner)

    async with _make_async_client(app) as http:
        if mode == "work":
            sid = (await http.post("/sessions", json={"mode": "work", "command_id": "t17-open"})).json()[
                "session_id"
            ]
            # Record a technical model event containing thinking_marker to ensure archive NEVER exposes it!
            journal.record_model_finished(
                sid,
                role="orchestrator",
                turn_id="turn-t17",
                model_call_id="mc-t17",
                attempt_no=1,
                status="ok",
                expected_tool=True,
                output={"thinking": thinking_marker, "tool_calls": []},
                elapsed_ns=1_000_000,
            )
            if close_reason == "stopped":
                await http.post(
                    f"/sessions/{sid}/input",
                    json={"command_id": "t17-stop", "input": {"kind": "stop"}},
                )
            elif close_reason == "new_chat":
                await http.post(
                    "/sessions",
                    json={"mode": "work", "command_id": "t17-replace", "replace_session_id": sid},
                )
            else:
                snap0 = (await http.get(f"/sessions/{sid}")).json()
                await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "t17-p1",
                        "input": {
                            "kind": "prompt",
                            "wait_id": snap0["pending"]["id"],
                            "text": f"Запрос для {close_reason}",
                        },
                    },
                )
                await app.state.services.session_manager.wait_for_background_step(sid)
        else:
            pre = (
                await http.post(
                    "/servers/preflight",
                    json={
                        "conn-ip": "10.0.1.170",
                        "conn-user": "ops",
                        "conn-ssh-key": "-----BEGIN OPENSSH PRIVATE KEY-----\nKEY-T17\n-----END OPENSSH PRIVATE KEY-----",
                        "description": f"Добавление для {close_reason}",
                    },
                )
            ).json()
            sid = (
                await http.post(
                    "/sessions",
                    json={
                        "mode": "add",
                        "command_id": "t17-add-open",
                        "admission_id": pre["admission_id"],
                    },
                )
            ).json()["session_id"]
            await app.state.services.session_manager.wait_for_background_step(sid)

        # 1. Full SSE stream from after=0
        sse_full = await http.get(f"/sessions/{sid}/events?after=0")
        assert sse_full.status_code == 200
        frames_full = _parse_sse_frames(sse_full.text)
        assert frames_full
        assert frames_full[-1]["event"] == "closed"
        assert frames_full[-1]["data"] == {"kind": "closed", "reason": close_reason}
        # Final public message strictly precedes `closed` and appears ONCE!
        msg_frames = [f for f in frames_full if f["event"] == "message" and f["data"]["speaker"] == "system"]
        assert len(msg_frames) == 1
        assert msg_frames[0]["id"] < frames_full[-1]["id"]

        # 2. SSE replay with `Last-Event-ID` right before final message -> delivers final msg + closed ONCE!
        replay_cursor = max(0, msg_frames[0]["id"] - 1)
        sse_replay = await http.get(
            f"/sessions/{sid}/events?after=0",
            headers={"Last-Event-ID": str(replay_cursor)},
        )
        assert sse_replay.status_code == 200
        frames_replay = _parse_sse_frames(sse_replay.text)
        assert [f["event"] for f in frames_replay][-2:] == ["message", "closed"]
        assert frames_replay[-2]["id"] == msg_frames[0]["id"]
        assert frames_replay[-1]["id"] == frames_full[-1]["id"]

        # 3. SSE replay at terminal `Last-Event-ID` -> ZERO duplicate events!
        sse_at_end = await http.get(
            f"/sessions/{sid}/events",
            headers={"Last-Event-ID": str(frames_full[-1]["id"])},
        )
        assert sse_at_end.status_code == 200
        assert _parse_sse_frames(sse_at_end.text) == []

        # 4. Live snapshot parity
        live_snap = (await http.get(f"/sessions/{sid}")).json()
        assert live_snap["closed"] == {"kind": "closed", "reason": close_reason}
        assert live_snap["pending"] is None
        assert live_snap["can_stop"] is False
        assert live_snap["current_status"] is None
        assert all(ev["data"]["kind"] != "status" for ev in live_snap["events"])
        assert thinking_marker not in json.dumps(live_snap, ensure_ascii=False)

    # 5. Post-restart Archive parity via brand-new SessionManager + JournalStore!
    await app.state.services.session_manager.shutdown()
    fresh_mgr = SessionManager(server_repo=repo, journal=journal)
    archive_snap = (await fresh_mgr.get_snapshot(sid)).model_dump()
    assert archive_snap["closed"] == {"kind": "closed", "reason": close_reason}
    assert archive_snap["pending"] is None
    assert archive_snap["can_stop"] is False
    assert archive_snap["current_status"] is None
    assert all(ev["data"]["kind"] != "status" for ev in archive_snap["events"])
    assert archive_snap["events"][-2]["data"]["kind"] == "message"
    assert archive_snap["events"][-1]["data"] == {"kind": "closed", "reason": close_reason}
    assert thinking_marker not in json.dumps(archive_snap, ensure_ascii=False)

    # 6. JournalStore parity
    closed_rows = journal.list_events(scope_kind="session", scope_id=sid, kind="session.closed")
    assert len(closed_rows) == 1
    assert closed_rows[0].payload["reason"] == close_reason

    await fresh_mgr.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P6-T18 (E-F06 T07): Real File-Backed SQLite Outage Before Request Processing &
# Full Recovery WITHOUT Restarting FastAPI / SessionManager!
# ---------------------------------------------------------------------------


async def test_u_p6_t18_sqlite_outage_before_request_zero_llm_json_log_and_recovery_without_restart(
    tmp_path: Path,
) -> None:
    """U-P6-T18: Real SQLite unavailable before prompt -> 0 LLM/delegate, internal_error, JSON log, recover."""
    db_path = tmp_path / "t18_live.sqlite"
    backup_path = tmp_path / "t18_live.sqlite.bak"
    log_path = tmp_path / "t18_app_fallback.jsonl"

    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    repo = ServerRepository(engine)
    fallback_logger = configure_json_file_logger(log_path, logger_name="stackhand.test.u_p6_t18")
    journal = JournalStore(engine, env="client", fallback_logger=fallback_logger)

    secret_canary = "CANARY-SSH-KEY-T18-DB-OUTAGE"
    try:
        async with FixtureHost(allowed_user="stackhand") as host:
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-t18-srv",
                session_id="sess-seed-t18",
                server_id="srv-1c",
                server_name="srv-1c",
                ip="10.0.1.180",
                short_desc="Сервер 1С",
                full_desc="Сервер 1С.",
                tags=("host",),
                override_ssh_key=(
                    f"-----BEGIN OPENSSH PRIVATE KEY-----\n{secret_canary}\n"
                    "-----END OPENSSH PRIVATE KEY-----"
                ),
            )

            delegate_calls: list[str] = []

            async def _tracking_delegate(req: Any) -> str:
                delegate_calls.append(req.server_name)
                return "ok"

            # Queue has ONLY ONE reply — for the post-recovery chat!
            # Any LLM call during the outage would consume it early and fail!
            scripted_client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "answer-user",
                        {"text": "После восстановления SQLite сервер srv-1c (10.0.1.180) доступен в описаниях."},
                    )
                ],
                fixture_ref="u-p6-t18",
            )
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(scripted_client, get_real_qwen38_gate(), utc_now=step_utc_clock()),
                server_repo=repo,
                journal=journal,
                delegate_handler=_tracking_delegate,
            )
            app = create_app(
                engine=engine,
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )

            async with _make_async_client(app) as http:
                # 1. Open a live work session BEFORE SQLite outage (waiting for engineer `prompt`).
                c1 = await http.post("/sessions", json={"mode": "work", "command_id": "t18-open-1"})
                assert c1.status_code == 200
                sid_1 = c1.json()["session_id"]
                snap_1_0 = (await http.get(f"/sessions/{sid_1}")).json()
                assert snap_1_0["pending"]["kind"] == "prompt"

                # 2. Make real file-backed SQLite genuinely UNAVAILABLE BEFORE sending the prompt!
                engine.dispose()
                db_path.rename(backup_path)
                db_path.mkdir()  # Any SQLite open/write now fails at the OS/SQLite layer!
                try:
                    # 2a. Submit `prompt` while SQLite is down!
                    p_res = await http.post(
                        f"/sessions/{sid_1}/input",
                        json={
                            "command_id": "t18-prompt-during-outage",
                            "input": {
                                "kind": "prompt",
                                "wait_id": snap_1_0["pending"]["id"],
                                "text": "Где у нас стоит 1С?",
                            },
                        },
                    )
                    assert p_res.status_code == 200

                    # ZERO model calls and ZERO delegations!
                    assert len(scripted_client.snapshots) == 0
                    assert delegate_calls == []

                    # Live snapshot & SSE show `"Внутренняя ошибка, попробуйте снова"` + `closed(internal_error)`!
                    snap_1_err = (await http.get(f"/sessions/{sid_1}")).json()
                    assert snap_1_err["closed"] == {"kind": "closed", "reason": "internal_error"}
                    assert snap_1_err["pending"] is None
                    assert snap_1_err["can_stop"] is False
                    sys_msgs = [
                        ev["data"]["text"]
                        for ev in snap_1_err["events"]
                        if ev["data"]["kind"] == "message" and ev["data"]["speaker"] == "system"
                    ]
                    assert sys_msgs == [INTERNAL_ERROR_USER_MESSAGE]

                    sse_err = await http.get(f"/sessions/{sid_1}/events?after=0")
                    assert sse_err.status_code == 200
                    frames = _parse_sse_frames(sse_err.text)
                    assert [f["event"] for f in frames][-2:] == ["message", "closed"]
                    assert frames[-2]["data"]["text"] == INTERNAL_ERROR_USER_MESSAGE
                    assert frames[-1]["data"] == {"kind": "closed", "reason": "internal_error"}

                    # active_session_id cleared cleanly in SessionManager!
                    assert app.state.services.session_manager.active_session_id is None

                    # 2b. Also verify `POST /sessions` while SQLite is down fails safely with 500 + JSON log!
                    c_outage = await http.post(
                        "/sessions",
                        json={"mode": "work", "command_id": "t18-open-during-outage"},
                    )
                    assert c_outage.status_code == 500
                    assert c_outage.json() == {
                        "code": "storage_unavailable",
                        "message": INTERNAL_ERROR_USER_MESSAGE,
                    }
                    assert len(scripted_client.snapshots) == 0
                finally:
                    # 3. Restore real SQLite file WITHOUT restarting FastAPI or SessionManager!
                    db_path.rmdir()
                    backup_path.rename(db_path)
                    engine.dispose()

                # Verify JSON application fallback log captured exact step & cause with ZERO secrets!
                raw_log = log_path.read_text(encoding="utf-8")
                assert secret_canary not in raw_log
                assert "BEGIN OPENSSH" not in raw_log
                records = [json.loads(ln) for ln in raw_log.strip().splitlines() if ln.strip()]
                assert len(records) >= 2
                prompt_rec = next(
                    r for r in records if r.get("scope_id") == sid_1 and r.get("event") == "system.error.fallback"
                )
                assert prompt_rec["step"] in ("start_work_request", "record_user_input", "load_server_projections")
                assert prompt_rec["outcome"] == "internal_error"
                assert prompt_rec["reason_code"] == "storage_unavailable"
                assert prompt_rec["fallback"] is True
                assert "seq" not in prompt_rec
                assert "cause" not in prompt_rec
                assert "user_message" not in prompt_rec
                create_rec = next(r for r in records if r.get("step") == "create_session")
                assert create_rec["reason_code"] == "storage_unavailable"
                assert create_rec["fallback"] is True

                # 4. Open a brand-new work chat on the EXACT SAME FastAPI / SessionManager (NO restart!) -> normal answer!
                sid_2, snap_2 = await _open_work_and_prompt(
                    http, app, "Где у нас стоит 1С?", prefix="t18-recovered"
                )
                assert snap_2["closed"] is None
                assert snap_2["pending"]["kind"] == "prompt"
                assert "srv-1c" in _assistant_messages(snap_2)[-1]["text"]
                assert (await http.get("/sessions")).json()["active_session_id"] == sid_2

            scripted_client.assert_complete()
            await app.state.services.session_manager.shutdown()
    finally:
        close_logger_handlers(fallback_logger)
        engine.dispose()
