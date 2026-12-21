"""Offline unit and persisted-artifact tests for Waves I-15 / I-16 O-06 27B open & closed-holdout reconciliation (I12)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import stackhand.inference as inf
import stackhand.inference.stand.o06_reconciliation as o06_mod
from stackhand.inference.baseline import (
    I12_E19_A10_README_MARKER,
    I12_README_MARKER,
    BaselineEvent,
    compute_repeat_schedule_hash,
)
from stackhand.inference.stand._artifacts import assert_artifact_clean
from stackhand.inference.stand._common import (
    DEFAULT_O02_T09_JSON_FILENAME,
    collect_forbidden_public_ips,
)
from stackhand.inference.stand.i11_runner import I11_README_MARKER
from stackhand.inference.stand.o02_t09_live import O02_T09_README_MARKER
from stackhand.inference.stand.o06_reconciliation import (
    CANONICAL_ROLE_KEYS,
    DEFAULT_O06_HOLDOUT_PLANNED_UNITS,
    DEFAULT_O06_HOLDOUT_RECONCILIATION_JSON_FILENAME,
    DEFAULT_O06_HOLDOUT_RECONCILIATION_MD_FILENAME,
    DEFAULT_O06_HOLDOUT_SCHEDULE_HASH,
    DEFAULT_O06_HOLDOUT_SCHEDULE_VERSION,
    DEFAULT_O06_HOLDOUT_SPLIT,
    DEFAULT_O06_MODEL_TAG,
    DEFAULT_O06_RECONCILIATION_JSON_FILENAME,
    DEFAULT_O06_RECONCILIATION_MD_FILENAME,
    DEFAULT_O06_REPEAT_SCHEDULE,
    DEFAULT_O06_TAG_DIGEST,
    O06_27B_HOLDOUT_README_END_MARKER,
    O06_27B_HOLDOUT_README_MARKER,
    O06_27B_README_END_MARKER,
    O06_27B_README_MARKER,
    assert_closed_holdout_report_sanitized,
    build_o06_reconciliation,
    compute_o06_gpu_reconciliation,
    compute_o06_ttft_reconciliation,
    main,
    normalize_role_name,
    normalize_run_dir_label,
    verify_o06_manifest_and_params,
    write_o06_reconciliation_artifacts,
)
from stackhand.inference.stand.stand_check import I5_STAND_CHECK_README_MARKER
from stackhand.inference.types import (
    DEFAULT_TTFT_MEASURER,
    EXPECTED_TTFT_CLOCK,
    OLLAMA_TARGET_VERSION,
)
from stackhand.observability.redaction import SecretLeakageError

REPO_ROOT = Path(__file__).resolve().parents[2]
STAND_REPORTS_DIR = REPO_ROOT / "models" / "inference" / "stand_reports"


def _make_synthetic_o02_report() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "phase": "I-12",
        "task_id": "O-02-T09",
        "run_id": "syn-o02-run",
        "overall_passed": True,
        "stand_config": {
            "expected_ttft_clock": EXPECTED_TTFT_CLOCK,
            "expected_ttft_measurer": DEFAULT_TTFT_MEASURER,
        },
        "stand_identity": {
            "ollama_version": OLLAMA_TARGET_VERSION,
            "model_tag": DEFAULT_O06_MODEL_TAG,
            "runtime_tag_digest": DEFAULT_O06_TAG_DIGEST,
            "passed": True,
        },
        "roles": {
            rk: {
                "instrumented": {
                    "ttft_ms": 210.0,
                    "prompt_eval_duration_ms": 195.0,
                    "local_input_tokens": 2000,
                    "ttft_clock": EXPECTED_TTFT_CLOCK,
                    "ttft_measurer": DEFAULT_TTFT_MEASURER,
                }
            }
            for rk in CANONICAL_ROLE_KEYS
        },
    }


def _make_model_pair_events(
    *,
    scope_id: str,
    model_call_id: str,
    role: str,
    repeat: int,
    test_id: str,
    variant: str = "default",
    status: str = "ok",
    local_in: int = 1000,
    server_in: int | None = 1000,
    eval_count: int | None = 200,
    elapsed_ns: int = 10_000_000_000,
    ttft_start_ns: int | None = 1_000_000_000,
    ttft_ns: int | None = 500_000_000,
    ttft_clock: str | None = EXPECTED_TTFT_CLOCK,
    ttft_measurer: str | None = DEFAULT_TTFT_MEASURER,
    ttft_missing_reason: str | None = None,
    prompt_eval_duration: int | None = 450_000_000,
    eval_duration: int | None = 8_000_000_000,
    load_duration: int | None = 5_000_000,
    total_duration: int | None = 9_000_000_000,
    gpu_time_ns: int | None = 9_500_000_000,
    gpu_complete: bool = True,
    gpu_source: str | None = "nvidia_smi_l40_100ms",
    stream: bool = False,
    include_finished: bool = True,
    fmt_valid: bool = True,
    seq_base: int = 1,
) -> list[dict[str, Any]]:
    started_ev: dict[str, Any] = {
        "event_id": f"ev-{scope_id}-{model_call_id}-s",
        "scope_kind": "session",
        "scope_id": scope_id,
        "seq": seq_base,
        "kind": "model.started",
        "role": role,
        "model_call_id": model_call_id,
        "attempt_no": 1,
        "is_fixture": False,
        "test_id": test_id,
        "variant": variant,
        "repeat": repeat,
        "payload": {
            "attempt_id": f"att-{scope_id}-{model_call_id}",
            "attempt_no": 1,
            "input_tokens": local_in,
            "model": DEFAULT_O06_MODEL_TAG,
            "sent_http_json": {
                "model": DEFAULT_O06_MODEL_TAG,
                "stream": stream,
                "think": "low",
                "truncate": False,
                "options": {
                    "temperature": 1.0,
                    "top_p": 0.95,
                    "top_k": 20,
                    "num_ctx": 65536,
                    "num_predict": 8192,
                    "seed": 42,
                },
            },
        },
    }
    if not include_finished:
        return [started_ev]

    ttft_first = (
        (ttft_start_ns + ttft_ns)
        if (ttft_start_ns is not None and ttft_ns is not None)
        else None
    )
    gpu_cost = (gpu_time_ns / 1e9) * 0.5 / 3600.0 if (gpu_time_ns is not None and gpu_complete) else None
    finished_ev: dict[str, Any] = {
        "event_id": f"ev-{scope_id}-{model_call_id}-f",
        "scope_kind": "session",
        "scope_id": scope_id,
        "seq": seq_base + 1,
        "kind": "model.finished",
        "role": role,
        "model_call_id": model_call_id,
        "attempt_no": 1,
        "is_fixture": False,
        "test_id": test_id,
        "variant": variant,
        "repeat": repeat,
        "payload": {
            "attempt_id": f"att-{scope_id}-{model_call_id}",
            "attempt_no": 1,
            "status": status,
            "input_tokens": local_in,
            "prompt_eval_count": server_in if status == "ok" else None,
            "eval_count": eval_count if status == "ok" else None,
            "elapsed_ns": elapsed_ns,
            "ttft_start_monotonic_ns": ttft_start_ns if status == "ok" else None,
            "ttft_first_token_monotonic_ns": ttft_first if status == "ok" else None,
            "ttft_ns": ttft_ns if status == "ok" else None,
            "ttft_clock": ttft_clock if status == "ok" else None,
            "ttft_measurer": ttft_measurer if status == "ok" else None,
            "ttft_missing_reason": ttft_missing_reason
            if status == "ok"
            else (ttft_missing_reason or f"attempt_failed_{status}"),
            "prompt_eval_duration": prompt_eval_duration if status == "ok" else None,
            "eval_duration": eval_duration if status == "ok" else None,
            "load_duration": load_duration if status == "ok" else None,
            "total_duration": total_duration if status == "ok" else None,
            "gpu_time_ns": gpu_time_ns,
            "gpu_ns": gpu_time_ns,
            "gpu_source": gpu_source,
            "gpu_measurement_source": gpu_source,
            "gpu_complete": gpu_complete,
            "gpu_cost_usd": gpu_cost,
            "fmt_json": (1 if fmt_valid else 0) if status == "ok" else None,
            "fmt_schema": (1 if fmt_valid else 0) if status == "ok" else None,
            "format_valid": (1 if fmt_valid else 0) if status == "ok" else None,
            "output": {"tool_calls": [{"name": "answer", "args": {"text": "ok"}}]}
            if (status == "ok" and fmt_valid)
            else ({"content": "plain prose without tool call"} if status == "ok" else None),
        },
    }
    return [started_ev, finished_ev]


def _write_synthetic_run_dir(
    run_dir: Path,
    *,
    include_timeout: bool = False,
    include_unit_gpu_gap: bool = False,
    include_cartesian_disjoint_leaf: bool = False,
    tamper_summary_input_tokens: bool = False,
    tamper_token_mismatch: bool = False,
) -> Path:
    """Create a complete synthetic 3-2-1 run directory matching Group E summary.json contract."""
    run_dir.mkdir(parents=True, exist_ok=True)

    repeats_by_test_id: dict[str, int] = {
        "main/node-isolate/local/test-a": 2,
        "main/node-isolate/orchestrator/test-b": 1,
    }
    selected_leaves: list[dict[str, Any]] = [
        {
            "test_id": "main/node-isolate/local/test-a",
            "kind": "node-isolate",
            "applicable_variants": ["default"],
            "metrics": ["local-handle-choice"],
            "planned_repeats": 2,
        },
        {
            "test_id": "main/node-isolate/orchestrator/test-b",
            "kind": "node-isolate",
            "applicable_variants": ["default"],
            "metrics": ["orch-not-in-scope"],
            "planned_repeats": 1,
        },
    ]
    if include_unit_gpu_gap:
        repeats_by_test_id["chain/03"] = 1
        selected_leaves.append(
            {
                "test_id": "chain/03",
                "kind": "chain",
                "applicable_variants": ["default"],
                "metrics": [],
                "planned_repeats": 1,
            }
        )
    if include_cartesian_disjoint_leaf:
        repeats_by_test_id["main/node-isolate/local/disjoint-leaf"] = 1
        selected_leaves.append(
            {
                "test_id": "main/node-isolate/local/disjoint-leaf",
                "kind": "node-isolate",
                "applicable_variants": ["empty", "error"],
                "metrics": ["judge-local-answer", "judge-local-error"],
                "planned_repeats": 1,
            }
        )

    planned_runs_by_repeat: dict[str, int] = {}
    for leaf in selected_leaves:
        k = int(leaf["planned_repeats"])
        n_vars = len(leaf["applicable_variants"])
        for rep in range(1, k + 1):
            rk = str(rep)
            planned_runs_by_repeat[rk] = planned_runs_by_repeat.get(rk, 0) + n_vars
    planned_units_total = sum(planned_runs_by_repeat.values())
    sched_hash = compute_repeat_schedule_hash(
        repeat_schedule=DEFAULT_O06_REPEAT_SCHEDULE,
        repeat_schedule_version="1",
        promoted_to_3x=(),
        repeats_by_test_id=repeats_by_test_id,
    )

    manifest: dict[str, Any] = {
        "run_id": run_dir.name,
        "methodology_version": "0.5",
        "dataset_version": "0.5",
        "dataset_hash": "a" * 64,
        "repeat_schedule": DEFAULT_O06_REPEAT_SCHEDULE,
        "repeat_schedule_version": "1",
        "repeat_schedule_hash": sched_hash,
        "promoted_to_3x": [],
        "repeats_by_test_id": repeats_by_test_id,
        "planned_runs_by_repeat": planned_runs_by_repeat,
        "planned_units_total": planned_units_total,
        "planned_repeats": max(repeats_by_test_id.values()),
        "selection": {"selected_leaves": selected_leaves},
        "seeds": {tid: [100 + r for r in range(k)] for tid, k in repeats_by_test_id.items()},
        "pricing": {"gpu_hourly_rate_usd": 0.5, "currency": "USD", "rate_source": "RD-003"},
        "model": {
            "candidate_id": "qwen38-27b",
            "model_tag": DEFAULT_O06_MODEL_TAG,
            "version": DEFAULT_O06_MODEL_TAG,
            "runtime_tag_digest": DEFAULT_O06_TAG_DIGEST,
            "gguf_sha256": "33adc1230e22c8b7acfc075e4fdb0f115ce3d396c1494f7b623dea4d672660d7",
            "gguf_sha256_verified": True,
            "modelfile_path": "models/inference/qwen38-27b.Modelfile",
            "modelfile_sha256": "e2ef4ba0d86d59c831cc080254895f28afb24fe65feaea4ade7c9fae9e87445f",
            "build_hash": "9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e",
            "model_hash": "9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e",
            "ollama_version": OLLAMA_TARGET_VERSION,
            "renderer_name": "qwen3.8",
            "parser_name": "qwen3.5",
            "sampling_params": {
                "num_ctx": 65536,
                "num_predict": 8192,
                "max_input_tokens": 57344,
                "temperature": 1.0,
                "top_p": 0.95,
                "top_k": 20,
                "think": "low",
                "truncate": False,
            },
            "parameters": {
                "num_ctx": 65536,
                "num_predict": 8192,
                "max_input_tokens": 57344,
                "temperature": 1.0,
                "top_p": 0.95,
                "top_k": 20,
                "think": "low",
                "truncate": False,
                "seed": 1,
            },
            "canonical_compatible": True,
        },
        "provenance_gate": {
            "candidate_id": "qwen38-27b",
            "model_tag": DEFAULT_O06_MODEL_TAG,
            "runtime_tag_digest": DEFAULT_O06_TAG_DIGEST,
            "ollama_version": OLLAMA_TARGET_VERSION,
            "actual_renderer": "qwen3.8",
        },
    }

    # Build observations
    observations: list[dict[str, Any]] = []
    # Unit 1: local test-a r1 (ok, 1000 in, 200 out, ttft=400ms, gpu=10s)
    ev1 = _make_model_pair_events(
        scope_id="sess-a1",
        model_call_id="mc-1",
        role="local",
        repeat=1,
        test_id="main/node-isolate/local/test-a",
        local_in=1000,
        server_in=1001 if tamper_token_mismatch else 1000,
        eval_count=200,
        elapsed_ns=12_000_000_000,
        ttft_ns=400_000_000,
        gpu_time_ns=10_000_000_000,
    )
    observations.append(
        {
            "test_id": "main/node-isolate/local/test-a",
            "variant": "default",
            "repeat": 1,
            "kind": "node-isolate",
            "session_id": "sess-a1",
            "runtime_tag_digest": DEFAULT_O06_TAG_DIGEST,
            "new_events": ev1,
            "metric_observations": [
                {"metric": "local-handle-choice", "status": "pass", "variant": "default"}
            ],
            "judge_results": {},
            "gpu_measurement": {
                "gpu_seconds": 10.0,
                "gpu_complete": True,
                "gpu_source": "nvidia_smi_l40_100ms",
            },
        }
    )

    # Unit 2: local test-a r2 (ok, 2000 in, 300 out, ttft=800ms, gpu=20s)
    ev2 = _make_model_pair_events(
        scope_id="sess-a2",
        model_call_id="mc-2",
        role="local",
        repeat=2,
        test_id="main/node-isolate/local/test-a",
        local_in=2000,
        server_in=2000,
        eval_count=300,
        elapsed_ns=22_000_000_000,
        ttft_ns=800_000_000,
        gpu_time_ns=20_000_000_000,
    )
    observations.append(
        {
            "test_id": "main/node-isolate/local/test-a",
            "variant": "default",
            "repeat": 2,
            "kind": "node-isolate",
            "session_id": "sess-a2",
            "runtime_tag_digest": DEFAULT_O06_TAG_DIGEST,
            "new_events": ev2,
            "metric_observations": [
                {"metric": "local-handle-choice", "status": "pass", "variant": "default"}
            ],
            "judge_results": {},
            "gpu_measurement": {
                "gpu_seconds": 20.0,
                "gpu_complete": True,
                "gpu_source": "nvidia_smi_l40_100ms",
            },
        }
    )

    # Unit 3: orchestrator test-b r1 (either ok or timeout)
    ev3 = _make_model_pair_events(
        scope_id="sess-b1",
        model_call_id="mc-3",
        role="orchestrator",
        repeat=1,
        test_id="main/node-isolate/orchestrator/test-b",
        status="timeout" if include_timeout else "ok",
        local_in=5000,
        server_in=None if include_timeout else 5000,
        eval_count=None if include_timeout else 400,
        elapsed_ns=180_000_000_000 if include_timeout else 15_000_000_000,
        ttft_ns=None if include_timeout else 600_000_000,
        ttft_missing_reason="attempt_failed_timeout" if include_timeout else None,
        gpu_time_ns=178_000_000_000 if include_timeout else 14_000_000_000,
    )
    observations.append(
        {
            "test_id": "main/node-isolate/orchestrator/test-b",
            "variant": "default",
            "repeat": 1,
            "kind": "node-isolate",
            "session_id": "sess-b1",
            "runtime_tag_digest": DEFAULT_O06_TAG_DIGEST,
            "new_events": ev3,
            "metric_observations": [
                {"metric": "orch-not-in-scope", "status": "fail" if include_timeout else "pass", "variant": "default"}
            ],
            "judge_results": {},
            "gpu_measurement": {
                "gpu_seconds": 178.0 if include_timeout else 14.0,
                "gpu_complete": True,
                "gpu_source": "nvidia_smi_l40_100ms",
            },
        }
    )

    if include_unit_gpu_gap:
        observations.append(
            {
                "test_id": "chain/03",
                "variant": "default",
                "repeat": 1,
                "kind": "chain",
                "session_id": "err-210",
                "runtime_tag_digest": DEFAULT_O06_TAG_DIGEST,
                "runtime_error": "runtime_exception:TimeoutError:",
                "completeness": {"complete": False, "reason": "runtime_exception:TimeoutError:"},
                "new_events": [],
                "metric_observations": [
                    {"metric": "runtime", "status": "incomplete", "variant": "default"}
                ],
                "judge_results": {},
                "chain_report": None,
                "gpu_measurement": {
                    "gpu_seconds": None,
                    "gpu_complete": False,
                    "gpu_time_status": "unknown",
                    "gpu_sample_count": 12232,
                    "gpu_missing_reason": "gpu_sampler_not_attached",
                },
            }
        )

    if include_cartesian_disjoint_leaf:
        # Variant 'empty' emits judge-local-answer=pass; variant 'error' emits judge-local-error=pass.
        ev4 = _make_model_pair_events(
            scope_id="sess-d1",
            model_call_id="mc-4",
            role="local",
            repeat=1,
            test_id="main/node-isolate/local/disjoint-leaf",
            variant="empty",
            local_in=1500,
            server_in=1500,
            eval_count=100,
            elapsed_ns=8_000_000_000,
            ttft_ns=300_000_000,
            gpu_time_ns=7_000_000_000,
        )
        ev5 = _make_model_pair_events(
            scope_id="sess-d2",
            model_call_id="mc-5",
            role="local",
            repeat=1,
            test_id="main/node-isolate/local/disjoint-leaf",
            variant="error",
            local_in=1600,
            server_in=1600,
            eval_count=110,
            elapsed_ns=9_000_000_000,
            ttft_ns=350_000_000,
            gpu_time_ns=8_000_000_000,
        )
        observations.append(
            {
                "test_id": "main/node-isolate/local/disjoint-leaf",
                "variant": "empty",
                "repeat": 1,
                "kind": "node-isolate",
                "session_id": "sess-d1",
                "runtime_tag_digest": DEFAULT_O06_TAG_DIGEST,
                "new_events": ev4,
                "metric_observations": [
                    {"metric": "judge-local-answer", "status": "pass", "variant": "empty"}
                ],
                "judge_results": {"judge-local-answer": {"status": "pass"}},
                "gpu_measurement": {
                    "gpu_seconds": 7.0,
                    "gpu_complete": True,
                    "gpu_source": "nvidia_smi_l40_100ms",
                },
            }
        )
        observations.append(
            {
                "test_id": "main/node-isolate/local/disjoint-leaf",
                "variant": "error",
                "repeat": 1,
                "kind": "node-isolate",
                "session_id": "sess-d2",
                "runtime_tag_digest": DEFAULT_O06_TAG_DIGEST,
                "new_events": ev5,
                "metric_observations": [
                    {"metric": "judge-local-error", "status": "pass", "variant": "error"}
                ],
                "judge_results": {"judge-local-error": {"status": "pass"}},
                "gpu_measurement": {
                    "gpu_seconds": 8.0,
                    "gpu_complete": True,
                    "gpu_source": "nvidia_smi_l40_100ms",
                },
            }
        )

    # Compute consistent Group E summary.json values dynamically for this synthetic dataset
    all_fin = [
        ev["payload"]
        for obs in observations
        for ev in obs["new_events"]
        if ev["kind"] == "model.finished"
    ]
    phys_sends = len(all_fin)
    ok_fin = [p for p in all_fin if p["status"] == "ok"]
    ok_n = len(ok_fin)
    conf_in = sum(int(p["prompt_eval_count"]) for p in ok_fin)
    conf_out = sum(int(p["eval_count"]) for p in ok_fin)
    gpu_s_all = sum(int(p["gpu_time_ns"]) / 1e9 for p in all_fin)
    el_s_all = sum(int(p["elapsed_ns"]) / 1e9 for p in all_fin)
    eng_s_all = sum(int(p["total_duration"]) / 1e9 for p in ok_fin)
    ttft_vals_s = sorted(int(p["ttft_ns"]) / 1e9 for p in ok_fin)
    from stackhand.inference.baseline import compute_percentile

    ttft_p50 = compute_percentile(ttft_vals_s, 0.50)
    ttft_p95 = compute_percentile(ttft_vals_s, 0.95)
    judge_calls_tot = sum(len(obs.get("judge_results") or {}) for obs in observations)

    primary_metrics: dict[str, Any] = {
        "local-handle-choice": {
            "numerator": 2,
            "denominator": 2,
            "incomplete": 0,
            "value": 1.0,
        },
        "orch-not-in-scope": {
            "numerator": 0 if include_timeout else 1,
            "denominator": 1,
            "incomplete": 0,
            "value": 0.0 if include_timeout else 1.0,
        },
    }
    equal_weight_metrics: dict[str, Any] = {
        "local-handle-choice": {
            "applicable_tests": 1,
            "complete_tests": 1,
            "incomplete_tests": 0,
            "value": 1.0,
            "confirmed_value": 1.0,
            "by_test": [
                {
                    "test_id": "main/node-isolate/local/test-a",
                    "planned_repeats": 2,
                    "evaluated_repeats": 2,
                    "passed_repeats": 2,
                    "failed_repeats": 0,
                    "incomplete_repeats": 0,
                    "test_pass_rate": 1.0,
                    "repeat_outcomes": {"1": "pass", "2": "pass"},
                }
            ],
        },
        "orch-not-in-scope": {
            "applicable_tests": 1,
            "complete_tests": 1,
            "incomplete_tests": 0,
            "value": 0.0 if include_timeout else 1.0,
            "confirmed_value": 0.0 if include_timeout else 1.0,
            "by_test": [
                {
                    "test_id": "main/node-isolate/orchestrator/test-b",
                    "planned_repeats": 1,
                    "evaluated_repeats": 1,
                    "passed_repeats": 0 if include_timeout else 1,
                    "failed_repeats": 1 if include_timeout else 0,
                    "incomplete_repeats": 0,
                    "test_pass_rate": 0.0 if include_timeout else 1.0,
                    "repeat_outcomes": {"1": "fail" if include_timeout else "pass"},
                }
            ],
        },
    }
    r1_primary: dict[str, Any] = {
        "local-handle-choice": {"numerator": 1, "denominator": 1, "incomplete": 0, "value": 1.0},
        "orch-not-in-scope": {
            "numerator": 0 if include_timeout else 1,
            "denominator": 1,
            "incomplete": 0,
            "value": 0.0 if include_timeout else 1.0,
        },
    }
    if include_unit_gpu_gap:
        primary_metrics["runtime"] = {"numerator": 0, "denominator": 1, "incomplete": 1, "value": None}
        equal_weight_metrics["runtime"] = {
            "applicable_tests": 1,
            "complete_tests": 0,
            "incomplete_tests": 1,
            "value": None,
            "confirmed_value": None,
            "by_test": [
                {
                    "test_id": "chain/03",
                    "planned_repeats": 1,
                    "evaluated_repeats": 0,
                    "passed_repeats": 0,
                    "failed_repeats": 0,
                    "incomplete_repeats": 1,
                    "test_pass_rate": None,
                    "repeat_outcomes": {"1": "incomplete"},
                }
            ],
        }
        r1_primary["runtime"] = {"numerator": 0, "denominator": 1, "incomplete": 1, "value": None}

    if include_cartesian_disjoint_leaf:
        # Mimic Group E's leaf-level Cartesian expansion (empty+error expected for both metrics!)
        for m in ("judge-local-answer", "judge-local-error"):
            primary_metrics[m] = {"numerator": 0, "denominator": 1, "incomplete": 1, "value": None}
            r1_primary[m] = {"numerator": 0, "denominator": 1, "incomplete": 1, "value": None}
            equal_weight_metrics[m] = {
                "applicable_tests": 1,
                "complete_tests": 0,
                "incomplete_tests": 1,
                "value": None,
                "confirmed_value": None,
                "by_test": [
                    {
                        "test_id": "main/node-isolate/local/disjoint-leaf",
                        "planned_repeats": 1,
                        "evaluated_repeats": 0,
                        "passed_repeats": 0,
                        "failed_repeats": 0,
                        "incomplete_repeats": 1,
                        "test_pass_rate": None,
                        "repeat_outcomes": {"1": "incomplete"},
                    }
                ],
            }

    fmt_gap = (
        [{"scope_kind": "session", "scope_id": "err-210", "reason": "runtime_exception:TimeoutError:"}]
        if include_unit_gpu_gap
        else []
    )
    fmt_val = None if include_unit_gpu_gap else 1.0
    scopes_map: dict[str, Any] = {
        f"session:{obs['session_id']}": {"complete": obs["session_id"] != "err-210"}
        for obs in observations
    }

    r1_obs_list = [obs for obs in observations if obs["repeat"] == 1]
    r1_ok_fin = [
        ev["payload"]
        for obs in r1_obs_list
        for ev in obs["new_events"]
        if ev["kind"] == "model.finished" and ev["payload"]["status"] == "ok"
    ]

    summary: dict[str, Any] = {
        "run_id": run_dir.name,
        "coverage_status": "complete",
        "coverage": {
            "schedule_mode": DEFAULT_O06_REPEAT_SCHEDULE,
            "repeat_schedule": DEFAULT_O06_REPEAT_SCHEDULE,
            "repeat_schedule_hash": sched_hash,
            "planned_repeats": max(repeats_by_test_id.values()),
            "planned_runs_by_repeat": planned_runs_by_repeat,
            "planned_units_total": planned_units_total,
            "scheduled_completed_units": planned_units_total,
            "extra_unscheduled_units": 0,
            "completed_units": planned_units_total,
            "pending_judge_units": 0,
            "coverage_status": "complete",
        },
        "integrity": {
            "duplicate_events_collapsed": 0,
            "duplicate_observations_collapsed": 0,
            "conflicts": [],
            "scopes": scopes_map,
        },
        "series_digest_integrity": {
            "valid": True,
            "expected_digest": DEFAULT_O06_TAG_DIGEST,
            "observed_digests": [DEFAULT_O06_TAG_DIGEST],
            "violations": [],
        },
        "primary_metrics": primary_metrics,
        "equal_weight_metrics": equal_weight_metrics,
        "e2e_metrics": {},
        "format_metrics": {
            "fmt-json": {
                "confirmed_numerator": ok_n,
                "confirmed_denominator": ok_n,
                "value": fmt_val,
                "gaps": fmt_gap,
            },
            "fmt-schema": {
                "confirmed_numerator": ok_n,
                "confirmed_denominator": ok_n,
                "value": fmt_val,
                "gaps": fmt_gap,
            },
            "excluded_preflight_refusals": 0,
            "excluded_failed_sends": phys_sends - ok_n,
            "scripted_model_turns": 0,
        },
        "chains": {"total": 0, "passed": 0, "failed": 0, "incomplete": 0},
        "r1_only_slice": {
            "repeat": 1,
            "planned_units": planned_runs_by_repeat["1"],
            "completed_units": planned_runs_by_repeat["1"],
            "pending_judge_units": 0,
            "primary_metrics": r1_primary,
            "e2e_metrics": {},
            "format_metrics": {
                "fmt-json": {
                    "confirmed_numerator": len(r1_ok_fin),
                    "confirmed_denominator": len(r1_ok_fin),
                },
                "fmt-schema": {
                    "confirmed_numerator": len(r1_ok_fin),
                    "confirmed_denominator": len(r1_ok_fin),
                },
            },
            "chains": {"total": 0, "passed": 0, "failed": 0},
        },
        "extra_observations": {"count": 0, "items": []},
        "cost_and_latency": {
            "pricing": {"gpu_hourly_rate_usd": 0.5, "currency": "USD", "rate_source": "RD-003"},
            "judge_calls": judge_calls_tot,
            "cycle": {
                "logical_requests": phys_sends,
                "physical_sends": phys_sends,
                "replies_received": ok_n,
                "preflight_not_sent": 0,
                "unterminated_attempts": 0,
                "judge_calls": judge_calls_tot,
                "tokens": {
                    "confirmed_input_tokens": (conf_in + 1) if tamper_summary_input_tokens else conf_in,
                    "confirmed_output_tokens": conf_out,
                    "total_input_tokens": conf_in if ok_n == phys_sends else None,
                    "total_output_tokens": conf_out if ok_n == phys_sends else None,
                    "usage_coverage": {"label": f"{ok_n}/{phys_sends}"},
                },
                "duration": {
                    "confirmed_client_elapsed_s": el_s_all,
                    "diagnostic_engine_total_duration_s": eng_s_all,
                },
                "ttft": {
                    "sample_size": ok_n,
                    "excluded_count": phys_sends - ok_n,
                    "min_s": min(ttft_vals_s),
                    "p50_s": ttft_p50,
                    "p95_s": ttft_p95,
                    "max_s": max(ttft_vals_s),
                    "missing_reasons": ["attempt_failed_timeout"] if include_timeout else [],
                },
                "gpu": {
                    "measured_gpu_seconds": gpu_s_all,
                    "total_gpu_hours": gpu_s_all / 3600.0,
                    "total_cost_usd": gpu_s_all * 0.5 / 3600.0,
                    "gpu_coverage": {"label": f"{phys_sends}/{phys_sends}"},
                },
            },
            "extra_observations": {"physical_sends": 0},
            "latency": {
                "ttft": {
                    "sample_size": ok_n,
                    "p50_s": ttft_p50,
                    "p95_s": ttft_p95,
                }
            },
        },
        "first_pass_manual_verification": {
            "total_repeat1_verdicts": judge_calls_tot,
            "exported_verdicts_count": judge_calls_tot,
            "coverage_ratio": 1.0,
            "manual_review_summary": {"reviewed": 0, "pending_human_review": judge_calls_tot},
        },
    }

    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (run_dir / "observations.jsonl").write_text(
        "\n".join(json.dumps(obs) for obs in observations) + "\n",
        encoding="utf-8",
    )
    return run_dir


def test_o06_reconciliation_exports_pruned_from_package_root() -> None:
    """Wave I-15 reconciliation symbols live on o06_reconciliation, not stackhand.inference root."""
    for name in (
        "DEFAULT_O06_RECONCILIATION_JSON_FILENAME",
        "DEFAULT_O06_RECONCILIATION_MD_FILENAME",
        "O06_27B_README_MARKER",
        "O06_27B_README_END_MARKER",
        "build_o06_reconciliation",
        "compute_o06_ttft_reconciliation",
        "compute_o06_gpu_reconciliation",
        "verify_o06_manifest_and_params",
        "render_o06_reconciliation_markdown",
        "render_o06_readme_section",
        "write_o06_reconciliation_artifacts",
    ):
        assert hasattr(o06_mod, name), f"Missing export {name} on o06_reconciliation"
        assert not hasattr(inf, name), f"Stand-only export {name} should not be on stackhand.inference root"
    assert normalize_role_name("local") == "local_agent"
    assert normalize_role_name("orchestrator") == "orchestrator"
    assert normalize_run_dir_label("/tmp/some/o06-qwen38-27b") == "runs/o06-qwen38-27b"
    personal_prefix = "/" + "Users" + "/"
    with pytest.raises(ValueError, match="personal filesystem path|repo-relative"):
        normalize_run_dir_label("x", explicit_label=f"{personal_prefix}alice/runs/o06")


def test_manifest_schedule_and_params_strict_validation_rejects_drift(tmp_path: Path) -> None:
    """Strict 06.2 validation passes clean manifest and rejects temperature=0, stream=True, digest/hash drift."""
    run_dir = _write_synthetic_run_dir(tmp_path / "o06-clean")
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    obs = [json.loads(line) for line in (run_dir / "observations.jsonl").read_text(encoding="utf-8").splitlines()]

    res = verify_o06_manifest_and_params(manifest, obs)
    assert res["passed"] is True
    assert res["repeat_schedule"] == "3-2-1"
    assert res["hash_valid"] is True
    assert res["sampling_params"]["stream"] is False
    assert res["wire_sent_http_json_audit"]["stream_false_confirmed"] == 3

    # Temperature 0 rejected strictly
    bad_temp = json.loads(json.dumps(manifest))
    bad_temp["model"]["sampling_params"]["temperature"] = 0.0
    bad_temp["model"]["parameters"]["temperature"] = 0.0
    with pytest.raises(ValueError, match="temperature"):
        verify_o06_manifest_and_params(bad_temp, obs)

    # Wrong digest rejected strictly
    bad_digest = json.loads(json.dumps(manifest))
    bad_digest["model"]["runtime_tag_digest"] = "0" * 64
    with pytest.raises(ValueError, match="runtime_tag_digest"):
        verify_o06_manifest_and_params(bad_digest, obs)

    # Wire stream=True caught as failed check
    bad_obs = json.loads(json.dumps(obs))
    bad_obs[0]["new_events"][0]["payload"]["sent_http_json"]["stream"] = True
    res_stream = verify_o06_manifest_and_params(manifest, bad_obs)
    assert res_stream["passed"] is False
    assert res_stream["checks"]["stream_false"] is False
    assert res_stream["wire_sent_http_json_audit"]["stream_non_false_count"] == 1


def test_synthetic_end_to_end_reconciliation_passes_cleanly(tmp_path: Path) -> None:
    """Clean synthetic 3-2-1 run passes full cross-audit with 0 unexplained discrepancies & O-02-T09 parity."""
    run_dir = _write_synthetic_run_dir(tmp_path / "o06-syn")
    o02_path = tmp_path / "o02.json"
    o02_path.write_text(json.dumps(_make_synthetic_o02_report()), encoding="utf-8")

    report = build_o06_reconciliation(
        run_dir,
        run_dir_label="runs/o06-syn",
        o02_t09_report_path=o02_path,
    )
    audit = report["cross_audit_scoreboard"]
    assert audit["audit_passed"] is True
    assert audit["unexplained_discrepancy_count"] == 0
    assert audit["matched_checks"] == audit["total_checks"]

    assert report["sends_and_tokens"]["physical_sends"] == 3
    assert report["sends_and_tokens"]["ok_sends"] == 3
    assert report["sends_and_tokens"]["tokens"]["total_input_tokens"] == 8000
    assert report["sends_and_tokens"]["tokens"]["local_vs_server_parity"]["parity_passed"] is True
    assert report["ttft_reconciliation"]["invariants"]["passed"] is True
    assert report["ttft_reconciliation"]["o02_t09_parity"]["parity_passed"] is True
    assert report["ttft_reconciliation"]["overall"]["min_ms"] == 400.0
    assert report["ttft_reconciliation"]["overall"]["p50_ms"] == 600.0
    assert report["ttft_reconciliation"]["overall"]["max_ms"] == 800.0
    assert "local_agent" in report["sends_and_tokens"]["by_role"]
    assert report["gpu_and_cost_reconciliation"]["unit_level_invariant_6"]["coverage_complete"] is True
    assert report["gpu_and_cost_reconciliation"]["attempt_level"]["overall"]["total_gpu_seconds"] == pytest.approx(44.0)


def test_synthetic_timeout_and_unterminated_attempt_honesty(tmp_path: Path) -> None:
    """Timeouts force honest total_*_tokens=None & unmeasured TTFT; unterminated attempts force GPU None."""
    run_dir = _write_synthetic_run_dir(tmp_path / "o06-timeout", include_timeout=True)
    o02_path = tmp_path / "o02.json"
    o02_path.write_text(json.dumps(_make_synthetic_o02_report()), encoding="utf-8")

    report = build_o06_reconciliation(
        run_dir,
        run_dir_label="runs/o06-timeout",
        o02_t09_report_path=o02_path,
    )
    assert report["cross_audit_scoreboard"]["audit_passed"] is True
    st = report["sends_and_tokens"]
    assert st["physical_sends"] == 3
    assert st["ok_sends"] == 2
    assert st["timeout_sends"] == 1
    assert st["tokens"]["confirmed_input_tokens"] == 3000
    assert st["tokens"]["total_input_tokens"] is None
    assert st["tokens"]["total_output_tokens"] is None
    assert st["tokens"]["local_input_tokens_on_non_ok_sends"] == 5000
    assert st["tokens"]["local_input_tokens_all_sends"] == 8000
    assert st["tokens"]["local_vs_server_parity"]["exact_matches"] == 2
    assert st["tokens"]["local_vs_server_parity"]["mismatches"] == 0
    assert len(st["non_ok_attempts"]) == 1
    assert st["non_ok_attempts"][0]["status"] == "timeout"
    assert st["non_ok_attempts"][0]["ttft_ns"] is None
    assert st["non_ok_attempts"][0]["ttft_missing_reason"] == "attempt_failed_timeout"

    tt = report["ttft_reconciliation"]
    assert tt["invariants"]["passed"] is True
    assert tt["invariants"]["engine_duration_substituted_count"] == 0
    assert tt["overall"]["coverage_label"] == "2/3"
    assert tt["overall"]["missing_reasons"] == ["attempt_failed_timeout"]

    # Unterminated attempt (model.started without model.finished) lowers GPU coverage & forces total_cost_usd=None
    ok_ev = _make_model_pair_events(
        scope_id="s1", model_call_id="mc-1", role="local", repeat=1, test_id="t1"
    )
    unterm_ev = _make_model_pair_events(
        scope_id="s2", model_call_id="mc-2", role="orchestrator", repeat=1, test_id="t2", include_finished=False
    )
    from stackhand.inference.baseline import normalize_baseline_event

    norm_evs = [normalize_baseline_event(e, default_index=i) for i, e in enumerate(ok_ev + unterm_ev)]
    gpu_unterm = compute_o06_gpu_reconciliation([], norm_evs)
    assert gpu_unterm["attempt_level"]["unterminated_attempts_count"] == 1
    assert gpu_unterm["attempt_level"]["overall"]["coverage_label"] == "1/2"
    assert gpu_unterm["attempt_level"]["overall"]["coverage_complete"] is False
    assert gpu_unterm["attempt_level"]["overall"]["total_cost_usd"] is None


def test_synthetic_token_mismatch_detected(tmp_path: Path) -> None:
    """Any local input_tokens != server prompt_eval_count fails parity and fails audit_passed."""
    run_dir = _write_synthetic_run_dir(tmp_path / "o06-tok-mismatch", tamper_token_mismatch=True)
    o02_path = tmp_path / "o02.json"
    o02_path.write_text(json.dumps(_make_synthetic_o02_report()), encoding="utf-8")

    report = build_o06_reconciliation(
        run_dir,
        run_dir_label="runs/o06-tok-mismatch",
        o02_t09_report_path=o02_path,
    )
    parity = report["sends_and_tokens"]["tokens"]["local_vs_server_parity"]
    assert parity["mismatches"] == 1
    assert parity["parity_passed"] is False
    assert report["cross_audit_scoreboard"]["audit_passed"] is False


def test_synthetic_ttft_invariant_violations_and_engine_substitution_caught() -> None:
    """TTFT verifier catches delta drift, prompt_eval_duration equality, wrong clock, and elapsed overflow."""
    bad_evs = [
        BaselineEvent(
            event_id="s1",
            scope_kind="session",
            scope_id="s",
            seq=1,
            kind="model.started",
            role="orchestrator",
            model_call_id="mc-1",
            attempt_no=1,
            repeat=1,
            payload={},
        ),
        BaselineEvent(
            event_id="f1",
            scope_kind="session",
            scope_id="s",
            seq=2,
            kind="model.finished",
            role="orchestrator",
            model_call_id="mc-1",
            attempt_no=1,
            repeat=1,
            payload={
                "status": "ok",
                "elapsed_ns": 100_000_000,
                "ttft_start_monotonic_ns": 1_000_000_000,
                "ttft_first_token_monotonic_ns": 1_200_000_000,
                "ttft_ns": 250_000_000,  # wrong delta AND > elapsed_ns AND == prompt_eval_duration
                "prompt_eval_duration": 250_000_000,
                "total_duration": 250_000_000,
                "ttft_clock": "wall_clock",
                "ttft_measurer": "wrong_measurer",
                "ttft_missing_reason": "should_be_none",
            },
        ),
    ]
    res = compute_o06_ttft_reconciliation(bad_evs, o02_t09_report=_make_synthetic_o02_report())
    assert res["invariants"]["passed"] is False
    assert res["invariants"]["violations_count"] == 1
    failed = set(res["invariants"]["violations"][0]["failed_checks"])
    assert {
        "delta_exact",
        "within_0_to_elapsed_ns",
        "distinct_from_prompt_eval_duration",
        "distinct_from_total_duration",
        "clock_expected",
        "measurer_expected",
        "missing_reason_is_none",
    }.issubset(failed)
    assert res["o02_t09_parity"]["parity_passed"] is False


def test_synthetic_unit_vs_attempt_gpu_invariant6_honesty(tmp_path: Path) -> None:
    """1 timed-out unit with gpu_seconds=None forces unit-rollup total_cost_usd=None while attempts stay complete."""
    run_dir = _write_synthetic_run_dir(tmp_path / "o06-gpu-gap", include_unit_gpu_gap=True)
    o02_path = tmp_path / "o02.json"
    o02_path.write_text(json.dumps(_make_synthetic_o02_report()), encoding="utf-8")

    report = build_o06_reconciliation(
        run_dir,
        run_dir_label="runs/o06-gpu-gap",
        o02_t09_report_path=o02_path,
    )
    assert report["cross_audit_scoreboard"]["audit_passed"] is True
    assert report["cross_audit_scoreboard"]["unexplained_discrepancy_count"] == 0

    gpu = report["gpu_and_cost_reconciliation"]
    assert gpu["attempt_level"]["overall"]["coverage_label"] == "3/3"
    assert gpu["attempt_level"]["overall"]["coverage_complete"] is True
    assert gpu["attempt_level"]["overall"]["total_cost_usd"] == pytest.approx(44.0 * 0.5 / 3600.0)
    assert gpu["engine_durations_non_substitute"]["is_gpu_occupancy_substitute"] is False

    u6 = gpu["unit_level_invariant_6"]
    assert u6["coverage_label"] == "3/4"
    assert u6["coverage_complete"] is False
    assert u6["total_gpu_seconds"] is None
    assert u6["total_cost_usd"] is None
    assert u6["known_gpu_seconds"] == pytest.approx(44.0)
    assert u6["incomplete_units"][0]["test_id"] == "chain/03"
    assert u6["incomplete_units"][0]["gpu_sample_count"] == 12232

    note_ids = {n["id"] for n in report["cross_audit_scoreboard"]["explained_definitional_notes"]}
    assert "gpu_attempt_level_vs_unit_level_invariant_6" in note_ids
    assert "format_scope_incomplete_honest_null" in note_ids
    assert "chains_runtime_timeout_omits_chain_report" in note_ids


def test_synthetic_cartesian_variant_metric_note_and_zero_unexplained(tmp_path: Path) -> None:
    """Multi-variant leaf disjoint metrics reconcile with 0 unexplained discrepancies and transparent note."""
    run_dir = _write_synthetic_run_dir(
        tmp_path / "o06-cartesian",
        include_cartesian_disjoint_leaf=True,
    )
    o02_path = tmp_path / "o02.json"
    o02_path.write_text(json.dumps(_make_synthetic_o02_report()), encoding="utf-8")

    report = build_o06_reconciliation(
        run_dir,
        run_dir_label="runs/o06-cartesian",
        o02_t09_report_path=o02_path,
    )
    audit = report["cross_audit_scoreboard"]
    assert audit["audit_passed"] is True
    assert audit["unexplained_discrepancy_count"] == 0

    cart_notes = [
        n
        for n in audit["explained_definitional_notes"]
        if n["id"] == "group_e_leaf_cartesian_variant_metric_expansion"
    ]
    assert len(cart_notes) == 1
    affected = {m["metric"]: m for m in cart_notes[0]["affected_metrics"]}
    assert set(affected.keys()) == {"judge-local-answer", "judge-local-error"}
    assert affected["judge-local-answer"]["group_e_summary_equal_weight"]["value"] is None
    assert affected["judge-local-answer"]["group_i_observed_variant_equal_weight"]["value"] == 1.0


def test_synthetic_summary_discrepancy_causes_audit_fail(tmp_path: Path) -> None:
    """Any real mismatch between observations.jsonl and summary.json fails audit_passed cleanly."""
    run_dir = _write_synthetic_run_dir(tmp_path / "o06-bad-summary", tamper_summary_input_tokens=True)
    o02_path = tmp_path / "o02.json"
    o02_path.write_text(json.dumps(_make_synthetic_o02_report()), encoding="utf-8")

    report = build_o06_reconciliation(
        run_dir,
        run_dir_label="runs/o06-bad-summary",
        o02_t09_report_path=o02_path,
    )
    audit = report["cross_audit_scoreboard"]
    assert audit["audit_passed"] is False
    assert audit["unexplained_discrepancy_count"] >= 1
    assert any(
        d["scope"] == "cycle.tokens.confirmed_input_tokens"
        for d in audit["unexplained_discrepancies"]
    )


def test_write_artifacts_rejects_public_ip_personal_path_and_secrets(tmp_path: Path) -> None:
    """Zero-leak gate blocks writing any artifact containing public IPv4, personal path, or PEM key."""
    run_dir = _write_synthetic_run_dir(tmp_path / "o06-leak")
    o02_path = tmp_path / "o02.json"
    o02_path.write_text(json.dumps(_make_synthetic_o02_report()), encoding="utf-8")
    base_report = build_o06_reconciliation(
        run_dir,
        run_dir_label="runs/o06-leak",
        o02_t09_report_path=o02_path,
    )

    out_dir = tmp_path / "out"
    bad_ip = json.loads(json.dumps(base_report))
    octets = (93, 184, 216, 34)
    bad_ip["metadata"]["leak_ip"] = f"{octets[0]}.{octets[1]}.{octets[2]}.{octets[3]}"
    with pytest.raises(ValueError, match="IPv4"):
        write_o06_reconciliation_artifacts(bad_ip, out_dir)
    assert not (out_dir / DEFAULT_O06_RECONCILIATION_JSON_FILENAME).exists()

    bad_path = json.loads(json.dumps(base_report))
    bad_path["metadata"]["leak_path"] = "/" + "Users" + "/alice/secret/run"
    with pytest.raises(ValueError, match="personal filesystem path"):
        write_o06_reconciliation_artifacts(bad_path, out_dir)
    assert not (out_dir / DEFAULT_O06_RECONCILIATION_JSON_FILENAME).exists()

    bad_pem = json.loads(json.dumps(base_report))
    bad_pem["metadata"]["leak_pem"] = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\nabc"
    with pytest.raises((ValueError, SecretLeakageError)):
        write_o06_reconciliation_artifacts(bad_pem, out_dir)
    assert not (out_dir / DEFAULT_O06_RECONCILIATION_JSON_FILENAME).exists()


def test_readme_upsert_idempotent_and_preserves_all_prior_sections(tmp_path: Path) -> None:
    """README upsert preserves all 5 prior sections byte-for-byte and is idempotent on repeat writes."""
    run_dir = _write_synthetic_run_dir(tmp_path / "o06-readme")
    o02_path = tmp_path / "o02.json"
    o02_path.write_text(json.dumps(_make_synthetic_o02_report()), encoding="utf-8")
    report = build_o06_reconciliation(
        run_dir,
        run_dir_label="runs/o06-readme",
        o02_t09_report_path=o02_path,
    )

    out_dir = tmp_path / "reports"
    out_dir.mkdir()
    prior_readme = (STAND_REPORTS_DIR / "README.md").read_text(encoding="utf-8")
    # Extract everything before O06 section so we test fresh insertion on existing 5 sections
    cut_idx = prior_readme.find(O06_27B_README_MARKER)
    five_sections_only = (prior_readme[:cut_idx].rstrip() + "\n") if cut_idx != -1 else prior_readme
    (out_dir / "README.md").write_text(five_sections_only, encoding="utf-8")

    write_o06_reconciliation_artifacts(report, out_dir)
    first_readme = (out_dir / "README.md").read_text(encoding="utf-8")
    assert first_readme.startswith(five_sections_only.rstrip())
    assert first_readme.count(O06_27B_README_MARKER) == 1
    assert first_readme.count(O06_27B_README_END_MARKER) == 1

    write_o06_reconciliation_artifacts(report, out_dir)
    second_readme = (out_dir / "README.md").read_text(encoding="utf-8")
    assert second_readme == first_readme


def test_cli_normalizes_external_run_dir_without_personal_path_leak(tmp_path: Path) -> None:
    """CLI writes clean repo-relative run labels even when --run-dir is an absolute path."""
    run_dir = _write_synthetic_run_dir(tmp_path / "o06-cli-demo")
    o02_path = tmp_path / "o02.json"
    o02_path.write_text(json.dumps(_make_synthetic_o02_report()), encoding="utf-8")
    out_dir = tmp_path / "cli_out"

    rc = main(
        [
            "--run-dir",
            str(run_dir),
            "--o02-t09-report",
            str(o02_path),
            "--output-dir",
            str(out_dir),
        ]
    )
    assert rc == 0
    doc = json.loads((out_dir / DEFAULT_O06_RECONCILIATION_JSON_FILENAME).read_text(encoding="utf-8"))
    assert doc["metadata"]["source_files"]["run_dir"] == "runs/o06-cli-demo"
    assert_artifact_clean(doc, context="cli_json")


def test_persisted_o06_27b_reconciliation_artifacts_verified_and_sanitized() -> None:
    """Wave I-15 offline gate: verify persisted o06_27b_reconciliation.{json,md}, README & intact prior reports."""
    json_path = STAND_REPORTS_DIR / DEFAULT_O06_RECONCILIATION_JSON_FILENAME
    md_path = STAND_REPORTS_DIR / DEFAULT_O06_RECONCILIATION_MD_FILENAME
    o02_path = STAND_REPORTS_DIR / DEFAULT_O02_T09_JSON_FILENAME
    readme_path = STAND_REPORTS_DIR / "README.md"

    assert json_path.is_file(), f"Missing persisted O-06 reconciliation JSON: {json_path}"
    assert md_path.is_file(), f"Missing persisted O-06 reconciliation Markdown: {md_path}"
    assert o02_path.is_file(), f"Missing O-02-T09 live TTFT report: {o02_path}"
    assert readme_path.is_file(), f"Missing stand_reports README: {readme_path}"

    # All earlier stand reports remain present and intact.
    for legacy_file in (
        "adr008_baseline_analysis.json",
        "adr008_baseline_analysis.md",
        "adr008_e19_a10_analysis.json",
        "adr008_e19_a10_analysis.md",
        "o02_t09_live_ttft_report.json",
        "o02_t09_live_ttft_report.md",
        "i11_live_paths.json",
        "qwen38-27b.json",
        "qwen36-35b-a3b.json",
        "qwen36-35b-a3b-r38.json",
        "stand_verification_report.json",
    ):
        assert (STAND_REPORTS_DIR / legacy_file).is_file(), f"Earlier stand report missing: {legacy_file}"

    forbidden_ips = collect_forbidden_public_ips(REPO_ROOT)
    raw_json_text = json_path.read_text(encoding="utf-8")
    md_text = md_path.read_text(encoding="utf-8")
    readme_text = readme_path.read_text(encoding="utf-8")
    doc: dict[str, Any] = json.loads(raw_json_text)
    o02_doc: dict[str, Any] = json.loads(o02_path.read_text(encoding="utf-8"))

    # 1. Zero secrets, zero public IPv4s, zero personal paths across all persisted files.
    assert_artifact_clean(doc, forbidden_public_ips=forbidden_ips, context="persisted_o06_json")
    assert_artifact_clean(raw_json_text, forbidden_public_ips=forbidden_ips, context="persisted_o06_json_text")
    assert_artifact_clean(md_text, forbidden_public_ips=forbidden_ips, context="persisted_o06_md")
    assert_artifact_clean(readme_text, forbidden_public_ips=forbidden_ips, context="persisted_readme")
    personal_prefix = "/" + "Users" + "/"
    assert personal_prefix not in raw_json_text
    assert personal_prefix not in md_text
    assert personal_prefix not in readme_text

    # 2. README preserves all 5 earlier sections + exactly 1 Wave I-15 section.
    for marker in (
        I5_STAND_CHECK_README_MARKER,
        I11_README_MARKER,
        I12_README_MARKER,
        I12_E19_A10_README_MARKER,
        O02_T09_README_MARKER,
        O06_27B_README_MARKER,
        O06_27B_README_END_MARKER,
    ):
        assert readme_text.count(marker) == 1, f"Expected marker {marker!r} once in README.md"

    # 3. Cross-audit scoreboard verdict (all 10 sections, 0 unexplained discrepancies).
    audit = doc["cross_audit_scoreboard"]
    assert audit["audit_passed"] is True
    assert audit["unexplained_discrepancy_count"] == 0
    assert audit["unexplained_discrepancies"] == []
    assert audit["total_checks"] == 2801
    assert audit["matched_checks"] == 2801
    assert audit["sections_audited"] == [
        "chains",
        "cost_and_latency",
        "coverage",
        "e2e_metrics",
        "equal_weight_metrics",
        "extra_observations",
        "format_metrics",
        "integrity",
        "primary_metrics",
        "r1_only_slice",
    ]

    # 4. Strict 06.2 manifest schedule & parameters.
    mp = doc["manifest_and_params_06_2"]
    assert mp["passed"] is True
    assert mp["repeat_schedule"] == "3-2-1"
    assert mp["hash_valid"] is True
    assert mp["repeat_schedule_hash"] == "75f548058db188f3a2ae4a0bf1a1cdfe81624112f9109f1fb41748f091d7bcd3"
    assert mp["planned_runs_by_repeat"] == {"1": 215, "2": 199, "3": 75}
    assert mp["planned_units_total"] == 489
    assert mp["model_tag"] == DEFAULT_O06_MODEL_TAG
    assert mp["runtime_tag_digest"] == DEFAULT_O06_TAG_DIGEST
    assert mp["ollama_version"] == OLLAMA_TARGET_VERSION
    sp = mp["sampling_params"]
    assert sp["temperature"] == 1.0
    assert sp["top_p"] == 0.95
    assert sp["top_k"] == 20
    assert sp["num_ctx"] == 65536
    assert sp["num_predict"] == 8192
    assert sp["think"] == "low"
    assert sp["truncate"] is False
    assert sp["stream"] is False

    # 5. Single-digest series integrity & unit coverage.
    si = doc["series_integrity"]
    assert si["series_valid"] is True
    assert si["single_digest_verified"] is True
    assert si["observed_unit_digests"] == [DEFAULT_O06_TAG_DIGEST]
    assert si["violations_count"] == 0
    assert si["fixture_sends"] == 0

    cov = doc["unit_coverage"]
    assert cov["observed_units_by_repeat"] == {"1": 215, "2": 199, "3": 75}
    assert cov["scheduled_completed_units"] == 489
    assert cov["extra_observations_count"] == 0
    assert cov["pending_judge_units"] == 0
    assert cov["coverage_status"] == "complete"

    # 6. Physical sends, tokens, local<->server parity & timeout honesty.
    st = doc["sends_and_tokens"]
    assert st["physical_sends"] == 2158
    assert st["ok_sends"] == 2156
    assert st["timeout_sends"] == 2
    assert st["preflight_not_sent"] == 0
    assert st["unterminated_attempts"] == 0
    assert st["judge_calls"] == 320
    tok = st["tokens"]
    assert tok["confirmed_input_tokens"] == 21_761_545
    assert tok["confirmed_output_tokens"] == 858_435
    assert tok["total_input_tokens"] is None
    assert tok["total_output_tokens"] is None
    assert tok["usage_coverage"]["label"] == "2156/2158"
    assert tok["local_vs_server_parity"]["exact_matches"] == 2156
    assert tok["local_vs_server_parity"]["mismatches"] == 0
    assert tok["local_vs_server_parity"]["parity_passed"] is True
    assert tok["local_input_tokens_on_non_ok_sends"] == 11_248
    assert tok["local_input_tokens_all_sends"] == 21_772_793
    assert len(st["non_ok_attempts"]) == 2
    assert {a["test_id"] for a in st["non_ok_attempts"]} == {
        "main/e2e/not-in-scope-orch/02-too-many-servers",
        "main/node-isolate/orchestrator/not-in-scope/03-too-many-servers",
    }

    # 7. Live server TTFT distribution & O-02-T09 parity.
    tt = doc["ttft_reconciliation"]
    assert tt["invariants"]["passed"] is True
    assert tt["invariants"]["measured_sends"] == 2156
    assert tt["invariants"]["unmeasured_sends"] == 2
    assert tt["invariants"]["engine_duration_substituted_count"] == 0
    assert tt["invariants"]["violations_count"] == 0
    tt_all = tt["overall"]
    assert tt_all["coverage_label"] == "2156/2158"
    assert tt_all["missing_reasons"] == ["attempt_failed_timeout"]
    assert tt_all["min_ns"] == 170_476_437
    assert tt_all["max_ns"] == 83_237_849_797
    assert tt_all["p50_ms"] == pytest.approx(1794.293, abs=1e-3)
    assert tt_all["p95_ms"] == pytest.approx(11365.251, abs=1e-3)
    assert set(tt["by_role"].keys()) == set(CANONICAL_ROLE_KEYS)
    assert set(tt["by_repeat"].keys()) == {"1", "2", "3"}

    o02_p = tt["o02_t09_parity"]
    assert o02_p["parity_passed"] is True
    assert o02_p["ttft_clock_parity"] is True
    assert o02_p["ttft_measurer_parity"] is True
    assert o02_p["o02_t09_ttft_clock"] == o02_doc["stand_config"]["expected_ttft_clock"]
    assert o02_p["o02_t09_ttft_measurer"] == o02_doc["stand_config"]["expected_ttft_measurer"]

    # 8. Dual-view hardware GPU occupancy & Invariant 6 honesty.
    gpu = doc["gpu_and_cost_reconciliation"]
    att_overall = gpu["attempt_level"]["overall"]
    assert att_overall["coverage_label"] == "2158/2158"
    assert att_overall["coverage_complete"] is True
    assert att_overall["gpu_measurement_source"] == "nvidia_smi_l40_100ms"
    assert att_overall["total_gpu_seconds"] == pytest.approx(42191.408627, abs=1e-3)
    assert att_overall["total_gpu_hours"] == pytest.approx(11.71983573, abs=1e-5)
    assert att_overall["total_cost_usd"] == pytest.approx(5.859918, abs=1e-4)
    assert gpu["engine_durations_non_substitute"]["is_gpu_occupancy_substitute"] is False
    assert gpu["summary_gpu_reconciliation"]["attempt_level_matches_summary"] is True

    u6 = gpu["unit_level_invariant_6"]
    assert u6["coverage_label"] == "488/489"
    assert u6["coverage_complete"] is False
    assert u6["total_gpu_seconds"] is None
    assert u6["total_cost_usd"] is None
    assert u6["known_gpu_seconds"] == pytest.approx(42191.408627, abs=1e-3)
    assert u6["known_cost_usd"] == pytest.approx(5.859918, abs=1e-4)
    assert len(u6["incomplete_units"]) == 1
    assert u6["incomplete_units"][0]["test_id"] == "chain/03"
    assert u6["incomplete_units"][0]["repeat"] == 1

    # 9. Format metrics parity & honest None.
    fmt = doc["format_metrics_reconciliation"]
    assert fmt["fmt_json"]["confirmed_numerator"] == 2008
    assert fmt["fmt_json"]["confirmed_denominator"] == 2156
    assert fmt["fmt_json"]["confirmed_pct"] == 93.14
    assert fmt["fmt_json"]["honest_value"] is None
    assert fmt["fmt_json"]["confirmed_below_99_target"] is True
    assert fmt["fmt_json"]["confirmed_below_97_alert"] is True

    assert fmt["fmt_schema"]["confirmed_numerator"] == 2004
    assert fmt["fmt_schema"]["confirmed_denominator"] == 2156
    assert fmt["fmt_schema"]["confirmed_pct"] == 92.95
    assert fmt["fmt_schema"]["honest_value"] is None
    assert fmt["fmt_schema"]["confirmed_below_99_target"] is True
    assert fmt["fmt_schema"]["confirmed_below_97_alert"] is True


def _write_synthetic_closed_holdout_run_dir(
    run_dir: Path,
    *,
    compact_observations_wire: bool = True,
    write_bundles: bool = True,
    tamper_bundle_sha256: bool = False,
    tamper_contamination: bool = False,
) -> tuple[Path, str]:
    """Create a complete synthetic 3-repeat closed-holdout run dir (2 tests × 3 repeats = 6 units)."""
    run_dir.mkdir(parents=True, exist_ok=True)
    test_ids = (
        "holdout/e2e/syn-a/01-case",
        "holdout/e2e/syn-b/01-case",
    )
    repeats_by_test_id = {tid: 3 for tid in test_ids}
    selected_leaves = [
        {
            "test_id": tid,
            "kind": "e2e",
            "applicable_variants": ["default"],
            "metrics": [],
            "planned_repeats": 3,
        }
        for tid in test_ids
    ]
    planned_runs_by_repeat = {"1": 2, "2": 2, "3": 2}
    planned_units_total = 6
    sched_hash = compute_repeat_schedule_hash(
        repeat_schedule=DEFAULT_O06_REPEAT_SCHEDULE,
        repeat_schedule_version=DEFAULT_O06_HOLDOUT_SCHEDULE_VERSION,
        promoted_to_3x=(),
        repeats_by_test_id=repeats_by_test_id,
    )

    manifest: dict[str, Any] = {
        "run_id": run_dir.name,
        "methodology_version": "0.5",
        "dataset_version": "0.5",
        "dataset_hash": "b" * 64,
        "split": DEFAULT_O06_HOLDOUT_SPLIT,
        "dataset_split": DEFAULT_O06_HOLDOUT_SPLIT,
        "holdout_registry_version": DEFAULT_O06_HOLDOUT_SCHEDULE_VERSION,
        "holdout_contamination_report": {
            "ok": not tamper_contamination,
            "has_custom_registry": True,
            "exact_id_overlaps": ["overlap-1"] if tamper_contamination else [],
            "exact_hash_overlaps": [],
            "near_duplicate_matches": [],
            "missing_registry_ids": [],
            "reasons": ["contaminated"] if tamper_contamination else [],
        },
        "repeat_schedule": DEFAULT_O06_REPEAT_SCHEDULE,
        "repeat_schedule_version": DEFAULT_O06_HOLDOUT_SCHEDULE_VERSION,
        "repeat_schedule_hash": sched_hash,
        "promoted_to_3x": [],
        "repeats_by_test_id": repeats_by_test_id,
        "planned_runs_by_repeat": planned_runs_by_repeat,
        "planned_units_total": planned_units_total,
        "planned_repeats": 3,
        "selection": {"selected_leaves": selected_leaves},
        "seeds": {tid: {"1": 101, "2": 102, "3": 103} for tid in test_ids},
        "pricing": {"gpu_hourly_rate_usd": 0.5, "currency": "USD", "rate_source": "RD-003"},
        "model": {
            "candidate_id": "qwen38-27b",
            "model_tag": DEFAULT_O06_MODEL_TAG,
            "version": DEFAULT_O06_MODEL_TAG,
            "runtime_tag_digest": DEFAULT_O06_TAG_DIGEST,
            "gguf_sha256": "33adc1230e22c8b7acfc075e4fdb0f115ce3d396c1494f7b623dea4d672660d7",
            "gguf_sha256_verified": True,
            "modelfile_path": "models/inference/qwen38-27b.Modelfile",
            "modelfile_sha256": "e2ef4ba0d86d59c831cc080254895f28afb24fe65feaea4ade7c9fae9e87445f",
            "build_hash": "9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e",
            "model_hash": "9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e",
            "ollama_version": OLLAMA_TARGET_VERSION,
            "renderer_name": "qwen3.8",
            "parser_name": "qwen3.5",
            "sampling_params": {
                "num_ctx": 65536,
                "num_predict": 8192,
                "max_input_tokens": 57344,
                "temperature": 1.0,
                "top_p": 0.95,
                "top_k": 20,
                "think": "low",
                "truncate": False,
            },
            "parameters": {
                "num_ctx": 65536,
                "num_predict": 8192,
                "max_input_tokens": 57344,
                "temperature": 1.0,
                "top_p": 0.95,
                "top_k": 20,
                "think": "low",
                "truncate": False,
                "seed": 1,
            },
            "canonical_compatible": True,
        },
        "provenance_gate": {
            "candidate_id": "qwen38-27b",
            "model_tag": DEFAULT_O06_MODEL_TAG,
            "runtime_tag_digest": DEFAULT_O06_TAG_DIGEST,
            "ollama_version": OLLAMA_TARGET_VERSION,
            "actual_renderer": "qwen3.8",
        },
    }

    observations: list[dict[str, Any]] = []
    bundles_root = run_dir / "bundles"
    if write_bundles:
        bundles_root.mkdir(parents=True, exist_ok=True)

    # Outcome matrix: syn-a passes e2e-expected-state on R1/R2/R3; syn-b passes on R1 only -> 4/6 (66.67%)
    expected_state_pass = {
        ("holdout/e2e/syn-a/01-case", 1): True,
        ("holdout/e2e/syn-a/01-case", 2): True,
        ("holdout/e2e/syn-a/01-case", 3): True,
        ("holdout/e2e/syn-b/01-case", 1): True,
        ("holdout/e2e/syn-b/01-case", 2): False,
        ("holdout/e2e/syn-b/01-case", 3): False,
    }

    call_idx = 0
    for tid in test_ids:
        for rep in (1, 2, 3):
            call_idx += 1
            sid = f"ho-sess-{call_idx}"
            role = "orchestrator" if tid.endswith("syn-a/01-case") else "local_agent"
            full_evs = _make_model_pair_events(
                scope_id=sid,
                model_call_id=f"mc-{call_idx}",
                role=role,
                repeat=rep,
                test_id=tid,
                local_in=1000 * call_idx,
                server_in=1000 * call_idx,
                eval_count=100 * call_idx,
                elapsed_ns=10_000_000_000,
                ttft_ns=500_000_000 * call_idx,
                gpu_time_ns=8_000_000_000,
                fmt_valid=(call_idx != 6),  # 5/6 valid format
            )
            req_sha = f"{call_idx:064x}"
            full_evs[0]["payload"]["request_body_sha256"] = req_sha

            if write_bundles:
                bdir = bundles_root / f"bundle-{call_idx}"
                bdir.mkdir(parents=True, exist_ok=True)
                bundle_evs = json.loads(json.dumps(full_evs))
                if tamper_bundle_sha256 and call_idx == 1:
                    bundle_evs[0]["payload"]["request_body_sha256"] = "f" * 64
                (bdir / "events.json").write_text(json.dumps(bundle_evs), encoding="utf-8")

            obs_evs = json.loads(json.dumps(full_evs))
            if compact_observations_wire:
                obs_evs[0]["payload"]["sent_http_json"] = {
                    "model": DEFAULT_O06_MODEL_TAG,
                    "messages_count": 2,
                    "tools_count": 3,
                    "sha256": req_sha,
                }

            es_status = "pass" if expected_state_pass[(tid, rep)] else "fail"
            observations.append(
                {
                    "test_id": tid,
                    "variant": "default",
                    "repeat": rep,
                    "kind": "e2e",
                    "split": DEFAULT_O06_HOLDOUT_SPLIT,
                    "is_closed_holdout": True,
                    "session_id": sid,
                    "runtime_tag_digest": DEFAULT_O06_TAG_DIGEST,
                    "new_events": obs_evs,
                    "metric_observations": [
                        {"metric": "e2e-expected-state", "status": es_status, "variant": "default"},
                        {"metric": "e2e", "status": "fail", "variant": "default"},
                    ],
                    "judge_results": {},
                    "gpu_measurement": {
                        "gpu_seconds": 8.0,
                        "gpu_complete": True,
                        "gpu_source": "nvidia_smi_l40_100ms",
                    },
                }
            )

    all_fin = [
        ev["payload"]
        for obs in observations
        for ev in obs["new_events"]
        if ev["kind"] == "model.finished"
    ]
    from stackhand.inference.baseline import compute_percentile

    conf_in = sum(int(p["prompt_eval_count"]) for p in all_fin)
    conf_out = sum(int(p["eval_count"]) for p in all_fin)
    gpu_s = sum(int(p["gpu_time_ns"]) / 1e9 for p in all_fin)
    el_s = sum(int(p["elapsed_ns"]) / 1e9 for p in all_fin)
    eng_s = sum(int(p["total_duration"]) / 1e9 for p in all_fin)
    ttft_s = sorted(int(p["ttft_ns"]) / 1e9 for p in all_fin)
    ttft_p50 = compute_percentile(ttft_s, 0.50)
    ttft_p95 = compute_percentile(ttft_s, 0.95)
    fmt_pass = sum(1 for p in all_fin if p["fmt_json"] == 1)
    r1_fin = [
        ev["payload"]
        for obs in observations
        if obs["repeat"] == 1
        for ev in obs["new_events"]
        if ev["kind"] == "model.finished"
    ]
    r1_fmt_pass = sum(1 for p in r1_fin if p["fmt_json"] == 1)

    summary: dict[str, Any] = {
        "run_id": run_dir.name,
        "split": DEFAULT_O06_HOLDOUT_SPLIT,
        "dataset_split": DEFAULT_O06_HOLDOUT_SPLIT,
        "coverage_status": "complete",
        "coverage": {
            "schedule_mode": DEFAULT_O06_REPEAT_SCHEDULE,
            "repeat_schedule": DEFAULT_O06_REPEAT_SCHEDULE,
            "repeat_schedule_version": DEFAULT_O06_HOLDOUT_SCHEDULE_VERSION,
            "repeat_schedule_hash": sched_hash,
            "planned_repeats": 3,
            "planned_runs_by_repeat": planned_runs_by_repeat,
            "planned_units_total": planned_units_total,
            "scheduled_completed_units": planned_units_total,
            "extra_unscheduled_units": 0,
            "completed_units": planned_units_total,
            "pending_judge_units": 0,
            "coverage_status": "complete",
        },
        "plan_vs_fact": {
            "planned_count": 6,
            "fact_count": 6,
            "matched_count": 6,
            "missing_count": 0,
            "mismatched_count": 0,
            "extra_count": 0,
            "conflict_count": 0,
            "invalid_plan_count": 0,
            "invalid_fact_count": 0,
        },
        "integrity": {
            "duplicate_events_collapsed": 0,
            "duplicate_observations_collapsed": 0,
            "conflicts": [],
            "scopes": {f"session:{obs['session_id']}": {"complete": True} for obs in observations},
        },
        "series_digest_integrity": {
            "valid": True,
            "expected_digest": DEFAULT_O06_TAG_DIGEST,
            "observed_digests": [DEFAULT_O06_TAG_DIGEST],
            "violations": [],
        },
        "primary_metrics": {},
        "e2e_metrics": {
            "e2e": {"numerator": 0, "denominator": 6, "incomplete": 0, "value": 0.0},
            "e2e-expected-state": {"numerator": 4, "denominator": 6, "incomplete": 0, "value": 4.0 / 6.0},
        },
        "equal_weight_metrics": {
            "e2e": {
                "applicable_tests": 2,
                "complete_tests": 2,
                "incomplete_tests": 0,
                "value": 0.0,
                "confirmed_value": 0.0,
                "by_test": [
                    {
                        "test_id": tid,
                        "planned_repeats": 3,
                        "evaluated_repeats": 3,
                        "passed_repeats": 0,
                        "failed_repeats": 3,
                        "incomplete_repeats": 0,
                        "test_pass_rate": 0.0,
                        "repeat_outcomes": {"1": "fail", "2": "fail", "3": "fail"},
                    }
                    for tid in test_ids
                ],
            },
            "e2e-expected-state": {
                "applicable_tests": 2,
                "complete_tests": 2,
                "incomplete_tests": 0,
                "value": 4.0 / 6.0,
                "confirmed_value": 4.0 / 6.0,
                "by_test": [
                    {
                        "test_id": "holdout/e2e/syn-a/01-case",
                        "planned_repeats": 3,
                        "evaluated_repeats": 3,
                        "passed_repeats": 3,
                        "failed_repeats": 0,
                        "incomplete_repeats": 0,
                        "test_pass_rate": 1.0,
                        "repeat_outcomes": {"1": "pass", "2": "pass", "3": "pass"},
                    },
                    {
                        "test_id": "holdout/e2e/syn-b/01-case",
                        "planned_repeats": 3,
                        "evaluated_repeats": 3,
                        "passed_repeats": 1,
                        "failed_repeats": 2,
                        "incomplete_repeats": 0,
                        "test_pass_rate": 1.0 / 3.0,
                        "repeat_outcomes": {"1": "pass", "2": "fail", "3": "fail"},
                    },
                ],
            },
        },
        "repeat_spread": {
            "r1_r3_fixed": {
                "repeats": [1, 2, 3],
                "selected_tests_count": 2,
                "by_metric": {
                    "e2e": {
                        "fixed_test_count": 2,
                        "by_repeat": {
                            "1": {"numerator": 0, "denominator": 2, "evaluated": 2, "incomplete": 0, "value": 0.0},
                            "2": {"numerator": 0, "denominator": 2, "evaluated": 2, "incomplete": 0, "value": 0.0},
                            "3": {"numerator": 0, "denominator": 2, "evaluated": 2, "incomplete": 0, "value": 0.0},
                        },
                        "min": 0.0,
                        "max": 0.0,
                        "range_pp": 0.0,
                        "complete": True,
                    },
                    "e2e-expected-state": {
                        "fixed_test_count": 2,
                        "by_repeat": {
                            "1": {"numerator": 2, "denominator": 2, "evaluated": 2, "incomplete": 0, "value": 1.0},
                            "2": {"numerator": 1, "denominator": 2, "evaluated": 2, "incomplete": 0, "value": 0.5},
                            "3": {"numerator": 1, "denominator": 2, "evaluated": 2, "incomplete": 0, "value": 0.5},
                        },
                        "min": 0.5,
                        "max": 1.0,
                        "range_pp": 50.0,
                        "complete": True,
                    },
                },
            }
        },
        "format_metrics": {
            "fmt-json": {
                "confirmed_numerator": fmt_pass,
                "confirmed_denominator": 6,
                "value": fmt_pass / 6.0,
                "gaps": [],
            },
            "fmt-schema": {
                "confirmed_numerator": fmt_pass,
                "confirmed_denominator": 6,
                "value": fmt_pass / 6.0,
                "gaps": [],
            },
            "excluded_preflight_refusals": 0,
            "excluded_failed_sends": 0,
            "scripted_model_turns": 0,
        },
        "chains": {"total": 0, "passed": 0, "failed": 0, "incomplete": 0},
        "r1_only_slice": {
            "repeat": 1,
            "planned_units": 2,
            "completed_units": 2,
            "pending_judge_units": 0,
            "primary_metrics": {},
            "e2e_metrics": {
                "e2e": {"numerator": 0, "denominator": 2, "incomplete": 0, "value": 0.0},
                "e2e-expected-state": {"numerator": 2, "denominator": 2, "incomplete": 0, "value": 1.0},
            },
            "format_metrics": {
                "fmt-json": {"confirmed_numerator": r1_fmt_pass, "confirmed_denominator": 2},
                "fmt-schema": {"confirmed_numerator": r1_fmt_pass, "confirmed_denominator": 2},
            },
            "chains": {"total": 0, "passed": 0, "failed": 0},
        },
        "extra_observations": {"count": 0, "items": []},
        "cost_and_latency": {
            "pricing": {"gpu_hourly_rate_usd": 0.5, "currency": "USD", "rate_source": "RD-003"},
            "judge_calls": 0,
            "cycle": {
                "logical_requests": 6,
                "physical_sends": 6,
                "replies_received": 6,
                "preflight_not_sent": 0,
                "unterminated_attempts": 0,
                "judge_calls": 0,
                "tokens": {
                    "confirmed_input_tokens": conf_in,
                    "confirmed_output_tokens": conf_out,
                    "total_input_tokens": conf_in,
                    "total_output_tokens": conf_out,
                    "usage_coverage": {"label": "6/6"},
                },
                "duration": {
                    "confirmed_client_elapsed_s": el_s,
                    "diagnostic_engine_total_duration_s": eng_s,
                },
                "ttft": {
                    "sample_size": 6,
                    "excluded_count": 0,
                    "min_s": min(ttft_s),
                    "p50_s": ttft_p50,
                    "p95_s": ttft_p95,
                    "max_s": max(ttft_s),
                    "missing_reasons": [],
                },
                "gpu": {
                    "measured_gpu_seconds": gpu_s,
                    "total_gpu_hours": gpu_s / 3600.0,
                    "total_cost_usd": gpu_s * 0.5 / 3600.0,
                    "gpu_coverage": {"label": "6/6"},
                },
            },
            "extra_observations": {"physical_sends": 0},
            "latency": {"ttft": {"sample_size": 6, "p50_s": ttft_p50, "p95_s": ttft_p95}},
        },
        "first_pass_manual_verification": {
            "total_repeat1_verdicts": 0,
            "exported_verdicts_count": 0,
            "coverage_ratio": 1.0,
            "manual_review_summary": {"reviewed": 0, "pending_human_review": 0},
        },
    }

    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (run_dir / "observations.jsonl").write_text(
        "\n".join(json.dumps(obs) for obs in observations) + "\n",
        encoding="utf-8",
    )
    return run_dir, sched_hash


def test_holdout_exports_from_o06_reconciliation_and_pruned_from_package_root() -> None:
    """Wave I-16 closed-holdout constants live on o06_reconciliation, not stackhand.inference root."""
    for name in (
        "DEFAULT_O06_HOLDOUT_RECONCILIATION_JSON_FILENAME",
        "DEFAULT_O06_HOLDOUT_RECONCILIATION_MD_FILENAME",
        "O06_27B_HOLDOUT_README_MARKER",
        "O06_27B_HOLDOUT_README_END_MARKER",
        "DEFAULT_O06_HOLDOUT_SPLIT",
        "DEFAULT_O06_HOLDOUT_SCHEDULE_VERSION",
        "DEFAULT_O06_HOLDOUT_SCHEDULE_HASH",
        "DEFAULT_O06_HOLDOUT_PLANNED_UNITS",
        "assert_closed_holdout_report_sanitized",
    ):
        assert hasattr(o06_mod, name), f"Missing export {name} on o06_reconciliation"
        assert not hasattr(inf, name), f"Stand-only export {name} should not be on stackhand.inference root"
    assert o06_mod.DEFAULT_O06_HOLDOUT_RECONCILIATION_JSON_FILENAME == "o06_27b_holdout_reconciliation.json"
    assert o06_mod.DEFAULT_O06_HOLDOUT_RECONCILIATION_MD_FILENAME == "o06_27b_holdout_reconciliation.md"
    assert o06_mod.O06_27B_HOLDOUT_README_MARKER == "<!-- O06_27B_HOLDOUT_RECONCILIATION_SECTION -->"
    assert o06_mod.O06_27B_HOLDOUT_README_END_MARKER == "<!-- O06_27B_HOLDOUT_RECONCILIATION_SECTION_END -->"


def test_synthetic_closed_holdout_reconciliation_bundle_wire_and_cli_gates(tmp_path: Path) -> None:
    """Closed-holdout reconciler audits compacted wire via bundles/*/events.json, rejects drift & supports custom CLI flags."""
    run_dir, sched_hash = _write_synthetic_closed_holdout_run_dir(tmp_path / "o06-ho-syn")
    o02_path = tmp_path / "o02.json"
    o02_path.write_text(json.dumps(_make_synthetic_o02_report()), encoding="utf-8")

    rep = build_o06_reconciliation(
        run_dir,
        run_dir_label="runs/o06-ho-syn",
        o02_t09_report_path=o02_path,
        expected_split=DEFAULT_O06_HOLDOUT_SPLIT,
        expected_schedule_version=DEFAULT_O06_HOLDOUT_SCHEDULE_VERSION,
        expected_schedule_hash=sched_hash,
        expected_planned_units=6,
    )
    assert rep["metadata"]["phase"] == "I-16"
    assert rep["metadata"]["split"] == "closed_holdout"
    assert rep["cross_audit_scoreboard"]["audit_passed"] is True
    assert rep["cross_audit_scoreboard"]["unexplained_discrepancy_count"] == 0
    assert rep["cross_audit_scoreboard"]["matched_checks"] == rep["cross_audit_scoreboard"]["total_checks"]
    assert {"plan_vs_fact", "repeat_spread", "split_and_hygiene"}.issubset(
        set(rep["cross_audit_scoreboard"]["sections_audited"])
    )

    wire = rep["manifest_and_params_06_2"]["wire_sent_http_json_audit"]
    assert wire["wire_audit_source"] == "bundles_events_json_fallback"
    assert wire["bundle_fallback_used"] is True
    assert wire["full_payload_checked"] == 6
    assert wire["stream_false_confirmed"] == 6
    assert wire["bundle_attempt_id_parity"] is True
    assert wire["bundle_request_body_sha256_matches"] == 6
    assert rep["manifest_and_params_06_2"]["checks"]["stream_false"] is True
    assert rep["manifest_and_params_06_2"]["checks"]["holdout_contamination_clean"] is True
    assert rep["gpu_and_cost_reconciliation"]["unit_level_invariant_6"]["coverage_complete"] is True
    assert rep["gpu_and_cost_reconciliation"]["unit_level_invariant_6"]["total_cost_usd"] is not None
    assert rep["format_metrics_reconciliation"]["fmt_json"]["honest_value"] == pytest.approx(5 / 6, abs=1e-5)

    # Drift checks fail closed cleanly
    wrong_split = build_o06_reconciliation(
        run_dir,
        run_dir_label="runs/o06-ho-syn",
        o02_t09_report_path=o02_path,
        expected_split="main",
    )
    assert wrong_split["manifest_and_params_06_2"]["checks"]["split_match"] is False
    assert wrong_split["cross_audit_scoreboard"]["audit_passed"] is False

    wrong_ver = build_o06_reconciliation(
        run_dir,
        run_dir_label="runs/o06-ho-syn",
        o02_t09_report_path=o02_path,
        expected_schedule_version="wrong-v9",
    )
    assert wrong_ver["manifest_and_params_06_2"]["checks"]["repeat_schedule_version_match"] is False
    assert wrong_ver["cross_audit_scoreboard"]["audit_passed"] is False

    wrong_units = build_o06_reconciliation(
        run_dir,
        run_dir_label="runs/o06-ho-syn",
        o02_t09_report_path=o02_path,
        expected_planned_units=999,
    )
    assert wrong_units["manifest_and_params_06_2"]["checks"]["planned_units_match"] is False
    assert wrong_units["cross_audit_scoreboard"]["audit_passed"] is False

    with pytest.raises(ValueError, match="repeat_schedule_hash"):
        build_o06_reconciliation(
            run_dir,
            run_dir_label="runs/o06-ho-syn",
            o02_t09_report_path=o02_path,
            expected_schedule_hash="0" * 64,
        )

    # Contaminated holdout manifest fails closed
    bad_contam_dir, _ = _write_synthetic_closed_holdout_run_dir(
        tmp_path / "o06-ho-contam",
        tamper_contamination=True,
    )
    rep_contam = build_o06_reconciliation(
        bad_contam_dir,
        run_dir_label="runs/o06-ho-contam",
        o02_t09_report_path=o02_path,
    )
    assert rep_contam["manifest_and_params_06_2"]["checks"]["holdout_contamination_clean"] is False
    assert rep_contam["cross_audit_scoreboard"]["audit_passed"] is False

    # Tampered bundle request_body_sha256 fails wire stream=False verification
    bad_bundle_dir, _ = _write_synthetic_closed_holdout_run_dir(
        tmp_path / "o06-ho-bad-sha",
        tamper_bundle_sha256=True,
    )
    rep_bad_sha = build_o06_reconciliation(
        bad_bundle_dir,
        run_dir_label="runs/o06-ho-bad-sha",
        o02_t09_report_path=o02_path,
    )
    assert rep_bad_sha["manifest_and_params_06_2"]["checks"]["stream_false"] is False
    assert rep_bad_sha["cross_audit_scoreboard"]["audit_passed"] is False

    # CLI with custom filenames, markers & expected-* flags works cleanly
    cli_out = tmp_path / "ho_cli_out"
    rc = main(
        [
            "--run-dir",
            str(run_dir),
            "--run-dir-label",
            "runs/o06-ho-syn",
            "--o02-t09-report",
            str(o02_path),
            "--output-dir",
            str(cli_out),
            "--json-filename",
            "custom_ho.json",
            "--md-filename",
            "custom_ho.md",
            "--readme-marker",
            "<!-- CUSTOM_HO_START -->",
            "--readme-end-marker",
            "<!-- CUSTOM_HO_END -->",
            "--expected-split",
            "closed_holdout",
            "--expected-schedule-version",
            DEFAULT_O06_HOLDOUT_SCHEDULE_VERSION,
            "--expected-schedule-hash",
            sched_hash,
            "--expected-planned-units",
            "6",
        ]
    )
    assert rc == 0
    assert (cli_out / "custom_ho.json").is_file()
    assert (cli_out / "custom_ho.md").is_file()
    readme_txt = (cli_out / "README.md").read_text(encoding="utf-8")
    assert readme_txt.count("<!-- CUSTOM_HO_START -->") == 1
    assert readme_txt.count("<!-- CUSTOM_HO_END -->") == 1
    assert "custom_ho.json" in readme_txt
    assert "custom_ho.md" in readme_txt


def test_closed_holdout_privacy_guard_rejects_prose_keys_and_leaks(tmp_path: Path) -> None:
    """O-07 07.6 sanitizer blocks forbidden holdout prose/rubric/verdict/tool-arg keys & excerpts before write."""
    run_dir, _ = _write_synthetic_closed_holdout_run_dir(tmp_path / "o06-ho-priv")
    o02_path = tmp_path / "o02.json"
    o02_path.write_text(json.dumps(_make_synthetic_o02_report()), encoding="utf-8")
    base_report = build_o06_reconciliation(
        run_dir,
        run_dir_label="runs/o06-ho-priv",
        o02_t09_report_path=o02_path,
    )
    assert_closed_holdout_report_sanitized(base_report, context="clean_holdout")

    out_dir = tmp_path / "out_priv"
    for bad_key in (
        "prompt",
        "user_message",
        "rubric",
        "verdict_prose",
        "basis",
        "thinking",
        "tool_arguments",
        "messages",
        "judge_results",
        "raw_response",
    ):
        tampered = json.loads(json.dumps(base_report))
        tampered["metadata"][bad_key] = "redacted-test-value"
        with pytest.raises(ValueError, match="07.6"):
            write_o06_reconciliation_artifacts(tampered, out_dir)
        assert not (out_dir / DEFAULT_O06_HOLDOUT_RECONCILIATION_JSON_FILENAME).exists()

    with pytest.raises(ValueError, match="07.6"):
        assert_closed_holdout_report_sanitized(
            "Contains leaked holdout excerpt XYZ-999",
            forbidden_substrings=["leaked holdout excerpt XYZ-999"],
            context="excerpt_check",
        )


def test_holdout_readme_upsert_idempotent_and_preserves_six_prior_sections(tmp_path: Path) -> None:
    """Holdout README upsert preserves all 6 earlier sections byte-for-byte and is idempotent on repeat writes."""
    run_dir, _ = _write_synthetic_closed_holdout_run_dir(tmp_path / "o06-ho-readme")
    o02_path = tmp_path / "o02.json"
    o02_path.write_text(json.dumps(_make_synthetic_o02_report()), encoding="utf-8")
    report = build_o06_reconciliation(
        run_dir,
        run_dir_label="runs/o06-ho-readme",
        o02_t09_report_path=o02_path,
    )

    out_dir = tmp_path / "reports"
    out_dir.mkdir()
    prior_readme = (STAND_REPORTS_DIR / "README.md").read_text(encoding="utf-8")
    cut_idx = prior_readme.find(O06_27B_HOLDOUT_README_MARKER)
    six_sections_only = (prior_readme[:cut_idx].rstrip() + "\n") if cut_idx != -1 else prior_readme
    (out_dir / "README.md").write_text(six_sections_only, encoding="utf-8")

    json_p, md_p, _ = write_o06_reconciliation_artifacts(report, out_dir)
    assert json_p.name == DEFAULT_O06_HOLDOUT_RECONCILIATION_JSON_FILENAME
    assert md_p.name == DEFAULT_O06_HOLDOUT_RECONCILIATION_MD_FILENAME

    first_readme = (out_dir / "README.md").read_text(encoding="utf-8")
    assert first_readme.startswith(six_sections_only.rstrip())
    assert first_readme.count(O06_27B_HOLDOUT_README_MARKER) == 1
    assert first_readme.count(O06_27B_HOLDOUT_README_END_MARKER) == 1

    write_o06_reconciliation_artifacts(report, out_dir)
    second_readme = (out_dir / "README.md").read_text(encoding="utf-8")
    assert second_readme == first_readme


def test_persisted_o06_27b_holdout_reconciliation_artifacts_verified_and_sanitized() -> None:
    """Wave I-16 offline gate: verify persisted closed-holdout 24/24 reconciliation artifacts, README & O-07 hygiene."""
    json_path = STAND_REPORTS_DIR / DEFAULT_O06_HOLDOUT_RECONCILIATION_JSON_FILENAME
    md_path = STAND_REPORTS_DIR / DEFAULT_O06_HOLDOUT_RECONCILIATION_MD_FILENAME
    open_json_path = STAND_REPORTS_DIR / DEFAULT_O06_RECONCILIATION_JSON_FILENAME
    open_md_path = STAND_REPORTS_DIR / DEFAULT_O06_RECONCILIATION_MD_FILENAME
    o02_path = STAND_REPORTS_DIR / DEFAULT_O02_T09_JSON_FILENAME
    readme_path = STAND_REPORTS_DIR / "README.md"

    assert json_path.is_file(), f"Missing persisted O-06 holdout reconciliation JSON: {json_path}"
    assert md_path.is_file(), f"Missing persisted O-06 holdout reconciliation Markdown: {md_path}"
    assert open_json_path.is_file(), f"Missing open O-06 reconciliation JSON: {open_json_path}"
    assert open_md_path.is_file(), f"Missing open O-06 reconciliation Markdown: {open_md_path}"
    assert o02_path.is_file(), f"Missing O-02-T09 live TTFT report: {o02_path}"
    assert readme_path.is_file(), f"Missing stand_reports README: {readme_path}"

    # All earlier stand reports remain present and intact.
    for legacy_file in (
        "adr008_baseline_analysis.json",
        "adr008_baseline_analysis.md",
        "adr008_e19_a10_analysis.json",
        "adr008_e19_a10_analysis.md",
        "o02_t09_live_ttft_report.json",
        "o02_t09_live_ttft_report.md",
        "o06_27b_reconciliation.json",
        "o06_27b_reconciliation.md",
        "i11_live_paths.json",
        "qwen38-27b.json",
        "qwen36-35b-a3b.json",
        "qwen36-35b-a3b-r38.json",
        "stand_verification_report.json",
    ):
        assert (STAND_REPORTS_DIR / legacy_file).is_file(), f"Earlier stand report missing: {legacy_file}"

    forbidden_ips = collect_forbidden_public_ips(REPO_ROOT)
    raw_json_text = json_path.read_text(encoding="utf-8")
    md_text = md_path.read_text(encoding="utf-8")
    readme_text = readme_path.read_text(encoding="utf-8")
    doc: dict[str, Any] = json.loads(raw_json_text)
    o02_doc: dict[str, Any] = json.loads(o02_path.read_text(encoding="utf-8"))

    # Collect holdout prompt/rubric prose lines from tracked tests_holdout/ (offline, self-contained in repo).
    holdout_prose_snippets: list[str] = []
    tests_holdout_dir = REPO_ROOT / "tests_holdout"
    if tests_holdout_dir.is_dir():
        for md_file in sorted(tests_holdout_dir.rglob("*.md")):
            if md_file.name == "README.md":
                continue
            for ln in md_file.read_text(encoding="utf-8").splitlines():
                stripped = ln.strip()
                if len(stripped) >= 30 and not stripped.startswith(("#", "|")):
                    holdout_prose_snippets.append(stripped[:80])

    # 1. Strict O-07 07.6 closed-holdout hygiene + zero secrets / public IPs / personal paths.
    assert_closed_holdout_report_sanitized(
        doc,
        forbidden_public_ips=forbidden_ips,
        forbidden_substrings=holdout_prose_snippets,
        context="persisted_o06_holdout_json",
    )
    assert_closed_holdout_report_sanitized(
        raw_json_text,
        forbidden_public_ips=forbidden_ips,
        forbidden_substrings=holdout_prose_snippets,
        context="persisted_o06_holdout_json_text",
    )
    assert_closed_holdout_report_sanitized(
        md_text,
        forbidden_public_ips=forbidden_ips,
        forbidden_substrings=holdout_prose_snippets,
        context="persisted_o06_holdout_md",
    )
    assert_artifact_clean(readme_text, forbidden_public_ips=forbidden_ips, context="persisted_readme")
    personal_prefix = "/" + "Users" + "/"
    assert personal_prefix not in raw_json_text
    assert personal_prefix not in md_text
    assert personal_prefix not in readme_text

    # 2. README preserves all 6 earlier sections + exactly 1 Wave I-16 holdout section.
    for marker in (
        I5_STAND_CHECK_README_MARKER,
        I11_README_MARKER,
        I12_README_MARKER,
        I12_E19_A10_README_MARKER,
        O02_T09_README_MARKER,
        O06_27B_README_MARKER,
        O06_27B_README_END_MARKER,
        O06_27B_HOLDOUT_README_MARKER,
        O06_27B_HOLDOUT_README_END_MARKER,
    ):
        assert readme_text.count(marker) == 1, f"Expected marker {marker!r} once in README.md"

    ho_start = readme_text.index(O06_27B_HOLDOUT_README_MARKER)
    ho_end = readme_text.index(O06_27B_HOLDOUT_README_END_MARKER)
    assert_closed_holdout_report_sanitized(
        readme_text[ho_start:ho_end],
        forbidden_public_ips=forbidden_ips,
        forbidden_substrings=holdout_prose_snippets,
        context="persisted_readme_holdout_section",
    )

    # 3. Cross-audit scoreboard verdict (all 13 sections, 0 unexplained discrepancies).
    audit = doc["cross_audit_scoreboard"]
    assert audit["audit_passed"] is True
    assert audit["unexplained_discrepancy_count"] == 0
    assert audit["unexplained_discrepancies"] == []
    assert audit["total_checks"] == 529
    assert audit["matched_checks"] == 529
    assert audit["sections_audited"] == [
        "chains",
        "cost_and_latency",
        "coverage",
        "e2e_metrics",
        "equal_weight_metrics",
        "extra_observations",
        "format_metrics",
        "integrity",
        "plan_vs_fact",
        "primary_metrics",
        "r1_only_slice",
        "repeat_spread",
        "split_and_hygiene",
    ]

    # 4. Strict 06.2 holdout manifest schedule, contamination & wire parameters.
    meta = doc["metadata"]
    assert meta["phase"] == "I-16"
    assert meta["split"] == DEFAULT_O06_HOLDOUT_SPLIT
    assert meta["source_files"]["run_dir"] == "runs/o06-holdout-qwen38-27b"

    mp = doc["manifest_and_params_06_2"]
    assert mp["passed"] is True
    assert mp["split"] == DEFAULT_O06_HOLDOUT_SPLIT
    assert mp["dataset_split"] == DEFAULT_O06_HOLDOUT_SPLIT
    assert mp["holdout_registry_version"] == DEFAULT_O06_HOLDOUT_SCHEDULE_VERSION
    assert mp["holdout_contamination_report"]["ok"] is True
    assert mp["holdout_contamination_report"]["exact_id_overlaps_count"] == 0
    assert mp["holdout_contamination_report"]["exact_hash_overlaps_count"] == 0
    assert mp["holdout_contamination_report"]["near_duplicate_matches_count"] == 0
    assert mp["holdout_contamination_report"]["missing_registry_ids_count"] == 0
    assert mp["repeat_schedule"] == "3-2-1"
    assert mp["repeat_schedule_version"] == DEFAULT_O06_HOLDOUT_SCHEDULE_VERSION
    assert mp["repeat_schedule_hash"] == DEFAULT_O06_HOLDOUT_SCHEDULE_HASH
    assert mp["hash_valid"] is True
    assert mp["planned_runs_by_repeat"] == {"1": 8, "2": 8, "3": 8}
    assert mp["planned_units_total"] == DEFAULT_O06_HOLDOUT_PLANNED_UNITS
    assert mp["model_tag"] == DEFAULT_O06_MODEL_TAG
    assert mp["runtime_tag_digest"] == DEFAULT_O06_TAG_DIGEST
    assert mp["ollama_version"] == OLLAMA_TARGET_VERSION
    sp = mp["sampling_params"]
    assert sp["temperature"] == 1.0
    assert sp["top_p"] == 0.95
    assert sp["top_k"] == 20
    assert sp["num_ctx"] == 65536
    assert sp["num_predict"] == 8192
    assert sp["think"] == "low"
    assert sp["truncate"] is False
    assert sp["stream"] is False
    wire = mp["wire_sent_http_json_audit"]
    assert wire["full_payload_checked"] == 219
    assert wire["stream_false_confirmed"] == 219
    assert wire["stream_non_false_count"] == 0
    assert wire["bundle_attempt_id_parity"] is True
    assert wire["bundle_request_body_sha256_matches"] == 219

    # 5. Single-digest series integrity & unit coverage.
    si = doc["series_integrity"]
    assert si["series_valid"] is True
    assert si["single_digest_verified"] is True
    assert si["observed_unit_digests"] == [DEFAULT_O06_TAG_DIGEST]
    assert si["violations_count"] == 0
    assert si["fixture_sends"] == 0

    cov = doc["unit_coverage"]
    assert cov["observed_units_by_repeat"] == {"1": 8, "2": 8, "3": 8}
    assert cov["scheduled_completed_units"] == 24
    assert cov["extra_observations_count"] == 0
    assert cov["pending_judge_units"] == 0
    assert cov["coverage_status"] == "complete"
    assert cov["stand_cleanup_audit"]["all_hosts_clean"] is True

    # 6. Physical sends & 100% token parity (219/219).
    st = doc["sends_and_tokens"]
    assert st["physical_sends"] == 219
    assert st["ok_sends"] == 219
    assert st["timeout_sends"] == 0
    assert st["preflight_not_sent"] == 0
    assert st["unterminated_attempts"] == 0
    assert st["fixture_sends"] == 0
    assert st["judge_calls"] == 18
    assert st["non_ok_attempts"] == []
    tok = st["tokens"]
    assert tok["confirmed_input_tokens"] == 2_101_032
    assert tok["total_input_tokens"] == 2_101_032
    assert tok["confirmed_output_tokens"] == 106_215
    assert tok["total_output_tokens"] == 106_215
    assert tok["usage_coverage"]["label"] == "219/219"
    assert tok["usage_coverage"]["pct"] == 100.0
    assert tok["local_vs_server_parity"]["exact_matches"] == 219
    assert tok["local_vs_server_parity"]["mismatches"] == 0
    assert tok["local_vs_server_parity"]["parity_passed"] is True
    assert sum(v["physical_sends"] for v in st["by_role"].values()) == 219
    assert sum(v["confirmed_input_tokens"] for v in st["by_role"].values()) == 2_101_032
    assert sum(v["physical_sends"] for v in st["by_repeat"].values()) == 219
    assert set(st["by_repeat"].keys()) == {"1", "2", "3"}

    # 7. Live server TTFT (219/219, 100%) & O-02-T09 parity.
    tt = doc["ttft_reconciliation"]
    assert tt["invariants"]["passed"] is True
    assert tt["invariants"]["measured_sends"] == 219
    assert tt["invariants"]["unmeasured_sends"] == 0
    assert tt["invariants"]["engine_duration_substituted_count"] == 0
    assert tt["invariants"]["violations_count"] == 0
    tt_all = tt["overall"]
    assert tt_all["coverage_label"] == "219/219"
    assert tt_all["coverage_pct"] == 100.0
    assert tt_all["missing_reasons"] == []
    assert tt_all["min_ns"] == 555_574_421
    assert tt_all["max_ns"] == 15_911_048_978
    assert tt_all["p50_ms"] == pytest.approx(2152.735, abs=1e-3)
    assert tt_all["p95_ms"] == pytest.approx(11661.245, abs=1e-3)

    o02_p = tt["o02_t09_parity"]
    assert o02_p["parity_passed"] is True
    assert o02_p["ttft_clock_parity"] is True
    assert o02_p["ttft_measurer_parity"] is True
    assert o02_p["stand_identity_parity"] is True
    assert o02_p["o02_t09_ttft_clock"] == o02_doc["stand_config"]["expected_ttft_clock"]
    assert o02_p["o02_t09_ttft_measurer"] == o02_doc["stand_config"]["expected_ttft_measurer"]

    # 8. Complete hardware GPU occupancy & cost at BOTH attempt (219/219) AND unit (24/24) levels.
    gpu = doc["gpu_and_cost_reconciliation"]
    att_overall = gpu["attempt_level"]["overall"]
    assert att_overall["coverage_label"] == "219/219"
    assert att_overall["coverage_complete"] is True
    assert att_overall["gpu_measurement_source"] == "nvidia_smi_l40_100ms"
    assert att_overall["total_gpu_seconds"] == pytest.approx(5175.221561, abs=1e-3)
    assert att_overall["total_gpu_hours"] == pytest.approx(1.43756154, abs=1e-5)
    assert att_overall["total_cost_usd"] == pytest.approx(0.718781, abs=1e-4)
    assert gpu["engine_durations_non_substitute"]["is_gpu_occupancy_substitute"] is False
    assert gpu["summary_gpu_reconciliation"]["attempt_level_matches_summary"] is True

    u6 = gpu["unit_level_invariant_6"]
    assert u6["coverage_label"] == "24/24"
    assert u6["coverage_complete"] is True
    assert u6["incomplete_units_count"] == 0
    assert u6["total_gpu_seconds"] == pytest.approx(5175.221561, abs=1e-3)
    assert u6["total_gpu_hours"] == pytest.approx(1.43756154, abs=1e-5)
    assert u6["total_cost_usd"] == pytest.approx(0.718781, abs=1e-4)

    # 9. Format validity (complete non-None value) & E2E parity.
    fmt = doc["format_metrics_reconciliation"]
    assert fmt["scope_completeness"]["scope_complete"] is True
    assert fmt["fmt_json"]["confirmed_numerator"] == 197
    assert fmt["fmt_json"]["confirmed_denominator"] == 219
    assert fmt["fmt_json"]["confirmed_pct"] == 89.95
    assert fmt["fmt_json"]["honest_value"] == pytest.approx(197 / 219, abs=1e-5)
    assert fmt["fmt_json"]["confirmed_below_99_target"] is True
    assert fmt["fmt_json"]["confirmed_below_97_alert"] is True

    assert fmt["fmt_schema"]["confirmed_numerator"] == 197
    assert fmt["fmt_schema"]["confirmed_denominator"] == 219
    assert fmt["fmt_schema"]["confirmed_pct"] == 89.95
    assert fmt["fmt_schema"]["honest_value"] == pytest.approx(197 / 219, abs=1e-5)
    assert fmt["fmt_schema"]["confirmed_below_99_target"] is True
    assert fmt["fmt_schema"]["confirmed_below_97_alert"] is True

    e2e_sum = doc["quality_and_chains_summary"]["e2e_summary"]
    assert e2e_sum["equal_weight_e2e_expected_state"] == pytest.approx(15 / 24, abs=1e-6)
    assert e2e_sum["leaf_repeat_e2e_expected_state"]["numerator"] == 15
    assert e2e_sum["leaf_repeat_e2e_expected_state"]["denominator"] == 24
    assert e2e_sum["equal_weight_e2e"] == 0.0
    assert e2e_sum["leaf_repeat_e2e"]["numerator"] == 0
    assert e2e_sum["leaf_repeat_e2e"]["denominator"] == 24
