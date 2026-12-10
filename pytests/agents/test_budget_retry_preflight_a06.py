"""Phase A-03 tests for A06: two-phase POST budget (100/400), network retry, context window, and preflight errors.

Covers:
- Invariant 5 (real I-3 `TurnRunner`, `SessionCallBudget` 100 work / 400 add, `JournalStoreTurnObserver`,
  single byte-identical `network` retry with same `model_call_id` and `attempt_no=2`, no retry for
  `timeout`/`http`/`protocol`, #100/#400 format-only evaluation without execution or publication,
  `model_limit` priority over 3-invalid streak, 57,344 / 57,345 context window via real `ContextBudgetGate`,
  and pre-admission counter exception -> `system.error` with step + `input_tokens=NULL` + `internal_error`).
- Check Rows 7, 8, 9, 10, 11, 12, and 13 of `docs/plans/A/A-03.md`.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from stackhand.agents import (
    AddGraphState,
    DelegateRequest,
    InspectorArtifact,
    InstructionTemplate,
    JournalStoreDispatchSink,
    SessionBudgetRegistry,
    WorkGraphDeps,
    WorkGraphState,
    assemble_orchestrator_input,
    build_work_graph,
    execute_role_turn,
    load_orchestrator_prompt,
)
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.journal import INTERNAL_ERROR_USER_MESSAGE
from stackhand.app.schemas import CreateSessionRequest, PromptInput, SessionInputRequest
from stackhand.app.sessions import SessionManager
from stackhand.inference import (
    DEFAULT_ATTEMPT_TIMEOUT_S,
    QWEN38_27B_PROFILE,
    AdmissionRequest,
    FailureKind,
    JournalStoreTurnObserver,
    SessionCallBudget,
    TokenizationError,
    TurnRunner,
    hash_prompt_instruction,
)

from .helpers_a03 import (
    ScriptedAttemptClient,
    failure_outcome,
    get_real_qwen38_gate,
    make_sqlite_env,
    read_dispatch_validations,
    seed_committed_server,
    step_utc_clock,
    text_reply,
    tool_reply,
)


async def test_row07_network_error_at_98_retry_succeeds_at_99_same_model_call_id(
    tmp_path: Path,
) -> None:
    """Check Row 7: after 97 sends, #98 network fails -> #99 byte-identical retry succeeds -> 1 execution."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row07.sqlite")
    try:
        seed_committed_server(
            repo,
            operation_id="op-r7",
            session_id="sess-add-r7",
            server_id="srv-web-01",
            server_name="web-01",
            ip="192.0.2.10",
            short_desc="Веб-сервер сайта",
            tags=("host", "web"),
        )
        delegations: list[DelegateRequest] = []

        async def stub_delegate(req: DelegateRequest) -> str:
            delegations.append(req)
            return "CPU 24 %, процесс worker."

        client = ScriptedAttemptClient(
            [
                # Send #98 (attempt_no=1): network error
                failure_outcome("network"),
                # Send #99 (attempt_no=2, same model_call_id, identical bytes): valid answer-user!
                tool_reply(
                    "answer-user",
                    {"text": "По паспорту сайт размещён на web-01 (192.0.2.10)."},
                    call_id="c-r7-ok",
                ),
            ]
        )
        budgets = SessionBudgetRegistry()
        clock = step_utc_clock()
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            delegate_handler=stub_delegate,
            budget_registry=budgets,
            is_fixture=True,
            fixture_ref="row07-network-retry",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        with client.strict_queue():
            sid = (
                await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))
            ).session_id
            # Pre-seed session budget at 97 physical sends used!
            budget = SessionCallBudget.for_mode("work", used=97)
            budgets.register(sid, budget)

            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Где сайт?"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap1 = await mgr.get_snapshot(sid)

        # Budget consumed #98 and #99 -> total 99/100; 2 separate admissions granted & committed
        assert budget.used == 99
        assert len(budget.committed_requests) == 2
        assert budget.committed_requests[0].attempt_no == 1
        assert budget.committed_requests[1].attempt_no == 2
        assert (
            budget.committed_requests[0].model_call_id
            == budget.committed_requests[1].model_call_id
        )

        # Exact same bytes sent on #98 and #99
        assert len(client.recorded_attempts) == 2
        assert client.recorded_attempts[0].body_sha256 == client.recorded_attempts[1].body_sha256
        assert client.recorded_attempts[0].prepared.body == client.recorded_attempts[1].prepared.body

        # Journal events: 2 model.started + 2 model.finished sharing same model_call_id, 1 tool.finished
        started = journal.list_events(scope_kind="session", scope_id=sid, kind="model.started")
        finished = journal.list_events(scope_kind="session", scope_id=sid, kind="model.finished")
        tool_fin = journal.list_events(scope_kind="session", scope_id=sid, kind="tool.finished")
        assert len(started) == 2
        assert len(finished) == 2
        assert len(tool_fin) == 1
        assert started[0].model_call_id == started[1].model_call_id
        assert [e.attempt_no for e in started] == [1, 2]
        assert [e.payload["status"] for e in finished] == ["network", "ok"]
        assert finished[0].payload["format_valid"] is None

        # Valid action executed ONCE and delivered cleanly (session still open waiting for next prompt)
        assert snap1.closed is None
        assert snap1.pending is not None and snap1.pending.kind == "prompt"
        assistant_msgs = [
            ev.data.text
            for ev in snap1.events
            if ev.data.kind == "message" and ev.data.speaker == "assistant"
        ]
        assert assistant_msgs == ["По паспорту сайт размещён на web-01 (192.0.2.10)."]

        validations = read_dispatch_validations(engine, sid)
        assert len(validations) == 1
        assert validations[0].format_valid == 1
        assert validations[0].executed == 1
        assert delegations == []
    finally:
        engine.dispose()


async def test_row08a_work_ceiling_100_valid_answer_user_not_executed_model_limit(
    tmp_path: Path,
) -> None:
    """Check Row 8 (work #100): valid `answer-user` at 100th POST -> format_valid=True, executed=False, model_limit."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row08a.sqlite")
    try:
        client = ScriptedAttemptClient(
            [
                tool_reply(
                    "answer-user",
                    {"text": "Этот ответ НЕ должен быть опубликован на 100-й отправке!"},
                    call_id="c-r8-100",
                )
            ]
        )
        budgets = SessionBudgetRegistry()
        clock = step_utc_clock()
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            budget_registry=budgets,
            is_fixture=True,
            fixture_ref="row08a-work-100",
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
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Сколько серверов?"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap1 = await mgr.get_snapshot(sid)

        assert budget.used == 100
        assert len(client.recorded_attempts) == 1
        assert snap1.closed is not None and snap1.closed.reason == "model_limit"
        assert snap1.pending is None

        # NO assistant reply published!
        assistant_msgs = [
            ev for ev in snap1.events if ev.data.kind == "message" and ev.data.speaker == "assistant"
        ]
        assert assistant_msgs == []
        assert not any(
            getattr(ev.data, "text", "").startswith("Этот ответ НЕ должен") for ev in snap1.events
        )

        # Journal & ModelDispatchValidationRow record format_valid=True, fmt_json=True, fmt_schema=True, executed=False!
        rejected = journal.list_events(scope_kind="session", scope_id=sid, kind="tool.rejected")
        assert len(rejected) == 1
        assert rejected[0].payload["reason"] == "model_limit"
        assert rejected[0].payload["format_valid"] is True
        assert rejected[0].payload["fmt_json"] is True
        assert rejected[0].payload["fmt_schema"] is True
        assert rejected[0].payload["executed"] is False

        validations = read_dispatch_validations(engine, sid)
        assert len(validations) == 1
        assert validations[0].format_valid == 1
        assert validations[0].fmt_json == 1
        assert validations[0].fmt_schema == 1
        assert validations[0].executed == 0
    finally:
        engine.dispose()


async def test_row08b_add_ceiling_400_valid_confirmation_not_executed_model_limit(
    tmp_path: Path,
) -> None:
    """Check Row 8 (add #400): valid `confirmation` on AddGraphState at 400th POST -> format_valid=True, executed=False, model_limit."""
    engine, _repo, journal = make_sqlite_env(tmp_path, "row08b.sqlite")
    try:
        sid = "sess-add-400"
        journal.open_session(sid, mode="add", operation_id="op-add-400")

        add_state = AddGraphState.from_admitted_form(
            thread_id=sid,
            form={
                "conn-ip": "192.0.2.50",
                "conn-user": "stackhand",
                "description": "Веб-сервер компании",
            },
            checklist="Проверить ОС и службы.",
            others=(),
        )
        add_state.handoff_to_curator(
            InspectorArtifact(
                full_desc="Ubuntu 24.04 LTS, 4 vCPU, nginx.",
                tags=("host", "web"),
                tags_full_desc={
                    "host": "Ubuntu Linux x86_64, systemd.",
                    "web": "nginx обслуживает HTTPS.",
                },
            )
        )
        add_state.session_model_calls = 399

        curator_prompt_text = "Инструкция куратора: проверьте отличия серверов и подготовьте карточку."
        curator_instruction = InstructionTemplate(
            role="curator",
            text=curator_prompt_text,
            version_hash=hash_prompt_instruction(curator_prompt_text),
        )

        client = ScriptedAttemptClient(
            [
                tool_reply(
                    "confirmation",
                    {
                        "server-name": "web-new",
                        "short-desc": "Новый веб-сервер компании",
                        "tags-short-desc": {
                            "host": "Базовый Linux-сервер",
                            "web": "Веб-сервер nginx",
                        },
                    },
                    call_id="c-r8-card-400",
                )
            ]
        )
        budget = SessionCallBudget.for_mode("add", used=399)
        clock = step_utc_clock()
        turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)

        with client.strict_queue():
            result = await execute_role_turn(
                state=add_state,
                instruction=curator_instruction,
                turn_runner=turn_runner,
                admission=budget,
                session_id=sid,
                turn_id="turn-400",
                model_call_id="mc-400",
                observer=JournalStoreTurnObserver(journal),
                event_sink=JournalStoreDispatchSink(journal, close_session_on_system_error=False),
                is_fixture=True,
                fixture_ref="row08b-add-400",
                utc_now=clock,
            )

        assert budget.used == 400
        assert result.at_model_call_ceiling is True
        assert result.decision.kind == "close"
        assert result.decision.close_reason == "model_limit"
        assert result.decision.format_valid is True
        assert result.decision.fmt_json is True
        assert result.decision.fmt_schema is True
        assert result.decision.executed is False

        # Card MUST NOT be published, shown_cards stays 0, wait stays None!
        assert add_state.curator_quotas.shown_cards == 0
        assert add_state.current_card is None
        assert add_state.wait is None
        assert add_state.closed_reason == "model_limit"
        assert add_state.session_model_calls == 400

        # Journal records tool.rejected(reason="model_limit", format_valid=True, executed=False) & 0 cards
        rejected = journal.list_events(scope_kind="session", scope_id=sid, kind="tool.rejected")
        assert len(rejected) == 1
        assert rejected[0].payload["name"] == "confirmation"
        assert rejected[0].payload["reason"] == "model_limit"
        assert rejected[0].payload["format_valid"] is True
        assert rejected[0].payload["executed"] is False
        assert journal.list_events(scope_kind="session", scope_id=sid, kind="message") == []

        validations = read_dispatch_validations(engine, sid)
        assert len(validations) == 1
        assert validations[0].format_valid == 1
        assert validations[0].executed == 0
    finally:
        engine.dispose()


async def test_row09_two_invalid_then_100th_text_reply_prioritizes_model_limit(
    tmp_path: Path,
) -> None:
    """Check Row 9: 2 consecutive invalid turns (#98, #99) then text on #100 -> `model_limit` wins over 3-invalid."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row09.sqlite")
    try:
        client = ScriptedAttemptClient(
            [
                # Send #98: invalid #1 (text without tool call)
                text_reply("Просто текст #1 без вызова"),
                # Send #99: invalid #2 (text without tool call)
                text_reply("Просто текст #2 без вызова"),
                # Send #100: invalid #3 (text without tool call) ON CEILING -> model_limit takes priority!
                text_reply("Просто текст #3 на сотой отправке"),
            ]
        )
        budgets = SessionBudgetRegistry()
        clock = step_utc_clock()
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            budget_registry=budgets,
            is_fixture=True,
            fixture_ref="row09-model-limit-priority",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        with client.strict_queue():
            sid = (
                await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))
            ).session_id
            budget = SessionCallBudget.for_mode("work", used=97)
            budgets.register(sid, budget)

            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Статус?"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap1 = await mgr.get_snapshot(sid)

        assert budget.used == 100
        assert len(client.recorded_attempts) == 3

        # Priority MUST belong to `model_limit`, NOT `internal_error` from 3-invalid streak!
        assert snap1.closed is not None and snap1.closed.reason == "model_limit"
        assert snap1.pending is None

        # On #100, format WAS evaluated: format_valid=False, fmt_json=False, fmt_schema=False, executed=False
        rejected = journal.list_events(scope_kind="session", scope_id=sid, kind="tool.rejected")
        assert len(rejected) == 3
        assert rejected[2].payload["reason"] == "model_limit"
        assert rejected[2].payload["format_valid"] is False
        assert rejected[2].payload["fmt_json"] is False
        assert rejected[2].payload["fmt_schema"] is False
        assert rejected[2].payload["executed"] is False

        validations = read_dispatch_validations(engine, sid)
        assert len(validations) == 3
        assert [v.format_valid for v in validations] == [0, 0, 0]
        assert [v.executed for v in validations] == [0, 0, 0]
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("failure_seq", "expected_posts", "expected_statuses"),
    [
        (["network", "network"], 2, ["network", "network"]),
        (["timeout"], 1, ["timeout"]),
        (["http"], 1, ["http"]),
        (["protocol"], 1, ["protocol"]),
    ],
)
async def test_row10_below_ceiling_two_network_or_timeout_http_protocol_internal_error(
    tmp_path: Path,
    failure_seq: list[FailureKind],
    expected_posts: int,
    expected_statuses: list[str],
) -> None:
    """Check Row 10: below ceiling, only `network` retries once; all fail with `internal_error` and no format mark."""
    engine, repo, journal = make_sqlite_env(tmp_path, f"row10_{failure_seq[0]}_{expected_posts}.sqlite")
    try:
        client = ScriptedAttemptClient([failure_outcome(kind) for kind in failure_seq])
        budgets = SessionBudgetRegistry()
        clock = step_utc_clock()
        turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
        # Verify canonical 120 s default physical attempt timeout!
        assert turn_runner.timeout_s == DEFAULT_ATTEMPT_TIMEOUT_S == 120.0

        deps = WorkGraphDeps(
            turn_runner=turn_runner,
            budget_registry=budgets,
            is_fixture=True,
            fixture_ref="row10-transport-failures",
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
                    input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Проверь хост"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap1 = await mgr.get_snapshot(sid)

        budget = budgets.get(sid)
        assert budget is not None
        assert budget.used == expected_posts
        assert len(client.recorded_attempts) == expected_posts
        assert snap1.closed is not None and snap1.closed.reason == "internal_error"

        # User sees canonical internal error message
        sys_msgs = [
            ev.data.text
            for ev in snap1.events
            if ev.data.kind == "message" and ev.data.speaker == "system"
        ]
        assert sys_msgs == [INTERNAL_ERROR_USER_MESSAGE]

        # Journal has NO format evaluation (`format_valid=None`, 0 `tool.rejected`, 0 validation rows)
        finished = journal.list_events(scope_kind="session", scope_id=sid, kind="model.finished")
        assert [ev.payload["status"] for ev in finished] == expected_statuses
        assert all(ev.payload["format_valid"] is None for ev in finished)
        assert journal.list_events(scope_kind="session", scope_id=sid, kind="tool.rejected") == []
        assert read_dispatch_validations(engine, sid) == []
    finally:
        engine.dispose()


async def test_row11_network_failure_at_100th_exhausts_budget_notsent_attempts_sent_1(
    tmp_path: Path,
) -> None:
    """Check Row 11: network error on 100th POST -> retry denied `NotSent(model_call_limit, attempts_sent=1)` -> `model_limit`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row11.sqlite")
    try:
        client = ScriptedAttemptClient([failure_outcome("network")])
        budgets = SessionBudgetRegistry()
        clock = step_utc_clock()
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            budget_registry=budgets,
            is_fixture=True,
            fixture_ref="row11-network-at-100",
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
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Проверь хост"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap1 = await mgr.get_snapshot(sid)

        # Exactly 1 POST (#100) sent; retry attempt #2 was denied before POST
        assert budget.used == 100
        assert len(budget.requests) == 2
        assert len(budget.committed_requests) == 1
        assert len(client.recorded_attempts) == 1
        assert snap1.closed is not None and snap1.closed.reason == "model_limit"

        # Journal has model.preflight(sent=False, reason="model_call_limit", attempts_sent=1) and ZERO format check
        preflights = journal.list_events(scope_kind="session", scope_id=sid, kind="model.preflight")
        assert len(preflights) == 1
        assert preflights[0].payload["sent"] is False
        assert preflights[0].payload["reason"] == "model_call_limit"
        assert preflights[0].payload["attempts_sent"] == 1

        finished = journal.list_events(scope_kind="session", scope_id=sid, kind="model.finished")
        assert len(finished) == 1
        assert finished[0].payload["status"] == "network"
        assert finished[0].payload["format_valid"] is None
        assert journal.list_events(scope_kind="session", scope_id=sid, kind="tool.rejected") == []
        assert read_dispatch_validations(engine, sid) == []
    finally:
        engine.dispose()


async def test_row12_real_context_budget_gate_exact_57344_passes_57345_overflows(
    tmp_path: Path,
) -> None:
    """Check Row 12: real GGUF `ContextBudgetGate` (reserve 8192, window 65536): 57,344 passes; 57,345 overflows."""
    gate = get_real_qwen38_gate()
    config = QWEN38_27B_PROFILE.to_model_config(seed=42)
    assert config.num_ctx == 65_536
    assert config.num_predict == 8_192

    prompt_tmpl = load_orchestrator_prompt()
    fixed_dt = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)

    # Measure exact token deficit using the real GGUF tokenizer (`\p{N}` isolates every digit as 1 token!)
    probe_ws = WorkGraphState.start(
        thread_id="sess-probe",
        prompt="Проверка границы окна 0",
        received_at=fixed_dt,
        servers=(),
    )
    probe_res = gate.check_request(
        assemble_orchestrator_input(probe_ws, instruction=prompt_tmpl),
        config,
    )
    deficit = 57_344 - probe_res.input_tokens
    assert deficit > 0
    prompt_57344 = "Проверка границы окна " + "0" * (1 + deficit)
    prompt_57345 = "Проверка границы окна " + "0" * (2 + deficit)

    # Confirm exact token counts before running both sessions!
    check_ok = gate.check_request(
        assemble_orchestrator_input(
            WorkGraphState.start(
                thread_id="s-ok", prompt=prompt_57344, received_at=fixed_dt, servers=()
            ),
            instruction=prompt_tmpl,
        ),
        config,
    )
    check_ov = gate.check_request(
        assemble_orchestrator_input(
            WorkGraphState.start(
                thread_id="s-ov", prompt=prompt_57345, received_at=fixed_dt, servers=()
            ),
            instruction=prompt_tmpl,
        ),
        config,
    )
    assert check_ok.input_tokens == 57_344 and check_ok.allowed is True
    assert check_ov.input_tokens == 57_345 and check_ov.allowed is False

    engine, repo, journal = make_sqlite_env(tmp_path, "row12.sqlite")
    try:
        # --- Session A: 57,344 tokens -> reaches admission -> 1 POST -> valid answer-user ---
        client_ok = ScriptedAttemptClient(
            [tool_reply("answer-user", {"text": "Вход 57344 токена прошёл допуск."}, call_id="c-r12-ok")]
        )
        budgets_ok = SessionBudgetRegistry()
        deps_ok = WorkGraphDeps(
            turn_runner=TurnRunner(client_ok, gate, utc_now=step_utc_clock()),
            instruction=prompt_tmpl,
            budget_registry=budgets_ok,
            is_fixture=True,
            fixture_ref="row12-57344",
            utc_now=lambda: fixed_dt,
        )
        mgr_ok = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_ok)),
        )

        with client_ok.strict_queue():
            sid_ok = (
                await mgr_ok.create_session(CreateSessionRequest(command_id="c-open-ok", mode="work"))
            ).session_id
            snap_ok0 = await mgr_ok.get_snapshot(sid_ok)
            assert snap_ok0.pending is not None
            await mgr_ok.submit_input(
                sid_ok,
                SessionInputRequest(
                    command_id="c-p-ok",
                    input=PromptInput(kind="prompt", wait_id=snap_ok0.pending.id, text=prompt_57344),
                ),
            )
            await mgr_ok.wait_for_background_step(sid_ok)
            snap_ok1 = await mgr_ok.get_snapshot(sid_ok)

        budget_ok = budgets_ok.get(sid_ok)
        assert budget_ok is not None
        assert len(budget_ok.requests) == 1
        assert budget_ok.used == 1
        assert snap_ok1.closed is None
        started_ok = journal.list_events(scope_kind="session", scope_id=sid_ok, kind="model.started")
        assert len(started_ok) == 1
        assert started_ok[0].payload["input_tokens"] == 57_344

        # --- Session B: 57,345 tokens -> NotSent(context_overflow, 57345, 0), 0 admissions, 0 POSTs, internal_error ---
        client_ov = ScriptedAttemptClient([])  # MUST stay empty — zero POSTs permitted!
        budgets_ov = SessionBudgetRegistry()
        deps_ov = WorkGraphDeps(
            turn_runner=TurnRunner(client_ov, gate, utc_now=step_utc_clock()),
            instruction=prompt_tmpl,
            budget_registry=budgets_ov,
            is_fixture=True,
            fixture_ref="row12-57345",
            utc_now=lambda: fixed_dt,
        )
        mgr_ov = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_ov)),
        )

        with client_ov.strict_queue():
            sid_ov = (
                await mgr_ov.create_session(CreateSessionRequest(command_id="c-open-ov", mode="work"))
            ).session_id
            snap_ov0 = await mgr_ov.get_snapshot(sid_ov)
            assert snap_ov0.pending is not None
            await mgr_ov.submit_input(
                sid_ov,
                SessionInputRequest(
                    command_id="c-p-ov",
                    input=PromptInput(kind="prompt", wait_id=snap_ov0.pending.id, text=prompt_57345),
                ),
            )
            await mgr_ov.wait_for_background_step(sid_ov)
            snap_ov1 = await mgr_ov.get_snapshot(sid_ov)

        budget_ov = budgets_ov.get(sid_ov)
        assert budget_ov is not None
        assert len(budget_ov.requests) == 0  # Rejected BEFORE admission!
        assert budget_ov.used == 0
        assert snap_ov1.closed is not None and snap_ov1.closed.reason == "internal_error"

        preflights = journal.list_events(scope_kind="session", scope_id=sid_ov, kind="model.preflight")
        assert len(preflights) == 1
        assert preflights[0].payload["sent"] is False
        assert preflights[0].payload["reason"] == "context_overflow"
        assert preflights[0].payload["input_tokens"] == 57_345
        assert preflights[0].payload["attempts_sent"] == 0
        assert preflights[0].payload["reserve"] == 8_192
        assert preflights[0].payload["context_limit"] == 65_536
        assert journal.list_events(scope_kind="session", scope_id=sid_ov, kind="model.started") == []
        assert journal.list_events(scope_kind="session", scope_id=sid_ov, kind="model.finished") == []
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("exc_to_raise", "expected_step"),
    [
        (TokenizationError("GGUF counter exploded", step="tokenize", input_tokens=None), "tokenize"),
        (RuntimeError("unexpected tokenizer crash"), "context_count"),
    ],
)
async def test_row13_counter_exception_before_admission_records_system_error_null_tokens(
    tmp_path: Path,
    exc_to_raise: Exception,
    expected_step: str,
) -> None:
    """Check Row 13: counter exception before admission -> `system.error` with step, `input_tokens=NULL`, 0 POST, `internal_error`."""
    engine, repo, journal = make_sqlite_env(tmp_path, f"row13_{expected_step}.sqlite")
    try:

        class FailingContextGate:
            def check_prepared(
                self,
                prepared: Any,
                *,
                num_ctx: int | None = None,
                num_predict: int | None = None,
            ) -> Any:
                _ = (prepared, num_ctx, num_predict)
                raise exc_to_raise

        client = ScriptedAttemptClient([])  # Zero POSTs allowed!
        budgets = SessionBudgetRegistry()
        clock = step_utc_clock()
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, FailingContextGate(), utc_now=clock),
            budget_registry=budgets,
            is_fixture=True,
            fixture_ref="row13-counter-crash",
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
                    input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Проверь сервер"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap1 = await mgr.get_snapshot(sid)

        # Zero admissions, zero POSTs, zero model events
        budget = budgets.get(sid)
        assert budget is not None
        assert len(budget.requests) == 0
        assert budget.used == 0
        assert journal.list_events(scope_kind="session", scope_id=sid, kind="model.preflight") == []
        assert journal.list_events(scope_kind="session", scope_id=sid, kind="model.started") == []
        assert journal.list_events(scope_kind="session", scope_id=sid, kind="model.finished") == []
        assert read_dispatch_validations(engine, sid) == []

        # Journal has system.error with step and input_tokens=None (NULL), session closed with internal_error
        sys_errors = journal.list_events(scope_kind="session", scope_id=sid, kind="system.error")
        assert len(sys_errors) == 1
        assert sys_errors[0].payload["step"] == expected_step
        assert sys_errors[0].payload["context"]["input_tokens"] is None

        assert snap1.closed is not None and snap1.closed.reason == "internal_error"
        assert any(
            ev.data.kind == "message"
            and ev.data.speaker == "system"
            and ev.data.text == INTERNAL_ERROR_USER_MESSAGE
            for ev in snap1.events
        )
    finally:
        engine.dispose()


async def test_retry_loop_97_network_98_invalid_99_corrected_100_model_limit_and_sli_view(
    tmp_path: Path,
) -> None:
    """`retry-loop.md` L95 + U02 `SLI_SQL_QUERY`: #98 network -> #99 invalid -> #100 valid not executed -> `model_limit`."""
    import json

    from sqlalchemy import text as sql_text

    from stackhand.app.journal import SLI_SQL_QUERY, VALID_CLOSE_REASONS

    engine, repo, journal = make_sqlite_env(tmp_path, "retry97_sli.sqlite")
    try:
        client = ScriptedAttemptClient(
            [
                # #98 (call 1, attempt 1): network error
                failure_outcome("network"),
                # #99 (call 1, attempt 2): invalid schema (integer for text)
                tool_reply("answer-user", {"text": 42}, call_id="c-99-bad"),
                # #100 (call 2, attempt 1, NEW model_call_id + diagnostic): corrected valid reply -> NOT executed -> model_limit
                tool_reply("answer-user", {"text": "Исправленный ответ на №100."}, call_id="c-100-fixed"),
            ]
        )
        budgets = SessionBudgetRegistry()
        clock = step_utc_clock()
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            budget_registry=budgets,
            # Mark non-fixture specifically in this SLI view check to verify `ev` JOIN & `SLI_SQL_QUERY`!
            is_fixture=False,
            utc_now=clock,
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
        )

        with client.strict_queue():
            sid = (
                await mgr.create_session(CreateSessionRequest(command_id="c-open", mode="work"))
            ).session_id
            budget = SessionCallBudget.for_mode("work", used=97)
            budgets.register(sid, budget)

            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-p1",
                    input=PromptInput(kind="prompt", wait_id=snap0.pending.id, text="Сколько серверов?"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap1 = await mgr.get_snapshot(sid)

        assert budget.used == 100
        assert snap1.closed is not None and snap1.closed.reason == "model_limit"
        assert [ev for ev in snap1.events if ev.data.kind == "message" and ev.data.speaker == "assistant"] == []

        started = journal.list_events(scope_kind="session", scope_id=sid, kind="model.started")
        assert len(started) == 3
        assert started[0].model_call_id == started[1].model_call_id
        assert [e.attempt_no for e in started[:2]] == [1, 2]
        assert started[2].model_call_id != started[0].model_call_id
        assert started[2].attempt_no == 1
        assert "Предыдущий ход отклонён. Действие не исполнено." in str(
            client.recorded_attempts[2].model_input.messages[0].content
        )

        # Verify U02 `SLI_SQL_QUERY` over `ev` view computes non-NULL exact valid_pct (1 invalid + 1 valid = 50.0%)!
        with engine.connect() as conn:
            row = conn.execute(
                sql_text(SLI_SQL_QUERY),
                {
                    "env": "client",
                    "from_utc": "2026-01-01T00:00:00.000000Z",
                    "to_utc": "2030-01-01T00:00:00.000000Z",
                    "close_reasons": json.dumps(sorted(VALID_CLOSE_REASONS)),
                },
            ).mappings().one()
        assert row["valid_pct"] == pytest.approx(50.0)
        assert row["completed_pct"] == pytest.approx(100.0)
        assert row["dislikes"] == 0
    finally:
        engine.dispose()


async def test_ten_consecutive_quota_refusals_close_with_tool_limit(tmp_path: Path) -> None:
    """10 consecutive valid quota refusals inside `StateGraph` loop -> `tool_limit` without 11th call."""
    from langgraph.checkpoint.memory import InMemorySaver

    from stackhand.agents import compile_work_graph, work_state_to_dict

    ws = WorkGraphState.start(
        thread_id="sess-tool-limit",
        prompt="Проверь серверы",
        received_at="2026-10-27T10:00:00Z",
        servers=(),
    )
    ws.quotas.final_reply_remaining = 0
    ws.quotas.delivered_final_replies = 2

    client = ScriptedAttemptClient(
        [
            tool_reply("answer-user", {"text": f"Попытка #{i}"}, call_id=f"c-ql-{i}")
            for i in range(1, 11)
        ]
    )
    app = compile_work_graph(
        WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=step_utc_clock()),
            is_fixture=True,
            fixture_ref="tool-limit-10",
        ),
        checkpointer=InMemorySaver(),
    )

    with client.strict_queue():
        out = await app.ainvoke(
            {"session_id": "sess-tool-limit", "work_state": work_state_to_dict(ws)},
            config={"configurable": {"thread_id": "sess-tool-limit"}},
        )

    assert out["close_reason"] == "tool_limit"
    assert len(client.recorded_attempts) == 10


async def test_scripted_attempt_client_strict_queue_fails_on_extra_or_unused() -> None:
    """Self-test ensuring `ScriptedAttemptClient` catches both extra calls and unconsumed steps."""
    from langchain_core.messages import HumanMessage

    from stackhand.inference import ModelInput

    unused_client = ScriptedAttemptClient([text_reply("unused")])
    with pytest.raises(AssertionError, match="NOT fully consumed"), unused_client.strict_queue():
        pass

    empty_client = ScriptedAttemptClient([])
    with pytest.raises(AssertionError, match="Unexpected extra physical model attempt"):
        await empty_client.attempt(ModelInput(messages=(HumanMessage(content="ping"),)))


def test_session_budget_registry_clear_empty_and_idempotent() -> None:
    """Wave A-11: `SessionBudgetRegistry.clear()` is safe on an empty registry and idempotent."""
    registry = SessionBudgetRegistry()
    assert registry.all_budgets() == {}

    # Safe on empty registry and returns None
    registry.clear()
    assert registry.all_budgets() == {}

    # Repeated clear() after populating is idempotent
    registry.get_or_create("sess-work-idem", "work", initial_used=12)
    registry.get_or_create("sess-add-idem", "add", initial_used=34)
    assert set(registry.all_budgets()) == {"sess-work-idem", "sess-add-idem"}

    registry.clear()
    assert registry.all_budgets() == {}
    assert registry.get("sess-work-idem") is None
    assert registry.get("sess-add-idem") is None

    # Second clear() on already-cleared registry is a clean no-op
    registry.clear()
    assert registry.all_budgets() == {}
    assert registry.get("sess-work-idem") is None
    assert registry.get("sess-add-idem") is None


async def test_session_budget_registry_clear_resets_work_and_add_budgets_for_reused_session_ids() -> (
    None
):
    """Wave A-11: `clear()` purges spent/exhausted/stopped `work` & `add` budgets so reused IDs start at 0."""
    registry = SessionBudgetRegistry()

    # Populate work (exhausted at 100/100 via real commit), stopped work, and add (exhausted at 400/400)
    work_old = registry.get_or_create("sess-work-1", "work", initial_used=99)
    work_permit = await work_old.request_attempt(
        AdmissionRequest(
            session_id="sess-work-1",
            role="orchestrator",
            turn_id="t-w1",
            model_call_id="mc-w1",
            attempt_no=1,
            input_tokens=128,
        )
    )
    assert work_permit is not None
    work_permit.commit()
    assert work_old.used == 100
    assert work_old.remaining == 0
    assert (
        await work_old.request_attempt(
            AdmissionRequest(
                session_id="sess-work-1",
                role="orchestrator",
                turn_id="t-w2",
                model_call_id="mc-w2",
                attempt_no=1,
                input_tokens=128,
            )
        )
        is None
    )

    stopped_old = registry.get_or_create("sess-work-stopped", "work", initial_used=5)
    registry.stop("sess-work-stopped")
    assert stopped_old.is_stopped is True
    with pytest.raises(asyncio.CancelledError):
        await stopped_old.request_attempt(
            AdmissionRequest(
                session_id="sess-work-stopped",
                role="orchestrator",
                turn_id="t-ws1",
                model_call_id="mc-ws1",
                attempt_no=1,
                input_tokens=64,
            )
        )

    add_old = registry.get_or_create("sess-add-1", "add", initial_used=399)
    add_permit = await add_old.request_attempt(
        AdmissionRequest(
            session_id="sess-add-1",
            role="inspector",
            turn_id="t-a1",
            model_call_id="mc-a1",
            attempt_no=1,
            input_tokens=256,
        )
    )
    assert add_permit is not None
    add_permit.commit()
    assert add_old.used == 400
    assert add_old.remaining == 0
    assert (
        await add_old.request_attempt(
            AdmissionRequest(
                session_id="sess-add-1",
                role="curator",
                turn_id="t-a2",
                model_call_id="mc-a2",
                attempt_no=1,
                input_tokens=256,
            )
        )
        is None
    )

    # Snapshot taken prior to clear() remains isolated (shallow copy contract)
    snapshot_before = registry.all_budgets()
    assert set(snapshot_before) == {"sess-work-1", "sess-work-stopped", "sess-add-1"}

    # Public reset contract for eval sandbox
    registry.clear()

    assert registry.all_budgets() == {}
    assert registry.get("sess-work-1") is None
    assert registry.get("sess-work-stopped") is None
    assert registry.get("sess-add-1") is None
    assert set(snapshot_before) == {"sess-work-1", "sess-work-stopped", "sess-add-1"}

    # Re-creating the EXACT SAME session_ids yields fresh zeroed budgets with full capacity
    work_fresh = registry.get_or_create("sess-work-1", "work")
    assert work_fresh is not work_old
    assert work_fresh.limit == 100
    assert work_fresh.used == 0
    assert work_fresh.reserved == 0
    assert work_fresh.remaining == 100
    assert work_fresh.is_stopped is False
    assert work_fresh.requests == ()
    assert work_fresh.committed_requests == ()

    # Reusing a previously stopped session_id also starts clean and unstopped
    stopped_fresh = registry.get_or_create("sess-work-stopped", "work")
    assert stopped_fresh is not stopped_old
    assert stopped_fresh.limit == 100
    assert stopped_fresh.used == 0
    assert stopped_fresh.reserved == 0
    assert stopped_fresh.remaining == 100
    assert stopped_fresh.is_stopped is False

    # Reusing add session_id yields fresh 400-call budget with zero counters
    add_fresh = registry.get_or_create("sess-add-1", "add")
    assert add_fresh is not add_old
    assert add_fresh.limit == 400
    assert add_fresh.used == 0
    assert add_fresh.reserved == 0
    assert add_fresh.remaining == 400
    assert add_fresh.is_stopped is False
    assert add_fresh.requests == ()
    assert add_fresh.committed_requests == ()

    # Fresh budgets actually admit and commit new sends from 0 -> 1
    fresh_work_permit = await work_fresh.request_attempt(
        AdmissionRequest(
            session_id="sess-work-1",
            role="orchestrator",
            turn_id="t-w-fresh",
            model_call_id="mc-w-fresh",
            attempt_no=1,
            input_tokens=128,
        )
    )
    assert fresh_work_permit is not None
    fresh_work_permit.commit()
    assert work_fresh.used == 1
    assert work_fresh.remaining == 99

    fresh_add_permit = await add_fresh.request_attempt(
        AdmissionRequest(
            session_id="sess-add-1",
            role="inspector",
            turn_id="t-a-fresh",
            model_call_id="mc-a-fresh",
            attempt_no=1,
            input_tokens=256,
        )
    )
    assert fresh_add_permit is not None
    fresh_add_permit.commit()
    assert add_fresh.used == 1
    assert add_fresh.remaining == 399

    # Cross-mode reuse of a cleared session_id gets the new mode's ceiling with zero spend
    registry.clear()
    reused_as_add = registry.get_or_create("sess-work-1", "add")
    assert reused_as_add.limit == 400
    assert reused_as_add.used == 0
    assert reused_as_add.remaining == 400


