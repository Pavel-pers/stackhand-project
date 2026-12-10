"""Offline deterministic acceptance & integration tests for Phase I-6 (I11, I12, E05 & RD-006).

100% CPU-only, zero live network calls, zero skips.
Covers every invariant (1-6) and every local/integration acceptance row (Rows 1-5, 8, 9) of
``docs/plans/I/I-6-baseline.md``, aligned with ``RD-003`` ($0.50/h), ``RD-006``, U13
(``stackhand.app.metrics``), and E05/E16 (``stackhand.eval``).
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from stackhand.agents import OrchestratorQuotas, WorkGraphState, project_orchestrator_servers
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore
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
    DEFAULT_GPU_HOURLY_RATE_USD,
    DEFAULT_GPU_RATE_SOURCE,
    MINIMAL_PATH_P95_BUDGET_S,
    EvalCycleData,
    GpuMeasurementObservation,
    LatencyInterval,
    RollbackBuildSpec,
    ScriptedAttemptClient,
    ScriptedProvenance,
    SessionCallBudget,
    analyze_eval_cycle,
    compare_eval_cycles,
    compute_baseline_latency,
    compute_gpu_cost,
    compute_percentile,
    evaluate_adr008_decision,
    load_eval_cycle,
    load_journal_events,
    load_stand_provenance,
    make_scripted_failure,
    render_adr008_markdown,
    render_baseline_table_markdown,
    summarize_model_calls,
    validate_series_integrity,
)
from stackhand.inference.baseline import main as baseline_cli_main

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
