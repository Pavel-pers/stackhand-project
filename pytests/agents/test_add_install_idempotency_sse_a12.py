"""Phase A-06 tests: Landmark + Check Rows 1, 2, 3, 4 (idempotency, 409 conflicts, pre-consent Stop/replace, real TCP SSE disconnect & protected phase).

Wires the full real stack:
- `build_add_graph(deps)` (real A10/A11/A12 LangGraph `StateGraph`)
- Real `ScriptedAttemptClient` (`I06`, strict `assert_complete()`) + `TurnRunner` + `Qwen3.8-27B` gate
- Real `FixtureHost` AsyncSSH + `H04PreflightChecker` + `HostReader`
- Real SQLite `ServerRepository` + `JournalStore` + `LangGraphSessionRunner` + `SessionManager`
- Real FastAPI `create_app` + live TCP `uvicorn` server for SSE disconnect/reconnect!
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    AddGraphDeps,
    build_add_graph,
)
from stackhand.app.api import create_app
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.sessions import INSTALL_STATUS_TEXT
from stackhand.inference import TurnRunner

from .helpers_a05 import (
    configure_inspection_host,
    get_real_qwen38_gate,
    make_a05_client,
    make_add_connection_factory,
    make_add_host_context_factory,
    make_fixture_preflight_checker,
    make_sqlite_env,
    step_utc_clock,
)
from .helpers_a06 import (
    ScriptedReconcilableInstaller,
    assert_no_ssh_key_in_observability,
    build_host_only_manifest,
    iter_sse_frames,
    make_single_card_steps,
    make_three_revision_steps,
    resolve_session_install_operation_id,
    run_live_uvicorn,
    wait_for_http_snapshot,
)


async def _preflight_and_open_add_http(
    http: httpx.AsyncClient,
    host: FixtureHost,
    *,
    conn_ip: str = "192.0.2.50",
    description: str = "Кассовый сервер кафе на Тверской 18 с PostgreSQL",
    create_cmd: str = "cmd-open-add",
) -> tuple[str, str, str]:
    """Run real `POST /servers/preflight` (H04) + `POST /sessions(mode='add')` over HTTP."""
    raw_key = host.user_key.export_private_key().decode("utf-8")
    r_pre = await http.post(
        "/servers/preflight",
        json={
            "conn-ip": conn_ip,
            "conn-user": host.allowed_user,
            "conn-ssh-key": raw_key,
            "description": description,
        },
    )
    assert r_pre.status_code == 200, r_pre.text
    pre_data = r_pre.json()
    admission_id = pre_data["admission_id"]
    operation_id = pre_data["operation_id"]

    r_open = await http.post(
        "/sessions",
        json={
            "command_id": create_cmd,
            "mode": "add",
            "admission_id": admission_id,
        },
    )
    assert r_open.status_code == 200, r_open.text
    sid = r_open.json()["session_id"]
    return sid, operation_id, raw_key


# ===========================================================================
# Landmark (Ориентир) + Check Row 1
# ===========================================================================


async def test_landmark_and_row1_concurrent_confirm_and_post_close_replay_added(
    tmp_path: Path,
) -> None:
    """Landmark + Row 1: 2 remarks (name + short-desc) -> 2 concurrent `confirm` on rev 3 + post-close replay -> 1 receipt, 1 resume, 1 H call, 1 SQLite row with both edits + inspected_on + unsupported:*, 1 final message before closed(added), 0 model calls after confirm."""
    engine, repo, journal = make_sqlite_env(tmp_path, "landmark_row1.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(
                host,
                packages=(("openssh-server", "8.9p1"), ("postgresql-15", "15.8")),
                services_lines=(
                    "ssh.service loaded active running OpenBSD Secure Shell server",
                    "postgresql.service loaded active running PostgreSQL RDBMS",
                ),
                allowed_profiles=("host",),
            )

            install_started = asyncio.Event()
            install_release = asyncio.Event()
            manifest_spec = build_host_only_manifest(manifest_version="v0.4-min", source_v="1")
            installer = ScriptedReconcilableInstaller(
                manifest_spec=manifest_spec,
                install_started=install_started,
                install_release=install_release,
            )

            entered_nodes: list[str] = []
            client = make_a05_client(
                make_three_revision_steps(tags=("host", "unsupported:db")),
                fixture_ref="a06-landmark-row1",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 9, 0, 0, tzinfo=UTC))
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec=manifest_spec,
                fixed_server_id="srv-cafe-18",
                inspected_on_factory=lambda: date(2026, 12, 8),
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-landmark-row1",
                on_node_entered=lambda name, _st: entered_nodes.append(name),
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            app = create_app(
                engine=engine,
                server_repo=repo,
                journal=journal,
                runner=runner,
                preflight_checker=make_fixture_preflight_checker(host),
                installer=installer,
            )

            http_texts: list[str] = []
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
                sid, op_id, raw_key = await _preflight_and_open_add_http(http, host)

                # Card revision 1
                snap1 = await wait_for_http_snapshot(
                    http, sid, lambda s: s["pending"] is not None and s["pending"]["kind"] == "card"
                )
                w1 = snap1["pending"]["id"]

                # Remark 1: edit server-name
                r_rem1 = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cmd-rem-1",
                        "input": {
                            "kind": "remark",
                            "wait_id": w1,
                            "text": "Назови сервер «Касса Тверская 18»",
                        },
                    },
                )
                assert r_rem1.status_code == 200
                snap2 = await wait_for_http_snapshot(
                    http,
                    sid,
                    lambda s: s["pending"] is not None
                    and s["pending"]["kind"] == "card"
                    and s["pending"]["id"] != w1,
                )
                w2 = snap2["pending"]["id"]

                # Remark 2: edit short-desc
                r_rem2 = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cmd-rem-2",
                        "input": {
                            "kind": "remark",
                            "wait_id": w2,
                            "text": "Уточни в кратком описании, что это основной кассовый сервер с PostgreSQL",
                        },
                    },
                )
                assert r_rem2.status_code == 200
                snap3 = await wait_for_http_snapshot(
                    http,
                    sid,
                    lambda s: s["pending"] is not None
                    and s["pending"]["kind"] == "card"
                    and s["pending"]["id"] != w2,
                )
                w3 = snap3["pending"]["id"]
                card_events = [e["data"] for e in snap3["events"] if e["data"]["kind"] == "card"]
                assert len(card_events) == 3
                assert card_events[-1]["revision"] == 3
                assert card_events[-1]["server_name"] == "Касса Тверская 18"
                assert "PostgreSQL" in card_events[-1]["short_desc"]

                # Exactly 5 model calls before confirm; ZERO calls allowed afterwards!
                calls_before_confirm = len(client.snapshots)
                assert calls_before_confirm == 5

                # Deliver TWO concurrent identical `confirm` requests with same command_id + wait_id!
                confirm_body = {
                    "command_id": "cmd-confirm-rev3",
                    "input": {"kind": "confirm", "wait_id": w3},
                }
                r_c1, r_c2 = await asyncio.gather(
                    http.post(f"/sessions/{sid}/input", json=confirm_body),
                    http.post(f"/sessions/{sid}/input", json=confirm_body),
                )
                assert r_c1.status_code == 200, r_c1.text
                assert r_c2.status_code == 200, r_c2.text
                receipt1 = r_c1.json()
                receipt2 = r_c2.json()
                assert receipt1 == receipt2
                assert receipt1["session_id"] == sid

                # Wait until H installer is actively working inside `install_toolkit`.
                await asyncio.wait_for(install_started.wait(), timeout=5.0)

                # While H is working: protected install status visible, NO server in list yet!
                snap_during = (await http.get(f"/sessions/{sid}")).json()
                http_texts.append(json.dumps(snap_during, ensure_ascii=False))
                assert snap_during["mode"] == "add"
                assert snap_during["pending"] is None
                assert snap_during["can_stop"] is False
                assert snap_during["closed"] is None
                assert snap_during["current_status"] == {
                    "kind": "status",
                    "text": INSTALL_STATUS_TEXT,
                    "can_stop": False,
                }
                assert (await http.get("/servers")).json() == []
                r_pre_get = await http.get("/servers/srv-cafe-18")
                assert r_pre_get.status_code == 404
                assert r_pre_get.json() == {"code": "server_not_found"}

                # Release H -> validated `ready` -> `save_server` commits -> `added`!
                install_release.set()
                snap_done = await wait_for_http_snapshot(
                    http, sid, lambda s: s["closed"] is not None
                )
                http_texts.append(json.dumps(snap_done, ensure_ascii=False))
                assert snap_done["closed"] == {"kind": "closed", "reason": "added"}
                assert snap_done["pending"] is None
                assert snap_done["can_stop"] is False
                assert snap_done["current_status"] is None

                # Row 1: replay the EXACT SAME `confirm` AFTER session closed -> identical receipt!
                r_c3 = await http.post(f"/sessions/{sid}/input", json=confirm_body)
                assert r_c3.status_code == 200, r_c3.text
                assert r_c3.json() == receipt1

                # Mutating the closed command_id payload still returns HTTP 409!
                r_c3_conflict = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cmd-confirm-rev3",
                        "input": {"kind": "decline", "wait_id": w3},
                    },
                )
                assert r_c3_conflict.status_code == 409
                assert r_c3_conflict.json()["code"] == "command_conflict"

                # Verify server list & detail API projections!
                servers_list = (await http.get("/servers")).json()
                http_texts.append(json.dumps(servers_list, ensure_ascii=False))
                assert servers_list == [
                    {
                        "server_id": "srv-cafe-18",
                        "server_name": "Касса Тверская 18",
                        "ip": "192.0.2.50",
                    }
                ]
                detail = (await http.get("/servers/srv-cafe-18")).json()
                http_texts.append(json.dumps(detail, ensure_ascii=False))
                assert detail == {
                    "server_name": "Касса Тверская 18",
                    "ip": "192.0.2.50",
                    "short_desc": "Основной кассовый сервер кафе на Тверской, 18 с PostgreSQL",
                    "tags": ["host", "unsupported:db"],
                    "tags_short_desc": {
                        "host": "Базовый мониторинг Linux-сервера.",
                        "unsupported:db": "PostgreSQL 15 без логгеров СУБД.",
                    },
                }

            # Strict assertions across graph, installer, SQLite, journal, and model calls!
            install_op_id = resolve_session_install_operation_id(
                journal,
                sid,
                admission_op_id=op_id,
            )
            client.assert_complete()
            assert len(client.snapshots) == calls_before_confirm  # 0 model calls after confirm!
            assert runner.get_thread_stats(sid).resumes == 3  # 2 remarks + strictly 1 confirm!
            assert installer.install_calls == [(install_op_id, "srv-cafe-18")]
            assert installer.reconcile_calls == []
            assert installer.compensate_calls == []
            assert entered_nodes == ["install_toolkit", "save_server"]

            # Inspect persisted intent & server lifecycle metadata (`inspected_on`, `unsupported:*` excluded from manifest).
            intent = repo.get_install_intent(install_op_id)
            assert intent.status == "committed"
            assert intent.install_spec is not None
            assert intent.install_spec["supported_tags"] == ["host"]
            meta = repo.get_server_lifecycle_meta("srv-cafe-18")
            assert meta.operation_id == install_op_id
            assert meta.manifest_version == "v0.4-min"
            assert meta.inspected_on == date(2026, 12, 8)
            assert meta.tags == ("host", "unsupported:db")
            local_proj = repo.get_local_agent_projection("srv-cafe-18")
            assert "PostgreSQL 15" in local_proj.full_desc
            assert set(local_proj.tags_full_desc.keys()) == {"host", "unsupported:db"}

            # Verify exactly ONE final closing message immediately preceding `closed(reason="added")`!
            ev_list = snap_done["events"]
            assert ev_list[-1]["data"] == {"kind": "closed", "reason": "added"}
            assert ev_list[-2]["data"]["kind"] == "message"
            assert ev_list[-2]["data"]["speaker"] == "system"
            assert "Касса Тверская 18" in ev_list[-2]["data"]["text"]
            assert "добавлен" in ev_list[-2]["data"]["text"].lower()
            # Previous event before the single closing message was card rev 3 (no extra closing messages!).
            assert ev_list[-3]["data"]["kind"] == "card"
            assert ev_list[-3]["data"]["revision"] == 3

            # Verify `add.step` journal trace covers full A12 lifecycle
            steps = [
                (ev.payload["step"], ev.payload["outcome"])
                for ev in journal.list_events(scope_kind="session", scope_id=sid, kind="add.step")
            ]
            assert ("intent_saved", "saved") in steps
            assert ("recheck_rights", "ok") in steps
            assert ("install", "started") in steps
            assert ("install", "ready") in steps
            assert ("commit", "committed") in steps

            # Verify ZERO SSH key leakage anywhere (HTTP, checkpoint, journal)!
            cp = runner.checkpointer.get_tuple({"configurable": {"thread_id": sid}})
            assert cp is not None
            assert_no_ssh_key_in_observability(
                raw_key,
                engine=engine,
                checkpoint_values=cp.checkpoint["channel_values"],
                texts=http_texts,
            )
        finally:
            await app.state.services.session_manager.shutdown()
            engine.dispose()


# ===========================================================================
# Check Row 2: Modified command_id payload OR stale wait_id -> 409, wait preserved
# ===========================================================================


async def test_row2_modified_command_id_and_stale_wait_id_return_409_preserving_wait(
    tmp_path: Path,
) -> None:
    """Row 2: Mutating accepted command_id payload OR sending new command to stale wait_id returns 409, preserves open wait, 0 extra resumes."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row2_conflicts.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            manifest_spec = build_host_only_manifest()
            installer = ScriptedReconcilableInstaller(manifest_spec=manifest_spec)
            client = make_a05_client(
                make_three_revision_steps(tags=("host",))[:4],  # 2 inspector + rev 1 + rev 2
                fixture_ref="a06-row2",
            )
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec=manifest_spec,
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-row2",
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            app = create_app(
                engine=engine,
                server_repo=repo,
                journal=journal,
                runner=runner,
                preflight_checker=make_fixture_preflight_checker(host),
                installer=installer,
            )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
                sid, _, _ = await _preflight_and_open_add_http(http, host)
                snap1 = await wait_for_http_snapshot(
                    http, sid, lambda s: s["pending"] is not None and s["pending"]["kind"] == "card"
                )
                w1 = snap1["pending"]["id"]

                # Send remark on rev 1 with cmd-rem-1 -> rev 2 opens with w2
                r_rem = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cmd-rem-1",
                        "input": {"kind": "remark", "wait_id": w1, "text": "Измени название"},
                    },
                )
                assert r_rem.status_code == 200
                snap2 = await wait_for_http_snapshot(
                    http,
                    sid,
                    lambda s: s["pending"] is not None
                    and s["pending"]["kind"] == "card"
                    and s["pending"]["id"] != w1,
                )
                w2 = snap2["pending"]["id"]
                assert runner.get_thread_stats(sid).resumes == 1

                # 1. Same command_id ("cmd-rem-1") with DIFFERENT content -> 409!
                r_mod1 = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cmd-rem-1",
                        "input": {"kind": "remark", "wait_id": w1, "text": "Другой текст замечания"},
                    },
                )
                assert r_mod1.status_code == 409
                assert r_mod1.json()["code"] == "command_conflict"

                r_mod2 = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cmd-rem-1",
                        "input": {"kind": "confirm", "wait_id": w1},
                    },
                )
                assert r_mod2.status_code == 409
                assert r_mod2.json()["code"] == "command_conflict"

                # 2. New command_id targeting STALE wait_id (w1) -> 409!
                r_stale_confirm = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cmd-confirm-stale-w1",
                        "input": {"kind": "confirm", "wait_id": w1},
                    },
                )
                assert r_stale_confirm.status_code == 409
                assert r_stale_confirm.json()["code"] == "stale_wait_id"

                r_stale_remark = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cmd-remark-stale-w1",
                        "input": {"kind": "remark", "wait_id": w1, "text": "Поздняя правка"},
                    },
                )
                assert r_stale_remark.status_code == 409
                assert r_stale_remark.json()["code"] == "stale_wait_id"

                # Current wait w2 is COMPLETELY preserved, 0 extra resumes, 0 install calls!
                snap_after_409s = (await http.get(f"/sessions/{sid}")).json()
                assert snap_after_409s["pending"] == {"id": w2, "kind": "card"}
                assert snap_after_409s["closed"] is None
                assert runner.get_thread_stats(sid).resumes == 1
                assert installer.install_calls == []

                # Now confirm valid w2 -> succeeds cleanly!
                r_ok = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cmd-confirm-w2",
                        "input": {"kind": "confirm", "wait_id": w2},
                    },
                )
                assert r_ok.status_code == 200
                snap_done = await wait_for_http_snapshot(
                    http, sid, lambda s: s["closed"] is not None
                )
                assert snap_done["closed"] == {"kind": "closed", "reason": "added"}
                assert runner.get_thread_stats(sid).resumes == 2
                assert len(installer.install_calls) == 1
                assert len(repo.list_servers_public()) == 1
            client.assert_complete()
        finally:
            await app.state.services.session_manager.shutdown()
            engine.dispose()


# ===========================================================================
# Check Row 3: Stop or confirmed replace before confirm -> late confirm 409, 0 H calls
# ===========================================================================


async def test_row3_pre_consent_stop_and_replace_block_late_confirm_zero_install(
    tmp_path: Path,
) -> None:
    """Row 3: Stop (`stopped`) or confirmed chat replace (`new_chat`) before consent closes session; late `confirm` gets 409 and never calls H."""
    # Part A: Stop before confirm
    engine_a, repo_a, journal_a = make_sqlite_env(tmp_path, "row3a_stop.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            installer_a = ScriptedReconcilableInstaller()
            client_a = make_a05_client(make_single_card_steps(tags=("host",)), fixture_ref="a06-row3a")
            clock = step_utc_clock()
            deps_a = AddGraphDeps(
                turn_runner=TurnRunner(client_a, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-row3a",
            )
            runner_a = LangGraphSessionRunner(add_graph=build_add_graph(deps_a))
            app_a = create_app(
                engine=engine_a,
                server_repo=repo_a,
                journal=journal_a,
                runner=runner_a,
                preflight_checker=make_fixture_preflight_checker(host),
                installer=installer_a,
            )

            transport = httpx.ASGITransport(app=app_a)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
                sid, _, _ = await _preflight_and_open_add_http(http, host)
                snap = await wait_for_http_snapshot(
                    http, sid, lambda s: s["pending"] is not None and s["pending"]["kind"] == "card"
                )
                w1 = snap["pending"]["id"]

                r_stop = await http.post(
                    f"/sessions/{sid}/input",
                    json={"command_id": "cmd-stop", "input": {"kind": "stop"}},
                )
                assert r_stop.status_code == 200
                snap_stopped = (await http.get(f"/sessions/{sid}")).json()
                assert snap_stopped["closed"] == {"kind": "closed", "reason": "stopped"}
                assert snap_stopped["pending"] is None

                r_late = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cmd-late-confirm",
                        "input": {"kind": "confirm", "wait_id": w1},
                    },
                )
                assert r_late.status_code == 409
                assert r_late.json()["code"] == "session_closed"

            client_a.assert_complete()

            assert installer_a.install_calls == []
            assert runner_a.get_thread_stats(sid).resumes == 0
            assert repo_a.list_servers_public() == []
        finally:
            await app_a.state.services.session_manager.shutdown()
            engine_a.dispose()

        # Part B: Confirmed chat replacement before confirm
        engine_b, repo_b, journal_b = make_sqlite_env(tmp_path, "row3b_replace.sqlite")
        try:
            installer_b = ScriptedReconcilableInstaller()
            client_b = make_a05_client(make_single_card_steps(tags=("host",)), fixture_ref="a06-row3b")
            clock_b = step_utc_clock()
            deps_b = AddGraphDeps(
                turn_runner=TurnRunner(client_b, get_real_qwen38_gate(), utc_now=clock_b),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                utc_now=clock_b,
                is_fixture=True,
                fixture_ref="a06-row3b",
            )
            runner_b = LangGraphSessionRunner(add_graph=build_add_graph(deps_b))
            app_b = create_app(
                engine=engine_b,
                server_repo=repo_b,
                journal=journal_b,
                runner=runner_b,
                preflight_checker=make_fixture_preflight_checker(host),
                installer=installer_b,
            )

            transport = httpx.ASGITransport(app=app_b)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
                sid_b, _, _ = await _preflight_and_open_add_http(http, host, create_cmd="cmd-open-b")
                snap_b = await wait_for_http_snapshot(
                    http,
                    sid_b,
                    lambda s: s["pending"] is not None and s["pending"]["kind"] == "card",
                )
                w1_b = snap_b["pending"]["id"]

                # Confirm replacement with a new work session
                r_rep = await http.post(
                    "/sessions",
                    json={
                        "command_id": "cmd-replace-work",
                        "mode": "work",
                        "replace_session_id": sid_b,
                    },
                )
                assert r_rep.status_code == 200
                new_work_sid = r_rep.json()["session_id"]
                assert new_work_sid != sid_b

                snap_old = (await http.get(f"/sessions/{sid_b}")).json()
                assert snap_old["closed"] == {"kind": "closed", "reason": "new_chat"}
                assert snap_old["pending"] is None

                # Late confirm on replaced add session -> 409 & zero H calls!
                r_late_b = await http.post(
                    f"/sessions/{sid_b}/input",
                    json={
                        "command_id": "cmd-late-confirm-b",
                        "input": {"kind": "confirm", "wait_id": w1_b},
                    },
                )
                assert r_late_b.status_code == 409
                assert r_late_b.json()["code"] == "session_closed"

            client_b.assert_complete()

            assert installer_b.install_calls == []
            assert runner_b.get_thread_stats(sid_b).resumes == 0
            assert repo_b.list_servers_public() == []
        finally:
            await app_b.state.services.session_manager.shutdown()
            engine_b.dispose()


# ===========================================================================
# Check Row 4: Barrier-held H + real TCP SSE disconnect + Stop & replace -> two 409s + reconnect
# ===========================================================================


async def test_row4_protected_install_real_sse_disconnect_and_stop_replace_409(
    tmp_path: Path,
) -> None:
    """Row 4: Hold H on barrier after confirm, disconnect real TCP uvicorn SSE, request Stop & replace -> two 409s, reconnected snapshot shows install status / pending=None / can_stop=False / closed=None, background install finishes cleanly."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row4_sse_protected.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            install_started = asyncio.Event()
            install_release = asyncio.Event()
            manifest_spec = build_host_only_manifest()
            installer = ScriptedReconcilableInstaller(
                manifest_spec=manifest_spec,
                install_started=install_started,
                install_release=install_release,
            )
            client = make_a05_client(make_single_card_steps(tags=("host",)), fixture_ref="a06-row4")
            clock = step_utc_clock()
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                manifest_spec=manifest_spec,
                utc_now=clock,
                is_fixture=True,
                fixture_ref="a06-row4",
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            app = create_app(
                engine=engine,
                server_repo=repo,
                journal=journal,
                runner=runner,
                preflight_checker=make_fixture_preflight_checker(host),
                installer=installer,
                sse_keepalive_seconds=0.5,
            )

            captured_texts: list[str] = []
            async with run_live_uvicorn(app) as base_url, httpx.AsyncClient(
                base_url=base_url,
                timeout=httpx.Timeout(10.0),
            ) as http:
                sid, _, raw_key = await _preflight_and_open_add_http(http, host)
                snap_card = await wait_for_http_snapshot(
                    http,
                    sid,
                    lambda s: s["pending"] is not None and s["pending"]["kind"] == "card",
                )
                w1 = snap_card["pending"]["id"]
                cursor_before_confirm = snap_card["cursor"]

                # Trigger confirm (transitions atomically to protected install, then blocks in H!)
                r_conf = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cmd-row4-confirm",
                        "input": {"kind": "confirm", "wait_id": w1},
                    },
                )
                assert r_conf.status_code == 200
                await asyncio.wait_for(install_started.wait(), timeout=5.0)

                # 1. Connect real TCP SSE, read protected install status frame, then DISCONNECT SSE!
                async with http.stream(
                    "GET",
                    f"/sessions/{sid}/events",
                    params={"after": cursor_before_confirm},
                ) as sse1:
                    assert sse1.status_code == 200
                    first_frame = await asyncio.wait_for(
                        anext(iter_sse_frames(sse1)), timeout=5.0
                    )
                    captured_texts.append(json.dumps(first_frame, ensure_ascii=False))
                    assert first_frame["event"] == "status"
                    assert first_frame["data"] == {
                        "kind": "status",
                        "text": INSTALL_STATUS_TEXT,
                        "can_stop": False,
                    }
                # Exiting `async with http.stream` aborts the real TCP SSE connection!
                await asyncio.sleep(0.05)

                # 2. While H is STILL running outside SessionManager._lock: Stop & replace -> TWO 409s!
                r_stop = await http.post(
                    f"/sessions/{sid}/input",
                    json={"command_id": "cmd-row4-stop", "input": {"kind": "stop"}},
                )
                assert r_stop.status_code == 409
                assert r_stop.json()["code"] == "protected_phase"

                r_replace = await http.post(
                    "/sessions",
                    json={
                        "command_id": "cmd-row4-replace",
                        "mode": "work",
                        "replace_session_id": sid,
                    },
                )
                assert r_replace.status_code == 409
                assert r_replace.json()["code"] == "protected_phase"

                # 3. Reconnect snapshot MUST show protected install status, pending=None, can_stop=False, closed=None!
                snap_reconnect = (await http.get(f"/sessions/{sid}")).json()
                captured_texts.append(json.dumps(snap_reconnect, ensure_ascii=False))
                assert snap_reconnect["mode"] == "add"
                assert snap_reconnect["pending"] is None
                assert snap_reconnect["can_stop"] is False
                assert snap_reconnect["closed"] is None
                assert snap_reconnect["current_status"] == {
                    "kind": "status",
                    "text": INSTALL_STATUS_TEXT,
                    "can_stop": False,
                }
                assert (await http.get("/servers")).json() == []

                # 4. Reconnect real TCP SSE from reconnected cursor and release H -> observe final message + closed(added)!
                reconnect_frames: list[dict[str, Any]] = []
                async with http.stream(
                    "GET",
                    f"/sessions/{sid}/events",
                    headers={"Last-Event-ID": str(snap_reconnect["cursor"])},
                ) as sse2:
                    assert sse2.status_code == 200
                    install_release.set()
                    async for frame in iter_sse_frames(sse2):
                        reconnect_frames.append(frame)
                        captured_texts.append(json.dumps(frame, ensure_ascii=False))
                        if frame["event"] == "closed":
                            break

                assert [f["event"] for f in reconnect_frames] == ["message", "closed"]
                assert reconnect_frames[1]["data"] == {"kind": "closed", "reason": "added"}
                assert len((await http.get("/servers")).json()) == 1

            client.assert_complete()

            assert len(installer.install_calls) == 1
            assert_no_ssh_key_in_observability(raw_key, engine=engine, texts=captured_texts)
        finally:
            await app.state.services.session_manager.shutdown()
            engine.dispose()
