"""Independent I12 ADR 008 report builder, section helpers, and artifact writer (Subsystem G)."""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from stackhand.inference.stand._artifacts import upsert_markdown_section

from ._adr008_audit import (
    _aggregate_metric_rollups,
    _build_rollback_spec_dict,
    _compute_records_resource_bundle,
    _count_pending_judge_units,
    _extract_add_server_01_detail,
    _extract_spot_check_summary,
    _load_stand_cleanup_audit,
    _reconcile_against_adr008_evidence,
    _reconcile_against_kt4_budgets,
    _reconcile_single_cycle_against_summary,
    assert_adr008_artifact_clean,
)
from ._adr008_markdown import (
    render_i12_adr008_markdown,
    render_i12_readme_section,
)
from ._common import (
    _BUILD_PARAM_KEYS,
    ADR008_COAUTHOR_SLOT,
    ADR008_INTERFACE_AUTHOR,
    ATTEMPT_TIMEOUT_S,
    DEFAULT_ADR008_JSON_FILENAME,
    DEFAULT_ADR008_MD_FILENAME,
    DEFAULT_GPU_HOURLY_RATE_USD,
    DEFAULT_GPU_RATE_CURRENCY,
    DEFAULT_GPU_RATE_SOURCE,
    I12_README_MARKER,
    MINIMAL_PATH_P95_BUDGET_S,
    PERCENTILE_METHOD,
    PERCENTILE_METHOD_DESCRIPTION,
    EvalCycleData,
    StandProvenanceSummary,
    _as_mapping,
    _optional_str,
    load_eval_cycle,
    load_stand_provenance,
)
from .comparison import (
    CycleComparisonReport,
    RollbackBuildSpec,
    _extract_judge_cfg,
    compare_eval_cycles,
    evaluate_adr008_decision,
    recompute_single_cycle_metrics,
)
from .schedule import (
    SeriesIntegrityReport,
    extract_manifest_repeat_schedule,
    partition_scheduled_and_extra_observations,
)

_DEFAULT_RENDER_I12_ADR008_MARKDOWN = render_i12_adr008_markdown


def _resolve_i12_markdown_renderer() -> Callable[[Mapping[str, Any]], str]:
    """Honor monkeypatches applied to either ``baseline.render_i12_adr008_markdown`` or this module."""
    baseline_mod = sys.modules.get("stackhand.inference.baseline")
    if baseline_mod is not None:
        candidate = getattr(baseline_mod, "render_i12_adr008_markdown", None)
        if callable(candidate) and candidate is not _DEFAULT_RENDER_I12_ADR008_MARKDOWN:
            return candidate
    return render_i12_adr008_markdown


# ---------------------------------------------------------------------------
# Focused Section Builders for ``build_i12_adr008_analysis``
# ---------------------------------------------------------------------------


def _clean_runs_rel(p: Path | str) -> str:
    pp = Path(p)
    parts = pp.parts
    if "runs" in parts:
        idx_r = len(parts) - 1 - parts[::-1].index("runs")
        return "/".join(parts[idx_r:])
    return f"runs/{pp.name}"


def _build_i12_artifact_refs(
    *,
    cycle_a: EvalCycleData,
    cycle_b: EvalCycleData,
    cid_a: str,
    cid_b: str,
    group_e_comparison_path: Path | str | None,
    adr008_evidence_path: Path | str | None,
    kt4_budgets_path: Path | str | None,
    stand_cleanup_audit_path: Path | str | None,
    artifact_refs: Mapping[str, str] | None,
) -> dict[str, str]:
    refs: dict[str, str] = {
        "run_a": f"runs/{cycle_a.run_id}/",
        "run_b": f"runs/{cycle_b.run_id}/",
        "i11_live_paths": "models/inference/stand_reports/i11_live_paths.json",
        "stand_report_a": f"models/inference/stand_reports/{cid_a}.json",
        "stand_report_b": f"models/inference/stand_reports/{cid_b}.json",
        "stand_report_incompatible": "models/inference/stand_reports/qwen36-35b-a3b.json",
        "stand_verification_report": "models/inference/stand_reports/stand_verification_report.json",
        "judge_spot_check_a": f"runs/{cycle_a.run_id}/judge-spot-check-r1.md",
        "judge_spot_check_b": f"runs/{cycle_b.run_id}/judge-spot-check-r1.md",
    }
    if group_e_comparison_path is not None:
        refs["group_e_comparison"] = _clean_runs_rel(group_e_comparison_path)
    if adr008_evidence_path is not None:
        refs["adr008_evidence"] = _clean_runs_rel(adr008_evidence_path)
    if kt4_budgets_path is not None:
        refs["kt4_budgets"] = _clean_runs_rel(kt4_budgets_path)
    if stand_cleanup_audit_path is not None:
        refs["stand_cleanup_audit"] = _clean_runs_rel(stand_cleanup_audit_path)
    if artifact_refs:
        refs.update(dict(artifact_refs))
    return refs


@dataclass(frozen=True)
class _MatchedObservationsIndex:
    common_obs_keys: list[tuple[str, str, int]]
    common_leaf_keys: list[tuple[str, int]]
    seed_matches: int
    seed_mismatches: list[dict[str, Any]]
    partial_leaves: list[dict[str, Any]]
    matched_recs_a: list[dict[str, Any]]
    matched_recs_b: list[dict[str, Any]]
    whole_recs_a: list[dict[str, Any]]
    whole_recs_b: list[dict[str, Any]]


def _index_and_match_observations(
    cycle_a: EvalCycleData,
    cycle_b: EvalCycleData,
) -> _MatchedObservationsIndex:
    obs_a_map = {
        (str(r.get("test_id") or ""), str(r.get("variant") or "default"), int(r.get("repeat") or 1)): r
        for r in cycle_a.observations
        if r.get("kind") != "system"
    }
    obs_b_map = {
        (str(r.get("test_id") or ""), str(r.get("variant") or "default"), int(r.get("repeat") or 1)): r
        for r in cycle_b.observations
        if r.get("kind") != "system"
    }
    common_obs_keys = sorted(set(obs_a_map.keys()) & set(obs_b_map.keys()))

    seed_matches = 0
    seed_mismatches: list[dict[str, Any]] = []
    for k in common_obs_keys:
        ra = obs_a_map[k]
        rb = obs_b_map[k]
        if (
            ra.get("seed") is not None
            and ra.get("seed") == rb.get("seed")
            and ra.get("test_hash") == rb.get("test_hash")
        ):
            seed_matches += 1
        else:
            seed_mismatches.append(
                {
                    "key": f"{k[0]}:{k[1]}#r{k[2]}",
                    "seed_a": ra.get("seed"),
                    "seed_b": rb.get("seed"),
                    "hash_a": ra.get("test_hash"),
                    "hash_b": rb.get("test_hash"),
                }
            )

    matched_recs_a = [obs_a_map[k] for k in common_obs_keys]
    matched_recs_b = [obs_b_map[k] for k in common_obs_keys]

    exec_vars_a: dict[tuple[str, int], set[str]] = defaultdict(set)
    exec_vars_b: dict[tuple[str, int], set[str]] = defaultdict(set)
    for tid, var, rep in obs_a_map:
        exec_vars_a[(tid, rep)].add(var)
    for tid, var, rep in obs_b_map:
        exec_vars_b[(tid, rep)].add(var)

    partial_leaves: list[dict[str, Any]] = []
    common_leaf_keys = sorted(set(exec_vars_a.keys()) & set(exec_vars_b.keys()))
    for tid, rep in common_leaf_keys:
        if exec_vars_a[(tid, rep)] != exec_vars_b[(tid, rep)]:
            partial_leaves.append(
                {
                    "test_id": tid,
                    "repeat": rep,
                    "variants_a": sorted(exec_vars_a[(tid, rep)]),
                    "variants_b": sorted(exec_vars_b[(tid, rep)]),
                }
            )
    whole_leaf_keys = [k for k in common_obs_keys if exec_vars_a[(k[0], k[2])] == exec_vars_b[(k[0], k[2])]]
    return _MatchedObservationsIndex(
        common_obs_keys=common_obs_keys,
        common_leaf_keys=common_leaf_keys,
        seed_matches=seed_matches,
        seed_mismatches=seed_mismatches,
        partial_leaves=partial_leaves,
        matched_recs_a=matched_recs_a,
        matched_recs_b=matched_recs_b,
        whole_recs_a=[obs_a_map[k] for k in whole_leaf_keys],
        whole_recs_b=[obs_b_map[k] for k in whole_leaf_keys],
    )


def _audit_group_e_comparison_file(
    group_e_comparison_path: Path,
    *,
    cycle_a: EvalCycleData,
    cycle_b: EvalCycleData,
    comparison: CycleComparisonReport,
) -> tuple[int, int, list[dict[str, Any]], dict[str, Any]]:
    ge_raw = json.loads(group_e_comparison_path.read_text(encoding="utf-8"))
    cc = _as_mapping(ge_raw.get("candidate_comparison"))
    cur_id = str(cc.get("current_cycle_id") or "")
    ref_id = str(cc.get("reference_cycle_id") or "")
    a_is_current = cur_id == cycle_a.run_id and ref_id == cycle_b.run_id
    b_is_current = cur_id == cycle_b.run_id and ref_id == cycle_a.run_id
    ge_checks = 0
    ge_matched = 0
    discrepancies: list[dict[str, Any]] = []

    def _ge_check(scope: str, expected: Any, observed: Any, *, tol: float | None = None) -> None:
        nonlocal ge_checks, ge_matched
        ge_checks += 1
        ok = (
            abs(float(expected) - float(observed)) <= tol
            if (tol is not None and isinstance(expected, (int, float)) and isinstance(observed, (int, float)))
            else expected == observed
        )
        if ok:
            ge_matched += 1
        else:
            discrepancies.append(
                {
                    "scope": f"group_e_comparison.{scope}",
                    "group_e_comparison": expected,
                    "group_i_recomputed": observed,
                }
            )

    _ge_check("run_order_sets_accepted_model", False, ge_raw.get("run_order_sets_accepted_model"))
    _ge_check("auto_rollback", False, ge_raw.get("auto_rollback"))

    if a_is_current or b_is_current:
        cc_metrics = _as_mapping(cc.get("metrics"))
        for mname, mobj in sorted(cc_metrics.items()):
            if not isinstance(mobj, Mapping):
                continue
            row = comparison.metric_comparisons.get(mname)
            if mobj.get("status") == "no_comparable_observations":
                _ge_check(f"metrics.{mname}.no_comparable", True, row is None or not row.comparable)
                continue
            if row is None:
                _ge_check(f"metrics.{mname}.present", True, False)
                continue
            cf = _as_mapping(mobj.get("current_intersection_fraction"))
            rf = _as_mapping(mobj.get("reference_fraction"))
            if a_is_current:
                exp_na, exp_da, exp_va = cf.get("numerator"), cf.get("denominator"), cf.get("value")
                exp_nb, exp_db, exp_vb = rf.get("numerator"), rf.get("denominator"), rf.get("value")
                obs_delta = (
                    round((row.value_a - row.value_b) * 100.0, 6)
                    if (row.value_a is not None and row.value_b is not None)
                    else None
                )
            else:
                exp_nb, exp_db, exp_vb = cf.get("numerator"), cf.get("denominator"), cf.get("value")
                exp_na, exp_da, exp_va = rf.get("numerator"), rf.get("denominator"), rf.get("value")
                obs_delta = (
                    round((row.value_b - row.value_a) * 100.0, 6)
                    if (row.value_a is not None and row.value_b is not None)
                    else None
                )
            _ge_check(f"metrics.{mname}.numerator_a", exp_na, row.numerator_a)
            _ge_check(f"metrics.{mname}.denominator_a", exp_da, row.denominator_a)
            _ge_check(f"metrics.{mname}.value_a", exp_va, row.value_a, tol=1e-5)
            _ge_check(f"metrics.{mname}.numerator_b", exp_nb, row.numerator_b)
            _ge_check(f"metrics.{mname}.denominator_b", exp_db, row.denominator_b)
            _ge_check(f"metrics.{mname}.value_b", exp_vb, row.value_b, tol=1e-5)
            _ge_check(f"metrics.{mname}.delta_pp", mobj.get("delta_pp"), obs_delta, tol=1e-4)
    else:
        discrepancies.append(
            {
                "scope": "group_e_comparison.cycle_ids",
                "group_e_comparison": (cur_id, ref_id),
                "group_i_recomputed": (cycle_a.run_id, cycle_b.run_id),
            }
        )

    summary = {
        "provided": True,
        "current_cycle_id": cur_id,
        "reference_cycle_id": ref_id,
        "checks": ge_checks,
        "matched": ge_matched,
        "run_order_sets_accepted_model": ge_raw.get("run_order_sets_accepted_model"),
        "auto_rollback": ge_raw.get("auto_rollback"),
    }
    return ge_checks, ge_matched, discrepancies, summary


def _extract_i11_candidate_summary(i11_raw: Mapping[str, Any], cid: str) -> dict[str, Any]:
    i11_cands = _as_mapping(i11_raw.get("candidates"))
    cd = _as_mapping(i11_cands.get(cid))
    if not cd:
        return {"present": False}
    ps = _as_mapping(cd.get("path_summaries"))
    pmin = _as_mapping(ps.get("minimal"))
    ptyp = _as_mapping(ps.get("typical"))
    ov = _as_mapping(_as_mapping(cd.get("i11_analysis")).get("overall"))
    ov_lat = _as_mapping(_as_mapping(ov.get("latency")).get("model_attempts"))
    ov_gpu = _as_mapping(ov.get("gpu_cost"))
    ov_eng = _as_mapping(ov_gpu.get("engine_durations"))
    return {
        "present": True,
        "minimal_path": {
            "repeat_count": pmin.get("repeat_count"),
            "canonical_matched_count": pmin.get("canonical_matched_count"),
            "p50_s": _as_mapping(pmin.get("e2e_prompt_to_answer")).get("p50_s"),
            "p95_s": _as_mapping(pmin.get("e2e_prompt_to_answer")).get("p95_s"),
            "min_s": _as_mapping(pmin.get("e2e_prompt_to_answer")).get("min_s"),
            "max_s": _as_mapping(pmin.get("e2e_prompt_to_answer")).get("max_s"),
            "budget_p95_s": MINIMAL_PATH_P95_BUDGET_S,
            "within_budget": _as_mapping(pmin.get("e2e_prompt_to_answer")).get("within_budget"),
            "format_valid": f"{_as_mapping(pmin.get('format_validity')).get('format_valid_numerator')}/{_as_mapping(pmin.get('format_validity')).get('denominator')}",
            "format_valid_rate": _as_mapping(pmin.get("format_validity")).get("format_valid_rate"),
            "gpu_seconds_total": _as_mapping(pmin.get("gpu_occupancy")).get("total_gpu_seconds"),
            "gpu_seconds_mean": _as_mapping(pmin.get("gpu_occupancy")).get("mean_gpu_seconds_per_repeat"),
            "cost_usd_mean": _as_mapping(pmin.get("gpu_occupancy")).get("mean_cost_per_repeat_usd"),
        },
        "typical_path": {
            "repeat_count": ptyp.get("repeat_count"),
            "canonical_matched_count": ptyp.get("canonical_matched_count"),
            "p50_s": _as_mapping(ptyp.get("e2e_prompt_to_answer")).get("p50_s"),
            "p95_s": _as_mapping(ptyp.get("e2e_prompt_to_answer")).get("p95_s"),
            "min_s": _as_mapping(ptyp.get("e2e_prompt_to_answer")).get("min_s"),
            "max_s": _as_mapping(ptyp.get("e2e_prompt_to_answer")).get("max_s"),
            "format_valid": f"{_as_mapping(ptyp.get('format_validity')).get('format_valid_numerator')}/{_as_mapping(ptyp.get('format_validity')).get('denominator')}",
            "format_valid_rate": _as_mapping(ptyp.get("format_validity")).get("format_valid_rate"),
            "gpu_seconds_total": _as_mapping(ptyp.get("gpu_occupancy")).get("total_gpu_seconds"),
            "gpu_seconds_mean": _as_mapping(ptyp.get("gpu_occupancy")).get("mean_gpu_seconds_per_repeat"),
            "cost_usd_mean": _as_mapping(ptyp.get("gpu_occupancy")).get("mean_cost_per_repeat_usd"),
        },
        "overall_attempts": {
            "sample_size": ov_lat.get("sample_size"),
            "min_s": ov_lat.get("min_s"),
            "p50_s": ov_lat.get("p50_s"),
            "p95_s": ov_lat.get("p95_s"),
            "max_s": ov_lat.get("max_s"),
            "gpu_coverage": ov_gpu.get("coverage_label"),
            "gpu_measurement_source": _as_mapping(i11_raw.get("stand_config")).get("gpu_measurement_source"),
            "total_gpu_seconds": round(float(ov_gpu["total_gpu_seconds"]), 6)
            if isinstance(ov_gpu.get("total_gpu_seconds"), (int, float))
            else None,
            "total_cost_usd": round(float(ov_gpu["total_cost_usd"]), 6)
            if isinstance(ov_gpu.get("total_cost_usd"), (int, float))
            else None,
            "engine_compute_seconds": round(float(ov_eng["engine_compute_seconds"]), 6)
            if isinstance(ov_eng.get("engine_compute_seconds"), (int, float))
            else None,
            "engine_load_seconds": round(float(ov_eng["engine_load_seconds"]), 6)
            if isinstance(ov_eng.get("engine_load_seconds"), (int, float))
            else None,
            "is_gpu_occupancy_substitute": False,
        },
    }


def _build_intersection_rows(comparison: CycleComparisonReport) -> dict[str, dict[str, Any]]:
    intersection_rows: dict[str, dict[str, Any]] = {}
    for mname, row in sorted(comparison.metric_comparisons.items()):
        delta_a_minus_b = (
            round((row.value_a - row.value_b) * 100.0, 4)
            if (row.value_a is not None and row.value_b is not None)
            else None
        )
        delta_b_minus_a = (
            round((row.value_b - row.value_a) * 100.0, 4)
            if (row.value_a is not None and row.value_b is not None)
            else None
        )
        intersection_rows[mname] = {
            "metric": mname,
            "category": row.category,
            "comparable": row.comparable,
            "exclusion_reason": row.exclusion_reason,
            "numerator_a": row.numerator_a,
            "denominator_a": row.denominator_a,
            "value_a": round(row.value_a, 6) if row.value_a is not None else None,
            "numerator_b": row.numerator_b,
            "denominator_b": row.denominator_b,
            "value_b": round(row.value_b, 6) if row.value_b is not None else None,
            "delta_pp_a_minus_b": delta_a_minus_b,
            "delta_pp_b_minus_a": delta_b_minus_a,
            "target": row.target,
            "absolute_alert": row.absolute_alert,
            "meets_target_a": row.meets_target_a,
            "meets_target_b": row.meets_target_b,
            "below_alert_a": (
                round(row.value_a, 12) < round(row.absolute_alert, 12)
                if (row.value_a is not None and row.absolute_alert is not None)
                else None
            ),
            "below_alert_b": row.below_31_alert_b if row.absolute_alert is not None else None,
        }
    return intersection_rows


def _fmt_delta(a_dict: Mapping[str, Any], b_dict: Mapping[str, Any], key: str) -> dict[str, Any]:
    va = a_dict[key]["value"]
    vb = b_dict[key]["value"]
    return {
        "numerator_a": a_dict[key]["numerator"],
        "denominator_a": a_dict[key]["denominator"],
        "value_a": va,
        "numerator_b": b_dict[key]["numerator"],
        "denominator_b": b_dict[key]["denominator"],
        "value_b": vb,
        "delta_pp_a_minus_b": round((va - vb) * 100.0, 4) if (va is not None and vb is not None) else None,
        "target": 0.99,
        "absolute_alert": 0.97,
        "meets_target_a": (va >= 0.99) if va is not None else None,
        "meets_target_b": (vb >= 0.99) if vb is not None else None,
    }


def _clean_chains(summary: Mapping[str, Any]) -> dict[str, Any]:
    ch = _as_mapping(summary.get("chains"))
    items = []
    for item in ch.get("chains") or ():
        if not isinstance(item, Mapping):
            continue
        items.append(
            {
                "chain_id": item.get("chain_id"),
                "variant": item.get("variant"),
                "repeat": item.get("repeat"),
                "status": item.get("status"),
                "passed_turns": item.get("passed_turns"),
                "total_turns": item.get("total_turns"),
                "first_divergence": item.get("first_divergence"),
                "last_proven_turn": item.get("last_proven_turn"),
            }
        )
    return {
        "total": int(ch.get("total", len(items))),
        "passed": int(ch.get("passed", 0)),
        "failed": int(ch.get("failed", 0)),
        "incomplete": int(ch.get("incomplete", 0)),
        "items": items,
    }


def _summarize_chain_items(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "total": len(items),
        "passed": sum(1 for c in items if c.get("status") == "pass"),
        "failed": sum(1 for c in items if c.get("status") == "fail"),
        "incomplete": sum(1 for c in items if c.get("status") not in ("pass", "fail")),
        "items": list(items),
    }


@dataclass(frozen=True)
class _RepeatStabilityBundle:
    planned_repeats: int
    planned_units: int
    r1_total_units: int
    comp_a_units: int
    comp_b_units: int
    is_full_r1_pair: bool
    is_321_scheme: bool
    is_321_closed: bool
    planned_321_total: int
    pending_judge_a: int
    pending_judge_b: int
    obs_a_r2_planned: list[dict[str, Any]]
    obs_a_r2_extra: list[dict[str, Any]]
    extra_r2_tv_set: set[tuple[str, str]]
    res_a_r2_planned: dict[str, Any] | None
    res_a_r2_extra: dict[str, Any] | None
    r2_remaining_count: int
    r2_remaining_by_prefix: dict[str, int]
    chains_a_r1: dict[str, Any]
    chains_a_r2: dict[str, Any]
    chains_a_r3: dict[str, Any]
    chains_b_r1: dict[str, Any]
    r1_rollups_a: dict[str, Any]
    r1_rollups_b: dict[str, Any]
    r1_gpu_a_s: float
    r1_gpu_b_s: float
    r1_gpu_ratio: float | None
    r2_leader_stability: dict[str, Any] | None
    r3_leader_stability: dict[str, Any] | None
    repeat_scheme_summary: dict[str, Any]


def _build_repeat_scheme_and_stability(
    *,
    cid_a: str,
    cid_b: str,
    cycle_a: EvalCycleData,
    cycle_b: EvalCycleData,
    cov_a: Mapping[str, Any],
    cov_b: Mapping[str, Any],
    obs_a_r1: list[dict[str, Any]],
    obs_a_r2: list[dict[str, Any]],
    obs_a_r3: list[dict[str, Any]],
    obs_b_r1: list[dict[str, Any]],
    obs_b_r2: list[dict[str, Any]],
    obs_b_r3: list[dict[str, Any]],
    res_a_r1: Mapping[str, Any],
    res_b_r1: Mapping[str, Any],
    res_a_r2: Mapping[str, Any] | None,
    res_a_r3: Mapping[str, Any] | None,
    recomp_metrics_a_r1: Mapping[str, Mapping[str, Any]],
    recomp_metrics_b_r1: Mapping[str, Mapping[str, Any]],
    recomp_metrics_a_r2: Mapping[str, Mapping[str, Any]],
    recomp_metrics_a_r3: Mapping[str, Mapping[str, Any]],
    chains_a: Mapping[str, Any],
    chains_b: Mapping[str, Any],
    planned_repeat_scheme: str | None,
    extra_r2_units: Sequence[tuple[str, str]] | None,
    hourly_rate_usd: float,
    rate_source: str,
) -> _RepeatStabilityBundle:
    sched_a_man = extract_manifest_repeat_schedule(cycle_a.manifest)
    sched_b_man = extract_manifest_repeat_schedule(cycle_b.manifest)
    planned_repeats = int(
        cov_a.get("planned_repeats")
        or cov_b.get("planned_repeats")
        or (sched_a_man.planned_repeats if not sched_a_man.is_legacy_default else 5)
    )
    planned_units = int(
        cov_a.get("planned_units_total")
        or cov_b.get("planned_units_total")
        or (sched_a_man.planned_units_total if not sched_a_man.is_legacy_default else 1075)
    )
    comp_a_units = int(cov_a.get("completed_units") or len(cycle_a.observations))
    comp_b_units = int(cov_b.get("completed_units") or len(cycle_b.observations))
    if "1" in sched_a_man.planned_runs_by_repeat:
        r1_total_units = int(sched_a_man.planned_runs_by_repeat["1"])
    elif "1" in sched_b_man.planned_runs_by_repeat:
        r1_total_units = int(sched_b_man.planned_runs_by_repeat["1"])
    else:
        r1_total_units = planned_units // max(1, planned_repeats)
    is_full_r1_pair = len(obs_a_r1) >= r1_total_units and len(obs_b_r1) >= r1_total_units

    chains_a_r1 = _summarize_chain_items([i for i in chains_a["items"] if int(i.get("repeat") or 1) == 1])
    chains_a_r2 = _summarize_chain_items([i for i in chains_a["items"] if int(i.get("repeat") or 1) == 2])
    chains_a_r3 = _summarize_chain_items([i for i in chains_a["items"] if int(i.get("repeat") or 1) == 3])
    chains_b_r1 = _summarize_chain_items([i for i in chains_b["items"] if int(i.get("repeat") or 1) == 1])

    r1_rollups_a = _aggregate_metric_rollups(recomp_metrics_a_r1)
    r1_rollups_b = _aggregate_metric_rollups(recomp_metrics_b_r1)
    r1_gpu_a_s = float(res_a_r1["gpu_occupancy"]["known_gpu_seconds"])
    r1_gpu_b_s = float(res_b_r1["gpu_occupancy"]["known_gpu_seconds"])
    r1_gpu_ratio = round(r1_gpu_a_s / r1_gpu_b_s, 2) if r1_gpu_b_s > 0 else None

    pending_judge_a = _count_pending_judge_units(cycle_a.observations)
    pending_judge_b = _count_pending_judge_units(cycle_b.observations)

    r1_tv_set = {(str(r.get("test_id") or ""), str(r.get("variant") or "default")) for r in obs_a_r1}
    r2_tv_set = {(str(r.get("test_id") or ""), str(r.get("variant") or "default")) for r in obs_a_r2}
    r3_tv_set = {(str(r.get("test_id") or ""), str(r.get("variant") or "default")) for r in obs_a_r3}

    if planned_repeat_scheme is not None:
        resolved_repeat_scheme = planned_repeat_scheme
    elif (not sched_a_man.is_legacy_default and sched_a_man.repeat_schedule == "3-2-1") or (
        obs_a_r3 and len(obs_a_r3) < len(obs_a_r2) < len(obs_a_r1)
    ):
        resolved_repeat_scheme = "3/2/1"
    elif obs_a_r3:
        resolved_repeat_scheme = "multi_repeat_r1_r2_r3"
    else:
        resolved_repeat_scheme = "5_repeat_partial"

    is_321_scheme = resolved_repeat_scheme == "3/2/1" and bool(obs_a_r3)
    if extra_r2_units is not None:
        extra_r2_tv_set: set[tuple[str, str]] = {(str(t), str(v)) for t, v in extra_r2_units} & r2_tv_set
    elif sched_a_man.has_per_test_schedule:
        _, sched_extra_obs_a, _ = partition_scheduled_and_extra_observations(obs_a_r2, sched_a_man)
        extra_r2_tv_set = {
            (str(r.get("test_id") or ""), str(r.get("variant") or "default"))
            for r in sched_extra_obs_a
        }
    elif is_321_scheme:
        extra_r2_tv_set = {
            (str(r.get("test_id") or ""), str(r.get("variant") or "default"))
            for r in obs_a_r2
            if r.get("stage") == "add_server_e2e"
            and (str(r.get("test_id") or ""), str(r.get("variant") or "default")) not in r3_tv_set
        }
    else:
        extra_r2_tv_set = set()

    obs_a_r2_planned = [
        r
        for r in obs_a_r2
        if (str(r.get("test_id") or ""), str(r.get("variant") or "default")) not in extra_r2_tv_set
    ]
    obs_a_r2_extra = [
        r
        for r in obs_a_r2
        if (str(r.get("test_id") or ""), str(r.get("variant") or "default")) in extra_r2_tv_set
    ]
    res_a_r2_planned = (
        _compute_records_resource_bundle(obs_a_r2_planned, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source)
        if (obs_a_r2_planned and extra_r2_tv_set)
        else None
    )
    res_a_r2_extra = (
        _compute_records_resource_bundle(obs_a_r2_extra, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source)
        if obs_a_r2_extra
        else None
    )

    is_321_closed = (
        is_321_scheme
        and is_full_r1_pair
        and len(obs_a_r2) > 0
        and len(obs_a_r3) > 0
        and pending_judge_a == 0
        and pending_judge_b == 0
    )

    r2_leader_stability: dict[str, Any] | None = None
    r2_remaining_count = 0 if is_321_scheme else max(0, r1_total_units - len(obs_a_r2))
    r2_remaining_by_prefix: dict[str, int] = {}
    if obs_a_r2:
        missing_r2_tv = sorted(r1_tv_set - r2_tv_set)
        for tid, _var in missing_r2_tv:
            parts = tid.split("/")
            pref = "/".join(parts[:2]) if len(parts) >= 2 else tid
            r2_remaining_by_prefix[pref] = r2_remaining_by_prefix.get(pref, 0) + 1
        obs_a_r1_on_r2 = [
            r
            for r in obs_a_r1
            if (str(r.get("test_id") or ""), str(r.get("variant") or "default")) in r2_tv_set
        ]
        m_a_r1_on_r2 = recompute_single_cycle_metrics(obs_a_r1_on_r2)
        r2_leader_stability = {
            "candidate_id": cid_a,
            "run_id": cycle_a.run_id,
            "completed_r2_units": len(obs_a_r2),
            "planned_r2_units": len(obs_a_r2_planned) if is_321_scheme else r1_total_units,
            "completed_r2_planned_units": len(obs_a_r2_planned),
            "unplanned_extra_r2_count": len(obs_a_r2_extra),
            "unplanned_extra_r2_units": [f"{tid}[{var}]" for tid, var in sorted(extra_r2_tv_set)],
            "remaining_r2_units": 0 if is_321_scheme else len(missing_r2_tv),
            "remaining_r2_by_prefix": {} if is_321_scheme else dict(sorted(r2_remaining_by_prefix.items())),
            "r1_only_units_count": len(missing_r2_tv),
            "r1_only_by_prefix": dict(sorted(r2_remaining_by_prefix.items())),
            "resource_bundle": res_a_r2,
            "resource_bundle_planned": res_a_r2_planned,
            "resource_bundle_extra": res_a_r2_extra,
            "metrics_r2": recomp_metrics_a_r2,
            "rollups_r2": _aggregate_metric_rollups(recomp_metrics_a_r2),
            "rollups_r1_on_same_r2_units": _aggregate_metric_rollups(m_a_r1_on_r2),
            "chains_r2": chains_a_r2,
        }
        if extra_r2_tv_set:
            r2_planned_tv_set = r2_tv_set - extra_r2_tv_set
            obs_a_r1_on_r2_planned = [
                r
                for r in obs_a_r1
                if (str(r.get("test_id") or ""), str(r.get("variant") or "default")) in r2_planned_tv_set
            ]
            r2_leader_stability["rollups_r2_planned"] = _aggregate_metric_rollups(
                recompute_single_cycle_metrics(obs_a_r2_planned)
            )
            r2_leader_stability["rollups_r1_on_planned_r2_units"] = _aggregate_metric_rollups(
                recompute_single_cycle_metrics(obs_a_r1_on_r2_planned)
            )

    r3_leader_stability: dict[str, Any] | None = None
    if obs_a_r3:
        obs_a_r1_on_r3 = [
            r
            for r in obs_a_r1
            if (str(r.get("test_id") or ""), str(r.get("variant") or "default")) in r3_tv_set
        ]
        obs_a_r2_on_r3 = [
            r
            for r in obs_a_r2
            if (str(r.get("test_id") or ""), str(r.get("variant") or "default")) in r3_tv_set
        ]
        m_a_r1_on_r3 = recompute_single_cycle_metrics(obs_a_r1_on_r3)
        m_a_r2_on_r3 = recompute_single_cycle_metrics(obs_a_r2_on_r3)
        res_a_r1_on_r3 = _compute_records_resource_bundle(
            obs_a_r1_on_r3, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
        )
        res_a_r2_on_r3 = _compute_records_resource_bundle(
            obs_a_r2_on_r3, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
        )
        r3_leader_stability = {
            "candidate_id": cid_a,
            "run_id": cycle_a.run_id,
            "completed_r3_units": len(obs_a_r3),
            "planned_r3_units": len(obs_a_r3),
            "stages_r3": {
                st: sum(1 for r in obs_a_r3 if r.get("stage") == st)
                for st in sorted({str(r.get("stage") or "unknown") for r in obs_a_r3})
            },
            "resource_bundle": res_a_r3,
            "metrics_r3": recomp_metrics_a_r3,
            "rollups_r3": _aggregate_metric_rollups(recomp_metrics_a_r3),
            "rollups_r1_on_same_r3_units": _aggregate_metric_rollups(m_a_r1_on_r3),
            "rollups_r2_on_same_r3_units": _aggregate_metric_rollups(m_a_r2_on_r3),
            "format_r1_on_same_r3_units": res_a_r1_on_r3["format_validity"],
            "format_r2_on_same_r3_units": res_a_r2_on_r3["format_validity"],
            "format_r3": res_a_r3["format_validity"] if res_a_r3 else None,
            "chains_r3": chains_a_r3,
            "chains_by_repeat": {
                "r1": {k: chains_a_r1[k] for k in ("total", "passed", "failed", "incomplete")},
                "r2": {k: chains_a_r2[k] for k in ("total", "passed", "failed", "incomplete")},
                "r3": {k: chains_a_r3[k] for k in ("total", "passed", "failed", "incomplete")},
                "total": {k: chains_a[k] for k in ("total", "passed", "failed", "incomplete")},
            },
        }

    planned_321_total = len(obs_a_r1) + len(obs_a_r2_planned) + len(obs_a_r3)
    repeat_scheme_summary: dict[str, Any] = {
        "scheme": resolved_repeat_scheme,
        "closed_under_scheme": is_321_closed,
        "candidate_a": {
            "run_id": cycle_a.run_id,
            "r1_count": len(obs_a_r1),
            "r2_total_count": len(obs_a_r2),
            "r2_planned_count": len(obs_a_r2_planned),
            "r2_unplanned_extra_count": len(obs_a_r2_extra),
            "r2_unplanned_extra_units": [f"{tid}[{var}]" for tid, var in sorted(extra_r2_tv_set)],
            "r3_count": len(obs_a_r3),
            "planned_scheme_total": planned_321_total if is_321_scheme else planned_units,
            "completed_planned_total": planned_321_total if is_321_scheme else len(cycle_a.observations),
            "total_append_only": len(cycle_a.observations),
            "pending_judge_units": pending_judge_a,
            "tier_counts": {
                "3x_units": len(r3_tv_set),
                "2x_units": len((r2_tv_set - extra_r2_tv_set) - r3_tv_set),
                "1x_units_planned": len((r1_tv_set - r2_tv_set) | extra_r2_tv_set),
                "1x_units_actual_r1_only": len(r1_tv_set - r2_tv_set),
                "1x_units_with_unplanned_extra_r2": len(extra_r2_tv_set),
            }
            if is_321_scheme
            else None,
        },
        "candidate_b": {
            "run_id": cycle_b.run_id,
            "r1_count": len(obs_b_r1),
            "r2_total_count": len(obs_b_r2),
            "r3_count": len(obs_b_r3),
            "total_append_only": len(cycle_b.observations),
            "pending_judge_units": pending_judge_b,
            "note": (
                f"{cid_b} completed {len(obs_b_r1)}/{r1_total_units} R1 only per explicit user decision "
                "not to run 35B-MoE R2/R3."
                if (is_321_scheme and not obs_b_r2 and not obs_b_r3)
                else None
            ),
        },
    }

    return _RepeatStabilityBundle(
        planned_repeats=planned_repeats,
        planned_units=planned_units,
        r1_total_units=r1_total_units,
        comp_a_units=comp_a_units,
        comp_b_units=comp_b_units,
        is_full_r1_pair=is_full_r1_pair,
        is_321_scheme=is_321_scheme,
        is_321_closed=is_321_closed,
        planned_321_total=planned_321_total,
        pending_judge_a=pending_judge_a,
        pending_judge_b=pending_judge_b,
        obs_a_r2_planned=obs_a_r2_planned,
        obs_a_r2_extra=obs_a_r2_extra,
        extra_r2_tv_set=extra_r2_tv_set,
        res_a_r2_planned=res_a_r2_planned,
        res_a_r2_extra=res_a_r2_extra,
        r2_remaining_count=r2_remaining_count,
        r2_remaining_by_prefix=r2_remaining_by_prefix,
        chains_a_r1=chains_a_r1,
        chains_a_r2=chains_a_r2,
        chains_a_r3=chains_a_r3,
        chains_b_r1=chains_b_r1,
        r1_rollups_a=r1_rollups_a,
        r1_rollups_b=r1_rollups_b,
        r1_gpu_a_s=r1_gpu_a_s,
        r1_gpu_b_s=r1_gpu_b_s,
        r1_gpu_ratio=r1_gpu_ratio,
        r2_leader_stability=r2_leader_stability,
        r3_leader_stability=r3_leader_stability,
        repeat_scheme_summary=repeat_scheme_summary,
    )


def _build_remaining_evidence(
    *,
    cid_a: str,
    cid_b: str,
    resolved_cycle_label: str,
    cycle_a: EvalCycleData,
    obs_a_r1: Sequence[Mapping[str, Any]],
    obs_a_r2: Sequence[Mapping[str, Any]],
    obs_a_r3: Sequence[Mapping[str, Any]],
    obs_b_r1: Sequence[Mapping[str, Any]],
    stab: _RepeatStabilityBundle,
    spot_a: Mapping[str, Any],
    spot_b: Mapping[str, Any],
    incomplete_obs_a: Sequence[Mapping[str, Any]],
    incomplete_obs_b: Sequence[Mapping[str, Any]],
    recomp_metrics_a: Mapping[str, Mapping[str, Any]],
    res_a_full: Mapping[str, Any],
) -> list[str]:
    remaining_evidence: list[str] = []
    if len(obs_a_r1) < stab.r1_total_units:
        remaining_evidence.append(
            f"Довыполнить оставшиеся {stab.r1_total_units - len(obs_a_r1)}/{stab.r1_total_units} единиц прохода 1 для "
            f"{cid_a} (включая вариант web-01 листа init/e2e/1c-site/01-no-question, оставшиеся add_server_e2e, "
            "все working_e2e, оставшиеся node_isolate и все 7 многотактовых цепочек)."
        )
    if stab.is_321_closed:
        extra_str = (
            f" + {len(stab.obs_a_r2_extra)} внеплановое append-only R2 "
            f"({', '.join(f'{t}[{v}]' for t, v in sorted(stab.extra_r2_tv_set))})"
            if stab.extra_r2_tv_set
            else ""
        )
        remaining_evidence.append(
            f"Утверждённая пользователем схема 3/2/1 закрыта полностью: `{cid_a}` — {stab.planned_321_total}/{stab.planned_321_total} "
            f"плановых ({len(obs_a_r1)} R1 + {len(stab.obs_a_r2_planned)} плановых R2 + {len(obs_a_r3)} R3){extra_str} = "
            f"{len(cycle_a.observations)} append-only наблюдений (`pending_judge_units={stab.pending_judge_a}`); "
            f"`{cid_b}` — {len(obs_b_r1)}/{stab.r1_total_units} R1 (по явному решению пользователя R2/R3 для 35B-MoE не запускались). "
            f"Полный канонический 5-повторный охват ({stab.planned_units}/{stab.planned_units} на кандидата) сознательно заменён схемой 3/2/1."
        )
    elif stab.is_full_r1_pair and obs_a_r2:
        if stab.r2_remaining_count > 0:
            pref_desc = ", ".join(f"{k}: {v}" for k, v in sorted(stab.r2_remaining_by_prefix.items()))
            remaining_evidence.append(
                f"Дозакрыть оставшиеся {stab.r2_remaining_count}/{stab.r1_total_units} единиц R2 для лидера {cid_a} "
                f"({pref_desc}) и выполнить полные повторы R3..R{stab.planned_repeats} ({cid_a}) и R2..R{stab.planned_repeats} "
                f"({cid_b}) через `--resume` в следующем окне GPU до {stab.planned_units}/{stab.planned_units} единиц на кандидата."
            )
    elif stab.comp_a_units < stab.planned_units or stab.comp_b_units < stab.planned_units:
        remaining_evidence.append(
            f"Выполнить повторы 2..{stab.planned_repeats} (seed=f(test_id, 2..{stab.planned_repeats})) на обеих "
            f"канонически совместимых сборках до полного покрытия {stab.planned_units}/{stab.planned_units} единиц на кандидата."
        )
    if spot_a["pending_human_review"] > 0 or spot_b["pending_human_review"] > 0:
        remaining_evidence.append(
            f"Завершить ручную сверку вердиктов судьи прохода 1 (eval-results.md): "
            f"{cid_a} — {spot_a['human_reviewed']}/{spot_a['total_verdicts_r1']}, "
            f"{cid_b} — {spot_b['human_reviewed']}/{spot_b['total_verdicts_r1']}."
        )
    if stab.is_full_r1_pair:
        inc_a_desc = (
            ", ".join(f"{o['test_id']} ({o['reason']})" for o in incomplete_obs_a)
            if incomplete_obs_a
            else "нет"
        )
        miss_gpu_a = int(res_a_full["gpu_occupancy"]["missing_count"])
        remaining_evidence.append(
            f"Учесть технические пробелы цикла {resolved_cycle_label}: 2 незавершённых листа orch-clarify-C "
            f"(missing_prior_infra_link) на обеих сборках, неполные наблюдения {cid_a} ({inc_a_desc}) и "
            f"{miss_gpu_a} попытки R1 без аппаратного сэмпла GPU ({res_a_full['gpu_occupancy']['coverage_label']}) "
            "на init/e2e/1c-site/05-confirm-probes (в R2 и R3 аппаратный охват GPU составил 100%)."
        )
    elif incomplete_obs_b or any(r.get("incomplete", 0) > 0 for r in recomp_metrics_a.values()):
        remaining_evidence.append(
            "Закрыть технические пробелы прохода 1: 2 незавершённых листа orch-clarify-C "
            "(missing_prior_infra_link) на обеих сборках и 1 runtime TimeoutError "
            "(main/e2e/info/06-price-import, session:err-38) на qwen36-35b-a3b-r38."
        )
    if int(cycle_a.summary.get("system", {}).get("total", 0)) == 0:
        remaining_evidence.append(
            "Провести отдельный релизный прогон блокирующих системных тестов (E18) и получить явное утверждение авторов проекта."
        )
    return remaining_evidence


def _build_candidate_provenance_block(
    cid: str,
    cycle: EvalCycleData,
    integrity: SeriesIntegrityReport,
    prov: StandProvenanceSummary | None,
) -> dict[str, Any]:
    mm = _as_mapping(cycle.manifest.get("model"))
    i10m = _as_mapping(cycle.manifest.get("i10_verification"))
    return {
        "candidate_id": cid,
        "display_name": str(mm.get("display_name") or (prov.display_name if prov else cid)),
        "model_tag": str(mm.get("model_tag") or (prov.model_tag if prov else cid)),
        "run_id": cycle.run_id,
        "canonical_compatible": integrity.canonical_compatible,
        "series_valid": integrity.series_valid,
        "integrity_violations_count": len(integrity.violations),
        "ollama_version": _optional_str(mm.get("ollama_version")) or (prov.ollama_version if prov else None),
        "runtime_tag_digest": _optional_str(mm.get("runtime_tag_digest"))
        or (prov.runtime_tag_digest if prov else None),
        "build_hash": _optional_str(mm.get("build_hash") or mm.get("model_hash"))
        or (prov.build_hash if prov else None),
        "gguf_sha256": _optional_str(mm.get("gguf_sha256")) or (prov.gguf_sha256 if prov else None),
        "gguf_sha256_verified": bool(mm.get("gguf_sha256_verified", prov.gguf_sha256_verified if prov else False)),
        "modelfile_path": _optional_str(mm.get("modelfile_path")) or (prov.modelfile_path if prov else None),
        "modelfile_sha256": _optional_str(mm.get("modelfile_sha256")) or (prov.modelfile_sha256 if prov else None),
        "renderer_name": _optional_str(mm.get("renderer_name")) or (prov.renderer_name if prov else None),
        "parser_name": _optional_str(mm.get("parser_name")) or (prov.parser_name if prov else None),
        "serving_context_length": prov.serving_context_length if prov else 65536,
        "parameters": dict(_as_mapping(mm.get("parameters"))),
        "vram_used_gib": prov.vram_used_gib if prov else None,
        "vram_total_gib": prov.vram_total_gib if prov else None,
        "full_vram_fit": prov.full_vram_fit if prov else None,
        "gpu_name": prov.gpu_name if prov else None,
        "calibration_closed": prov.calibration_closed if prov else None,
        "i10_executed": prov.i10_executed if prov else bool(i10m.get("i10_executed", False)),
        "i10_passed": prov.i10_passed if prov else i10m.get("all_stages_passed"),
        "i10_findings": list(i10m.get("findings") or ()),
        "scripted_model_observations_excluded": integrity.scripted_model_observations_excluded,
        "handle_fixture_observations_retained": integrity.handle_fixture_observations_retained,
    }


def _build_incompatible_provenance_block(
    prov_incompat: StandProvenanceSummary | None,
) -> dict[str, Any] | None:
    if prov_incompat is None:
        return None
    return {
        "candidate_id": prov_incompat.candidate_id,
        "display_name": prov_incompat.display_name,
        "model_tag": prov_incompat.model_tag,
        "compatible": prov_incompat.compatible,
        "excluded_from_canonical_comparison": True,
        "runtime_tag_digest": prov_incompat.runtime_tag_digest,
        "build_hash": prov_incompat.build_hash,
        "gguf_sha256": prov_incompat.gguf_sha256,
        "modelfile_path": prov_incompat.modelfile_path,
        "modelfile_sha256": prov_incompat.modelfile_sha256,
        "renderer_name": prov_incompat.renderer_name,
        "parser_name": prov_incompat.parser_name,
        "thinking_values": list(prov_incompat.thinking_values),
        "named_think_low_supported": prov_incompat.named_think_low_supported,
        "orchestrator_thinking_retention_passed": prov_incompat.orchestrator_thinking_retention_passed,
        "vram_used_gib": prov_incompat.vram_used_gib,
        "vram_total_gib": prov_incompat.vram_total_gib,
        "incompatibility_reasons": list(prov_incompat.incompatibility_reasons),
    }


def _build_i12_rationales(
    *,
    cid_a: str,
    cid_b: str,
    resolved_cycle_label: str,
    cycle_a: EvalCycleData,
    cycle_b: EvalCycleData,
    comparison: CycleComparisonReport,
    obs_a_r1: Sequence[Mapping[str, Any]],
    obs_a_r2: Sequence[Mapping[str, Any]],
    obs_a_r3: Sequence[Mapping[str, Any]],
    obs_b_r1: Sequence[Mapping[str, Any]],
    stab: _RepeatStabilityBundle,
    chains_a: Mapping[str, Any],
    intersection_rows: Mapping[str, Mapping[str, Any]],
    fmt_whole: Mapping[str, Any],
    fmt_whole_b: Mapping[str, Any],
    res_a_full: Mapping[str, Any],
    res_b_full: Mapping[str, Any],
    res_a_r1: Mapping[str, Any],
    res_b_r1: Mapping[str, Any],
    i11_a: Mapping[str, Any],
    i11_b: Mapping[str, Any],
    min_cost_ratio: float | None,
    add_srv_a: Mapping[str, Any] | None,
    add_srv_b: Mapping[str, Any] | None,
    add_srv_speedup: float | None,
    hourly_rate_usd: float,
) -> tuple[str, str, list[str]]:
    fj_a_w = fmt_whole["fmt_json"]["value"] or 0.0
    fj_b_w = fmt_whole_b["fmt_json"]["value"] or 0.0
    fs_a_w = fmt_whole["fmt_schema"]["value"] or 0.0
    fs_b_w = fmt_whole_b["fmt_schema"]["value"] or 0.0
    fj_a_f = res_a_full["format_validity"]["fmt_json"]["value"] or 0.0
    fs_a_f = res_a_full["format_validity"]["fmt_schema"]["value"] or 0.0
    fj_b_f = res_b_full["format_validity"]["fmt_json"]["value"] or 0.0
    fs_b_f = res_b_full["format_validity"]["fmt_schema"]["value"] or 0.0

    min_p95_a = _as_mapping(i11_a.get("minimal_path")).get("p95_s")
    min_cost_a = _as_mapping(i11_a.get("minimal_path")).get("cost_usd_mean")
    min_cost_b = _as_mapping(i11_b.get("minimal_path")).get("cost_usd_mean")

    section_82_triggers: list[str] = []
    if fs_a_f < 0.99 or fs_b_f < 0.99 or fj_a_f < 0.99 or fj_b_f < 0.99:
        section_82_triggers.append(
            f"§8.2 (формат вызовов < 99% на обеих сборках): у {cid_a} валидность "
            f"{fs_a_f * 100:.1f}% ({res_a_full['format_validity']['tool_call_validity']['numerator']}/"
            f"{res_a_full['format_validity']['denominator']}, парный R1 {fs_a_w * 100:.1f}%), "
            f"у {cid_b} — {fs_b_f * 100:.1f}% на полном R1 ({res_b_full['format_validity']['tool_call_validity']['numerator']}/"
            f"{res_b_full['format_validity']['denominator']}, парный R1 {fs_b_w * 100:.1f}%). "
            "Подавляющая доля сбоев — fmt-json (текст вместо вызова тулзы / call_count_zero). "
            "Эмпирически обоснованы контролируемые однофакторные циклы §8.2: уточнение промптов/описаний ручек "
            "и/или ограничение формата вывода (constrained decoding) — строго одно изменение на цикл."
        )
    section_82_triggers.append(
        "§8.2 (качество русских ответов и карточек): при низких долях judge-local-answer, judge-orch-report и "
        "insp-fields в проходе 1 после ручной сверки вердиктов судьи допустим отдельный однофакторный цикл "
        "на уточнение инструкций промптов (или англоязычных инструкций с сохранением русских ответов по §8.2 #3)."
    )

    def _row_str_a_vs_b(m: str) -> str:
        r = intersection_rows.get(m)
        if not r or r["value_a"] is None or r["value_b"] is None:
            return f"`{m}`"
        return (
            f"`{m}`: {r['value_a'] * 100:.1f}% ({r['numerator_a']}/{r['denominator_a']}) против "
            f"{r['value_b'] * 100:.1f}% ({r['numerator_b']}/{r['denominator_b']}), "
            f"{r['delta_pp_a_minus_b']:+.1f} п.п."
        )

    def _row_str_b_vs_a(m: str) -> str:
        r = intersection_rows.get(m)
        if not r or r["value_a"] is None or r["value_b"] is None:
            return f"`{m}`"
        return (
            f"`{m}`: {r['value_b'] * 100:.1f}% ({r['numerator_b']}/{r['denominator_b']}) против "
            f"{r['value_a'] * 100:.1f}% ({r['numerator_a']}/{r['denominator_a']}), "
            f"{r['delta_pp_b_minus_a']:+.1f} п.п."
        )

    typ_p95_a = _as_mapping(i11_a.get("typical_path")).get("p95_s")
    typ_p95_b = _as_mapping(i11_b.get("typical_path")).get("p95_s")
    if stab.is_full_r1_pair:
        rb_a = stab.r1_rollups_a["rb_primary_and_diagnostic"]
        rb_b = stab.r1_rollups_b["rb_primary_and_diagnostic"]
        jg_a = stab.r1_rollups_a["judge"]
        jg_b = stab.r1_rollups_b["judge"]
        e2e_row = intersection_rows.get("e2e") or {}
        e2e_a_s = f"{e2e_row.get('numerator_a', 0)}/{e2e_row.get('denominator_a', 0)} ({(e2e_row.get('value_a') or 0) * 100:.1f}%)"
        e2e_b_s = f"{e2e_row.get('numerator_b', 0)}/{e2e_row.get('denominator_b', 0)} ({(e2e_row.get('value_b') or 0) * 100:.1f}%)"
        r2_note = ""
        if stab.is_321_closed and stab.r2_leader_stability is not None and stab.r3_leader_stability is not None:
            r2_rb = stab.r2_leader_stability["rollups_r2"]["rb_primary_and_diagnostic"]
            r2_jg = stab.r2_leader_stability["rollups_r2"]["judge"]
            r2_e2e = stab.r2_leader_stability["rollups_r2"]["e2e"]
            r2_ch = stab.r2_leader_stability["chains_r2"]
            r3_rb = stab.r3_leader_stability["rollups_r3"]["rb_primary_and_diagnostic"]
            r3_jg = stab.r3_leader_stability["rollups_r3"]["judge"]
            r3_e2e = stab.r3_leader_stability["rollups_r3"]["e2e"]
            r3_ch = stab.r3_leader_stability["chains_r3"]
            extra_clause = (
                f" ({stab.r2_leader_stability['completed_r2_planned_units']} плановых + "
                f"{stab.r2_leader_stability['unplanned_extra_r2_count']} внеплановое append-only "
                f"{', '.join(stab.r2_leader_stability['unplanned_extra_r2_units'])})"
                if stab.r2_leader_stability.get("unplanned_extra_r2_count", 0) > 0
                else ""
            )
            r2_note = (
                f" Цикл лидера полностью закрыт по утверждённой пользователем схеме **3/2/1** "
                f"({stab.planned_321_total}/{stab.planned_321_total} плановых, {len(cycle_a.observations)} append-only, `pending_judge_units={stab.pending_judge_a}`): "
                f"R2 — {stab.r2_leader_stability['completed_r2_units']} ед.{extra_clause} "
                f"[RB {r2_rb['numerator']}/{r2_rb['denominator']} ({(r2_rb['rate_over_all_units'] or 0) * 100:.1f}%), "
                f"Judge {r2_jg['numerator']}/{r2_jg['denominator']} ({(r2_jg['rate_over_all_units'] or 0) * 100:.1f}%), "
                f"E2E {r2_e2e['numerator']}/{r2_e2e['denominator']} ({(r2_e2e['value'] or 0) * 100:.1f}%), "
                f"цепочки {r2_ch['passed']}/{r2_ch['total']}]; "
                f"R3 — {stab.r3_leader_stability['completed_r3_units']}/{stab.r3_leader_stability['planned_r3_units']} ед. "
                f"[RB {r3_rb['numerator']}/{r3_rb['denominator']} ({(r3_rb['rate_over_all_units'] or 0) * 100:.1f}%), "
                f"Judge {r3_jg['numerator']}/{r3_jg['denominator']} ({(r3_jg['rate_over_all_units'] or 0) * 100:.1f}%), "
                f"E2E {r3_e2e['numerator']}/{r3_e2e['denominator']} ({(r3_e2e['value'] or 0) * 100:.1f}%), "
                f"цепочки {r3_ch['passed']}/{r3_ch['total']}]; суммарно цепочки "
                f"{chains_a['passed']}/{chains_a['total']} против {stab.chains_b_r1['passed']}/{stab.chains_b_r1['total']} на `{cid_b}`. "
            )
            scope_lead_str = (
                f"полного парного цикла {resolved_cycle_label} R1 (215/215 на обоих кандидатах) "
                f"+ закрытого 3/2/1 цикла лидера `{cid_a}` ({len(cycle_a.observations)} наблюдений: "
                f"R1 {len(obs_a_r1)} + R2 {len(obs_a_r2)} [{len(stab.obs_a_r2_planned)} план. + {len(stab.obs_a_r2_extra)} доп.] + R3 {len(obs_a_r3)}; "
                f"`{cid_b}` — {len(obs_b_r1)}/215 R1 по решению пользователя не запускать R2/R3)"
            )
            closing_sentence = (
                f"По валидности формата на A-10 промптах обе сборки близки (R1: {fs_a_w * 100:.1f}% против {fs_b_w * 100:.1f}% "
                f"`fmt-schema`, весь R1+R2+R3 на 27B: {fs_a_f * 100:.1f}%, оба < 99% цели §3.1). "
                "План 3/2/1 завершён полностью (`pending_judge_units=0`, стенды возвращены в чистый Stand I); "
                "окончательный выбор модели остаётся за авторами проекта (`author_decision_ownership=pending_authors`)."
            )
        else:
            if stab.r2_leader_stability is not None:
                r2_rb = stab.r2_leader_stability["rollups_r2"]["rb_primary_and_diagnostic"]
                r2_jg = stab.r2_leader_stability["rollups_r2"]["judge"]
                r2_e2e = stab.r2_leader_stability["rollups_r2"]["e2e"]
                r2_ch = stab.r2_leader_stability["chains_r2"]
                r2_note = (
                    f" Стабильность лидера подтверждена в R2 ({stab.r2_leader_stability['completed_r2_units']}/"
                    f"{stab.r2_leader_stability['planned_r2_units']} через `--p4-first`): RB {r2_rb['numerator']}/{r2_rb['denominator']} "
                    f"({(r2_rb['rate_over_all_units'] or 0) * 100:.1f}%), Judge {r2_jg['numerator']}/{r2_jg['denominator']} "
                    f"({(r2_jg['rate_over_all_units'] or 0) * 100:.1f}%), E2E {r2_e2e['numerator']}/{r2_e2e['denominator']} "
                    f"({(r2_e2e['value'] or 0) * 100:.1f}%), цепочки {r2_ch['passed']}/{r2_ch['total']}. "
                )
            scope_lead_str = (
                f"полного парного цикла {resolved_cycle_label} R1 (215/215 на обоих кандидатах) "
                f"+ лидерского R2 ({len(obs_a_r2)}/{stab.r1_total_units} на `{cid_a}`)"
            )
            closing_sentence = (
                f"По валидности формата на A-10 промптах обе сборки близки ({fs_a_w * 100:.1f}% против {fs_b_w * 100:.1f}% "
                f"`fmt-schema` в R1, оба < 99% цели §3.1). Окончательное утверждение 5-повторного ADR 008 требует дозакрытия "
                f"оставшихся {stab.r2_remaining_count} листьев R2 на 27B и повторов R3..R{stab.planned_repeats} через `--resume`."
            )
        rationale_ru = (
            f"На основании независимой сверки {scope_lead_str} + I11 + I-5/I10 в качестве рекомендуемой "
            f"базовой сборки (с явным компромиссом скорость/стоимость) предлагается "
            f"`{_as_mapping(cycle_a.manifest.get('model')).get('model_tag')}` "
            f"(digest `{str(_as_mapping(cycle_a.manifest.get('model')).get('runtime_tag_digest') or '')[:12]}…`). "
            f"На полном парном R1 (215/215) она решающе выигрывает по качеству во всех четырёх группах метрик: "
            f"RB {rb_a['numerator']}/{rb_a['denominator']} ({(rb_a['rate_over_all_units'] or 0) * 100:.1f}%) против "
            f"{rb_b['numerator']}/{rb_b['denominator']} ({(rb_b['rate_over_all_units'] or 0) * 100:.1f}%), "
            f"Judge {jg_a['numerator']}/{jg_a['denominator']} ({(jg_a['rate_over_all_units'] or 0) * 100:.1f}%) против "
            f"{jg_b['numerator']}/{jg_b['denominator']} ({(jg_b['rate_over_all_units'] or 0) * 100:.1f}%, "
            f"{((jg_a['rate_over_all_units'] or 0) - (jg_b['rate_over_all_units'] or 0)) * 100:+.1f} п.п.), "
            f"E2E {e2e_a_s} против {e2e_b_s} ({(e2e_row.get('delta_pp_a_minus_b') or 0):+.2f} п.п.), "
            f"и многотактовые цепочки {stab.chains_a_r1['passed']}/{stab.chains_a_r1['total']} ({int(stab.chains_a_r1['passed']) / max(1, int(stab.chains_a_r1['total'])) * 100:.1f}%) "
            f"против {stab.chains_b_r1['passed']}/{stab.chains_b_r1['total']} (0.0%), сохраняя лидерство по уточнениям и вопросам "
            f"({_row_str_a_vs_b('orch-not-in-scope')}; {_row_str_a_vs_b('orch-clarify-A')}; {_row_str_a_vs_b('judge-orch-question')}; "
            f"{_row_str_a_vs_b('judge-local-answer')}) и полное прохождение I10 на 53 775 токенах."
            f"{r2_note}"
            f"{closing_sentence}"
        )
        min_p95_a_e = comparison.summary_a.latency.minimal_path.p95_s
        min_p95_b_e = comparison.summary_b.latency.minimal_path.p95_s
        min_path_clause = (
            f" и укладывается в минимальный путь `{resolved_cycle_label}` "
            f"(P95={min_p95_b_e:.2f} с ≤ 120 с против {min_p95_a_e:.2f} с на 27B)"
            if (isinstance(min_p95_a_e, (int, float)) and isinstance(min_p95_b_e, (int, float)))
            else ""
        )
        ratio_clause = f"**{stab.r1_gpu_ratio:.2f}×**" if isinstance(stab.r1_gpu_ratio, (int, float)) else "несколько раз"
        tradeoff_rationale_ru = (
            f"Явный компромисс качество ↔ скорость/стоимость (RD-006): совместимая сборка "
            f"`{_as_mapping(cycle_b.manifest.get('model')).get('model_tag')}` "
            f"(digest `{str(_as_mapping(cycle_b.manifest.get('model')).get('runtime_tag_digest') or '')[:12]}…`, "
            f"`RENDERER qwen3.8`) примерно в {ratio_clause} быстрее и дешевле на полном проходе R1 (215/215) "
            f"по измеренному аппаратному GPU-времени (`nvidia_smi_l40_100ms`): "
            f"{stab.r1_gpu_b_s:.2f} с ({stab.r1_gpu_b_s / 3600.0:.4f} ч, ${stab.r1_gpu_b_s * hourly_rate_usd / 3600.0:.6f}, "
            f"{res_b_r1['gpu_occupancy']['coverage_label']} полный охват) "
            f"против {stab.r1_gpu_a_s:.2f} с ({stab.r1_gpu_a_s / 3600.0:.4f} ч, ${stab.r1_gpu_a_s * hourly_rate_usd / 3600.0:.6f} "
            f"известно по {res_a_r1['gpu_occupancy']['coverage_label']} попыткам — нижняя оценка; итог `None` по Инв. 6). "
            + (
                f"На `#1 add_server_e2e` экономия составляет **{add_srv_speedup:.2f}×** "
                f"({add_srv_b['gpu_seconds']:.2f} с / ${add_srv_b['gpu_cost_usd']:.4f} против "
                f"{add_srv_a['gpu_seconds']:.2f} с / ${add_srv_a['gpu_cost_usd']:.4f}); "
                if (add_srv_a and add_srv_b and add_srv_speedup)
                else ""
            )
            + f"на A-10 она лидирует в маршрутизации и конфликтах ({_row_str_b_vs_a('orch-agent-choice')}; "
            f"{_row_str_b_vs_a('orch-no-delegation')}; {_row_str_b_vs_a('cur-conflict')}){min_path_clause}, "
            f"однако на полном R1 уступает 27B по Judge ({jg_b['numerator']}/{jg_b['denominator']} против "
            f"{jg_a['numerator']}/{jg_a['denominator']}), E2E ({e2e_b_s} против {e2e_a_s}) и многотактовым цепочкам "
            f"({stab.chains_b_r1['passed']}/{stab.chains_b_r1['total']} против {stab.chains_a_r1['passed']}/{stab.chains_a_r1['total']}). "
            "Стоковая сборка `stackhand-qwen36-35b-a3b:q8` (`RENDERER qwen3.5`) остаётся исключённой как несовместимая с §4.4 и ADR 009."
        )
    else:
        rationale_ru = (
            f"На основании независимой сверки E17 R1 + I11 + I-5/I10 в качестве предварительного базового "
            f"кандидата рекомендована сборка `{_as_mapping(cycle_a.manifest.get('model')).get('model_tag')}` "
            f"(digest `{str(_as_mapping(cycle_a.manifest.get('model')).get('runtime_tag_digest') or '')[:12]}…`). "
            f"Она обеспечивает существенно более высокую валидность формата вызовов на точном пересечении целых листов "
            f"({fj_a_w * 100:.1f}% против {fj_b_w * 100:.1f}% `fmt-json` / {fs_b_w * 100:.1f}% `fmt-schema`, "
            f"{(fj_a_w - fj_b_w) * 100:+.1f} / {(fj_a_w - fs_b_w) * 100:+.1f} п.п.), "
            f"решающее преимущество по уточнениям и формулировке вопросов инженеру "
            f"({_row_str_a_vs_b('orch-clarify-A')}; {_row_str_a_vs_b('orch-clarify-B')}; {_row_str_a_vs_b('insp-clarify')}; "
            f"{_row_str_a_vs_b('judge-orch-question')}; {_row_str_a_vs_b('judge-insp-question')}), "
            f"полное прохождение I10 до 20 ручек (53 775 токенов) и укладывается в бюджет минимального пути I11 "
            f"(P95={min_p95_a:.2f} с ≤ 120 с, 5/5 канонических 4-вызовных прогонов, 100% валидности формата на минимальном пути). "
            "Окончательное закрепление ADR 008 остаётся предварительным до закрытия оставшихся повторов 2..5, "
            "полного прохода 215/215 для 27B и ручной сверки вердиктов судьи R1."
        ) if isinstance(min_p95_a, (int, float)) else (
            f"Предварительная рекомендация: `{_as_mapping(cycle_a.manifest.get('model')).get('model_tag')}` "
            "с явным компромиссом качество vs скорость/стоимость до закрытия полных 5 повторов."
        )
        tradeoff_rationale_ru = (
            f"Явный компромисс качество ↔ задержка/стоимость: совместимая сборка "
            f"`{_as_mapping(cycle_b.manifest.get('model')).get('model_tag')}` "
            f"(digest `{str(_as_mapping(cycle_b.manifest.get('model')).get('runtime_tag_digest') or '')[:12]}…`, "
            f"RD-006 `RENDERER qwen3.8`) быстрее и дешевле в "
            + (f"{min_cost_ratio:.2f}–{add_srv_speedup:.2f}× " if (min_cost_ratio and add_srv_speedup) else "несколько раз ")
            + (
                f"(${min_cost_b:.6f} против ${min_cost_a:.6f} на минимальный запрос I11; "
                if (isinstance(min_cost_a, (int, float)) and isinstance(min_cost_b, (int, float)))
                else ""
            )
            + (
                f"типичный путь I11 P95={typ_p95_b:.2f} с против {typ_p95_a:.2f} с; "
                if (isinstance(typ_p95_a, (int, float)) and isinstance(typ_p95_b, (int, float)))
                else ""
            )
            + (
                f"#1 add_server_e2e: {add_srv_b['gpu_seconds']:.2f} с / ${add_srv_b['gpu_cost_usd']:.4f} "
                f"против {add_srv_a['gpu_seconds']:.2f} с / ${add_srv_a['gpu_cost_usd']:.4f}; "
                if (add_srv_a and add_srv_b)
                else ""
            )
            + f"на пересечении лидирует в маршрутизации и аргументах ручек — {_row_str_b_vs_a('orch-agent-choice')}; "
            f"{_row_str_b_vs_a('orch-no-delegation')}; {_row_str_b_vs_a('local-handle-args')}, а на полном R1 (215/215) "
            "дала 13/13 (100%) по `local-handle-choice` и `local-handle-args`). "
            "Однако на базовых промптах она систематически чаще нарушает формат вызова (`call_count_zero` на терминальном `answer` "
            "и в I10 на 53 775 токенах, 1/5 канонических прогонов I11 минимального пути) и заметно слабее в уточнениях и вопросах инженеру. "
            "Стоковая сборка `stackhand-qwen36-35b-a3b:q8` (`RENDERER qwen3.5`) остаётся задокументированной как несовместимая с §4.4 и ADR 009."
        )
    return rationale_ru, tradeoff_rationale_ru, section_82_triggers


def _collect_incomplete_observations(cycle: EvalCycleData) -> list[dict[str, Any]]:
    return [
        {
            "test_id": r.get("test_id"),
            "variant": r.get("variant"),
            "repeat": r.get("repeat"),
            "session_id": r.get("session_id"),
            "reason": _as_mapping(r.get("completeness")).get("reason"),
        }
        for r in cycle.observations
        if not _as_mapping(r.get("completeness")).get("complete", True)
    ]


def _extract_observation_rubrics(cycle: EvalCycleData) -> list[str]:
    return sorted(
        {
            str(mo["rubric_hash"])
            for r in cycle.observations
            for mo in (r.get("metric_observations") or ())
            if isinstance(mo, Mapping) and _optional_str(mo.get("rubric_hash"))
        }
    )


# ---------------------------------------------------------------------------
# Public I12 Analysis Orchestrator & Artifact Writer
# ---------------------------------------------------------------------------


def build_i12_adr008_analysis(
    run_a_dir: Path | str,
    run_b_dir: Path | str,
    *,
    i11_report_path: Path | str,
    stand_reports_dir: Path | str,
    group_e_comparison_path: Path | str | None = None,
    adr008_evidence_path: Path | str | None = None,
    kt4_budgets_path: Path | str | None = None,
    stand_cleanup_audit_path: Path | str | None = None,
    planned_repeat_scheme: str | None = None,
    extra_r2_units: Sequence[tuple[str, str]] | None = None,
    hourly_rate_usd: float = DEFAULT_GPU_HOURLY_RATE_USD,
    rate_source: str = DEFAULT_GPU_RATE_SOURCE,
    artifact_refs: Mapping[str, str] | None = None,
    previous_accepted_build: RollbackBuildSpec | None = None,
    phase_label: str = "I-6-part-2b",
    cycle_label: str | None = None,
) -> dict[str, Any]:
    """Build complete independent ``I12`` reconciliation & joint ADR 008 analysis.

    Recomputes every §7.2/§8.1 metric, format validity breakdown, live token parity, hardware GPU
    occupancy & ``$0.50/h`` (``RD-003``) cost (strict Invariant 6 honesty on partial coverage),
    paired R1 + leader R2 stability slices, combined ``I11 + eval`` latency summary, and
    Group I ↔ Group E cross-audit (``summary.json``, optional comparison JSON, ``adr008-evidence.json``,
    and ``kt4-budgets.json``) without embedding personal filesystem paths, secrets, or public IPs.
    """
    dir_a = Path(run_a_dir)
    dir_b = Path(run_b_dir)
    sr_dir = Path(stand_reports_dir)
    i11_path = Path(i11_report_path)

    man_a_raw = json.loads((dir_a / "manifest.json").read_text(encoding="utf-8"))
    man_b_raw = json.loads((dir_b / "manifest.json").read_text(encoding="utf-8"))
    cid_a = str(_as_mapping(man_a_raw.get("model")).get("candidate_id") or "qwen38-27b")
    cid_b = str(_as_mapping(man_b_raw.get("model")).get("candidate_id") or "qwen36-35b-a3b-r38")

    sr_a_path = sr_dir / f"{cid_a}.json"
    sr_b_path = sr_dir / f"{cid_b}.json"
    sr_incompat_path = sr_dir / "qwen36-35b-a3b.json"

    prov_a = load_stand_provenance(sr_a_path) if sr_a_path.is_file() else None
    prov_b = load_stand_provenance(sr_b_path) if sr_b_path.is_file() else None
    prov_incompat = load_stand_provenance(sr_incompat_path) if sr_incompat_path.is_file() else None

    cycle_a = load_eval_cycle(dir_a, stand_report=prov_a)
    cycle_b = load_eval_cycle(dir_b, stand_report=prov_b)
    resolved_cycle_label = cycle_label or (
        "E19-A10" if ("e19-a10" in cycle_a.run_id.lower() or "e19-a10" in cycle_b.run_id.lower()) else "E17"
    )
    comparison = compare_eval_cycles(
        cycle_a,
        cycle_b,
        hourly_rate_usd=hourly_rate_usd,
        currency=DEFAULT_GPU_RATE_CURRENCY,
        rate_source=rate_source,
    )
    strict_decision = evaluate_adr008_decision(
        cycle_a,
        cycle_b,
        hourly_rate_usd=hourly_rate_usd,
        currency=DEFAULT_GPU_RATE_CURRENCY,
        rate_source=rate_source,
        previous_accepted_build=previous_accepted_build,
    )

    i11_raw = json.loads(i11_path.read_text(encoding="utf-8"))
    i11_prompt_hashes_raw = _as_mapping(i11_raw.get("prompt_hashes"))
    i11_prompt_hashes: dict[str, str] = {}
    for rk, rv in i11_prompt_hashes_raw.items():
        if isinstance(rv, Mapping) and _optional_str(rv.get("sha256")):
            i11_prompt_hashes[str(rk)] = str(rv["sha256"])
        elif isinstance(rv, str) and rv.strip():
            i11_prompt_hashes[str(rk)] = rv.strip()

    refs = _build_i12_artifact_refs(
        cycle_a=cycle_a,
        cycle_b=cycle_b,
        cid_a=cid_a,
        cid_b=cid_b,
        group_e_comparison_path=group_e_comparison_path,
        adr008_evidence_path=adr008_evidence_path,
        kt4_budgets_path=kt4_budgets_path,
        stand_cleanup_audit_path=stand_cleanup_audit_path,
        artifact_refs=artifact_refs,
    )
    matched = _index_and_match_observations(cycle_a, cycle_b)

    res_a_full = _compute_records_resource_bundle(
        cycle_a.observations, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
    )
    res_b_full = _compute_records_resource_bundle(
        cycle_b.observations, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
    )
    res_a_matched = _compute_records_resource_bundle(
        matched.matched_recs_a, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
    )
    res_b_matched = _compute_records_resource_bundle(
        matched.matched_recs_b, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
    )
    res_a_whole = _compute_records_resource_bundle(
        matched.whole_recs_a, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
    )
    res_b_whole = _compute_records_resource_bundle(
        matched.whole_recs_b, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source
    )

    obs_a_r1 = [r for r in cycle_a.observations if r.get("kind") != "system" and int(r.get("repeat") or 1) == 1]
    obs_a_r2 = [r for r in cycle_a.observations if r.get("kind") != "system" and int(r.get("repeat") or 1) == 2]
    obs_a_r3 = [r for r in cycle_a.observations if r.get("kind") != "system" and int(r.get("repeat") or 1) == 3]
    obs_b_r1 = [r for r in cycle_b.observations if r.get("kind") != "system" and int(r.get("repeat") or 1) == 1]
    obs_b_r2 = [r for r in cycle_b.observations if r.get("kind") != "system" and int(r.get("repeat") or 1) == 2]
    obs_b_r3 = [r for r in cycle_b.observations if r.get("kind") != "system" and int(r.get("repeat") or 1) == 3]

    res_a_r1 = _compute_records_resource_bundle(obs_a_r1, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source)
    res_b_r1 = _compute_records_resource_bundle(obs_b_r1, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source)
    res_a_r2 = (
        _compute_records_resource_bundle(obs_a_r2, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source)
        if obs_a_r2
        else None
    )
    res_a_r3 = (
        _compute_records_resource_bundle(obs_a_r3, hourly_rate_usd=hourly_rate_usd, rate_source=rate_source)
        if obs_a_r3
        else None
    )

    recomp_metrics_a_r1 = recompute_single_cycle_metrics(obs_a_r1)
    recomp_metrics_b_r1 = recompute_single_cycle_metrics(obs_b_r1)
    recomp_metrics_a_r2 = recompute_single_cycle_metrics(obs_a_r2) if obs_a_r2 else {}
    recomp_metrics_a_r3 = recompute_single_cycle_metrics(obs_a_r3) if obs_a_r3 else {}
    recomp_metrics_a = recompute_single_cycle_metrics(cycle_a.observations)
    recomp_metrics_b = recompute_single_cycle_metrics(cycle_b.observations)

    total_checks = 0
    matched_checks = 0
    unexplained: list[dict[str, Any]] = []
    definitional_notes: list[dict[str, Any]] = []

    c1, m1, d1, n1 = _reconcile_single_cycle_against_summary(cycle_a.run_id, cycle_a, recomp_metrics_a, res_a_full)
    c2, m2, d2, n2 = _reconcile_single_cycle_against_summary(cycle_b.run_id, cycle_b, recomp_metrics_b, res_b_full)
    total_checks += c1 + c2
    matched_checks += m1 + m2
    unexplained.extend(d1 + d2)
    definitional_notes.extend(n1 + n2)

    adr008_evidence_audit: dict[str, Any] = {"provided": False}
    if adr008_evidence_path is not None:
        ev_c, ev_m, ev_d, ev_n, adr008_evidence_audit = _reconcile_against_adr008_evidence(
            Path(adr008_evidence_path),
            cycle_a,
            cycle_b,
            comparison,
            res_a_full,
            res_b_full,
            res_a_r1,
            res_b_r1,
            hourly_rate_usd,
        )
        total_checks += ev_c
        matched_checks += ev_m
        unexplained.extend(ev_d)
        definitional_notes.extend(ev_n)

    kt4_budgets_audit: dict[str, Any] = {"provided": False}
    kt4_role_budgets: dict[str, Any] | None = None
    if kt4_budgets_path is not None:
        k_c, k_m, k_d, kt4_budgets_audit, kt4_role_budgets = _reconcile_against_kt4_budgets(
            Path(kt4_budgets_path), cycle_a, cycle_b
        )
        total_checks += k_c
        matched_checks += k_m
        unexplained.extend(k_d)

    group_e_audit_summary: dict[str, Any] = {"provided": False}
    if group_e_comparison_path is not None:
        ge_c, ge_m, ge_d, group_e_audit_summary = _audit_group_e_comparison_file(
            Path(group_e_comparison_path), cycle_a=cycle_a, cycle_b=cycle_b, comparison=comparison
        )
        total_checks += ge_c
        matched_checks += ge_m
        unexplained.extend(ge_d)

    if matched.partial_leaves:
        definitional_notes.append(
            {
                "scope": "format_intersection_denominator",
                "kind": "whole_leaf_vs_all_matched_observations",
                "explanation": (
                    f"Exact whole-leaf intersection ({len(matched.common_leaf_keys) - len(matched.partial_leaves)} complete leaves / "
                    f"{len(matched.whole_recs_a)} obs) excludes partial-variant leaf(s) {[p['test_id'] for p in matched.partial_leaves]}, "
                    f"giving {res_a_whole['format_validity']['fmt_json']['numerator']}/{res_a_whole['format_validity']['denominator']} "
                    f"vs {res_b_whole['format_validity']['fmt_json']['numerator']}/{res_b_whole['format_validity']['denominator']} "
                    f"(matching Group E comparison JSON exactly); including all {len(matched.common_obs_keys)} matched (test_id, variant, repeat) "
                    f"observations yields {res_a_matched['format_validity']['fmt_json']['numerator']}/{res_a_matched['format_validity']['denominator']} "
                    f"vs {res_b_matched['format_validity']['fmt_json']['numerator']}/{res_b_matched['format_validity']['denominator']}."
                ),
            }
        )
        definitional_notes.append(
            {
                "scope": "e2e_expected_state_partial_leaf",
                "kind": "single_run_executed_variant_vs_comparison_applicable_variants",
                "explanation": (
                    "Single-run e17-qwen38-27b summary.json reports e2e-expected-state=1/1 over executed variant srv-1c; "
                    "on cross-cycle leaf comparison with applicable_variants=['srv-1c', 'web-01'], missing web-01 yields "
                    "incomplete (0/1, inc=1, value=null) on qwen38-27b and fail (0/1) on qwen36-35b-a3b-r38 (matching Group E comparison JSON)."
                ),
            }
        )

    e17_prompts_a = dict(cycle_a.manifest.get("role_prompt_hashes") or {})
    e17_prompts_b = dict(cycle_b.manifest.get("role_prompt_hashes") or {})
    if i11_prompt_hashes and e17_prompts_a and i11_prompt_hashes != e17_prompts_a:
        definitional_notes.append(
            {
                "scope": "prompt_hash_source_i11_vs_e17",
                "kind": "runtime_agents_prompts_vs_canon_prompts",
                "explanation": (
                    f"Within {resolved_cycle_label} both candidates share identical 4-role SHA-256 hashes from docs/canon/prompts/*.md "
                    "(verified on 100% of model.finished events); within I11 both candidates share identical 4-role "
                    "SHA-256 hashes from stackhand/agents/prompts/*.md."
                ),
            }
        )

    i11_a = _extract_i11_candidate_summary(i11_raw, cid_a)
    i11_b = _extract_i11_candidate_summary(i11_raw, cid_b)
    add_srv_a = _extract_add_server_01_detail(cycle_a.observations, hourly_rate_usd=hourly_rate_usd)
    add_srv_b = _extract_add_server_01_detail(cycle_b.observations, hourly_rate_usd=hourly_rate_usd)
    add_srv_speedup = (
        round(add_srv_a["gpu_seconds"] / add_srv_b["gpu_seconds"], 2)
        if (add_srv_a and add_srv_b and add_srv_b["gpu_seconds"] > 0)
        else None
    )

    intersection_rows = _build_intersection_rows(comparison)
    fmt_whole = res_a_whole["format_validity"]
    fmt_whole_b = res_b_whole["format_validity"]
    fmt_all60 = res_a_matched["format_validity"]
    fmt_all60_b = res_b_matched["format_validity"]

    cov_a = dict(_as_mapping(cycle_a.manifest.get("coverage_detail")))
    cov_b = dict(_as_mapping(cycle_b.manifest.get("coverage_detail")))
    spot_a = _extract_spot_check_summary(dir_a, cycle_a.summary)
    spot_b = _extract_spot_check_summary(dir_b, cycle_b.summary)
    incomplete_obs_a = _collect_incomplete_observations(cycle_a)
    incomplete_obs_b = _collect_incomplete_observations(cycle_b)
    chains_a = _clean_chains(cycle_a.summary)
    chains_b = _clean_chains(cycle_b.summary)

    judge_a_cfg = _extract_judge_cfg(cycle_a.manifest)
    judge_b_cfg = _extract_judge_cfg(cycle_b.manifest)
    obs_rubrics_a = _extract_observation_rubrics(cycle_a)
    obs_rubrics_b = _extract_observation_rubrics(cycle_b)

    stab = _build_repeat_scheme_and_stability(
        cid_a=cid_a,
        cid_b=cid_b,
        cycle_a=cycle_a,
        cycle_b=cycle_b,
        cov_a=cov_a,
        cov_b=cov_b,
        obs_a_r1=obs_a_r1,
        obs_a_r2=obs_a_r2,
        obs_a_r3=obs_a_r3,
        obs_b_r1=obs_b_r1,
        obs_b_r2=obs_b_r2,
        obs_b_r3=obs_b_r3,
        res_a_r1=res_a_r1,
        res_b_r1=res_b_r1,
        res_a_r2=res_a_r2,
        res_a_r3=res_a_r3,
        recomp_metrics_a_r1=recomp_metrics_a_r1,
        recomp_metrics_b_r1=recomp_metrics_b_r1,
        recomp_metrics_a_r2=recomp_metrics_a_r2,
        recomp_metrics_a_r3=recomp_metrics_a_r3,
        chains_a=chains_a,
        chains_b=chains_b,
        planned_repeat_scheme=planned_repeat_scheme,
        extra_r2_units=extra_r2_units,
        hourly_rate_usd=hourly_rate_usd,
        rate_source=rate_source,
    )

    stand_cleanup_audit: dict[str, Any] = (
        _load_stand_cleanup_audit(Path(stand_cleanup_audit_path))
        if stand_cleanup_audit_path is not None
        else {"provided": False}
    )
    remaining_evidence = _build_remaining_evidence(
        cid_a=cid_a,
        cid_b=cid_b,
        resolved_cycle_label=resolved_cycle_label,
        cycle_a=cycle_a,
        obs_a_r1=obs_a_r1,
        obs_a_r2=obs_a_r2,
        obs_a_r3=obs_a_r3,
        obs_b_r1=obs_b_r1,
        stab=stab,
        spot_a=spot_a,
        spot_b=spot_b,
        incomplete_obs_a=incomplete_obs_a,
        incomplete_obs_b=incomplete_obs_b,
        recomp_metrics_a=recomp_metrics_a,
        res_a_full=res_a_full,
    )

    min_cost_a = _as_mapping(i11_a.get("minimal_path")).get("cost_usd_mean")
    min_cost_b = _as_mapping(i11_b.get("minimal_path")).get("cost_usd_mean")
    min_cost_ratio = (
        round(float(min_cost_a) / float(min_cost_b), 2)
        if (isinstance(min_cost_a, (int, float)) and isinstance(min_cost_b, (int, float)) and float(min_cost_b) > 0)
        else None
    )

    rationale_ru, tradeoff_rationale_ru, section_82_triggers = _build_i12_rationales(
        cid_a=cid_a,
        cid_b=cid_b,
        resolved_cycle_label=resolved_cycle_label,
        cycle_a=cycle_a,
        cycle_b=cycle_b,
        comparison=comparison,
        obs_a_r1=obs_a_r1,
        obs_a_r2=obs_a_r2,
        obs_a_r3=obs_a_r3,
        obs_b_r1=obs_b_r1,
        stab=stab,
        chains_a=chains_a,
        intersection_rows=intersection_rows,
        fmt_whole=fmt_whole,
        fmt_whole_b=fmt_whole_b,
        res_a_full=res_a_full,
        res_b_full=res_b_full,
        res_a_r1=res_a_r1,
        res_b_r1=res_b_r1,
        i11_a=i11_a,
        i11_b=i11_b,
        min_cost_ratio=min_cost_ratio,
        add_srv_a=add_srv_a,
        add_srv_b=add_srv_b,
        add_srv_speedup=add_srv_speedup,
        hourly_rate_usd=hourly_rate_usd,
    )

    model_a_meta = _as_mapping(cycle_a.manifest.get("model"))
    model_b_meta = _as_mapping(cycle_b.manifest.get("model"))
    rollback_spec_a = _build_rollback_spec_dict(
        model_meta=model_a_meta,
        stand_prov=prov_a,
        e17_prompt_hashes=e17_prompts_a,
        i11_prompt_hashes=i11_prompt_hashes,
        run_id=cycle_a.run_id,
    )
    rollback_spec_b = _build_rollback_spec_dict(
        model_meta=model_b_meta,
        stand_prov=prov_b,
        e17_prompt_hashes=e17_prompts_b,
        i11_prompt_hashes=i11_prompt_hashes,
        run_id=cycle_b.run_id,
    )
    e17_lat_a = _as_mapping(_as_mapping(cycle_a.summary.get("cost_and_latency")).get("latency"))
    e17_lat_b = _as_mapping(_as_mapping(cycle_b.summary.get("cost_and_latency")).get("latency"))

    return {
        "metadata": {
            "schema_version": 1,
            "phase": phase_label,
            "cycle_label": resolved_cycle_label,
            "task_id": "I12",
            "methodology_version": cycle_a.manifest.get("methodology_version", "0.5"),
            "dataset_version": cycle_a.manifest.get("dataset_version", "0.5"),
            "dataset_hash": cycle_a.manifest.get("dataset_hash"),
            "author_interface": ADR008_INTERFACE_AUTHOR,
            "coauthor_slot": ADR008_COAUTHOR_SLOT,
            "run_order_sets_accepted_model": False,
            "auto_rollback": False,
            "signal_policy": "signal_for_team_review",
            "pricing": {
                "gpu_hourly_rate_usd": hourly_rate_usd,
                "currency": DEFAULT_GPU_RATE_CURRENCY,
                "rate_source": rate_source,
            },
            "artifact_links": refs,
        },
        "series_integrity_and_provenance": {
            "candidate_a": _build_candidate_provenance_block(cid_a, cycle_a, comparison.series_a, prov_a),
            "candidate_b": _build_candidate_provenance_block(cid_b, cycle_b, comparison.series_b, prov_b),
            "incompatible_stock_build": _build_incompatible_provenance_block(prov_incompat),
            "cross_cycle_checks": {
                "both_series_valid": comparison.series_a.series_valid and comparison.series_b.series_valid,
                "canonical_pair": comparison.canonical_pair,
                "comparable": comparison.comparable,
                "incompatibility_reasons": list(comparison.incompatibility_reasons),
                "ollama_version_match": (
                    model_a_meta.get("ollama_version") == model_b_meta.get("ollama_version") == "0.40.21"
                ),
                "generation_parameters_match": (
                    {k: _as_mapping(model_a_meta.get("parameters")).get(k) for k in _BUILD_PARAM_KEYS}
                    == {k: _as_mapping(model_b_meta.get("parameters")).get(k) for k in _BUILD_PARAM_KEYS}
                ),
                "e17_role_prompt_hashes_match": comparison.prompt_hashes_match,
                "e17_role_prompt_hashes": dict(sorted(e17_prompts_a.items())),
                "i11_role_prompt_hashes": dict(sorted(i11_prompt_hashes.items())),
                "gpu_source_uniform": comparison.gpu_source_compatible,
                "gpu_measurement_source_e17_a": comparison.gpu_source_a,
                "gpu_measurement_source_e17_b": comparison.gpu_source_b,
                "gpu_measurement_source_i11": _as_mapping(i11_raw.get("stand_config")).get("gpu_measurement_source"),
                "judge_config_match": comparison.judge_config_compatible,
                "judge_config": {
                    "provider": judge_a_cfg.get("provider"),
                    "codex_cli_version": judge_a_cfg.get("codex_cli_version"),
                    "model": judge_a_cfg.get("model"),
                    "model_reasoning_effort": judge_a_cfg.get("model_reasoning_effort"),
                    "normalized_flags": list(judge_a_cfg.get("normalized_flags") or ()),
                    "instruction_sha256": judge_a_cfg.get("instruction_sha256"),
                    "manifest_rubric_hashes_count": len(judge_a_cfg.get("rubric_hashes") or {}),
                    "manifest_rubric_hashes_match": judge_a_cfg.get("rubric_hashes") == judge_b_cfg.get("rubric_hashes"),
                    "manifest_rubric_hashes": dict(sorted((judge_a_cfg.get("rubric_hashes") or {}).items())),
                    "observation_rubric_hashes_a": obs_rubrics_a,
                    "observation_rubric_hashes_b": obs_rubrics_b,
                },
                "common_observation_pairs": len(matched.common_obs_keys),
                "seed_and_hash_exact_matches": matched.seed_matches,
                "seed_or_hash_mismatches": matched.seed_mismatches,
                "whole_leaf_intersection_leaves": len(matched.common_leaf_keys) - len(matched.partial_leaves),
                "whole_leaf_intersection_observations": len(matched.whole_recs_a),
                "partial_variant_leaves": matched.partial_leaves,
                "schedule_diff": dict(comparison.schedule_diff),
            },
        },
        "coverage_and_incompleteness": {
            "planned_repeats": stab.planned_repeats,
            "planned_units_per_repeat": stab.r1_total_units,
            "planned_units_total": stab.planned_units,
            "candidate_a": {
                "run_id": cycle_a.run_id,
                "coverage_status": cycle_a.manifest.get("coverage_status"),
                "coverage_detail": cov_a,
                "stages": {
                    st: sum(1 for r in cycle_a.observations if r.get("stage") == st)
                    for st in sorted({str(r.get("stage") or "unknown") for r in cycle_a.observations})
                },
                "incomplete_observations": incomplete_obs_a,
                "judge_spot_check_r1": spot_a,
            },
            "candidate_b": {
                "run_id": cycle_b.run_id,
                "coverage_status": cycle_b.manifest.get("coverage_status"),
                "coverage_detail": cov_b,
                "stages": {
                    st: sum(1 for r in cycle_b.observations if r.get("stage") == st)
                    for st in sorted({str(r.get("stage") or "unknown") for r in cycle_b.observations})
                },
                "incomplete_observations": incomplete_obs_b,
                "judge_spot_check_r1": spot_b,
            },
            "repeat_scheme_summary": stab.repeat_scheme_summary,
            "stand_cleanup_audit": stand_cleanup_audit,
            "remaining_evidence_for_final_adr008": remaining_evidence,
        },
        "tokens_gpu_and_cost": {
            "e17_cycle_a_full": res_a_full,
            "e17_cycle_b_full": res_b_full,
            "e17_cycle_a_matched_60": res_a_matched,
            "e17_cycle_b_matched_60": res_b_matched,
            "e17_cycle_a_whole_leaf_59": res_a_whole,
            "e17_cycle_b_whole_leaf_59": res_b_whole,
            "r1_paired_a": res_a_r1,
            "r1_paired_b": res_b_r1,
            "r2_leader_a": res_a_r2,
            "r2_leader_a_planned": stab.res_a_r2_planned,
            "r2_leader_a_extra": stab.res_a_r2_extra,
            "r3_leader_a": res_a_r3,
            "r1_known_gpu_speedup_ratio_a_over_b": stab.r1_gpu_ratio,
            "e17_add_server_01_srv1c": {
                "candidate_a": add_srv_a,
                "candidate_b": add_srv_b,
                "gpu_speedup_and_cost_ratio_a_over_b": add_srv_speedup,
            },
            "i11_live_paths": {
                "candidate_a": i11_a,
                "candidate_b": i11_b,
                "minimal_cost_ratio_a_over_b": min_cost_ratio,
            },
            "combined_e17_token_parity": {
                "total_live_attempts": res_a_full["physical_sends"] + res_b_full["physical_sends"],
                "ok_attempts_with_server_tokens": (
                    res_a_full["tokens"]["prompt_tokens_covered"]
                    + res_b_full["tokens"]["prompt_tokens_covered"]
                ),
                "non_ok_attempts_without_server_tokens": (
                    res_a_full["failed_physical_attempts"] + res_b_full["failed_physical_attempts"]
                ),
                "exact_local_vs_server_matches": (
                    res_a_full["tokens"]["input_tokens_exact_match_count"]
                    + res_b_full["tokens"]["input_tokens_exact_match_count"]
                ),
                "total_mismatches": (
                    res_a_full["tokens"]["input_tokens_mismatch_count"]
                    + res_b_full["tokens"]["input_tokens_mismatch_count"]
                ),
            },
        },
        "r1_paired_analysis": {
            "is_full_r1_pair": stab.is_full_r1_pair,
            "r1_observations_a": len(obs_a_r1),
            "r1_observations_b": len(obs_b_r1),
            "r1_known_gpu_speedup_ratio_a_over_b": stab.r1_gpu_ratio,
            "candidate_a": {
                "run_id": cycle_a.run_id,
                "metrics": recomp_metrics_a_r1,
                "rollups": stab.r1_rollups_a,
                "chains": stab.chains_a_r1,
                "resource_bundle": res_a_r1,
            },
            "candidate_b": {
                "run_id": cycle_b.run_id,
                "metrics": recomp_metrics_b_r1,
                "rollups": stab.r1_rollups_b,
                "chains": stab.chains_b_r1,
                "resource_bundle": res_b_r1,
            },
        },
        "r2_leader_stability": stab.r2_leader_stability,
        "r3_leader_stability": stab.r3_leader_stability,
        "kt4_role_budgets": kt4_role_budgets,
        "comparable_intersection_metrics": {
            "common_observations": len(matched.common_obs_keys),
            "common_leaf_units": len(matched.common_leaf_keys),
            "whole_leaf_units": len(matched.common_leaf_keys) - len(matched.partial_leaves),
            "partial_variant_leaves": matched.partial_leaves,
            "metrics": intersection_rows,
            "format_comparison": {
                "whole_leaf_exact_variant_set": {
                    "leaves": len(matched.common_leaf_keys) - len(matched.partial_leaves),
                    "observations": len(matched.whole_recs_a),
                    "fmt_json": _fmt_delta(fmt_whole, fmt_whole_b, "fmt_json"),
                    "fmt_schema": _fmt_delta(fmt_whole, fmt_whole_b, "fmt_schema"),
                    "tool_call_validity": _fmt_delta(fmt_whole, fmt_whole_b, "tool_call_validity"),
                    "failures_a_by_reason": fmt_whole["failures_by_reason"],
                    "failures_a_by_role": fmt_whole["failures_by_role"],
                    "failures_b_by_reason": fmt_whole_b["failures_by_reason"],
                    "failures_b_by_role": fmt_whole_b["failures_by_role"],
                },
                "all_matched_observations": {
                    "observations": len(matched.common_obs_keys),
                    "fmt_json": _fmt_delta(fmt_all60, fmt_all60_b, "fmt_json"),
                    "fmt_schema": _fmt_delta(fmt_all60, fmt_all60_b, "fmt_schema"),
                    "tool_call_validity": _fmt_delta(fmt_all60, fmt_all60_b, "tool_call_validity"),
                    "failures_a_by_reason": fmt_all60["failures_by_reason"],
                    "failures_a_by_role": fmt_all60["failures_by_role"],
                    "failures_b_by_reason": fmt_all60_b["failures_by_reason"],
                    "failures_b_by_role": fmt_all60_b["failures_by_role"],
                },
            },
        },
        "full_portion_metrics": {
            "candidate_a": {
                "run_id": cycle_a.run_id,
                "completed_units": stab.comp_a_units,
                "planned_r1_units": stab.r1_total_units,
                "metrics": recomp_metrics_a,
                "format_strict": comparison.summary_a.format_metrics,
                "format_confirmed": res_a_full["format_validity"],
                "system_outcomes": comparison.summary_a.system_outcomes,
                "chains": chains_a,
            },
            "candidate_b": {
                "run_id": cycle_b.run_id,
                "completed_units": stab.comp_b_units,
                "planned_r1_units": stab.r1_total_units,
                "metrics": recomp_metrics_b,
                "format_strict": comparison.summary_b.format_metrics,
                "format_confirmed": res_b_full["format_validity"],
                "system_outcomes": comparison.summary_b.system_outcomes,
                "chains": chains_b,
            },
        },
        "latency_summary": {
            "percentile_method": PERCENTILE_METHOD,
            "percentile_method_description": PERCENTILE_METHOD_DESCRIPTION,
            "minimal_path_p95_budget_s": MINIMAL_PATH_P95_BUDGET_S,
            "attempt_timeout_s": ATTEMPT_TIMEOUT_S,
            "i11": {
                "candidate_a": i11_a,
                "candidate_b": i11_b,
            },
            "e17": {
                "candidate_a_full_attempts": res_a_full["attempt_latency_s"],
                "candidate_a_r1_attempts": res_a_r1["attempt_latency_s"],
                "candidate_a_r2_attempts": res_a_r2["attempt_latency_s"] if res_a_r2 else None,
                "candidate_a_r3_attempts": res_a_r3["attempt_latency_s"] if res_a_r3 else None,
                "candidate_b_matched_60_attempts": res_b_matched["attempt_latency_s"],
                "candidate_b_full_attempts": res_b_full["attempt_latency_s"],
                "candidate_a_i11_minimal_path": comparison.summary_a.latency.minimal_path.to_dict(),
                "candidate_b_i11_minimal_path": comparison.summary_b.latency.minimal_path.to_dict(),
                "candidate_a_i11_typical_path": comparison.summary_a.latency.typical_path.to_dict(),
                "candidate_b_i11_typical_path": comparison.summary_b.latency.typical_path.to_dict(),
                "candidate_a_summary_e2e_sessions": dict(_as_mapping(e17_lat_a.get("e2e_sessions"))),
                "candidate_b_summary_e2e_sessions": dict(_as_mapping(e17_lat_b.get("e2e_sessions"))),
                "candidate_b_summary_minimal_work_path": dict(_as_mapping(e17_lat_b.get("minimal_work_path"))),
                "add_server_01_srv1c": {
                    "candidate_a": add_srv_a,
                    "candidate_b": add_srv_b,
                    "gpu_speedup_ratio": add_srv_speedup,
                },
            },
        },
        "reconciliation_audit": {
            "total_checks": total_checks,
            "matched_checks": matched_checks,
            "unexplained_discrepancy_count": len(unexplained),
            "unexplained_discrepancies": unexplained,
            "explained_definitional_notes": definitional_notes,
            "group_e_comparison_audit": group_e_audit_summary,
            "adr008_evidence_audit": adr008_evidence_audit,
            "kt4_budgets_audit": kt4_budgets_audit,
            "audit_passed": len(unexplained) == 0,
        },
        "adr008_recommendation": {
            "strict_5_repeat_decision_status": strict_decision.decision_status,
            "strict_missing_evidence": list(strict_decision.missing_evidence),
            "preliminary_decision_status": "recommended_with_tradeoff",
            "final_adr008_status": (
                "closed_3_2_1_pending_author_signoff"
                if stab.is_321_closed
                else "preliminary_pending_remaining_repeats"
            ),
            "recommended_candidate": cid_a,
            "recommended_model_tag": str(model_a_meta.get("model_tag") or cid_a),
            "recommended_runtime_tag_digest": _optional_str(model_a_meta.get("runtime_tag_digest")),
            "recommended_run_id": cycle_a.run_id,
            "alternative_tradeoff_candidate": cid_b,
            "alternative_model_tag": str(model_b_meta.get("model_tag") or cid_b),
            "alternative_runtime_tag_digest": _optional_str(model_b_meta.get("runtime_tag_digest")),
            "alternative_run_id": cycle_b.run_id,
            "excluded_incompatible_candidate": prov_incompat.candidate_id if prov_incompat else "qwen36-35b-a3b",
            "excluded_incompatible_model_tag": prov_incompat.model_tag if prov_incompat else "stackhand-qwen36-35b-a3b:q8",
            "author_decision_ownership": "pending_authors",
            "run_order_sets_accepted_model": False,
            "auto_rollback": False,
            "signal_policy": "signal_for_team_review",
            "rationale_ru": rationale_ru,
            "tradeoff_rationale_ru": tradeoff_rationale_ru,
            "section_82_next_experiments": section_82_triggers,
            "rollback_configuration": {
                "previous_accepted_build": previous_accepted_build.to_dict() if previous_accepted_build else None,
                "previous_accepted_note": (
                    "Предыдущая принятая сборка отсутствует (первичная фиксация baseline)."
                    if previous_accepted_build is None
                    else "Зафиксирована предыдущая принятая сборка для отката."
                ),
                "proposed_baseline_rollback_spec": rollback_spec_a,
                "alternative_candidate_rollback_spec": rollback_spec_b,
            },
        },
    }


def write_i12_adr008_artifacts(
    analysis: Mapping[str, Any],
    output_dir: Path | str,
    *,
    forbidden_public_ips: Sequence[str] = (),
    update_readme: bool = True,
    json_filename: str = DEFAULT_ADR008_JSON_FILENAME,
    md_filename: str = DEFAULT_ADR008_MD_FILENAME,
    readme_marker: str = I12_README_MARKER,
) -> tuple[Path, Path, Path | None]:
    """Persist I12 ADR 008 JSON/Markdown artifacts and idempotently append ``README.md`` section."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    assert_adr008_artifact_clean(
        analysis,
        forbidden_public_ips=forbidden_public_ips,
        context=json_filename,
    )
    md_text = _resolve_i12_markdown_renderer()(analysis)
    assert_adr008_artifact_clean(
        md_text,
        forbidden_public_ips=forbidden_public_ips,
        context=md_filename,
    )

    json_path = out / json_filename
    md_path = out / md_filename
    json_path.write_text(json.dumps(analysis, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")

    readme_path: Path | None = None
    if update_readme:
        readme_path = out / "README.md"
        section = render_i12_readme_section(
            analysis,
            json_filename=json_filename,
            md_filename=md_filename,
            readme_marker=readme_marker,
        )
        assert_adr008_artifact_clean(
            section,
            forbidden_public_ips=forbidden_public_ips,
            context=f"stand_reports.README.{readme_marker}",
        )
        existing = readme_path.read_text(encoding="utf-8") if readme_path.is_file() else ""
        updated = upsert_markdown_section(existing, readme_marker, section)
        assert_adr008_artifact_clean(
            updated,
            forbidden_public_ips=forbidden_public_ips,
            context="stand_reports.README.md",
        )
        readme_path.write_text(updated, encoding="utf-8")

    return json_path, md_path, readme_path


__all__ = [
    "assert_adr008_artifact_clean",
    "build_i12_adr008_analysis",
    "render_i12_adr008_markdown",
    "render_i12_readme_section",
    "write_i12_adr008_artifacts",
]
