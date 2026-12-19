"""E18 Release Verification, Joint ADR 008 Grounds, Canary Gate, KT-4 Budgets & §8.2 Proposals.

Implements ``docs/plans/E/E-F07.md`` (``E18``, ``F07-T05..T12``),
``docs/canon/contracts/eval-results.md``, ``docs/canon/design/scoring.md``,
``docs/canon/architecture/evaluation.md``, and ``RD-001``..``RD-006``:
- §7.2 full recomputation with small-class per-leaf × per-repeat detail & strict separation of
  7 diagnostic metrics, ``system``, and 7 multi-turn chains (``F07-T05``).
- Exact intersection comparability across cycles isolating ``test_hash``, variant composition,
  ``seed``, and judge/rubric changes (rubric changes affect ONLY judge-dependent metrics), with
  explicit ``"нет сопоставимых наблюдений"`` on empty intersection (``F07-T06``).
- Reference separation (candidate comparison vs baseline vs previous accepted; run order never
  sets accepted model) and exact §3.1/§7.3 signal evaluation with ``auto_rollback=False`` (``F07-T07``).
- Joint E17/I12 ADR 008 evidence package reusing ``stackhand.inference.baseline`` with I11
  minimal/typical P50/P95 latencies (call vs session), ``$0.50/h`` measured-GPU-only cost
  (``F07-T08``), and explicit author decision ownership ``decision_status="pending_authors"``
  plus rollback pointer recording (``F07-T09``).
- Release canary evaluator anchored to Group H's 33-path ``toolkit_owned_file_inventory``
  enforcing ``clean`` vs ``residual`` install-failure rules + separate Package-E regression
  self-check report (``F07-T10``).
- KT-4 per-role actual input lengths & token budgets linked to ``(run_id, source, session_id,
  model_call_id)`` with units, coverage, and gap reasons, requiring zero pilot data (``F07-T11``).
- §8.2 single-factor next-experiment proposal generator assigning no experiment when no
  confirmed violation/unmet goal exists (``F07-T12``).
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from stackhand.app.journal import assert_no_secrets
from stackhand.eval.baseline_cycle import (
    audit_first_pass_manual_verification,
    check_single_digest_series_integrity,
)
from stackhand.eval.inventory import verify_eval_tree
from stackhand.eval.judge import JudgeManifestConfig
from stackhand.eval.package import compute_denominators
from stackhand.eval.probe_host import write_sanitized_json
from stackhand.eval.results import (
    DEFAULT_GPU_HOURLY_RATE_USD,
    MINIMAL_PATH_P95_BUDGET_S,
    CycleData,
    compare_cycles,
    evaluate_primary_signals,
    load_cycle_data,
    recompute_reproducible_summary,
    validate_reproducible_manifest,
)
from stackhand.eval.scoring import (
    DIAGNOSTIC_METRICS,
    PRIMARY_THRESHOLDS,
    score_format_events,
)
from stackhand.eval.system_suite import list_system_variants
from stackhand.handles import IMPLEMENTED_HANDLES
from stackhand.handles.acceptance import toolkit_owned_file_inventory
from stackhand.inference.baseline import (
    DEFAULT_GPU_RATE_CURRENCY,
    DEFAULT_GPU_RATE_SOURCE,
    BaselineLatencyReport,
    EvalCycleData,
    RollbackBuildSpec,
    analyze_eval_cycle,
    compute_percentile,
    evaluate_adr008_decision,
    load_eval_cycle,
    render_adr008_markdown,
    render_baseline_table_markdown,
)

EMPTY_INTERSECTION_MESSAGE = "нет сопоставимых наблюдений"
CANONICAL_KT4_ROLES: tuple[str, ...] = ("orchestrator", "local_agent", "inspector", "curator")
AuthorDecisionStatus = Literal["pending_authors", "accepted", "rejected", "rollback"]
CanaryStatus = Literal["ready_for_author_release_decision", "release_blocked", "incomplete"]
ClosedSplitStatus = Literal["partial", "complete", "contaminated", "revision_mismatch"]


def _is_non_neg_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _normalize_kt4_role(raw_role: Any) -> str | None:
    if not isinstance(raw_role, str) or not raw_role.strip():
        return None
    r = raw_role.strip().lower()
    if r in ("local", "local_agent"):
        return "local_agent"
    if r in ("orchestrator", "inspector", "curator"):
        return r
    return None


# ---------------------------------------------------------------------------
# 1. §7.2 Full Recomputation & Small-Class Per-Leaf × Per-Repeat Detail (F07-T05)
# ---------------------------------------------------------------------------


def recompute_e18_summary(
    run_dir_or_cycle: Path | str | CycleData | tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]],
    *,
    small_class_max_leaves: int = 5,
    gpu_hourly_rate_usd: float | None = None,
    write: bool = False,
) -> dict[str, Any]:
    """Recompute §7.2 primary/e2e/format shares, small-class leaf×repeat details & separate sections."""
    run_dir: Path | None = Path(run_dir_or_cycle) if isinstance(run_dir_or_cycle, (str, Path)) else None
    if isinstance(run_dir_or_cycle, CycleData):
        summary = recompute_reproducible_summary(
            run_dir_or_cycle.manifest,
            run_dir_or_cycle.ingested.raw_records,
            gpu_hourly_rate_usd=gpu_hourly_rate_usd,
            write=False,
        )
    elif isinstance(run_dir_or_cycle, tuple) and len(run_dir_or_cycle) == 2:
        summary = recompute_reproducible_summary(
            run_dir_or_cycle[0],
            run_dir_or_cycle[1],
            gpu_hourly_rate_usd=gpu_hourly_rate_usd,
            write=False,
        )
    else:
        assert run_dir is not None
        summary = recompute_reproducible_summary(
            run_dir,
            gpu_hourly_rate_usd=gpu_hourly_rate_usd,
            write=False,
        )

    # Build explicit per-leaf × per-repeat small-class breakdown (variants collapsed inside repeat)
    small_class_breakdown: dict[str, dict[str, Any]] = {}
    all_primary_and_e2e = {
        **(summary.get("primary_metrics") or {}),
        **(summary.get("e2e_metrics") or {}),
    }
    for mname, row in sorted(all_primary_and_e2e.items()):
        if not isinstance(row, Mapping):
            continue
        units = row.get("units") if isinstance(row.get("units"), list) else []
        distinct_leaves = sorted({str(u.get("test_id")) for u in units if isinstance(u, Mapping) and u.get("test_id")})
        distinct_repeats = sorted(
            {int(u["repeat"]) for u in units if isinstance(u, Mapping) and _is_non_neg_int(u.get("repeat"))}
        )
        if 0 < len(distinct_leaves) <= small_class_max_leaves:
            by_leaf: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for u in units:
                if not isinstance(u, Mapping):
                    continue
                by_leaf[str(u.get("test_id") or "")].append(
                    {
                        "test_id": u.get("test_id"),
                        "repeat": u.get("repeat"),
                        "variants": list(u.get("variants") or ()),
                        "seed": u.get("seed"),
                        "status": u.get("status"),
                        "test_hash": u.get("test_hash"),
                        "event_ids": list(u.get("event_ids") or ()),
                    }
                )
            small_class_breakdown[mname] = {
                "metric": mname,
                "leaf_count": len(distinct_leaves),
                "repeat_count": len(distinct_repeats),
                "leaves": distinct_leaves,
                "repeats": distinct_repeats,
                "numerator": row.get("numerator"),
                "denominator": row.get("denominator"),
                "evaluated": row.get("evaluated"),
                "applicable": row.get("applicable"),
                "value": row.get("value"),
                "by_leaf": [
                    {
                        "test_id": leaf,
                        "repeats": sorted(entries, key=lambda x: int(x.get("repeat") or 0)),
                    }
                    for leaf, entries in sorted(by_leaf.items())
                ],
                "by_leaf_repeat": sorted(
                    [e for entries in by_leaf.values() for e in entries],
                    key=lambda x: (str(x.get("test_id") or ""), int(x.get("repeat") or 0)),
                ),
            }

    primary_keys = set((summary.get("primary_metrics") or {}).keys())
    diag_keys = set((summary.get("diagnostic_metrics") or {}).keys())
    diag_has_zero_signals = all(
        not (row.get("signals") or ())
        for row in (summary.get("diagnostic_metrics") or {}).values()
        if isinstance(row, Mapping)
    )

    summary["small_class_breakdown"] = small_class_breakdown
    summary["sections_separated"] = {
        "primary_excludes_diagnostic": primary_keys.isdisjoint(DIAGNOSTIC_METRICS),
        "diagnostic_zero_primary_signals": diag_has_zero_signals,
        "diagnostic_metrics_present": sorted(diag_keys),
        "system_separate_from_model_shares": "system" in summary and "system" not in primary_keys,
        "chains_separate_from_model_shares": "chains" in summary and "chains" not in primary_keys,
        "format_unit": "model_turn",
    }

    assert_no_secrets(summary, path="$.e18_summary")
    if write and run_dir is not None:
        write_sanitized_json(run_dir / "summary.json", summary)
    return summary


# ---------------------------------------------------------------------------
# 2. Cross-Cycle Comparability, Rubric Isolation & §3.1/§7.3 Signals (F07-T06, F07-T07)
# ---------------------------------------------------------------------------


def _extract_e2e_judge_rubrics_by_unit(cycle: CycleData) -> dict[tuple[str, int], set[str]]:
    """Map ``(test_id, repeat)`` to judge rubrics (and their hashes) attached to e2e records."""
    out: dict[tuple[str, int], set[str]] = defaultdict(set)
    for chk in cycle.ingested.metric_checks:
        if chk.metric.startswith("judge-") and not chk.is_diagnostic and not chk.is_e2e_diagnostic_link:
            out[(chk.test_id, chk.repeat)].add(chk.metric)
    return out


def _compare_one_pair_e18(
    cur: CycleData,
    ref: CycleData,
    *,
    reference_role: Literal["candidate", "baseline", "previous_accepted"],
    shared_reeval_judge_config: Mapping[str, Any] | JudgeManifestConfig | None = None,
) -> dict[str, Any]:
    """Compare ``cur`` against ``ref`` enforcing exact intersection, rubric isolation & format parity."""
    # Map "candidate" to "baseline" for base compare_cycles so relative signals fire ONLY for previous_accepted!
    base_role: Literal["previous_accepted", "baseline"] = (
        "previous_accepted" if reference_role == "previous_accepted" else "baseline"
    )
    comp = compare_cycles(
        cur,
        ref,
        reference_role=base_role,
        shared_reeval_judge_config=shared_reeval_judge_config,
    )
    comp["reference_role"] = reference_role

    # Tighten composite `e2e` rubric-hash isolation when a judge rubric hash changed in manifest
    if shared_reeval_judge_config is None and "e2e" in comp["metrics"]:
        cur_judge = cur.manifest.get("judge") if isinstance(cur.manifest.get("judge"), Mapping) else {}
        ref_judge = ref.manifest.get("judge") if isinstance(ref.manifest.get("judge"), Mapping) else {}
        cur_rh = cur_judge.get("rubric_hashes") if isinstance(cur_judge.get("rubric_hashes"), Mapping) else {}
        ref_rh = ref_judge.get("rubric_hashes") if isinstance(ref_judge.get("rubric_hashes"), Mapping) else {}
        cur_e2e_rubs = _extract_e2e_judge_rubrics_by_unit(cur)
        ref_e2e_rubs = _extract_e2e_judge_rubrics_by_unit(ref)

        changed_rubrics = {
            r for r in (set(cur_rh.keys()) | set(ref_rh.keys())) if cur_rh.get(r) != ref_rh.get(r)
        }
        if changed_rubrics:
            # Check if any e2e unit depends on a changed rubric (or if e2e exists with changed judge-orch-report)
            e2e_depends_on_changed = False
            for rub_set in list(cur_e2e_rubs.values()) + list(ref_e2e_rubs.values()):
                if rub_set & changed_rubrics:
                    e2e_depends_on_changed = True
                    break
            if not cur_e2e_rubs and not ref_e2e_rubs and "judge-orch-report" in changed_rubrics:
                e2e_depends_on_changed = True

            if e2e_depends_on_changed:
                e2e_row = comp["metrics"]["e2e"]
                excl_entry = {
                    "metric": "e2e",
                    "reason": f"judge_rubric_hash_mismatch:{','.join(sorted(changed_rubrics))}",
                }
                e2e_row["status"] = "no_comparable_observations"
                e2e_row["message"] = EMPTY_INTERSECTION_MESSAGE
                e2e_row["comparable_count"] = 0
                e2e_row["reference_fraction"] = None
                e2e_row["current_intersection_fraction"] = None
                e2e_row["delta_pp"] = None
                e2e_row["regressed_tests"] = []
                e2e_row["signals"] = []
                e2e_row["excluded_non_comparable"] = list(e2e_row.get("excluded_non_comparable") or []) + [excl_entry]
                comp["excluded_non_comparable"] = list(comp.get("excluded_non_comparable") or []) + [excl_entry]
                ew_block = comp.get("equal_weight_comparison")
                if isinstance(ew_block, dict) and "e2e" in ew_block:
                    ew_block["e2e"] = {
                        "metric": "e2e",
                        "is_diagnostic": False,
                        "unit": "test_equal_weight",
                        "status": "no_comparable_observations",
                        "message": EMPTY_INTERSECTION_MESSAGE,
                        "comparable_tests": 0,
                        "comparable_pairs": 0,
                        "current_value": None,
                        "reference_value": None,
                        "delta_pp": None,
                        "by_test": [],
                    }
                r1_block = comp.get("r1_only_comparison")
                if isinstance(r1_block, dict) and isinstance(r1_block.get("metrics"), dict) and "e2e" in r1_block["metrics"]:
                    r1_block["metrics"]["e2e"] = {
                        "metric": "e2e",
                        "is_diagnostic": False,
                        "status": "no_comparable_observations",
                        "message": EMPTY_INTERSECTION_MESSAGE,
                        "comparable_count": 0,
                        "comparable_tests": 0,
                        "reference_fraction": None,
                        "current_intersection_fraction": None,
                        "delta_pp": None,
                        "regressed_tests": [],
                        "by_test": [],
                    }

    # Recompute format metrics (`fmt-json`, `fmt-schema`) strictly on common comparable (test_id, variant, repeat) records
    # whenever both cycles have observation records with events (ensures mutated test_hash/seed excludes turns!).
    cur_extra_keys = {
        (str(it["test_id"]), str(it["variant"]), int(it["repeat"]))
        for it in ((cur.summary.get("extra_observations") or {}).get("items") or ())
        if isinstance(it, Mapping)
    }
    ref_extra_keys = {
        (str(it["test_id"]), str(it["variant"]), int(it["repeat"]))
        for it in ((ref.summary.get("extra_observations") or {}).get("items") or ())
        if isinstance(it, Mapping)
    }
    cur_rec_map: dict[tuple[str, str, int], dict[str, Any]] = {}
    ref_rec_map: dict[tuple[str, str, int], dict[str, Any]] = {}
    for rec in cur.ingested.raw_records:
        if rec.get("kind") == "system":
            continue
        if rec.get("test_id"):
            rk = (str(rec["test_id"]), str(rec.get("variant") or "default"), int(rec.get("repeat") or 1))
            if rk not in cur_extra_keys:
                cur_rec_map[rk] = rec
    for rec in ref.ingested.raw_records:
        if rec.get("kind") == "system":
            continue
        if rec.get("test_id"):
            rk = (str(rec["test_id"]), str(rec.get("variant") or "default"), int(rec.get("repeat") or 1))
            if rk not in ref_extra_keys:
                ref_rec_map[rk] = rec

    if cur_rec_map and ref_rec_map:
        matched_cur_events: list[Any] = []
        matched_ref_events: list[Any] = []
        matched_cur_r1_events: list[Any] = []
        matched_ref_r1_events: list[Any] = []
        cur_has_events = any(bool(r.get("new_events") or r.get("events")) for r in cur_rec_map.values())
        ref_has_events = any(bool(r.get("new_events") or r.get("events")) for r in ref_rec_map.values())
        if cur_has_events and ref_has_events:
            # Group by (test_id, repeat) to check applicable variant-set parity too
            cur_vars_by_ur: dict[tuple[str, int], set[str]] = defaultdict(set)
            ref_vars_by_ur: dict[tuple[str, int], set[str]] = defaultdict(set)
            for tid, var, rep in cur_rec_map:
                cur_vars_by_ur[(tid, rep)].add(var)
            for tid, var, rep in ref_rec_map:
                ref_vars_by_ur[(tid, rep)].add(var)

            for key in sorted(set(cur_rec_map.keys()) & set(ref_rec_map.keys())):
                tid, var, rep = key
                r_c = cur_rec_map[key]
                r_r = ref_rec_map[key]
                if r_c.get("test_hash") != r_r.get("test_hash") or not r_c.get("test_hash"):
                    continue
                if cur_vars_by_ur[(tid, rep)] != ref_vars_by_ur[(tid, rep)]:
                    continue
                if r_c.get("seed") != r_r.get("seed") or r_c.get("seed") is None:
                    continue
                c_evs = r_c.get("new_events") or r_c.get("events") or ()
                r_evs = r_r.get("new_events") or r_r.get("events") or ()
                matched_cur_events.extend(c_evs)
                matched_ref_events.extend(r_evs)
                if rep == 1:
                    matched_cur_r1_events.extend(c_evs)
                    matched_ref_r1_events.extend(r_evs)

            fmt_c = score_format_events(matched_cur_events)
            fmt_r = score_format_events(matched_ref_events)
            cur_full_fmt = cur.summary.get("format_metrics") if isinstance(cur.summary.get("format_metrics"), Mapping) else {}
            for fm_name, c_num, c_val, r_num, r_val in (
                ("fmt-json", fmt_c.fmt_json_numerator, fmt_c.fmt_json_value, fmt_r.fmt_json_numerator, fmt_r.fmt_json_value),
                ("fmt-schema", fmt_c.fmt_schema_numerator, fmt_c.fmt_schema_value, fmt_r.fmt_schema_numerator, fmt_r.fmt_schema_value),
            ):
                c_den = fmt_c.candidate_denominator
                r_den = fmt_r.candidate_denominator
                full_row = dict(cur_full_fmt[fm_name]) if isinstance(cur_full_fmt.get(fm_name), Mapping) else None
                if c_den == 0 or r_den == 0:
                    comp["metrics"][fm_name] = {
                        "metric": fm_name,
                        "is_diagnostic": False,
                        "status": "no_comparable_observations",
                        "message": EMPTY_INTERSECTION_MESSAGE,
                        "comparable_count": 0,
                        "reference_fraction": None,
                        "current_intersection_fraction": None,
                        "delta_pp": None,
                        "regressed_tests": [],
                        "excluded_non_comparable": [],
                        "current_full_portion": full_row,
                        "signals": [],
                        "auto_rollback": False,
                    }
                else:
                    delta_pp = round((float(c_val) - float(r_val)) * 100.0, 6) if (c_val is not None and r_val is not None) else None
                    fm_sigs = evaluate_primary_signals(
                        metric=fm_name,
                        current_value=float(c_val) if c_val is not None else None,
                        delta_pp=delta_pp if reference_role == "previous_accepted" else None,
                        is_diagnostic=False,
                    )
                    comp["metrics"][fm_name] = {
                        "metric": fm_name,
                        "is_diagnostic": False,
                        "status": "comparable" if delta_pp is not None else "incomplete_intersection",
                        "comparable_count": min(c_den, r_den),
                        "reference_fraction": {"numerator": r_num, "denominator": r_den, "value": r_val},
                        "current_intersection_fraction": {"numerator": c_num, "denominator": c_den, "value": c_val},
                        "delta_pp": delta_pp,
                        "regressed_tests": [],
                        "excluded_non_comparable": [],
                        "current_full_portion": full_row,
                        "signals": fm_sigs,
                        "auto_rollback": False,
                    }

            # Mirror matched R1 format comparison into r1_only_comparison
            r1_comp = comp.get("r1_only_comparison")
            if isinstance(r1_comp, dict) and isinstance(r1_comp.get("metrics"), dict):
                fmt_r1_c = score_format_events(matched_cur_r1_events)
                fmt_r1_r = score_format_events(matched_ref_r1_events)
                for fm_name, c_num, c_val, r_num, r_val in (
                    ("fmt-json", fmt_r1_c.fmt_json_numerator, fmt_r1_c.fmt_json_value, fmt_r1_r.fmt_json_numerator, fmt_r1_r.fmt_json_value),
                    ("fmt-schema", fmt_r1_c.fmt_schema_numerator, fmt_r1_c.fmt_schema_value, fmt_r1_r.fmt_schema_numerator, fmt_r1_r.fmt_schema_value),
                ):
                    c_den = fmt_r1_c.candidate_denominator
                    r_den = fmt_r1_r.candidate_denominator
                    if c_den == 0 or r_den == 0:
                        r1_comp["metrics"][fm_name] = {
                            "metric": fm_name,
                            "is_diagnostic": False,
                            "status": "no_comparable_observations",
                            "message": EMPTY_INTERSECTION_MESSAGE,
                            "comparable_count": 0,
                            "reference_fraction": None,
                            "current_intersection_fraction": None,
                            "delta_pp": None,
                            "regressed_tests": [],
                        }
                    else:
                        r1_delta = round((float(c_val) - float(r_val)) * 100.0, 6) if (c_val is not None and r_val is not None) else None
                        r1_comp["metrics"][fm_name] = {
                            "metric": fm_name,
                            "is_diagnostic": False,
                            "status": "comparable" if r1_delta is not None else "incomplete_intersection",
                            "comparable_count": min(c_den, r_den),
                            "reference_fraction": {"numerator": r_num, "denominator": r_den, "value": r_val},
                            "current_intersection_fraction": {"numerator": c_num, "denominator": c_den, "value": c_val},
                            "delta_pp": r1_delta,
                            "regressed_tests": [],
                        }
                any_r1_comp = any(m.get("status") == "comparable" for m in r1_comp["metrics"].values())
                r1_comp["status"] = "comparable" if any_r1_comp else "no_comparable_observations"
                r1_comp["comparable_units"] = (
                    max(
                        (int(m.get("comparable_count") or 0) for m in r1_comp["metrics"].values() if m.get("status") == "comparable"),
                        default=0,
                    )
                    if any_r1_comp
                    else 0
                )

    # Recompute aggregated signals & explicit Russian empty-intersection wording
    rebuilt_signals: list[dict[str, Any]] = []
    comparable_units_total = 0
    for m_row in comp["metrics"].values():
        if m_row.get("status") == "no_comparable_observations":
            m_row["message"] = EMPTY_INTERSECTION_MESSAGE
            m_row["comparable_units"] = 0
            m_row["delta_pp"] = None
        else:
            cnt = int(m_row.get("comparable_count") or 0)
            m_row["comparable_units"] = cnt
            comparable_units_total = max(comparable_units_total, cnt)
        rebuilt_signals.extend(m_row.get("signals") or ())

    any_comp = any(m_row.get("status") == "comparable" for m_row in comp["metrics"].values())
    comp["status"] = "comparable" if any_comp else "no_comparable_observations"
    comp["comparable_units"] = comparable_units_total if any_comp else 0
    if not any_comp:
        comp["message"] = EMPTY_INTERSECTION_MESSAGE
    comp["signals"] = rebuilt_signals
    comp["auto_rollback"] = False
    return comp


def compare_e18_cycles(
    current: Path | str | CycleData | tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]],
    *,
    candidate_other: Path | str | CycleData | tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]] | None = None,
    baseline: Path | str | CycleData | tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]] | None = None,
    previous_accepted: Path | str | CycleData | tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]] | None = None,
    shared_reeval_judge_config: Mapping[str, Any] | JudgeManifestConfig | None = None,
) -> dict[str, Any]:
    """Separately compare candidates, delta vs baseline, and delta vs previous accepted (F07-T06, F07-T07).

    Invariants:
    - Run order NEVER determines the accepted model (``run_order_sets_accepted_model=False``).
    - Missing baseline / previous_accepted references are stated explicitly.
    - ``auto_rollback`` is ALWAYS ``False``.
    """
    cur = load_cycle_data(current)

    if candidate_other is None:
        cand_block: dict[str, Any] = {
            "available": False,
            "reference_role": "candidate",
            "current_cycle_id": cur.run_id,
            "reference_cycle_id": None,
            "reason": "no_second_candidate_cycle",
            "message": "Второй кандидат для сравнения не указан.",
            "run_order_sets_accepted_model": False,
            "signals": [],
            "auto_rollback": False,
        }
    else:
        other = load_cycle_data(candidate_other)
        cand_block = _compare_one_pair_e18(
            cur,
            other,
            reference_role="candidate",
            shared_reeval_judge_config=shared_reeval_judge_config,
        )
        cand_block["run_order_sets_accepted_model"] = False

    if baseline is None:
        base_block: dict[str, Any] = {
            "available": False,
            "reference_role": "baseline",
            "current_cycle_id": cur.run_id,
            "reference_cycle_id": None,
            "reason": "no_baseline_cycle",
            "message": "Исходная точка baseline отсутствует.",
            "signals": [],
            "auto_rollback": False,
        }
    else:
        base_block = _compare_one_pair_e18(
            cur,
            load_cycle_data(baseline),
            reference_role="baseline",
            shared_reeval_judge_config=shared_reeval_judge_config,
        )

    if previous_accepted is None:
        prev_block: dict[str, Any] = {
            "available": False,
            "reference_role": "previous_accepted",
            "current_cycle_id": cur.run_id,
            "reference_cycle_id": None,
            "reason": "no_previous_accepted_cycle",
            "message": "Предыдущий принятый цикл отсутствует.",
            "signals": [],
            "auto_rollback": False,
        }
    else:
        prev_block = _compare_one_pair_e18(
            cur,
            load_cycle_data(previous_accepted),
            reference_role="previous_accepted",
            shared_reeval_judge_config=shared_reeval_judge_config,
        )

    out = {
        "current_cycle_id": cur.run_id,
        "run_order_sets_accepted_model": False,
        "candidate_comparison": cand_block,
        "vs_baseline": base_block,
        "vs_previous_accepted": prev_block,
        "signals": list(prev_block.get("signals") or ()) if prev_block.get("available") else list(cur.summary.get("signals") or ()),
        "auto_rollback": False,
    }
    assert_no_secrets(out, path="$.e18_comparison")
    return out


# ---------------------------------------------------------------------------
# 3. Joint E17 / I12 ADR 008 Evidence Package & Author Decision Ownership (F07-T08, F07-T09)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AuthorDecisionRecord:
    """Explicit author decision & rollback pointers for ADR 008 (F07-T09)."""

    decision_status: AuthorDecisionStatus = "pending_authors"
    chosen_model: str | None = None
    chosen_run_id: str | None = None
    decision_rationale: str | None = None
    decided_by: str | None = None
    decided_at: str | None = None
    rollback_pointers: dict[str, Any] | None = None
    note: str = "Выбор модели и причина принадлежат авторам; решение ещё не зафиксировано."

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _extract_gpu_honesty_summary(gpu_dict: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize Group I GpuCostReport dict into strict F07-T08 measured-only GPU summary."""
    total_s = gpu_dict.get("total_gpu_seconds")
    total_cost = gpu_dict.get("total_cost_usd")
    status_raw = str(gpu_dict.get("cost_status") or "")
    measured = total_s is not None and bool(gpu_dict.get("coverage_complete", False))
    return {
        "gpu_time_status": "measured" if measured else "unknown",
        "gpu_seconds": float(total_s) if measured else None,
        "gpu_hours": gpu_dict.get("total_gpu_hours") if measured else None,
        "gpu_cost_usd": float(total_cost) if (measured and total_cost is not None) else None,
        "hourly_rate_usd": gpu_dict.get("hourly_rate_usd"),
        "currency": gpu_dict.get("currency", DEFAULT_GPU_RATE_CURRENCY),
        "rate_source": gpu_dict.get("rate_source", DEFAULT_GPU_RATE_SOURCE),
        "gpu_measurement_source": gpu_dict.get("gpu_measurement_source"),
        "coverage_label": gpu_dict.get("coverage_label"),
        "cost_status": status_raw,
        "missing_reasons": list(gpu_dict.get("missing_reasons") or ()),
        "client_elapsed_substituted": False,
        "engine_durations_non_substitute": dict(gpu_dict.get("engine_durations") or {}),
    }


def _extract_latency_i11_view(
    latency_obj: BaselineLatencyReport | Mapping[str, Any],
) -> dict[str, Any]:
    raw = latency_obj.to_dict() if isinstance(latency_obj, BaselineLatencyReport) else dict(latency_obj)
    return {
        "unit": raw.get("unit", "seconds"),
        "percentile_method": raw.get("percentile_method", "linear_interpolation"),
        "minimal_path_p95_budget_s": raw.get("minimal_path_p95_budget_s", MINIMAL_PATH_P95_BUDGET_S),
        "by_call": {
            "model_attempts": raw.get("model_attempts"),
            "model_logical_calls": raw.get("model_logical_calls"),
        },
        "by_session_and_path": {
            "minimal_path": raw.get("minimal_path"),
            "typical_path": raw.get("typical_path"),
            "sessions": raw.get("sessions"),
            "user_wait": raw.get("user_wait"),
        },
    }


def _extract_candidate_adr_card(
    cycle_dir_or_data: Path | str | EvalCycleData,
    *,
    stand_report: Path | str | Mapping[str, Any] | None,
    i11_latency_override: BaselineLatencyReport | Mapping[str, Any] | None,
    hourly_rate_usd: float | None,
) -> tuple[EvalCycleData, dict[str, Any]]:
    cycle = (
        cycle_dir_or_data
        if isinstance(cycle_dir_or_data, EvalCycleData)
        else load_eval_cycle(cycle_dir_or_data, stand_report=stand_report)
    )
    i_summary = analyze_eval_cycle(
        cycle,
        hourly_rate_usd=hourly_rate_usd,
        currency=DEFAULT_GPU_RATE_CURRENCY,
        rate_source=DEFAULT_GPU_RATE_SOURCE,
    )
    e_summary = recompute_e18_summary(
        (cycle.manifest, cycle.observations),
        gpu_hourly_rate_usd=hourly_rate_usd,
        write=False,
    )
    digest_check = check_single_digest_series_integrity(cycle)

    # Extract §3.1 target comparison across primary, e2e & format
    section_31_view: dict[str, dict[str, Any]] = {}
    for sec_name in ("primary_metrics", "e2e_metrics", "format_metrics"):
        sec = e_summary.get(sec_name)
        if not isinstance(sec, Mapping):
            continue
        for mname, row in sorted(sec.items()):
            if not isinstance(row, Mapping) or "value" not in row:
                continue
            thresh = PRIMARY_THRESHOLDS.get(mname)
            val = row.get("value")
            target = thresh["target"] if thresh else row.get("target")
            abs_alert = thresh["absolute_alert"] if thresh else row.get("absolute_alert")
            section_31_view[mname] = {
                "numerator": row.get("numerator"),
                "denominator": row.get("denominator"),
                "evaluated": row.get("evaluated"),
                "value": val,
                "target": target,
                "absolute_alert": abs_alert,
                "meets_target": (
                    round(float(val), 12) >= float(target)
                    if (_is_finite_number(val) and _is_finite_number(target))
                    else None
                ),
                "below_absolute_alert": (
                    round(float(val), 12) < float(abs_alert)
                    if (_is_finite_number(val) and _is_finite_number(abs_alert))
                    else None
                ),
                "reason": row.get("reason"),
            }

    lat_view = _extract_latency_i11_view(
        i11_latency_override if i11_latency_override is not None else i_summary.latency
    )
    gpu_view = _extract_gpu_honesty_summary(i_summary.gpu_cost.to_dict())

    limitations: list[str] = []
    if not i_summary.canonical_compatible:
        limitations.append(f"non_canonical_diagnostic_only:{i_summary.diagnostic_reason}")
    if not digest_check.valid:
        limitations.append("mixed_digest_series_violation")
    if gpu_view["gpu_time_status"] != "measured":
        limitations.append(f"gpu_time_unknown:{','.join(gpu_view['missing_reasons']) or gpu_view['cost_status']}")
    cov = cycle.manifest.get("coverage_status")
    if cov == "partial":
        limitations.append("partial_repeat_coverage")
    if e_summary.get("exclusions"):
        limitations.append(f"dataset_exclusions:{len(e_summary['exclusions'])}")

    card: dict[str, Any] = {
        "run_id": cycle.run_id,
        "candidate_id": i_summary.candidate_id,
        "display_name": i_summary.display_name,
        "model_tag": i_summary.model_tag,
        "runtime_tag_digest": (cycle.manifest.get("model") or {}).get("runtime_tag_digest"),
        "canonical_compatible": i_summary.canonical_compatible,
        "series_digest_integrity": digest_check.to_dict(),
        "section_3_1_metrics": section_31_view,
        "format_validity": {
            "fmt-json": section_31_view.get("fmt-json"),
            "fmt-schema": section_31_view.get("fmt-schema"),
            "target": 0.99,
        },
        "latency_i11": lat_view,
        "gpu_cost": gpu_view,
        "system": e_summary.get("system"),
        "chains": e_summary.get("chains"),
        "diagnostic_metrics": e_summary.get("diagnostic_metrics"),
        "limitations": limitations,
        "model_build": dict(cycle.manifest.get("model") or {}),
        "role_prompt_hashes": dict(cycle.manifest.get("role_prompt_hashes") or {}),
    }
    return cycle, card


def build_adr008_evidence_package(
    cycle_a: Path | str | EvalCycleData,
    cycle_b: Path | str | EvalCycleData | None = None,
    *,
    stand_report_a: Path | str | Mapping[str, Any] | None = None,
    stand_report_b: Path | str | Mapping[str, Any] | None = None,
    i11_latency_a: BaselineLatencyReport | Mapping[str, Any] | None = None,
    i11_latency_b: BaselineLatencyReport | Mapping[str, Any] | None = None,
    i11_scenario_summaries: Mapping[str, Any] | None = None,
    audit_notes: Mapping[str, Any] | None = None,
    hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    author_decision: AuthorDecisionRecord | Mapping[str, Any] | None = None,
    previous_accepted_build: RollbackBuildSpec | Mapping[str, Any] | None = None,
    output_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Build joint E17/I12 ADR 008 evidence package preserving author decision ownership (F07-T08, F07-T09)."""
    eval_a, card_a = _extract_candidate_adr_card(
        cycle_a,
        stand_report=stand_report_a,
        i11_latency_override=i11_latency_a,
        hourly_rate_usd=hourly_rate_usd,
    )
    eval_b: EvalCycleData | None = None
    cards = [card_a]
    if cycle_b is not None:
        eval_b, card_b = _extract_candidate_adr_card(
            cycle_b,
            stand_report=stand_report_b,
            i11_latency_override=i11_latency_b,
            hourly_rate_usd=hourly_rate_usd,
        )
        cards.append(card_b)

    rb_spec: RollbackBuildSpec | None = None
    if isinstance(previous_accepted_build, RollbackBuildSpec):
        rb_spec = previous_accepted_build
    elif isinstance(previous_accepted_build, Mapping):
        rb_spec = RollbackBuildSpec(
            model_tag=str(previous_accepted_build.get("model_tag") or ""),
            runtime_tag_digest=previous_accepted_build.get("runtime_tag_digest"),
            gguf_sha256=str(previous_accepted_build.get("gguf_sha256") or ""),
            modelfile_path=str(previous_accepted_build.get("modelfile_path") or ""),
            modelfile_sha256=str(previous_accepted_build.get("modelfile_sha256") or ""),
            ollama_version=str(previous_accepted_build.get("ollama_version") or ""),
            role_prompt_hashes=dict(previous_accepted_build.get("role_prompt_hashes") or {}),
            run_id=previous_accepted_build.get("run_id"),
        )

    i12_report = evaluate_adr008_decision(
        eval_a,
        eval_b,
        hourly_rate_usd=hourly_rate_usd,
        currency=DEFAULT_GPU_RATE_CURRENCY,
        rate_source=DEFAULT_GPU_RATE_SOURCE,
        previous_accepted_build=rb_spec,
    )
    e18_comp = (
        compare_e18_cycles(
            (eval_a.manifest, eval_a.observations),
            candidate_other=(eval_b.manifest, eval_b.observations),
        )
        if eval_b is not None
        else None
    )

    if isinstance(author_decision, AuthorDecisionRecord):
        dec_dict = author_decision.to_dict()
    elif isinstance(author_decision, Mapping):
        dec_dict = {
            "decision_status": str(author_decision.get("decision_status") or "pending_authors"),
            "chosen_model": author_decision.get("chosen_model"),
            "chosen_run_id": author_decision.get("chosen_run_id"),
            "decision_rationale": author_decision.get("decision_rationale"),
            "decided_by": author_decision.get("decided_by"),
            "decided_at": author_decision.get("decided_at"),
            "rollback_pointers": (
                dict(author_decision["rollback_pointers"])
                if isinstance(author_decision.get("rollback_pointers"), Mapping)
                else (rb_spec.to_dict() if rb_spec is not None else None)
            ),
            "note": str(
                author_decision.get("note")
                or (
                    "Решение зафиксировано авторами."
                    if author_decision.get("decision_status") != "pending_authors"
                    else "Выбор модели и причина принадлежат авторам; решение ещё не зафиксировано."
                )
            ),
        }
    else:
        dec_dict = AuthorDecisionRecord(
            rollback_pointers=rb_spec.to_dict() if rb_spec is not None else None,
        ).to_dict()

    package: dict[str, Any] = {
        "schema_version": "e18-i12-adr008-evidence-v1",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "run_ids": [c["run_id"] for c in cards],
        "candidates": cards,
        "decision_status": dec_dict["decision_status"],
        "chosen_model": dec_dict["chosen_model"],
        "chosen_run_id": dec_dict["chosen_run_id"],
        "decision_rationale": dec_dict["decision_rationale"],
        "author_decision": dec_dict,
        "run_order_sets_accepted_model": False,
        "auto_rollback": False,
        "e18_candidate_comparison": e18_comp,
        "i12_technical_analysis": {
            "decision_status": i12_report.decision_status,
            "recommended_candidate": i12_report.recommended_candidate,
            "recommended_model_tag": i12_report.recommended_model_tag,
            "recommended_run_id": i12_report.recommended_run_id,
            "rationale": i12_report.rationale,
            "tradeoff_rationale": i12_report.tradeoff_rationale,
            "missing_evidence": list(i12_report.missing_evidence),
            "section_82_complications": list(i12_report.section_82_complications),
            "note": "Техническая сводка E17+I12; окончательный выбор модели и причина принадлежат авторам.",
        },
        "i12_baseline_table_markdown": render_baseline_table_markdown(i12_report),
        "i12_adr008_draft_markdown": render_adr008_markdown(i12_report),
    }
    if i11_scenario_summaries is not None:
        package["i11_scenario_summaries"] = dict(i11_scenario_summaries)
    if audit_notes is not None:
        package["audit_and_coverage_notes"] = dict(audit_notes)
    assert_no_secrets(package, path="$.adr008_evidence")

    if output_dir is not None:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        write_sanitized_json(out / "adr008-evidence.json", package)
        (out / "adr008-evidence.md").write_text(
            render_adr008_evidence_markdown(package),
            encoding="utf-8",
        )
    return package


def record_author_decision(
    package_or_path: Path | str | Mapping[str, Any],
    *,
    decision_status: Literal["accepted", "rejected", "rollback"],
    chosen_model: str | None,
    chosen_run_id: str | None,
    rationale: str,
    decided_by: str,
    decided_at: str | None = None,
    rollback_pointers: Mapping[str, Any] | RollbackBuildSpec | None = None,
    write_path: Path | str | None = None,
) -> dict[str, Any]:
    """Record explicit author decision & rollback pointers (previous accepted build, Modelfile, prompts)."""
    if not isinstance(rationale, str) or not rationale.strip():
        raise ValueError("Author decision requires a non-empty rationale.")
    if not isinstance(decided_by, str) or not decided_by.strip():
        raise ValueError("Author decision requires non-empty decided_by.")

    if isinstance(package_or_path, (str, Path)):
        src_path = Path(package_or_path)
        pkg = dict(json.loads(src_path.read_text(encoding="utf-8")))
        target_path = Path(write_path) if write_path is not None else src_path
    else:
        pkg = dict(package_or_path)
        target_path = Path(write_path) if write_path is not None else None

    rb_dict: dict[str, Any] | None
    if isinstance(rollback_pointers, RollbackBuildSpec):
        rb_dict = rollback_pointers.to_dict()
    elif isinstance(rollback_pointers, Mapping):
        rb_dict = dict(rollback_pointers)
    else:
        existing_ad = pkg.get("author_decision") if isinstance(pkg.get("author_decision"), Mapping) else {}
        rb_dict = existing_ad.get("rollback_pointers")

    ts = decided_at or datetime.now(UTC).isoformat()
    rec = AuthorDecisionRecord(
        decision_status=decision_status,
        chosen_model=chosen_model,
        chosen_run_id=chosen_run_id,
        decision_rationale=rationale.strip(),
        decided_by=decided_by.strip(),
        decided_at=ts,
        rollback_pointers=rb_dict,
        note="Решение зафиксировано авторами.",
    ).to_dict()

    pkg["decision_status"] = rec["decision_status"]
    pkg["chosen_model"] = rec["chosen_model"]
    pkg["chosen_run_id"] = rec["chosen_run_id"]
    pkg["decision_rationale"] = rec["decision_rationale"]
    pkg["author_decision"] = rec

    assert_no_secrets(pkg, path="$.adr008_evidence")
    if target_path is not None:
        write_sanitized_json(target_path, pkg)
    return pkg


def render_adr008_evidence_markdown(package: Mapping[str, Any]) -> str:
    """Render Russian Markdown evidence package for authors (ADR 008 / E18+I12)."""
    lines: list[str] = [
        "# Основания выбора модели baseline (E17 + I12 / ADR 008)",
        "",
        f"- **Идентификаторы циклов:** {', '.join(f'`{r}`' for r in (package.get('run_ids') or ()))}",
        f"- **Статус решения авторов:** `{package.get('decision_status')}`",
    ]
    ad = package.get("author_decision") if isinstance(package.get("author_decision"), Mapping) else {}
    if package.get("decision_status") == "pending_authors":
        lines.append("- **Выбор авторов:** *не зафиксирован — выбор и причина принадлежат авторам.*")
    else:
        lines.append(f"- **Выбранная модель:** `{ad.get('chosen_model')}` (цикл `{ad.get('chosen_run_id')}`)")
        lines.append(f"- **Основание авторов:** {ad.get('decision_rationale')}")
        lines.append(f"- **Кем и когда зафиксировано:** {ad.get('decided_by')} ({ad.get('decided_at')})")
    if ad.get("rollback_pointers"):
        rb = ad["rollback_pointers"]
        lines.append(
            f"- **Указатели отката:** сборка `{rb.get('model_tag')}` (digest `{rb.get('runtime_tag_digest')}`), "
            f"Modelfile `{rb.get('modelfile_path')}` (`{rb.get('modelfile_sha256')}`)"
        )
    lines.append("")

    for cand in package.get("candidates") or ():
        if not isinstance(cand, Mapping):
            continue
        lines.append(f"## Кандидат `{cand.get('candidate_id')}` — `{cand.get('model_tag')}` (цикл `{cand.get('run_id')}`)")
        lat = cand.get("latency_i11") if isinstance(cand.get("latency_i11"), Mapping) else {}
        by_path = lat.get("by_session_and_path") if isinstance(lat.get("by_session_and_path"), Mapping) else {}
        mp = by_path.get("minimal_path") if isinstance(by_path.get("minimal_path"), Mapping) else {}
        tp = by_path.get("typical_path") if isinstance(by_path.get("typical_path"), Mapping) else {}
        gpu = cand.get("gpu_cost") if isinstance(cand.get("gpu_cost"), Mapping) else {}
        lines.append(
            f"- **Минимальный путь (4 вызова, цель P95 ≤ 120 с):** "
            f"P50={mp.get('p50_s')} с / P95={mp.get('p95_s')} с (n={mp.get('sample_size')}, метод={lat.get('percentile_method')}, в бюджете={mp.get('within_budget')})"
        )
        lines.append(
            f"- **Типичный путь (5–7 вызовов):** P50={tp.get('p50_s')} с / P95={tp.get('p95_s')} с (n={tp.get('sample_size')})"
        )
        lines.append(
            f"- **GPU-время и стоимость:** статус=`{gpu.get('gpu_time_status')}`, "
            f"GPU={gpu.get('gpu_seconds')} с, стоимость={gpu.get('gpu_cost_usd')} {gpu.get('currency')} "
            f"(тариф {gpu.get('hourly_rate_usd')} {gpu.get('currency')}/ч)"
        )
        if cand.get("limitations"):
            lines.append(f"- **Ограничения:** {', '.join(cand['limitations'])}")
        lines.append("")

    if package.get("audit_and_coverage_notes"):
        notes = package["audit_and_coverage_notes"]
        lines.append("## Раскрытие охвата, ручного аудита и ограничений")
        if isinstance(notes, Mapping):
            for k, v in notes.items():
                if isinstance(v, list):
                    lines.append(f"- **{k}:**")
                    for item in v:
                        lines.append(f"  - {item}")
                elif isinstance(v, Mapping):
                    lines.append(f"- **{k}:** `{json.dumps(v, ensure_ascii=False)}`")
                else:
                    lines.append(f"- **{k}:** {v}")
        lines.append("")

    if package.get("i11_scenario_summaries"):
        lines.append("## Сводка сценариев I11 (`models/inference/stand_reports/i11_live_paths.json`)")
        lines.append("| Кандидат | Сценарий | Повторы | Каноничный путь | P50 (с) | P95 (с) | Бюджет ≤ 120 с | Валидность формата | GPU (с) | Стоимость ($) |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for cid, scen_map in sorted(package["i11_scenario_summaries"].items()):
            if not isinstance(scen_map, Mapping):
                continue
            for pkind in ("minimal", "typical"):
                ps = scen_map.get(pkind)
                if not isinstance(ps, Mapping):
                    continue
                e2e_lat = ps.get("e2e_prompt_to_answer") if isinstance(ps.get("e2e_prompt_to_answer"), Mapping) else {}
                fv = ps.get("format_validity") if isinstance(ps.get("format_validity"), Mapping) else {}
                go = ps.get("gpu_occupancy") if isinstance(ps.get("gpu_occupancy"), Mapping) else {}
                p50 = f"{e2e_lat['p50_s']:.2f}" if _is_finite_number(e2e_lat.get("p50_s")) else "n/a"
                p95 = f"{e2e_lat['p95_s']:.2f}" if _is_finite_number(e2e_lat.get("p95_s")) else "n/a"
                wb = e2e_lat.get("within_budget")
                wb_s = "да" if wb is True else ("нет" if wb is False else "—")
                fv_s = (
                    f"{fv.get('format_valid_numerator')}/{fv.get('denominator')} ({fv.get('format_valid_rate', 0.0) * 100:.1f}%)"
                    if fv.get("denominator")
                    else "n/a"
                )
                gpu_s = f"{go['total_gpu_seconds']:.2f}" if _is_finite_number(go.get("total_gpu_seconds")) else "n/a"
                cost_s = f"{go['total_cost_usd']:.5f}" if _is_finite_number(go.get("total_cost_usd")) else "n/a"
                lines.append(
                    f"| `{cid}` | `{pkind}` | {ps.get('repeat_count')} | "
                    f"{ps.get('canonical_matched_count')}/{ps.get('repeat_count')} | "
                    f"{p50} | {p95} | {wb_s} | {fv_s} | {gpu_s} | {cost_s} |"
                )
        lines.append("")

    comp_outer = package.get("e18_candidate_comparison")
    comp = comp_outer.get("candidate_comparison") if isinstance(comp_outer, Mapping) else None
    if isinstance(comp, Mapping) and isinstance(comp.get("metrics"), Mapping):
        cur_id = comp.get("current_cycle_id") or "cand_a"
        ref_id = comp.get("reference_cycle_id") or "cand_b"
        lines.append(f"## Сопоставимое пересечение E17 (`{cur_id}` vs `{ref_id}`)")
        lines.append(
            f"| Метрика | Цель / порог §3.1 | `{cur_id}` (пересечение) | `{ref_id}` (пересечение) | Δ (п.п.) | Статус |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for mname, mrow in sorted(comp["metrics"].items()):
            if not isinstance(mrow, Mapping):
                continue
            th = PRIMARY_THRESHOLDS.get(mname)
            th_s = f"{th['target'] * 100:.0f}% / {th['absolute_alert'] * 100:.0f}%" if th else "—"
            cf = mrow.get("current_intersection_fraction")
            rf = mrow.get("reference_fraction")
            cf_s = (
                f"{cf.get('numerator')}/{cf.get('denominator')} ({cf['value'] * 100:.1f}%)"
                if isinstance(cf, Mapping) and _is_finite_number(cf.get("value"))
                else "n/a"
            )
            rf_s = (
                f"{rf.get('numerator')}/{rf.get('denominator')} ({rf['value'] * 100:.1f}%)"
                if isinstance(rf, Mapping) and _is_finite_number(rf.get("value"))
                else "n/a"
            )
            dpp = mrow.get("delta_pp")
            dpp_s = f"{dpp:+.2f}" if _is_finite_number(dpp) else "n/a"
            lines.append(f"| `{mname}` | {th_s} | {cf_s} | {rf_s} | {dpp_s} | `{mrow.get('status')}` |")
        lines.append("")

    if package.get("i12_baseline_table_markdown"):
        lines.append(str(package["i12_baseline_table_markdown"]).strip())
        lines.append("")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 4. Release Canary Evaluator & Separate Package-E Self-Check (F07-T10)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class InstallFailureCanaryGateResult:
    """F07-T10 strict ``clean`` vs ``residual`` install-failure gate anchored to Group H inventory."""

    toolkit_inventory_provided: bool
    toolkit_inventory_count: int
    clean_checked: bool
    clean_passed: bool
    cleanliness_proven: bool
    clean_leftover_toolkit_files: tuple[str, ...]
    clean_reasons: tuple[str, ...]
    residual_checked: bool
    residual_diagnostic_verified: bool
    residual_retained_path: str | None
    residual_proves_clean_rollback: Literal[False]
    residual_clears_clean_failure: Literal[False]
    residual_reasons: tuple[str, ...]
    release_blocked: bool
    canary_incomplete: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "clean_leftover_toolkit_files": list(self.clean_leftover_toolkit_files),
            "clean_reasons": list(self.clean_reasons),
            "residual_reasons": list(self.residual_reasons),
        }


def evaluate_install_failure_canary_gate(
    *,
    clean_audit: Mapping[str, Any] | None,
    residual_audit: Mapping[str, Any] | None = None,
    toolkit_inventory: Sequence[str] | None = None,
) -> InstallFailureCanaryGateResult:
    """Evaluate ``clean`` and ``residual`` install-failure outcomes against Group H's 33-path inventory.

    Rules (``F07-T10``):
    - ``clean``: requires an explicit non-empty toolkit file inventory (e.g. ``toolkit_owned_file_inventory()``).
      Without an inventory, ``cleanliness_proven=False`` and ``canary_incomplete=True``.
      With an inventory, ANY leftover toolkit-owned file remaining after rollback sets
      ``release_blocked=True`` and ``cleanliness_proven=False``.
    - ``residual``: checks intentionally retained file + ``failed_residual`` receipt naming that exact
      path + user warning. Proves ONLY diagnostic accuracy (``residual_proves_clean_rollback=False``,
      ``residual_clears_clean_failure=False``).
    """
    inv_list = [str(p) for p in (toolkit_inventory or ()) if isinstance(p, str) and p.strip()]
    inv_set = set(inv_list)
    inv_provided = len(inv_set) > 0

    clean_checked = clean_audit is not None
    clean_passed = False
    cleanliness_proven = False
    clean_leftovers: list[str] = []
    clean_reasons: list[str] = []
    release_blocked = False
    canary_incomplete = False

    if clean_audit is None:
        canary_incomplete = True
        clean_reasons.append("missing_clean_install_failure_audit")
    else:
        # Allow audit payload to carry its own inventory if caller didn't pass toolkit_inventory
        audit_inv = clean_audit.get("toolkit_inventory")
        if not inv_provided and isinstance(audit_inv, Sequence) and not isinstance(audit_inv, (str, bytes)):
            inv_list = [str(p) for p in audit_inv if isinstance(p, str) and p.strip()]
            inv_set = set(inv_list)
            inv_provided = len(inv_set) > 0

        if not inv_provided:
            cleanliness_proven = False
            clean_passed = False
            canary_incomplete = True
            clean_reasons.append("missing_toolkit_inventory_cannot_prove_cleanliness")
        else:
            raw_after = clean_audit.get("after_cleanup_paths")
            if raw_after is None:
                raw_after = clean_audit.get("leftover_paths")
            if raw_after is None:
                cleanliness_proven = False
                clean_passed = False
                canary_incomplete = True
                clean_reasons.append("missing_after_cleanup_paths_snapshot")
            else:
                after_set = {str(p) for p in raw_after if isinstance(p, str) and p.strip()}
                # Match either exact path or any path under a toolkit-owned directory in inventory
                for path in sorted(after_set):
                    if path in inv_set or any(
                        inv_p.startswith(("/etc/stackhand", "/var/lib/stackhand", "/var/log/stackhand"))
                        and (path == inv_p or path.startswith(inv_p.rstrip("/") + "/"))
                        for inv_p in inv_set
                    ):
                        clean_leftovers.append(path)

                new_records = int(clean_audit.get("new_server_records_count", 0))
                if clean_leftovers:
                    release_blocked = True
                    cleanliness_proven = False
                    clean_passed = False
                    clean_reasons.append(
                        f"toolkit_leftover_files_after_clean_rollback:{','.join(clean_leftovers)}"
                    )
                if new_records != 0:
                    release_blocked = True
                    clean_passed = False
                    clean_reasons.append(f"unexpected_server_records_after_failed_install:{new_records}")
                if not clean_leftovers and new_records == 0:
                    cleanliness_proven = True
                    clean_passed = True

    residual_checked = residual_audit is not None
    residual_verified = False
    residual_path: str | None = None
    residual_reasons: list[str] = []

    if residual_audit is not None:
        retained = residual_audit.get("retained_path")
        residual_path = str(retained).strip() if isinstance(retained, str) and retained.strip() else None
        receipt = residual_audit.get("receipt") if isinstance(residual_audit.get("receipt"), Mapping) else {}
        outcome = str(receipt.get("outcome") or "")
        raw_rpaths = receipt.get("residual_paths") or receipt.get("retained_paths") or ()
        if isinstance(raw_rpaths, str):
            receipt_paths = [raw_rpaths]
        elif isinstance(raw_rpaths, Sequence):
            receipt_paths = [str(p) for p in raw_rpaths]
        else:
            receipt_paths = []
        if receipt.get("retained_file") and str(receipt["retained_file"]) not in receipt_paths:
            receipt_paths.append(str(receipt["retained_file"]))
        warning = residual_audit.get("user_warning")
        new_rec_res = int(residual_audit.get("new_server_records_count", 0))

        if not residual_path:
            residual_reasons.append("missing_intentionally_retained_path")
        if outcome != "failed_residual":
            residual_reasons.append(f"expected_failed_residual_receipt_got:{outcome!r}")
        if residual_path and residual_path not in receipt_paths:
            residual_reasons.append(
                f"receipt_missing_exact_retained_path:{residual_path!r} not in {receipt_paths!r}"
            )
        if not isinstance(warning, str) or not warning.strip():
            residual_reasons.append("missing_user_warning_for_residual_files")
        if new_rec_res != 0:
            residual_reasons.append(f"unexpected_server_records_in_residual:{new_rec_res}")
            release_blocked = True

        residual_verified = len(residual_reasons) == 0
        if not residual_verified:
            release_blocked = True

    return InstallFailureCanaryGateResult(
        toolkit_inventory_provided=inv_provided,
        toolkit_inventory_count=len(inv_set),
        clean_checked=clean_checked,
        clean_passed=clean_passed,
        cleanliness_proven=cleanliness_proven,
        clean_leftover_toolkit_files=tuple(sorted(set(clean_leftovers))),
        clean_reasons=tuple(clean_reasons),
        residual_checked=residual_checked,
        residual_diagnostic_verified=residual_verified,
        residual_retained_path=residual_path,
        residual_proves_clean_rollback=False,
        residual_clears_clean_failure=False,
        residual_reasons=tuple(residual_reasons),
        release_blocked=release_blocked,
        canary_incomplete=canary_incomplete,
    )


def run_package_e_regression_self_check(
    run_dir: Path | str,
    *,
    tests_dir: Path | str = Path("tests"),
) -> dict[str, Any]:
    """Run Package-E regression self-check strictly separated from candidate quality shares (F07-T10)."""
    root = Path(run_dir)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))

    # 1. Selection & dataset tree integrity
    tree_rep = verify_eval_tree(tests_dir)
    denom = compute_denominators(tests_dir, available_handles=IMPLEMENTED_HANDLES.keys())
    selection_ok = bool(tree_rep.ok and denom.total_active_leaves > 0)

    # 2. Manifest version binding & single-digest series integrity
    man_val = validate_reproducible_manifest(manifest)
    digest_val = check_single_digest_series_integrity(root)
    version_binding_ok = bool(man_val.ok and digest_val.valid)

    # 3. Share & signal reproducibility (double recomputation byte parity)
    sum1 = recompute_e18_summary(root, write=False)
    sum2 = recompute_e18_summary(root, write=False)
    reproducible_ok = (
        json.dumps(sum1.get("primary_metrics"), sort_keys=True, ensure_ascii=False)
        == json.dumps(sum2.get("primary_metrics"), sort_keys=True, ensure_ascii=False)
        and json.dumps(sum1.get("format_metrics"), sort_keys=True, ensure_ascii=False)
        == json.dumps(sum2.get("format_metrics"), sort_keys=True, ensure_ascii=False)
        and json.dumps(sum1.get("signals"), sort_keys=True, ensure_ascii=False)
        == json.dumps(sum2.get("signals"), sort_keys=True, ensure_ascii=False)
    )

    all_ok = selection_ok and version_binding_ok and reproducible_ok
    return {
        "separate_from_candidate_quality": True,
        "all_checks_passed": all_ok,
        "selection_verified": {
            "ok": selection_ok,
            "tree_ok": tree_rep.ok,
            "active_leaves": denom.total_active_leaves,
            "active_variants": denom.total_active_variants,
        },
        "version_binding_verified": {
            "ok": version_binding_ok,
            "manifest_ok": man_val.ok,
            "manifest_missing_fields": list(man_val.missing_fields),
            "manifest_errors": list(man_val.errors),
            "single_digest_ok": digest_val.valid,
            "digest_violations": list(digest_val.violations),
        },
        "share_and_signal_reproducibility": {
            "ok": reproducible_ok,
        },
        "note": (
            "Результаты регрессионной самопроверки пакета E показаны отдельно от долей качества "
            "кандидата: низкая доля качества при верном измерении сама по себе не означает дефект пакета E."
        ),
    }


def _normalize_prompt_hashes_map(raw: Any) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        if v is None:
            continue
        nk = "local_agent" if str(k) == "local" else str(k)
        out[nk] = str(v)
    return out


def evaluate_holdout_split_gate(
    primary_manifest: Mapping[str, Any],
    holdout_run_dir: Path | str | None,
) -> dict[str, Any]:
    """Validate optional companion closed-holdout run directory for release gating (E-F20).

    - ``holdout_run_dir is None`` -> ``status="partial"`` (honest absent holdout run, non-blocking for legacy calls).
    - Contaminated / missing ``holdout_contamination_report`` -> ``status="contaminated"``, ``release_blocked=True``.
    - Model digest / build identity / role prompt hash mismatch vs primary -> ``status="revision_mismatch"``,
      ``canary_incomplete=True``, ``auto_rollback=False``.
    - Incomplete coverage / pending judge / plan-vs-fact conflict / digest violation -> ``status="partial"``,
      ``canary_incomplete=True``.
    - All checks passing -> ``status="complete"``.
    """
    if holdout_run_dir is None:
        return {
            "status": "partial",
            "provided": False,
            "holdout_run_id": None,
            "release_blocked": False,
            "canary_incomplete": False,
            "auto_rollback": False,
            "reasons": ["holdout_run_not_provided"],
        }

    hroot = Path(holdout_run_dir)
    mpath = hroot / "manifest.json"
    if not mpath.is_file():
        return {
            "status": "partial",
            "provided": True,
            "holdout_run_id": hroot.name,
            "release_blocked": False,
            "canary_incomplete": True,
            "auto_rollback": False,
            "reasons": ["holdout_manifest_missing"],
        }

    h_manifest = json.loads(mpath.read_text(encoding="utf-8"))
    h_run_id = str(h_manifest.get("run_id") or hroot.name)
    h_split = str(h_manifest.get("split") or h_manifest.get("dataset_split") or "")
    h_ds_split = str(h_manifest.get("dataset_split") or h_manifest.get("split") or "")

    # 1. Fail-closed contamination gate (highest severity -> blocks release!)
    contam = h_manifest.get("holdout_contamination_report")
    if not isinstance(contam, Mapping) or contam.get("ok") is not True:
        creasons = (
            [str(r) for r in (contam.get("reasons") or ())]
            if isinstance(contam, Mapping)
            else ["missing_holdout_contamination_report"]
        )
        return {
            "status": "contaminated",
            "provided": True,
            "holdout_run_id": h_run_id,
            "release_blocked": True,
            "canary_incomplete": False,
            "auto_rollback": False,
            "reasons": [f"holdout_contaminated:{';'.join(creasons) or 'not_ok'}"],
        }

    if h_split != "closed_holdout" or h_ds_split != "closed_holdout":
        return {
            "status": "partial",
            "provided": True,
            "holdout_run_id": h_run_id,
            "release_blocked": False,
            "canary_incomplete": True,
            "auto_rollback": False,
            "reasons": [f"holdout_manifest_split_mismatch:split={h_split!r},dataset_split={h_ds_split!r}"],
        }

    # 2. Build identity / revision / model digest / prompt hash parity vs primary run
    p_model = primary_manifest.get("model") if isinstance(primary_manifest.get("model"), Mapping) else {}
    h_model = h_manifest.get("model") if isinstance(h_manifest.get("model"), Mapping) else {}
    rev_mismatches: list[str] = []
    for key in ("model_tag", "runtime_tag_digest", "gguf_sha256", "modelfile_sha256"):
        pv = p_model.get(key)
        hv = h_model.get(key)
        if (pv is not None or hv is not None) and pv != hv:
            rev_mismatches.append(f"model.{key}:{pv!r}!={hv!r}")

    p_prompts = _normalize_prompt_hashes_map(primary_manifest.get("role_prompt_hashes"))
    h_prompts = _normalize_prompt_hashes_map(h_manifest.get("role_prompt_hashes"))
    if p_prompts and h_prompts:
        for role in sorted(set(p_prompts.keys()) | set(h_prompts.keys())):
            if p_prompts.get(role) != h_prompts.get(role):
                rev_mismatches.append(
                    f"role_prompt_hashes.{role}:{p_prompts.get(role)!r}!={h_prompts.get(role)!r}"
                )

    if rev_mismatches:
        return {
            "status": "revision_mismatch",
            "provided": True,
            "holdout_run_id": h_run_id,
            "release_blocked": False,
            "canary_incomplete": True,
            "auto_rollback": False,
            "reasons": [f"holdout_revision_mismatch:{';'.join(rev_mismatches)}"],
        }

    # 3. Coverage, pending judge, plan-vs-fact & single-digest integrity
    h_summary = recompute_e18_summary(hroot, write=False)
    h_digest = check_single_digest_series_integrity(hroot)
    partial_reasons: list[str] = []

    if h_summary.get("coverage_status") != "complete":
        partial_reasons.append(f"holdout_coverage_not_complete:{h_summary.get('coverage_status')}")

    h_cov = h_summary.get("coverage") if isinstance(h_summary.get("coverage"), Mapping) else {}
    pending_j = int(h_cov.get("pending_judge_units") or 0)
    if pending_j > 0:
        partial_reasons.append(f"holdout_pending_judge_units:{pending_j}")

    # Also verify no pending_judge observations remain in observations.jsonl directly
    h_obs_path = hroot / "observations.jsonl"
    if h_obs_path.is_file():
        obs_pending = 0
        for line in h_obs_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if isinstance(rec, Mapping) and rec.get("judge_status") == "pending_judge":
                obs_pending += 1
        if obs_pending > 0:
            partial_reasons.append(f"holdout_observations_pending_judge:{obs_pending}")

    pvf = h_summary.get("plan_vs_fact") if isinstance(h_summary.get("plan_vs_fact"), Mapping) else {}
    if pvf.get("conflicts"):
        partial_reasons.append(f"holdout_plan_vs_fact_conflicts:{len(pvf['conflicts'])}")
    if pvf.get("mismatched_keys"):
        partial_reasons.append(f"holdout_plan_vs_fact_mismatched_keys:{len(pvf['mismatched_keys'])}")
    if pvf.get("invalid_plan_rows") or pvf.get("invalid_fact_rows"):
        partial_reasons.append("holdout_plan_vs_fact_invalid_rows")
    if not h_digest.valid:
        partial_reasons.append(f"holdout_series_digest_invalid:{';'.join(h_digest.violations)}")

    if partial_reasons:
        return {
            "status": "partial",
            "provided": True,
            "holdout_run_id": h_run_id,
            "release_blocked": False,
            "canary_incomplete": True,
            "auto_rollback": False,
            "reasons": sorted(set(partial_reasons)),
            "coverage_status": h_summary.get("coverage_status"),
            "series_digest_valid": h_digest.valid,
        }

    return {
        "status": "complete",
        "provided": True,
        "holdout_run_id": h_run_id,
        "release_blocked": False,
        "canary_incomplete": False,
        "auto_rollback": False,
        "reasons": [],
        "coverage_status": h_summary.get("coverage_status"),
        "planned_units_total": h_cov.get("planned_units_total"),
        "scheduled_completed_units": h_cov.get("scheduled_completed_units"),
        "series_digest_valid": True,
        "holdout_registry_version": h_manifest.get("holdout_registry_version"),
    }


def evaluate_release_canary(
    canary_run_dir: Path | str,
    *,
    tests_dir: Path | str = Path("tests"),
    clean_install_audit: Mapping[str, Any] | None = None,
    residual_install_audit: Mapping[str, Any] | None = None,
    toolkit_inventory: Sequence[str] | None = None,
    use_default_group_h_inventory: bool = False,
    previous_accepted_dir: Path | str | None = None,
    baseline_dir: Path | str | None = None,
    holdout_run_dir: Path | str | None = None,
    write_summary: bool = True,
    require_all_mandatory_system: bool | None = None,
    require_all_r1_reviewed: bool | None = None,
    o06_strict: bool = False,
) -> dict[str, Any]:
    """Evaluate dedicated release canary run (eval set + mandatory system + clean/residual + spot-check + Package E).

    Enforces ``O-06`` 06.3 / ``O-06-T08`` / ``O-07-T09``:
    - Independently cross-checks ``list_system_variants(tests_dir)`` against the CURRENT run
      directory's system outcomes (rejecting borrowed evidence from other ``run_id``s!).
    - Missing even 1 mandatory ``system`` variant (enforced automatically for ``3-2-1`` / ``o06_strict``
      or when ``require_all_mandatory_system=True``) marks ``canary_incomplete=True`` and
      ``coverage_status="partial"``.
    - Failing even 1 ``system`` variant sets ``release_blocked=True`` regardless of model quality shares.
    - Never requires an extra ``5x`` cycle when full ``3-2-1`` and release gates pass (RD-008).
    """
    root = Path(canary_run_dir)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    current_run_id = str(manifest.get("run_id") or root.name)
    is_321_schedule = manifest.get("repeat_schedule") == "3-2-1"

    base_summary = recompute_e18_summary(root, write=False)
    spot_audit = audit_first_pass_manual_verification(root, is_canary=True)
    pkg_e_check = run_package_e_regression_self_check(root, tests_dir=tests_dir)

    eff_inventory: Sequence[str] | None = toolkit_inventory
    if eff_inventory is None and use_default_group_h_inventory:
        eff_inventory = toolkit_owned_file_inventory()

    install_gate = evaluate_install_failure_canary_gate(
        clean_audit=clean_install_audit,
        residual_audit=residual_install_audit,
        toolkit_inventory=eff_inventory,
    )

    blocking_reasons: list[str] = []
    incomplete_reasons: list[str] = []

    # Reject borrowed install-audit evidence carrying a foreign run_id
    for audit_label, audit_doc in (
        ("clean_install_audit", clean_install_audit),
        ("residual_install_audit", residual_install_audit),
    ):
        if isinstance(audit_doc, Mapping):
            a_rid = audit_doc.get("run_id") or audit_doc.get("source_run_id")
            if isinstance(a_rid, str) and a_rid.strip() and a_rid.strip() != current_run_id:
                incomplete_reasons.append(
                    f"borrowed_{audit_label}_run_id_mismatch:expected={current_run_id},got={a_rid.strip()}"
                )

    # Independently check list_system_variants(tests_dir) against CURRENT run's system outcomes!
    expected_sys_specs = list_system_variants(tests_dir)
    expected_sys_pairs: set[tuple[str, str]] = {(sp.test_id, sp.variant) for sp in expected_sys_specs}

    obs_path = root / "observations.jsonl"
    observed_sys_status: dict[tuple[str, str], str] = {}
    borrowed_sys_mismatches: list[dict[str, Any]] = []
    if obs_path.is_file():
        for line in obs_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if not isinstance(rec, Mapping):
                continue
            so = rec.get("system_outcome")
            if not isinstance(so, Mapping):
                continue
            s_tid = str(so.get("test_id") or rec.get("test_id") or "")
            s_var = str(so.get("variant") or rec.get("variant") or "default")
            s_details = so.get("details") if isinstance(so.get("details"), Mapping) else {}
            ev_rid = (
                rec.get("source_run_id")
                or rec.get("run_id")
                or so.get("source_run_id")
                or so.get("run_id")
                or s_details.get("source_run_id")
                or s_details.get("run_id")
            )
            if isinstance(ev_rid, str) and ev_rid.strip() and ev_rid.strip() != current_run_id:
                borrowed_sys_mismatches.append(
                    {
                        "test_id": s_tid,
                        "variant": s_var,
                        "expected_run_id": current_run_id,
                        "observed_run_id": ev_rid.strip(),
                    }
                )
                continue
            observed_sys_status[(s_tid, s_var)] = str(so.get("status") or "incomplete")

    missing_sys_pairs = sorted(expected_sys_pairs - set(observed_sys_status.keys()))
    failed_sys_pairs = sorted(k for k, st in observed_sys_status.items() if st == "fail")
    incomplete_sys_pairs = sorted(k for k, st in observed_sys_status.items() if st != "pass" and st != "fail")

    system_coverage: dict[str, Any] = {
        "run_id": current_run_id,
        "expected_mandatory_total": len(expected_sys_pairs),
        "observed_in_current_run": len(observed_sys_status),
        "matched_mandatory_count": len(expected_sys_pairs & set(observed_sys_status.keys())),
        "passed_count": sum(1 for st in observed_sys_status.values() if st == "pass"),
        "failed_count": len(failed_sys_pairs),
        "incomplete_count": len(incomplete_sys_pairs),
        "missing_mandatory_count": len(missing_sys_pairs),
        "missing_mandatory_variants": [f"{t}[{v}]" for t, v in missing_sys_pairs],
        "failed_variants": [f"{t}[{v}]" for t, v in failed_sys_pairs],
        "incomplete_variants": [f"{t}[{v}]" for t, v in incomplete_sys_pairs],
        "borrowed_run_id_mismatches": borrowed_sys_mismatches,
        "all_mandatory_present": len(missing_sys_pairs) == 0 and len(borrowed_sys_mismatches) == 0,
        "all_mandatory_passed": (
            len(missing_sys_pairs) == 0
            and len(failed_sys_pairs) == 0
            and len(incomplete_sys_pairs) == 0
            and len(borrowed_sys_mismatches) == 0
            and len(expected_sys_pairs) > 0
        ),
    }

    eff_require_all_system = (
        bool(require_all_mandatory_system)
        if require_all_mandatory_system is not None
        else bool(o06_strict or is_321_schedule)
    )
    eff_require_r1_reviewed = (
        bool(require_all_r1_reviewed) if require_all_r1_reviewed is not None else bool(o06_strict)
    )

    sys_sec = base_summary.get("system") if isinstance(base_summary.get("system"), Mapping) else {}
    if bool(sys_sec.get("release_blocked", False)) or int(sys_sec.get("failed", 0)) > 0 or failed_sys_pairs:
        blocking_reasons.append(f"system_test_failure:failed={max(int(sys_sec.get('failed', 0)), len(failed_sys_pairs))}")
    if bool(sys_sec.get("release_incomplete", False)) or int(sys_sec.get("incomplete", 0)) > 0 or incomplete_sys_pairs:
        incomplete_reasons.append(
            f"system_test_incomplete:incomplete={max(int(sys_sec.get('incomplete', 0)), len(incomplete_sys_pairs))}"
        )
    if borrowed_sys_mismatches:
        incomplete_reasons.append(
            f"borrowed_system_evidence_run_id_mismatch:count={len(borrowed_sys_mismatches)}"
        )
    if int(sys_sec.get("total", 0)) == 0 or len(observed_sys_status) == 0:
        incomplete_reasons.append("missing_mandatory_system_tests")
    elif eff_require_all_system and missing_sys_pairs:
        incomplete_reasons.append(
            f"missing_mandatory_system_variants:missing={len(missing_sys_pairs)}/{len(expected_sys_pairs)}"
        )

    if install_gate.release_blocked:
        blocking_reasons.extend(install_gate.clean_reasons)
        blocking_reasons.extend(install_gate.residual_reasons)
    if install_gate.canary_incomplete:
        incomplete_reasons.extend(install_gate.clean_reasons)

    if spot_audit["expected_repeat1_verdicts"] > 0 and not spot_audit["coverage_complete"]:
        incomplete_reasons.append(
            f"first_pass_manual_verification_incomplete:missing={len(spot_audit['missing_verdict_ids'])}"
        )
    if spot_audit.get("duplicate_review_keys"):
        incomplete_reasons.append(
            f"first_pass_manual_verification_duplicate_reviews:count={len(spot_audit['duplicate_review_keys'])}"
        )
    if eff_require_r1_reviewed and spot_audit["expected_count"] > 0 and not spot_audit["all_reviewed"]:
        incomplete_reasons.append(
            f"first_pass_manual_verification_unreviewed:verified={spot_audit['unique_verified_count']}/{spot_audit['expected_count']}"
        )

    if (o06_strict or is_321_schedule) and base_summary.get("coverage_status") != "complete":
        incomplete_reasons.append(f"schedule_coverage_partial:{base_summary.get('coverage_status')}")

    if not pkg_e_check["all_checks_passed"]:
        incomplete_reasons.append("package_e_regression_self_check_failed")

    holdout_gate = evaluate_holdout_split_gate(manifest, holdout_run_dir)
    closed_split_status: ClosedSplitStatus = holdout_gate["status"]
    if holdout_gate.get("release_blocked"):
        blocking_reasons.extend(holdout_gate.get("reasons") or ())
    if holdout_gate.get("canary_incomplete"):
        incomplete_reasons.extend(holdout_gate.get("reasons") or ())

    comparison: dict[str, Any] | None = None
    if previous_accepted_dir is not None or baseline_dir is not None:
        comparison = compare_e18_cycles(
            root,
            previous_accepted=previous_accepted_dir,
            baseline=baseline_dir,
        )

    release_blocked = len(blocking_reasons) > 0
    canary_incomplete = len(incomplete_reasons) > 0
    if release_blocked:
        canary_status: CanaryStatus = "release_blocked"
    elif canary_incomplete:
        canary_status = "incomplete"
    else:
        canary_status = "ready_for_author_release_decision"

    canary_summary = dict(base_summary)
    canary_summary["is_canary"] = True
    canary_summary["canary_status"] = canary_status
    canary_summary["release_blocked"] = release_blocked
    canary_summary["canary_incomplete"] = canary_incomplete
    canary_summary["blocking_reasons"] = sorted(set(blocking_reasons))
    canary_summary["incomplete_reasons"] = sorted(set(incomplete_reasons))
    canary_summary["system_coverage"] = system_coverage
    canary_summary["install_failure_gate"] = install_gate.to_dict()
    canary_summary["first_pass_manual_verification"] = spot_audit
    canary_summary["package_e_regression_self_check"] = pkg_e_check
    canary_summary["reference_comparison"] = comparison
    canary_summary["closed_split_status"] = closed_split_status
    canary_summary["holdout_verification"] = holdout_gate
    if isinstance(canary_summary.get("completeness_axes"), Mapping):
        axes_with_holdout = dict(canary_summary["completeness_axes"])
        axes_with_holdout["closed_split_status"] = closed_split_status
        canary_summary["completeness_axes"] = axes_with_holdout
    canary_summary["extra_5x_cycle_required"] = False
    canary_summary["auto_rollback"] = False

    # Missing mandatory system variants or borrowed evidence also force coverage_status="partial"!
    if (eff_require_all_system and missing_sys_pairs) or borrowed_sys_mismatches:
        canary_summary["coverage_status"] = "partial"
        if isinstance(canary_summary.get("coverage"), Mapping):
            cov_copy = dict(canary_summary["coverage"])
            cov_copy["coverage_status"] = "partial"
            canary_summary["coverage"] = cov_copy
        if isinstance(canary_summary.get("completeness_axes"), Mapping):
            axes_copy = dict(canary_summary["completeness_axes"])
            axes_copy["coverage_status"] = "partial"
            canary_summary["completeness_axes"] = axes_copy

    assert_no_secrets(canary_summary, path="$.canary_summary")
    if write_summary:
        write_sanitized_json(root / "summary.json", canary_summary)
    return canary_summary


def render_canary_report_markdown(canary_summary: Mapping[str, Any]) -> str:
    """Render Russian Markdown release canary report strictly separating Package E & system gates."""
    sys_sec = canary_summary.get("system") if isinstance(canary_summary.get("system"), Mapping) else {}
    ig = canary_summary.get("install_failure_gate") if isinstance(canary_summary.get("install_failure_gate"), Mapping) else {}
    pkg_e = (
        canary_summary.get("package_e_regression_self_check")
        if isinstance(canary_summary.get("package_e_regression_self_check"), Mapping)
        else {}
    )
    cand_ref = (
        canary_summary.get("candidate_baseline_reference")
        if isinstance(canary_summary.get("candidate_baseline_reference"), Mapping)
        else {}
    )
    lines: list[str] = [
        f"# Release Canary — `{canary_summary.get('run_id')}`",
        "",
        f"- **Статус canary:** `{canary_summary.get('canary_status')}`",
        f"- **Релиз заблокирован (`release_blocked`):** `{canary_summary.get('release_blocked')}`",
        f"- **Незавершённость canary (`canary_incomplete`):** `{canary_summary.get('canary_incomplete')}`",
        f"- **Статус закрытого holdout-среза (`closed_split_status`):** `{canary_summary.get('closed_split_status', 'partial')}`",
        f"- **Статус выбора модели ADR 008:** `{canary_summary.get('decision_status', 'pending_authors')}`",
        f"- **Автоматический откат (`auto_rollback`):** `{canary_summary.get('auto_rollback', False)}`",
        "",
        "## 1. Системный набор (`system`, E11)",
        (
            f"- **Итого:** {sys_sec.get('passed', 0)}/{sys_sec.get('total', 0)} passed, "
            f"failed={sys_sec.get('failed', 0)}, incomplete={sys_sec.get('incomplete', 0)}"
        ),
        f"- **Блокировка выпуска по `system`:** `{sys_sec.get('release_blocked', False)}`",
        "",
        "## 2. Ворота сбоя установки (`clean` vs `residual`, Group H `toolkit_owned_file_inventory`)",
        f"- **Опись Group H:** предоставлена=`{ig.get('toolkit_inventory_provided')}`, канонических путей=`{ig.get('toolkit_inventory_count')}`",
        (
            f"- **Вариант `clean`:** проверен=`{ig.get('clean_checked')}`, пройден=`{ig.get('clean_passed')}`, "
            f"чистота доказана=`{ig.get('cleanliness_proven')}`, остатки=`{ig.get('clean_leftover_toolkit_files')}`"
        ),
        (
            f"- **Вариант `residual`:** проверен=`{ig.get('residual_checked')}`, диагностика подтверждена=`{ig.get('residual_diagnostic_verified')}`, "
            f"удержанный путь=`{ig.get('residual_retained_path')}`, "
            f"доказывает чистый откат=`{ig.get('residual_proves_clean_rollback')}`, "
            f"снимает провал clean=`{ig.get('residual_clears_clean_failure')}`"
        ),
        "",
        "## 3. Регрессионная самопроверка пакета E (отдельно от долей качества кандидата)",
        f"- **Отделена от качества кандидатов:** `{pkg_e.get('separate_from_candidate_quality')}`",
        f"- **Все проверки пакета E пройдены:** `{pkg_e.get('all_checks_passed')}`",
        f"- **Отбор датасета (E15):** `{pkg_e.get('selection_verified')}`",
        f"- **Привязка версий и целостность digest:** `{pkg_e.get('version_binding_verified')}`",
        f"- **Воспроизводимость долей и сигналов:** `{pkg_e.get('share_and_signal_reproducibility')}`",
        f"- **Примечание:** {pkg_e.get('note', '')}",
        "",
    ]
    if cand_ref:
        lines.append("## 4. Связь с циклами baseline E17 и ручной сверкой первого прохода")
        for k, v in cand_ref.items():
            if isinstance(v, (dict, list)):
                lines.append(f"- **{k}:** `{json.dumps(v, ensure_ascii=False)}`")
            else:
                lines.append(f"- **{k}:** {v}")
        lines.append("")
    if canary_summary.get("blocking_reasons"):
        lines.append(f"- **Причины блокировки:** {', '.join(canary_summary['blocking_reasons'])}")
    if canary_summary.get("incomplete_reasons"):
        lines.append(f"- **Причины незавершённости:** {', '.join(canary_summary['incomplete_reasons'])}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 5. KT-4 Per-Role Actual Input Lengths & Token Budgets (F07-T11)
# ---------------------------------------------------------------------------


def extract_kt4_role_budgets(
    sources: Sequence[Path | str | Mapping[str, Any]],
    *,
    output_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Extract per-role actual prompt lengths & output/thinking token budgets linked to run/source/call.

    Strictly requires ZERO pilot data (``pilot_data_required=False``).
    """
    measurements: list[dict[str, Any]] = []
    source_manifests: list[dict[str, Any]] = []

    def _process_events(
        *,
        run_id: str,
        source_label: str,
        num_ctx: int | None,
        num_predict: int | None,
        records: Sequence[Mapping[str, Any]],
    ) -> None:
        max_input_budget = (
            (num_ctx - num_predict)
            if (_is_non_neg_int(num_ctx) and _is_non_neg_int(num_predict) and num_ctx > num_predict)
            else None
        )
        seen_keys: set[tuple[str, str, str, int, str]] = set()
        for rec in records:
            tid = rec.get("test_id")
            var = rec.get("variant")
            rep = rec.get("repeat")
            rec_sid = rec.get("session_id")
            raw_evs = rec.get("new_events")
            if raw_evs is None:
                raw_evs = rec.get("events")
            if raw_evs is None and rec.get("kind") in ("model.finished", "model.preflight"):
                raw_evs = [rec]

            for ev in raw_evs or ():
                if not isinstance(ev, Mapping):
                    continue
                if ev.get("is_fixture"):
                    continue
                kind = str(ev.get("kind") or "")
                if kind not in ("model.finished", "model.preflight"):
                    continue
                payload = ev.get("payload") if isinstance(ev.get("payload"), Mapping) else {}
                if kind == "model.preflight" and payload.get("sent") is not False:
                    continue

                role = _normalize_kt4_role(ev.get("role") or payload.get("role"))
                if role is None:
                    continue

                scope_kind = str(ev.get("scope_kind") or "session")
                scope_id = str(ev.get("scope_id") or ev.get("session_id") or rec_sid or "default")
                mc_id = str(ev.get("model_call_id") or ev.get("event_id") or "unknown")
                att_no = int(ev["attempt_no"]) if _is_non_neg_int(ev.get("attempt_no")) else (0 if kind == "model.preflight" else 1)
                dedup_k = (run_id, scope_kind, scope_id, att_no, f"{kind}:{mc_id}")
                if dedup_k in seen_keys:
                    continue
                seen_keys.add(dedup_k)

                in_tok_raw = payload.get("prompt_eval_count")
                if not _is_non_neg_int(in_tok_raw):
                    in_tok_raw = payload.get("input_tokens")
                input_tokens = int(in_tok_raw) if _is_non_neg_int(in_tok_raw) else None

                in_chars_raw = payload.get("input_length")
                input_chars = int(in_chars_raw) if _is_non_neg_int(in_chars_raw) else None

                out_tok_raw = payload.get("eval_count")
                if not _is_non_neg_int(out_tok_raw):
                    out_tok_raw = payload.get("output_tokens")
                output_tokens = int(out_tok_raw) if _is_non_neg_int(out_tok_raw) else None

                # Record thinking character count only (NEVER copy raw thinking text into KT-4 report!)
                thinking_raw = payload.get("thinking")
                thinking_chars = len(thinking_raw) if isinstance(thinking_raw, str) else None
                thinking_tok_raw = payload.get("thinking_tokens")
                thinking_tokens = int(thinking_tok_raw) if _is_non_neg_int(thinking_tok_raw) else None

                sent = kind != "model.preflight"
                status = str(payload.get("status") or ("not_sent" if not sent else "unknown"))
                gap_reasons: list[str] = []
                if not sent:
                    gap_reasons.append(f"preflight_not_sent:{payload.get('reason') or 'unknown'}")
                else:
                    if status != "ok":
                        gap_reasons.append(f"non_ok_attempt:{status}")
                    if input_tokens is None:
                        gap_reasons.append("missing_input_tokens")
                    if output_tokens is None:
                        gap_reasons.append("missing_output_tokens")

                measurements.append(
                    {
                        "run_id": run_id,
                        "source": source_label,
                        "scope_kind": scope_kind,
                        "scope_id": scope_id,
                        "session_id": scope_id if scope_kind == "session" else rec_sid,
                        "event_id": str(ev.get("event_id") or ""),
                        "model_call_id": mc_id,
                        "attempt_no": att_no,
                        "role": role,
                        "test_id": tid,
                        "variant": var,
                        "repeat": rep,
                        "sent": sent,
                        "status": status,
                        "input_tokens": input_tokens,
                        "input_tokens_unit": "tokens",
                        "input_length_chars": input_chars,
                        "input_length_chars_unit": "chars",
                        "output_tokens": output_tokens,
                        "output_tokens_unit": "tokens",
                        "thinking_tokens": thinking_tokens,
                        "thinking_chars": thinking_chars,
                        "configured_num_ctx": num_ctx,
                        "configured_num_predict": num_predict,
                        "configured_max_input_tokens": max_input_budget,
                        "input_budget_utilization_pct": (
                            round(100.0 * input_tokens / max_input_budget, 2)
                            if (input_tokens is not None and max_input_budget)
                            else None
                        ),
                        "output_budget_utilization_pct": (
                            round(100.0 * output_tokens / num_predict, 2)
                            if (output_tokens is not None and num_predict)
                            else None
                        ),
                        "gap_reasons": gap_reasons,
                    }
                )

    for src in sources:
        if isinstance(src, Mapping):
            rid = str(src.get("run_id") or "in-memory")
            slabel = str(src.get("source") or f"in-memory:{rid}")
            man = src.get("manifest") if isinstance(src.get("manifest"), Mapping) else {}
            params = (man.get("model") or {}).get("parameters") if isinstance(man.get("model"), Mapping) else {}
            n_ctx = int(params["num_ctx"]) if isinstance(params, Mapping) and _is_non_neg_int(params.get("num_ctx")) else 65536
            n_pred = int(params["num_predict"]) if isinstance(params, Mapping) and _is_non_neg_int(params.get("num_predict")) else 8192
            recs = list(src.get("observations") or src.get("events") or ())
            source_manifests.append({"run_id": rid, "source": slabel, "num_ctx": n_ctx, "num_predict": n_pred})
            _process_events(run_id=rid, source_label=slabel, num_ctx=n_ctx, num_predict=n_pred, records=recs)
            continue

        p = Path(src)
        if p.is_dir():
            man_path = p / "manifest.json"
            obs_path = p / "observations.jsonl"
            man = json.loads(man_path.read_text(encoding="utf-8")) if man_path.is_file() else {}
            rid = str(man.get("run_id") or p.name)
            params = (man.get("model") or {}).get("parameters") if isinstance(man.get("model"), Mapping) else {}
            n_ctx = int(params["num_ctx"]) if isinstance(params, Mapping) and _is_non_neg_int(params.get("num_ctx")) else 65536
            n_pred = int(params["num_predict"]) if isinstance(params, Mapping) and _is_non_neg_int(params.get("num_predict")) else 8192
            recs = []
            if obs_path.is_file():
                for line in obs_path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        recs.append(json.loads(line))
            source_manifests.append({"run_id": rid, "source": str(obs_path), "num_ctx": n_ctx, "num_predict": n_pred})
            _process_events(run_id=rid, source_label=str(obs_path), num_ctx=n_ctx, num_predict=n_pred, records=recs)
        elif p.is_file():
            rid = p.parent.name
            recs = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
            source_manifests.append({"run_id": rid, "source": str(p), "num_ctx": 65536, "num_predict": 8192})
            _process_events(run_id=rid, source_label=str(p), num_ctx=65536, num_predict=8192, records=recs)

    def _stats_for(vals: list[int]) -> dict[str, Any]:
        if not vals:
            return {"count": 0, "min": None, "p50": None, "p95": None, "max": None, "unit": "tokens"}
        ordered = sorted(float(v) for v in vals)
        return {
            "count": len(vals),
            "min": int(ordered[0]),
            "p50": compute_percentile(ordered, 0.50),
            "p95": compute_percentile(ordered, 0.95),
            "max": int(ordered[-1]),
            "unit": "tokens",
        }

    by_role: dict[str, dict[str, Any]] = {}
    for role in CANONICAL_KT4_ROLES:
        rmeas = [m for m in measurements if m["role"] == role]
        in_vals = [int(m["input_tokens"]) for m in rmeas if m["input_tokens"] is not None]
        out_vals = [int(m["output_tokens"]) for m in rmeas if m["output_tokens"] is not None]
        gap_counts: dict[str, int] = defaultdict(int)
        for m in rmeas:
            for gr in m["gap_reasons"]:
                gap_counts[gr] += 1
        if not rmeas:
            gap_counts["no_observations_for_role"] = 1

        by_role[role] = {
            "role": role,
            "total_calls": len(rmeas),
            "sent_calls": sum(1 for m in rmeas if m["sent"]),
            "preflight_not_sent_calls": sum(1 for m in rmeas if not m["sent"]),
            "input_tokens_coverage": {
                "covered": len(in_vals),
                "total": len(rmeas),
                "label": f"{len(in_vals)}/{len(rmeas)}",
            },
            "output_tokens_coverage": {
                "covered": len(out_vals),
                "total": len(rmeas),
                "label": f"{len(out_vals)}/{len(rmeas)}",
            },
            "input_tokens_stats": _stats_for(in_vals),
            "output_tokens_stats": _stats_for(out_vals),
            "gap_reasons": dict(sorted(gap_counts.items())),
        }

    report: dict[str, Any] = {
        "schema_version": "kt4-role-budgets-v1",
        "pilot_data_required": False,
        "units": {
            "token_counts": "tokens",
            "text_lengths": "chars",
            "percentile_method": "linear_interpolation",
        },
        "sources": source_manifests,
        "total_measurements": len(measurements),
        "by_role": by_role,
        "measurements": measurements,
    }
    assert_no_secrets(report, path="$.kt4_budgets")

    if output_dir is not None:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        write_sanitized_json(out / "kt4-budgets.json", report)
        (out / "kt4-budgets.md").write_text(render_kt4_budgets_markdown(report), encoding="utf-8")
    return report


def render_kt4_budgets_markdown(report: Mapping[str, Any]) -> str:
    """Render Russian Markdown KT-4 per-role input lengths and budgets summary."""
    lines: list[str] = [
        "# КТ-4: Фактические длины входа и бюджеты токенов по ролям",
        "",
        f"- **Всего измерений вызовов:** {report.get('total_measurements', 0)}",
        "- **Единицы:** токены (`tokens`), длина текста (`chars`), метод перцентилей `linear_interpolation`.",
        "- **Данные пилота для проверки не требуются.**",
        "",
        "| Роль | Вызовов | Охват входа | Вход P50 / P95 / Max (tokens) | Охват вывода | Вывод P50 / P95 / Max (tokens) | Пробелы |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    by_role = report.get("by_role") if isinstance(report.get("by_role"), Mapping) else {}
    for role in CANONICAL_KT4_ROLES:
        r = by_role.get(role) if isinstance(by_role.get(role), Mapping) else {}
        ist = r.get("input_tokens_stats") if isinstance(r.get("input_tokens_stats"), Mapping) else {}
        ost = r.get("output_tokens_stats") if isinstance(r.get("output_tokens_stats"), Mapping) else {}
        icov = (r.get("input_tokens_coverage") or {}).get("label", "0/0")
        ocov = (r.get("output_tokens_coverage") or {}).get("label", "0/0")
        gaps = ", ".join(f"{k}:{v}" for k, v in (r.get("gap_reasons") or {}).items()) or "нет"
        def _fmt_tok(val: Any) -> str:
            if not _is_finite_number(val):
                return "n/a"
            fv = float(val)
            return str(int(fv)) if fv.is_integer() else f"{fv:.1f}"

        lines.append(
            f"| `{role}` | {r.get('total_calls', 0)} | {icov} | "
            f"{_fmt_tok(ist.get('p50'))} / {_fmt_tok(ist.get('p95'))} / {_fmt_tok(ist.get('max'))} | {ocov} | "
            f"{_fmt_tok(ost.get('p50'))} / {_fmt_tok(ost.get('p95'))} / {_fmt_tok(ost.get('max'))} | {gaps} |"
        )
    lines.append("")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 6. §8.2 Next-Experiment Proposal Generator (F07-T12)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Section82ExperimentProposal:
    """Single-factor §8.2 next-experiment candidate proposal for author selection (NEVER implemented in E18)."""

    option_id: Literal[
        "two_stage_handle_catalog",
        "constrained_decoding",
        "english_instructions_russian_reply",
        "fallback_models_gemma4_or_tpro",
    ]
    title: str
    factor: str
    factor_count: Literal[1]
    source_observation: dict[str, Any]
    target_metric: str
    before_after_protocol: dict[str, Any]
    implemented: Literal[False] = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _extract_metrics_flat(summary: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    flat: dict[str, dict[str, Any]] = {}
    for sec_name in ("primary_metrics", "e2e_metrics", "format_metrics", "section_3_1_metrics"):
        sec = summary.get(sec_name)
        if not isinstance(sec, Mapping):
            continue
        for mname, row in sec.items():
            if isinstance(row, Mapping) and "value" in row:
                flat[str(mname)] = dict(row)
    return flat


def propose_section_82_experiments(
    summary_or_adr_package: Mapping[str, Any],
    *,
    companion_summary: Mapping[str, Any] | None = None,
    catalog_overflow_observed: bool = False,
    output_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Map observed violations / unmet §3.1 goals to single-factor §8.2 proposals (F07-T12).

    Hard rule: If NO confirmed violation or unmet §3.1 goal exists, returns
    ``experiment_assigned=False`` and ``proposals=[]``.
    """
    # Normalize either a single cycle summary or an ADR 008 evidence package (with 1-2 candidates)
    candidate_summaries: list[tuple[str, dict[str, dict[str, Any]]]] = []
    if "candidates" in summary_or_adr_package and isinstance(summary_or_adr_package["candidates"], list):
        for c in summary_or_adr_package["candidates"]:
            if isinstance(c, Mapping):
                rid = str(c.get("run_id") or c.get("candidate_id") or "candidate")
                candidate_summaries.append((rid, _extract_metrics_flat(c)))
    else:
        rid = str(summary_or_adr_package.get("run_id") or "current")
        candidate_summaries.append((rid, _extract_metrics_flat(summary_or_adr_package)))
        if companion_summary is not None:
            cid2 = str(companion_summary.get("run_id") or "companion")
            candidate_summaries.append((cid2, _extract_metrics_flat(companion_summary)))

    def _make_protocol(factor_flag: str, target_metric: str) -> dict[str, Any]:
        return {
            "runner": "stackhand-eval",
            "same_runner_modified_config": True,
            "changed_factor": factor_flag,
            "factors_changed_count": 1,
            "dataset_portion": "minimum (v0.5)",
            "repeats": 5,
            "seed_scheme": "f(test_id, repeat) identical before and after",
            "target_metric": target_metric,
            "compared_dimensions": [
                "quality_section_7_2_comparable_intersection",
                "latency_p50_p95",
                "measured_gpu_seconds_and_cost",
            ],
        }

    proposals: list[Section82ExperimentProposal] = []
    primary_run_id, primary_flat = candidate_summaries[0]

    # Option 1: Two-stage handle catalog (catalog overflow OR local-handle-choice < 90%)
    hc_row = primary_flat.get("local-handle-choice")
    hc_val = float(hc_row["value"]) if (isinstance(hc_row, Mapping) and _is_finite_number(hc_row.get("value"))) else None
    if catalog_overflow_observed or (hc_val is not None and round(hc_val, 12) < PRIMARY_THRESHOLDS["local-handle-choice"]["target"]):
        proposals.append(
            Section82ExperimentProposal(
                option_id="two_stage_handle_catalog",
                title="Двухступенчатая подача каталога ручек (§8.2 #1)",
                factor="two_stage_handle_catalog",
                factor_count=1,
                source_observation={
                    "run_id": primary_run_id,
                    "metric": "local-handle-choice",
                    "observed_value": hc_val,
                    "target": PRIMARY_THRESHOLDS["local-handle-choice"]["target"],
                    "catalog_overflow_observed": catalog_overflow_observed,
                },
                target_metric="local-handle-choice",
                before_after_protocol=_make_protocol(
                    "handle_catalog_mode=two_stage",
                    "local-handle-choice",
                ),
            )
        )

    # Option 2: Constrained decoding (fmt-json < 99% OR fmt-schema < 99%)
    fmt_triggers: list[dict[str, Any]] = []
    for cid, flat in candidate_summaries:
        for fm in ("fmt-json", "fmt-schema"):
            frow = flat.get(fm)
            if not isinstance(frow, Mapping):
                continue
            fval = float(frow["value"]) if _is_finite_number(frow.get("value")) else None
            confirmed_only = False
            if fval is None:
                num = frow.get("numerator")
                den = frow.get("denominator") if _is_non_neg_int(frow.get("denominator")) else frow.get("evaluated")
                if _is_non_neg_int(num) and _is_non_neg_int(den) and int(den) > 0:
                    fval = float(num) / float(den)
                    confirmed_only = True
            if fval is not None and round(fval, 12) < PRIMARY_THRESHOLDS[fm]["target"]:
                entry: dict[str, Any] = {
                    "run_id": cid,
                    "metric": fm,
                    "observed_value": round(fval, 6),
                    "target": PRIMARY_THRESHOLDS[fm]["target"],
                    "absolute_alert": PRIMARY_THRESHOLDS[fm]["absolute_alert"],
                }
                if confirmed_only:
                    entry["confirmed_only"] = True
                    entry["numerator"] = frow.get("numerator")
                    entry["evaluated"] = den
                fmt_triggers.append(entry)
    if fmt_triggers:
        first_fmt = fmt_triggers[0]
        obs_payload = dict(first_fmt)
        if len(fmt_triggers) > 1:
            obs_payload["all_affected_candidates"] = fmt_triggers
        proposals.append(
            Section82ExperimentProposal(
                option_id="constrained_decoding",
                title="Ограничение формата вызова / constrained decoding (§8.2 #2)",
                factor="constrained_decoding",
                factor_count=1,
                source_observation=obs_payload,
                target_metric=str(first_fmt["metric"]),
                before_after_protocol=_make_protocol(
                    "constrained_decoding=enabled",
                    str(first_fmt["metric"]),
                ),
            )
        )

    # Option 3: English role instructions with Russian user replies (Russian instruction-following misses)
    russian_instruction_misses: list[dict[str, Any]] = []
    for mname, row in sorted(primary_flat.items()):
        if mname in ("fmt-json", "fmt-schema", "local-handle-choice"):
            continue
        thresh = PRIMARY_THRESHOLDS.get(mname)
        if thresh is None:
            continue
        val = row.get("value")
        if _is_finite_number(val) and round(float(val), 12) < thresh["target"]:
            russian_instruction_misses.append(
                {
                    "run_id": primary_run_id,
                    "metric": mname,
                    "observed_value": float(val),
                    "target": thresh["target"],
                    "absolute_alert": thresh["absolute_alert"],
                }
            )
    if russian_instruction_misses:
        first_miss = russian_instruction_misses[0]
        proposals.append(
            Section82ExperimentProposal(
                option_id="english_instructions_russian_reply",
                title="Английские инструкции ролей с сохранением русских ответов пользователю (§8.2 #3)",
                factor="english_instructions_with_russian_replies",
                factor_count=1,
                source_observation={
                    "run_id": primary_run_id,
                    "primary_trigger": first_miss,
                    "all_unmet_russian_targets": russian_instruction_misses,
                },
                target_metric=str(first_miss["metric"]),
                before_after_protocol=_make_protocol(
                    "prompt_language=en_instructions_ru_replies",
                    str(first_miss["metric"]),
                ),
            )
        )

    # Option 4: Fallback models (Gemma 4 31B / T-pro-it-2.0) ONLY when BOTH Qwen candidates fail Russian quality!
    if len(candidate_summaries) >= 2:
        failed_candidates: list[dict[str, Any]] = []
        for cid, flat in candidate_summaries:
            below_alerts = [
                {
                    "metric": m,
                    "value": float(r["value"]),
                    "absolute_alert": PRIMARY_THRESHOLDS[m]["absolute_alert"],
                }
                for m, r in sorted(flat.items())
                if m in PRIMARY_THRESHOLDS
                and m not in ("fmt-json", "fmt-schema")
                and _is_finite_number(r.get("value"))
                and round(float(r["value"]), 12) < PRIMARY_THRESHOLDS[m]["absolute_alert"]
            ]
            if below_alerts:
                failed_candidates.append({"run_id": cid, "below_section_3_1_alerts": below_alerts})
        if len(failed_candidates) >= 2:
            proposals.append(
                Section82ExperimentProposal(
                    option_id="fallback_models_gemma4_or_tpro",
                    title="Запасные модели Gemma 4 31B / T-pro-it-2.0 (§8.2 #4)",
                    factor="fallback_model_candidate",
                    factor_count=1,
                    source_observation={
                        "both_qwen_failed_russian": True,
                        "failed_candidates": failed_candidates,
                    },
                    target_metric=str(failed_candidates[0]["below_section_3_1_alerts"][0]["metric"]),
                    before_after_protocol=_make_protocol(
                        "model_profile=gemma4-31b_or_t-pro-it-2.0",
                        str(failed_candidates[0]["below_section_3_1_alerts"][0]["metric"]),
                    ),
                )
            )

    assigned = len(proposals) > 0
    report: dict[str, Any] = {
        "schema_version": "section-8-2-proposals-v1",
        "experiment_assigned": assigned,
        "implemented": False,
        "proposal_count": len(proposals),
        "reason": (
            "Наблюдаются подтверждённые нарушения или недостигнутые цели §3.1; предложены "
            "однофакторные кандидаты §8.2 для выбора авторами."
            if assigned
            else "Подтверждённых нарушений или недостигнутых целей §3.1 не обнаружено — эксперимент §8.2 не назначается."
        ),
        "proposals": [p.to_dict() for p in proposals],
    }
    assert_no_secrets(report, path="$.section_82_proposals")

    if output_dir is not None:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        write_sanitized_json(out / "next-experiment.json", report)
        (out / "next-experiment.md").write_text(
            render_next_experiment_markdown(report),
            encoding="utf-8",
        )
    return report


def render_next_experiment_markdown(report: Mapping[str, Any]) -> str:
    """Render Russian Markdown next-experiment §8.2 report."""
    lines: list[str] = [
        "# Предложение следующего эксперимента (§8.2)",
        "",
        f"- **Эксперимент назначен:** `{'да' if report.get('experiment_assigned') else 'нет'}`",
        "- **Реализован в E18:** `нет` (`implemented=False`)",
        f"- **Основание:** {report.get('reason')}",
        "",
    ]
    for idx, prop in enumerate(report.get("proposals") or (), start=1):
        if not isinstance(prop, Mapping):
            continue
        proto = prop.get("before_after_protocol") if isinstance(prop.get("before_after_protocol"), Mapping) else {}
        lines.extend(
            [
                f"## {idx}. {prop.get('title')}",
                f"- **Один фактор (`factor_count=1`):** `{prop.get('factor')}`",
                f"- **Целевая метрика:** `{prop.get('target_metric')}`",
                f"- **Исходное наблюдение:** `{json.dumps(prop.get('source_observation'), ensure_ascii=False)}`",
                f"- **Протокол до/после:** `{proto.get('runner')}` (тот же runner, изменение конфигурации `{proto.get('changed_factor')}`, 5 повторов, те же seed)",
                "",
            ]
        )
    return "\n".join(lines) + "\n"


__all__ = [
    "CANONICAL_KT4_ROLES",
    "EMPTY_INTERSECTION_MESSAGE",
    "AuthorDecisionRecord",
    "AuthorDecisionStatus",
    "CanaryStatus",
    "ClosedSplitStatus",
    "InstallFailureCanaryGateResult",
    "Section82ExperimentProposal",
    "build_adr008_evidence_package",
    "compare_e18_cycles",
    "evaluate_holdout_split_gate",
    "evaluate_install_failure_canary_gate",
    "evaluate_release_canary",
    "extract_kt4_role_budgets",
    "propose_section_82_experiments",
    "recompute_e18_summary",
    "record_author_decision",
    "render_adr008_evidence_markdown",
    "render_canary_report_markdown",
    "render_kt4_budgets_markdown",
    "render_next_experiment_markdown",
    "run_package_e_regression_self_check",
]
