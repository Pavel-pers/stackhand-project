"""Wave A-13 (`O-04`): Real LangGraph replay seams verification (100% CPU-only, zero LangGraph mocks).

Covers:
- `04.2` / `O-04-T01`: `seed_work_graph_at_wait_prompt` on clean `InMemorySaver` (verified on
  `langgraph==1.3.1` for both direct `Command(resume=...)` and `enter_interrupt=True`, and for both
  full `WorkLangGraphState` dicts and raw `work_state` dicts), Q1 non-re-execution, quota/history
  preservation, two-pass repeatability, and strict `ValueError`/`TypeError` rejection on bad snapshots.
- `04.2`: Deterministic zero-arg factories (`run_id_factory`, `turn_id_factory`,
  `model_call_id_factory`, `call_id_factory`, `wait_id_factory`, `operation_id_factory`,
  `server_id_factory`, `clock_fn`) and `make_replay_sequence_factory` strict exhaustion across
  `work_graph`, `local_agent`, `add_graph`, and U02 journal sinks.
- `04.5` / `O-04-T02` / `03.5`: Context-aware `replay_handle_handler` receiving full
  `HandleReplayCallContext` in both `LocalHandleDispatcher` (`work_graph` + `local_agent`) and
  `InspectorHandleDispatcher` (`add_graph`), early `validate_handle_arguments` `invalid-param`
  returning `is_fixture=False, fixture_ref=None` with 0 cursor calls, strict exception propagation
  without falling back to live `HandleExecutor` or swallowing into `internal_error`, plus backward
  compatibility for `FixtureHandleOverride(context_handler=...)`.
- `04.5` / `O-04-T04`: Pre-delegate SSH `TransportFailure` via `host_reader_factory` (no
  `delegate_handler`, no real SSH keys) -> parent `delegate` `HandleError(code="infra")` with 0
  subgraph entries vs successful `before_delegate` -> real `local_agent` subgraph returning
  `HandleError` correlated to exact `(run_id, parent_call_id)`.
- `04.6` / `O-04-T05`: Full 4-stage `add_graph` pass (`inspector_turn` -> `verify_manifest_rights`
  -> `install_toolkit` -> `save_server`) with `ReplaySentinelCredentials` under both
  `host_reader_factory` and `rights_rechecker` offline replay adapters, while `credentials=None`
  continues to close with `internal_error`.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from stackhand.agents import (
    REPLAY_SENTINEL_DB_KEY,
    ActionExecutionRequest,
    AddGraphDeps,
    FixtureHandleOverride,
    HandleExecutionOutput,
    HandleReplayCallContext,
    InMemoryAgentRunSink,
    InMemoryDispatchEventSink,
    InMemoryRoleTurnEventSink,
    LocalHandleDispatcher,
    ReplaySentinelCredentials,
    ReplaySequenceExhaustedError,
    ReplaySequenceFactory,
    SeededWaitPromptSnapshot,
    WorkGraphDeps,
    compile_add_graph,
    compile_work_graph,
    make_replay_sequence_factory,
    seed_work_graph_at_wait_prompt,
    work_state_from_dict,
)
from stackhand.app.graph_adapter import InstallReceipt
from stackhand.app.install import RightsRecheckResult
from stackhand.handles import (
    HandleError,
    HandleExecutor,
    HostReader,
    HostRuntimeContext,
    Observation,
    TransportFailure,
    Window,
)
from stackhand.inference import (
    QWEN38_27B_PROFILE,
    RAW_TOOL_CALLS_KEY,
    PreparedRequest,
    Reply,
    ScriptedAttemptClient,
    ScriptedStep,
    ScriptedStepInput,
    TurnRunner,
    make_scripted_tool_reply,
)
from stackhand.observability.replay_bundle import (
    StrictReplayIdQueue,
    StrictSequenceClock,
)

from .helpers_a03 import get_real_qwen38_gate, make_sqlite_env
from .helpers_a06 import PlainNonReconcilableInstaller, build_host_only_manifest, ready_records_for

# ---------------------------------------------------------------------------
# Strict Offline Test Doubles (Zero SSH, Zero Live Model Calls)
# ---------------------------------------------------------------------------


def _make_i06_client(
    steps: Sequence[ScriptedStepInput],
    *,
    fixture_ref: str = "o04-replay-seams",
) -> ScriptedAttemptClient:
    return ScriptedAttemptClient(
        steps,
        config=QWEN38_27B_PROFILE.to_model_config(seed=42),
        fixture_ref=fixture_ref,
    )


def _reply_without_call_id(name: str, args: Mapping[str, Any]) -> Reply:
    """Reply omitting tool-call ID so `call_id_factory` allocates a deterministic local ID."""
    raw_call = {
        "type": "function",
        "function": {"name": name, "arguments": dict(args)},
    }
    msg = AIMessage(
        content="",
        tool_calls=[{"name": name, "args": dict(args), "id": "", "type": "tool_call"}],
        additional_kwargs={RAW_TOOL_CALLS_KEY: [raw_call]},
        response_metadata={"done_reason": "stop", "prompt_eval_count": 200, "eval_count": 32},
    )
    return Reply(message=msg, elapsed_ns=5_000_000)


class _ExplodingHandleExecutor(HandleExecutor):
    """Spy `HandleExecutor` proving offline replay NEVER falls back to live handle execution."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []

    async def execute(self, name: str, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        self.calls.append(name)
        raise AssertionError(f"Live HandleExecutor.execute({name!r}) must NEVER be called in replay!")

    async def execute_with_telemetry(self, name: str, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        self.calls.append(name)
        raise AssertionError(
            f"Live HandleExecutor.execute_with_telemetry({name!r}) must NEVER be called in replay!"
        )


class _OfflineHostReader(HostReader):
    """Offline `HostReader` test double recording `before_delegate` and `recheck_install_rights`."""

    def __init__(
        self,
        *,
        before_delegate_outcomes: Sequence[Exception | None] = (None,),
        recheck_error: Exception | None = None,
    ) -> None:
        self._outcomes = list(before_delegate_outcomes)
        self._recheck_error = recheck_error
        self.before_delegate_calls: int = 0
        self.recheck_calls: list[tuple[tuple[str, ...], float]] = []

    async def before_delegate(
        self,
        timeout_s: float = 30.0,
        *,
        attempt_observer: Any = None,
    ) -> None:
        _ = (timeout_s, attempt_observer)
        idx = self.before_delegate_calls
        self.before_delegate_calls += 1
        outcome = self._outcomes[idx] if idx < len(self._outcomes) else None
        if outcome is not None:
            raise outcome

    async def recheck_install_rights(
        self,
        selected_tags: Iterable[str],
        policies_by_tag: Any,
        *,
        timeout_s: float = 30.0,
        attempt_observer: Any = None,
    ) -> None:
        _ = (policies_by_tag, attempt_observer)
        self.recheck_calls.append((tuple(selected_tags), timeout_s))
        if self._recheck_error is not None:
            raise self._recheck_error


class _OfflineRightsRechecker:
    """Offline `RightsRechecker` double accepting `ReplaySentinelCredentials`."""

    def __init__(self, *, ok: bool = True, code: str | None = None, detail: str = "") -> None:
        self._ok = ok
        self._code = code
        self._detail = detail
        self.calls: list[tuple[Any, tuple[str, ...]]] = []

    async def recheck(self, credentials: Any, supported_tags: Sequence[str]) -> RightsRecheckResult:
        self.calls.append((credentials, tuple(supported_tags)))
        return RightsRecheckResult(ok=self._ok, code=self._code, detail=self._detail)


def _sample_servers_wire() -> list[dict[str, Any]]:
    return [
        {
            "server-name": "web-1",
            "ip": "192.0.2.10",
            "user": "stackhand",
            "short-desc": "Фронтенд и API сервер",
            "tags": ["host", "web"],
            "tags-short-desc": {"host": "Ubuntu 24.04", "web": "Nginx reverse proxy"},
        }
    ]


def _sample_local_projection() -> dict[str, Any]:
    return {
        "server-name": "web-1",
        "ip": "192.0.2.10",
        "user": "stackhand",
        "full-desc": "Основной веб-сервер web-1.",
        "tags": ["host", "web"],
        "tags-full-desc": {"host": "Ubuntu 24.04 LTS, 4 vCPU", "web": "Nginx 1.24"},
    }


def _make_utc_series(start: datetime, count: int, *, step_s: int = 5) -> list[datetime]:
    return [start + timedelta(seconds=i * step_s) for i in range(count)]


# ---------------------------------------------------------------------------
# 1. `04.2` Strict Sequence Factory (`make_replay_sequence_factory`)
# ---------------------------------------------------------------------------


def test_make_replay_sequence_factory_strict_order_and_exhaustion() -> None:
    """`make_replay_sequence_factory` emits items strictly in order and raises `LookupError` on exhaustion."""
    seq = make_replay_sequence_factory(["run-a", "run-b"], label="run_ids")
    assert seq.label == "run_ids"
    assert seq.total == 2
    assert seq.consumed == 0
    assert seq.remaining == 2

    assert seq() == "run-a"
    assert seq.consumed == 1
    assert seq.remaining == 1

    assert seq() == "run-b"
    assert seq.consumed == 2
    assert seq.remaining == 0

    with pytest.raises(ReplaySequenceExhaustedError, match="run_ids") as exc_info:
        seq()
    assert isinstance(exc_info.value, LookupError)

    empty: ReplaySequenceFactory[str] = make_replay_sequence_factory((), label="empty_clock")
    with pytest.raises(LookupError, match="empty_clock"):
        empty()


# ---------------------------------------------------------------------------
# 2. `04.2` / `O-04-T01`: Seed Work Graph at `wait_prompt` & Repeat 2nd Prompt
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("enter_interrupt", "use_raw_work_state"),
    [
        (False, False),
        (True, False),
        (False, True),
    ],
)
async def test_04_2_o04_t01_seed_work_graph_at_wait_prompt_and_repeat_second_prompt(
    tmp_path: Path,
    enter_interrupt: bool,
    use_raw_work_state: bool,
) -> None:
    """04.2 / O-04-T01: Seed Q1 snapshot into clean `InMemorySaver`, inspect before resume, run ONLY Q2 twice."""
    session_id = f"sess-o04-t01-{int(enter_interrupt)}-{int(use_raw_work_state)}"

    # --- Phase 1: Produce genuine post-Q1 snapshot paused at `wait_prompt` ---
    q1_obs = Observation(
        observed_at="2026-04-10T09:00:00Z",
        data=[{"cpu_pct": 14.2, "mem_pct": 41.0}],
    )
    q1_client = _make_i06_client(
        [
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "web-1", "prompt": "Проверь CPU сейчас."},
                    call_id="q1-call-del",
                )
            ),
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "host.now_resources",
                    {},
                    call_id="q1-call-read",
                )
            ),
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "answer",
                    {"text": "CPU 14.2%, память 41%."},
                    call_id="q1-call-ans",
                )
            ),
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "answer-user",
                    {"text": "Первый ответ: нагрузка web-1 в норме (CPU 14.2%)."},
                    call_id="q1-call-final",
                )
            ),
        ],
        fixture_ref="o04-t01-q1",
    )
    q1_reader = _OfflineHostReader(before_delegate_outcomes=(None,))
    q1_clock = make_replay_sequence_factory(
        _make_utc_series(datetime(2026, 4, 10, 9, 0, 0, tzinfo=UTC), 40),
        label="q1_clock",
    )
    q1_deps = WorkGraphDeps(
        turn_runner=TurnRunner(q1_client, get_real_qwen38_gate(), utc_now=q1_clock),
        server_resolver=[{"server_id": "srv-web-1", "server-name": "web-1", "ip": "192.0.2.10", "tags": ["host", "web"]}],
        local_agent_projection_loader=lambda _target: _sample_local_projection(),
        host_reader_factory=lambda _target, _creds: q1_reader,
        replay_handle_handler=lambda _ctx: HandleExecutionOutput(
            result=q1_obs,
            is_fixture=True,
            fixture_ref="replay:q1:ev-1",
        ),
        transport_credentials=ReplaySentinelCredentials(label="q1_seed"),
        run_id_factory=make_replay_sequence_factory(["run-q1-01"], label="q1_runs"),
        wait_id_factory=make_replay_sequence_factory(["wait-q1-prompt"], label="q1_waits"),
        clock_fn=q1_clock,
    )
    q1_graph = compile_work_graph(q1_deps, checkpointer=InMemorySaver())
    q1_cfg = {"configurable": {"thread_id": session_id}}
    q1_out = await q1_graph.ainvoke(
        {
            "session_id": session_id,
            "initial_prompt": "Как дела на web-1?",
            "initial_prompt_received_at": "2026-04-10T09:00:00Z",
            "servers": _sample_servers_wire(),
        },
        config=q1_cfg,
    )
    q1_client.assert_complete()
    assert "__interrupt__" in q1_out
    q1_snapshot_state = (await q1_graph.aget_state(q1_cfg)).values
    seed_input: Mapping[str, Any] = (
        q1_snapshot_state["work_state"] if use_raw_work_state else q1_snapshot_state
    )

    # --- Phase 2: Replay ONLY Q2 twice in TWO clean InMemorySavers ---
    async def _run_clean_q2_replay(db_name: str) -> dict[str, Any]:
        engine, _repo, journal = make_sqlite_env(tmp_path, db_name)
        try:
            scenario_base = datetime(2026, 4, 10, 12, 30, 0, tzinfo=UTC)
            q2_clock = make_replay_sequence_factory(
                _make_utc_series(scenario_base, 80, step_s=3),
                label=f"{db_name}_clock",
            )
            q2_run_ids = make_replay_sequence_factory(["run-q2-01"], label="q2_run_ids")
            q2_turn_ids = make_replay_sequence_factory(
                ["q2-turn-1", "q2-turn-2", "run-q2-01:t1", "run-q2-01:t2", "q2-turn-3"],
                label="q2_turn_ids",
            )
            q2_mc_ids = make_replay_sequence_factory(
                ["mc-q2-1", "mc-q2-2", "mc-q2-3", "mc-q2-4", "mc-q2-5"],
                label="q2_mc_ids",
            )
            q2_call_ids = make_replay_sequence_factory(["local-cid-q2-ask"], label="q2_call_ids")
            q2_wait_ids = make_replay_sequence_factory(
                ["wait-q2-question", "wait-q2-prompt"],
                label="q2_wait_ids",
            )

            q2_obs = Observation(
                observed_at="2026-04-10T12:30:05Z",
                data=[{"path": "/var", "used_pct": 78.5}],
            )
            seen_prompts_in_first_q2_call: list[str] = []

            async def _verify_q2_context(prepared: PreparedRequest, _attempt_no: int) -> None:
                body_text = prepared.body.decode("utf-8")
                seen_prompts_in_first_q2_call.append(body_text)
                # Q1 prompt & Q1 answer MUST still be present in orchestrator history!
                assert "Как дела на web-1?" in body_text
                assert "Первый ответ: нагрузка web-1 в норме" in body_text
                assert "Проверь место на диске web-1." in body_text

            q2_client = _make_i06_client(
                [
                    # 1. Orchestrator asks clarifying question (without call_id -> uses call_id_factory!)
                    ScriptedStep(
                        outcome=_reply_without_call_id(
                            "ask-user",
                            {"question": "Какой раздел проверить на web-1?"},
                        ),
                        before_return=_verify_q2_context,
                    ),
                    # 2. Orchestrator delegates after engineer reply
                    ScriptedStep(
                        outcome=make_scripted_tool_reply(
                            "delegate",
                            {"server-name": "web-1", "prompt": "Проверь занятость /var."},
                            call_id="q2-call-del",
                        )
                    ),
                    # 3. Local agent reads handle
                    ScriptedStep(
                        outcome=make_scripted_tool_reply(
                            "host.path_size",
                            {"path": "/var"},
                            call_id="q2-call-read",
                        )
                    ),
                    # 4. Local agent answers
                    ScriptedStep(
                        outcome=make_scripted_tool_reply(
                            "answer",
                            {"text": "Раздел /var занят на 78.5%."},
                            call_id="q2-call-local-ans",
                        )
                    ),
                    # 5. Orchestrator delivers 2nd final reply -> next wait_prompt
                    ScriptedStep(
                        outcome=make_scripted_tool_reply(
                            "answer-user",
                            {"text": "Второй ответ: /var на web-1 занят на 78.5%."},
                            call_id="q2-call-final",
                        )
                    ),
                ],
                fixture_ref="o04-t01-q2",
            )
            spy_executor = _ExplodingHandleExecutor()
            q2_reader = _OfflineHostReader(before_delegate_outcomes=(None,))
            replay_contexts: list[HandleReplayCallContext] = []

            def _replay_handle(ctx: HandleReplayCallContext) -> HandleExecutionOutput:
                replay_contexts.append(ctx)
                assert ctx.run_id == "run-q2-01"
                assert ctx.call_id == "q2-call-read"
                assert ctx.parent_call_id == "q2-call-del"
                assert ctx.handle_name == "host.path_size"
                assert ctx.arguments == {"path": "/var"}
                return HandleExecutionOutput(
                    result=q2_obs,
                    is_fixture=True,
                    fixture_ref="replay:q2:ev-42",
                )

            agent_sink = InMemoryAgentRunSink()
            turn_sink = InMemoryRoleTurnEventSink()
            q2_deps = WorkGraphDeps(
                turn_runner=TurnRunner(q2_client, get_real_qwen38_gate(), utc_now=q2_clock),
                journal=journal,
                agent_run_sink=agent_sink,
                turn_sink=turn_sink,
                handle_executor=spy_executor,
                server_resolver=[
                    {
                        "server_id": "srv-web-1",
                        "server-name": "web-1",
                        "ip": "192.0.2.10",
                        "tags": ["host", "web"],
                    }
                ],
                local_agent_projection_loader=lambda _target: _sample_local_projection(),
                host_reader_factory=lambda _target, _creds: q2_reader,
                replay_handle_handler=_replay_handle,
                transport_credentials=ReplaySentinelCredentials(label="q2_replay"),
                run_id_factory=q2_run_ids,
                turn_id_factory=q2_turn_ids,
                model_call_id_factory=q2_mc_ids,
                call_id_factory=q2_call_ids,
                wait_id_factory=q2_wait_ids,
                clock_fn=q2_clock,
            )
            fresh_graph = compile_work_graph(q2_deps, checkpointer=InMemorySaver())
            fresh_cfg = {"configurable": {"thread_id": session_id}}

            seeded = await seed_work_graph_at_wait_prompt(
                fresh_graph,
                fresh_cfg,
                seed_input,
                expected_wait_id="wait-q1-prompt",
                enter_interrupt=enter_interrupt,
            )
            assert isinstance(seeded, SeededWaitPromptSnapshot)
            assert seeded.next_nodes == ("wait_prompt",)
            assert seeded.wait_kind == "prompt"
            assert seeded.wait_id == "wait-q1-prompt"
            assert seeded.quotas.delegate_remaining == 14
            assert seeded.quotas.ask_user_remaining == 7
            assert seeded.quotas.final_reply_remaining == 2
            assert seeded.delivered_final_replies == 1
            assert seeded.history_len == 2  # Q1 delegate + Q1 delivered answer
            assert seeded.session_model_calls == 4
            assert q2_client.http_requests_count == 0
            assert q2_reader.before_delegate_calls == 0
            if enter_interrupt:
                assert len(seeded.interrupts) == 1
                assert seeded.interrupts[0].value["wait_id"] == "wait-q1-prompt"

            # Send 2nd prompt via Command(resume=...) -> pauses at wait_question
            after_q2_prompt = await fresh_graph.ainvoke(
                Command(
                    resume={
                        "type": "prompt",
                        "wait_id": "wait-q1-prompt",
                        "text": "Проверь место на диске web-1.",
                    }
                ),
                config=fresh_cfg,
            )
            assert "__interrupt__" in after_q2_prompt
            q_intr = after_q2_prompt["__interrupt__"][0].value
            assert q_intr["kind"] == "question"
            assert q_intr["wait_id"] == "wait-q2-question"

            # Reply to clarifying question -> delegates -> delivers 2nd answer -> pauses at wait_prompt
            after_q2_reply = await fresh_graph.ainvoke(
                Command(
                    resume={
                        "type": "reply",
                        "wait_id": "wait-q2-question",
                        "text": "Раздел /var",
                    }
                ),
                config=fresh_cfg,
            )
            assert "__interrupt__" in after_q2_reply
            p_intr = after_q2_reply["__interrupt__"][0].value
            assert p_intr["kind"] == "prompt"
            assert p_intr["wait_id"] == "wait-q2-prompt"
            assert p_intr["reply_text"] == "Второй ответ: /var на web-1 занят на 78.5%."

            q2_client.assert_complete()
            assert q2_client.http_requests_count == 0
            assert spy_executor.calls == []
            assert q2_reader.before_delegate_calls == 1
            assert len(seen_prompts_in_first_q2_call) == 1
            assert q2_run_ids.remaining == 0
            assert q2_turn_ids.remaining == 0
            assert q2_mc_ids.remaining == 0
            assert q2_call_ids.remaining == 0
            assert q2_wait_ids.remaining == 0

            final_ws = work_state_from_dict(after_q2_reply["work_state"])
            assert final_ws.closed_reason is None
            assert final_ws.quotas.delegate_remaining == 13
            assert final_ws.quotas.ask_user_remaining == 6
            assert final_ws.quotas.final_reply_remaining == 1
            assert final_ws.quotas.delivered_final_replies == 2
            assert final_ws.session_model_calls == 9  # 4 from Q1 + 5 from Q2

            # Verify deterministic IDs and scenario clock timestamps recorded in JournalStore
            events = journal.list_events(scope_kind="session", scope_id=session_id)
            assert len(events) > 0
            for ev in events:
                ev_dt = datetime.fromisoformat(ev.ts)
                assert ev_dt >= scenario_base
                assert ev_dt < scenario_base + timedelta(minutes=10)

            tool_finished = [e for e in events if e.kind == "tool.finished"]
            ask_finished = [e for e in tool_finished if e.payload.get("name") == "ask-user"]
            assert len(ask_finished) == 1
            assert ask_finished[0].call_id == "local-cid-q2-ask"
            assert ask_finished[0].turn_id == "q2-turn-1"
            assert ask_finished[0].model_call_id == "mc-q2-1"

            read_finished = [e for e in tool_finished if e.payload.get("name") == "host.path_size"]
            assert len(read_finished) == 1
            assert read_finished[0].run_id == "run-q2-01"
            assert read_finished[0].parent_call_id == "q2-call-del"
            assert read_finished[0].turn_id == "run-q2-01:t1"
            assert read_finished[0].model_call_id == "mc-q2-3"
            assert read_finished[0].is_fixture is True
            assert read_finished[0].fixture_ref == "replay:q2:ev-42"

            assert len(agent_sink.started) == 1
            assert agent_sink.started[0].run_id == "run-q2-01"
            assert agent_sink.started[0].parent_call_id == "q2-call-del"
            assert len(agent_sink.finished) == 1
            assert agent_sink.finished[0].run_id == "run-q2-01"

            return {
                "reply_text": p_intr["reply_text"],
                "wait_id": p_intr["wait_id"],
                "quotas": (
                    final_ws.quotas.delegate_remaining,
                    final_ws.quotas.ask_user_remaining,
                    final_ws.quotas.final_reply_remaining,
                    final_ws.quotas.delivered_final_replies,
                ),
                "session_model_calls": final_ws.session_model_calls,
                "history_len": len(final_ws.history),
                "event_signatures": [
                    (e.kind, e.turn_id, e.run_id, e.call_id, e.model_call_id, e.ts)
                    for e in events
                ],
            }
        finally:
            engine.dispose()

    run_a = await _run_clean_q2_replay("o04_t01_run_a.sqlite")
    run_b = await _run_clean_q2_replay("o04_t01_run_b.sqlite")
    assert run_a == run_b


@pytest.mark.asyncio
async def test_04_2_seed_work_graph_rejects_invalid_snapshots() -> None:
    """`seed_work_graph_at_wait_prompt` immediately rejects non-prompt waits, closed states, and wrong wait_ids."""
    client = _make_i06_client([], fixture_ref="o04-invalid-seed")
    deps = WorkGraphDeps(
        turn_runner=TurnRunner(client, get_real_qwen38_gate()),
    )
    graph = compile_work_graph(deps, checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "sess-bad-seed"}}

    base_ws: dict[str, Any] = {
        "thread_id": "sess-bad-seed",
        "initial_prompt": "Первый запрос",
        "initial_prompt_received_at": "2026-04-10T09:00:00Z",
        "servers": _sample_servers_wire(),
        "history": [],
        "quotas": {
            "delegate_remaining": 19,
            "ask_user_remaining": 7,
            "final_reply_remaining": 2,
            "delivered_final_replies": 1,
        },
        "consecutive_failures": {"consecutive_invalid": 0, "consecutive_quota_refusal": 0},
        "session_model_calls": 3,
        "wait": {
            "wait_kind": "prompt",
            "wait_target_role": "orchestrator",
            "wait_id": "wait-ok-1",
            "wait_payload": {"kind": "prompt", "wait_id": "wait-ok-1", "role": "orchestrator"},
        },
        "active_diagnostic": None,
        "closed_reason": None,
        "model_call_limit": 100,
    }

    # 1. wait_kind == "question" -> ValueError
    bad_question = {**base_ws, "wait": {**base_ws["wait"], "wait_kind": "question"}}
    with pytest.raises(ValueError, match="wait_kind='prompt'"):
        await seed_work_graph_at_wait_prompt(graph, cfg, {"work_state": bad_question})

    # 2. expected_wait_id mismatch -> ValueError
    with pytest.raises(ValueError, match="wait_id mismatch"):
        await seed_work_graph_at_wait_prompt(
            graph,
            cfg,
            {"work_state": base_ws},
            expected_wait_id="wait-other",
        )

    # 3. Missing wait -> ValueError
    with pytest.raises(ValueError, match="wait is missing"):
        await seed_work_graph_at_wait_prompt(graph, cfg, {"work_state": {**base_ws, "wait": None}})

    # 4. Empty wait_id -> ValueError
    bad_empty_id = {**base_ws, "wait": {**base_ws["wait"], "wait_id": "  "}}
    with pytest.raises(ValueError, match="non-empty string"):
        await seed_work_graph_at_wait_prompt(graph, cfg, {"work_state": bad_empty_id})

    # 5. Closed work session -> ValueError
    with pytest.raises(ValueError, match="closed work graph"):
        await seed_work_graph_at_wait_prompt(
            graph,
            cfg,
            {"work_state": {**base_ws, "closed_reason": "stopped"}},
        )

    # 6. Wrong next_route ("wait_question" or "end") -> ValueError from aget_state check
    with pytest.raises(ValueError, match="wait_prompt"):
        await seed_work_graph_at_wait_prompt(
            graph,
            cfg,
            {"work_state": base_ws, "next_route": "wait_question"},
        )
    with pytest.raises(ValueError, match="wait_prompt"):
        await seed_work_graph_at_wait_prompt(
            graph,
            cfg,
            {"work_state": base_ws, "next_route": "end"},
        )

    # 7. Mismatched prepared_wait.wait_id -> ValueError
    with pytest.raises(ValueError, match="disagrees"):
        await seed_work_graph_at_wait_prompt(
            graph,
            cfg,
            {
                "work_state": base_ws,
                "prepared_wait": {**base_ws["wait"], "wait_id": "wait-stale"},
            },
        )

    # 8. Missing thread_id / invalid types -> ValueError / TypeError
    with pytest.raises(ValueError, match="thread_id"):
        await seed_work_graph_at_wait_prompt(graph, {}, {"work_state": base_ws})
    with pytest.raises(TypeError, match="snapshot_state"):
        await seed_work_graph_at_wait_prompt(graph, cfg, "not-a-dict")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3. `04.5` / `O-04-T02`: Context-Aware `replay_handle_handler` & `03.5` Gate
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_04_5_o04_t02_context_aware_replay_handle_handler_work_and_local_agent(
    tmp_path: Path,
) -> None:
    """04.5 / O-04-T02: Two runs call `host.load_profile` (45% vs 81%) with full context; early `invalid-param` skips cursor."""
    engine, _repo, journal = make_sqlite_env(tmp_path, "o04_t02_work.sqlite")
    try:
        session_id = "sess-o04-t02-work"
        win1 = {"start": "2026-04-10T08:00:00Z", "end": "2026-04-10T09:00:00Z"}
        win2 = {"start": "2026-04-10T09:00:00Z", "end": "2026-04-10T10:00:00Z"}

        obs_45 = Observation(
            period=Window(**win1),
            data=[{"resource": "cpu", "avg_pct": 45.0}],
        )
        obs_81 = Observation(
            period=Window(**win2),
            data=[{"resource": "cpu", "avg_pct": 81.0}],
            warnings=["Сокращён вывод временного ряда"],
            truncated=True,
        )

        # Ordered replay cursor verifying (scope_id, run_id, call_id, parent_call_id, name, args, window)
        # BEFORE advancing position!
        recorded_queue: list[tuple[str, str, str, str, dict[str, Any], Observation, str]] = [
            (
                "run-1",
                "call-read-45",
                "call-del-1",
                "host.load_profile",
                {"resource": "cpu", "step": "hour", "window": win1},
                obs_45,
                "replay:mr1e:ev-10",
            ),
            (
                "run-2",
                "call-read-81",
                "call-del-2",
                "host.load_profile",
                {"resource": "cpu", "step": "hour", "window": win2},
                obs_81,
                "replay:mr1e:ev-20",
            ),
        ]
        cursor = [0]
        captured_contexts: list[HandleReplayCallContext] = []

        def _strict_replay_handler(ctx: HandleReplayCallContext) -> HandleExecutionOutput:
            captured_contexts.append(ctx)
            exp_run, exp_cid, exp_parent, exp_name, exp_args, obs, ref = recorded_queue[cursor[0]]
            assert ctx.scope_kind == "session"
            assert ctx.scope_id == session_id
            assert ctx.run_id == exp_run
            assert ctx.call_id == exp_cid
            assert ctx.parent_call_id == exp_parent
            assert ctx.server_id == "srv-web-1"
            assert ctx.role == "local"
            assert ctx.handle_name == exp_name
            assert ctx.arguments == exp_args
            cursor[0] += 1
            return HandleExecutionOutput(result=obs, is_fixture=True, fixture_ref=ref)

        client = _make_i06_client(
            [
                # Delegate #1 -> run-1
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-1", "prompt": "Собери профиль CPU за 08:00-09:00."},
                        call_id="call-del-1",
                    )
                ),
                # run-1 step 1: NUL-byte in host.path_size -> early 03.5 invalid-param (0 replay calls!)
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "host.path_size",
                        {"path": "/var/log\x00bad"},
                        call_id="call-bad-nul",
                    )
                ),
                # run-1 step 2: valid host.load_profile (45%)
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "host.load_profile",
                        {"resource": "cpu", "step": "hour", "window": win1},
                        call_id="call-read-45",
                    )
                ),
                # run-1 answer
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "answer",
                        {"text": "За 08:00-09:00 средняя CPU 45%."},
                        call_id="call-ans-1",
                    )
                ),
                # Delegate #2 -> run-2
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-1", "prompt": "Теперь профиль CPU за 09:00-10:00."},
                        call_id="call-del-2",
                    )
                ),
                # run-2 step 1: valid host.load_profile (81%, truncated=True, warnings)
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "host.load_profile",
                        {"resource": "cpu", "step": "hour", "window": win2},
                        call_id="call-read-81",
                    )
                ),
                # run-2 answer
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "answer",
                        {"text": "За 09:00-10:00 средняя CPU 81% (вывод сокращён)."},
                        call_id="call-ans-2",
                    )
                ),
                # Orchestrator final reply
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "answer-user",
                        {"text": "CPU вырос с 45% (08:00-09:00) до 81% (09:00-10:00)."},
                        call_id="call-final-t02",
                    )
                ),
            ],
            fixture_ref="o04-t02-work",
        )
        spy_executor = _ExplodingHandleExecutor()
        reader = _OfflineHostReader(before_delegate_outcomes=(None, None))
        clock = make_replay_sequence_factory(
            _make_utc_series(datetime(2026, 4, 10, 10, 5, 0, tzinfo=UTC), 100),
            label="t02_clock",
        )
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            journal=journal,
            handle_executor=spy_executor,
            server_resolver=[
                {
                    "server_id": "srv-web-1",
                    "server-name": "web-1",
                    "ip": "192.0.2.10",
                    "tags": ["host", "web"],
                }
            ],
            local_agent_projection_loader=lambda _t: _sample_local_projection(),
            host_reader_factory=lambda _t, _c: reader,
            replay_handle_handler=_strict_replay_handler,
            transport_credentials=ReplaySentinelCredentials(label="t02_work"),
            run_id_factory=make_replay_sequence_factory(["run-1", "run-2"], label="t02_runs"),
            turn_id_factory=make_replay_sequence_factory(
                [
                    "orch-t1",
                    "r1-t1",
                    "r1-t2",
                    "r1-t3",
                    "orch-t2",
                    "r2-t1",
                    "r2-t2",
                    "orch-t3",
                ],
                label="t02_turns",
            ),
            model_call_id_factory=make_replay_sequence_factory(
                [f"mc-{i}" for i in range(1, 9)],
                label="t02_mcs",
            ),
            clock_fn=clock,
        )
        graph = compile_work_graph(deps, checkpointer=InMemorySaver())
        out = await graph.ainvoke(
            {
                "session_id": session_id,
                "initial_prompt": "Сравни CPU за два соседних часа на web-1.",
                "servers": _sample_servers_wire(),
            },
            config={"configurable": {"thread_id": session_id}},
        )
        client.assert_complete()
        assert spy_executor.calls == []
        assert cursor[0] == 2
        assert len(captured_contexts) == 2
        assert captured_contexts[0].turn_id == "r1-t2"
        assert captured_contexts[0].model_call_id == "mc-3"
        assert captured_contexts[1].turn_id == "r2-t1"
        assert captured_contexts[1].model_call_id == "mc-6"
        assert out["__interrupt__"][0].value["reply_text"] == (
            "CPU вырос с 45% (08:00-09:00) до 81% (09:00-10:00)."
        )

        # Verify journal tags: early invalid-param is_fixture=False/fixture_ref=None;
        # replayed reads carry is_fixture=True + exact custom fixture_ref + truncated/warnings!
        events = journal.list_events(scope_kind="session", scope_id=session_id)
        fin_by_call = {e.call_id: e for e in events if e.kind == "tool.finished"}

        nul_ev = fin_by_call["call-bad-nul"]
        assert nul_ev.payload["outcome"] == "error"
        assert nul_ev.payload["error"]["code"] == "invalid-param"
        assert nul_ev.is_fixture is False
        assert nul_ev.fixture_ref is None

        ev_45 = fin_by_call["call-read-45"]
        assert ev_45.is_fixture is True
        assert ev_45.fixture_ref == "replay:mr1e:ev-10"
        assert ev_45.payload["result"]["data"][0]["avg_pct"] == 45.0

        ev_81 = fin_by_call["call-read-81"]
        assert ev_81.is_fixture is True
        assert ev_81.fixture_ref == "replay:mr1e:ev-20"
        assert ev_81.payload["result"]["data"][0]["avg_pct"] == 81.0
        assert ev_81.payload["result"]["truncated"] is True
        assert ev_81.payload["result"]["warnings"] == ["Сокращён вывод временного ряда"]
    finally:
        engine.dispose()

    # Also verify backward-compatible FixtureHandleOverride(context_handler=...) on LocalHandleDispatcher
    seen_override_ctx: list[HandleReplayCallContext] = []

    async def _ctx_override(ctx: HandleReplayCallContext) -> Observation:
        seen_override_ctx.append(ctx)
        return Observation(observed_at="2026-04-10T11:00:00Z", data=[{"ok": True}])

    dispatcher = LocalHandleDispatcher(
        handle_executor=_ExplodingHandleExecutor(),
        fixture_handle_overrides={
            "host.now_resources": FixtureHandleOverride(
                context_handler=_ctx_override,
                fixture_ref="fixture://ctx-override",
            )
        },
    )
    ov_out = await dispatcher.execute(
        ActionExecutionRequest(
            role="local_agent",
            name="host.now_resources",
            call_id="cid-ov-1",
            arguments={},
            scope_kind="session",
            session_id="sess-ov",
            run_id="run-ov",
            parent_call_id="parent-ov",
            turn_id="t-ov",
            model_call_id="mc-ov",
            server_id="srv-ov",
        ),
        reader=None,
        context=HostRuntimeContext(),
        server_tags=("host",),
    )
    assert ov_out.is_fixture is True
    assert ov_out.fixture_ref == "fixture://ctx-override"
    assert len(seen_override_ctx) == 1
    assert seen_override_ctx[0].role == "local"
    assert seen_override_ctx[0].run_id == "run-ov"
    assert seen_override_ctx[0].parent_call_id == "parent-ov"


@pytest.mark.asyncio
async def test_04_5_o04_t02_inspector_context_aware_replay_and_invalid_param(
    tmp_path: Path,
) -> None:
    """04.5 / 03.5: `InspectorHandleDispatcher` passes full context on 2 `insp.*` calls; NUL-byte skips cursor."""
    engine, _repo, journal = make_sqlite_env(tmp_path, "o04_t02_insp.sqlite")
    try:
        session_id = "sess-o04-t02-insp"
        captured: list[HandleReplayCallContext] = []
        responses: list[tuple[str, str, dict[str, Any], Observation, str]] = [
            (
                "cid-insp-os",
                "insp.os_packages",
                {},
                Observation(observed_at="2026-04-10T11:00:00Z", data=[{"os": "Ubuntu 24.04"}]),
                "replay:add:ev-1",
            ),
            (
                "cid-insp-path",
                "insp.path_check",
                {"path": "/etc/nginx"},
                Observation(observed_at="2026-04-10T11:00:01Z", data=[{"exists": True}]),
                "replay:add:ev-2",
            ),
        ]
        idx = [0]

        def _insp_replay(ctx: HandleReplayCallContext) -> HandleExecutionOutput:
            captured.append(ctx)
            exp_cid, exp_name, exp_args, obs, ref = responses[idx[0]]
            assert ctx.scope_kind == "session"
            assert ctx.scope_id == session_id
            assert ctx.run_id is None
            assert ctx.parent_call_id is None
            assert ctx.role == "inspector"
            assert ctx.call_id == exp_cid
            assert ctx.handle_name == exp_name
            assert ctx.arguments == exp_args
            idx[0] += 1
            return HandleExecutionOutput(result=obs, is_fixture=True, fixture_ref=ref)

        client = _make_i06_client(
            [
                # 1. NUL-byte path -> early invalid-param (0 replay calls, is_fixture=False!)
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "insp.path_check",
                        {"path": "/etc/nginx\x00bad"},
                        call_id="cid-insp-nul",
                    )
                ),
                # 2. First valid insp.* read
                ScriptedStep(
                    outcome=make_scripted_tool_reply("insp.os_packages", {}, call_id="cid-insp-os")
                ),
                # 3. Second valid insp.* read
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "insp.path_check",
                        {"path": "/etc/nginx"},
                        call_id="cid-insp-path",
                    )
                ),
                # 4. Ask user to pause cleanly
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "ask-user",
                        {"question": "Нужно ли отслеживать nginx?"},
                        call_id="cid-insp-ask",
                    )
                ),
            ],
            fixture_ref="o04-t02-insp",
        )
        spy_executor = _ExplodingHandleExecutor()
        clock = make_replay_sequence_factory(
            _make_utc_series(datetime(2026, 4, 10, 11, 0, 0, tzinfo=UTC), 60),
            label="t02_insp_clock",
        )
        deps = AddGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            journal=journal,
            handle_executor=spy_executor,
            replay_handle_handler=_insp_replay,
            transport_credentials=ReplaySentinelCredentials(label="t02_insp"),
            turn_id_factory=make_replay_sequence_factory(
                ["insp-t1", "insp-t2", "insp-t3", "insp-t4"],
                label="t02_insp_turns",
            ),
            model_call_id_factory=make_replay_sequence_factory(
                ["mc-i1", "mc-i2", "mc-i3", "mc-i4"],
                label="t02_insp_mcs",
            ),
            wait_id_factory=make_replay_sequence_factory(["wait-insp-q1"], label="t02_insp_waits"),
            clock_fn=clock,
        )
        graph = compile_add_graph(deps, checkpointer=InMemorySaver())
        out = await graph.ainvoke(
            {
                "session_id": session_id,
                "operation_id": "op-t02-insp",
                "preflight_status": "admitted",
                "form_ip": "192.0.2.50",
                "form_user": "stackhand",
                "form_description": "Веб-сервер для осмотра",
            },
            config={"configurable": {"thread_id": session_id}},
        )
        client.assert_complete()
        assert spy_executor.calls == []
        assert idx[0] == 2
        assert len(captured) == 2
        assert captured[0].turn_id == "insp-t2"
        assert captured[0].model_call_id == "mc-i2"
        assert captured[1].turn_id == "insp-t3"
        assert captured[1].model_call_id == "mc-i3"
        assert out["__interrupt__"][0].value["wait_id"] == "wait-insp-q1"

        events = journal.list_events(scope_kind="session", scope_id=session_id)
        fin = {e.call_id: e for e in events if e.kind == "tool.finished"}
        assert fin["cid-insp-nul"].payload["error"]["code"] == "invalid-param"
        assert fin["cid-insp-nul"].is_fixture is False
        assert fin["cid-insp-nul"].fixture_ref is None
        assert fin["cid-insp-os"].is_fixture is True
        assert fin["cid-insp-os"].fixture_ref == "replay:add:ev-1"
        assert fin["cid-insp-path"].is_fixture is True
        assert fin["cid-insp-path"].fixture_ref == "replay:add:ev-2"
    finally:
        engine.dispose()


class _ReplayCursorMismatchError(ValueError):
    """Domain replay mismatch error matching O-04 `ReplayMismatchError` semantics."""


@pytest.mark.asyncio
async def test_04_5_replay_handle_handler_exception_propagates_without_fallback_or_internal_error(
    tmp_path: Path,
) -> None:
    """04.5 critical: `replay_handle_handler` exceptions propagate verbatim (0 live fallback, 0 internal_error swallow)."""
    # (a) work_graph -> execute_delegate -> local_agent -> LocalHandleDispatcher
    spy_work_exec = _ExplodingHandleExecutor()
    work_sink = InMemoryDispatchEventSink()
    work_client = _make_i06_client(
        [
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "web-1", "prompt": "Сними профиль CPU."},
                    call_id="cid-del-mismatch",
                )
            ),
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "host.load_profile",
                    {
                        "resource": "cpu",
                        "step": "hour",
                        "window": {"start": "2026-04-10T01:00:00Z", "end": "2026-04-10T02:00:00Z"},
                    },
                    call_id="cid-read-mismatch",
                )
            ),
        ],
        fixture_ref="o04-exc-work",
    )

    def _failing_work_replay(ctx: HandleReplayCallContext) -> HandleExecutionOutput:
        raise _ReplayCursorMismatchError(
            f"Window mismatch for run_id={ctx.run_id} call_id={ctx.call_id}"
        )

    work_deps = WorkGraphDeps(
        turn_runner=TurnRunner(work_client, get_real_qwen38_gate()),
        event_sink=work_sink,
        handle_executor=spy_work_exec,
        server_resolver=[
            {"server_id": "srv-web-1", "server-name": "web-1", "ip": "192.0.2.10", "tags": ["host"]}
        ],
        local_agent_projection_loader=lambda _t: _sample_local_projection(),
        host_reader_factory=lambda _t, _c: _OfflineHostReader(before_delegate_outcomes=(None,)),
        replay_handle_handler=_failing_work_replay,
        transport_credentials=ReplaySentinelCredentials(label="exc_work"),
        run_id_factory=make_replay_sequence_factory(["run-mismatch-1"], label="exc_runs"),
    )
    work_graph = compile_work_graph(work_deps, checkpointer=InMemorySaver())
    with pytest.raises(
        _ReplayCursorMismatchError,
        match="Window mismatch for run_id=run-mismatch-1 call_id=cid-read-mismatch",
    ):
        await work_graph.ainvoke(
            {
                "session_id": "sess-exc-work",
                "initial_prompt": "Проверь CPU.",
                "servers": _sample_servers_wire(),
            },
            config={"configurable": {"thread_id": "sess-exc-work"}},
        )
    assert spy_work_exec.calls == []
    assert work_sink.by_kind("system.error") == []

    # (b) add_graph -> inspector_turn -> InspectorHandleDispatcher
    spy_add_exec = _ExplodingHandleExecutor()
    add_sink = InMemoryDispatchEventSink()
    add_client = _make_i06_client(
        [
            ScriptedStep(
                outcome=make_scripted_tool_reply("insp.os_packages", {}, call_id="cid-insp-exhausted")
            ),
        ],
        fixture_ref="o04-exc-add",
    )

    def _failing_insp_replay(ctx: HandleReplayCallContext) -> HandleExecutionOutput:
        raise KeyError(f"cursor exhausted for {ctx.handle_name}:{ctx.call_id}")

    add_deps = AddGraphDeps(
        turn_runner=TurnRunner(add_client, get_real_qwen38_gate()),
        event_sink=add_sink,
        handle_executor=spy_add_exec,
        replay_handle_handler=_failing_insp_replay,
        transport_credentials=ReplaySentinelCredentials(label="exc_add"),
    )
    add_graph = compile_add_graph(add_deps, checkpointer=InMemorySaver())
    with pytest.raises(KeyError, match="cursor exhausted for insp.os_packages:cid-insp-exhausted"):
        await add_graph.ainvoke(
            {
                "session_id": "sess-exc-add",
                "operation_id": "op-exc-add",
                "preflight_status": "admitted",
                "form_ip": "192.0.2.55",
                "form_user": "stackhand",
                "form_description": "Сервер для проверки проброса исключения",
            },
            config={"configurable": {"thread_id": "sess-exc-add"}},
        )
    assert spy_add_exec.calls == []
    assert add_sink.by_kind("system.error") == []

    # (c) Contrast: ordinary FixtureHandleOverride exceptions STILL map cleanly to `internal_error`!
    fix_sink = InMemoryDispatchEventSink()
    fix_client = _make_i06_client(
        [
            ScriptedStep(
                outcome=make_scripted_tool_reply("insp.os_packages", {}, call_id="cid-fix-boom")
            ),
        ],
        fixture_ref="o04-exc-fix",
    )

    async def _buggy_fixture(_args: Any, _reader: Any, _ctx: Any, _t: float) -> Observation:
        raise RuntimeError("ordinary fixture bug")

    fix_deps = AddGraphDeps(
        turn_runner=TurnRunner(fix_client, get_real_qwen38_gate()),
        event_sink=fix_sink,
        fixture_handle_overrides={"insp.os_packages": FixtureHandleOverride(handler=_buggy_fixture)},
        host_reader_factory=lambda _form, _creds: _OfflineHostReader(),
        transport_credentials=ReplaySentinelCredentials(label="fix_contrast"),
    )
    fix_graph = compile_add_graph(fix_deps, checkpointer=InMemorySaver())
    fix_out = await fix_graph.ainvoke(
        {
            "session_id": "sess-fix-boom",
            "operation_id": "op-fix-boom",
            "preflight_status": "admitted",
            "form_ip": "192.0.2.56",
            "form_user": "stackhand",
            "form_description": "Контраст обычного FixtureHandleOverride",
        },
        config={"configurable": {"thread_id": "sess-fix-boom"}},
    )
    assert fix_out["close_reason"] == "internal_error"
    assert len(fix_sink.by_kind("system.error")) == 1
    assert "ordinary fixture bug" in fix_sink.by_kind("system.error")[0].payload["detail"]


# ---------------------------------------------------------------------------
# 4. `04.5` / `O-04-T04`: Pre-Delegate SSH Failure vs In-Subgraph HandleError
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_04_5_o04_t04_before_delegate_transport_failure_vs_real_subgraph_handle_error(
    tmp_path: Path,
) -> None:
    """O-04-T04: 1st delegate fails in `before_delegate` (0 runs) vs 2nd runs real `local_agent` returning `HandleError`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "o04_t04.sqlite")
    try:
        session_id = "sess-o04-t04"
        # Note: `repo` has ZERO servers/SSH keys stored! `host_reader_factory` + `local_agent_projection_loader`
        # + `ReplaySentinelCredentials` must run cleanly without ever needing real SSH keys in `ServerRepository`.
        reader = _OfflineHostReader(
            before_delegate_outcomes=(
                TransportFailure(
                    "unreachable",
                    "SSH host 192.0.2.10 unreachable before local-agent launch.",
                    "Проверьте доступность хоста по SSH.",
                ),
                None,  # 2nd delegate succeeds SSH check -> enters real local_agent subgraph!
            )
        )
        replay_calls: list[HandleReplayCallContext] = []

        def _replay_no_data(ctx: HandleReplayCallContext) -> HandleExecutionOutput:
            replay_calls.append(ctx)
            return HandleExecutionOutput(
                result=HandleError(
                    code="no-data-for-period",
                    subcode=None,
                    comment="Нет метрик CPU за указанный период.",
                    example="Проверьте наличие данных за более свежий интервал.",
                ),
                is_fixture=True,
                fixture_ref="replay:t04:ev-no-data",
            )

        client = _make_i06_client(
            [
                # 1st delegate -> fails in reader.before_delegate -> HandleError(code="infra") on parent delegate!
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-1", "prompt": "Первая попытка опроса CPU."},
                        call_id="cid-del-ssh-fail",
                    )
                ),
                # 2nd delegate -> before_delegate succeeds -> launches real local_agent subgraph!
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-1", "prompt": "Повторная попытка опроса CPU."},
                        call_id="cid-del-sub-err",
                    )
                ),
                # Inside real local_agent subgraph: calls host.load_profile -> gets HandleError(no-data-for-period)
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "host.load_profile",
                        {
                            "resource": "cpu",
                            "step": "hour",
                            "window": {"start": "2026-04-01T00:00:00Z", "end": "2026-04-01T01:00:00Z"},
                        },
                        call_id="cid-sub-read",
                    )
                ),
                # Local agent escalates insufficient data
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "escalate",
                        {"kind": "no_template", "text": "Нет данных CPU за указанный период."},
                        call_id="cid-sub-esc",
                    )
                ),
                # Orchestrator delivers final answer explaining both outcomes
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "answer-user",
                        {"text": "Первая попытка не подключилась по SSH; при повторе данных за период нет."},
                        call_id="cid-t04-final",
                    )
                ),
            ],
            fixture_ref="o04-t04",
        )
        agent_sink = InMemoryAgentRunSink()
        spy_executor = _ExplodingHandleExecutor()
        clock = make_replay_sequence_factory(
            _make_utc_series(datetime(2026, 4, 10, 14, 0, 0, tzinfo=UTC), 80),
            label="t04_clock",
        )
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            server_repo=repo,  # Empty repo with NO SSH keys!
            server_resolver=[
                {
                    "server_id": "srv-web-1",
                    "server-name": "web-1",
                    "ip": "192.0.2.10",
                    "tags": ["host", "web"],
                }
            ],
            local_agent_projection_loader=lambda _t: _sample_local_projection(),
            host_reader_factory=lambda _t, _c: reader,
            replay_handle_handler=_replay_no_data,
            handle_executor=spy_executor,
            transport_credentials=ReplaySentinelCredentials(label="t04_delegate"),
            journal=journal,
            agent_run_sink=agent_sink,
            run_id_factory=make_replay_sequence_factory(["run-t04-02"], label="t04_runs"),
            clock_fn=clock,
        )
        assert deps.delegate_handler is None
        graph = compile_work_graph(deps, checkpointer=InMemorySaver())
        out = await graph.ainvoke(
            {
                "session_id": session_id,
                "initial_prompt": "Проверь CPU на web-1 за 1 апреля.",
                "servers": _sample_servers_wire(),
            },
            config={"configurable": {"thread_id": session_id}},
        )
        client.assert_complete()
        assert spy_executor.calls == []
        assert reader.before_delegate_calls == 2
        assert "__interrupt__" in out

        # Exactly ONE child run started/finished (ONLY for 2nd delegate; ZERO for failed SSH 1st delegate!)
        assert len(agent_sink.started) == 1
        assert len(agent_sink.finished) == 1
        assert agent_sink.started[0].run_id == "run-t04-02"
        assert agent_sink.started[0].parent_call_id == "cid-del-sub-err"
        assert agent_sink.finished[0].run_id == "run-t04-02"
        assert agent_sink.finished[0].parent_call_id == "cid-del-sub-err"
        assert agent_sink.finished[0].payload["outcome"] == "escalate"

        # Replay handler was called ONLY once (inside run-t04-02), NEVER during failed SSH 1st delegate!
        assert len(replay_calls) == 1
        assert replay_calls[0].run_id == "run-t04-02"
        assert replay_calls[0].parent_call_id == "cid-del-sub-err"
        assert replay_calls[0].call_id == "cid-sub-read"

        # Journal assertions:
        events = journal.list_events(scope_kind="session", scope_id=session_id)
        fin = {e.call_id: e for e in events if e.kind == "tool.finished"}

        del1 = fin["cid-del-ssh-fail"]
        assert del1.run_id is None
        assert del1.payload["outcome"] == "error"
        assert del1.payload["error"]["code"] == "infra"
        assert del1.payload["error"]["subcode"] == "unreachable"

        sub_read = fin["cid-sub-read"]
        assert sub_read.run_id == "run-t04-02"
        assert sub_read.parent_call_id == "cid-del-sub-err"
        assert sub_read.payload["outcome"] == "error"
        assert sub_read.payload["error"]["code"] == "no-data-for-period"
        assert sub_read.is_fixture is True
        assert sub_read.fixture_ref == "replay:t04:ev-no-data"

        # Negative guard: ReplaySentinelCredentials WITHOUT host_reader_factory MUST fail cleanly!
        guard_client = _make_i06_client(
            [
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-1", "prompt": "Попытка живого SSH."},
                        call_id="cid-live-reject",
                    )
                )
            ],
            fixture_ref="o04-t04-guard",
        )
        guard_deps = WorkGraphDeps(
            turn_runner=TurnRunner(guard_client, get_real_qwen38_gate()),
            server_resolver=[
                {"server_id": "srv-web-1", "server-name": "web-1", "ip": "192.0.2.10", "tags": ["host"]}
            ],
            local_agent_projection_loader=lambda _t: _sample_local_projection(),
            host_reader_factory=None,
            transport_credentials=ReplaySentinelCredentials(label="live_must_reject"),
        )
        guard_out = await compile_work_graph(guard_deps, checkpointer=InMemorySaver()).ainvoke(
            {
                "session_id": "sess-guard-work",
                "initial_prompt": "Проверь web-1.",
                "servers": _sample_servers_wire(),
            },
            config={"configurable": {"thread_id": "sess-guard-work"}},
        )
        assert guard_out["close_reason"] == "internal_error"
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# 5. `04.2` & `04.6` / `O-04-T05`: Add Graph Deterministic Factories & Full 4-Stage Sentinel Pass
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("adapter_mode", ["host_reader_factory", "rights_rechecker"])
async def test_04_2_and_04_6_add_graph_deterministic_factories_and_full_replay_sentinel_pass(
    tmp_path: Path,
    adapter_mode: str,
) -> None:
    """04.2 & 04.6: Full 4-stage `add_graph` pass under `ReplaySentinelCredentials` with deterministic factories; `credentials=None` still fails."""
    engine, repo, journal = make_sqlite_env(tmp_path, f"o04_add_{adapter_mode}.sqlite")
    try:
        session_id = f"sess-add-o04-{adapter_mode}"
        sentinel = ReplaySentinelCredentials(label=f"add_replay_{adapter_mode}")
        host_spec = build_host_only_manifest()
        scenario_start = datetime(2026, 4, 11, 8, 0, 0, tzinfo=UTC)
        clock = make_replay_sequence_factory(
            _make_utc_series(scenario_start, 100, step_s=2),
            label=f"add_clock_{adapter_mode}",
        )
        op_id_factory = make_replay_sequence_factory(["op-add-det-01"], label="op_ids")
        server_id_factory = make_replay_sequence_factory(["srv-add-det-01"], label="server_ids")
        turn_id_factory = make_replay_sequence_factory(
            ["add-t1", "add-t2", "add-t3"],
            label="add_turns",
        )
        mc_id_factory = make_replay_sequence_factory(
            ["mc-add-1", "mc-add-2", "mc-add-3"],
            label="add_mcs",
        )
        call_id_factory = make_replay_sequence_factory(["local-add-cid-1"], label="add_cids")
        wait_id_factory = make_replay_sequence_factory(["wait-add-card-1"], label="add_waits")

        offline_installer = PlainNonReconcilableInstaller(
            install_receipt_factory=lambda intent: InstallReceipt(
                operation_id=intent.operation_id,
                server_id=intent.server_id,
                outcome="ready",
                applied=("host",),
                records=ready_records_for(host_spec, observed="2026-04-11T08:00:30Z"),
            )
        )
        offline_reader = _OfflineHostReader()
        offline_rechecker = _OfflineRightsRechecker(ok=True)
        spy_executor = _ExplodingHandleExecutor()
        insp_replay_contexts: list[HandleReplayCallContext] = []

        def _insp_replay_handler(ctx: HandleReplayCallContext) -> HandleExecutionOutput:
            insp_replay_contexts.append(ctx)
            return HandleExecutionOutput(
                result=Observation(
                    observed_at="2026-04-11T08:00:02Z",
                    data=[{"os": "Ubuntu 24.04", "kernel": "6.8.0"}],
                ),
                is_fixture=True,
                fixture_ref="replay:add:os-info",
            )

        client = _make_i06_client(
            [
                # Stage 1 (inspector): insp.os_packages WITHOUT call_id -> allocated by call_id_factory!
                ScriptedStep(outcome=_reply_without_call_id("insp.os_packages", {})),
                # Stage 1 (inspector): submit
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Linux-сервер Ubuntu 24.04 для сервисов.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 24.04, 4 vCPU, 8 GiB RAM."},
                        },
                        call_id="cid-add-submit",
                    )
                ),
                # Stage 2 (curator): confirmation -> verify_manifest_rights -> wait_card
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "prod-app-1",
                            "short-desc": "Сервер приложений Ubuntu 24.04",
                            "tags-short-desc": {"host": "Базовый мониторинг Linux."},
                        },
                        call_id="cid-add-confirm-card",
                    )
                ),
            ],
            fixture_ref=f"o04-add-{adapter_mode}",
        )

        deps = AddGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=spy_executor,
            replay_handle_handler=_insp_replay_handler,
            installer=offline_installer,
            transport_credentials=sentinel,
            host_reader_factory=(
                (lambda _form, _creds: offline_reader)
                if adapter_mode == "host_reader_factory"
                else None
            ),
            rights_rechecker=(offline_rechecker if adapter_mode == "rights_rechecker" else None),
            manifest_spec=host_spec,
            turn_id_factory=turn_id_factory,
            model_call_id_factory=mc_id_factory,
            call_id_factory=call_id_factory,
            wait_id_factory=wait_id_factory,
            operation_id_factory=op_id_factory,
            server_id_factory=server_id_factory,
            clock_fn=clock,
        )
        graph = compile_add_graph(deps, checkpointer=InMemorySaver())
        cfg = {"configurable": {"thread_id": session_id}}

        # Omit operation_id from input so operation_id_factory supplies "op-add-det-01"
        mid_out = await graph.ainvoke(
            {
                "session_id": session_id,
                "preflight_status": "admitted",
                "form_ip": "192.0.2.88",
                "form_user": "stackhand",
                "form_description": "Новый сервер приложений",
            },
            config=cfg,
        )
        assert "__interrupt__" in mid_out
        card_intr = mid_out["__interrupt__"][0].value
        assert card_intr["kind"] == "card"
        assert card_intr["wait_id"] == "wait-add-card-1"
        assert card_intr["revision"] == 1
        assert mid_out["operation_id"] == "op-add-det-01"

        # Resume with confirm -> Stage 3 (install_toolkit) -> Stage 4 (save_server) -> added!
        final_out = await graph.ainvoke(
            Command(
                resume={
                    "type": "confirm",
                    "wait_id": "wait-add-card-1",
                    "command_id": "cmd-confirm-o04",
                }
            ),
            config=cfg,
        )
        client.assert_complete()
        assert final_out["close_reason"] == "added"
        assert final_out["install_operation_id"] == "op-add-det-01"
        assert final_out["install_server_id"] == "srv-add-det-01"
        assert spy_executor.calls == []
        assert len(offline_installer.install_calls) == 1
        assert offline_installer.install_calls[0] == ("op-add-det-01", "srv-add-det-01")
        assert len(insp_replay_contexts) == 1
        assert insp_replay_contexts[0].call_id == "local-add-cid-1"
        assert insp_replay_contexts[0].turn_id == "add-t1"
        assert insp_replay_contexts[0].model_call_id == "mc-add-1"
        assert insp_replay_contexts[0].role == "inspector"

        if adapter_mode == "host_reader_factory":
            # Called in verify_manifest_rights AND post-confirm install_toolkit recheck!
            assert len(offline_reader.recheck_calls) == 2
        else:
            # Called in verify_manifest_rights AND post-confirm install_toolkit recheck!
            assert len(offline_rechecker.calls) == 2
            assert all(c[0] == sentinel for c in offline_rechecker.calls)

        # Verify all deterministic sequence factories were consumed cleanly
        assert op_id_factory.remaining == 0
        assert server_id_factory.remaining == 0
        assert turn_id_factory.remaining == 0
        assert mc_id_factory.remaining == 0
        assert call_id_factory.remaining == 0
        assert wait_id_factory.remaining == 0

        # Server committed in clean SQLite DB with deterministic server_id
        servers = repo.list_servers_public()
        assert len(servers) == 1
        assert servers[0]["server_id"] == "srv-add-det-01"
        assert servers[0]["server_name"] == "prod-app-1"

        # Every journal timestamp matches scenario clock, zero sentinel key leakage!
        events = journal.list_events(scope_kind="session", scope_id=session_id)
        for ev in events:
            ev_dt = datetime.fromisoformat(ev.ts)
            assert ev_dt >= scenario_start
            assert ev_dt < scenario_start + timedelta(minutes=10)
        dumped = json.dumps([e.payload for e in events], ensure_ascii=False)
        assert REPLAY_SENTINEL_DB_KEY not in dumped
        assert "BEGIN OPENSSH PRIVATE KEY" not in dumped
    finally:
        engine.dispose()

    # Negative check (once): credentials=None on production path STILL fails with internal_error!
    if adapter_mode == "rights_rechecker":
        eng_none, repo_none, journal_none = make_sqlite_env(tmp_path, "o04_add_none_creds.sqlite")
        try:
            none_client = _make_i06_client(
                [
                    ScriptedStep(
                        outcome=make_scripted_tool_reply(
                            "submit",
                            {
                                "full-desc": "Linux-сервер Ubuntu 24.04.",
                                "tags": ["host"],
                                "tags-full-desc": {"host": "Ubuntu 24.04."},
                            },
                            call_id="cid-none-sub",
                        )
                    ),
                    ScriptedStep(
                        outcome=make_scripted_tool_reply(
                            "confirmation",
                            {
                                "server-name": "prod-none-1",
                                "short-desc": "Сервер без реквизитов",
                                "tags-short-desc": {"host": "Мониторинг Linux."},
                            },
                            call_id="cid-none-conf",
                        )
                    ),
                ],
                fixture_ref="o04-add-none",
            )
            none_deps = AddGraphDeps(
                turn_runner=TurnRunner(none_client, get_real_qwen38_gate()),
                server_repo=repo_none,
                journal=journal_none,
                installer=PlainNonReconcilableInstaller(
                    install_receipt_factory=lambda intent: InstallReceipt(
                        operation_id=intent.operation_id,
                        server_id=intent.server_id,
                        outcome="ready",
                        records=ready_records_for(build_host_only_manifest()),
                    )
                ),
                rights_rechecker=_OfflineRightsRechecker(ok=True),
                transport_credentials=None,
                manifest_spec=build_host_only_manifest(),
            )
            none_out = await compile_add_graph(none_deps, checkpointer=InMemorySaver()).ainvoke(
                {
                    "session_id": "sess-add-none",
                    "operation_id": "op-add-none",
                    "preflight_status": "admitted",
                    "form_ip": "192.0.2.89",
                    "form_user": "stackhand",
                    "form_description": "Сервер без реквизитов",
                },
                config={"configurable": {"thread_id": "sess-add-none"}},
            )
            assert none_out["close_reason"] == "internal_error"
            assert repo_none.list_servers_public() == []
        finally:
            eng_none.dispose()


@pytest.mark.asyncio
async def test_04_2_strict_replay_id_queue_and_strict_sequence_clock_interop() -> None:
    """Direct 1-to-1 interop: O-04 `StrictReplayIdQueue` (optional `purpose` arg) & `StrictSequenceClock` work verbatim."""
    clock = StrictSequenceClock(
        _make_utc_series(datetime(2026, 4, 12, 10, 0, 0, tzinfo=UTC), 30),
        source="scenario_clock",
    )
    run_q = StrictReplayIdQueue(["run-o04-1"], purpose="run_id")
    turn_q = StrictReplayIdQueue(["turn-o04-1", "turn-o04-2", "turn-o04-3"], purpose="turn_id")
    mc_q = StrictReplayIdQueue(["mc-o04-1", "mc-o04-2", "mc-o04-3"], purpose="model_call_id")
    call_q = StrictReplayIdQueue(["cid-o04-local-1"], purpose="call_id")
    wait_q = StrictReplayIdQueue(["wait-o04-1"], purpose="wait_id")

    client = _make_i06_client(
        [
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "web-1", "prompt": "Собери статус."},
                    call_id="cid-del-interop",
                )
            ),
            ScriptedStep(
                outcome=_reply_without_call_id("answer", {"text": "Все показатели в норме."})
            ),
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "answer-user",
                    {"text": "Готово: web-1 работает штатно."},
                    call_id="cid-final-interop",
                )
            ),
        ],
        fixture_ref="o04-interop",
    )
    deps = WorkGraphDeps(
        turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
        server_resolver=[
            {
                "server_id": "srv-web-1",
                "server-name": "web-1",
                "ip": "192.0.2.10",
                "user": "stackhand",
                "tags": ["host"],
            }
        ],
        local_agent_projection_loader=lambda _t: _sample_local_projection(),
        host_reader_factory=lambda _t, _c: _OfflineHostReader(before_delegate_outcomes=(None,)),
        transport_credentials=ReplaySentinelCredentials(label="interop_work"),
        run_id_factory=run_q,
        turn_id_factory=turn_q,
        model_call_id_factory=mc_q,
        call_id_factory=call_q,
        wait_id_factory=wait_q,
        clock_fn=clock,
    )
    out = await compile_work_graph(deps, checkpointer=InMemorySaver()).ainvoke(
        {
            "session_id": "sess-interop",
            "initial_prompt": "Проверь web-1.",
            "servers": _sample_servers_wire(),
        },
        config={"configurable": {"thread_id": "sess-interop"}},
    )
    client.assert_complete()
    assert "__interrupt__" in out
    assert out["__interrupt__"][0].value["wait_id"] == "wait-o04-1"
    run_q.assert_complete()
    turn_q.assert_complete()
    mc_q.assert_complete()
    call_q.assert_complete()
    wait_q.assert_complete()
    assert clock.consumed_count > 0
