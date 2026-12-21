"""Single-cycle analysis, two-cycle comparability & ADR 008 decision evaluator (Subsystems D-E)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from ._common import (
    ADR008_COAUTHOR_SLOT,
    ADR008_INTERFACE_AUTHOR,
    DEFAULT_GPU_HOURLY_RATE_USD,
    DEFAULT_GPU_RATE_CURRENCY,
    DEFAULT_GPU_RATE_SOURCE,
    DEFAULT_LEGACY_REPEAT_SCHEDULE,
    DIAGNOSTIC_METRIC_NAMES,
    MINIMAL_PATH_P95_BUDGET_S,
    PRIMARY_METRIC_THRESHOLDS,
    REGRESSION_DROP_PP_THRESHOLD,
    DecisionStatus,
    EvalCycleData,
    StandProvenanceSummary,
    _as_mapping,
    _is_non_neg_int,
    _optional_str,
    load_eval_cycle,
    load_stand_provenance,
    normalize_judge_flags,
)
from .events import (
    BaselineEvent,
    ModelCallAccounting,
    aggregate_statuses_mandatory,
    normalize_baseline_event,
    summarize_model_calls,
)
from .gpu_cost import GpuCostReport, compute_gpu_cost
from .latency import (
    BaselineLatencyReport,
    LatencySeriesSummary,
    compute_baseline_latency,
)
from .schedule import (
    SeriesIntegrityReport,
    _iter_cycle_events,
    build_schedule_diff,
    compute_equal_weight_metrics,
    extract_manifest_repeat_schedule,
    partition_scheduled_and_extra_observations,
    validate_series_integrity,
)


@dataclass(frozen=True)
class ComparableKey:
    """Common ``(test_id, test_hash, variant, repeat, seed)`` unit present in both cycles."""

    test_id: str
    test_hash: str
    variant: str
    repeat: int
    seed: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ComparisonExclusion:
    """Explicit exclusion entry for an uncomparable observation key or metric."""

    scope: Literal["observation_key", "metric", "series"]
    key: str
    metric: str | None
    reason: str
    cycle_a_value: Any = None
    cycle_b_value: Any = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RegressionSignal:
    """§7.3 regression signal — ALWAYS team review only, NEVER automatic rollback."""

    metric: str
    drop_gt_5pp: bool
    below_31_alert: bool
    value_a: float | None
    value_b: float | None
    delta_pp: float | None
    absolute_alert_threshold: float | None
    signal_action: Literal["signal_for_team_review"] = "signal_for_team_review"
    auto_rollback: Literal[False] = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MetricComparisonRow:
    """Per-metric comparable intersection share, full-portion share, delta & §3.1/§7.3 status."""

    metric: str
    category: Literal["primary_rb", "primary_judge", "format", "e2e", "diagnostic"]
    comparable: bool
    exclusion_reason: str | None
    numerator_a: int
    denominator_a: int
    value_a: float | None
    numerator_b: int
    denominator_b: int
    value_b: float | None
    full_value_a: float | None
    full_value_b: float | None
    delta_pp: float | None
    target: float | None
    absolute_alert: float | None
    meets_target_a: bool | None
    meets_target_b: bool | None
    drop_gt_5pp: bool
    below_31_alert_b: bool
    regression_signal: bool
    signal_action: Literal["none", "signal_for_team_review"]
    auto_rollback: Literal[False] = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CandidateBaselineSummary:
    """Complete single-cycle baseline report (I11 latencies, GPU cost, format, metrics & integrity)."""

    run_id: str
    candidate_id: str
    display_name: str
    model_tag: str
    canonical_compatible: bool
    is_diagnostic_only: bool
    diagnostic_reason: str | None
    integrity: SeriesIntegrityReport
    call_accounting: ModelCallAccounting
    latency: BaselineLatencyReport
    gpu_cost: GpuCostReport
    primary_metrics: dict[str, dict[str, Any]]
    format_metrics: dict[str, dict[str, Any]]
    e2e_metrics: dict[str, dict[str, Any]]
    diagnostic_metrics: dict[str, dict[str, Any]]
    system_outcomes: dict[str, Any]
    role_prompt_hashes: dict[str, str]
    stand_provenance: StandProvenanceSummary | None = None
    run_dir: str | None = None
    repeat_schedule: str = DEFAULT_LEGACY_REPEAT_SCHEDULE
    repeat_schedule_hash: str | None = None
    equal_weight_metrics: dict[str, dict[str, Any]] = field(default_factory=dict)
    extra_observations_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "run_dir": self.run_dir,
            "candidate_id": self.candidate_id,
            "display_name": self.display_name,
            "model_tag": self.model_tag,
            "canonical_compatible": self.canonical_compatible,
            "is_diagnostic_only": self.is_diagnostic_only,
            "diagnostic_reason": self.diagnostic_reason,
            "integrity": self.integrity.to_dict(),
            "call_accounting": self.call_accounting.to_dict(),
            "latency": self.latency.to_dict(),
            "gpu_cost": self.gpu_cost.to_dict(),
            "primary_metrics": dict(self.primary_metrics),
            "format_metrics": dict(self.format_metrics),
            "e2e_metrics": dict(self.e2e_metrics),
            "diagnostic_metrics": dict(self.diagnostic_metrics),
            "system_outcomes": dict(self.system_outcomes),
            "role_prompt_hashes": dict(self.role_prompt_hashes),
            "stand_provenance": self.stand_provenance.to_dict() if self.stand_provenance else None,
            "repeat_schedule": self.repeat_schedule,
            "repeat_schedule_hash": self.repeat_schedule_hash,
            "equal_weight_metrics": dict(self.equal_weight_metrics),
            "extra_observations_count": self.extra_observations_count,
        }


def analyze_eval_cycle(
    cycle: EvalCycleData,
    *,
    hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    currency: str = DEFAULT_GPU_RATE_CURRENCY,
    rate_source: str | None = DEFAULT_GPU_RATE_SOURCE,
) -> CandidateBaselineSummary:
    """Produce a complete I11/I12 single-cycle summary from ``EvalCycleData``."""
    integrity = validate_series_integrity(cycle)
    events = _iter_cycle_events(cycle)
    accounting = summarize_model_calls(events)
    latency = compute_baseline_latency(events)
    gpu_cost = compute_gpu_cost(
        events,
        hourly_rate_usd=hourly_rate_usd,
        currency=currency,
        rate_source=rate_source,
    )

    model_block = _as_mapping(cycle.manifest.get("model"))
    prov = cycle.stand_provenance
    candidate_id = str(
        model_block.get("candidate_id")
        or (prov.candidate_id if prov is not None else None)
        or cycle.run_id
    )
    display_name = str(
        model_block.get("display_name")
        or (prov.display_name if prov is not None else None)
        or candidate_id
    )
    model_tag = str(
        model_block.get("model_tag")
        or model_block.get("model")
        or (prov.model_tag if prov is not None else None)
        or candidate_id
    )

    summary = cycle.summary
    primary_metrics = dict(summary.get("primary_metrics") or {})
    e2e_metrics = dict(summary.get("e2e_metrics") or {})
    diagnostic_metrics = dict(summary.get("diagnostic_metrics") or {})
    system_outcomes = dict(
        summary.get("system")
        or {
            "total": 0,
            "passed": 0,
            "failed": 0,
            "incomplete": 0,
            "release_blocked": False,
            "release_incomplete": False,
            "outcomes": [],
        }
    )

    # Prefer summary format_metrics rows (filtered strictly to metric dicts, ignoring E17 metadata keys
    # like by_scope/duplicate_events_collapsed), supplemented by event-level call accounting.
    summary_fmt_block = _as_mapping(summary.get("format_metrics"))
    raw_fmt: dict[str, dict[str, Any]] = {
        fm_key: dict(summary_fmt_block[fm_key])
        for fm_key in ("fmt-json", "fmt-schema", "tool-call-validity")
        if isinstance(summary_fmt_block.get(fm_key), Mapping)
    }
    if not raw_fmt and accounting.candidate_format.denominator > 0:
        cf = accounting.candidate_format
        raw_fmt = {
            "fmt-json": {
                "numerator": cf.fmt_json_numerator,
                "denominator": cf.denominator,
                "confirmed_numerator": cf.fmt_json_numerator,
                "confirmed_denominator": cf.denominator,
                "value": cf.fmt_json_value,
                "evaluated": cf.evaluated,
                "incomplete": cf.incomplete,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
            "fmt-schema": {
                "numerator": cf.fmt_schema_numerator,
                "denominator": cf.denominator,
                "confirmed_numerator": cf.fmt_schema_numerator,
                "confirmed_denominator": cf.denominator,
                "value": cf.fmt_schema_value,
                "evaluated": cf.evaluated,
                "incomplete": cf.incomplete,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
            "tool-call-validity": {
                "numerator": cf.tool_call_valid_numerator,
                "denominator": cf.denominator,
                "confirmed_numerator": cf.tool_call_valid_numerator,
                "confirmed_denominator": cf.denominator,
                "value": cf.tool_call_valid_value,
                "evaluated": cf.evaluated,
                "incomplete": cf.incomplete,
                "target": 0.99,
                "absolute_alert": 0.97,
            },
        }
    elif "tool-call-validity" not in raw_fmt and accounting.candidate_format.denominator > 0:
        cf = accounting.candidate_format
        fj_row = raw_fmt.get("fmt-json") or {}
        fs_row = raw_fmt.get("fmt-schema") or {}
        has_scope_gap = (
            (fj_row and fj_row.get("value") is None and bool(fj_row.get("gaps")))
            or (fs_row and fs_row.get("value") is None and bool(fs_row.get("gaps")))
        )
        if has_scope_gap:
            gap_row = fs_row if fs_row.get("gaps") else fj_row
            raw_fmt["tool-call-validity"] = {
                "numerator": cf.tool_call_valid_numerator,
                "denominator": None,
                "confirmed_numerator": cf.tool_call_valid_numerator,
                "confirmed_denominator": cf.denominator,
                "confirmed_value": cf.tool_call_valid_value,
                "value": None,
                "evaluated": cf.evaluated,
                "incomplete": cf.incomplete,
                "gaps": list(gap_row.get("gaps") or ()),
                "reason": gap_row.get("reason") or "incomplete_scope_format_coverage",
                "target": 0.99,
                "absolute_alert": 0.97,
            }
        else:
            raw_fmt["tool-call-validity"] = {
                "numerator": cf.tool_call_valid_numerator,
                "denominator": cf.denominator,
                "confirmed_numerator": cf.tool_call_valid_numerator,
                "confirmed_denominator": cf.denominator,
                "value": cf.tool_call_valid_value,
                "evaluated": cf.evaluated,
                "incomplete": cf.incomplete,
                "target": 0.99,
                "absolute_alert": 0.97,
            }

    prompt_hashes = dict(cycle.manifest.get("role_prompt_hashes") or {})
    schedule_spec = extract_manifest_repeat_schedule(cycle.manifest)
    _, extra_obs, _ = partition_scheduled_and_extra_observations(cycle.observations, schedule_spec)
    raw_eq = summary.get("equal_weight_metrics")
    if isinstance(raw_eq, Mapping) and raw_eq:
        equal_weight_metrics: dict[str, dict[str, Any]] = {
            str(k): dict(v) for k, v in raw_eq.items() if isinstance(v, Mapping)
        }
    elif not schedule_spec.is_legacy_default:
        equal_weight_metrics = compute_equal_weight_metrics(cycle.observations, schedule=schedule_spec)
    else:
        equal_weight_metrics = {}

    return CandidateBaselineSummary(
        run_id=cycle.run_id,
        run_dir=cycle.run_dir,
        candidate_id=candidate_id,
        display_name=display_name,
        model_tag=model_tag,
        canonical_compatible=integrity.canonical_compatible,
        is_diagnostic_only=integrity.is_diagnostic_only,
        diagnostic_reason=integrity.diagnostic_reason,
        integrity=integrity,
        call_accounting=accounting,
        latency=latency,
        gpu_cost=gpu_cost,
        primary_metrics=primary_metrics,
        format_metrics=raw_fmt,
        e2e_metrics=e2e_metrics,
        diagnostic_metrics=diagnostic_metrics,
        system_outcomes=system_outcomes,
        role_prompt_hashes=prompt_hashes,
        stand_provenance=prov,
        repeat_schedule=schedule_spec.repeat_schedule,
        repeat_schedule_hash=schedule_spec.repeat_schedule_hash,
        equal_weight_metrics=equal_weight_metrics,
        extra_observations_count=len(extra_obs),
    )


@dataclass(frozen=True)
class CycleComparisonReport:
    """Two-cycle comparability validation, intersection shares, exclusions & §7.3 signals."""

    cycle_a_id: str
    cycle_b_id: str
    comparable: bool
    canonical_pair: bool
    incompatibility_reasons: tuple[str, ...]
    series_a: SeriesIntegrityReport
    series_b: SeriesIntegrityReport
    summary_a: CandidateBaselineSummary
    summary_b: CandidateBaselineSummary
    prompt_hashes_match: bool
    differing_prompt_roles: tuple[str, ...]
    gpu_source_compatible: bool
    gpu_source_a: str | None
    gpu_source_b: str | None
    judge_config_compatible: bool
    judge_mismatch_reasons: tuple[str, ...]
    comparable_keys: tuple[ComparableKey, ...]
    excluded_items: tuple[ComparisonExclusion, ...]
    metric_comparisons: dict[str, MetricComparisonRow]
    regression_signals: tuple[RegressionSignal, ...]
    auto_rollback: Literal[False] = False
    schedule_diff: dict[str, Any] = field(default_factory=dict)
    equal_weight_comparison: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "cycle_a_id": self.cycle_a_id,
            "cycle_b_id": self.cycle_b_id,
            "comparable": self.comparable,
            "canonical_pair": self.canonical_pair,
            "incompatibility_reasons": list(self.incompatibility_reasons),
            "series_a": self.series_a.to_dict(),
            "series_b": self.series_b.to_dict(),
            "prompt_hashes_match": self.prompt_hashes_match,
            "differing_prompt_roles": list(self.differing_prompt_roles),
            "gpu_source_compatible": self.gpu_source_compatible,
            "gpu_source_a": self.gpu_source_a,
            "gpu_source_b": self.gpu_source_b,
            "judge_config_compatible": self.judge_config_compatible,
            "judge_mismatch_reasons": list(self.judge_mismatch_reasons),
            "comparable_count": len(self.comparable_keys),
            "comparable_keys": [k.to_dict() for k in self.comparable_keys],
            "excluded_count": len(self.excluded_items),
            "excluded_items": [e.to_dict() for e in self.excluded_items],
            "metric_comparisons": {k: v.to_dict() for k, v in self.metric_comparisons.items()},
            "regression_signals": [s.to_dict() for s in self.regression_signals],
            "schedule_diff": dict(self.schedule_diff),
            "equal_weight_comparison": dict(self.equal_weight_comparison),
            "auto_rollback": False,
        }


def _extract_judge_cfg(manifest: Mapping[str, Any]) -> dict[str, Any]:
    raw = manifest.get("judge")
    if not isinstance(raw, Mapping):
        return {}
    flags_raw = raw.get("normalized_flags") or raw.get("execution_flags") or raw.get("flags") or ()
    return {
        "provider": raw.get("provider"),
        "codex_cli_version": raw.get("codex_cli_version"),
        "model": raw.get("model"),
        "model_reasoning_effort": raw.get("model_reasoning_effort"),
        "normalized_flags": normalize_judge_flags(flags_raw) if isinstance(flags_raw, Sequence) and not isinstance(flags_raw, str) else (),
        "instruction_sha256": raw.get("instruction_sha256") or raw.get("judge_instruction_hash"),
        "rubric_hashes": dict(raw.get("rubric_hashes") or {}),
    }


def _compute_metric_share_from_records(
    records: Sequence[Mapping[str, Any]],
    metric: str,
    *,
    required_variants_by_unit: Mapping[tuple[str, int], Sequence[str]] | None = None,
) -> tuple[int, int, float | None, int]:
    """Recompute ``(numerator, denominator, value, incomplete)`` per ``(test_id, repeat)`` unit."""
    by_unit: dict[tuple[str, int], dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for rec in records:
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "default")
        rep = int(rec.get("repeat") or 1)
        for mo in rec.get("metric_observations") or ():
            if not isinstance(mo, Mapping):
                continue
            if mo.get("is_e2e_diagnostic_link"):
                continue
            if str(mo.get("metric")) == metric:
                by_unit[(tid, rep)][var].append(str(mo.get("status") or "incomplete"))

    if not by_unit:
        return (0, 0, None, 0)

    passed = 0
    incomplete = 0
    for ukey, unit_vars in by_unit.items():
        if required_variants_by_unit is not None and ukey in required_variants_by_unit:
            req_vars = required_variants_by_unit[ukey]
            var_outcomes = [
                aggregate_statuses_mandatory(unit_vars[v]) if v in unit_vars else "incomplete"
                for v in req_vars
            ]
        else:
            var_outcomes = [aggregate_statuses_mandatory(st) for st in unit_vars.values()]
        overall = aggregate_statuses_mandatory(var_outcomes)
        if overall == "pass":
            passed += 1
        elif overall == "incomplete":
            incomplete += 1

    denom = len(by_unit)
    val = (passed / denom) if (denom > 0 and incomplete == 0) else None
    return (passed, denom, val, incomplete)


def _metric_category_for_comparison(metric: str) -> Literal["primary_rb", "primary_judge", "format", "e2e", "diagnostic"]:
    if metric in DIAGNOSTIC_METRIC_NAMES:
        return "diagnostic"
    if metric in ("fmt-json", "fmt-schema", "tool-call-validity"):
        return "format"
    if metric in ("e2e", "e2e-expected-state"):
        return "e2e"
    if metric.startswith("judge-"):
        return "primary_judge"
    return "primary_rb"


def _extract_summary_metric_value(summary: Mapping[str, Any], metric: str) -> float | None:
    for section in ("primary_metrics", "format_metrics", "e2e_metrics", "diagnostic_metrics"):
        sec = summary.get(section)
        if isinstance(sec, Mapping) and metric in sec and isinstance(sec[metric], Mapping):
            val = sec[metric].get("value")
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return float(val)
    return None


def _compute_regression_flags(
    metric: str,
    category: str,
    value_a: float | None,
    value_b: float | None,
) -> tuple[float | None, bool, bool, bool]:
    """Apply §7.3 strict >5 pp drop and §3.1 strict <alert threshold rules (diagnostic exempt)."""
    delta_pp: float | None = None
    if category == "diagnostic":
        if value_a is not None and value_b is not None:
            delta_pp = (value_b - value_a) * 100.0
        return (delta_pp, False, False, False)

    thresh = PRIMARY_METRIC_THRESHOLDS.get(metric)
    abs_alert = thresh["absolute_alert"] if thresh else None
    drop_gt_5pp = False
    if value_a is not None and value_b is not None:
        delta_pp = (value_b - value_a) * 100.0
        drop_pp = round((value_a - value_b) * 100.0, 9)
        drop_gt_5pp = drop_pp > REGRESSION_DROP_PP_THRESHOLD

    below_31 = False
    if value_b is not None and abs_alert is not None:
        below_31 = round(value_b, 12) < round(abs_alert, 12)

    return (delta_pp, drop_gt_5pp, below_31, drop_gt_5pp or below_31)


def recompute_single_cycle_metrics(
    observations: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Independently recompute all per-(test_id, repeat) metric fractions from raw observations."""
    by_metric: dict[str, dict[tuple[str, int], dict[str, list[str]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    for rec in observations:
        if rec.get("kind") == "system":
            continue
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "default")
        rep = int(rec.get("repeat") or 1)
        for mo in rec.get("metric_observations") or ():
            if not isinstance(mo, Mapping) or mo.get("is_e2e_diagnostic_link") or not mo.get("metric"):
                continue
            by_metric[str(mo["metric"])][(tid, rep)][var].append(str(mo.get("status") or "incomplete"))

    out: dict[str, dict[str, Any]] = {}
    for mname in sorted(by_metric.keys()):
        units = by_metric[mname]
        passed = 0
        failed = 0
        incomplete = 0
        for uvars in units.values():
            v_outcomes = [aggregate_statuses_mandatory(st) for st in uvars.values()]
            overall = aggregate_statuses_mandatory(v_outcomes)
            if overall == "pass":
                passed += 1
            elif overall == "fail":
                failed += 1
            else:
                incomplete += 1
        denom = len(units)
        val = (passed / denom) if (denom > 0 and incomplete == 0) else None
        thresh = PRIMARY_METRIC_THRESHOLDS.get(mname)
        target = thresh["target"] if thresh else None
        abs_alert = thresh["absolute_alert"] if thresh else None
        out[mname] = {
            "metric": mname,
            "category": _metric_category_for_comparison(mname),
            "numerator": passed,
            "denominator": denom,
            "failed": failed,
            "incomplete": incomplete,
            "value": round(val, 6) if val is not None else None,
            "target": target,
            "absolute_alert": abs_alert,
            "meets_target": (round(val, 12) >= target) if (val is not None and target is not None) else None,
            "below_absolute_alert": (round(val, 12) < abs_alert)
            if (val is not None and abs_alert is not None)
            else None,
        }
    return out


def compare_eval_cycles(
    cycle_a: EvalCycleData,
    cycle_b: EvalCycleData,
    *,
    hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    currency: str = DEFAULT_GPU_RATE_CURRENCY,
    rate_source: str | None = DEFAULT_GPU_RATE_SOURCE,
) -> CycleComparisonReport:
    """Validate comparability of two ``runs/<id>/`` cycles and compute intersection metrics & signals."""
    summary_a = analyze_eval_cycle(
        cycle_a,
        hourly_rate_usd=hourly_rate_usd,
        currency=currency,
        rate_source=rate_source,
    )
    summary_b = analyze_eval_cycle(
        cycle_b,
        hourly_rate_usd=hourly_rate_usd,
        currency=currency,
        rate_source=rate_source,
    )
    series_a = summary_a.integrity
    series_b = summary_b.integrity

    incompat_reasons: list[str] = []
    exclusions: list[ComparisonExclusion] = []

    if not series_a.series_valid:
        incompat_reasons.append(f"mixed_configuration_series_a:{cycle_a.run_id}")
        exclusions.append(
            ComparisonExclusion(
                scope="series",
                key=cycle_a.run_id,
                metric=None,
                reason="mixed_configuration_series",
                cycle_a_value=[v.to_dict() for v in series_a.violations],
            )
        )
    if not series_b.series_valid:
        incompat_reasons.append(f"mixed_configuration_series_b:{cycle_b.run_id}")
        exclusions.append(
            ComparisonExclusion(
                scope="series",
                key=cycle_b.run_id,
                metric=None,
                reason="mixed_configuration_series",
                cycle_b_value=[v.to_dict() for v in series_b.violations],
            )
        )

    # Role prompt hashes parity
    prompts_a = dict(cycle_a.manifest.get("role_prompt_hashes") or {})
    prompts_b = dict(cycle_b.manifest.get("role_prompt_hashes") or {})
    all_roles = sorted(set(prompts_a.keys()) | set(prompts_b.keys()))
    differing_roles = tuple(r for r in all_roles if prompts_a.get(r) != prompts_b.get(r))
    prompt_hashes_match = len(differing_roles) == 0
    if not prompt_hashes_match:
        incompat_reasons.append(f"prompt_hash_mismatch:{','.join(differing_roles)}")

    # Invariant 6: GPU measurement source uniformity across compared builds
    gpu_src_a = summary_a.gpu_cost.gpu_measurement_source
    gpu_src_b = summary_b.gpu_cost.gpu_measurement_source
    gpu_source_compat = True
    if not summary_a.gpu_cost.gpu_source_uniform or not summary_b.gpu_cost.gpu_source_uniform:
        gpu_source_compat = False
        incompat_reasons.append("mixed_gpu_measurement_sources")
    elif gpu_src_a is not None and gpu_src_b is not None and gpu_src_a != gpu_src_b:
        gpu_source_compat = False
        incompat_reasons.append(f"incompatible_gpu_measurement_source:{gpu_src_a}!={gpu_src_b}")

    # Judge configuration comparability (5-part RD-001 + instruction_sha256 + per-rubric hash)
    judge_a = _extract_judge_cfg(cycle_a.manifest)
    judge_b = _extract_judge_cfg(cycle_b.manifest)
    judge_mismatches: list[str] = []
    for jkey in (
        "provider",
        "codex_cli_version",
        "model",
        "model_reasoning_effort",
        "normalized_flags",
        "instruction_sha256",
    ):
        if judge_a.get(jkey) != judge_b.get(jkey):
            judge_mismatches.append(f"judge_{jkey}_mismatch")
    judge_config_compat = len(judge_mismatches) == 0

    # E-F12 / RD-007 repeat schedule diff (cycle_a=reference, cycle_b=current) & strict extra-obs exclusion
    sched_a = extract_manifest_repeat_schedule(cycle_a.manifest)
    sched_b = extract_manifest_repeat_schedule(cycle_b.manifest)
    schedule_diff = build_schedule_diff(cycle_a.manifest, cycle_b.manifest)
    sched_obs_a, extra_obs_a, _ = partition_scheduled_and_extra_observations(cycle_a.observations, sched_a)
    sched_obs_b, extra_obs_b, _ = partition_scheduled_and_extra_observations(cycle_b.observations, sched_b)
    for rec in extra_obs_a:
        exclusions.append(
            ComparisonExclusion(
                scope="observation_key",
                key=f"{rec.get('test_id') or ''}:{rec.get('variant') or 'default'}#r{int(rec.get('repeat') or 1)}",
                metric=None,
                reason="extra_unscheduled_observation",
                cycle_a_value=int(rec.get("repeat") or 1),
            )
        )
    for rec in extra_obs_b:
        exclusions.append(
            ComparisonExclusion(
                scope="observation_key",
                key=f"{rec.get('test_id') or ''}:{rec.get('variant') or 'default'}#r{int(rec.get('repeat') or 1)}",
                metric=None,
                reason="extra_unscheduled_observation",
                cycle_b_value=int(rec.get("repeat") or 1),
            )
        )

    # Index scheduled non-system observation records by (test_id, variant, repeat)
    obs_a_map: dict[tuple[str, str, int], dict[str, Any]] = {}
    obs_b_map: dict[tuple[str, str, int], dict[str, Any]] = {}
    for rec in sched_obs_a:
        obs_a_map[(str(rec.get("test_id") or ""), str(rec.get("variant") or "default"), int(rec.get("repeat") or 1))] = rec
    for rec in sched_obs_b:
        obs_b_map[(str(rec.get("test_id") or ""), str(rec.get("variant") or "default"), int(rec.get("repeat") or 1))] = rec

    manifest_seeds_a = _as_mapping(cycle_a.manifest.get("seeds"))
    manifest_seeds_b = _as_mapping(cycle_b.manifest.get("seeds"))

    def _resolve_seed(rec: Mapping[str, Any], manifest_seeds: Mapping[str, Any]) -> int | None:
        raw_s = rec.get("seed")
        if _is_non_neg_int(raw_s):
            return int(raw_s)
        tid = str(rec.get("test_id") or "")
        rep = str(rec.get("repeat") or "")
        tmap = manifest_seeds.get(tid)
        if isinstance(tmap, Mapping) and _is_non_neg_int(tmap.get(rep)):
            return int(tmap[rep])
        return None

    comparable_keys: list[ComparableKey] = []
    matched_records_a: list[dict[str, Any]] = []
    matched_records_b: list[dict[str, Any]] = []

    for okey in sorted(set(obs_a_map.keys()) | set(obs_b_map.keys())):
        tid, var, rep = okey
        key_str = f"{tid}:{var}#r{rep}"
        rec_a = obs_a_map.get(okey)
        rec_b = obs_b_map.get(okey)
        if rec_a is None:
            exclusions.append(ComparisonExclusion("observation_key", key_str, None, "only_in_cycle_b"))
            continue
        if rec_b is None:
            exclusions.append(ComparisonExclusion("observation_key", key_str, None, "only_in_cycle_a"))
            continue

        hash_a = _optional_str(rec_a.get("test_hash"))
        hash_b = _optional_str(rec_b.get("test_hash"))
        if hash_a is None or hash_b is None:
            exclusions.append(
                ComparisonExclusion("observation_key", key_str, None, "missing_test_hash", hash_a, hash_b)
            )
            continue
        if hash_a != hash_b:
            exclusions.append(
                ComparisonExclusion("observation_key", key_str, None, "test_hash_mismatch", hash_a, hash_b)
            )
            continue

        seed_a = _resolve_seed(rec_a, manifest_seeds_a)
        seed_b = _resolve_seed(rec_b, manifest_seeds_b)
        if seed_a is None or seed_b is None:
            exclusions.append(
                ComparisonExclusion("observation_key", key_str, None, "missing_seed", seed_a, seed_b)
            )
            continue
        if seed_a != seed_b:
            exclusions.append(
                ComparisonExclusion("observation_key", key_str, None, "seed_mismatch", seed_a, seed_b)
            )
            continue

        comparable_keys.append(ComparableKey(test_id=tid, test_hash=hash_a, variant=var, repeat=rep, seed=seed_a))
        matched_records_a.append(rec_a)
        matched_records_b.append(rec_b)

    # Index executed variants per (test_id, repeat) across full cycles for whole-leaf parity
    # and mandatory leaf-variant union aggregation (eval-results.md §Итог нескольких проверок).
    executed_vars_a: dict[tuple[str, int], set[str]] = defaultdict(set)
    executed_vars_b: dict[tuple[str, int], set[str]] = defaultdict(set)
    for (tid, var, rep) in obs_a_map:
        executed_vars_a[(tid, rep)].add(var)
    for (tid, var, rep) in obs_b_map:
        executed_vars_b[(tid, rep)].add(var)

    matched_unit_meta: dict[tuple[str, int], tuple[str, int]] = {}
    for ck in comparable_keys:
        matched_unit_meta[(ck.test_id, ck.repeat)] = (ck.test_hash, ck.seed)

    # Collect all matching-hash/matching-seed records for matched (test_id, repeat) leaf units
    # so partial-variant leaves aggregate honestly against the full executed variant set (e.g. e2e-expected-state).
    leaf_records_a: list[dict[str, Any]] = []
    leaf_records_b: list[dict[str, Any]] = []
    for (tid, _var, rep), rec in obs_a_map.items():
        if (tid, rep) not in matched_unit_meta:
            continue
        exp_hash, exp_seed = matched_unit_meta[(tid, rep)]
        if _optional_str(rec.get("test_hash")) == exp_hash and _resolve_seed(rec, manifest_seeds_a) == exp_seed:
            leaf_records_a.append(rec)
    for (tid, _var, rep), rec in obs_b_map.items():
        if (tid, rep) not in matched_unit_meta:
            continue
        exp_hash, exp_seed = matched_unit_meta[(tid, rep)]
        if _optional_str(rec.get("test_hash")) == exp_hash and _resolve_seed(rec, manifest_seeds_b) == exp_seed:
            leaf_records_b.append(rec)

    # Collect all metric names observed across matched records + format metrics
    observed_metrics: set[str] = set()
    for rec in matched_records_a + matched_records_b:
        for mo in rec.get("metric_observations") or ():
            if isinstance(mo, Mapping) and not mo.get("is_e2e_diagnostic_link") and mo.get("metric"):
                observed_metrics.add(str(mo["metric"]))

    # Also gather per-(metric, test_id, variant) rubric hashes for per-leaf judge rubrics
    # (e.g., judge-final-card, judge-final-deny, judge-final-refusal, judge-chain-* define
    # distinct rubrics per test leaf, while global rubrics like judge-orch-report share one hash).
    obs_rubric_a: dict[str, set[str]] = defaultdict(set)
    obs_rubric_b: dict[str, set[str]] = defaultdict(set)
    obs_rubric_by_tv_a: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    obs_rubric_by_tv_b: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for rec in matched_records_a:
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "default")
        for mo in rec.get("metric_observations") or ():
            if isinstance(mo, Mapping) and mo.get("metric") and _optional_str(mo.get("rubric_hash")):
                mn = str(mo["metric"])
                rh = str(mo["rubric_hash"])
                obs_rubric_a[mn].add(rh)
                obs_rubric_by_tv_a[(mn, tid, var)].add(rh)
    for rec in matched_records_b:
        tid = str(rec.get("test_id") or "")
        var = str(rec.get("variant") or "default")
        for mo in rec.get("metric_observations") or ():
            if isinstance(mo, Mapping) and mo.get("metric") and _optional_str(mo.get("rubric_hash")):
                mn = str(mo["metric"])
                rh = str(mo["rubric_hash"])
                obs_rubric_b[mn].add(rh)
                obs_rubric_by_tv_b[(mn, tid, var)].add(rh)

    rubrics_a = judge_a.get("rubric_hashes") or {}
    rubrics_b = judge_b.get("rubric_hashes") or {}

    metric_comparisons: dict[str, MetricComparisonRow] = {}
    regression_signals: list[RegressionSignal] = []

    def _check_judge_metric_compat(mname: str) -> str | None:
        if not judge_config_compat:
            return ",".join(judge_mismatches)
        if mname.startswith("judge-"):
            # 1. Global manifest rubric hashes (when declared for this metric) must match exactly.
            man_a = rubrics_a.get(mname)
            man_b = rubrics_b.get(mname)
            if (man_a is not None or man_b is not None) and man_a != man_b:
                return "rubric_hash_mismatch"
            # 2. Within a single (metric, test_id, variant), mid-series rubric drift is forbidden.
            for (mn, _tid, _var), rset in obs_rubric_by_tv_a.items():
                if mn == mname and len(rset) > 1:
                    return "mixed_rubric_hash_within_series"
            for (mn, _tid, _var), rset in obs_rubric_by_tv_b.items():
                if mn == mname and len(rset) > 1:
                    return "mixed_rubric_hash_within_series"
            # 3. For global-rubric metrics (declared in manifest), reject multiple distinct hashes across series.
            if (man_a is not None or man_b is not None) and (
                len(obs_rubric_a[mname]) > 1 or len(obs_rubric_b[mname]) > 1
            ):
                return "mixed_rubric_hash_within_series"
        return None

    for mname in sorted(observed_metrics):
        cat = _metric_category_for_comparison(mname)
        excl_reason: str | None = None
        if mname.startswith("judge-") or mname == "e2e":
            excl_reason = _check_judge_metric_compat(mname)

        full_a = _extract_summary_metric_value(cycle_a.summary, mname)
        full_b = _extract_summary_metric_value(cycle_b.summary, mname)
        thresh = PRIMARY_METRIC_THRESHOLDS.get(mname) if cat != "diagnostic" else None
        target = thresh["target"] if thresh else None
        abs_alert = thresh["absolute_alert"] if thresh else None

        if excl_reason is not None:
            exclusions.append(
                ComparisonExclusion(
                    scope="metric",
                    key=mname,
                    metric=mname,
                    reason=excl_reason,
                    cycle_a_value=rubrics_a.get(mname) if "rubric" in excl_reason else judge_a,
                    cycle_b_value=rubrics_b.get(mname) if "rubric" in excl_reason else judge_b,
                )
            )
            metric_comparisons[mname] = MetricComparisonRow(
                metric=mname,
                category=cat,
                comparable=False,
                exclusion_reason=excl_reason,
                numerator_a=0,
                denominator_a=0,
                value_a=None,
                numerator_b=0,
                denominator_b=0,
                value_b=None,
                full_value_a=full_a,
                full_value_b=full_b,
                delta_pp=None,
                target=target,
                absolute_alert=abs_alert,
                meets_target_a=(round(full_a, 12) >= target) if (full_a is not None and target is not None) else None,
                meets_target_b=(round(full_b, 12) >= target) if (full_b is not None and target is not None) else None,
                drop_gt_5pp=False,
                below_31_alert_b=False,
                regression_signal=False,
                signal_action="none",
            )
            continue

        # Paired unit intersection for THIS metric: only (test_id, repeat) units where BOTH A & B
        # produced observations for `mname` (and for judge-* metrics, per-variant rubric hashes match).
        unit_vars_a: dict[tuple[str, int], set[str]] = defaultdict(set)
        unit_vars_b: dict[tuple[str, int], set[str]] = defaultdict(set)
        unit_rubrics_a: dict[tuple[str, int, str], set[str]] = defaultdict(set)
        unit_rubrics_b: dict[tuple[str, int, str], set[str]] = defaultdict(set)
        for rec in leaf_records_a:
            uk = (str(rec.get("test_id") or ""), int(rec.get("repeat") or 1))
            var = str(rec.get("variant") or "default")
            for mo in rec.get("metric_observations") or ():
                if isinstance(mo, Mapping) and not mo.get("is_e2e_diagnostic_link") and str(mo.get("metric")) == mname:
                    unit_vars_a[uk].add(var)
                    rh_opt = _optional_str(mo.get("rubric_hash"))
                    if rh_opt is not None:
                        unit_rubrics_a[(uk[0], uk[1], var)].add(rh_opt)
        for rec in leaf_records_b:
            uk = (str(rec.get("test_id") or ""), int(rec.get("repeat") or 1))
            var = str(rec.get("variant") or "default")
            for mo in rec.get("metric_observations") or ():
                if isinstance(mo, Mapping) and not mo.get("is_e2e_diagnostic_link") and str(mo.get("metric")) == mname:
                    unit_vars_b[uk].add(var)
                    rh_opt = _optional_str(mo.get("rubric_hash"))
                    if rh_opt is not None:
                        unit_rubrics_b[(uk[0], uk[1], var)].add(rh_opt)

        paired_unit_keys: set[tuple[str, int]] = set()
        rubric_mismatch_units = 0
        for uk in sorted(set(unit_vars_a.keys()) & set(unit_vars_b.keys())):
            if mname.startswith("judge-"):
                common_vars = unit_vars_a[uk] & unit_vars_b[uk]
                var_mismatch = False
                for v in common_vars:
                    ra_set = unit_rubrics_a.get((uk[0], uk[1], v), set())
                    rb_set = unit_rubrics_b.get((uk[0], uk[1], v), set())
                    if ra_set and rb_set and ra_set != rb_set:
                        var_mismatch = True
                        exclusions.append(
                            ComparisonExclusion(
                                scope="metric",
                                key=f"{mname}:{uk[0]}:{v}#r{uk[1]}",
                                metric=mname,
                                reason="rubric_hash_mismatch",
                                cycle_a_value=sorted(ra_set),
                                cycle_b_value=sorted(rb_set),
                            )
                        )
                if var_mismatch:
                    rubric_mismatch_units += 1
                    continue
            paired_unit_keys.add(uk)

        req_vars_for_metric: dict[tuple[str, int], list[str]] = {
            uk: sorted(unit_vars_a[uk] | unit_vars_b[uk]) for uk in paired_unit_keys
        }
        paired_records_a = [
            rec
            for rec in leaf_records_a
            if (str(rec.get("test_id") or ""), int(rec.get("repeat") or 1)) in paired_unit_keys
        ]
        paired_records_b = [
            rec
            for rec in leaf_records_b
            if (str(rec.get("test_id") or ""), int(rec.get("repeat") or 1)) in paired_unit_keys
        ]

        num_a, den_a, val_a, _inc_a = _compute_metric_share_from_records(
            paired_records_a, mname, required_variants_by_unit=req_vars_for_metric
        )
        num_b, den_b, val_b, _inc_b = _compute_metric_share_from_records(
            paired_records_b, mname, required_variants_by_unit=req_vars_for_metric
        )
        delta_pp, drop_gt_5pp, below_31, has_sig = _compute_regression_flags(mname, cat, val_a, val_b)
        row_excl = (
            None
            if (den_a > 0 and den_b > 0)
            else ("rubric_hash_mismatch" if rubric_mismatch_units > 0 else "no_comparable_observations")
        )

        metric_comparisons[mname] = MetricComparisonRow(
            metric=mname,
            category=cat,
            comparable=(den_a > 0 and den_b > 0),
            exclusion_reason=row_excl,
            numerator_a=num_a,
            denominator_a=den_a,
            value_a=val_a,
            numerator_b=num_b,
            denominator_b=den_b,
            value_b=val_b,
            full_value_a=full_a if full_a is not None else val_a,
            full_value_b=full_b if full_b is not None else val_b,
            delta_pp=delta_pp,
            target=target,
            absolute_alert=abs_alert,
            meets_target_a=(round(val_a, 12) >= target) if (val_a is not None and target is not None) else None,
            meets_target_b=(round(val_b, 12) >= target) if (val_b is not None and target is not None) else None,
            drop_gt_5pp=drop_gt_5pp,
            below_31_alert_b=below_31,
            regression_signal=has_sig,
            signal_action="signal_for_team_review" if has_sig else "none",
        )
        if has_sig:
            regression_signals.append(
                RegressionSignal(
                    metric=mname,
                    drop_gt_5pp=drop_gt_5pp,
                    below_31_alert=below_31,
                    value_a=val_a,
                    value_b=val_b,
                    delta_pp=delta_pp,
                    absolute_alert_threshold=abs_alert,
                )
            )

    # Recompute format metrics (fmt-json, fmt-schema, tool-call-validity) strictly over whole-leaf
    # matched observations (identical executed variant set per (test_id, repeat), aligned with E17/E18).
    events_matched_a: list[BaselineEvent] = []
    events_matched_b: list[BaselineEvent] = []
    for idx_r, rec in enumerate(matched_records_a):
        uk = (str(rec.get("test_id") or ""), int(rec.get("repeat") or 1))
        if executed_vars_a[uk] != executed_vars_b[uk]:
            continue
        for ev_raw in rec.get("new_events") or rec.get("events") or ():
            if isinstance(ev_raw, Mapping):
                events_matched_a.append(normalize_baseline_event(ev_raw, default_index=idx_r))
    for idx_r, rec in enumerate(matched_records_b):
        uk = (str(rec.get("test_id") or ""), int(rec.get("repeat") or 1))
        if executed_vars_a[uk] != executed_vars_b[uk]:
            continue
        for ev_raw in rec.get("new_events") or rec.get("events") or ():
            if isinstance(ev_raw, Mapping):
                events_matched_b.append(normalize_baseline_event(ev_raw, default_index=idx_r))

    fmt_acc_a = summarize_model_calls(events_matched_a).candidate_format
    fmt_acc_b = summarize_model_calls(events_matched_b).candidate_format

    for fm_name, na, va, nb, vb in (
        ("fmt-json", fmt_acc_a.fmt_json_numerator, fmt_acc_a.fmt_json_value, fmt_acc_b.fmt_json_numerator, fmt_acc_b.fmt_json_value),
        ("fmt-schema", fmt_acc_a.fmt_schema_numerator, fmt_acc_a.fmt_schema_value, fmt_acc_b.fmt_schema_numerator, fmt_acc_b.fmt_schema_value),
        ("tool-call-validity", fmt_acc_a.tool_call_valid_numerator, fmt_acc_a.tool_call_valid_value, fmt_acc_b.tool_call_valid_numerator, fmt_acc_b.tool_call_valid_value),
    ):
        # Fallback to summary rows when matched_records have no embedded events (synthetic summary-only fixtures)
        da = fmt_acc_a.denominator
        db = fmt_acc_b.denominator
        if da == 0 and db == 0:
            row_a = summary_a.format_metrics.get(fm_name) if isinstance(summary_a.format_metrics.get(fm_name), Mapping) else None
            row_b = summary_b.format_metrics.get(fm_name) if isinstance(summary_b.format_metrics.get(fm_name), Mapping) else None
            if row_a is not None and row_b is not None:
                na = int(row_a.get("numerator", 0))
                da = int(row_a.get("denominator") or 0)
                va = float(row_a["value"]) if isinstance(row_a.get("value"), (int, float)) else None
                nb = int(row_b.get("numerator", 0))
                db = int(row_b.get("denominator") or 0)
                vb = float(row_b["value"]) if isinstance(row_b.get("value"), (int, float)) else None
        if da == 0 and db == 0:
            continue

        thresh = PRIMARY_METRIC_THRESHOLDS[fm_name]
        delta_pp, drop_gt_5pp, below_31, has_sig = _compute_regression_flags(fm_name, "format", va, vb)
        sum_row_a = summary_a.format_metrics.get(fm_name) if isinstance(summary_a.format_metrics.get(fm_name), Mapping) else None
        sum_row_b = summary_b.format_metrics.get(fm_name) if isinstance(summary_b.format_metrics.get(fm_name), Mapping) else None
        full_va = (
            float(sum_row_a["value"])
            if (sum_row_a is not None and isinstance(sum_row_a.get("value"), (int, float)))
            else (None if (sum_row_a is not None and "value" in sum_row_a and sum_row_a["value"] is None) else va)
        )
        full_vb = (
            float(sum_row_b["value"])
            if (sum_row_b is not None and isinstance(sum_row_b.get("value"), (int, float)))
            else (None if (sum_row_b is not None and "value" in sum_row_b and sum_row_b["value"] is None) else vb)
        )
        metric_comparisons[fm_name] = MetricComparisonRow(
            metric=fm_name,
            category="format",
            comparable=(da > 0 and db > 0),
            exclusion_reason=None if (da > 0 and db > 0) else "no_comparable_observations",
            numerator_a=na,
            denominator_a=da,
            value_a=va,
            numerator_b=nb,
            denominator_b=db,
            value_b=vb,
            full_value_a=full_va,
            full_value_b=full_vb,
            delta_pp=delta_pp,
            target=thresh["target"],
            absolute_alert=thresh["absolute_alert"],
            meets_target_a=(round(va, 12) >= thresh["target"]) if va is not None else None,
            meets_target_b=(round(vb, 12) >= thresh["target"]) if vb is not None else None,
            drop_gt_5pp=drop_gt_5pp,
            below_31_alert_b=below_31,
            regression_signal=has_sig,
            signal_action="signal_for_team_review" if has_sig else "none",
        )
        if has_sig:
            regression_signals.append(
                RegressionSignal(
                    metric=fm_name,
                    drop_gt_5pp=drop_gt_5pp,
                    below_31_alert=below_31,
                    value_a=va,
                    value_b=vb,
                    delta_pp=delta_pp,
                    absolute_alert_threshold=thresh["absolute_alert"],
                )
            )

    # Check if also evaluating summary-only primary metrics when observations had no metric_observations
    if not observed_metrics and (summary_a.primary_metrics or summary_b.primary_metrics):
        all_sum_metrics = sorted(
            set(summary_a.primary_metrics.keys())
            | set(summary_b.primary_metrics.keys())
            | set(summary_a.e2e_metrics.keys())
            | set(summary_b.e2e_metrics.keys())
        )
        for mname in all_sum_metrics:
            if mname in metric_comparisons:
                continue
            cat = _metric_category_for_comparison(mname)
            excl_reason = _check_judge_metric_compat(mname) if (mname.startswith("judge-") or mname == "e2e") else None
            ra = summary_a.primary_metrics.get(mname) or summary_a.e2e_metrics.get(mname) or {}
            rb = summary_b.primary_metrics.get(mname) or summary_b.e2e_metrics.get(mname) or {}
            va = float(ra["value"]) if isinstance(ra.get("value"), (int, float)) else None
            vb = float(rb["value"]) if isinstance(rb.get("value"), (int, float)) else None
            thresh = PRIMARY_METRIC_THRESHOLDS.get(mname) if cat != "diagnostic" else None
            target = thresh["target"] if thresh else None
            abs_alert = thresh["absolute_alert"] if thresh else None
            if excl_reason is not None:
                exclusions.append(ComparisonExclusion("metric", mname, mname, excl_reason))
                metric_comparisons[mname] = MetricComparisonRow(
                    metric=mname,
                    category=cat,
                    comparable=False,
                    exclusion_reason=excl_reason,
                    numerator_a=0,
                    denominator_a=0,
                    value_a=None,
                    numerator_b=0,
                    denominator_b=0,
                    value_b=None,
                    full_value_a=va,
                    full_value_b=vb,
                    delta_pp=None,
                    target=target,
                    absolute_alert=abs_alert,
                    meets_target_a=(round(va, 12) >= target) if (va is not None and target is not None) else None,
                    meets_target_b=(round(vb, 12) >= target) if (vb is not None and target is not None) else None,
                    drop_gt_5pp=False,
                    below_31_alert_b=False,
                    regression_signal=False,
                    signal_action="none",
                )
                continue
            delta_pp, drop_gt_5pp, below_31, has_sig = _compute_regression_flags(mname, cat, va, vb)
            metric_comparisons[mname] = MetricComparisonRow(
                metric=mname,
                category=cat,
                comparable=(va is not None and vb is not None),
                exclusion_reason=None if (va is not None and vb is not None) else "incomplete_metric_in_summary",
                numerator_a=int(ra.get("numerator", 0)),
                denominator_a=int(ra.get("denominator", 0)),
                value_a=va,
                numerator_b=int(rb.get("numerator", 0)),
                denominator_b=int(rb.get("denominator", 0)),
                value_b=vb,
                full_value_a=va,
                full_value_b=vb,
                delta_pp=delta_pp,
                target=target,
                absolute_alert=abs_alert,
                meets_target_a=(round(va, 12) >= target) if (va is not None and target is not None) else None,
                meets_target_b=(round(vb, 12) >= target) if (vb is not None and target is not None) else None,
                drop_gt_5pp=drop_gt_5pp,
                below_31_alert_b=below_31,
                regression_signal=has_sig,
                signal_action="signal_for_team_review" if has_sig else "none",
            )
            if has_sig:
                regression_signals.append(
                    RegressionSignal(
                        metric=mname,
                        drop_gt_5pp=drop_gt_5pp,
                        below_31_alert=below_31,
                        value_a=va,
                        value_b=vb,
                        delta_pp=delta_pp,
                        absolute_alert_threshold=abs_alert,
                    )
                )

    # E-F12 / RD-007 equal_weight_comparison over common hash-matched tests when available
    equal_weight_comparison: dict[str, dict[str, Any]] = {}
    has_summary_eq_a = isinstance(cycle_a.summary.get("equal_weight_metrics"), Mapping) and bool(
        cycle_a.summary.get("equal_weight_metrics")
    )
    has_summary_eq_b = isinstance(cycle_b.summary.get("equal_weight_metrics"), Mapping) and bool(
        cycle_b.summary.get("equal_weight_metrics")
    )
    if has_summary_eq_a or has_summary_eq_b or (not sched_a.is_legacy_default) or (not sched_b.is_legacy_default):
        has_obs_metrics_a = any(bool(rec.get("metric_observations")) for rec in sched_obs_a)
        has_obs_metrics_b = any(bool(rec.get("metric_observations")) for rec in sched_obs_b)
        eq_a = (
            compute_equal_weight_metrics(sched_obs_a, schedule=sched_a)
            if has_obs_metrics_a
            else {
                str(k): dict(v)
                for k, v in _as_mapping(cycle_a.summary.get("equal_weight_metrics")).items()
                if isinstance(v, Mapping)
            }
        )
        eq_b = (
            compute_equal_weight_metrics(sched_obs_b, schedule=sched_b)
            if has_obs_metrics_b
            else {
                str(k): dict(v)
                for k, v in _as_mapping(cycle_b.summary.get("equal_weight_metrics")).items()
                if isinstance(v, Mapping)
            }
        )

        # Build test_hash index from scheduled observations & manifest.selection.selected_leaves
        def _test_hash_index(cycle: EvalCycleData, records: Sequence[Mapping[str, Any]]) -> dict[str, str]:
            idx_map: dict[str, str] = {}
            for rec in records:
                tid_s = str(rec.get("test_id") or "")
                th_s = _optional_str(rec.get("test_hash"))
                if tid_s and th_s and tid_s not in idx_map:
                    idx_map[tid_s] = th_s
            sel_leaves = _as_mapping(cycle.manifest.get("selection")).get("selected_leaves")
            if isinstance(sel_leaves, Sequence) and not isinstance(sel_leaves, (str, bytes)):
                for leaf in sel_leaves:
                    if isinstance(leaf, Mapping):
                        leaf_tid = _optional_str(leaf.get("test_id"))
                        leaf_th = _optional_str(leaf.get("test_hash"))
                        if leaf_tid and leaf_th and leaf_tid not in idx_map:
                            idx_map[leaf_tid] = leaf_th
            return idx_map

        thash_a_map = _test_hash_index(cycle_a, sched_obs_a)
        thash_b_map = _test_hash_index(cycle_b, sched_obs_b)

        for mname in sorted(set(eq_a.keys()) & set(eq_b.keys())):
            excl_reason = (
                _check_judge_metric_compat(mname) if (mname.startswith("judge-") or mname == "e2e") else None
            )
            if excl_reason is not None:
                equal_weight_comparison[mname] = {
                    "metric": mname,
                    "aggregation": "equal_weight_by_test",
                    "comparable": False,
                    "exclusion_reason": excl_reason,
                    "common_tests": 0,
                    "complete_tests_a": 0,
                    "complete_tests_b": 0,
                    "value_a": None,
                    "confirmed_value_a": None,
                    "value_b": None,
                    "confirmed_value_b": None,
                    "delta_pp": None,
                    "by_test": [],
                }
                continue

            raw_bt_a = eq_a[mname].get("by_test")
            raw_bt_b = eq_b[mname].get("by_test")
            if not isinstance(raw_bt_a, Sequence) or isinstance(raw_bt_a, (str, bytes)):
                continue
            if not isinstance(raw_bt_b, Sequence) or isinstance(raw_bt_b, (str, bytes)):
                continue
            by_tid_a: dict[str, Mapping[str, Any]] = {
                str(item["test_id"]): item
                for item in raw_bt_a
                if isinstance(item, Mapping) and item.get("test_id")
            }
            by_tid_b: dict[str, Mapping[str, Any]] = {
                str(item["test_id"]): item
                for item in raw_bt_b
                if isinstance(item, Mapping) and item.get("test_id")
            }

            common_by_test: list[dict[str, Any]] = []
            rates_a: list[float] = []
            rates_b: list[float] = []
            for tid in sorted(set(by_tid_a.keys()) & set(by_tid_b.keys())):
                ha = thash_a_map.get(tid)
                hb = thash_b_map.get(tid)
                if ha is not None and hb is not None and ha != hb:
                    continue
                if mname.startswith("judge-"):
                    rub_a_tid = {
                        rh
                        for (mn, t_k, _v), rset in obs_rubric_by_tv_a.items()
                        if mn == mname and t_k == tid
                        for rh in rset
                    }
                    rub_b_tid = {
                        rh
                        for (mn, t_k, _v), rset in obs_rubric_by_tv_b.items()
                        if mn == mname and t_k == tid
                        for rh in rset
                    }
                    if rub_a_tid and rub_b_tid and rub_a_tid != rub_b_tid:
                        continue
                eq_row_a = by_tid_a[tid]
                eq_row_b = by_tid_b[tid]
                pa = eq_row_a.get("test_pass_rate")
                pb = eq_row_b.get("test_pass_rate")
                fa = float(pa) if isinstance(pa, (int, float)) and not isinstance(pa, bool) else None
                fb = float(pb) if isinstance(pb, (int, float)) and not isinstance(pb, bool) else None
                if fa is not None:
                    rates_a.append(fa)
                if fb is not None:
                    rates_b.append(fb)
                common_by_test.append(
                    {
                        "test_id": tid,
                        "planned_repeats_a": eq_row_a.get("planned_repeats"),
                        "planned_repeats_b": eq_row_b.get("planned_repeats"),
                        "test_pass_rate_a": fa,
                        "test_pass_rate_b": fb,
                        "delta_pp": ((fb - fa) * 100.0) if (fa is not None and fb is not None) else None,
                    }
                )

            n_common = len(common_by_test)
            comp_a = len(rates_a)
            comp_b = len(rates_b)
            conf_a = (sum(rates_a) / comp_a) if comp_a > 0 else None
            conf_b = (sum(rates_b) / comp_b) if comp_b > 0 else None
            eq_va = conf_a if (n_common > 0 and comp_a == n_common) else None
            eq_vb = conf_b if (n_common > 0 and comp_b == n_common) else None
            eq_delta = ((eq_vb - eq_va) * 100.0) if (eq_va is not None and eq_vb is not None) else None
            equal_weight_comparison[mname] = {
                "metric": mname,
                "aggregation": "equal_weight_by_test",
                "comparable": n_common > 0,
                "exclusion_reason": None if n_common > 0 else "no_comparable_tests",
                "common_tests": n_common,
                "complete_tests_a": comp_a,
                "complete_tests_b": comp_b,
                "value_a": eq_va,
                "confirmed_value_a": conf_a,
                "value_b": eq_vb,
                "confirmed_value_b": conf_b,
                "delta_pp": eq_delta,
                "by_test": common_by_test,
            }

    if len(comparable_keys) == 0 and (obs_a_map or obs_b_map):
        incompat_reasons.append("empty_comparable_intersection")

    canonical_pair = summary_a.canonical_compatible and summary_b.canonical_compatible
    comparable = (
        series_a.series_valid
        and series_b.series_valid
        and prompt_hashes_match
        and gpu_source_compat
        and (len(comparable_keys) > 0 or (not obs_a_map and not obs_b_map))
    )

    return CycleComparisonReport(
        cycle_a_id=cycle_a.run_id,
        cycle_b_id=cycle_b.run_id,
        comparable=comparable,
        canonical_pair=canonical_pair,
        incompatibility_reasons=tuple(incompat_reasons),
        series_a=series_a,
        series_b=series_b,
        summary_a=summary_a,
        summary_b=summary_b,
        prompt_hashes_match=prompt_hashes_match,
        differing_prompt_roles=differing_roles,
        gpu_source_compatible=gpu_source_compat,
        gpu_source_a=gpu_src_a,
        gpu_source_b=gpu_src_b,
        judge_config_compatible=judge_config_compat,
        judge_mismatch_reasons=tuple(judge_mismatches),
        comparable_keys=tuple(comparable_keys),
        excluded_items=tuple(exclusions),
        metric_comparisons=metric_comparisons,
        regression_signals=tuple(regression_signals),
        schedule_diff=schedule_diff,
        equal_weight_comparison=equal_weight_comparison,
    )


# ---------------------------------------------------------------------------
# Subsystem E: I12 ADR 008 Structured Decision Evaluator & Russian Markdown Renderer
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RollbackBuildSpec:
    """Previous accepted build metadata retained for §8 rollback readiness."""

    model_tag: str
    runtime_tag_digest: str | None
    gguf_sha256: str
    modelfile_path: str
    modelfile_sha256: str
    ollama_version: str
    role_prompt_hashes: dict[str, str] = field(default_factory=dict)
    run_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Adr008DecisionReport:
    """Structured ADR 008 baseline model selection decision (I12 + RD-006)."""

    decision_status: DecisionStatus
    recommended_candidate: str | None
    recommended_model_tag: str | None
    recommended_run_id: str | None
    candidates: tuple[CandidateBaselineSummary, ...]
    canonical_candidates: tuple[str, ...]
    diagnostic_only_candidates: tuple[str, ...]
    comparison: CycleComparisonReport | None
    rationale: str
    tradeoff_rationale: str | None
    missing_evidence: tuple[str, ...]
    regression_signals: tuple[RegressionSignal, ...]
    regression_signal_detected: bool
    signal_policy: Literal["signal_for_team_review"] = "signal_for_team_review"
    auto_rollback: Literal[False] = False
    section_82_complications: tuple[str, ...] = ()
    previous_accepted_build: RollbackBuildSpec | None = None
    author_interface: str = ADR008_INTERFACE_AUTHOR
    coauthor_slot: str = ADR008_COAUTHOR_SLOT

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_status": self.decision_status,
            "recommended_candidate": self.recommended_candidate,
            "recommended_model_tag": self.recommended_model_tag,
            "recommended_run_id": self.recommended_run_id,
            "canonical_candidates": list(self.canonical_candidates),
            "diagnostic_only_candidates": list(self.diagnostic_only_candidates),
            "candidates": [c.to_dict() for c in self.candidates],
            "comparison": self.comparison.to_dict() if self.comparison else None,
            "rationale": self.rationale,
            "tradeoff_rationale": self.tradeoff_rationale,
            "missing_evidence": list(self.missing_evidence),
            "regression_signals": [s.to_dict() for s in self.regression_signals],
            "regression_signal_detected": self.regression_signal_detected,
            "signal_policy": self.signal_policy,
            "auto_rollback": False,
            "section_82_complications": list(self.section_82_complications),
            "previous_accepted_build": (
                self.previous_accepted_build.to_dict() if self.previous_accepted_build else None
            ),
            "author_interface": self.author_interface,
            "coauthor_slot": self.coauthor_slot,
        }


def _collect_candidate_missing_evidence(cand: CandidateBaselineSummary) -> list[str]:
    missing: list[str] = []
    cid = cand.candidate_id

    if not cand.integrity.series_valid:
        missing.append(f"{cid}:mixed_configuration_series")

    # Check primary & e2e metrics completeness
    all_primary = {**cand.primary_metrics, **cand.e2e_metrics}
    if not all_primary:
        missing.append(f"{cid}:missing_primary_eval_metrics")
    else:
        for mname, row in sorted(all_primary.items()):
            if not isinstance(row, Mapping):
                continue
            if row.get("value") is None or int(row.get("incomplete", 0)) > 0:
                reason = row.get("reason") or "incomplete_metric"
                missing.append(f"{cid}:incomplete_metric:{mname}({reason})")

    # Check format metrics completeness (fmt-json & fmt-schema separately)
    for fm in ("fmt-json", "fmt-schema"):
        frow = cand.format_metrics.get(fm)
        if not isinstance(frow, Mapping) or frow.get("value") is None:
            missing.append(f"{cid}:missing_or_incomplete_format_metric:{fm}")

    # System outcomes incomplete/blocking check
    sys_sec = cand.system_outcomes
    if bool(sys_sec.get("release_incomplete", False)) or int(sys_sec.get("incomplete", 0)) > 0:
        missing.append(f"{cid}:incomplete_system_tests")
    if bool(sys_sec.get("release_blocked", False)) or int(sys_sec.get("failed", 0)) > 0:
        missing.append(f"{cid}:failed_blocking_system_tests")

    # I11 minimal-path latency check
    if cand.latency.minimal_path.sample_size == 0:
        missing.append(f"{cid}:missing_minimal_path_latency")
    elif not cand.latency.minimal_path.coverage_complete:
        missing.append(f"{cid}:incomplete_minimal_path_intervals({cand.latency.minimal_path.incomplete_count})")

    # I11 measured GPU occupancy check (Invariant 6)
    if not cand.gpu_cost.coverage_complete or cand.gpu_cost.total_gpu_seconds is None:
        missing.append(f"{cid}:incomplete_measured_gpu_occupancy({cand.gpu_cost.cost_status})")

    return missing


def _suggest_section_82_complications(cand: CandidateBaselineSummary) -> tuple[str, ...]:
    suggestions: list[str] = []
    for fm in ("fmt-json", "fmt-schema", "tool-call-validity"):
        frow = cand.format_metrics.get(fm)
        if isinstance(frow, Mapping) and isinstance(frow.get("value"), (int, float)) and float(frow["value"]) < 0.99:
            suggestions.append(
                "§8.2 #2: Ограничение формата вызова (constrained decoding) — валидность вызовов ниже 99%"
            )
            break
    hc = cand.primary_metrics.get("local-handle-choice")
    if isinstance(hc, Mapping) and isinstance(hc.get("value"), (int, float)) and float(hc["value"]) < 0.90:
        suggestions.append(
            "§8.2 #1: Двухступенчатая подача каталога ручек — local-handle-choice ниже цели 90%"
        )
    all_primary = {**cand.primary_metrics, **cand.e2e_metrics}
    below_targets = [
        m
        for m, r in sorted(all_primary.items())
        if isinstance(r, Mapping)
        and isinstance(r.get("value"), (int, float))
        and m in PRIMARY_METRIC_THRESHOLDS
        and float(r["value"]) < PRIMARY_METRIC_THRESHOLDS[m]["target"]
    ]
    if len(below_targets) >= 2:
        suggestions.append(
            "§8.2 #3: Проверить английские инструкции промптов с сохранением русских ответов "
            f"(ниже §3.1: {', '.join(below_targets[:5])})"
        )
    return tuple(suggestions)


def _candidate_quality_score(cand: CandidateBaselineSummary) -> tuple[int, float]:
    """Return ``(targets_met_count, mean_primary_value)`` across §7.2 primary + e2e + format shares."""
    vals: list[float] = []
    targets_met = 0
    combined: dict[str, Any] = {**cand.primary_metrics, **cand.e2e_metrics}
    for fm in ("fmt-json", "fmt-schema"):
        if fm in cand.format_metrics:
            combined[fm] = cand.format_metrics[fm]
    for mname, row in combined.items():
        if not isinstance(row, Mapping):
            continue
        val = row.get("value")
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            fval = float(val)
            vals.append(fval)
            thresh = PRIMARY_METRIC_THRESHOLDS.get(mname)
            if thresh is not None and round(fval, 12) >= thresh["target"]:
                targets_met += 1
    mean_val = (sum(vals) / len(vals)) if vals else 0.0
    return (targets_met, mean_val)


def evaluate_adr008_decision(
    cycle_a: EvalCycleData,
    cycle_b: EvalCycleData | None = None,
    *,
    hourly_rate_usd: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    currency: str = DEFAULT_GPU_RATE_CURRENCY,
    rate_source: str | None = DEFAULT_GPU_RATE_SOURCE,
    previous_accepted_build: RollbackBuildSpec | None = None,
    prefer_criterion: Literal["quality", "latency"] = "quality",
) -> Adr008DecisionReport:
    """Evaluate ADR 008 recommendation across all 4 regimes (recommended, tradeoff, single_compatible, deferred)."""
    if cycle_b is None:
        cand_a = analyze_eval_cycle(
            cycle_a,
            hourly_rate_usd=hourly_rate_usd,
            currency=currency,
            rate_source=rate_source,
        )
        missing = _collect_candidate_missing_evidence(cand_a)
        if not cand_a.canonical_compatible:
            missing.append(f"{cand_a.candidate_id}:not_canonically_compatible({cand_a.diagnostic_reason})")
        if missing:
            return Adr008DecisionReport(
                decision_status="deferred",
                recommended_candidate=None,
                recommended_model_tag=None,
                recommended_run_id=None,
                candidates=(cand_a,),
                canonical_candidates=(cand_a.candidate_id,) if cand_a.canonical_compatible else (),
                diagnostic_only_candidates=(cand_a.candidate_id,) if cand_a.is_diagnostic_only else (),
                comparison=None,
                rationale="Выбор сборки отложен: отсутствуют обязательные свидетельства для канонического кандидата.",
                tradeoff_rationale=None,
                missing_evidence=tuple(missing),
                regression_signals=(),
                regression_signal_detected=False,
                section_82_complications=_suggest_section_82_complications(cand_a),
                previous_accepted_build=previous_accepted_build,
            )
        return Adr008DecisionReport(
            decision_status="recommended_single_compatible",
            recommended_candidate=cand_a.candidate_id,
            recommended_model_tag=cand_a.model_tag,
            recommended_run_id=cand_a.run_id,
            candidates=(cand_a,),
            canonical_candidates=(cand_a.candidate_id,),
            diagnostic_only_candidates=(),
            comparison=None,
            rationale=(
                f"Рекомендована единственная канонически совместимая сборка {cand_a.display_name} "
                f"({cand_a.model_tag}, цикл {cand_a.run_id}) с полным комплектом замеров I-5/I-6."
            ),
            tradeoff_rationale=None,
            missing_evidence=(),
            regression_signals=(),
            regression_signal_detected=False,
            section_82_complications=_suggest_section_82_complications(cand_a),
            previous_accepted_build=previous_accepted_build,
        )

    comparison = compare_eval_cycles(
        cycle_a,
        cycle_b,
        hourly_rate_usd=hourly_rate_usd,
        currency=currency,
        rate_source=rate_source,
    )
    cand_a = comparison.summary_a
    cand_b = comparison.summary_b
    canonical_list = tuple(c.candidate_id for c in (cand_a, cand_b) if c.canonical_compatible)
    diagnostic_list = tuple(c.candidate_id for c in (cand_a, cand_b) if c.is_diagnostic_only)
    reg_signals = comparison.regression_signals

    # Regime 3 (RD-006): Exactly one canonical compatible candidate + one flagged diagnostic-only candidate!
    if len(canonical_list) == 1 and len(diagnostic_list) == 1:
        canon = cand_a if cand_a.canonical_compatible else cand_b
        diag = cand_b if cand_a.canonical_compatible else cand_a
        missing = _collect_candidate_missing_evidence(canon)
        if missing:
            return Adr008DecisionReport(
                decision_status="deferred",
                recommended_candidate=None,
                recommended_model_tag=None,
                recommended_run_id=None,
                candidates=(cand_a, cand_b),
                canonical_candidates=canonical_list,
                diagnostic_only_candidates=diagnostic_list,
                comparison=comparison,
                rationale=(
                    f"Выбор отложен: единственный канонически совместимый кандидат {canon.display_name} "
                    f"имеет неполные обязательные данные; серия {diag.display_name} помечена как "
                    "неканоническая диагностическая и не может его заменить."
                ),
                tradeoff_rationale=None,
                missing_evidence=tuple(missing),
                regression_signals=reg_signals,
                regression_signal_detected=bool(reg_signals),
                section_82_complications=_suggest_section_82_complications(canon),
                previous_accepted_build=previous_accepted_build,
            )

        diag_note = diag.diagnostic_reason or "несовместимость профиля I-5 (§4.4 / ADR 009)"
        return Adr008DecisionReport(
            decision_status="recommended_single_compatible",
            recommended_candidate=canon.candidate_id,
            recommended_model_tag=canon.model_tag,
            recommended_run_id=canon.run_id,
            candidates=(cand_a, cand_b),
            canonical_candidates=canonical_list,
            diagnostic_only_candidates=diagnostic_list,
            comparison=comparison,
            rationale=(
                f"По стратегии RD-006 рекомендована единственная канонически совместимая сборка "
                f"{canon.display_name} ({canon.model_tag}, прогон {canon.run_id}). "
                f"Серия {diag.display_name} ({diag.model_tag}, прогон {diag.run_id}) зафиксирована "
                f"строго как неканоническая диагностическая из-за несовместимости I-5 ({diag_note}) "
                "и не приравнивается к каноническому сопоставлению."
            ),
            tradeoff_rationale=(
                f"Диагностическая серия {diag.display_name} сохранена для инженерной видимости "
                "(VRAM и скорость), однако выбор в baseline ограничен канонически совместимой "
                f"сборкой {canon.display_name} до отдельного контролируемого цикла §8."
            ),
            missing_evidence=(),
            regression_signals=reg_signals,
            regression_signal_detected=bool(reg_signals),
            section_82_complications=_suggest_section_82_complications(canon),
            previous_accepted_build=previous_accepted_build,
        )

    # Both candidates diagnostic/incompatible -> deferred!
    if len(canonical_list) == 0:
        missing = [
            f"{cand_a.candidate_id}:not_canonically_compatible({cand_a.diagnostic_reason})",
            f"{cand_b.candidate_id}:not_canonically_compatible({cand_b.diagnostic_reason})",
        ]
        return Adr008DecisionReport(
            decision_status="deferred",
            recommended_candidate=None,
            recommended_model_tag=None,
            recommended_run_id=None,
            candidates=(cand_a, cand_b),
            canonical_candidates=(),
            diagnostic_only_candidates=diagnostic_list,
            comparison=comparison,
            rationale="Выбор отложен: ни одна из представленных сборок не прошла проверку канонической совместимости I-5.",
            tradeoff_rationale=None,
            missing_evidence=tuple(missing),
            regression_signals=reg_signals,
            regression_signal_detected=bool(reg_signals),
            section_82_complications=(),
            previous_accepted_build=previous_accepted_build,
        )

    # Two canonical candidates: verify full comparability & evidence completeness
    missing_all: list[str] = []
    if not comparison.comparable:
        missing_all.extend(f"comparison:{r}" for r in comparison.incompatibility_reasons)
    missing_all.extend(_collect_candidate_missing_evidence(cand_a))
    missing_all.extend(_collect_candidate_missing_evidence(cand_b))

    if missing_all:
        return Adr008DecisionReport(
            decision_status="deferred",
            recommended_candidate=None,
            recommended_model_tag=None,
            recommended_run_id=None,
            candidates=(cand_a, cand_b),
            canonical_candidates=canonical_list,
            diagnostic_only_candidates=diagnostic_list,
            comparison=comparison,
            rationale=(
                "Выбор модели отложен: для сопоставимого решения ADR 008 не хватает обязательных "
                "данных или нарушена однородность/сопоставимость циклов."
            ),
            tradeoff_rationale=None,
            missing_evidence=tuple(missing_all),
            regression_signals=reg_signals,
            regression_signal_detected=bool(reg_signals),
            section_82_complications=_suggest_section_82_complications(cand_a),
            previous_accepted_build=previous_accepted_build,
        )

    # Compare the two complete canonical candidates across §8.1 criteria:
    # 1. Quality (§7.2 primary + e2e + format targets & mean score)
    # 2. Format validity (>= 99%)
    # 3. Minimal-path P95 latency (<= 120s, lower is faster)
    q_met_a, q_mean_a = _candidate_quality_score(cand_a)
    q_met_b, q_mean_b = _candidate_quality_score(cand_b)
    p95_a = cand_a.latency.minimal_path.p95_s
    p95_b = cand_b.latency.minimal_path.p95_s
    assert p95_a is not None and p95_b is not None

    quality_better_a = (q_met_a, round(q_mean_a, 6)) > (q_met_b, round(q_mean_b, 6))
    quality_better_b = (q_met_b, round(q_mean_b, 6)) > (q_met_a, round(q_mean_a, 6))
    latency_better_a = round(p95_a, 6) < round(p95_b, 6)
    latency_better_b = round(p95_b, 6) < round(p95_a, 6)

    # Diverging criteria: one is higher quality while the other is faster!
    diverging = (quality_better_a and latency_better_b) or (quality_better_b and latency_better_a)

    if diverging:
        higher_q = cand_a if quality_better_a else cand_b
        faster = cand_b if quality_better_a else cand_a
        hq_mean = q_mean_a if quality_better_a else q_mean_b
        fq_mean = q_mean_b if quality_better_a else q_mean_a
        hq_p95 = p95_a if quality_better_a else p95_b
        fq_p95 = p95_b if quality_better_a else p95_a

        # If higher-quality candidate violates minimal-path P95 <= 120s while faster one meets it -> respect preference
        if prefer_criterion == "latency" or (hq_p95 > MINIMAL_PATH_P95_BUDGET_S >= fq_p95):
            winner = faster
            runner_up = higher_q
            reason_choice = (
                f"Выбрана более быстрая сборка {winner.display_name} (минимальный путь P95={fq_p95:.2f} с "
                f"против {hq_p95:.2f} с у {runner_up.display_name}), приняв компромисс по средней доле "
                f"качества ({fq_mean * 100:.1f}% против {hq_mean * 100:.1f}%)."
            )
        else:
            winner = higher_q
            runner_up = faster
            reason_choice = (
                f"Выбрана сборка {winner.display_name} с более высоким качеством "
                f"(средняя доля §7.2 {hq_mean * 100:.1f}% против {fq_mean * 100:.1f}% у {runner_up.display_name}), "
                f"приняв компромисс по задержке минимального пути (P95={hq_p95:.2f} с против {fq_p95:.2f} с, "
                f"в пределах бюджета ≤ {MINIMAL_PATH_P95_BUDGET_S:.0f} с)."
            )

        return Adr008DecisionReport(
            decision_status="recommended_with_tradeoff",
            recommended_candidate=winner.candidate_id,
            recommended_model_tag=winner.model_tag,
            recommended_run_id=winner.run_id,
            candidates=(cand_a, cand_b),
            canonical_candidates=canonical_list,
            diagnostic_only_candidates=diagnostic_list,
            comparison=comparison,
            rationale=reason_choice,
            tradeoff_rationale=(
                f"Расхождение критериев §8.1: {higher_q.display_name} лидирует по качеству "
                f"({hq_mean * 100:.1f}%), тогда как {faster.display_name} лидирует по времени ожидания "
                f"(P95={fq_p95:.2f} с). Компромисс зафиксирован явно для согласования с авторами."
            ),
            missing_evidence=(),
            regression_signals=reg_signals,
            regression_signal_detected=bool(reg_signals),
            section_82_complications=_suggest_section_82_complications(winner),
            previous_accepted_build=previous_accepted_build,
        )

    # Clear dominant winner (or equal on one axis and strictly better on the other)
    if quality_better_a or (not quality_better_b and latency_better_a):
        winner = cand_a
        other = cand_b
    elif quality_better_b or latency_better_b:
        winner = cand_b
        other = cand_a
    else:
        # Exact tie on quality and latency -> lower GPU seconds wins, else cand_a
        g_a = cand_a.gpu_cost.total_gpu_seconds or float("inf")
        g_b = cand_b.gpu_cost.total_gpu_seconds or float("inf")
        winner = cand_a if g_a <= g_b else cand_b
        other = cand_b if winner is cand_a else cand_a

    w_p95 = winner.latency.minimal_path.p95_s or 0.0
    o_p95 = other.latency.minimal_path.p95_s or 0.0
    _, w_mean = _candidate_quality_score(winner)
    _, o_mean = _candidate_quality_score(other)

    return Adr008DecisionReport(
        decision_status="recommended",
        recommended_candidate=winner.candidate_id,
        recommended_model_tag=winner.model_tag,
        recommended_run_id=winner.run_id,
        candidates=(cand_a, cand_b),
        canonical_candidates=canonical_list,
        diagnostic_only_candidates=diagnostic_list,
        comparison=comparison,
        rationale=(
            f"Рекомендована сборка {winner.display_name} ({winner.model_tag}, прогон {winner.run_id}): "
            f"доминирует без расхождения критериев над {other.display_name} "
            f"(средняя доля §7.2 {w_mean * 100:.1f}% против {o_mean * 100:.1f}%, "
            f"минимальный путь P95={w_p95:.2f} с против {o_p95:.2f} с)."
        ),
        tradeoff_rationale=None,
        missing_evidence=(),
        regression_signals=reg_signals,
        regression_signal_detected=bool(reg_signals),
        section_82_complications=_suggest_section_82_complications(winner),
        previous_accepted_build=previous_accepted_build,
    )


def _fmt_pct_ratio(row: Mapping[str, Any] | None) -> str:
    if not isinstance(row, Mapping):
        return "н/д"
    num = row.get("numerator")
    den = row.get("denominator")
    val = row.get("value")
    if val is None:
        reason = row.get("reason") or "неполные данные"
        if num is not None and den is not None:
            return f"н/д ({num}/{den}; {reason})"
        return f"н/д ({reason})"
    return f"{float(val) * 100.0:.1f}% ({num}/{den})"


def _fmt_latency_pair(series: LatencySeriesSummary) -> str:
    if series.p50_s is None or series.p95_s is None:
        return f"н/д (n={series.sample_size}, пропусков={series.incomplete_count})"
    inc_note = f", пропусков={series.incomplete_count}" if series.incomplete_count > 0 else ""
    return f"P50={series.p50_s:.2f} с / P95={series.p95_s:.2f} с (n={series.sample_size}{inc_note})"


def _fmt_gpu_cost_line(gpu: GpuCostReport) -> str:
    eng = gpu.engine_durations
    eng_part = (
        f"engine_compute={eng.engine_compute_seconds:.2f} с "
        f"(охват {eng.compute_covered_attempts}/{eng.total_attempts}, не замена GPU-занятости)"
        if eng.engine_compute_seconds is not None
        else f"engine_compute≈{eng.known_engine_compute_seconds:.2f} с (охват {eng.compute_covered_attempts}/{eng.total_attempts})"
    )
    if gpu.total_gpu_seconds is None:
        reasons = ", ".join(gpu.missing_reasons) or gpu.cost_status
        return (
            f"GPU-время: н/д (известно {gpu.known_gpu_seconds:.2f} с, охват {gpu.coverage_label}; "
            f"причина: {reasons}); {eng_part}"
        )
    if gpu.total_cost_usd is None:
        return (
            f"GPU-время: {gpu.total_gpu_seconds:.2f} с ({gpu.total_gpu_hours:.4f} ч, "
            f"источник={gpu.gpu_measurement_source}); стоимость: н/д (нет тарифа); {eng_part}"
        )
    return (
        f"GPU-время: {gpu.total_gpu_seconds:.2f} с ({gpu.total_gpu_hours:.4f} ч, "
        f"источник={gpu.gpu_measurement_source}); стоимость: {gpu.total_cost_usd:.4f} {gpu.currency} "
        f"(тариф {gpu.hourly_rate_usd:.2f} {gpu.currency}/ч, {gpu.rate_source}); {eng_part}"
    )


def render_baseline_table_markdown(report: Adr008DecisionReport) -> str:
    """Render Russian Markdown baseline comparison table matching §8.1 & ``ollama-baseline.md``."""
    lines: list[str] = []
    lines.append("## Сводная таблица baseline (§8.1)")
    lines.append("")

    headers = ["Критерий"] + [
        f"{c.display_name} (`{c.model_tag}`)"
        + (" [ДИАГНОСТИЧЕСКАЯ НЕКАНОНИЧЕСКАЯ СЕРИЯ]" if c.is_diagnostic_only else "")
        for c in report.candidates
    ]
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join("---" for _ in headers) + " |")

    def _add_row(label: str, cells: Sequence[str]) -> None:
        lines.append("| " + " | ".join([label, *cells]) + " |")

    _add_row(
        "Статус серии и прогон",
        [
            f"`{c.run_id}` · "
            + ("Каноническая совместимая" if c.canonical_compatible else f"НЕКАНОНИЧЕСКАЯ диагностическая ({c.diagnostic_reason})")
            + ("" if c.integrity.series_valid else " · СМЕШАННАЯ СЕРИЯ")
            for c in report.candidates
        ],
    )
    _add_row(
        "Хэши 4 промптов ролей",
        [
            ", ".join(f"{r}:`{h[:8]}`" for r, h in sorted(c.role_prompt_hashes.items())) or "н/д"
            for c in report.candidates
        ],
    )
    _add_row(
        "I-5 совместимость и VRAM @ 64k",
        [
            (
                f"renderer=`{c.stand_provenance.renderer_name}`, think=low:{c.stand_provenance.named_think_low_supported}, "
                f"VRAM={c.stand_provenance.vram_used_gib}/{c.stand_provenance.vram_total_gib} GiB"
                if c.stand_provenance is not None
                else "нет отчёта I-5"
            )
            for c in report.candidates
        ],
    )

    # All primary & e2e metrics with targets
    all_primary_keys = sorted(
        {k for c in report.candidates for k in (*c.primary_metrics.keys(), *c.e2e_metrics.keys())}
    )
    for mname in all_primary_keys:
        thresh = PRIMARY_METRIC_THRESHOLDS.get(mname)
        t_lbl = f" (цель §3.1 ≥ {thresh['target'] * 100:.0f}%)" if thresh else ""
        _add_row(
            f"Метрика `{mname}`{t_lbl}",
            [
                _fmt_pct_ratio(c.primary_metrics.get(mname) or c.e2e_metrics.get(mname))
                for c in report.candidates
            ],
        )

    # Separate format validity rows (fmt-json, fmt-schema, tool-call-validity vs >= 99%)
    for fm_name, label in (
        ("fmt-json", "Формат `fmt-json` (цель ≥ 99%)"),
        ("fmt-schema", "Формат `fmt-schema` (цель ≥ 99%)"),
        ("tool-call-validity", "Валидность вызовов тулз (цель ≥ 99%)"),
    ):
        _add_row(
            label,
            [_fmt_pct_ratio(c.format_metrics.get(fm_name)) for c in report.candidates],
        )

    # System outcomes separately
    _add_row(
        "Системные тесты (отдельно от долей)",
        [
            f"прошло {c.system_outcomes.get('passed', 0)}/{c.system_outcomes.get('total', 0)}, "
            f"упало {c.system_outcomes.get('failed', 0)}, не завершено {c.system_outcomes.get('incomplete', 0)}"
            for c in report.candidates
        ],
    )

    # I11 latencies
    _add_row(
        "Задержка попыток модели (`elapsed_ns`, таймаут 120 с)",
        [_fmt_latency_pair(c.latency.model_attempts) for c in report.candidates],
    )
    _add_row(
        "Минимальный путь (4 вызова, цель §3.2 P95 ≤ 120 с)",
        [_fmt_latency_pair(c.latency.minimal_path) for c in report.candidates],
    )
    _add_row(
        "Типичный путь (5–7 вызовов, отдельно)",
        [_fmt_latency_pair(c.latency.typical_path) for c in report.candidates],
    )
    _add_row(
        "Сессии (открытие → закрытие) и ожидание пользователя",
        [
            f"{_fmt_latency_pair(c.latency.sessions)}; ожидание пользователя: {_fmt_latency_pair(c.latency.user_wait)}"
            for c in report.candidates
        ],
    )

    # Measured GPU occupancy & cost + separate Ollama engine compute
    _add_row(
        "Занятость GPU и стоимость (инв. 6, RD-003)",
        [_fmt_gpu_cost_line(c.gpu_cost) for c in report.candidates],
    )

    return "\n".join(lines) + "\n"


_STATUS_TITLES_RU: dict[DecisionStatus, str] = {
    "recommended": "Рекомендована сборка (сопоставимый baseline)",
    "recommended_with_tradeoff": "Рекомендована сборка (с явным компромиссом)",
    "recommended_single_compatible": "Рекомендована единственная совместимая сборка (режим RD-006)",
    "deferred": "Решение отложено (недостающие свидетельства)",
}


def render_adr008_markdown(report: Adr008DecisionReport) -> str:
    """Render Russian ADR 008 draft ready for ``docs/canon/decisions.md`` & team review."""
    lines: list[str] = []
    lines.append("# ADR 008 · Выбор базовой локальной сборки модели (Ollama baseline)")
    lines.append("")
    lines.append(f"- **Статус:** {_STATUS_TITLES_RU[report.decision_status]} (`{report.decision_status}`)")
    lines.append(f"- **Автор стыка:** {report.author_interface}")
    lines.append(
        f"- **Соавтор (оценка и циклы E17):** {report.coauthor_slot} "
        "_(место для совместного утверждения)_"
    )
    if report.recommended_candidate:
        lines.append(
            f"- **Рекомендуемая сборка:** `{report.recommended_candidate}` "
            f"(`{report.recommended_model_tag}`, прогон `{report.recommended_run_id}`)"
        )
    else:
        lines.append("- **Рекомендуемая сборка:** не выбрана (отложено)")
    lines.append(
        f"- **Политика сигналов §7.3:** `{report.signal_policy}` · "
        f"**Автоматический откат:** `False` (решение всегда принимает команда)"
    )
    lines.append("")

    if report.diagnostic_only_candidates:
        lines.append(
            "> **Внимание (RD-006):** Серия(и) "
            + ", ".join(f"`{c}`" for c in report.diagnostic_only_candidates)
            + " помечены как **неканонические диагностические** и не приравниваются к каноническому сопоставлению."
        )
        lines.append("")

    lines.append("## Основание решения")
    lines.append("")
    lines.append(report.rationale)
    lines.append("")

    if report.tradeoff_rationale:
        lines.append("### Обоснование компромисса")
        lines.append("")
        lines.append(report.tradeoff_rationale)
        lines.append("")

    if report.missing_evidence:
        lines.append("### Недостающие свидетельства")
        lines.append("")
        for item in report.missing_evidence:
            lines.append(f"- `{item}`")
        lines.append("")

    lines.append(render_baseline_table_markdown(report).rstrip())
    lines.append("")

    if report.comparison is not None:
        comp = report.comparison
        lines.append("## Сопоставимость прогонов")
        lines.append("")
        lines.append(
            f"- **Сопоставимое пересечение:** {len(comp.comparable_keys)} общих единиц "
            "`(test_id, test_hash, variant, repeat, seed)`"
        )
        lines.append(f"- **Хэши 4 промптов совпадают:** `{comp.prompt_hashes_match}`")
        lines.append(
            f"- **Единый источник измерения GPU:** `{comp.gpu_source_compatible}` "
            f"(`{comp.gpu_source_a}` vs `{comp.gpu_source_b}`)"
        )
        lines.append(f"- **Конфигурация судьи RD-001 совпадает:** `{comp.judge_config_compatible}`")
        if comp.excluded_items:
            lines.append(f"- **Исключения из сравнения ({len(comp.excluded_items)}):**")
            for exc in comp.excluded_items[:20]:
                lines.append(f"  - [{exc.scope}] `{exc.key}` — `{exc.reason}`")
        lines.append("")

    if report.regression_signals:
        lines.append("## Сигналы деградации §7.3 (без автоматического отката)")
        lines.append("")
        for sig in report.regression_signals:
            tags: list[str] = []
            if sig.drop_gt_5pp:
                tags.append("падение > 5 п.п.")
            if sig.below_31_alert:
                tags.append("ниже уровня §3.1")
            lines.append(
                f"- `{sig.metric}`: {', '.join(tags)} "
                f"(auto_rollback=`{sig.auto_rollback}`, действие=`{sig.signal_action}`)"
            )
        lines.append("")

    if report.section_82_complications:
        lines.append("## Кандидаты на следующий эксперимент §8.2 (одна правка — один цикл)")
        lines.append("")
        for item in report.section_82_complications:
            lines.append(f"- {item}")
        lines.append("")

    lines.append("## Конфигурация отката (§8)")
    lines.append("")
    if report.previous_accepted_build is not None:
        prev = report.previous_accepted_build
        lines.append(f"- **Предыдущая принятая сборка:** `{prev.model_tag}` (Ollama `{prev.ollama_version}`)")
        lines.append(f"- **Digest:** `{prev.runtime_tag_digest}` · **GGUF SHA-256:** `{prev.gguf_sha256}`")
        lines.append(f"- **Modelfile:** `{prev.modelfile_path}` (SHA-256 `{prev.modelfile_sha256}`)")
    else:
        lines.append("- Предыдущая принятая сборка отсутствует (первичная фиксация baseline).")
    lines.append("")

    return "\n".join(lines)


__all__ = [
    "Adr008DecisionReport",
    "CandidateBaselineSummary",
    "ComparableKey",
    "ComparisonExclusion",
    "CycleComparisonReport",
    "DecisionStatus",
    "EvalCycleData",
    "MetricComparisonRow",
    "RegressionSignal",
    "RollbackBuildSpec",
    "StandProvenanceSummary",
    "analyze_eval_cycle",
    "compare_eval_cycles",
    "evaluate_adr008_decision",
    "load_eval_cycle",
    "load_stand_provenance",
    "normalize_judge_flags",
    "recompute_single_cycle_metrics",
    "render_adr008_markdown",
    "render_baseline_table_markdown",
]
