"""Deterministic offline tests for Group I Observability Batch deliverables (RD-008).

Covers:
- O-02-T04: Network failure -> byte-identical retry with distinct X-Stackhand-Attempt-Id,
  invalid arg types preserved verbatim + raw_ollama_tool_calls_json key order through SQLite.
- O-02-T05: Multi-tool-call reply, valid call over quota, corrupted protocol envelope (0 retries).
- O-02-T06: 57,344 vs 57,345 NotSent(context_overflow) + preflight request_body_sha256;
  Stop before POST (0 attempts) vs Stop during POST (1 cancelled attempt, ttft_ns=None).
- O-02-T07: Quota ceilings (100 work / 400 add) & retry admission denied on last slot.
- O-02-T08: Same prompt_hash with distinct inputs, partial usage (0 vs None, total_tokens),
  scripted fixture scrubbing, incomplete GPU sample (cost=None) vs measured idle 0 (cost=0.0).
- O-02-T09: TTFT HTTP headers via httpx.MockTransport (positive + all negative cases,
  POST body byte invariance, never substituting prompt_eval_duration/total_duration).
- O-02-T11: 1.8 GPU-s @ $0.50/h -> $0.00025 exact parity across TurnRunner/I11/U13;
  model_hash == build_hash and runtime_tag_digest swap detection under same tag.
- O-04 item 5 / 04.4: request_body_sha256 on preflight/started/finished and non-alphabetical
  raw_ollama_tool_calls_json key order preserved through SQLite _canonical_json.
- O-01 01.4: i11_runner.py minimal_e2e_ns via single monotonic clock (before submit_input to
  first ready reply snapshot before Stop), UTC jump invariance, and missing-boundary handling.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from pytests.inference.fixtures import (
    LOCAL_AGENT_TOOLS,
    ORCHESTRATOR_TOOLS,
    WireRecorder,
    local_agent_input,
    ollama_envelope,
    orchestrator_input,
)
from stackhand.agents.dispatch import ReplyInspection, inspect_turn_outcome
from stackhand.agents.executor import dispatch_turn
from stackhand.agents.state import OrchestratorQuotas, WorkGraphState
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore, assert_no_secrets
from stackhand.app.metrics import compute_resource_stats
from stackhand.handles.ssh import CommandResult
from stackhand.inference import (
    ADD_SESSION_CALL_LIMIT,
    DEFAULT_GPU_HOURLY_RATE_USD,
    DEFAULT_GPU_RATE_SOURCE,
    GPU_MEASUREMENT_SOURCE,
    QWEN38_27B_PROFILE,
    REASONING_CONTENT_KEY,
    WORK_SESSION_CALL_LIMIT,
    ContextBudgetGate,
    Failure,
    GpuIntervalMeasurement,
    InMemoryTurnObserver,
    JournalStoreTurnObserver,
    ModelFinishedRecord,
    ModelInput,
    ModelPreflightRecord,
    ModelStartedRecord,
    NotSent,
    OllamaAttempt,
    Reply,
    RunBuildIdentity,
    ScriptedAttemptClient,
    ScriptedProvenance,
    ScriptedStep,
    SessionCallBudget,
    TtftMeasurement,
    TurnContext,
    TurnObserver,
    TurnRunner,
    build_exact_token_control_input,
    compute_attempt_gpu_cost_usd,
    compute_gpu_cost,
    derive_attempt_id,
    extract_engine_metrics,
    hash_prompt_instruction,
    load_journal_events,
    make_scripted_tool_reply,
    parse_ttft_response_headers,
)
from stackhand.inference.profiles import BuildProfile
from stackhand.inference.stand.i11_runner import (
    MINIMAL_E2E_METHOD,
    MINIMAL_E2E_STEP_NAME,
    I11RunConfig,
    compute_minimal_e2e_ns,
    run_i11_live_paths,
)
from stackhand.inference.types import (
    DEFAULT_TTFT_MEASURER,
    EXPECTED_TTFT_CLOCK,
    OLLAMA_TARGET_VERSION,
    STACKHAND_ATTEMPT_ID_HEADER,
    STACKHAND_TTFT_CLOCK_HEADER,
    STACKHAND_TTFT_FIRST_TOKEN_HEADER,
    STACKHAND_TTFT_MEASURER_HEADER,
    STACKHAND_TTFT_START_HEADER,
)

TEST_CONFIG = QWEN38_27B_PROFILE.to_model_config(seed=42)
STATIC_LOCAL_PROMPT = "Инструкция локального агента Stackhand (O-02)."
STATIC_LOCAL_PROMPT_HASH = hash_prompt_instruction(STATIC_LOCAL_PROMPT)


@pytest.fixture(scope="module")
def gate_qwen38() -> ContextBudgetGate:
    return ContextBudgetGate(QWEN38_27B_PROFILE)


@pytest.fixture(scope="module")
def boundary_57344_57345(gate_qwen38: ContextBudgetGate) -> tuple[ModelInput, ModelInput]:
    ok_input, ok_res = build_exact_token_control_input(gate_qwen38, TEST_CONFIG, 57344)
    over_input, over_res = build_exact_token_control_input(gate_qwen38, TEST_CONFIG, 57345)
    assert ok_res.input_tokens == 57344
    assert over_res.input_tokens == 57345
    return ok_input, over_input


class _FanoutObserver:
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


class _ConfigurableGpuSampler:
    source = GPU_MEASUREMENT_SOURCE

    def __init__(
        self,
        *,
        active_ns: int,
        util_weighted_ns: int | None = None,
        sample_count: int = 18,
        complete: bool = True,
        missing_reason: str | None = None,
    ) -> None:
        self._active_ns = active_ns
        self._util_weighted_ns = (
            util_weighted_ns if util_weighted_ns is not None else int(active_ns * 0.8)
        )
        self._sample_count = sample_count
        self._complete = complete
        self._missing_reason = missing_reason
        self.calls: list[tuple[int, int]] = []

    def measure_interval(self, start_monotonic_ns: int, end_monotonic_ns: int) -> GpuIntervalMeasurement:
        self.calls.append((start_monotonic_ns, end_monotonic_ns))
        wall = max(self._active_ns, end_monotonic_ns - start_monotonic_ns)
        return GpuIntervalMeasurement(
            source=GPU_MEASUREMENT_SOURCE,
            start_monotonic_ns=start_monotonic_ns,
            end_monotonic_ns=end_monotonic_ns,
            wall_ns=wall,
            active_gpu_time_ns=self._active_ns if self._complete else 0,
            util_weighted_gpu_time_ns=self._util_weighted_ns if self._complete else 0,
            sample_count=self._sample_count,
            active_sample_count=self._sample_count if (self._complete and self._active_ns > 0) else 0,
            mean_util_pct=(80.0 if self._active_ns > 0 else 0.0) if self._complete else None,
            peak_util_pct=(95 if self._active_ns > 0 else 0) if self._complete else None,
            peak_vram_mib=30_500 if self._complete else None,
            complete=self._complete,
            missing_reason=self._missing_reason,
        )


def _utc_step(start: datetime | None = None) -> Any:
    base = start or datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)
    idx = [0]

    def _now() -> datetime:
        ts = base + timedelta(seconds=idx[0])
        idx[0] += 1
        return ts

    return _now


def _ttft_headers(
    attempt_id: str,
    *,
    start_ns: int = 500_000_000_000,
    first_token_ns: int = 500_180_000_000,
    clock: str = EXPECTED_TTFT_CLOCK,
    measurer: str = DEFAULT_TTFT_MEASURER,
) -> dict[str, str]:
    return {
        STACKHAND_ATTEMPT_ID_HEADER: attempt_id,
        STACKHAND_TTFT_START_HEADER: str(start_ns),
        STACKHAND_TTFT_FIRST_TOKEN_HEADER: str(first_token_ns),
        STACKHAND_TTFT_CLOCK_HEADER: clock,
        STACKHAND_TTFT_MEASURER_HEADER: measurer,
    }


# ===========================================================================
# O-02-T04: Network retry -> identical POST body, distinct X-Stackhand-Attempt-Id,
# invalid arg type preserved + raw_ollama_tool_calls_json key order in SQLite
# ===========================================================================


async def test_o02_t04_network_retry_distinct_attempt_ids_identical_body_and_raw_arg_types_in_journal(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """O-02-T04: Network failure -> byte-identical retry, distinct attempt IDs, raw types & key order."""
    captured_bodies: list[bytes] = []
    captured_attempt_ids: list[str] = []

    # Deliberately non-alphabetical key order inside tool_calls and nested function.arguments.
    raw_response_json = (
        '{"model":"stackhand-qwen38-27b:q8","done":true,"done_reason":"stop",'
        '"prompt_eval_count":512,"eval_count":28,'
        '"total_duration":850000000,"load_duration":5000000,'
        '"prompt_eval_duration":300000000,"eval_duration":545000000,'
        '"message":{"role":"assistant","content":"","thinking":"Проверяю профиль CPU.",'
        '"tool_calls":[{"function":{"arguments":{'
        '"window":{"end":"2026-12-18T12:00:00Z","start":"2026-12-18T11:00:00Z"},'
        '"step":"hour","resource":"[\\"cpu\\"]"},'
        '"name":"host.load_profile"},"id":"call-o02-t04"}]}}'
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        body = request.read()
        att_id = request.headers.get(STACKHAND_ATTEMPT_ID_HEADER, "")
        captured_bodies.append(body)
        captured_attempt_ids.append(att_id)
        if len(captured_bodies) == 1:
            raise httpx.ConnectError("simulated transient network drop", request=request)
        return httpx.Response(
            200,
            content=raw_response_json.encode("utf-8"),
            headers=_ttft_headers(att_id, start_ns=1_000_000_000, first_token_ns=1_215_000_000),
        )

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o02_t04.db'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("sess-t04", mode="work", ts="2026-12-18T11:59:00Z")
    mem_obs = InMemoryTurnObserver()
    obs = _FanoutObserver(mem_obs, JournalStoreTurnObserver(store))
    budget = SessionCallBudget.for_mode("work")
    req = local_agent_input()

    try:
        async with OllamaAttempt(TEST_CONFIG, transport=httpx.MockTransport(_handler)) as client:
            expected_sha = client.prepare(req).request_body_sha256
            runner = TurnRunner(
                client,
                gate_qwen38,
                admission=budget,
                observer=obs,
                utc_now=_utc_step(),
            )
            outcome = await runner.run_turn(
                req,
                context=TurnContext(
                    session_id="sess-t04",
                    role="local_agent",
                    turn_id="turn-t04-1",
                    model_call_id="mc-t04-1",
                    prompt_hash=STATIC_LOCAL_PROMPT_HASH,
                    env="eval",
                ),
            )
    finally:
        pass

    # Strictly 2 physical POSTs, byte-identical POST bodies, DISTINCT X-Stackhand-Attempt-Id headers.
    assert len(captured_bodies) == 2
    assert captured_bodies[0] == captured_bodies[1]
    assert hashlib.sha256(captured_bodies[0]).hexdigest() == expected_sha
    assert len(captured_attempt_ids) == 2
    assert captured_attempt_ids[0] != captured_attempt_ids[1]
    assert captured_attempt_ids[0] == derive_attempt_id("session", "sess-t04", "mc-t04-1", 1)
    assert captured_attempt_ids[1] == derive_attempt_id("session", "sess-t04", "mc-t04-1", 2)
    # Attempt IDs NEVER appear in the POST body.
    assert captured_attempt_ids[0].encode("ascii") not in captured_bodies[0]
    assert captured_attempt_ids[1].encode("ascii") not in captured_bodies[1]

    # Outcome is Reply preserving wrong arg type `'["cpu"]'` as raw str (NOT coerced to list!).
    assert isinstance(outcome, Reply)
    assert outcome.http_status == 200
    assert outcome.attempt_id == captured_attempt_ids[1]
    assert outcome.ttft is not None and outcome.ttft.ttft_ns == 215_000_000
    assert outcome.message.tool_calls[0]["args"]["resource"] == '["cpu"]'
    assert type(outcome.message.tool_calls[0]["args"]["resource"]) is str

    # Group A dispatcher sees fmt_json=True, fmt_schema=False, format_valid=False (wrong type/enum).
    insp = inspect_turn_outcome(outcome, LOCAL_AGENT_TOOLS, role="local_agent")
    assert isinstance(insp, ReplyInspection)
    assert insp.fmt_json is True
    assert insp.fmt_schema is False
    assert insp.format_valid is False

    # Verify SQLite journal rows carry same model_call_id & request_body_sha256, distinct attempt_ids,
    # and exact non-alphabetical key order inside raw_ollama_tool_calls_json!
    started = store.list_events(scope_kind="session", scope_id="sess-t04", kind="model.started")
    finished = store.list_events(scope_kind="session", scope_id="sess-t04", kind="model.finished")
    assert len(started) == 2 and len(finished) == 2
    assert [e.model_call_id for e in started] == ["mc-t04-1", "mc-t04-1"]
    assert [e.payload["request_body_sha256"] for e in started] == [expected_sha, expected_sha]
    assert [e.payload["attempt_id"] for e in started] == captured_attempt_ids
    assert [e.payload["request_body_sha256"] for e in finished] == [expected_sha, expected_sha]
    assert [e.payload["attempt_id"] for e in finished] == captured_attempt_ids

    # Attempt 1: network failure -> no TTFT, no output.
    f1 = finished[0].payload
    assert f1["status"] == "network"
    assert f1["http_status"] is None
    assert f1["ttft_ns"] is None
    assert f1["ttft_missing_reason"] == "attempt_failed_network"
    assert f1["output"] is None

    # Attempt 2: ok -> http_status=200, TTFT=215ms, exact raw key order preserved after SQLite JSON round-trip!
    f2 = finished[1].payload
    assert f2["status"] == "ok"
    assert f2["http_status"] == 200
    assert f2["ttft_ns"] == 215_000_000
    assert f2["ttft_missing_reason"] is None
    raw_tc_str = f2["output"]["raw_ollama_tool_calls_json"]
    assert isinstance(raw_tc_str, str)
    parsed_raw = json.loads(raw_tc_str)
    assert list(parsed_raw[0].keys()) == ["function", "id"]
    assert list(parsed_raw[0]["function"].keys()) == ["arguments", "name"]
    assert list(parsed_raw[0]["function"]["arguments"].keys()) == ["window", "step", "resource"]
    assert list(parsed_raw[0]["function"]["arguments"]["window"].keys()) == ["end", "start"]
    assert parsed_raw[0]["function"]["arguments"]["resource"] == '["cpu"]'
    assert_no_secrets(f2)
    engine.dispose()


# ===========================================================================
# O-02-T05: Multi-tool-call reply, valid call over quota, corrupted protocol envelope
# ===========================================================================


async def test_o02_t05_multi_tool_call_over_quota_and_corrupted_protocol_envelope(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """O-02-T05: 2 calls (0/0), valid call over quota (1/1, executed=False), corrupt HTTP 200 (protocol)."""
    raw_multi = (
        '{"model":"stackhand-qwen38-27b:q8","done":true,"done_reason":"stop",'
        '"message":{"role":"assistant","content":"","tool_calls":['
        '{"function":{"arguments":{"prompt":"p1","server-name":"web-01"},"name":"delegate"},"id":"c-multi-1"},'
        '{"function":{"arguments":{"text":"done"},"name":"answer-user"},"id":"c-multi-2"}]}}'
    )
    raw_ask_over_quota = (
        '{"model":"stackhand-qwen38-27b:q8","done":true,"done_reason":"stop",'
        '"message":{"role":"assistant","content":"","tool_calls":['
        '{"id":"c-ask-4","function":{"name":"ask-user","arguments":{"question":"Уточните сервер?"}}}]}}'
    )

    wire = WireRecorder(
        httpx.Response(200, content=raw_multi.encode("utf-8")),
        httpx.Response(200, content=raw_ask_over_quota.encode("utf-8")),
        httpx.Response(200, content=b"{not-valid-json-envelope"),
    )

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o02_t05.db'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("sess-t05", mode="work", ts="2026-12-18T12:00:00Z")
    obs = JournalStoreTurnObserver(store)
    budget = SessionCallBudget.for_mode("work")
    req = orchestrator_input()

    try:
        async with OllamaAttempt(TEST_CONFIG, transport=wire.transport()) as client:
            runner = TurnRunner(client, gate_qwen38, admission=budget, observer=obs, utc_now=_utc_step())
            out_multi = await runner.run_turn(
                req,
                context=TurnContext(
                    session_id="sess-t05", role="orchestrator", turn_id="t-1", model_call_id="mc-multi", env="eval"
                ),
            )
            out_quota = await runner.run_turn(
                req,
                context=TurnContext(
                    session_id="sess-t05", role="orchestrator", turn_id="t-2", model_call_id="mc-quota", env="eval"
                ),
            )
            out_proto = await runner.run_turn(
                req,
                context=TurnContext(
                    session_id="sess-t05", role="orchestrator", turn_id="t-3", model_call_id="mc-proto", env="eval"
                ),
            )
    finally:
        pass

    # Strictly 3 POSTs (zero retries on any of the three!).
    assert len(wire.requests) == 3

    # 1) Multi-tool-call reply -> Reply preserving order & raw_ollama_tool_calls_json, A03 -> 0/0.
    assert isinstance(out_multi, Reply)
    assert out_multi.http_status == 200
    assert len(out_multi.message.tool_calls) == 2
    assert [c["name"] for c in out_multi.message.tool_calls] == ["delegate", "answer-user"]
    insp_multi = inspect_turn_outcome(out_multi, ORCHESTRATOR_TOOLS, role="orchestrator")
    assert isinstance(insp_multi, ReplyInspection)
    assert insp_multi.fmt_json is False
    assert insp_multi.fmt_schema is False
    assert insp_multi.format_valid is False

    # 2) Valid call over quota (ask_user_remaining == 0) -> A03 dispatch_turn gives
    #    fmt_json=True, fmt_schema=True, format_valid=True, executed=False, close_reason="question_limit".
    assert isinstance(out_quota, Reply)
    state_over_quota = WorkGraphState.start(
        thread_id="sess-t05",
        prompt="Проверь сервер",
        received_at="2026-12-18T12:00:00Z",
        servers=(),
    )
    state_over_quota.quotas = OrchestratorQuotas(ask_user_remaining=0)
    decision_quota = dispatch_turn(
        out_quota,
        state=state_over_quota,
        tools=ORCHESTRATOR_TOOLS,
    )
    assert decision_quota.fmt_json is True
    assert decision_quota.fmt_schema is True
    assert decision_quota.format_valid is True
    assert decision_quota.executed is False
    assert decision_quota.kind == "close"
    assert decision_quota.close_reason == "question_limit"

    # 3) Corrupted HTTP 200 envelope -> Failure(protocol), 0 retries, ttft_ns=None, format_valid=None.
    assert isinstance(out_proto, Failure)
    assert out_proto.kind == "protocol"
    assert out_proto.status == 200

    finished = store.list_events(scope_kind="session", scope_id="sess-t05", kind="model.finished")
    assert len(finished) == 3
    # Multi-call preserved key order in raw_ollama_tool_calls_json.
    parsed_multi = json.loads(finished[0].payload["output"]["raw_ollama_tool_calls_json"])
    assert list(parsed_multi[0].keys()) == ["function", "id"]
    assert list(parsed_multi[0]["function"]["arguments"].keys()) == ["prompt", "server-name"]
    # Protocol failure has no output/format_valid and explicit ttft_missing_reason.
    assert finished[2].payload["status"] == "protocol"
    assert finished[2].payload["http_status"] == 200
    assert finished[2].payload["ttft_ns"] is None
    assert finished[2].payload["ttft_missing_reason"] == "attempt_failed_protocol"
    assert finished[2].payload["output"] is None
    assert finished[2].payload["format_valid"] is None
    engine.dispose()


# ===========================================================================
# O-02-T06: 57,344 vs 57,345 + preflight hash; Stop before POST vs Stop mid-POST
# ===========================================================================


async def test_o02_t06_context_boundary_57344_57345_preflight_hash_and_stop_before_vs_during_post(
    gate_qwen38: ContextBudgetGate,
    boundary_57344_57345: tuple[ModelInput, ModelInput],
    tmp_path: Path,
) -> None:
    """O-02-T06: 57,344 passes, 57,345 NotSent+preflight hash; Stop pre-POST (0) vs mid-POST (1 cancelled)."""
    ok_input, over_input = boundary_57344_57345
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o02_t06.db'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("sess-t06-ctx", mode="work", ts="2026-12-18T12:00:00Z")
    store.open_session("sess-t06-stop-pre", mode="work", ts="2026-12-18T12:00:00Z")
    store.open_session("sess-t06-stop-mid", mode="work", ts="2026-12-18T12:00:00Z")

    try:
        # Part A: 57,344 passes vs 57,345 NotSent(context_overflow) with exact request_body_sha256.
        wire = WireRecorder(ollama_envelope(content="ok-57344"))
        budget = SessionCallBudget.for_mode("work")
        obs = JournalStoreTurnObserver(store)
        async with OllamaAttempt(TEST_CONFIG, transport=wire.transport()) as client:
            sha_ok = client.prepare(ok_input).request_body_sha256
            sha_over = client.prepare(over_input).request_body_sha256
            runner = TurnRunner(client, gate_qwen38, admission=budget, observer=obs, utc_now=_utc_step())

            res_ok = await runner.run_turn(
                ok_input,
                context=TurnContext(
                    session_id="sess-t06-ctx", role="local", turn_id="t-ok", model_call_id="mc-ok", env="eval"
                ),
            )
            res_over = await runner.run_turn(
                over_input,
                context=TurnContext(
                    session_id="sess-t06-ctx", role="local", turn_id="t-over", model_call_id="mc-over", env="eval"
                ),
            )

        assert isinstance(res_ok, Reply)
        assert res_over == NotSent(reason="context_overflow", input_tokens=57345, attempts_sent=0)
        assert len(wire.requests) == 1
        assert budget.used == 1

        started_ctx = store.list_events(scope_kind="session", scope_id="sess-t06-ctx", kind="model.started")
        finished_ctx = store.list_events(scope_kind="session", scope_id="sess-t06-ctx", kind="model.finished")
        preflight_ctx = store.list_events(
            scope_kind="session", scope_id="sess-t06-ctx", kind="model.preflight"
        )
        assert started_ctx[0].payload["request_body_sha256"] == sha_ok
        assert finished_ctx[0].payload["request_body_sha256"] == sha_ok
        assert len(preflight_ctx) == 1
        assert preflight_ctx[0].payload["sent"] is False
        assert preflight_ctx[0].payload["reason"] == "context_overflow"
        assert preflight_ctx[0].payload["request_body_sha256"] == sha_over

        # Part B: Stop before POST -> 0 POSTs, 0 budget spend, 0 model events.
        wire_pre = WireRecorder(ollama_envelope(content="never-sent"))
        budget_pre = SessionCallBudget.for_mode("work")

        async def _stop_before_post(_attempt_no: int) -> None:
            budget_pre.stop()

        async with OllamaAttempt(TEST_CONFIG, transport=wire_pre.transport()) as client_pre:
            runner_pre = TurnRunner(
                client_pre,
                gate_qwen38,
                admission=budget_pre,
                observer=JournalStoreTurnObserver(store),
                before_post=_stop_before_post,
                utc_now=_utc_step(),
            )
            with pytest.raises(asyncio.CancelledError):
                await runner_pre.run_turn(
                    orchestrator_input(),
                    context=TurnContext(
                        session_id="sess-t06-stop-pre",
                        role="orchestrator",
                        turn_id="t-pre",
                        model_call_id="mc-pre",
                        env="eval",
                    ),
                )

        assert len(wire_pre.requests) == 0
        assert budget_pre.used == 0
        assert budget_pre.reserved == 0
        assert store.list_events(scope_kind="session", scope_id="sess-t06-stop-pre", kind="model.started") == []
        assert store.list_events(scope_kind="session", scope_id="sess-t06-stop-pre", kind="model.finished") == []

        # Part C: Stop during in-flight POST -> 1 cancelled attempt, ttft_ns=None, reason="attempt_cancelled".
        post_started = asyncio.Event()
        never_finish = asyncio.Event()

        async def _hanging_handler(_request: httpx.Request) -> httpx.Response:
            post_started.set()
            await never_finish.wait()
            return httpx.Response(200, content=b"{}")

        budget_mid = SessionCallBudget.for_mode("work")
        req_mid = orchestrator_input()
        async with OllamaAttempt(TEST_CONFIG, transport=httpx.MockTransport(_hanging_handler)) as client_mid:
            sha_mid = client_mid.prepare(req_mid).request_body_sha256
            runner_mid = TurnRunner(
                client_mid,
                gate_qwen38,
                admission=budget_mid,
                observer=JournalStoreTurnObserver(store),
                utc_now=_utc_step(),
            )
            task = asyncio.create_task(
                runner_mid.run_turn(
                    req_mid,
                    context=TurnContext(
                        session_id="sess-t06-stop-mid",
                        role="orchestrator",
                        turn_id="t-mid",
                        model_call_id="mc-mid",
                        env="eval",
                    ),
                )
            )
            await asyncio.wait_for(post_started.wait(), timeout=2.0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not runner_mid.slot.locked()

        assert budget_mid.used == 1
        fin_mid = store.list_events(scope_kind="session", scope_id="sess-t06-stop-mid", kind="model.finished")
        assert len(fin_mid) == 1
        assert fin_mid[0].payload["status"] == "cancelled"
        assert fin_mid[0].payload["http_status"] is None
        assert fin_mid[0].payload["ttft_ns"] is None
        assert fin_mid[0].payload["ttft_missing_reason"] == "attempt_cancelled"
        assert fin_mid[0].payload["request_body_sha256"] == sha_mid
    finally:
        engine.dispose()


# ===========================================================================
# O-02-T07: Quota ceilings (100 work / 400 add) & retry admission denied on last slot
# ===========================================================================


@pytest.mark.parametrize(
    ("mode", "ceiling"),
    [
        ("work", WORK_SESSION_CALL_LIMIT),
        ("add", ADD_SESSION_CALL_LIMIT),
    ],
)
async def test_o02_t07_quota_100_400_and_retry_admission_denied_with_preflight_hash(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
    mode: Any,
    ceiling: int,
) -> None:
    """O-02-T07: Last slot (100/400) works; retry denied on last slot emits preflight with body hash."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / f'o02_t07_{mode}.db'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    sid_ok = f"sess-t07-ok-{mode}"
    sid_retry = f"sess-t07-ret-{mode}"
    store.open_session(sid_ok, mode=mode, ts="2026-12-18T12:00:00Z")
    store.open_session(sid_retry, mode=mode, ts="2026-12-18T12:00:00Z")
    req = orchestrator_input()

    try:
        # Part A: Attempt #100 / #400 succeeds, then #101 / #401 is denied pre-POST with hash.
        wire_ok = WireRecorder(ollama_envelope(content="last-slot-ok"))
        budget_ok = SessionCallBudget.for_mode(mode, used=ceiling - 1)
        async with OllamaAttempt(TEST_CONFIG, transport=wire_ok.transport()) as client_ok:
            expected_sha = client_ok.prepare(req).request_body_sha256
            runner_ok = TurnRunner(
                client_ok,
                gate_qwen38,
                admission=budget_ok,
                observer=JournalStoreTurnObserver(store),
                utc_now=_utc_step(),
            )
            r1 = await runner_ok.run_turn(
                req,
                context=TurnContext(session_id=sid_ok, role="orchestrator", turn_id="t-last", model_call_id="mc-last", env="eval"),
            )
            r2 = await runner_ok.run_turn(
                req,
                context=TurnContext(session_id=sid_ok, role="orchestrator", turn_id="t-over", model_call_id="mc-over", env="eval"),
            )

        assert isinstance(r1, Reply)
        assert budget_ok.used == ceiling
        assert isinstance(r2, NotSent) and r2.reason == "model_call_limit" and r2.attempts_sent == 0
        assert len(wire_ok.requests) == 1
        pf_ok = store.list_events(scope_kind="session", scope_id=sid_ok, kind="model.preflight")
        assert len(pf_ok) == 1
        assert pf_ok[0].payload["sent"] is False
        assert pf_ok[0].payload["reason"] == "model_call_limit"
        assert pf_ok[0].payload["request_body_sha256"] == expected_sha

        # Part B: Network failure exhausts last slot -> retry denied -> NotSent(model_call_limit, attempts_sent=1).
        def _net_fail(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("last-slot network drop", request=request)

        budget_ret = SessionCallBudget.for_mode(mode, used=ceiling - 1)
        post_count = [0]

        def _counting_fail(request: httpx.Request) -> httpx.Response:
            post_count[0] += 1
            return _net_fail(request)

        async with OllamaAttempt(TEST_CONFIG, transport=httpx.MockTransport(_counting_fail)) as client_ret:
            sha_ret = client_ret.prepare(req).request_body_sha256
            runner_ret = TurnRunner(
                client_ret,
                gate_qwen38,
                admission=budget_ret,
                observer=JournalStoreTurnObserver(store),
                utc_now=_utc_step(),
            )
            r_ret = await runner_ret.run_turn(
                req,
                context=TurnContext(
                    session_id=sid_retry, role="orchestrator", turn_id="t-ret", model_call_id="mc-ret", env="eval"
                ),
            )

        assert post_count[0] == 1
        assert budget_ret.used == ceiling
        assert isinstance(r_ret, NotSent)
        assert r_ret.reason == "model_call_limit"
        assert r_ret.attempts_sent == 1

        pf_ret = store.list_events(scope_kind="session", scope_id=sid_retry, kind="model.preflight")
        fin_ret = store.list_events(scope_kind="session", scope_id=sid_retry, kind="model.finished")
        assert len(fin_ret) == 1 and fin_ret[0].payload["status"] == "network"
        assert len(pf_ret) == 1
        assert pf_ret[0].payload["sent"] is False
        assert pf_ret[0].payload["reason"] == "model_call_limit"
        assert pf_ret[0].payload["attempts_sent"] == 1
        assert pf_ret[0].payload["request_body_sha256"] == sha_ret
    finally:
        engine.dispose()


# ===========================================================================
# O-02-T08: Same prompt_hash with 2 distinct inputs, partial usage (0 vs None),
# scripted fixture scrubbing, lost/incomplete GPU sample vs measured idle zero
# ===========================================================================


async def test_o02_t08_same_prompt_hash_partial_usage_scripted_fixture_and_gpu_missing_vs_idle_zero(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """O-02-T08: Same prompt_hash / distinct inputs, partial usage NULLs, fixture vs incomplete vs idle 0."""
    # 1) EngineMetrics.total_tokens & partial usage independence (0 preserved, None never coerced to 0).
    m_zero_seven = extract_engine_metrics(
        AIMessage(content="a", response_metadata={"prompt_eval_count": 0, "eval_count": 7})
    )
    assert m_zero_seven.prompt_eval_count == 0
    assert m_zero_seven.eval_count == 7
    assert m_zero_seven.total_tokens == 7

    m_partial = extract_engine_metrics(
        AIMessage(content="b", response_metadata={"prompt_eval_count": 12})
    )
    assert m_partial.prompt_eval_count == 12
    assert m_partial.eval_count is None
    assert m_partial.total_tokens is None

    m_none = extract_engine_metrics(AIMessage(content="c", response_metadata={}))
    assert m_none.prompt_eval_count is None
    assert m_none.eval_count is None
    assert m_none.total_tokens is None

    # 2) Same prompt_hash with two distinct inputs + partial usage persisted into SQLite.
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o02_t08.db'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    for sid in ("sess-t08-usage", "sess-t08-fix", "sess-t08-inc", "sess-t08-idle", "sess-t08-nosamp"):
        store.open_session(sid, mode="work", ts="2026-12-18T12:00:00Z")

    wire_usage = WireRecorder(
        ollama_envelope(content="r1", usage={"prompt_eval_count": 0, "eval_count": 7}),
        ollama_envelope(content="r2", usage={"prompt_eval_count": 12}),
    )
    inp_a = ModelInput(messages=(SystemMessage(STATIC_LOCAL_PROMPT), HumanMessage("Проверь web-01")))
    inp_b = ModelInput(
        messages=(SystemMessage(STATIC_LOCAL_PROMPT), HumanMessage("Проверь srv-1c и диски /mnt/nas"))
    )

    try:
        async with OllamaAttempt(TEST_CONFIG, transport=wire_usage.transport()) as client:
            runner = TurnRunner(
                client,
                gate_qwen38,
                admission=SessionCallBudget.for_mode("work"),
                observer=JournalStoreTurnObserver(store),
                utc_now=_utc_step(),
            )
            await runner.run_turn(
                inp_a,
                context=TurnContext(
                    session_id="sess-t08-usage",
                    role="local",
                    turn_id="t-1",
                    model_call_id="mc-u1",
                    prompt_hash=STATIC_LOCAL_PROMPT_HASH,
                    env="eval",
                ),
            )
            await runner.run_turn(
                inp_b,
                context=TurnContext(
                    session_id="sess-t08-usage",
                    role="local",
                    turn_id="t-2",
                    model_call_id="mc-u2",
                    prompt_hash=STATIC_LOCAL_PROMPT_HASH,
                    env="eval",
                ),
            )

        fin_usage = store.list_events(scope_kind="session", scope_id="sess-t08-usage", kind="model.finished")
        assert len(fin_usage) == 2
        # Same prompt_hash, distinct input hashes!
        assert fin_usage[0].payload["prompt_hash"] == fin_usage[1].payload["prompt_hash"] == STATIC_LOCAL_PROMPT_HASH
        assert fin_usage[0].payload["request_body_sha256"] != fin_usage[1].payload["request_body_sha256"]
        assert fin_usage[0].payload["prompt_eval_count"] == 0
        assert fin_usage[0].payload["eval_count"] == 7
        assert fin_usage[1].payload["prompt_eval_count"] == 12
        assert fin_usage[1].payload["eval_count"] is None

        # 3) Scripted fixture with live GPU sampler + rate attached -> NO real cost, NO real TTFT.
        scripted = ScriptedAttemptClient(
            steps=(
                ScriptedStep(
                    outcome=make_scripted_tool_reply("answer", {"text": "готово"}, call_id="c-fix")
                ),
            ),
            provenance=ScriptedProvenance(
                leaf_version="0.5",
                fixture_ref="scripted://o02-t08",
                test_id="o02-t08",
            ),
        )
        live_sampler = _ConfigurableGpuSampler(active_ns=2_000_000_000, complete=True)
        fix_runner = TurnRunner(
            scripted,
            gate_qwen38,
            admission=SessionCallBudget.for_mode("work"),
            observer=JournalStoreTurnObserver(store),
            gpu_sampler=live_sampler,
            gpu_rate_usd_per_hour=0.50,
            gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
            utc_now=_utc_step(),
        )
        fix_outcome = await fix_runner.run_turn(
            inp_a,
            context=TurnContext(session_id="sess-t08-fix", role="local", turn_id="t-fix", model_call_id="mc-fix", env="eval"),
        )
        assert isinstance(fix_outcome, Reply)
        assert fix_outcome.ttft is not None
        assert fix_outcome.ttft.ttft_ns is None
        assert fix_outcome.ttft.missing_reason == "scripted_attempt"
        assert live_sampler.calls == []  # Never even queried for fixture!

        fin_fix = store.list_events(scope_kind="session", scope_id="sess-t08-fix", kind="model.finished")[0].payload
        assert fin_fix["is_fixture"] is True
        assert fin_fix["gpu_ns"] is None
        assert fin_fix["active_gpu_time_ns"] is None
        assert fin_fix["gpu_complete"] is False
        assert fin_fix["gpu_missing_reason"] == "scripted_attempt"
        assert fin_fix["gpu_cost_usd"] is None
        assert fin_fix["ttft_ns"] is None
        assert fin_fix["ttft_missing_reason"] == "scripted_attempt"

        # 4) Incomplete/lost GPU sample -> gpu_cost_usd MUST be None (NEVER 0.0!).
        inc_sampler = _ConfigurableGpuSampler(
            active_ns=0, sample_count=2, complete=False, missing_reason="trailing_sample_gap_exceeded"
        )
        async with OllamaAttempt(TEST_CONFIG, transport=WireRecorder(ollama_envelope(content="inc")).transport()) as cli_inc:
            inc_runner = TurnRunner(
                cli_inc,
                gate_qwen38,
                admission=SessionCallBudget.for_mode("work"),
                observer=JournalStoreTurnObserver(store),
                gpu_sampler=inc_sampler,
                gpu_rate_usd_per_hour=0.50,
                gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
                utc_now=_utc_step(),
            )
            await inc_runner.run_turn(
                inp_a,
                context=TurnContext(session_id="sess-t08-inc", role="local", turn_id="t-inc", model_call_id="mc-inc", env="eval"),
            )
        fin_inc = store.list_events(scope_kind="session", scope_id="sess-t08-inc", kind="model.finished")[0].payload
        assert fin_inc["gpu_complete"] is False
        assert fin_inc["gpu_source"] == GPU_MEASUREMENT_SOURCE
        assert fin_inc["gpu_sample_count"] == 2
        assert fin_inc["gpu_missing_reason"] == "trailing_sample_gap_exceeded"
        assert fin_inc["gpu_ns"] is None
        assert fin_inc["active_gpu_time_ns"] is None
        assert fin_inc["gpu_cost_usd"] is None  # NEVER 0.0!

        # 5) Measured idle zero (complete=True, active_gpu_time_ns=0, sample_count=5) -> cost == 0.0 (distinct from None!).
        idle_sampler = _ConfigurableGpuSampler(active_ns=0, util_weighted_ns=0, sample_count=5, complete=True)
        async with OllamaAttempt(TEST_CONFIG, transport=WireRecorder(ollama_envelope(content="idle")).transport()) as cli_idle:
            idle_runner = TurnRunner(
                cli_idle,
                gate_qwen38,
                admission=SessionCallBudget.for_mode("work"),
                observer=JournalStoreTurnObserver(store),
                gpu_sampler=idle_sampler,
                gpu_rate_usd_per_hour=0.50,
                gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
                utc_now=_utc_step(),
            )
            await idle_runner.run_turn(
                inp_a,
                context=TurnContext(session_id="sess-t08-idle", role="local", turn_id="t-idle", model_call_id="mc-idle", env="eval"),
            )
        fin_idle = store.list_events(scope_kind="session", scope_id="sess-t08-idle", kind="model.finished")[0].payload
        assert fin_idle["gpu_complete"] is True
        assert fin_idle["gpu_sample_count"] == 5
        assert fin_idle["gpu_missing_reason"] is None
        assert fin_idle["active_gpu_time_ns"] == 0
        assert fin_idle["gpu_ns"] == 0
        assert fin_idle["gpu_cost_usd"] == 0.0  # Cleanly distinct from None!

        # 6) Sampler not configured -> explicit missing_reason="sampler_not_configured", cost=None.
        async with OllamaAttempt(TEST_CONFIG, transport=WireRecorder(ollama_envelope(content="nosamp")).transport()) as cli_no:
            no_runner = TurnRunner(
                cli_no,
                gate_qwen38,
                admission=SessionCallBudget.for_mode("work"),
                observer=JournalStoreTurnObserver(store),
                gpu_sampler=None,
                gpu_rate_usd_per_hour=0.50,
                utc_now=_utc_step(),
            )
            await no_runner.run_turn(
                inp_a,
                context=TurnContext(session_id="sess-t08-nosamp", role="local", turn_id="t-no", model_call_id="mc-no", env="eval"),
            )
        fin_no = store.list_events(scope_kind="session", scope_id="sess-t08-nosamp", kind="model.finished")[0].payload
        assert fin_no["gpu_complete"] is False
        assert fin_no["gpu_missing_reason"] == "sampler_not_configured"
        assert fin_no["gpu_cost_usd"] is None
    finally:
        engine.dispose()


# ===========================================================================
# O-02-T09: TTFT HTTP headers via httpx.MockTransport (positive + all negative cases)
# ===========================================================================


async def test_o02_t09_ttft_headers_positive_and_post_body_invariance(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """O-02-T09 positive: 5 valid headers -> exact ttft_ns, http_status=200, byte-identical POST body."""
    captured: list[tuple[bytes, dict[str, str]]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = request.read()
        hdrs = dict(request.headers)
        captured.append((body, hdrs))
        sent_attempt_id = request.headers[STACKHAND_ATTEMPT_ID_HEADER]
        resp_body = ollama_envelope(
            tool_calls=[
                {
                    "id": "call-t09",
                    "function": {
                        "name": "host.load_profile",
                        "arguments": {
                            "resource": '["cpu"]',
                            "step": "hour",
                            "window": {
                                "start": "2026-12-18T10:00:00Z",
                                "end": "2026-12-18T11:00:00Z",
                            },
                        },
                    },
                }
            ],
            thinking="T09 thinking retained verbatim",
            usage={
                "prompt_eval_duration": 999_000_000,  # Distinct from TTFT (245_000_000)
                "total_duration": 1_500_000_000,
            },
        )
        # Mixed-case response header names verify case-insensitive parsing.
        return httpx.Response(
            200,
            json=resp_body,
            headers={
                "x-stackhand-attempt-id": sent_attempt_id,
                "X-Stackhand-Ttft-Start-Monotonic-Ns": "1000000000000",
                "x-stackhand-ttft-first-token-monotonic-ns": "1000245000000",
                "X-STACKHAND-TTFT-CLOCK": EXPECTED_TTFT_CLOCK,
                "x-stackhand-ttft-measurer": DEFAULT_TTFT_MEASURER,
            },
        )

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o02_t09_pos.db'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("sess-t09-pos", mode="work", ts="2026-12-18T12:00:00Z")
    mem_obs = InMemoryTurnObserver()
    req = local_agent_input()

    try:
        async with OllamaAttempt(TEST_CONFIG, transport=httpx.MockTransport(_handler)) as client:
            prepared = client.prepare(req)
            runner = TurnRunner(
                client,
                gate_qwen38,
                admission=SessionCallBudget.for_mode("work"),
                observer=_FanoutObserver(mem_obs, JournalStoreTurnObserver(store)),
                utc_now=_utc_step(),
            )
            outcome = await runner.run_turn(
                req,
                context=TurnContext(
                    session_id="sess-t09-pos",
                    role="local",
                    turn_id="t-t09-1",
                    model_call_id="mc-t09-1",
                    env="eval",
                ),
            )
    finally:
        pass

    assert len(captured) == 1
    wire_body, wire_headers = captured[0]
    expected_attempt_id = derive_attempt_id("session", "sess-t09-pos", "mc-t09-1", 1)

    # Exact POST body invariance & attempt_id strictly in HTTP header (NEVER in body!).
    assert wire_body == prepared.body
    assert wire_headers[STACKHAND_ATTEMPT_ID_HEADER.lower()] == expected_attempt_id
    assert expected_attempt_id.encode("ascii") not in wire_body

    # Reply carries http_status, ttft, attempt_id, thinking, and exact native argument type.
    assert isinstance(outcome, Reply)
    assert outcome.http_status == 200
    assert outcome.attempt_id == expected_attempt_id
    assert outcome.ttft == TtftMeasurement(
        attempt_id=expected_attempt_id,
        start_monotonic_ns=1_000_000_000_000,
        first_token_monotonic_ns=1_000_245_000_000,
        ttft_ns=245_000_000,
        clock=EXPECTED_TTFT_CLOCK,
        measurer=DEFAULT_TTFT_MEASURER,
        missing_reason=None,
    )
    assert outcome.message.additional_kwargs[REASONING_CONTENT_KEY] == "T09 thinking retained verbatim"
    assert outcome.message.tool_calls[0]["args"]["resource"] == '["cpu"]'
    assert type(outcome.message.tool_calls[0]["args"]["resource"]) is str

    # JournalStore model.started & model.finished carry identical attempt_id & full TTFT fields.
    st = store.list_events(scope_kind="session", scope_id="sess-t09-pos", kind="model.started")[0].payload
    fin = store.list_events(scope_kind="session", scope_id="sess-t09-pos", kind="model.finished")[0].payload
    assert st["attempt_id"] == expected_attempt_id
    assert fin["attempt_id"] == expected_attempt_id
    assert fin["http_status"] == 200
    assert fin["ttft_start_monotonic_ns"] == 1_000_000_000_000
    assert fin["ttft_first_token_monotonic_ns"] == 1_000_245_000_000
    assert fin["ttft_ns"] == 245_000_000
    assert fin["ttft_clock"] == EXPECTED_TTFT_CLOCK
    assert fin["ttft_measurer"] == DEFAULT_TTFT_MEASURER
    assert fin["ttft_missing_reason"] is None
    assert fin["prompt_eval_duration"] == 999_000_000
    assert fin["ttft_ns"] != fin["prompt_eval_duration"]
    engine.dispose()


@pytest.mark.parametrize(
    ("case_name", "make_headers", "expected_reason"),
    [
        ("all_headers_missing", lambda _aid: {}, "missing_headers"),
        (
            "missing_attempt_id",
            lambda _aid: {
                STACKHAND_TTFT_START_HEADER: "1000",
                STACKHAND_TTFT_FIRST_TOKEN_HEADER: "1500",
                STACKHAND_TTFT_CLOCK_HEADER: EXPECTED_TTFT_CLOCK,
                STACKHAND_TTFT_MEASURER_HEADER: DEFAULT_TTFT_MEASURER,
            },
            "missing_attempt_id",
        ),
        (
            "attempt_id_mismatch",
            lambda _aid: _ttft_headers("att-wrong-id-999"),
            "attempt_id_mismatch",
        ),
        (
            "missing_clock",
            lambda aid: {
                STACKHAND_ATTEMPT_ID_HEADER: aid,
                STACKHAND_TTFT_START_HEADER: "1000",
                STACKHAND_TTFT_FIRST_TOKEN_HEADER: "1500",
                STACKHAND_TTFT_MEASURER_HEADER: DEFAULT_TTFT_MEASURER,
            },
            "missing_clock",
        ),
        (
            "incompatible_clock",
            lambda aid: _ttft_headers(aid, clock="wall_clock_utc"),
            "incompatible_clock",
        ),
        (
            "missing_measurer",
            lambda aid: {
                STACKHAND_ATTEMPT_ID_HEADER: aid,
                STACKHAND_TTFT_START_HEADER: "1000",
                STACKHAND_TTFT_FIRST_TOKEN_HEADER: "1500",
                STACKHAND_TTFT_CLOCK_HEADER: EXPECTED_TTFT_CLOCK,
            },
            "missing_measurer",
        ),
        (
            "missing_start_mark",
            lambda aid: {
                STACKHAND_ATTEMPT_ID_HEADER: aid,
                STACKHAND_TTFT_FIRST_TOKEN_HEADER: "1500",
                STACKHAND_TTFT_CLOCK_HEADER: EXPECTED_TTFT_CLOCK,
                STACKHAND_TTFT_MEASURER_HEADER: DEFAULT_TTFT_MEASURER,
            },
            "missing_start_mark",
        ),
        (
            "missing_first_token_mark",
            lambda aid: {
                STACKHAND_ATTEMPT_ID_HEADER: aid,
                STACKHAND_TTFT_START_HEADER: "1000",
                STACKHAND_TTFT_CLOCK_HEADER: EXPECTED_TTFT_CLOCK,
                STACKHAND_TTFT_MEASURER_HEADER: DEFAULT_TTFT_MEASURER,
            },
            "missing_first_token_mark",
        ),
        (
            "non_monotonic_order",
            lambda aid: _ttft_headers(aid, start_ns=2_000_000, first_token_ns=1_999_999),
            "non_monotonic_order",
        ),
        (
            "malformed_start_negative",
            lambda aid: {
                **_ttft_headers(aid),
                STACKHAND_TTFT_START_HEADER: "-100",
            },
            "malformed_start_mark",
        ),
        (
            "malformed_start_zero",
            lambda aid: {
                **_ttft_headers(aid),
                STACKHAND_TTFT_START_HEADER: "0",
            },
            "malformed_start_mark",
        ),
        (
            "malformed_start_non_int",
            lambda aid: {
                **_ttft_headers(aid),
                STACKHAND_TTFT_START_HEADER: "123.45",
            },
            "malformed_start_mark",
        ),
        (
            "malformed_first_token_negative",
            lambda aid: {
                **_ttft_headers(aid),
                STACKHAND_TTFT_FIRST_TOKEN_HEADER: "-5",
            },
            "malformed_first_token_mark",
        ),
        (
            "malformed_first_token_non_int",
            lambda aid: {
                **_ttft_headers(aid),
                STACKHAND_TTFT_FIRST_TOKEN_HEADER: "not-a-number",
            },
            "malformed_first_token_mark",
        ),
    ],
)
async def test_o02_t09_ttft_headers_all_negative_modes_never_substitute_engine_durations(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
    case_name: str,
    make_headers: Any,
    expected_reason: str,
) -> None:
    """O-02-T09 negative: every invalid header mode yields ttft_ns=None and NEVER substitutes durations."""

    def _handler(request: httpx.Request) -> httpx.Response:
        sent_aid = request.headers[STACKHAND_ATTEMPT_ID_HEADER]
        return httpx.Response(
            200,
            json=ollama_envelope(
                content=f"ok-{case_name}",
                usage={
                    "prompt_eval_duration": 410_000_000,
                    "total_duration": 950_000_000,
                },
            ),
            headers=make_headers(sent_aid),
        )

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / f'o02_t09_{case_name}.db'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    sid = f"sess-t09-{case_name}"
    store.open_session(sid, mode="work", ts="2026-12-18T12:00:00Z")

    try:
        async with OllamaAttempt(TEST_CONFIG, transport=httpx.MockTransport(_handler)) as client:
            runner = TurnRunner(
                client,
                gate_qwen38,
                admission=SessionCallBudget.for_mode("work"),
                observer=JournalStoreTurnObserver(store),
                utc_now=_utc_step(),
            )
            outcome = await runner.run_turn(
                orchestrator_input(),
                context=TurnContext(
                    session_id=sid,
                    role="orchestrator",
                    turn_id="t-1",
                    model_call_id="mc-1",
                    env="eval",
                ),
            )
    finally:
        pass

    assert isinstance(outcome, Reply)
    assert outcome.http_status == 200
    assert outcome.ttft is not None
    assert outcome.ttft.ttft_ns is None
    assert outcome.ttft.missing_reason == expected_reason

    if case_name == "non_monotonic_order":
        # Preserves parsed diagnostic marks without emitting negative TTFT.
        assert outcome.ttft.start_monotonic_ns == 2_000_000
        assert outcome.ttft.first_token_monotonic_ns == 1_999_999

    fin = store.list_events(scope_kind="session", scope_id=sid, kind="model.finished")[0].payload
    assert fin["http_status"] == 200
    assert fin["ttft_ns"] is None
    assert fin["ttft_missing_reason"] == expected_reason
    # Engine durations stay strictly in their own fields — NEVER copied into ttft_ns!
    assert fin["prompt_eval_duration"] == 410_000_000
    assert fin["total_duration"] == 950_000_000
    engine.dispose()


def test_o02_t09_parse_ttft_response_headers_duplicate_headers_rejected() -> None:
    """Duplicate conflicting TTFT headers on httpx.Headers are strictly rejected."""
    headers = httpx.Headers(
        [
            (STACKHAND_ATTEMPT_ID_HEADER, "att-1"),
            (STACKHAND_ATTEMPT_ID_HEADER, "att-2"),
            (STACKHAND_TTFT_START_HEADER, "1000"),
            (STACKHAND_TTFT_FIRST_TOKEN_HEADER, "2000"),
            (STACKHAND_TTFT_CLOCK_HEADER, EXPECTED_TTFT_CLOCK),
            (STACKHAND_TTFT_MEASURER_HEADER, DEFAULT_TTFT_MEASURER),
        ]
    )
    parsed = parse_ttft_response_headers(headers, expected_attempt_id="att-1")
    assert parsed.ttft_ns is None
    assert parsed.missing_reason == "attempt_id_mismatch"


async def test_o02_t09_scripted_imitation_cannot_forge_ttft(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """O-02-T09: ScriptedAttemptClient ALWAYS scrubs TTFT to None with reason='scripted_attempt'."""
    forged_reply = Reply(
        message=AIMessage(content="forged"),
        elapsed_ns=5_000,
        ttft=TtftMeasurement(
            attempt_id="att-forged",
            start_monotonic_ns=100,
            first_token_monotonic_ns=200,
            ttft_ns=100,
            clock=EXPECTED_TTFT_CLOCK,
            measurer=DEFAULT_TTFT_MEASURER,
            missing_reason=None,
        ),
    )
    scripted = ScriptedAttemptClient(
        steps=(ScriptedStep(outcome=forged_reply),),
        provenance=ScriptedProvenance(leaf_version="0.5", fixture_ref="scripted://o02-t09-forged"),
    )
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o02_t09_scripted.db'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("sess-t09-scripted", mode="work", ts="2026-12-18T12:00:00Z")
    try:
        runner = TurnRunner(
            scripted,
            gate_qwen38,
            admission=SessionCallBudget.for_mode("work"),
            observer=JournalStoreTurnObserver(
                store,
                gpu_rate_usd_per_hour=DEFAULT_GPU_HOURLY_RATE_USD,
                gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
            ),
            utc_now=_utc_step(),
        )
        outcome = await runner.run_turn(
            orchestrator_input(),
            context=TurnContext(
                session_id="sess-t09-scripted",
                role="orchestrator",
                turn_id="t-1",
                model_call_id="mc-1",
                env="eval",
            ),
        )
        assert isinstance(outcome, Reply)
        assert outcome.ttft is not None
        assert outcome.ttft.ttft_ns is None
        assert outcome.ttft.missing_reason == "scripted_attempt"
        fin = store.list_events(
            scope_kind="session", scope_id="sess-t09-scripted", kind="model.finished"
        )[0].payload
        assert fin["is_fixture"] is True
        assert fin["ttft_ns"] is None
        assert fin["ttft_missing_reason"] == "scripted_attempt"
        assert fin["gpu_cost_usd"] is None
    finally:
        engine.dispose()


# ===========================================================================
# O-02-T11: 1.8 GPU-s @ $0.50/h -> $0.00025 parity + digest swap detection
# ===========================================================================


async def test_o02_t11_gpu_cost_parity_1_8s_rd003_and_digest_swap_detection(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """O-02-T11: 1.8 GPU-s @ $0.50/h == $0.00025 parity across TurnRunner/I11/U13; digest swap detected."""
    assert compute_attempt_gpu_cost_usd(
        active_gpu_time_ns=1_800_000_000,
        gpu_complete=True,
        is_fixture=False,
        gpu_rate_usd_per_hour=DEFAULT_GPU_HOURLY_RATE_USD,
    ) == pytest.approx(0.00025, rel=1e-12, abs=1e-15)

    digest_a = "aaaa" * 16
    digest_b = "bbbb" * 16
    identity_a = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE,
        TEST_CONFIG,
        runtime_tag_digest=digest_a,
    )
    identity_b = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE,
        TEST_CONFIG,
        runtime_tag_digest=digest_b,
    )
    assert identity_a.model_tag == identity_b.model_tag == QWEN38_27B_PROFILE.model_tag
    assert identity_a.model_hash == identity_a.build_hash
    assert identity_b.model_hash == identity_b.build_hash
    assert identity_a.model_hash != identity_b.model_hash
    assert identity_a.same_series_configuration(identity_b) is False

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o02_t11.db'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval", series_id="t11-series")
    store.open_session("sess-t11-a", mode="work", ts="2026-12-18T12:00:00Z")

    gpu_stub = _ConfigurableGpuSampler(
        active_ns=1_800_000_000,
        util_weighted_ns=1_440_000_000,  # Separate diagnostic metric — NEVER double-added!
        sample_count=18,
        complete=True,
    )
    req = local_agent_input()

    try:
        # Build A run
        async with OllamaAttempt(
            TEST_CONFIG,
            transport=WireRecorder(ollama_envelope(content="from-build-a")).transport(),
        ) as cli_a:
            runner_a = TurnRunner(
                cli_a,
                gate_qwen38,
                build_identity=identity_a,
                admission=SessionCallBudget.for_mode("work"),
                observer=JournalStoreTurnObserver(store),
                gpu_sampler=gpu_stub,
                gpu_rate_usd_per_hour=DEFAULT_GPU_HOURLY_RATE_USD,
                gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
                utc_now=_utc_step(datetime(2026, 12, 18, 12, 0, 1, tzinfo=UTC)),
            )
            await runner_a.run_turn(
                req,
                context=TurnContext(
                    session_id="sess-t11-a",
                    role="local",
                    turn_id="t-a",
                    model_call_id="mc-a",
                    prompt_hash=STATIC_LOCAL_PROMPT_HASH,
                    env="eval",
                ),
            )
        store.close_session("sess-t11-a", reason="stopped", ts="2026-12-18T12:00:05Z")

        # Verify single-call parity for sess-t11-a: TurnRunner == I11 compute_gpu_cost == U13 compute_resource_stats.
        fin_a = store.list_events(scope_kind="session", scope_id="sess-t11-a", kind="model.finished")[0].payload
        assert fin_a["model_hash"] == identity_a.build_hash
        assert fin_a["gpu_ns"] == 1_800_000_000
        assert fin_a["active_gpu_time_ns"] == 1_800_000_000
        assert fin_a["util_weighted_gpu_time_ns"] == 1_440_000_000
        assert fin_a["gpu_source"] == GPU_MEASUREMENT_SOURCE
        assert fin_a["gpu_sample_count"] == 18
        assert fin_a["gpu_complete"] is True
        assert fin_a["gpu_missing_reason"] is None
        assert fin_a["gpu_rate_usd_per_hour"] == pytest.approx(0.50)
        assert fin_a["gpu_rate_source"] == DEFAULT_GPU_RATE_SOURCE
        assert fin_a["gpu_cost_usd"] == pytest.approx(0.00025, rel=1e-12, abs=1e-15)

        i11_gpu = compute_gpu_cost(
            load_journal_events(engine, env="eval", series_id="t11-series"),
            hourly_rate_usd=0.50,
        )
        u13_res = compute_resource_stats(
            engine,
            env="eval",
            from_utc="2026-12-18T11:59:00Z",
            to_utc="2026-12-18T12:05:00Z",
            series_id="t11-series",
            gpu_hourly_rate_usd=0.50,
        )
        assert i11_gpu.total_gpu_seconds == pytest.approx(1.8)
        assert i11_gpu.total_cost_usd == pytest.approx(0.00025)
        assert u13_res.total_cost_usd == pytest.approx(0.00025)
        assert math.isclose(fin_a["gpu_cost_usd"], i11_gpu.total_cost_usd or 0.0, rel_tol=1e-12)
        assert math.isclose(fin_a["gpu_cost_usd"], u13_res.total_cost_usd or 0.0, rel_tol=1e-12)

        # Build B run (same tag, swapped digest -> distinct model_hash recorded, zero mixing!).
        store.open_session("sess-t11-b", mode="work", ts="2026-12-18T12:00:10Z")
        async with OllamaAttempt(
            TEST_CONFIG,
            transport=WireRecorder(ollama_envelope(content="from-build-b")).transport(),
        ) as cli_b:
            runner_b = TurnRunner(
                cli_b,
                gate_qwen38,
                build_identity=identity_b,
                admission=SessionCallBudget.for_mode("work"),
                observer=JournalStoreTurnObserver(store),
                gpu_sampler=gpu_stub,
                gpu_rate_usd_per_hour=DEFAULT_GPU_HOURLY_RATE_USD,
                gpu_rate_source=DEFAULT_GPU_RATE_SOURCE,
                utc_now=_utc_step(datetime(2026, 12, 18, 12, 0, 11, tzinfo=UTC)),
            )
            await runner_b.run_turn(
                req,
                context=TurnContext(
                    session_id="sess-t11-b",
                    role="local",
                    turn_id="t-b",
                    model_call_id="mc-b",
                    prompt_hash=STATIC_LOCAL_PROMPT_HASH,
                    env="eval",
                ),
            )
        fin_b = store.list_events(scope_kind="session", scope_id="sess-t11-b", kind="model.finished")[0].payload
        assert fin_b["model"] == fin_a["model"] == QWEN38_27B_PROFILE.model_tag
        assert fin_b["model_hash"] == identity_b.build_hash
        assert fin_b["model_hash"] != fin_a["model_hash"]
    finally:
        engine.dispose()


# ===========================================================================
# O-04 item 5 / 04.4: request_body_sha256 lifecycle + raw_ollama_tool_calls_json
# wire key order preserved through SQLite JournalStore._canonical_json
# ===========================================================================


async def test_o04_item5_request_body_sha256_lifecycle_and_raw_tool_calls_key_order_roundtrip(
    gate_qwen38: ContextBudgetGate,
    tmp_path: Path,
) -> None:
    """O-04 item 5: request_body_sha256 on preflight/started/finished & raw wire key order survives sort_keys=True."""
    raw_wire_response = (
        '{"model":"stackhand-qwen38-27b:q8","done":true,"done_reason":"stop",'
        '"message":{"role":"assistant","content":"","tool_calls":['
        '{"function":{"arguments":{"z_param":1,"a_param":{"zeta":true,"alpha":"raw"},"m_param":"mid"},'
        '"name":"custom.ordered"},"id":"call-ord-1"},'
        '{"function":{"arguments":"{\\"y\\":2,\\"b\\":1}","name":"custom.strargs"},"id":"call-ord-2"}'
        "]}}"
    )
    captured_wire_body: list[bytes] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_wire_body.append(request.read())
        return httpx.Response(200, content=raw_wire_response.encode("utf-8"))

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o04_item5.db'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    store.open_session("sess-o04", mode="work", ts="2026-12-18T12:00:00Z")
    req = local_agent_input()

    try:
        async with OllamaAttempt(TEST_CONFIG, transport=httpx.MockTransport(_handler)) as client:
            prepared = client.prepare(req)
            budget = SessionCallBudget(limit=1)
            runner = TurnRunner(
                client,
                gate_qwen38,
                admission=budget,
                observer=JournalStoreTurnObserver(store),
                utc_now=_utc_step(),
            )
            # Call 1 succeeds (emits model.started + model.finished).
            r1 = await runner.run_turn(
                req,
                context=TurnContext(
                    session_id="sess-o04", role="local", turn_id="t-1", model_call_id="mc-1", env="eval"
                ),
            )
            # Call 2 hits quota limit (emits model.preflight).
            r2 = await runner.run_turn(
                req,
                context=TurnContext(
                    session_id="sess-o04", role="local", turn_id="t-2", model_call_id="mc-2", env="eval"
                ),
            )
    finally:
        pass

    assert isinstance(r1, Reply)
    assert isinstance(r2, NotSent) and r2.reason == "model_call_limit"
    assert len(captured_wire_body) == 1
    wire_sha256 = hashlib.sha256(captured_wire_body[0]).hexdigest()
    assert wire_sha256 == prepared.request_body_sha256

    st_ev = store.list_events(scope_kind="session", scope_id="sess-o04", kind="model.started")[0]
    fin_ev = store.list_events(scope_kind="session", scope_id="sess-o04", kind="model.finished")[0]
    pf_ev = store.list_events(scope_kind="session", scope_id="sess-o04", kind="model.preflight")[0]

    assert st_ev.payload["request_body_sha256"] == wire_sha256
    assert fin_ev.payload["request_body_sha256"] == wire_sha256
    assert pf_ev.payload["request_body_sha256"] == wire_sha256

    # SQLite _canonical_json sorts dict keys alphabetically on ollama_tool_calls...
    sorted_args_keys = list(fin_ev.payload["output"]["ollama_tool_calls"][0]["function"]["arguments"].keys())
    assert sorted_args_keys == ["a_param", "m_param", "z_param"]

    # ...while raw_ollama_tool_calls_json preserves EXACT original wire key order (including nested dicts & strings)!
    raw_json_str = fin_ev.payload["output"]["raw_ollama_tool_calls_json"]
    assert isinstance(raw_json_str, str)
    restored = json.loads(raw_json_str)
    assert list(restored[0].keys()) == ["function", "id"]
    assert list(restored[0]["function"].keys()) == ["arguments", "name"]
    assert list(restored[0]["function"]["arguments"].keys()) == ["z_param", "a_param", "m_param"]
    assert list(restored[0]["function"]["arguments"]["a_param"].keys()) == ["zeta", "alpha"]
    assert restored[1]["function"]["arguments"] == '{"y":2,"b":1}'
    assert_no_secrets(fin_ev.payload)
    engine.dispose()


# ===========================================================================
# O-01 01.4: i11_runner.py minimal_e2e_ns monotonic clock, UTC jump invariance,
# and missing-boundary handling
# ===========================================================================


class _MiniHostSession:
    async def read_file(self, path: str, **_kwargs: Any) -> bytes:
        if path == "/proc/stat":
            return b"cpu  1000 0 500 8500 0 0 0 0 0 0\n"
        if path == "/proc/meminfo":
            return (
                b"MemTotal:       4000000 kB\n"
                b"MemFree:        1500000 kB\n"
                b"MemAvailable:   2400000 kB\n"
            )
        raise FileNotFoundError(path)

    async def run_fixed(self, argv: tuple[str, ...]) -> CommandResult:
        return CommandResult(argv=argv, exit_status=0, stdout="  101 nginx 12.0 4.0 65536 www-data\n", stderr="")


class _MiniHostReader:
    async def before_delegate(self, timeout_s: float = 30.0) -> None:
        _ = timeout_s

    @asynccontextmanager
    async def open_session(self, timeout_s: float = 30.0) -> AsyncIterator[_MiniHostSession]:
        _ = timeout_s
        yield _MiniHostSession()


def _mini_ollama_tool_reply(
    model_tag: str,
    tool_name: str,
    arguments: Mapping[str, Any],
    call_id: str,
) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": model_tag,
            "done": True,
            "done_reason": "stop",
            "total_duration": 100_000_000,
            "load_duration": 1_000_000,
            "prompt_eval_count": 500,
            "prompt_eval_duration": 20_000_000,
            "eval_count": 20,
            "eval_duration": 79_000_000,
            "message": {
                "role": "assistant",
                "content": "",
                "thinking": "Шаг I11 O-01.",
                "tool_calls": [
                    {"id": call_id, "function": {"index": 0, "name": tool_name, "arguments": dict(arguments)}}
                ],
            },
        },
    )


async def test_o01_01_4_i11_minimal_e2e_monotonic_clock_utc_jump_invariance_and_missing_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """O-01 01.4: minimal_e2e_ns via monotonic clock, UTC jump invariant, missing boundary -> None+reason."""
    # Direct unit tests for compute_minimal_e2e_ns edge cases.
    assert compute_minimal_e2e_ns(100, 350, reply_ready=True) == (250, None)
    assert compute_minimal_e2e_ns(None, 350, reply_ready=True) == (None, "missing_start_boundary")
    assert compute_minimal_e2e_ns(100, None, reply_ready=False) == (None, "missing_reply_boundary")
    assert compute_minimal_e2e_ns(500, 400, reply_ready=True) == (None, "non_monotonic_clock")
    assert compute_minimal_e2e_ns(100, 200, reply_ready=True, failure_reason="repeat_timeout") == (
        None,
        "repeat_timeout",
    )

    async def _identity(_profile: BuildProfile) -> tuple[str, str, dict[str, Any]]:
        return (OLLAMA_TARGET_VERSION, "cc" * 32, {"model_preloaded_in_vram": True})

    # Part A: Normal minimal path with synthetic UTC wall-clock jump (+3600s) mid-request!
    # Monotonic clock ticks: start=10_000_000_000, end=14_321_000_000 -> exact 4_321_000_000 ns (4.321s).
    mono_ticks = iter([10_000_000_000, 14_321_000_000])
    utc_offset_s = [0]
    real_utc_now_iso = __import__("stackhand.app.db", fromlist=["utc_now_iso"]).utc_now_iso

    def _jumpy_utc_now_iso() -> str:
        base = datetime.now(UTC) + timedelta(seconds=utc_offset_s[0])
        return base.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    monkeypatch.setattr("stackhand.app.db.utc_now_iso", _jumpy_utc_now_iso)
    monkeypatch.setattr("stackhand.app.journal.utc_now_iso", _jumpy_utc_now_iso)

    def _client_factory_normal(profile: BuildProfile, seed: int) -> OllamaAttempt:
        def _handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode("utf-8"))
            tools = {t["function"]["name"] for t in payload.get("tools", []) if isinstance(t, Mapping)}
            tool_msgs = [m for m in payload.get("messages", []) if m.get("role") == "tool"]
            if "delegate" in tools:
                if len(tool_msgs) == 0:
                    # Simulate a massive +3600s wall-clock UTC jump right in the middle of the turn!
                    utc_offset_s[0] = 3600
                    return _mini_ollama_tool_reply(
                        profile.model_tag,
                        "delegate",
                        {"server-name": "web-01", "prompt": "Загрузка CPU и памяти"},
                        "c-o01-1",
                    )
                return _mini_ollama_tool_reply(
                    profile.model_tag,
                    "answer-user",
                    {"text": "На web-01 CPU 15%, память 40%."},
                    "c-o01-2",
                )
            if len(tool_msgs) == 0:
                return _mini_ollama_tool_reply(profile.model_tag, "host.now_resources", {}, "c-o01-3")
            return _mini_ollama_tool_reply(profile.model_tag, "answer", {"text": "CPU 15%, RAM 40%."}, "c-o01-4")

        return OllamaAttempt(profile.to_model_config(seed=seed), transport=httpx.MockTransport(_handler))

    def _mini_reader_factory(_t: Any, _c: Any) -> Any:
        return _MiniHostReader()

    db_dir_a = tmp_path / "dbs_a"
    report_a = await run_i11_live_paths(
        I11RunConfig(
            candidates=("qwen38-27b",),
            minimal_seeds=(1001,),
            typical_seeds=(),
            tracing_enabled=False,
            db_dir=db_dir_a,
        ),
        gpu_sampler=_ConfigurableGpuSampler(active_ns=1_800_000_000, complete=True),
        attempt_client_factory=_client_factory_normal,
        host_reader_factory=_mini_reader_factory,
        identity_and_warmup_fn=_identity,
        monotonic_ns_fn=lambda: next(mono_ticks),
    )

    rep_a = report_a["candidates"]["qwen38-27b"]["repeats"]["minimal"][0]
    summary_a = report_a["candidates"]["qwen38-27b"]["path_summaries"]["minimal"]
    assert rep_a["assistant_reply_present"] is True
    assert rep_a["minimal_e2e_ns"] == 4_321_000_000
    assert rep_a["minimal_e2e_s"] == pytest.approx(4.321)
    assert rep_a["minimal_e2e_method"] == MINIMAL_E2E_METHOD == "sender_monotonic_ns"
    assert rep_a["minimal_e2e_missing_reason"] is None
    assert isinstance(rep_a["minimal_e2e_request_command_id"], str)
    # Path summary exposes monotonic series cleanly.
    assert summary_a["minimal_e2e_monotonic"]["method"] == MINIMAL_E2E_METHOD
    assert summary_a["minimal_e2e_monotonic"]["sample_size"] == 1
    assert summary_a["minimal_e2e_monotonic"]["missing_count"] == 0
    assert summary_a["minimal_e2e_monotonic"]["values_ns"] == [4_321_000_000]
    assert summary_a["minimal_e2e_monotonic"]["p50_s"] == pytest.approx(4.321)

    # Confirm persisted directly in SQLite JournalStore under step="minimal_e2e_measurement".
    eng_a = create_sqlite_engine(f"sqlite:///{db_dir_a / 'i11-qwen38-27b.db'}")
    try:
        j_a = JournalStore(eng_a, env="eval")
        steps_a = j_a.list_events(scope_kind="session", scope_id=rep_a["session_id"], kind="add.step")
        e2e_ev = [e for e in steps_a if e.payload.get("step") == MINIMAL_E2E_STEP_NAME]
        assert len(e2e_ev) == 1
        assert e2e_ev[0].payload["outcome"] == "measured"
        assert e2e_ev[0].payload["minimal_e2e_ns"] == 4_321_000_000
        assert e2e_ev[0].payload["minimal_e2e_method"] == "sender_monotonic_ns"
        assert e2e_ev[0].payload["minimal_e2e_missing_reason"] is None
        assert e2e_ev[0].payload["request_command_id"] == rep_a["minimal_e2e_request_command_id"]
    finally:
        eng_a.dispose()

    # Restore real UTC clock for Part B.
    monkeypatch.setattr("stackhand.app.db.utc_now_iso", real_utc_now_iso)
    monkeypatch.setattr("stackhand.app.journal.utc_now_iso", real_utc_now_iso)

    # Part B: Lost reply boundary (orchestrator asks a clarification question -> NO ready assistant reply before Stop).
    mono_ticks_b = iter([50_000_000_000])

    def _client_factory_no_reply(profile: BuildProfile, seed: int) -> OllamaAttempt:
        def _handler(_request: httpx.Request) -> httpx.Response:
            return _mini_ollama_tool_reply(
                profile.model_tag,
                "ask-user",
                {"question": "Уточните, какой сервер проверить?"},
                "c-o01-ask",
            )

        return OllamaAttempt(profile.to_model_config(seed=seed), transport=httpx.MockTransport(_handler))

    db_dir_b = tmp_path / "dbs_b"
    report_b = await run_i11_live_paths(
        I11RunConfig(
            candidates=("qwen38-27b",),
            minimal_seeds=(1002,),
            typical_seeds=(),
            tracing_enabled=False,
            db_dir=db_dir_b,
        ),
        gpu_sampler=_ConfigurableGpuSampler(active_ns=1_000_000_000, complete=True),
        attempt_client_factory=_client_factory_no_reply,
        host_reader_factory=_mini_reader_factory,
        identity_and_warmup_fn=_identity,
        monotonic_ns_fn=lambda: next(mono_ticks_b),
    )

    rep_b = report_b["candidates"]["qwen38-27b"]["repeats"]["minimal"][0]
    summary_b = report_b["candidates"]["qwen38-27b"]["path_summaries"]["minimal"]
    assert rep_b["assistant_reply_present"] is False
    # ONLY minimal_e2e_ns is marked None with explicit missing_reason; GPU & model counts remain intact!
    assert rep_b["minimal_e2e_ns"] is None
    assert rep_b["minimal_e2e_s"] is None
    assert rep_b["minimal_e2e_method"] == "sender_monotonic_ns"
    assert rep_b["minimal_e2e_missing_reason"] == "missing_reply_boundary"
    assert rep_b["logical_model_calls"] == 1
    assert rep_b["gpu_measurement_complete"] is True
    assert rep_b["gpu_seconds"] == pytest.approx(1.0)
    assert summary_b["minimal_e2e_monotonic"]["sample_size"] == 0
    assert summary_b["minimal_e2e_monotonic"]["missing_count"] == 1
    assert summary_b["minimal_e2e_monotonic"]["missing_reasons"] == ["missing_reply_boundary"]

    eng_b = create_sqlite_engine(f"sqlite:///{db_dir_b / 'i11-qwen38-27b.db'}")
    try:
        j_b = JournalStore(eng_b, env="eval")
        steps_b = j_b.list_events(scope_kind="session", scope_id=rep_b["session_id"], kind="add.step")
        e2e_ev_b = [e for e in steps_b if e.payload.get("step") == MINIMAL_E2E_STEP_NAME]
        assert len(e2e_ev_b) == 1
        assert e2e_ev_b[0].payload["outcome"] == "missing"
        assert e2e_ev_b[0].payload["minimal_e2e_ns"] is None
        assert e2e_ev_b[0].payload["minimal_e2e_missing_reason"] == "missing_reply_boundary"
    finally:
        eng_b.dispose()
