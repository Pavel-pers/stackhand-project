"""Deterministic offline tests for Wave E-F12 Part 2: Canonical 3/2/1 Repeat Schedule,
CLI flags, equal-weight scoring, R1 slice, extra_observations, resume drift guard & unified comparison.

100% CPU-only: zero GPU calls, zero live VPS connections, zero live codex exec calls.
Zero personal filesystem paths, zero public IPs, zero secrets.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from stackhand.app.journal import assert_no_secrets
from stackhand.eval import (
    CANONICAL_321_REPEATS_BY_TEST_ID,
    DEFAULT_REPEAT_SCHEDULE,
    REPEAT_SCHEDULE_VERSION,
    SCHEDULE_321_CHAINS_3X,
    SCHEDULE_321_GROUPS,
    SCHEDULE_321_PRIORITY_ADD_E2E_3X,
    SCHEDULE_321_PRIORITY_NODE_3X,
    SCHEDULE_321_REGULAR_NODE_2X,
    SCHEDULE_321_REMAINING_ADD_E2E_1X,
    SCHEDULE_321_WORKING_E2E_3X,
    BaselineCycleConfig,
    BaselineCycleOrchestrator,
    ResumeCompatibilityError,
    build_baseline_cycle_plan,
    build_reproducible_manifest,
    compare_cycles,
    compare_e18_cycles,
    compare_with_references,
    compute_dataset_hash,
    compute_repeat_schedule_hash,
    deterministic_seed,
    infer_schedule_from_manifest,
    parse_promote_to_3x_args,
    recompute_reproducible_summary,
    resolve_repeat_schedule,
)
from stackhand.eval.cli import main as eval_cli_main
from stackhand.eval.judge import JudgeManifestConfig, JudgeVerdict

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"
PROMPTS_DIR = REPO_ROOT / "stackhand" / "agents" / "prompts"
STAND_REPORTS_DIR = REPO_ROOT / "models" / "inference" / "stand_reports"
RUNS_DIR = REPO_ROOT / "runs"

HEX_A = "a" * 64
HEX_B = "b" * 64
HEX_C = "c" * 64
HEX_D = "d" * 64
HEX_E = "e" * 64


def _make_manifest(
    *,
    run_id: str,
    selected_leaves: list[dict[str, Any]],
    seeds: dict[str, dict[str, int]],
    repeat_schedule_spec: Any = None,
    repeats: int = 5,
) -> dict[str, Any]:
    return build_reproducible_manifest(
        run_id=run_id,
        portion="minimum",
        modes=["e2e", "node-isolate", "chain"],
        selected_leaves=selected_leaves,
        variants=sorted({v for lf in selected_leaves for v in lf.get("applicable_variants", ["default"])}),
        repeats=repeats,
        seeds=seeds,
        dataset_hash=HEX_A,
        role_prompt_hashes={
            "orchestrator": HEX_B,
            "local_agent": HEX_C,
            "inspector": HEX_D,
            "curator": HEX_E,
        },
        model={
            "name": "Qwen3.8-27B",
            "version": "q8",
            "model_tag": "stackhand-qwen38-27b:q8",
            "runtime_tag_digest": HEX_A,
            "gguf_sha256": HEX_B,
            "modelfile_sha256": HEX_C,
            "ollama_version": "0.40.21",
            "sampling_params": {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "think": "low"},
        },
        judge_config=JudgeManifestConfig(codex_cli_version="0.172.0"),
        repeat_schedule_spec=repeat_schedule_spec,
    )


def _make_model_turn_events(
    *,
    session_id: str,
    event_prefix: str,
    fmt_json: bool = True,
    fmt_schema: bool = True,
) -> list[dict[str, Any]]:
    evs: list[dict[str, Any]] = [
        {
            "event_id": f"{event_prefix}-open",
            "scope_kind": "session",
            "scope_id": session_id,
            "seq": 1,
            "kind": "session.opened",
            "ts": "2026-12-12T10:00:00Z",
            "payload": {"mode": "work"},
        },
        {
            "event_id": f"{event_prefix}-fin",
            "scope_kind": "session",
            "scope_id": session_id,
            "seq": 2,
            "kind": "model.finished",
            "role": "orchestrator",
            "model_call_id": f"{event_prefix}-mc-1",
            "attempt_no": 1,
            "ts": "2026-12-12T10:00:01Z",
            "payload": {
                "attempt_no": 1,
                "status": "ok",
                "elapsed_ns": 500_000_000,
                "expected_tool": True,
                "format_valid": fmt_json and fmt_schema,
                "fmt_json": fmt_json,
                "fmt_schema": fmt_schema,
                "prompt_eval_count": 1000,
                "eval_count": 100,
                "gpu_time_ns": 400_000_000,
                "gpu_measurement_source": "nvidia_smi_l40_100ms",
            },
        },
    ]
    if not (fmt_json and fmt_schema):
        evs.append(
            {
                "event_id": f"{event_prefix}-rej",
                "scope_kind": "session",
                "scope_id": session_id,
                "seq": 3,
                "kind": "tool.rejected",
                "role": "orchestrator",
                "model_call_id": f"{event_prefix}-mc-1",
                "ts": "2026-12-12T10:00:01.5Z",
                "payload": {
                    "reason": "text_instead_of_tool" if not fmt_json else "wrong_type",
                    "format_valid": False,
                    "fmt_json": fmt_json,
                    "fmt_schema": fmt_schema,
                },
            }
        )
    evs.append(
        {
            "event_id": f"{event_prefix}-close",
            "scope_kind": "session",
            "scope_id": session_id,
            "seq": len(evs) + 1,
            "kind": "session.closed",
            "ts": "2026-12-12T10:00:02Z",
            "payload": {"reason": "answer_limit"},
        }
    )
    return evs


class _StaticPassJudgeClient:
    """Offline deterministic judge client returning all-pass verdicts (zero codex exec)."""

    def manifest_config(self) -> JudgeManifestConfig:
        return JudgeManifestConfig(codex_cli_version="0.172.0")

    def evaluate(
        self,
        *,
        rubric: str,
        system_prompt: str,
        user_json: str,
        expected_criteria: Mapping[str, str] | Sequence[int],
    ) -> JudgeVerdict:
        from stackhand.eval.judge import CriterionVerdict, hash_rubric

        _ = (system_prompt, user_json)
        if isinstance(expected_criteria, Mapping):
            nums = sorted(int(str(num)) for num in expected_criteria)
            r_hash = hash_rubric(expected_criteria) if expected_criteria else None
        else:
            nums = sorted(int(num) for num in expected_criteria)
            r_hash = hash_rubric(rubric) if rubric else None
        crits = tuple(
            CriterionVerdict(number=num, met=True, basis="Confirmed offline.")
            for num in nums
        )
        return JudgeVerdict(
            rubric=rubric,
            status="pass",
            criteria=crits,
            summary_passed=True,
            rubric_hash=r_hash,
        )


# ---------------------------------------------------------------------------
# 1. Exact 154-test / 215-variant / 489-run Parity Against Frozen tests/ v0.5
# ---------------------------------------------------------------------------


def test_canonical_321_registry_exact_parity_with_v05_tests() -> None:
    """INV-1: All 6 canonical 3/2/1 groups match frozen tests/ v0.5 Program-Minimum + 7 chains 1-to-1."""
    assert DEFAULT_REPEAT_SCHEDULE == "5x"
    assert REPEAT_SCHEDULE_VERSION == "1"
    assert compute_dataset_hash(TESTS_DIR).startswith("a3774a04")

    # Verify all 6 groups are pairwise disjoint and sum to 154 tests
    all_grouped: list[str] = []
    for _, tids in SCHEDULE_321_GROUPS.values():
        all_grouped.extend(tids)
    assert len(all_grouped) == 154
    assert len(set(all_grouped)) == 154
    assert len(CANONICAL_321_REPEATS_BY_TEST_ID) == 154

    plan_r1 = build_baseline_cycle_plan(TESTS_DIR, planned_repeats=1, repeat_list=(1,))
    variants_by_tid = Counter(it.test_id for it in plan_r1.items)
    assert len(variants_by_tid) == 154
    assert sum(variants_by_tid.values()) == 215

    # Exact 1-to-1 test_id parity (zero missing, zero extra)
    assert set(variants_by_tid.keys()) == set(CANONICAL_321_REPEATS_BY_TEST_ID.keys())

    # Verify exact per-group (tests, variants, runs) counts against repeat-schedule-3-2-1.md §1
    expected_group_totals = {
        "working_e2e_3x": (SCHEDULE_321_WORKING_E2E_3X, 3, 22, 26, 78),
        "chains_3x": (SCHEDULE_321_CHAINS_3X, 3, 7, 8, 24),
        "priority_add_e2e_3x": (SCHEDULE_321_PRIORITY_ADD_E2E_3X, 3, 6, 10, 30),
        "priority_node_3x": (SCHEDULE_321_PRIORITY_NODE_3X, 3, 20, 31, 93),
        "regular_node_2x": (SCHEDULE_321_REGULAR_NODE_2X, 2, 90, 124, 248),
        "remaining_add_e2e_1x": (SCHEDULE_321_REMAINING_ADD_E2E_1X, 1, 9, 16, 16),
    }
    for gname, (tids, exp_reps, exp_tests, exp_vars, exp_runs) in expected_group_totals.items():
        actual_vars = sum(variants_by_tid[t] for t in tids)
        assert len(tids) == exp_tests, f"{gname}: expected {exp_tests} tests"
        assert actual_vars == exp_vars, f"{gname}: expected {exp_vars} variants"
        assert actual_vars * exp_reps == exp_runs, f"{gname}: expected {exp_runs} runs"

    # Full 3-2-1 plan
    plan_321 = build_baseline_cycle_plan(TESTS_DIR, repeat_schedule="3-2-1")
    assert plan_321.repeat_schedule == "3-2-1"
    assert plan_321.repeat_schedule_version == "1"
    assert len(plan_321.repeat_schedule_hash) == 64
    assert plan_321.planned_repeats == 3
    assert plan_321.repeat_list == (1, 2, 3)
    assert plan_321.planned_runs_by_repeat == {"1": 215, "2": 199, "3": 75}
    assert plan_321.planned_units_total == 489
    assert len(plan_321.items) == 489

    # Exact per-repeat item counts and deterministic seeds
    by_rep = Counter(it.repeat for it in plan_321.items)
    assert dict(by_rep) == {1: 215, 2: 199, 3: 75}
    for it in plan_321.items:
        assert 1 <= it.repeat <= plan_321.repeats_by_test_id[it.test_id]
        assert it.seed == deterministic_seed(it.test_id, it.repeat)

    # Default 5x plan remains 1,075 runs
    plan_5x = build_baseline_cycle_plan(TESTS_DIR)
    assert plan_5x.repeat_schedule == "5x"
    assert plan_5x.planned_repeats == 5
    assert plan_5x.planned_runs_by_repeat == {"1": 215, "2": 215, "3": 215, "4": 215, "5": 215}
    assert plan_5x.planned_units_total == 1075
    assert len(plan_5x.items) == 1075


# ---------------------------------------------------------------------------
# 2. Pre-Start --promote-to-3x, Deterministic Hashing & Secret-Audit Safety
# ---------------------------------------------------------------------------


def test_promote_to_3x_and_schedule_hash_determinism() -> None:
    """INV-2: Promoting all 9 remaining add-server E2E yields 521 runs; invalid promotions fail loudly."""
    plan_r1 = build_baseline_cycle_plan(TESTS_DIR, planned_repeats=1, repeat_list=(1,))
    variants_by_tid = Counter(it.test_id for it in plan_r1.items)

    base_spec = resolve_repeat_schedule("3-2-1", applicable_test_variants=variants_by_tid)
    prom_spec = resolve_repeat_schedule(
        "3-2-1",
        applicable_test_variants=variants_by_tid,
        promoted_to_3x=SCHEDULE_321_REMAINING_ADD_E2E_1X,
    )
    assert prom_spec.planned_runs_by_repeat == {"1": 215, "2": 215, "3": 91}
    assert prom_spec.planned_units_total == 521
    assert prom_spec.repeat_schedule_hash != base_spec.repeat_schedule_hash
    assert len(prom_spec.repeat_schedule_hash) == 64

    # Reversed + duplicated order produces identical deterministic hash
    prom_reordered = resolve_repeat_schedule(
        "3-2-1",
        applicable_test_variants=variants_by_tid,
        promoted_to_3x=list(reversed(SCHEDULE_321_REMAINING_ADD_E2E_1X)) + [SCHEDULE_321_REMAINING_ADD_E2E_1X[0]],
    )
    assert prom_reordered.repeat_schedule_hash == prom_spec.repeat_schedule_hash
    assert prom_reordered.promoted_to_3x == tuple(sorted(SCHEDULE_321_REMAINING_ADD_E2E_1X))

    # CLI comma-separated + repeated flag parser
    parsed = parse_promote_to_3x_args(
        [
            "init/e2e/1c-site/02-confirm-record-probes, init/e2e/1c-site/04-qa-answer",
            "init/e2e/1c-site/02-confirm-record-probes",
        ]
    )
    assert parsed == (
        "init/e2e/1c-site/02-confirm-record-probes",
        "init/e2e/1c-site/04-qa-answer",
    )

    # Exact 7 locked manifest fields pass assert_no_secrets (including *ssh-key* test IDs!)
    manifest_fields = prom_spec.to_manifest_fields()
    assert set(manifest_fields.keys()) == {
        "repeat_schedule",
        "repeat_schedule_version",
        "repeat_schedule_hash",
        "promoted_to_3x",
        "repeats_by_test_id",
        "planned_runs_by_repeat",
        "planned_units_total",
    }
    assert_no_secrets(manifest_fields, path="$.manifest_fields")
    assert len(manifest_fields["repeats_by_test_id"]) == 154

    # infer_schedule_from_manifest decodes escaped keys back to raw test_ids & exact hash
    inferred = infer_schedule_from_manifest(manifest_fields)
    assert inferred["is_legacy_inferred"] is False
    assert inferred["repeats_by_test_id"] == prom_spec.repeats_by_test_id
    assert inferred["repeats_by_test_id"]["main/node-isolate/local/error-formulation/01-ssh-key-rejected"] == 2
    assert inferred["repeats_by_test_id"]["main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected"] == 3
    assert (
        compute_repeat_schedule_hash(
            inferred["repeat_schedule"],
            inferred["repeats_by_test_id"],
            inferred["promoted_to_3x"],
        )
        == prom_spec.repeat_schedule_hash
    )

    # Validation guards
    with pytest.raises(ValueError, match="Unknown or non-applicable"):
        resolve_repeat_schedule(
            "3-2-1",
            applicable_test_variants=variants_by_tid,
            promoted_to_3x=("nonexistent/test/id",),
        )
    with pytest.raises(ValueError, match="not valid with repeat_schedule='5x'"):
        resolve_repeat_schedule(
            "5x",
            applicable_test_variants=variants_by_tid,
            promoted_to_3x=("init/e2e/1c-site/02-confirm-record-probes",),
        )
    with pytest.raises(ValueError, match="Unsupported repeat_schedule"):
        resolve_repeat_schedule("invalid", applicable_test_variants=variants_by_tid)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3. Equal-Weight Scoring Control Example, Incomplete Honesty & Secret Safety
# ---------------------------------------------------------------------------


def test_equal_weight_scoring_control_example_incomplete_and_secret_safety() -> None:
    """INV-3: Control example (3x 3/3 + 1x 0/1 -> 50.0% equal-weight vs 75.0% pair-based), incomplete honesty & secret-safe by_test."""
    tid_a = "init/e2e/1c-site/01-no-question"  # 3x in 3-2-1
    tid_b = "init/e2e/1c-site/02-confirm-record-probes"  # 1x in 3-2-1
    spec = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid_a: 1, tid_b: 1})

    selected_leaves = [
        {"test_id": tid_a, "test_hash": HEX_A, "kind": "e2e", "applicable_variants": ["default"]},
        {"test_id": tid_b, "test_hash": HEX_B, "kind": "e2e", "applicable_variants": ["default"]},
    ]
    seeds = {
        tid_a: {str(r): deterministic_seed(tid_a, r) for r in (1, 2, 3)},
        tid_b: {"1": deterministic_seed(tid_b, 1)},
    }
    manifest = _make_manifest(
        run_id="ew-control",
        selected_leaves=selected_leaves,
        seeds=seeds,
        repeat_schedule_spec=spec,
        repeats=3,
    )

    def _obs(tid: str, rep: int, status: str, thash: str) -> dict[str, Any]:
        return {
            "test_id": tid,
            "test_hash": thash,
            "variant": "default",
            "repeat": rep,
            "seed": deterministic_seed(tid, rep),
            "kind": "e2e",
            "session_id": f"sess-{tid}-{rep}",
            "metric_observations": [
                {
                    "test_id": tid,
                    "test_hash": thash,
                    "variant": "default",
                    "repeat": rep,
                    "seed": deterministic_seed(tid, rep),
                    "metric": "e2e-expected-state",
                    "status": status,
                },
                {
                    "test_id": tid,
                    "test_hash": thash,
                    "variant": "default",
                    "repeat": rep,
                    "seed": deterministic_seed(tid, rep),
                    "metric": "e2e",
                    "status": status,
                },
            ],
        }

    # Part A: Test A (3x) passes 3/3 (1.0), Test B (1x) fails 0/1 (0.0) -> EW=0.5, pair-based=0.75!
    obs_complete = [
        _obs(tid_a, 1, "pass", HEX_A),
        _obs(tid_a, 2, "pass", HEX_A),
        _obs(tid_a, 3, "pass", HEX_A),
        _obs(tid_b, 1, "fail", HEX_B),
    ]
    summary = recompute_reproducible_summary(manifest, obs_complete, write=False)
    assert summary["e2e_metrics"]["e2e"]["numerator"] == 3
    assert summary["e2e_metrics"]["e2e"]["denominator"] == 4
    assert summary["e2e_metrics"]["e2e"]["value"] == pytest.approx(0.75)

    ew = summary["equal_weight_metrics"]["e2e"]
    assert ew["applicable_tests"] == 2
    assert ew["complete_tests"] == 2
    assert ew["incomplete_tests"] == 0
    assert ew["value"] == pytest.approx(0.5)
    assert ew["confirmed_value"] == pytest.approx(0.5)
    by_t = {row["test_id"]: row for row in ew["by_test"]}
    assert by_t[tid_a]["planned_repeats"] == 3
    assert by_t[tid_a]["passed_repeats"] == 3
    assert by_t[tid_a]["test_pass_rate"] == pytest.approx(1.0)
    assert by_t[tid_a]["repeat_outcomes"] == {"1": "pass", "2": "pass", "3": "pass"}
    assert by_t[tid_b]["planned_repeats"] == 1
    assert by_t[tid_b]["failed_repeats"] == 1
    assert by_t[tid_b]["test_pass_rate"] == pytest.approx(0.0)
    assert by_t[tid_b]["repeat_outcomes"] == {"1": "fail"}

    # Part B: Incomplete repeat on Test B -> test_pass_rate is None, value is None, confirmed_value == 1.0
    obs_incomplete = [
        _obs(tid_a, 1, "pass", HEX_A),
        _obs(tid_a, 2, "pass", HEX_A),
        _obs(tid_a, 3, "pass", HEX_A),
        _obs(tid_b, 1, "incomplete", HEX_B),
    ]
    sum_inc = recompute_reproducible_summary(manifest, obs_incomplete, write=False)
    ew_inc = sum_inc["equal_weight_metrics"]["e2e"]
    assert ew_inc["applicable_tests"] == 2
    assert ew_inc["complete_tests"] == 1
    assert ew_inc["incomplete_tests"] == 1
    assert ew_inc["value"] is None
    assert ew_inc["confirmed_value"] == pytest.approx(1.0)
    by_t_inc = {row["test_id"]: row for row in ew_inc["by_test"]}
    assert by_t_inc[tid_b]["test_pass_rate"] is None
    assert by_t_inc[tid_b]["incomplete_repeats"] == 1
    assert by_t_inc[tid_b]["repeat_outcomes"] == {"1": "incomplete"}

    # Part C: Missing R3 observation on Test A (only R1 & R2 executed) -> Test A incomplete!
    obs_missing_r3 = [
        _obs(tid_a, 1, "pass", HEX_A),
        _obs(tid_a, 2, "pass", HEX_A),
        _obs(tid_b, 1, "fail", HEX_B),
    ]
    sum_miss = recompute_reproducible_summary(manifest, obs_missing_r3, write=False)
    ew_miss = sum_miss["equal_weight_metrics"]["e2e"]
    assert ew_miss["value"] is None
    assert ew_miss["complete_tests"] == 1
    assert ew_miss["incomplete_tests"] == 1
    assert ew_miss["confirmed_value"] == pytest.approx(0.0)
    by_t_miss = {row["test_id"]: row for row in ew_miss["by_test"]}
    assert by_t_miss[tid_a]["repeat_outcomes"] == {"1": "pass", "2": "pass", "3": "incomplete"}
    assert by_t_miss[tid_a]["test_pass_rate"] is None

    # Part D: Multi-variant composite mandatory rule (pass+incomplete=incomplete, fail+incomplete=fail)
    tid_mv = "init/e2e/1c-site/03-qa-question"  # 3x, 2 variants (srv-1c, web-01)
    spec_mv = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid_mv: 2})
    man_mv = _make_manifest(
        run_id="ew-multivar",
        selected_leaves=[{"test_id": tid_mv, "test_hash": HEX_C, "kind": "e2e", "applicable_variants": ["srv-1c", "web-01"]}],
        seeds={tid_mv: {str(r): deterministic_seed(tid_mv, r) for r in (1, 2, 3)}},
        repeat_schedule_spec=spec_mv,
        repeats=3,
    )
    obs_mv = [
        # R1: both pass -> pass
        {"test_id": tid_mv, "test_hash": HEX_C, "variant": "srv-1c", "repeat": 1, "metric_observations": [{"metric": "e2e", "status": "pass"}]},
        {"test_id": tid_mv, "test_hash": HEX_C, "variant": "web-01", "repeat": 1, "metric_observations": [{"metric": "e2e", "status": "pass"}]},
        # R2: srv-1c fail, web-01 missing -> fail (proven failure wins over missing!)
        {"test_id": tid_mv, "test_hash": HEX_C, "variant": "srv-1c", "repeat": 2, "metric_observations": [{"metric": "e2e", "status": "fail"}]},
        # R3: srv-1c pass, web-01 missing -> incomplete!
        {"test_id": tid_mv, "test_hash": HEX_C, "variant": "srv-1c", "repeat": 3, "metric_observations": [{"metric": "e2e", "status": "pass"}]},
    ]
    sum_mv = recompute_reproducible_summary(man_mv, obs_mv, write=False)
    mv_row = sum_mv["equal_weight_metrics"]["e2e"]["by_test"][0]
    assert mv_row["repeat_outcomes"] == {"1": "pass", "2": "fail", "3": "incomplete"}
    assert mv_row["test_pass_rate"] is None

    # Part E: Secret-audit safety on *ssh-key* small-class test IDs in both manifest & equal_weight_metrics.by_test!
    tid_ssh_loc = "main/node-isolate/local/error-formulation/01-ssh-key-rejected"  # 2x
    tid_ssh_orc = "main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected"  # 3x
    spec_ssh = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid_ssh_loc: 1, tid_ssh_orc: 1})
    man_ssh = _make_manifest(
        run_id="ew-ssh-safe",
        selected_leaves=[
            {"test_id": tid_ssh_loc, "test_hash": HEX_D, "kind": "node-isolate", "applicable_variants": ["default"]},
            {"test_id": tid_ssh_orc, "test_hash": HEX_E, "kind": "node-isolate", "applicable_variants": ["default"]},
        ],
        seeds={
            tid_ssh_loc: {str(r): deterministic_seed(tid_ssh_loc, r) for r in (1, 2)},
            tid_ssh_orc: {str(r): deterministic_seed(tid_ssh_orc, r) for r in (1, 2, 3)},
        },
        repeat_schedule_spec=spec_ssh,
        repeats=3,
    )
    obs_ssh = [
        {"test_id": tid_ssh_loc, "test_hash": HEX_D, "variant": "default", "repeat": 1, "metric_observations": [{"metric": "judge-local-error", "status": "pass"}]},
        {"test_id": tid_ssh_loc, "test_hash": HEX_D, "variant": "default", "repeat": 2, "metric_observations": [{"metric": "judge-local-error", "status": "fail"}]},
        {"test_id": tid_ssh_orc, "test_hash": HEX_E, "variant": "default", "repeat": 1, "metric_observations": [{"metric": "orch-clarify-C", "status": "pass"}]},
        {"test_id": tid_ssh_orc, "test_hash": HEX_E, "variant": "default", "repeat": 2, "metric_observations": [{"metric": "orch-clarify-C", "status": "pass"}]},
        {"test_id": tid_ssh_orc, "test_hash": HEX_E, "variant": "default", "repeat": 3, "metric_observations": [{"metric": "orch-clarify-C", "status": "fail"}]},
    ]
    sum_ssh = recompute_reproducible_summary(man_ssh, obs_ssh, write=False)
    assert_no_secrets(man_ssh, path="$.man_ssh")
    assert_no_secrets(sum_ssh, path="$.sum_ssh")
    assert isinstance(sum_ssh["equal_weight_metrics"]["judge-local-error"]["by_test"], list)
    assert sum_ssh["equal_weight_metrics"]["judge-local-error"]["by_test"][0]["test_id"] == tid_ssh_loc
    assert sum_ssh["equal_weight_metrics"]["judge-local-error"]["value"] == pytest.approx(0.5)
    assert sum_ssh["equal_weight_metrics"]["orch-clarify-C"]["by_test"][0]["test_id"] == tid_ssh_orc
    assert sum_ssh["equal_weight_metrics"]["orch-clarify-C"]["value"] == pytest.approx(2.0 / 3.0)


# ---------------------------------------------------------------------------
# 4. Full 489-Run 3-2-1 + Extra Observations Isolation, R1 Slice & Coverage
# ---------------------------------------------------------------------------


def test_extra_observations_separation_r1_slice_and_complete_coverage() -> None:
    """INV-4: 489 scheduled + unscheduled R2/R4/R5 isolates extras from ALL scheduled aggregates & preserves fmt/chains units."""
    plan = build_baseline_cycle_plan(TESTS_DIR, repeat_schedule="3-2-1")
    assert len(plan.items) == 489

    leaf_map: dict[str, dict[str, Any]] = {}
    seeds_map: dict[str, dict[str, int]] = {}
    for it in plan.items:
        if it.test_id not in leaf_map:
            leaf_map[it.test_id] = {
                "test_id": it.test_id,
                "test_hash": it.test_hash,
                "kind": it.kind,
                "applicable_variants": [],
            }
        if it.variant not in leaf_map[it.test_id]["applicable_variants"]:
            leaf_map[it.test_id]["applicable_variants"].append(it.variant)
        seeds_map.setdefault(it.test_id, {})[str(it.repeat)] = it.seed

    manifest = _make_manifest(
        run_id="full-321-plus-extra",
        selected_leaves=list(leaf_map.values()),
        seeds=seeds_map,
        repeat_schedule_spec=plan.schedule_spec(),
        repeats=3,
    )

    scheduled_records: list[dict[str, Any]] = []
    for idx, it in enumerate(plan.items, start=1):
        sid = f"s321-{idx}"
        rec: dict[str, Any] = {
            "test_id": it.test_id,
            "test_hash": it.test_hash,
            "variant": it.variant,
            "repeat": it.repeat,
            "seed": it.seed,
            "kind": it.kind,
            "stage": it.stage,
            "session_id": sid,
            "judge_status": "judged",
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": sid, "start_seq": 1, "end_seq": 3},
            "new_events": _make_model_turn_events(session_id=sid, event_prefix=f"ev-{idx}", fmt_json=True, fmt_schema=True),
            "metric_observations": [],
        }
        if it.kind == "chain":
            rec["chain_report"] = {
                "chain_id": it.test_id,
                "chain_hash": it.test_hash,
                "variant": it.variant,
                "repeat": it.repeat,
                "status": "pass",
                "passed_turns": 2,
                "total_turns": 2,
                "last_proven_turn": 2,
                "first_divergence": None,
            }
        elif it.kind == "e2e":
            # Make R2 of working_e2e fail on one test so we verify R1 slice stays 100% isolated from R2/R3!
            st = "fail" if (it.test_id == "main/e2e/info/02-cpu-now" and it.repeat == 2) else "pass"
            rec["metric_observations"] = [
                {"metric": "e2e-expected-state", "status": st},
                {"metric": "e2e", "status": st},
            ]
        else:
            primary_m = it.metrics[0] if it.metrics else "orch-agent-choice"
            rec["metric_observations"] = [{"metric": primary_m, "status": "pass"}]
        scheduled_records.append(rec)

    # Append 3 unscheduled extra observations (all deliberately FAIL + invalid format turn!):
    # 1) e19-a10-style unscheduled R2 of 1x test init/e2e/1c-site/02-confirm-record-probes[default]
    # 2) Post-hoc escalated R4 and R5 of 3x test main/e2e/info/02-cpu-now[default]
    extra_records = [
        {
            "test_id": "init/e2e/1c-site/02-confirm-record-probes",
            "test_hash": leaf_map["init/e2e/1c-site/02-confirm-record-probes"]["test_hash"],
            "variant": "default",
            "repeat": 2,
            "seed": deterministic_seed("init/e2e/1c-site/02-confirm-record-probes", 2),
            "kind": "e2e",
            "session_id": "s-extra-r2",
            "judge_status": "judged",
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s-extra-r2", "start_seq": 1, "end_seq": 4},
            "new_events": _make_model_turn_events(session_id="s-extra-r2", event_prefix="ev-extra-r2", fmt_json=False, fmt_schema=False),
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "fail"},
                {"metric": "e2e", "status": "fail"},
            ],
        },
        {
            "test_id": "main/e2e/info/02-cpu-now",
            "test_hash": leaf_map["main/e2e/info/02-cpu-now"]["test_hash"],
            "variant": "default",
            "repeat": 4,
            "seed": deterministic_seed("main/e2e/info/02-cpu-now", 4),
            "kind": "e2e",
            "session_id": "s-extra-r4",
            "judge_status": "judged",
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s-extra-r4", "start_seq": 1, "end_seq": 4},
            "new_events": _make_model_turn_events(session_id="s-extra-r4", event_prefix="ev-extra-r4", fmt_json=False, fmt_schema=False),
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "fail"},
                {"metric": "e2e", "status": "fail"},
            ],
        },
        {
            "test_id": "main/e2e/info/02-cpu-now",
            "test_hash": leaf_map["main/e2e/info/02-cpu-now"]["test_hash"],
            "variant": "default",
            "repeat": 5,
            "seed": deterministic_seed("main/e2e/info/02-cpu-now", 5),
            "kind": "e2e",
            "session_id": "s-extra-r5",
            "judge_status": "judged",
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s-extra-r5", "start_seq": 1, "end_seq": 4},
            "new_events": _make_model_turn_events(session_id="s-extra-r5", event_prefix="ev-extra-r5", fmt_json=False, fmt_schema=False),
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "fail"},
                {"metric": "e2e", "status": "fail"},
            ],
        },
    ]

    summary_clean = recompute_reproducible_summary(manifest, scheduled_records, write=False)
    summary_with_extra = recompute_reproducible_summary(manifest, scheduled_records + extra_records, write=False)
    assert_no_secrets(summary_with_extra, path="$.summary_with_extra")

    # 1. Extra observations isolated cleanly
    ext = summary_with_extra["extra_observations"]
    assert ext["count"] == 3
    assert [(it["test_id"], it["variant"], it["repeat"], it["planned_repeats"], it["reason"]) for it in ext["items"]] == [
        ("init/e2e/1c-site/02-confirm-record-probes", "default", 2, 1, "repeat_exceeds_schedule"),
        ("main/e2e/info/02-cpu-now", "default", 4, 3, "repeat_exceeds_schedule"),
        ("main/e2e/info/02-cpu-now", "default", 5, 3, "repeat_exceeds_schedule"),
    ]
    assert all(it["status"] == "fail" for it in ext["items"])

    # 2. Scheduled aggregates are 100% IDENTICAL with or without extra_observations!
    assert summary_with_extra["equal_weight_metrics"] == summary_clean["equal_weight_metrics"]
    assert summary_with_extra["primary_metrics"] == summary_clean["primary_metrics"]
    assert summary_with_extra["e2e_metrics"] == summary_clean["e2e_metrics"]
    assert summary_with_extra["r1_only_slice"] == summary_clean["r1_only_slice"]
    assert summary_with_extra["chains"] == summary_clean["chains"]
    assert summary_with_extra["format_metrics"]["fmt-json"]["numerator"] == 489
    assert summary_with_extra["format_metrics"]["fmt-json"]["denominator"] == 489
    assert summary_with_extra["format_metrics"]["fmt-json"]["value"] == pytest.approx(1.0)
    assert summary_with_extra["format_metrics"]["fmt-json"]["unit"] == "model_turn"
    assert summary_with_extra["format_metrics"]["fmt-schema"]["unit"] == "model_turn"
    assert "fmt-json" not in summary_with_extra["equal_weight_metrics"]
    assert "fmt-schema" not in summary_with_extra["equal_weight_metrics"]

    # 3. Chains stay per-variant/divergence (8 variants * 3 repeats = 24)
    assert summary_with_extra["chains"]["total"] == 24
    assert summary_with_extra["chains"]["passed"] == 24

    # 4. R1 slice reflects ONLY repeat==1 (215 planned & completed units, 100% pass despite R2 fail on 02-cpu-now!)
    r1 = summary_with_extra["r1_only_slice"]
    assert r1["repeat"] == 1
    assert r1["planned_units"] == 215
    assert r1["completed_units"] == 215
    assert r1["pending_judge_units"] == 0
    assert r1["e2e_metrics"]["e2e"]["value"] == pytest.approx(1.0)
    assert r1["format_metrics"]["fmt-json"]["denominator"] == 215
    assert r1["chains"]["total"] == 8

    # 5. Coverage tracks 489 scheduled + 3 extra = 492 total -> "complete"
    cov = summary_with_extra["coverage"]
    assert cov["schedule_mode"] == "3-2-1"
    assert cov["repeat_schedule"] == "3-2-1"
    assert cov["repeat_schedule_hash"] == plan.repeat_schedule_hash
    assert cov["planned_units_total"] == 489
    assert cov["scheduled_completed_units"] == 489
    assert cov["extra_unscheduled_units"] == 3
    assert cov["completed_units"] == 492
    assert cov["pending_judge_units"] == 0
    assert cov["coverage_status"] == "complete"

    # 6. 488 scheduled + 3 extra MUST remain "partial" (extras never mask missing scheduled units!)
    sum_488 = recompute_reproducible_summary(manifest, scheduled_records[:-1] + extra_records, write=False)
    cov_488 = sum_488["coverage"]
    assert cov_488["scheduled_completed_units"] == 488
    assert cov_488["extra_unscheduled_units"] == 3
    assert cov_488["completed_units"] == 491
    assert cov_488["coverage_status"] == "partial"


# ---------------------------------------------------------------------------
# 5. CLI --plan-only, --repeat-schedule, --promote-to-3x & --resume Drift Guard
# ---------------------------------------------------------------------------


def test_cli_repeat_schedule_plan_only_subset_and_resume_guard(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """INV-5: CLI flags work end-to-end, default remains 5x, --resume guards schedule & supports legacy 5x."""
    # 1. Default --plan-only remains 5x (1,075 runs)
    rc_5x = eval_cli_main(
        [
            "baseline",
            "--candidate",
            "qwen38-27b",
            "--tests-dir",
            str(TESTS_DIR),
            "--prompts-dir",
            str(PROMPTS_DIR),
            "--stand-reports-dir",
            str(STAND_REPORTS_DIR),
            "--plan-only",
        ]
    )
    assert rc_5x == 0
    out_5x = json.loads(capsys.readouterr().out)
    assert out_5x["repeat_schedule"] == "5x"
    assert out_5x["planned_units_total"] == 1075
    assert out_5x["plan"]["total_scheduled_items"] == 1075
    assert_no_secrets(out_5x, path="$.cli_plan_5x")

    # 2. --repeat-schedule 3-2-1 --plan-only -> 489 runs (R1=215, R2=199, R3=75) + 7 manifest fields
    rc_321 = eval_cli_main(
        [
            "baseline",
            "--candidate",
            "qwen38-27b",
            "--tests-dir",
            str(TESTS_DIR),
            "--prompts-dir",
            str(PROMPTS_DIR),
            "--stand-reports-dir",
            str(STAND_REPORTS_DIR),
            "--repeat-schedule",
            "3-2-1",
            "--plan-only",
        ]
    )
    assert rc_321 == 0
    out_321 = json.loads(capsys.readouterr().out)
    for k in (
        "repeat_schedule",
        "repeat_schedule_version",
        "repeat_schedule_hash",
        "promoted_to_3x",
        "repeats_by_test_id",
        "planned_runs_by_repeat",
        "planned_units_total",
    ):
        assert k in out_321
        assert k in out_321["plan"]
    assert out_321["repeat_schedule"] == "3-2-1"
    assert out_321["planned_runs_by_repeat"] == {"1": 215, "2": 199, "3": 75}
    assert out_321["planned_units_total"] == 489
    assert out_321["plan"]["total_scheduled_items"] == 489
    assert_no_secrets(out_321, path="$.cli_plan_321")

    # 3. --repeat-schedule 3-2-1 --promote-to-3x <all 9> --plan-only -> 521 runs
    rc_prom = eval_cli_main(
        [
            "baseline",
            "--candidate",
            "qwen38-27b",
            "--tests-dir",
            str(TESTS_DIR),
            "--prompts-dir",
            str(PROMPTS_DIR),
            "--stand-reports-dir",
            str(STAND_REPORTS_DIR),
            "--repeat-schedule",
            "3-2-1",
            "--promote-to-3x",
            ",".join(SCHEDULE_321_REMAINING_ADD_E2E_1X),
            "--plan-only",
        ]
    )
    assert rc_prom == 0
    out_prom = json.loads(capsys.readouterr().out)
    assert out_prom["planned_runs_by_repeat"] == {"1": 215, "2": 215, "3": 91}
    assert out_prom["planned_units_total"] == 521
    assert out_prom["plan"]["total_scheduled_items"] == 521
    assert out_prom["repeat_schedule_hash"] != out_321["repeat_schedule_hash"]

    # 4. Subset repeat filtering: --repeat-list 2 -> 199 items, --repeat-list 3 -> 75 items
    for rep_str, exp_count in (("2", 199), ("3", 75)):
        rc_sub = eval_cli_main(
            [
                "baseline",
                "--candidate",
                "qwen38-27b",
                "--tests-dir",
                str(TESTS_DIR),
                "--prompts-dir",
                str(PROMPTS_DIR),
                "--stand-reports-dir",
                str(STAND_REPORTS_DIR),
                "--repeat-schedule",
                "3-2-1",
                "--repeat-list",
                rep_str,
                "--plan-only",
            ]
        )
        assert rc_sub == 0
        out_sub = json.loads(capsys.readouterr().out)
        assert out_sub["plan"]["total_scheduled_items"] == exp_count
        assert all(it["repeat"] == int(rep_str) for it in out_sub["plan"]["items"])

    # 5. Orchestrator run + --resume drift guard on a 3-test subset (1x + 2x + 3x = 6 planned runs)
    subset_ids = (
        "init/e2e/1c-site/02-confirm-record-probes",  # 1x (1 variant) -> 1 run
        "main/node-isolate/local/error-formulation/01-ssh-key-rejected",  # 2x (1 variant) -> 2 runs
        "main/e2e/info/02-cpu-now",  # 3x (1 variant) -> 3 runs
    )
    runs_dir = tmp_path / "runs"

    def _pass_exec(item: Any, build_id: Any, role_prompts: Any, role_prompt_hashes: Any) -> dict[str, Any]:
        sid = f"ord-{item.order_index}-r{item.repeat}"
        evs = _make_model_turn_events(session_id=sid, event_prefix=f"o{item.order_index}-r{item.repeat}")
        mos = (
            [
                {"test_id": item.test_id, "test_hash": item.test_hash, "variant": item.variant, "repeat": item.repeat, "seed": item.seed, "metric": "e2e-expected-state", "status": "pass"},
                {"test_id": item.test_id, "test_hash": item.test_hash, "variant": item.variant, "repeat": item.repeat, "seed": item.seed, "metric": "e2e", "status": "pass"},
            ]
            if item.kind == "e2e"
            else [
                {"test_id": item.test_id, "test_hash": item.test_hash, "variant": item.variant, "repeat": item.repeat, "seed": item.seed, "metric": "judge-local-error", "status": "pass"},
            ]
        )
        return {
            "session_id": sid,
            "new_events": evs,
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": sid, "start_seq": 1, "end_seq": 3},
            "metric_observations": mos,
            "pending_judge_tasks": [],
        }

    # Execute R1 only -> partial (3 of 6 units)
    cfg_r1 = BaselineCycleConfig(
        run_id="cycle-321-resume",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        repeat_schedule="3-2-1",
        repeat_list=(1,),
        phase="all",
        test_ids=subset_ids,
        include_chains=False,
    )
    res_r1 = BaselineCycleOrchestrator(
        cfg_r1,
        item_executor=_pass_exec,
        judge_client=_StaticPassJudgeClient(),
    ).run()
    assert len(res_r1["executed_this_run"]) == 3
    assert res_r1["coverage"]["planned_units_total"] == 6
    assert res_r1["coverage"]["scheduled_completed_units"] == 3
    assert res_r1["coverage"]["coverage_status"] == "partial"

    man_on_disk = json.loads((runs_dir / "cycle-321-resume" / "manifest.json").read_text(encoding="utf-8"))
    assert man_on_disk["repeat_schedule"] == "3-2-1"
    assert man_on_disk["planned_runs_by_repeat"] == {"1": 3, "2": 2, "3": 1}
    assert man_on_disk["planned_units_total"] == 6
    assert_no_secrets(man_on_disk, path="$.man_on_disk")

    # Resume with drifted repeat_schedule="5x" MUST raise ResumeCompatibilityError!
    cfg_bad_mode = BaselineCycleConfig(
        run_id="cycle-321-resume",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        repeat_schedule="5x",
        repeat_list=(2,),
        phase="all",
        resume=True,
        test_ids=subset_ids,
        include_chains=False,
    )
    with pytest.raises(ResumeCompatibilityError, match="repeat_schedule"):
        BaselineCycleOrchestrator(cfg_bad_mode, item_executor=_pass_exec).run()

    # Resume with drifted promoted_to_3x MUST raise ResumeCompatibilityError!
    cfg_bad_prom = BaselineCycleConfig(
        run_id="cycle-321-resume",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        repeat_schedule="3-2-1",
        promoted_to_3x=("init/e2e/1c-site/02-confirm-record-probes",),
        repeat_list=(2, 3),
        phase="all",
        resume=True,
        test_ids=subset_ids,
        include_chains=False,
    )
    with pytest.raises(ResumeCompatibilityError, match="promoted_to_3x"):
        BaselineCycleOrchestrator(cfg_bad_prom, item_executor=_pass_exec).run()

    # Resume with matching schedule completes R2 + R3 -> 6/6 complete!
    cfg_rest = BaselineCycleConfig(
        run_id="cycle-321-resume",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        repeat_schedule="3-2-1",
        repeat_list=(2, 3),
        phase="all",
        resume=True,
        test_ids=subset_ids,
        include_chains=False,
    )
    res_done = BaselineCycleOrchestrator(
        cfg_rest,
        item_executor=_pass_exec,
        judge_client=_StaticPassJudgeClient(),
    ).run()
    assert len(res_done["executed_this_run"]) == 3
    assert res_done["coverage"]["scheduled_completed_units"] == 6
    assert res_done["coverage"]["planned_units_total"] == 6
    assert res_done["coverage"]["coverage_status"] == "complete"
    assert res_done["summary"]["equal_weight_metrics"]["e2e"]["value"] == pytest.approx(1.0)
    assert res_done["summary"]["r1_only_slice"]["completed_units"] == 3

    # 6. Legacy manifest (without repeat_schedule keys) -> resumes under 5x, rejects 3-2-1!
    cfg_leg = BaselineCycleConfig(
        run_id="legacy-5x-run",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        repeat_schedule="5x",
        planned_repeats=2,
        repeat_list=(1,),
        phase="all",
        test_ids=subset_ids,
        include_chains=False,
    )
    BaselineCycleOrchestrator(cfg_leg, item_executor=_pass_exec, judge_client=_StaticPassJudgeClient()).run()
    leg_man_path = runs_dir / "legacy-5x-run" / "manifest.json"
    leg_man = json.loads(leg_man_path.read_text(encoding="utf-8"))
    for k in (
        "repeat_schedule",
        "repeat_schedule_version",
        "repeat_schedule_hash",
        "promoted_to_3x",
        "repeats_by_test_id",
        "planned_runs_by_repeat",
        "planned_units_total",
    ):
        leg_man.pop(k, None)
    leg_man_path.write_text(json.dumps(leg_man, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Resuming legacy manifest under 3-2-1 MUST fail
    with pytest.raises(ResumeCompatibilityError, match="repeat_schedule"):
        BaselineCycleOrchestrator(
            BaselineCycleConfig(
                run_id="legacy-5x-run",
                candidate_profile="qwen38-27b",
                runs_dir=runs_dir,
                tests_dir=TESTS_DIR,
                prompts_dir=PROMPTS_DIR,
                stand_reports_dir=STAND_REPORTS_DIR,
                repeat_schedule="3-2-1",
                repeat_list=(2,),
                phase="all",
                resume=True,
                test_ids=subset_ids,
                include_chains=False,
            ),
            item_executor=_pass_exec,
        ).run()

    # Resuming legacy manifest under 5x MUST succeed cleanly
    res_leg_ok = BaselineCycleOrchestrator(
        BaselineCycleConfig(
            run_id="legacy-5x-run",
            candidate_profile="qwen38-27b",
            runs_dir=runs_dir,
            tests_dir=TESTS_DIR,
            prompts_dir=PROMPTS_DIR,
            stand_reports_dir=STAND_REPORTS_DIR,
            repeat_schedule="5x",
            planned_repeats=2,
            repeat_list=(2,),
            phase="all",
            resume=True,
            test_ids=subset_ids,
            include_chains=False,
        ),
        item_executor=_pass_exec,
        judge_client=_StaticPassJudgeClient(),
    ).run()
    assert res_leg_ok["coverage"]["coverage_status"] == "complete"
    assert res_leg_ok["coverage"]["scheduled_completed_units"] == 6


# ---------------------------------------------------------------------------
# 6. Cross-Cycle Comparison (3-2-1 vs 5x) & Read-Only Archived Runs Check
# ---------------------------------------------------------------------------


def test_cross_cycle_compare_321_vs_5x_and_archived_runs_readonly() -> None:
    """INV-6: Unified equal-weight + R1 comparison across 3-2-1 vs 5x, plus read-only archive recompute."""
    tid_a = "init/e2e/1c-site/01-no-question"  # 3x in 3-2-1, 5x in 5x
    tid_b = "init/e2e/1c-site/02-confirm-record-probes"  # 1x in 3-2-1, 5x in 5x
    leaves = [
        {"test_id": tid_a, "test_hash": HEX_A, "kind": "e2e", "applicable_variants": ["default"]},
        {"test_id": tid_b, "test_hash": HEX_B, "kind": "e2e", "applicable_variants": ["default"]},
    ]

    spec_321 = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid_a: 1, tid_b: 1})
    spec_5x = resolve_repeat_schedule("5x", applicable_test_variants={tid_a: 1, tid_b: 1})

    man_321 = _make_manifest(
        run_id="cur-321",
        selected_leaves=copy.deepcopy(leaves),
        seeds={
            tid_a: {str(r): deterministic_seed(tid_a, r) for r in (1, 2, 3)},
            tid_b: {"1": deterministic_seed(tid_b, 1)},
        },
        repeat_schedule_spec=spec_321,
        repeats=3,
    )
    man_5x = _make_manifest(
        run_id="ref-5x",
        selected_leaves=copy.deepcopy(leaves),
        seeds={
            tid_a: {str(r): deterministic_seed(tid_a, r) for r in range(1, 6)},
            tid_b: {str(r): deterministic_seed(tid_b, r) for r in range(1, 6)},
        },
        repeat_schedule_spec=spec_5x,
        repeats=5,
    )

    def _rec(tid: str, thash: str, rep: int, status: str, prefix: str) -> dict[str, Any]:
        sid = f"{prefix}-{tid}-{rep}"
        return {
            "test_id": tid,
            "test_hash": thash,
            "variant": "default",
            "repeat": rep,
            "seed": deterministic_seed(tid, rep),
            "kind": "e2e",
            "session_id": sid,
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": sid, "start_seq": 1, "end_seq": 3},
            "new_events": _make_model_turn_events(session_id=sid, event_prefix=f"{prefix}-ev-{tid}-{rep}"),
            "metric_observations": [
                {"test_id": tid, "test_hash": thash, "variant": "default", "repeat": rep, "seed": deterministic_seed(tid, rep), "metric": "e2e-expected-state", "status": status},
                {"test_id": tid, "test_hash": thash, "variant": "default", "repeat": rep, "seed": deterministic_seed(tid, rep), "metric": "e2e", "status": status},
            ],
        }

    # Current (3-2-1): Test A = [pass, pass, pass] (1.0), Test B = [fail] (0.0)
    obs_321 = [
        _rec(tid_a, HEX_A, 1, "pass", "c"),
        _rec(tid_a, HEX_A, 2, "pass", "c"),
        _rec(tid_a, HEX_A, 3, "pass", "c"),
        _rec(tid_b, HEX_B, 1, "fail", "c"),
    ]
    # Reference (5x): Test A = [pass, pass, fail, fail, fail] (common R1..R3 = 2/3), Test B = [pass, fail, fail, fail, fail] (common R1 = 1/1)
    obs_5x = [
        _rec(tid_a, HEX_A, 1, "pass", "r"),
        _rec(tid_a, HEX_A, 2, "pass", "r"),
        _rec(tid_a, HEX_A, 3, "fail", "r"),
        _rec(tid_a, HEX_A, 4, "fail", "r"),
        _rec(tid_a, HEX_A, 5, "fail", "r"),
        _rec(tid_b, HEX_B, 1, "pass", "r"),
        _rec(tid_b, HEX_B, 2, "fail", "r"),
        _rec(tid_b, HEX_B, 3, "fail", "r"),
        _rec(tid_b, HEX_B, 4, "fail", "r"),
        _rec(tid_b, HEX_B, 5, "fail", "r"),
    ]

    comp = compare_cycles((man_321, obs_321), (man_5x, obs_5x), reference_role="baseline")
    assert comp["status"] == "comparable"

    # schedule_diff surfaces schedule change cleanly
    sd = comp["schedule_diff"]
    assert sd == comp["factor_diff"]["schedule_diff"]
    assert sd["current_schedule"] == "3-2-1"
    assert sd["reference_schedule"] == "5x"
    assert sd["current_repeat_schedule_hash"] == spec_321.repeat_schedule_hash
    assert sd["reference_repeat_schedule_hash"] == spec_5x.repeat_schedule_hash
    assert sd["repeat_schedule_changed"] is True

    # Pair-based comparison over exact 4 common pairs: cur=3/4 (0.75), ref=3/4 (0.75), delta=0.0
    assert comp["metrics"]["e2e"]["comparable_count"] == 4
    assert comp["metrics"]["e2e"]["current_intersection_fraction"]["value"] == pytest.approx(0.75)
    assert comp["metrics"]["e2e"]["reference_fraction"]["value"] == pytest.approx(0.75)
    assert comp["metrics"]["e2e"]["delta_pp"] == pytest.approx(0.0)

    # Equal-weight comparison over the EXACT SAME common intersection (unified methodology on both sides!):
    # cur = (3/3 + 0/1) / 2 = 0.5; ref = (2/3 + 1/1) / 2 = 5/6 (~0.833333); delta = -33.333333 pp!
    ew_c = comp["equal_weight_comparison"]["e2e"]
    assert ew_c["status"] == "comparable"
    assert ew_c["comparable_tests"] == 2
    assert ew_c["comparable_pairs"] == 4
    assert ew_c["current_value"] == pytest.approx(0.5)
    assert ew_c["reference_value"] == pytest.approx(5.0 / 6.0)
    assert ew_c["delta_pp"] == pytest.approx((0.5 - 5.0 / 6.0) * 100.0, abs=1e-4)
    ew_by_t = {row["test_id"]: row for row in ew_c["by_test"]}
    assert ew_by_t[tid_a]["common_repeats"] == [1, 2, 3]
    assert ew_by_t[tid_b]["common_repeats"] == [1]

    # R1-only comparison slice: Test A (pass vs pass), Test B (fail vs pass) -> cur 1/2=0.5, ref 2/2=1.0, delta=-50.0pp
    r1_c = comp["r1_only_comparison"]
    assert r1_c["repeat"] == 1
    assert r1_c["status"] == "comparable"
    assert r1_c["metrics"]["e2e"]["comparable_count"] == 2
    assert r1_c["metrics"]["e2e"]["current_intersection_fraction"]["value"] == pytest.approx(0.5)
    assert r1_c["metrics"]["e2e"]["reference_fraction"]["value"] == pytest.approx(1.0)
    assert r1_c["metrics"]["e2e"]["delta_pp"] == pytest.approx(-50.0)

    # Verify compare_with_references and compare_e18_cycles surface all three additions identically
    with_refs = compare_with_references((man_321, obs_321), baseline=(man_5x, obs_5x))
    assert with_refs["baseline"]["equal_weight_comparison"]["e2e"]["current_value"] == pytest.approx(0.5)
    assert with_refs["baseline"]["schedule_diff"]["repeat_schedule_changed"] is True

    e18_c = compare_e18_cycles((man_321, obs_321), baseline=(man_5x, obs_5x))
    assert e18_c["vs_baseline"]["equal_weight_comparison"]["e2e"]["delta_pp"] == pytest.approx(
        (0.5 - 5.0 / 6.0) * 100.0, abs=1e-4
    )
    assert e18_c["vs_baseline"]["r1_only_comparison"]["metrics"]["e2e"]["delta_pp"] == pytest.approx(-50.0)
    assert e18_c["vs_baseline"]["schedule_diff"]["repeat_schedule_changed"] is True
    assert_no_secrets(e18_c, path="$.e18_c")

    # Read-only backward compatibility on archived runs/e19-a10-qwen38-27b & runs/e17-qwen38-27b (ZERO mutation!)
    for archive_name, exp_r1_completed in (
        ("e19-a10-qwen38-27b", 215),
        ("e17-qwen38-27b", None),
    ):
        arc_dir = RUNS_DIR / archive_name
        man_path = arc_dir / "manifest.json"
        if not man_path.is_file():
            continue
        sum_path = arc_dir / "summary.json"
        before_sum_sha = hashlib.sha256(sum_path.read_bytes()).hexdigest() if sum_path.is_file() else None
        before_man_sha = hashlib.sha256(man_path.read_bytes()).hexdigest()

        # Always verify legacy-5x schedule inference against committed manifest.json
        arc_manifest = json.loads(man_path.read_text(encoding="utf-8"))
        inferred = infer_schedule_from_manifest(arc_manifest)
        assert inferred["repeat_schedule"] == "5x"
        assert inferred["is_legacy_inferred"] is True
        assert len(inferred["repeats_by_test_id"]) == 154
        assert inferred["planned_units_total"] == 1075
        assert inferred["planned_runs_by_repeat"] == {"1": 215, "2": 215, "3": 215, "4": 215, "5": 215}

        # Guard raw recomputation on optional untracked observations.jsonl (absent on fresh git clones)
        if (arc_dir / "observations.jsonl").is_file():
            recomp = recompute_reproducible_summary(arc_dir, write=False)
            assert_no_secrets(recomp, path=f"$.{archive_name}")
            assert "equal_weight_metrics" in recomp and len(recomp["equal_weight_metrics"]) > 0
            assert "r1_only_slice" in recomp and recomp["r1_only_slice"]["repeat"] == 1
            assert recomp["extra_observations"]["count"] == 0  # legacy 5x manifest
            if exp_r1_completed is not None:
                assert recomp["r1_only_slice"]["planned_units"] == 215
                assert recomp["r1_only_slice"]["completed_units"] == exp_r1_completed

        # Strict read-only invariant: zero mutation on frozen archive files!
        if before_sum_sha is not None:
            assert hashlib.sha256(sum_path.read_bytes()).hexdigest() == before_sum_sha
        assert hashlib.sha256(man_path.read_bytes()).hexdigest() == before_man_sha


def test_recompute_legacy_5x_manifest_backward_compatibility_synthetic_fixture(tmp_path: Path) -> None:
    """Unconditional CI coverage: legacy pre-E-F12 5x manifest.json + observations.jsonl recompute cleanly."""
    legacy_dir = tmp_path / "legacy-5x-run"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    tid_a = "main/e2e/info/01-cpu-history-day-hour"
    tid_b = "main/node-isolate/orchestrator/delegated/01-disk-usage-1c"
    legacy_manifest: dict[str, Any] = {
        "run_id": "legacy-5x-synthetic",
        "created_at": "2026-04-01T00:00:00+00:00",
        "label": "baseline",
        "methodology_version": "0.5",
        "dataset_version": "0.5",
        "dataset_hash": "a" * 64,
        "selection": {
            "portion": "minimum",
            "modes": ["e2e", "node-isolate"],
            "mode": "all",
            "variants": ["default"],
            "repeats": 5,
            "selected_leaves": [
                {
                    "test_id": tid_a,
                    "kind": "e2e",
                    "test_hash": "1" * 64,
                    "applicable_variants": ["default"],
                },
                {
                    "test_id": tid_b,
                    "kind": "node-isolate",
                    "test_hash": "2" * 64,
                    "applicable_variants": ["default"],
                },
            ],
            "exclusions": [],
        },
        "seed_scheme": "sha256_u31(test_id\\x00repeat)",
        "seeds": {
            tid_a: {str(r): deterministic_seed(tid_a, r) for r in range(1, 6)},
            tid_b: {str(r): deterministic_seed(tid_b, r) for r in range(1, 6)},
        },
        "role_prompt_hashes": {"orchestrator": "f" * 64},
        "model": {"model_tag": "qwen38-27b", "runtime_tag_digest": "sha256:" + "9" * 64},
        "judge": JudgeManifestConfig(codex_cli_version="0.172.0").to_dict(),
    }
    obs_rows: list[dict[str, Any]] = []
    for rep in range(1, 6):
        obs_rows.append(
            {
                "test_id": tid_a,
                "test_hash": "1" * 64,
                "variant": "default",
                "repeat": rep,
                "seed": deterministic_seed(tid_a, rep),
                "kind": "e2e",
                "session_id": f"sess-a-r{rep}",
                "metric_observations": [
                    {
                        "test_id": tid_a,
                        "test_hash": "1" * 64,
                        "variant": "default",
                        "repeat": rep,
                        "seed": deterministic_seed(tid_a, rep),
                        "metric": "e2e",
                        "status": "pass" if rep <= 4 else "fail",
                        "kind": "e2e",
                        "session_id": f"sess-a-r{rep}",
                    }
                ],
            }
        )
        obs_rows.append(
            {
                "test_id": tid_b,
                "test_hash": "2" * 64,
                "variant": "default",
                "repeat": rep,
                "seed": deterministic_seed(tid_b, rep),
                "kind": "node-isolate",
                "session_id": f"sess-b-r{rep}",
                "metric_observations": [
                    {
                        "test_id": tid_b,
                        "test_hash": "2" * 64,
                        "variant": "default",
                        "repeat": rep,
                        "seed": deterministic_seed(tid_b, rep),
                        "metric": "orch-agent-choice",
                        "status": "pass",
                        "kind": "node-isolate",
                        "session_id": f"sess-b-r{rep}",
                    }
                ],
            }
        )

    man_path = legacy_dir / "manifest.json"
    obs_path = legacy_dir / "observations.jsonl"
    man_path.write_text(json.dumps(legacy_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    obs_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in obs_rows) + "\n",
        encoding="utf-8",
    )
    before_man_sha = hashlib.sha256(man_path.read_bytes()).hexdigest()

    inferred = infer_schedule_from_manifest(legacy_manifest)
    assert inferred["repeat_schedule"] == "5x"
    assert inferred["is_legacy_inferred"] is True
    assert inferred["planned_units_total"] == 10
    assert inferred["planned_runs_by_repeat"] == {"1": 2, "2": 2, "3": 2, "4": 2, "5": 2}

    recomp = recompute_reproducible_summary(legacy_dir, write=False)
    assert_no_secrets(recomp, path="$.legacy_5x_synthetic")
    assert recomp["equal_weight_metrics"]["e2e"]["value"] == pytest.approx(0.8)
    assert recomp["equal_weight_metrics"]["orch-agent-choice"]["value"] == pytest.approx(1.0)
    assert recomp["r1_only_slice"]["repeat"] == 1
    assert recomp["r1_only_slice"]["planned_units"] == 2
    assert recomp["r1_only_slice"]["completed_units"] == 2
    assert recomp["extra_observations"]["count"] == 0
    assert not (legacy_dir / "summary.json").exists()
    assert hashlib.sha256(man_path.read_bytes()).hexdigest() == before_man_sha
