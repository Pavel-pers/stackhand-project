"""Acceptance tests for Group U U-P2 session, LangGraph, receipt, feedback, and restart checks.

Covers: U-P2-T06, U-P2-T07, U-P2-T08, U-P2-T09, U-P2-T11, U-P2-T12, U-P2-T13, U-P2-T15.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import date
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text

from stackhand.app.api import create_app
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import (
    AddScriptConfig,
    InstallReceipt,
    LangGraphSessionRunner,
    WorkScriptStep,
    build_scripted_add_graph,
    build_scripted_work_graph,
)
from stackhand.app.journal import (
    ADD_DEFAULT_TITLE,
    INTERNAL_ERROR_USER_MESSAGE,
    VALID_CLOSE_REASONS,
    JournalStore,
)
from stackhand.app.servers import InstallIntent, ServerRepository, TransportCredentials

_TEST_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\nTEST-SESSION-KEY\n-----END OPENSSH PRIVATE KEY-----"


def _make_async_client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def _do_preflight(
    client: httpx.AsyncClient,
    *,
    ip: str = "192.0.2.80",
    user: str = "ops",
    description: str = "Тестовый Linux-сервер",
) -> dict[str, Any]:
    res = await client.post(
        "/servers/preflight",
        json={
            "conn-ip": ip,
            "conn-user": user,
            "conn-ssh-key": _TEST_KEY,
            "description": description,
        },
    )
    assert res.status_code == 200, res.text
    return dict(res.json())


def _seed_server(
    repo: ServerRepository,
    *,
    op_id: str,
    server_id: str,
    server_name: str,
    ip: str,
) -> None:
    intent = repo.create_install_intent(
        operation_id=op_id,
        session_id=f"sess-{op_id}",
        card_revision=1,
        manifest_version="v0.4-min",
        conn_ip=ip,
        conn_user="ops",
        ssh_key=_TEST_KEY,
        server_name=server_name,
        short_desc=f"Сервер {server_name}",
        full_desc=f"Полное описание {server_name}.",
        tags=["host"],
        tags_short_desc={"host": f"Хост {server_name}"},
        tags_full_desc={"host": f"Подробности хоста {server_name}"},
        inspected_on=date(2026, 12, 10),
        server_id=server_id,
    )
    repo.commit_server_from_intent(intent.operation_id, intent.server_id, ready_verified=True)


# ---------------------------------------------------------------------------
# U-P2-T06
# ---------------------------------------------------------------------------


async def test_u_p2_t06_work_prompt_stale_replace_409_valid_replace_and_idempotent_retry(
    tmp_path: Path,
) -> None:
    """U-P2-T06: Create work, send prompt, fail replace with stale ID (409 preserves admission),
    replace with real ID -> old title == prompt & new_chat, retry create -> same receipt.
    """
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't06.sqlite'}")
    create_schema(engine)
    app = create_app(engine=engine)
    mgr = app.state.services.session_manager

    first_prompt = "Проверь свободное место на сервере бухгалтерии"

    async with _make_async_client(app) as client:
        # 1. Create work session and send prompt.
        r_work = await client.post(
            "/sessions",
            json={"mode": "work", "command_id": "cmd-t06-work-1"},
        )
        assert r_work.status_code == 200
        work_sid = r_work.json()["session_id"]

        snap_w0 = (await client.get(f"/sessions/{work_sid}")).json()
        assert snap_w0["pending"]["kind"] == "prompt"

        r_prompt = await client.post(
            f"/sessions/{work_sid}/input",
            json={
                "command_id": "cmd-t06-prompt-1",
                "input": {
                    "kind": "prompt",
                    "wait_id": snap_w0["pending"]["id"],
                    "text": first_prompt,
                },
            },
        )
        assert r_prompt.status_code == 200
        await mgr.wait_for_background_step(work_sid)

        # 2. Obtain valid preflight admission.
        pre = await _do_preflight(client, ip="192.0.2.60")
        adm_id = pre["admission_id"]

        # 3. Attempt replacement with stale replace_session_id -> 409, admission preserved!
        r_stale = await client.post(
            "/sessions",
            json={
                "mode": "add",
                "command_id": "cmd-t06-replace-stale",
                "admission_id": adm_id,
                "replace_session_id": "sess-stale-does-not-match",
            },
        )
        assert r_stale.status_code == 409
        assert await mgr.is_admission_available(adm_id)
        reg_after_409 = (await client.get("/sessions")).json()
        assert reg_after_409["active_session_id"] == work_sid

        # 3b. Missing replace_session_id while active session exists -> 409, admission preserved!
        r_no_replace = await client.post(
            "/sessions",
            json={
                "mode": "add",
                "command_id": "cmd-t06-replace-missing",
                "admission_id": adm_id,
            },
        )
        assert r_no_replace.status_code == 409
        assert await mgr.is_admission_available(adm_id)

        # 3c. Passing admission_id to work mode -> 409, admission preserved!
        r_work_adm = await client.post(
            "/sessions",
            json={
                "mode": "work",
                "command_id": "cmd-t06-work-with-adm",
                "admission_id": adm_id,
                "replace_session_id": work_sid,
            },
        )
        assert r_work_adm.status_code == 409
        assert await mgr.is_admission_available(adm_id)

        # 4. Replace with real active work_sid -> 200!
        replace_payload = {
            "mode": "add",
            "command_id": "cmd-t06-replace-ok",
            "admission_id": adm_id,
            "replace_session_id": work_sid,
        }
        r_replace = await client.post("/sessions", json=replace_payload)
        assert r_replace.status_code == 200
        receipt_1 = r_replace.json()
        add_sid = receipt_1["session_id"]
        assert add_sid != work_sid
        assert not await mgr.is_admission_available(adm_id)

        # Verify registry: only "Добавление сервера" active, old title equals first prompt.
        reg_after = (await client.get("/sessions")).json()
        assert reg_after["active_session_id"] == add_sid
        assert len(reg_after["sessions"]) == 2
        assert reg_after["sessions"][0] == {
            "session_id": add_sid,
            "mode": "add",
            "title": ADD_DEFAULT_TITLE,
        }
        assert reg_after["sessions"][1] == {
            "session_id": work_sid,
            "mode": "work",
            "title": first_prompt,
        }

        # Verify old chat closed with reason="new_chat".
        old_snap = (await client.get(f"/sessions/{work_sid}")).json()
        assert old_snap["closed"] == {"kind": "closed", "reason": "new_chat"}
        assert old_snap["pending"] is None
        assert old_snap["can_stop"] is False

        # 5. Exact repeat of POST /sessions with same command_id returns identical receipt!
        await mgr.wait_for_background_step(add_sid)
        r_repeat = await client.post("/sessions", json=replace_payload)
        assert r_repeat.status_code == 200
        assert r_repeat.json() == receipt_1

    await mgr.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P2-T07
# ---------------------------------------------------------------------------


async def test_u_p2_t07_reply_idempotency_single_thread_resume_stale_wait_409_404_422(
    tmp_path: Path,
) -> None:
    """U-P2-T07: Repeat reply -> same 200 receipt & 1 thread resume; stale wait -> 409; 404; 422."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't07.sqlite'}")
    create_schema(engine)
    work_graph = build_scripted_work_graph(
        steps=(
            WorkScriptStep(
                action="question",
                status_text="Анализирую запрос…",
                text="Какой сервер интересует?",
                options=("Сервер A", "Сервер B"),
            ),
            WorkScriptStep(
                action="question",
                status_text="Уточняю интервал…",
                text="За какой период проверить логи?",
                options=(),
            ),
            WorkScriptStep(
                action="reply_wait_prompt",
                text="Ошибок за последний час нет.",
            ),
        )
    )
    runner = LangGraphSessionRunner(work_graph=work_graph)
    app = create_app(engine=engine, runner=runner)
    mgr = app.state.services.session_manager

    async with _make_async_client(app) as client:
        sid = (
            await client.post("/sessions", json={"mode": "work", "command_id": "cmd-t07-create"})
        ).json()["session_id"]
        w0 = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]

        await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "cmd-t07-p0",
                "input": {"kind": "prompt", "wait_id": w0, "text": "Есть ошибки nginx?"},
            },
        )
        await mgr.wait_for_background_step(sid)
        snap_q1 = (await client.get(f"/sessions/{sid}")).json()
        assert snap_q1["pending"]["kind"] == "question"
        w1 = snap_q1["pending"]["id"]

        # Exact repeat of reply with the same command_id -> identical 200 receipts & 1 thread resume!
        reply_req = {
            "command_id": "cmd-t07-reply-1",
            "input": {"kind": "reply", "wait_id": w1, "text": "Сервер A"},
        }
        r1 = await client.post(f"/sessions/{sid}/input", json=reply_req)
        assert r1.status_code == 200
        await mgr.wait_for_background_step(sid)

        r2 = await client.post(f"/sessions/{sid}/input", json=reply_req)
        assert r2.status_code == 200
        assert r2.json() == r1.json()

        stats = runner.get_thread_stats(sid)
        assert stats.starts == 1
        assert stats.resumes == 1
        assert stats.resume_inputs[0]["type"] == "reply"
        assert stats.resume_inputs[0]["wait_id"] == w1
        assert stats.resume_inputs[0]["command_id"] == "cmd-t07-reply-1"
        assert stats.resume_inputs[0]["text"] == "Сервер A"

        snap_q2 = (await client.get(f"/sessions/{sid}")).json()
        assert snap_q2["pending"]["kind"] == "question"
        w2 = snap_q2["pending"]["id"]
        assert w2 != w1

        # New command targeting stale wait_id W1 -> 409, and new wait W2 stays preserved!
        r_stale = await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "cmd-t07-reply-stale",
                "input": {"kind": "reply", "wait_id": w1, "text": "Поздний ответ"},
            },
        )
        assert r_stale.status_code == 409
        snap_after_409 = (await client.get(f"/sessions/{sid}")).json()
        assert snap_after_409["pending"] == {"id": w2, "kind": "question"}
        assert runner.get_thread_stats(sid).resumes == 1

        # Verify invalid input.kind for current wait (Group A WAIT_ALLOWED_INPUTS) -> 409, W2 intact!
        r_wrong_kind = await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "cmd-t07-wrong-kind",
                "input": {"kind": "confirm", "wait_id": w2},
            },
        )
        assert r_wrong_kind.status_code == 409
        assert (await client.get(f"/sessions/{sid}")).json()["pending"] == {
            "id": w2,
            "kind": "question",
        }

        # Unknown session -> 404.
        r_404 = await client.post(
            "/sessions/sess-unknown-t07/input",
            json={"command_id": "cmd-404", "input": {"kind": "stop"}},
        )
        assert r_404.status_code == 404
        assert r_404.json()["code"] == "session_not_found"

        # Invalid input schema (extra field / missing text / wait_id on stop) -> 422.
        r_422_a = await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "cmd-422-a",
                "input": {"kind": "stop", "wait_id": w2},
            },
        )
        assert r_422_a.status_code == 422

        r_422_b = await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "cmd-422-b",
                "input": {"kind": "reply", "wait_id": w2},
            },
        )
        assert r_422_b.status_code == 422

        # Wait W2 is still intact and accepts a valid reply!
        r_ok_w2 = await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "cmd-t07-reply-2",
                "input": {"kind": "reply", "wait_id": w2, "text": "За последний час"},
            },
        )
        assert r_ok_w2.status_code == 200
        await mgr.wait_for_background_step(sid)
        assert runner.get_thread_stats(sid).resumes == 2

    await mgr.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P2-T08
# ---------------------------------------------------------------------------


class _DelayedInstaller:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls: list[tuple[str, str]] = []

    async def install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        self.calls.append((intent.operation_id, intent.server_id))
        self.started.set()
        await self.release.wait()
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="ready",
            applied=("install_telegraf", "verify_ready"),
        )

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]:
        _ = (intent, credentials)
        return ("cleaned", ())


async def test_u_p2_t08_two_remarks_concurrent_duplicate_confirm_protected_phase_then_added(
    tmp_path: Path,
) -> None:
    """U-P2-T08: 2 remarks -> card rev 3 -> concurrent duplicate confirm -> 1 resume & 1 install,
    Stop & replace return 409, protected snapshot verified, then added & committed server.
    """
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't08.sqlite'}")
    create_schema(engine)
    installer = _DelayedInstaller()
    runner = LangGraphSessionRunner(
        add_graph=build_scripted_add_graph(
            AddScriptConfig(
                server_name="Портал",
                short_desc="Веб-портал компании",
                tags=("host", "web"),
                tags_short_desc={"host": "Хост Linux", "web": "Веб-сервер nginx"},
                tags_full_desc={"host": "Полный хост", "web": "Полный веб"},
            )
        )
    )
    app = create_app(engine=engine, runner=runner, installer=installer)
    mgr = app.state.services.session_manager

    async with _make_async_client(app) as client:
        pre = await _do_preflight(client, ip="192.0.2.88")
        sid = (
            await client.post(
                "/sessions",
                json={
                    "mode": "add",
                    "command_id": "cmd-t08-create",
                    "admission_id": pre["admission_id"],
                },
            )
        ).json()["session_id"]
        await mgr.wait_for_background_step(sid)

        # Card revision 1 -> remark 1 -> card revision 2 -> remark 2 -> card revision 3.
        snap1 = (await client.get(f"/sessions/{sid}")).json()
        assert snap1["pending"]["kind"] == "card"
        assert snap1["events"][-1]["data"]["revision"] == 1

        r_rem1 = await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "cmd-t08-rem-1",
                "input": {
                    "kind": "remark",
                    "wait_id": snap1["pending"]["id"],
                    "text": "Добавьте про продакшен",
                },
            },
        )
        assert r_rem1.status_code == 200
        await mgr.wait_for_background_step(sid)

        snap2 = (await client.get(f"/sessions/{sid}")).json()
        assert snap2["pending"]["kind"] == "card"
        assert snap2["events"][-1]["data"]["revision"] == 2

        r_rem2 = await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "cmd-t08-rem-2",
                "input": {
                    "kind": "remark",
                    "wait_id": snap2["pending"]["id"],
                    "text": "Уточните, что внешний доступ через HTTPS",
                },
            },
        )
        assert r_rem2.status_code == 200
        await mgr.wait_for_background_step(sid)

        snap3 = (await client.get(f"/sessions/{sid}")).json()
        assert snap3["pending"]["kind"] == "card"
        assert snap3["events"][-1]["data"]["revision"] == 3
        wait_card_3 = snap3["pending"]["id"]

        # Concurrently deliver TWO identical confirm requests with the same command_id!
        confirm_body = {
            "command_id": "cmd-t08-confirm-3",
            "input": {"kind": "confirm", "wait_id": wait_card_3},
        }
        res_a, res_b = await asyncio.gather(
            client.post(f"/sessions/{sid}/input", json=confirm_body),
            client.post(f"/sessions/{sid}/input", json=confirm_body),
        )
        assert res_a.status_code == 200
        assert res_b.status_code == 200
        assert res_a.json() == res_b.json()

        await asyncio.wait_for(installer.started.wait(), timeout=3.0)

        # Verify protected install snapshot invariants while installer waits!
        snap_inst = (await client.get(f"/sessions/{sid}")).json()
        assert snap_inst["mode"] == "add"
        assert snap_inst["pending"] is None
        assert snap_inst["closed"] is None
        assert snap_inst["can_stop"] is False
        assert snap_inst["current_status"] is not None
        assert snap_inst["current_status"]["kind"] == "status"
        assert snap_inst["current_status"]["can_stop"] is False
        # Server must NOT appear in list until commit!
        assert (await client.get("/servers")).json() == []

        # Stop returns 409 during protected install.
        r_stop = await client.post(
            f"/sessions/{sid}/input",
            json={"command_id": "cmd-t08-stop", "input": {"kind": "stop"}},
        )
        assert r_stop.status_code == 409

        # Replacement POST /sessions returns 409 during protected install.
        r_replace = await client.post(
            "/sessions",
            json={
                "mode": "work",
                "command_id": "cmd-t08-replace",
                "replace_session_id": sid,
            },
        )
        assert r_replace.status_code == 409

        # New command targeting old card wait_id returns 409.
        r_new_confirm = await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "cmd-t08-confirm-new",
                "input": {"kind": "confirm", "wait_id": wait_card_3},
            },
        )
        assert r_new_confirm.status_code == 409

        # Release installer barrier -> commits single server and closes with `added`!
        installer.release.set()
        await mgr.wait_for_background_step(sid)

        snap_done = (await client.get(f"/sessions/{sid}")).json()
        assert snap_done["closed"] == {"kind": "closed", "reason": "added"}
        assert snap_done["pending"] is None
        assert snap_done["can_stop"] is False
        assert len(installer.calls) == 1
        # Total resumes: 2 remarks + 1 confirm = 3 (NOT 4!).
        assert runner.get_thread_stats(sid).resumes == 3

        servers = (await client.get("/servers")).json()
        assert len(servers) == 1
        assert servers[0]["ip"] == "192.0.2.88"
        assert servers[0]["server_name"] == "Портал"

    await mgr.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P2-T09
# ---------------------------------------------------------------------------


async def test_u_p2_t09_decline_stop_on_wait_stop_during_work_and_late_input_409(
    tmp_path: Path,
) -> None:
    """U-P2-T09: decline -> deny (0 install), stop on wait -> stopped, stop during work -> cancelled,
    late input after close -> 409 with zero resume or install.
    """
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't09.sqlite'}")
    create_schema(engine)
    installer = _DelayedInstaller()

    # Case 1: decline on open card -> closed(reason="deny"), zero install, late confirm -> 409.
    runner1 = LangGraphSessionRunner(add_graph=build_scripted_add_graph())
    app1 = create_app(engine=engine, runner=runner1, installer=installer)
    mgr1 = app1.state.services.session_manager

    async with _make_async_client(app1) as client:
        pre = await _do_preflight(client, ip="192.0.2.91")
        sid1 = (
            await client.post(
                "/sessions",
                json={
                    "mode": "add",
                    "command_id": "cmd-t09-add1",
                    "admission_id": pre["admission_id"],
                },
            )
        ).json()["session_id"]
        await mgr1.wait_for_background_step(sid1)
        snap1 = (await client.get(f"/sessions/{sid1}")).json()
        card_wait = snap1["pending"]["id"]

        r_dec = await client.post(
            f"/sessions/{sid1}/input",
            json={
                "command_id": "cmd-t09-decline",
                "input": {"kind": "decline", "wait_id": card_wait},
            },
        )
        assert r_dec.status_code == 200
        snap1_done = (await client.get(f"/sessions/{sid1}")).json()
        assert snap1_done["closed"] == {"kind": "closed", "reason": "deny"}
        assert snap1_done["pending"] is None
        assert len(installer.calls) == 0

        # Late confirm after decline -> 409, zero resume & zero install!
        r_late1 = await client.post(
            f"/sessions/{sid1}/input",
            json={
                "command_id": "cmd-t09-late-confirm",
                "input": {"kind": "confirm", "wait_id": card_wait},
            },
        )
        assert r_late1.status_code == 409
        assert len(installer.calls) == 0
        assert runner1.get_thread_stats(sid1).resumes == 0

    await mgr1.shutdown()

    # Case 2: stop on open question wait -> closed(reason="stopped"), wait consumed, late reply -> 409.
    work_entered = asyncio.Event()
    work_gate = asyncio.Event()
    runner2 = LangGraphSessionRunner(
        work_graph=build_scripted_work_graph(
            steps=(
                WorkScriptStep(action="question", text="Уточните сервер?", options=()),
                WorkScriptStep(action="reply_wait_prompt", text="Не должно выполниться"),
            )
        )
    )
    app2 = create_app(engine=engine, runner=runner2)
    mgr2 = app2.state.services.session_manager

    async with _make_async_client(app2) as client:
        sid2 = (
            await client.post("/sessions", json={"mode": "work", "command_id": "cmd-t09-w2"})
        ).json()["session_id"]
        w_init = (await client.get(f"/sessions/{sid2}")).json()["pending"]["id"]
        await client.post(
            f"/sessions/{sid2}/input",
            json={
                "command_id": "cmd-t09-w2-p",
                "input": {"kind": "prompt", "wait_id": w_init, "text": "Проверь логи"},
            },
        )
        await mgr2.wait_for_background_step(sid2)
        q_wait = (await client.get(f"/sessions/{sid2}")).json()["pending"]["id"]

        r_stop2 = await client.post(
            f"/sessions/{sid2}/input",
            json={"command_id": "cmd-t09-stop-wait", "input": {"kind": "stop"}},
        )
        assert r_stop2.status_code == 200
        snap2_done = (await client.get(f"/sessions/{sid2}")).json()
        assert snap2_done["closed"] == {"kind": "closed", "reason": "stopped"}
        assert snap2_done["pending"] is None

        # Late reply -> 409, zero resume!
        r_late2 = await client.post(
            f"/sessions/{sid2}/input",
            json={
                "command_id": "cmd-t09-late-reply",
                "input": {"kind": "reply", "wait_id": q_wait, "text": "Сервер 1"},
            },
        )
        assert r_late2.status_code == 409
        assert runner2.get_thread_stats(sid2).resumes == 0

    await mgr2.shutdown()

    # Case 3: stop during active background work (paused at barrier) -> task cancelled, closed(stopped).
    runner3 = LangGraphSessionRunner(
        work_graph=build_scripted_work_graph(
            steps=(
                WorkScriptStep(
                    action="reply_wait_prompt",
                    status_text="Собираю метрики…",
                    text="Не должно появиться после Stop",
                    on_entered=work_entered,
                    wait_before_emit=work_gate,
                ),
            )
        )
    )
    app3 = create_app(engine=engine, runner=runner3)
    mgr3 = app3.state.services.session_manager

    async with _make_async_client(app3) as client:
        sid3 = (
            await client.post("/sessions", json={"mode": "work", "command_id": "cmd-t09-w3"})
        ).json()["session_id"]
        w3_init = (await client.get(f"/sessions/{sid3}")).json()["pending"]["id"]
        await client.post(
            f"/sessions/{sid3}/input",
            json={
                "command_id": "cmd-t09-w3-p",
                "input": {"kind": "prompt", "wait_id": w3_init, "text": "Долгий запрос"},
            },
        )
        await asyncio.wait_for(work_entered.wait(), timeout=3.0)

        r_stop3 = await client.post(
            f"/sessions/{sid3}/input",
            json={"command_id": "cmd-t09-stop-active", "input": {"kind": "stop"}},
        )
        assert r_stop3.status_code == 200
        work_gate.set()
        await mgr3.wait_for_background_step(sid3)

        snap3_done = (await client.get(f"/sessions/{sid3}")).json()
        assert snap3_done["closed"] == {"kind": "closed", "reason": "stopped"}
        texts = [ev["data"].get("text", "") for ev in snap3_done["events"]]
        assert all("Не должно появиться после Stop" not in t for t in texts)

        # Late input -> 409!
        r_late3 = await client.post(
            f"/sessions/{sid3}/input",
            json={"command_id": "cmd-t09-late-3", "input": {"kind": "stop"}},
        )
        assert r_late3.status_code == 409

    await mgr3.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P2-T11
# ---------------------------------------------------------------------------


async def test_u_p2_t11_feedback_idempotency_conflict_foreign_message_and_closed_graph(
    tmp_path: Path,
) -> None:
    """U-P2-T11: Duplicate feedback -> identical 200 & 1 DB row; changed rating -> 409;
    foreign message_id -> 404; closed graph stays closed & unresumed.
    """
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't11.sqlite'}")
    create_schema(engine)
    journal = JournalStore(engine)
    runner = LangGraphSessionRunner(
        work_graph=build_scripted_work_graph(
            steps=(
                WorkScriptStep(
                    action="close",
                    assistant_reply_before_close="Свободно 64% диска на /var.",
                    close_reason="answer_limit",
                    text="Достигнут лимит ответов в чате.",
                ),
            )
        )
    )
    app = create_app(engine=engine, journal=journal, runner=runner)
    mgr = app.state.services.session_manager

    async with _make_async_client(app) as client:
        # Session 1 closes with an assistant answer.
        sid1 = (
            await client.post("/sessions", json={"mode": "work", "command_id": "cmd-t11-s1"})
        ).json()["session_id"]
        w1 = (await client.get(f"/sessions/{sid1}")).json()["pending"]["id"]
        await client.post(
            f"/sessions/{sid1}/input",
            json={
                "command_id": "cmd-t11-p1",
                "input": {"kind": "prompt", "wait_id": w1, "text": "Сколько места на /var?"},
            },
        )
        await mgr.wait_for_background_step(sid1)
        snap1 = (await client.get(f"/sessions/{sid1}")).json()
        assert snap1["closed"] == {"kind": "closed", "reason": "answer_limit"}
        assistant_msgs_1 = [
            ev["data"]["message_id"]
            for ev in snap1["events"]
            if ev["data"]["kind"] == "message" and ev["data"]["speaker"] == "assistant"
        ]
        assert len(assistant_msgs_1) == 1
        msg_id_1 = assistant_msgs_1[0]

        # Session 2 produces its own assistant answer (foreign to session 1).
        sid2 = (
            await client.post("/sessions", json={"mode": "work", "command_id": "cmd-t11-s2"})
        ).json()["session_id"]
        w2 = (await client.get(f"/sessions/{sid2}")).json()["pending"]["id"]
        await client.post(
            f"/sessions/{sid2}/input",
            json={
                "command_id": "cmd-t11-p2",
                "input": {"kind": "prompt", "wait_id": w2, "text": "Другой чат"},
            },
        )
        await mgr.wait_for_background_step(sid2)
        snap2 = (await client.get(f"/sessions/{sid2}")).json()
        msg_id_2 = next(
            ev["data"]["message_id"]
            for ev in snap2["events"]
            if ev["data"]["kind"] == "message" and ev["data"]["speaker"] == "assistant"
        )

        # 1. Exact duplicate feedback -> identical 200 responses & single DB record.
        fb_req = {
            "command_id": "cmd-t11-fb-1",
            "message_id": msg_id_1,
            "rating": "up",
            "comment": "Точный ответ",
        }
        fb_res1 = await client.post(f"/sessions/{sid1}/feedback", json=fb_req)
        fb_res2 = await client.post(f"/sessions/{sid1}/feedback", json=fb_req)
        assert fb_res1.status_code == 200
        assert fb_res2.status_code == 200
        assert fb_res1.json() == fb_res2.json()
        assert len(journal.list_feedback(sid1)) == 1

        # 2. Modified rating under same command_id -> 409!
        fb_conflict = await client.post(
            f"/sessions/{sid1}/feedback",
            json={
                "command_id": "cmd-t11-fb-1",
                "message_id": msg_id_1,
                "rating": "down",
                "comment": "Точный ответ",
            },
        )
        assert fb_conflict.status_code == 409
        assert len(journal.list_feedback(sid1)) == 1

        # 3. Foreign message_id from session 2 submitted to session 1 -> 404!
        fb_foreign = await client.post(
            f"/sessions/{sid1}/feedback",
            json={
                "command_id": "cmd-t11-fb-foreign",
                "message_id": msg_id_2,
                "rating": "down",
            },
        )
        assert fb_foreign.status_code == 404
        assert fb_foreign.json()["code"] == "message_not_found"
        assert len(journal.list_feedback(sid1)) == 1

        # 4. Closed graph of session 1 remained closed & unresumed!
        assert (await client.get(f"/sessions/{sid1}")).json()["closed"] == {
            "kind": "closed",
            "reason": "answer_limit",
        }
        assert runner.get_thread_stats(sid1).resumes == 0

    await mgr.shutdown()
    engine.dispose()


# ---------------------------------------------------------------------------
# U-P2-T12
# ---------------------------------------------------------------------------


async def test_u_p2_t12_process_restart_preserves_unclosed_archive_and_starts_fresh_work_chat(
    tmp_path: Path,
) -> None:
    """U-P2-T12: Restart process before close -> old session is read-only archive with closed=null,
    input -> 409, new work session starts with current server projections and zero old chat history.
    """
    db_url = f"sqlite:///{tmp_path / 't12.sqlite'}"

    # --- Process 1 ---
    engine1 = create_sqlite_engine(db_url)
    create_schema(engine1)
    repo1 = ServerRepository(engine1)
    _seed_server(repo1, op_id="op-t12-a", server_id="srv-t12-a", server_name="Альфа", ip="192.0.2.121")

    runner1 = LangGraphSessionRunner(
        work_graph=build_scripted_work_graph(
            steps=(
                WorkScriptStep(
                    action="reply_wait_prompt",
                    status_text="Проверяю Альфу…",
                    text="На Альфе нагрузка 12%",
                ),
            )
        )
    )
    app1 = create_app(engine=engine1, server_repo=repo1, runner=runner1)

    async with _make_async_client(app1) as client1:
        old_sid = (
            await client1.post("/sessions", json={"mode": "work", "command_id": "cmd-t12-old"})
        ).json()["session_id"]
        w0 = (await client1.get(f"/sessions/{old_sid}")).json()["pending"]["id"]
        await client1.post(
            f"/sessions/{old_sid}/input",
            json={
                "command_id": "cmd-t12-p1",
                "input": {"kind": "prompt", "wait_id": w0, "text": "Какая нагрузка на Альфе?"},
            },
        )
        await app1.state.services.session_manager.wait_for_background_step(old_sid)
        pre_restart_snap = (await client1.get(f"/sessions/{old_sid}")).json()
        assert pre_restart_snap["closed"] is None
        assert pre_restart_snap["pending"]["kind"] == "prompt"

    # Simulate abrupt process exit (shutdown cancels tasks without fabricating session.closed).
    await app1.state.services.session_manager.shutdown()
    engine1.dispose()

    # --- Process 2 (fresh app, fresh SessionManager, fresh InMemorySaver, SAME SQLite file) ---
    engine2 = create_sqlite_engine(db_url)
    repo2 = ServerRepository(engine2)
    _seed_server(repo2, op_id="op-t12-b", server_id="srv-t12-b", server_name="Бета", ip="192.0.2.122")

    runner2 = LangGraphSessionRunner(
        work_graph=build_scripted_work_graph(
            steps=(
                WorkScriptStep(
                    action="reply_wait_prompt",
                    text="Актуальные серверы проверены",
                    include_server_names_in_text=True,
                ),
            )
        )
    )
    app2 = create_app(engine=engine2, server_repo=repo2, runner=runner2)

    async with _make_async_client(app2) as client2:
        # Registry shows NO active session; old session is in archive.
        reg2 = (await client2.get("/sessions")).json()
        assert reg2["active_session_id"] is None
        assert reg2["sessions"] == [
            {
                "session_id": old_sid,
                "mode": "work",
                "title": "Какая нагрузка на Альфе?",
            }
        ]

        # Old session snapshot is read-only archive with closed=None and saved messages intact!
        arch_snap = (await client2.get(f"/sessions/{old_sid}")).json()
        assert arch_snap["pending"] is None
        assert arch_snap["can_stop"] is False
        assert arch_snap["current_status"] is None
        assert arch_snap["closed"] is None
        msg_texts = [ev["data"]["text"] for ev in arch_snap["events"] if ev["data"]["kind"] == "message"]
        assert msg_texts == ["Какая нагрузка на Альфе?", "На Альфе нагрузка 12%"]
        # Transient status must NOT appear in archive events (leaving cursor gap).
        assert all(ev["data"]["kind"] != "status" for ev in arch_snap["events"])

        # Input to old post-restart session returns 409 and never resumes graph!
        r_old_in = await client2.post(
            f"/sessions/{old_sid}/input",
            json={
                "command_id": "cmd-t12-old-retry",
                "input": {
                    "kind": "prompt",
                    "wait_id": pre_restart_snap["pending"]["id"],
                    "text": "Повтор после рестарта",
                },
            },
        )
        assert r_old_in.status_code == 409
        assert runner2.get_thread_stats(old_sid).starts == 0
        assert runner2.get_thread_stats(old_sid).resumes == 0

        # New work session starts with fresh server projections (Альфа & Бета) & zero old chat history!
        new_sid = (
            await client2.post("/sessions", json={"mode": "work", "command_id": "cmd-t12-new"})
        ).json()["session_id"]
        w_new = (await client2.get(f"/sessions/{new_sid}")).json()["pending"]["id"]
        await client2.post(
            f"/sessions/{new_sid}/input",
            json={
                "command_id": "cmd-t12-new-p",
                "input": {"kind": "prompt", "wait_id": w_new, "text": "Покажи текущие серверы"},
            },
        )
        await app2.state.services.session_manager.wait_for_background_step(new_sid)

        stats_new = runner2.get_thread_stats(new_sid)
        assert stats_new.starts == 1
        assert [s["server-name"] for s in stats_new.last_initial_servers] == ["Альфа", "Бета"]
        new_snap = (await client2.get(f"/sessions/{new_sid}")).json()
        new_texts = [ev["data"]["text"] for ev in new_snap["events"] if ev["data"]["kind"] == "message"]
        assert new_texts == [
            "Покажи текущие серверы",
            "Актуальные серверы проверены (серверы: Альфа, Бета)",
        ]
        assert all("На Альфе нагрузка 12%" not in t for t in new_texts)

    await app2.state.services.session_manager.shutdown()
    engine2.dispose()


# ---------------------------------------------------------------------------
# U-P2-T13
# ---------------------------------------------------------------------------


class _FailCleanInstaller:
    async def install(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> InstallReceipt:
        _ = credentials
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="failed_residual",
            applied=("write_config",),
            residual=("/etc/telegraf/telegraf.d/stackhand.conf",),
            failure_step="start_service",
        )

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]:
        _ = (intent, credentials)
        return ("cleaned", ())


async def test_u_p2_t13_all_twelve_close_reasons_and_db_unavailable_fallback_log(
    tmp_path: Path,
) -> None:
    """U-P2-T13: Verify all 12 close reasons deliver final message before closed,
    plus unexpected exception with unavailable SQLite journal -> internal_error & JSON fallback log.
    """
    observed_reasons: set[str] = set()

    def assert_final_message_precedes_closed(snap: dict[str, Any], expected_reason: str) -> None:
        assert snap["closed"] == {"kind": "closed", "reason": expected_reason}
        events = snap["events"]
        assert len(events) >= 2
        assert events[-1]["data"] == {"kind": "closed", "reason": expected_reason}
        assert events[-2]["data"]["kind"] == "message"
        assert len(events[-2]["data"]["text"]) > 0
        observed_reasons.add(expected_reason)

    # 1. Work-mode close reasons: answer_limit, question_limit, tool_limit, model_limit, internal_error.
    for idx, (reason, text_msg, before_reply) in enumerate(
        (
            ("answer_limit", "Исчерпан лимит ответов в чате.", "Третий ответ оркестратора."),
            ("question_limit", "Исчерпан лимит уточняющих вопросов.", None),
            ("tool_limit", "Превышен лимит повторных отклонений вызовов.", None),
            ("model_limit", "Достигнут лимит вызовов модели в сессии.", None),
            ("internal_error", INTERNAL_ERROR_USER_MESSAGE, None),
        )
    ):
        eng = create_sqlite_engine(f"sqlite:///{tmp_path / f't13_work_{idx}.sqlite'}")
        create_schema(eng)
        runner = LangGraphSessionRunner(
            work_graph=build_scripted_work_graph(
                steps=(
                    WorkScriptStep(
                        action="close",
                        close_reason=reason,  # type: ignore[arg-type]
                        text=text_msg,
                        assistant_reply_before_close=before_reply,
                    ),
                )
            )
        )
        app = create_app(engine=eng, runner=runner)
        async with _make_async_client(app) as client:
            sid = (
                await client.post("/sessions", json={"mode": "work", "command_id": f"c-w-{idx}"})
            ).json()["session_id"]
            w0 = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]
            await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": f"c-p-{idx}",
                    "input": {"kind": "prompt", "wait_id": w0, "text": "Запрос"},
                },
            )
            await app.state.services.session_manager.wait_for_background_step(sid)
            snap = (await client.get(f"/sessions/{sid}")).json()
            assert_final_message_precedes_closed(snap, reason)
            if reason == "answer_limit":
                assert snap["events"][-3]["data"]["speaker"] == "assistant"
                assert snap["events"][-2]["data"]["speaker"] == "system"
        await app.state.services.session_manager.shutdown()
        eng.dispose()

    # 2. stopped & new_chat.
    eng_sn = create_sqlite_engine(f"sqlite:///{tmp_path / 't13_stop_new.sqlite'}")
    create_schema(eng_sn)
    app_sn = create_app(engine=eng_sn)
    async with _make_async_client(app_sn) as client:
        s_stop = (
            await client.post("/sessions", json={"mode": "work", "command_id": "c-stop-s"})
        ).json()["session_id"]
        await client.post(
            f"/sessions/{s_stop}/input",
            json={"command_id": "c-stop-in", "input": {"kind": "stop"}},
        )
        assert_final_message_precedes_closed((await client.get(f"/sessions/{s_stop}")).json(), "stopped")

        s_old = (
            await client.post("/sessions", json={"mode": "work", "command_id": "c-old-s"})
        ).json()["session_id"]
        await client.post(
            "/sessions",
            json={
                "mode": "work",
                "command_id": "c-new-s",
                "replace_session_id": s_old,
            },
        )
        assert_final_message_precedes_closed((await client.get(f"/sessions/{s_old}")).json(), "new_chat")
    await app_sn.state.services.session_manager.shutdown()
    eng_sn.dispose()

    # 3. Add-mode close reasons: added, deny, last_card, install_failed, inspection_access_lost.
    # 3a. added
    eng_added = create_sqlite_engine(f"sqlite:///{tmp_path / 't13_added.sqlite'}")
    create_schema(eng_added)
    app_added = create_app(engine=eng_added)
    async with _make_async_client(app_added) as client:
        pre = await _do_preflight(client, ip="192.0.2.131")
        sid = (
            await client.post(
                "/sessions",
                json={"mode": "add", "command_id": "c-add-ok", "admission_id": pre["admission_id"]},
            )
        ).json()["session_id"]
        await app_added.state.services.session_manager.wait_for_background_step(sid)
        w = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]
        await client.post(
            f"/sessions/{sid}/input",
            json={"command_id": "c-add-conf", "input": {"kind": "confirm", "wait_id": w}},
        )
        await app_added.state.services.session_manager.wait_for_background_step(sid)
        assert_final_message_precedes_closed((await client.get(f"/sessions/{sid}")).json(), "added")
    await app_added.state.services.session_manager.shutdown()
    eng_added.dispose()

    # 3b. deny
    eng_deny = create_sqlite_engine(f"sqlite:///{tmp_path / 't13_deny.sqlite'}")
    create_schema(eng_deny)
    app_deny = create_app(engine=eng_deny)
    async with _make_async_client(app_deny) as client:
        pre = await _do_preflight(client, ip="192.0.2.132")
        sid = (
            await client.post(
                "/sessions",
                json={"mode": "add", "command_id": "c-deny", "admission_id": pre["admission_id"]},
            )
        ).json()["session_id"]
        await app_deny.state.services.session_manager.wait_for_background_step(sid)
        w = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]
        await client.post(
            f"/sessions/{sid}/input",
            json={"command_id": "c-dec", "input": {"kind": "decline", "wait_id": w}},
        )
        assert_final_message_precedes_closed((await client.get(f"/sessions/{sid}")).json(), "deny")
    await app_deny.state.services.session_manager.shutdown()
    eng_deny.dispose()

    # 3c. last_card (valid remark on 3rd card closes before showing 4th card!)
    eng_lc = create_sqlite_engine(f"sqlite:///{tmp_path / 't13_last_card.sqlite'}")
    create_schema(eng_lc)
    app_lc = create_app(engine=eng_lc)
    async with _make_async_client(app_lc) as client:
        pre = await _do_preflight(client, ip="192.0.2.133")
        sid = (
            await client.post(
                "/sessions",
                json={"mode": "add", "command_id": "c-lc", "admission_id": pre["admission_id"]},
            )
        ).json()["session_id"]
        await app_lc.state.services.session_manager.wait_for_background_step(sid)
        for rev_i in (1, 2, 3):
            w = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]
            await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": f"c-lc-rem-{rev_i}",
                    "input": {"kind": "remark", "wait_id": w, "text": f"Уточнение {rev_i}"},
                },
            )
            await app_lc.state.services.session_manager.wait_for_background_step(sid)
        assert_final_message_precedes_closed((await client.get(f"/sessions/{sid}")).json(), "last_card")
    await app_lc.state.services.session_manager.shutdown()
    eng_lc.dispose()

    # 3d. install_failed
    eng_if = create_sqlite_engine(f"sqlite:///{tmp_path / 't13_install_failed.sqlite'}")
    create_schema(eng_if)
    app_if = create_app(engine=eng_if, installer=_FailCleanInstaller())
    async with _make_async_client(app_if) as client:
        pre = await _do_preflight(client, ip="192.0.2.134")
        sid = (
            await client.post(
                "/sessions",
                json={"mode": "add", "command_id": "c-if", "admission_id": pre["admission_id"]},
            )
        ).json()["session_id"]
        await app_if.state.services.session_manager.wait_for_background_step(sid)
        w = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]
        await client.post(
            f"/sessions/{sid}/input",
            json={"command_id": "c-if-conf", "input": {"kind": "confirm", "wait_id": w}},
        )
        await app_if.state.services.session_manager.wait_for_background_step(sid)
        snap_if = (await client.get(f"/sessions/{sid}")).json()
        assert_final_message_precedes_closed(snap_if, "install_failed")
        assert "stackhand.conf" in snap_if["events"][-2]["data"]["text"]
    await app_if.state.services.session_manager.shutdown()
    eng_if.dispose()

    # 3e. inspection_access_lost
    eng_ial = create_sqlite_engine(f"sqlite:///{tmp_path / 't13_ial.sqlite'}")
    create_schema(eng_ial)
    app_ial = create_app(
        engine=eng_ial,
        runner=LangGraphSessionRunner(
            add_graph=build_scripted_add_graph(
                AddScriptConfig(
                    inspect_close_reason="inspection_access_lost",
                    inspect_close_message="Потерян SSH-доступ к хосту во время осмотра.",
                )
            )
        ),
    )
    async with _make_async_client(app_ial) as client:
        pre = await _do_preflight(client, ip="192.0.2.135")
        sid = (
            await client.post(
                "/sessions",
                json={"mode": "add", "command_id": "c-ial", "admission_id": pre["admission_id"]},
            )
        ).json()["session_id"]
        await app_ial.state.services.session_manager.wait_for_background_step(sid)
        assert_final_message_precedes_closed(
            (await client.get(f"/sessions/{sid}")).json(),
            "inspection_access_lost",
        )
    await app_ial.state.services.session_manager.shutdown()
    eng_ial.dispose()

    # Confirm EVERY SINGLE ONE of the 12 canonical close reasons was exercised!
    assert observed_reasons == set(VALID_CLOSE_REASONS)

    # 4. Separate DB-unavailable exception test -> INTERNAL_ERROR_USER_MESSAGE + structured JSON fallback log!
    fallback_records: list[str] = []

    class _ListHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            fallback_records.append(record.getMessage())

    fb_logger = logging.getLogger("stackhand.test.t13.fallback")
    fb_logger.handlers.clear()
    fb_logger.setLevel(logging.ERROR)
    fb_logger.propagate = False
    fb_logger.addHandler(_ListHandler())

    eng_down = create_sqlite_engine(f"sqlite:///{tmp_path / 't13_down.sqlite'}")
    create_schema(eng_down)
    journal_down = JournalStore(eng_down, fallback_logger=fb_logger)

    entered = asyncio.Event()
    proceed = asyncio.Event()
    runner_down = LangGraphSessionRunner(
        work_graph=build_scripted_work_graph(
            steps=(
                WorkScriptStep(
                    action="reply_wait_prompt",
                    on_entered=entered,
                    wait_before_emit=proceed,
                    raise_exception=RuntimeError("simulated_crash_with_db_down"),
                ),
            )
        )
    )
    app_down = create_app(engine=eng_down, journal=journal_down, runner=runner_down)

    async with _make_async_client(app_down) as client:
        sid_down = (
            await client.post("/sessions", json={"mode": "work", "command_id": "c-down-1"})
        ).json()["session_id"]
        w_down = (await client.get(f"/sessions/{sid_down}")).json()["pending"]["id"]
        await client.post(
            f"/sessions/{sid_down}/input",
            json={
                "command_id": "c-down-p1",
                "input": {"kind": "prompt", "wait_id": w_down, "text": "Выполни шаг"},
            },
        )
        await asyncio.wait_for(entered.wait(), timeout=3.0)

        # Break SQLite journal BEFORE the node raises!
        with eng_down.begin() as conn:
            conn.execute(text("DROP TABLE feedback_records"))
            conn.execute(text("DROP TABLE model_dispatch_validations"))
            conn.execute(text("DROP TABLE journal_events"))

        proceed.set()
        await app_down.state.services.session_manager.wait_for_background_step(sid_down)

        # User STILL sees internal error message + closed(reason="internal_error")!
        snap_down = (await client.get(f"/sessions/{sid_down}")).json()
        assert snap_down["closed"] == {"kind": "closed", "reason": "internal_error"}
        assert snap_down["events"][-1]["data"] == {"kind": "closed", "reason": "internal_error"}
        assert snap_down["events"][-2]["data"]["speaker"] == "system"
        assert snap_down["events"][-2]["data"]["text"] == INTERNAL_ERROR_USER_MESSAGE

    assert len(fallback_records) == 1
    parsed_log = json.loads(fallback_records[0])
    assert parsed_log["event"] == "system.error.fallback"
    assert parsed_log["scope_id"] == sid_down
    assert parsed_log["step"] == "graph_start"
    assert parsed_log["outcome"] == "internal_error"
    assert parsed_log["reason_code"] == "storage_unavailable"
    assert parsed_log["fallback"] is True
    assert "seq" not in parsed_log
    assert "detail" not in parsed_log
    assert "user_message" not in parsed_log
    assert "simulated_crash_with_db_down" not in fallback_records[0]
    assert _TEST_KEY not in fallback_records[0]

    await app_down.state.services.session_manager.shutdown()
    eng_down.dispose()


# ---------------------------------------------------------------------------
# U-P2-T15
# ---------------------------------------------------------------------------


async def test_u_p2_t15_post_close_exact_retries_modified_409_and_consumed_admission_409(
    tmp_path: Path,
) -> None:
    """U-P2-T15: After session closes, exact create & input retries return original 200 receipts;
    modified payloads under same command_ids -> 409; new add reusing consumed admission -> 409.
    """
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't15.sqlite'}")
    create_schema(engine)
    installer = _DelayedInstaller()
    installer.release.set()
    runner = LangGraphSessionRunner(add_graph=build_scripted_add_graph())
    app = create_app(engine=engine, runner=runner, installer=installer)
    mgr = app.state.services.session_manager

    async with _make_async_client(app) as client:
        pre = await _do_preflight(client, ip="192.0.2.150")
        adm_id = pre["admission_id"]

        create_body = {
            "mode": "add",
            "command_id": "cmd-t15-create",
            "admission_id": adm_id,
        }
        r_create = await client.post("/sessions", json=create_body)
        assert r_create.status_code == 200
        create_receipt = r_create.json()
        sid = create_receipt["session_id"]

        await mgr.wait_for_background_step(sid)
        card_wait = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]

        confirm_body = {
            "command_id": "cmd-t15-confirm",
            "input": {"kind": "confirm", "wait_id": card_wait},
        }
        r_confirm = await client.post(f"/sessions/{sid}/input", json=confirm_body)
        assert r_confirm.status_code == 200
        confirm_receipt = r_confirm.json()

        await mgr.wait_for_background_step(sid)
        assert (await client.get(f"/sessions/{sid}")).json()["closed"] == {
            "kind": "closed",
            "reason": "added",
        }

        # 1. Exact retry of POST /sessions after closure -> original 200 receipt!
        r_create_retry = await client.post("/sessions", json=create_body)
        assert r_create_retry.status_code == 200
        assert r_create_retry.json() == create_receipt

        # 2. Exact retry of POST /sessions/{sid}/input after closure -> original 200 receipt!
        r_input_retry = await client.post(f"/sessions/{sid}/input", json=confirm_body)
        assert r_input_retry.status_code == 200
        assert r_input_retry.json() == confirm_receipt

        # 3. Modified POST /sessions under same command_id -> 409!
        r_create_mod = await client.post(
            "/sessions",
            json={"mode": "work", "command_id": "cmd-t15-create"},
        )
        assert r_create_mod.status_code == 409

        # 4. Modified POST /sessions/{sid}/input under same command_id -> 409!
        r_input_mod = await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "cmd-t15-confirm",
                "input": {"kind": "decline", "wait_id": card_wait},
            },
        )
        assert r_input_mod.status_code == 409

        # 5. Brand-new POST /sessions (mode="add") reusing already-consumed admission_id -> 409!
        r_reused_adm = await client.post(
            "/sessions",
            json={
                "mode": "add",
                "command_id": "cmd-t15-create-brand-new",
                "admission_id": adm_id,
            },
        )
        assert r_reused_adm.status_code == 409

        # Verify zero extra sessions, zero extra resumes, zero extra installations!
        reg = (await client.get("/sessions")).json()
        assert reg["active_session_id"] is None
        assert len(reg["sessions"]) == 1
        assert runner.get_thread_stats(sid).starts == 1
        assert runner.get_thread_stats(sid).resumes == 1
        assert len(installer.calls) == 1

    await mgr.shutdown()
    engine.dispose()
