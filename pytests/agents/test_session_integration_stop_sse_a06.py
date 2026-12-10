"""Phase A-03 integration tests with U-P2 (`LangGraphSessionRunner`, `SessionManager`, FastAPI REST/SSE).

Covers:
- Invariant 6 (direct plug-in into `LangGraphSessionRunner`, `SessionManager`, and FastAPI `create_app`;
  Stop after admission before POST -> +0, during POST -> +1 cancelled with 0 retry, during wait -> +0,
  late input 409; SSE disconnect during work & during question preserves background task and open wait;
  exact `reply` retry returns identical receipt; new command with stale `wait_id` gets 409; graph
  resumes strictly ONCE).
- Check Rows 15 and 16 of `docs/plans/A/A-03.md`.
"""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

from stackhand.agents import (
    SessionBudgetRegistry,
    WorkGraphDeps,
    build_work_graph,
)
from stackhand.app.api import create_app
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.schemas import (
    CreateSessionRequest,
    PromptInput,
    ReplyInput,
    SessionInputRequest,
    StopInput,
)
from stackhand.app.sessions import SessionConflictError, SessionManager
from stackhand.inference import SessionCallBudget, TurnRunner

from .helpers_a03 import (
    ScriptedAttemptClient,
    ScriptedAttemptStep,
    get_real_qwen38_gate,
    make_sqlite_env,
    read_dispatch_validations,
    step_utc_clock,
    tool_reply,
)


@asynccontextmanager
async def _run_live_uvicorn(app: Any) -> AsyncIterator[str]:
    """Run FastAPI ``app`` on an ephemeral localhost TCP port for real SSE disconnect tests."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(64)
    sock.setblocking(False)
    port = int(sock.getsockname()[1])

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    serve_task = asyncio.create_task(server.serve(sockets=[sock]))

    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.02)
        assert server.started, "Uvicorn test server failed to start."
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await asyncio.wait_for(serve_task, timeout=5.0)
        sock.close()


async def _iter_sse_frames(response: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    event_id: str | None = None
    event_name: str | None = None
    data_lines: list[str] = []

    async for raw_line in response.aiter_lines():
        line = raw_line.rstrip("\r")
        if line == "":
            if data_lines:
                yield {
                    "id": int(event_id) if event_id is not None else None,
                    "event": event_name,
                    "data": json.loads("\n".join(data_lines)),
                }
            event_id = None
            event_name = None
            data_lines = []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("id:"):
            event_id = line[3:].strip()
        elif line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip(" "))


# ===========================================================================
# Check Row 15: Stop (a) after admission before POST, (b) during POST, (c) on wait
# ===========================================================================


async def test_row15a_stop_after_admission_before_post_zero_budget_delta_and_late_409(
    tmp_path: Path,
) -> None:
    """Check Row 15a: Stop after permit granted before POST -> delta 0, 0 model.started, stopped, late 409."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row15a.sqlite")
    try:
        before_post_entered = asyncio.Event()
        never_release = asyncio.Event()

        async def pause_after_admission(_attempt_no: int) -> None:
            before_post_entered.set()
            await never_release.wait()

        # Zero physical POSTs must start!
        client = ScriptedAttemptClient([])
        budgets = SessionBudgetRegistry()
        clock = step_utc_clock()
        turn_runner = TurnRunner(
            client,
            get_real_qwen38_gate(),
            utc_now=clock,
            before_post=pause_after_admission,
        )
        deps = WorkGraphDeps(
            turn_runner=turn_runner,
            budget_registry=budgets,
            is_fixture=True,
            fixture_ref="row15a-stop-pre-post",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        with client.strict_queue():
            sid = (
                await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))
            ).session_id
            budget = SessionCallBudget.for_mode("work", used=99)
            budgets.register(sid, budget)

            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None
            initial_wait_id = snap0.pending.id

            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(kind="prompt", wait_id=initial_wait_id, text="Проверь сервер"),
                ),
            )
            # Wait until TurnRunner has obtained an AdmissionPermit and paused BEFORE permit.commit()/POST!
            await asyncio.wait_for(before_post_entered.wait(), timeout=5.0)
            assert budget.reserved == 1
            assert budget.used == 99

            # Engineer presses Stop BEFORE POST starts!
            await mgr.submit_input(
                sid,
                SessionInputRequest(command_id="c-stop", input=StopInput(kind="stop")),
            )
            await mgr.wait_for_background_step(sid)
            snap_stopped = await mgr.get_snapshot(sid)

            # Late input MUST be rejected with conflict (409) and never restart graph!
            with pytest.raises(SessionConflictError) as exc_info:
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id="c-late",
                        input=PromptInput(kind="prompt", wait_id=initial_wait_id, text="Поздний ввод"),
                    ),
                )
            assert exc_info.value.code == "session_closed"

        # Budget delta MUST be 0 (99 -> 99), reservation released cleanly, 0 model.started/finished
        assert budget.used == 99
        assert budget.reserved == 0
        assert len(budget.committed_requests) == 0
        assert snap_stopped.closed is not None and snap_stopped.closed.reason == "stopped"
        assert snap_stopped.pending is None
        assert journal.list_events(scope_kind="session", scope_id=sid, kind="model.started") == []
        assert journal.list_events(scope_kind="session", scope_id=sid, kind="model.finished") == []
    finally:
        engine.dispose()


async def test_row15b_stop_during_post_one_budget_delta_cancelled_no_retry_and_late_409(
    tmp_path: Path,
) -> None:
    """Check Row 15b: Stop mid-POST -> delta 1, model.finished(cancelled), 0 retry, stopped, late 409."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row15b.sqlite")
    try:
        post_in_flight = asyncio.Event()
        never_finish = asyncio.Event()

        client = ScriptedAttemptClient(
            [
                ScriptedAttemptStep(
                    outcome=tool_reply("answer-user", {"text": "Недостижимо"}, call_id="c-never"),
                    on_enter=post_in_flight,
                    wait_gate=never_finish,
                )
            ]
        )
        budgets = SessionBudgetRegistry()
        clock = step_utc_clock()
        turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
        deps = WorkGraphDeps(
            turn_runner=turn_runner,
            budget_registry=budgets,
            is_fixture=True,
            fixture_ref="row15b-stop-in-flight",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        with client.strict_queue():
            sid = (
                await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))
            ).session_id
            budget = SessionCallBudget.for_mode("work", used=10)
            budgets.register(sid, budget)

            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None
            initial_wait_id = snap0.pending.id

            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(kind="prompt", wait_id=initial_wait_id, text="Проверь CPU"),
                ),
            )
            await asyncio.wait_for(post_in_flight.wait(), timeout=5.0)
            assert budget.used == 11  # POST committed at start!

            # Engineer clicks Stop while HTTP POST is in flight!
            await mgr.submit_input(
                sid,
                SessionInputRequest(command_id="c-stop", input=StopInput(kind="stop")),
            )
            await mgr.wait_for_background_step(sid)
            snap_stopped = await mgr.get_snapshot(sid)

            # Late input rejected with 409!
            with pytest.raises(SessionConflictError) as exc_info:
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id="c-late",
                        input=PromptInput(kind="prompt", wait_id=initial_wait_id, text="Поздний ввод"),
                    ),
                )
            assert exc_info.value.code == "session_closed"

        # Budget delta == 1 (10 -> 11), slot released, zero retry, model.finished(status="cancelled")
        assert budget.used == 11
        assert budget.reserved == 0
        assert not turn_runner.slot.locked()
        assert len(client.recorded_attempts) == 1
        assert snap_stopped.closed is not None and snap_stopped.closed.reason == "stopped"
        assert snap_stopped.pending is None

        started = journal.list_events(scope_kind="session", scope_id=sid, kind="model.started")
        finished = journal.list_events(scope_kind="session", scope_id=sid, kind="model.finished")
        assert len(started) == 1
        assert len(finished) == 1
        assert finished[0].payload["status"] == "cancelled"
        assert finished[0].payload["format_valid"] is None
        assert read_dispatch_validations(engine, sid) == []
    finally:
        engine.dispose()


async def test_row15c_stop_while_waiting_for_reply_zero_budget_delta_and_late_reply_409(
    tmp_path: Path,
) -> None:
    """Check Row 15c: Stop while waiting at `wait_question` -> delta 0, stopped, late `reply` -> 409."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row15c.sqlite")
    try:
        client = ScriptedAttemptClient(
            [tool_reply("ask-user", {"question": "Какой сервер проверить?"}, call_id="c-15c-q1")]
        )
        budgets = SessionBudgetRegistry()
        clock = step_utc_clock()
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            budget_registry=budgets,
            is_fixture=True,
            fixture_ref="row15c-stop-on-wait",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        with client.strict_queue():
            sid = (
                await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))
            ).session_id
            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None

            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Проверь сайт"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap_q = await mgr.get_snapshot(sid)
            assert snap_q.pending is not None and snap_q.pending.kind == "question"
            q_wait_id = snap_q.pending.id

            budget = budgets.get(sid)
            assert budget is not None
            used_before_stop = budget.used
            assert used_before_stop == 1

            # Engineer presses Stop while waiting for reply!
            await mgr.submit_input(
                sid,
                SessionInputRequest(command_id="c-stop", input=StopInput(kind="stop")),
            )
            snap_stopped = await mgr.get_snapshot(sid)

            # Late reply with old wait_id MUST fail with 409 and NOT resume the graph!
            with pytest.raises(SessionConflictError) as exc_info:
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id="c-late-reply",
                        input=ReplyInput(kind="reply", wait_id=q_wait_id, text="web-01"),
                    ),
                )
            assert exc_info.value.code == "session_closed"

        assert budget.used == used_before_stop  # Delta == 0!
        assert snap_stopped.closed is not None and snap_stopped.closed.reason == "stopped"
        assert snap_stopped.pending is None
        assert runner.get_thread_stats(sid).resumes == 0
    finally:
        engine.dispose()


# ===========================================================================
# Check Row 16: Real HTTP/SSE disconnect during work & question, idempotent reply, stale wait_id 409
# ===========================================================================


async def test_row16_sse_disconnect_during_work_and_question_idempotent_reply_and_stale_409(
    tmp_path: Path,
) -> None:
    """Check Row 16: real FastAPI REST + TCP SSE disconnect mid-work & on question, retry receipt, stale 409."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row16.sqlite")
    try:
        work_in_flight = asyncio.Event()
        allow_turn1_finish = asyncio.Event()

        client = ScriptedAttemptClient(
            [
                ScriptedAttemptStep(
                    outcome=tool_reply(
                        "ask-user",
                        {"question": "Уточните, проверить web-01 (192.0.2.10) или web-02 (192.0.2.11)?"},
                        call_id="c-r16-q1",
                    ),
                    on_enter=work_in_flight,
                    wait_gate=allow_turn1_finish,
                ),
                tool_reply(
                    "answer-user",
                    {"text": "Проверил web-01 (192.0.2.10): по паспорту это основной сайт."},
                    call_id="c-r16-a1",
                ),
            ]
        )

        clock = step_utc_clock()
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            is_fixture=True,
            fixture_ref="row16-sse-idempotency",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        app = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            runner=runner,
            sse_keepalive_seconds=0.5,
        )
        mgr = app.state.services.session_manager

        with client.strict_queue():
            async with _run_live_uvicorn(app) as base_url, httpx.AsyncClient(
                base_url=base_url,
                timeout=httpx.Timeout(10.0),
            ) as http:
                # 1. Create work session & submit initial prompt
                r_create = await http.post(
                    "/sessions", json={"command_id": "cmd-open", "mode": "work"}
                )
                assert r_create.status_code == 200
                sid = r_create.json()["session_id"]

                snap0 = (await http.get(f"/sessions/{sid}")).json()
                assert snap0["pending"]["kind"] == "prompt"
                w0 = snap0["pending"]["id"]

                r_prompt = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cmd-p1",
                        "input": {"kind": "prompt", "wait_id": w0, "text": "Что с сайтом?"},
                    },
                )
                assert r_prompt.status_code == 200
                cursor_after_prompt = r_prompt.json()["cursor"]

                # Wait until Turn 1 is actively running in the background!
                await asyncio.wait_for(work_in_flight.wait(), timeout=5.0)

                # 2. Connect SSE while work is in flight, read status frame, then DISCONNECT SSE!
                async with http.stream(
                    "GET", f"/sessions/{sid}/events", params={"after": cursor_after_prompt}
                ) as sse_resp:
                    assert sse_resp.status_code == 200
                    frames_iter = _iter_sse_frames(sse_resp)
                    first_frame = await asyncio.wait_for(anext(frames_iter), timeout=5.0)
                    assert first_frame["event"] == "status"
                # SSE TCP stream is now closed/disconnected!

                # Background work MUST continue unharmed after SSE disconnect!
                allow_turn1_finish.set()
                await mgr.wait_for_background_step(sid)

                # Snapshot shows open question W1 intact!
                snap_q = (await http.get(f"/sessions/{sid}")).json()
                assert snap_q["closed"] is None
                assert snap_q["pending"]["kind"] == "question"
                w1 = snap_q["pending"]["id"]
                q_events = [ev for ev in snap_q["events"] if ev["data"]["kind"] == "question"]
                assert len(q_events) == 1
                assert q_events[0]["data"]["wait_id"] == w1

                # 3. Connect SSE on open question W1, then disconnect SSE again -> W1 MUST persist!
                async with http.stream(
                    "GET", f"/sessions/{sid}/events", params={"after": snap_q["cursor"]}
                ) as sse_q_resp:
                    assert sse_q_resp.status_code == 200
                    # Close immediately without reading forever (disconnect while waiting on W1)
                snap_q_after_drop = (await http.get(f"/sessions/{sid}")).json()
                assert snap_q_after_drop["pending"] == {"id": w1, "kind": "question"}
                assert snap_q_after_drop["closed"] is None

                # 4. Submit reply C1 for W1 -> 200 receipt R1; graph resumes ONCE to W2 (wait_prompt)
                reply_body = {
                    "command_id": "cmd-reply-C1",
                    "input": {"kind": "reply", "wait_id": w1, "text": "Проверьте web-01"},
                }
                r_reply1 = await http.post(f"/sessions/{sid}/input", json=reply_body)
                assert r_reply1.status_code == 200
                receipt1 = r_reply1.json()
                await mgr.wait_for_background_step(sid)

                snap_after_reply = (await http.get(f"/sessions/{sid}")).json()
                assert snap_after_reply["closed"] is None
                assert snap_after_reply["pending"]["kind"] == "prompt"
                w2 = snap_after_reply["pending"]["id"]
                assert w2 != w1

                # 5. Exact retry of accepted reply C1 -> returns IDENTICAL receipt R1, NO 2nd resume!
                r_reply_dup = await http.post(f"/sessions/{sid}/input", json=reply_body)
                assert r_reply_dup.status_code == 200
                assert r_reply_dup.json() == receipt1

                # 6. New command C2 with stale wait_id W1 -> HTTP 409! W2 remains intact!
                r_stale = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cmd-reply-C2",
                        "input": {"kind": "reply", "wait_id": w1, "text": "Повтор по старому W1"},
                    },
                )
                assert r_stale.status_code == 409

                # Also test new prompt command with stale W1 while W2 (kind="prompt") is open -> 409!
                r_stale_prompt = await http.post(
                    f"/sessions/{sid}/input",
                    json={
                        "command_id": "cmd-prompt-C3",
                        "input": {"kind": "prompt", "wait_id": w1, "text": "Запрос со старым wait_id"},
                    },
                )
                assert r_stale_prompt.status_code == 409
                assert r_stale_prompt.json()["code"] == "stale_wait_id"

                # Snapshot still has W2 open; graph resumed STRICTLY ONCE!
                snap_final = (await http.get(f"/sessions/{sid}")).json()
                assert snap_final["pending"] == {"id": w2, "kind": "prompt"}
                assert runner.get_thread_stats(sid).starts == 1
                assert runner.get_thread_stats(sid).resumes == 1
    finally:
        engine.dispose()
