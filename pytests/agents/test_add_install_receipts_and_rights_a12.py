"""Phase A-06 tests: Check Rows 5, 6, 7, 8, and 9 (intent failure, revoked rights, failed_clean/failed_residual, portal dual-input receipts, bad/foreign/contradictory receipts, and unknown/lost-response reconciliation)."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    DEFAULT_ADD_INSTALL_POLICIES,
    AddGraphDeps,
    build_add_graph,
)
from stackhand.app.graph_adapter import InstallReceipt, LangGraphSessionRunner
from stackhand.app.install import H04RightsRechecker
from stackhand.app.schemas import ConfirmInput, SessionInputRequest
from stackhand.app.servers import StorageUnavailableError
from stackhand.app.sessions import SessionManager
from stackhand.handles import Connection, HostReader
from stackhand.inference import TurnRunner

from .helpers_a05 import (
    admit_and_start_add_session,
    configure_inspection_host,
    get_real_qwen38_gate,
    make_a05_client,
    make_add_connection_factory,
    make_add_host_context_factory,
    make_sqlite_env,
    send_add_confirm,
    step_utc_clock,
)
from .helpers_a06 import (
    PlainNonReconcilableInstaller,
    ScriptedReconcilableInstaller,
    build_host_only_manifest,
    build_portal_web_manifest,
    make_single_card_steps,
    ready_records_for,
    resolve_session_install_operation_id,
)


def _make_fixture_rights_rechecker(host: FixtureHost) -> H04RightsRechecker:
    """Build real U09 `H04RightsRechecker` targeting local `FixtureHost` AsyncSSH."""

    def _reader_factory(conn: Connection, delay: float) -> HostReader:
        mapped = Connection(
            host="127.0.0.1",
            user=conn.user,
            private_key=conn.private_key,
            known_hosts=conn.known_hosts,
            port=host.port,
        )
        return HostReader(mapped, retry_delay_s=delay)

    return H04RightsRechecker(
        known_hosts=str(host.known_hosts_path),
        policies=DEFAULT_ADD_INSTALL_POLICIES,
        port=host.port,
        timeout_s=10.0,
        retry_delay_s=0.01,
        reader_factory=_reader_factory,
    )


# ===========================================================================
# Check Row 5a: Intent persistence failure -> internal_error, 0 H calls
# ===========================================================================


async def test_row5a_intent_save_failure_aborts_before_host_mutation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Row 5a: Failure saving InstallIntent aborts with `internal_error` before any H call; host and server list untouched."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row5a_intent_fail.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            installer = ScriptedReconcilableInstaller()
            entered_nodes: list[str] = []
            client = make_a05_client(make_single_card_steps(tags=("host",)), fixture_ref="a06-row5a")
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-row5a",
                on_node_entered=lambda name, _st: entered_nodes.append(name),
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            sid, _ = await admit_and_start_add_session(mgr, host, operation_id="op-row5a")

            # Fail `create_install_intent` strictly on confirm!
            def _fail_create_intent(*args: Any, **kwargs: Any) -> Any:
                _ = (args, kwargs)
                raise StorageUnavailableError("simulated SQLite intent write failure")

            monkeypatch.setattr(repo, "create_install_intent", _fail_create_intent)

            await send_add_confirm(mgr, sid, cmd_id="cmd-confirm-5a")
            snap = await mgr.get_snapshot(sid)
            client.assert_complete()

            assert snap.closed is not None and snap.closed.reason == "internal_error"
            assert installer.install_calls == []
            assert installer.reconcile_calls == []
            assert installer.compensate_calls == []
            assert entered_nodes == ["install_toolkit"]  # save_server NEVER entered!
            assert repo.list_servers_public() == []

            sys_errs = journal.list_events(scope_kind="session", scope_id=sid, kind="system.error")
            assert len(sys_errs) >= 1
            assert any(
                ev.payload["step"] == "intent_saved" and ev.payload["needs_reconciliation"] is False
                for ev in sys_errs
            )
        finally:
            await mgr.shutdown()
            engine.dispose()


# ===========================================================================
# Check Row 5b: Rights revoked after consent -> failed_clean & install_failed
# ===========================================================================


@pytest.mark.parametrize("use_explicit_h04_rechecker", [True, False])
async def test_row5b_rights_revoked_after_confirm_h04_rechecker_and_host_reader(
    tmp_path: Path,
    use_explicit_h04_rechecker: bool,
) -> None:
    """Row 5b: Revoking passwordless sudo after card shown (before first host change) yields `failed_clean` + `install_failed`, 0 H calls, untouched host/server list (both `H04RightsRechecker` and default `HostReader`)."""
    engine, repo, journal = make_sqlite_env(
        tmp_path,
        f"row5b_revoked_{int(use_explicit_h04_rechecker)}.sqlite",
    )
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            installer = ScriptedReconcilableInstaller()
            entered_nodes: list[str] = []
            client = make_a05_client(
                make_single_card_steps(tags=("host",)),
                fixture_ref="a06-row5b",
            )
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                rights_rechecker=_make_fixture_rights_rechecker(host)
                if use_explicit_h04_rechecker
                else None,
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-row5b",
                on_node_entered=lambda name, _st: entered_nodes.append(name),
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            op_id = f"op-row5b-{int(use_explicit_h04_rechecker)}"
            sid, _ = await admit_and_start_add_session(mgr, host, operation_id=op_id)
            snap_card = await mgr.get_snapshot(sid)
            assert snap_card.pending is not None and snap_card.pending.kind == "card"

            # Revoke install rights on the real FixtureHost AFTER card is shown!
            host.allowed_sudo_steps.clear()

            await send_add_confirm(mgr, sid, cmd_id="cmd-confirm-5b")
            snap = await mgr.get_snapshot(sid)
            client.assert_complete()

            install_op_id = resolve_session_install_operation_id(
                journal,
                sid,
                admission_op_id=op_id,
            )
            assert snap.closed is not None and snap.closed.reason == "install_failed"
            assert installer.install_calls == []
            assert installer.reconcile_calls == []
            assert installer.compensate_calls == []
            assert entered_nodes == ["install_toolkit"]  # save_server NEVER entered!
            assert repo.list_servers_public() == []
            assert repo.get_install_intent(install_op_id).status == "failed_clean"

            steps = [
                (ev.payload["step"], ev.payload["outcome"])
                for ev in journal.list_events(scope_kind="session", scope_id=sid, kind="add.step")
            ]
            assert ("intent_saved", "saved") in steps
            assert ("recheck_rights", "failed_clean") in steps
            assert ("install", "started") not in steps
        finally:
            await mgr.shutdown()
            engine.dispose()


# ===========================================================================
# Check Row 6: Duplicate confirm under failed_clean & failed_residual
# ===========================================================================


@pytest.mark.parametrize("failure_mode", ["failed_clean", "failed_residual"])
async def test_row6_duplicate_confirm_failed_clean_and_failed_residual_warning(
    tmp_path: Path,
    failure_mode: str,
) -> None:
    """Row 6: Deliver `confirm` twice under `failed_clean` and `failed_residual` -> 1 H call, 0 server rows, `install_failed`; `failed_residual` surfaces residual warning in user message and journal."""
    engine, repo, journal = make_sqlite_env(tmp_path, f"row6_{failure_mode}.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            install_started = asyncio.Event()
            install_release = asyncio.Event()
            residual_paths = (
                ("/etc/telegraf/telegraf.d/stackhand-host.conf", "/var/log/stackhand/tmp.log")
                if failure_mode == "failed_residual"
                else ()
            )

            def _receipt_factory(intent: Any) -> InstallReceipt:
                return InstallReceipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome=failure_mode,  # type: ignore[arg-type]
                    applied=("write_config", "start_service"),
                    residual=residual_paths,
                    failure_step="start_service",
                )

            installer = ScriptedReconcilableInstaller(
                install_receipt_factory=_receipt_factory,
                install_started=install_started,
                install_release=install_release,
            )
            entered_nodes: list[str] = []
            client = make_a05_client(
                make_single_card_steps(tags=("host",)),
                fixture_ref=f"a06-row6-{failure_mode}",
            )
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                utc_now=clock,
                is_fixture=True,
                fixture_ref=f"a06-row6-{failure_mode}",
                on_node_entered=lambda name, _st: entered_nodes.append(name),
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            op_id = f"op-row6-{failure_mode}"
            sid, _ = await admit_and_start_add_session(mgr, host, operation_id=op_id)
            snap_card = await mgr.get_snapshot(sid)
            assert snap_card.pending is not None and snap_card.pending.kind == "card"
            wid = snap_card.pending.id

            req = SessionInputRequest(
                command_id=f"cmd-confirm-{failure_mode}",
                input=ConfirmInput(kind="confirm", wait_id=wid),
            )
            r1, r2 = await asyncio.gather(
                mgr.submit_input(sid, req),
                mgr.submit_input(sid, req),
            )
            assert r1 == r2
            await asyncio.wait_for(install_started.wait(), timeout=5.0)
            install_release.set()
            await mgr.wait_for_background_step(sid)

            # Replay after close also returns identical receipt without calling H again.
            r3 = await mgr.submit_input(sid, req)
            assert r3 == r1
            snap = await mgr.get_snapshot(sid)
            client.assert_complete()

            install_op_id = resolve_session_install_operation_id(
                journal,
                sid,
                admission_op_id=op_id,
            )
            assert snap.closed is not None and snap.closed.reason == "install_failed"
            assert len(installer.install_calls) == 1
            assert installer.install_calls[0][0] == install_op_id
            assert installer.compensate_calls == []
            assert entered_nodes == ["install_toolkit"]  # save_server NEVER entered!
            assert repo.list_servers_public() == []
            assert repo.get_install_intent(install_op_id).status == failure_mode

            # Inspect final user message & journal `add.step`
            final_msg = snap.events[-2].data
            assert final_msg.kind == "message"
            install_steps = [
                ev.payload
                for ev in journal.list_events(scope_kind="session", scope_id=sid, kind="add.step")
                if ev.payload["step"] == "install" and ev.payload["outcome"] == failure_mode
            ]
            assert len(install_steps) == 1
            assert install_steps[0]["failure_step"] == "start_service"
            assert install_steps[0]["applied"] == ["write_config", "start_service"]
            if failure_mode == "failed_residual":
                assert install_steps[0]["residual"] == list(residual_paths)
                assert "остались" in final_msg.text.lower() or "предупреждение" in final_msg.text.lower()
                assert "/etc/telegraf/telegraf.d/stackhand-host.conf" in final_msg.text
            else:
                assert install_steps[0]["residual"] == []
        finally:
            await mgr.shutdown()
            engine.dispose()


# ===========================================================================
# Check Row 7: `portal` dual mandatory web_errors (`input="front"` & `input="api"`) -> valid ready -> 1 save
# ===========================================================================


async def test_row7_portal_dual_input_front_and_api_valid_ready_commits_once(
    tmp_path: Path,
) -> None:
    """Row 7: `portal` site with two mandatory journals (`input="front"` and `input="api"`, `profile="web"`, `src="web_errors"`, `kind="event"`, `v="1"`, `observed="2026-12-08T09:00:00+03:00"`, `new_write=true`) + other mandatory sources -> valid `ready` permits 1 save (`added`)."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row7_portal_ready.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(
                host,
                nginx_active=True,
                allowed_profiles=("host", "web"),
            )
            portal_manifest = build_portal_web_manifest(manifest_version="v0.4-min", source_v="1")

            def _portal_ready_receipt(intent: Any) -> InstallReceipt:
                return InstallReceipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome="ready",
                    records=(
                        {
                            "profile": "host",
                            "src": "cpu",
                            "kind": "periodic",
                            "v": "1",
                            "observed": "2026-12-08T09:00:00+03:00",
                            "new_write": True,
                        },
                        {
                            "profile": "web",
                            "src": "web_errors",
                            "kind": "event",
                            "v": "1",
                            "site": "portal",
                            "input": "front",
                            "observed": "2026-12-08T09:00:00+03:00",
                            "new_write": True,
                        },
                        {
                            "profile": "web",
                            "src": "web_errors",
                            "kind": "event",
                            "v": "1",
                            "site": "portal",
                            "input": "api",
                            "observed": "2026-12-08T09:00:00+03:00",
                            "new_write": True,
                        },
                        {
                            "profile": "web",
                            "src": "web_probes",
                            "kind": "periodic",
                            "v": "1",
                            "site": "portal",
                            "observed": "2026-12-08T09:00:00+03:00",
                            "new_write": True,
                        },
                    ),
                    applied=("write_host_cfg", "write_web_portal_cfg", "start_service", "verify_ready"),
                    residual=(),
                    failure_step=None,
                )

            installer = ScriptedReconcilableInstaller(
                manifest_spec=portal_manifest,
                install_receipt_factory=_portal_ready_receipt,
            )
            entered_nodes: list[str] = []
            manifest_factory_calls: list[str] = []

            def _manifest_factory(payload: Any) -> Any:
                manifest_factory_calls.append(payload.operation_id)
                return portal_manifest

            client = make_a05_client(
                make_single_card_steps(
                    tags=("host", "web"),
                    server_name="Портал Веб 01",
                    short_desc="Веб-сервер сайта portal (front и api)",
                ),
                fixture_ref="a06-row7",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 9, 0, 0, tzinfo=UTC))
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec_factory=_manifest_factory,
                fixed_server_id="srv-portal-01",
                inspected_on_factory=lambda: date(2026, 12, 8),
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-row7",
                on_node_entered=lambda name, _st: entered_nodes.append(name),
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
                operation_id="op-row7-portal",
                applicable_profiles=("host", "web"),
            )
            await send_add_confirm(mgr, sid, cmd_id="cmd-confirm-row7")
            snap = await mgr.get_snapshot(sid)
            client.assert_complete()

            install_op_id = resolve_session_install_operation_id(
                journal,
                sid,
                admission_op_id="op-row7-portal",
            )
            assert snap.closed is not None and snap.closed.reason == "added"
            assert manifest_factory_calls == [install_op_id]
            assert entered_nodes == ["install_toolkit", "save_server"]
            assert installer.install_calls == [(install_op_id, "srv-portal-01")]
            assert len(repo.list_servers_public()) == 1
            assert repo.get_server_lifecycle_meta("srv-portal-01").operation_id == install_op_id
            detail = repo.get_server_public("srv-portal-01")
            assert detail["server_name"] == "Портал Веб 01"
            assert detail["tags"] == ["host", "web"]
        finally:
            await mgr.shutdown()
            engine.dispose()


# ===========================================================================
# Check Row 8: Duplicate `front` (missing `api`), foreign IDs, contradictory `ready` -> 0 saves, 0 cleanups
# ===========================================================================


@pytest.mark.parametrize(
    ("case_name", "expected_reason"),
    [
        ("duplicate_front_missing_api", "missing_required_evidence"),
        ("api_new_write_false", "missing_required_evidence"),
        ("foreign_server_id", "receipt_identity_mismatch"),
        ("foreign_operation_id", "receipt_identity_mismatch"),
        ("ready_with_residual", "ready_has_non_empty_residual"),
        ("ready_with_failure_step", "ready_must_omit_failure_step"),
    ],
)
async def test_row8_duplicate_front_foreign_ids_and_contradictory_ready_block_save_and_cleanup(
    tmp_path: Path,
    case_name: str,
    expected_reason: str,
) -> None:
    """Row 8: Replacing `api` with a second `front`, foreign `server_id`/`operation_id`, `new_write=False`, or contradictory `ready` (non-empty `residual` or `failure_step`) blocks `save_server` AND blocks automatic cleanup before reconciliation."""
    engine, repo, journal = make_sqlite_env(tmp_path, f"row8_{case_name}.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(
                host,
                nginx_active=True,
                allowed_profiles=("host", "web"),
            )
            portal_manifest = build_portal_web_manifest(manifest_version="v0.4-min", source_v="1")

            def _bad_receipt_factory(intent: Any) -> InstallReceipt:
                valid_records = list(ready_records_for(portal_manifest))
                if case_name == "duplicate_front_missing_api":
                    # Replace the `api` evidence with a SECOND `front` evidence!
                    bad_records = [
                        (
                            {**rec, "input": "front"}
                            if rec.get("input") == "api"
                            else rec
                        )
                        for rec in valid_records
                    ]
                    return InstallReceipt(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        outcome="ready",
                        records=tuple(bad_records),
                        applied=("write_cfg", "start_service"),
                        residual=(),
                    )
                if case_name == "api_new_write_false":
                    bad_records = [
                        (
                            {**rec, "new_write": False}
                            if rec.get("input") == "api"
                            else rec
                        )
                        for rec in valid_records
                    ]
                    return InstallReceipt(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        outcome="ready",
                        records=tuple(bad_records),
                        applied=("write_cfg", "start_service"),
                        residual=(),
                    )
                if case_name == "foreign_server_id":
                    return InstallReceipt(
                        operation_id=intent.operation_id,
                        server_id="srv-foreign-other",
                        outcome="ready",
                        records=tuple(valid_records),
                        applied=("write_cfg", "start_service"),
                        residual=(),
                    )
                if case_name == "foreign_operation_id":
                    return InstallReceipt(
                        operation_id="op-foreign-other",
                        server_id=intent.server_id,
                        outcome="ready",
                        records=tuple(valid_records),
                        applied=("write_cfg", "start_service"),
                        residual=(),
                    )
                if case_name == "ready_with_residual":
                    return InstallReceipt(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        outcome="ready",
                        records=tuple(valid_records),
                        applied=("write_cfg", "start_service"),
                        residual=("/etc/telegraf/telegraf.d/orphan.conf",),
                    )
                # case_name == "ready_with_failure_step"
                return InstallReceipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome="ready",
                    records=tuple(valid_records),
                    applied=("write_cfg", "start_service"),
                    residual=(),
                    failure_step="verify_ready",
                )

            # PlainNonReconcilableInstaller has NO reconcile_install -> guarantees unconfirmed state!
            installer = PlainNonReconcilableInstaller(install_receipt_factory=_bad_receipt_factory)
            entered_nodes: list[str] = []
            client = make_a05_client(
                make_single_card_steps(tags=("host", "web")),
                fixture_ref=f"a06-row8-{case_name}",
            )
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec=portal_manifest,
                utc_now=clock,
                is_fixture=True,
                fixture_ref=f"a06-row8-{case_name}",
                on_node_entered=lambda name, _st: entered_nodes.append(name),
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            op_id = f"op-row8-{case_name}"
            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                operation_id=op_id,
                applicable_profiles=("host", "web"),
            )
            await send_add_confirm(mgr, sid, cmd_id=f"cmd-row8-{case_name}")
            snap = await mgr.get_snapshot(sid)
            client.assert_complete()

            # ZERO saves (`save_server` never entered!), ZERO automatic compensations, needs_reconciliation=True!
            install_op_id = resolve_session_install_operation_id(
                journal,
                sid,
                admission_op_id=op_id,
            )
            assert snap.closed is not None and snap.closed.reason == "internal_error"
            assert len(installer.install_calls) == 1
            assert installer.install_calls[0][0] == install_op_id
            assert installer.compensate_calls == []
            assert entered_nodes == ["install_toolkit"]
            assert repo.list_servers_public() == []
            assert repo.get_install_intent(install_op_id).status == "unknown"

            unknown_steps = [
                ev.payload
                for ev in journal.list_events(scope_kind="session", scope_id=sid, kind="add.step")
                if ev.payload["step"] == "install" and ev.payload["outcome"] == "unknown"
            ]
            assert len(unknown_steps) == 1
            assert unknown_steps[0]["reason"] == expected_reason
            if case_name in ("duplicate_front_missing_api", "api_new_write_false"):
                missing = unknown_steps[0]["missing_sources"]
                assert any("input=api" in item for item in missing)

            sys_errs = journal.list_events(scope_kind="session", scope_id=sid, kind="system.error")
            assert any(ev.payload["needs_reconciliation"] is True for ev in sys_errs)
        finally:
            await mgr.shutdown()
            engine.dispose()


# ===========================================================================
# Check Row 9: Lost response / timeout / `unknown` -> exact-operation reconciliation
# ===========================================================================


@pytest.mark.parametrize(
    ("trigger", "reconcile_outcome", "expected_close", "expect_save_node", "expect_needs_reconcile"),
    [
        ("lost_exception", "ready", "added", True, False),
        ("timeout", "failed_clean", "install_failed", False, False),
        ("unknown_receipt", "failed_residual", "install_failed", False, False),
        ("unknown_receipt", "unknown", "internal_error", False, True),
    ],
)
async def test_row9_lost_response_timeout_and_unknown_reconcile_matrix(
    tmp_path: Path,
    trigger: str,
    reconcile_outcome: str,
    expected_close: str,
    expect_save_node: bool,
    expect_needs_reconcile: bool,
) -> None:
    """Row 9: Lost H response (exception/timeout) or `unknown` triggers exact-operation `reconcile_install` without retrying install; reconciled `ready` -> `save_server` -> `added`; reconciled failure -> `install_failed`; still `unknown` -> `internal_error` + `needs_reconciliation=True` with 0 saves & 0 cleanups."""
    engine, repo, journal = make_sqlite_env(tmp_path, f"row9_{trigger}_{reconcile_outcome}.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            manifest_spec = build_host_only_manifest()

            def _reconcile_factory(intent: Any) -> InstallReceipt:
                if reconcile_outcome == "ready":
                    return InstallReceipt(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        outcome="ready",
                        records=ready_records_for(manifest_spec),
                        applied=("write_config", "start_service", "verify_ready"),
                        residual=(),
                    )
                if reconcile_outcome == "failed_clean":
                    return InstallReceipt(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        outcome="failed_clean",
                        applied=("write_config",),
                        residual=(),
                        failure_step="start_service",
                    )
                if reconcile_outcome == "failed_residual":
                    return InstallReceipt(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        outcome="failed_residual",
                        applied=("write_config",),
                        residual=("/etc/telegraf/telegraf.d/leftover.conf",),
                        failure_step="verify_ready",
                    )
                return InstallReceipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome="unknown",
                    failure_step="host_unreachable",
                )

            installer_kwargs: dict[str, Any] = {
                "manifest_spec": manifest_spec,
                "reconcile_receipt_factory": _reconcile_factory,
            }
            if trigger == "lost_exception":
                installer_kwargs["install_raise"] = ConnectionError("SSH channel lost mid-install")
            elif trigger == "timeout":
                installer_kwargs["install_sleep_s"] = 0.4
            else:
                installer_kwargs["install_receipt_factory"] = lambda intent: InstallReceipt(
                    operation_id=intent.operation_id,
                    server_id=intent.server_id,
                    outcome="unknown",
                    failure_step="verify_ready",
                )

            installer = ScriptedReconcilableInstaller(**installer_kwargs)
            entered_nodes: list[str] = []
            client = make_a05_client(
                make_single_card_steps(tags=("host",)),
                fixture_ref=f"a06-row9-{trigger}-{reconcile_outcome}",
            )
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec=manifest_spec,
                install_timeout_s=0.05 if trigger == "timeout" else 120.0,
                utc_now=clock,
                is_fixture=True,
                fixture_ref=f"a06-row9-{trigger}-{reconcile_outcome}",
                on_node_entered=lambda name, _st: entered_nodes.append(name),
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            op_id = f"op-row9-{trigger}-{reconcile_outcome}"
            sid, _ = await admit_and_start_add_session(mgr, host, operation_id=op_id)
            await send_add_confirm(mgr, sid, cmd_id=f"cmd-row9-{trigger}")
            snap = await mgr.get_snapshot(sid)
            client.assert_complete()

            # Installer called AT MOST ONCE; reconcile called ONCE for exact same (op_id, server_id)!
            assert snap.closed is not None and snap.closed.reason == expected_close
            assert len(installer.install_calls) == 1
            assert len(installer.reconcile_calls) == 1
            assert installer.reconcile_calls == installer.install_calls
            assert installer.compensate_calls == []

            if expect_save_node:
                assert entered_nodes == ["install_toolkit", "save_server"]
                assert len(repo.list_servers_public()) == 1
            else:
                assert entered_nodes == ["install_toolkit"]
                assert repo.list_servers_public() == []

            if reconcile_outcome == "failed_residual":
                final_msg = snap.events[-2].data
                assert final_msg.kind == "message"
                assert "/etc/telegraf/telegraf.d/leftover.conf" in final_msg.text

            if expect_needs_reconcile:
                sys_errs = journal.list_events(
                    scope_kind="session", scope_id=sid, kind="system.error"
                )
                assert any(ev.payload["needs_reconciliation"] is True for ev in sys_errs)
                cp = runner.checkpointer.get_tuple({"configurable": {"thread_id": sid}})
                assert cp is not None
                assert cp.checkpoint["channel_values"]["needs_reconciliation"] is True
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row8_and_row9_reconcile_rejects_foreign_id_and_scrubs_ssh_key_from_faults(
    tmp_path: Path,
) -> None:
    """Reconciled foreign receipt is still rejected (0 saves, 0 cleanups), and SSH key embedded in installer exceptions/warnings never leaks into user message, checkpoint, or journal."""
    from .helpers_a06 import assert_no_ssh_key_in_observability

    engine, repo, journal = make_sqlite_env(tmp_path, "row9_foreign_and_scrub.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            raw_key = host.user_key.export_private_key().decode("utf-8")
            manifest_spec = build_host_only_manifest()

            installer = ScriptedReconcilableInstaller(
                manifest_spec=manifest_spec,
                install_raise=RuntimeError(f"Transport crashed leaking key={raw_key}"),
                reconcile_receipt_factory=lambda intent: InstallReceipt(
                    operation_id=intent.operation_id,
                    server_id="srv-foreign-reconcile",
                    outcome="ready",
                    records=ready_records_for(manifest_spec),
                    applied=("write_cfg",),
                    residual=(),
                    warning=f"warning with key {raw_key}",
                ),
            )
            entered_nodes: list[str] = []
            client = make_a05_client(
                make_single_card_steps(tags=("host",)),
                fixture_ref="a06-row9-scrub",
            )
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec=manifest_spec,
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-row9-scrub",
                on_node_entered=lambda name, _st: entered_nodes.append(name),
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=runner,
                installer=installer,
            )

            sid, _ = await admit_and_start_add_session(mgr, host, operation_id="op-row9-scrub")
            await send_add_confirm(mgr, sid, cmd_id="cmd-row9-scrub")
            snap = await mgr.get_snapshot(sid)
            client.assert_complete()

            assert snap.closed is not None and snap.closed.reason == "internal_error"
            assert entered_nodes == ["install_toolkit"]
            assert len(installer.install_calls) == 1
            assert len(installer.reconcile_calls) == 1
            assert installer.compensate_calls == []
            assert repo.list_servers_public() == []

            cp = runner.checkpointer.get_tuple({"configurable": {"thread_id": sid}})
            assert cp is not None
            assert_no_ssh_key_in_observability(
                raw_key,
                engine=engine,
                checkpoint_values=cp.checkpoint["channel_values"],
                texts=[snap.model_dump_json()],
            )
        finally:
            await mgr.shutdown()
            engine.dispose()
