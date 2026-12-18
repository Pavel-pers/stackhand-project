"""Phase I-3 acceptance tests: logical turn (`run_turn`), A06 admission, retry, Stop & U02 journal.

Covers ALL 7 invariants and ALL 10 acceptance rows of `docs/plans/I/I-3-turn.md` locally
via `httpx.MockTransport`, controlled clocks, real I-2 `ContextBudgetGate`, in-memory
observers, real SQLite `stackhand.app.journal.JournalStore`, and Group A context builders.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from sqlalchemy import text

from pytests.inference.fixtures import (
    DIAGNOSTIC_D2,
    SSH_KEY_MARKER,
    WireRecorder,
    curator_input,
    inspector_input,
    local_agent_input,
    ollama_envelope,
    orchestrator_input,
    two_rejected_delegates_input,
)
from stackhand.agents import (
    InstructionTemplate,
    RejectedAttemptEvent,
    WorkGraphState,
    assemble_orchestrator_input,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import (
    SLI_SQL_QUERY,
    VALID_CLOSE_REASONS,
    JournalStore,
    SecretLeakageError,
)
from stackhand.inference import (
    ADD_SESSION_CALL_LIMIT,
    DEFAULT_ATTEMPT_TIMEOUT_S,
    QWEN38_27B_PROFILE,
    RAW_TOOL_CALLS_KEY,
    REASONING_CONTENT_KEY,
    WORK_SESSION_CALL_LIMIT,
    AdmissionPermit,
    AdmissionRequest,
    AttemptClient,
    AttemptOutcome,
    ContextBudgetGate,
    Failure,
    InferencePreflightError,
    InMemoryTurnObserver,
    JournalStoreTurnObserver,
    ModelConfig,
    ModelFinishedRecord,
    ModelInput,
    ModelPreflightRecord,
    ModelStartedRecord,
    NotSent,
    OllamaAttempt,
    PreparedRequest,
    Reply,
    RequestPreparationError,
    RequestRenderError,
    RunBuildIdentity,
    SessionCallBudget,
    TokenizationError,
    TurnContext,
    TurnObserver,
    TurnRunner,
    build_exact_token_control_input,
    hash_prompt_instruction,
    normalize_journal_role,
    prepare_request,
    run_turn,
)

STATIC_ORCH_INSTRUCTION = "Инструкция роли оркестратора Stackhand v1."
STATIC_ORCH_PROMPT_HASH = hash_prompt_instruction(STATIC_ORCH_INSTRUCTION)
TEST_MODEL_TAG = QWEN38_27B_PROFILE.model_tag
TEST_CONFIG = QWEN38_27B_PROFILE.to_model_config(seed=42)


@pytest.fixture(scope="module")
def gate_qwen38() -> ContextBudgetGate:
    """Shared verified Qwen3.8 GGUF ContextBudgetGate (loads metadata once per module)."""
    return ContextBudgetGate(QWEN38_27B_PROFILE)


@pytest.fixture(scope="module")
def boundary_inputs(gate_qwen38: ContextBudgetGate) -> tuple[ModelInput, ModelInput]:
    """Deterministic exact 57344-token and 57345-token inputs built once per module."""
    ok_input, ok_res = build_exact_token_control_input(gate_qwen38, TEST_CONFIG, 57344)
    overflow_input, overflow_res = build_exact_token_control_input(gate_qwen38, TEST_CONFIG, 57345)
    assert ok_res.input_tokens == 57344
    assert overflow_res.input_tokens == 57345
    return ok_input, overflow_input


class _FanoutObserver:
    """Forwards every U02 observation record to multiple `TurnObserver` sinks."""

    def __init__(self, *observers: TurnObserver) -> None:
        self._observers = observers

    def on_preflight(self, record: ModelPreflightRecord) -> None:
        for obs in self._observers:
            obs.on_preflight(record)

    def on_started(self, record: ModelStartedRecord) -> None:
        for obs in self._observers:
            obs.on_started(record)

    def on_finished(self, record: ModelFinishedRecord) -> None:
        for obs in self._observers:
            obs.on_finished(record)


def _step_utc_clock(start: datetime | None = None) -> Any:
    current = start or datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
    step = 0

    def _now() -> datetime:
        nonlocal step
        ts = current + timedelta(seconds=step)
        step += 1
        return ts

    return _now


def _step_ns_clock(ticks: list[int]) -> Any:
    it: Iterator[int] = iter(ticks)
    return lambda: next(it)


# ===========================================================================
# Acceptance Row 1: Окно (57344 -> 1 POST, 57345 -> NotSent, counter error)
# ===========================================================================


async def test_row01_window_57344_57345_and_preflight_errors_before_admission(
    gate_qwen38: ContextBudgetGate,
    boundary_inputs: tuple[ModelInput, ModelInput],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Row 1 (Окно) & Invariant 1: 57344 passes, 57345 refuses pre-admission, errors raise with step."""
    ok_input, overflow_input = boundary_inputs
    wire = WireRecorder(
        ollama_envelope(
            tool_calls=[{"id": "c-57344", "function": {"name": "answer", "arguments": {"text": "ok"}}}],
            thinking="T-57344",
        )
    )
    budget = SessionCallBudget.for_mode("work")
    mem_obs = InMemoryTurnObserver()

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'row01.sqlite'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("sess-win", mode="work", ts="2026-10-27T09:59:00Z")
    journal_obs = JournalStoreTurnObserver(store)
    obs = _FanoutObserver(mem_obs, journal_obs)

    build = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE,
        TEST_CONFIG,
        runtime_tag_digest="sha256:row01-digest",
    )

    try:
        async with OllamaAttempt(TEST_CONFIG, transport=wire.transport()) as attempt_client:
            runner = TurnRunner(
                attempt_client,
                gate_qwen38,
                build_identity=build,
                admission=budget,
                observer=obs,
                utc_now=_step_utc_clock(),
            )

            # 1) Exact 57344 tokens -> admitted, 1 POST, Reply.
            ctx_ok = TurnContext(
                session_id="sess-win",
                role="local_agent",
                turn_id="t-57344",
                model_call_id="mc-57344",
                prompt_hash=STATIC_ORCH_PROMPT_HASH,
                env="eval",
            )
            res_ok = await runner.run_turn(ok_input, context=ctx_ok)
            assert isinstance(res_ok, Reply)
            assert len(wire.requests) == 1
            assert budget.used == 1
            assert len(budget.requests) == 1
            assert len(mem_obs.preflights) == 0
            assert len(mem_obs.started) == 1 and mem_obs.started[0].input_tokens == 57344
            assert len(mem_obs.finished) == 1 and mem_obs.finished[0].status == "ok"

            # 2) Exact 57345 tokens -> NotSent("context_overflow", 57345, 0), 0 admissions, 0 POSTs.
            ctx_over = TurnContext(
                session_id="sess-win",
                role="local_agent",
                turn_id="t-57345",
                model_call_id="mc-57345",
                prompt_hash=STATIC_ORCH_PROMPT_HASH,
                env="eval",
            )
            res_over = await runner.run_turn(overflow_input, context=ctx_over)
            assert res_over == NotSent(reason="context_overflow", input_tokens=57345, attempts_sent=0)
            assert len(wire.requests) == 1  # No new POST!
            assert budget.used == 1
            assert len(budget.requests) == 1  # Admission was NOT even requested!
            assert len(mem_obs.preflights) == 1
            pf = mem_obs.preflights[0]
            assert pf.sent is False
            assert pf.reason == "context_overflow"
            assert pf.input_tokens == 57345
            assert pf.attempts_sent == 0
            assert pf.model_call_id == "mc-57345"
            assert pf.reserve == 8192
            assert pf.context_limit == 65536
            assert len(mem_obs.started) == 1
            assert len(mem_obs.finished) == 1

            # Verify SQLite JournalStore persisted model.preflight(sent=false) and bridged local_agent->local.
            stored_pf = store.list_events(
                scope_kind="session", scope_id="sess-win", kind="model.preflight"
            )
            assert len(stored_pf) == 1
            assert stored_pf[0].role == "local"
            assert stored_pf[0].model_call_id == "mc-57345"
            assert stored_pf[0].attempt_no is None
            assert stored_pf[0].payload["sent"] is False
            assert stored_pf[0].payload["reason"] == "context_overflow"
            assert stored_pf[0].payload["input_tokens"] == 57345
            assert stored_pf[0].payload["attempts_sent"] == 0

            # 3) Local `prepare` error -> raises RequestPreparationError(step="prepare", input_tokens=None).
            with pytest.raises(RequestPreparationError) as prep_exc:
                await runner.run_turn(
                    ModelInput(messages=()),
                    context=TurnContext(session_id="sess-win", role="orchestrator", turn_id="t-prep"),
                )
            assert isinstance(prep_exc.value, InferencePreflightError)
            assert prep_exc.value.step == "prepare"
            assert prep_exc.value.input_tokens is None
            assert len(budget.requests) == 1
            assert len(wire.requests) == 1
            assert len(mem_obs.events) == 3  # unchanged (started, finished, preflight)

            # 4) Local `render` error -> raises RequestRenderError(step="render", input_tokens=None).
            def _fail_render(*_args: Any, **_kwargs: Any) -> str:
                raise RequestRenderError("simulated render failure")

            with monkeypatch.context() as mp:
                mp.setattr("stackhand.inference.context.render_prepared_request", _fail_render)
                with pytest.raises(RequestRenderError) as render_exc:
                    await runner.run_turn(
                        orchestrator_input(),
                        context=TurnContext(session_id="sess-win", role="orchestrator", turn_id="t-render"),
                    )
            assert isinstance(render_exc.value, InferencePreflightError)
            assert render_exc.value.step == "render"
            assert render_exc.value.input_tokens is None
            assert len(budget.requests) == 1
            assert len(wire.requests) == 1
            assert len(mem_obs.events) == 3

            # 5) Local `tokenize` counter error -> raises TokenizationError(step="tokenize", input_tokens=None).
            def _fail_encode(_text: str, *, add_special_tokens: bool = False) -> Any:
                raise RuntimeError("simulated GGUF counter crash")

            with monkeypatch.context() as mp:
                mp.setattr(gate_qwen38.tokenizer._tokenizer, "encode", _fail_encode)
                with pytest.raises(TokenizationError) as tok_exc:
                    await runner.run_turn(
                        orchestrator_input(),
                        context=TurnContext(session_id="sess-win", role="orchestrator", turn_id="t-tok"),
                    )
            assert isinstance(tok_exc.value, InferencePreflightError)
            assert tok_exc.value.step == "tokenize"
            assert tok_exc.value.input_tokens is None
            assert len(budget.requests) == 1
            assert len(wire.requests) == 1
            assert len(mem_obs.events) == 3
    finally:
        engine.dispose()


# ===========================================================================
# Acceptance Row 2: Бюджет (immediate denial & retry denial at 100 / 400)
# ===========================================================================


@pytest.mark.parametrize(
    ("mode", "ceiling", "role_a", "role_b"),
    [
        ("work", WORK_SESSION_CALL_LIMIT, "orchestrator", "local_agent"),
        ("add", ADD_SESSION_CALL_LIMIT, "inspector", "curator"),
    ],
)
async def test_row02_budget_denial_initial_and_retry_at_work_100_and_add_400(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
    mode: Any,
    ceiling: int,
    role_a: Any,
    role_b: Any,
) -> None:
    """Row 2 (Бюджет) & Invariant 2: deny immediately (0) and deny retry at #100/#400 (1)."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / f'row02_{mode}.sqlite'}")
    create_schema(engine)
    store = JournalStore(engine, env="client")
    store.open_session(f"sess-imm-{mode}", mode=mode, ts="2026-10-27T10:00:00Z")
    store.open_session(f"sess-ret-{mode}", mode=mode, ts="2026-10-27T10:00:00Z")

    req_a = orchestrator_input() if mode == "work" else inspector_input()
    req_b = local_agent_input() if mode == "work" else curator_input()
    expected_tokens_a = gate_qwen38.check_request(req_a, TEST_CONFIG).input_tokens
    expected_tokens_b = gate_qwen38.check_request(req_b, TEST_CONFIG).input_tokens

    try:
        # Part A: Immediate denial when budget is already at ceiling (100/100 or 400/400).
        wire_imm = WireRecorder(ollama_envelope(content="must never be called"))
        budget_imm = SessionCallBudget.for_mode(mode, used=ceiling)
        mem_imm = InMemoryTurnObserver()
        obs_imm = _FanoutObserver(mem_imm, JournalStoreTurnObserver(store))

        async with OllamaAttempt(TEST_CONFIG, transport=wire_imm.transport()) as client_imm:
            runner_imm = TurnRunner(
                client_imm,
                gate_qwen38,
                admission=budget_imm,
                observer=obs_imm,
                utc_now=_step_utc_clock(),
            )
            outcome_imm = await runner_imm.run_turn(
                req_a,
                context=TurnContext(
                    session_id=f"sess-imm-{mode}",
                    role=role_a,
                    turn_id="t-imm",
                    model_call_id="mc-imm",
                ),
            )

        assert outcome_imm == NotSent(
            reason="model_call_limit",
            input_tokens=expected_tokens_a,
            attempts_sent=0,
        )
        assert len(wire_imm.requests) == 0
        assert budget_imm.used == ceiling
        assert len(mem_imm.events) == 1
        assert isinstance(mem_imm.events[0], ModelPreflightRecord)
        assert mem_imm.events[0].sent is False
        assert mem_imm.events[0].reason == "model_call_limit"
        assert mem_imm.events[0].attempts_sent == 0
        assert mem_imm.events[0].model_call_id == "mc-imm"
        assert store.list_events(
            scope_kind="session", scope_id=f"sess-imm-{mode}", kind="model.started"
        ) == []

        # Part B: Retry denial when attempt 1 consumes final permit (#100 or #400) and hits network error.
        wire_ret = WireRecorder(
            httpx.ConnectError("connection reset on final budget slot"),
            ollama_envelope(content="must never be sent"),
        )
        budget_ret = SessionCallBudget.for_mode(mode, used=ceiling - 1)
        mem_ret = InMemoryTurnObserver()
        obs_ret = _FanoutObserver(mem_ret, JournalStoreTurnObserver(store))

        async with OllamaAttempt(
            TEST_CONFIG,
            transport=wire_ret.transport(),
            clock_ns=_step_ns_clock([1_000_000, 9_500_000]),
        ) as client_ret:
            runner_ret = TurnRunner(
                client_ret,
                gate_qwen38,
                admission=budget_ret,
                observer=obs_ret,
                utc_now=_step_utc_clock(),
            )
            outcome_ret = await runner_ret.run_turn(
                req_b,
                context=TurnContext(
                    session_id=f"sess-ret-{mode}",
                    role=role_b,
                    turn_id="t-ret",
                    model_call_id="mc-ret",
                ),
            )

        assert outcome_ret == NotSent(
            reason="model_call_limit",
            input_tokens=expected_tokens_b,
            attempts_sent=1,
        )
        assert len(wire_ret.requests) == 1
        assert budget_ret.used == ceiling
        assert [r.attempt_no for r in budget_ret.requests] == [1, 2]
        assert [r.attempt_no for r in budget_ret.committed_requests] == [1]

        # Exact event sequence: started(1), finished(1, network), preflight(sent=False, attempts_sent=1).
        assert [e.kind for e in mem_ret.events] == [
            "model.started",
            "model.finished",
            "model.preflight",
        ]
        assert {e.model_call_id for e in mem_ret.events} == {"mc-ret"}
        started_1 = mem_ret.started[0]
        finished_1 = mem_ret.finished[0]
        preflight_2 = mem_ret.preflights[0]
        assert started_1.attempt_no == 1
        assert finished_1.attempt_no == 1
        assert finished_1.status == "network"
        assert finished_1.elapsed_ns == 8_500_000
        assert finished_1.output is None
        assert finished_1.thinking is None
        assert finished_1.format_valid is None
        assert preflight_2.sent is False
        assert preflight_2.reason == "model_call_limit"
        assert preflight_2.input_tokens == expected_tokens_b
        assert preflight_2.attempts_sent == 1

        # Verify SQLite kept attempt 1 error intact alongside retry preflight refusal.
        sql_events = store.list_events(scope_kind="session", scope_id=f"sess-ret-{mode}")
        model_events = [e for e in sql_events if e.kind.startswith("model.")]
        assert [e.kind for e in model_events] == [
            "model.started",
            "model.finished",
            "model.preflight",
        ]
        assert {e.model_call_id for e in model_events} == {"mc-ret"}
        assert model_events[1].payload["status"] == "network"
        assert model_events[2].attempt_no is None
        assert model_events[2].payload["sent"] is False
        assert model_events[2].payload["attempts_sent"] == 1
    finally:
        engine.dispose()


# ===========================================================================
# Acceptance Row 3: Повтор (network -> Reply & network -> network, no 3rd POST)
# ===========================================================================


async def test_row03_network_retry_to_reply_and_to_second_network_failure(
    gate_qwen38: ContextBudgetGate,
) -> None:
    """Row 3 (Повтор) & Invariant 4: 2 admissions, byte-identical POSTs, same ID, 0 third POST."""
    req = local_agent_input()

    # Case A: network failure -> text Reply on attempt 2.
    wire_a = WireRecorder(
        httpx.ReadError("connection reset by peer"),
        ollama_envelope(
            content="Обычный текст вместо нативного вызова.",
            thinking="T-retry-reply",
            usage={"prompt_eval_count": 512, "eval_count": 21, "total_duration": 42_000_000},
        ),
    )
    budget_a = SessionCallBudget.for_mode("work")
    obs_a = InMemoryTurnObserver()

    async with OllamaAttempt(
        TEST_CONFIG,
        transport=wire_a.transport(),
        clock_ns=_step_ns_clock([1_000_000, 11_000_000, 20_000_000, 55_000_000]),
    ) as client_a:
        runner_a = TurnRunner(client_a, gate_qwen38, admission=budget_a, observer=obs_a)
        outcome_a = await runner_a.run_turn(
            req,
            context=TurnContext(
                session_id="sess-retry-a",
                role="local_agent",
                turn_id="t-1",
                model_call_id="mc-retry-ok",
            ),
        )

    assert isinstance(outcome_a, Reply)
    assert outcome_a.message.content == "Обычный текст вместо нативного вызова."
    assert outcome_a.message.additional_kwargs[REASONING_CONTENT_KEY] == "T-retry-reply"
    assert outcome_a.elapsed_ns == 35_000_000  # Strictly attempt 2's duration!
    assert len(wire_a.requests) == 2
    assert wire_a.requests[0].body == wire_a.requests[1].body  # Byte-for-byte identical!
    assert budget_a.used == 2
    assert [r.attempt_no for r in budget_a.committed_requests] == [1, 2]
    assert [e.kind for e in obs_a.events] == [
        "model.started",
        "model.finished",
        "model.started",
        "model.finished",
    ]
    assert {e.model_call_id for e in obs_a.events} == {"mc-retry-ok"}
    assert [e.attempt_no for e in obs_a.started] == [1, 2]
    assert [e.attempt_no for e in obs_a.finished] == [1, 2]
    assert obs_a.started[0].sent_http_json == obs_a.started[1].sent_http_json
    assert obs_a.started[0].request_body_sha256 == obs_a.started[1].request_body_sha256
    assert obs_a.finished[0].status == "network"
    assert obs_a.finished[0].elapsed_ns == 10_000_000
    assert obs_a.finished[0].output is None
    assert obs_a.finished[0].prompt_eval_count is None
    assert obs_a.finished[0].format_valid is None
    assert obs_a.finished[1].status == "ok"
    assert obs_a.finished[1].elapsed_ns == 35_000_000
    assert obs_a.finished[1].output is not None
    assert obs_a.finished[1].output["content"] == "Обычный текст вместо нативного вызова."
    assert obs_a.finished[1].thinking == "T-retry-reply"
    assert obs_a.finished[1].prompt_eval_count == 512
    assert obs_a.finished[1].eval_count == 21
    assert obs_a.finished[1].format_valid is None

    # Case B: network failure -> second network failure (strictly 2 POSTs, ZERO 3rd POST).
    wire_b = WireRecorder(
        httpx.ConnectError("connect failed #1"),
        httpx.ReadError("read failed #2"),
        ollama_envelope(content="MUST NEVER BE REACHED"),
    )
    budget_b = SessionCallBudget.for_mode("work")
    obs_b = InMemoryTurnObserver()

    async with OllamaAttempt(
        TEST_CONFIG,
        transport=wire_b.transport(),
        clock_ns=_step_ns_clock([1_000_000, 6_000_000, 10_000_000, 22_000_000]),
    ) as client_b:
        runner_b = TurnRunner(client_b, gate_qwen38, admission=budget_b, observer=obs_b)
        outcome_b = await runner_b.run_turn(
            req,
            context=TurnContext(
                session_id="sess-retry-b",
                role="local_agent",
                turn_id="t-1",
                model_call_id="mc-retry-fail",
            ),
        )

    assert isinstance(outcome_b, Failure)
    assert outcome_b.kind == "network"
    assert outcome_b.status is None
    assert outcome_b.elapsed_ns == 12_000_000  # Attempt 2's elapsed_ns
    assert "read failed #2" in outcome_b.detail
    assert len(wire_b.requests) == 2  # NO 3rd POST!
    assert wire_b.requests[0].body == wire_b.requests[1].body
    assert budget_b.used == 2
    assert {e.model_call_id for e in obs_b.events} == {"mc-retry-fail"}
    assert [e.attempt_no for e in obs_b.finished] == [1, 2]
    assert [e.status for e in obs_b.finished] == ["network", "network"]


# ===========================================================================
# Acceptance Row 4: Исправление (model self-correction opens new model_call_id)
# ===========================================================================


async def test_row04_model_correction_with_diagnostic_opens_new_model_call_id(
    gate_qwen38: ContextBudgetGate,
) -> None:
    """Row 4 (Исправление) & Invariant 4: A's diagnostic triggers new logical call with attempt_no=1."""
    wire = WireRecorder(
        ollama_envelope(
            tool_calls=[
                {
                    "id": "bad-del-1",
                    "function": {"name": "delegate", "arguments": {"server-name": "web-01"}},
                }
            ],
            thinking="T-missing-prompt",
        ),
        ollama_envelope(
            tool_calls=[
                {
                    "id": "good-del-2",
                    "function": {
                        "name": "delegate",
                        "arguments": {"server-name": "web-01", "prompt": "Замерь CPU"},
                    },
                }
            ],
            thinking="T-fixed-delegate",
        ),
    )
    budget = SessionCallBudget.for_mode("work")
    obs = InMemoryTurnObserver()

    async with OllamaAttempt(TEST_CONFIG, transport=wire.transport()) as client:
        runner = TurnRunner(client, gate_qwen38, admission=budget, observer=obs)

        # Turn 1: initial call returns Reply with invalid arguments (missing `prompt`).
        ctx_1 = TurnContext(
            session_id="sess-fix",
            role="orchestrator",
            turn_id="t-1",
            prompt_hash=STATIC_ORCH_PROMPT_HASH,
        )
        r1 = await runner.run_turn(orchestrator_input(), context=ctx_1)
        assert isinstance(r1, Reply)
        assert r1.message.tool_calls[0]["args"] == {"server-name": "web-01"}

        # Turn 2: caller (A02/A03) assembles new ModelInput carrying diagnostic D2 -> new model_call_id.
        ctx_2 = TurnContext(
            session_id="sess-fix",
            role="orchestrator",
            turn_id="t-2",
            prompt_hash=STATIC_ORCH_PROMPT_HASH,
        )
        r2 = await runner.run_turn(two_rejected_delegates_input(), context=ctx_2)
        assert isinstance(r2, Reply)
        assert r2.message.tool_calls[0]["args"] == {
            "server-name": "web-01",
            "prompt": "Замерь CPU",
        }

    assert ctx_1.model_call_id != ctx_2.model_call_id
    assert len(wire.requests) == 2
    assert budget.used == 2
    assert [e.attempt_no for e in obs.started] == [1, 1]
    assert [e.model_call_id for e in obs.started] == [ctx_1.model_call_id, ctx_2.model_call_id]
    assert [e.attempt_no for e in obs.finished] == [1, 1]
    assert wire.requests[0].body != wire.requests[1].body

    # Diagnostic D2 is present in the new HTTP POST body and recorded sent_http_json, with 0 fake tools.
    post2_payload = wire.requests[1].json_payload
    assert post2_payload is not None
    assert DIAGNOSTIC_D2 in post2_payload["messages"][0]["content"]
    assert all(m["role"] != "tool" for m in post2_payload["messages"])
    assert DIAGNOSTIC_D2 in obs.started[1].sent_http_json["messages"][0]["content"]


# ===========================================================================
# Acceptance Row 5: Ошибки (HTTP 503, corrupted JSON 200, wrong arg type Reply)
# ===========================================================================


async def test_row05_non_retryable_errors_http_503_protocol_200_and_wrong_arg_type_reply(
    gate_qwen38: ContextBudgetGate,
) -> None:
    """Row 5 (Ошибки): HTTP 503, HTTP 307, corrupted JSON 200, wrong arg type -> 1 POST each, 0 retry."""
    wire = WireRecorder(
        httpx.Response(503, text="Service Unavailable"),
        httpx.Response(307, headers={"Location": "http://redirect.invalid/api/chat"}),
        httpx.Response(200, content=b"{not-valid-ollama-json"),
        ollama_envelope(
            tool_calls=[
                {
                    "id": "call-bad-type",
                    "function": {
                        "name": "host.load_profile",
                        "arguments": {
                            "resource": '["cpu"]',
                            "step": "hour",
                            "window": {
                                "start": "2026-10-27T00:00:00Z",
                                "end": "2026-10-28T00:00:00Z",
                            },
                        },
                    },
                }
            ],
            thinking="T-wrong-type",
        ),
    )
    budget = SessionCallBudget.for_mode("work")
    obs = InMemoryTurnObserver()
    req = local_agent_input()

    async with OllamaAttempt(TEST_CONFIG, transport=wire.transport()) as client:
        runner = TurnRunner(client, gate_qwen38, admission=budget, observer=obs)

        out_503 = await runner.run_turn(
            req,
            context=TurnContext(session_id="sess-err", role="local", turn_id="t-503", model_call_id="mc-503"),
        )
        out_307 = await runner.run_turn(
            req,
            context=TurnContext(session_id="sess-err", role="local", turn_id="t-307", model_call_id="mc-307"),
        )
        out_proto = await runner.run_turn(
            req,
            context=TurnContext(
                session_id="sess-err", role="local", turn_id="t-proto", model_call_id="mc-proto"
            ),
        )
        out_reply = await runner.run_turn(
            req,
            context=TurnContext(
                session_id="sess-err", role="local", turn_id="t-reply", model_call_id="mc-reply"
            ),
        )

    # Strictly 1 POST per call, ZERO transport retries and ZERO redirect following.
    assert len(wire.requests) == 4
    assert budget.used == 4
    assert [e.attempt_no for e in obs.finished] == [1, 1, 1, 1]

    # 1) HTTP 503
    assert isinstance(out_503, Failure)
    assert out_503.kind == "http"
    assert out_503.status == 503
    assert obs.finished[0].status == "http"
    assert obs.finished[0].http_status == 503
    assert obs.finished[0].output is None
    assert obs.finished[0].thinking is None
    assert obs.finished[0].format_valid is None

    # 2) HTTP 307 redirect not followed
    assert isinstance(out_307, Failure)
    assert out_307.kind == "http"
    assert out_307.status == 307
    assert obs.finished[1].status == "http"
    assert obs.finished[1].http_status == 307

    # 3) Corrupted JSON envelope at HTTP 200 -> Failure(protocol, status=200)
    assert isinstance(out_proto, Failure)
    assert out_proto.kind == "protocol"
    assert out_proto.status == 200
    assert obs.finished[2].status == "protocol"
    assert obs.finished[2].http_status == 200
    assert obs.finished[2].output is None
    assert obs.finished[2].thinking is None
    assert obs.finished[2].format_valid is None

    # 4) Parseable JSON with wrong argument type `'["cpu"]'` -> Reply with status="ok" & raw str intact!
    assert isinstance(out_reply, Reply)
    assert out_reply.http_status == 200
    assert out_reply.message.tool_calls[0]["args"]["resource"] == '["cpu"]'
    assert type(out_reply.message.tool_calls[0]["args"]["resource"]) is str
    fin_reply = obs.finished[3]
    assert fin_reply.status == "ok"
    assert fin_reply.http_status == 200  # O-02 02.6: actual HTTP status preserved on successful Reply.
    assert fin_reply.format_valid is None  # Determined downstream by A03!
    assert fin_reply.executed is None
    assert fin_reply.thinking == "T-wrong-type"
    assert fin_reply.output is not None
    raw_call_arg = fin_reply.output[RAW_TOOL_CALLS_KEY][0]["function"]["arguments"]["resource"]
    assert raw_call_arg == '["cpu"]'
    assert type(raw_call_arg) is str


# ===========================================================================
# Acceptance Row 6: Дедлайн (slot wait excluded; trickling stream hits timeout, 0 retry)
# ===========================================================================


async def test_row06_deadline_excludes_slot_wait_and_aborts_trickling_stream_without_retry(
    gate_qwen38: ContextBudgetGate,
) -> None:
    """Row 6 (Дедлайн) & Invariant 3: slot wait excluded from deadline & elapsed_ns; trickling aborts."""
    chunks_yielded = 0

    class TricklingStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            nonlocal chunks_yielded
            yield b'{"done":true,"message":{"role":"assistant","content":"'
            chunks_yielded += 1
            for _ in range(40):
                await asyncio.sleep(0.015)
                chunks_yielded += 1
                yield b"chunk"
            yield b'"}}'

    def trickling_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=TricklingStream())

    wire = WireRecorder(
        ollama_envelope(content="fast-after-slot-wait"),
        trickling_handler,
        ollama_envelope(content="MUST NEVER RETRY TIMEOUT"),
    )
    budget = SessionCallBudget.for_mode("work")
    obs = InMemoryTurnObserver()

    async with OllamaAttempt(
        TEST_CONFIG,
        timeout_s=0.08,
        http_timeout=httpx.Timeout(10.0),  # Per-read timeout is huge; only overall attempt deadline fires!
        transport=wire.transport(),
    ) as client:
        runner = TurnRunner(client, gate_qwen38, admission=budget, observer=obs)
        assert runner.slot is client.slot

        # Part A: Hold slot for 140ms (> 80ms timeout_s!), then release -> fast reply MUST succeed
        # and its elapsed_ns MUST exclude the 140ms slot wait!
        await runner.slot.acquire()
        task_fast = asyncio.create_task(
            runner.run_turn(
                orchestrator_input(),
                context=TurnContext(
                    session_id="sess-dl", role="orchestrator", turn_id="t-fast", model_call_id="mc-fast"
                ),
            )
        )
        await asyncio.sleep(0.14)
        assert len(wire.requests) == 0  # Still waiting for slot; no POST sent!
        assert budget.used == 0
        runner.slot.release()

        res_fast = await task_fast
        assert isinstance(res_fast, Reply)
        assert res_fast.message.content == "fast-after-slot-wait"
        assert res_fast.elapsed_ns < 75_000_000  # Strictly excludes 140ms slot wait!
        assert len(wire.requests) == 1

        # Part B: Hold slot for 120ms (> 80ms timeout_s!), then stream continuously trickling chunks.
        await runner.slot.acquire()
        task_trickle = asyncio.create_task(
            runner.run_turn(
                orchestrator_input(),
                context=TurnContext(
                    session_id="sess-dl",
                    role="orchestrator",
                    turn_id="t-trickle",
                    model_call_id="mc-trickle",
                ),
            )
        )
        await asyncio.sleep(0.12)
        assert len(wire.requests) == 1  # Still blocked on slot; deadline has NOT started!
        assert budget.used == 1
        runner.slot.release()

        res_timeout = await task_trickle

    assert isinstance(res_timeout, Failure)
    assert res_timeout.kind == "timeout"
    assert res_timeout.status is None
    assert chunks_yielded >= 2  # Stream actively delivered chunks before overall deadline cut it off.
    assert len(wire.requests) == 2  # Strictly 1 POST for trickling call; ZERO retry on timeout!
    assert budget.used == 2
    # Elapsed time reflects ~80ms overall deadline, NOT 120ms wait + 80ms = 200ms!
    assert 60_000_000 <= res_timeout.elapsed_ns < 150_000_000

    fin_timeout = obs.finished[1]
    assert fin_timeout.model_call_id == "mc-trickle"
    assert fin_timeout.attempt_no == 1
    assert fin_timeout.status == "timeout"
    assert fin_timeout.http_status is None
    assert fin_timeout.elapsed_ns == res_timeout.elapsed_ns
    assert fin_timeout.output is None
    assert fin_timeout.thinking is None
    assert fin_timeout.format_valid is None


# ===========================================================================
# Acceptance Row 7: Stop (waiting, after permit before POST, in-flight + SSE)
# ===========================================================================


async def test_row07_stop_before_slot_after_permit_before_post_and_in_flight(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """Row 7 (Stop) & Invariant 5: 0 spend pre-POST, 1 accounted cancel mid-POST, slot recovers."""
    post_started = asyncio.Event()
    never_finish = asyncio.Event()

    async def hanging_post(_request: httpx.Request) -> httpx.Response:
        post_started.set()
        await never_finish.wait()
        return httpx.Response(200, json=ollama_envelope(content="unreachable"))

    wire = WireRecorder(
        hanging_post,
        ollama_envelope(content="independent-call-ok", thinking="T-after-stop"),
    )

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'row07.sqlite'}")
    create_schema(engine)
    store = JournalStore(engine, env="client")
    store.open_session("sess-stop-inflight", mode="work", ts="2026-10-27T10:00:00Z")

    try:
        async with OllamaAttempt(TEST_CONFIG, transport=wire.transport()) as client:
            runner = TurnRunner(client, gate_qwen38, utc_now=_step_utc_clock())

            # --- (a1) Cancel while awaiting busy slot (at 99/100 used) ---
            budget_a1 = SessionCallBudget.for_mode("work", used=99)
            obs_a1 = InMemoryTurnObserver()
            await runner.slot.acquire()
            try:
                task_a1 = asyncio.create_task(
                    runner.run_turn(
                        orchestrator_input(),
                        context=TurnContext(
                            session_id="sess-stop-a1", role="orchestrator", turn_id="t-a1"
                        ),
                        admission=budget_a1,
                        observer=obs_a1,
                    )
                )
                await asyncio.sleep(0.02)
                task_a1.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task_a1
            finally:
                runner.slot.release()

            assert budget_a1.used == 99
            assert budget_a1.reserved == 0
            assert len(budget_a1.requests) == 0
            assert obs_a1.events == []
            assert len(wire.requests) == 0

            # --- (a2) Cancel while awaiting slow A06 admission ---
            admission_entered = asyncio.Event()
            admission_never = asyncio.Event()

            class BlockingAdmission:
                async def request_attempt(self, _req: AdmissionRequest) -> AdmissionPermit | None:
                    admission_entered.set()
                    await admission_never.wait()
                    return None

            obs_a2 = InMemoryTurnObserver()
            task_a2 = asyncio.create_task(
                runner.run_turn(
                    orchestrator_input(),
                    context=TurnContext(
                        session_id="sess-stop-a2", role="orchestrator", turn_id="t-a2"
                    ),
                    admission=BlockingAdmission(),
                    observer=obs_a2,
                )
            )
            await asyncio.wait_for(admission_entered.wait(), timeout=2.0)
            task_a2.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task_a2
            assert obs_a2.events == []
            assert len(wire.requests) == 0
            assert not runner.slot.locked()

            # --- (b1) Cancel via task.cancel() AFTER permission granted (99/100), BEFORE POST ---
            budget_b1 = SessionCallBudget.for_mode("work", used=99)
            permit_granted = asyncio.Event()

            class SpyGrantAdmission:
                async def request_attempt(self, req: AdmissionRequest) -> AdmissionPermit | None:
                    permit = await budget_b1.request_attempt(req)
                    permit_granted.set()
                    return permit

            obs_b1 = InMemoryTurnObserver()
            task_b1 = asyncio.create_task(
                runner.run_turn(
                    orchestrator_input(),
                    context=TurnContext(
                        session_id="sess-stop-b1", role="orchestrator", turn_id="t-b1"
                    ),
                    admission=SpyGrantAdmission(),
                    observer=obs_b1,
                )
            )
            await asyncio.wait_for(permit_granted.wait(), timeout=2.0)
            assert budget_b1.reserved == 1
            assert budget_b1.used == 99
            task_b1.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task_b1

            assert budget_b1.used == 99  # Zero spend!
            assert budget_b1.reserved == 0  # Reservation cleanly released!
            assert obs_b1.events == []  # Zero model.started / model.finished!
            assert len(wire.requests) == 0  # Zero POSTs!
            assert not runner.slot.locked()

            # --- (b2) Signal budget.stop() AFTER permission granted (99/100), BEFORE POST ---
            budget_b2 = SessionCallBudget.for_mode("work", used=99)

            async def stop_right_before_post(_attempt_no: int) -> None:
                assert budget_b2.reserved == 1
                assert budget_b2.used == 99
                budget_b2.stop()

            obs_b2 = InMemoryTurnObserver()
            runner_b2 = TurnRunner(
                client,
                gate_qwen38,
                before_post=stop_right_before_post,
                utc_now=_step_utc_clock(),
            )
            with pytest.raises(asyncio.CancelledError):
                await runner_b2.run_turn(
                    orchestrator_input(),
                    context=TurnContext(
                        session_id="sess-stop-b2", role="orchestrator", turn_id="t-b2"
                    ),
                    admission=budget_b2,
                    observer=obs_b2,
                )

            assert budget_b2.used == 99  # Zero spend!
            assert budget_b2.reserved == 0
            assert obs_b2.events == []
            assert len(wire.requests) == 0
            assert not runner.slot.locked()

            # --- (c) Cancel DURING in-flight POST exchange (99 -> 100 accounted) ---
            budget_c = SessionCallBudget.for_mode("work", used=99)
            mem_c = InMemoryTurnObserver()
            obs_c = _FanoutObserver(mem_c, JournalStoreTurnObserver(store))
            task_c = asyncio.create_task(
                runner.run_turn(
                    orchestrator_input(),
                    context=TurnContext(
                        session_id="sess-stop-inflight",
                        role="orchestrator",
                        turn_id="t-c",
                        model_call_id="mc-stop-c",
                    ),
                    admission=budget_c,
                    observer=obs_c,
                )
            )
            await asyncio.wait_for(post_started.wait(), timeout=2.0)
            assert budget_c.used == 100
            task_c.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task_c

            assert budget_c.used == 100  # 1 accounted attempt!
            assert budget_c.reserved == 0
            assert len(wire.requests) == 1  # Strictly 1 POST, ZERO retry!
            assert [e.kind for e in mem_c.events] == ["model.started", "model.finished"]
            fin_c = mem_c.finished[0]
            assert fin_c.model_call_id == "mc-stop-c"
            assert fin_c.attempt_no == 1
            assert fin_c.status == "cancelled"
            assert fin_c.elapsed_ns >= 0
            assert fin_c.output is None
            assert fin_c.thinking is None
            assert fin_c.prompt_eval_count is None
            assert fin_c.eval_count is None
            assert fin_c.total_duration is None
            assert fin_c.format_valid is None
            assert fin_c.http_status is None
            assert not runner.slot.locked()

            # Verify SQLite recorded model.started + model.finished(status="cancelled").
            sql_c = store.list_events(
                scope_kind="session", scope_id="sess-stop-inflight", kind="model.finished"
            )
            assert len(sql_c) == 1
            assert sql_c[0].payload["status"] == "cancelled"
            assert sql_c[0].payload["output"] is None
            assert sql_c[0].payload["format_valid"] is None

            # --- Follow-up: fresh independent call gets the released slot and completes cleanly ---
            budget_next = SessionCallBudget.for_mode("work")
            obs_next = InMemoryTurnObserver()
            res_next = await runner.run_turn(
                local_agent_input(),
                context=TurnContext(
                    session_id="sess-independent",
                    role="local",
                    turn_id="t-next",
                    model_call_id="mc-next",
                ),
                admission=budget_next,
                observer=obs_next,
            )
            assert isinstance(res_next, Reply)
            assert res_next.message.content == "independent-call-ok"
            assert budget_next.used == 1
            assert len(wire.requests) == 2
    finally:
        engine.dispose()


async def test_sse_disconnect_does_not_cancel_active_turn(
    gate_qwen38: ContextBudgetGate,
) -> None:
    """Invariant 5: disconnecting an SSE subscriber task does NOT cancel an active `run_turn`."""
    post_started = asyncio.Event()
    sse_disconnected = asyncio.Event()

    async def slow_reply(_request: httpx.Request) -> httpx.Response:
        post_started.set()
        await asyncio.wait_for(sse_disconnected.wait(), timeout=2.0)
        return httpx.Response(200, json=ollama_envelope(content="finished-despite-sse-drop"))

    async def simulated_sse_stream() -> None:
        try:
            await asyncio.Future()
        finally:
            sse_disconnected.set()

    wire = WireRecorder(slow_reply)
    budget = SessionCallBudget.for_mode("work")
    obs = InMemoryTurnObserver()

    async with OllamaAttempt(TEST_CONFIG, transport=wire.transport()) as client:
        runner = TurnRunner(client, gate_qwen38, admission=budget, observer=obs)
        sse_task = asyncio.create_task(simulated_sse_stream())
        turn_task = asyncio.create_task(
            runner.run_turn(
                orchestrator_input(),
                context=TurnContext(session_id="sess-sse", role="orchestrator", turn_id="t-sse"),
            )
        )
        await asyncio.wait_for(post_started.wait(), timeout=2.0)

        # Client closes browser / SSE stream drops — MUST NOT cancel `turn_task`!
        sse_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await sse_task

        outcome = await turn_task

    assert isinstance(outcome, Reply)
    assert outcome.message.content == "finished-despite-sse-drop"
    assert budget.used == 1
    assert obs.finished[0].status == "ok"


# ===========================================================================
# Acceptance Row 8: Последний POST (#100 work & #400 add preserve exact outcome)
# ===========================================================================


@pytest.mark.parametrize(
    ("mode", "ceiling", "terminal_tool", "role"),
    [
        ("work", WORK_SESSION_CALL_LIMIT, "answer-user", "orchestrator"),
        ("add", ADD_SESSION_CALL_LIMIT, "confirmation", "curator"),
    ],
)
async def test_row08_final_permitted_send_100_work_and_400_add_preserves_outcome(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
    mode: Any,
    ceiling: int,
    terminal_tool: str,
    role: Any,
) -> None:
    """Row 8 (Последний POST) & Invariant 7: #100/#400 preserves Reply, retry timeout, or 2nd network."""
    req = orchestrator_input() if mode == "work" else curator_input()
    tool_args: dict[str, Any] = (
        {"text": "Итоговый ответ."}
        if terminal_tool == "answer-user"
        else {
            "server-name": "web-02",
            "short-desc": "Витрина",
            "tags-short-desc": {"host": "Linux", "web": "Nginx"},
        }
    )

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / f'row08_{mode}.sqlite'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session(f"s-last-reply-{mode}", mode=mode, ts="2026-10-27T10:00:00Z")
    store.open_session(f"s-last-timeout-{mode}", mode=mode, ts="2026-10-27T10:00:00Z")
    store.open_session(f"s-last-net-{mode}", mode=mode, ts="2026-10-27T10:00:00Z")

    try:
        # (a) Final permitted send (#100 / #400) returns Reply -> preserved, 0 sends past ceiling.
        wire_a = WireRecorder(
            ollama_envelope(
                tool_calls=[
                    {"id": "final-call", "function": {"name": terminal_tool, "arguments": tool_args}}
                ],
                thinking="T-final-reply",
                usage={"prompt_eval_count": 300, "eval_count": 40},
            )
        )
        budget_a = SessionCallBudget.for_mode(mode, used=ceiling - 1)
        mem_a = InMemoryTurnObserver()
        obs_a = _FanoutObserver(mem_a, JournalStoreTurnObserver(store))
        async with OllamaAttempt(TEST_CONFIG, transport=wire_a.transport()) as client_a:
            runner_a = TurnRunner(
                client_a, gate_qwen38, admission=budget_a, observer=obs_a, utc_now=_step_utc_clock()
            )
            res_a = await runner_a.run_turn(
                req,
                context=TurnContext(
                    session_id=f"s-last-reply-{mode}",
                    role=role,
                    turn_id="t-last-reply",
                    model_call_id="mc-last-reply",
                    env="eval",
                ),
            )
            # Any subsequent call past #100 / #400 is refused with 0 POSTs.
            res_past = await runner_a.run_turn(
                req,
                context=TurnContext(
                    session_id=f"s-last-reply-{mode}",
                    role=role,
                    turn_id="t-past",
                    model_call_id="mc-past",
                    env="eval",
                ),
            )

        assert isinstance(res_a, Reply)
        assert res_a.message.tool_calls[0]["name"] == terminal_tool
        assert isinstance(res_past, NotSent) and res_past.reason == "model_call_limit"
        assert res_past.attempts_sent == 0
        assert budget_a.used == ceiling
        assert len(wire_a.requests) == 1
        assert mem_a.finished[0].status == "ok"
        assert mem_a.finished[0].format_valid is None  # A03 validates without executing!
        assert mem_a.finished[0].executed is None

        # (b) Starting at ceiling-2: attempt 1 network -> retry attempt 2 (#100/#400) timeout!
        wire_b = WireRecorder(
            httpx.ConnectError("net err before final retry"),
            httpx.ReadTimeout("timed out on final permitted retry"),
        )
        budget_b = SessionCallBudget.for_mode(mode, used=ceiling - 2)
        mem_b = InMemoryTurnObserver()
        obs_b = _FanoutObserver(mem_b, JournalStoreTurnObserver(store))
        async with OllamaAttempt(TEST_CONFIG, transport=wire_b.transport()) as client_b:
            runner_b = TurnRunner(
                client_b, gate_qwen38, admission=budget_b, observer=obs_b, utc_now=_step_utc_clock()
            )
            res_b = await runner_b.run_turn(
                req,
                context=TurnContext(
                    session_id=f"s-last-timeout-{mode}",
                    role=role,
                    turn_id="t-last-to",
                    model_call_id="mc-last-to",
                    env="eval",
                ),
            )

        assert isinstance(res_b, Failure)
        assert res_b.kind == "timeout"
        assert budget_b.used == ceiling
        assert len(wire_b.requests) == 2
        assert [e.status for e in mem_b.finished] == ["network", "timeout"]
        for fin in mem_b.finished:
            assert fin.output is None
            assert fin.thinking is None
            assert fin.prompt_eval_count is None
            assert fin.eval_count is None
            assert fin.total_duration is None
            assert fin.format_valid is None

        # (c) Starting at ceiling-2: attempt 1 network -> retry attempt 2 (#100/#400) second network!
        wire_c = WireRecorder(
            httpx.ConnectError("net err #1"),
            httpx.ReadError("net err #2 at ceiling"),
        )
        budget_c = SessionCallBudget.for_mode(mode, used=ceiling - 2)
        mem_c = InMemoryTurnObserver()
        obs_c = _FanoutObserver(mem_c, JournalStoreTurnObserver(store))
        async with OllamaAttempt(TEST_CONFIG, transport=wire_c.transport()) as client_c:
            runner_c = TurnRunner(
                client_c, gate_qwen38, admission=budget_c, observer=obs_c, utc_now=_step_utc_clock()
            )
            res_c = await runner_c.run_turn(
                req,
                context=TurnContext(
                    session_id=f"s-last-net-{mode}",
                    role=role,
                    turn_id="t-last-net",
                    model_call_id="mc-last-net",
                    env="eval",
                ),
            )

        assert isinstance(res_c, Failure)
        assert res_c.kind == "network"
        assert budget_c.used == ceiling
        assert len(wire_c.requests) == 2
        assert [e.status for e in mem_c.finished] == ["network", "network"]
        for fin in mem_c.finished:
            assert fin.output is None
            assert fin.thinking is None
            assert fin.prompt_eval_count is None
            assert fin.eval_count is None
            assert fin.format_valid is None

        sql_net_fin = store.list_events(
            scope_kind="session", scope_id=f"s-last-net-{mode}", kind="model.finished"
        )
        assert len(sql_net_fin) == 2
        assert all(ev.payload["output"] is None for ev in sql_net_fin)
        assert all(ev.payload["thinking"] is None for ev in sql_net_fin)
        assert all(ev.payload["format_valid"] is None for ev in sql_net_fin)
    finally:
        engine.dispose()


# ===========================================================================
# Acceptance Row 9: Метрики (full & partial usage in memory + real SQLite + SLI)
# ===========================================================================


async def test_row09_metrics_full_and_partial_usage_in_memory_and_real_sqlite_journal(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """Row 9 (Метрики) & Invariant 6: local vs server tokens, NULL gaps, ev view, SLI & secret guard."""
    req = local_agent_input()
    local_input_tokens = gate_qwen38.check_request(req, TEST_CONFIG).input_tokens
    # Deliberately choose server prompt_eval_count distinct from local input_tokens!
    server_prompt_full = local_input_tokens + 17
    server_prompt_partial = local_input_tokens + 29

    wire = WireRecorder(
        ollama_envelope(
            tool_calls=[{"id": "c-full", "function": {"name": "host.now_resources", "arguments": {}}}],
            thinking="T-full",
            usage={
                "prompt_eval_count": server_prompt_full,
                "eval_count": 64,
                "total_duration": 9_100_000_000,
                "load_duration": 200_000_000,
                "prompt_eval_duration": 3_800_000_000,
                "eval_duration": 5_100_000_000,
            },
        ),
        ollama_envelope(
            tool_calls=[{"id": "c-partial", "function": {"name": "host.now_resources", "arguments": {}}}],
            thinking="T-partial",
            usage={
                "prompt_eval_count": server_prompt_partial,
                "total_duration": 4_000_000_000,
            },
        ),
        ollama_envelope(
            content="Нет вызова тулзы.",
            thinking="T-absent",
        ),
    )

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'row09.sqlite'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("sess-metrics", mode="work", ts="2026-10-27T10:00:00Z")

    mem_obs = InMemoryTurnObserver()
    journal_obs = JournalStoreTurnObserver(store)
    obs = _FanoutObserver(mem_obs, journal_obs)
    budget = SessionCallBudget.for_mode("work")
    build = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE,
        TEST_CONFIG,
        runtime_tag_digest="sha256:metrics-digest",
    )

    try:
        async with OllamaAttempt(
            TEST_CONFIG,
            transport=wire.transport(),
            clock_ns=_step_ns_clock([1_000, 101_000, 2_000, 202_000, 3_000, 303_000]),
        ) as client:
            runner = TurnRunner(
                client,
                gate_qwen38,
                build_identity=build,
                admission=budget,
                observer=obs,
                utc_now=_step_utc_clock(datetime(2026, 10, 27, 10, 1, 0, tzinfo=UTC)),
            )

            r_full = await runner.run_turn(
                req,
                context=TurnContext(
                    session_id="sess-metrics",
                    role="local_agent",
                    turn_id="t-1",
                    model_call_id="mc-full",
                    prompt_hash=STATIC_ORCH_PROMPT_HASH,
                    run_id="run-1",
                    parent_call_id="del-1",
                    server_id="srv-1",
                    env="eval",
                    trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
                    span_id="00f067aa0ba902b7",
                ),
            )
            r_partial = await runner.run_turn(
                req,
                context=TurnContext(
                    session_id="sess-metrics",
                    role="local",
                    turn_id="t-2",
                    model_call_id="mc-partial",
                    prompt_hash=STATIC_ORCH_PROMPT_HASH,
                    run_id="run-1",
                    parent_call_id="del-1",
                    server_id="srv-1",
                    env="eval",
                ),
            )
            r_absent = await runner.run_turn(
                req,
                context=TurnContext(
                    session_id="sess-metrics",
                    role="local",
                    turn_id="t-3",
                    model_call_id="mc-absent",
                    prompt_hash=STATIC_ORCH_PROMPT_HASH,
                    run_id="run-1",
                    parent_call_id="del-1",
                    server_id="srv-1",
                    env="eval",
                ),
            )

        assert isinstance(r_full, Reply)
        assert isinstance(r_partial, Reply)
        assert isinstance(r_absent, Reply)

        # Partial & absent replies keep usage_metadata=None while full reply populates it.
        assert r_full.message.usage_metadata == {
            "input_tokens": server_prompt_full,
            "output_tokens": 64,
            "total_tokens": server_prompt_full + 64,
        }
        assert r_partial.message.usage_metadata is None
        assert r_absent.message.usage_metadata is None

        # Verify InMemoryTurnObserver separation of local input_tokens vs server counts & client vs engine ns.
        f_full, f_partial, f_absent = mem_obs.finished
        assert f_full.input_tokens == local_input_tokens
        assert f_full.prompt_eval_count == server_prompt_full
        assert f_full.eval_count == 64
        assert f_full.elapsed_ns == 100_000
        assert f_full.total_duration == 9_100_000_000
        assert f_full.load_duration == 200_000_000
        assert f_full.prompt_eval_duration == 3_800_000_000
        assert f_full.eval_duration == 5_100_000_000
        assert f_full.gpu_ns is None

        assert f_partial.input_tokens == local_input_tokens
        assert f_partial.prompt_eval_count == server_prompt_partial
        assert f_partial.eval_count is None
        assert f_partial.elapsed_ns == 200_000
        assert f_partial.total_duration == 4_000_000_000
        assert f_partial.load_duration is None
        assert f_partial.prompt_eval_duration is None
        assert f_partial.eval_duration is None
        assert f_partial.gpu_ns is None

        assert f_absent.input_tokens == local_input_tokens
        assert f_absent.prompt_eval_count is None
        assert f_absent.eval_count is None
        assert f_absent.elapsed_ns == 300_000
        assert f_absent.total_duration is None
        assert f_absent.load_duration is None
        assert f_absent.prompt_eval_duration is None
        assert f_absent.eval_duration is None

        # Verify exact SQLite persistence & correlation fields!
        sql_started = store.list_events(
            scope_kind="session", scope_id="sess-metrics", kind="model.started"
        )
        sql_finished = store.list_events(
            scope_kind="session", scope_id="sess-metrics", kind="model.finished"
        )
        assert len(sql_started) == 3 and len(sql_finished) == 3
        assert sql_started[0].role == "local"  # Normalized from "local_agent"!
        assert sql_started[0].run_id == "run-1"
        assert sql_started[0].parent_call_id == "del-1"
        assert sql_started[0].server_id == "srv-1"
        assert sql_started[0].trace_id == "4bf92f3577b34da6a3ce929d0e0e4736"
        assert sql_started[0].span_id == "00f067aa0ba902b7"
        assert sql_started[0].ts.endswith("Z") and len(sql_started[0].ts) == 27

        p_full, p_partial, p_absent = [ev.payload for ev in sql_finished]
        assert p_full["input_tokens"] == local_input_tokens
        assert p_full["prompt_eval_count"] == server_prompt_full
        assert p_full["eval_count"] == 64
        assert p_full["elapsed_ns"] == 100_000
        assert p_full["total_duration"] == 9_100_000_000
        assert p_full["format_valid"] is None

        assert p_partial["input_tokens"] == local_input_tokens
        assert p_partial["prompt_eval_count"] == server_prompt_partial
        assert p_partial["eval_count"] is None
        assert p_partial["total_duration"] == 4_000_000_000
        assert p_partial["load_duration"] is None
        assert p_partial["gpu_ns"] is None

        assert p_absent["prompt_eval_count"] is None
        assert p_absent["eval_count"] is None
        assert p_absent["total_duration"] is None
        assert p_absent["elapsed_ns"] == 300_000

        # Query `ev` view & `SLI_SQL_QUERY`: before A03 attaches validation, valid_pct is NULL (incomplete).
        sli_params = {
            "env": "eval",
            "from_utc": "2026-10-27T00:00:00.000000Z",
            "to_utc": "2026-10-28T00:00:00.000000Z",
            "close_reasons": json.dumps(sorted(VALID_CLOSE_REASONS)),
        }
        with engine.connect() as conn:
            sli_before = conn.execute(text(SLI_SQL_QUERY), sli_params).mappings().one()
        assert sli_before["valid_pct"] is None

        # After A03 records dispatch validations (2 valid, 1 invalid), `ev` view joins cleanly!
        store.record_dispatch_validation(
            scope_id="sess-metrics",
            model_call_id="mc-full",
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            ts="2026-10-27T10:02:00Z",
        )
        store.record_dispatch_validation(
            scope_id="sess-metrics",
            model_call_id="mc-partial",
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            ts="2026-10-27T10:02:01Z",
        )
        store.record_dispatch_validation(
            scope_id="sess-metrics",
            model_call_id="mc-absent",
            format_valid=False,
            fmt_json=False,
            fmt_schema=False,
            executed=False,
            ts="2026-10-27T10:02:02Z",
        )
        with engine.connect() as conn:
            sli_after = conn.execute(text(SLI_SQL_QUERY), sli_params).mappings().one()
        assert sli_after["valid_pct"] == pytest.approx(200.0 / 3.0)

        # Secret defense check: PEM private key injected into ModelInput is rejected by JournalStore!
        secret_input = ModelInput(
            messages=(SystemMessage("sys"), HumanMessage(f"Leaked: {SSH_KEY_MARKER}")),
            tools=(),
        )
        wire_secret = WireRecorder(ollama_envelope(content="should not run"))
        async with OllamaAttempt(TEST_CONFIG, transport=wire_secret.transport()) as client_s:
            runner_s = TurnRunner(
                client_s,
                gate_qwen38,
                admission=SessionCallBudget.for_mode("work"),
                observer=JournalStoreTurnObserver(store),
                utc_now=_step_utc_clock(datetime(2026, 10, 27, 10, 5, 0, tzinfo=UTC)),
            )
            with pytest.raises(SecretLeakageError):
                await runner_s.run_turn(
                    secret_input,
                    context=TurnContext(
                        session_id="sess-metrics",
                        role="orchestrator",
                        turn_id="t-secret",
                        model_call_id="mc-secret",
                        env="eval",
                    ),
                )
        # Slot was released despite SecretLeakageError, and secret was NOT written to SQLite!
        assert not client_s.slot.locked()
        all_rows = store.list_events(scope_kind="session", scope_id="sess-metrics")
        assert all(SSH_KEY_MARKER not in json.dumps(ev.payload) for ev in all_rows)
    finally:
        engine.dispose()


# ===========================================================================
# Acceptance Row 10: Сборка (2 digests under 1 tag; same prompt_hash across histories)
# ===========================================================================


async def test_row10_build_identity_two_digests_same_tag_and_prompt_hash_across_histories(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """Row 10 (Сборка): 2 digests under 1 tag are distinct; 2 histories keep identical prompt_hash."""
    build_a = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE,
        TEST_CONFIG,
        runtime_tag_digest="sha256:1111111111111111111111111111111111111111111111111111111111111111",
    )
    build_b = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE,
        TEST_CONFIG,
        runtime_tag_digest="sha256:2222222222222222222222222222222222222222222222222222222222222222",
    )

    # Same Ollama tag name, different installed tag digests -> distinct builds & hashes!
    assert build_a.model_tag == build_b.model_tag == TEST_MODEL_TAG
    assert build_a.runtime_tag_digest != build_b.runtime_tag_digest
    assert build_a.build_hash != build_b.build_hash
    assert build_a.model_hash != build_b.model_hash
    assert build_a.same_series_configuration(build_b) is False

    # Same build with a different repeat seed belongs to the SAME series configuration!
    build_a_repeat2 = build_a.with_seed(99)
    assert build_a.same_series_configuration(build_a_repeat2) is True
    assert build_a_repeat2.seed == 99

    # Changing generation parameters (e.g. temperature) breaks series configuration equivalence!
    drifted_config = ModelConfig(model=TEST_MODEL_TAG, seed=42, temperature=0.7)
    build_drifted = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE,
        drifted_config,
        runtime_tag_digest=build_a.runtime_tag_digest,
    )
    assert build_a.same_series_configuration(build_drifted) is False

    # Manifest dict exposes all fields required by E16 / inference-client.md.
    manifest_a = build_a.manifest_dict()
    assert manifest_a["model_tag"] == TEST_MODEL_TAG
    assert manifest_a["runtime_tag_digest"] == build_a.runtime_tag_digest
    assert manifest_a["gguf_sha256"] == QWEN38_27B_PROFILE.expected_gguf_sha256
    assert manifest_a["expected_gguf_sha256"] == QWEN38_27B_PROFILE.expected_gguf_sha256
    assert manifest_a["modelfile_sha256"] == QWEN38_27B_PROFILE.modelfile_sha256()
    assert manifest_a["ollama_version"] == "0.40.21"
    assert manifest_a["seed"] == 42
    assert manifest_a["parameters"]["num_ctx"] == 65536
    assert manifest_a["parameters"]["num_predict"] == 8192
    assert manifest_a["parameters"]["think"] == "low"
    assert manifest_a["model_hash"] == build_a.model_hash
    assert manifest_a["model_hash"] != build_b.manifest_dict()["model_hash"]

    # Build two genuinely different histories of the same role with unchanged static instruction
    # using real Group A `WorkGraphState`, `InstructionTemplate`, and `assemble_orchestrator_input`!
    prompt_hash = hash_prompt_instruction(STATIC_ORCH_INSTRUCTION)
    template = InstructionTemplate(
        role="orchestrator",
        text=STATIC_ORCH_INSTRUCTION,
        version_hash=prompt_hash,
    )
    state_1 = WorkGraphState.start(
        thread_id="th-1",
        prompt="Какая загрузка CPU сейчас?",
        received_at="2026-10-27T07:00:00Z",
        servers=[],
    )
    input_hist_1 = assemble_orchestrator_input(state_1, instruction=template)

    state_2 = WorkGraphState.start(
        thread_id="th-2",
        prompt="Какая загрузка CPU сейчас?",
        received_at="2026-10-27T07:00:00Z",
        servers=[],
    )
    state_2.record_rejected_attempt(
        RejectedAttemptEvent(count=1, name="delegate", arguments={"server-name": 7}, thinking="T1"),
        diagnostic=DIAGNOSTIC_D2,
    )
    input_hist_2 = assemble_orchestrator_input(state_2, instruction=template)

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'row10.sqlite'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("sess-build", mode="work", ts="2026-10-27T10:00:00Z")

    mem_obs = InMemoryTurnObserver()
    obs = _FanoutObserver(mem_obs, JournalStoreTurnObserver(store))
    wire = WireRecorder(
        ollama_envelope(content="reply-build-a-hist-1"),
        ollama_envelope(content="reply-build-b-hist-2"),
    )

    try:
        async with OllamaAttempt(TEST_CONFIG, transport=wire.transport()) as client:
            runner_a = TurnRunner(
                client,
                gate_qwen38,
                build_identity=build_a,
                admission=SessionCallBudget.for_mode("work"),
                observer=obs,
                utc_now=_step_utc_clock(),
            )
            runner_b = TurnRunner(
                client,
                gate_qwen38,
                build_identity=build_b,
                admission=SessionCallBudget.for_mode("work"),
                observer=obs,
                utc_now=_step_utc_clock(datetime(2026, 10, 27, 10, 5, 0, tzinfo=UTC)),
            )

            r1 = await runner_a.run_turn(
                input_hist_1,
                context=TurnContext(
                    session_id="sess-build",
                    role="orchestrator",
                    turn_id="t-h1",
                    model_call_id="mc-h1",
                    prompt_hash=template.version_hash,
                    env="eval",
                ),
            )
            r2 = await runner_b.run_turn(
                input_hist_2,
                context=TurnContext(
                    session_id="sess-build",
                    role="orchestrator",
                    turn_id="t-h2",
                    model_call_id="mc-h2",
                    prompt_hash=template.version_hash,
                    env="eval",
                ),
            )

        assert isinstance(r1, Reply) and isinstance(r2, Reply)
        s1, s2 = mem_obs.started
        f1, f2 = mem_obs.finished

        # Same tag name, distinguishable builds (`model_hash`), distinguishable actual inputs,
        # and IDENTICAL static instruction `prompt_hash`!
        assert s1.model == s2.model == TEST_MODEL_TAG
        assert s1.model_hash == build_a.model_hash
        assert s2.model_hash == build_b.model_hash
        assert s1.model_hash != s2.model_hash
        assert f1.model_hash != f2.model_hash
        assert s1.prompt_hash == s2.prompt_hash == f1.prompt_hash == f2.prompt_hash == prompt_hash
        assert s1.model_input != s2.model_input
        assert s1.sent_http_json != s2.sent_http_json
        assert s1.request_body_sha256 != s2.request_body_sha256

        # Verified in SQLite journal too.
        sql_started = store.list_events(
            scope_kind="session", scope_id="sess-build", kind="model.started"
        )
        assert len(sql_started) == 2
        assert sql_started[0].payload["model_hash"] != sql_started[1].payload["model_hash"]
        assert sql_started[0].payload["prompt_hash"] == sql_started[1].payload["prompt_hash"] == prompt_hash
        assert sql_started[0].payload["input"] != sql_started[1].payload["input"]
    finally:
        engine.dispose()


# ===========================================================================
# Seam & Interop Tests: Custom AttemptClient (Phase I-4 readiness), Fixture Mode & `run_turn`
# ===========================================================================


async def test_turn_runner_with_custom_attempt_client_seam_and_fixture_mode(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """Decoupled `AttemptClient` seam works identically without HTTP; fixture mode omits build fields."""

    class ScriptedQueueDouble:
        def __init__(self, items: list[AttemptOutcome]) -> None:
            self._items = list(items)
            self.seen_bodies: list[bytes] = []

        def prepare(self, request: ModelInput) -> PreparedRequest:
            return prepare_request(request, TEST_CONFIG)

        async def attempt(self, request: ModelInput) -> AttemptOutcome:
            return await self.attempt_prepared(self.prepare(request))

        async def attempt_prepared(self, prepared: PreparedRequest) -> AttemptOutcome:
            self.seen_bodies.append(prepared.body)
            return self._items.pop(0)

    queue = ScriptedQueueDouble(
        [
            Failure(kind="network", detail="scripted net blip", elapsed_ns=1234, status=None),
            Reply(message=AIMessage(content="scripted reply"), elapsed_ns=5678),
        ]
    )
    assert isinstance(queue, AttemptClient)

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'seam.sqlite'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("sess-fixt", mode="work", ts="2026-10-27T10:00:00Z")

    mem_obs = InMemoryTurnObserver()
    obs = _FanoutObserver(mem_obs, JournalStoreTurnObserver(store))
    budget = SessionCallBudget.for_mode("work")
    build = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE, TEST_CONFIG, runtime_tag_digest="sha256:should-be-omitted-in-fixture"
    )

    try:
        # Exercise top-level functional `run_turn(...)` entrypoint directly!
        outcome = await run_turn(
            orchestrator_input(),
            context=TurnContext(
                session_id="sess-fixt",
                role="orchestrator",
                turn_id="t-fixt",
                model_call_id="mc-fixt",
                prompt_hash=STATIC_ORCH_PROMPT_HASH,
                env="eval",
                is_fixture=True,
                fixture_ref="tests/system/01-net-retry.yaml#v1",
            ),
            attempt_client=queue,
            context_gate=gate_qwen38,
            admission=budget,
            observer=obs,
            build_identity=build,
            utc_now=_step_utc_clock(),
        )

        assert isinstance(outcome, Reply)
        assert outcome.message.content == "scripted reply"
        assert outcome.elapsed_ns == 5678
        assert len(queue.seen_bodies) == 2
        assert queue.seen_bodies[0] == queue.seen_bodies[1]
        assert budget.used == 2

        # Fixture observations carry is_fixture=True + fixture_ref and OMIT real build fields!
        assert all(ev.is_fixture is True for ev in mem_obs.events)
        assert all(ev.fixture_ref == "tests/system/01-net-retry.yaml#v1" for ev in mem_obs.events)
        assert all(ev.model is None and ev.model_hash is None for ev in mem_obs.started)
        assert all(ev.model is None and ev.model_hash is None for ev in mem_obs.finished)

        # In SQLite, fixture rows are persisted in journal_events and excluded from `ev` SLI view!
        sql_rows = store.list_events(scope_kind="session", scope_id="sess-fixt")
        assert [ev.kind for ev in sql_rows if ev.kind.startswith("model.")] == [
            "model.started",
            "model.finished",
            "model.started",
            "model.finished",
        ]
        with engine.connect() as conn:
            ev_count = conn.execute(
                text("SELECT count(*) FROM ev WHERE kind = 'model.finished'")
            ).scalar_one()
        assert ev_count == 0  # `ev` view filters out `is_fixture = 1`!
    finally:
        engine.dispose()


def test_role_normalization_and_defaults() -> None:
    """Role bridge and default constants match canon (100 work / 400 add / 120s timeout)."""
    assert WORK_SESSION_CALL_LIMIT == 100
    assert ADD_SESSION_CALL_LIMIT == 400
    assert DEFAULT_ATTEMPT_TIMEOUT_S == 120.0
    assert normalize_journal_role("orchestrator") == "orchestrator"
    assert normalize_journal_role("local") == "local"
    assert normalize_journal_role("local_agent") == "local"
    assert normalize_journal_role("inspector") == "inspector"
    assert normalize_journal_role("curator") == "curator"
    with pytest.raises(ValueError):
        normalize_journal_role("unknown_role")


async def test_retry_network_to_text_reply_sli_denominator_in_real_sqlite(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """`inference-client.md` L62: network -> text reply gives 2 physical sends, 1 format denominator."""
    wire = WireRecorder(
        httpx.ReadError("reset on attempt 1"),
        ollama_envelope(content="Обычный текст вместо вызова инструмента.", thinking="T-text-only"),
    )
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'retry_sli.sqlite'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("sess-retry-sli", mode="work", ts="2026-10-27T10:00:00Z")

    try:
        async with OllamaAttempt(TEST_CONFIG, transport=wire.transport()) as client:
            runner = TurnRunner(
                client,
                gate_qwen38,
                admission=SessionCallBudget.for_mode("work"),
                observer=JournalStoreTurnObserver(store),
                utc_now=_step_utc_clock(datetime(2026, 10, 27, 10, 1, 0, tzinfo=UTC)),
            )
            outcome = await runner.run_turn(
                local_agent_input(),
                context=TurnContext(
                    session_id="sess-retry-sli",
                    role="local_agent",
                    turn_id="t-1",
                    model_call_id="mc-retry-sli",
                    expected_tool=True,
                    env="eval",
                ),
            )

        assert isinstance(outcome, Reply)
        started = store.list_events(
            scope_kind="session", scope_id="sess-retry-sli", kind="model.started"
        )
        finished = store.list_events(
            scope_kind="session", scope_id="sess-retry-sli", kind="model.finished"
        )
        assert len(started) == 2 and len(finished) == 2
        assert [e.attempt_no for e in finished] == [1, 2]
        assert {e.model_call_id for e in started + finished} == {"mc-retry-sli"}
        assert finished[0].payload["status"] == "network"
        assert finished[0].payload["prompt_eval_count"] is None
        assert finished[0].payload["format_valid"] is None
        assert finished[1].payload["status"] == "ok"
        assert finished[1].payload["output"]["content"] == "Обычный текст вместо вызова инструмента."

        # Downstream A03 rejects text-instead-of-tool -> format_valid=False for `mc-retry-sli`.
        store.record_dispatch_validation(
            scope_id="sess-retry-sli",
            model_call_id="mc-retry-sli",
            format_valid=False,
            fmt_json=False,
            fmt_schema=False,
            executed=False,
            ts="2026-10-27T10:02:00Z",
        )
        with engine.connect() as conn:
            sli = conn.execute(
                text(SLI_SQL_QUERY),
                {
                    "env": "eval",
                    "from_utc": "2026-10-27T00:00:00.000000Z",
                    "to_utc": "2026-10-28T00:00:00.000000Z",
                    "close_reasons": json.dumps(sorted(VALID_CLOSE_REASONS)),
                },
            ).mappings().one()
            ok_count = conn.execute(
                text(
                    "SELECT count(*) FROM ev WHERE kind = 'model.finished' "
                    "AND json_extract(payload, '$.status') = 'ok'"
                )
            ).scalar_one()
        assert ok_count == 1
        assert sli["valid_pct"] == 0.0
    finally:
        engine.dispose()


async def test_retry_cancellation_before_attempt2_post_and_during_attempt2_in_flight(
    gate_qwen38: ContextBudgetGate,
) -> None:
    """Cancelling network retry before POST2 spends 1 total; mid-POST2 spends 2 with cancelled event."""
    # Case 1: Stop signaled right after attempt 2 permit granted, before attempt 2 POST starts.
    wire_1 = WireRecorder(
        httpx.ConnectError("attempt 1 net failure"),
        ollama_envelope(content="must not run attempt 2"),
    )
    budget_1 = SessionCallBudget.for_mode("work")
    obs_1 = InMemoryTurnObserver()

    async def stop_on_retry_before_post(attempt_no: int) -> None:
        if attempt_no == 2:
            budget_1.stop()

    async with OllamaAttempt(TEST_CONFIG, transport=wire_1.transport()) as client_1:
        runner_1 = TurnRunner(
            client_1,
            gate_qwen38,
            admission=budget_1,
            observer=obs_1,
            before_post=stop_on_retry_before_post,
        )
        with pytest.raises(asyncio.CancelledError):
            await runner_1.run_turn(
                orchestrator_input(),
                context=TurnContext(session_id="s-rc1", role="orchestrator", turn_id="t-1"),
            )

    assert budget_1.used == 1
    assert budget_1.reserved == 0
    assert len(wire_1.requests) == 1
    assert [e.kind for e in obs_1.events] == ["model.started", "model.finished"]
    assert obs_1.finished[0].attempt_no == 1 and obs_1.finished[0].status == "network"

    # Case 2: Cancel DURING attempt 2 in-flight POST.
    attempt2_started = asyncio.Event()
    never = asyncio.Event()

    async def hang_on_attempt2(_request: httpx.Request) -> httpx.Response:
        attempt2_started.set()
        await never.wait()
        return httpx.Response(200, json=ollama_envelope(content="unreachable"))

    wire_2 = WireRecorder(
        httpx.ConnectError("attempt 1 net failure"),
        hang_on_attempt2,
        ollama_envelope(content="must never send attempt 3"),
    )
    budget_2 = SessionCallBudget.for_mode("work")
    obs_2 = InMemoryTurnObserver()

    async with OllamaAttempt(TEST_CONFIG, transport=wire_2.transport()) as client_2:
        runner_2 = TurnRunner(client_2, gate_qwen38, admission=budget_2, observer=obs_2)
        task = asyncio.create_task(
            runner_2.run_turn(
                orchestrator_input(),
                context=TurnContext(
                    session_id="s-rc2",
                    role="orchestrator",
                    turn_id="t-1",
                    model_call_id="mc-rc2",
                ),
            )
        )
        await asyncio.wait_for(attempt2_started.wait(), timeout=2.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not runner_2.slot.locked()

    assert budget_2.used == 2
    assert len(wire_2.requests) == 2
    assert [e.kind for e in obs_2.events] == [
        "model.started",
        "model.finished",
        "model.started",
        "model.finished",
    ]
    assert [e.attempt_no for e in obs_2.finished] == [1, 2]
    assert [e.status for e in obs_2.finished] == ["network", "cancelled"]
    assert {e.model_call_id for e in obs_2.events} == {"mc-rc2"}


async def test_batch1_concurrent_turns_serialized_and_elapsed_excludes_wait(
    gate_qwen38: ContextBudgetGate,
) -> None:
    """Invariant 3 (`batch=1`): concurrent `run_turn` calls serialize strictly and exclude wait."""
    in_flight = 0
    max_in_flight = 0
    first_entered = asyncio.Event()
    release_first = asyncio.Event()

    async def guarded(_request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            if not first_entered.is_set():
                first_entered.set()
                await release_first.wait()
            return httpx.Response(200, json=ollama_envelope(content="serialized-ok"))
        finally:
            in_flight -= 1

    wire = WireRecorder(guarded, guarded)
    obs = InMemoryTurnObserver()

    async with OllamaAttempt(TEST_CONFIG, transport=wire.transport()) as client:
        runner = TurnRunner(
            client,
            gate_qwen38,
            admission=SessionCallBudget.for_mode("work"),
            observer=obs,
        )
        t1 = asyncio.create_task(
            runner.run_turn(
                orchestrator_input(),
                context=TurnContext(session_id="s-conc-1", role="orchestrator", turn_id="t-1"),
            )
        )
        await asyncio.wait_for(first_entered.wait(), timeout=2.0)

        t2 = asyncio.create_task(
            runner.run_turn(
                local_agent_input(),
                context=TurnContext(session_id="s-conc-2", role="local", turn_id="t-1"),
            )
        )
        await asyncio.sleep(0.05)
        assert len(wire.requests) == 1  # Call 2 has not started while Call 1 holds slot!
        release_first.set()

        r1, r2 = await asyncio.gather(t1, t2)

    assert max_in_flight == 1
    assert isinstance(r1, Reply) and isinstance(r2, Reply)
    assert r1.elapsed_ns >= 40_000_000
    assert r2.elapsed_ns < r1.elapsed_ns


async def test_custom_attempt_client_overall_timeout_and_build_identity_mismatch_guard(
    gate_qwen38: ContextBudgetGate,
) -> None:
    """Custom `AttemptClient` honors TurnRunner overall deadline; mismatched build identity raises."""

    class SlowCustomClient:
        def __init__(self) -> None:
            self.calls = 0

        def prepare(self, request: ModelInput) -> PreparedRequest:
            return prepare_request(request, TEST_CONFIG)

        async def attempt(self, request: ModelInput) -> AttemptOutcome:
            return await self.attempt_prepared(self.prepare(request))

        async def attempt_prepared(self, _prepared: PreparedRequest) -> AttemptOutcome:
            self.calls += 1
            await asyncio.sleep(5.0)
            return Reply(message=AIMessage(content="too-late"), elapsed_ns=5_000_000_000)

    slow_client = SlowCustomClient()
    obs = InMemoryTurnObserver()
    runner = TurnRunner(
        slow_client,
        gate_qwen38,
        admission=SessionCallBudget.for_mode("work"),
        observer=obs,
        timeout_s=0.05,
    )
    out = await runner.run_turn(
        orchestrator_input(),
        context=TurnContext(session_id="s-slow", role="orchestrator", turn_id="t-1"),
    )
    assert isinstance(out, Failure)
    assert out.kind == "timeout"
    assert out.status is None
    assert slow_client.calls == 1
    assert obs.finished[0].status == "timeout"

    # Mismatched RunBuildIdentity vs OllamaAttempt.config is caught loudly at construction!
    mismatched_build = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE,
        ModelConfig(model=TEST_MODEL_TAG, seed=999),
    )
    wire = WireRecorder()
    async with OllamaAttempt(TEST_CONFIG, transport=wire.transport()) as client:
        with pytest.raises(ValueError, match="must match OllamaAttempt.config"):
            TurnRunner(client, gate_qwen38, build_identity=mismatched_build)


async def test_serialize_model_input_preserves_tool_message_local_ids_thinking_and_schemas(
    gate_qwen38: ContextBudgetGate,
) -> None:
    """`model.started.model_input` keeps ToolMessage, local IDs, thinking & full nested schemas."""
    ai_msg = AIMessage(
        content="",
        tool_calls=[
            {"name": "host.now_resources", "args": {}, "id": "local-call-1", "type": "tool_call"}
        ],
        additional_kwargs={
            RAW_TOOL_CALLS_KEY: [{"function": {"name": "host.now_resources", "arguments": {}}}],
            REASONING_CONTENT_KEY: "T-check-now",
            "ollama_local_tool_call_ids": {"local-call-1": 0},
        },
    )
    tool_msg = ToolMessage(
        name="host.now_resources",
        tool_call_id="local-call-1",
        content='{"data":[{"cpu_pct":24}],"observed_at":"2026-10-27T07:00:00Z","warnings":[],"truncated":false}',
    )
    req = local_agent_input(extra_messages=(ai_msg, tool_msg))

    wire = WireRecorder(ollama_envelope(content="ok"))
    obs = InMemoryTurnObserver()
    async with OllamaAttempt(TEST_CONFIG, transport=wire.transport()) as client:
        runner = TurnRunner(
            client,
            gate_qwen38,
            admission=SessionCallBudget.for_mode("work"),
            observer=obs,
        )
        res = await runner.run_turn(
            req,
            context=TurnContext(session_id="s-ser", role="local_agent", turn_id="t-1"),
        )

    assert isinstance(res, Reply)
    recorded_input = obs.started[0].model_input
    assert len(recorded_input["messages"]) == 4
    assert recorded_input["messages"][2]["thinking"] == "T-check-now"
    assert recorded_input["messages"][2]["ollama_local_tool_call_ids"] == {"local-call-1": 0}
    assert recorded_input["messages"][3]["type"] == "tool"
    assert recorded_input["messages"][3]["name"] == "host.now_resources"
    assert recorded_input["messages"][3]["tool_call_id"] == "local-call-1"
    # Nested additionalProperties: false preserved in model_input.tools and sent_http_json.tools!
    schema_by_name = {t["function"]["name"]: t["function"]["parameters"] for t in recorded_input["tools"]}
    assert schema_by_name["host.load_profile"]["additionalProperties"] is False
    assert schema_by_name["host.load_profile"]["properties"]["window"]["additionalProperties"] is False
    # Wire JSON obeyed local-ID origin rule (local-call-1 omitted from wire while preserved in journal input).
    assert "tool_call_id" not in obs.started[0].sent_http_json["messages"][3]
    assert obs.started[0].sent_http_json["messages"][3]["tool_name"] == "host.now_resources"
