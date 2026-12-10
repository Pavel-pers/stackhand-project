"""Phase A-03 tests for A09 & A06: orchestrator dialog, clarifications, quotas, isolation, and wait separation.

Covers:
- Invariant 1 (single `thread_id`, `InMemorySaver`, history/thinking isolation, archive non-resumable,
  and strict msgpack checkpoint compatibility).
- Invariant 2 (strict separation of `prepare_wait` from pure `interrupt()` wait nodes; zero
  duplicate question/reply publication, `wait_id` regeneration, or double quota deduction on resume).
- Invariant 3 (dialog, `reply` via `Command(resume=...)` producing single `ToolMessage` with original
  `tool_call_id` and no duplicate `HumanMessage`, subsequent `prompt` refreshing `servers` in place,
  7 `ask-user` -> 8th `question_limit` with exact `"Исчерпан лимит уточнений"`, 3rd delivered final reply ->
  `answer_limit`, invalid `reject` + 2 delivered -> normal quota refusal, and A-02 duplicate-name IP check).
- Check Rows 2, 3 (including Orientation Scenario «Что грузит сайт сейчас?»), 4, 5, 6 of `docs/plans/A/A-03.md`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from stackhand.agents import (
    QUESTION_LIMIT_USER_MESSAGE,
    DelegateRequest,
    WaitState,
    WorkGraphDeps,
    WorkGraphState,
    build_work_graph,
    compile_work_graph,
    work_state_from_dict,
    work_state_to_dict,
)
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.schemas import (
    CreateSessionRequest,
    PromptInput,
    ReplyInput,
    SessionInputRequest,
)
from stackhand.app.sessions import SessionConflictError, SessionManager
from stackhand.inference import REASONING_CONTENT_KEY, TurnRunner

from .helpers_a03 import (
    ScriptedAttemptClient,
    get_real_qwen38_gate,
    make_sqlite_env,
    read_dispatch_validations,
    seed_committed_server,
    step_utc_clock,
    tool_reply,
)


def _extract_first_prompt_servers(model_input: Any) -> list[dict[str, Any]]:
    task_msg = model_input.messages[1]
    assert isinstance(task_msg, HumanMessage)
    assert isinstance(task_msg.content, str)
    _header, body = task_msg.content.split("\n", 1)
    payload = json.loads(body)
    return list(payload["servers"])


async def test_row02_passport_answer_reject_answer_limit_and_servers_refresh_in_place(
    tmp_path: Path,
) -> None:
    """Check Row 2: «Где стоит 1С?» -> «Перезапустите службу» -> справка -> answer_limit after 3rd reply."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row02.sqlite")
    try:
        seed_committed_server(
            repo,
            operation_id="op-erp",
            session_id="sess-add-erp",
            server_id="srv-erp-01",
            server_name="erp-01",
            ip="192.0.2.20",
            short_desc="Сервер бухгалтерии и 1С:Предприятие",
            tags=("host", "unsupported:1c"),
            tags_short_desc={
                "host": "Linux-сервер бухгалтерии",
                "unsupported:1c": "Установлена 1С:Предприятие",
            },
        )

        delegation_calls: list[DelegateRequest] = []

        async def fail_if_delegated(req: DelegateRequest) -> str:
            delegation_calls.append(req)
            raise AssertionError("Row 2 must not invoke delegate!")

        client = ScriptedAttemptClient(
            [
                tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "По описанию серверов 1С размещена на erp-01 (192.0.2.20). "
                            "Диагностика внутри 1С не поддерживается, но доступны проверки хоста."
                        )
                    },
                    call_id="c-r2-1",
                    thinking="Сведения о 1С есть в описании erp-01.",
                ),
                tool_reply(
                    "reject",
                    {
                        "text": (
                            "Перезапуск служб и внесение изменений на сервере не поддерживаются. "
                            "Могу проверить события служб или системный журнал за период."
                        )
                    },
                    call_id="c-r2-2",
                    thinking="Запрошено изменение хоста — отказ через reject.",
                ),
                tool_reply(
                    "answer-user",
                    {
                        "text": "В списке сейчас 2 сервера: erp-01 и app-02 (по текущим описаниям)."
                    },
                    call_id="c-r2-3",
                    thinking="Пересчитываю обновлённый список серверов.",
                ),
            ]
        )

        clock = step_utc_clock()
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            delegate_handler=fail_if_delegated,
            is_fixture=True,
            fixture_ref="row02-work-dialog",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        with client.strict_queue():
            sid = (
                await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))
            ).session_id
            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None and snap0.pending.kind == "prompt"

            # Prompt 1: «Где стоит 1С?» -> answer-user -> wait_prompt #1
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Где стоит 1С?"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap1 = await mgr.get_snapshot(sid)
            assert snap1.closed is None
            assert snap1.pending is not None and snap1.pending.kind == "prompt"
            wait1_id = snap1.pending.id
            assert wait1_id != snap0.pending.id

            # Commit a second server BEFORE Prompt 2 to verify in-place servers projection refresh!
            seed_committed_server(
                repo,
                operation_id="op-app2",
                session_id="sess-add-app2",
                server_id="srv-app-02",
                server_name="app-02",
                ip="192.0.2.21",
                short_desc="Сервер приложений",
                tags=("host",),
            )

            # Prompt 2: «Перезапустите службу» -> reject -> wait_prompt #2
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p2",
                    input=PromptInput(
                        kind="prompt", wait_id=wait1_id, text="Перезапустите службу"
                    ),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap2 = await mgr.get_snapshot(sid)
            assert snap2.closed is None
            assert snap2.pending is not None and snap2.pending.kind == "prompt"
            wait2_id = snap2.pending.id
            assert wait2_id != wait1_id

            # Prompt 3: справка «Сколько у нас серверов?» -> answer-user -> technical msg + closed(answer_limit)
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p3",
                    input=PromptInput(
                        kind="prompt", wait_id=wait2_id, text="Сколько у нас серверов?"
                    ),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap3 = await mgr.get_snapshot(sid)

        assert delegation_calls == []
        assert len(client.recorded_attempts) == 3

        # Verify servers refreshed IN PLACE in first HumanMessage between Turn 1 and Turn 2!
        turn1_servers = _extract_first_prompt_servers(client.recorded_attempts[0].model_input)
        turn2_servers = _extract_first_prompt_servers(client.recorded_attempts[1].model_input)
        assert [s["server-name"] for s in turn1_servers] == ["erp-01"]
        assert [s["server-name"] for s in turn2_servers] == ["erp-01", "app-02"]

        # Verify delivered replies appear as plain AIMessages (no open tool_calls) + SubsequentPromptEvent
        turn2_msgs = client.recorded_attempts[1].model_input.messages
        assert isinstance(turn2_msgs[2], AIMessage)
        assert turn2_msgs[2].tool_calls == []
        assert "1С размещена на erp-01" in str(turn2_msgs[2].content)
        assert isinstance(turn2_msgs[3], HumanMessage)
        assert "[Инженер · prompt · " in str(turn2_msgs[3].content)
        assert "Перезапустите службу" in str(turn2_msgs[3].content)
        assert '"servers"' not in str(turn2_msgs[3].content)

        # Verify exact public event order: 3rd reply delivered целиком BEFORE technical message & closed
        assert snap3.pending is None
        assert snap3.can_stop is False
        assert snap3.closed is not None and snap3.closed.reason == "answer_limit"
        public_kinds = [
            (ev.data.kind, getattr(ev.data, "speaker", None), getattr(ev.data, "reason", None))
            for ev in snap3.events
        ]
        assert public_kinds == [
            ("message", "user", None),
            ("message", "assistant", None),
            ("message", "user", None),
            ("message", "assistant", None),
            ("message", "user", None),
            ("message", "assistant", None),
            ("message", "system", None),
            ("closed", None, "answer_limit"),
        ]
        assert "В списке сейчас 2 сервера" in snap3.events[-3].data.text  # type: ignore[union-attr]
        assert "лимит ответов" in snap3.events[-2].data.text.lower()  # type: ignore[union-attr]
    finally:
        engine.dispose()


async def test_row03_orientation_duplicate_names_ip_disambiguation_and_cpu_24_pct(
    tmp_path: Path,
) -> None:
    """Check Row 3 & Orientation Scenario: «Что грузит сайт сейчас?» with 2 same-named servers."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row03.sqlite")
    try:
        seed_committed_server(
            repo,
            operation_id="op-site-a",
            session_id="sess-add-a",
            server_id="srv-site-prod",
            server_name="site",
            ip="192.0.2.10",
            short_desc="Боевой веб-сервер сайта",
            tags=("host", "web"),
            tags_short_desc={"host": "Продакшн Linux", "web": "nginx основного сайта"},
        )
        seed_committed_server(
            repo,
            operation_id="op-site-b",
            session_id="sess-add-b",
            server_id="srv-site-stage",
            server_name="site",
            ip="192.0.2.11",
            short_desc="Тестовый веб-сервер сайта",
            tags=("host", "web"),
            tags_short_desc={"host": "Стенд Linux", "web": "nginx тестового сайта"},
        )

        delegations: list[DelegateRequest] = []
        prepare_waits: list[WaitState] = []

        async def stub_delegate(req: DelegateRequest) -> str:
            delegations.append(req)
            return (
                "27 октября в 10:00 МСК разовый замер ОС показал общую загрузку CPU 24 %. "
                "Наиболее активный процесс — worker. Его доля в сводке не указана."
            )

        client = ScriptedAttemptClient(
            [
                # Turn 1: Ambiguous same-named servers -> ask-user listing names, IPs, differences
                tool_reply(
                    "ask-user",
                    {
                        "question": (
                            "Подходят два сервера с названием site:\n"
                            "1) site (192.0.2.10) — боевой веб-сервер сайта (host, web)\n"
                            "2) site (192.0.2.11) — тестовый веб-сервер сайта (host, web)\n"
                            "Какой сервер проверить?"
                        )
                    },
                    call_id="call-ask-site",
                    thinking="Два одноимённых сервера site — уточняю выбор инженера.",
                ),
                # Turn 2: After reply -> delegate with IP <canonical IP> on line 1
                tool_reply(
                    "delegate",
                    {
                        "server-name": "site",
                        "prompt": (
                            "IP 192.0.2.10\n"
                            "Проверьте текущую загрузку CPU и наиболее активные процессы. "
                            "Верните измеренные значения, момент наблюдения и источник."
                        ),
                    },
                    call_id="call-del-site",
                    thinking="Инженер выбрал 192.0.2.10; передаю IP в первой строке поручения.",
                ),
                # Turn 3: After delegate result -> answer-user with 24 % whole host, worker, moment, source
                tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "На сервере site (192.0.2.10) 27 октября в 10:00 МСК разовый замер ОС "
                            "показал общую загрузку CPU 24 % для всего хоста. "
                            "Наиболее активный процесс — worker, его отдельная доля в замере не указана."
                        )
                    },
                    call_id="call-ans-site",
                    thinking="Сообщаю подтверждённый замер 24 % и процесс worker.",
                ),
            ]
        )

        clock = step_utc_clock()
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            delegate_handler=stub_delegate,
            is_fixture=True,
            fixture_ref="row03-orientation",
            utc_now=clock,
            on_prepare_wait=prepare_waits.append,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        with client.strict_queue():
            sid = (
                await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))
            ).session_id
            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None

            # Initial prompt -> opens wait_question
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(
                        kind="prompt", wait_id=snap0.pending.id, text="Что грузит сайт сейчас?"
                    ),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap_q = await mgr.get_snapshot(sid)

            # While waiting for engineer's reply: 1 model call so far, 0 delegates, 1 prepared wait
            assert snap_q.pending is not None and snap_q.pending.kind == "question"
            assert snap_q.closed is None
            assert len(client.recorded_attempts) == 1
            assert len(delegations) == 0
            assert len(prepare_waits) == 1
            q_wait_id = snap_q.pending.id

            # Verify question event carries names, IPs, and differences
            q_events = [ev for ev in snap_q.events if ev.data.kind == "question"]
            assert len(q_events) == 1
            assert "192.0.2.10" in q_events[0].data.text  # type: ignore[union-attr]
            assert "192.0.2.11" in q_events[0].data.text  # type: ignore[union-attr]

            # Engineer replies choosing 192.0.2.10
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-r1",
                    input=ReplyInput(
                        kind="reply", wait_id=q_wait_id, text="Проверьте боевой 192.0.2.10"
                    ),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap_done = await mgr.get_snapshot(sid)

        # Verify prepare_wait ran ONCE for question and ONCE for prompt (zero re-execution on resume!)
        assert [w.wait_kind for w in prepare_waits] == ["question", "prompt"]
        assert prepare_waits[0].wait_id == q_wait_id
        assert len([ev for ev in snap_done.events if ev.data.kind == "question"]) == 1

        # Verify Turn 2 input history: ONE AIMessage(ask-user) + ONE ToolMessage with original ID,
        # and ZERO duplicate HumanMessage copy of the reply!
        turn2_msgs = client.recorded_attempts[1].model_input.messages
        human_msgs_t2 = [m for m in turn2_msgs if isinstance(m, HumanMessage)]
        tool_msgs_t2 = [m for m in turn2_msgs if isinstance(m, ToolMessage)]
        assert len(human_msgs_t2) == 1  # ONLY the initial task HumanMessage!
        assert len(tool_msgs_t2) == 1
        assert tool_msgs_t2[0].name == "ask-user"
        assert tool_msgs_t2[0].tool_call_id == "call-ask-site"
        assert "[Инженер · reply · " in str(tool_msgs_t2[0].content)
        assert "Проверьте боевой 192.0.2.10" in str(tool_msgs_t2[0].content)
        # Verify quota deducted ONCE (7 -> 6)
        assert '"ask-user":6' in str(turn2_msgs[0].content)

        # Verify delegate received disambiguated target for 192.0.2.10
        assert len(delegations) == 1
        assert delegations[0].target.server_id == "srv-site-prod"
        assert delegations[0].target.ip == "192.0.2.10"
        assert delegations[0].target.disambiguated_by_ip is True
        assert delegations[0].raw_prompt.startswith("IP 192.0.2.10\n")
        assert not delegations[0].prompt.startswith("IP 192.0.2.10")

        # Verify Turn 3 input has delegate ToolMessage linked to original call_id
        turn3_msgs = client.recorded_attempts[2].model_input.messages
        tool_msgs_t3 = [m for m in turn3_msgs if isinstance(m, ToolMessage)]
        assert [m.tool_call_id for m in tool_msgs_t3] == ["call-ask-site", "call-del-site"]
        assert "24 %" in str(tool_msgs_t3[1].content)

        # Verify final reply and open wait_prompt for next request
        assert snap_done.closed is None
        assert snap_done.pending is not None and snap_done.pending.kind == "prompt"
        assistant_msgs = [
            ev.data.text
            for ev in snap_done.events
            if ev.data.kind == "message" and ev.data.speaker == "assistant"
        ]
        assert len(assistant_msgs) == 1
        assert "24 %" in assistant_msgs[0]
        assert "worker" in assistant_msgs[0]
        assert "10:00 МСК" in assistant_msgs[0]
        assert "разовый замер" in assistant_msgs[0].lower()
    finally:
        engine.dispose()


async def test_row04_duplicate_names_missing_or_wrong_ip_rejected_before_delegate(
    tmp_path: Path,
) -> None:
    """Check Row 4: missing IP or foreign IP on duplicate server names fails BEFORE delegate execution."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row04.sqlite")
    try:
        seed_committed_server(
            repo,
            operation_id="op-dup-1",
            session_id="sess-add-d1",
            server_id="srv-dup-1",
            server_name="web",
            ip="192.0.2.10",
            short_desc="Веб-сервер площадки А",
            tags=("host", "web"),
        )
        seed_committed_server(
            repo,
            operation_id="op-dup-2",
            session_id="sess-add-d2",
            server_id="srv-dup-2",
            server_name="web",
            ip="192.0.2.11",
            short_desc="Веб-сервер площадки Б",
            tags=("host", "web"),
        )

        delegations: list[DelegateRequest] = []

        async def record_delegate(req: DelegateRequest) -> str:
            delegations.append(req)
            return "ok"

        client = ScriptedAttemptClient(
            [
                # Attempt 1: duplicate name WITHOUT IP line -> rejected before delegate
                tool_reply(
                    "delegate",
                    {"server-name": "web", "prompt": "Проверьте загрузку CPU сейчас."},
                    call_id="c-r4-noip",
                    thinking="Забыл указать IP.",
                ),
                # Attempt 2: duplicate name with FOREIGN IP -> rejected before delegate
                tool_reply(
                    "delegate",
                    {"server-name": "web", "prompt": "IP 192.0.2.99\nПроверьте загрузку CPU сейчас."},
                    call_id="c-r4-badip",
                    thinking="Ошибся IP.",
                ),
                # Attempt 3: valid ask-user (delegate still NEVER called!)
                tool_reply(
                    "ask-user",
                    {"question": "Уточните сервер web: 192.0.2.10 или 192.0.2.11?"},
                    call_id="c-r4-ask",
                    thinking="Спрошу инженера.",
                ),
            ]
        )

        clock = step_utc_clock()
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            delegate_handler=record_delegate,
            is_fixture=True,
            fixture_ref="row04-dup-ip-reject",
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
                    input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Проверь web"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap1 = await mgr.get_snapshot(sid)

        # Delegate stub MUST have been called ZERO times!
        assert delegations == []
        assert snap1.pending is not None and snap1.pending.kind == "question"

        # Verify journal recorded two tool.rejected events (executed=False) for the invalid delegate attempts
        rejected = journal.list_events(scope_kind="session", scope_id=sid, kind="tool.rejected")
        assert len(rejected) == 2
        assert all(ev.payload["name"] == "delegate" for ev in rejected)
        assert all(ev.payload["executed"] is False for ev in rejected)
        assert all(ev.payload["format_valid"] is True for ev in rejected)

        # Verify delegate quota decremented twice (15 -> 13) and diagnostics replaced each turn
        sys_t2 = str(client.recorded_attempts[1].model_input.messages[0].content)
        sys_t3 = str(client.recorded_attempts[2].model_input.messages[0].content)
        assert '"delegate":14' in sys_t2
        assert "Предыдущий ход отклонён. Действие не исполнено." in sys_t2
        assert '"delegate":13' in sys_t3
        assert sys_t3.count("Предыдущий ход отклонён. Действие не исполнено.") == 1
    finally:
        engine.dispose()


async def test_row05_seven_questions_pass_eighth_triggers_question_limit_before_show(
    tmp_path: Path,
) -> None:
    """Check Row 5: 7 `ask-user`+`reply` succeed; 8th valid `ask-user` -> exact message + `question_limit`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row05.sqlite")
    try:
        steps = [
            tool_reply("ask-user", {"question": f"Уточнение #{i}?"}, call_id=f"c-q-{i}")
            for i in range(1, 9)
        ]
        client = ScriptedAttemptClient(steps)
        clock = step_utc_clock()
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            is_fixture=True,
            fixture_ref="row05-question-limit",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        seen_wait_ids: list[str] = []

        with client.strict_queue():
            sid = (
                await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))
            ).session_id
            snap = await mgr.get_snapshot(sid)
            assert snap.pending is not None

            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(kind="prompt", wait_id=snap.pending.id, text="Проверь сервер"),
                ),
            )
            await mgr.wait_for_background_step(sid)

            # 7 questions open waits and accept replies
            for idx in range(1, 8):
                snap = await mgr.get_snapshot(sid)
                assert snap.closed is None
                assert snap.pending is not None and snap.pending.kind == "question"
                seen_wait_ids.append(snap.pending.id)

                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id=f"c-r-{idx}",
                        input=ReplyInput(
                            kind="reply", wait_id=snap.pending.id, text=f"Ответ #{idx}"
                        ),
                    ),
                )
                await mgr.wait_for_background_step(sid)

            final_snap = await mgr.get_snapshot(sid)

        # Exactly 7 unique question waits were shown; 8th was NEVER shown!
        assert len(seen_wait_ids) == 7
        assert len(set(seen_wait_ids)) == 7
        shown_questions = [ev for ev in final_snap.events if ev.data.kind == "question"]
        assert len(shown_questions) == 7
        assert not any("Уточнение #8" in ev.data.text for ev in shown_questions)  # type: ignore[union-attr]

        # Closed immediately with exact technical message and `question_limit`, zero 9th model call
        assert final_snap.pending is None
        assert final_snap.closed is not None and final_snap.closed.reason == "question_limit"
        assert final_snap.events[-2].data.kind == "message"
        assert final_snap.events[-2].data.speaker == "system"  # type: ignore[union-attr]
        assert final_snap.events[-2].data.text == QUESTION_LIMIT_USER_MESSAGE  # type: ignore[union-attr]
        assert final_snap.events[-2].data.text == "Исчерпан лимит уточнений"  # type: ignore[union-attr]
        assert final_snap.events[-1].data.kind == "closed"
        assert len(client.recorded_attempts) == 8

        # Journal records tool.rejected(reason="question_limit", format_valid=True, executed=False)
        rej = journal.list_events(scope_kind="session", scope_id=sid, kind="tool.rejected")
        assert len(rej) == 1
        assert rej[0].payload["reason"] == "question_limit"
        assert rej[0].payload["format_valid"] is True
        assert rej[0].payload["executed"] is False
    finally:
        engine.dispose()


async def test_row06_invalid_reject_plus_two_delivered_replies_gives_normal_quota_refusal(
    tmp_path: Path,
) -> None:
    """Check Row 6: 1 schema-invalid `reject` + 2 delivered replies -> 3rd valid reply gets normal quota refusal."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row06.sqlite")
    try:
        client = ScriptedAttemptClient(
            [
                # Turn 1: schema-invalid reject (integer instead of string for `text`) -> deducts attempt (3->2), 0 delivered
                tool_reply("reject", {"text": 123}, call_id="c-r6-bad-reject"),
                # Turn 2: valid answer-user -> deducts attempt (2->1), delivered=1 -> wait_prompt #1
                tool_reply("answer-user", {"text": "Первый выданный ответ."}, call_id="c-r6-ans1"),
                # Turn 3 (after prompt 2): valid reject -> deducts attempt (1->0), delivered=2 -> wait_prompt #2
                tool_reply("reject", {"text": "Вторая выданная реплика (отказ)."}, call_id="c-r6-rej2"),
                # Turn 4 (after prompt 3): valid answer-user with remaining=0, delivered=2 -> NORMAL quota refusal!
                tool_reply("answer-user", {"text": "Третья попытка сверх квоты."}, call_id="c-r6-over"),
                # Turn 5: after normal quota refusal diagnostic, orchestrator asks a clarifying question (session still open!)
                tool_reply("ask-user", {"question": "Продолжить через уточнение?"}, call_id="c-r6-ask"),
            ]
        )

        clock = step_utc_clock()
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            is_fixture=True,
            fixture_ref="row06-quota-vs-delivered",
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

            # Prompt 1: bad reject -> retry -> 1st delivered answer-user
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Вопрос 1"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap1 = await mgr.get_snapshot(sid)
            assert snap1.closed is None
            assert snap1.pending is not None and snap1.pending.kind == "prompt"

            # Prompt 2: 2nd delivered reject (remaining=0, delivered=2 -> STILL open, NOT answer_limit!)
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p2",
                    input=PromptInput(kind="prompt", wait_id=snap1.pending.id, text="Вопрос 2"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap2 = await mgr.get_snapshot(sid)
            assert snap2.closed is None
            assert snap2.pending is not None and snap2.pending.kind == "prompt"

            # Prompt 3: valid answer-user gets normal quota refusal (NO 3rd delivery, NO answer_limit!), then ask-user
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p3",
                    input=PromptInput(kind="prompt", wait_id=snap2.pending.id, text="Вопрос 3"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap3 = await mgr.get_snapshot(sid)

        # Verify NO 3rd assistant delivery and NO `answer_limit` close!
        assert snap3.closed is None
        assert snap3.pending is not None and snap3.pending.kind == "question"
        assistant_texts = [
            ev.data.text
            for ev in snap3.events
            if ev.data.kind == "message" and ev.data.speaker == "assistant"
        ]
        assert assistant_texts == [
            "Первый выданный ответ.",
            "Вторая выданная реплика (отказ).",
        ]

        # Verify journal has schema rejection AND normal quota_exceeded rejection
        rejected = journal.list_events(scope_kind="session", scope_id=sid, kind="tool.rejected")
        assert len(rejected) == 2
        assert rejected[0].payload["name"] == "reject"
        assert rejected[0].payload["format_valid"] is False
        assert rejected[0].payload["executed"] is False
        assert rejected[1].payload["name"] == "answer-user"
        assert rejected[1].payload["reason"] == "quota_exceeded"
        assert rejected[1].payload["format_valid"] is True
        assert rejected[1].payload["executed"] is False

        # Verify Turn 5 SystemMessage received canonical A04 quota-refusal diagnostic
        sys_t5 = str(client.recorded_attempts[4].model_input.messages[0].content)
        assert '"answer-user+reject":0' in sys_t5
        assert "Действие answer-user отклонено. Лимит исчерпан." in sys_t5
        assert '["ask-user","delegate"]' in sys_t5

        # Verify ModelDispatchValidationRow entries exist for all 5 turns
        validations = read_dispatch_validations(engine, sid)
        assert len(validations) == 5
        assert [bool(v.format_valid) for v in validations] == [False, True, True, True, True]
        assert [bool(v.executed) for v in validations] == [False, True, True, False, True]
    finally:
        engine.dispose()


async def test_invariant01_thread_thinking_isolation_archive_non_resumable_and_strict_msgpack(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Invariant 1: independent threads isolate history/thinking, archive cannot resume, strict msgpack safe."""
    monkeypatch.setenv("LANGGRAPH_STRICT_MSGPACK", "true")
    engine, repo, journal = make_sqlite_env(tmp_path, "inv01.sqlite")
    try:
        client = ScriptedAttemptClient(
            [
                # Session A turn 1 -> ask-user with secret thinking marker
                tool_reply(
                    "ask-user",
                    {"question": "Уточните детали для чата A?"},
                    call_id="c-a-1",
                    thinking="THINKING_MARKER_SESSION_A_ONLY",
                ),
                # Session A turn 2 -> answer-user
                tool_reply(
                    "answer-user",
                    {"text": "Готовый ответ чата A."},
                    call_id="c-a-2",
                    thinking="THINKING_MARKER_SESSION_A_TURN2",
                ),
                # Session B turn 1 -> answer-user (MUST NOT see any A history or thinking!)
                tool_reply(
                    "answer-user",
                    {"text": "Готовый ответ чата B."},
                    call_id="c-b-1",
                    thinking="THINKING_MARKER_SESSION_B",
                ),
            ]
        )

        clock = step_utc_clock()
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            is_fixture=True,
            fixture_ref="inv01-isolation",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        with client.strict_queue():
            # Session A: prompt -> question -> reply -> answer
            sid_a = (
                await mgr.create_session(CreateSessionRequest(command_id="c-open-a", mode="work"))
            ).session_id
            snap_a0 = await mgr.get_snapshot(sid_a)
            assert snap_a0.pending is not None

            await mgr.submit_input(
                sid_a,
                SessionInputRequest(
                    command_id="c-a-p1",
                    input=PromptInput(
                        kind="prompt", wait_id=snap_a0.pending.id, text="Секретный запрос чата A"
                    ),
                ),
            )
            await mgr.wait_for_background_step(sid_a)
            snap_a1 = await mgr.get_snapshot(sid_a)
            assert snap_a1.pending is not None and snap_a1.pending.kind == "question"

            await mgr.submit_input(
                sid_a,
                SessionInputRequest(
                    command_id="c-a-r1",
                    input=ReplyInput(
                        kind="reply", wait_id=snap_a1.pending.id, text="Ответ только для чата A"
                    ),
                ),
            )
            await mgr.wait_for_background_step(sid_a)
            snap_a2 = await mgr.get_snapshot(sid_a)
            assert snap_a2.pending is not None and snap_a2.pending.kind == "prompt"
            stale_a_wait = snap_a2.pending.id

            # Replace Session A with Session B (A becomes closed archive)
            sid_b = (
                await mgr.create_session(
                    CreateSessionRequest(
                        command_id="c-open-b", mode="work", replace_session_id=sid_a
                    )
                )
            ).session_id
            snap_b0 = await mgr.get_snapshot(sid_b)
            assert snap_b0.pending is not None

            await mgr.submit_input(
                sid_b,
                SessionInputRequest(
                    command_id="c-b-p1",
                    input=PromptInput(
                        kind="prompt", wait_id=snap_b0.pending.id, text="Независимый запрос чата B"
                    ),
                ),
            )
            await mgr.wait_for_background_step(sid_b)

            # Archive Session A MUST reject any input (409) and NEVER resume graph or call model!
            with pytest.raises(SessionConflictError):
                await mgr.submit_input(
                    sid_a,
                    SessionInputRequest(
                        command_id="c-a-late",
                        input=PromptInput(kind="prompt", wait_id=stale_a_wait, text="Поздний ввод"),
                    ),
                )

            # Even a brand-new SessionManager (post-restart archive from SQLite) refuses resuming A!
            mgr_after_restart = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )
            with pytest.raises(SessionConflictError) as exc_info:
                await mgr_after_restart.submit_input(
                    sid_a,
                    SessionInputRequest(
                        command_id="c-a-archive",
                        input=PromptInput(kind="prompt", wait_id=stale_a_wait, text="Из архива"),
                    ),
                )
            assert exc_info.value.code == "session_not_active"

        # Verify Session A Turn 2 preserved its own thinking marker
        a_t2_msgs = client.recorded_attempts[1].model_input.messages
        assert any(
            isinstance(m, AIMessage)
            and m.additional_kwargs.get(REASONING_CONTENT_KEY) == "THINKING_MARKER_SESSION_A_ONLY"
            for m in a_t2_msgs
        )

        # Verify Session B Turn 1 has ZERO traces of Session A prompt, reply, or thinking!
        b_body = client.recorded_attempts[2].prepared.body.decode("utf-8")
        assert "THINKING_MARKER_SESSION_A" not in b_body
        assert "Секретный запрос чата A" not in b_body
        assert "Ответ только для чата A" not in b_body
        assert "Готовый ответ чата A." not in b_body

        # Also verify direct compiled graph closed-state guard does NOT invoke model on closed WorkGraphState
        empty_client = ScriptedAttemptClient([])
        closed_ws = WorkGraphState.start(
            thread_id="t-closed",
            prompt="Закрытый чат",
            received_at="2026-10-27T10:00:00Z",
            servers=(),
        )
        closed_ws.closed_reason = "stopped"
        direct_graph = compile_work_graph(
            WorkGraphDeps(
                turn_runner=TurnRunner(empty_client, get_real_qwen38_gate()),
                is_fixture=True,
                fixture_ref="inv01-closed-guard",
            ),
            checkpointer=InMemorySaver(),
        )
        with empty_client.strict_queue():
            out = await direct_graph.ainvoke(
                {"session_id": "t-closed", "work_state": work_state_to_dict(closed_ws)},
                config={"configurable": {"thread_id": "t-closed"}},
            )
        assert out["close_reason"] == "stopped"
    finally:
        engine.dispose()


async def test_invariant02_prepare_wait_separated_from_interrupt_no_duplication_on_resume() -> None:
    """Invariant 2: `prepare_wait` executes once per wait; `Command(resume=...)` never duplicates side effects."""
    prepared_waits: list[WaitState] = []
    client = ScriptedAttemptClient(
        [
            tool_reply("ask-user", {"question": "Какой порт проверить?"}, call_id="c-sep-q1"),
            tool_reply("answer-user", {"text": "Проверил порт 443."}, call_id="c-sep-a1"),
            tool_reply("answer-user", {"text": "Второй ответ."}, call_id="c-sep-a2"),
        ]
    )
    clock = step_utc_clock()
    deps = WorkGraphDeps(
        turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
        is_fixture=True,
        fixture_ref="inv02-wait-separation",
        utc_now=clock,
        on_prepare_wait=prepared_waits.append,
    )
    app = compile_work_graph(deps, checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "sess-inv02"}}

    with client.strict_queue():
        # Step 1: start -> prepare_wait(question) -> interrupt(wait_question)
        r1 = await app.ainvoke(
            {"session_id": "sess-inv02", "prompts": ["Проверь сайт"], "servers": []},
            config=cfg,
        )
        assert "__interrupt__" in r1
        intr1 = r1["__interrupt__"][0].value
        assert intr1["kind"] == "question"
        assert r1["prepare_wait_count"] == 1
        assert len(prepared_waits) == 1
        ws1 = work_state_from_dict(r1["work_state"])
        assert ws1.quotas.ask_user_remaining == 6
        assert ws1.wait is not None and ws1.wait.wait_id == intr1["wait_id"]

        # Step 2: resume with reply -> wait_question re-runs from top WITHOUT re-running prepare_wait!
        r2 = await app.ainvoke(
            Command(
                resume={
                    "type": "reply",
                    "wait_id": intr1["wait_id"],
                    "text": "Порт 443",
                    "command_id": "cmd-r1",
                }
            ),
            config=cfg,
        )
        assert "__interrupt__" in r2
        intr2 = r2["__interrupt__"][0].value
        assert intr2["kind"] == "prompt"
        assert intr2["reply_text"] == "Проверил порт 443."
        # prepare_wait ran only ONCE more (for wait_prompt), NOT for wait_question!
        assert r2["prepare_wait_count"] == 2
        assert len(prepared_waits) == 2
        assert prepared_waits[0].wait_id == intr1["wait_id"]
        assert prepared_waits[1].wait_id == intr2["wait_id"]
        ws2 = work_state_from_dict(r2["work_state"])
        assert ws2.quotas.ask_user_remaining == 6  # NOT double-deducted!
        assert ws2.quotas.final_reply_remaining == 2
        assert ws2.quotas.delivered_final_replies == 1

        # Step 3: resume with next prompt -> wait_prompt resumes WITHOUT re-running prepare_wait for prompt #1!
        r3 = await app.ainvoke(
            Command(
                resume={
                    "type": "prompt",
                    "wait_id": intr2["wait_id"],
                    "text": "Ещё вопрос",
                    "command_id": "cmd-p2",
                }
            ),
            config=cfg,
        )
        assert "__interrupt__" in r3
        intr3 = r3["__interrupt__"][0].value
        assert intr3["kind"] == "prompt"
        assert intr3["reply_text"] == "Второй ответ."
        assert r3["prepare_wait_count"] == 3
        assert len(prepared_waits) == 3
        ws3 = work_state_from_dict(r3["work_state"])
        assert ws3.quotas.final_reply_remaining == 1
        assert ws3.quotas.delivered_final_replies == 2


async def test_delegate_infra_handle_error_and_unexpected_exception_redaction(
    tmp_path: Path,
) -> None:
    """Delegate returning `HandleError(infra)` feeds verbatim ToolMessage; unexpected exception -> redacted system.error."""
    from stackhand.handles import HandleError

    from .helpers_a03 import TEST_SSH_KEY

    engine, repo, journal = make_sqlite_env(tmp_path, "delegate_edges.sqlite")
    try:
        seed_committed_server(
            repo,
            operation_id="op-edge-1",
            session_id="sess-add-e1",
            server_id="srv-edge-1",
            server_name="db-01",
            ip="192.0.2.30",
            short_desc="Сервер базы данных",
            tags=("host",),
        )

        # --- Case A: delegate returns HandleError(infra/unreachable) -> verbatim ToolMessage -> ask-user (C) ---
        async def infra_delegate(_req: DelegateRequest) -> HandleError:
            return HandleError(
                code="infra",
                subcode="unreachable",
                comment="Не удалось подключиться по SSH к хосту db-01 после двух попыток.",
                example="Повторите позже или обновите реквизиты сервера.",
            )

        client_a = ScriptedAttemptClient(
            [
                tool_reply("delegate", {"server-name": "db-01", "prompt": "Проверь диск"}, call_id="c-del-infra"),
                tool_reply(
                    "ask-user",
                    {"question": "Хост db-01 недоступен по SSH. Повторить позже или завершить?"},
                    call_id="c-ask-infra",
                ),
            ]
        )
        clock = step_utc_clock()
        deps_a = WorkGraphDeps(
            turn_runner=TurnRunner(client_a, get_real_qwen38_gate(), utc_now=clock),
            delegate_handler=infra_delegate,
            is_fixture=True,
            fixture_ref="delegate-infra-edge",
            utc_now=clock,
        )
        mgr_a = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_a)),
        )

        with client_a.strict_queue():
            sid_a = (
                await mgr_a.create_session(CreateSessionRequest(command_id="c-open-a", mode="work"))
            ).session_id
            snap_a0 = await mgr_a.get_snapshot(sid_a)
            assert snap_a0.pending is not None
            await mgr_a.submit_input(
                sid_a,
                SessionInputRequest(
                    command_id="c-p-a",
                    input=PromptInput(kind="prompt", wait_id=snap_a0.pending.id, text="Место на db-01?"),
                ),
            )
            await mgr_a.wait_for_background_step(sid_a)
            snap_a1 = await mgr_a.get_snapshot(sid_a)

        assert snap_a1.closed is None
        assert snap_a1.pending is not None and snap_a1.pending.kind == "question"
        t2_tools = [m for m in client_a.recorded_attempts[1].model_input.messages if isinstance(m, ToolMessage)]
        assert len(t2_tools) == 1
        assert t2_tools[0].tool_call_id == "c-del-infra"
        assert '"code":"infra"' in str(t2_tools[0].content)
        assert '"subcode":"unreachable"' in str(t2_tools[0].content)

        # --- Case B: delegate raises unexpected exception containing PEM secret -> redacted system.error + internal_error ---
        async def crashing_delegate(_req: DelegateRequest) -> str:
            raise RuntimeError(f"SSH driver crash with secret {TEST_SSH_KEY}")

        client_b = ScriptedAttemptClient(
            [tool_reply("delegate", {"server-name": "db-01", "prompt": "Проверь диск"}, call_id="c-del-crash")]
        )
        deps_b = WorkGraphDeps(
            turn_runner=TurnRunner(client_b, get_real_qwen38_gate(), utc_now=clock),
            delegate_handler=crashing_delegate,
            is_fixture=True,
            fixture_ref="delegate-crash-edge",
            utc_now=clock,
        )
        mgr_b = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_b)),
        )

        with client_b.strict_queue():
            sid_b = (
                await mgr_b.create_session(CreateSessionRequest(command_id="c-open-b", mode="work"))
            ).session_id
            snap_b0 = await mgr_b.get_snapshot(sid_b)
            assert snap_b0.pending is not None
            await mgr_b.submit_input(
                sid_b,
                SessionInputRequest(
                    command_id="c-p-b",
                    input=PromptInput(kind="prompt", wait_id=snap_b0.pending.id, text="Место на db-01?"),
                ),
            )
            await mgr_b.wait_for_background_step(sid_b)
            snap_b1 = await mgr_b.get_snapshot(sid_b)

        assert snap_b1.closed is not None and snap_b1.closed.reason == "internal_error"
        sys_errs = journal.list_events(scope_kind="session", scope_id=sid_b, kind="system.error")
        assert len(sys_errs) == 1
        assert sys_errs[0].payload["step"] == "execute:delegate"
        assert "BEGIN OPENSSH PRIVATE KEY" not in sys_errs[0].payload["detail"]
    finally:
        engine.dispose()


async def test_direct_graph_stop_and_stale_wait_id_on_resume() -> None:
    """Direct `StateGraph` rejects stale `wait_id` and handles explicit `type='stop'` cleanly."""
    from stackhand.agents import InvalidStateError

    client = ScriptedAttemptClient(
        [
            tool_reply("ask-user", {"question": "Какой сервер?"}, call_id="c-direct-q1"),
            tool_reply("ask-user", {"question": "Какой сервер?"}, call_id="c-direct-q2"),
        ]
    )
    app = compile_work_graph(
        WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=step_utc_clock()),
            is_fixture=True,
            fixture_ref="direct-stop-stale",
        ),
        checkpointer=InMemorySaver(),
    )

    with client.strict_queue():
        # Thread 1: stale wait_id rejected cleanly
        cfg1 = {"configurable": {"thread_id": "sess-direct-stale"}}
        r1 = await app.ainvoke(
            {"session_id": "sess-direct-stale", "prompts": ["Проверь сайт"], "servers": []},
            config=cfg1,
        )
        assert r1["__interrupt__"][0].value["kind"] == "question"
        with pytest.raises(InvalidStateError, match="Stale wait_id"):
            await app.ainvoke(
                Command(resume={"type": "reply", "wait_id": "wrong-wait-id", "text": "web-01"}),
                config=cfg1,
            )

        # Thread 2: explicit stop closes cleanly without extra model call
        cfg2 = {"configurable": {"thread_id": "sess-direct-stop"}}
        r2 = await app.ainvoke(
            {"session_id": "sess-direct-stop", "prompts": ["Проверь сайт"], "servers": []},
            config=cfg2,
        )
        assert r2["__interrupt__"][0].value["kind"] == "question"
        r_stop = await app.ainvoke(Command(resume={"type": "stop"}), config=cfg2)
        assert r_stop["close_reason"] == "stopped"
        assert work_state_from_dict(r_stop["work_state"]).closed_reason == "stopped"

