"""Strict read-only Pydantic v2 response schemas (``extra="forbid"``) for ``/api/operator/*``."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class OperatorErrorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str


class OperatorGapResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    reason: str
    count: int = Field(ge=1)
    event_id: str | None = None
    trace_id: str | None = None
    model_call_id: str | None = None


class OperatorFiltersResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    env: Literal["client", "eval"]
    series: str | None = None
    build_hash: str | None = None
    path: Literal["all", "work", "add", "preflight", "delete", "replay"]
    from_utc: str | None = None
    to_utc: str | None = None
    include_eval_mixed: bool
    gpu_hourly_rate_usd: float | None = None


class OperatorSlisResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format_valid_pct: float | None = None
    format_valid_numerator: int
    format_valid_denominator: int
    format_valid_target_pct: float
    format_valid_budget_pct: float
    format_valid_meets_target: bool | None = None
    format_valid_incomplete_reasons: list[str]
    completed_without_internal_error_pct: float | None = None
    completed_numerator: int
    completed_denominator: int
    completed_target_pct: float
    completed_budget_pct: float
    completed_meets_target: bool | None = None
    completed_incomplete: bool
    unclosed_sessions_count: int
    unclosed_session_ids: list[str]
    dislikes_count: int | None = None
    feedback_total: int
    dislikes_weekly_budget: int
    dislikes_within_budget: bool | None = None
    dislikes_incomplete: bool


class OperatorFormatBreakdownResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    denominator: int
    format_valid_count: int
    format_valid_pct: float | None = None
    fmt_json_fail_count: int
    fmt_json_fail_pct: float | None = None
    fmt_json_incomplete_reasons: list[str]
    fmt_schema_fail_count: int
    fmt_schema_fail_pct: float | None = None
    fmt_schema_incomplete_reasons: list[str]
    incomplete: bool


class OperatorTokensSummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt_tokens_confirmed: int
    completion_tokens_confirmed: int
    prompt_measured_attempts: int
    completion_measured_attempts: int
    both_measured_attempts: int
    coverage_denominator: int
    coverage_ratio: float | None = None
    coverage_label: str
    total_prompt_tokens: int | None = None
    total_completion_tokens: int | None = None


class OperatorTtftSummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: Literal["ms"]
    method: Literal["linear_interpolation"]
    p50_ms: float | None = None
    p95_ms: float | None = None
    min_ms: float | None = None
    max_ms: float | None = None
    measured_attempts: int
    denominator_attempts: int
    coverage_ratio: float | None = None
    coverage_label: str
    missing_reasons: dict[str, int]


class OperatorAttemptsAndTtftResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    logical_calls: int
    physical_sends: int
    retries: int
    replies_received: int
    unterminated_attempts: int
    missing_start_attempts: int
    preflight_rejections: int
    preflight_rejection_reasons: dict[str, int]
    transport_errors: int
    transport_errors_by_status: dict[str, int]
    protocol_errors: int
    cancelled_attempts: int
    tokens: OperatorTokensSummaryResponse
    ttft: OperatorTtftSummaryResponse


class OperatorToolClassStatsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    started: int
    finished_executed: int
    errors: int
    error_rate_pct: float | None = None
    interrupted: int
    lost: int
    rejected: int


class OperatorHandlesSummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finished_executed: int
    errors: int
    error_rate_pct: float | None = None


class OperatorToolErrorBreakdownItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    subcode: str | None = None
    count: int


class OperatorToolsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    started: int
    finished_executed: int
    errors: int
    error_rate_pct: float | None = None
    interrupted: int
    lost: int
    rejected: int
    rejected_by_reason: dict[str, int]
    executor_exceptions: int
    ssh_attempts_total: int
    ssh_attempts_by_outcome: dict[str, int]
    delegations_started: int
    delegations_finished: int
    delegations_interrupted: int
    agent_runs_total: int
    by_class: dict[str, OperatorToolClassStatsResponse]
    handles_summary: OperatorHandlesSummaryResponse
    errors_by_code_subcode: list[OperatorToolErrorBreakdownItem]


class OperatorEscalationsAndOutcomesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolved_work_tasks: int
    work_reject_count: int
    work_reject_share: float | None = None
    work_reject_pct: float | None = None
    escalation_count: int
    work_tasks_with_escalation: int
    work_escalation_task_share: float | None = None
    work_escalation_task_pct: float | None = None
    escalations_by_kind: dict[str, int]
    work_outcomes_breakdown: dict[str, int]
    resolved_add_tasks: int
    add_deny_count: int
    add_deny_share: float | None = None
    add_deny_pct: float | None = None
    add_deny_reasons: dict[str, int]
    add_outcomes_breakdown: dict[str, int]
    resolved_preflight_tasks: int
    preflight_outcomes_breakdown: dict[str, int]
    resolved_delete_tasks: int
    delete_outcomes_breakdown: dict[str, int]


class OperatorStepsBucketResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: int
    count: int
    trace_ids: list[str]


class OperatorStepsExemplarResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_id: str
    request_id: str
    session_id: str | None = None
    steps: int
    duration_ms: float | None = None
    path: str
    outcome: str | None = None


class OperatorStepsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: Literal["turns"]
    method: Literal["linear_interpolation"]
    sample_size: int
    mean: float | None = None
    p50: float | None = None
    p95: float | None = None
    max: int | None = None
    distribution: list[OperatorStepsBucketResponse]
    tail_exemplars: list[OperatorStepsExemplarResponse]


class OperatorLatencyAggregateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sample_size: int
    missing_count: int = 0
    min_s: float | None = None
    p50_s: float | None = None
    p95_s: float | None = None
    max_s: float | None = None


class OperatorLatencyOutcomeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sample_size: int
    missing_count: int
    p50_s: float | None = None
    p95_s: float | None = None


class OperatorWaitSummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: Literal["seconds"]
    tasks_with_wait: int
    total_wait_s: float
    p50_wait_s: float | None = None
    p95_wait_s: float | None = None
    max_wait_s: float | None = None
    missing_wait_count: int


class OperatorMinimalPathResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: Literal["seconds"]
    method: Literal["linear_interpolation"]
    budget_p95_s: float
    eligible_tasks: int
    sample_size: int
    missing_count: int
    missing_reasons: dict[str, int]
    p50_s: float | None = None
    p95_s: float | None = None
    within_budget: bool | None = None


class OperatorLatencyExemplarResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_id: str
    request_id: str
    session_id: str | None = None
    duration_s: float
    wait_s: float | None = None
    steps: int
    path: str
    outcome: str | None = None


class OperatorUSeriesEntryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: Literal["seconds"]
    sample_size: int
    missing_count: int = 0
    p50_s: float | None = None
    p95_s: float | None = None


class OperatorUSeriesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sessions_monotonic: OperatorUSeriesEntryResponse
    model_physical_attempts: OperatorUSeriesEntryResponse
    model_logical_calls: OperatorUSeriesEntryResponse


class OperatorLatenciesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: Literal["seconds"]
    method: Literal["linear_interpolation"]
    task_e2e: OperatorLatencyAggregateResponse
    by_path: dict[str, OperatorLatencyAggregateResponse]
    by_outcome: dict[str, OperatorLatencyOutcomeResponse]
    wait_summary: OperatorWaitSummaryResponse
    minimal_path: OperatorMinimalPathResponse
    tail_exemplars: list[OperatorLatencyExemplarResponse]
    u_series: OperatorUSeriesResponse


class OperatorGpuAndCostResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: Literal["USD"]
    gpu_hourly_rate_usd: float | None = None
    measured_attempts: int
    total_physical_sends: int
    attempt_coverage_ratio: float | None = None
    attempt_coverage_label: str
    fully_measured_tasks: int
    total_gpu_tasks: int
    task_coverage_ratio: float | None = None
    task_coverage_label: str
    measured_gpu_seconds_lower_bound: float | None = None
    measured_gpu_hours_lower_bound: float | None = None
    measured_cost_usd_lower_bound: float | None = None
    total_gpu_seconds: float | None = None
    total_gpu_hours: float | None = None
    total_cost_usd: float | None = None
    mean_task_gpu_seconds: float | None = None
    mean_task_cost_usd: float | None = None


class OperatorSessionsSummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    opened_in_window: int
    closed_in_window: int
    unclosed_count: int
    close_reasons_breakdown: dict[str, int]
    completed_tasks_count: int
    unterminated_tasks_count: int
    excluded_contaminated_tasks: int
    excluded_contaminated_sessions: int
    excluded_replay_tasks: int
    duplicate_events_collapsed: int


class OperatorOverviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str
    captured_at_utc: str
    env: Literal["client", "eval"]
    filters: OperatorFiltersResponse
    slis: OperatorSlisResponse
    format_breakdown: OperatorFormatBreakdownResponse
    attempts_and_ttft: OperatorAttemptsAndTtftResponse
    tools: OperatorToolsResponse
    escalations_and_outcomes: OperatorEscalationsAndOutcomesResponse
    steps: OperatorStepsResponse
    latencies: OperatorLatenciesResponse
    gpu_and_cost: OperatorGpuAndCostResponse
    sessions_summary: OperatorSessionsSummaryResponse
    gaps: list[OperatorGapResponse]
    phoenix_status: Literal["disabled_client", "unconfigured", "configured", "unreachable", "available"]


class OperatorToolProvenanceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    call_id: str | None = None
    name: str | None = None
    tool_class: str
    outcome: str | None = None
    is_fixture: bool


class OperatorRequestItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_id: str
    request_id: str
    session_id: str | None = None
    scope_kind: str
    scope_id: str
    request_kind: str
    path: str
    outcome: str | None = None
    close_reason: str | None = None
    observed_at_utc: str | None = None
    started_at_utc: str | None = None
    completed: bool
    steps: int
    logical_calls: int
    physical_sends: int
    retries: int
    unterminated_attempts: int
    tool_calls: int
    tool_errors: int
    tool_interrupted: int
    tool_rejected: int
    escalations: int
    duration_ns: int | None = None
    duration_ms: float | None = None
    duration_reason: str | None = None
    wait_ns: int | None = None
    wait_ms: float | None = None
    wait_reason: str | None = None
    ttft_p50_ms: float | None = None
    ttft_p95_ms: float | None = None
    ttft_measured_attempts: int
    ttft_denominator_attempts: int
    ttft_coverage: str
    gpu_seconds: float | None = None
    gpu_cost_usd: float | None = None
    gpu_complete: bool
    gpu_measured_attempts: int
    gpu_total_attempts: int
    gpu_measured_lower_bound_s: float | None = None
    minimal_path_eligible: bool
    minimal_e2e_ns: int | None = None
    minimal_e2e_reason: str | None = None
    is_contaminated: bool
    has_fixture_events: bool
    incomplete: bool
    tool_provenance: list[OperatorToolProvenanceResponse]


class OperatorRequestsListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str
    captured_at_utc: str
    total_count: int
    items: list[OperatorRequestItemResponse]


class OperatorTraceStepResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    seq: int
    kind: str
    observed_at_utc: str | None = None
    role: str | None = None
    turn_id: str | None = None
    run_id: str | None = None
    call_id: str | None = None
    parent_call_id: str | None = None
    model_call_id: str | None = None
    attempt_no: int | None = None
    span_id: str | None = None
    parent_span_id: str | None = None
    duration_ms: float | None = None
    duration_reason: str | None = None
    is_fixture: bool
    tool_name: str | None = None
    tool_class: str | None = None
    outcome: str | None = None
    status: str | None = None
    http_status: int | None = None
    error_code: str | None = None
    error_subcode: str | None = None
    reject_reason: str | None = None
    ttft_ms: float | None = None
    ttft_missing_reason: str | None = None
    gpu_seconds: float | None = None
    gpu_complete: bool | None = None
    prompt_eval_count: int | None = None
    eval_count: int | None = None
    format_valid: bool | None = None
    fmt_json: bool | None = None
    fmt_schema: bool | None = None
    executed: bool | None = None
    ssh_outcome: str | None = None
    add_step: str | None = None
    escalation_kind: str | None = None
    close_reason: str | None = None
    phoenix_span_verified: bool | None = None
    phoenix_span_url: str | None = None
    # U-P15 tester-grade structured fields (PEM-scrubbed only, never emitted on /overview or /requests)
    thinking: str | None = None
    model_output: dict[str, Any] | None = None
    model_input_messages: list[dict[str, Any]] | None = None
    tool_args: dict[str, Any] | None = None
    tool_result: Any | None = None
    tool_wire_str: str | None = None
    tool_error: dict[str, Any] | None = None
    first_problem: dict[str, Any] | str | None = None
    message_kind: str | None = None
    message_content: dict[str, Any] | str | None = None
    raw_payload: dict[str, Any] | None = None


class OperatorTaskDigestResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_prompts: list[str]
    final_reply: str | None = None
    cards_shown: list[dict[str, Any]]
    questions_asked: list[str]
    agents_invoked: list[str]
    tools_invoked_count: int
    model_calls_count: int
    format_retries_count: int
    errors_count: int
    total_gpu_seconds: float | None = None
    total_gpu_cost_usd: float | None = None


class OperatorTraceDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str
    captured_at_utc: str
    trace_id: str
    trace_mode: str | None = None
    env: Literal["client", "eval"] | None = None
    request_id: str | None = None
    scope_kind: str | None = None
    scope_id: str | None = None
    session_id: str | None = None
    path: str | None = None
    outcome: str | None = None
    close_reason: str | None = None
    correlation_status: str
    complete: bool
    incomplete: bool
    duration_ms: float | None = None
    duration_reason: str | None = None
    wait_ms: float | None = None
    wait_reason: str | None = None
    steps_count: int
    phoenix_status: Literal[
        "disabled_client",
        "unconfigured",
        "verified",
        "missing_in_phoenix",
        "unreachable",
        "http_error",
    ]
    phoenix_url: str | None = None
    phoenix_error_reason: str | None = None
    task_digest: OperatorTaskDigestResponse
    steps: list[OperatorTraceStepResponse]
    gaps: list[OperatorGapResponse]
    incomplete_reasons: list[str]


ALL_OPERATOR_RESPONSE_MODELS: tuple[type[BaseModel], ...] = (
    OperatorAttemptsAndTtftResponse,
    OperatorErrorResponse,
    OperatorEscalationsAndOutcomesResponse,
    OperatorFiltersResponse,
    OperatorFormatBreakdownResponse,
    OperatorGapResponse,
    OperatorGpuAndCostResponse,
    OperatorHandlesSummaryResponse,
    OperatorLatencyAggregateResponse,
    OperatorLatencyExemplarResponse,
    OperatorLatencyOutcomeResponse,
    OperatorLatenciesResponse,
    OperatorMinimalPathResponse,
    OperatorOverviewResponse,
    OperatorRequestItemResponse,
    OperatorRequestsListResponse,
    OperatorSessionsSummaryResponse,
    OperatorSlisResponse,
    OperatorStepsBucketResponse,
    OperatorStepsExemplarResponse,
    OperatorStepsResponse,
    OperatorTaskDigestResponse,
    OperatorTokensSummaryResponse,
    OperatorToolClassStatsResponse,
    OperatorToolErrorBreakdownItem,
    OperatorToolProvenanceResponse,
    OperatorToolsResponse,
    OperatorTraceDetailResponse,
    OperatorTraceStepResponse,
    OperatorTtftSummaryResponse,
    OperatorUSeriesEntryResponse,
    OperatorUSeriesResponse,
    OperatorWaitSummaryResponse,
)

__all__ = [
    "ALL_OPERATOR_RESPONSE_MODELS",
    "OperatorAttemptsAndTtftResponse",
    "OperatorErrorResponse",
    "OperatorEscalationsAndOutcomesResponse",
    "OperatorFiltersResponse",
    "OperatorFormatBreakdownResponse",
    "OperatorGapResponse",
    "OperatorGpuAndCostResponse",
    "OperatorHandlesSummaryResponse",
    "OperatorLatenciesResponse",
    "OperatorLatencyAggregateResponse",
    "OperatorLatencyExemplarResponse",
    "OperatorLatencyOutcomeResponse",
    "OperatorMinimalPathResponse",
    "OperatorOverviewResponse",
    "OperatorRequestItemResponse",
    "OperatorRequestsListResponse",
    "OperatorSessionsSummaryResponse",
    "OperatorSlisResponse",
    "OperatorStepsBucketResponse",
    "OperatorStepsExemplarResponse",
    "OperatorStepsResponse",
    "OperatorTaskDigestResponse",
    "OperatorTokensSummaryResponse",
    "OperatorToolClassStatsResponse",
    "OperatorToolErrorBreakdownItem",
    "OperatorToolProvenanceResponse",
    "OperatorToolsResponse",
    "OperatorTraceDetailResponse",
    "OperatorTraceStepResponse",
    "OperatorTtftSummaryResponse",
    "OperatorUSeriesEntryResponse",
    "OperatorUSeriesResponse",
    "OperatorWaitSummaryResponse",
]
