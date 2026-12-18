"""Phase A-06 tests: Check Rows 10 & 11, RD-005 timeouts, two-node separation, strict msgpack, secret isolation, circular imports, and U09 post-restart reconciliation interoperability."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import warnings
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import SecretStr

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    DEFAULT_ADD_INSTALL_TIMEOUT_S,
    DEFAULT_ADD_ROLLBACK_TIMEOUT_S,
    AddGraphDeps,
    build_add_graph,
    compile_add_graph,
    verified_install_from_dict,
)
from stackhand.app.config import close_logger_handlers, configure_json_file_logger
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import InstallReceipt, LangGraphSessionRunner
from stackhand.app.install import (
    DEFAULT_INSTALL_TIMEOUT_S,
    DEFAULT_ROLLBACK_TIMEOUT_S,
    CompensationReceipt,
    InstallCommitCoordinator,
    UnsettledCommitTransactionError,
)
from stackhand.app.journal import JournalStore
from stackhand.app.servers import (
    InstallIntent,
    ServerRepository,
    StorageUnavailableError,
    TransportCredentials,
)
from stackhand.app.sessions import SessionManager
from stackhand.inference import TurnRunner

from .helpers_a05 import (
    admit_and_start_add_session,
    configure_inspection_host,
    get_real_qwen38_gate,
    make_a05_client,
    make_add_connection_factory,
    make_add_host_context_factory,
    make_sqlite_env,
    seed_server_for_fixture_host,
    send_add_confirm,
    step_utc_clock,
)
from .helpers_a06 import (
    ScriptedReconcilableInstaller,
    assert_no_ssh_key_in_observability,
    build_host_only_manifest,
    build_portal_web_manifest,
    make_single_card_steps,
    ready_records_for,
    resolve_session_install_operation_id,
)

# ===========================================================================
# Check Row 10: Post-`ready` lost commit response & definitive rollback + compensation
# ===========================================================================


async def test_row10a_lost_commit_response_after_real_commit_reconciles_owned_to_added(
    tmp_path: Path,
) -> None:
    """Row 10a: After `ready`, SQLite commits own row then response is lost -> independent new-connection `reconcile_commit` finds own `(server_id, operation_id)` -> `added`, 0 compensations."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row10a_lost_commit_ack.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            manifest_spec = build_host_only_manifest()
            installer = ScriptedReconcilableInstaller(manifest_spec=manifest_spec)

            def _commit_then_lose_response(server_repo: ServerRepository, intent: InstallIntent) -> Any:
                # Real SQLite commit succeeds, then caller loses the confirmation!
                server_repo.commit_server_from_intent(
                    intent.operation_id,
                    intent.server_id,
                    ready_verified=True,
                )
                raise StorageUnavailableError("simulated lost commit acknowledgement after durable commit")

            entered_nodes: list[str] = []
            client = make_a05_client(
                make_single_card_steps(tags=("host",), server_name="Сервер Потерянного ACK"),
                fixture_ref="a06-row10a",
            )
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec=manifest_spec,
                commit_hook=_commit_then_lose_response,
                fixed_server_id="srv-row10a",
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-row10a",
                on_node_entered=lambda name, _st: entered_nodes.append(name),
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            sid, _ = await admit_and_start_add_session(mgr, host, operation_id="op-row10a")
            await send_add_confirm(mgr, sid, cmd_id="cmd-confirm-10a")
            snap = await mgr.get_snapshot(sid)
            client.assert_complete()

            install_op_id = resolve_session_install_operation_id(
                journal,
                sid,
                admission_op_id="op-row10a",
            )
            assert snap.closed is not None and snap.closed.reason == "added"
            assert entered_nodes == ["install_toolkit", "save_server"]
            assert installer.install_calls == [(install_op_id, "srv-row10a")]
            assert installer.compensate_calls == []
            assert len(repo.list_servers_public()) == 1
            assert repo.get_server_public("srv-row10a")["server_name"] == "Сервер Потерянного ACK"
            assert repo.get_server_lifecycle_meta("srv-row10a").operation_id == install_op_id

            steps = [
                (ev.payload["step"], ev.payload["outcome"])
                for ev in journal.list_events(scope_kind="session", scope_id=sid, kind="add.step")
            ]
            assert ("commit_reconcile", "owned_committed") in steps
            assert ("commit", "reconciled_committed") in steps
        finally:
            await mgr.shutdown()
            engine.dispose()


@pytest.mark.parametrize(
    ("comp_outcome", "comp_residual", "expect_needs_reconcile"),
    [
        ("cleaned", (), False),
        ("partial", ("/etc/telegraf/telegraf.d/stackhand-remnant.conf",), True),
    ],
)
async def test_row10b_commit_rollback_reconciles_absent_and_compensates_with_journal_residuals(
    tmp_path: Path,
    comp_outcome: str,
    comp_residual: tuple[str, ...],
    expect_needs_reconcile: bool,
) -> None:
    """Row 10b: Definitive SQLite commit failure + independent read confirms row absent -> `internal_error` + single compensation (`rollback_timeout_s=60.0`) recording cleanup outcome & residuals in journal."""
    engine, repo, journal = make_sqlite_env(tmp_path, f"row10b_{comp_outcome}.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            manifest_spec = build_host_only_manifest()
            installer = ScriptedReconcilableInstaller(
                manifest_spec=manifest_spec,
                compensation_receipt=CompensationReceipt(
                    outcome=comp_outcome,  # type: ignore[arg-type]
                    residual=comp_residual,
                    detail=f"compensation-{comp_outcome}",
                ),
            )

            def _rollback_commit(_server_repo: ServerRepository, _intent: InstallIntent) -> Any:
                raise StorageUnavailableError("simulated rolled-back SQLite commit failure")

            entered_nodes: list[str] = []
            client = make_a05_client(
                make_single_card_steps(tags=("host",)),
                fixture_ref=f"a06-row10b-{comp_outcome}",
            )
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec=manifest_spec,
                commit_hook=_rollback_commit,
                fixed_server_id=f"srv-row10b-{comp_outcome}",
                utc_now=clock,
                is_fixture=True,
                fixture_ref=f"a06-row10b-{comp_outcome}",
                on_node_entered=lambda name, _st: entered_nodes.append(name),
            )
            assert deps.rollback_timeout_s == DEFAULT_ROLLBACK_TIMEOUT_S == 60.0
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            op_id = f"op-row10b-{comp_outcome}"
            sid, _ = await admit_and_start_add_session(mgr, host, operation_id=op_id)
            await send_add_confirm(mgr, sid, cmd_id=f"cmd-confirm-10b-{comp_outcome}")
            snap = await mgr.get_snapshot(sid)
            client.assert_complete()

            install_op_id = resolve_session_install_operation_id(
                journal,
                sid,
                admission_op_id=op_id,
            )
            assert snap.closed is not None and snap.closed.reason == "internal_error"
            assert entered_nodes == ["install_toolkit", "save_server"]
            assert installer.install_calls == [(install_op_id, f"srv-row10b-{comp_outcome}")]
            assert installer.compensate_calls == [(install_op_id, f"srv-row10b-{comp_outcome}")]
            assert repo.list_servers_public() == []
            assert repo.get_install_intent(install_op_id).status == "aborted"

            comp_steps = [
                ev.payload
                for ev in journal.list_events(scope_kind="session", scope_id=sid, kind="add.step")
                if ev.payload["step"] == "commit_compensate"
            ]
            assert len(comp_steps) == 1
            assert comp_steps[0]["outcome"] == comp_outcome
            assert comp_steps[0]["residual"] == list(comp_residual)
            assert comp_steps[0]["rollback_timeout_s"] == 60.0

            cp = runner.checkpointer.get_tuple({"configurable": {"thread_id": sid}})
            assert cp is not None
            cv = cp.checkpoint["channel_values"]
            assert cv["install_compensated"] is True
            assert cv["install_compensation_outcome"] == comp_outcome
            assert cv["install_residual"] == list(comp_residual)
            assert cv["needs_reconciliation"] is expect_needs_reconcile
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row10c_compensation_enforces_rollback_timeout_gracefully(tmp_path: Path) -> None:
    """Row 10c: Compensation exceeding `rollback_timeout_s` cleanly resolves to `unknown` + `needs_reconciliation=True`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row10c_comp_timeout.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            manifest_spec = build_host_only_manifest()
            installer = ScriptedReconcilableInstaller(
                manifest_spec=manifest_spec,
                compensate_sleep_s=0.4,
            )

            def _fail_commit(_server_repo: ServerRepository, _intent: InstallIntent) -> Any:
                raise StorageUnavailableError("commit rolled back")

            client = make_a05_client(make_single_card_steps(tags=("host",)), fixture_ref="a06-row10c")
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec=manifest_spec,
                commit_hook=_fail_commit,
                rollback_timeout_s=0.05,
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-row10c",
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            sid, _ = await admit_and_start_add_session(mgr, host, operation_id="op-row10c")
            await send_add_confirm(mgr, sid, cmd_id="cmd-confirm-10c")
            snap = await mgr.get_snapshot(sid)
            client.assert_complete()

            assert snap.closed is not None and snap.closed.reason == "internal_error"
            assert len(installer.compensate_calls) == 1
            cp = runner.checkpointer.get_tuple({"configurable": {"thread_id": sid}})
            assert cp is not None
            cv = cp.checkpoint["channel_values"]
            assert cv["install_compensated"] is True
            assert cv["install_compensation_outcome"] == "unknown"
            assert cv["needs_reconciliation"] is True
        finally:
            await mgr.shutdown()
            engine.dispose()


# ===========================================================================
# Check Row 11: Unsettled tx, foreign row at same IP, and unavailable SQLite -> 0 compensations!
# ===========================================================================


async def test_row11a_unsettled_commit_tx_zero_compensation(tmp_path: Path) -> None:
    """Row 11a: `UnsettledCommitTransactionError` (original tx may still commit) -> `internal_error` + `needs_reconciliation=True` + ZERO compensation."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row11a_unsettled.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            manifest_spec = build_host_only_manifest()
            installer = ScriptedReconcilableInstaller(manifest_spec=manifest_spec)

            def _unsettled_commit(_server_repo: ServerRepository, _intent: InstallIntent) -> Any:
                raise UnsettledCommitTransactionError("SQLite commit still in-flight")

            client = make_a05_client(make_single_card_steps(tags=("host",)), fixture_ref="a06-row11a")
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec=manifest_spec,
                commit_hook=_unsettled_commit,
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-row11a",
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            sid, _ = await admit_and_start_add_session(mgr, host, operation_id="op-row11a")
            await send_add_confirm(mgr, sid, cmd_id="cmd-confirm-11a")
            snap = await mgr.get_snapshot(sid)
            client.assert_complete()

            assert snap.closed is not None and snap.closed.reason == "internal_error"
            assert len(installer.install_calls) == 1
            assert installer.compensate_calls == []  # ZERO compensation!
            assert repo.list_servers_public() == []

            steps = [
                (ev.payload["step"], ev.payload["outcome"])
                for ev in journal.list_events(scope_kind="session", scope_id=sid, kind="add.step")
            ]
            assert ("commit_reconcile", "unsettled_transaction") in steps
            sys_errs = journal.list_events(scope_kind="session", scope_id=sid, kind="system.error")
            assert any(
                ev.payload["step"] == "commit_reconcile" and ev.payload["needs_reconciliation"] is True
                for ev in sys_errs
            )
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row11b_foreign_row_same_canonical_ip_zero_compensation(tmp_path: Path) -> None:
    """Row 11b: Foreign operation owns a server row at the same canonical IP -> `DuplicateServerIPError` -> `reconcile_commit` returns `foreign_conflict` -> `internal_error` + `needs_reconciliation=True` + ZERO compensation."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row11b_foreign_ip.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            manifest_spec = build_host_only_manifest()
            installer = ScriptedReconcilableInstaller(manifest_spec=manifest_spec)

            def _insert_foreign_row_then_commit(server_repo: ServerRepository, intent: InstallIntent) -> Any:
                # Concurrent/foreign operation commits a DIFFERENT server at the SAME canonical IP!
                seed_server_for_fixture_host(
                    server_repo,
                    host,
                    operation_id="op-foreign-owner",
                    session_id="sess-foreign-owner",
                    server_id="srv-foreign-owner",
                    server_name="Чужой Сервер",
                    ip=intent.ip,
                    short_desc="Запись чужой операции по тому же IP",
                    full_desc="Полное описание чужого сервера.",
                    tags=("host",),
                    tags_short_desc={"host": "Чужой хост."},
                    tags_full_desc={"host": "Чужой Linux-хост."},
                )
                return server_repo.commit_server_from_intent(
                    intent.operation_id,
                    intent.server_id,
                    ready_verified=True,
                )

            client = make_a05_client(make_single_card_steps(tags=("host",)), fixture_ref="a06-row11b")
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec=manifest_spec,
                commit_hook=_insert_foreign_row_then_commit,
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-row11b",
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                conn_ip="192.0.2.77",
                operation_id="op-row11b",
            )
            await send_add_confirm(mgr, sid, cmd_id="cmd-confirm-11b")
            snap = await mgr.get_snapshot(sid)
            client.assert_complete()

            install_op_id = resolve_session_install_operation_id(
                journal,
                sid,
                admission_op_id="op-row11b",
            )
            assert snap.closed is not None and snap.closed.reason == "internal_error"
            assert len(installer.install_calls) == 1
            assert installer.install_calls[0][0] == install_op_id
            assert installer.compensate_calls == []  # ZERO compensation — never destroy foreign resources!
            # Foreign server row remains intact!
            servers = repo.list_servers_public()
            assert len(servers) == 1
            assert servers[0]["server_id"] == "srv-foreign-owner"
            assert repo.get_install_intent(install_op_id).status == "unknown"

            steps = [
                (ev.payload["step"], ev.payload["outcome"])
                for ev in journal.list_events(scope_kind="session", scope_id=sid, kind="add.step")
            ]
            assert ("commit_reconcile", "foreign_conflict") in steps
            sys_errs = journal.list_events(scope_kind="session", scope_id=sid, kind="system.error")
            assert any(ev.payload["needs_reconciliation"] is True for ev in sys_errs)
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row11c_sqlite_outage_zero_compensation_and_json_app_log(tmp_path: Path) -> None:
    """Row 11c: Full SQLite outage during `save_server` -> `internal_error` + `needs_reconciliation=True`, ZERO compensation, and structured JSON diagnostic logged to application JSON log file (with zero SSH key leakage)."""
    db_file = tmp_path / "row11c_outage.sqlite"
    log_file = tmp_path / "row11c_app.jsonl"
    app_logger = configure_json_file_logger(log_file, logger_name="stackhand.test.row11c")
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client", fallback_logger=app_logger)

    def _break_sqlite_on_commit(server_repo: ServerRepository, _intent: InstallIntent) -> Any:
        server_repo.engine.dispose()
        # Remove SQLite files and replace DB path with a directory so even brand-new connections fail!
        for suffix in ("", "-wal", "-shm"):
            p = Path(f"{db_file}{suffix}")
            if p.exists():
                p.unlink()
        db_file.mkdir()
        raise StorageUnavailableError("SQLite storage became unreachable during commit.")

    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            manifest_spec = build_host_only_manifest()
            installer = ScriptedReconcilableInstaller(manifest_spec=manifest_spec)

            client = make_a05_client(make_single_card_steps(tags=("host",)), fixture_ref="a06-row11c")
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec=manifest_spec,
                commit_hook=_break_sqlite_on_commit,
                fixed_server_id="srv-row11c",
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-row11c",
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            sid, raw_key = await admit_and_start_add_session(mgr, host, operation_id="op-row11c")
            await send_add_confirm(mgr, sid, cmd_id="cmd-confirm-11c")
            snap = await mgr.get_snapshot(sid)
            client.assert_complete()

            # Session surfaced `internal_error` cleanly in-memory even during total SQLite outage!
            assert snap.closed is not None and snap.closed.reason == "internal_error"
            assert len(installer.install_calls) == 1
            assert installer.compensate_calls == []  # ZERO compensation on DB outage!

            # Verify structured JSON app log captured `needs_reconciliation=True` & op/server IDs with ZERO SSH key!
            assert log_file.exists()
            raw_lines = [line for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]
            assert len(raw_lines) >= 1
            fallback_records: list[dict[str, Any]] = []
            for line in raw_lines:
                outer = json.loads(line)
                if isinstance(outer.get("message"), str) and outer["message"].startswith("{"):
                    fallback_records.append(json.loads(outer["message"]))
                else:
                    fallback_records.append(outer)
            def _is_commit_reconcile_fallback(rec: dict[str, Any]) -> bool:
                if rec.get("event") != "system.error.fallback":
                    return False
                if rec.get("needs_reconciliation") is not True:
                    return False
                if rec.get("step") != "commit_reconcile":
                    return False
                if rec.get("fallback") is True:
                    # O-01/U strict SafeLogRecord schema (no arbitrary `context` dict)
                    return (
                        rec.get("seq") is None
                        and rec.get("scope_kind") == "session"
                        and rec.get("scope_id") == sid
                        and bool(rec.get("reason_code"))
                    )
                ctx = rec.get("context", {})
                install_op_id_11c = installer.install_calls[0][0]
                return (
                    isinstance(ctx, dict)
                    and ctx.get("operation_id") == install_op_id_11c
                    and ctx.get("server_id") == "srv-row11c"
                    and ctx.get("reconcile_status") == "storage_unavailable"
                )

            assert any(_is_commit_reconcile_fallback(rec) for rec in fallback_records)
            assert_no_ssh_key_in_observability(raw_key, log_file=log_file)
        finally:
            await mgr.shutdown()
            close_logger_handlers(app_logger)
            engine.dispose()


# ===========================================================================
# RD-005 Timeouts, Two-Node Separation, Strict Msgpack & Post-Restart U09 Interop
# ===========================================================================


async def test_rd005_timeouts_node_separation_strict_msgpack_and_zero_ssh_leak(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify RD-005 timeouts (120.0 / 60.0 separate from 30.0), genuine 2-node graph split (`install_toolkit` -> `save_server`), zero warnings under `LANGGRAPH_STRICT_MSGPACK=true`, and zero SSH key leakage in checkpoint."""
    monkeypatch.setenv("LANGGRAPH_STRICT_MSGPACK", "true")

    assert DEFAULT_ADD_INSTALL_TIMEOUT_S == DEFAULT_INSTALL_TIMEOUT_S == 120.0
    assert DEFAULT_ADD_ROLLBACK_TIMEOUT_S == DEFAULT_ROLLBACK_TIMEOUT_S == 60.0

    engine, repo, journal = make_sqlite_env(tmp_path, "rd005_strict_msgpack.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            manifest_spec = build_host_only_manifest()
            installer = ScriptedReconcilableInstaller(manifest_spec=manifest_spec)
            client = make_a05_client(
                make_single_card_steps(tags=("host",)),
                fixture_ref="a06-rd005-msgpack",
            )
            clock = step_utc_clock()

            # Validate bad timeouts fail fast
            with pytest.raises(ValueError, match="install_timeout_s"):
                AddGraphDeps(
                    turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                    install_timeout_s=0.0,
                )
            with pytest.raises(ValueError, match="rollback_timeout_s"):
                AddGraphDeps(
                    turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                    rollback_timeout_s=True,  # type: ignore[arg-type]
                )

            # Observe DB state AT THE EXACT BOUNDARY entering `save_server`!
            boundary_observations: dict[str, Any] = {}

            def _observe_node(name: str, st: Any) -> None:
                if name == "save_server":
                    boundary_observations["servers_before_save"] = repo.list_servers_public()
                    boundary_observations["verified_install"] = st.get("verified_install")

            raw_key = host.user_key.export_private_key().decode("utf-8")
            creds = TransportCredentials(
                ip="192.0.2.88",
                user=host.allowed_user,
                _ssh_key=SecretStr(raw_key),
                operation_id="op-rd005-mp",
            )
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                server_repo=repo,
                journal=journal,
                installer=installer,
                transport_credentials=creds,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec=manifest_spec,
                fixed_server_id="srv-rd005-mp",
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-rd005-msgpack",
                on_node_entered=_observe_node,
            )
            assert deps.install_timeout_s == 120.0
            assert deps.rollback_timeout_s == 60.0
            assert deps.ssh_check_timeout_s == 30.0

            # Structural graph proof: `wait_card`, `install_toolkit`, `save_server` are distinct StateGraph nodes!
            graph_builder = build_add_graph(deps)
            assert {"wait_card", "install_toolkit", "save_server"}.issubset(set(graph_builder.nodes))

            cp = InMemorySaver()
            compiled = compile_add_graph(deps, checkpointer=cp)
            cfg = {"configurable": {"thread_id": "sess-rd005-mp"}}

            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                out1 = await compiled.ainvoke(
                    {
                        "session_id": "sess-rd005-mp",
                        "operation_id": "op-rd005-mp",
                        "form_ip": "192.0.2.88",
                        "form_user": host.allowed_user,
                        "form_description": "Сервер проверки строгой сериализации",
                    },
                    config=cfg,
                )
                wid = out1["__interrupt__"][0].value["wait_id"]
                out2 = await compiled.ainvoke(
                    Command(resume={"type": "confirm", "wait_id": wid, "command_id": "cmd-mp"}),
                    config=cfg,
                )
            client.assert_complete()

            msgpack_warnings = [
                w
                for w in caught
                if "msgpack" in str(w.message).lower() or "deserializ" in str(w.message).lower()
            ]
            assert msgpack_warnings == []
            assert out2["close_reason"] == "added"

            # Prove `save_server` was truly entered AFTER `install_toolkit` verified `ready` and BEFORE commit!
            assert boundary_observations["servers_before_save"] == []
            verified = verified_install_from_dict(boundary_observations["verified_install"])
            assert verified is not None
            assert verified.ready_verified is True
            assert verified.operation_id == "op-rd005-mp"
            assert verified.server_id == "srv-rd005-mp"

            # After `save_server` finished, exactly 1 server row exists in SQLite.
            assert len(repo.list_servers_public()) == 1

            # Verify zero SSH key material in checkpoint and journal!
            saved_cp = cp.get_tuple({"configurable": {"thread_id": "sess-rd005-mp"}})
            assert saved_cp is not None
            assert_no_ssh_key_in_observability(
                raw_key,
                engine=engine,
                checkpoint_values=saved_cp.checkpoint["channel_values"],
            )
        finally:
            engine.dispose()


async def test_post_restart_interop_with_u09_reconcile_interrupted_intent(tmp_path: Path) -> None:
    """An `InstallIntent` persisted by `add_graph`'s `install_toolkit` is 100% interoperable with U09 `InstallCommitCoordinator.reconcile_interrupted_intent` after restart (`install_started=False`)."""
    engine, repo, journal = make_sqlite_env(tmp_path, "post_restart_interop.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(
                host,
                nginx_active=True,
                allowed_profiles=("host", "web"),
            )
            portal_manifest = build_portal_web_manifest(manifest_version="v0.4-min", source_v="1")

            # Process 1: `install_toolkit` persists intent, runs install once, then gets interrupted/killed mid-install!
            install_started = asyncio.Event()
            never_finish = asyncio.Event()
            installer_before_crash = ScriptedReconcilableInstaller(
                manifest_spec=portal_manifest,
                install_started=install_started,
                install_release=never_finish,
            )
            client = make_a05_client(
                make_single_card_steps(
                    tags=("host", "web"),
                    server_name="Портал После Рестарта",
                    short_desc="Веб-сервер портала после перезапуска",
                ),
                fixture_ref="a06-post-restart",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 9, 0, 0, tzinfo=UTC))
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec=portal_manifest,
                fixed_server_id="srv-restart-01",
                inspected_on_factory=lambda: date(2026, 12, 8),
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-post-restart",
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer_before_crash,
            )

            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                operation_id="op-restart-01",
                applicable_profiles=("host", "web"),
            )
            await send_add_confirm(mgr, sid, cmd_id="cmd-restart-confirm", wait_background=False)
            await asyncio.wait_for(install_started.wait(), timeout=5.0)
            # Simulate abrupt process shutdown mid-install (no close event fabricated!).
            await mgr.shutdown()
            client.assert_complete()

            # Before restart reconciliation: intent exists in SQLite with exact portal manifest spec, 0 servers!
            install_op_id = resolve_session_install_operation_id(
                journal,
                sid,
                admission_op_id="op-restart-01",
                fallback_install_op_id=installer_before_crash.install_calls[0][0],
            )
            assert installer_before_crash.install_calls == [(install_op_id, "srv-restart-01")]
            persisted_intent = repo.get_install_intent(install_op_id)
            assert persisted_intent.server_id == "srv-restart-01"
            assert persisted_intent.install_spec == portal_manifest.to_install_spec_dict()
            assert repo.list_servers_public() == []

            # Process 2: U09 `InstallCommitCoordinator.reconcile_interrupted_intent` reconciles WITHOUT restarting install!
            reconciler_after_restart = ScriptedReconcilableInstaller(
                manifest_spec=portal_manifest,
                reconcile_receipt_factory=lambda intent: InstallReceipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome="ready",
                    records=ready_records_for(portal_manifest),
                    applied=("write_cfg", "start_service", "verify_ready"),
                    residual=(),
                ),
            )
            coordinator = InstallCommitCoordinator(
                servers=repo,
                journal=journal,
                installer=reconciler_after_restart,
            )
            outcome = await coordinator.reconcile_interrupted_intent(install_op_id)

            assert outcome.install_started is False
            assert outcome.resolved_outcome == "added"
            assert outcome.needs_reconciliation is False
            assert reconciler_after_restart.install_calls == []  # ZERO fresh install starts!
            assert reconciler_after_restart.reconcile_calls == [(install_op_id, "srv-restart-01")]
            assert len(repo.list_servers_public()) == 1
            assert repo.get_server_public("srv-restart-01")["server_name"] == "Портал После Рестарта"
            assert repo.get_server_lifecycle_meta("srv-restart-01").operation_id == install_op_id
        finally:
            engine.dispose()


@pytest.mark.parametrize(
    "import_stmt",
    [
        "import stackhand.app.install, stackhand.agents",
        "import stackhand.agents, stackhand.app.install",
        "import stackhand.agents.add_graph, stackhand.app.install, stackhand.app.api",
        "import stackhand.app.api, stackhand.app.install, stackhand.agents.add_graph",
    ],
)
def test_subprocess_no_circular_imports_with_app_install(import_stmt: str) -> None:
    """Importing `stackhand.app.install`, `stackhand.agents`, `add_graph`, and `app.api` succeeds in every order."""
    proc = subprocess.run(
        [sys.executable, "-c", import_stmt],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Import failed for `{import_stmt}`:\n{proc.stderr}"
