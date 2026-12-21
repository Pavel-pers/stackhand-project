"""Phase I-6 deterministic baseline metrics (I11), comparability validator & ADR 008 analyzer (I12).

Protected compatibility facade (cited by ``docs/canon/traceability.md``) delegating to the
cohesive submodules under ``stackhand.inference.analysis``.

Implements ``docs/plans/I/I-6-baseline.md``, ``docs/canon/design/ollama-baseline.md``,
``docs/canon/contracts/eval-results.md``, ``docs/canon/contracts/inference-client.md``,
and root decisions ``RD-003`` ($0.50/h L40 default GPU tariff) and ``RD-006`` (single canonical
compatible candidate + flagged non-canonical diagnostic series when stock ``RENDERER qwen3.5``
fails §4.4 / ADR 009).

Design invariants:
- Pure stdlib + local Group I dependencies only (zero top-level imports of ``stackhand.eval`` or
  ``stackhand.app`` to avoid circular imports).
- Exact R-7 linear-interpolation percentiles aligned with ``stackhand.app.metrics.compute_percentile``.
- Strict Invariant 5 fixture boundary: ``is_fixture=True`` scripted model calls are excluded from
  candidate metrics while real-model turns paired with stubbed handles retain candidate status.
- Strict Invariant 6 GPU honesty: canonical ``gpu_seconds`` and ``total_cost_usd`` use ONLY one
  uniform measured GPU-occupancy source across compared builds — NEVER substituting client HTTP
  ``elapsed_ns``, Ollama engine durations, or §3 estimates (Ollama engine compute/load/total
  durations are reported as explicitly separate non-substitute fields).
- Strict §7.3 signal policy: regression signals (``> 5 pp`` drop or ``< §3.1`` alert) produce
  ``signal_action="signal_for_team_review"`` with ``auto_rollback=False`` (NEVER automatic rollback).
"""

from __future__ import annotations

import sys

from stackhand.inference.analysis._adr008_audit import (
    _compute_records_resource_bundle,  # noqa: F401
    _reconcile_single_cycle_against_summary,  # noqa: F401
)
from stackhand.inference.analysis._common import (
    ADR008_COAUTHOR_SLOT,
    ADR008_INTERFACE_AUTHOR,
    ATTEMPT_TIMEOUT_S,
    DEFAULT_ADR008_JSON_FILENAME,
    DEFAULT_ADR008_MD_FILENAME,
    DEFAULT_GPU_HOURLY_RATE_USD,
    DEFAULT_GPU_RATE_CURRENCY,
    DEFAULT_GPU_RATE_SOURCE,
    DEFAULT_LEGACY_PLANNED_REPEATS,
    DEFAULT_LEGACY_PLANNED_UNITS_TOTAL,
    DEFAULT_LEGACY_REPEAT_SCHEDULE,
    DIAGNOSTIC_METRIC_NAMES,
    E19_A10_ADR008_JSON_FILENAME,
    E19_A10_ADR008_MD_FILENAME,
    I12_E19_A10_README_MARKER,
    I12_README_MARKER,
    MINIMAL_PATH_LOGICAL_CALLS,
    MINIMAL_PATH_P95_BUDGET_S,
    PERCENTILE_METHOD,
    PERCENTILE_METHOD_DESCRIPTION,
    PRIMARY_METRIC_THRESHOLDS,
    REGRESSION_DROP_PP_THRESHOLD,
    STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS,
    SUPPORTED_REPEAT_SCHEDULES,
    TYPICAL_PATH_MAX_CALLS,
    TYPICAL_PATH_MIN_CALLS,
    DecisionStatus,
    EvalCycleData,
    StandProvenanceSummary,
    load_eval_cycle,
    load_stand_provenance,
    normalize_judge_flags,
)
from stackhand.inference.analysis.adr008_report import (
    assert_adr008_artifact_clean,
    build_i12_adr008_analysis,
    render_i12_adr008_markdown,
    render_i12_readme_section,
    write_i12_adr008_artifacts,
)
from stackhand.inference.analysis.cli import _build_cli_parser, main  # noqa: F401
from stackhand.inference.analysis.comparison import (
    Adr008DecisionReport,
    CandidateBaselineSummary,
    ComparableKey,
    ComparisonExclusion,
    CycleComparisonReport,
    MetricComparisonRow,
    RegressionSignal,
    RollbackBuildSpec,
    analyze_eval_cycle,
    compare_eval_cycles,
    evaluate_adr008_decision,
    recompute_single_cycle_metrics,
    render_adr008_markdown,
    render_baseline_table_markdown,
)
from stackhand.inference.analysis.events import (
    BaselineEvent,
    DeduplicationResult,
    FormatValiditySummary,
    LogicalTurnFormatRecord,
    ModelCallAccounting,
    TokenUsageSummary,
    aggregate_statuses_mandatory,
    deduplicate_events,
    extract_events_from_records,
    is_pending_judge_record,
    load_journal_events,
    normalize_baseline_event,
    physical_attempt_key,
    summarize_model_calls,
)
from stackhand.inference.analysis.gpu_cost import (
    EngineDurationSummary,
    GpuCostReport,
    GpuMeasurementObservation,
    build_gpu_observations_from_model_events,
    compute_gpu_cost,
    summarize_cycle_gpu_costs,
)
from stackhand.inference.analysis.latency import (
    BaselineLatencyReport,
    IncompleteInterval,
    LatencyInterval,
    LatencySeriesSummary,
    SessionTimingRecord,
    compute_baseline_latency,
    compute_percentile,
    summarize_latency_series,
)
from stackhand.inference.analysis.schedule import (
    RepeatScheduleSpec,
    SeriesIntegrityReport,
    SeriesIntegrityViolation,
    build_schedule_diff,
    compute_equal_weight_metrics,
    compute_repeat_schedule_hash,
    extract_manifest_repeat_schedule,
    normalize_coverage_status,
    partition_scheduled_and_extra_observations,
    validate_series_integrity,
    validate_strict_manifest_schedule_and_params,
)

# Backwards-compatible private aliases retained for legacy callers and unit tests.
_aggregate_statuses_mandatory = aggregate_statuses_mandatory
_extract_events_from_records = extract_events_from_records
_is_pending_judge_record = is_pending_judge_record
_physical_attempt_key = physical_attempt_key
_recompute_single_cycle_metrics = recompute_single_cycle_metrics

if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "ADR008_COAUTHOR_SLOT",
    "ADR008_INTERFACE_AUTHOR",
    "ATTEMPT_TIMEOUT_S",
    "DEFAULT_ADR008_JSON_FILENAME",
    "DEFAULT_ADR008_MD_FILENAME",
    "DEFAULT_GPU_HOURLY_RATE_USD",
    "DEFAULT_GPU_RATE_CURRENCY",
    "DEFAULT_GPU_RATE_SOURCE",
    "DEFAULT_LEGACY_PLANNED_REPEATS",
    "DEFAULT_LEGACY_PLANNED_UNITS_TOTAL",
    "DEFAULT_LEGACY_REPEAT_SCHEDULE",
    "DIAGNOSTIC_METRIC_NAMES",
    "E19_A10_ADR008_JSON_FILENAME",
    "E19_A10_ADR008_MD_FILENAME",
    "I12_E19_A10_README_MARKER",
    "I12_README_MARKER",
    "MINIMAL_PATH_LOGICAL_CALLS",
    "MINIMAL_PATH_P95_BUDGET_S",
    "PERCENTILE_METHOD",
    "PERCENTILE_METHOD_DESCRIPTION",
    "PRIMARY_METRIC_THRESHOLDS",
    "REGRESSION_DROP_PP_THRESHOLD",
    "STRICT_REPEAT_SCHEDULE_REQUIRED_KEYS",
    "SUPPORTED_REPEAT_SCHEDULES",
    "TYPICAL_PATH_MAX_CALLS",
    "TYPICAL_PATH_MIN_CALLS",
    "Adr008DecisionReport",
    "BaselineEvent",
    "BaselineLatencyReport",
    "CandidateBaselineSummary",
    "ComparableKey",
    "ComparisonExclusion",
    "CycleComparisonReport",
    "DecisionStatus",
    "DeduplicationResult",
    "EngineDurationSummary",
    "EvalCycleData",
    "FormatValiditySummary",
    "GpuCostReport",
    "GpuMeasurementObservation",
    "IncompleteInterval",
    "LatencyInterval",
    "LatencySeriesSummary",
    "LogicalTurnFormatRecord",
    "MetricComparisonRow",
    "ModelCallAccounting",
    "RegressionSignal",
    "RepeatScheduleSpec",
    "RollbackBuildSpec",
    "SeriesIntegrityReport",
    "SeriesIntegrityViolation",
    "SessionTimingRecord",
    "StandProvenanceSummary",
    "TokenUsageSummary",
    "aggregate_statuses_mandatory",
    "analyze_eval_cycle",
    "assert_adr008_artifact_clean",
    "build_gpu_observations_from_model_events",
    "build_i12_adr008_analysis",
    "build_schedule_diff",
    "compare_eval_cycles",
    "compute_baseline_latency",
    "compute_equal_weight_metrics",
    "compute_gpu_cost",
    "compute_percentile",
    "compute_repeat_schedule_hash",
    "deduplicate_events",
    "evaluate_adr008_decision",
    "extract_events_from_records",
    "extract_manifest_repeat_schedule",
    "is_pending_judge_record",
    "load_eval_cycle",
    "load_journal_events",
    "load_stand_provenance",
    "main",
    "normalize_baseline_event",
    "normalize_coverage_status",
    "normalize_judge_flags",
    "partition_scheduled_and_extra_observations",
    "physical_attempt_key",
    "recompute_single_cycle_metrics",
    "render_adr008_markdown",
    "render_baseline_table_markdown",
    "render_i12_adr008_markdown",
    "render_i12_readme_section",
    "summarize_cycle_gpu_costs",
    "summarize_latency_series",
    "summarize_model_calls",
    "validate_series_integrity",
    "validate_strict_manifest_schedule_and_params",
    "write_i12_adr008_artifacts",
]
