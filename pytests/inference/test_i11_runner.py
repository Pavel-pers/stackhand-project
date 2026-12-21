"""Deterministic CPU-only unit tests for Phase I-6 Part 2a (I11) runner and persisted live report."""

from __future__ import annotations

import json
import math
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from stackhand.agents.dispatch import ResolvedDelegateTarget
from stackhand.app.servers import TransportCredentials
from stackhand.handles.ssh import CommandResult
from stackhand.inference.client import OllamaAttempt
from stackhand.inference.gpu_sampler import GPU_MEASUREMENT_SOURCE, GpuIntervalMeasurement
from stackhand.inference.profiles import BuildProfile, default_repo_root
from stackhand.inference.stand._common import DEFAULT_STAND_REPORTS_DIR
from stackhand.inference.stand.i11_runner import (
    DEFAULT_I11_REPORT_FILENAME,
    I11_README_MARKER,
    I11RunConfig,
    assert_report_no_public_ips_or_secrets,
    collect_tracked_prompt_hashes,
    load_topology_coordinates,
    render_i11_markdown_section,
    run_i11_live_paths,
    write_i11_report_artifacts,
)
from stackhand.inference.types import OLLAMA_TARGET_VERSION
from stackhand.observability.redaction import SecretLeakageError, assert_no_secrets


class _FakeReadOnlyHostSession:
    """Offline read-only host session supplying deterministic /proc and ps snapshots."""

    def __init__(self, server_name: str) -> None:
        self._server_name = server_name
        self._stat_reads = 0

    async def read_file(self, path: str, **_kwargs: Any) -> bytes:
        if path == "/proc/stat":
            self._stat_reads += 1
            if self._server_name == "web-01":
                if self._stat_reads == 1:
                    return b"cpu  1000 0 500 8500 0 0 0 0 0 0\n"
                return b"cpu  1020 0 505 8575 0 0 0 0 0 0\n"  # 25% busy
            if self._stat_reads == 1:
                return b"cpu  2000 0 500 7500 0 0 0 0 0 0\n"
            return b"cpu  2005 0 505 7590 0 0 0 0 0 0\n"  # 10% busy
        if path == "/proc/meminfo":
            if self._server_name == "web-01":
                return (
                    b"MemTotal:       4000000 kB\n"
                    b"MemFree:        1500000 kB\n"
                    b"MemAvailable:   2400000 kB\n"
                )
            return (
                b"MemTotal:       8000000 kB\n"
                b"MemFree:        4000000 kB\n"
                b"MemAvailable:   6000000 kB\n"
            )
        raise FileNotFoundError(path)

    async def run_fixed(self, argv: tuple[str, ...]) -> CommandResult:
        if argv and argv[0] == "/usr/bin/ps":
            proc_name = "nginx" if self._server_name == "web-01" else "postgres"
            return CommandResult(
                argv=argv,
                exit_status=0,
                stdout=f"  101 {proc_name} 12.5 4.2 65536 www-data\n",
                stderr="",
            )
        return CommandResult(argv=argv, exit_status=0, stdout="", stderr="")


class _FakeReadOnlyHostReader:
    """Offline HostReader stub executing zero SSH/network I/O."""

    def __init__(self, server_name: str) -> None:
        self._server_name = server_name

    async def before_delegate(self, timeout_s: float = 30.0) -> None:
        _ = timeout_s

    @asynccontextmanager
    async def open_session(self, timeout_s: float = 30.0) -> AsyncIterator[_FakeReadOnlyHostSession]:
        _ = timeout_s
        yield _FakeReadOnlyHostSession(self._server_name)


class _DeterministicGpuSampler:
    """Offline GpuSamplerProtocol producing exact reproducible active GPU occupancy."""

    source = GPU_MEASUREMENT_SOURCE

    def __init__(self, active_ns_per_call: int = 1_500_000_000) -> None:
        self._active_ns = active_ns_per_call
        self.calls: list[tuple[int, int]] = []

    def measure_interval(self, start_monotonic_ns: int, end_monotonic_ns: int) -> GpuIntervalMeasurement:
        self.calls.append((start_monotonic_ns, end_monotonic_ns))
        wall = max(self._active_ns, end_monotonic_ns - start_monotonic_ns)
        return GpuIntervalMeasurement(
            source=GPU_MEASUREMENT_SOURCE,
            start_monotonic_ns=start_monotonic_ns,
            end_monotonic_ns=end_monotonic_ns,
            wall_ns=wall,
            active_gpu_time_ns=self._active_ns,
            util_weighted_gpu_time_ns=int(self._active_ns * 0.92),
            sample_count=15,
            active_sample_count=14,
            mean_util_pct=92.0,
            peak_util_pct=99,
            peak_vram_mib=30_960,
            complete=True,
            missing_reason=None,
        )


def _ollama_tool_response(
    model_tag: str,
    *,
    tool_name: str,
    arguments: Mapping[str, Any],
    call_id: str,
    thinking: str = "Выполняю следующий шаг.",
    eval_dur_ns: int = 1_400_000_000,
    pe_dur_ns: int = 200_000_000,
    load_dur_ns: int = 5_000_000,
) -> httpx.Response:
    body = {
        "model": model_tag,
        "created_at": "2026-12-10T08:30:01.000000Z",
        "message": {
            "role": "assistant",
            "content": "",
            "thinking": thinking,
            "tool_calls": [
                {
                    "id": call_id,
                    "function": {
                        "index": 0,
                        "name": tool_name,
                        "arguments": dict(arguments),
                    },
                }
            ],
        },
        "done": True,
        "done_reason": "stop",
        "total_duration": load_dur_ns + pe_dur_ns + eval_dur_ns,
        "load_duration": load_dur_ns,
        "prompt_eval_count": 1000,
        "prompt_eval_duration": pe_dur_ns,
        "eval_count": 40,
        "eval_duration": eval_dur_ns,
    }
    return httpx.Response(200, content=json.dumps(body).encode("utf-8"))


def _ollama_plain_prose_response(model_tag: str, text: str) -> httpx.Response:
    body = {
        "model": model_tag,
        "created_at": "2026-12-10T08:30:02.000000Z",
        "message": {
            "role": "assistant",
            "content": text,
            "thinking": "Формирую ответ без вызова инструмента.",
        },
        "done": True,
        "done_reason": "stop",
        "total_duration": 1_205_000_000,
        "load_duration": 5_000_000,
        "prompt_eval_count": 1100,
        "prompt_eval_duration": 200_000_000,
        "eval_count": 35,
        "eval_duration": 1_000_000_000,
    }
    return httpx.Response(200, content=json.dumps(body).encode("utf-8"))


def _make_stateful_mock_attempt_client(
    profile: BuildProfile,
    seed: int,
    *,
    inject_local_turn2_prose_rejection: bool = False,
) -> OllamaAttempt:
    """Build a real OllamaAttempt over httpx.MockTransport simulating authentic 4-call & 7-call flows."""
    call_idx = 0
    injected_once = False

    async def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_idx, injected_once
        call_idx += 1
        payload = json.loads(request.content.decode("utf-8"))
        tools = payload.get("tools", [])
        tool_names = {t["function"]["name"] for t in tools if isinstance(t, Mapping)}
        messages = payload.get("messages", [])
        tool_messages = [m for m in messages if m.get("role") == "tool"]
        user_messages = [m for m in messages if m.get("role") == "user"]
        user_text = " ".join(str(m.get("content", "")) for m in user_messages)

        # Orchestrator role (has 'delegate' and 'answer-user' in tool schema)
        if "delegate" in tool_names:
            is_typical = "Сравни" in user_text
            if not is_typical:
                if len(tool_messages) == 0:
                    return _ollama_tool_response(
                        profile.model_tag,
                        tool_name="delegate",
                        arguments={
                            "server-name": "web-01",
                            "prompt": "Узнай текущую загрузку CPU и памяти на сервере.",
                        },
                        call_id=f"call_orch_min_{seed}_1",
                    )
                return _ollama_tool_response(
                    profile.model_tag,
                    tool_name="answer-user",
                    arguments={"text": "На web-01 загрузка CPU 25%, память 40%."},
                    call_id=f"call_orch_min_{seed}_2",
                )

            # Typical two-host path: delegate web-01 -> delegate srv-1c -> answer-user (7 logical calls)
            if len(tool_messages) == 0:
                return _ollama_tool_response(
                    profile.model_tag,
                    tool_name="delegate",
                    arguments={
                        "server-name": "web-01",
                        "prompt": "Измерь текущую загрузку CPU и памяти на web-01.",
                    },
                    call_id=f"call_orch_typ_{seed}_1",
                )
            if len(tool_messages) == 1:
                return _ollama_tool_response(
                    profile.model_tag,
                    tool_name="delegate",
                    arguments={
                        "server-name": "srv-1c",
                        "prompt": "Измерь текущую загрузку CPU и памяти на srv-1c.",
                    },
                    call_id=f"call_orch_typ_{seed}_2",
                )
            return _ollama_tool_response(
                profile.model_tag,
                tool_name="answer-user",
                arguments={
                    "text": "На web-01 CPU 25%, память 40%; на srv-1c CPU 10%, память 25%. Выше на web-01."
                },
                call_id=f"call_orch_typ_{seed}_3",
            )

        # Local agent role (has 'host.now_resources' and 'answer')
        if len(tool_messages) == 0:
            return _ollama_tool_response(
                profile.model_tag,
                tool_name="host.now_resources",
                arguments={},
                call_id=f"call_local_res_{seed}_{call_idx}",
            )

        if inject_local_turn2_prose_rejection and not injected_once:
            injected_once = True
            return _ollama_plain_prose_response(
                profile.model_tag,
                "answer: Загрузка CPU на web-01 составляет 25%, памяти — 40%.",
            )

        return _ollama_tool_response(
            profile.model_tag,
            tool_name="answer",
            arguments={"text": "Измерено через host.now_resources: CPU 25%, память 40%."},
            call_id=f"call_local_ans_{seed}_{call_idx}",
        )

    clock_counter = [1_000_000_000]

    def _clock_ns() -> int:
        val = clock_counter[0]
        clock_counter[0] += 1_800_000_000  # 1.8s per physical attempt
        return val

    return OllamaAttempt(
        profile.to_model_config(seed=seed),
        transport=httpx.MockTransport(_handler),
        clock_ns=_clock_ns,
    )


def _offline_host_reader_factory(
    target: ResolvedDelegateTarget,
    _creds: TransportCredentials | None,
) -> Any:
    return _FakeReadOnlyHostReader(target.server_name)


async def _offline_identity_and_warmup(profile: BuildProfile) -> tuple[str, str, dict[str, Any]]:
    digest = (
        "fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b"
        if profile.candidate_id == "qwen38-27b"
        else "80ca873daa26fa4f20c6d93dfe39a5211de5ae52c4f0038a4045aa52ffa7e516"
    )
    return (
        OLLAMA_TARGET_VERSION,
        digest,
        {
            "model_preloaded_in_vram": True,
            "keep_alive": "30m",
            "unrecorded_in_journal": True,
            "load_duration_ns": 12_000_000,
            "load_duration_s": 0.012,
            "total_duration_ns": 250_000_000,
            "total_duration_s": 0.25,
            "ollama_ps": {
                "name": profile.model_tag,
                "full_vram_fit": True,
                "context_length": 65536,
            },
        },
    )


@pytest.mark.asyncio
async def test_i11_runner_offline_end_to_end_cross_verification_u13_and_i11(tmp_path: Path) -> None:
    """Execute full I11 runner offline and verify exact U13 <-> I11 parity and zero secrets."""
    exporter = InMemorySpanExporter()
    gpu_sampler = _DeterministicGpuSampler(active_ns_per_call=1_500_000_000)

    cfg = I11RunConfig(
        candidates=("qwen38-27b", "qwen36-35b-a3b-r38"),
        minimal_seeds=(1001, 1002),
        typical_seeds=(2001,),
        tracing_enabled=True,
        db_dir=tmp_path / "dbs",
    )

    report = await run_i11_live_paths(
        cfg,
        gpu_sampler=gpu_sampler,
        attempt_client_factory=lambda prof, seed: _make_stateful_mock_attempt_client(prof, seed),
        host_reader_factory=_offline_host_reader_factory,
        identity_and_warmup_fn=_offline_identity_and_warmup,
        span_exporter=exporter,
        forbidden_public_ips=("93.184.216.34", "93.184.216.35", "93.184.216.36"),
    )

    assert_no_secrets(report)
    assert set(report["prompt_hashes"].keys()) == {
        "orchestrator",
        "local_agent",
        "inspector",
        "curator",
    }
    assert set(report["candidates"].keys()) == {"qwen38-27b", "qwen36-35b-a3b-r38"}

    for cid in ("qwen38-27b", "qwen36-35b-a3b-r38"):
        cdata = report["candidates"][cid]
        assert cdata["warmup"]["model_preloaded_in_vram"] is True
        assert cdata["cross_verification"]["all_parity_checks_passed"] is True
        assert cdata["phoenix_traces"]["all_traces_indexed"] is True

        # Minimal path: 2 repeats * 4 calls = 8 calls, canonical matched 2/2.
        min_reps = cdata["repeats"]["minimal"]
        assert len(min_reps) == 2
        for rep in min_reps:
            assert rep["canonical_path_matched"] is True
            assert rep["logical_model_calls"] == 4
            assert rep["handle_calls"] == 1
            assert rep["handle_names"] == ["host.now_resources"]
            assert rep["gpu_measurement_complete"] is True
            assert math.isclose(rep["gpu_seconds"], 6.0, rel_tol=1e-9)  # 4 * 1.5s

        # Typical path: 1 repeat * 7 calls = 7 calls, 2 delegations (web-01, srv-1c).
        typ_reps = cdata["repeats"]["typical"]
        assert len(typ_reps) == 1
        assert typ_reps[0]["canonical_path_matched"] is True
        assert typ_reps[0]["logical_model_calls"] == 7
        assert typ_reps[0]["handle_calls"] == 2
        assert typ_reps[0]["delegated_servers"] == ["web-01", "srv-1c"]
        assert math.isclose(typ_reps[0]["gpu_seconds"], 10.5, rel_tol=1e-9)  # 7 * 1.5s

        # Total candidate GPU time = 15 calls * 1.5s = 22.5s @ $0.50/h -> exact U13 == I11.
        expected_gpu_s = 22.5
        expected_cost = expected_gpu_s * 0.50 / 3600.0
        assert math.isclose(cdata["i11_analysis"]["overall"]["gpu_cost"]["total_gpu_seconds"], expected_gpu_s)
        assert math.isclose(cdata["i11_analysis"]["overall"]["gpu_cost"]["total_cost_usd"], expected_cost)
        assert math.isclose(cdata["u13_analysis"]["overall"]["resources"]["total_cost_usd"], expected_cost)
        assert cdata["u13_analysis"]["overall"]["resources"]["gpu_coverage_label"] == "3/3"

    # Negative security checks on assert_report_no_public_ips_or_secrets.
    with pytest.raises(ValueError, match="raw external public IP"):
        assert_report_no_public_ips_or_secrets(
            {"host": "93.184.216.34"},
            forbidden_public_ips=("93.184.216.34",),
        )
    with pytest.raises(SecretLeakageError):
        assert_report_no_public_ips_or_secrets(
            {"leak": "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----"}
        )


@pytest.mark.asyncio
async def test_i11_runner_preserves_retry_diagnostic_recovery_and_no_secrets(tmp_path: Path) -> None:
    """Verify retry-diagnostic recovery on plain-prose rejection is preserved verbatim and never dropped."""
    gpu_sampler = _DeterministicGpuSampler(active_ns_per_call=1_000_000_000)
    cfg = I11RunConfig(
        candidates=("qwen36-35b-a3b-r38",),
        minimal_seeds=(1001,),
        typical_seeds=(),
        tracing_enabled=False,
        db_dir=tmp_path / "dbs",
    )

    report = await run_i11_live_paths(
        cfg,
        gpu_sampler=gpu_sampler,
        attempt_client_factory=lambda prof, seed: _make_stateful_mock_attempt_client(
            prof,
            seed,
            inject_local_turn2_prose_rejection=True,
        ),
        host_reader_factory=_offline_host_reader_factory,
        identity_and_warmup_fn=_offline_identity_and_warmup,
    )

    cdata = report["candidates"]["qwen36-35b-a3b-r38"]
    rep = cdata["repeats"]["minimal"][0]
    assert rep["assistant_reply_present"] is True
    assert rep["rejected_tool_calls"] == 1
    assert rep["retry_diagnostic_recovered"] is True
    assert rep["logical_model_calls"] == 5  # 4 canonical + 1 rejected plain-prose turn
    assert rep["canonical_path_matched"] is False
    assert rep["format_validity"]["denominator"] == 5
    assert rep["format_validity"]["fmt_json_numerator"] == 4
    assert math.isclose(rep["format_validity"]["fmt_json_value"], 0.8, rel_tol=1e-9)
    assert cdata["cross_verification"]["all_parity_checks_passed"] is True

    md = render_i11_markdown_section(report)
    assert "Phase I-6 Part 2a (`I11`)" in md
    assert "`qwen36-35b-a3b-r38`" in md
    assert "80.00%" in md


def test_write_i11_report_artifacts_updates_readme_idempotently(tmp_path: Path) -> None:
    """Verify README update preserves existing Phase I-5 content and replaces I11 section cleanly."""
    out_dir = tmp_path / "stand_reports"
    out_dir.mkdir(parents=True)
    readme_path = out_dir / "README.md"
    readme_path.write_text("# Phase I-5 Existing Content\n\nKeep me verbatim.\n", encoding="utf-8")

    fake_report: dict[str, Any] = {
        "schema_version": 1,
        "phase": "I-6-part-2a",
        "task_id": "I11",
        "executed_utc": {
            "started_at": "2026-12-10T08:40:00.000000Z",
            "finished_at": "2026-12-10T08:45:00.000000Z",
            "duration_s": 300.0,
        },
        "stand_config": {
            "env": "eval",
            "batch": 1,
            "ollama_base_url": "http://127.0.0.1:11434",
            "gpu_measurement_source": GPU_MEASUREMENT_SOURCE,
            "gpu_hourly_rate_usd": 0.50,
            "gpu_rate_source": "RD-003 (L40 48 GiB)",
            "prompts": {"minimal": "m", "typical": "t"},
            "seeds": {"minimal": [1001], "typical": [2001]},
        },
        "prompt_hashes": collect_tracked_prompt_hashes(),
        "candidates": {},
        "comparison": {},
    }

    j1, r1 = write_i11_report_artifacts(fake_report, out_dir)
    assert j1 == out_dir / DEFAULT_I11_REPORT_FILENAME
    assert r1 == readme_path
    text1 = readme_path.read_text(encoding="utf-8")
    assert "# Phase I-5 Existing Content" in text1
    assert text1.count(I11_README_MARKER) == 1

    # Second write replaces I11 section cleanly without duplicating marker.
    fake_report["executed_utc"]["duration_s"] = 301.5
    write_i11_report_artifacts(fake_report, out_dir)
    text2 = readme_path.read_text(encoding="utf-8")
    assert "# Phase I-5 Existing Content" in text2
    assert text2.count(I11_README_MARKER) == 1
    assert "301.5 s" in text2


def test_persisted_i11_live_paths_report_integrity_and_zero_secrets() -> None:
    """Validate persisted live models/inference/stand_reports/i11_live_paths.json locally (0 network)."""
    repo_root = default_repo_root()
    reports_dir = repo_root / DEFAULT_STAND_REPORTS_DIR
    report_path = reports_dir / DEFAULT_I11_REPORT_FILENAME
    readme_path = reports_dir / "README.md"

    assert report_path.is_file(), f"Missing persisted I11 live report: {report_path}"
    assert readme_path.is_file(), f"Missing stand_reports README: {readme_path}"

    topo = load_topology_coordinates(repo_root)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert_report_no_public_ips_or_secrets(
        report,
        forbidden_public_ips=topo["forbidden_public_ips"],
    )

    assert report["phase"] == "I-6-part-2a"
    assert report["task_id"] == "I11"
    assert report["stand_config"]["env"] == "eval"
    assert report["stand_config"]["batch"] == 1
    assert report["stand_config"]["gpu_measurement_source"] == GPU_MEASUREMENT_SOURCE
    assert report["stand_config"]["gpu_hourly_rate_usd"] == 0.5
    assert set(report["prompt_hashes"].keys()) == {
        "orchestrator",
        "local_agent",
        "inspector",
        "curator",
    }
    assert set(report["candidates"].keys()) == {"qwen38-27b", "qwen36-35b-a3b-r38"}

    for cid in ("qwen38-27b", "qwen36-35b-a3b-r38"):
        cdata = report["candidates"][cid]
        ident = cdata["manifest_identity"]
        assert ident["ollama_version"] == OLLAMA_TARGET_VERSION
        assert isinstance(ident["runtime_tag_digest"], str) and len(ident["runtime_tag_digest"]) == 64
        assert isinstance(ident["build_hash"], str) and len(ident["build_hash"]) == 64
        assert cdata["warmup"]["model_preloaded_in_vram"] is True

        assert len(cdata["repeats"]["minimal"]) == 5
        assert len(cdata["repeats"]["typical"]) == 3
        for rep in (*cdata["repeats"]["minimal"], *cdata["repeats"]["typical"]):
            assert rep["gpu_measurement_complete"] is True
            assert isinstance(rep["gpu_seconds"], (int, float)) and rep["gpu_seconds"] > 0.0
            assert isinstance(rep["gpu_cost_usd"], (int, float)) and rep["gpu_cost_usd"] > 0.0
            assert rep["engine_durations"]["is_gpu_occupancy_substitute"] is False

        assert cdata["cross_verification"]["all_parity_checks_passed"] is True
        assert cdata["i11_analysis"]["overall"]["gpu_cost"]["cost_status"] == "complete"
        assert cdata["u13_analysis"]["overall"]["resources"]["gpu_coverage_label"] == "8/8"
        assert cdata["phoenix_traces"]["phoenix_query_ok"] is True
        assert cdata["phoenix_traces"]["all_traces_indexed"] is True

    readme_text = readme_path.read_text(encoding="utf-8")
    assert I11_README_MARKER in readme_text
    assert "Phase I-6 Part 2a (`I11`)" in readme_text
    for ip in topo["forbidden_public_ips"]:
        assert ip not in readme_text
    assert "BEGIN OPENSSH PRIVATE KEY" not in readme_text
