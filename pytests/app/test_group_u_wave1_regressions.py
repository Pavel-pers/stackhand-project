"""Focused regression tests for Wave 1 Group U refactoring tasks (BK-01/02/08/10/12/13/15, IN-04, HN-09, ARCH-06)."""

from __future__ import annotations

import inspect
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from stackhand.app import __main__ as app_cli
from stackhand.app import (
    _scripted_graphs,
    db,
    graph_adapter,
    install,
    operator_api,
    preflight,
    production,
)
from stackhand.app.api import create_app
from stackhand.app.config import build_client_config, build_stand_config
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import (
    JournalStore,
    JournalValidationError,
    SecretLeakageError,
    _build_verified_request_record,
    assert_no_secrets,
    build_verified_request_record,
)
from stackhand.app.production import create_production_app
from stackhand.app.telemetry import TelemetryRecorder
from stackhand.handles import lifecycle_contracts, profiles
from stackhand.observability import redaction
from stackhand.observability.contracts import ReplaySentinelCredentials

REPO_ROOT = Path(__file__).resolve().parents[2]


class _SqlCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.statements: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        if msg:
            self.statements.append(msg)


def test_bk01_shutdown_ownership_and_phoenix_cli_wiring(tmp_path: Path) -> None:
    """BK-01: explicit telemetry/engine shutdown ownership flags and --phoenix-base-url wiring/guard."""
    # 1. create_app respects close_telemetry_on_shutdown & dispose_engine_on_shutdown flags
    db1 = tmp_path / "bk01_owned.sqlite"
    eng1 = create_sqlite_engine(f"sqlite:///{db1}")
    create_schema(eng1)
    tel1 = TelemetryRecorder(env="eval", enabled=True, span_exporter=InMemorySpanExporter())

    disposed_calls: list[bool] = []
    orig_dispose = eng1.dispose

    def _track_dispose(close: bool = True) -> None:
        disposed_calls.append(close)
        orig_dispose(close=close)

    eng1.dispose = _track_dispose  # type: ignore[method-assign]

    app_owned = create_app(
        engine=eng1,
        config=build_stand_config(db_url=f"sqlite:///{db1}", tracing_enabled=True),
        telemetry=tel1,
        close_telemetry_on_shutdown=True,
        dispose_engine_on_shutdown=True,
    )
    with TestClient(app_owned):
        assert tel1.is_enabled is True
    assert tel1.is_enabled is False
    assert len(disposed_calls) == 1

    # When flags are False, injected telemetry & engine are NOT shut down / disposed on lifespan exit
    db2 = tmp_path / "bk01_borrowed.sqlite"
    eng2 = create_sqlite_engine(f"sqlite:///{db2}")
    create_schema(eng2)
    tel2 = TelemetryRecorder(env="eval", enabled=True, span_exporter=InMemorySpanExporter())
    borrowed_dispose: list[bool] = []
    orig_dispose2 = eng2.dispose

    def _track_dispose2(close: bool = True) -> None:
        borrowed_dispose.append(close)
        orig_dispose2(close=close)

    eng2.dispose = _track_dispose2  # type: ignore[method-assign]
    try:
        app_borrowed = create_app(
            engine=eng2,
            config=build_stand_config(db_url=f"sqlite:///{db2}", tracing_enabled=True),
            telemetry=tel2,
            close_telemetry_on_shutdown=False,
            dispose_engine_on_shutdown=False,
        )
        with TestClient(app_borrowed):
            assert tel2.is_enabled is True
        assert tel2.is_enabled is True
        assert borrowed_dispose == []
    finally:
        tel2.shutdown()
        orig_dispose2()

    # 2. create_production_app forwards phoenix_base_url & phoenix_transport in eval, strips in client
    transport = httpx.MockTransport(lambda _req: httpx.Response(200, json={"data": []}))
    eval_db = tmp_path / "bk01_prod_eval.sqlite"
    eval_app = create_production_app(
        config=build_stand_config(db_url=f"sqlite:///{eval_db}", tracing_enabled=False),
        phoenix_base_url="http://127.0.0.1:6006",
        phoenix_transport=transport,
    )
    with TestClient(eval_app):
        assert eval_app.state.services.phoenix_base_url == "http://127.0.0.1:6006"
        assert eval_app.state.services.phoenix_transport is transport

    client_db = tmp_path / "bk01_prod_client.sqlite"
    client_app = create_production_app(
        config=build_client_config(db_url=f"sqlite:///{client_db}"),
        phoenix_base_url="http://127.0.0.1:6006",
        phoenix_transport=transport,
    )
    with TestClient(client_app):
        assert client_app.state.services.phoenix_base_url is None
        assert client_app.state.services.phoenix_transport is None

    # 3. CLI --phoenix-base-url accepted in eval, strictly rejected in client
    launch_eval = app_cli.parse_runtime_args(
        ["--env", "eval", "--phoenix-base-url", "http://127.0.0.1:6006/v1/traces", "--check-config"],
        environ={},
    )
    assert launch_eval.phoenix_base_url == "http://127.0.0.1:6006"
    summary = app_cli.format_non_secret_config_summary(launch_eval)
    assert summary["phoenix_base_url"] == "http://127.0.0.1:6006"

    with pytest.raises(SystemExit) as exc_info:
        app_cli.parse_runtime_args(
            ["--env", "client", "--phoenix-base-url", "http://127.0.0.1:6006"],
            environ={},
        )
    assert exc_info.value.code != 0


def test_bk02_operator_sync_handlers_scoped_mdv_and_project_id_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BK-02: sync operator handlers, scoped MDV query (no full scan / empty IN()), and TTL cache."""
    db_file = tmp_path / "bk02.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    try:
        # Trace 1: has NO model calls -> must execute ZERO model_dispatch_validations queries
        store.open_session("s-nomodel", mode="work")
        r_empty = store.start_request(
            scope_kind="session",
            scope_id="s-nomodel",
            request_kind="work_prompt",
            request_id="req-nomodel",
        )
        store.finish_request(r_empty.request_id, outcome="answered")

        # Trace 2: has one model call -> MDV query MUST include WHERE scope_kind/scope_id/model_call_id IN
        store.open_session("s-withmodel", mode="work")
        r_model = store.start_request(
            scope_kind="session",
            scope_id="s-withmodel",
            request_kind="work_prompt",
            request_id="req-withmodel",
        )
        store.record_model_finished(
            "s-withmodel",
            role="orchestrator",
            turn_id="t-1",
            model_call_id="mc-scoped-1",
            attempt_no=1,
            status="ok",
            elapsed_ns=120_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            parent_context=r_model.telemetry_parent,
        )
        store.finish_request(r_model.request_id, outcome="answered")

        app = create_app(
            engine=engine,
            journal=store,
            config=build_stand_config(db_url=f"sqlite:///{db_file}", tracing_enabled=False),
        )

        # Verify all 3 operator routes are synchronous `def` handlers (threadpool-executed by FastAPI)
        op_router = operator_api.build_operator_router(app.state.services, effective_env="eval")
        op_routes = {
            r.path: r.endpoint
            for r in op_router.routes
            if isinstance(r, APIRoute) and r.path.startswith("/api/operator/")
        }
        assert set(op_routes.keys()) == {
            "/api/operator/overview",
            "/api/operator/requests",
            "/api/operator/traces/{trace_id}",
        }
        for path, endpoint in op_routes.items():
            assert not inspect.iscoroutinefunction(endpoint), f"{path} must be synchronous def"

        sql_logger = logging.getLogger("sqlalchemy.engine")
        prev_level = sql_logger.level
        capture = _SqlCapture()
        sql_logger.setLevel(logging.INFO)
        sql_logger.addHandler(capture)
        try:
            with TestClient(app) as client:
                # 1. Empty model calls trace -> ZERO MDV queries
                capture.statements.clear()
                resp1 = client.get(f"/api/operator/traces/{r_empty.trace_id}")
                assert resp1.status_code == 200
                mdv_queries_empty = [s for s in capture.statements if "model_dispatch_validations" in s]
                assert mdv_queries_empty == []

                # 2. Trace with model call -> scoped MDV query (never unscoped full table scan)
                capture.statements.clear()
                resp2 = client.get(f"/api/operator/traces/{r_model.trace_id}")
                assert resp2.status_code == 200
                mdv_queries_model = [s for s in capture.statements if "model_dispatch_validations" in s]
                assert len(mdv_queries_model) == 1
                assert "WHERE scope_kind = ? AND scope_id = ? AND model_call_id IN (?)" in mdv_queries_model[0]
        finally:
            sql_logger.removeHandler(capture)
            sql_logger.setLevel(prev_level)

        # 3. Verify bounded TTL cache for Phoenix project node IDs (cached when transport=None, bypassed otherwise)
        from stackhand.observability import phoenix as phx_mod

        calls: list[tuple[str, str, Any]] = []

        def _fake_resolve(
            base_url: str,
            *,
            project_name: str = "default",
            timeout_s: float = 3.0,
            headers: Any = None,
            transport: Any = None,
        ) -> str:
            _ = (timeout_s, headers)
            calls.append((base_url, project_name, transport))
            return f"ProjNode:{len(calls)}"

        monkeypatch.setattr(phx_mod, "resolve_phoenix_project_node_id", _fake_resolve)
        operator_api._PHOENIX_PROJECT_ID_CACHE.clear()
        try:
            # transport=None -> cached on second call
            id1 = operator_api._resolve_cached_phoenix_project_node_id(
                "http://phoenix.cache.test:6006",
                project_name="default",
                timeout_s=2.0,
                headers={"accept": "application/json"},
                transport=None,
            )
            id2 = operator_api._resolve_cached_phoenix_project_node_id(
                "http://phoenix.cache.test:6006",
                project_name="default",
                timeout_s=2.0,
                headers={"accept": "application/json"},
                transport=None,
            )
            assert id1 == "ProjNode:1"
            assert id2 == "ProjNode:1"
            assert len(calls) == 1

            # Custom transport -> ALWAYS bypasses cache
            custom_t = httpx.MockTransport(lambda _r: httpx.Response(200))
            id3 = operator_api._resolve_cached_phoenix_project_node_id(
                "http://phoenix.cache.test:6006",
                project_name="default",
                timeout_s=2.0,
                headers={"accept": "application/json"},
                transport=custom_t,
            )
            assert id3 == "ProjNode:2"
            assert len(calls) == 2
        finally:
            operator_api._PHOENIX_PROJECT_ID_CACHE.clear()
    finally:
        engine.dispose()


def test_bk08_bk12_redaction_dual_inheritance_and_lazy_otel_imports() -> None:
    """BK-08/BK-12: SecretLeakageError dual inheritance, OpenSSH case-insensitivity, public helper, lazy OTel."""
    with pytest.raises(SecretLeakageError) as exc_info:
        assert_no_secrets({"note": "-----begin openssh private key-----\nBODY"})
    assert isinstance(exc_info.value, JournalValidationError)
    assert isinstance(exc_info.value, redaction.SecretLeakageError)

    scrubbed = operator_api._scrub_private_keys_only(
        {"thinking": "host 10.0.0.5 has openssh private key marker", "ssh_key": "secret"}
    )
    assert "10.0.0.5" in scrubbed["thinking"]
    assert "openssh private key" not in scrubbed["thinking"].lower()
    assert scrubbed["ssh_key"] == "[REDACTED_PRIVATE_KEY]"

    assert build_verified_request_record is _build_verified_request_record

    # Importing stackhand.app.telemetry and instantiating client disabled recorder must NOT load OTLP exporters or Phoenix
    code = (
        "import sys; "
        "from stackhand.app.telemetry import TelemetryRecorder; "
        "r = TelemetryRecorder.disabled('client'); "
        "loaded = [m for m in sys.modules if m.startswith(('opentelemetry.exporter', 'phoenix', 'openinference'))]; "
        "assert loaded == [], f'Telemetry exporters/Phoenix loaded in client mode: {loaded}'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stderr


def test_in04_journal_store_u02_signatures_and_o02_payload_forwarding() -> None:
    """IN-04: record_model_preflight, record_model_finished O-02 kwargs, and record_state_write annotation."""
    engine = create_sqlite_engine("sqlite://")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")
        store.open_session("s-in04", mode="work")

        # 1. record_model_preflight accepts optional request_body_sha256
        store.record_model_preflight(
            "s-in04",
            model_call_id="mc-pre-1",
            sent=False,
            reason="context_overflow",
            input_tokens=57345,
            attempts_sent=0,
            reserve=8192,
            context_limit=65536,
            request_body_sha256="a" * 64,
            role="local",
            turn_id="t-pre-1",
        )
        pre_events = store.list_events(scope_kind="session", scope_id="s-in04", kind="model.preflight")
        assert len(pre_events) == 1
        assert pre_events[0].payload["request_body_sha256"] == "a" * 64

        # 2. record_model_finished accepts all O-02 TTFT/GPU/cost kwargs directly
        store.record_model_finished(
            "s-in04",
            role="local",
            turn_id="t-1",
            model_call_id="mc-o02-1",
            attempt_no=1,
            attempt_id="att-1",
            request_body_sha256="b" * 64,
            status="ok",
            elapsed_ns=500_000_000,
            expected_tool=True,
            format_valid=True,
            gpu_ns=400_000_000,
            gpu_time_source="nvml",
            gpu_source="nvml_poll",
            gpu_sample_count=5,
            gpu_complete=True,
            gpu_missing_reason=None,
            active_gpu_time_ns=400_000_000,
            util_weighted_gpu_time_ns=320_000_000,
            gpu_rate_usd_per_hour=0.5,
            gpu_rate_source="config",
            gpu_cost_usd=0.0000555,
            ttft_start_monotonic_ns=1_000_000,
            ttft_first_token_monotonic_ns=151_000_000,
            ttft_ns=150_000_000,
            ttft_clock="linux_clock_monotonic",
            ttft_measurer="ollama_0.40.21_llamacpp_b12973_v1",
            ttft_missing_reason=None,
            extra_metrics={"ttft_ns": 999_999, "custom_tag": "kept"},
        )
        # And extra_metrics still fills fields when explicit kwargs are omitted/None
        store.record_model_finished(
            "s-in04",
            role="local",
            turn_id="t-2",
            model_call_id="mc-o02-2",
            attempt_no=1,
            status="network",
            elapsed_ns=100_000_000,
            expected_tool=True,
            extra_metrics={"ttft_missing_reason": "attempt_failed_network", "gpu_complete": False},
        )
        fin_events = store.list_events(scope_kind="session", scope_id="s-in04", kind="model.finished")
        assert len(fin_events) == 2
        p1 = fin_events[0].payload
        assert p1["request_body_sha256"] == "b" * 64
        assert p1["ttft_ns"] == 150_000_000
        assert p1["gpu_cost_usd"] == 0.0000555
        assert p1["active_gpu_time_ns"] == 400_000_000
        assert p1["custom_tag"] == "kept"

        p2 = fin_events[1].payload
        assert p2["ttft_ns"] is None
        assert p2["ttft_missing_reason"] == "attempt_failed_network"
        assert p2["gpu_complete"] is False

        # 3. record_state_write annotation accepts str | None
        sig = inspect.signature(JournalStore.record_state_write)
        assert "None" in str(sig.parameters["turn_id"].annotation)
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_hn09_arch06_bk10_bk13_bk15_reexports_and_shared_h04_helper() -> None:
    """Verify leaf contract re-exports, extracted scripted graphs, db cleanup, and shared _open_h04_reader."""
    assert graph_adapter.InstallReceipt is lifecycle_contracts.InstallReceipt
    assert graph_adapter.ServerRemovalResult is lifecycle_contracts.ServerRemovalResult
    assert install.CompensationReceipt is lifecycle_contracts.CompensationReceipt
    assert install.InstallManifestSpec is lifecycle_contracts.InstallManifestSpec
    assert install.RequiredSourceSpec is lifecycle_contracts.RequiredSourceSpec
    assert production.extract_backup_dirs_from_passport is profiles.extract_backup_dirs_from_passport

    assert graph_adapter.WorkScriptStep is _scripted_graphs.WorkScriptStep
    assert graph_adapter.build_scripted_work_graph is _scripted_graphs.build_scripted_work_graph
    assert graph_adapter.AddScriptConfig is _scripted_graphs.AddScriptConfig
    assert graph_adapter.build_scripted_add_graph is _scripted_graphs.build_scripted_add_graph

    assert not hasattr(db, "session_factory")
    assert not hasattr(db, "is_memory_sqlite_url")
    assert callable(db._is_memory_sqlite_url)

    checker = preflight.H04PreflightChecker(known_hosts=None)
    rechecker = install.H04RightsRechecker(known_hosts=None)
    sentinel = ReplaySentinelCredentials()
    with pytest.raises(TypeError):
        await checker.check(sentinel, description="test")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        await rechecker.recheck(sentinel, ["host"])  # type: ignore[arg-type]
