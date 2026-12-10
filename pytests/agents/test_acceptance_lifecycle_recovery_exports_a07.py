"""Phase A-07 Acceptance Tests: crash recovery (Row 12), deletion & re-add (Row 13), real H-P6
lifecycle & rollback (Row 14), unknown reconciliation (Row 15), and E/I exports (Invariant 1).

Covers:
- Check Row 12: Process crash/restart recovery over SQLite (``JournalStore``, ``SessionManager``,
  FastAPI ``create_app``): old session becomes read-only archive with ``closed=None``, rejects
  resume with 409, servers & journal intact, new chat starts clean.
- Check Row 13: Deletion of reachable AND unreachable servers via REAL ``U-P6``
  ``ServerDeletionService`` + REAL ``H-P6`` ``SystemServerRemover`` + FastAPI ``create_app``,
  passport disappears from new work chat context, re-add same IP yields new ``server_id`` and
  fresh fields while old ``server_id`` stays 404 and stale ``DELETE /servers/{old_id}`` leaves
  the re-added server untouched, and ``ToolkitInstanceMetadata.to_host_runtime_context()``
  isolates new history from pre-re-add files.
- Check Row 14: Full ``H-P6`` ``SystemToolkitInstaller`` -> ``H-P5`` ``HandleExecutor`` read ->
  ``H-P6`` ``SystemServerRemover`` lifecycle with exact pre/post host inventory parity (0 remnants,
  foreign files/packages preserved); plus confirmed install failure AFTER writing own config
  (``fault_after_step="write_telegraf_config"``) rolling back to exact pre-install inventory
  with ``install_failed`` and 0 SQLite rows.
- Check Row 15: Lost H response + ``unknown`` reconciliation on real ``SystemToolkitInstaller`` ->
  ``internal_error`` with ``needs_reconciliation=True``, 0 retries, 0 SQLite rows, 0 auto-cleanup.
- Invariant 1 + E/I consumer exports: ``WaitMismatchError`` (wrong ``wait_kind``, ``target_role``,
  unverified question author without journal, wrong ``revision``) raises BEFORE sending command;
  all 5 wait-point kinds verified; ``make_system_manifest_spec_factory``; and
  ``build_i10_four_role_reference_inputs`` verified through real ``ContextBudgetGate``
  (``QWEN38_27B_PROFILE``) & ``prepare_request``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import ASGITransport
from langchain_core.messages import ToolMessage

from pytests.handles._ssh_fixture import get_unused_localhost_port
from stackhand.agents import (
    AddGraphDeps,
    ScriptedInputStep,
    WaitMismatchError,
    WorkGraphDeps,
    assert_expected_wait,
    build_add_graph,
    build_i10_four_role_reference_inputs,
    build_work_graph,
    drive_wait_step,
    extract_wait_point,
    make_system_manifest_spec_factory,
    summarize_wait_points,
)
from stackhand.app.api import create_app
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.journal import JournalStore
from stackhand.app.removal import ServerDeletionService
from stackhand.app.schemas import (
    CreateSessionRequest,
    ReplyInput,
    SessionInputRequest,
)
from stackhand.app.servers import ServerRepository, validate_server_form
from stackhand.app.sessions import SessionConflictError, SessionManager
from stackhand.handles import (
    Connection,
    HandleExecutor,
    HostObservationProfile,
    Observation,
)
from stackhand.inference import TurnRunner, make_scripted_tool_reply

from .helpers_a03 import get_real_qwen38_gate, step_utc_clock
from .helpers_a04 import seed_server_for_fixture_host
from .helpers_a05 import configure_inspection_host
from .helpers_a07 import (
    A07_INSTALL_POLICIES,
    AcceptanceLifecycleHost,
    make_a07_i06_client,
    make_a07_system_installer,
    make_a07_system_remover,
)


def _make_sqlite_env(
    tmp_path: Path,
    name: str,
    *,
    env: str = "eval",
) -> tuple[Any, ServerRepository, JournalStore, Path]:
    db_path = tmp_path / name
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    return engine, ServerRepository(engine), JournalStore(engine, env=env), db_path


async def _run_quick_add_server(
    *,
    mgr: SessionManager,
    journal: JournalStore,
    host: AcceptanceLifecycleHost,
    ip: str,
    operation_id: str,
    command_prefix: str,
    applicable_profiles: tuple[str, ...] = ("host",),
) -> str:
    """Admit form, open add session, confirm rev-1 card, and return session_id."""
    form = validate_server_form(
        {
            "conn-ip": ip,
            "conn-user": host.allowed_user,
            "conn-ssh-key": host.user_key.export_private_key().decode("utf-8"),
            "description": f"Сервер по адресу {ip}",
        }
    )
    adm = await mgr.register_admission(
        operation_id=operation_id,
        form=form,
        applicable_profiles=applicable_profiles,
    )
    created = await mgr.create_session(
        CreateSessionRequest(
            command_id=f"{command_prefix}-open",
            mode="add",
            admission_id=adm.admission_id,
            replace_session_id=mgr.active_session_id,
        )
    )
    sid = created.session_id
    await mgr.wait_for_background_step(sid, timeout=15.0)
    await drive_wait_step(
        mgr,
        sid,
        ScriptedInputStep(
            command_id=f"{command_prefix}-confirm",
            input_kind="confirm",
            expected_wait_kind="card",
            expected_target_role="curator",
            expected_revision=1,
        ),
        journal=journal,
        step_timeout_s=20.0,
    )
    return sid


# ---------------------------------------------------------------------------
# Check Row 12: Process Loss on Open Question -> Read-Only Archive & Clean New Chat
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a07_row12_process_crash_archive_readonly_and_new_chat_clean(
    tmp_path: Path,
) -> None:
    """Row 12: Process dies on open question -> read-only archive with closed=None, new chat starts clean."""
    engine1, repo1, journal1, db_path = _make_sqlite_env(tmp_path, "row12_crash.sqlite", env="client")
    async with AcceptanceLifecycleHost(allowed_user="reader") as host:
        try:
            ssh_key_pem = host.user_key.export_private_key().decode("utf-8")
            seed_server_for_fixture_host(
                repo1,
                host,
                operation_id="op-r12-srv",
                session_id="sess-add-r12",
                server_id="srv-r12-1",
                server_name="web-01",
                ip="192.0.2.12",
                short_desc="Веб-сервер компании",
                full_desc="Linux веб-сервер.",
                tags=("host", "web"),
            )

            # Process 1: opens work session, saves prompt + orchestrator question, then crashes!
            client1 = make_a07_i06_client(
                [
                    make_scripted_tool_reply(
                        "ask-user",
                        {"question": "Уточните, какой именно период вас интересует?"},
                        call_id="r12-ask-1",
                    )
                ],
                fixture_ref="row12-proc1",
            )
            clock1 = step_utc_clock()
            deps1 = WorkGraphDeps(
                turn_runner=TurnRunner(client1, get_real_qwen38_gate(), utc_now=clock1),
                utc_now=clock1,
            )
            mgr1 = SessionManager(
                server_repo=repo1,
                journal=journal1,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps1)),
            )
            old_sid = (
                await mgr1.create_session(CreateSessionRequest(command_id="r12-open-1", mode="work"))
            ).session_id
            await drive_wait_step(
                mgr1,
                old_sid,
                ScriptedInputStep(
                    command_id="r12-p1",
                    input_kind="prompt",
                    expected_wait_kind="prompt",
                    expected_target_role="orchestrator",
                    text="Посмотрите нагрузку на web-01",
                ),
                journal=journal1,
            )
            client1.assert_complete()

            wp_before_crash = await extract_wait_point(mgr1, old_sid, journal=journal1)
            assert wp_before_crash.wait_kind == "question"
            assert wp_before_crash.wait_id is not None

            # Simulate process crash: shutdown in-memory manager/checkpointer WITHOUT writing session.closed!
            await mgr1.shutdown()
            engine1.dispose()

            # Process 2: brand-new SQLite engine, SessionManager, LangGraphSessionRunner & FastAPI app
            engine2 = create_sqlite_engine(f"sqlite:///{db_path}")
            repo2 = ServerRepository(engine2)
            journal2 = JournalStore(engine2, env="client")
            try:
                client2 = make_a07_i06_client(
                    [
                        make_scripted_tool_reply(
                            "answer-user",
                            {"text": "По описанию, в списке один веб-сервер: web-01 (192.0.2.12)."},
                            call_id="r12-new-ans",
                        )
                    ],
                    fixture_ref="row12-proc2",
                )
                clock2 = step_utc_clock(datetime(2026, 12, 8, 13, 0, 0, tzinfo=UTC))
                deps2 = WorkGraphDeps(
                    turn_runner=TurnRunner(client2, get_real_qwen38_gate(), utc_now=clock2),
                    utc_now=clock2,
                )
                mgr2 = SessionManager(
                    server_repo=repo2,
                    journal=journal2,
                    runner=LangGraphSessionRunner(work_graph=build_work_graph(deps2)),
                )
                app2 = create_app(
                    engine=engine2,
                    server_repo=repo2,
                    journal=journal2,
                    session_manager=mgr2,
                )

                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app2),
                    base_url="http://testserver",
                ) as http:
                    # 1. Registry shows active_session_id=None and old session in archive
                    reg = (await http.get("/sessions")).json()
                    assert reg["active_session_id"] is None
                    assert any(s["session_id"] == old_sid for s in reg["sessions"])

                    # 2. Old session archive is read-only with closed=None (unknown outcome!)
                    arch_resp = await http.get(f"/sessions/{old_sid}")
                    assert arch_resp.status_code == 200
                    arch = arch_resp.json()
                    assert arch["pending"] is None
                    assert arch["can_stop"] is False
                    assert arch["current_status"] is None
                    assert arch["closed"] is None
                    event_texts = [
                        e["data"].get("text", "") for e in arch["events"] if isinstance(e.get("data"), dict)
                    ]
                    assert "Посмотрите нагрузку на web-01" in event_texts
                    assert "Уточните, какой именно период вас интересует?" in event_texts

                    # 3. Attempting to resume the crashed session MUST fail (409), NOT restart!
                    resume_resp = await http.post(
                        f"/sessions/{old_sid}/input",
                        json={
                            "command_id": "r12-resume-attempt",
                            "input": {
                                "kind": "reply",
                                "wait_id": wp_before_crash.wait_id,
                                "text": "За сутки",
                            },
                        },
                    )
                    assert resume_resp.status_code == 409

                    # 4. Passports and journal remain intact after restart
                    servers_list = (await http.get("/servers")).json()
                    assert len(servers_list) == 1
                    assert servers_list[0]["server_id"] == "srv-r12-1"

                # Direct manager resume also raises SessionConflictError
                with pytest.raises(SessionConflictError):
                    await mgr2.submit_input(
                        old_sid,
                        SessionInputRequest(
                            command_id="r12-mgr-resume",
                            input=ReplyInput(
                                kind="reply",
                                wait_id=wp_before_crash.wait_id,
                                text="За сутки",
                            ),
                        ),
                    )

                # 5. Open a NEW work session -> clean history (0 old messages, 0 old wait, 0 SSH key!)
                new_sid = (
                    await mgr2.create_session(
                        CreateSessionRequest(command_id="r12-open-new", mode="work")
                    )
                ).session_id
                assert new_sid != old_sid

                await drive_wait_step(
                    mgr2,
                    new_sid,
                    ScriptedInputStep(
                        command_id="r12-new-p1",
                        input_kind="prompt",
                        expected_wait_kind="prompt",
                        expected_target_role="orchestrator",
                        text="Сколько у нас серверов?",
                    ),
                    journal=journal2,
                )
                client2.assert_complete()

                new_msgs = client2.snapshots[0].messages
                assert len(new_msgs) == 2  # SystemMessage + single HumanMessage (0 old history!)
                combined = str(new_msgs)
                assert "Уточните, какой именно период вас интересует?" not in combined
                assert "Посмотрите нагрузку на web-01" not in combined
                assert wp_before_crash.wait_id not in combined
                assert ssh_key_pem not in combined
                assert "web-01" in str(new_msgs[1].content)
            finally:
                engine2.dispose()
        finally:
            engine1.dispose()


# ---------------------------------------------------------------------------
# Check Row 13: Delete Reachable & Unreachable Server + Re-Add Same IP (U-P6 + H-P6)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a07_row13_delete_reachable_and_unreachable_then_readd_same_ip_real_up6_hp6(
    tmp_path: Path,
) -> None:
    """Row 13: Delete reachable (clean) & unreachable (warning), context drop, re-add same IP -> new ID & 404 old ID."""
    engine, repo, journal, _db = _make_sqlite_env(tmp_path, "row13_delete.sqlite", env="client")
    ip_reach = "192.0.2.60"
    ip_unreach = "192.0.2.61"
    t0 = datetime(2026, 12, 8, 9, 0, 0, tzinfo=UTC)
    t_readd = datetime(2026, 12, 8, 10, 0, 0, tzinfo=UTC)

    async with AcceptanceLifecycleHost(
        allowed_user="deployer",
        now_epoch=t0.timestamp(),
    ) as host_reach, AcceptanceLifecycleHost(
        allowed_user="deployer",
        now_epoch=t0.timestamp(),
    ) as host_unreach:
        try:
            for h in (host_reach, host_unreach):
                configure_inspection_host(
                    h,
                    allowed_profiles=("host", "docker"),
                    policies=A07_INSTALL_POLICIES,
                )
                h.write_fixture_file("/var/log/foreign-app.log", "keep-me-intact\n")
                h.enable_ready_telegraf_records()

            inv_reach_before = host_reach.capture_inventory()

            hosts_by_ip = {ip_reach: host_reach, ip_unreach: host_unreach}
            remover_port_overrides: dict[str, int] = {}

            installer = make_a07_system_installer(
                hosts_by_ip,
                observation_profile_resolver=lambda intent: HostObservationProfile(
                    tags=tuple(intent.tags),
                    docker_available=("docker" in intent.tags),
                ),
                clock=lambda: t0,
            )
            remover = make_a07_system_remover(
                hosts_by_ip,
                port_overrides_by_ip=remover_port_overrides,
            )
            deletion_service = ServerDeletionService(
                servers=repo,
                journal=journal,
                remover=remover,
            )

            # Queue covers 4 add flows:
            # 1) add ip_reach (host)
            # 2) add ip_unreach (host)
            # 3) re-add ip_reach (host + docker, new descriptions!)
            # 4) re-add ip_unreach (host, new descriptions!)
            add_client = make_a07_i06_client(
                [
                    # 1. ip_reach first add
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Старое описание доступного сервера.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04 старая версия"},
                        },
                        call_id="r13-a1-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Старый хост",
                            "short-desc": "Старое краткое описание хоста",
                            "tags-short-desc": {"host": "Базовый хост v1"},
                        },
                        call_id="r13-a1-card",
                    ),
                    # 2. ip_unreach first add
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Недоступный при удалении сервер.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04"},
                        },
                        call_id="r13-a2-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Удалённый хост",
                            "short-desc": "Сервер филиала (первая запись)",
                            "tags-short-desc": {"host": "Филиал v1"},
                        },
                        call_id="r13-a2-card",
                    ),
                    # 3. ip_reach re-add with NEW tags & NEW descriptions
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Новое описание после переустановки с Docker.",
                            "tags": ["host", "docker"],
                            "tags-full-desc": {
                                "host": "Ubuntu 22.04 обновлённый осмотр",
                                "docker": "Docker Engine, контейнер billing",
                            },
                        },
                        call_id="r13-a3-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Новый Docker хост",
                            "short-desc": "Обновлённый сервер с контейнерами после повторного добавления",
                            "tags-short-desc": {
                                "host": "Обновлённый Linux-хост",
                                "docker": "Контейнер billing",
                            },
                        },
                        call_id="r13-a3-card",
                    ),
                    # 4. ip_unreach re-add with fresh descriptions
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Сервер филиала после повторного добавления.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04 свежий осмотр"},
                        },
                        call_id="r13-a4-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Филиал новый",
                            "short-desc": "Повторно добавленный сервер филиала",
                            "tags-short-desc": {"host": "Филиал v2"},
                        },
                        call_id="r13-a4-card",
                    ),
                ],
                fixture_ref="row13-adds",
            )
            work_client = make_a07_i06_client(
                [
                    make_scripted_tool_reply(
                        "answer-user",
                        {"text": "Сейчас в списке один сервер — «Удалённый хост» (192.0.2.61)."},
                        call_id="r13-w1",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "После повторного добавления доступны «Новый Docker хост» "
                                "(192.0.2.60) и «Филиал новый» (192.0.2.61)."
                            )
                        },
                        call_id="r13-w2",
                    ),
                ],
                fixture_ref="row13-work-after-delete-and-readd",
            )
            clock = step_utc_clock(t0)

            def _add_conn_factory(_form: Any, creds: Any) -> Connection:
                h = hosts_by_ip[creds.ip]
                return Connection(
                    host="127.0.0.1",
                    user=creds.user,
                    private_key=creds.get_ssh_key(),
                    known_hosts=str(h.known_hosts_path),
                    port=h.port,
                )

            add_deps = AddGraphDeps(
                turn_runner=TurnRunner(add_client, get_real_qwen38_gate(), utc_now=clock),
                server_repo=repo,
                journal=journal,
                installer=installer,
                install_policies=A07_INSTALL_POLICIES,
                connection_factory=_add_conn_factory,
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            work_deps = WorkGraphDeps(
                turn_runner=TurnRunner(work_client, get_real_qwen38_gate(), utc_now=clock),
                server_repo=repo,
                journal=journal,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(
                    work_graph=build_work_graph(work_deps),
                    add_graph=build_add_graph(add_deps),
                ),
                installer=installer,
            )
            app = create_app(
                engine=engine,
                server_repo=repo,
                journal=journal,
                session_manager=mgr,
                deletion_service=deletion_service,
            )

            # 1 & 2: Add both servers via real add_graph + SystemToolkitInstaller
            await _run_quick_add_server(
                mgr=mgr,
                journal=journal,
                host=host_reach,
                ip=ip_reach,
                operation_id="op-r13-reach-1",
                command_prefix="r13-r1",
            )
            await _run_quick_add_server(
                mgr=mgr,
                journal=journal,
                host=host_unreach,
                ip=ip_unreach,
                operation_id="op-r13-unreach-1",
                command_prefix="r13-u1",
            )

            async with httpx.AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://testserver",
            ) as http:
                rows_initial = (await http.get("/servers")).json()
                assert len(rows_initial) == 2
                old_reach_id = next(r["server_id"] for r in rows_initial if r["ip"] == ip_reach)
                old_unreach_id = next(r["server_id"] for r in rows_initial if r["ip"] == ip_unreach)

                # --- Delete REACHABLE server via real DELETE /servers/{id} -> 0 host residuals! ---
                del_reach_resp = await http.delete(f"/servers/{old_reach_id}")
                assert del_reach_resp.status_code == 200
                del_reach = del_reach_resp.json()
                assert del_reach["host_reachable"] is True
                assert del_reach["cleanup_outcome"] == "cleaned"
                assert del_reach["residual"] == []
                assert del_reach["warning"] is None

                # Exact pre-install inventory restored on host_reach (0 remnants, foreign file intact!)
                assert host_reach.capture_inventory() == inv_reach_before
                assert (await http.get(f"/servers/{old_reach_id}")).status_code == 404

                # Verify deleted passport disappears from NEW work chat context!
                w_sid = (
                    await mgr.create_session(CreateSessionRequest(command_id="r13-w-open", mode="work"))
                ).session_id
                await drive_wait_step(
                    mgr,
                    w_sid,
                    ScriptedInputStep(
                        command_id="r13-w-p1",
                        input_kind="prompt",
                        expected_wait_kind="prompt",
                        expected_target_role="orchestrator",
                        text="Сколько у нас серверов?",
                    ),
                    journal=journal,
                )
                orch_ctx = str(work_client.snapshots[0].messages[1].content)
                assert "Старый хост" not in orch_ctx
                assert ip_reach not in orch_ctx
                assert "Удалённый хост" in orch_ctx

                # --- Delete UNREACHABLE server -> row deleted + Russian warning! ---
                remover_port_overrides[ip_unreach] = get_unused_localhost_port()
                del_unreach_resp = await http.delete(f"/servers/{old_unreach_id}")
                assert del_unreach_resp.status_code == 200
                del_unreach = del_unreach_resp.json()
                assert del_unreach["host_reachable"] is False
                assert del_unreach["cleanup_outcome"] == "host_unreachable"
                assert isinstance(del_unreach["warning"], str) and "логгеры" in del_unreach["warning"].lower()
                assert (await http.get(f"/servers/{old_unreach_id}")).status_code == 404
                assert (await http.get("/servers")).json() == []

                # --- Re-add SAME IPs with DIFFERENT descriptions & tags! ---
                host_reach.now_epoch = t_readd.timestamp()
                host_unreach.now_epoch = t_readd.timestamp()
                host_unreach.emitted_cpu_active = 37.0

                await _run_quick_add_server(
                    mgr=mgr,
                    journal=journal,
                    host=host_reach,
                    ip=ip_reach,
                    operation_id="op-r13-reach-2",
                    command_prefix="r13-r2",
                    applicable_profiles=("host", "docker"),
                )
                await _run_quick_add_server(
                    mgr=mgr,
                    journal=journal,
                    host=host_unreach,
                    ip=ip_unreach,
                    operation_id="op-r13-unreach-2",
                    command_prefix="r13-u2",
                    applicable_profiles=("host",),
                )
                add_client.assert_complete()

                rows_readded = (await http.get("/servers")).json()
                assert len(rows_readded) == 2
                new_reach_id = next(r["server_id"] for r in rows_readded if r["ip"] == ip_reach)
                new_unreach_id = next(r["server_id"] for r in rows_readded if r["ip"] == ip_unreach)
                assert new_reach_id != old_reach_id
                assert new_unreach_id != old_unreach_id

                # Old IDs stay 404; new IDs return fresh fields & tags!
                assert (await http.get(f"/servers/{old_reach_id}")).status_code == 404
                assert (await http.get(f"/servers/{old_unreach_id}")).status_code == 404

                new_reach_detail = (await http.get(f"/servers/{new_reach_id}")).json()
                assert new_reach_detail["server_name"] == "Новый Docker хост"
                assert set(new_reach_detail["tags"]) == {"host", "docker"}
                assert "контейнерами" in new_reach_detail["short_desc"]

                # Stale DELETE on old_reach_id returns 404 and leaves new_reach_id intact!
                assert (await http.delete(f"/servers/{old_reach_id}")).status_code == 404
                assert (await http.get(f"/servers/{new_reach_id}")).status_code == 200

                # Open NEW work chat after re-add -> orchestrator sees fresh names/tags/descs, 0 old names!
                w2_sid = (
                    await mgr.create_session(
                        CreateSessionRequest(
                            command_id="r13-w2-open",
                            mode="work",
                            replace_session_id=mgr.active_session_id,
                        )
                    )
                ).session_id
                await drive_wait_step(
                    mgr,
                    w2_sid,
                    ScriptedInputStep(
                        command_id="r13-w2-p1",
                        input_kind="prompt",
                        expected_wait_kind="prompt",
                        expected_target_role="orchestrator",
                        text="Какие серверы сейчас добавлены?",
                    ),
                    journal=journal,
                )
                work_client.assert_complete()
                orch_ctx_readded = str(work_client.snapshots[1].messages[1].content)
                assert "Новый Docker хост" in orch_ctx_readded
                assert "Филиал новый" in orch_ctx_readded
                assert "docker" in orch_ctx_readded
                assert "Старый хост" not in orch_ctx_readded
                assert "Удалённый хост" not in orch_ctx_readded

                # Verify H-P6 -> H-P5 boundary isolation on re-added host_unreach (pre-re-add old record ignored!)
                readd_meta = installer.get_instance_metadata(new_unreach_id)
                assert readd_meta is not None
                h_exec = HandleExecutor()
                res_readd = await h_exec.execute(
                    "host.load_profile",
                    {
                        "resource": "cpu",
                        "step": "hour",
                        "window": {
                            "start": "2026-12-08T08:00:00Z",
                            "end": "2026-12-08T11:00:00Z",
                        },
                    },
                    host_unreach.make_reader(),
                    readd_meta.to_host_runtime_context(
                        clock=lambda: datetime(2026, 12, 8, 11, 0, 0, tzinfo=UTC)
                    ),
                    role="local",
                    tags=("host",),
                )
                assert isinstance(res_readd, Observation)
                # Only the post-re-add sample (37.0 %) is visible; pre-re-add 24.0 % at 09:00 is excluded!
                first_row = res_readd.data[0]
                raw_groups = first_row.get("groups")
                assert isinstance(raw_groups, list)
                non_empty_buckets = [
                    g
                    for g in raw_groups
                    if isinstance(g, dict)
                    and isinstance((cnt := g.get("sample_count")), int)
                    and cnt > 0
                ]
                assert len(non_empty_buckets) == 1
                assert non_empty_buckets[0]["bucket"] == "10"
                assert non_empty_buckets[0]["max_pct"] == pytest.approx(37.0)
        finally:
            engine.dispose()


# ---------------------------------------------------------------------------
# Check Row 14: Real H-P6 Full Lifecycle + Confirmed Failure After Config Write -> Clean Rollback
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a07_row14_real_hp6_lifecycle_and_confirmed_failure_rollback_exact_inventory(
    tmp_path: Path,
) -> None:
    """Row 14: (A) Add -> H-P5 read -> H-P6 delete == exact pre-inventory; (B) failure after config write rolls back cleanly."""
    # --- Part A: Add -> real H-P5 read of freshly installed logger -> real H-P6 delete == exact inventory ---
    engine_a, repo_a, journal_a, _ = _make_sqlite_env(tmp_path, "row14_lifecycle.sqlite")
    ip_a = "192.0.2.70"
    t_a = datetime(2026, 12, 8, 9, 0, 0, tzinfo=UTC)

    async with AcceptanceLifecycleHost(allowed_user="deployer", now_epoch=t_a.timestamp()) as host_a:
        try:
            configure_inspection_host(host_a, allowed_profiles=("host",), policies=A07_INSTALL_POLICIES)
            host_a.write_fixture_file("/var/log/foreign-service.log", "foreign-log-content\n")
            host_a.emitted_cpu_active = 53.5
            host_a.enable_ready_telegraf_records()

            inv_before_a = host_a.capture_inventory()
            installer_a = make_a07_system_installer({ip_a: host_a}, clock=lambda: t_a)
            remover_a = make_a07_system_remover({ip_a: host_a})
            del_svc_a = ServerDeletionService(servers=repo_a, journal=journal_a, remover=remover_a)

            client_a = make_a07_i06_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Стендовый сервер для проверки полного жизненного цикла.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04 LTS"},
                        },
                        call_id="r14a-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Стенд цикл",
                            "short-desc": "Сервер проверки жизненного цикла",
                            "tags-short-desc": {"host": "Ubuntu 22.04"},
                        },
                        call_id="r14a-card",
                    ),
                ],
                fixture_ref="row14a-lifecycle",
            )
            clock_a = step_utc_clock(t_a)
            deps_a = AddGraphDeps(
                turn_runner=TurnRunner(client_a, get_real_qwen38_gate(), utc_now=clock_a),
                server_repo=repo_a,
                journal=journal_a,
                installer=installer_a,
                install_policies=A07_INSTALL_POLICIES,
                connection_factory=lambda _f, c: Connection(
                    host="127.0.0.1",
                    user=c.user,
                    private_key=c.get_ssh_key(),
                    known_hosts=str(host_a.known_hosts_path),
                    port=host_a.port,
                ),
                ssh_retry_delay_s=0.01,
                utc_now=clock_a,
            )
            mgr_a = SessionManager(
                server_repo=repo_a,
                journal=journal_a,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(deps_a)),
                installer=installer_a,
            )

            sid_a = await _run_quick_add_server(
                mgr=mgr_a,
                journal=journal_a,
                host=host_a,
                ip=ip_a,
                operation_id="op-r14-a",
                command_prefix="r14a",
            )
            client_a.assert_complete()
            assert (await mgr_a.get_snapshot(sid_a)).closed.reason == "added"  # type: ignore[union-attr]

            # Read real logger snapshot via REAL H-P5 HandleExecutor()
            server_id_a = repo_a.list_servers_public()[0]["server_id"]
            meta_a = installer_a.get_instance_metadata(server_id_a)
            assert meta_a is not None
            h_exec = HandleExecutor()
            obs = await h_exec.execute(
                "host.load_profile",
                {
                    "resource": "cpu",
                    "step": "hour",
                    "window": {
                        "start": "2026-12-08T08:00:00Z",
                        "end": "2026-12-08T10:00:00Z",
                    },
                },
                host_a.make_reader(),
                meta_a.to_host_runtime_context(clock=lambda: t_a + timedelta(minutes=10)),
                role="local",
                tags=("host",),
            )
            assert isinstance(obs, Observation)
            obs_groups = obs.data[0].get("groups")
            assert isinstance(obs_groups, list)
            bucket_09 = next(
                g for g in obs_groups if isinstance(g, dict) and g.get("bucket") == "09"
            )
            assert bucket_09["max_pct"] == pytest.approx(53.5)

            # Delete via real U-P6 ServerDeletionService + H-P6 SystemServerRemover
            del_outcome = await del_svc_a.delete_server(server_id_a)
            assert del_outcome.host_reachable is True
            assert del_outcome.cleanup_outcome == "cleaned"
            assert del_outcome.residual == ()
            assert del_outcome.warning is None
            assert repo_a.list_servers_public() == []

            # Host inventory matches pre-install snapshot BIT-FOR-BIT (0 remnants, foreign file intact!)
            assert host_a.capture_inventory() == inv_before_a
        finally:
            engine_a.dispose()

    # --- Part B: Confirmed install failure AFTER writing own config -> exact rollback, 0 SQLite rows! ---
    engine_b, repo_b, journal_b, _ = _make_sqlite_env(tmp_path, "row14_rollback.sqlite")
    ip_b = "192.0.2.71"
    t_b = datetime(2026, 12, 8, 9, 30, 0, tzinfo=UTC)

    async with AcceptanceLifecycleHost(allowed_user="deployer", now_epoch=t_b.timestamp()) as host_b:
        try:
            configure_inspection_host(host_b, allowed_profiles=("host",), policies=A07_INSTALL_POLICIES)
            host_b.write_fixture_file("/var/log/foreign-service.log", "must-survive-rollback\n")
            inv_before_b = host_b.capture_inventory()

            # Controlled fault AFTER writing own Telegraf config!
            installer_b = make_a07_system_installer(
                {ip_b: host_b},
                fault_after_step="write_telegraf_config",
                clock=lambda: t_b,
            )
            client_b = make_a07_i06_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Сервер для проверки отката при сбое установки.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04 LTS"},
                        },
                        call_id="r14b-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Стенд откат",
                            "short-desc": "Сервер проверки отката",
                            "tags-short-desc": {"host": "Ubuntu 22.04"},
                        },
                        call_id="r14b-card",
                    ),
                ],
                fixture_ref="row14b-rollback",
            )
            clock_b = step_utc_clock(t_b)
            deps_b = AddGraphDeps(
                turn_runner=TurnRunner(client_b, get_real_qwen38_gate(), utc_now=clock_b),
                server_repo=repo_b,
                journal=journal_b,
                installer=installer_b,
                install_policies=A07_INSTALL_POLICIES,
                connection_factory=lambda _f, c: Connection(
                    host="127.0.0.1",
                    user=c.user,
                    private_key=c.get_ssh_key(),
                    known_hosts=str(host_b.known_hosts_path),
                    port=host_b.port,
                ),
                ssh_retry_delay_s=0.01,
                utc_now=clock_b,
            )
            mgr_b = SessionManager(
                server_repo=repo_b,
                journal=journal_b,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(deps_b)),
                installer=installer_b,
            )

            sid_b = await _run_quick_add_server(
                mgr=mgr_b,
                journal=journal_b,
                host=host_b,
                ip=ip_b,
                operation_id="op-r14-b",
                command_prefix="r14b",
            )
            client_b.assert_complete()

            snap_b = await mgr_b.get_snapshot(sid_b)
            assert snap_b.closed is not None
            assert snap_b.closed.reason == "install_failed"
            assert installer_b.total_install_starts == 1
            assert repo_b.list_servers_public() == []

            # Host rolled back BIT-FOR-BIT to pre-install inventory (own config gone, foreign log & nginx intact!)
            assert host_b.capture_inventory() == inv_before_b

            # Journal records failed_clean with failure_step & empty residual
            add_steps = journal_b.list_events(scope_kind="session", scope_id=sid_b, kind="add.step")
            failed_clean_steps = [
                ev
                for ev in add_steps
                if ev.payload.get("step") == "install" and ev.payload.get("outcome") == "failed_clean"
            ]
            assert len(failed_clean_steps) == 1
            step_payload = failed_clean_steps[0].payload
            assert step_payload["residual"] == []
            assert "write_telegraf_config" in step_payload["applied"]
        finally:
            engine_b.dispose()


# ---------------------------------------------------------------------------
# Check Row 15: Lost H Response -> Reconcile Leaves `unknown` -> internal_error + needs_reconciliation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a07_row15_lost_installer_response_and_unknown_reconcile_real_system_installer(
    tmp_path: Path,
) -> None:
    """Row 15: Lost H response, reconcile leaves unknown -> internal_error + needs_reconciliation=True, 0 retry/commit/cleanup."""
    engine, repo, journal, _ = _make_sqlite_env(tmp_path, "row15_unknown.sqlite")
    ip = "192.0.2.75"
    t0 = datetime(2026, 12, 8, 10, 0, 0, tzinfo=UTC)

    async with AcceptanceLifecycleHost(allowed_user="deployer", now_epoch=t0.timestamp()) as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",), policies=A07_INSTALL_POLICIES)
            # Drop SSH connection on BOTH `install` AND `inspect_instance` (reconcile)!
            host.drop_on_installer_commands.update({"install", "inspect_instance"})

            installer = make_a07_system_installer({ip: host}, clock=lambda: t0)
            client = make_a07_i06_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Сервер с обрывом ответа установщика.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04 LTS"},
                        },
                        call_id="r15-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сервер сверки",
                            "short-desc": "Сервер проверки unknown-сверки",
                            "tags-short-desc": {"host": "Ubuntu 22.04"},
                        },
                        call_id="r15-card",
                    ),
                ],
                fixture_ref="row15-unknown",
            )
            clock = step_utc_clock(t0)
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                server_repo=repo,
                journal=journal,
                installer=installer,
                install_policies=A07_INSTALL_POLICIES,
                connection_factory=lambda _f, c: Connection(
                    host="127.0.0.1",
                    user=c.user,
                    private_key=c.get_ssh_key(),
                    known_hosts=str(host.known_hosts_path),
                    port=host.port,
                ),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(deps)),
                installer=installer,
            )

            sid = await _run_quick_add_server(
                mgr=mgr,
                journal=journal,
                host=host,
                ip=ip,
                operation_id="op-r15-unk",
                command_prefix="r15",
            )
            client.assert_complete()

            snap = await mgr.get_snapshot(sid)
            assert snap.closed is not None
            assert snap.closed.reason == "internal_error"

            # Strictly 1 install attempt, 1 read-only inspect_instance reconcile, ZERO retry install, ZERO auto-cleanup!
            assert installer.total_install_starts == 1
            cmds = [str(r.get("command")) for r in host.installer_requests]
            assert cmds == ["install", "inspect_instance"]
            assert "rollback" not in cmds
            assert "compensate" not in cmds
            assert "uninstall" not in cmds
            assert repo.list_servers_public() == []

            # Journal preserves needs_reconciliation=True
            sys_errs = journal.list_events(scope_kind="session", scope_id=sid, kind="system.error")
            assert len(sys_errs) >= 1
            assert any(ev.payload.get("needs_reconciliation") is True for ev in sys_errs)
        finally:
            engine.dispose()


# ---------------------------------------------------------------------------
# Invariant 1 + Group E Wait-Point Exports & Group I (I10/I11) Reference Inputs
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a07_invariant1_wait_mismatch_error_without_sending_command_and_five_wait_kinds(
    tmp_path: Path,
) -> None:
    """Invariant 1: WaitMismatchError captures first mismatch BEFORE sending command; all 5 wait kinds verified."""
    engine, repo, journal, _ = _make_sqlite_env(tmp_path, "inv1_waits.sqlite")
    ip = "192.0.2.99"

    async with AcceptanceLifecycleHost(allowed_user="deployer") as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",), policies=A07_INSTALL_POLICIES)
            work_client = make_a07_i06_client(
                [
                    make_scripted_tool_reply(
                        "ask-user",
                        {"question": "Уточните сервер."},
                        call_id="w-ask-1",
                    )
                ],
                fixture_ref="inv1-work",
            )
            add_client = make_a07_i06_client(
                [
                    make_scripted_tool_reply(
                        "ask-user",
                        {"question": "Уточните путь бэкапов."},
                        call_id="a-insp-ask",
                    ),
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Описание сервера.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04"},
                        },
                        call_id="a-insp-sub",
                    ),
                    make_scripted_tool_reply(
                        "QA",
                        {"question": "Чем сервер отличается от соседа?"},
                        call_id="a-cur-qa",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сервер тест",
                            "short-desc": "Тестовый сервер",
                            "tags-short-desc": {"host": "Ubuntu 22.04"},
                        },
                        call_id="a-cur-card",
                    ),
                ],
                fixture_ref="inv1-add",
            )
            clock = step_utc_clock()
            work_deps = WorkGraphDeps(
                turn_runner=TurnRunner(work_client, get_real_qwen38_gate(), utc_now=clock),
                utc_now=clock,
            )
            add_deps = AddGraphDeps(
                turn_runner=TurnRunner(add_client, get_real_qwen38_gate(), utc_now=clock),
                server_repo=repo,
                journal=journal,
                install_policies=A07_INSTALL_POLICIES,
                connection_factory=lambda _f, c: Connection(
                    host="127.0.0.1",
                    user=c.user,
                    private_key=c.get_ssh_key(),
                    known_hosts=str(host.known_hosts_path),
                    port=host.port,
                ),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(
                    work_graph=build_work_graph(work_deps),
                    add_graph=build_add_graph(add_deps),
                ),
            )

            # 1. work/prompt wait point
            wsid = (await mgr.create_session(CreateSessionRequest(command_id="w-open", mode="work"))).session_id
            wp_work_prompt = await extract_wait_point(mgr, wsid, journal=journal)
            assert wp_work_prompt.wait_kind == "prompt"
            assert wp_work_prompt.target_role == "orchestrator"

            # Mismatch on wait_kind BEFORE sending command: expects 'question' while 'prompt' is open!
            cursor_before = wp_work_prompt.cursor
            with pytest.raises(WaitMismatchError) as exc_kind:
                await drive_wait_step(
                    mgr,
                    wsid,
                    ScriptedInputStep(
                        command_id="never-sent-cmd-1",
                        input_kind="reply",
                        expected_wait_kind="question",
                        expected_target_role="orchestrator",
                        text="Ответ, который не должен отправиться",
                    ),
                    journal=journal,
                )
            assert exc_kind.value.mismatch_field == "wait_kind"
            assert exc_kind.value.expected_wait_kind == "question"
            assert exc_kind.value.actual_wait_kind == "prompt"
            assert exc_kind.value.session_id == wsid
            # Verify command was NOT sent: cursor unchanged, 0 model calls!
            assert (await mgr.get_snapshot(wsid)).cursor == cursor_before
            assert len(work_client.snapshots) == 0

            # 2. work/question wait point
            await drive_wait_step(
                mgr,
                wsid,
                ScriptedInputStep(
                    command_id="w-p1",
                    input_kind="prompt",
                    expected_wait_kind="prompt",
                    expected_target_role="orchestrator",
                    text="Проверь сервер",
                ),
                journal=journal,
            )
            wp_work_q = await extract_wait_point(mgr, wsid, journal=journal)
            assert wp_work_q.wait_kind == "question"
            assert wp_work_q.target_role == "orchestrator"

            # Without journal, question authorship stays None (never fabricated!) and fails role assertion!
            wp_no_journal = await extract_wait_point(mgr, wsid, journal=None)
            assert wp_no_journal.wait_kind == "question"
            assert wp_no_journal.target_role is None
            with pytest.raises(WaitMismatchError) as exc_unverified:
                assert_expected_wait(wp_no_journal, wait_kind="question", target_role="orchestrator")
            assert exc_unverified.value.mismatch_field == "target_role"

            # 3. add/inspector_question -> 4. add/curator_question -> 5. add/card wait points!
            adm = await mgr.register_admission(
                operation_id="op-inv1",
                form=validate_server_form(
                    {
                        "conn-ip": ip,
                        "conn-user": "deployer",
                        "conn-ssh-key": host.user_key.export_private_key().decode("utf-8"),
                        "description": "Проверка точек ожидания",
                    }
                ),
            )
            asid = (
                await mgr.create_session(
                    CreateSessionRequest(
                        command_id="a-open",
                        mode="add",
                        admission_id=adm.admission_id,
                        replace_session_id=wsid,
                    )
                )
            ).session_id
            await mgr.wait_for_background_step(asid)

            wp_insp_q = await extract_wait_point(mgr, asid, journal=journal)
            assert wp_insp_q.wait_kind == "question"
            assert wp_insp_q.target_role == "inspector"

            # Mismatch on target_role (expect curator while inspector asked) -> NO command sent!
            insp_cursor = wp_insp_q.cursor
            with pytest.raises(WaitMismatchError) as exc_role:
                await drive_wait_step(
                    mgr,
                    asid,
                    ScriptedInputStep(
                        command_id="never-sent-cmd-2",
                        input_kind="reply",
                        expected_wait_kind="question",
                        expected_target_role="curator",
                        text="Не должно отправиться",
                    ),
                    journal=journal,
                )
            assert exc_role.value.mismatch_field == "target_role"
            assert exc_role.value.expected_target_role == "curator"
            assert exc_role.value.actual_target_role == "inspector"
            assert (await mgr.get_snapshot(asid)).cursor == insp_cursor

            await drive_wait_step(
                mgr,
                asid,
                ScriptedInputStep(
                    command_id="a-r-insp",
                    input_kind="reply",
                    expected_wait_kind="question",
                    expected_target_role="inspector",
                    text="/mnt/nas/pg",
                ),
                journal=journal,
            )

            wp_cur_q = await extract_wait_point(mgr, asid, journal=journal)
            assert wp_cur_q.wait_kind == "question"
            assert wp_cur_q.target_role == "curator"

            await drive_wait_step(
                mgr,
                asid,
                ScriptedInputStep(
                    command_id="a-r-cur",
                    input_kind="reply",
                    expected_wait_kind="question",
                    expected_target_role="curator",
                    text="Тестовый контур",
                ),
                journal=journal,
            )

            wp_card = await extract_wait_point(mgr, asid, journal=journal)
            assert wp_card.wait_kind == "card"
            assert wp_card.target_role == "curator"
            assert wp_card.revision == 1
            assert wp_card.card_fields is not None
            assert wp_card.card_fields["server_name"] == "Сервер тест"

            # Mismatch on card revision (expects rev 2 while rev 1 is open) -> NO command sent!
            card_cursor = wp_card.cursor
            with pytest.raises(WaitMismatchError) as exc_rev:
                await drive_wait_step(
                    mgr,
                    asid,
                    ScriptedInputStep(
                        command_id="never-sent-cmd-3",
                        input_kind="confirm",
                        expected_wait_kind="card",
                        expected_target_role="curator",
                        expected_revision=2,
                    ),
                    journal=journal,
                )
            assert exc_rev.value.mismatch_field == "revision"
            assert exc_rev.value.expected_revision == 2
            assert exc_rev.value.actual_revision == 1
            assert (await mgr.get_snapshot(asid)).cursor == card_cursor

            # Export all 5 wait points cleanly to JSON for Group E (E11/E13/E14)
            exported = summarize_wait_points([wp_work_prompt, wp_work_q, wp_insp_q, wp_cur_q, wp_card])
            serialized = json.dumps(exported, ensure_ascii=False)
            assert len(exported) == 5
            assert [item["wait_kind"] for item in exported] == [
                "prompt",
                "question",
                "question",
                "question",
                "card",
            ]
            assert [item["target_role"] for item in exported] == [
                "orchestrator",
                "orchestrator",
                "inspector",
                "curator",
                "curator",
            ]
            assert isinstance(serialized, str)

            work_client.assert_complete()
            add_client.assert_complete()
        finally:
            engine.dispose()


def test_a07_i10_four_role_reference_inputs_and_system_manifest_factory() -> None:
    """Group I (I10/I11) export: all 4 roles + A-04 single-handle pass real ContextBudgetGate & prepare_request."""
    gate = get_real_qwen38_gate()
    bundle_1 = build_i10_four_role_reference_inputs(context_gate=gate, seed=42)
    bundle_2 = build_i10_four_role_reference_inputs(context_gate=gate, seed=42)

    assert len(bundle_1.all_inputs) == 5
    assert set(bundle_1.by_key().keys()) == {
        "orchestrator",
        "local_agent",
        "local_agent_single_handle",
        "inspector",
        "curator",
    }

    for ref_1, ref_2 in zip(bundle_1.all_inputs, bundle_2.all_inputs, strict=True):
        # 100% deterministic across runs
        assert ref_1.prepared_sha256 == ref_2.prepared_sha256
        assert ref_1.prepared_bytes_len == ref_2.prepared_bytes_len
        assert ref_1.prepared.body == ref_2.prepared.body
        # Passes real Qwen3.8-27B GGUF ContextBudgetGate (65,536 - 8,192 = 57,344)
        assert ref_1.budget_result is not None
        assert ref_1.budget_result.allowed is True
        assert 0 < ref_1.budget_result.input_tokens <= 57_344
        assert len(ref_1.prompt_hash) == 64

    # Exact tool sets per role
    assert bundle_1.orchestrator.tool_names == ("delegate", "ask-user", "answer-user", "reject")
    assert "host.load_peaks" in bundle_1.local_agent.tool_names
    assert "web.now_probe" in bundle_1.local_agent.tool_names
    assert not any(n.startswith("insp.") for n in bundle_1.local_agent.tool_names)
    assert any(
        isinstance(m, ToolMessage) and "24.0" in str(m.content)
        for m in bundle_1.local_agent_single_handle.model_input.messages
    )
    assert sum(1 for n in bundle_1.inspector.tool_names if n.startswith("insp.")) == 12
    assert bundle_1.curator.tool_names == ("QA", "confirmation", "deny")

    # Summary dict is pure JSON-serializable for I10/I11 reports
    summary = bundle_1.to_summary_dict()
    assert summary["model"] == "stackhand-qwen38-27b:q8"
    assert len(summary["inputs"]) == 5
    json.dumps(summary, ensure_ascii=False)

    # Verify make_system_manifest_spec_factory helper directly
    from stackhand.agents import (
        AddConsentPayload,
        CardFields,
        InspectorArtifact,
        InspectorFormProjection,
    )

    factory = make_system_manifest_spec_factory(
        manifest_version="v0.4-min",
        profile_builder=lambda p: HostObservationProfile(
            tags=p.supported_manifest_tags,
            backup_dirs=("/mnt/nas/pg",),
        ),
    )
    sample_payload = AddConsentPayload(
        session_id="sess-f",
        operation_id="op-f",
        wait_id="wait-f",
        revision=1,
        card=CardFields(
            server_name="Сервер",
            short_desc="Кратко",
            tags=("host", "unsupported:db"),
            tags_short_desc={"host": "Хост", "unsupported:db": "БД"},
        ),
        artifact=InspectorArtifact(
            full_desc="Полное описание",
            tags=("host", "unsupported:db"),
            tags_full_desc={"host": "Хост", "unsupported:db": "БД"},
        ),
        supported_manifest_tags=("host",),
        consent_text="Согласие",
        form=InspectorFormProjection(
            conn_ip="192.0.2.1",
            conn_user="deployer",
            description="Форма",
        ),
    )
    spec = factory(sample_payload)
    assert spec.supported_tags == ("host",)
    assert any(s.src == "backup_files" and s.target == "/mnt/nas/pg" for s in spec.required_sources)
