"""Phase I-4 acceptance & cross-group interface verification tests (I06 + I01/I03/I05/I07/I08).

Verifies ALL 6 invariants and ALL 12 acceptance rows of `docs/plans/I/I-4-scripted.md` plus the
executable `examples.inference.scripted_examples` deliverable against REAL merged sibling
packages (`stackhand.agents`, `stackhand.handles`, `stackhand.app`, `stackhand.eval`).
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import shutil
import socket
import sys
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
import uvicorn
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from sqlalchemy import text
from sqlalchemy.orm import Session

from examples.inference.scripted_examples import (
    CANONICAL_INVALID_LOAD_PROFILE_ARGS,
    CANONICAL_VALID_LOAD_PROFILE_ARGS,
    build_clarifying_questions_queue,
    build_confirmation_cards_queue,
    build_ten_over_quota_calls_queue,
    build_three_invalid_calls_queue,
    run_all_examples,
)
from pytests.inference.fixtures import WireRecorder, ollama_envelope
from stackhand.agents import (
    REJECTED_ACTION_MARKER,
    ActionExecutionRequest,
    AddGraphState,
    InspectorArtifact,
    JournalStoreDispatchSink,
    LocalAgentRunState,
    TurnMetadata,
    WorkGraphState,
    assemble_curator_input,
    assemble_inspector_input,
    assemble_local_agent_input,
    assemble_orchestrator_input,
    build_tools,
    dispatch_turn,
)
from stackhand.app import (
    GraphCompletedResult,
    GraphStepResult,
    JournalStore,
    ModelDispatchValidationRow,
    SessionRuntimeContext,
    ThreadExecutionStats,
    create_app,
    create_schema,
    create_sqlite_engine,
)
from stackhand.eval import EVAL_FORMAT_VERSION, load_test_package
from stackhand.handles import Arguments, Observation, Window, available
from stackhand.inference import (
    ADD_SESSION_CALL_LIMIT,
    QWEN38_27B_PROFILE,
    RAW_TOOL_CALLS_KEY,
    WORK_SESSION_CALL_LIMIT,
    AdmissionPermit,
    AdmissionRequest,
    AttemptClient,
    ContextBudgetGate,
    ContextBudgetResult,
    Failure,
    InMemoryTurnObserver,
    JournalStoreTurnObserver,
    ModelInput,
    NotSent,
    OllamaAttempt,
    PreparedRequest,
    Reply,
    RunBuildIdentity,
    ScriptedAttemptClient,
    ScriptedFixtureMissingError,
    ScriptedProvenance,
    ScriptedQueueExhaustedError,
    ScriptedQueueLeftoverError,
    ScriptedScenarioSpec,
    ScriptedStep,
    ScriptedStepInput,
    SessionCallBudget,
    TokenizationError,
    TurnContext,
    TurnRunner,
    build_exact_token_control_input,
    check_eval_variant_ready,
    check_scripted_fixtures,
    default_repo_root,
    hash_prompt_instruction,
    load_text_token_counter,
    make_scripted_failure,
    make_scripted_raw_reply,
    make_scripted_tool_reply,
    prepare_request,
    require_scripted_fixture,
    run_turn,
)
from stackhand.inference.calibration import build_short_control_input

TEST_CONFIG = QWEN38_27B_PROFILE.to_model_config(seed=42)
ORCH_INST = "Инструкция оркестратора Stackhand v0.5."
LOCAL_INST = "Инструкция локального агента Stackhand v0.5."
INSP_INST = "Инструкция инспектора Stackhand v0.5."
CUR_INST = "Инструкция куратора Stackhand v0.5."


# ---------------------------------------------------------------------------
# Shared Module Fixtures & Helpers
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def gate_qwen38() -> ContextBudgetGate:
    """Verified Qwen3.8 GGUF context gate (loaded once per module)."""
    return ContextBudgetGate(QWEN38_27B_PROFILE)


@pytest.fixture(scope="module")
def overflow_57345_input(gate_qwen38: ContextBudgetGate) -> ModelInput:
    """Exact 57,345-token input (1 token past 65,536 - 8,192 = 57,344 ceiling)."""
    model_input, res = build_exact_token_control_input(gate_qwen38, TEST_CONFIG, 57345)
    assert res.allowed is False
    assert res.input_tokens == 57345
    return model_input


def _step_utc_clock() -> Callable[[], datetime]:
    base = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
    idx = 0

    def _next() -> datetime:
        nonlocal idx
        idx += 1
        return base + timedelta(seconds=idx)

    return _next


class _FanoutObserver:
    """Delivers every TurnObserver callback to multiple observers in order."""

    def __init__(self, *observers: Any) -> None:
        self._observers = observers

    def on_preflight(self, record: Any) -> None:
        for obs in self._observers:
            obs.on_preflight(record)

    def on_started(self, record: Any) -> None:
        for obs in self._observers:
            obs.on_started(record)

    def on_finished(self, record: Any) -> None:
        for obs in self._observers:
            obs.on_finished(record)


@contextmanager
def _forbid_http_requests() -> Iterator[None]:
    """Fail immediately if ANY httpx sync or async network request is attempted."""

    async def _boom_async(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"Unexpected async HTTP request in scripted mode: {args} {kwargs}")

    def _boom_sync(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"Unexpected sync HTTP request in scripted mode: {args} {kwargs}")

    with (
        patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=_boom_async),
        patch.object(httpx.HTTPTransport, "handle_request", side_effect=_boom_sync),
        patch.object(httpx.AsyncClient, "send", side_effect=_boom_async),
    ):
        yield


def _new_local_run(
    *,
    thread_id: str = "sess-local-1",
    tags: tuple[str, ...] = ("host", "web"),
) -> LocalAgentRunState:
    return LocalAgentRunState.new_run(
        thread_id=thread_id,
        run_id="run-local-1",
        parent_call_id="del-1",
        prompt="Построй почасовой профиль загрузки CPU на web-01 за 27 октября 2026 UTC.",
        server_record={
            "server-name": "web-01",
            "full-desc": "Ubuntu 24.04 LTS, 8 vCPU, 16 GiB RAM, фронтенд-сайт кафе.",
            "tags-full-desc": {
                "host": "Ubuntu 24.04 LTS, systemd, Telegraf",
                "web": "Nginx 1.24, HTTPS сайт portal",
            },
        },
        server_tags=tags,
        server_id="srv-web-01",
    )


def _new_work_state(thread_id: str = "sess-work-1") -> WorkGraphState:
    return WorkGraphState.start(
        thread_id=thread_id,
        prompt="Проверь нагрузку CPU на web-01.",
        received_at="2026-10-27T07:00:00Z",
        servers=[
            {
                "server-name": "web-01",
                "ip": "10.0.1.10",
                "user": "ops",
                "tags": ["host", "web"],
                "short-desc": "Сайт кафе",
                "tags-short-desc": {"host": "Ubuntu 24.04", "web": "Nginx сайта"},
            }
        ],
    )


def _new_add_curator_state(thread_id: str = "sess-add-1") -> AddGraphState:
    state = AddGraphState.from_admitted_form(
        thread_id=thread_id,
        form={
            "conn-ip": "10.0.2.25",
            "conn-user": "audit",
            "description": "Новый сервер витрины заказов",
        },
        checklist="1. Оборудование\n2. Службы",
    )
    artifact = InspectorArtifact(
        full_desc="Ubuntu 24.04 LTS, Nginx витрины заказов.",
        tags=("host", "web"),
        tags_full_desc={"host": "4 vCPU, 8 ГБ RAM", "web": "Nginx HTTPS для shop.example"},
    )
    state.handoff_to_curator(
        artifact,
        others=[
            {
                "server-name": "web-01",
                "tags": ["host", "web"],
                "short-desc": "Сайт кафе",
            }
        ],
    )
    return state


@asynccontextmanager
async def _run_live_uvicorn(app: Any) -> AsyncIterator[str]:
    """Run FastAPI `app` on a real ephemeral localhost TCP socket inside the current event loop."""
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
    """Parse standard SSE frames (`id`, `event`, `data`) from a streaming HTTP response."""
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


# ---------------------------------------------------------------------------
# Row 1: Local overflow (57,345 tokens) + byte-identical network retry
# ---------------------------------------------------------------------------


async def test_row01_local_overflow_and_network_retry(
    gate_qwen38: ContextBudgetGate,
    overflow_57345_input: ModelInput,
) -> None:
    """Row 1 (Invariants 1, 2, 4): 57,345 overflow leaves queue intact; retry sends identical bytes."""
    reply_ok = make_scripted_tool_reply(
        "answer-user",
        {"text": "На web-01 CPU 24 % по замеру 2026-10-27T07:00:00Z."},
        call_id="row1-ok",
        thinking="После сетевого повтора выдаю итоговый ответ.",
        elapsed_ns=4_321,
    )
    steps: list[ScriptedStepInput] = [
        make_scripted_failure("network", "ECONNRESET on attempt 1", elapsed_ns=1_234),
        reply_ok,
    ]
    prov = ScriptedProvenance(leaf_version="0.5", fixture_ref="tests/row01-overflow-retry.json")
    client = ScriptedAttemptClient(steps, config=TEST_CONFIG, provenance=prov)
    assert isinstance(client, AttemptClient)

    budget = SessionCallBudget(2)
    observer = InMemoryTurnObserver()
    runner = TurnRunner(
        client,
        gate_qwen38,
        admission=budget,
        observer=observer,
        utc_now=_step_utc_clock(),
    )

    with _forbid_http_requests():
        # Call 1: 57,345 tokens -> NotSent("context_overflow", 57345, 0), BOTH elements intact!
        out1 = await runner.run_turn(
            overflow_57345_input,
            context=client.bind_context(
                session_id="sess-row1",
                role="orchestrator",
                turn_id="turn-overflow",
                model_call_id="mc-row1-overflow",
            ),
        )
        assert out1 == NotSent(reason="context_overflow", input_tokens=57345, attempts_sent=0)
        assert client.remaining == 2
        assert client.consumed_count == 0
        assert client.snapshots == ()
        assert budget.used == 0
        assert len(observer.preflights) == 1
        assert observer.preflights[0].sent is False
        assert observer.preflights[0].reason == "context_overflow"
        assert observer.preflights[0].input_tokens == 57345
        assert observer.preflights[0].is_fixture is True
        assert observer.preflights[0].leaf_version == "0.5"

        # Confirm real Group A dispatcher closes chat with `internal_error` on context_overflow.
        work_state = _new_work_state("sess-row1")
        dec_overflow = dispatch_turn(out1, state=work_state, tools=build_tools("orchestrator"))
        assert dec_overflow.kind == "close"
        assert dec_overflow.close_reason == "internal_error"
        assert dec_overflow.executed is False

        # Call 2: valid input with 2 permits -> 2 byte-identical snapshots, 1 Reply, 0 remaining!
        valid_input = build_short_control_input()
        out2 = await runner.run_turn(
            valid_input,
            context=client.bind_context(
                session_id="sess-row1-ok",
                role="orchestrator",
                turn_id="turn-retry",
                model_call_id="mc-row1-retry",
            ),
        )
        assert isinstance(out2, Reply)
        assert out2.elapsed_ns == 4_321
        assert out2.message.tool_calls[0]["id"] == "row1-ok"
        assert budget.used == 2
        assert client.remaining == 0
        assert client.consumed_count == 2
        assert client.http_requests_count == 0
        assert len(client.snapshots) == 2
        assert client.snapshots[0].prepared.body == client.snapshots[1].prepared.body
        assert client.snapshots[0].body_sha256 == client.snapshots[1].body_sha256
        assert isinstance(client.snapshots[0].outcome, Failure)
        assert client.snapshots[0].outcome.kind == "network"
        assert isinstance(client.snapshots[1].outcome, Reply)
        client.assert_complete()


# ---------------------------------------------------------------------------
# Row 2: Local retry refused by 1-permit budget
# ---------------------------------------------------------------------------


async def test_row02_local_retry_refused_by_budget(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """Row 2 (Invariants 2, 4): 1 permit + [Failure(network)] -> NotSent(model_call_limit, ..., 1)."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'row02.sqlite'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("sess-row2", mode="work")

    prov = ScriptedProvenance(leaf_version="0.5", fixture_ref="tests/row02-retry-refused.json")
    client = ScriptedAttemptClient(
        [make_scripted_failure("network", "socket dropped mid-exchange", elapsed_ns=15_000)],
        config=TEST_CONFIG,
        provenance=prov,
    )
    budget = SessionCallBudget(1)
    mem_obs = InMemoryTurnObserver()
    obs = _FanoutObserver(mem_obs, JournalStoreTurnObserver(store))
    runner = TurnRunner(client, gate_qwen38, admission=budget, observer=obs, utc_now=_step_utc_clock())

    try:
        with _forbid_http_requests():
            outcome = await runner.run_turn(
                build_short_control_input(),
                context=client.bind_context(
                    session_id="sess-row2",
                    role="orchestrator",
                    turn_id="turn-1",
                    model_call_id="mc-row2",
                ),
            )

        assert isinstance(outcome, NotSent)
        assert outcome.reason == "model_call_limit"
        assert outcome.attempts_sent == 1
        assert type(outcome.input_tokens) is int and outcome.input_tokens > 0
        assert budget.used == 1
        assert budget.remaining == 0

        # Attempt 1 failure preserved; ZERO second read from queue (no exhaustion violation!).
        assert len(client.snapshots) == 1
        assert client.consumed_count == 1
        assert client.remaining == 0
        assert client.exhausted_calls == 0
        client.assert_complete()

        assert [ev.kind for ev in mem_obs.events] == [
            "model.started",
            "model.finished",
            "model.preflight",
        ]
        assert mem_obs.finished[0].attempt_no == 1
        assert mem_obs.finished[0].status == "network"
        assert mem_obs.finished[0].error_detail == "socket dropped mid-exchange"
        assert mem_obs.finished[0].is_fixture is True
        assert mem_obs.preflights[0].reason == "model_call_limit"
        assert mem_obs.preflights[0].attempts_sent == 1
        assert mem_obs.preflights[0].model_call_id == "mc-row2"

        sql_model = [
            e for e in store.list_events(scope_kind="session", scope_id="sess-row2") if e.kind.startswith("model.")
        ]
        assert [e.kind for e in sql_model] == ["model.started", "model.finished", "model.preflight"]
        assert sql_model[1].payload["status"] == "network"
        assert sql_model[2].payload["attempts_sent"] == 1
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Row 3: Scenario violation control (exhaustion even if caught, leftover, fresh run)
# ---------------------------------------------------------------------------


async def test_row03_local_scenario_exhaustion_leftover_and_fresh_run(
    gate_qwen38: ContextBudgetGate,
) -> None:
    """Row 3 (Invariant 5): Extra call fails (and stays failed if caught); leftover fails; fresh run resets."""
    sample = build_short_control_input()
    r1 = make_scripted_tool_reply("answer", {"text": "Ответ 1"}, call_id="c1")
    r2 = make_scripted_tool_reply("answer", {"text": "Ответ 2"}, call_id="c2")

    with _forbid_http_requests():
        # 3a. Direct exhaustion error
        client_direct = ScriptedAttemptClient([r1], config=TEST_CONFIG)
        runner_direct = TurnRunner(client_direct, gate_qwen38, admission=SessionCallBudget(5))
        first = await runner_direct.run_turn(
            sample,
            context=client_direct.bind_context(session_id="s-3a", role="local", turn_id="t1"),
        )
        assert isinstance(first, Reply)
        with pytest.raises(ScriptedQueueExhaustedError) as exc_direct:
            await runner_direct.run_turn(
                sample,
                context=client_direct.bind_context(session_id="s-3a", role="local", turn_id="t2"),
            )
        assert exc_direct.value.attempt_index == 1
        assert exc_direct.value.total_steps == 1
        assert client_direct.exhausted_calls == 1
        assert len(client_direct.violations) == 1

        # 3b. Exhaustion error CAUGHT by an intermediate graph STILL fails `assert_complete()` & `async with`!
        client_caught = ScriptedAttemptClient([r1], config=TEST_CONFIG)
        runner_caught = TurnRunner(client_caught, gate_qwen38, admission=SessionCallBudget(5))
        swallowed = False
        with pytest.raises(ScriptedQueueExhaustedError):
            async with client_caught:
                await runner_caught.run_turn(
                    sample,
                    context=client_caught.bind_context(session_id="s-3b", role="local", turn_id="t1"),
                )
                try:
                    await runner_caught.run_turn(
                        sample,
                        context=client_caught.bind_context(session_id="s-3b", role="local", turn_id="t2"),
                    )
                except ScriptedQueueExhaustedError:
                    swallowed = True
        assert swallowed is True
        with pytest.raises(ScriptedQueueExhaustedError):
            client_caught.assert_complete()

        # 3c. Leftover item fails BOTH `assert_complete()` and context-manager exit!
        client_leftover = ScriptedAttemptClient([r1, r2], config=TEST_CONFIG)
        runner_leftover = TurnRunner(client_leftover, gate_qwen38, admission=SessionCallBudget(5))
        with pytest.raises(ScriptedQueueLeftoverError) as exc_left:
            async with client_leftover:
                await runner_leftover.run_turn(
                    sample,
                    context=client_leftover.bind_context(session_id="s-3c", role="local", turn_id="t1"),
                )
        assert exc_left.value.remaining_count == 1
        assert exc_left.value.consumed_count == 1
        assert exc_left.value.total_steps == 2
        with pytest.raises(ScriptedQueueLeftoverError):
            client_leftover.assert_complete()

        # Sync context manager also enforces assert_complete() on clean exit.
        client_sync_leftover = ScriptedAttemptClient([r1], config=TEST_CONFIG)
        with pytest.raises(ScriptedQueueLeftoverError), client_sync_leftover:
            pass

        # 3d. Fresh run with new queue starts cleanly at element 0.
        async with ScriptedAttemptClient([r2, r1], config=TEST_CONFIG) as client_fresh:
            assert client_fresh.consumed_count == 0
            initial_snaps = client_fresh.snapshots
            assert initial_snaps == ()
            assert client_fresh.violations == ()
            runner_fresh = TurnRunner(client_fresh, gate_qwen38, admission=SessionCallBudget(5))
            res_a = await runner_fresh.run_turn(
                sample,
                context=client_fresh.bind_context(session_id="s-3d", role="local", turn_id="t1"),
            )
            res_b = await runner_fresh.run_turn(
                sample,
                context=client_fresh.bind_context(session_id="s-3d", role="local", turn_id="t2"),
            )
            assert isinstance(res_a, Reply) and res_a.message.tool_calls[0]["id"] == "c2"
            assert isinstance(res_b, Reply) and res_b.message.tool_calls[0]["id"] == "c1"
            final_snaps = client_fresh.snapshots
            assert len(final_snaps) == 2
            assert final_snaps[0].index == 0
            assert final_snaps[1].index == 1


# ---------------------------------------------------------------------------
# Row 4: Three consecutive invalid `host.load_profile` calls + snapshot immutability
# ---------------------------------------------------------------------------


async def test_row04_local_three_invalid_calls_and_snapshot_immutability(
    gate_qwen38: ContextBudgetGate,
) -> None:
    """Row 4 (Invariants 1, 3): 3 invalid host.load_profile calls, diagnostics added, history mutated."""
    steps = build_three_invalid_calls_queue(id_prefix="row4-bad")
    run_state = _new_local_run(thread_id="sess-row4")
    work_session = _new_work_state("sess-row4")
    budget = SessionCallBudget.for_mode("work")
    executed_calls: list[ActionExecutionRequest] = []

    def _never_exec(req: ActionExecutionRequest) -> Any:
        executed_calls.append(req)
        raise AssertionError("Invalid host.load_profile must never execute!")

    recorded_pre_mutation: list[tuple[list[BaseMessage], list[dict[str, Any]], bytes]] = []
    mutable_inputs: list[tuple[list[BaseMessage], list[dict[str, Any]]]] = []
    received_replies: list[Reply] = []

    with _forbid_http_requests():
        async with ScriptedAttemptClient(
            steps,
            config=TEST_CONFIG,
            leaf_version="0.5",
            fixture_ref="tests/row04-three-invalid.json",
        ) as client:
            runner = TurnRunner(client, gate_qwen38, admission=budget)
            for turn_no in (1, 2, 3):
                assembled = assemble_local_agent_input(
                    run_state,
                    instruction=LOCAL_INST,
                    handle_catalog=available,
                )
                # Build mutable copies to explicitly test post-call caller mutation immunity!
                mut_msgs = [copy.deepcopy(m) for m in assembled.messages]
                mut_tools = [copy.deepcopy(t) for t in assembled.tools]
                turn_input = ModelInput(messages=mut_msgs, tools=mut_tools)
                expected_body = prepare_request(turn_input, TEST_CONFIG).body
                recorded_pre_mutation.append(
                    (copy.deepcopy(mut_msgs), copy.deepcopy(mut_tools), expected_body)
                )
                mutable_inputs.append((mut_msgs, mut_tools))

                outcome = await runner.run_turn(
                    turn_input,
                    context=client.bind_context(
                        session_id="sess-row4",
                        role="local_agent",
                        turn_id=f"turn-{turn_no}",
                        model_call_id=f"mc-row4-{turn_no}",
                        run_id=run_state.run_id,
                    ),
                )
                assert isinstance(outcome, Reply)
                received_replies.append(outcome)

                decision = dispatch_turn(
                    outcome,
                    state=run_state,
                    session_state=work_session,
                    tools=assembled.tools,
                    executor=_never_exec,
                )
                assert decision.format_valid is False
                assert decision.fmt_json is True
                assert decision.fmt_schema is False
                assert decision.executed is False
                if turn_no < 3:
                    assert decision.kind == "retry"
                    assert decision.diagnostic is not None
                    assert "window.start" in decision.diagnostic
                else:
                    assert decision.kind == "close"
                    assert decision.close_reason == "internal_error"

            # After turn 3, aggressively mutate EVERY caller message, tool schema, history, and reply!
            for mut_msgs, mut_tools in mutable_inputs:
                for msg in mut_msgs:
                    msg.content = "MUTATED-CALLER-CONTENT"
                    msg.additional_kwargs["corrupted"] = True
                for tool in mut_tools:
                    tool["function"]["name"] = "MUTATED.TOOL"
                    tool["function"]["parameters"]["required"] = ["MUTATED"]
                mut_msgs.clear()
                mut_tools.clear()
            run_state.history.clear()
            for rep in received_replies:
                rep.message.content = "MUTATED-REPLY"
                rep.message.tool_calls.clear()
                rep.message.additional_kwargs[RAW_TOOL_CALLS_KEY] = []

            # Verify 3 raw calls in exact order, 0 remaining, 0 HTTP POSTs, and exact immutable snapshots!
            assert executed_calls == []
            assert client.remaining == 0
            assert client.http_requests_count == 0
            assert len(client.snapshots) == 3

            for idx in range(3):
                snap = client.snapshots[idx]
                exp_msgs, exp_tools, exp_body = recorded_pre_mutation[idx]
                assert snap.index == idx
                assert list(snap.messages) == exp_msgs
                assert list(snap.tools) == exp_tools
                assert snap.prepared.body == exp_body
                assert isinstance(snap.outcome, Reply)
                raw_calls = snap.outcome.message.additional_kwargs[RAW_TOOL_CALLS_KEY]
                assert len(raw_calls) == 1
                assert raw_calls[0]["id"] == f"row4-bad-{idx + 1}"
                assert raw_calls[0]["function"]["name"] == "host.load_profile"
                assert raw_calls[0]["function"]["arguments"]["window"]["start"] == [
                    "2026-10-27T00:00:00Z"
                ]

            # Turn 2 and Turn 3 snapshots preserved the real A04 `window.start` diagnostic added between turns!
            assert "window.start" not in str(client.snapshots[0].messages[0].content)
            assert "window.start" in str(client.snapshots[1].messages[0].content)
            assert "window.start" in str(client.snapshots[2].messages[0].content)


# ---------------------------------------------------------------------------
# Extra Invariant 4 & 6 Verification: Non-network failures & Forced Provenance
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "status"),
    [("timeout", None), ("http", 502), ("protocol", 200)],
)
async def test_non_network_failures_never_retry_in_scripted_mode(
    gate_qwen38: ContextBudgetGate,
    kind: Any,
    status: int | None,
) -> None:
    """Invariant 4: Only `network` retries once; timeout/http/protocol finish immediately."""
    budget = SessionCallBudget(5)
    async with ScriptedAttemptClient(
        [make_scripted_failure(kind, f"simulated {kind}", status=status)],
        config=TEST_CONFIG,
    ) as client:
        runner = TurnRunner(client, gate_qwen38, admission=budget)
        outcome = await runner.run_turn(
            build_short_control_input(),
            context=client.bind_context(session_id=f"s-{kind}", role="orchestrator", turn_id="t1"),
        )
        assert isinstance(outcome, Failure)
        assert outcome.kind == kind
        assert outcome.status == status
        assert budget.used == 1
        assert len(client.snapshots) == 1


async def test_invariant6_scripted_provenance_enforced_even_on_errors_and_forgetting_flag(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """Invariant 6: TurnRunner forces is_fixture=True, leaf_version, fixture_ref & strips real metrics."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'inv6.sqlite'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("sess-inv6", mode="work")

    # Intentionally inject synthetic engine usage into a scripted AIMessage to prove TurnRunner strips it!
    reply_with_metrics = Reply(
        message=AIMessage(
            content="",
            tool_calls=[{"id": "c1", "name": "answer", "args": {"text": "ok"}, "type": "tool_call"}],
            additional_kwargs={
                RAW_TOOL_CALLS_KEY: [
                    {"id": "c1", "function": {"name": "answer", "arguments": {"text": "ok"}}}
                ]
            },
            response_metadata={
                "model": "should-never-appear-in-fixture",
                "prompt_eval_count": 999,
                "eval_count": 123,
                "total_duration": 555_000,
                "load_duration": 111_000,
                "prompt_eval_duration": 222_000,
                "eval_duration": 333_000,
            },
        ),
        elapsed_ns=5_000,
    )

    prov = ScriptedProvenance(
        leaf_version="0.5",
        fixture_ref="fixtures/default.json",
        test_id="system/inv6/check",
        test_hash="a" * 64,
        variant="A",
    )
    steps = [
        ScriptedStep(
            outcome=make_scripted_failure("network", "net drop 1", elapsed_ns=2_000),
            fixture_ref="fixtures/step-1-net.json",
        ),
        ScriptedStep(
            outcome=reply_with_metrics,
            fixture_ref="fixtures/step-2-reply.json",
        ),
    ]
    build = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE, TEST_CONFIG, runtime_tag_digest="sha256:must-be-omitted"
    )
    mem_obs = InMemoryTurnObserver()
    obs = _FanoutObserver(mem_obs, JournalStoreTurnObserver(store))

    try:
        async with ScriptedAttemptClient(steps, config=TEST_CONFIG, provenance=prov) as client:
            runner = TurnRunner(
                client,
                gate_qwen38,
                build_identity=build,
                admission=SessionCallBudget.for_mode("work"),
                observer=obs,
                utc_now=_step_utc_clock(),
            )
            # Caller DELIBERATELY passes is_fixture=False without provenance -> TurnRunner MUST enforce!
            outcome = await runner.run_turn(
                build_short_control_input(),
                context=TurnContext(
                    session_id="sess-inv6",
                    role="local_agent",
                    turn_id="t1",
                    model_call_id="mc-inv6",
                    env="eval",
                    is_fixture=False,
                ),
            )
            assert isinstance(outcome, Reply)

        assert len(mem_obs.started) == 2
        assert len(mem_obs.finished) == 2
        for rec in mem_obs.events:
            assert rec.is_fixture is True
            assert rec.leaf_version == "0.5"
            assert rec.fixture_ref is not None
            parsed = ScriptedProvenance.from_fixture_ref(rec.fixture_ref)
            assert parsed is not None
            assert parsed.leaf_version == "0.5"
            assert parsed.test_id == "system/inv6/check"
            assert parsed.test_hash == "a" * 64
            assert parsed.variant == "A"

        # Per-step fixture_ref overrides apply symmetrically to started & finished of each attempt!
        assert ScriptedProvenance.from_fixture_ref(mem_obs.started[0].fixture_ref or "").fixture_ref == (  # type: ignore[union-attr]
            "fixtures/step-1-net.json"
        )
        assert ScriptedProvenance.from_fixture_ref(mem_obs.finished[0].fixture_ref or "").fixture_ref == (  # type: ignore[union-attr]
            "fixtures/step-1-net.json"
        )
        assert ScriptedProvenance.from_fixture_ref(mem_obs.started[1].fixture_ref or "").fixture_ref == (  # type: ignore[union-attr]
            "fixtures/step-2-reply.json"
        )
        assert ScriptedProvenance.from_fixture_ref(mem_obs.finished[1].fixture_ref or "").fixture_ref == (  # type: ignore[union-attr]
            "fixtures/step-2-reply.json"
        )

        # ALL real generation build and engine metric fields are strictly None!
        for started_rec in mem_obs.started:
            assert started_rec.model is None
            assert started_rec.model_hash is None
        for fin_rec in mem_obs.finished:
            assert fin_rec.model is None
            assert fin_rec.model_hash is None
            assert fin_rec.prompt_eval_count is None
            assert fin_rec.eval_count is None
            assert fin_rec.total_duration is None
            assert fin_rec.load_duration is None
            assert fin_rec.prompt_eval_duration is None
            assert fin_rec.eval_duration is None
            assert fin_rec.gpu_ns is None

        # SQLite `ev` view filters out all fixture model events!
        with engine.connect() as conn:
            ev_model_rows = conn.execute(
                text("SELECT count(*) FROM ev WHERE kind LIKE 'model.%'")
            ).scalar_one()
        assert ev_model_rows == 0
    finally:
        engine.dispose()


def test_scripted_provenance_round_trip_and_direct_snapshot_isolation() -> None:
    """Invariant 3 & 6: ScriptedProvenance round-trips losslessly; direct attempt() isolates snapshots."""
    prov = ScriptedProvenance(
        leaf_version="0.5",
        fixture_ref="fixtures/input-A.json?custom=keep",
        test_id="system/infra-failure/04-three-invalid-calls",
        test_hash="b" * 64,
        variant="A",
    )
    encoded = prov.to_fixture_ref()
    assert "leaf_version=0.5" in encoded
    assert "system/infra-failure/04-three-invalid-calls" in encoded
    assert ("b" * 64) in encoded
    assert ScriptedProvenance.from_fixture_ref(encoded) == prov
    assert ScriptedProvenance.from_fixture_ref("plain/ref/without-query") is None

    overridden = prov.with_fixture_ref("fixtures/step-2.json")
    assert overridden.leaf_version == "0.5"
    assert overridden.test_hash == "b" * 64
    assert ScriptedProvenance.from_fixture_ref(overridden.to_fixture_ref()) == overridden
    assert prov.to_dict()["leaf_version"] == "0.5"

    # Direct `attempt()` captures deep-copied snapshots immune to post-call mutation.
    msgs: list[BaseMessage] = [
        SystemMessage("sys"),
        HumanMessage("ask"),
    ]
    tools: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": "host.now_resources",
                "description": "now",
                "parameters": {"type": "object", "additionalProperties": False, "properties": {}},
            },
        }
    ]
    model_input = ModelInput(messages=msgs, tools=tools)
    expected_body = prepare_request(model_input, TEST_CONFIG).body

    with (
        _forbid_http_requests(),
        ScriptedAttemptClient(
            [make_scripted_tool_reply("host.now_resources", {}, call_id="direct-1")],
            config=TEST_CONFIG,
            provenance=prov,
        ) as client,
    ):
        outcome = asyncio.run(client.attempt(model_input))
        assert isinstance(outcome, Reply)
        msgs[0].content = "CORRUPTED"
        tools[0]["function"]["name"] = "CORRUPTED"
        outcome.message.tool_calls.clear()

        assert len(client.snapshots) == 1
        snap = client.snapshots[0]
        assert snap.messages[0].content == "sys"
        assert snap.tools[0]["function"]["name"] == "host.now_resources"
        assert snap.prepared.body == expected_body
        assert isinstance(snap.outcome, Reply)
        assert snap.outcome.message.tool_calls[0]["id"] == "direct-1"


# ---------------------------------------------------------------------------
# Row 5: A02–A05 parity between OllamaAttempt (MockTransport) and ScriptedAttemptClient
# ---------------------------------------------------------------------------


async def test_row05_a02_a05_parity_between_ollama_and_scripted(
    gate_qwen38: ContextBudgetGate,
) -> None:
    """Row 5: Valid & invalid host.load_profile via Ollama MockTransport & Scripted into same dispatch_turn."""

    async def _run_source(source: str, valid: bool) -> tuple[Any, LocalAgentRunState, ModelInput | None]:
        run_state = _new_local_run(thread_id=f"sess-row5-{source}-{valid}")
        work_sess = _new_work_state(f"sess-row5-{source}-{valid}")
        model_input = assemble_local_agent_input(
            run_state,
            instruction=LOCAL_INST,
            handle_catalog=available,
        )
        args = (
            copy.deepcopy(CANONICAL_VALID_LOAD_PROFILE_ARGS)
            if valid
            else copy.deepcopy(CANONICAL_INVALID_LOAD_PROFILE_ARGS)
        )
        call_id = "lp-valid-1" if valid else "lp-invalid-1"
        thinking = "Проверяю почасовой профиль CPU."
        exec_calls: list[ActionExecutionRequest] = []

        def _exec(req: ActionExecutionRequest) -> Observation:
            exec_calls.append(req)
            assert isinstance(req.parsed_model, Arguments)
            return Observation(
                data=[{"hour_utc": "00:00", "avg_pct": 24.5}],
                period=Window(start="2026-10-27T00:00:00Z", end="2026-10-28T00:00:00Z"),
                warnings=[],
                truncated=False,
            )

        if source == "ollama":
            recorder = WireRecorder(
                ollama_envelope(
                    tool_calls=[
                        {"id": call_id, "function": {"name": "host.load_profile", "arguments": args}}
                    ],
                    thinking=thinking,
                )
            )
            async with OllamaAttempt(TEST_CONFIG, transport=recorder.transport()) as ollama_client:
                outcome = await run_turn(
                    model_input,
                    context=TurnContext(
                        session_id=run_state.thread_id,
                        role="local_agent",
                        turn_id="t1",
                    ),
                    attempt_client=ollama_client,
                    context_gate=gate_qwen38,
                    admission=SessionCallBudget.for_mode("work"),
                )
            assert len(recorder.requests) == 1
        else:
            with _forbid_http_requests():
                async with ScriptedAttemptClient(
                    [
                        make_scripted_tool_reply(
                            "host.load_profile",
                            args,
                            call_id=call_id,
                            thinking=thinking,
                        )
                    ],
                    config=TEST_CONFIG,
                ) as scripted_client:
                    outcome = await run_turn(
                        model_input,
                        context=scripted_client.bind_context(
                            session_id=run_state.thread_id,
                            role="local_agent",
                            turn_id="t1",
                        ),
                        attempt_client=scripted_client,
                        context_gate=gate_qwen38,
                        admission=SessionCallBudget.for_mode("work"),
                    )

        decision = dispatch_turn(
            outcome,
            state=run_state,
            session_state=work_sess,
            tools=model_input.tools,
            executor=_exec,
        )
        assert len(exec_calls) == (1 if valid else 0)
        next_input = assemble_local_agent_input(
            run_state,
            instruction=LOCAL_INST,
            handle_catalog=available,
        )
        return decision, run_state, next_input

    # 1. Valid host.load_profile -> BOTH sources admit identically!
    dec_ollama_ok, _, next_ollama_ok = await _run_source("ollama", valid=True)
    dec_scripted_ok, _, next_scripted_ok = await _run_source("scripted", valid=True)

    for dec in (dec_ollama_ok, dec_scripted_ok):
        assert dec.kind == "continue"
        assert dec.format_valid is True
        assert dec.fmt_json is True
        assert dec.fmt_schema is True
        assert dec.executed is True
        assert dec.action_name == "host.load_profile"
        assert dec.arguments == CANONICAL_VALID_LOAD_PROFILE_ARGS
    assert next_ollama_ok is not None and next_scripted_ok is not None
    assert [type(m) for m in next_ollama_ok.messages] == [type(m) for m in next_scripted_ok.messages]
    assert any(isinstance(m, ToolMessage) and m.tool_call_id == "lp-valid-1" for m in next_scripted_ok.messages)

    # 2. Invalid host.load_profile (`window.start = [...]`) -> 0 executions, `window.start` diagnostic, 0 fake ToolMessage!
    dec_ollama_bad, _, next_ollama_bad = await _run_source("ollama", valid=False)
    dec_scripted_bad, _, next_scripted_bad = await _run_source("scripted", valid=False)

    for dec, nxt in ((dec_ollama_bad, next_ollama_bad), (dec_scripted_bad, next_scripted_bad)):
        assert dec.kind == "retry"
        assert dec.format_valid is False
        assert dec.fmt_json is True
        assert dec.fmt_schema is False
        assert dec.executed is False
        assert dec.problem is not None and dec.problem.path == "window.start"
        assert nxt is not None
        assert "window.start" in str(nxt.messages[0].content)
        assert not any(isinstance(m, ToolMessage) for m in nxt.messages)
        assert any(
            isinstance(m, HumanMessage) and isinstance(m.content, str) and m.content.startswith(REJECTED_ACTION_MARKER)
            for m in nxt.messages
        )
    assert next_ollama_bad is not None and next_scripted_bad is not None
    assert next_ollama_bad.messages[0].content == next_scripted_bad.messages[0].content


# ---------------------------------------------------------------------------
# Row 6: A06 session call ceilings (100 work & 400 add; valid, invalid, network->timeout)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "ceiling"),
    [("work", WORK_SESSION_CALL_LIMIT), ("add", ADD_SESSION_CALL_LIMIT)],
)
async def test_row06_a06_model_call_ceiling_work_and_add(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
    mode: Any,
    ceiling: int,
) -> None:
    """Row 6: 99->100 (work) & 399->400 (add) across roles: format_valid True / False / None, 0 execs."""
    # First prove multi-role shared counting on one SessionCallBudget (e.g. orchestrator+local / inspector+curator).
    shared_budget = SessionCallBudget.for_mode(mode, used=ceiling - 3)
    roles_pair = ("orchestrator", "local_agent") if mode == "work" else ("inspector", "curator")
    async with ScriptedAttemptClient(
        [
            make_scripted_tool_reply("answer", {"text": "r1"}, call_id="mr1"),
            make_scripted_tool_reply("answer", {"text": "r2"}, call_id="mr2"),
        ],
        config=TEST_CONFIG,
    ) as multi_role_client:
        runner_mr = TurnRunner(multi_role_client, gate_qwen38, admission=shared_budget)
        for idx, role_name in enumerate(roles_pair, start=1):
            await runner_mr.run_turn(
                build_short_control_input(),
                context=multi_role_client.bind_context(
                    session_id=f"sess-mr-{mode}",
                    role=role_name,  # type: ignore[arg-type]
                    turn_id=f"t-mr-{idx}",
                ),
            )
    assert shared_budget.used == ceiling - 1
    assert shared_budget.remaining == 1

    # Now run all 3 boundary cases (valid -> True, invalid schema -> False, network->timeout -> None).
    cases: list[tuple[str, int, list[Any], bool | None]] = []
    if mode == "work":
        cases = [
            (
                "valid",
                ceiling - 1,
                [
                    make_scripted_tool_reply(
                        "answer-user",
                        {"text": "Итог по web-01: CPU 24 % в 07:00 UTC."},
                        call_id="ceil-work-ok",
                    )
                ],
                True,
            ),
            (
                "invalid",
                ceiling - 1,
                [
                    make_scripted_tool_reply(
                        "answer-user",
                        {"text": 12345},  # schema error: text must be str
                        call_id="ceil-work-bad",
                    )
                ],
                False,
            ),
            (
                "net_timeout",
                ceiling - 2,
                [
                    make_scripted_failure("network", "ECONNRESET on 99th", elapsed_ns=10_000),
                    make_scripted_failure("timeout", "120s timeout on 100th", elapsed_ns=120_000_000_000),
                ],
                None,
            ),
        ]
    else:
        cases = [
            (
                "valid",
                ceiling - 1,
                [
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "web-shop-01",
                            "short-desc": "Веб-сервер витрины заказов на Ubuntu 24.04.",
                            "tags-short-desc": {
                                "host": "Ubuntu 24.04 LTS, 4 vCPU, 8 ГБ RAM",
                                "web": "Nginx HTTPS для shop.example",
                            },
                        },
                        call_id="ceil-add-ok",
                    )
                ],
                True,
            ),
            (
                "invalid",
                ceiling - 1,
                [
                    make_scripted_tool_reply(
                        "confirmation",
                        {"server-name": "web-shop-01"},  # missing required short-desc & tags-short-desc
                        call_id="ceil-add-bad",
                    )
                ],
                False,
            ),
            (
                "net_timeout",
                ceiling - 2,
                [
                    make_scripted_failure("network", "ECONNRESET on 399th", elapsed_ns=10_000),
                    make_scripted_failure("timeout", "120s timeout on 400th", elapsed_ns=120_000_000_000),
                ],
                None,
            ),
        ]

    for case_name, start_used, steps, expected_format_valid in cases:
        engine = create_sqlite_engine(f"sqlite:///{tmp_path / f'row06_{mode}_{case_name}.sqlite'}")
        create_schema(engine)
        store = JournalStore(engine, env="eval")
        sid = f"sess-row6-{mode}-{case_name}"
        store.open_session(sid, mode=mode)

        graph_state: WorkGraphState | AddGraphState
        if mode == "work":
            work_st = _new_work_state(sid)
            model_input = assemble_orchestrator_input(work_st, instruction=ORCH_INST)
            graph_state = work_st
            role: Any = "orchestrator"
        else:
            add_st = _new_add_curator_state(sid)
            model_input = assemble_curator_input(add_st, instruction=CUR_INST)
            graph_state = add_st
            role = "curator"

        budget = SessionCallBudget.for_mode(mode, used=start_used)
        turn_observer = JournalStoreTurnObserver(store)
        dispatch_sink = JournalStoreDispatchSink(store)
        executions = 0

        def _should_not_execute(_req: ActionExecutionRequest) -> Any:
            nonlocal executions
            executions += 1
            return "forbidden"

        try:
            with _forbid_http_requests():
                async with ScriptedAttemptClient(
                    steps,
                    config=TEST_CONFIG,
                    leaf_version="0.5",
                    fixture_ref=f"tests/row06-{mode}-{case_name}.json",
                ) as client:
                    runner = TurnRunner(
                        client,
                        gate_qwen38,
                        admission=budget,
                        observer=turn_observer,
                        utc_now=_step_utc_clock(),
                    )
                    mc_id = f"mc-{mode}-{case_name}"
                    outcome = await runner.run_turn(
                        model_input,
                        context=client.bind_context(
                            session_id=sid,
                            role=role,
                            turn_id="t-ceiling",
                            model_call_id=mc_id,
                        ),
                    )
                    assert budget.used == ceiling
                    assert budget.remaining == 0

                    # Thin A06 ceiling dispatch seam: pass `at_model_call_ceiling=(budget.remaining == 0)`.
                    decision = dispatch_turn(
                        outcome,
                        state=graph_state,
                        tools=model_input.tools,
                        executor=_should_not_execute,
                        at_model_call_ceiling=(budget.remaining == 0),
                        event_sink=dispatch_sink,
                        meta=TurnMetadata(session_id=sid, turn_id="t-ceiling", model_call_id=mc_id),
                    )
                    store.close_session(sid, reason=decision.close_reason or "model_limit")

                    assert decision.kind == "close"
                    assert decision.close_reason == "model_limit"
                    assert decision.format_valid is expected_format_valid
                    assert decision.executed is False
                    assert executions == 0

                    # Any attempt to send past ceiling is refused before sending (0 sends past cap!).
                    extra = await runner.run_turn(
                        model_input,
                        context=client.bind_context(
                            session_id=sid,
                            role=role,
                            turn_id="t-past-ceiling",
                            model_call_id=f"{mc_id}-extra",
                        ),
                    )
                    assert isinstance(extra, NotSent)
                    assert extra.reason == "model_call_limit"
                    assert extra.attempts_sent == 0
                    assert budget.used == ceiling

            # Verify SQLite state!
            events = store.list_events(scope_kind="session", scope_id=sid)
            closed_ev = [e for e in events if e.kind == "session.closed"]
            assert len(closed_ev) == 1 and closed_ev[0].payload["reason"] == "model_limit"
            assert [e for e in events if e.kind in ("tool.started", "tool.finished")] == []

            with Session(engine) as sql_sess:
                mdv = sql_sess.get(ModelDispatchValidationRow, ("session", sid, mc_id))
            if expected_format_valid is None:
                assert mdv is None
                finished_events = [
                    e for e in events if e.kind == "model.finished" and e.model_call_id == mc_id
                ]
                assert len(finished_events) == 2
                assert finished_events[-1].payload["status"] == "timeout"
                assert finished_events[-1].payload["format_valid"] is None
            else:
                assert mdv is not None
                assert mdv.format_valid == (1 if expected_format_valid else 0)
                assert mdv.executed == 0
        finally:
            engine.dispose()


# ---------------------------------------------------------------------------
# Row 7: A06 Stop while awaiting admission (`[]`) and mid-imitation (`[Reply]`)
# ---------------------------------------------------------------------------


async def test_row07_a06_stop_before_admission_and_mid_attempt(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """Row 7 (Invariants 2, 5): Stop awaiting admission (0 spend, []) vs mid-attempt (1 spend, [Reply])."""
    sample = build_short_control_input()

    # --- 7a: Stop while awaiting admission with empty queue [] ---
    engine_a = create_sqlite_engine(f"sqlite:///{tmp_path / 'row07a.sqlite'}")
    create_schema(engine_a)
    store_a = JournalStore(engine_a, env="eval")
    store_a.open_session("sess-stop-wait", mode="work")

    admission_waiting = asyncio.Event()
    never_release = asyncio.Event()
    inner_budget_a = SessionCallBudget.for_mode("work")

    class _BlockingAdmission:
        async def request_attempt(self, request: AdmissionRequest) -> AdmissionPermit | None:
            admission_waiting.set()
            await never_release.wait()
            return await inner_budget_a.request_attempt(request)

    try:
        with _forbid_http_requests():
            async with ScriptedAttemptClient(
                [],
                config=TEST_CONFIG,
                leaf_version="0.5",
                fixture_ref="tests/row07-stop-before-admission.json",
            ) as client_a:
                runner_a = TurnRunner(
                    client_a,
                    gate_qwen38,
                    admission=_BlockingAdmission(),
                    observer=JournalStoreTurnObserver(store_a),
                    utc_now=_step_utc_clock(),
                )
                task_a = asyncio.create_task(
                    runner_a.run_turn(
                        sample,
                        context=client_a.bind_context(
                            session_id="sess-stop-wait",
                            role="orchestrator",
                            turn_id="t-stop-a",
                            model_call_id="mc-stop-a",
                        ),
                    )
                )
                await asyncio.wait_for(admission_waiting.wait(), timeout=3.0)
                # Accept Stop while awaiting admission!
                inner_budget_a.stop()
                task_a.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task_a
                store_a.close_session("sess-stop-wait", reason="stopped")

            assert inner_budget_a.used == 0
            assert client_a.snapshots == ()
            assert client_a.consumed_count == 0
            assert client_a.remaining == 0

        events_a = store_a.list_events(scope_kind="session", scope_id="sess-stop-wait")
        assert [e for e in events_a if e.kind.startswith("model.")] == []
        assert [e.payload["reason"] for e in events_a if e.kind == "session.closed"] == ["stopped"]
    finally:
        engine_a.dispose()

    # --- 7b: Stop mid-imitation on the final (100th) permitted send with 1-element queue [Reply] ---
    engine_b = create_sqlite_engine(f"sqlite:///{tmp_path / 'row07b.sqlite'}")
    create_schema(engine_b)
    store_b = JournalStore(engine_b, env="eval")
    store_b.open_session("sess-stop-mid", mode="work")

    started_mid = asyncio.Event()
    block_mid = asyncio.Event()
    budget_b = SessionCallBudget.for_mode("work", used=WORK_SESSION_CALL_LIMIT - 1)
    executed_b = 0

    try:
        with _forbid_http_requests():
            step_mid = ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "answer-user",
                    {"text": "Не должно быть выдано после Stop."},
                    call_id="stop-mid-reply",
                ),
                on_started=started_mid,
                wait_event=block_mid,
            )
            async with ScriptedAttemptClient(
                [step_mid],
                config=TEST_CONFIG,
                leaf_version="0.5",
                fixture_ref="tests/row07-stop-mid-imitation.json",
            ) as client_b:
                runner_b = TurnRunner(
                    client_b,
                    gate_qwen38,
                    admission=budget_b,
                    observer=JournalStoreTurnObserver(store_b),
                    utc_now=_step_utc_clock(),
                )
                task_b = asyncio.create_task(
                    runner_b.run_turn(
                        sample,
                        context=client_b.bind_context(
                            session_id="sess-stop-mid",
                            role="orchestrator",
                            turn_id="t-stop-b",
                            model_call_id="mc-stop-b",
                        ),
                    )
                )
                await asyncio.wait_for(started_mid.wait(), timeout=3.0)
                # Accept Stop mid-imitation!
                budget_b.stop()
                task_b.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task_b
                store_b.close_session("sess-stop-mid", reason="stopped")

            # Spend == 1 (99 -> 100), 0 retries, 0 executions, snapshot records cancelled, queue empty!
            assert budget_b.used == WORK_SESSION_CALL_LIMIT
            assert executed_b == 0
            assert len(client_b.snapshots) == 1
            assert client_b.snapshots[0].outcome == "cancelled"
            assert client_b.remaining == 0

        events_b = store_b.list_events(scope_kind="session", scope_id="sess-stop-mid")
        model_evs = [e for e in events_b if e.kind.startswith("model.")]
        assert [e.kind for e in model_evs] == ["model.started", "model.finished"]
        assert model_evs[1].payload["status"] == "cancelled"
        assert model_evs[1].payload["format_valid"] is None
        assert model_evs[1].is_fixture is True
        assert [e.payload["reason"] for e in events_b if e.kind == "session.closed"] == ["stopped"]
    finally:
        engine_b.dispose()


# ---------------------------------------------------------------------------
# Row 8: H01/H02 through Group A (Observation.bounded with I-2 counter -> ToolMessage -> ContextGate)
# ---------------------------------------------------------------------------


async def test_row08_h01_h02_through_a_bounded_observation_and_full_count(
    gate_qwen38: ContextBudgetGate,
) -> None:
    """Row 8: Real H02 Observation.bounded(I-2 counter, 2000) -> A02/A05 ToolMessage -> I-2 full count."""
    text_counter = load_text_token_counter(QWEN38_27B_PROFILE)

    period = Window(start="2026-10-27T00:00:00Z", end="2026-10-28T00:00:00Z")
    warnings = [
        "Покрытие метрик CPU: 2026-10-27T00:00:00Z..2026-10-27T23:59:00Z; часть минут агрегирована."
    ]
    raw_rows: list[dict[str, Any]] = [
        {
            "bucket": f"2026-10-27T{(idx // 60) % 24:02d}:{idx % 60:02d}:00Z",
            "avg_pct": round(20.0 + (idx % 50) * 0.5, 1),
            "p95_pct": round(50.0 + (idx % 40) * 0.7, 1),
            "max_pct": round(70.0 + (idx % 25) * 0.8, 1),
            "top_process": f"nginx-worker-{idx}",
        }
        for idx in range(250)
    ]
    long_obs = Observation(data=raw_rows, period=period, warnings=warnings, truncated=False)
    assert text_counter(long_obs.wire()) > 2000

    # 1. Bound with REAL I-2 GGUF text token counter (limit=2000).
    bounded_obs = long_obs.bounded(count_tokens=text_counter, limit=2000)
    assert bounded_obs.truncated is True
    assert bounded_obs.period == period
    assert bounded_obs.warnings == warnings
    assert 0 < len(bounded_obs.data) < len(raw_rows)
    # Every retained row is a WHOLE unmodified prefix row (never split mid-row!).
    assert bounded_obs.data == raw_rows[: len(bounded_obs.data)]
    bounded_wire = bounded_obs.wire()
    bounded_tokens = text_counter(bounded_wire)
    assert bounded_tokens <= 2000

    # 2. Run turn 1 via real LocalAgentRunState + real H01 `available` + real A05 `dispatch_turn`.
    run_state = _new_local_run(thread_id="sess-row8", tags=("host", "web"))
    work_sess = _new_work_state("sess-row8")
    turn1_input = assemble_local_agent_input(run_state, instruction=LOCAL_INST, handle_catalog=available)
    thinking_marker = "Нужно изучить почасовой профиль CPU по ограниченной сводке H02."

    with _forbid_http_requests():
        async with ScriptedAttemptClient(
            [
                make_scripted_tool_reply(
                    "host.load_profile",
                    CANONICAL_VALID_LOAD_PROFILE_ARGS,
                    call_id="h02-call-row8",
                    thinking=thinking_marker,
                )
            ],
            config=TEST_CONFIG,
        ) as client:
            outcome = await run_turn(
                turn1_input,
                context=client.bind_context(
                    session_id="sess-row8",
                    role="local_agent",
                    turn_id="t1",
                    run_id=run_state.run_id,
                ),
                attempt_client=client,
                context_gate=gate_qwen38,
                admission=SessionCallBudget.for_mode("work"),
            )

    decision = dispatch_turn(
        outcome,
        state=run_state,
        session_state=work_sess,
        tools=turn1_input.tools,
        executor=lambda _req: bounded_obs,
    )
    assert decision.kind == "continue" and decision.executed is True
    assert decision.tool_message is not None
    assert decision.tool_message.name == "host.load_profile"
    assert decision.tool_message.tool_call_id == "h02-call-row8"
    assert decision.tool_message.content == bounded_wire

    # 3. Assemble turn 2 input with full H01 schemas (`host` + `web`) and verify I-1 wire + I-2 full token count!
    turn2_input = assemble_local_agent_input(run_state, instruction=LOCAL_INST, handle_catalog=available)
    expected_handle_names = set(available("local", ("host", "web")).keys())
    actual_tool_names = {t["function"]["name"] for t in turn2_input.tools}
    assert expected_handle_names.issubset(actual_tool_names)
    assert {"answer", "escalate"}.issubset(actual_tool_names)

    prepared_full = prepare_request(turn2_input, TEST_CONFIG)
    ai_wire = prepared_full.payload["messages"][-2]
    tool_wire = prepared_full.payload["messages"][-1]
    assert ai_wire["role"] == "assistant"
    assert ai_wire["thinking"] == thinking_marker
    assert ai_wire["tool_calls"][0]["id"] == "h02-call-row8"
    assert tool_wire["role"] == "tool"
    assert tool_wire["tool_name"] == "host.load_profile"
    assert tool_wire["tool_call_id"] == "h02-call-row8"
    assert tool_wire["content"] == bounded_wire

    # Full context gate counts ALL messages + thinking + ToolMessage + full H01 tool schemas!
    full_budget = gate_qwen38.check_prepared(prepared_full)
    no_tools_budget = gate_qwen38.check_request(
        ModelInput(messages=turn2_input.messages, tools=()),
        TEST_CONFIG,
    )
    assert full_budget.allowed is True
    assert full_budget.input_tokens > no_tools_budget.input_tokens
    assert full_budget.input_tokens > bounded_tokens


# ---------------------------------------------------------------------------
# Row 9: U02/U05 network retry -> plain text instead of tool -> A03 -> SQLite before next turn
# ---------------------------------------------------------------------------


async def test_row09_u02_u05_network_retry_to_text_reply_sqlite(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """Row 9 (Invariant 6): Single run_turn [network, text] -> A03 -> SQLite verified before next turn."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'row09.sqlite'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    sid = "sess-row9"
    store.open_session(sid, mode="work")

    work_state = _new_work_state(sid)
    orch_input = assemble_orchestrator_input(work_state, instruction=ORCH_INST)
    prov = ScriptedProvenance(
        leaf_version="0.5",
        fixture_ref="tests/row09-net-to-text.json",
        test_id="system/row09/net-to-text",
        variant="default",
    )
    steps: list[ScriptedStepInput] = [
        make_scripted_failure("network", "ECONNRESET attempt 1", elapsed_ns=12_000),
        make_scripted_raw_reply(
            content="На сервере web-01 всё нормально (текст вместо вызова тулзы).",
            thinking="Попытка 2 после сетевого повтора — ошибочно возвращаю текст.",
            elapsed_ns=24_000,
        ),
    ]

    try:
        with _forbid_http_requests():
            async with ScriptedAttemptClient(steps, config=TEST_CONFIG, provenance=prov) as client:
                runner = TurnRunner(
                    client,
                    gate_qwen38,
                    admission=SessionCallBudget.for_mode("work"),
                    observer=JournalStoreTurnObserver(store),
                    utc_now=_step_utc_clock(),
                )
                mc_id = "mc-row9-single"
                outcome = await runner.run_turn(
                    orch_input,
                    context=client.bind_context(
                        session_id=sid,
                        role="orchestrator",
                        turn_id="turn-1",
                        model_call_id=mc_id,
                        prompt_hash=hash_prompt_instruction(ORCH_INST),
                        expected_tool=True,
                    ),
                )
                assert isinstance(outcome, Reply)

                # Immediately dispatch through real A03/A05 + JournalStoreDispatchSink BEFORE next turn!
                decision = dispatch_turn(
                    outcome,
                    state=work_state,
                    tools=orch_input.tools,
                    event_sink=JournalStoreDispatchSink(store),
                    meta=TurnMetadata(session_id=sid, turn_id="turn-1", model_call_id=mc_id),
                )
                assert decision.kind == "retry"
                assert decision.format_valid is False
                assert decision.fmt_json is False
                assert decision.fmt_schema is False
                assert decision.executed is False

        # Inspect SQLite directly BEFORE any next turn!
        events = store.list_events(scope_kind="session", scope_id=sid)
        model_events = [e for e in events if e.kind.startswith("model.")]
        assert [(e.kind, e.attempt_no, e.model_call_id) for e in model_events] == [
            ("model.started", 1, mc_id),
            ("model.finished", 1, mc_id),
            ("model.started", 2, mc_id),
            ("model.finished", 2, mc_id),
        ]
        for ev in model_events:
            assert ev.is_fixture is True
            assert ev.fixture_ref is not None
            parsed_prov = ScriptedProvenance.from_fixture_ref(ev.fixture_ref)
            assert parsed_prov == prov
            assert ev.payload["model"] is None
            assert ev.payload["model_hash"] is None

        fin1 = model_events[1]
        fin2 = model_events[3]
        assert fin1.payload["status"] == "network"
        assert fin1.payload["output"] is None
        assert fin1.payload["thinking"] is None
        assert fin1.payload["format_valid"] is None

        assert fin2.payload["status"] == "ok"
        assert fin2.payload["expected_tool"] is True
        assert "текст вместо вызова" in fin2.payload["output"]["content"]

        # Verify joined effective format_valid per attempt directly in SQLite (attempt 1=NULL, attempt 2=0/False)!
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT
                        je.attempt_no,
                        json_extract(je.payload, '$.status') AS status,
                        json_extract(je.payload, '$.expected_tool') AS expected_tool,
                        COALESCE(json_extract(je.payload, '$.format_valid'), mdv.format_valid) AS eff_valid
                    FROM journal_events AS je
                    LEFT JOIN model_dispatch_validations AS mdv
                        ON je.scope_kind = mdv.scope_kind
                       AND je.scope_id = mdv.scope_id
                       AND je.model_call_id = mdv.model_call_id
                       AND json_extract(je.payload, '$.status') = 'ok'
                    WHERE je.scope_id = :sid AND je.kind = 'model.finished'
                    ORDER BY je.attempt_no ASC
                    """
                ),
                {"sid": sid},
            ).fetchall()
            ev_view_count = conn.execute(
                text("SELECT count(*) FROM ev WHERE kind = 'model.finished'")
            ).scalar_one()

        assert rows == [
            (1, "network", 1, None),
            (2, "ok", 1, 0),
        ]
        assert ev_view_count == 0
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Row 10: A06 & U05 pre-send refusals (57,345 overflow & tokenizer exception)
# ---------------------------------------------------------------------------


async def test_row10_a06_u05_preflight_overflow_and_counter_exception(
    gate_qwen38: ContextBudgetGate,
    overflow_57345_input: ModelInput,
    tmp_path: Path,
) -> None:
    """Row 10: Separate chats for 57,345 overflow & counter TokenizationError -> 0 sends, internal_error."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'row10.sqlite'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")

    try:
        # --- Chat 1: Context overflow by 1 token (57,345) ---
        sid1 = "sess-row10-overflow"
        store.open_session(sid1, mode="work")
        state1 = _new_work_state(sid1)
        budget1 = SessionCallBudget.for_mode("work")
        client1 = ScriptedAttemptClient(
            [make_scripted_tool_reply("answer-user", {"text": "never sent"}, call_id="never-1")],
            config=TEST_CONFIG,
            leaf_version="0.5",
            fixture_ref="tests/row10-overflow.json",
        )
        runner1 = TurnRunner(
            client1,
            gate_qwen38,
            admission=budget1,
            observer=JournalStoreTurnObserver(store),
            utc_now=_step_utc_clock(),
        )
        with _forbid_http_requests():
            out1 = await runner1.run_turn(
                overflow_57345_input,
                context=client1.bind_context(
                    session_id=sid1,
                    role="orchestrator",
                    turn_id="t1",
                    model_call_id="mc-row10-ovf",
                ),
            )
        assert out1 == NotSent(reason="context_overflow", input_tokens=57345, attempts_sent=0)
        dec1 = dispatch_turn(out1, state=state1, tools=build_tools("orchestrator"))
        assert dec1.kind == "close" and dec1.close_reason == "internal_error"
        store.close_session(sid1, reason="internal_error")
        assert budget1.used == 0
        assert client1.remaining == 1

        evs1 = store.list_events(scope_kind="session", scope_id=sid1)
        model_evs1 = [e for e in evs1 if e.kind.startswith("model.")]
        assert [e.kind for e in model_evs1] == ["model.preflight"]
        assert model_evs1[0].payload["sent"] is False
        assert model_evs1[0].payload["reason"] == "context_overflow"
        assert model_evs1[0].payload["input_tokens"] == 57345
        assert model_evs1[0].is_fixture is True
        assert [e.payload["reason"] for e in evs1 if e.kind == "session.closed"] == ["internal_error"]

        # --- Chat 2: Token counter raises TokenizationError before length is obtained ---
        sid2 = "sess-row10-counter-err"
        store.open_session(sid2, mode="work")
        budget2 = SessionCallBudget.for_mode("work")
        client2 = ScriptedAttemptClient(
            [make_scripted_tool_reply("answer-user", {"text": "never sent"}, call_id="never-2")],
            config=TEST_CONFIG,
            leaf_version="0.5",
            fixture_ref="tests/row10-tokenize-error.json",
        )

        class _FailingCounterGate:
            def check_prepared(
                self,
                prepared: PreparedRequest,
                *,
                num_ctx: int | None = None,
                num_predict: int | None = None,
            ) -> ContextBudgetResult:
                _ = (prepared, num_ctx, num_predict)
                raise TokenizationError(
                    "Verified GGUF tokenizer failed to encode rendered prompt",
                    step="tokenize",
                    input_tokens=None,
                )

        runner2 = TurnRunner(
            client2,
            _FailingCounterGate(),
            admission=budget2,
            observer=JournalStoreTurnObserver(store),
            utc_now=_step_utc_clock(),
        )
        with _forbid_http_requests(), pytest.raises(TokenizationError) as exc_info:
            await runner2.run_turn(
                build_short_control_input(),
                context=client2.bind_context(
                    session_id=sid2,
                    role="orchestrator",
                    turn_id="t1",
                    model_call_id="mc-row10-tok",
                ),
            )

        assert exc_info.value.step == "tokenize"
        assert exc_info.value.input_tokens is None
        assert budget2.used == 0
        assert client2.remaining == 1

        # Graph boundary handles preflight exception via real U02 `record_system_error_safe`!
        err_outcome = store.record_system_error_safe(
            scope_kind="session",
            scope_id=sid2,
            step=exc_info.value.step,
            detail=str(exc_info.value),
            exception_type=type(exc_info.value).__name__,
            context={"input_tokens": exc_info.value.input_tokens},
            role="orchestrator",
            turn_id="t1",
            model_call_id="mc-row10-tok",
        )
        assert err_outcome.persisted is True
        assert err_outcome.close_reason == "internal_error"

        evs2 = store.list_events(scope_kind="session", scope_id=sid2)
        assert [e for e in evs2 if e.kind.startswith("model.")] == []
        sys_errs = [e for e in evs2 if e.kind == "system.error"]
        assert len(sys_errs) == 1
        assert sys_errs[0].payload["step"] == "tokenize"
        assert "Verified GGUF tokenizer failed" in sys_errs[0].payload["detail"]
        assert sys_errs[0].payload["context"]["input_tokens"] is None
        assert [e.payload["reason"] for e in evs2 if e.kind == "session.closed"] == ["internal_error"]
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Row 11: U03–U05 Real FastAPI REST/SSE + thinking isolation + mid-turn SSE drop & reconnect
# ---------------------------------------------------------------------------


async def test_row11_u03_u05_thinking_isolation_and_sse_reconnect(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """Row 11: Unique marker ONLY in thinking; drop SSE mid-turn & reconnect -> isolated from public API."""
    thinking_canary = "UNIQUE-THINKING-ONLY-CANARY-I4-99412"
    public_reply_text = "Диагностика web-01 завершена: загрузка CPU 24 % по замеру 2026-10-27T07:00:00Z."

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'row11.sqlite'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")

    attempt_started = asyncio.Event()
    allow_reply = asyncio.Event()

    scripted_client = ScriptedAttemptClient(
        [
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "answer-user",
                    {"text": public_reply_text},
                    call_id="row11-answer",
                    thinking=thinking_canary,
                    elapsed_ns=9_500,
                ),
                on_started=attempt_started,
                wait_event=allow_reply,
                fixture_ref="tests/row11-thinking-sse.json",
            )
        ],
        config=TEST_CONFIG,
        leaf_version="0.5",
        fixture_ref="tests/row11-thinking-sse.json",
    )

    class _ScriptedTurnGraphRunner:
        """Thin U04 SessionGraphRunner bridging real TurnRunner + ScriptedAttemptClient + dispatch_turn."""

        def __init__(self) -> None:
            self._stats: dict[str, ThreadExecutionStats] = {}

        async def start(
            self,
            *,
            session_id: str,
            mode: Any,
            initial_state: Mapping[str, Any],
            runtime: SessionRuntimeContext,
        ) -> GraphStepResult:
            _ = mode
            self._stats[session_id] = ThreadExecutionStats(thread_id=session_id, starts=1)
            prompt_text = str(initial_state.get("user_prompt", "Проверь web-01"))
            await runtime.emit_status("Собираю данные по серверу…", can_stop=True, code="working")

            work_state = WorkGraphState.start(
                thread_id=session_id,
                prompt=prompt_text,
                received_at="2026-10-27T07:00:00Z",
                servers=[
                    {
                        "server-name": "web-01",
                        "ip": "10.0.1.10",
                        "user": "ops",
                        "tags": ["host", "web"],
                        "short-desc": "Сайт кафе",
                        "tags-short-desc": {"host": "Ubuntu 24.04", "web": "Nginx"},
                    }
                ],
            )
            orch_input = assemble_orchestrator_input(work_state, instruction=ORCH_INST)
            budget = SessionCallBudget.for_mode("work")
            turn_runner = TurnRunner(
                scripted_client,
                gate_qwen38,
                admission=budget,
                observer=JournalStoreTurnObserver(runtime.journal),
            )
            mc_id = "mc-row11-1"
            outcome = await turn_runner.run_turn(
                orch_input,
                context=scripted_client.bind_context(
                    session_id=session_id,
                    role="orchestrator",
                    turn_id="turn-1",
                    model_call_id=mc_id,
                ),
            )
            decision = dispatch_turn(
                outcome,
                state=work_state,
                tools=orch_input.tools,
                event_sink=JournalStoreDispatchSink(runtime.journal),
                meta=TurnMetadata(session_id=session_id, turn_id="turn-1", model_call_id=mc_id),
            )
            assert decision.action_name == "answer-user"
            assert decision.arguments is not None
            reply_text = str(decision.arguments["text"])
            return GraphCompletedResult(
                close_reason="answer_limit",
                assistant_reply_before_close=reply_text,
                final_message="Чат завершён.",
                final_speaker="system",
            )

        async def resume(
            self,
            *,
            session_id: str,
            mode: Any,
            graph_input: Mapping[str, Any],
            runtime: SessionRuntimeContext,
        ) -> GraphStepResult:
            raise AssertionError("Unexpected resume in single-turn test")

        def get_thread_stats(self, session_id: str) -> ThreadExecutionStats:
            return self._stats.get(session_id, ThreadExecutionStats(thread_id=session_id))

    app = create_app(
        engine=engine,
        journal=store,
        runner=_ScriptedTurnGraphRunner(),
        sse_keepalive_seconds=2.0,
    )

    try:
        async with (
            _run_live_uvicorn(app) as base_url,
            httpx.AsyncClient(base_url=base_url, timeout=httpx.Timeout(10.0)) as http_client,
        ):
            # 1. Create work session and submit prompt.
            r_create = await http_client.post(
                "/sessions",
                json={"mode": "work", "command_id": "cmd-row11-create"},
            )
            assert r_create.status_code == 200
            sid = r_create.json()["session_id"]

            w0 = (await http_client.get(f"/sessions/{sid}")).json()["pending"]["id"]
            r_prompt = await http_client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "cmd-row11-prompt",
                    "input": {"kind": "prompt", "wait_id": w0, "text": "Какая нагрузка на web-01?"},
                },
            )
            assert r_prompt.status_code == 200

            # 2. Wait until scripted model attempt is actively in-flight (mid-turn)!
            await asyncio.wait_for(attempt_started.wait(), timeout=3.0)

            # 3. Connect SSE stream 1, receive status frame, then DELIBERATELY drop SSE mid-turn!
            stream1_frames: list[dict[str, Any]] = []
            async with http_client.stream("GET", f"/sessions/{sid}/events?after=0") as stream1:
                assert stream1.status_code == 200
                async for frame in _iter_sse_frames(stream1):
                    stream1_frames.append(frame)
                    if frame["event"] == "status":
                        break  # Drop SSE while model attempt is still in-flight!

            assert any(f["event"] == "status" for f in stream1_frames)
            last_seq_before_drop = stream1_frames[-1]["id"]
            assert isinstance(last_seq_before_drop, int)

            # 4. Release the scripted reply while NO SSE client is connected -> session continues & finishes!
            allow_reply.set()
            await app.state.services.session_manager.wait_for_background_step(sid, timeout=5.0)

            # 5. Reconnect SSE stream 2 using `Last-Event-ID` cursor -> receives remaining public events!
            stream2_frames: list[dict[str, Any]] = []
            async with http_client.stream(
                "GET",
                f"/sessions/{sid}/events",
                headers={"Last-Event-ID": str(last_seq_before_drop)},
            ) as stream2:
                assert stream2.status_code == 200
                async for frame in _iter_sse_frames(stream2):
                    stream2_frames.append(frame)

            assert all(f["id"] > last_seq_before_drop for f in stream2_frames)
            assert any(
                f["event"] == "message"
                and f["data"]["speaker"] == "assistant"
                and f["data"]["text"] == public_reply_text
                for f in stream2_frames
            )
            assert stream2_frames[-1]["event"] == "closed"

            # 6. Fetch session snapshot & registry via public REST API + user archive from JournalStore.
            snapshot_json = json.dumps((await http_client.get(f"/sessions/{sid}")).json(), ensure_ascii=False)
            registry_json = json.dumps((await http_client.get("/sessions")).json(), ensure_ascii=False)
            archive = store.get_session_archive(sid)
            archive_json = json.dumps([ev.data for ev in archive.events], ensure_ascii=False)
            sse_all_json = json.dumps(stream1_frames + stream2_frames, ensure_ascii=False)

            # Assert marker is ABSENT from ALL public surfaces (SSE, snapshot, registry, user archive)!
            assert thinking_canary not in sse_all_json
            assert thinking_canary not in snapshot_json
            assert thinking_canary not in registry_json
            assert thinking_canary not in archive_json
            assert public_reply_text in archive_json

            # Assert marker IS PRESENT in SQLite technical journal!
            tech_events = store.list_events(scope_kind="session", scope_id=sid, kind="model.finished")
            assert len(tech_events) == 1
            assert tech_events[0].payload["thinking"] == thinking_canary
            assert tech_events[0].is_fixture is True
            scripted_client.assert_complete()
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Row 12: E05 real v0.5 system package + missing fixture incomplete + real model vs fixture handle
# ---------------------------------------------------------------------------


async def test_row12_e05_system_turn_missing_fixture_and_real_model_fixture_handle(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """Row 12 (Invariants 5, 6): Real v0.5 package turn, missing input -> incomplete, real model + stub handle."""
    tests_dir = default_repo_root() / "tests"

    # --- 12a: Real v0.5 system package turn (`network` -> valid `answer-user`) ---
    pkg = load_test_package(tests_dir, "system/model-budget/cap")
    assert pkg.executable is True
    assert pkg.computed_test_hash is not None and len(pkg.computed_test_hash) == 64

    readiness = check_eval_variant_ready(pkg, "work", leaf_version=EVAL_FORMAT_VERSION)
    assert readiness.is_ready is True
    assert readiness.status == "ready"
    assert readiness.model_error is False
    prov = readiness.provenance
    assert prov.leaf_version == EVAL_FORMAT_VERSION
    assert prov.test_id == "system/model-budget/cap"
    assert prov.test_hash == pkg.computed_test_hash
    assert prov.variant == "work"
    assert prov.fixture_ref == "fixtures/input-work.json"

    variant_data = pkg.variants["work"].input_data
    assert variant_data is not None

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'row12.sqlite'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    sid_sys = "sess-row12-system"
    store.open_session(sid_sys, mode="work")

    work_state = WorkGraphState.start(
        thread_id=sid_sys,
        prompt=str(variant_data["user_prompt"]),
        received_at=str(variant_data["now"]),
        servers=variant_data["sqlite_records"],
    )
    orch_input = assemble_orchestrator_input(work_state, instruction=ORCH_INST)

    spec = ScriptedScenarioSpec(
        provenance=prov,
        steps=(
            ScriptedStep(
                outcome=make_scripted_failure("network", "ECONNRESET in system turn", elapsed_ns=11_000),
                label="sys-net-1",
            ),
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "answer-user",
                    {"text": "Сводка по серверам сформирована корректно."},
                    call_id="sys-answer-1",
                    thinking="Повтор после сетевого сбоя — возвращаю валидный answer-user.",
                    elapsed_ns=18_000,
                ),
                label="sys-reply-2",
            ),
        ),
        required_fixtures=(pkg.leaf_dir / "fixtures/input-work.json",),
        input_payload=variant_data,
    )

    try:
        with _forbid_http_requests():
            async with ScriptedAttemptClient.from_spec(spec, config=TEST_CONFIG) as client:
                runner = TurnRunner(
                    client,
                    gate_qwen38,
                    admission=SessionCallBudget.for_mode("work"),
                    observer=JournalStoreTurnObserver(store),
                    utc_now=_step_utc_clock(),
                )
                mc_sys = "mc-row12-sys"
                outcome = await runner.run_turn(
                    orch_input,
                    context=client.bind_context(
                        session_id=sid_sys,
                        role="orchestrator",
                        turn_id="turn-1",
                        model_call_id=mc_sys,
                    ),
                )
                assert isinstance(outcome, Reply)
                dec = dispatch_turn(
                    outcome,
                    state=work_state,
                    tools=orch_input.tools,
                    event_sink=JournalStoreDispatchSink(store),
                    meta=TurnMetadata(session_id=sid_sys, turn_id="turn-1", model_call_id=mc_sys),
                )
                assert dec.format_valid is True
                assert dec.action_name == "answer-user"
                assert client.remaining == 0

        sys_model_evs = [
            e
            for e in store.list_events(scope_kind="session", scope_id=sid_sys)
            if e.kind in ("model.started", "model.finished")
        ]
        assert len(sys_model_evs) == 4  # attempt 1 (network) + attempt 2 (ok)
        for ev in sys_model_evs:
            assert ev.is_fixture is True
            assert ev.model_call_id == mc_sys
            assert ev.payload["model"] is None
            assert ev.payload["model_hash"] is None
            assert ev.fixture_ref is not None
            parsed = ScriptedProvenance.from_fixture_ref(ev.fixture_ref)
            assert parsed == prov

        # --- 12b: Missing mandatory input fixture -> `incomplete`, 0 model calls! ---
        broken_tests_root = tmp_path / "broken_tests"
        broken_leaf = broken_tests_root / "system/model-budget/cap"
        shutil.copytree(pkg.leaf_dir, broken_leaf)
        (broken_leaf / "fixtures/input-work.json").unlink()

        broken_pkg = load_test_package(broken_tests_root, "system/model-budget/cap", inventory_hashes={})
        broken_check = check_eval_variant_ready(broken_pkg, "work", leaf_version=EVAL_FORMAT_VERSION)
        assert broken_check.status == "incomplete"
        assert broken_check.is_ready is False
        assert broken_check.model_error is False
        assert any("input-work.json" in m for m in broken_check.missing_fixtures)

        broken_spec = ScriptedScenarioSpec(
            provenance=broken_check.provenance,
            steps=spec.steps,
            required_fixtures=(broken_leaf / "fixtures/input-work.json",),
            input_payload=broken_pkg.variants["work"].input_data,
        )
        direct_check = check_scripted_fixtures(broken_spec)
        assert direct_check.status == "incomplete"
        assert direct_check.model_error is False

        budget_never_used = SessionCallBudget.for_mode("work")
        with pytest.raises(ScriptedFixtureMissingError) as missing_exc:
            require_scripted_fixture(broken_spec)
        assert missing_exc.value.status == "incomplete"
        assert missing_exc.value.model_error is False
        with pytest.raises(ScriptedFixtureMissingError):
            ScriptedAttemptClient.from_spec(broken_spec, config=TEST_CONFIG)
        assert budget_never_used.used == 0

        # --- 12c (Invariant 6): REAL model (`is_fixture=False`) + stubbed handle (`is_fixture=True`) ---
        sid_real = "sess-row12-real-model-stub-handle"
        store.open_session(sid_real, mode="work")
        run_state = _new_local_run(thread_id=sid_real, tags=("host",))
        la_input = assemble_local_agent_input(run_state, instruction=LOCAL_INST, handle_catalog=available)

        build_id = RunBuildIdentity.from_profile(
            QWEN38_27B_PROFILE,
            TEST_CONFIG,
            runtime_tag_digest="sha256:live-ollama-digest-row12",
        )
        recorder = WireRecorder(
            ollama_envelope(
                tool_calls=[
                    {
                        "id": "real-call-1",
                        "function": {
                            "name": "host.load_profile",
                            "arguments": copy.deepcopy(CANONICAL_VALID_LOAD_PROFILE_ARGS),
                        },
                    }
                ],
                thinking="Реальный кандидат вызывает host.load_profile.",
                usage={
                    "prompt_eval_count": 321,
                    "eval_count": 42,
                    "total_duration": 800_000_000,
                    "load_duration": 5_000_000,
                    "prompt_eval_duration": 200_000_000,
                    "eval_duration": 595_000_000,
                },
            )
        )
        stub_obs = Observation(
            data=[{"hour_utc": "07:00", "avg_pct": 24.0}],
            period=Window(start="2026-10-27T00:00:00Z", end="2026-10-28T00:00:00Z"),
            warnings=[],
            truncated=False,
        )

        async with OllamaAttempt(TEST_CONFIG, transport=recorder.transport()) as real_client:
            real_runner = TurnRunner(
                real_client,
                gate_qwen38,
                build_identity=build_id,
                admission=SessionCallBudget.for_mode("work"),
                observer=JournalStoreTurnObserver(store),
                utc_now=_step_utc_clock(),
            )
            mc_real = "mc-row12-real"
            real_outcome = await real_runner.run_turn(
                la_input,
                context=TurnContext(
                    session_id=sid_real,
                    role="local_agent",
                    turn_id="t1",
                    model_call_id=mc_real,
                    run_id=run_state.run_id,
                    env="eval",
                    is_fixture=False,
                ),
            )
        assert isinstance(real_outcome, Reply)

        real_dec = dispatch_turn(
            real_outcome,
            state=run_state,
            tools=la_input.tools,
            executor=lambda _req: stub_obs,
            event_sink=JournalStoreDispatchSink(store),
            meta=TurnMetadata(
                session_id=sid_real,
                turn_id="t1",
                model_call_id=mc_real,
                run_id=run_state.run_id,
                is_fixture=True,
                fixture_ref="fixtures/stub-handle-load-profile.json",
            ),
        )
        assert real_dec.kind == "continue" and real_dec.executed is True

        real_events = store.list_events(scope_kind="session", scope_id=sid_real)
        m_started = [e for e in real_events if e.kind == "model.started"]
        m_finished = [e for e in real_events if e.kind == "model.finished"]
        t_finished = [e for e in real_events if e.kind == "tool.finished"]
        assert len(m_started) == 1 and len(m_finished) == 1 and len(t_finished) == 1

        # Real model observation keeps real build identity & is_fixture=False!
        assert m_started[0].is_fixture is False and m_started[0].fixture_ref is None
        assert m_started[0].payload["model"] == build_id.model_tag
        assert m_started[0].payload["model_hash"] == build_id.model_hash
        assert m_finished[0].is_fixture is False and m_finished[0].fixture_ref is None
        assert m_finished[0].payload["model"] == build_id.model_tag
        assert m_finished[0].payload["model_hash"] == build_id.model_hash
        assert m_finished[0].payload["prompt_eval_count"] == 321
        assert m_finished[0].payload["eval_count"] == 42

        # ONLY the stubbed handle's tool.finished carries is_fixture=True + fixture_ref!
        assert t_finished[0].is_fixture is True
        assert t_finished[0].fixture_ref == "fixtures/stub-handle-load-profile.json"

        # Real model observation IS included in candidate `ev` view, while scripted rows are excluded!
        with engine.connect() as conn:
            ev_count = conn.execute(
                text("SELECT count(*) FROM ev WHERE kind = 'model.finished'")
            ).scalar_one()
        assert ev_count == 1
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Deliverable Verification: Executable `scripted_examples` & All Queue Patterns
# ---------------------------------------------------------------------------


async def test_scripted_examples_module_and_all_queue_patterns(
    gate_qwen38: ContextBudgetGate,
) -> None:
    """Verify `scripted_examples` runs end-to-end and every queue builder matches real Group A rules."""
    # 1. Direct async execution of all example workflows with 0 HTTP calls.
    with _forbid_http_requests():
        summary = await run_all_examples()
    assert summary["basic_journal_demo"]["attempts_sent"] == 2
    assert summary["basic_journal_demo"]["http_requests"] == 0
    assert summary["patterns_consumed"]["three_invalid_calls"] == 3
    assert summary["patterns_consumed"]["ten_over_quota_calls"] == 10

    # 2. Prove `build_ten_over_quota_calls_queue()` drives real Group A A05 to `tool_limit`!
    run_state = _new_local_run(thread_id="sess-ex-quota", tags=("host",))
    work_sess = _new_work_state("sess-ex-quota")
    run_state.quotas.read_remaining = 0
    la_tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
    with _forbid_http_requests():
        async with ScriptedAttemptClient(
            build_ten_over_quota_calls_queue(),
            config=TEST_CONFIG,
        ) as client:
            runner = TurnRunner(client, gate_qwen38, admission=SessionCallBudget.for_mode("work"))
            la_input = assemble_local_agent_input(run_state, instruction=LOCAL_INST, handle_catalog=available)
            last_decision = None
            for idx in range(1, 11):
                out = await runner.run_turn(
                    la_input,
                    context=client.bind_context(session_id="sess-ex-quota", role="local_agent", turn_id=f"t{idx}"),
                )
                last_decision = dispatch_turn(
                    out,
                    state=run_state,
                    session_state=work_sess,
                    tools=la_tools,
                    executor=lambda _req: (_ for _ in ()).throw(AssertionError("must not execute")),
                )
                assert last_decision.format_valid is True
                assert last_decision.executed is False
            assert last_decision is not None
            assert last_decision.kind == "close"
            assert last_decision.close_reason == "tool_limit"

    # 3. Prove clarifying questions & confirmation/deny builders pass real Group A schema checks!
    orch_state = _new_work_state("sess-ex-q")
    orch_q_steps = build_clarifying_questions_queue(role="orchestrator", question_count=1, follow_with_answer=False)
    dec_q = dispatch_turn(orch_q_steps[0].outcome, state=orch_state, tools=build_tools("orchestrator"))
    assert dec_q.kind == "wait" and dec_q.action_name == "ask-user" and dec_q.format_valid is True

    cur_state = _new_add_curator_state("sess-ex-cur")
    card_steps = build_confirmation_cards_queue(revisions=1, end_with_deny=True)
    dec_card = dispatch_turn(card_steps[0].outcome, state=cur_state, tools=build_tools("curator"))
    assert dec_card.kind == "wait" and dec_card.action_name == "confirmation" and dec_card.format_valid is True
    cur_state2 = _new_add_curator_state("sess-ex-deny")
    dec_deny = dispatch_turn(card_steps[1].outcome, state=cur_state2, tools=build_tools("curator"))
    assert dec_deny.kind == "close" and dec_deny.close_reason == "deny" and dec_deny.format_valid is True

    # 4. Also verify inspector input assembly + scripted client compatibility (all 4 roles!).
    insp_state = AddGraphState.from_admitted_form(
        thread_id="sess-ex-insp",
        form={"conn-ip": "10.0.2.30", "conn-user": "audit", "description": "Test"},
        checklist="1. Hardware",
    )
    insp_input = assemble_inspector_input(insp_state, instruction=INSP_INST, handle_catalog=available)
    async with ScriptedAttemptClient(
        [make_scripted_tool_reply("insp.hardware", {}, call_id="insp-1")],
        config=TEST_CONFIG,
    ) as insp_client:
        insp_out = await run_turn(
            insp_input,
            context=insp_client.bind_context(session_id="sess-ex-insp", role="inspector", turn_id="t1"),
            attempt_client=insp_client,
            context_gate=gate_qwen38,
            admission=SessionCallBudget.for_mode("add"),
        )
        assert isinstance(insp_out, Reply)

    # 5. Subprocess CLI execution of `python -m examples.inference.scripted_examples` exits 0!
    env = dict(os.environ)
    env["LANGSMITH_TRACING"] = "false"
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "examples.inference.scripted_examples",
        cwd=str(default_repo_root()),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=60.0)
    stdout_text = stdout_bytes.decode("utf-8")
    stderr_text = stderr_bytes.decode("utf-8")
    assert proc.returncode == 0, f"stderr:\n{stderr_text}\nstdout:\n{stdout_text}"
    assert "0 HTTP calls" in stdout_text
