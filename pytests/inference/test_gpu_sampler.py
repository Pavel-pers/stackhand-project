"""Deterministic CPU-only unit tests for uniform hardware GPU occupancy sampler (Phase I-6 Part 2a)."""

from __future__ import annotations

import asyncio
import json
import math
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import HumanMessage

from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore
from stackhand.app.metrics import compute_resource_stats
from stackhand.inference import (
    GPU_MEASUREMENT_SOURCE,
    QWEN38_27B_PROFILE,
    ContextBudgetGate,
    GpuIntervalMeasurement,
    GpuSample,
    GpuSamplerProtocol,
    HardwareGpuSampler,
    InMemoryTurnObserver,
    JournalStoreTurnObserver,
    ModelInput,
    OllamaAttempt,
    Reply,
    RunBuildIdentity,
    ScriptedAttemptClient,
    ScriptedProvenance,
    ScriptedStep,
    SessionCallBudget,
    TurnContext,
    TurnRunner,
    compute_gpu_cost,
    integrate_gpu_samples,
    load_journal_events,
    make_scripted_tool_reply,
    normalize_baseline_event,
    parse_nvidia_smi_line,
)
from stackhand.inference.gpu_sampler import (
    GPU_MEASUREMENT_SOURCE as MODULE_GPU_MEASUREMENT_SOURCE,
)
from stackhand.inference.gpu_sampler import (
    GpuIntervalMeasurement as ModuleGpuIntervalMeasurement,
)
from stackhand.inference.gpu_sampler import (
    GpuSample as ModuleGpuSample,
)
from stackhand.inference.gpu_sampler import (
    GpuSamplerProtocol as ModuleGpuSamplerProtocol,
)
from stackhand.inference.gpu_sampler import (
    HardwareGpuSampler as ModuleHardwareGpuSampler,
)
from stackhand.inference.gpu_sampler import (
    integrate_gpu_samples as module_integrate_gpu_samples,
)
from stackhand.inference.gpu_sampler import (
    parse_nvidia_smi_line as module_parse_nvidia_smi_line,
)


def _utc(offset_s: float = 0.0) -> datetime:
    return datetime(2026, 12, 10, 8, 30, 0, tzinfo=UTC) + timedelta(seconds=offset_s)


def _sample(t_ms: int, util: int, vram_mib: int = 30_450, remote_ts: str = "2026/12/10 08:30:00.000") -> GpuSample:
    return GpuSample(
        monotonic_ns=t_ms * 1_000_000,
        captured_utc=_utc(t_ms / 1000.0),
        remote_timestamp=remote_ts,
        gpu_util_pct=util,
        memory_used_mib=vram_mib,
    )


def test_public_api_exports_and_protocol_conformance() -> None:
    """Verify exact locked API symbols shared with Group E (E17) are re-exported cleanly."""
    assert GPU_MEASUREMENT_SOURCE == "nvidia_smi_l40_100ms"
    assert GPU_MEASUREMENT_SOURCE is MODULE_GPU_MEASUREMENT_SOURCE
    assert GpuSample is ModuleGpuSample
    assert GpuIntervalMeasurement is ModuleGpuIntervalMeasurement
    assert GpuSamplerProtocol is ModuleGpuSamplerProtocol
    assert HardwareGpuSampler is ModuleHardwareGpuSampler
    assert parse_nvidia_smi_line is module_parse_nvidia_smi_line
    assert integrate_gpu_samples is module_integrate_gpu_samples

    async def _empty_stream() -> AsyncIterator[str]:
        if False:
            yield ""

    sampler = HardwareGpuSampler(line_stream=_empty_stream())
    assert isinstance(sampler, GpuSamplerProtocol)


def test_parse_nvidia_smi_line_valid_and_malformed() -> None:
    """Verify real L40 nvidia-smi CSV lines parse cleanly and bad/header/[N/A] lines return None."""
    now = _utc()
    parsed = parse_nvidia_smi_line(
        "2026/12/10 08:33:14.832, 0, 30957",
        monotonic_ns=123_456_789,
        captured_utc=now,
    )
    assert parsed == GpuSample(
        monotonic_ns=123_456_789,
        captured_utc=now,
        remote_timestamp="2026/12/10 08:33:14.832",
        gpu_util_pct=0,
        memory_used_mib=30957,
    )

    with_units = parse_nvidia_smi_line(
        "2026/12/10 08:33:14.937, 98 %, 36180 MiB\n",
        monotonic_ns=223_456_789,
        captured_utc=now,
    )
    assert with_units is not None
    assert with_units.gpu_util_pct == 98
    assert with_units.memory_used_mib == 36180

    for bad_line in (
        "",
        "   ",
        "# comment",
        "timestamp, utilization.gpu [%], memory.used [MiB]",
        "2026/12/10 08:33:15.037, [N/A], 30957",
        "2026/12/10 08:33:15.037, 105, 30957",
        "2026/12/10 08:33:15.037, -1, 30957",
        "2026/12/10 08:33:15.037, 50, -10",
        "only_two, 50",
    ):
        assert parse_nvidia_smi_line(bad_line, monotonic_ns=100, captured_utc=now) is None

    with pytest.raises(ValueError, match="timezone-aware"):
        parse_nvidia_smi_line(
            "2026/12/10 08:33:14.832, 0, 30957",
            monotonic_ns=100,
            captured_utc=datetime(2026, 12, 10, 8, 33, 14),
        )


def test_integrate_active_vs_idle_and_monotonic_clipping() -> None:
    """Verify exact mid-tick clipping, active threshold separation, weighted time, and peaks."""
    samples = [
        _sample(0, util=0, vram_mib=29_000),
        _sample(100, util=50, vram_mib=30_500),
        _sample(200, util=100, vram_mib=31_200),
        _sample(300, util=0, vram_mib=31_000),
    ]

    # Query [50ms, 250ms]:
    # - [50, 100]: 50ms @ util=0%   -> idle
    # - [100, 200]: 100ms @ util=50% -> active 100ms, weighted 50ms
    # - [200, 250]: 50ms @ util=100% -> active 50ms, weighted 50ms
    m = integrate_gpu_samples(
        samples,
        start_monotonic_ns=50_000_000,
        end_monotonic_ns=250_000_000,
        active_threshold_pct=1,
    )
    assert m.complete is True
    assert m.missing_reason is None
    assert m.source == GPU_MEASUREMENT_SOURCE
    assert m.wall_ns == 200_000_000
    assert m.active_gpu_time_ns == 150_000_000
    assert math.isclose(m.active_gpu_seconds, 0.15, abs_tol=1e-9)
    assert m.util_weighted_gpu_time_ns == 100_000_000
    assert m.mean_util_pct == 50.0
    assert m.peak_util_pct == 100
    assert m.peak_vram_mib == 31_200
    assert m.sample_count == 2
    assert m.active_sample_count == 2

    as_dict = m.to_dict()
    assert as_dict["source"] == GPU_MEASUREMENT_SOURCE
    assert as_dict["active_gpu_time_ns"] == 150_000_000
    assert math.isclose(as_dict["active_gpu_seconds"], 0.15, abs_tol=1e-9)
    assert as_dict["complete"] is True

    # Higher active threshold (e.g. 60%) excludes the 50% tick from active time but keeps weighted time.
    m_thresh = integrate_gpu_samples(
        samples,
        start_monotonic_ns=50_000_000,
        end_monotonic_ns=250_000_000,
        active_threshold_pct=60,
    )
    assert m_thresh.complete is True
    assert m_thresh.active_gpu_time_ns == 50_000_000
    assert m_thresh.util_weighted_gpu_time_ns == 100_000_000
    assert m_thresh.active_sample_count == 1


def test_integrate_ignores_remote_timestamp_clock_skew() -> None:
    """Verify remote L40 wall-clock skew or NTP backward jump does not affect monotonic integration."""
    samples = [
        _sample(1000, util=80, remote_ts="2026/12/10 15:00:05.000"),
        _sample(1100, util=80, remote_ts="2026/12/10 01:00:00.000"),  # skewed backward 14h!
        _sample(1200, util=80, remote_ts="2027/01/01 00:00:00.000"),
    ]
    m = integrate_gpu_samples(
        samples,
        start_monotonic_ns=1_000_000_000,
        end_monotonic_ns=1_200_000_000,
    )
    assert m.complete is True
    assert m.active_gpu_time_ns == 200_000_000
    assert m.util_weighted_gpu_time_ns == 160_000_000
    assert m.mean_util_pct == 80.0


def test_integrate_missing_or_gapped_samples_returns_incomplete() -> None:
    """Verify empty, non-overlapping, or disconnected/gapped samples NEVER fabricate GPU time."""
    # 1. Empty buffer
    m_empty = integrate_gpu_samples([], start_monotonic_ns=100, end_monotonic_ns=200)
    assert m_empty.complete is False
    assert m_empty.active_gpu_time_ns == 0
    assert m_empty.util_weighted_gpu_time_ns == 0
    assert m_empty.mean_util_pct is None
    assert m_empty.peak_util_pct is None
    assert m_empty.peak_vram_mib is None
    assert m_empty.missing_reason == "no_gpu_samples"

    # 2. All samples strictly before interval (sampler stopped before attempt)
    m_before = integrate_gpu_samples(
        [_sample(100, 90), _sample(200, 90)],
        start_monotonic_ns=500_000_000,
        end_monotonic_ns=700_000_000,
    )
    assert m_before.complete is False
    assert m_before.active_gpu_time_ns == 0
    assert m_before.missing_reason == "no_samples_covering_interval"

    # 3. All samples strictly after interval
    m_after = integrate_gpu_samples(
        [_sample(800, 90), _sample(900, 90)],
        start_monotonic_ns=100_000_000,
        end_monotonic_ns=300_000_000,
    )
    assert m_after.complete is False
    assert m_after.active_gpu_time_ns == 0
    assert m_after.missing_reason == "no_samples_covering_interval"

    # 4. Mid-interval disconnect gap > max_gap_ns (5 seconds vs 2 second ceiling)
    m_gap = integrate_gpu_samples(
        [_sample(0, 90), _sample(5_000, 90)],
        start_monotonic_ns=0,
        end_monotonic_ns=5_000_000_000,
        max_gap_ns=2_000_000_000,
    )
    assert m_gap.complete is False
    assert m_gap.active_gpu_time_ns == 0
    assert m_gap.missing_reason == "sample_gap_exceeded"

    # 5. Trailing silence > max_gap_ns (sampler died mid-attempt)
    m_tail_dead = integrate_gpu_samples(
        [_sample(0, 90), _sample(100, 90)],
        start_monotonic_ns=0,
        end_monotonic_ns=4_000_000_000,
        max_gap_ns=2_000_000_000,
    )
    assert m_tail_dead.complete is False
    assert m_tail_dead.active_gpu_time_ns == 0
    assert m_tail_dead.missing_reason == "trailing_sample_gap_exceeded"


def test_integrate_trailing_partial_tick_within_gap_for_live_queries() -> None:
    """Verify immediate live query 40ms after the last 100ms sample completes cleanly."""
    samples = [_sample(0, 0), _sample(100, 90), _sample(200, 95)]
    m = integrate_gpu_samples(
        samples,
        start_monotonic_ns=50_000_000,
        end_monotonic_ns=240_000_000,
    )
    assert m.complete is True
    assert m.wall_ns == 190_000_000
    assert m.active_gpu_time_ns == 140_000_000  # [100,200] + [200,240]
    assert m.util_weighted_gpu_time_ns == 128_000_000  # 90ms + 38ms


@pytest.mark.asyncio
async def test_hardware_gpu_sampler_async_stream_and_interval() -> None:
    """Verify HardwareGpuSampler consumes injected async line stream deterministically."""
    lines = [
        "2026/12/10 08:33:14.000, 0, 30000\n",
        "malformed garbage line\n",
        "2026/12/10 08:33:14.100, 85, 30900\n",
        "2026/12/10 08:33:14.200, 95, 31100\n",
        "2026/12/10 08:33:14.300, 0, 30900\n",
    ]
    ticks = iter([0, 50_000_000, 100_000_000, 200_000_000, 300_000_000])

    async def _stream() -> AsyncIterator[str]:
        for ln in lines:
            yield ln
            await asyncio.sleep(0)

    async with HardwareGpuSampler(
        line_stream=_stream(),
        clock_ns=lambda: next(ticks),
        utc_now=lambda: _utc(),
    ) as sampler:
        count = await sampler.wait_for_samples(4, timeout_s=2.0)
        assert count == 4
        assert len(sampler.samples) == 4
        assert sampler.error is None

        m = sampler.measure_interval(100_000_000, 300_000_000)
        assert m.complete is True
        assert m.active_gpu_time_ns == 200_000_000
        assert m.util_weighted_gpu_time_ns == 180_000_000
        assert m.peak_util_pct == 95
        assert m.peak_vram_mib == 31_100


def test_hardware_gpu_sampler_for_ssh_command_is_readonly() -> None:
    """Verify HardwareGpuSampler.for_ssh builds exact read-only nvidia-smi SSH argv."""
    sampler = HardwareGpuSampler.for_ssh(
        ssh_target="ubuntu@10.0.0.50",
        ssh_key=Path("/tmp/test-gpu-key"),
        interval_ms=100,
    )
    assert sampler.source == GPU_MEASUREMENT_SOURCE
    assert sampler.ssh_cmd is not None
    cmd = sampler.ssh_cmd
    assert cmd[0] == "ssh"
    assert "BatchMode=yes" in cmd
    assert "-i" in cmd
    assert cmd[-2] == "ubuntu@10.0.0.50"
    assert cmd[-1] == (
        "nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used "
        "--format=csv,noheader,nounits -lms 100"
    )


def _make_mock_ollama_attempt(
    *,
    seed: int = 1001,
    clock_ticks: list[int],
) -> OllamaAttempt:
    ticks = iter(clock_ticks)

    async def _handler(_request: httpx.Request) -> httpx.Response:
        body = {
            "model": QWEN38_27B_PROFILE.model_tag,
            "created_at": "2026-12-10T08:30:01.000000Z",
            "message": {
                "role": "assistant",
                "content": "",
                "thinking": "Проверяю метрики узла.",
                "tool_calls": [
                    {
                        "id": "call_gpu_test_1",
                        "function": {
                            "index": 0,
                            "name": "host.now_resources",
                            "arguments": {},
                        },
                    }
                ],
            },
            "done": True,
            "done_reason": "stop",
            "total_duration": 2_100_000_000,
            "load_duration": 10_000_000,
            "prompt_eval_count": 42,
            "prompt_eval_duration": 200_000_000,
            "eval_count": 30,
            "eval_duration": 1_800_000_000,
        }
        return httpx.Response(200, content=json.dumps(body).encode("utf-8"))

    return OllamaAttempt(
        QWEN38_27B_PROFILE.to_model_config(seed=seed),
        transport=httpx.MockTransport(_handler),
        clock_ns=lambda: next(ticks),
    )


class _StubGpuSampler:
    def __init__(self, *, active_ns: int, complete: bool = True, missing_reason: str | None = None) -> None:
        self.calls: list[tuple[int, int]] = []
        self._active_ns = active_ns
        self._complete = complete
        self._missing_reason = missing_reason

    def measure_interval(self, start_monotonic_ns: int, end_monotonic_ns: int) -> GpuIntervalMeasurement:
        self.calls.append((start_monotonic_ns, end_monotonic_ns))
        wall = max(0, end_monotonic_ns - start_monotonic_ns)
        return GpuIntervalMeasurement(
            source=GPU_MEASUREMENT_SOURCE,
            start_monotonic_ns=start_monotonic_ns,
            end_monotonic_ns=end_monotonic_ns,
            wall_ns=wall,
            active_gpu_time_ns=self._active_ns if self._complete else 0,
            util_weighted_gpu_time_ns=int(self._active_ns * 0.9) if self._complete else 0,
            sample_count=20 if self._complete else 0,
            active_sample_count=18 if self._complete else 0,
            mean_util_pct=90.0 if self._complete else None,
            peak_util_pct=99 if self._complete else None,
            peak_vram_mib=30_950 if self._complete else None,
            complete=self._complete,
            missing_reason=self._missing_reason,
        )


@pytest.mark.asyncio
async def test_turn_runner_wires_gpu_ns_into_journal_and_parity_u13_i11(tmp_path: Path) -> None:
    """Verify TurnRunner(gpu_sampler=...) writes gpu_ns to SQLite JournalStore with U13<->I11 parity."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'gpu-parity.db'}")
    create_schema(engine)
    journal = JournalStore(engine, env="eval", series_id="gpu-parity-series")
    journal.open_session("sess-gpu-1", mode="work", ts=_utc(0.0))

    attempt_client = _make_mock_ollama_attempt(
        clock_ticks=[1_000_000_000, 3_200_000_000],  # 2.2s elapsed
    )
    gate = ContextBudgetGate(QWEN38_27B_PROFILE)
    identity = RunBuildIdentity.from_profile(
        QWEN38_27B_PROFILE,
        seed=1001,
        runtime_tag_digest="fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b",
    )
    gpu_stub = _StubGpuSampler(active_ns=1_800_000_000, complete=True)  # 1.8s active GPU
    in_mem = InMemoryTurnObserver()
    journal_obs = JournalStoreTurnObserver(journal)

    class _BothObservers:
        def on_preflight(self, record):
            in_mem.on_preflight(record)
            journal_obs.on_preflight(record)

        def on_started(self, record):
            in_mem.on_started(record)
            journal_obs.on_started(record)

        def on_finished(self, record):
            in_mem.on_finished(record)
            journal_obs.on_finished(record)

    runner = TurnRunner(
        attempt_client,
        gate,
        build_identity=identity,
        admission=SessionCallBudget.for_mode("work"),
        observer=_BothObservers(),
        gpu_sampler=gpu_stub,
        utc_now=lambda: _utc(2.0),
    )

    try:
        outcome = await runner.run_turn(
            ModelInput(messages=[HumanMessage(content="Проверь CPU")], tools=[]),
            context=TurnContext(
                session_id="sess-gpu-1",
                role="local_agent",
                turn_id="turn-1",
                model_call_id="mc-gpu-1",
                env="eval",
            ),
        )
    finally:
        await attempt_client.close()

    assert isinstance(outcome, Reply)
    assert gpu_stub.calls == [(1_000_000_000, 3_200_000_000)]
    assert len(in_mem.finished) == 1
    assert in_mem.finished[0].gpu_ns == 1_800_000_000
    assert in_mem.finished[0].gpu_time_source == GPU_MEASUREMENT_SOURCE

    journal.close_session("sess-gpu-1", reason="stopped", ts=_utc(5.0))

    # Cross-verify U13 compute_resource_stats vs I11 compute_gpu_cost at $0.50/h (RD-003).
    u13_res = compute_resource_stats(
        engine,
        env="eval",
        from_utc=_utc(-10.0),
        to_utc=_utc(30.0),
        series_id="gpu-parity-series",
        gpu_hourly_rate_usd=0.50,
    )
    events = load_journal_events(engine, env="eval", series_id="gpu-parity-series")
    i11_gpu = compute_gpu_cost(events, hourly_rate_usd=0.50)

    expected_gpu_h = 1.8 / 3600.0
    expected_cost = expected_gpu_h * 0.50
    assert u13_res.gpu_coverage_label == "1/1"
    assert u13_res.total_gpu_hours is not None
    assert u13_res.total_cost_usd is not None
    assert math.isclose(u13_res.total_gpu_hours, expected_gpu_h, rel_tol=1e-9)
    assert math.isclose(u13_res.total_cost_usd, expected_cost, rel_tol=1e-9)

    assert i11_gpu.cost_status == "complete"
    assert i11_gpu.total_gpu_seconds is not None
    assert i11_gpu.total_gpu_hours is not None
    assert i11_gpu.total_cost_usd is not None
    assert math.isclose(i11_gpu.total_gpu_seconds, 1.8, rel_tol=1e-9)
    assert math.isclose(i11_gpu.total_gpu_hours, u13_res.total_gpu_hours, rel_tol=1e-9)
    assert math.isclose(i11_gpu.total_cost_usd, u13_res.total_cost_usd, rel_tol=1e-9)
    # Ollama engine compute (0.2 + 1.8 = 2.0s) stays explicitly separate from 1.8s hardware GPU time.
    assert i11_gpu.engine_durations.engine_compute_seconds == pytest.approx(2.0)
    assert i11_gpu.engine_durations.is_gpu_occupancy_substitute is False

    # Also verify ModelFinishedRecord carries GPU_MEASUREMENT_SOURCE when normalized into compute_gpu_cost.
    direct_gpu = compute_gpu_cost(
        [normalize_baseline_event(rec) for rec in in_mem.finished],
        hourly_rate_usd=0.50,
    )
    assert direct_gpu.gpu_measurement_source == GPU_MEASUREMENT_SOURCE
    assert direct_gpu.cost_status == "complete"
    assert math.isclose(direct_gpu.total_gpu_seconds or 0.0, 1.8, rel_tol=1e-9)
    engine.dispose()


@pytest.mark.asyncio
async def test_turn_runner_scrubs_gpu_ns_on_fixture_and_incomplete_sampler(tmp_path: Path) -> None:
    """Verify is_fixture=True ALWAYS scrubs gpu_ns=None, and incomplete sampler NEVER writes 0."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'gpu-scrub.db'}")
    create_schema(engine)
    journal = JournalStore(engine, env="eval", series_id="gpu-scrub")
    journal.open_session("sess-fix", mode="work", ts=_utc(0.0))
    journal.open_session("sess-inc", mode="work", ts=_utc(0.0))

    gate = ContextBudgetGate(QWEN38_27B_PROFILE)

    # 1. Scripted fixture client with live gpu_sampler attached -> gpu_ns MUST remain None!
    scripted_client = ScriptedAttemptClient(
        steps=(
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "host.now_resources",
                    {},
                    call_id="call_fix_1",
                )
            ),
        ),
        provenance=ScriptedProvenance(
            test_id="gpu-scrub-fixture",
            variant="default",
            leaf_version="0.5",
            fixture_ref="scripted:gpu-scrub-fixture",
        ),
    )
    live_stub = _StubGpuSampler(active_ns=2_500_000_000, complete=True)
    fix_obs = InMemoryTurnObserver()

    fix_runner = TurnRunner(
        scripted_client,
        gate,
        admission=SessionCallBudget.for_mode("work"),
        observer=fix_obs,
        gpu_sampler=live_stub,
    )
    await fix_runner.run_turn(
        ModelInput(messages=[HumanMessage(content="fixture")], tools=[]),
        context=TurnContext(
            session_id="sess-fix",
            role="local_agent",
            turn_id="turn-fix",
            model_call_id="mc-fix-1",
            env="eval",
        ),
    )
    assert live_stub.calls == []  # sampler not even queried on scripted fixture!
    assert fix_obs.finished[0].is_fixture is True
    assert fix_obs.finished[0].gpu_ns is None
    assert fix_obs.finished[0].gpu_time_source is None

    # 2. Real attempt with incomplete GPU measurement -> gpu_ns MUST be None (NEVER 0)!
    attempt_client = _make_mock_ollama_attempt(clock_ticks=[1_000_000_000, 3_000_000_000])
    incomplete_stub = _StubGpuSampler(
        active_ns=0,
        complete=False,
        missing_reason="trailing_sample_gap_exceeded",
    )
    inc_obs = InMemoryTurnObserver()
    j_obs = JournalStoreTurnObserver(journal)

    class _Both:
        def on_preflight(self, rec):
            inc_obs.on_preflight(rec)
            j_obs.on_preflight(rec)

        def on_started(self, rec):
            inc_obs.on_started(rec)
            j_obs.on_started(rec)

        def on_finished(self, rec):
            inc_obs.on_finished(rec)
            j_obs.on_finished(rec)

    inc_runner = TurnRunner(
        attempt_client,
        gate,
        admission=SessionCallBudget.for_mode("work"),
        observer=_Both(),
        gpu_sampler=incomplete_stub,
        utc_now=lambda: _utc(2.0),
    )
    try:
        await inc_runner.run_turn(
            ModelInput(messages=[HumanMessage(content="incomplete")], tools=[]),
            context=TurnContext(
                session_id="sess-inc",
                role="local_agent",
                turn_id="turn-inc",
                model_call_id="mc-inc-1",
                env="eval",
            ),
        )
    finally:
        await attempt_client.close()

    assert len(incomplete_stub.calls) == 1
    assert inc_obs.finished[0].gpu_ns is None
    assert inc_obs.finished[0].gpu_time_source is None

    journal.close_session("sess-inc", reason="stopped", ts=_utc(3.0))
    u13_res = compute_resource_stats(
        engine,
        env="eval",
        from_utc=_utc(-5.0),
        to_utc=_utc(30.0),
        series_id="gpu-scrub",
        gpu_hourly_rate_usd=0.50,
    )
    assert u13_res.session_gpu_costs["sess-inc"].gpu_seconds is None
    assert u13_res.session_gpu_costs["sess-inc"].cost_usd is None
    assert u13_res.total_cost_usd is None

    i11_gpu = compute_gpu_cost(
        load_journal_events(engine, env="eval", series_id="gpu-scrub"),
        hourly_rate_usd=0.50,
    )
    assert i11_gpu.cost_status == "incomplete_gpu_measurements"
    assert i11_gpu.total_gpu_seconds is None
    assert i11_gpu.total_cost_usd is None
    engine.dispose()


async def test_hardware_gpu_sampler_is_running_lifecycle() -> None:
    """HardwareGpuSampler.is_running accurately tracks reader task lifecycle (before/during/after)."""
    gate_ev = asyncio.Event()

    async def _gated_stream() -> AsyncIterator[str]:
        yield "2026/12/10 08:33:14.832, 75, 30957\n"
        await gate_ev.wait()
        yield "2026/12/10 08:33:14.932, 0, 30957\n"

    sampler = HardwareGpuSampler(
        line_stream=_gated_stream(),
        wait_for_first_sample=True,
        startup_timeout_s=2.0,
    )
    assert sampler.is_running is False

    async with sampler:
        assert sampler.is_running is True
        assert len(sampler.samples) == 1
        gate_ev.set()
        await sampler.wait_for_samples(2, timeout_s=2.0)
        await asyncio.sleep(0.02)
        assert sampler.is_running is False
        assert len(sampler.samples) == 2

    assert sampler.is_running is False
