"""Offline deterministic acceptance & integration tests for Phase I-6 (I11, I12, E05 & RD-006).

100% CPU-only, zero live network calls, zero skips.
Covers every invariant (1-6) and every local/integration acceptance row (Rows 1-5, 8, 9) of
``docs/plans/I/I-6-baseline.md``, aligned with ``RD-003`` ($0.50/h), ``RD-006``, U13
(``stackhand.app.metrics``), and E05/E16 (``stackhand.eval``).
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from stackhand.agents import OrchestratorQuotas, WorkGraphState, project_orchestrator_servers
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore, SecretLeakageError
from stackhand.app.metrics import (
    compute_latency_stats as u13_compute_latency_stats,
)
from stackhand.app.metrics import (
    compute_percentile as u13_compute_percentile,
)
from stackhand.eval.cli import main as eval_cli_main
from stackhand.eval.judge import JudgeManifestConfig
from stackhand.eval.package import load_test_package
from stackhand.eval.runner import (
    EvalRunConfig,
    PermissiveContextGate,
    aexecute_eval_run,
    build_scripted_tool_reply,
    execute_eval_run,
    load_role_prompts,
    run_system_i06_scenario,
)
from stackhand.inference import (
    ScriptedAttemptClient,
    ScriptedProvenance,
    SessionCallBudget,
    make_scripted_failure,
)
from stackhand.inference import baseline as baseline_mod
from stackhand.inference.baseline import (
    DEFAULT_ADR008_JSON_FILENAME,
    DEFAULT_ADR008_MD_FILENAME,
    DEFAULT_GPU_HOURLY_RATE_USD,
    DEFAULT_GPU_RATE_SOURCE,
    DEFAULT_LEGACY_PLANNED_REPEATS,
    DEFAULT_LEGACY_PLANNED_UNITS_TOTAL,
    DEFAULT_LEGACY_REPEAT_SCHEDULE,
    E19_A10_ADR008_JSON_FILENAME,
    E19_A10_ADR008_MD_FILENAME,
    I12_E19_A10_README_MARKER,
    I12_README_MARKER,
    MINIMAL_PATH_P95_BUDGET_S,
    SUPPORTED_REPEAT_SCHEDULES,
    EvalCycleData,
    GpuMeasurementObservation,
    LatencyInterval,
    RepeatScheduleSpec,
    RollbackBuildSpec,
    analyze_eval_cycle,
    assert_adr008_artifact_clean,
    build_i12_adr008_analysis,
    build_schedule_diff,
    compare_eval_cycles,
    compute_baseline_latency,
    compute_equal_weight_metrics,
    compute_gpu_cost,
    compute_percentile,
    compute_repeat_schedule_hash,
    evaluate_adr008_decision,
    extract_manifest_repeat_schedule,
    load_eval_cycle,
    load_journal_events,
    load_stand_provenance,
    normalize_coverage_status,
    partition_scheduled_and_extra_observations,
    render_adr008_markdown,
    render_baseline_table_markdown,
    render_i12_adr008_markdown,
    render_i12_readme_section,
    summarize_model_calls,
    validate_series_integrity,
    write_i12_adr008_artifacts,
)
from stackhand.inference.baseline import main as baseline_cli_main
from stackhand.inference.stand.i11_runner import I11_README_MARKER, load_topology_coordinates

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"
PROMPTS_DIR = REPO_ROOT / "docs" / "canon" / "prompts"
STAND_REPORTS_DIR = REPO_ROOT / "models" / "inference" / "stand_reports"


# ---------------------------------------------------------------------------
# Helpers for Deterministic Synthetic Runs & Work-Session Timelines
# ---------------------------------------------------------------------------


def _iso(base: datetime, offset_s: float) -> str:
    return (base + timedelta(seconds=offset_s)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _build_work_session_events(
    *,
    session_id: str,
    start_dt: datetime,
    prompt_to_reply_s: float,
    logical_calls: int,
    handle_reads: int,
    agent_runs: int = 1,
    include_assistant_reply: bool = True,
    include_session_close: bool = True,
    gpu_s_per_attempt: float | None = 10.0,
    gpu_source: str = "nvml_process_busy",
    model_tag: str = "stackhand-qwen38-27b:q8",
    runtime_tag_digest: str = "digest-qwen38-aaa",
    model_hash: str = "mhash-qwen38-aaa",
) -> list[dict[str, Any]]:
    """Build realistic session events matching U02 JournalStore schema for minimal/typical paths."""
    events: list[dict[str, Any]] = []
    seq = 1

    def _add(
        kind: str,
        offset_s: float,
        payload: dict[str, Any],
        *,
        role: str | None = None,
        model_call_id: str | None = None,
        attempt_no: int | None = None,
        is_fixture: bool = False,
        fixture_ref: str | None = None,
    ) -> None:
        nonlocal seq
        events.append(
            {
                "event_id": f"{session_id}-ev-{seq}",
                "scope_kind": "session",
                "scope_id": session_id,
                "seq": seq,
                "ts": _iso(start_dt, offset_s),
                "env": "eval",
                "kind": kind,
                "role": role,
                "model_call_id": model_call_id,
                "attempt_no": attempt_no,
                "is_fixture": is_fixture,
                "fixture_ref": fixture_ref,
                "payload": payload,
            }
        )
        seq += 1

    _add("session.opened", 0.0, {"mode": "work"})
    _add("message", 1.0, {"public_kind": "message", "speaker": "user", "text": "Какая нагрузка на srv-1c?"})
    for a_idx in range(agent_runs):
        _add("agent.started", 1.5 + a_idx * 0.1, {"server_id": "srv-1c"}, role="local")

    per_call_s = max(0.5, (prompt_to_reply_s - 2.0) / max(1, logical_calls))
    for c_idx in range(1, logical_calls + 1):
        mc_id = f"{session_id}-mc-{c_idx}"
        t_start = 2.0 + (c_idx - 1) * per_call_s
        t_end = t_start + per_call_s * 0.9
        _add(
            "model.started",
            t_start,
            {
                "attempt_no": 1,
                "model": model_tag,
                "runtime_tag_digest": runtime_tag_digest,
                "model_hash": model_hash,
                "input_tokens": 2000,
            },
            role="orchestrator" if c_idx in (1, logical_calls) else "local",
            model_call_id=mc_id,
            attempt_no=1,
        )
        fin_payload: dict[str, Any] = {
            "attempt_no": 1,
            "status": "ok",
            "elapsed_ns": int(per_call_s * 0.9 * 1e9),
            "expected_tool": True,
            "format_valid": True,
            "fmt_json": True,
            "fmt_schema": True,
            "executed": True,
            "model": model_tag,
            "runtime_tag_digest": runtime_tag_digest,
            "model_hash": model_hash,
            "prompt_eval_count": 2000,
            "eval_count": 120,
            "prompt_eval_duration": 150_000_000,
            "eval_duration": 850_000_000,
            "load_duration": 10_000_000,
            "total_duration": 1_050_000_000,
        }
        if gpu_s_per_attempt is not None:
            fin_payload["gpu_time_ns"] = int(gpu_s_per_attempt * 1e9)
            fin_payload["gpu_measurement_source"] = gpu_source
        _add(
            "model.finished",
            t_end,
            fin_payload,
            role="orchestrator" if c_idx in (1, logical_calls) else "local",
            model_call_id=mc_id,
            attempt_no=1,
        )

    for h_idx in range(1, handle_reads + 1):
        _add(
            "tool.finished",
            2.0 + h_idx * 0.2,
            {"name": "host.volumes_usage", "outcome": "ok", "executed": True},
            role="local",
            model_call_id=f"{session_id}-mc-2",
        )

    if include_assistant_reply:
        _add(
            "message",
            1.0 + prompt_to_reply_s,
            {"public_kind": "message", "speaker": "assistant", "text": "На srv-1c занято 81% на /var/lib/postgresql."},
        )
    if include_session_close:
        _add("session.closed", 2.0 + prompt_to_reply_s, {"reason": "answer_limit"})

    return events


def _make_complete_cycle(
    *,
    run_id: str,
    candidate_id: str,
    display_name: str,
    model_tag: str,
    digest: str,
    model_hash: str,
    gguf_sha256: str,
    modelfile_sha256: str,
    minimal_durations_s: list[float],
    metric_scores: dict[str, tuple[int, int]],
    fmt_json_score: tuple[int, int] = (100, 100),
    fmt_schema_score: tuple[int, int] = (100, 100),
    gpu_s_per_attempt: float | None = 5.0,
    gpu_source: str = "nvml_process_busy",
    prompt_hashes: dict[str, str] | None = None,
    judge_override: dict[str, Any] | None = None,
    system_failed: int = 0,
    system_incomplete: int = 0,
    stand_provenance: Any = None,
    is_diagnostic_only: bool = False,
    diagnostic_reason: str | None = None,
) -> EvalCycleData:
    """Construct a complete, deterministic in-memory EvalCycleData for comparison & ADR 008 tests."""
    p_hashes = prompt_hashes or {
        "curator": "c" * 64,
        "inspector": "i" * 64,
        "local": "l" * 64,
        "orchestrator": "o" * 64,
    }
    judge_dict = JudgeManifestConfig(codex_cli_version="0.172.0").to_dict()
    if judge_override:
        judge_dict.update(judge_override)

    base_dt = datetime(2026, 12, 10, 10, 0, 0, tzinfo=UTC)
    observations: list[dict[str, Any]] = []
    seeds: dict[str, dict[str, int]] = {}

    for idx, dur_s in enumerate(minimal_durations_s, start=1):
        tid = f"main/e2e/info/0{idx}-disk"
        thash = f"{idx:064x}"
        seed = 1000 + idx
        seeds[tid] = {"1": seed}
        evs = _build_work_session_events(
            session_id=f"{run_id}-s{idx}",
            start_dt=base_dt + timedelta(minutes=idx * 5),
            prompt_to_reply_s=dur_s,
            logical_calls=4,
            handle_reads=1,
            gpu_s_per_attempt=gpu_s_per_attempt,
            gpu_source=gpu_source,
            model_tag=model_tag,
            runtime_tag_digest=digest,
            model_hash=model_hash,
        )
        m_obs: list[dict[str, Any]] = []
        for mname, (num, den) in metric_scores.items():
            # Distribute pass/fail deterministically across minimal_durations_s observations
            status = "pass" if idx <= round((num / max(1, den)) * len(minimal_durations_s)) else "fail"
            m_obs.append(
                {
                    "test_id": tid,
                    "test_hash": thash,
                    "variant": "default",
                    "repeat": 1,
                    "metric": mname,
                    "status": status,
                }
            )
        observations.append(
            {
                "test_id": tid,
                "test_hash": thash,
                "variant": "default",
                "repeat": 1,
                "seed": seed,
                "kind": "e2e",
                "session_id": f"{run_id}-s{idx}",
                "new_events": evs,
                "metric_observations": m_obs,
            }
        )

    primary_metrics: dict[str, Any] = {}
    e2e_metrics: dict[str, Any] = {}
    for mname, (num, den) in metric_scores.items():
        row = {
            "metric": mname,
            "numerator": num,
            "denominator": den,
            "evaluated": den,
            "incomplete": 0,
            "value": (num / den) if den > 0 else None,
        }
        if mname in ("e2e", "e2e-expected-state"):
            e2e_metrics[mname] = row
        else:
            primary_metrics[mname] = row

    fj_n, fj_d = fmt_json_score
    fs_n, fs_d = fmt_schema_score
    val_n = min(fj_n, fs_n)
    val_d = max(fj_d, fs_d)
    format_metrics = {
        "fmt-json": {
            "numerator": fj_n,
            "denominator": fj_d,
            "evaluated": fj_d,
            "incomplete": 0,
            "value": (fj_n / fj_d) if fj_d > 0 else None,
        },
        "fmt-schema": {
            "numerator": fs_n,
            "denominator": fs_d,
            "evaluated": fs_d,
            "incomplete": 0,
            "value": (fs_n / fs_d) if fs_d > 0 else None,
        },
        "tool-call-validity": {
            "numerator": val_n,
            "denominator": val_d,
            "evaluated": val_d,
            "incomplete": 0,
            "value": (val_n / val_d) if val_d > 0 else None,
        },
    }

    manifest = {
        "run_id": run_id,
        "dataset_version": "0.5",
        "role_prompt_hashes": p_hashes,
        "seeds": seeds,
        "model": {
            "candidate_id": candidate_id,
            "display_name": display_name,
            "model_tag": model_tag,
            "runtime_tag_digest": digest,
            "model_hash": model_hash,
            "gguf_sha256": gguf_sha256,
            "modelfile_sha256": modelfile_sha256,
            "ollama_version": "0.40.21",
            "parameters": {
                "num_ctx": 65536,
                "num_predict": 8192,
                "temperature": 1.0,
                "top_p": 0.95,
                "top_k": 20,
                "think": "low" if not is_diagnostic_only else True,
                "truncate": False,
            },
        },
        "judge": judge_dict,
    }
    summary = {
        "run_id": run_id,
        "primary_metrics": primary_metrics,
        "e2e_metrics": e2e_metrics,
        "format_metrics": format_metrics,
        "diagnostic_metrics": {},
        "system": {
            "total": 10,
            "passed": 10 - system_failed - system_incomplete,
            "failed": system_failed,
            "incomplete": system_incomplete,
            "release_blocked": system_failed > 0,
            "release_incomplete": system_incomplete > 0,
            "outcomes": [],
        },
    }
    return EvalCycleData(
        run_id=run_id,
        manifest=manifest,
        observations=tuple(observations),
        summary=summary,
        stand_provenance=stand_provenance,
        is_diagnostic_only=is_diagnostic_only,
        diagnostic_reason=diagnostic_reason,
    )


def _write_cycle_to_dir(base_dir: Path, cycle: EvalCycleData) -> Path:
    out = base_dir / cycle.run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "manifest.json").write_text(
        json.dumps(cycle.manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out / "observations.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in cycle.observations) + "\n",
        encoding="utf-8",
    )
    (out / "summary.json").write_text(
        json.dumps(cycle.summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return out


# ---------------------------------------------------------------------------
# Row 1 (Локально, повтор): Network failure -> Text reply + Duplicate event
# ---------------------------------------------------------------------------


def test_row1_retry_text_reply_and_duplicate_event_raw_and_sqlite(tmp_path: Path) -> None:
    """I-6 Row 1: [Failure('network'), Reply(text)] + duplicate event -> 1 logical turn, 2 sends, 1 invalid reply."""
    # Part A: Raw synthetic events with explicit duplicate event_id delivery
    raw_events = [
        {
            "event_id": "evt-start-1",
            "scope_kind": "session",
            "scope_id": "s-retry",
            "seq": 1,
            "kind": "model.started",
            "role": "local",
            "model_call_id": "mc-1",
            "attempt_no": 1,
            "payload": {"attempt_no": 1, "input_tokens": 1200},
        },
        {
            "event_id": "evt-fin-1",
            "scope_kind": "session",
            "scope_id": "s-retry",
            "seq": 2,
            "kind": "model.finished",
            "role": "local",
            "model_call_id": "mc-1",
            "attempt_no": 1,
            "payload": {
                "attempt_no": 1,
                "status": "network",
                "elapsed_ns": 500_000_000,
                "expected_tool": True,
                "format_valid": None,
                "output": None,
            },
        },
        {
            "event_id": "evt-start-2",
            "scope_kind": "session",
            "scope_id": "s-retry",
            "seq": 3,
            "kind": "model.started",
            "role": "local",
            "model_call_id": "mc-1",
            "attempt_no": 2,
            "payload": {"attempt_no": 2, "input_tokens": 1200},
        },
        {
            "event_id": "evt-fin-2",
            "scope_kind": "session",
            "scope_id": "s-retry",
            "seq": 4,
            "kind": "model.finished",
            "role": "local",
            "model_call_id": "mc-1",
            "attempt_no": 2,
            "payload": {
                "attempt_no": 2,
                "status": "ok",
                "elapsed_ns": 1_200_000_000,
                "expected_tool": True,
                "format_valid": None,
                "output": {"content": "Обычный текст вместо вызова тулзы", "tool_calls": []},
                "prompt_eval_count": 1200,
                "eval_count": 45,
            },
        },
        {
            "event_id": "evt-rej-1",
            "scope_kind": "session",
            "scope_id": "s-retry",
            "seq": 5,
            "kind": "tool.rejected",
            "role": "local",
            "model_call_id": "mc-1",
            "payload": {
                "reason": "text_instead_of_tool",
                "format_valid": False,
                "fmt_json": False,
                "fmt_schema": False,
            },
        },
        # Exact duplicate delivery of evt-fin-2 and evt-rej-1
        {
            "event_id": "evt-fin-2",
            "scope_kind": "session",
            "scope_id": "s-retry",
            "seq": 4,
            "kind": "model.finished",
            "role": "local",
            "model_call_id": "mc-1",
            "attempt_no": 2,
            "payload": {
                "attempt_no": 2,
                "status": "ok",
                "elapsed_ns": 1_200_000_000,
                "expected_tool": True,
                "format_valid": None,
                "output": {"content": "Обычный текст вместо вызова тулзы", "tool_calls": []},
                "prompt_eval_count": 1200,
                "eval_count": 45,
            },
        },
        {
            "event_id": "evt-rej-1",
            "scope_kind": "session",
            "scope_id": "s-retry",
            "seq": 5,
            "kind": "tool.rejected",
            "role": "local",
            "model_call_id": "mc-1",
            "payload": {
                "reason": "text_instead_of_tool",
                "format_valid": False,
                "fmt_json": False,
                "fmt_schema": False,
            },
        },
        # Preflight refusal (sent=False) must NOT add physical sends or format denominator
        {
            "event_id": "evt-pf-1",
            "scope_kind": "session",
            "scope_id": "s-retry",
            "seq": 6,
            "kind": "model.preflight",
            "role": "local",
            "model_call_id": "mc-overflow",
            "payload": {"sent": False, "reason": "context_overflow", "input_tokens": 57345, "attempts_sent": 0},
        },
    ]

    acc = summarize_model_calls(raw_events)
    assert acc.logical_turns == 1
    assert acc.logical_turns_with_reply == 1
    assert acc.physical_sends == 2
    assert acc.completed_physical_attempts == 2
    assert acc.failed_physical_attempts == 1
    assert acc.preflight_not_sent_count == 1
    assert acc.duplicate_events_collapsed == 2
    assert acc.event_conflicts == ()
    assert acc.candidate_format.denominator == 1
    assert acc.candidate_format.invalid_replies == 1
    assert acc.candidate_format.fmt_json_numerator == 0
    assert acc.candidate_format.fmt_json_value == 0.0
    assert acc.candidate_format.fmt_schema_numerator == 0
    assert acc.candidate_format.fmt_schema_value == 0.0
    assert acc.candidate_format.tool_call_valid_numerator == 0
    assert acc.candidate_format.tool_call_valid_value == 0.0
    assert acc.token_usage.known_prompt_eval_tokens == 1200
    assert acc.token_usage.known_eval_tokens == 45
    assert acc.token_usage.usage_complete is True

    # Part B: Verify identical accounting over REAL SQLite JournalStore + idempotent duplicate event_id!
    db_file = tmp_path / "row1.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")
        store.open_session("s-sql", mode="work", ts="2026-12-10T08:00:00Z")
        store.record_model_started(
            "s-sql",
            role="local",
            turn_id="t1",
            model_call_id="mc-sql-1",
            attempt_no=1,
            model_input={"messages": []},
            sent_http_json={"model": "stackhand-qwen38-27b:q8"},
            input_tokens=1500,
            event_id="sql-s1",
            ts="2026-12-10T08:00:01Z",
        )
        store.record_model_finished(
            "s-sql",
            role="local",
            turn_id="t1",
            model_call_id="mc-sql-1",
            attempt_no=1,
            status="network",
            elapsed_ns=400_000_000,
            expected_tool=True,
            format_valid=None,
            event_id="sql-f1",
            ts="2026-12-10T08:00:02Z",
        )
        store.record_model_started(
            "s-sql",
            role="local",
            turn_id="t1",
            model_call_id="mc-sql-1",
            attempt_no=2,
            model_input={"messages": []},
            sent_http_json={"model": "stackhand-qwen38-27b:q8"},
            input_tokens=1500,
            event_id="sql-s2",
            ts="2026-12-10T08:00:03Z",
        )
        store.record_model_finished(
            "s-sql",
            role="local",
            turn_id="t1",
            model_call_id="mc-sql-1",
            attempt_no=2,
            status="ok",
            elapsed_ns=1_100_000_000,
            expected_tool=True,
            format_valid=None,
            output={"content": "Ответ обычным текстом без вызова"},
            prompt_eval_count=1500,
            eval_count=60,
            event_id="sql-f2",
            ts="2026-12-10T08:00:04Z",
        )
        # Re-deliver exact same event_id (idempotent append in JournalStore)
        store.record_model_finished(
            "s-sql",
            role="local",
            turn_id="t1",
            model_call_id="mc-sql-1",
            attempt_no=2,
            status="ok",
            elapsed_ns=1_100_000_000,
            expected_tool=True,
            format_valid=None,
            output={"content": "Ответ обычным текстом без вызова"},
            prompt_eval_count=1500,
            eval_count=60,
            event_id="sql-f2",
            ts="2026-12-10T08:00:04Z",
        )
        store.record_tool_rejected(
            "s-sql",
            reason="text_instead_of_tool",
            format_valid=False,
            fmt_json=False,
            fmt_schema=False,
            role="local",
            turn_id="t1",
            model_call_id="mc-sql-1",
            event_id="sql-rej-1",
            ts="2026-12-10T08:00:05Z",
        )

        # Load via SQLite path AND via JournalStore object -> identical counts!
        events_from_path = load_journal_events(db_file, env="eval")
        events_from_store = load_journal_events(store, env="eval")
        assert len(events_from_path) == len(events_from_store)

        # Feed duplicated list into summarize_model_calls to verify double-read safety too
        acc_sql = summarize_model_calls([*events_from_path, events_from_path[-1]])
        assert acc_sql.logical_turns == 1
        assert acc_sql.physical_sends == 2
        assert acc_sql.candidate_format.denominator == 1
        assert acc_sql.candidate_format.invalid_replies == 1
        assert acc_sql.candidate_format.fmt_json_value == 0.0
        assert acc_sql.candidate_format.fmt_schema_value == 0.0
        assert acc_sql.duplicate_events_collapsed == 1
    finally:
        engine.dispose()

    # Part C: Verify separate fmt-json vs fmt-schema vs quota rejection accounting
    mixed_fmt = [
        # Turn 1: wrong argument type -> fmt-json=1, fmt-schema=0
        {
            "event_id": "m-1",
            "scope_kind": "session",
            "scope_id": "s-fmt",
            "seq": 1,
            "kind": "model.finished",
            "model_call_id": "mc-bad-type",
            "attempt_no": 1,
            "payload": {"status": "ok", "elapsed_ns": 100, "expected_tool": True},
        },
        {
            "event_id": "r-1",
            "scope_kind": "session",
            "scope_id": "s-fmt",
            "seq": 2,
            "kind": "tool.rejected",
            "model_call_id": "mc-bad-type",
            "payload": {"reason": "wrong_type", "name": "host.load_peaks"},
        },
        # Turn 2: quota rejection on valid call -> fmt-json=1, fmt-schema=1, executed=0
        {
            "event_id": "m-2",
            "scope_kind": "session",
            "scope_id": "s-fmt",
            "seq": 3,
            "kind": "model.finished",
            "model_call_id": "mc-quota",
            "attempt_no": 1,
            "payload": {"status": "ok", "elapsed_ns": 100, "expected_tool": True},
        },
        {
            "event_id": "r-2",
            "scope_kind": "session",
            "scope_id": "s-fmt",
            "seq": 4,
            "kind": "tool.rejected",
            "model_call_id": "mc-quota",
            "payload": {"reason": "quota_exceeded", "format_valid": True},
        },
    ]
    acc_fmt = summarize_model_calls(mixed_fmt)
    assert acc_fmt.candidate_format.denominator == 2
    assert acc_fmt.candidate_format.fmt_json_numerator == 2
    assert acc_fmt.candidate_format.fmt_json_value == 1.0
    assert acc_fmt.candidate_format.fmt_schema_numerator == 1
    assert acc_fmt.candidate_format.fmt_schema_value == 0.5
    assert acc_fmt.candidate_format.tool_call_valid_numerator == 1
    assert acc_fmt.candidate_format.tool_call_valid_value == 0.5

    # Part D: Conflicting duplicate event_id with altered payload -> flagged in event_conflicts & format value None!
    conflicting = [
        mixed_fmt[0],
        {
            **mixed_fmt[0],
            "payload": {"status": "ok", "elapsed_ns": 999, "expected_tool": True},  # altered content, SAME event_id!
        },
        mixed_fmt[1],
    ]
    acc_conflict = summarize_model_calls(conflicting)
    assert len(acc_conflict.event_conflicts) == 1
    assert acc_conflict.candidate_format.fmt_json_value is None
    assert acc_conflict.candidate_format.fmt_schema_value is None


# ---------------------------------------------------------------------------
# Row 2 (Локально, время) & Invariants 3-4: Minimal/Typical/Session Latencies + U13 Parity
# ---------------------------------------------------------------------------


def test_latency_minimal_typical_sessions_and_missing_end_parity_with_u13(tmp_path: Path) -> None:
    """I-6 Row 2 & Inv 3/4: Exact P50/P95 for minimal (4 calls), typical (5-7 calls), attempts & sessions; missing end flagged; U13 parity."""
    db_file = tmp_path / "latency_u13.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    base_dt = datetime(2026, 12, 10, 9, 0, 0, tzinfo=UTC)

    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval", series_id="i11-latency")

        def _write_session_to_journal(
            sid: str,
            offset_min: int,
            prompt_to_reply_s: float,
            logical_calls: int,
            handle_reads: int,
            include_reply: bool = True,
            include_close: bool = True,
        ) -> None:
            t0 = base_dt + timedelta(minutes=offset_min)
            store.open_session(sid, mode="work", ts=_iso(t0, 0.0))
            store.record_message(sid, speaker="user", text="Проверь сервер", ts=_iso(t0, 1.0))
            store.record_agent_started(
                sid,
                run_id=f"run-{sid}",
                parent_call_id=f"del-{sid}",
                server_id="srv-1c",
                task="Проверь сервер",
                ts=_iso(t0, 1.5),
            )
            per_call_s = (prompt_to_reply_s - 2.0) / logical_calls
            for idx in range(1, logical_calls + 1):
                mc = f"{sid}-mc-{idx}"
                role = "orchestrator" if idx in (1, logical_calls) else "local"
                t_st = 2.0 + (idx - 1) * per_call_s
                store.record_model_started(
                    sid,
                    role=role,
                    turn_id=f"turn-{idx}",
                    model_call_id=mc,
                    attempt_no=1,
                    model_input={"messages": []},
                    sent_http_json={"model": "stackhand-qwen38-27b:q8"},
                    input_tokens=1000,
                    ts=_iso(t0, t_st),
                )
                store.record_model_finished(
                    sid,
                    role=role,
                    turn_id=f"turn-{idx}",
                    model_call_id=mc,
                    attempt_no=1,
                    status="ok",
                    elapsed_ns=int(per_call_s * 1e9),
                    expected_tool=True,
                    format_valid=True,
                    output={"tool_calls": [{"id": f"tc-{idx}", "name": "answer", "args": {}}]},
                    ts=_iso(t0, t_st + per_call_s),
                )
            for h in range(1, handle_reads + 1):
                store.record_tool_finished(
                    sid,
                    call_id=f"{sid}-h-{h}",
                    name="host.now_resources",
                    args={},
                    outcome="ok",
                    result={
                        "data": [{"cpu_pct": 25}],
                        "observed_at": _iso(t0, 3.0),
                        "warnings": [],
                        "truncated": False,
                    },
                    role="local",
                    turn_id="turn-2",
                    run_id=f"run-{sid}",
                    model_call_id=f"{sid}-mc-2",
                    ts=_iso(t0, 3.0 + h * 0.1),
                )
            if include_reply:
                store.record_message(
                    sid,
                    speaker="assistant",
                    text="Готовый ответ инженеру.",
                    ts=_iso(t0, 1.0 + prompt_to_reply_s),
                )
            if include_close:
                store.close_session(sid, reason="answer_limit", ts=_iso(t0, 2.0 + prompt_to_reply_s))

        # 5 complete minimal paths (4 logical calls, 1 handle read) -> [20, 40, 60, 80, 100] s
        for i, dur in enumerate((20.0, 40.0, 60.0, 80.0, 100.0), start=1):
            _write_session_to_journal(f"min-{i}", i * 10, dur, logical_calls=4, handle_reads=1)

        # 1 incomplete minimal path (assistant reply DELETED -> missing end!) + session unclosed!
        _write_session_to_journal(
            "min-incomplete",
            70,
            50.0,
            logical_calls=4,
            handle_reads=1,
            include_reply=False,
            include_close=False,
        )

        # 3 complete typical paths (5, 6, 7 calls) -> [90, 130, 150] s + 1 incomplete typical path!
        _write_session_to_journal("typ-1", 80, 90.0, logical_calls=5, handle_reads=2)
        _write_session_to_journal("typ-2", 90, 130.0, logical_calls=6, handle_reads=2)
        _write_session_to_journal("typ-3", 100, 150.0, logical_calls=7, handle_reads=3)
        _write_session_to_journal(
            "typ-incomplete",
            110,
            110.0,
            logical_calls=6,
            handle_reads=2,
            include_reply=False,
            include_close=True,
        )

        # Unterminated physical attempt (model.started with NO model.finished)
        store.record_model_started(
            "min-incomplete",
            role="orchestrator",
            turn_id="turn-hang",
            model_call_id="mc-unterminated",
            attempt_no=1,
            model_input={"messages": []},
            sent_http_json={"model": "stackhand-qwen38-27b:q8"},
            input_tokens=1000,
            ts=_iso(base_dt + timedelta(minutes=70), 55.0),
        )

        events = load_journal_events(store, env="eval", series_id="i11-latency")
        lat = compute_baseline_latency(events)

        # Cross-check percentile parity with U13 stackhand.app.metrics!
        u13 = u13_compute_latency_stats(
            engine,
            env="eval",
            from_utc=_iso(base_dt, -60.0),
            to_utc=_iso(base_dt, 10_000.0),
            series_id="i11-latency",
        )

        # Minimal path: exact P50=60.0, P95=96.0 over the 5 complete intervals; 1 missing end flagged!
        assert lat.minimal_path.sample_size == 5
        assert lat.minimal_path.incomplete_count == 1
        assert lat.minimal_path.coverage_complete is False
        assert lat.minimal_path.incomplete_intervals[0].reason == "missing_assistant_reply"
        assert lat.minimal_path.p50_s == pytest.approx(60.0)
        assert lat.minimal_path.p95_s == pytest.approx(96.0)
        assert lat.minimal_path.budget_p95_s == MINIMAL_PATH_P95_BUDGET_S
        assert lat.minimal_path.within_budget is True
        assert lat.minimal_path.p50_s == u13.minimal_work_path.p50_s
        assert lat.minimal_path.p95_s == u13.minimal_work_path.p95_s

        # Typical path (5-7 calls): tracked separately from minimal path (NO 120s minimal budget!)
        assert lat.typical_path.sample_size == 3
        assert lat.typical_path.incomplete_count == 1
        assert lat.typical_path.incomplete_intervals[0].reason == "missing_assistant_reply"
        assert lat.typical_path.p50_s == pytest.approx(u13_compute_percentile([90.0, 130.0, 150.0], 0.50))
        assert lat.typical_path.p95_s == pytest.approx(u13_compute_percentile([90.0, 130.0, 150.0], 0.95))
        assert lat.typical_path.budget_p95_s is None
        assert lat.typical_path.within_budget is None

        # Sessions: 9 closed complete sessions + 1 unclosed (`min-incomplete`)
        assert lat.sessions.sample_size == 9
        assert lat.sessions.incomplete_count == 1
        assert lat.sessions.incomplete_intervals[0].reason == "missing_session_closed"
        assert lat.sessions.p50_s == u13.sessions.p50_s
        assert lat.sessions.p95_s == u13.sessions.p95_s

        # Model attempts: exact parity with U13 on completed attempts + 1 unterminated attempt flagged!
        assert lat.model_attempts.sample_size == u13.model_physical_attempts.sample_size
        assert lat.model_attempts.incomplete_count == 1
        assert lat.model_attempts.incomplete_intervals[0].reason == "missing_model_finished"
        assert lat.model_attempts.p50_s == u13.model_physical_attempts.p50_s
        assert lat.model_attempts.p95_s == u13.model_physical_attempts.p95_s
        # Minimal-path P95 target (120s) is explicitly distinct from single-attempt timeout (120s)
        assert lat.minimal_path_p95_budget_s == 120.0
        assert lat.attempt_timeout_s == 120.0
    finally:
        engine.dispose()

    # Direct synthetic LatencyInterval check: delete end_ts of one interval + verify P95 > 120s budget violation
    t0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    direct = compute_baseline_latency(
        minimal_intervals=[
            LatencyInterval(key="m1", start_ts=_iso(t0, 0), end_ts=_iso(t0, 50)),
            LatencyInterval(key="m2", start_ts=_iso(t0, 100), end_ts=_iso(t0, 230)),  # 130s!
            LatencyInterval(key="m3-missing-end", start_ts=_iso(t0, 300), end_ts=None),
        ],
        typical_intervals=[
            LatencyInterval(key="t1", duration_s=100.0),
            LatencyInterval(key="t2", duration_s=160.0),
        ],
    )
    assert direct.minimal_path.sample_size == 2
    assert direct.minimal_path.incomplete_count == 1
    assert direct.minimal_path.incomplete_intervals[0].reason == "missing_end_timestamp"
    assert direct.minimal_path.p50_s == pytest.approx(compute_percentile([50.0, 130.0], 0.50))
    assert direct.minimal_path.p95_s == pytest.approx(compute_percentile([50.0, 130.0], 0.95))
    assert direct.minimal_path.within_budget is False
    assert direct.typical_path.p50_s == pytest.approx(130.0)


def test_latency_multiturn_chain_user_wait_accounting() -> None:
    """Invariant 4: Multi-turn chains & clarification sessions expose user_wait_seconds separately."""
    t0 = datetime(2026, 12, 10, 14, 0, 0, tzinfo=UTC)
    chain_events = [
        {"event_id": "c1", "scope_kind": "session", "scope_id": "s-chain", "seq": 1, "ts": _iso(t0, 0.0), "kind": "session.opened", "payload": {"mode": "work"}},
        {"event_id": "c2", "scope_kind": "session", "scope_id": "s-chain", "seq": 2, "ts": _iso(t0, 1.0), "kind": "message", "payload": {"public_kind": "message", "speaker": "user", "text": "Сколько места на сервере бухгалтерии?"}},
        {"event_id": "c3", "scope_kind": "session", "scope_id": "s-chain", "seq": 3, "ts": _iso(t0, 6.0), "kind": "message", "payload": {"public_kind": "question", "wait_id": "w1", "text": "srv-1c или acc-01?"}},
        # User takes 45 seconds to reply to clarification question!
        {"event_id": "c4", "scope_kind": "session", "scope_id": "s-chain", "seq": 4, "ts": _iso(t0, 51.0), "kind": "message", "payload": {"public_kind": "message", "speaker": "user", "text": "на сервере 1С"}},
        {"event_id": "c5", "scope_kind": "session", "scope_id": "s-chain", "seq": 5, "ts": _iso(t0, 66.0), "kind": "message", "payload": {"public_kind": "message", "speaker": "assistant", "text": "Занято 81%."}},
        # User waits 30 seconds before follow-up prompt in same session!
        {"event_id": "c6", "scope_kind": "session", "scope_id": "s-chain", "seq": 6, "ts": _iso(t0, 96.0), "kind": "message", "payload": {"public_kind": "message", "speaker": "user", "text": "А за неделю?"}},
        {"event_id": "c7", "scope_kind": "session", "scope_id": "s-chain", "seq": 7, "ts": _iso(t0, 111.0), "kind": "message", "payload": {"public_kind": "message", "speaker": "assistant", "text": "Рост на 4%."}},
        {"event_id": "c8", "scope_kind": "session", "scope_id": "s-chain", "seq": 8, "ts": _iso(t0, 112.0), "kind": "session.closed", "payload": {"reason": "answer_limit"}},
    ]

    rep = compute_baseline_latency(chain_events)
    assert rep.sessions.sample_size == 1
    assert rep.sessions.values_s == (112.0,)
    assert rep.user_wait.sample_size == 2
    assert rep.user_wait.values_s == (30.0, 45.0)
    assert len(rep.session_timings) == 1
    st = rep.session_timings[0]
    assert st.total_duration_s == pytest.approx(112.0)
    assert st.user_wait_seconds == pytest.approx(75.0)
    assert st.active_processing_seconds == pytest.approx(37.0)
    assert st.user_wait_segments == 2
    # Clarification session must NOT enter minimal_path!
    assert rep.minimal_path.sample_size == 0


# ---------------------------------------------------------------------------
# Row 3 (Локально, расходы) & Invariant 6: GPU Cost, Tariff, Partial Gaps & No Substitution
# ---------------------------------------------------------------------------


def test_gpu_cost_calculation_missing_tariff_partial_gaps_and_no_substitution() -> None:
    """I-6 Row 3 & Inv 6: 90 GPU-s @ $0.40/h = $0.01; RD-003 $0.50/h; no tariff; partial gaps; never substitute HTTP/Ollama durations."""
    obs_complete = [
        GpuMeasurementObservation(
            key="a1",
            gpu_seconds=30.0,
            gpu_measurement_source="nvml_process_busy",
            elapsed_ns=45_000_000_000,
            prompt_eval_duration_ns=4_000_000_000,
            eval_duration_ns=22_000_000_000,
            load_duration_ns=1_000_000_000,
            total_duration_ns=28_000_000_000,
        ),
        GpuMeasurementObservation(
            key="a2",
            gpu_seconds=60.0,
            gpu_measurement_source="nvml_process_busy",
            elapsed_ns=75_000_000_000,
            prompt_eval_duration_ns=8_000_000_000,
            eval_duration_ns=46_000_000_000,
            load_duration_ns=2_000_000_000,
            total_duration_ns=58_000_000_000,
        ),
    ]

    # 1. Exact Row 3 arithmetic: 90 GPU-s at 0.40 USD/h -> 0.01 USD
    rep_040 = compute_gpu_cost(obs_complete, hourly_rate_usd=0.40, rate_source="synthetic_0.40")
    assert rep_040.coverage_complete is True
    assert rep_040.total_gpu_seconds == pytest.approx(90.0)
    assert rep_040.total_gpu_hours == pytest.approx(0.025)
    assert rep_040.total_cost_usd == pytest.approx(0.01, abs=1e-12)
    assert rep_040.currency == "USD"
    assert rep_040.cost_status == "complete"
    # Engine compute durations reported separately (4+22 + 8+46 = 80s != 90s GPU occupancy!)
    assert rep_040.engine_durations.engine_compute_seconds == pytest.approx(80.0)
    assert rep_040.engine_durations.engine_load_seconds == pytest.approx(3.0)
    assert rep_040.engine_durations.engine_total_seconds == pytest.approx(86.0)
    assert rep_040.engine_durations.is_gpu_occupancy_substitute is False

    # 2. Default RD-003 tariff ($0.50/h): 90 GPU-s -> $0.0125 USD
    rep_rd003 = compute_gpu_cost(obs_complete)
    assert rep_rd003.hourly_rate_usd == DEFAULT_GPU_HOURLY_RATE_USD == 0.50
    assert rep_rd003.rate_source == DEFAULT_GPU_RATE_SOURCE
    assert rep_rd003.total_cost_usd == pytest.approx(0.0125, abs=1e-12)

    # 3. Missing tariff (hourly_rate_usd=None): GPU-seconds available, cost None, explicit reason
    rep_no_tariff = compute_gpu_cost(obs_complete, hourly_rate_usd=None)
    assert rep_no_tariff.coverage_complete is True
    assert rep_no_tariff.total_gpu_seconds == pytest.approx(90.0)
    assert rep_no_tariff.total_gpu_hours == pytest.approx(0.025)
    assert rep_no_tariff.total_cost_usd is None
    assert rep_no_tariff.known_cost_usd is None
    assert rep_no_tariff.cost_status == "missing_tariff"
    assert "missing_tariff" in rep_no_tariff.missing_reasons

    # 4. Partial GPU gap: drop GPU measurement on 1 attempt (HTTP elapsed_ns & Ollama durations still present!)
    obs_partial: list[GpuMeasurementObservation | Mapping[str, Any]] = [
        obs_complete[0],
        obs_complete[1],
        {
            "key": "a3-unmeasured",
            "elapsed_ns": 50_000_000_000,
            "prompt_eval_duration": 5_000_000_000,
            "eval_duration": 35_000_000_000,
            "load_duration": 1_000_000_000,
            "total_duration": 42_000_000_000,
            "gpu_missing_reason": "nvml_sampler_stopped",
        },
    ]
    rep_partial = compute_gpu_cost(obs_partial, hourly_rate_usd=0.40)
    assert rep_partial.coverage_complete is False
    assert rep_partial.coverage_label == "2/3"
    assert rep_partial.measured_count == 2
    assert rep_partial.missing_count == 1
    assert rep_partial.known_gpu_seconds == pytest.approx(90.0)
    assert rep_partial.total_gpu_seconds is None  # NEVER fabricated!
    assert rep_partial.total_cost_usd is None  # Full cost undefined on partial coverage!
    assert rep_partial.cost_status == "incomplete_gpu_measurements"
    assert "nvml_sampler_stopped" in rep_partial.missing_reasons
    # Ollama engine compute is STILL accurately summed across all 3 attempts (80 + 40 = 120s) without substituting GPU!
    assert rep_partial.engine_durations.engine_compute_seconds == pytest.approx(120.0)

    # 5. Strictly NO substitution when ONLY HTTP elapsed_ns and Ollama durations exist (0 GPU measurements)
    obs_only_http_ollama = [
        {
            "event_id": "e-only-1",
            "scope_kind": "session",
            "scope_id": "s-nosub",
            "seq": 1,
            "kind": "model.finished",
            "model_call_id": "mc-1",
            "attempt_no": 1,
            "payload": {
                "status": "ok",
                "elapsed_ns": 25_000_000_000,
                "prompt_eval_duration": 2_000_000_000,
                "eval_duration": 18_000_000_000,
                "load_duration": 500_000_000,
                "total_duration": 21_000_000_000,
            },
        }
    ]
    rep_nosub = compute_gpu_cost(obs_only_http_ollama)
    assert rep_nosub.measured_count == 0
    assert rep_nosub.missing_count == 1
    assert rep_nosub.known_gpu_seconds == 0.0
    assert rep_nosub.total_gpu_seconds is None
    assert rep_nosub.total_cost_usd is None
    assert rep_nosub.engine_durations.engine_compute_seconds == pytest.approx(20.0)

    # 6. Mixed GPU measurement sources inside ONE series -> flagged non-uniform & total undefined!
    obs_mixed_src = [
        GpuMeasurementObservation(key="m1", gpu_seconds=10.0, gpu_measurement_source="nvml_process_busy"),
        GpuMeasurementObservation(key="m2", gpu_seconds=10.0, gpu_measurement_source="dcgm_gpu_util_integral"),
    ]
    rep_mixed = compute_gpu_cost(obs_mixed_src)
    assert rep_mixed.gpu_source_uniform is False
    assert rep_mixed.coverage_complete is False
    assert rep_mixed.total_gpu_seconds is None
    assert rep_mixed.total_cost_usd is None
    assert rep_mixed.cost_status == "mixed_gpu_sources"


# ---------------------------------------------------------------------------
# Invariant 5: Scripted Model Exclusion vs Real Model + Stubbed Handle Retention
# ---------------------------------------------------------------------------


def test_fixture_exclusion_scripted_model_vs_real_model_with_stubbed_handle() -> None:
    """Invariant 5: is_fixture=True scripted model excluded; real model + stubbed handle retained!"""
    events = [
        # Scripted I06 model call (MUST BE EXCLUDED from candidate latency, GPU, and format shares)
        {
            "event_id": "fix-s",
            "scope_kind": "session",
            "scope_id": "s-mix",
            "seq": 1,
            "kind": "model.started",
            "role": "orchestrator",
            "model_call_id": "mc-scripted",
            "attempt_no": 1,
            "is_fixture": True,
            "fixture_ref": "scripted://sys-test",
            "payload": {"attempt_no": 1, "model": "scripted-i06"},
        },
        {
            "event_id": "fix-f",
            "scope_kind": "session",
            "scope_id": "s-mix",
            "seq": 2,
            "kind": "model.finished",
            "role": "orchestrator",
            "model_call_id": "mc-scripted",
            "attempt_no": 1,
            "is_fixture": True,
            "fixture_ref": "scripted://sys-test",
            "payload": {
                "attempt_no": 1,
                "status": "ok",
                "elapsed_ns": 999_000_000_000,
                "gpu_time_ns": 500_000_000_000,
                "expected_tool": True,
                "format_valid": False,
                "fmt_json": False,
                "fmt_schema": False,
            },
        },
        # Real candidate model call paired with a STUBBED HANDLE (MUST BE RETAINED in candidate metrics!)
        {
            "event_id": "real-s",
            "scope_kind": "session",
            "scope_id": "s-mix",
            "seq": 3,
            "kind": "model.started",
            "role": "local",
            "model_call_id": "mc-real",
            "attempt_no": 1,
            "is_fixture": False,
            "payload": {"attempt_no": 1, "model": "stackhand-qwen38-27b:q8"},
        },
        {
            "event_id": "real-f",
            "scope_kind": "session",
            "scope_id": "s-mix",
            "seq": 4,
            "kind": "model.finished",
            "role": "local",
            "model_call_id": "mc-real",
            "attempt_no": 1,
            "is_fixture": False,
            "payload": {
                "attempt_no": 1,
                "status": "ok",
                "elapsed_ns": 5_000_000_000,
                "gpu_time_ns": 4_000_000_000,
                "gpu_measurement_source": "nvml_process_busy",
                "expected_tool": True,
                "format_valid": True,
                "fmt_json": True,
                "fmt_schema": True,
                "prompt_eval_count": 3000,
                "eval_count": 100,
            },
        },
        {
            "event_id": "stub-handle",
            "scope_kind": "session",
            "scope_id": "s-mix",
            "seq": 5,
            "kind": "tool.finished",
            "role": "local",
            "model_call_id": "mc-real",
            "call_id": "call-vol-1",
            "is_fixture": True,
            "fixture_ref": "tests/main/node-isolate/local/handle-choice/01-disk-usage:default:fixtures/input.json",
            "payload": {"name": "host.volumes_usage", "outcome": "ok", "executed": True},
        },
    ]

    acc = summarize_model_calls(events)
    assert acc.logical_turns == 1
    assert acc.physical_sends == 1
    assert acc.candidate_format.denominator == 1
    assert acc.candidate_format.fmt_json_value == 1.0
    assert acc.candidate_format.fmt_schema_value == 1.0
    assert acc.scripted_model_logical_turns == 1
    assert acc.scripted_format.denominator == 1
    assert acc.scripted_format.fmt_json_value == 0.0
    assert acc.handle_fixture_calls_count == 1

    lat = compute_baseline_latency(events)
    assert lat.model_attempts.sample_size == 1
    assert lat.model_attempts.excluded_fixture_count == 1
    assert lat.model_attempts.values_s == (5.0,)

    gpu = compute_gpu_cost(events)
    assert gpu.total_attempts == 1
    assert gpu.excluded_fixture_count == 1
    assert gpu.total_gpu_seconds == pytest.approx(4.0)


# ---------------------------------------------------------------------------
# Row 4 (Локально, сравнение): Mixed Series, Seed/Hash/Rubric Exclusions, Prompt/GPU Source Checks
# ---------------------------------------------------------------------------


def test_series_integrity_rejects_mid_series_digest_and_param_drift() -> None:
    """I-6 Row 4 & Inv 1: Changing runtime_tag_digest or generation params mid-series renders series unfit."""
    clean = _make_complete_cycle(
        run_id="run-clean",
        candidate_id="qwen38-27b",
        display_name="Qwen3.8-27B",
        model_tag="stackhand-qwen38-27b:q8",
        digest="digest-v1",
        model_hash="mhash-v1",
        gguf_sha256="g" * 64,
        modelfile_sha256="m" * 64,
        minimal_durations_s=[30.0, 40.0],
        metric_scores={"local-handle-choice": (2, 2)},
    )
    assert validate_series_integrity(clean).series_valid is True

    # Mutate digest on second observation mid-series!
    mixed_obs = json.loads(json.dumps(list(clean.observations)))
    for ev in mixed_obs[1]["new_events"]:
        if ev["kind"] in ("model.started", "model.finished"):
            ev["payload"]["runtime_tag_digest"] = "digest-v2-CHANGED"
    mixed_digest_cycle = EvalCycleData(
        run_id="run-mixed-digest",
        manifest=clean.manifest,
        observations=tuple(mixed_obs),
        summary=clean.summary,
    )
    rep_mixed = validate_series_integrity(mixed_digest_cycle)
    assert rep_mixed.series_valid is False
    assert rep_mixed.fit_for_comparison is False
    assert any(v.field == "runtime_tag_digest" and v.observed == "digest-v2-CHANGED" for v in rep_mixed.violations)

    # Mutate temperature mid-series!
    mixed_param_obs = json.loads(json.dumps(list(clean.observations)))
    mixed_param_obs[1]["model"] = {"parameters": {"temperature": 0.2}}
    mixed_param_cycle = EvalCycleData(
        run_id="run-mixed-temp",
        manifest=clean.manifest,
        observations=tuple(mixed_param_obs),
        summary=clean.summary,
    )
    rep_temp = validate_series_integrity(mixed_param_cycle)
    assert rep_temp.series_valid is False
    assert any(v.field == "parameters.temperature" for v in rep_temp.violations)

    # Mutate GGUF SHA-256, Modelfile SHA-256, and Ollama version mid-series -> all caught!
    mixed_weights_obs = json.loads(json.dumps(list(clean.observations)))
    mixed_weights_obs[1]["gguf_sha256"] = "9" * 64
    mixed_weights_obs[1]["modelfile_sha256"] = "8" * 64
    mixed_weights_obs[1]["ollama_version"] = "0.40.99"
    rep_weights = validate_series_integrity(
        EvalCycleData(
            run_id="run-mixed-weights",
            manifest=clean.manifest,
            observations=tuple(mixed_weights_obs),
            summary=clean.summary,
        )
    )
    assert rep_weights.series_valid is False
    violated_fields = {v.field for v in rep_weights.violations}
    assert {"gguf_sha256", "modelfile_sha256", "ollama_version"} <= violated_fields

    # Comparing mixed series against clean series MUST flag non-comparable
    cmp = compare_eval_cycles(mixed_digest_cycle, clean)
    assert cmp.comparable is False
    assert any("mixed_configuration_series_a" in r for r in cmp.incompatibility_reasons)


def test_cycle_comparison_intersection_seed_hash_and_rubric_exclusions(tmp_path: Path) -> None:
    """I-6 Row 4: Differing seed/hash excluded with intersection preserved; differing rubric excludes judge metric only while RB/format stay comparable."""
    judge_base = JudgeManifestConfig(
        codex_cli_version="0.172.0",
        execution_flags=("--ephemeral", "--sandbox", "read-only", "--ignore-user-config", "--skip-git-repo-check"),
    ).to_dict()
    # Cycle B uses SAME flags in DIFFERENT order (must remain comparable!) AND changed rubric_hash for judge-local-answer!
    judge_b = JudgeManifestConfig(
        codex_cli_version="0.172.0",
        execution_flags=("--skip-git-repo-check", "--ignore-user-config", "--sandbox", "read-only", "--ephemeral"),
    ).to_dict()
    judge_b["rubric_hashes"] = dict(judge_b["rubric_hashes"])
    judge_b["rubric_hashes"]["judge-local-answer"] = "f" * 64  # altered rubric hash!

    prompts = {"curator": "c" * 64, "inspector": "i" * 64, "local": "l" * 64, "orchestrator": "o" * 64}
    base_dt = datetime(2026, 12, 10, 11, 0, 0, tzinfo=UTC)

    def _obs(
        tid: str,
        thash: str,
        rep: int,
        seed: int,
        rb_status: str,
        judge_status: str,
        sid: str,
        *,
        model_tag: str,
        digest: str,
        model_hash: str,
    ) -> dict[str, Any]:
        return {
            "test_id": tid,
            "test_hash": thash,
            "variant": "default",
            "repeat": rep,
            "seed": seed,
            "kind": "node-isolate",
            "session_id": sid,
            "new_events": _build_work_session_events(
                session_id=sid,
                start_dt=base_dt,
                prompt_to_reply_s=20.0,
                logical_calls=4,
                handle_reads=1,
                gpu_s_per_attempt=5.0,
                model_tag=model_tag,
                runtime_tag_digest=digest,
                model_hash=model_hash,
            ),
            "metric_observations": [
                {"test_id": tid, "test_hash": thash, "variant": "default", "repeat": rep, "metric": "local-handle-choice", "status": rb_status},
                {"test_id": tid, "test_hash": thash, "variant": "default", "repeat": rep, "metric": "judge-local-answer", "status": judge_status},
            ],
        }

    h1, h2, h3a, h3b, h4 = "1" * 64, "2" * 64, "3" * 64, "9" * 64, "4" * 64
    cycle_a = EvalCycleData(
        run_id="cmp-a",
        manifest={
            "run_id": "cmp-a",
            "role_prompt_hashes": prompts,
            "model": {
                "candidate_id": "qwen38-27b",
                "model_tag": "stackhand-qwen38-27b:q8",
                "runtime_tag_digest": "d-a",
                "model_hash": "mh-a",
            },
            "judge": judge_base,
        },
        observations=(
            _obs("leaf/common", h1, 1, 101, "pass", "pass", "a-1", model_tag="stackhand-qwen38-27b:q8", digest="d-a", model_hash="mh-a"),
            _obs("leaf/seed-diff", h2, 1, 201, "pass", "pass", "a-2", model_tag="stackhand-qwen38-27b:q8", digest="d-a", model_hash="mh-a"),
            _obs("leaf/hash-diff", h3a, 1, 301, "pass", "pass", "a-3", model_tag="stackhand-qwen38-27b:q8", digest="d-a", model_hash="mh-a"),
        ),
        summary={},
    )
    cycle_b = EvalCycleData(
        run_id="cmp-b",
        manifest={
            "run_id": "cmp-b",
            "role_prompt_hashes": prompts,
            "model": {
                "candidate_id": "qwen36-35b-a3b",
                "model_tag": "stackhand-qwen36-35b-a3b:q8",
                "runtime_tag_digest": "d-b",
                "model_hash": "mh-b",
            },
            "judge": judge_b,
        },
        observations=(
            _obs("leaf/common", h1, 1, 101, "pass", "fail", "b-1", model_tag="stackhand-qwen36-35b-a3b:q8", digest="d-b", model_hash="mh-b"),
            _obs("leaf/seed-diff", h2, 1, 999, "fail", "fail", "b-2", model_tag="stackhand-qwen36-35b-a3b:q8", digest="d-b", model_hash="mh-b"),  # DIFFERENT seed!
            _obs("leaf/hash-diff", h3b, 1, 301, "fail", "fail", "b-3", model_tag="stackhand-qwen36-35b-a3b:q8", digest="d-b", model_hash="mh-b"),  # DIFFERENT test_hash!
            _obs("leaf/only-b", h4, 1, 401, "pass", "pass", "b-4", model_tag="stackhand-qwen36-35b-a3b:q8", digest="d-b", model_hash="mh-b"),  # ONLY in B!
        ),
        summary={},
    )

    dir_a = _write_cycle_to_dir(tmp_path, cycle_a)
    dir_b = _write_cycle_to_dir(tmp_path, cycle_b)
    loaded_a = load_eval_cycle(dir_a)
    loaded_b = load_eval_cycle(dir_b)

    cmp = compare_eval_cycles(loaded_a, loaded_b)
    assert cmp.comparable is True
    assert cmp.judge_config_compatible is True  # Reordered CLI flags normalized equal!
    assert len(cmp.comparable_keys) == 1
    assert cmp.comparable_keys[0].test_id == "leaf/common"
    assert cmp.comparable_keys[0].seed == 101

    excl_reasons = {(e.key, e.reason) for e in cmp.excluded_items}
    assert ("leaf/seed-diff:default#r1", "seed_mismatch") in excl_reasons
    assert ("leaf/hash-diff:default#r1", "test_hash_mismatch") in excl_reasons
    assert ("leaf/only-b:default#r1", "only_in_cycle_b") in excl_reasons
    assert ("judge-local-answer", "rubric_hash_mismatch") in excl_reasons

    # Judged text metric with altered rubric is excluded, while RB & format remain comparable!
    assert cmp.metric_comparisons["judge-local-answer"].comparable is False
    assert cmp.metric_comparisons["judge-local-answer"].exclusion_reason == "rubric_hash_mismatch"
    assert cmp.metric_comparisons["local-handle-choice"].comparable is True
    assert cmp.metric_comparisons["local-handle-choice"].numerator_a == 1
    assert cmp.metric_comparisons["local-handle-choice"].denominator_a == 1
    assert cmp.metric_comparisons["local-handle-choice"].numerator_b == 1
    assert cmp.metric_comparisons["local-handle-choice"].denominator_b == 1
    assert cmp.metric_comparisons["fmt-json"].comparable is True
    assert cmp.metric_comparisons["fmt-schema"].comparable is True

    # Differing judge codex_cli_version excludes ALL judged text metrics while RB & format remain comparable!
    judge_v2 = dict(judge_base)
    judge_v2["codex_cli_version"] = "0.173.0"
    cycle_b_jver = EvalCycleData(
        run_id="cmp-b-jver",
        manifest={**cycle_b.manifest, "judge": judge_v2},
        observations=cycle_b.observations,
        summary={},
    )
    cmp_jver = compare_eval_cycles(cycle_a, cycle_b_jver)
    assert cmp_jver.judge_config_compatible is False
    assert "judge_codex_cli_version_mismatch" in cmp_jver.judge_mismatch_reasons
    assert cmp_jver.metric_comparisons["judge-local-answer"].comparable is False
    assert cmp_jver.metric_comparisons["local-handle-choice"].comparable is True
    assert cmp_jver.metric_comparisons["fmt-json"].comparable is True


def test_cycle_comparison_flags_prompt_hash_and_gpu_source_mismatch() -> None:
    """Invariants 1 & 6: Prompt hash mismatch or differing GPU occupancy sources across builds flagged incompatible."""
    c_a = _make_complete_cycle(
        run_id="src-a",
        candidate_id="qwen38-27b",
        display_name="Qwen3.8-27B",
        model_tag="stackhand-qwen38-27b:q8",
        digest="d-a",
        model_hash="mh-a",
        gguf_sha256="a" * 64,
        modelfile_sha256="m" * 64,
        minimal_durations_s=[30.0],
        metric_scores={"local-handle-choice": (1, 1)},
        gpu_source="nvml_process_busy",
        prompt_hashes={"curator": "c" * 64, "inspector": "i" * 64, "local": "l" * 64, "orchestrator": "o" * 64},
    )
    c_b = _make_complete_cycle(
        run_id="src-b",
        candidate_id="qwen36-35b-a3b",
        display_name="Qwen3.6-35B-A3B",
        model_tag="stackhand-qwen36-35b-a3b:q8",
        digest="d-b",
        model_hash="mh-b",
        gguf_sha256="b" * 64,
        modelfile_sha256="n" * 64,
        minimal_durations_s=[20.0],
        metric_scores={"local-handle-choice": (1, 1)},
        gpu_source="dcgm_gpu_util_integral",  # DIFFERENT GPU source!
        prompt_hashes={"curator": "c" * 64, "inspector": "i" * 64, "local": "x" * 64, "orchestrator": "o" * 64},
    )

    cmp = compare_eval_cycles(c_a, c_b)
    assert cmp.comparable is False
    assert cmp.prompt_hashes_match is False
    assert cmp.differing_prompt_roles == ("local",)
    assert cmp.gpu_source_compatible is False
    assert any("incompatible_gpu_measurement_source" in r for r in cmp.incompatibility_reasons)
    assert any("prompt_hash_mismatch:local" in r for r in cmp.incompatibility_reasons)


# ---------------------------------------------------------------------------
# Row 5 (Интеграция E05) / Closes I-4 Row 12 against REAL merged stackhand.eval!
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_e05_system_mode_network_retry_and_missing_fixture(tmp_path: Path) -> None:
    """I-6 Row 5 & I-4 Row 12: Real merged stackhand.eval system mode [Failure(network), Reply] & missing fixture."""
    sys_tid = "system/infra-failure/01-engine-or-storage-down"
    real_pkg = load_test_package(TESTS_DIR, sys_tid)
    assert real_pkg.kind == "system"
    role_prompts, _ = load_role_prompts(PROMPTS_DIR)

    servers = project_orchestrator_servers(
        [
            {
                "server-name": "srv-1c",
                "ip": "10.0.1.12",
                "user": "evalbot",
                "tags": ["host"],
                "short-desc": "Сервер 1С",
                "tags-short-desc": {"host": "Ubuntu 22.04"},
            }
        ]
    )

    def _state() -> WorkGraphState:
        return WorkGraphState(
            thread_id="e05-sys-retry-sess",
            initial_prompt="Посмотри заполненность дисков на сервере с 1С",
            initial_prompt_received_at="2026-10-27T10:00:00+03:00",
            servers=servers,
            quotas=OrchestratorQuotas(),
        )

    # Part A: Real stackhand.eval.runner.run_system_i06_scenario with [Failure("network"), Reply(answer-user)]
    prov = ScriptedProvenance(
        leaf_version="0.5",
        fixture_ref="fixtures/input-A.json",
        test_id=sys_tid,
        test_hash=real_pkg.computed_test_hash or ("a" * 64),
        variant="A",
    )
    scripted = ScriptedAttemptClient(
        [
            make_scripted_failure("network", "transient connection reset", elapsed_ns=150_000_000),
            build_scripted_tool_reply(
                "answer-user",
                {"text": "После повторной попытки данные получены: все тома в норме."},
                call_id="sys-ans-1",
                elapsed_ns=250_000_000,
            ),
        ],
        provenance=prov,
    )

    outcome, events, fmt_report = await run_system_i06_scenario(
        test_id=sys_tid,
        test_hash=real_pkg.computed_test_hash,
        variant="A",
        repeat=1,
        role="orchestrator",
        state=_state(),
        instruction=role_prompts["orchestrator"],
        scripted_client=scripted,
        context_gate=PermissiveContextGate(),
        budget=SessionCallBudget.for_mode("work"),
        steps=1,
        loaded_package=real_pkg,
    )

    assert outcome.status == "pass"
    assert scripted.consumed_count == 2
    assert scripted.remaining == 0
    assert scripted.http_requests_count == 0

    model_finished = [e for e in events if e.kind == "model.finished"]
    assert len(model_finished) == 2
    assert [e.attempt_no for e in model_finished] == [1, 2]
    assert [e.payload.get("status") for e in model_finished] == ["network", "ok"]
    assert len({e.model_call_id for e in model_finished}) == 1
    assert all(e.is_fixture is True for e in model_finished)
    assert all(e.fixture_ref is not None for e in model_finished)
    parsed_prov = ScriptedProvenance.from_fixture_ref(str(model_finished[0].fixture_ref))
    assert parsed_prov is not None
    assert parsed_prov.test_id == sys_tid
    assert parsed_prov.fixture_ref == "fixtures/input-A.json"
    assert parsed_prov.leaf_version == "0.5"

    # Scripted attempts excluded from candidate format & counted accurately in I-6 baseline analyzer
    assert fmt_report.candidate_denominator == 0
    assert len(fmt_report.scripted_records) == 1
    acc = summarize_model_calls(events)
    assert acc.logical_turns == 0
    assert acc.physical_sends == 0
    assert acc.scripted_model_logical_turns == 1
    assert acc.scripted_model_physical_sends == 2

    # Part B: Remove mandatory fixture from copied real system leaf -> incomplete with ZERO model calls!
    tests_copy = tmp_path / "tests_sys_missing"
    tests_copy.mkdir()
    shutil.copy2(TESTS_DIR / "inventory.jsonl", tests_copy / "inventory.jsonl")
    dst_leaf = tests_copy / sys_tid
    shutil.copytree(TESTS_DIR / sys_tid, dst_leaf)
    (dst_leaf / "fixtures" / "input-A.json").unlink()

    damaged_pkg = load_test_package(tests_copy, sys_tid)
    unused_client = ScriptedAttemptClient(
        [build_scripted_tool_reply("answer-user", {"text": "не должно вызываться"})],
        provenance=prov,
    )
    out_inc, evs_inc, _ = await run_system_i06_scenario(
        test_id=sys_tid,
        test_hash=damaged_pkg.expected_test_hash,
        variant="A",
        repeat=1,
        role="orchestrator",
        state=_state(),
        instruction=role_prompts["orchestrator"],
        scripted_client=unused_client,
        context_gate=PermissiveContextGate(),
        budget=SessionCallBudget.for_mode("work"),
        steps=1,
        loaded_package=damaged_pkg,
    )
    assert out_inc.status == "incomplete"
    assert evs_inc == []
    assert unused_client.consumed_count == 0
    assert unused_client.http_requests_count == 0

    # Verify aexecute_eval_run also calls 0 attempts when mandatory fixture is missing
    def _forbid_call(tid: str, rep: int, prof: Any) -> Any:
        raise AssertionError("Model client must NOT be called when mandatory fixture is missing!")

    res_exec = await aexecute_eval_run(
        EvalRunConfig(
            tests_dir=tests_copy,
            runs_dir=tmp_path / "eval_runs_async",
            prompts_dir=PROMPTS_DIR,
            mode="system",
            test_ids=(sys_tid,),
            variants=("A",),
            run_id="e05-sys-missing-async",
        ),
        attempt_client_factory=_forbid_call,
    )
    obs_async = [
        json.loads(line)
        for line in (Path(res_exec["run_dir"]) / "observations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(obs_async) == 1
    assert obs_async[0]["skipped"] is True
    assert obs_async[0]["completeness"]["complete"] is False
    assert obs_async[0]["new_events"] == []


def test_e05_cli_system_mode_missing_fixture_zero_calls(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """I-6 Row 5: Real stackhand.eval.cli `run --mode system` marks missing mandatory fixture incomplete with 0 calls."""
    sys_tid = "system/infra-failure/01-engine-or-storage-down"
    tests_copy = tmp_path / "tests_sys_cli"
    tests_copy.mkdir()
    shutil.copy2(TESTS_DIR / "inventory.jsonl", tests_copy / "inventory.jsonl")
    dst_leaf = tests_copy / sys_tid
    shutil.copytree(TESTS_DIR / sys_tid, dst_leaf)
    (dst_leaf / "fixtures" / "input-A.json").unlink()

    rc_cli = eval_cli_main(
        [
            "run",
            "--mode",
            "system",
            "--tests-dir",
            str(tests_copy),
            "--runs-dir",
            str(tmp_path / "eval_runs_cli"),
            "--prompts-dir",
            str(PROMPTS_DIR),
            "--test-id",
            sys_tid,
            "--variant",
            "A",
            "--run-id",
            "e05-sys-missing-fixture",
        ]
    )
    assert rc_cli == 0
    cli_res = json.loads(capsys.readouterr().out)
    obs_lines = (Path(cli_res["run_dir"]) / "observations.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(obs_lines) == 1
    obs0 = json.loads(obs_lines[0])
    assert obs0["skipped"] is True
    assert obs0["completeness"]["complete"] is False
    assert obs0["new_events"] == []

    def _forbid_call(tid: str, rep: int, prof: Any) -> Any:
        raise AssertionError("Model client must NOT be called when mandatory fixture is missing!")

    res_sync = execute_eval_run(
        EvalRunConfig(
            tests_dir=tests_copy,
            runs_dir=tmp_path / "eval_runs_sync",
            prompts_dir=PROMPTS_DIR,
            mode="system",
            test_ids=(sys_tid,),
            variants=("A",),
            run_id="e05-sys-missing-sync",
        ),
        attempt_client_factory=_forbid_call,
    )
    assert Path(res_sync["run_dir"]).is_dir()


# ---------------------------------------------------------------------------
# Row 8 (Решение — ADR 008 + RD-006 + §7.3 No Auto-Rollback) & CLI Tests
# ---------------------------------------------------------------------------


def test_adr008_incomplete_cycle_deferred_and_regression_no_auto_rollback() -> None:
    """I-6 Row 8: Incomplete cycle -> deferred with explicit missing reasons; §7.3 regression signals NEVER trigger auto_rollback."""
    # 1. Incomplete cycle (missing GPU measurements + incomplete metric) -> deferred!
    incomplete_cycle = _make_complete_cycle(
        run_id="run-incomplete",
        candidate_id="qwen38-27b",
        display_name="Qwen3.8-27B",
        model_tag="stackhand-qwen38-27b:q8",
        digest="d-inc",
        model_hash="mh-inc",
        gguf_sha256="a" * 64,
        modelfile_sha256="m" * 64,
        minimal_durations_s=[45.0, 55.0],
        metric_scores={"orch-agent-choice": (2, 2)},
        gpu_s_per_attempt=None,  # Missing measured GPU!
    )
    incomplete_cycle.summary["primary_metrics"]["local-handle-choice"] = {
        "metric": "local-handle-choice",
        "numerator": 1,
        "denominator": 2,
        "evaluated": 1,
        "incomplete": 1,
        "value": None,
        "reason": "missing_expected_fixture",
    }

    dec_def = evaluate_adr008_decision(incomplete_cycle)
    assert dec_def.decision_status == "deferred"
    assert dec_def.recommended_candidate is None
    assert dec_def.auto_rollback is False
    assert any("incomplete_metric:local-handle-choice" in m for m in dec_def.missing_evidence)
    assert any("incomplete_measured_gpu_occupancy" in m for m in dec_def.missing_evidence)
    md_def = render_adr008_markdown(dec_def)
    assert "Решение отложено" in md_def
    assert "Недостающие свидетельства" in md_def
    assert "группа I" in md_def
    assert "группа E" in md_def

    # 2. Exact §7.3 regression signal boundaries (eval-results.md:152):
    #    - orch-agent-choice: 95% -> 90% => exact 5.0 pp drop & 90% == alert => ZERO signals!
    #    - fmt-json: 99% -> 95% => 4.0 pp <= 5 pp, < 97% alert => ONLY below_31_alert!
    #    - local-handle-choice: 96% -> 84% => 12 pp > 5 pp AND < 85% alert => BOTH fire!
    #    - In ALL cases: auto_rollback is strictly False!
    prev_cycle = EvalCycleData(
        run_id="cycle-prev",
        manifest={
            "run_id": "cycle-prev",
            "role_prompt_hashes": {"orchestrator": "o" * 64},
            "model": {"candidate_id": "qwen38-27b", "model_tag": "stackhand-qwen38-27b:q8", "runtime_tag_digest": "d1"},
            "judge": JudgeManifestConfig(codex_cli_version="0.172.0").to_dict(),
        },
        observations=(),
        summary={
            "primary_metrics": {
                "orch-agent-choice": {"numerator": 95, "denominator": 100, "evaluated": 100, "incomplete": 0, "value": 0.95},
                "local-handle-choice": {"numerator": 96, "denominator": 100, "evaluated": 100, "incomplete": 0, "value": 0.96},
            },
            "format_metrics": {
                "fmt-json": {"numerator": 99, "denominator": 100, "evaluated": 100, "incomplete": 0, "value": 0.99},
                "fmt-schema": {"numerator": 99, "denominator": 100, "evaluated": 100, "incomplete": 0, "value": 0.99},
            },
            "e2e_metrics": {},
            "system": {"total": 10, "passed": 10, "failed": 0, "incomplete": 0, "release_blocked": False, "release_incomplete": False},
        },
    )
    curr_cycle = EvalCycleData(
        run_id="cycle-curr",
        manifest={
            "run_id": "cycle-curr",
            "role_prompt_hashes": {"orchestrator": "o" * 64},
            "model": {"candidate_id": "qwen38-27b", "model_tag": "stackhand-qwen38-27b:q8", "runtime_tag_digest": "d2"},
            "judge": JudgeManifestConfig(codex_cli_version="0.172.0").to_dict(),
        },
        observations=(),
        summary={
            "primary_metrics": {
                "orch-agent-choice": {"numerator": 90, "denominator": 100, "evaluated": 100, "incomplete": 0, "value": 0.90},
                "local-handle-choice": {"numerator": 84, "denominator": 100, "evaluated": 100, "incomplete": 0, "value": 0.84},
            },
            "format_metrics": {
                "fmt-json": {"numerator": 95, "denominator": 100, "evaluated": 100, "incomplete": 0, "value": 0.95},
                "fmt-schema": {"numerator": 99, "denominator": 100, "evaluated": 100, "incomplete": 0, "value": 0.99},
            },
            "e2e_metrics": {},
            "system": {"total": 10, "passed": 10, "failed": 0, "incomplete": 0, "release_blocked": False, "release_incomplete": False},
        },
    )

    cmp_reg = compare_eval_cycles(prev_cycle, curr_cycle)
    assert cmp_reg.auto_rollback is False
    # 95% -> 90%: exact 5.0 pp and >= 90% -> NO signal!
    row_orch = cmp_reg.metric_comparisons["orch-agent-choice"]
    assert row_orch.drop_gt_5pp is False
    assert row_orch.below_31_alert_b is False
    assert row_orch.regression_signal is False
    assert row_orch.auto_rollback is False
    # 99% -> 95% on fmt-json: ONLY absolute <97% alert!
    row_fmt = cmp_reg.metric_comparisons["fmt-json"]
    assert row_fmt.drop_gt_5pp is False
    assert row_fmt.below_31_alert_b is True
    assert row_fmt.regression_signal is True
    assert row_fmt.signal_action == "signal_for_team_review"
    assert row_fmt.auto_rollback is False
    # 96% -> 84% on local-handle-choice: BOTH >5 pp and <85%!
    row_lhc = cmp_reg.metric_comparisons["local-handle-choice"]
    assert row_lhc.drop_gt_5pp is True
    assert row_lhc.below_31_alert_b is True
    assert row_lhc.regression_signal is True
    assert row_lhc.auto_rollback is False
    assert len(cmp_reg.regression_signals) == 2
    assert all(sig.auto_rollback is False and sig.signal_action == "signal_for_team_review" for sig in cmp_reg.regression_signals)


def test_adr008_dominant_winner_and_tradeoff_decisions() -> None:
    """I-6 Row 8: Clear winner -> recommended; diverging quality vs latency -> recommended_with_tradeoff + rollback spec."""
    # Dominant winner: A is BOTH higher quality AND faster
    cand_a_dom = _make_complete_cycle(
        run_id="run-a-dom",
        candidate_id="qwen38-27b",
        display_name="Qwen3.8-27B",
        model_tag="stackhand-qwen38-27b:q8",
        digest="d-a",
        model_hash="mh-a",
        gguf_sha256="a" * 64,
        modelfile_sha256="m" * 64,
        minimal_durations_s=[25.0, 30.0, 35.0, 40.0],
        metric_scores={
            "orch-agent-choice": (4, 4),
            "local-handle-choice": (4, 4),
            "e2e": (4, 4),
        },
        gpu_s_per_attempt=4.0,
    )
    cand_b_worse = _make_complete_cycle(
        run_id="run-b-worse",
        candidate_id="qwen36-35b-a3b",
        display_name="Qwen3.6-35B-A3B",
        model_tag="stackhand-qwen36-35b-a3b:q8-r38",
        digest="d-b",
        model_hash="mh-b",
        gguf_sha256="b" * 64,
        modelfile_sha256="n" * 64,
        minimal_durations_s=[45.0, 50.0, 55.0, 60.0],
        metric_scores={
            "orch-agent-choice": (3, 4),
            "local-handle-choice": (3, 4),
            "e2e": (3, 4),
        },
        gpu_s_per_attempt=6.0,
    )
    dec_dom = evaluate_adr008_decision(cand_a_dom, cand_b_worse)
    assert dec_dom.decision_status == "recommended"
    assert dec_dom.recommended_candidate == "qwen38-27b"
    assert dec_dom.tradeoff_rationale is None
    assert dec_dom.auto_rollback is False

    # Diverging criteria: A has higher quality (100% vs 75%) while B is strictly faster (P95 30s vs 95s)!
    cand_a_hq = _make_complete_cycle(
        run_id="run-a-hq",
        candidate_id="qwen38-27b",
        display_name="Qwen3.8-27B",
        model_tag="stackhand-qwen38-27b:q8",
        digest="d-a",
        model_hash="mh-a",
        gguf_sha256="a" * 64,
        modelfile_sha256="m" * 64,
        minimal_durations_s=[70.0, 80.0, 90.0, 100.0],
        metric_scores={
            "orch-agent-choice": (4, 4),
            "local-handle-choice": (4, 4),
            "e2e": (4, 4),
        },
        gpu_s_per_attempt=12.0,
    )
    cand_b_fast = _make_complete_cycle(
        run_id="run-b-fast",
        candidate_id="qwen36-35b-a3b",
        display_name="Qwen3.6-35B-A3B",
        model_tag="stackhand-qwen36-35b-a3b:q8-r38",
        digest="d-b",
        model_hash="mh-b",
        gguf_sha256="b" * 64,
        modelfile_sha256="n" * 64,
        minimal_durations_s=[15.0, 20.0, 25.0, 30.0],
        metric_scores={
            "orch-agent-choice": (3, 4),
            "local-handle-choice": (3, 4),
            "e2e": (3, 4),
        },
        gpu_s_per_attempt=3.0,
    )
    rollback = RollbackBuildSpec(
        model_tag="stackhand-prev:q8",
        runtime_tag_digest="prev-digest-123",
        gguf_sha256="p" * 64,
        modelfile_path="models/inference/qwen38-27b.Modelfile",
        modelfile_sha256="q" * 64,
        ollama_version="0.40.21",
        run_id="run-prev-accepted",
    )

    dec_q = evaluate_adr008_decision(cand_a_hq, cand_b_fast, previous_accepted_build=rollback, prefer_criterion="quality")
    assert dec_q.decision_status == "recommended_with_tradeoff"
    assert dec_q.recommended_candidate == "qwen38-27b"
    assert dec_q.tradeoff_rationale is not None and "компромисс" in dec_q.tradeoff_rationale.lower()
    assert dec_q.auto_rollback is False

    dec_lat = evaluate_adr008_decision(cand_a_hq, cand_b_fast, prefer_criterion="latency")
    assert dec_lat.decision_status == "recommended_with_tradeoff"
    assert dec_lat.recommended_candidate == "qwen36-35b-a3b"

    md = render_adr008_markdown(dec_q)
    assert "Обоснование компромисса" in md
    assert "stackhand-prev:q8" in md
    assert "группа I" in md
    assert "группа E" in md


def test_adr008_rd006_single_compatible_with_real_stand_reports() -> None:
    """RD-006: Real I-5 stand reports -> single canonical Qwen3.8-27B + flagged non-canonical diagnostic Qwen3.6-35B-A3B."""
    prov_38 = load_stand_provenance(STAND_REPORTS_DIR / "qwen38-27b.json")
    prov_36 = load_stand_provenance(STAND_REPORTS_DIR / "qwen36-35b-a3b.json")
    prov_38_combined = load_stand_provenance(
        STAND_REPORTS_DIR / "stand_verification_report.json", candidate_id="qwen38-27b"
    )

    assert prov_38.compatible is True
    assert prov_38.renderer_name == "qwen3.8"
    assert prov_38.named_think_low_supported is True
    assert prov_38.orchestrator_thinking_retention_passed is True
    assert prov_38.serving_context_length == 65536
    assert prov_38.vram_used_gib == pytest.approx(29.72, abs=0.05)
    assert prov_38.i10_executed is True
    assert prov_38.i10_passed is True
    assert prov_38_combined.runtime_tag_digest == prov_38.runtime_tag_digest

    assert prov_36.compatible is False
    assert prov_36.renderer_name == "qwen3.5"
    assert prov_36.named_think_low_supported is False
    assert prov_36.orchestrator_thinking_retention_passed is False
    assert prov_36.vram_used_gib == pytest.approx(35.33, abs=0.05)
    assert prov_36.calibration_diagnostic_only is True
    assert len(prov_36.incompatibility_reasons) >= 1

    cycle_38 = _make_complete_cycle(
        run_id="cp4-qwen38-canonical",
        candidate_id="qwen38-27b",
        display_name="Qwen3.8-27B",
        model_tag="stackhand-qwen38-27b:q8",
        digest=prov_38.runtime_tag_digest or "d38",
        model_hash=prov_38.build_hash or "mh38",
        gguf_sha256=prov_38.gguf_sha256 or ("3" * 64),
        modelfile_sha256=prov_38.modelfile_sha256 or ("e" * 64),
        minimal_durations_s=[55.0, 62.0, 70.0, 82.0],
        metric_scores={
            "orch-agent-choice": (4, 4),
            "local-handle-choice": (4, 4),
            "judge-local-answer": (4, 4),
            "e2e": (4, 4),
        },
        gpu_s_per_attempt=14.0,
        stand_provenance=prov_38,
        is_diagnostic_only=False,
    )
    cycle_36_diag = _make_complete_cycle(
        run_id="cp4-qwen36-diagnostic",
        candidate_id="qwen36-35b-a3b",
        display_name="Qwen3.6-35B-A3B",
        model_tag="stackhand-qwen36-35b-a3b:q8",
        digest=prov_36.runtime_tag_digest or "d36",
        model_hash=prov_36.build_hash or "mh36",
        gguf_sha256=prov_36.gguf_sha256 or ("f" * 64),
        modelfile_sha256=prov_36.modelfile_sha256 or ("8" * 64),
        minimal_durations_s=[16.0, 18.0, 20.0, 22.0],
        metric_scores={
            "orch-agent-choice": (4, 4),
            "local-handle-choice": (4, 4),
            "judge-local-answer": (3, 4),
            "e2e": (3, 4),
        },
        gpu_s_per_attempt=3.5,
        stand_provenance=prov_36,
        is_diagnostic_only=True,
        diagnostic_reason="; ".join(prov_36.incompatibility_reasons),
    )

    decision = evaluate_adr008_decision(cycle_38, cycle_36_diag)
    assert decision.decision_status == "recommended_single_compatible"
    assert decision.recommended_candidate == "qwen38-27b"
    assert decision.canonical_candidates == ("qwen38-27b",)
    assert decision.diagnostic_only_candidates == ("qwen36-35b-a3b",)
    assert decision.auto_rollback is False
    assert decision.author_interface == "группа I"
    assert decision.coauthor_slot == "группа E"

    table_md = render_baseline_table_markdown(decision)
    adr_md = render_adr008_markdown(decision)
    assert "ДИАГНОСТИЧЕСКАЯ НЕКАНОНИЧЕСКАЯ СЕРИЯ" in table_md
    assert "fmt-json" in table_md
    assert "fmt-schema" in table_md
    assert "engine_compute" in table_md
    assert "RD-006" in adr_md
    assert "29.72" in adr_md
    assert "35.33" in adr_md
    assert "qwen3.5" in adr_md
    assert "Автоматический откат:** `False`" in adr_md


def test_baseline_cli_analyze_and_compare_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI entrypoint `python -m stackhand.inference.baseline` works for analyze-run, analyze-journal & compare."""
    prov_38 = load_stand_provenance(STAND_REPORTS_DIR / "qwen38-27b.json")
    prov_36 = load_stand_provenance(STAND_REPORTS_DIR / "qwen36-35b-a3b.json")

    c38 = _make_complete_cycle(
        run_id="cli-run-38",
        candidate_id="qwen38-27b",
        display_name="Qwen3.8-27B",
        model_tag="stackhand-qwen38-27b:q8",
        digest=prov_38.runtime_tag_digest or "d38",
        model_hash=prov_38.build_hash or "mh38",
        gguf_sha256=prov_38.gguf_sha256 or ("3" * 64),
        modelfile_sha256=prov_38.modelfile_sha256 or ("e" * 64),
        minimal_durations_s=[40.0, 50.0],
        metric_scores={"orch-agent-choice": (2, 2), "local-handle-choice": (2, 2)},
        gpu_s_per_attempt=10.0,
    )
    c36 = _make_complete_cycle(
        run_id="cli-run-36",
        candidate_id="qwen36-35b-a3b",
        display_name="Qwen3.6-35B-A3B",
        model_tag="stackhand-qwen36-35b-a3b:q8",
        digest=prov_36.runtime_tag_digest or "d36",
        model_hash=prov_36.build_hash or "mh36",
        gguf_sha256=prov_36.gguf_sha256 or ("f" * 64),
        modelfile_sha256=prov_36.modelfile_sha256 or ("8" * 64),
        minimal_durations_s=[15.0, 20.0],
        metric_scores={"orch-agent-choice": (2, 2), "local-handle-choice": (2, 2)},
        gpu_s_per_attempt=3.0,
    )
    dir_38 = _write_cycle_to_dir(tmp_path, c38)
    dir_36 = _write_cycle_to_dir(tmp_path, c36)

    # 1. analyze-run
    rc1 = baseline_cli_main(
        [
            "analyze-run",
            str(dir_38),
            "--stand-report",
            str(STAND_REPORTS_DIR / "qwen38-27b.json"),
            "--rate-usd",
            "0.50",
        ]
    )
    assert rc1 == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["canonical_compatible"] is True
    assert out1["gpu_cost"]["total_gpu_seconds"] == pytest.approx(80.0)
    assert out1["gpu_cost"]["total_cost_usd"] == pytest.approx(80.0 * 0.50 / 3600.0)

    # 2. compare + write ADR 008 Markdown
    adr_out = tmp_path / "adr008_draft.md"
    rc2 = baseline_cli_main(
        [
            "compare",
            str(dir_38),
            str(dir_36),
            "--stand-report-a",
            str(STAND_REPORTS_DIR / "qwen38-27b.json"),
            "--stand-report-b",
            str(STAND_REPORTS_DIR / "qwen36-35b-a3b.json"),
            "--adr-md",
            str(adr_out),
        ]
    )
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["decision_status"] == "recommended_single_compatible"
    assert out2["recommended_candidate"] == "qwen38-27b"
    assert adr_out.is_file()
    assert "ADR 008" in adr_out.read_text(encoding="utf-8")

    # 3. analyze-journal on real SQLite DB
    db_path = tmp_path / "cli_journal.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")
        store.open_session("s-cli", mode="work", ts="2026-12-10T10:00:00Z")
        store.record_model_finished(
            "s-cli",
            role="local",
            turn_id="t1",
            model_call_id="mc-cli-1",
            attempt_no=1,
            status="ok",
            elapsed_ns=2_500_000_000,
            expected_tool=True,
            format_valid=True,
            gpu_time_ns=90_000_000_000,
            ts="2026-12-10T10:00:03Z",
        )
        store.close_session("s-cli", reason="answer_limit", ts="2026-12-10T10:00:04Z")
    finally:
        engine.dispose()

    rc3 = baseline_cli_main(["analyze-journal", str(db_path), "--env", "eval", "--rate-usd", "0.40"])
    assert rc3 == 0
    out3 = json.loads(capsys.readouterr().out)
    assert out3["call_accounting"]["logical_turns"] == 1
    assert out3["gpu_cost"]["total_gpu_seconds"] == pytest.approx(90.0)
    assert out3["gpu_cost"]["total_cost_usd"] == pytest.approx(0.01, abs=1e-12)
    assert out3["latency"]["model_attempts"]["p50_s"] == pytest.approx(2.5)
    assert analyze_eval_cycle(c38).integrity.series_valid is True


def test_load_stand_provenance_and_adr008_comparable_pair_with_real_qwen36_r38_report() -> None:
    """RD-006: `load_stand_provenance` reads live `qwen36-35b-a3b-r38` report and pairs it canonically with `qwen38-27b`."""
    prov_38 = load_stand_provenance(STAND_REPORTS_DIR / "qwen38-27b.json")
    prov_r38 = load_stand_provenance(STAND_REPORTS_DIR / "qwen36-35b-a3b-r38.json")
    prov_r38_combined = load_stand_provenance(
        STAND_REPORTS_DIR / "stand_verification_report.json",
        candidate_id="qwen36-35b-a3b-r38",
    )

    assert prov_r38.candidate_id == "qwen36-35b-a3b-r38"
    assert prov_r38.model_tag == "stackhand-qwen36-35b-a3b:q8-r38"
    assert prov_r38.compatible is True
    assert prov_r38.renderer_name == "qwen3.8"
    assert prov_r38.parser_name == "qwen3.5"
    assert prov_r38.named_think_low_supported is True
    assert prov_r38.orchestrator_thinking_retention_passed is True
    assert prov_r38.serving_context_length == 65536
    assert prov_r38.vram_used_gib == pytest.approx(35.33, abs=0.05)
    assert prov_r38.full_vram_fit is True
    assert prov_r38.calibration_closed is True
    assert prov_r38.calibration_diagnostic_only is False
    assert prov_r38.i10_executed is True
    assert prov_r38.i10_passed is False
    assert prov_r38_combined.runtime_tag_digest == prov_r38.runtime_tag_digest
    assert prov_r38.gguf_sha256 == "f189cedbe18dc524dd74014b23431081262bc9fcc57c18fec7a7a25149246570"

    cycle_38 = _make_complete_cycle(
        run_id="cp4-qwen38-canonical",
        candidate_id="qwen38-27b",
        display_name="Qwen3.8-27B",
        model_tag="stackhand-qwen38-27b:q8",
        digest=prov_38.runtime_tag_digest or "d38",
        model_hash=prov_38.build_hash or "mh38",
        gguf_sha256=prov_38.gguf_sha256 or ("3" * 64),
        modelfile_sha256=prov_38.modelfile_sha256 or ("e" * 64),
        minimal_durations_s=[55.0, 62.0, 70.0, 82.0],
        metric_scores={
            "orch-agent-choice": (4, 4),
            "local-handle-choice": (4, 4),
            "judge-local-answer": (4, 4),
            "e2e": (4, 4),
        },
        gpu_s_per_attempt=14.0,
        stand_provenance=prov_38,
        is_diagnostic_only=False,
    )
    cycle_r38 = _make_complete_cycle(
        run_id="cp4-qwen36-r38-canonical",
        candidate_id="qwen36-35b-a3b-r38",
        display_name="Qwen3.6-35B-A3B (qwen3.8 renderer)",
        model_tag="stackhand-qwen36-35b-a3b:q8-r38",
        digest=prov_r38.runtime_tag_digest or "dr38",
        model_hash=prov_r38.build_hash or "mhr38",
        gguf_sha256=prov_r38.gguf_sha256 or ("f" * 64),
        modelfile_sha256=prov_r38.modelfile_sha256 or ("b" * 64),
        minimal_durations_s=[14.0, 16.0, 18.0, 20.0],
        metric_scores={
            "orch-agent-choice": (4, 4),
            "local-handle-choice": (4, 4),
            "judge-local-answer": (3, 4),
            "e2e": (3, 4),
        },
        gpu_s_per_attempt=3.5,
        stand_provenance=prov_r38,
        is_diagnostic_only=False,
    )

    decision = evaluate_adr008_decision(cycle_38, cycle_r38)
    assert decision.canonical_candidates == ("qwen38-27b", "qwen36-35b-a3b-r38")
    assert decision.diagnostic_only_candidates == ()
    adr_md = render_adr008_markdown(decision)
    assert "stackhand-qwen36-35b-a3b:q8-r38" in adr_md
    assert "35.33" in adr_md
    assert "29.72" in adr_md


# ---------------------------------------------------------------------------
# Phase I-6 Part 2b (I12): Native E17 Schema, Reconciliation & ADR 008 Tests
# ---------------------------------------------------------------------------


def _build_synthetic_e17_run_dir(
    base_dir: Path,
    *,
    run_id: str,
    candidate_id: str,
    display_name: str,
    model_tag: str,
    digest: str,
    build_hash: str,
    gguf_sha256: str,
    modelfile_path: str,
    modelfile_sha256: str,
    include_web01_variant: bool,
    include_extra_b_leaf_and_timeout: bool,
    gpu_s_per_call: float,
    elapsed_s_per_call: float,
    local_valid: bool = True,
    insp_clarify_pass: bool = True,
    orch_clarify_pass: bool = True,
    mutate_prompt_hash: bool = False,
) -> Path:
    """Create a self-contained synthetic E17 directory mirroring Group E's exact schemas."""
    run_dir = base_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    prompts = {
        "curator": "18c6b74b2e17a40af886a78aea73f65c6451cb1233e91370b5963a1a2df85273",
        "inspector": "c42dbecb6f355218439218418d25e252f67008776c88ed85672a0f90cb11d7f4",
        "local_agent": "4b2f5cf032b30e0d9245c0077e8ed40f80d7355d2b4c6455003001696d7730c0",
        "orchestrator": "d5e2f34a3972fc6074c8f41a0a5d00ac690046d46e7e74f71c7bca311ea47b7e",
    }
    judge_cfg = JudgeManifestConfig(codex_cli_version="0.172.0").to_dict()
    model_block = {
        "candidate_id": candidate_id,
        "display_name": display_name,
        "name": display_name,
        "model_tag": model_tag,
        "version": model_tag,
        "runtime_tag_digest": digest,
        "build_hash": build_hash,
        "model_hash": build_hash,
        "gguf_sha256": gguf_sha256,
        "expected_gguf_sha256": gguf_sha256,
        "verified_gguf_sha256": gguf_sha256,
        "gguf_sha256_verified": True,
        "modelfile_path": modelfile_path,
        "modelfile_sha256": modelfile_sha256,
        "ollama_version": "0.40.21",
        "renderer_name": "qwen3.8",
        "parser_name": "qwen3.5",
        "parameters": {
            "num_ctx": 65536,
            "num_predict": 8192,
            "temperature": 1.0,
            "top_p": 0.95,
            "top_k": 20,
            "think": "low",
            "truncate": False,
        },
        "canonical_compatible": True,
    }

    h_e2e = "1" * 64
    h_insp = "2" * 64
    h_orch = "3" * 64
    h_local = "4" * 64
    h_extra = "5" * 64
    h_timeout = "6" * 64
    base_dt = datetime(2026, 12, 10, 13, 0, 0, tzinfo=UTC)

    def _turn_events(
        sess: str,
        role: str,
        mc_id: str,
        offset_s: float,
        *,
        valid: bool,
        in_tok: int = 2000,
        out_tok: int = 120,
        bad_prompt_hash: bool = False,
    ) -> list[dict[str, Any]]:
        ph_key = "local_agent" if role == "local" else role
        ph = ("f" * 64) if bad_prompt_hash else prompts[ph_key]
        evs: list[dict[str, Any]] = [
            {
                "event_id": f"{sess}-{mc_id}-start",
                "scope_kind": "session",
                "scope_id": sess,
                "seq": 1,
                "ts": _iso(base_dt, offset_s),
                "kind": "model.started",
                "role": role,
                "model_call_id": mc_id,
                "attempt_no": 1,
                "is_fixture": False,
                "payload": {
                    "attempt_no": 1,
                    "model": model_tag,
                    "input_tokens": in_tok,
                    "prompt_hash": ph,
                },
            },
            {
                "event_id": f"{sess}-{mc_id}-fin",
                "scope_kind": "session",
                "scope_id": sess,
                "seq": 2,
                "ts": _iso(base_dt, offset_s + elapsed_s_per_call),
                "kind": "model.finished",
                "role": role,
                "model_call_id": mc_id,
                "attempt_no": 1,
                "is_fixture": False,
                "payload": {
                    "attempt_no": 1,
                    "status": "ok",
                    "elapsed_ns": int(elapsed_s_per_call * 1e9),
                    "expected_tool": True,
                    "format_valid": None,
                    "fmt_json": None,
                    "fmt_schema": None,
                    "executed": None,
                    "model": model_tag,
                    "model_hash": None,
                    "prompt_hash": ph,
                    "input_tokens": in_tok,
                    "prompt_eval_count": in_tok,
                    "eval_count": out_tok,
                    "prompt_eval_duration": int(gpu_s_per_call * 0.3 * 1e9),
                    "eval_duration": int(gpu_s_per_call * 0.7 * 1e9),
                    "load_duration": 100_000_000,
                    "total_duration": int((gpu_s_per_call + 0.1) * 1e9),
                    "gpu_ns": int(gpu_s_per_call * 1e9),
                    "gpu_time_ns": int(gpu_s_per_call * 1e9),
                    "gpu_time_source": "nvidia_smi_l40_100ms",
                    "gpu_measurement_source": "nvidia_smi_l40_100ms",
                },
            },
        ]
        if valid:
            evs.append(
                {
                    "event_id": f"{sess}-{mc_id}-tool",
                    "scope_kind": "session",
                    "scope_id": sess,
                    "seq": 3,
                    "ts": _iso(base_dt, offset_s + elapsed_s_per_call + 0.05),
                    "kind": "tool.finished",
                    "role": role,
                    "model_call_id": mc_id,
                    "is_fixture": False,
                    "payload": {"name": "host.now_resources", "outcome": "ok", "executed": True},
                }
            )
        else:
            evs.append(
                {
                    "event_id": f"{sess}-{mc_id}-rej",
                    "scope_kind": "session",
                    "scope_id": sess,
                    "seq": 3,
                    "ts": _iso(base_dt, offset_s + elapsed_s_per_call + 0.05),
                    "kind": "tool.rejected",
                    "role": role,
                    "model_call_id": mc_id,
                    "is_fixture": False,
                    "payload": {"reason": "no_tool_call", "format_valid": False},
                }
            )
        return evs

    observations: list[dict[str, Any]] = []
    # 1. Partial-variant leaf: init/e2e/1c-site/01-no-question::srv-1c (both runs)
    observations.append(
        {
            "test_id": "init/e2e/1c-site/01-no-question",
            "test_hash": h_e2e,
            "variant": "srv-1c",
            "repeat": 1,
            "seed": 347174036,
            "stage": "add_server_e2e",
            "kind": "e2e",
            "session_id": f"{run_id}-s1",
            "runtime_tag_digest": digest,
            "model": model_block,
            "completeness": {"complete": True, "reason": None},
            "new_events": _turn_events(f"{run_id}-s1", "inspector", "mc-1", 0.0, valid=True, in_tok=4000, out_tok=200),
            "metric_observations": [
                {
                    "test_id": "init/e2e/1c-site/01-no-question",
                    "test_hash": h_e2e,
                    "variant": "srv-1c",
                    "repeat": 1,
                    "metric": "e2e-expected-state",
                    "status": "pass",
                },
                {
                    "test_id": "init/e2e/1c-site/01-no-question",
                    "test_hash": h_e2e,
                    "variant": "srv-1c",
                    "repeat": 1,
                    "metric": "judge-final-card",
                    "rubric_hash": "774e89109fa4922d51ae1e295d6223ee75df382bf5208b4fed7f252b2132216c",
                    "status": "fail",
                },
                {
                    "test_id": "init/e2e/1c-site/01-no-question",
                    "test_hash": h_e2e,
                    "variant": "srv-1c",
                    "repeat": 1,
                    "metric": "e2e",
                    "status": "fail",
                },
            ],
        }
    )
    if include_web01_variant:
        observations.append(
            {
                "test_id": "init/e2e/1c-site/01-no-question",
                "test_hash": h_e2e,
                "variant": "web-01",
                "repeat": 1,
                "seed": 347174036,
                "stage": "add_server_e2e",
                "kind": "e2e",
                "session_id": f"{run_id}-s1b",
                "runtime_tag_digest": digest,
                "model": model_block,
                "completeness": {"complete": True, "reason": None},
                "new_events": _turn_events(f"{run_id}-s1b", "inspector", "mc-1b", 20.0, valid=True, in_tok=3000, out_tok=150),
                "metric_observations": [
                    {
                        "test_id": "init/e2e/1c-site/01-no-question",
                        "test_hash": h_e2e,
                        "variant": "web-01",
                        "repeat": 1,
                        "metric": "e2e-expected-state",
                        "status": "fail",
                    },
                    {
                        "test_id": "init/e2e/1c-site/01-no-question",
                        "test_hash": h_e2e,
                        "variant": "web-01",
                        "repeat": 1,
                        "metric": "e2e",
                        "status": "fail",
                    },
                ],
            }
        )

    # 2. Complete common leaf: inspector clarify
    observations.append(
        {
            "test_id": "init/node-isolate/inspector/clarify/01-path-not-found",
            "test_hash": h_insp,
            "variant": "default",
            "repeat": 1,
            "seed": 60433379,
            "stage": "node_isolate",
            "kind": "node-isolate",
            "session_id": f"{run_id}-s2",
            "runtime_tag_digest": digest,
            "model": model_block,
            "completeness": {"complete": True, "reason": None},
            "new_events": _turn_events(f"{run_id}-s2", "inspector", "mc-2", 40.0, valid=True),
            "metric_observations": [
                {
                    "test_id": "init/node-isolate/inspector/clarify/01-path-not-found",
                    "test_hash": h_insp,
                    "variant": "default",
                    "repeat": 1,
                    "metric": "insp-clarify",
                    "status": "pass" if insp_clarify_pass else "fail",
                }
            ],
        }
    )
    # 3. Complete common leaf: orchestrator clarify-A + judge-orch-question
    observations.append(
        {
            "test_id": "main/node-isolate/orchestrator/clarify/02-a-what-with-server",
            "test_hash": h_orch,
            "variant": "default",
            "repeat": 1,
            "seed": 835534901,
            "stage": "node_isolate",
            "kind": "node-isolate",
            "session_id": f"{run_id}-s3",
            "runtime_tag_digest": digest,
            "model": model_block,
            "completeness": {"complete": True, "reason": None},
            "new_events": _turn_events(f"{run_id}-s3", "orchestrator", "mc-3", 60.0, valid=True),
            "metric_observations": [
                {
                    "test_id": "main/node-isolate/orchestrator/clarify/02-a-what-with-server",
                    "test_hash": h_orch,
                    "variant": "default",
                    "repeat": 1,
                    "metric": "orch-clarify-A",
                    "status": "pass" if orch_clarify_pass else "fail",
                },
                {
                    "test_id": "main/node-isolate/orchestrator/clarify/02-a-what-with-server",
                    "test_hash": h_orch,
                    "variant": "default",
                    "repeat": 1,
                    "metric": "judge-orch-question",
                    "status": "pass" if orch_clarify_pass else "fail",
                },
            ],
        }
    )
    # 4. Complete common leaf: local handle choice (optionally invalid format or mutated prompt hash)
    observations.append(
        {
            "test_id": "main/node-isolate/local/handle-choice/01-disk-usage",
            "test_hash": h_local,
            "variant": "default",
            "repeat": 1,
            "seed": 111222333,
            "stage": "node_isolate",
            "kind": "node-isolate",
            "session_id": f"{run_id}-s4",
            "runtime_tag_digest": digest,
            "model": model_block,
            "completeness": {"complete": True, "reason": None},
            "new_events": _turn_events(
                f"{run_id}-s4",
                "local",
                "mc-4",
                80.0,
                valid=local_valid,
                bad_prompt_hash=mutate_prompt_hash,
            ),
            "metric_observations": [
                {
                    "test_id": "main/node-isolate/local/handle-choice/01-disk-usage",
                    "test_hash": h_local,
                    "variant": "default",
                    "repeat": 1,
                    "metric": "local-handle-choice",
                    "status": "pass",
                }
            ],
        }
    )
    # 5. Optional B-only extra leaf + B-only incomplete timeout scope (session:err-38)
    if include_extra_b_leaf_and_timeout:
        observations.append(
            {
                "test_id": "main/node-isolate/local/handle-choice/03-cpu-now",
                "test_hash": h_extra,
                "variant": "default",
                "repeat": 1,
                "seed": 444555666,
                "stage": "node_isolate",
                "kind": "node-isolate",
                "session_id": f"{run_id}-s5",
                "runtime_tag_digest": digest,
                "model": model_block,
                "completeness": {"complete": True, "reason": None},
                "new_events": _turn_events(f"{run_id}-s5", "local", "mc-5", 100.0, valid=True),
                "metric_observations": [
                    {
                        "test_id": "main/node-isolate/local/handle-choice/03-cpu-now",
                        "test_hash": h_extra,
                        "variant": "default",
                        "repeat": 1,
                        "metric": "local-handle-choice",
                        "status": "pass",
                    }
                ],
            }
        )
        observations.append(
            {
                "test_id": "main/e2e/info/06-price-import",
                "test_hash": h_timeout,
                "variant": "default",
                "repeat": 1,
                "seed": 777888999,
                "stage": "working_e2e",
                "kind": "e2e",
                "session_id": "err-38",
                "runtime_tag_digest": digest,
                "model": model_block,
                "completeness": {"complete": False, "reason": "runtime_exception:TimeoutError:"},
                "new_events": [],
                "metric_observations": [],
            }
        )

    # Recompute exact matching summary.json fields (mirroring Group E's E17 schema)
    all_evs = [ev for rec in observations for ev in rec["new_events"]]
    acc = summarize_model_calls(all_evs)
    gpu_rep = compute_gpu_cost(all_evs, hourly_rate_usd=0.50)
    lat_rep = compute_baseline_latency(all_evs)
    cf = acc.candidate_format

    has_gap = include_extra_b_leaf_and_timeout
    fmt_json_row: dict[str, Any] = {
        "numerator": cf.fmt_json_numerator,
        "denominator": None if has_gap else cf.denominator,
        "confirmed_numerator": cf.fmt_json_numerator,
        "confirmed_denominator": cf.denominator,
        "evaluated": cf.evaluated,
        "incomplete": 0,
        "value": None if has_gap else cf.fmt_json_value,
        "gaps": [{"scope_kind": "session", "scope_id": "err-38", "reason": "runtime_exception:TimeoutError:"}]
        if has_gap
        else [],
        "reason": "incomplete_scope_format_coverage: runtime_exception:TimeoutError:" if has_gap else None,
    }
    fmt_schema_row: dict[str, Any] = {
        "numerator": cf.fmt_schema_numerator,
        "denominator": None if has_gap else cf.denominator,
        "confirmed_numerator": cf.fmt_schema_numerator,
        "confirmed_denominator": cf.denominator,
        "evaluated": cf.evaluated,
        "incomplete": 0,
        "value": None if has_gap else cf.fmt_schema_value,
        "gaps": [{"scope_kind": "session", "scope_id": "err-38", "reason": "runtime_exception:TimeoutError:"}]
        if has_gap
        else [],
        "reason": "incomplete_scope_format_coverage: runtime_exception:TimeoutError:" if has_gap else None,
    }

    primary_metrics: dict[str, Any] = {
        "insp-clarify": {
            "numerator": 1 if insp_clarify_pass else 0,
            "denominator": 1,
            "incomplete": 0,
            "value": 1.0 if insp_clarify_pass else 0.0,
        },
        "orch-clarify-A": {
            "numerator": 1 if orch_clarify_pass else 0,
            "denominator": 1,
            "incomplete": 0,
            "value": 1.0 if orch_clarify_pass else 0.0,
        },
        "judge-orch-question": {
            "numerator": 1 if orch_clarify_pass else 0,
            "denominator": 1,
            "incomplete": 0,
            "value": 1.0 if orch_clarify_pass else 0.0,
        },
        "judge-final-card": {"numerator": 0, "denominator": 1, "incomplete": 0, "value": 0.0},
        "local-handle-choice": {
            "numerator": 2 if include_extra_b_leaf_and_timeout else 1,
            "denominator": 2 if include_extra_b_leaf_and_timeout else 1,
            "incomplete": 0,
            "value": 1.0,
        },
    }
    e2e_metrics: dict[str, Any] = {
        "e2e": {"numerator": 0, "denominator": 1, "incomplete": 0, "value": 0.0},
        "e2e-expected-state": {
            "numerator": 0 if include_web01_variant else 1,
            "denominator": 1,
            "incomplete": 0,
            "value": 0.0 if include_web01_variant else 1.0,
        },
    }

    manifest = {
        "run_id": run_id,
        "methodology_version": "0.5",
        "dataset_version": "0.5",
        "dataset_hash": "a" * 64,
        "role_prompt_hashes": prompts,
        "model": model_block,
        "provenance_gate": {
            "candidate_id": candidate_id,
            "model_tag": model_tag,
            "runtime_tag_digest": digest,
            "gguf_sha256_observed": gguf_sha256,
            "modelfile_sha256_observed": modelfile_sha256,
            "ollama_version": "0.40.21",
        },
        "judge": judge_cfg,
        "pricing": {"gpu_hourly_rate_usd": 0.50, "currency": "USD", "rate_source": "RD-003"},
        "coverage_status": "partial",
        "coverage_detail": {
            "planned_repeats": 5,
            "executed_repeats": [1] if include_extra_b_leaf_and_timeout else [],
            "planned_units_total": 30,
            "completed_units": len(observations),
            "coverage_status": "partial",
        },
        "selection": {
            "selected_leaves": [
                {"test_id": "init/e2e/1c-site/01-no-question", "test_hash": h_e2e, "applicable_variants": ["srv-1c", "web-01"]},
                {"test_id": "init/node-isolate/inspector/clarify/01-path-not-found", "test_hash": h_insp, "applicable_variants": ["default"]},
                {"test_id": "main/node-isolate/orchestrator/clarify/02-a-what-with-server", "test_hash": h_orch, "applicable_variants": ["default"]},
                {"test_id": "main/node-isolate/local/handle-choice/01-disk-usage", "test_hash": h_local, "applicable_variants": ["default"]},
            ]
        },
    }
    summary = {
        "run_id": run_id,
        "primary_metrics": primary_metrics,
        "e2e_metrics": e2e_metrics,
        "diagnostic_metrics": {},
        "format_metrics": {
            "fmt-json": fmt_json_row,
            "fmt-schema": fmt_schema_row,
            "by_scope": {"session:demo": {"scope_complete": True}},
            "duplicate_events_collapsed": 0,
            "excluded_failed_sends": 0,
            "excluded_preflight_refusals": 0,
            "scripted_model_turns": 0,
        },
        "system": {
            "total": 0,
            "passed": 0,
            "failed": 0,
            "incomplete": 0,
            "release_blocked": False,
            "release_incomplete": False,
            "outcomes": [],
        },
        "chains": {
            "total": 1 if include_extra_b_leaf_and_timeout else 0,
            "passed": 1 if include_extra_b_leaf_and_timeout else 0,
            "failed": 0,
            "incomplete": 0,
            "chains": [
                {
                    "chain_id": "chain/01",
                    "variant": "default",
                    "repeat": 1,
                    "status": "pass",
                    "passed_turns": 2,
                    "total_turns": 2,
                    "first_divergence": None,
                    "last_proven_turn": 2,
                }
            ]
            if include_extra_b_leaf_and_timeout
            else [],
        },
        "first_pass_manual_verification": {
            "total_verdicts": 2,
            "checked_count": 0,
            "pending_count": 2,
            "agree_count": 0,
            "disagree_count": 0,
        },
        "cost_and_latency": {
            "pricing": {"gpu_hourly_rate_usd": 0.50, "currency": "USD", "rate_source": "RD-003"},
            "cycle": {
                "logical_requests": acc.logical_turns,
                "physical_sends": acc.physical_sends,
                "tokens": {
                    "confirmed_input_tokens": acc.token_usage.known_prompt_eval_tokens,
                    "confirmed_output_tokens": acc.token_usage.known_eval_tokens,
                },
                "gpu": {
                    "measured_gpu_seconds": gpu_rep.known_gpu_seconds,
                    "total_cost_usd": gpu_rep.total_cost_usd,
                },
                "duration": {
                    "confirmed_client_elapsed_s": sum(lat_rep.model_attempts.values_s),
                    "diagnostic_engine_total_duration_s": gpu_rep.engine_durations.known_engine_total_seconds,
                },
            },
            "latency": {
                "model_physical_attempts": {
                    "sample_size": lat_rep.model_attempts.sample_size,
                    "min_s": lat_rep.model_attempts.min_s,
                    "p50_s": lat_rep.model_attempts.p50_s,
                    "p95_s": lat_rep.model_attempts.p95_s,
                    "max_s": lat_rep.model_attempts.max_s,
                },
                "e2e_sessions": {"sample_size": 0},
                "minimal_work_path": {"sample_size": 0},
            },
        },
    }

    (run_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (run_dir / "observations.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in observations) + "\n",
        encoding="utf-8",
    )
    return run_dir


def test_e17_native_schema_integrity_prompt_hash_and_token_parity(tmp_path: Path) -> None:
    """Native E17 schema parsing: prompt-hash drift detection, format gap filtering & 0-diff token parity."""
    clean_dir = _build_synthetic_e17_run_dir(
        tmp_path,
        run_id="syn-e17-clean",
        candidate_id="qwen36-35b-a3b-r38",
        display_name="Qwen3.6-35B-A3B (qwen3.8 renderer)",
        model_tag="stackhand-qwen36-35b-a3b:q8-r38",
        digest="8" * 64,
        build_hash="9" * 64,
        gguf_sha256="f" * 64,
        modelfile_path="models/inference/qwen36-35b-a3b-r38.Modelfile",
        modelfile_sha256="b" * 64,
        include_web01_variant=True,
        include_extra_b_leaf_and_timeout=True,
        gpu_s_per_call=2.0,
        elapsed_s_per_call=3.0,
        local_valid=False,
    )
    cyc = load_eval_cycle(clean_dir, stand_report=STAND_REPORTS_DIR / "qwen36-35b-a3b-r38.json")
    integrity = validate_series_integrity(cyc)
    assert integrity.series_valid is True
    assert integrity.violations == ()

    an = analyze_eval_cycle(cyc)
    # Non-metric E17 format_metrics metadata keys (by_scope, duplicate_events_collapsed) must NOT leak
    assert set(an.format_metrics.keys()) == {"fmt-json", "fmt-schema", "tool-call-validity"}
    assert an.format_metrics["fmt-json"]["value"] is None
    assert an.format_metrics["fmt-json"]["confirmed_numerator"] == 5
    assert an.format_metrics["fmt-json"]["confirmed_denominator"] == 6
    assert an.format_metrics["tool-call-validity"]["value"] is None
    assert an.format_metrics["tool-call-validity"]["confirmed_numerator"] == 5
    assert an.format_metrics["tool-call-validity"]["confirmed_denominator"] == 6
    # Exact local input_tokens == server prompt_eval_count parity across all 6 attempts
    tu = an.call_accounting.token_usage
    assert tu.input_tokens_exact_match_count == 6
    assert tu.input_tokens_mismatch_count == 0
    assert tu.known_local_input_tokens == tu.known_prompt_eval_tokens

    # Mutated prompt_hash on local role must fail series integrity!
    drift_dir = _build_synthetic_e17_run_dir(
        tmp_path,
        run_id="syn-e17-drift",
        candidate_id="qwen38-27b",
        display_name="Qwen3.8-27B",
        model_tag="stackhand-qwen38-27b:q8",
        digest="a" * 64,
        build_hash="b" * 64,
        gguf_sha256="c" * 64,
        modelfile_path="models/inference/qwen38-27b.Modelfile",
        modelfile_sha256="d" * 64,
        include_web01_variant=False,
        include_extra_b_leaf_and_timeout=False,
        gpu_s_per_call=5.0,
        elapsed_s_per_call=7.0,
        mutate_prompt_hash=True,
    )
    drift_int = validate_series_integrity(load_eval_cycle(drift_dir))
    assert drift_int.series_valid is False
    assert any(v.field == "prompt_hash.local" for v in drift_int.violations)


def test_e17_native_schema_partial_leaf_and_reconciliation_audit(tmp_path: Path) -> None:
    """Self-contained synthetic E17 + I11 fixtures verify partial-leaf aggregation & 0-discrepancy audit."""
    prov_a = load_stand_provenance(STAND_REPORTS_DIR / "qwen38-27b.json")
    prov_b = load_stand_provenance(STAND_REPORTS_DIR / "qwen36-35b-a3b-r38.json")

    run_a = _build_synthetic_e17_run_dir(
        tmp_path,
        run_id="syn-e17-qwen38-27b",
        candidate_id="qwen38-27b",
        display_name="Qwen3.8-27B",
        model_tag="stackhand-qwen38-27b:q8",
        digest=prov_a.runtime_tag_digest or ("a" * 64),
        build_hash=prov_a.build_hash or ("b" * 64),
        gguf_sha256=prov_a.gguf_sha256 or ("c" * 64),
        modelfile_path="models/inference/qwen38-27b.Modelfile",
        modelfile_sha256=prov_a.modelfile_sha256 or ("d" * 64),
        include_web01_variant=False,
        include_extra_b_leaf_and_timeout=False,
        gpu_s_per_call=10.0,
        elapsed_s_per_call=12.0,
        local_valid=True,
        insp_clarify_pass=True,
        orch_clarify_pass=True,
    )
    run_b = _build_synthetic_e17_run_dir(
        tmp_path,
        run_id="syn-e17-qwen36-35b-a3b-r38",
        candidate_id="qwen36-35b-a3b-r38",
        display_name="Qwen3.6-35B-A3B (qwen3.8 renderer)",
        model_tag="stackhand-qwen36-35b-a3b:q8-r38",
        digest=prov_b.runtime_tag_digest or ("e" * 64),
        build_hash=prov_b.build_hash or ("f" * 64),
        gguf_sha256=prov_b.gguf_sha256 or ("1" * 64),
        modelfile_path="models/inference/qwen36-35b-a3b-r38.Modelfile",
        modelfile_sha256=prov_b.modelfile_sha256 or ("2" * 64),
        include_web01_variant=True,
        include_extra_b_leaf_and_timeout=True,
        gpu_s_per_call=2.5,
        elapsed_s_per_call=4.0,
        local_valid=False,
        insp_clarify_pass=False,
        orch_clarify_pass=False,
    )

    # Matching synthetic Group E comparison JSON (current=A, reference=B)
    ge_cmp = {
        "current_cycle_id": "syn-e17-qwen38-27b",
        "run_order_sets_accepted_model": False,
        "auto_rollback": False,
        "candidate_comparison": {
            "available": True,
            "current_cycle_id": "syn-e17-qwen38-27b",
            "reference_cycle_id": "syn-e17-qwen36-35b-a3b-r38",
            "metrics": {
                "e2e": {
                    "status": "comparable",
                    "current_intersection_fraction": {"numerator": 0, "denominator": 1, "incomplete": 0, "value": 0.0},
                    "reference_fraction": {"numerator": 0, "denominator": 1, "incomplete": 0, "value": 0.0},
                    "delta_pp": 0.0,
                },
                "e2e-expected-state": {
                    "status": "incomplete_intersection",
                    "current_intersection_fraction": {"numerator": 0, "denominator": 1, "incomplete": 1, "value": None},
                    "reference_fraction": {"numerator": 0, "denominator": 1, "incomplete": 0, "value": 0.0},
                    "delta_pp": None,
                },
                "fmt-json": {
                    "status": "comparable",
                    "current_intersection_fraction": {"numerator": 3, "denominator": 3, "value": 1.0},
                    "reference_fraction": {"numerator": 2, "denominator": 3, "value": 2.0 / 3.0},
                    "delta_pp": round((1.0 - 2.0 / 3.0) * 100.0, 6),
                },
                "fmt-schema": {
                    "status": "comparable",
                    "current_intersection_fraction": {"numerator": 3, "denominator": 3, "value": 1.0},
                    "reference_fraction": {"numerator": 2, "denominator": 3, "value": 2.0 / 3.0},
                    "delta_pp": round((1.0 - 2.0 / 3.0) * 100.0, 6),
                },
                "insp-clarify": {
                    "status": "comparable",
                    "current_intersection_fraction": {"numerator": 1, "denominator": 1, "incomplete": 0, "value": 1.0},
                    "reference_fraction": {"numerator": 0, "denominator": 1, "incomplete": 0, "value": 0.0},
                    "delta_pp": 100.0,
                },
                "orch-clarify-A": {
                    "status": "comparable",
                    "current_intersection_fraction": {"numerator": 1, "denominator": 1, "incomplete": 0, "value": 1.0},
                    "reference_fraction": {"numerator": 0, "denominator": 1, "incomplete": 0, "value": 0.0},
                    "delta_pp": 100.0,
                },
                "judge-orch-question": {
                    "status": "comparable",
                    "current_intersection_fraction": {"numerator": 1, "denominator": 1, "incomplete": 0, "value": 1.0},
                    "reference_fraction": {"numerator": 0, "denominator": 1, "incomplete": 0, "value": 0.0},
                    "delta_pp": 100.0,
                },
                "judge-final-card": {
                    "status": "comparable",
                    "current_intersection_fraction": {"numerator": 0, "denominator": 1, "incomplete": 0, "value": 0.0},
                    "reference_fraction": {"numerator": 0, "denominator": 1, "incomplete": 0, "value": 0.0},
                    "delta_pp": 0.0,
                },
                "local-handle-choice": {
                    "status": "comparable",
                    "current_intersection_fraction": {"numerator": 1, "denominator": 1, "incomplete": 0, "value": 1.0},
                    "reference_fraction": {"numerator": 1, "denominator": 1, "incomplete": 0, "value": 1.0},
                    "delta_pp": 0.0,
                },
            },
        },
    }
    ge_path = tmp_path / "syn-comparison.json"
    ge_path.write_text(json.dumps(ge_cmp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    analysis = build_i12_adr008_analysis(
        run_a,
        run_b,
        i11_report_path=STAND_REPORTS_DIR / "i11_live_paths.json",
        stand_reports_dir=STAND_REPORTS_DIR,
        group_e_comparison_path=ge_path,
    )
    assert analysis["reconciliation_audit"]["audit_passed"] is True
    assert analysis["reconciliation_audit"]["unexplained_discrepancy_count"] == 0
    assert analysis["reconciliation_audit"]["matched_checks"] == analysis["reconciliation_audit"]["total_checks"]

    # Partial-leaf semantics verified: e2e-expected-state is incomplete on A, fail on B
    ees = analysis["comparable_intersection_metrics"]["metrics"]["e2e-expected-state"]
    assert ees["numerator_a"] == 0 and ees["denominator_a"] == 1 and ees["value_a"] is None
    assert ees["numerator_b"] == 0 and ees["denominator_b"] == 1 and ees["value_b"] == 0.0
    # Whole-leaf (3/3 vs 2/3) vs all-matched (4/4 vs 3/4) format comparison both surfaced
    fmt_w = analysis["comparable_intersection_metrics"]["format_comparison"]["whole_leaf_exact_variant_set"]
    fmt_m = analysis["comparable_intersection_metrics"]["format_comparison"]["all_matched_observations"]
    assert fmt_w["fmt_json"]["numerator_a"] == 3 and fmt_w["fmt_json"]["denominator_a"] == 3
    assert fmt_w["fmt_json"]["numerator_b"] == 2 and fmt_w["fmt_json"]["denominator_b"] == 3
    assert fmt_m["fmt_json"]["numerator_a"] == 4 and fmt_m["fmt_json"]["denominator_a"] == 4
    assert fmt_m["fmt_json"]["numerator_b"] == 3 and fmt_m["fmt_json"]["denominator_b"] == 4
    # #1 add_server_e2e speedup ratio computed dynamically (10.0 / 2.5 = 4.0x)
    assert analysis["tokens_gpu_and_cost"]["e17_add_server_01_srv1c"]["gpu_speedup_and_cost_ratio_a_over_b"] == 4.0
    # Clean output even when inputs live under tmp_path!
    assert_adr008_artifact_clean(analysis)
    md = render_i12_adr008_markdown(analysis)
    assert_adr008_artifact_clean(md)
    assert "ADR 008" in md and "группа I" in md and "группа E" in md and "§8.2" in md


def test_i12_adr008_cli_and_idempotent_readme_writer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI `adr008` subcommand writes JSON/Markdown and updates README.md idempotently without altering I-5/I11."""
    prov_a = load_stand_provenance(STAND_REPORTS_DIR / "qwen38-27b.json")
    prov_b = load_stand_provenance(STAND_REPORTS_DIR / "qwen36-35b-a3b-r38.json")
    run_a = _build_synthetic_e17_run_dir(
        tmp_path,
        run_id="cli-e17-a",
        candidate_id="qwen38-27b",
        display_name="Qwen3.8-27B",
        model_tag="stackhand-qwen38-27b:q8",
        digest=prov_a.runtime_tag_digest or ("a" * 64),
        build_hash=prov_a.build_hash or ("b" * 64),
        gguf_sha256=prov_a.gguf_sha256 or ("c" * 64),
        modelfile_path="models/inference/qwen38-27b.Modelfile",
        modelfile_sha256=prov_a.modelfile_sha256 or ("d" * 64),
        include_web01_variant=False,
        include_extra_b_leaf_and_timeout=False,
        gpu_s_per_call=8.0,
        elapsed_s_per_call=10.0,
    )
    run_b = _build_synthetic_e17_run_dir(
        tmp_path,
        run_id="cli-e17-b",
        candidate_id="qwen36-35b-a3b-r38",
        display_name="Qwen3.6-35B-A3B (qwen3.8 renderer)",
        model_tag="stackhand-qwen36-35b-a3b:q8-r38",
        digest=prov_b.runtime_tag_digest or ("e" * 64),
        build_hash=prov_b.build_hash or ("f" * 64),
        gguf_sha256=prov_b.gguf_sha256 or ("1" * 64),
        modelfile_path="models/inference/qwen36-35b-a3b-r38.Modelfile",
        modelfile_sha256=prov_b.modelfile_sha256 or ("2" * 64),
        include_web01_variant=True,
        include_extra_b_leaf_and_timeout=True,
        gpu_s_per_call=2.0,
        elapsed_s_per_call=3.0,
        local_valid=False,
    )

    out_dir = tmp_path / "out_reports"
    out_dir.mkdir(parents=True)
    prior_readme = f"# Existing I-5 Header\n\n{I11_README_MARKER}\n\nKeep I11 verbatim.\n"
    (out_dir / "README.md").write_text(prior_readme, encoding="utf-8")

    rc = baseline_cli_main(
        [
            "adr008",
            str(run_a),
            str(run_b),
            "--i11-report",
            str(STAND_REPORTS_DIR / "i11_live_paths.json"),
            "--stand-reports-dir",
            str(STAND_REPORTS_DIR),
            "--output-dir",
            str(out_dir),
        ]
    )
    assert rc == 0
    stdout_doc = json.loads(capsys.readouterr().out)
    assert stdout_doc["audit_passed"] is True
    assert stdout_doc["unexplained_discrepancy_count"] == 0
    assert (out_dir / DEFAULT_ADR008_JSON_FILENAME).is_file()
    assert (out_dir / DEFAULT_ADR008_MD_FILENAME).is_file()

    # Second write via write_i12_adr008_artifacts must be idempotent (single marker, prior text preserved!)
    loaded = json.loads((out_dir / DEFAULT_ADR008_JSON_FILENAME).read_text(encoding="utf-8"))
    write_i12_adr008_artifacts(loaded, out_dir, update_readme=True)
    readme_text = (out_dir / "README.md").read_text(encoding="utf-8")
    assert readme_text.startswith(prior_readme.rstrip())
    assert readme_text.count(I11_README_MARKER) == 1
    assert readme_text.count(I12_README_MARKER) == 1


def test_adr008_artifact_sanitizer_rejects_secrets_ips_and_personal_paths() -> None:
    """Sanitizer allows clean repo-relative refs/overlay IPs and rejects secrets, public IPs & personal paths."""
    assert_adr008_artifact_clean(
        {
            "links": ["runs/e17-qwen38-27b/", "models/inference/stand_reports/i11_live_paths.json"],
            "loopback": "http://127.0.0.1:11434",
            "overlay": "10.0.1.11",
            "version": "8.3.24.1548",
        }
    )
    with pytest.raises((ValueError, SecretLeakageError)):
        assert_adr008_artifact_clean({"leak": "-----BEGIN OPENSSH PRIVATE KEY-----\nabc"})
    with pytest.raises(ValueError, match="public IP"):
        assert_adr008_artifact_clean({"ip": "93.184.216.34"})
    with pytest.raises(ValueError, match="public IP"):
        assert_adr008_artifact_clean({"ip": "203.0.113.10"}, forbidden_public_ips=("203.0.113.10",))
    with pytest.raises(ValueError, match="personal filesystem path"):
        assert_adr008_artifact_clean({"bad_path": "/Users/alice/worktree/runs/e17"})
    with pytest.raises(ValueError, match="personal filesystem path"):
        assert_adr008_artifact_clean("See /home/alice/project/runs/e17")


def test_persisted_i12_adr008_artifacts_reconciled_and_sanitized() -> None:
    """Validate persisted models/inference/stand_reports/adr008_baseline_analysis.{json,md} & README.md (offline)."""
    json_path = STAND_REPORTS_DIR / DEFAULT_ADR008_JSON_FILENAME
    md_path = STAND_REPORTS_DIR / DEFAULT_ADR008_MD_FILENAME
    readme_path = STAND_REPORTS_DIR / "README.md"

    assert json_path.is_file(), f"Missing persisted I12 JSON: {json_path}"
    assert md_path.is_file(), f"Missing persisted I12 Markdown: {md_path}"
    assert readme_path.is_file(), f"Missing stand_reports README: {readme_path}"

    topo = load_topology_coordinates(REPO_ROOT)
    forbidden_ips = topo["forbidden_public_ips"]

    doc = json.loads(json_path.read_text(encoding="utf-8"))
    md_text = md_path.read_text(encoding="utf-8")
    readme_text = readme_path.read_text(encoding="utf-8")

    # 1. Zero secrets, zero raw external public IPs, zero personal local paths across all 3 persisted files
    assert_adr008_artifact_clean(doc, forbidden_public_ips=forbidden_ips, context="persisted_adr008_json")
    assert_adr008_artifact_clean(md_text, forbidden_public_ips=forbidden_ips, context="persisted_adr008_md")
    assert_adr008_artifact_clean(readme_text, forbidden_public_ips=forbidden_ips, context="persisted_stand_readme")

    # 2. Metadata & reconciliation audit (0 unexplained discrepancies!)
    assert doc["metadata"]["phase"] == "I-6-part-2b"
    assert doc["metadata"]["task_id"] == "I12"
    assert doc["metadata"]["author_interface"] == "группа I"
    assert doc["metadata"]["coauthor_slot"] == "группа E"
    assert doc["metadata"]["run_order_sets_accepted_model"] is False
    assert doc["metadata"]["auto_rollback"] is False
    assert doc["metadata"]["pricing"]["gpu_hourly_rate_usd"] == 0.50

    audit = doc["reconciliation_audit"]
    assert audit["audit_passed"] is True
    assert audit["unexplained_discrepancy_count"] == 0
    assert audit["unexplained_discrepancies"] == []
    assert audit["total_checks"] >= 400
    assert audit["matched_checks"] == audit["total_checks"]
    assert audit["group_e_comparison_audit"]["provided"] is True

    # 3. Series integrity, provenance, token parity & hardware GPU occupancy (Invariant 6 + RD-003)
    cc = doc["series_integrity_and_provenance"]["cross_cycle_checks"]
    assert cc["both_series_valid"] is True
    assert cc["ollama_version_match"] is True
    assert cc["generation_parameters_match"] is True
    assert cc["e17_role_prompt_hashes_match"] is True
    assert cc["gpu_source_uniform"] is True
    assert cc["gpu_measurement_source_e17_a"] == "nvidia_smi_l40_100ms"
    assert cc["gpu_measurement_source_e17_b"] == "nvidia_smi_l40_100ms"
    assert cc["gpu_measurement_source_i11"] == "nvidia_smi_l40_100ms"
    assert cc["judge_config_match"] is True
    assert cc["common_observation_pairs"] == 60
    assert cc["seed_and_hash_exact_matches"] == 60
    assert cc["seed_or_hash_mismatches"] == []

    tgc = doc["tokens_gpu_and_cost"]
    assert tgc["combined_e17_token_parity"]["total_live_attempts"] == 1060
    assert tgc["combined_e17_token_parity"]["exact_local_vs_server_matches"] == 1060
    assert tgc["combined_e17_token_parity"]["total_mismatches"] == 0
    assert tgc["e17_cycle_a_full"]["tokens"]["prompt_eval_count"] == 1_011_989
    assert tgc["e17_cycle_a_full"]["tokens"]["eval_count"] == 59_140
    assert tgc["e17_cycle_a_full"]["gpu_occupancy"]["coverage_label"] == "150/150"
    assert tgc["e17_cycle_a_full"]["gpu_occupancy"]["gpu_seconds"] == pytest.approx(2534.093487, abs=1e-3)
    assert tgc["e17_cycle_a_full"]["gpu_occupancy"]["cost_usd"] == pytest.approx(0.351957, abs=1e-5)
    assert tgc["e17_cycle_a_full"]["client_and_engine_durations_non_substitute"]["is_gpu_occupancy_substitute"] is False
    assert tgc["e17_cycle_b_full"]["tokens"]["prompt_eval_count"] == 9_978_794
    assert tgc["e17_cycle_b_full"]["tokens"]["eval_count"] == 617_812
    assert tgc["e17_cycle_b_full"]["gpu_occupancy"]["coverage_label"] == "910/910"
    assert tgc["e17_cycle_b_full"]["gpu_occupancy"]["gpu_seconds"] == pytest.approx(5609.821817, abs=1e-3)
    assert tgc["e17_cycle_b_full"]["gpu_occupancy"]["cost_usd"] == pytest.approx(0.779142, abs=1e-5)
    assert tgc["e17_cycle_b_full"]["client_and_engine_durations_non_substitute"]["is_gpu_occupancy_substitute"] is False

    # 4. Exact reconciled intersection metrics & #1 add_server_e2e
    fc = doc["comparable_intersection_metrics"]["format_comparison"]
    fw = fc["whole_leaf_exact_variant_set"]
    assert fw["fmt_json"]["numerator_a"] == 128 and fw["fmt_json"]["denominator_a"] == 135
    assert fw["fmt_json"]["numerator_b"] == 109 and fw["fmt_json"]["denominator_b"] == 132
    assert fw["fmt_schema"]["numerator_a"] == 128 and fw["fmt_schema"]["denominator_a"] == 135
    assert fw["fmt_schema"]["numerator_b"] == 108 and fw["fmt_schema"]["denominator_b"] == 132
    fa = fc["all_matched_observations"]
    assert fa["fmt_json"]["numerator_a"] == 141 and fa["fmt_json"]["denominator_a"] == 150
    assert fa["fmt_json"]["numerator_b"] == 123 and fa["fmt_json"]["denominator_b"] == 147
    assert fa["fmt_schema"]["numerator_b"] == 122 and fa["fmt_schema"]["denominator_b"] == 147

    im = doc["comparable_intersection_metrics"]["metrics"]
    assert im["insp-clarify"]["numerator_a"] == 4 and im["insp-clarify"]["numerator_b"] == 2
    assert im["orch-clarify-A"]["numerator_a"] == 2 and im["orch-clarify-A"]["numerator_b"] == 1
    assert im["orch-clarify-B"]["numerator_a"] == 3 and im["orch-clarify-B"]["numerator_b"] == 2
    assert im["judge-orch-question"]["numerator_a"] == 5 and im["judge-orch-question"]["numerator_b"] == 2
    assert im["judge-insp-question"]["numerator_a"] == 1 and im["judge-insp-question"]["numerator_b"] == 0
    assert im["e2e-expected-state"]["value_a"] is None and im["e2e-expected-state"]["value_b"] == 0.0

    add01 = tgc["e17_add_server_01_srv1c"]
    assert add01["candidate_a"]["gpu_seconds"] == pytest.approx(398.263807, abs=1e-2)
    assert add01["candidate_b"]["gpu_seconds"] == pytest.approx(70.302042, abs=1e-2)

    # 5. ADR 008 recommendation, rollback & README section integrity
    rec = doc["adr008_recommendation"]
    assert rec["preliminary_decision_status"] == "recommended_with_tradeoff"
    assert rec["strict_5_repeat_decision_status"] == "deferred"
    assert rec["recommended_model_tag"] == "stackhand-qwen38-27b:q8"
    assert rec["alternative_model_tag"] == "stackhand-qwen36-35b-a3b:q8-r38"
    assert rec["excluded_incompatible_model_tag"] == "stackhand-qwen36-35b-a3b:q8"
    assert rec["auto_rollback"] is False
    assert rec["run_order_sets_accepted_model"] is False
    assert rec["rollback_configuration"]["previous_accepted_build"] is None
    assert len(rec["section_82_next_experiments"]) >= 1

    assert "ADR 008" in md_text
    assert "stackhand-qwen38-27b:q8" in md_text
    assert "stackhand-qwen36-35b-a3b:q8-r38" in md_text
    assert "stackhand-qwen36-35b-a3b:q8" in md_text
    assert "94.8%" in md_text
    assert "§8.2" in md_text
    assert "runs/e17-qwen38-27b/" in md_text
    assert "runs/e17-qwen36-35b-a3b-r38/" in md_text
    assert "models/inference/stand_reports/i11_live_paths.json" in md_text

    assert readme_text.count(I11_README_MARKER) == 1
    assert readme_text.count(I12_README_MARKER) == 1
    assert "adr008_baseline_analysis.json" in readme_text
    assert "adr008_baseline_analysis.md" in readme_text


def test_e19_a10_partial_gpu_honesty_and_custom_output_writer(tmp_path: Path) -> None:
    """Partial GPU coverage enforces total_*=None with known_* populated, custom filenames/markers isolate README, and KT-4 catches drift."""
    prov_a = load_stand_provenance(STAND_REPORTS_DIR / "qwen38-27b.json")
    prov_b = load_stand_provenance(STAND_REPORTS_DIR / "qwen36-35b-a3b-r38.json")

    run_a = _build_synthetic_e17_run_dir(
        tmp_path,
        run_id="syn-e19-a10-27b",
        candidate_id="qwen38-27b",
        display_name="Qwen3.8-27B",
        model_tag="stackhand-qwen38-27b:q8",
        digest=prov_a.runtime_tag_digest or ("a" * 64),
        build_hash=prov_a.build_hash or ("b" * 64),
        gguf_sha256=prov_a.gguf_sha256 or ("c" * 64),
        modelfile_path="models/inference/qwen38-27b.Modelfile",
        modelfile_sha256=prov_a.modelfile_sha256 or ("d" * 64),
        include_web01_variant=False,
        include_extra_b_leaf_and_timeout=False,
        gpu_s_per_call=10.0,
        elapsed_s_per_call=12.0,
    )
    run_b = _build_synthetic_e17_run_dir(
        tmp_path,
        run_id="syn-e19-a10-35b",
        candidate_id="qwen36-35b-a3b-r38",
        display_name="Qwen3.6-35B-A3B (qwen3.8 renderer)",
        model_tag="stackhand-qwen36-35b-a3b:q8-r38",
        digest=prov_b.runtime_tag_digest or ("e" * 64),
        build_hash=prov_b.build_hash or ("f" * 64),
        gguf_sha256=prov_b.gguf_sha256 or ("1" * 64),
        modelfile_path="models/inference/qwen36-35b-a3b-r38.Modelfile",
        modelfile_sha256=prov_b.modelfile_sha256 or ("2" * 64),
        include_web01_variant=False,
        include_extra_b_leaf_and_timeout=False,
        gpu_s_per_call=2.5,
        elapsed_s_per_call=4.0,
    )

    # Strip gpu_time_ns from one attempt in run_a to test strict Invariant 6 partial GPU handling!
    obs_lines = [json.loads(line) for line in (run_a / "observations.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    removed = False
    for rec in obs_lines:
        for ev in rec.get("new_events") or ():
            if ev.get("kind") == "model.finished" and not removed:
                ev["payload"].pop("gpu_time_ns", None)
                ev["payload"].pop("gpu_ns", None)
                removed = True
                break
        if removed:
            break
    assert removed is True
    (run_a / "observations.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in obs_lines) + "\n",
        encoding="utf-8",
    )
    # Update run_a summary.json to mirror partial GPU coverage (total_cost_usd=None, measured_gpu_seconds reduced by 10s)
    sum_a = json.loads((run_a / "summary.json").read_text(encoding="utf-8"))
    gpu_sum = sum_a["cost_and_latency"]["cycle"]["gpu"]
    gpu_sum["measured_gpu_seconds"] = float(gpu_sum["measured_gpu_seconds"]) - 10.0
    gpu_sum["measured_gpu_hours"] = gpu_sum["measured_gpu_seconds"] / 3600.0
    gpu_sum["measured_cost_usd"] = gpu_sum["measured_gpu_seconds"] * 0.50 / 3600.0
    gpu_sum["total_cost_usd"] = None
    (run_a / "summary.json").write_text(json.dumps(sum_a, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Build a deliberately drifted KT-4 file to prove kt4-budgets cross-audit catches mismatches!
    bad_kt4 = tmp_path / "bad-kt4.json"
    bad_kt4.write_text(
        json.dumps(
            {
                "schema_version": "kt4-role-budgets-v1",
                "pilot_data_required": False,
                "total_measurements": 9999,
                "by_role": {},
                "measurements": [],
            }
        ),
        encoding="utf-8",
    )

    drifted = build_i12_adr008_analysis(
        run_a,
        run_b,
        i11_report_path=STAND_REPORTS_DIR / "i11_live_paths.json",
        stand_reports_dir=STAND_REPORTS_DIR,
        kt4_budgets_path=bad_kt4,
        phase_label="I-8",
        cycle_label="E19-A10",
    )
    assert drifted["reconciliation_audit"]["audit_passed"] is False
    assert drifted["reconciliation_audit"]["unexplained_discrepancy_count"] > 0

    clean = build_i12_adr008_analysis(
        run_a,
        run_b,
        i11_report_path=STAND_REPORTS_DIR / "i11_live_paths.json",
        stand_reports_dir=STAND_REPORTS_DIR,
        phase_label="I-8",
        cycle_label="E19-A10",
    )
    assert clean["reconciliation_audit"]["audit_passed"] is True
    gpu_a = clean["tokens_gpu_and_cost"]["e17_cycle_a_full"]["gpu_occupancy"]
    assert gpu_a["coverage_complete"] is False
    assert gpu_a["missing_count"] == 1
    assert gpu_a["total_gpu_seconds"] is None
    assert gpu_a["total_cost_usd"] is None
    assert gpu_a["known_gpu_seconds"] > 0.0
    assert gpu_a["known_cost_usd"] == pytest.approx(gpu_a["known_gpu_seconds"] * 0.50 / 3600.0, abs=1e-6)
    assert len(gpu_a["missing_gpu_attempts"]) == 1

    # Custom output filenames + custom README marker preserve prior I12_README_MARKER untouched!
    out_dir = tmp_path / "custom_reports"
    out_dir.mkdir(parents=True)
    prior_readme = f"{I12_README_MARKER}\n\nPrior e17 section stays verbatim.\n\n<!-- I12_ADR008_SECTION_END -->\n"
    (out_dir / "README.md").write_text(prior_readme, encoding="utf-8")

    j_path, m_path, r_path = write_i12_adr008_artifacts(
        clean,
        out_dir,
        forbidden_public_ips=("93.184.216.34", "93.184.216.35"),
        json_filename=E19_A10_ADR008_JSON_FILENAME,
        md_filename=E19_A10_ADR008_MD_FILENAME,
        readme_marker=I12_E19_A10_README_MARKER,
    )
    assert j_path.name == E19_A10_ADR008_JSON_FILENAME and j_path.is_file()
    assert m_path.name == E19_A10_ADR008_MD_FILENAME and m_path.is_file()
    assert r_path is not None and r_path.is_file()
    r_txt = r_path.read_text(encoding="utf-8")
    assert "Prior e17 section stays verbatim." in r_txt
    assert r_txt.count(I12_README_MARKER) == 1
    assert r_txt.count(I12_E19_A10_README_MARKER) == 1


def test_e19_a10_321_multirepeat_and_extra_r2_stability(tmp_path: Path) -> None:
    """Offline synthetic unit test for closed 3/2/1 (R1+R2+R3), unplanned extra R2 split, 35B R1-only note, Stand I cleanup, and IP sanitization."""
    prov_a = load_stand_provenance(STAND_REPORTS_DIR / "qwen38-27b.json")
    prov_b = load_stand_provenance(STAND_REPORTS_DIR / "qwen36-35b-a3b-r38.json")

    run_a = _build_synthetic_e17_run_dir(
        tmp_path,
        run_id="syn-321-27b",
        candidate_id="qwen38-27b",
        display_name="Qwen3.8-27B",
        model_tag="stackhand-qwen38-27b:q8",
        digest=prov_a.runtime_tag_digest or ("a" * 64),
        build_hash=prov_a.build_hash or ("b" * 64),
        gguf_sha256=prov_a.gguf_sha256 or ("c" * 64),
        modelfile_path="models/inference/qwen38-27b.Modelfile",
        modelfile_sha256=prov_a.modelfile_sha256 or ("d" * 64),
        include_web01_variant=False,
        include_extra_b_leaf_and_timeout=False,
        gpu_s_per_call=10.0,
        elapsed_s_per_call=12.0,
    )
    run_b = _build_synthetic_e17_run_dir(
        tmp_path,
        run_id="syn-321-35b",
        candidate_id="qwen36-35b-a3b-r38",
        display_name="Qwen3.6-35B-A3B (qwen3.8 renderer)",
        model_tag="stackhand-qwen36-35b-a3b:q8-r38",
        digest=prov_b.runtime_tag_digest or ("e" * 64),
        build_hash=prov_b.build_hash or ("f" * 64),
        gguf_sha256=prov_b.gguf_sha256 or ("1" * 64),
        modelfile_path="models/inference/qwen36-35b-a3b-r38.Modelfile",
        modelfile_sha256=prov_b.modelfile_sha256 or ("2" * 64),
        include_web01_variant=False,
        include_extra_b_leaf_and_timeout=False,
        gpu_s_per_call=2.5,
        elapsed_s_per_call=4.0,
    )

    def _clone_obs(src: dict[str, Any], *, repeat: int, sess_suffix: str, test_id: str | None = None, variant: str | None = None, stage: str | None = None, kind: str | None = None, chain_status: str | None = None, metric_status: str | None = None) -> dict[str, Any]:
        rec = copy.deepcopy(src)
        rec["repeat"] = repeat
        rec["session_id"] = f"{src['session_id']}-{sess_suffix}"
        if test_id is not None:
            rec["test_id"] = test_id
        if variant is not None:
            rec["variant"] = variant
        if stage is not None:
            rec["stage"] = stage
        if kind is not None:
            rec["kind"] = kind
        if chain_status is not None:
            rec["chain_outcome"] = {
                "chain_id": rec["test_id"],
                "variant": rec["variant"],
                "status": chain_status,
                "passed_turns": 2 if chain_status == "pass" else 1,
                "total_turns": 2,
                "first_divergence": None if chain_status == "pass" else "turn_2:judge_fail:judge-orch-report",
            }
        for ev in rec.get("new_events") or ():
            ev["event_id"] = f"{ev['event_id']}-{sess_suffix}"
            ev["scope_id"] = rec["session_id"]
            ev["model_call_id"] = f"{ev['model_call_id']}-{sess_suffix}"
        for mo in rec.get("metric_observations") or ():
            mo["repeat"] = repeat
            if test_id is not None:
                mo["test_id"] = test_id
            if variant is not None:
                mo["variant"] = variant
            if metric_status is not None:
                mo["status"] = metric_status
        return rec

    obs_a_r1 = [json.loads(line) for line in (run_a / "observations.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    obs_b_r1 = [json.loads(line) for line in (run_b / "observations.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]

    # Add a common R1 chain unit + a common R1 add_server_e2e extra-R2 candidate unit to BOTH runs (total 6 R1 units per run).
    extra_id = "init/e2e/1c-site/02-confirm-record-probes"
    chain_id = "main/chain/01-two-turn"
    obs_a_r1.append(_clone_obs(obs_a_r1[0], repeat=1, sess_suffix="extra-r1", test_id=extra_id, variant="default", stage="add_server_e2e", kind="e2e", metric_status="pass"))
    obs_b_r1.append(_clone_obs(obs_b_r1[0], repeat=1, sess_suffix="extra-r1", test_id=extra_id, variant="default", stage="add_server_e2e", kind="e2e", metric_status="fail"))
    obs_a_r1.append(_clone_obs(obs_a_r1[2], repeat=1, sess_suffix="chain-r1", test_id=chain_id, variant="default", stage="chains", kind="chain", chain_status="pass", metric_status="pass"))
    obs_b_r1.append(_clone_obs(obs_b_r1[2], repeat=1, sess_suffix="chain-r1", test_id=chain_id, variant="default", stage="chains", kind="chain", chain_status="fail", metric_status="fail"))

    # Candidate A R2: 3 planned units (obs_a_r1[1] node_isolate 2x, obs_a_r1[2] node_isolate 3x, obs_a_r1[5] chain 3x) + 1 unplanned extra R2 (extra_id)
    obs_a_r2 = [
        _clone_obs(obs_a_r1[1], repeat=2, sess_suffix="r2-n1", metric_status="pass"),
        _clone_obs(obs_a_r1[2], repeat=2, sess_suffix="r2-n2", metric_status="fail"),
        _clone_obs(obs_a_r1[5], repeat=2, sess_suffix="r2-ch", chain_status="pass", metric_status="pass"),
        _clone_obs(obs_a_r1[4], repeat=2, sess_suffix="r2-extra", metric_status="pass"),
    ]
    # Candidate A R3: 2 units (obs_a_r1[2] node_isolate 3x, obs_a_r1[5] chain 3x)
    obs_a_r3 = [
        _clone_obs(obs_a_r1[2], repeat=3, sess_suffix="r3-n2", metric_status="pass"),
        _clone_obs(obs_a_r1[5], repeat=3, sess_suffix="r3-ch", chain_status="fail", metric_status="fail"),
    ]
    obs_a_all = obs_a_r1 + obs_a_r2 + obs_a_r3

    for rdir, obs_list, plan_units in ((run_a, obs_a_all, 6), (run_b, obs_b_r1, 6)):
        (rdir / "observations.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in obs_list) + "\n",
            encoding="utf-8",
        )
        man = json.loads((rdir / "manifest.json").read_text(encoding="utf-8"))
        man["coverage_detail"] = {
            "planned_repeats": 5,
            "executed_repeats": sorted({int(r["repeat"]) for r in obs_list}),
            "planned_units_per_repeat": plan_units,
            "planned_units_total": plan_units * 5,
            "completed_units": len(obs_list),
            "pending_judge_units": 0,
            "coverage_status": "partial",
        }
        man["selection"] = {
            "selected_leaves": [
                {"test_id": "init/e2e/1c-site/01-no-question", "test_hash": obs_a_r1[0]["test_hash"], "applicable_variants": ["srv-1c"]},
                {"test_id": "init/node-isolate/inspector/clarify/01-path-not-found", "test_hash": obs_a_r1[1]["test_hash"], "applicable_variants": ["default"]},
                {"test_id": "main/node-isolate/orchestrator/clarify/02-a-what-with-server", "test_hash": obs_a_r1[2]["test_hash"], "applicable_variants": ["default"]},
                {"test_id": "main/node-isolate/local/handle-choice/01-disk-usage", "test_hash": obs_a_r1[3]["test_hash"], "applicable_variants": ["default"]},
                {"test_id": extra_id, "test_hash": obs_a_r1[4]["test_hash"], "applicable_variants": ["default"]},
                {"test_id": chain_id, "test_hash": obs_a_r1[5]["test_hash"], "applicable_variants": ["default"]},
            ]
        }
        (rdir / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        # Rebuild matching summary.json using Group E's exact schema so reconciliation passes cleanly.
        all_evs = [ev for rec in obs_list for ev in rec["new_events"]]
        acc = summarize_model_calls(all_evs)
        gpu_rep = compute_gpu_cost(all_evs, hourly_rate_usd=0.50)
        lat_rep = compute_baseline_latency(all_evs)
        cf = acc.candidate_format
        recomp = baseline_mod._recompute_single_cycle_metrics(obs_list)
        sdoc = json.loads((rdir / "summary.json").read_text(encoding="utf-8"))
        sdoc["primary_metrics"] = {
            k: {
                "numerator": v["numerator"],
                "denominator": v["denominator"],
                "incomplete": v["incomplete"],
                "value": v["value"],
            }
            for k, v in recomp.items()
            if k not in ("e2e", "e2e-expected-state")
        }
        sdoc["e2e_metrics"] = {
            k: {
                "numerator": v["numerator"],
                "denominator": v["denominator"],
                "incomplete": v["incomplete"],
                "value": v["value"],
            }
            for k, v in recomp.items()
            if k in ("e2e", "e2e-expected-state")
        }
        chain_items = [
            {**rec["chain_outcome"], "repeat": rec["repeat"]}
            for rec in obs_list
            if isinstance(rec.get("chain_outcome"), Mapping)
        ]
        sdoc["chains"] = {
            "total": len(chain_items),
            "passed": sum(1 for c in chain_items if c.get("status") == "pass"),
            "failed": sum(1 for c in chain_items if c.get("status") == "fail"),
            "incomplete": sum(1 for c in chain_items if c.get("status") == "incomplete"),
            "chains": chain_items,
        }
        sdoc["format_metrics"]["fmt-json"] = {
            "numerator": cf.fmt_json_numerator,
            "denominator": cf.denominator,
            "confirmed_numerator": cf.fmt_json_numerator,
            "confirmed_denominator": cf.denominator,
            "evaluated": cf.evaluated,
            "incomplete": 0,
            "value": cf.fmt_json_value,
            "gaps": [],
            "reason": None,
        }
        sdoc["format_metrics"]["fmt-schema"] = {
            "numerator": cf.fmt_schema_numerator,
            "denominator": cf.denominator,
            "confirmed_numerator": cf.fmt_schema_numerator,
            "confirmed_denominator": cf.denominator,
            "evaluated": cf.evaluated,
            "incomplete": 0,
            "value": cf.fmt_schema_value,
            "gaps": [],
            "reason": None,
        }
        sdoc["cost_and_latency"]["cycle"] = {
            "logical_requests": acc.logical_turns,
            "physical_sends": acc.physical_sends,
            "tokens": {
                "confirmed_input_tokens": acc.token_usage.known_prompt_eval_tokens,
                "confirmed_output_tokens": acc.token_usage.known_eval_tokens,
            },
            "gpu": {
                "measured_gpu_seconds": gpu_rep.known_gpu_seconds,
                "total_cost_usd": gpu_rep.total_cost_usd,
            },
            "duration": {
                "confirmed_client_elapsed_s": sum(lat_rep.model_attempts.values_s),
                "diagnostic_engine_total_duration_s": gpu_rep.engine_durations.known_engine_total_seconds,
            },
        }
        sdoc["cost_and_latency"]["latency"]["model_physical_attempts"] = {
            "sample_size": lat_rep.model_attempts.sample_size,
            "min_s": lat_rep.model_attempts.min_s,
            "p50_s": lat_rep.model_attempts.p50_s,
            "p95_s": lat_rep.model_attempts.p95_s,
            "max_s": lat_rep.model_attempts.max_s,
        }
        (rdir / "summary.json").write_text(json.dumps(sdoc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    cleanup_path = tmp_path / "stand-cleanup-audit.json"
    cleanup_path.write_text(
        json.dumps(
            {
                "cleanup_phase": "stand_i_cleanup_post_syn_321",
                "stand_hosts": {
                    "phase": "stand_i_cleanup",
                    "hosts": {
                        name: {"stand_ip": f"10.0.1.{idx}", "ok": True, "exit_status": 0}
                        for idx, name in enumerate(("gw-01", "web-01", "srv-1c", "acc-01", "cafe-05"), start=1)
                    },
                },
                "clean_probe_untouched_check": {
                    "exit_status": 0,
                    "lines": ["telegraf=inactive", "inactive", "log=absent", "etc=absent"],
                },
            }
        ),
        encoding="utf-8",
    )

    analysis = build_i12_adr008_analysis(
        run_a,
        run_b,
        i11_report_path=STAND_REPORTS_DIR / "i11_live_paths.json",
        stand_reports_dir=STAND_REPORTS_DIR,
        stand_cleanup_audit_path=cleanup_path,
        phase_label="I-9",
        cycle_label="E19-A10",
    )

    assert analysis["reconciliation_audit"]["audit_passed"] is True
    assert analysis["reconciliation_audit"]["unexplained_discrepancy_count"] == 0

    rep = analysis["coverage_and_incompleteness"]["repeat_scheme_summary"]
    assert rep["scheme"] == "3/2/1"
    assert rep["closed_under_scheme"] is True
    assert rep["candidate_a"]["r1_count"] == 6
    assert rep["candidate_a"]["r2_total_count"] == 4
    assert rep["candidate_a"]["r2_planned_count"] == 3
    assert rep["candidate_a"]["r2_unplanned_extra_count"] == 1
    assert rep["candidate_a"]["r2_unplanned_extra_units"] == [f"{extra_id}[default]"]
    assert rep["candidate_a"]["r3_count"] == 2
    assert rep["candidate_a"]["planned_scheme_total"] == 11
    assert rep["candidate_a"]["completed_planned_total"] == 11
    assert rep["candidate_a"]["total_append_only"] == 12
    assert rep["candidate_a"]["pending_judge_units"] == 0
    assert rep["candidate_b"]["r1_count"] == 6
    assert rep["candidate_b"]["r2_total_count"] == 0
    assert rep["candidate_b"]["r3_count"] == 0
    assert "R2/R3" in rep["candidate_b"]["note"]

    r2 = analysis["r2_leader_stability"]
    assert r2["completed_r2_units"] == 4
    assert r2["completed_r2_planned_units"] == 3
    assert r2["unplanned_extra_r2_count"] == 1
    assert r2["resource_bundle_planned"]["observation_count"] == 3
    assert r2["resource_bundle_extra"]["observation_count"] == 1
    assert r2["rollups_r1_on_planned_r2_units"]["rb_primary_and_diagnostic"]["numerator"] == 3
    assert r2["rollups_r1_on_planned_r2_units"]["rb_primary_and_diagnostic"]["denominator"] == 3
    assert r2["rollups_r2_planned"]["rb_primary_and_diagnostic"]["numerator"] == 2
    assert r2["rollups_r2_planned"]["rb_primary_and_diagnostic"]["denominator"] == 3

    r3 = analysis["r3_leader_stability"]
    assert r3 is not None
    assert r3["completed_r3_units"] == 2
    assert r3["planned_r3_units"] == 2
    assert r3["chains_by_repeat"]["r1"] == {"total": 1, "passed": 1, "failed": 0, "incomplete": 0}
    assert r3["chains_by_repeat"]["r2"] == {"total": 1, "passed": 1, "failed": 0, "incomplete": 0}
    assert r3["chains_by_repeat"]["r3"] == {"total": 1, "passed": 0, "failed": 1, "incomplete": 0}
    assert r3["chains_by_repeat"]["total"] == {"total": 3, "passed": 2, "failed": 1, "incomplete": 0}

    assert analysis["latency_summary"]["e17"]["candidate_a_r3_attempts"]["sample_size"] == 2
    assert analysis["coverage_and_incompleteness"]["stand_cleanup_audit"]["hosts_ok"] == 5
    assert analysis["coverage_and_incompleteness"]["stand_cleanup_audit"]["all_hosts_clean"] is True
    assert analysis["coverage_and_incompleteness"]["stand_cleanup_audit"]["clean_probe_untouched"] is True
    assert analysis["adr008_recommendation"]["final_adr008_status"] == "closed_3_2_1_pending_author_signoff"
    assert analysis["adr008_recommendation"]["author_decision_ownership"] == "pending_authors"

    md_text = render_i12_adr008_markdown(analysis)
    readme_blk = render_i12_readme_section(
        analysis,
        json_filename=E19_A10_ADR008_JSON_FILENAME,
        md_filename=E19_A10_ADR008_MD_FILENAME,
        readme_marker=I12_E19_A10_README_MARKER,
    )
    assert "3/2/1" in md_text
    assert extra_id in md_text
    assert "5/5" in md_text
    assert "3220" not in readme_blk
    assert "18" in readme_blk  # 12 obs A + 6 obs B = 18 live sends

    # Sanitizer passes clean output and rejects synthetic global IP 93.184.216.34!
    assert_adr008_artifact_clean(analysis, context="syn_321_json")
    assert_adr008_artifact_clean(md_text, context="syn_321_md")
    assert_adr008_artifact_clean(readme_blk, context="syn_321_readme")
    with pytest.raises(ValueError):
        assert_adr008_artifact_clean({"leaked_gpu": "http://93.184.216.34:11434"}, context="syn_ip_leak")


def test_persisted_i12_e19_a10_adr008_artifacts_reconciled_and_sanitized() -> None:
    """Phase I-9: Validate persisted closed 3/2/1 (490 obs) adr008_e19_a10_analysis.{json,md}, README isolation & intact prior e17 reports."""
    json_path = STAND_REPORTS_DIR / E19_A10_ADR008_JSON_FILENAME
    md_path = STAND_REPORTS_DIR / E19_A10_ADR008_MD_FILENAME
    prior_e17_json = STAND_REPORTS_DIR / DEFAULT_ADR008_JSON_FILENAME
    prior_e17_md = STAND_REPORTS_DIR / DEFAULT_ADR008_MD_FILENAME
    readme_path = STAND_REPORTS_DIR / "README.md"

    assert json_path.is_file(), f"Missing persisted E19-A10 I12 JSON: {json_path}"
    assert md_path.is_file(), f"Missing persisted E19-A10 I12 Markdown: {md_path}"
    assert prior_e17_json.is_file(), "Prior e17 adr008_baseline_analysis.json must remain intact"
    assert prior_e17_md.is_file(), "Prior e17 adr008_baseline_analysis.md must remain intact"
    for prior_name in (
        "qwen38-27b.json",
        "qwen36-35b-a3b.json",
        "qwen36-35b-a3b-r38.json",
        "stand_verification_report.json",
        "i11_live_paths.json",
    ):
        assert (STAND_REPORTS_DIR / prior_name).is_file(), f"Earlier stand report missing: {prior_name}"

    topo = load_topology_coordinates(REPO_ROOT)
    forbidden_ips = tuple(sorted(set(topo["forbidden_public_ips"])))

    doc = json.loads(json_path.read_text(encoding="utf-8"))
    md_text = md_path.read_text(encoding="utf-8")
    readme_text = readme_path.read_text(encoding="utf-8")

    # 1. Zero secrets, zero SSH keys, zero global/public IPs (checked via built-in is_global + topology IPs), zero /Users/ paths
    assert_adr008_artifact_clean(doc, forbidden_public_ips=forbidden_ips, context="persisted_e19_a10_json")
    assert_adr008_artifact_clean(md_text, forbidden_public_ips=forbidden_ips, context="persisted_e19_a10_md")
    assert_adr008_artifact_clean(readme_text, forbidden_public_ips=forbidden_ips, context="persisted_stand_readme")

    # 2. Metadata, authorship & full cross-audit (summary.json x2 + adr008-evidence.json + kt4-budgets.json)
    meta = doc["metadata"]
    assert meta["phase"] == "I-9"
    assert meta["cycle_label"] == "E19-A10"
    assert meta["task_id"] == "I12"
    assert meta["author_interface"] == "группа I"
    assert meta["coauthor_slot"] == "группа E"
    assert meta["run_order_sets_accepted_model"] is False
    assert meta["auto_rollback"] is False
    assert meta["pricing"]["gpu_hourly_rate_usd"] == 0.50

    audit = doc["reconciliation_audit"]
    assert audit["audit_passed"] is True
    assert audit["unexplained_discrepancy_count"] == 0
    assert audit["unexplained_discrepancies"] == []
    assert audit["total_checks"] == 739
    assert audit["matched_checks"] == 739
    assert audit["adr008_evidence_audit"]["provided"] is True
    assert audit["adr008_evidence_audit"]["checks"] == 401
    assert audit["adr008_evidence_audit"]["matched"] == 401
    assert audit["kt4_budgets_audit"]["provided"] is True
    assert audit["kt4_budgets_audit"]["checks"] == 56
    assert audit["kt4_budgets_audit"]["matched"] == 56

    # 3. Single-digest & series integrity, A-10 prompt hashes, 5-part codex-cli judge & 215/215 seed parity
    prov = doc["series_integrity_and_provenance"]
    assert prov["candidate_a"]["runtime_tag_digest"] == "fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b"
    assert prov["candidate_b"]["runtime_tag_digest"] == "80ca873daa26fa4f20c6d93dfe39a5211de5ae52c4f0038a4045aa52ffa7e516"
    assert prov["candidate_a"]["integrity_violations_count"] == 0
    assert prov["candidate_b"]["integrity_violations_count"] == 0

    cc = prov["cross_cycle_checks"]
    assert cc["both_series_valid"] is True
    assert cc["ollama_version_match"] is True
    assert cc["generation_parameters_match"] is True
    assert cc["e17_role_prompt_hashes_match"] is True
    assert cc["e17_role_prompt_hashes"] == {
        "curator": "718e267def088d10d816f25eb5ee87b1d758b42e02793a19f92228a4f5d3a2ad",
        "inspector": "4ee64686108b27e0de5bd9f2a82b3b56716a1dd3316779fd9928dcc7c6a838ac",
        "local_agent": "78be1f2cbc850874953743f216aec583aac73981c33c707a4ad8964ffab61f53",
        "orchestrator": "e47c4ff077899d83d612f64cdedbd07500a36e07c9d6dac4bbd69b7f9e12dd77",
    }
    assert cc["gpu_source_uniform"] is True
    assert cc["gpu_measurement_source_e17_a"] == "nvidia_smi_l40_100ms"
    assert cc["gpu_measurement_source_e17_b"] == "nvidia_smi_l40_100ms"
    assert cc["judge_config_match"] is True
    assert cc["judge_config"]["manifest_rubric_hashes_count"] == 12
    assert cc["judge_config"]["manifest_rubric_hashes_match"] is True
    assert cc["common_observation_pairs"] == 215
    assert cc["seed_and_hash_exact_matches"] == 215
    assert cc["seed_or_hash_mismatches"] == []

    # 4. Closed 3/2/1 repeat scheme (489/489 planned + 1 extra R2 = 490 append-only; 35B R1-only) & Stand I cleanup
    cov = doc["coverage_and_incompleteness"]
    rep = cov["repeat_scheme_summary"]
    assert rep["scheme"] == "3/2/1"
    assert rep["closed_under_scheme"] is True
    assert rep["candidate_a"]["r1_count"] == 215
    assert rep["candidate_a"]["r2_total_count"] == 200
    assert rep["candidate_a"]["r2_planned_count"] == 199
    assert rep["candidate_a"]["r2_unplanned_extra_count"] == 1
    assert rep["candidate_a"]["r2_unplanned_extra_units"] == ["init/e2e/1c-site/02-confirm-record-probes[default]"]
    assert rep["candidate_a"]["r3_count"] == 75
    assert rep["candidate_a"]["planned_scheme_total"] == 489
    assert rep["candidate_a"]["completed_planned_total"] == 489
    assert rep["candidate_a"]["total_append_only"] == 490
    assert rep["candidate_a"]["pending_judge_units"] == 0
    assert rep["candidate_a"]["tier_counts"] == {
        "3x_units": 75,
        "2x_units": 124,
        "1x_units_planned": 16,
        "1x_units_actual_r1_only": 15,
        "1x_units_with_unplanned_extra_r2": 1,
    }
    assert rep["candidate_b"]["r1_count"] == 215
    assert rep["candidate_b"]["r2_total_count"] == 0
    assert rep["candidate_b"]["r3_count"] == 0
    assert rep["candidate_b"]["total_append_only"] == 215
    assert rep["candidate_b"]["pending_judge_units"] == 0

    cleanup = cov["stand_cleanup_audit"]
    assert cleanup["provided"] is True
    assert cleanup["hosts_total"] == 5
    assert cleanup["hosts_ok"] == 5
    assert cleanup["all_hosts_clean"] is True
    assert cleanup["clean_probe_untouched"] is True

    # 5. Live token parity (3,220 sends / 3,216 ok) & KT-4 role budgets reconciliation
    tgc = doc["tokens_gpu_and_cost"]
    tp = tgc["combined_e17_token_parity"]
    assert tp["total_live_attempts"] == 3220
    assert tp["ok_attempts_with_server_tokens"] == 3216
    assert tp["non_ok_attempts_without_server_tokens"] == 4
    assert tp["exact_local_vs_server_matches"] == 3216
    assert tp["total_mismatches"] == 0

    assert tgc["r1_paired_a"]["tokens"]["prompt_eval_count"] == 9_909_254
    assert tgc["r1_paired_a"]["tokens"]["local_input_tokens"] == 9_932_782
    assert tgc["r1_paired_a"]["tokens"]["eval_count"] == 371_679
    assert tgc["r2_leader_a"]["tokens"]["prompt_eval_count"] == 6_268_390
    assert tgc["r2_leader_a"]["tokens"]["local_input_tokens"] == 6_271_764
    assert tgc["r2_leader_a"]["tokens"]["eval_count"] == 299_232
    assert tgc["r2_leader_a_planned"]["tokens"]["prompt_eval_count"] == 5_805_973
    assert tgc["r2_leader_a_extra"]["tokens"]["prompt_eval_count"] == 462_417
    assert tgc["r3_leader_a"]["tokens"]["prompt_eval_count"] == 4_975_009
    assert tgc["r3_leader_a"]["tokens"]["local_input_tokens"] == 4_975_009
    assert tgc["r3_leader_a"]["tokens"]["eval_count"] == 199_857
    assert tgc["e17_cycle_a_full"]["tokens"]["prompt_eval_count"] == 21_152_653
    assert tgc["e17_cycle_a_full"]["tokens"]["local_input_tokens"] == 21_179_555
    assert tgc["e17_cycle_a_full"]["tokens"]["eval_count"] == 870_768
    assert tgc["e17_cycle_b_full"]["tokens"]["prompt_eval_count"] == 9_917_487
    assert tgc["e17_cycle_b_full"]["tokens"]["eval_count"] == 539_947

    kt4 = doc["kt4_role_budgets"]
    assert kt4["total_measurements"] == 3220
    assert kt4["by_role"]["orchestrator"]["total_calls"] == 537
    assert kt4["by_role"]["local_agent"]["total_calls"] == 862
    assert kt4["by_role"]["inspector"]["total_calls"] == 1601
    assert kt4["by_role"]["curator"]["total_calls"] == 220

    # 6. Invariant 6 GPU honesty (partial 2,222/2,224 on 27B -> total_*=None, known_* exact; 100% on R2, R3 & 35B R1)
    gpu_a_full = tgc["e17_cycle_a_full"]["gpu_occupancy"]
    assert gpu_a_full["coverage_label"] == "2222/2224"
    assert gpu_a_full["missing_count"] == 2
    assert gpu_a_full["coverage_complete"] is False
    assert gpu_a_full["total_gpu_seconds"] is None
    assert gpu_a_full["total_gpu_hours"] is None
    assert gpu_a_full["total_cost_usd"] is None
    assert gpu_a_full["known_gpu_seconds"] == pytest.approx(45050.989223, abs=1e-3)
    assert gpu_a_full["known_gpu_hours"] == pytest.approx(12.514163673, abs=1e-6)
    assert gpu_a_full["known_cost_usd"] == pytest.approx(6.257082, abs=1e-5)
    assert tgc["e17_cycle_a_full"]["client_and_engine_durations_non_substitute"]["is_gpu_occupancy_substitute"] is False

    gpu_a_r1 = tgc["r1_paired_a"]["gpu_occupancy"]
    assert gpu_a_r1["coverage_label"] == "986/988"
    assert gpu_a_r1["coverage_complete"] is False
    assert gpu_a_r1["total_cost_usd"] is None
    assert gpu_a_r1["known_gpu_seconds"] == pytest.approx(20150.820252, abs=1e-3)
    assert gpu_a_r1["known_cost_usd"] == pytest.approx(2.798725, abs=1e-5)

    gpu_a_r2 = tgc["r2_leader_a"]["gpu_occupancy"]
    assert gpu_a_r2["coverage_label"] == "734/734"
    assert gpu_a_r2["coverage_complete"] is True
    assert gpu_a_r2["total_gpu_seconds"] == pytest.approx(14779.369726, abs=1e-3)
    assert gpu_a_r2["total_cost_usd"] == pytest.approx(2.052690, abs=1e-5)
    assert tgc["r2_leader_a_planned"]["gpu_occupancy"]["coverage_label"] == "700/700"
    assert tgc["r2_leader_a_planned"]["gpu_occupancy"]["total_gpu_seconds"] == pytest.approx(14022.246146, abs=1e-3)
    assert tgc["r2_leader_a_extra"]["gpu_occupancy"]["coverage_label"] == "34/34"
    assert tgc["r2_leader_a_extra"]["gpu_occupancy"]["total_gpu_seconds"] == pytest.approx(757.123580, abs=1e-3)

    gpu_a_r3 = tgc["r3_leader_a"]["gpu_occupancy"]
    assert gpu_a_r3["coverage_label"] == "502/502"
    assert gpu_a_r3["coverage_complete"] is True
    assert gpu_a_r3["total_gpu_seconds"] == pytest.approx(10120.799244, abs=1e-3)
    assert gpu_a_r3["total_cost_usd"] == pytest.approx(1.405667, abs=1e-5)
    assert tgc["r3_leader_a"]["client_and_engine_durations_non_substitute"]["is_gpu_occupancy_substitute"] is False

    gpu_b_r1 = tgc["e17_cycle_b_full"]["gpu_occupancy"]
    assert gpu_b_r1["coverage_label"] == "996/996"
    assert gpu_b_r1["coverage_complete"] is True
    assert gpu_b_r1["total_gpu_seconds"] == pytest.approx(5173.803726, abs=1e-3)
    assert gpu_b_r1["total_cost_usd"] == pytest.approx(0.718584, abs=1e-5)
    assert tgc["e17_cycle_b_full"]["client_and_engine_durations_non_substitute"]["is_gpu_occupancy_substitute"] is False
    assert tgc["r1_known_gpu_speedup_ratio_a_over_b"] == pytest.approx(3.89, abs=0.01)

    # 7. Exact paired R1 (215/215) + R2 (200 = 199 + 1) + R3 (75) quality, format, stability & chains
    r1 = doc["r1_paired_analysis"]
    assert r1["is_full_r1_pair"] is True
    assert r1["r1_observations_a"] == 215
    assert r1["r1_observations_b"] == 215
    assert r1["candidate_a"]["rollups"]["rb_primary_and_diagnostic"]["numerator"] == 86
    assert r1["candidate_b"]["rollups"]["rb_primary_and_diagnostic"]["numerator"] == 84
    assert r1["candidate_a"]["rollups"]["judge"]["numerator"] == 23
    assert r1["candidate_b"]["rollups"]["judge"]["numerator"] == 14
    assert r1["candidate_a"]["chains"]["passed"] == 3 and r1["candidate_a"]["chains"]["total"] == 8
    assert r1["candidate_b"]["chains"]["passed"] == 0 and r1["candidate_b"]["chains"]["total"] == 8

    im = doc["comparable_intersection_metrics"]["metrics"]
    assert im["e2e"]["numerator_a"] == 6 and im["e2e"]["denominator_a"] == 36
    assert im["e2e"]["numerator_b"] == 4 and im["e2e"]["denominator_b"] == 36
    assert im["orch-agent-choice"]["numerator_a"] == 11 and im["orch-agent-choice"]["numerator_b"] == 13
    assert im["judge-local-answer"]["numerator_a"] == 3 and im["judge-local-answer"]["numerator_b"] == 2

    fw = doc["comparable_intersection_metrics"]["format_comparison"]["whole_leaf_exact_variant_set"]
    assert fw["fmt_json"]["numerator_a"] == 924 and fw["fmt_json"]["denominator_a"] == 985
    assert fw["fmt_json"]["numerator_b"] == 937 and fw["fmt_json"]["denominator_b"] == 996
    assert fw["fmt_schema"]["numerator_a"] == 924 and fw["fmt_schema"]["denominator_a"] == 985
    assert fw["fmt_schema"]["numerator_b"] == 930 and fw["fmt_schema"]["denominator_b"] == 996

    fa_conf = doc["full_portion_metrics"]["candidate_a"]["format_confirmed"]
    assert fa_conf["denominator"] == 2220
    assert fa_conf["fmt_json"]["numerator"] == 2070
    assert fa_conf["fmt_schema"]["numerator"] == 2066

    r2 = doc["r2_leader_stability"]
    assert r2["completed_r2_units"] == 200
    assert r2["completed_r2_planned_units"] == 199
    assert r2["unplanned_extra_r2_count"] == 1
    assert r2["unplanned_extra_r2_units"] == ["init/e2e/1c-site/02-confirm-record-probes[default]"]
    assert r2["remaining_r2_units"] == 0
    assert r2["rollups_r2"]["rb_primary_and_diagnostic"]["numerator"] == 85
    assert r2["rollups_r2"]["judge"]["numerator"] == 22 and r2["rollups_r2"]["judge"]["denominator"] == 102
    assert r2["rollups_r2"]["e2e"]["numerator"] == 7 and r2["rollups_r2"]["e2e"]["denominator"] == 29
    assert r2["rollups_r2_planned"]["e2e"]["numerator"] == 6 and r2["rollups_r2_planned"]["e2e"]["denominator"] == 28
    assert r2["chains_r2"]["passed"] == 4 and r2["chains_r2"]["total"] == 8

    r3 = doc["r3_leader_stability"]
    assert r3 is not None
    assert r3["completed_r3_units"] == 75
    assert r3["planned_r3_units"] == 75
    assert r3["rollups_r3"]["rb_primary_and_diagnostic"]["numerator"] == 14 and r3["rollups_r3"]["rb_primary_and_diagnostic"]["denominator"] == 23
    assert r3["rollups_r3"]["judge"]["numerator"] == 13 and r3["rollups_r3"]["judge"]["denominator"] == 50
    assert r3["rollups_r3"]["e2e"]["numerator"] == 3 and r3["rollups_r3"]["e2e"]["denominator"] == 28
    assert r3["rollups_r1_on_same_r3_units"]["rb_primary_and_diagnostic"]["numerator"] == 15
    assert r3["rollups_r2_on_same_r3_units"]["rb_primary_and_diagnostic"]["numerator"] == 14
    assert r3["chains_r3"]["passed"] == 0 and r3["chains_r3"]["total"] == 8
    assert r3["chains_by_repeat"]["total"]["passed"] == 7 and r3["chains_by_repeat"]["total"]["total"] == 24

    assert doc["full_portion_metrics"]["candidate_a"]["chains"]["passed"] == 7
    assert doc["full_portion_metrics"]["candidate_a"]["chains"]["total"] == 24

    # 8. ADR 008 recommendation, governance, rollback & README section isolation
    rec = doc["adr008_recommendation"]
    assert rec["preliminary_decision_status"] == "recommended_with_tradeoff"
    assert rec["final_adr008_status"] == "closed_3_2_1_pending_author_signoff"
    assert rec["strict_5_repeat_decision_status"] == "deferred"
    assert rec["author_decision_ownership"] == "pending_authors"
    assert rec["recommended_model_tag"] == "stackhand-qwen38-27b:q8"
    assert rec["alternative_model_tag"] == "stackhand-qwen36-35b-a3b:q8-r38"
    assert rec["excluded_incompatible_model_tag"] == "stackhand-qwen36-35b-a3b:q8"
    assert rec["auto_rollback"] is False
    assert rec["run_order_sets_accepted_model"] is False
    assert rec["rollback_configuration"]["previous_accepted_build"] is None

    assert "E19-A10" in md_text
    assert "3/2/1" in md_text
    assert "490" in md_text
    assert "stackhand-qwen38-27b:q8" in md_text
    assert "stackhand-qwen36-35b-a3b:q8-r38" in md_text
    assert "3.89×" in md_text
    assert "2222/2224" in md_text
    assert "init/e2e/1c-site/02-confirm-record-probes[default]" in md_text
    assert "runs/e19-a10-qwen38-27b/" in md_text
    assert "runs/e19-a10-qwen36-35b-a3b-r38/" in md_text
    assert "runs/e19-a10-release/adr008-evidence.json" in md_text
    assert "runs/e19-a10-release/kt4-budgets.json" in md_text
    assert "runs/e19-a10-stand-cleanup-audit.json" in md_text

    assert readme_text.count("<!-- I5_STAND_CHECK_SECTION -->") == 1
    assert readme_text.count(I11_README_MARKER) == 1
    assert readme_text.count(I12_README_MARKER) == 1
    assert readme_text.count(I12_E19_A10_README_MARKER) == 1
    assert "Phase I-9" in readme_text
    assert "490" in readme_text
    assert "adr008_e19_a10_analysis.json" in readme_text
    assert "adr008_e19_a10_analysis.md" in readme_text
    assert "adr008_baseline_analysis.json" in readme_text


# ---------------------------------------------------------------------------
# Wave I-10: E-F12 / RD-007 3/2/1 Repeat Schedule Compatibility Tests
# ---------------------------------------------------------------------------


def _make_ef12_obs(
    *,
    test_id: str,
    test_hash: str,
    repeat: int,
    seed: int,
    session_id: str,
    metric_rows: list[tuple[str, str]],
    variant: str = "default",
    kind: str = "node-isolate",
    stage: str = "node_isolate",
    model_tag: str = "stackhand-qwen38-27b:q8",
    digest: str = "a" * 64,
    model_hash: str = "b" * 64,
    gpu_s: float = 4.0,
    elapsed_s: float = 5.0,
    format_valid: bool = True,
    chain_status: str | None = None,
    judge_status: str = "evaluated",
    rubric_hash: str | None = None,
) -> dict[str, Any]:
    """Build a deterministic E-F12 synthetic observation record with embedded model events."""
    base_dt = datetime(2026, 12, 12, 10, 0, 0, tzinfo=UTC)
    evs = [
        {
            "event_id": f"ev-{session_id}-1",
            "scope_kind": "session",
            "scope_id": session_id,
            "seq": 1,
            "ts": _iso(base_dt, 0.0),
            "kind": "model.started",
            "role": "local",
            "model_call_id": f"mc-{session_id}",
            "attempt_no": 1,
            "is_fixture": False,
            "payload": {
                "model": model_tag,
                "runtime_tag_digest": digest,
                "model_hash": model_hash,
            },
        },
        {
            "event_id": f"ev-{session_id}-2",
            "scope_kind": "session",
            "scope_id": session_id,
            "seq": 2,
            "ts": _iso(base_dt, elapsed_s),
            "kind": "model.finished",
            "role": "local",
            "model_call_id": f"mc-{session_id}",
            "attempt_no": 1,
            "is_fixture": False,
            "payload": {
                "status": "ok",
                "model": model_tag,
                "runtime_tag_digest": digest,
                "model_hash": model_hash,
                "elapsed_ns": int(elapsed_s * 1e9),
                "gpu_time_ns": int(gpu_s * 1e9),
                "gpu_time_source": "nvidia_smi_l40_100ms",
                "prompt_eval_count": 1000,
                "eval_count": 100,
                "input_tokens": 1000,
                "total_duration": int(gpu_s * 1e9),
                "prompt_eval_duration": int(gpu_s * 0.4 * 1e9),
                "eval_duration": int(gpu_s * 0.6 * 1e9),
                "load_duration": 0,
                "expected_tool": True,
                "format_valid": format_valid,
                "fmt_json": format_valid,
                "fmt_schema": format_valid,
                "executed": format_valid,
                "output": {
                    "content": "" if format_valid else "plain text",
                    "tool_calls": [{"name": "answer", "args": {"text": "ok"}, "id": "tc-1"}] if format_valid else [],
                },
            },
        },
    ]
    mos: list[dict[str, Any]] = []
    for mname, st in metric_rows:
        mo: dict[str, Any] = {
            "test_id": test_id,
            "test_hash": test_hash,
            "variant": variant,
            "repeat": repeat,
            "metric": mname,
            "status": st,
        }
        if rubric_hash is not None and mname.startswith("judge-"):
            mo["rubric_hash"] = rubric_hash
        mos.append(mo)
    rec: dict[str, Any] = {
        "test_id": test_id,
        "test_hash": test_hash,
        "variant": variant,
        "repeat": repeat,
        "seed": seed,
        "kind": kind,
        "stage": stage,
        "session_id": session_id,
        "judge_status": judge_status,
        "new_events": evs,
        "metric_observations": mos,
    }
    if chain_status is not None:
        rec["chain_report"] = {
            "chain_id": test_id,
            "variant": variant,
            "repeat": repeat,
            "status": chain_status,
            "passed_turns": 2 if chain_status == "pass" else 1,
            "total_turns": 2,
            "first_divergence": None if chain_status == "pass" else "turn_2:judge_fail",
            "last_proven_turn": 2 if chain_status == "pass" else 1,
        }
    return rec


def test_ef12_manifest_schedule_parsing_legacy_fallback_and_hash_integrity() -> None:
    """Wave I-10: Legacy manifests default to 5x/1075 cleanly; 3-2-1 canonical SHA-256 hash & secret-safe aliases validated."""
    assert DEFAULT_LEGACY_REPEAT_SCHEDULE == "5x"
    assert DEFAULT_LEGACY_PLANNED_REPEATS == 5
    assert DEFAULT_LEGACY_PLANNED_UNITS_TOTAL == 1075
    assert SUPPORTED_REPEAT_SCHEDULES == frozenset({"5x", "3-2-1"})

    # 1. Legacy empty manifest lacking repeat_schedule defaults cleanly to 5x / 1075 without violations
    legacy_spec = extract_manifest_repeat_schedule({"run_id": "legacy-run"})
    assert isinstance(legacy_spec, RepeatScheduleSpec)
    assert legacy_spec.repeat_schedule == "5x"
    assert legacy_spec.repeat_schedule_version is None
    assert legacy_spec.repeat_schedule_hash is None
    assert legacy_spec.promoted_to_3x == ()
    assert legacy_spec.planned_repeats == 5
    assert legacy_spec.planned_units_total == 1075
    assert legacy_spec.is_legacy_default is True
    assert legacy_spec.hash_valid is None
    assert legacy_spec.has_per_test_schedule is False

    legacy_cycle = EvalCycleData(
        run_id="legacy-run",
        manifest={"run_id": "legacy-run", "model": {"model_tag": "stackhand-qwen38-27b:q8", "runtime_tag_digest": "a" * 64}},
        observations=(),
        summary={},
    )
    legacy_int = validate_series_integrity(legacy_cycle)
    assert legacy_int.series_valid is True
    assert legacy_int.violations == ()
    assert legacy_int.repeat_schedule == "5x"
    assert legacy_int.repeat_schedule_hash is None
    assert legacy_int.repeat_schedule_is_legacy_default is True
    assert legacy_int.planned_units_total == 1075

    # 2. Valid 3-2-1 manifest with secret-safe hash:<test_hash> alias for 01-ssh-key-rejected
    ssh_tid = "main/node-isolate/local/error-formulation/01-ssh-key-rejected"
    ssh_hash = "e" * 64
    logical_rbt = {
        "chain/01": 3,
        "init/e2e/1c-site/02-confirm-record-probes": 1,
        ssh_tid: 2,
    }
    sanitized_rbt = {
        "chain/01": 3,
        "init/e2e/1c-site/02-confirm-record-probes": 1,
        f"hash:{ssh_hash}": 2,
    }
    sched_hash = compute_repeat_schedule_hash(
        repeat_schedule="3-2-1",
        repeat_schedule_version="1",
        promoted_to_3x=["chain/01"],
        repeats_by_test_id=logical_rbt,
    )
    assert len(sched_hash) == 64 and sched_hash == sched_hash.lower()

    man_321: dict[str, Any] = {
        "run_id": "ef12-321",
        "repeat_schedule": "3-2-1",
        "repeat_schedule_version": "1",
        "repeat_schedule_hash": sched_hash,
        "promoted_to_3x": ["chain/01"],
        "repeats_by_test_id": sanitized_rbt,
        "planned_runs_by_repeat": {"1": 215, "2": 199, "3": 75},
        "planned_units_total": 489,
        "selection": {
            "selected_leaves": [
                {"test_id": "chain/01", "test_hash": "1" * 64, "applicable_variants": ["default"]},
                {"test_id": "init/e2e/1c-site/02-confirm-record-probes", "test_hash": "2" * 64, "applicable_variants": ["default"]},
                {"test_id": ssh_tid, "test_hash": ssh_hash, "applicable_variants": ["default"]},
            ]
        },
        "model": {"model_tag": "stackhand-qwen38-27b:q8", "runtime_tag_digest": "a" * 64},
    }
    spec_321 = extract_manifest_repeat_schedule(man_321)
    assert spec_321.repeat_schedule == "3-2-1"
    assert spec_321.repeat_schedule_version == "1"
    assert spec_321.repeat_schedule_hash == sched_hash
    assert spec_321.hash_valid is True
    assert spec_321.is_legacy_default is False
    assert spec_321.planned_repeats == 3
    assert spec_321.planned_units_total == 489
    assert spec_321.planned_runs_by_repeat == {"1": 215, "2": 199, "3": 75}
    assert spec_321.planned_repeats_for(ssh_tid, test_hash=ssh_hash) == 2
    assert spec_321.planned_repeats_for(ssh_tid) == 2
    assert spec_321.planned_repeats_for("chain/01") == 3
    assert spec_321.planned_repeats_for("init/e2e/1c-site/02-confirm-record-probes") == 1
    # to_dict() must be 100% assert_no_secrets-safe even with 01-ssh-key-rejected!
    assert_adr008_artifact_clean(spec_321.to_dict(), context="repeat_schedule_spec_dict")

    int_ok = validate_series_integrity(EvalCycleData("ef12-321", man_321, (), {}))
    assert int_ok.series_valid is True
    assert int_ok.repeat_schedule == "3-2-1"
    assert int_ok.repeat_schedule_hash == sched_hash
    assert int_ok.repeat_schedule_is_legacy_default is False
    assert_adr008_artifact_clean(int_ok.to_dict(), context="series_integrity_321")

    # 3. Hash alias via sha256(test_id) also resolves cleanly without selected_leaves
    tid_sha_key = f"hash:{hashlib.sha256(ssh_tid.encode('utf-8')).hexdigest()}"
    spec_sha = extract_manifest_repeat_schedule(
        {
            "repeat_schedule": "3-2-1",
            "repeat_schedule_version": "1",
            "repeats_by_test_id": {tid_sha_key: 2},
        }
    )
    assert spec_sha.planned_repeats_for(ssh_tid) == 2

    # 4. Tampered hash, tampered repeats_by_test_id, tampered promoted_to_3x, or malformed non-64-hex -> violation!
    for bad_label, mut_man in (
        ("wrong_64_hex", {**man_321, "repeat_schedule_hash": "0" * 64}),
        ("malformed_hex", {**man_321, "repeat_schedule_hash": "not-a-valid-sha256"}),
        ("empty_hash", {**man_321, "repeat_schedule_hash": ""}),
        ("tampered_repeats", {**man_321, "repeats_by_test_id": {**sanitized_rbt, "chain/01": 2}}),
        ("tampered_promoted", {**man_321, "promoted_to_3x": []}),
    ):
        bad_int = validate_series_integrity(EvalCycleData(f"ef12-bad-{bad_label}", mut_man, (), {}))
        assert bad_int.series_valid is False, f"Expected violation for {bad_label}"
        assert any(v.field == "repeat_schedule_hash" for v in bad_int.violations), f"Missing field for {bad_label}"


def test_ef12_equal_weight_math_ssh_key_safety_and_extra_isolation() -> None:
    """Wave I-10: Equal-weight math (3/3 + 0/1 = 0.50 vs pair-weighted 0.75), 01-ssh-key-rejected list safety, multi-variant, incomplete & extra exclusion."""
    ssh_tid = "main/node-isolate/local/error-formulation/01-ssh-key-rejected"
    ssh_hash = "d" * 64
    rbt = {
        "test/a": 3,
        ssh_tid: 1,
        "test/multi": 2,
        "test/incomplete": 2,
    }
    sched_hash = compute_repeat_schedule_hash(
        repeat_schedule="3-2-1",
        repeat_schedule_version="1",
        promoted_to_3x=[],
        repeats_by_test_id=rbt,
    )
    manifest: dict[str, Any] = {
        "run_id": "eq-math",
        "repeat_schedule": "3-2-1",
        "repeat_schedule_version": "1",
        "repeat_schedule_hash": sched_hash,
        "promoted_to_3x": [],
        "repeats_by_test_id": rbt,
        "planned_runs_by_repeat": {"1": 4, "2": 3, "3": 1},
        "planned_units_total": 8,
    }
    sched = extract_manifest_repeat_schedule(manifest)

    obs = [
        # Test A (3x): 3/3 pass -> test_pass_rate = 1.0
        _make_ef12_obs(test_id="test/a", test_hash="1" * 64, repeat=1, seed=11, session_id="s-a1", metric_rows=[("local-handle-choice", "pass")]),
        _make_ef12_obs(test_id="test/a", test_hash="1" * 64, repeat=2, seed=12, session_id="s-a2", metric_rows=[("local-handle-choice", "pass")]),
        _make_ef12_obs(test_id="test/a", test_hash="1" * 64, repeat=3, seed=13, session_id="s-a3", metric_rows=[("local-handle-choice", "pass")]),
        # Test B (1x, ssh-key-rejected): 0/1 fail -> test_pass_rate = 0.0
        _make_ef12_obs(test_id=ssh_tid, test_hash=ssh_hash, repeat=1, seed=21, session_id="s-b1", metric_rows=[("local-handle-choice", "fail")]),
        # EXTRA unscheduled repeat=2 on 1x Test B (pass!) -> MUST be excluded!
        _make_ef12_obs(test_id=ssh_tid, test_hash=ssh_hash, repeat=2, seed=22, session_id="s-b2-extra", metric_rows=[("local-handle-choice", "pass")]),
        # EXTRA unscheduled test_id -> MUST be excluded!
        _make_ef12_obs(test_id="test/unscheduled", test_hash="9" * 64, repeat=1, seed=91, session_id="s-u1-extra", metric_rows=[("local-handle-choice", "pass")]),
        # Multi-variant leaf (2x): R1 (A=pass, B=fail -> fail), R2 (A=pass, B=pass -> pass) -> 1/2 = 0.5
        _make_ef12_obs(test_id="test/multi", test_hash="3" * 64, variant="A", repeat=1, seed=31, session_id="s-m1a", metric_rows=[("orch-clarify-A", "pass")]),
        _make_ef12_obs(test_id="test/multi", test_hash="3" * 64, variant="B", repeat=1, seed=31, session_id="s-m1b", metric_rows=[("orch-clarify-A", "fail")]),
        _make_ef12_obs(test_id="test/multi", test_hash="3" * 64, variant="A", repeat=2, seed=32, session_id="s-m2a", metric_rows=[("orch-clarify-A", "pass")]),
        _make_ef12_obs(test_id="test/multi", test_hash="3" * 64, variant="B", repeat=2, seed=32, session_id="s-m2b", metric_rows=[("orch-clarify-A", "pass")]),
        # Incomplete test (2x): only R1 pass (R2 missing) -> test_pass_rate=None, metric value=None, confirmed_value over complete tests only
        _make_ef12_obs(test_id="test/incomplete", test_hash="4" * 64, repeat=1, seed=41, session_id="s-i1", metric_rows=[("orch-clarify-A", "pass")]),
    ]

    sched_obs, extra_obs, extra_items = partition_scheduled_and_extra_observations(obs, sched)
    assert len(extra_obs) == 2
    assert [(it["test_id"], it["variant"], it["repeat"], it["planned_repeats"]) for it in extra_items] == [
        (ssh_tid, "default", 2, 1),
        ("test/unscheduled", "default", 1, 0),
    ]
    assert len(sched_obs) == len(obs) - 2

    # Pair-weighted over scheduled observations gives 3/4 = 0.75, whereas equal-weight MUST give (1.0 + 0.0)/2 = 0.50!
    pair_weighted = baseline_mod._recompute_single_cycle_metrics(sched_obs)
    assert pair_weighted["local-handle-choice"]["numerator"] == 3
    assert pair_weighted["local-handle-choice"]["denominator"] == 4
    assert pair_weighted["local-handle-choice"]["value"] == pytest.approx(0.75)

    eq = compute_equal_weight_metrics(obs, schedule=sched)
    assert "fmt-json" not in eq and "fmt-schema" not in eq

    lhc = eq["local-handle-choice"]
    assert lhc["aggregation"] == "equal_weight_by_test"
    assert lhc["applicable_tests"] == 2
    assert lhc["complete_tests"] == 2
    assert lhc["incomplete_tests"] == 0
    assert lhc["value"] == pytest.approx(0.5)
    assert lhc["confirmed_value"] == pytest.approx(0.5)
    assert isinstance(lhc["by_test"], list)
    assert [row["test_id"] for row in lhc["by_test"]] == [ssh_tid, "test/a"]
    assert lhc["by_test"][0] == {
        "test_id": ssh_tid,
        "planned_repeats": 1,
        "evaluated_repeats": 1,
        "passed_repeats": 0,
        "failed_repeats": 1,
        "incomplete_repeats": 0,
        "test_pass_rate": 0.0,
        "repeat_outcomes": {"1": "fail"},
    }
    assert lhc["by_test"][1] == {
        "test_id": "test/a",
        "planned_repeats": 3,
        "evaluated_repeats": 3,
        "passed_repeats": 3,
        "failed_repeats": 0,
        "incomplete_repeats": 0,
        "test_pass_rate": 1.0,
        "repeat_outcomes": {"1": "pass", "2": "pass", "3": "pass"},
    }

    # Multi-variant + incomplete test verification
    oca = eq["orch-clarify-A"]
    assert oca["applicable_tests"] == 2
    assert oca["complete_tests"] == 1
    assert oca["incomplete_tests"] == 1
    assert oca["value"] is None
    assert oca["confirmed_value"] == pytest.approx(0.5)
    by_tid = {r["test_id"]: r for r in oca["by_test"]}
    assert by_tid["test/multi"]["repeat_outcomes"] == {"1": "fail", "2": "pass"}
    assert by_tid["test/multi"]["test_pass_rate"] == pytest.approx(0.5)
    assert by_tid["test/incomplete"]["evaluated_repeats"] == 1
    assert by_tid["test/incomplete"]["incomplete_repeats"] == 1
    assert by_tid["test/incomplete"]["test_pass_rate"] is None

    # Critical assert_no_secrets safety: 01-ssh-key-rejected inside list[dict] MUST pass assert_adr008_artifact_clean!
    assert_adr008_artifact_clean(eq, context="equal_weight_metrics_with_ssh_key_tid")
    assert_adr008_artifact_clean({"extra_observations": {"count": len(extra_items), "items": extra_items}}, context="extra_obs_with_ssh_key_tid")


def test_ef12_summary_reconciliation_coverage_r1_slice_and_drift_detection() -> None:
    """Wave I-10: Full E-F12 summary reconciliation (coverage, complete/full alias, equal_weight_metrics, extra_observations, r1_only_slice) & drift detection."""
    ssh_tid = "main/node-isolate/local/error-formulation/01-ssh-key-rejected"
    ssh_hash = "c" * 64
    rbt = {"test/a": 3, ssh_tid: 1, "chain/01": 2}
    sanitized_rbt = {"test/a": 3, f"hash:{ssh_hash}": 1, "chain/01": 2}
    sched_hash = compute_repeat_schedule_hash(
        repeat_schedule="3-2-1",
        repeat_schedule_version="1",
        promoted_to_3x=[],
        repeats_by_test_id=rbt,
    )
    manifest: dict[str, Any] = {
        "run_id": "ef12-full-reconcile",
        "repeat_schedule": "3-2-1",
        "repeat_schedule_version": "1",
        "repeat_schedule_hash": sched_hash,
        "promoted_to_3x": [],
        "repeats_by_test_id": sanitized_rbt,
        "planned_runs_by_repeat": {"1": 3, "2": 2, "3": 1},
        "planned_units_total": 6,
        "selection": {
            "selected_leaves": [
                {"test_id": "test/a", "test_hash": "1" * 64, "applicable_variants": ["default"]},
                {"test_id": ssh_tid, "test_hash": ssh_hash, "applicable_variants": ["default"]},
                {"test_id": "chain/01", "test_hash": "2" * 64, "applicable_variants": ["default"]},
            ]
        },
        "model": {"model_tag": "stackhand-qwen38-27b:q8", "runtime_tag_digest": "a" * 64},
    }
    sched = extract_manifest_repeat_schedule(manifest)

    # 6 scheduled units + 1 extra R2 on 1x ssh_tid (with format_valid=False so we prove extra is excluded from format_metrics too!)
    observations = [
        _make_ef12_obs(test_id="test/a", test_hash="1" * 64, repeat=1, seed=101, session_id="s-a1", metric_rows=[("local-handle-choice", "pass")]),
        _make_ef12_obs(test_id="test/a", test_hash="1" * 64, repeat=2, seed=102, session_id="s-a2", metric_rows=[("local-handle-choice", "pass")]),
        _make_ef12_obs(test_id="test/a", test_hash="1" * 64, repeat=3, seed=103, session_id="s-a3", metric_rows=[("local-handle-choice", "pass")]),
        _make_ef12_obs(test_id=ssh_tid, test_hash=ssh_hash, repeat=1, seed=201, session_id="s-b1", metric_rows=[("local-handle-choice", "fail")]),
        _make_ef12_obs(test_id=ssh_tid, test_hash=ssh_hash, repeat=2, seed=202, session_id="s-b2-extra", metric_rows=[("local-handle-choice", "pass")], format_valid=False),
        _make_ef12_obs(test_id="chain/01", test_hash="2" * 64, repeat=1, seed=301, session_id="s-c1", kind="chain", stage="chains", metric_rows=[("e2e", "pass")], chain_status="pass"),
        _make_ef12_obs(test_id="chain/01", test_hash="2" * 64, repeat=2, seed=302, session_id="s-c2", kind="chain", stage="chains", metric_rows=[("e2e", "fail")], chain_status="fail"),
    ]
    sched_obs, extra_obs, extra_items = partition_scheduled_and_extra_observations(observations, sched)
    assert len(sched_obs) == 6 and len(extra_obs) == 1

    sched_metrics = baseline_mod._recompute_single_cycle_metrics(sched_obs)
    r1_obs = [r for r in sched_obs if int(r["repeat"]) == 1]
    r1_metrics = baseline_mod._recompute_single_cycle_metrics(r1_obs)
    eq_metrics = compute_equal_weight_metrics(observations, schedule=sched)
    res_full = baseline_mod._compute_records_resource_bundle(observations, hourly_rate_usd=0.50, rate_source="RD-003")
    res_sched = baseline_mod._compute_records_resource_bundle(sched_obs, hourly_rate_usd=0.50, rate_source="RD-003")
    res_r1 = baseline_mod._compute_records_resource_bundle(r1_obs, hourly_rate_usd=0.50, rate_source="RD-003")

    summary: dict[str, Any] = {
        "run_id": "ef12-full-reconcile",
        "coverage": {
            "schedule_mode": "3-2-1",
            "repeat_schedule": "3-2-1",
            "repeat_schedule_hash": sched_hash,
            "planned_repeats": 3,
            "planned_units_total": 6,
            "scheduled_completed_units": 6,
            "extra_unscheduled_units": 1,
            "completed_units": 7,
            "pending_judge_units": 0,
            "coverage_status": "complete",
        },
        "primary_metrics": {
            "local-handle-choice": {
                "numerator": sched_metrics["local-handle-choice"]["numerator"],
                "denominator": sched_metrics["local-handle-choice"]["denominator"],
                "incomplete": 0,
                "value": sched_metrics["local-handle-choice"]["value"],
            }
        },
        "e2e_metrics": {
            "e2e": {
                "numerator": sched_metrics["e2e"]["numerator"],
                "denominator": sched_metrics["e2e"]["denominator"],
                "incomplete": 0,
                "value": sched_metrics["e2e"]["value"],
            }
        },
        "format_metrics": {
            "fmt-json": {
                "confirmed_numerator": res_sched["format_validity"]["fmt_json"]["numerator"],
                "confirmed_denominator": res_sched["format_validity"]["denominator"],
                "value": res_sched["format_validity"]["fmt_json"]["value"],
            },
            "fmt-schema": {
                "confirmed_numerator": res_sched["format_validity"]["fmt_schema"]["numerator"],
                "confirmed_denominator": res_sched["format_validity"]["denominator"],
                "value": res_sched["format_validity"]["fmt_schema"]["value"],
            },
        },
        "chains": {"total": 2, "passed": 1, "failed": 1, "incomplete": 0},
        "equal_weight_metrics": eq_metrics,
        "extra_observations": {"count": len(extra_items), "items": extra_items},
        "r1_only_slice": {
            "repeat": 1,
            "planned_units": 3,
            "completed_units": 3,
            "primary_metrics": {
                "local-handle-choice": {
                    "numerator": r1_metrics["local-handle-choice"]["numerator"],
                    "denominator": r1_metrics["local-handle-choice"]["denominator"],
                    "incomplete": 0,
                    "value": r1_metrics["local-handle-choice"]["value"],
                }
            },
            "e2e_metrics": {
                "e2e": {
                    "numerator": r1_metrics["e2e"]["numerator"],
                    "denominator": r1_metrics["e2e"]["denominator"],
                    "incomplete": 0,
                    "value": r1_metrics["e2e"]["value"],
                }
            },
            "format_metrics": {
                "fmt-json": {
                    "confirmed_numerator": res_r1["format_validity"]["fmt_json"]["numerator"],
                    "confirmed_denominator": res_r1["format_validity"]["denominator"],
                    "value": res_r1["format_validity"]["fmt_json"]["value"],
                },
                "fmt-schema": {
                    "confirmed_numerator": res_r1["format_validity"]["fmt_schema"]["numerator"],
                    "confirmed_denominator": res_r1["format_validity"]["denominator"],
                    "value": res_r1["format_validity"]["fmt_schema"]["value"],
                },
            },
            "chains": {"total": 1, "passed": 1, "failed": 0, "incomplete": 0},
        },
    }

    assert_adr008_artifact_clean(summary, context="ef12_summary")

    cycle = EvalCycleData("ef12-full-reconcile", manifest, tuple(observations), summary)
    recomp_all = baseline_mod._recompute_single_cycle_metrics(observations)
    checks, matched, discrepancies, _notes = baseline_mod._reconcile_single_cycle_against_summary(
        "ef12-full-reconcile", cycle, recomp_all, res_full
    )
    assert discrepancies == []
    assert checks > 50
    assert matched == checks

    # Verify analyze_eval_cycle surfaces schedule metadata, equal_weight_metrics & extra_observations_count cleanly
    analyzed = analyze_eval_cycle(cycle)
    assert analyzed.repeat_schedule == "3-2-1"
    assert analyzed.repeat_schedule_hash == sched_hash
    assert analyzed.extra_observations_count == 1
    assert analyzed.equal_weight_metrics["local-handle-choice"]["value"] == pytest.approx(0.5)
    assert_adr008_artifact_clean(analyzed.to_dict(), context="ef12_analyzed_cycle")

    # Coverage rule: 5 scheduled + 1 extra (completed_units=6 == planned_units_total=6) MUST be "partial", NOT "complete"!
    missing_one_obs = [r for r in observations if r["session_id"] != "s-a3"]
    sum_missing = copy.deepcopy(summary)
    sum_missing["coverage"]["scheduled_completed_units"] = 5
    sum_missing["coverage"]["completed_units"] = 6
    sum_missing["coverage"]["coverage_status"] = "complete"  # WRONG! Must be "partial"
    c_m, m_m, d_m, _ = baseline_mod._reconcile_single_cycle_against_summary(
        "ef12-incomplete",
        EvalCycleData("ef12-incomplete", manifest, tuple(missing_one_obs), sum_missing),
        baseline_mod._recompute_single_cycle_metrics(missing_one_obs),
        baseline_mod._compute_records_resource_bundle(missing_one_obs, hourly_rate_usd=0.50, rate_source="RD-003"),
    )
    assert any(d["scope"].endswith("coverage.coverage_status") and d["group_i_recomputed"] == "partial" for d in d_m)
    assert m_m < c_m

    # Screening slice rule: partial slice MUST stay "partial" even if all slice units ran
    man_slice = {**manifest, "slice_name": "screening-slice"}
    sum_slice_bad = copy.deepcopy(summary)
    sum_slice_bad["coverage"]["coverage_status"] = "complete"
    _, _, d_slice, _ = baseline_mod._reconcile_single_cycle_against_summary(
        "ef12-slice",
        EvalCycleData("ef12-slice", man_slice, tuple(observations), sum_slice_bad),
        recomp_all,
        res_full,
    )
    assert any(d["scope"].endswith("coverage.coverage_status") and d["group_i_recomputed"] == "partial" for d in d_slice)

    # Legacy "full" alias on complete 5x summary MUST be accepted as equivalent to "complete"!
    assert normalize_coverage_status("full") == "complete"
    assert normalize_coverage_status("complete") == "complete"
    assert normalize_coverage_status("partial") == "partial"
    assert normalize_coverage_status(None) is None
    legacy_5x_obs = [
        _make_ef12_obs(test_id="test/x", test_hash="7" * 64, repeat=r, seed=700 + r, session_id=f"s-x{r}", metric_rows=[("local-handle-choice", "pass")])
        for r in range(1, 6)
    ]
    legacy_5x_man = {"run_id": "legacy-5x-full", "coverage_detail": {"planned_repeats": 5, "planned_units_total": 5}}
    legacy_5x_sum = {
        "coverage": {
            "planned_repeats": 5,
            "planned_units_total": 5,
            "completed_units": 5,
            "pending_judge_units": 0,
            "coverage_status": "full",
        },
        "primary_metrics": {"local-handle-choice": {"numerator": 5, "denominator": 5, "incomplete": 0, "value": 1.0}},
    }
    _, _, d_legacy_full, _ = baseline_mod._reconcile_single_cycle_against_summary(
        "legacy-5x-full",
        EvalCycleData("legacy-5x-full", legacy_5x_man, tuple(legacy_5x_obs), legacy_5x_sum),
        baseline_mod._recompute_single_cycle_metrics(legacy_5x_obs),
        baseline_mod._compute_records_resource_bundle(legacy_5x_obs, hourly_rate_usd=0.50, rate_source="RD-003"),
    )
    assert d_legacy_full == []

    # Drift detection across every E-F12 summary block
    for drift_name, mutator, expected_scope_substr in (
        ("eq_pair_weighted_value", lambda s: s["equal_weight_metrics"]["local-handle-choice"].__setitem__("value", 0.75), "equal_weight_metrics.local-handle-choice.value"),
        ("eq_by_test_dict", lambda s: s["equal_weight_metrics"]["local-handle-choice"].__setitem__("by_test", {"test/a": {}}), "by_test_is_list"),
        ("extra_count", lambda s: s["extra_observations"].__setitem__("count", 0), "extra_observations.count"),
        ("r1_completed_units", lambda s: s["r1_only_slice"].__setitem__("completed_units", 2), "r1_only_slice.completed_units"),
        ("r1_chains_passed", lambda s: s["r1_only_slice"]["chains"].__setitem__("passed", 0), "r1_only_slice.chains.passed"),
        ("cov_schedule_mode", lambda s: s["coverage"].__setitem__("schedule_mode", "5x"), "coverage.schedule_mode"),
    ):
        s_bad = copy.deepcopy(summary)
        mutator(s_bad)
        _, _, d_bad, _ = baseline_mod._reconcile_single_cycle_against_summary(
            f"drift-{drift_name}",
            EvalCycleData(f"drift-{drift_name}", manifest, tuple(observations), s_bad),
            recomp_all,
            res_full,
        )
        assert any(expected_scope_substr in d["scope"] for d in d_bad), f"Drift {drift_name} missed: {d_bad}"


def test_ef12_legacy_summary_adds_zero_extra_reconciliation_checks() -> None:
    """Wave I-10 backward compatibility: legacy summaries without E-F12 keys trigger ZERO extra audit checks."""
    obs = [
        _make_ef12_obs(test_id="test/a", test_hash="1" * 64, repeat=1, seed=101, session_id="s-l1", metric_rows=[("local-handle-choice", "pass")]),
        _make_ef12_obs(test_id="test/b", test_hash="2" * 64, repeat=1, seed=201, session_id="s-l2", metric_rows=[("local-handle-choice", "fail")]),
    ]
    legacy_man = {
        "run_id": "legacy-partial",
        "coverage_detail": {"planned_repeats": 5, "planned_units_total": 1075, "completed_units": 2, "pending_judge_units": 0, "coverage_status": "partial"},
    }
    legacy_sum = {
        "coverage": {"planned_repeats": 5, "planned_units_total": 1075, "completed_units": 2, "pending_judge_units": 0, "coverage_status": "partial"},
        "primary_metrics": {"local-handle-choice": {"numerator": 1, "denominator": 2, "incomplete": 0, "value": 0.5}},
    }
    cycle = EvalCycleData("legacy-partial", legacy_man, tuple(obs), legacy_sum)
    recomp = baseline_mod._recompute_single_cycle_metrics(obs)
    res = baseline_mod._compute_records_resource_bundle(obs, hourly_rate_usd=0.50, rate_source="RD-003")

    checks, matched, discrepancies, _ = baseline_mod._reconcile_single_cycle_against_summary("legacy-partial", cycle, recomp, res)
    # Exactly 4 primary_metrics checks (numerator, denominator, incomplete, value) + 1 pending_judge_units = 5 checks; 0 E-F12 checks!
    assert discrepancies == []
    assert checks == 5
    assert matched == 5


def test_ef12_compare_eval_cycles_schedule_diff_and_equal_weight_comparison() -> None:
    """Wave I-10: compare_eval_cycles schedule_diff (cycle_a=ref, cycle_b=cur), equal_weight_comparison over common tests, rubric exclusion & secret safety."""
    ssh_tid = "main/node-isolate/local/error-formulation/01-ssh-key-rejected"
    ssh_hash = "d" * 64
    prompts = {"curator": "c" * 64, "inspector": "i" * 64, "local": "l" * 64, "orchestrator": "o" * 64}
    judge_base = JudgeManifestConfig(codex_cli_version="0.172.0").to_dict()

    rbt_321 = {"test/a": 3, ssh_tid: 1}
    rbt_321_promoted = {"test/a": 3, ssh_tid: 3}
    hash_321 = compute_repeat_schedule_hash(
        repeat_schedule="3-2-1",
        repeat_schedule_version="1",
        promoted_to_3x=[],
        repeats_by_test_id=rbt_321,
    )
    hash_321_promoted = compute_repeat_schedule_hash(
        repeat_schedule="3-2-1",
        repeat_schedule_version="1",
        promoted_to_3x=[ssh_tid],
        repeats_by_test_id=rbt_321_promoted,
    )

    def _manifest_321(run_id: str, model_tag: str, digest: str, *, rbt: dict[str, int], shash: str, promoted: list[str], judge_cfg: dict[str, Any]) -> dict[str, Any]:
        sanitized = {f"hash:{ssh_hash}" if k == ssh_tid else k: v for k, v in rbt.items()}
        return {
            "run_id": run_id,
            "repeat_schedule": "3-2-1",
            "repeat_schedule_version": "1",
            "repeat_schedule_hash": shash,
            "promoted_to_3x": promoted,
            "repeats_by_test_id": sanitized,
            "planned_runs_by_repeat": {"1": 2, "2": 1 + (1 if rbt[ssh_tid] >= 2 else 0), "3": 1 + (1 if rbt[ssh_tid] >= 3 else 0)},
            "planned_units_total": sum(rbt.values()),
            "selection": {
                "selected_leaves": [
                    {"test_id": "test/a", "test_hash": "1" * 64, "applicable_variants": ["default"]},
                    {"test_id": ssh_tid, "test_hash": ssh_hash, "applicable_variants": ["default"]},
                ]
            },
            "role_prompt_hashes": prompts,
            "model": {"candidate_id": run_id, "model_tag": model_tag, "runtime_tag_digest": digest, "model_hash": digest},
            "judge": judge_cfg,
        }

    # Reference Cycle A (3-2-1): test/a = 3/3 pass (1.0), ssh_tid = 0/1 fail (0.0) -> eq_value = 0.50; plus extra repeat=2 on ssh_tid!
    obs_a = (
        _make_ef12_obs(test_id="test/a", test_hash="1" * 64, repeat=1, seed=101, session_id="a-1", model_tag="m-a", digest="1" * 64, model_hash="1" * 64, metric_rows=[("local-handle-choice", "pass"), ("judge-local-answer", "pass")]),
        _make_ef12_obs(test_id="test/a", test_hash="1" * 64, repeat=2, seed=102, session_id="a-2", model_tag="m-a", digest="1" * 64, model_hash="1" * 64, metric_rows=[("local-handle-choice", "pass"), ("judge-local-answer", "pass")]),
        _make_ef12_obs(test_id="test/a", test_hash="1" * 64, repeat=3, seed=103, session_id="a-3", model_tag="m-a", digest="1" * 64, model_hash="1" * 64, metric_rows=[("local-handle-choice", "pass"), ("judge-local-answer", "pass")]),
        _make_ef12_obs(test_id=ssh_tid, test_hash=ssh_hash, repeat=1, seed=201, session_id="a-s1", model_tag="m-a", digest="1" * 64, model_hash="1" * 64, metric_rows=[("local-handle-choice", "fail"), ("judge-local-answer", "fail")]),
        _make_ef12_obs(test_id=ssh_tid, test_hash=ssh_hash, repeat=2, seed=202, session_id="a-s2-extra", model_tag="m-a", digest="1" * 64, model_hash="1" * 64, metric_rows=[("local-handle-choice", "pass"), ("judge-local-answer", "pass")]),
    )
    # Current Cycle B (identical 3-2-1): test/a = 2/3 pass (2/3), ssh_tid = 1/1 pass (1.0) -> eq_value = (2/3 + 1.0)/2 = 5/6
    obs_b = (
        _make_ef12_obs(test_id="test/a", test_hash="1" * 64, repeat=1, seed=101, session_id="b-1", model_tag="m-b", digest="2" * 64, model_hash="2" * 64, metric_rows=[("local-handle-choice", "pass"), ("judge-local-answer", "fail")]),
        _make_ef12_obs(test_id="test/a", test_hash="1" * 64, repeat=2, seed=102, session_id="b-2", model_tag="m-b", digest="2" * 64, model_hash="2" * 64, metric_rows=[("local-handle-choice", "fail"), ("judge-local-answer", "fail")]),
        _make_ef12_obs(test_id="test/a", test_hash="1" * 64, repeat=3, seed=103, session_id="b-3", model_tag="m-b", digest="2" * 64, model_hash="2" * 64, metric_rows=[("local-handle-choice", "pass"), ("judge-local-answer", "fail")]),
        _make_ef12_obs(test_id=ssh_tid, test_hash=ssh_hash, repeat=1, seed=201, session_id="b-s1", model_tag="m-b", digest="2" * 64, model_hash="2" * 64, metric_rows=[("local-handle-choice", "pass"), ("judge-local-answer", "fail")]),
    )

    cyc_a = EvalCycleData("ref-321", _manifest_321("ref-321", "m-a", "1" * 64, rbt=rbt_321, shash=hash_321, promoted=[], judge_cfg=judge_base), obs_a, {})
    cyc_b = EvalCycleData("cur-321", _manifest_321("cur-321", "m-b", "2" * 64, rbt=rbt_321, shash=hash_321, promoted=[], judge_cfg=judge_base), obs_b, {})

    # 1. Identical 3-2-1 schedules -> repeat_schedule_changed is False; extra_obs excluded; equal_weight_comparison exact!
    cmp_same = compare_eval_cycles(cyc_a, cyc_b)
    assert cmp_same.comparable is True
    assert cmp_same.schedule_diff == {
        "current_schedule": "3-2-1",
        "reference_schedule": "3-2-1",
        "current_repeat_schedule_hash": hash_321,
        "reference_repeat_schedule_hash": hash_321,
        "repeat_schedule_changed": False,
    }
    assert any(e.reason == "extra_unscheduled_observation" and ssh_tid in e.key for e in cmp_same.excluded_items)
    eq_lhc = cmp_same.equal_weight_comparison["local-handle-choice"]
    assert eq_lhc["comparable"] is True
    assert eq_lhc["common_tests"] == 2
    assert eq_lhc["value_a"] == pytest.approx(0.5)
    assert eq_lhc["value_b"] == pytest.approx((2.0 / 3.0 + 1.0) / 2.0)
    assert eq_lhc["delta_pp"] == pytest.approx(((2.0 / 3.0 + 1.0) / 2.0 - 0.5) * 100.0)
    assert isinstance(eq_lhc["by_test"], list)
    assert [t["test_id"] for t in eq_lhc["by_test"]] == [ssh_tid, "test/a"]
    # Secret-safe even with 01-ssh-key-rejected!
    assert_adr008_artifact_clean(cmp_same.to_dict(), context="cmp_321_same")

    # 2. Same mode ("3-2-1") but different repeat_schedule_hash (--promote-to-3x) -> repeat_schedule_changed is True!
    cyc_b_prom = EvalCycleData(
        "cur-321-prom",
        _manifest_321("cur-321-prom", "m-b", "2" * 64, rbt=rbt_321_promoted, shash=hash_321_promoted, promoted=[ssh_tid], judge_cfg=judge_base),
        obs_b,
        {},
    )
    cmp_prom = compare_eval_cycles(cyc_a, cyc_b_prom)
    assert cmp_prom.schedule_diff["repeat_schedule_changed"] is True
    assert cmp_prom.schedule_diff["reference_repeat_schedule_hash"] == hash_321
    assert cmp_prom.schedule_diff["current_repeat_schedule_hash"] == hash_321_promoted

    # 3. Legacy 5x (reference=cycle_a) vs 3-2-1 (current=cycle_b) -> repeat_schedule_changed is True, comparable stays True!
    legacy_man_a = {
        "run_id": "ref-legacy-5x",
        "role_prompt_hashes": prompts,
        "model": {"candidate_id": "ref-legacy-5x", "model_tag": "m-a", "runtime_tag_digest": "1" * 64, "model_hash": "1" * 64},
        "judge": judge_base,
    }
    cyc_legacy_a = EvalCycleData("ref-legacy-5x", legacy_man_a, obs_a[:4], {})
    cmp_5x_vs_321 = compare_eval_cycles(cyc_legacy_a, cyc_b)
    assert cmp_5x_vs_321.comparable is True
    assert cmp_5x_vs_321.schedule_diff == {
        "current_schedule": "3-2-1",
        "reference_schedule": "5x",
        "current_repeat_schedule_hash": hash_321,
        "reference_repeat_schedule_hash": None,
        "repeat_schedule_changed": True,
    }
    # Standalone build_schedule_diff helper matches identically
    assert build_schedule_diff(legacy_man_a, cyc_b.manifest) == cmp_5x_vs_321.schedule_diff

    # 4. Legacy 5x vs Legacy 5x -> repeat_schedule_changed is False & equal_weight_comparison stays empty {}
    legacy_man_b = {
        "run_id": "cur-legacy-5x",
        "role_prompt_hashes": prompts,
        "model": {"candidate_id": "cur-legacy-5x", "model_tag": "m-b", "runtime_tag_digest": "2" * 64, "model_hash": "2" * 64},
        "judge": judge_base,
    }
    cmp_legacy_pair = compare_eval_cycles(cyc_legacy_a, EvalCycleData("cur-legacy-5x", legacy_man_b, obs_b, {}))
    assert cmp_legacy_pair.schedule_diff == {
        "current_schedule": "5x",
        "reference_schedule": "5x",
        "current_repeat_schedule_hash": None,
        "reference_repeat_schedule_hash": None,
        "repeat_schedule_changed": False,
    }
    assert cmp_legacy_pair.equal_weight_comparison == {}

    # 5. Altered judge rubric hash excludes judge-local-answer from equal_weight_comparison while RB stays comparable!
    judge_mut = copy.deepcopy(judge_base)
    judge_mut["rubric_hashes"]["judge-local-answer"] = "f" * 64
    cyc_b_rub = EvalCycleData(
        "cur-321-rub",
        _manifest_321("cur-321-rub", "m-b", "2" * 64, rbt=rbt_321, shash=hash_321, promoted=[], judge_cfg=judge_mut),
        obs_b,
        {},
    )
    cmp_rub = compare_eval_cycles(cyc_a, cyc_b_rub)
    assert cmp_rub.equal_weight_comparison["judge-local-answer"]["comparable"] is False
    assert cmp_rub.equal_weight_comparison["judge-local-answer"]["exclusion_reason"] == "rubric_hash_mismatch"
    assert cmp_rub.equal_weight_comparison["local-handle-choice"]["comparable"] is True
