export type OperatorEnv = "client" | "eval";
export type OperatorPathFilter = "all" | "work" | "add" | "preflight" | "delete";
export type OperatorSortKey =
  | "observed_at_utc"
  | "duration_ns"
  | "steps"
  | "wait_ns"
  | "ttft_ms"
  | "gpu_cost_usd";
export type OperatorSortDir = "asc" | "desc";

export interface OperatorGap {
  code: string;
  reason: string;
  count: number;
  event_id: string | null;
  trace_id: string | null;
  model_call_id: string | null;
}

export interface OperatorFilters {
  env: OperatorEnv;
  series: string | null;
  build_hash: string | null;
  path: OperatorPathFilter | "replay";
  from_utc: string | null;
  to_utc: string | null;
  include_eval_mixed: boolean;
  gpu_hourly_rate_usd: number | null;
}

export interface OperatorSlis {
  format_valid_pct: number | null;
  format_valid_numerator: number;
  format_valid_denominator: number;
  format_valid_target_pct: number;
  format_valid_budget_pct: number;
  format_valid_meets_target: boolean | null;
  format_valid_incomplete_reasons: string[];
  completed_without_internal_error_pct: number | null;
  completed_numerator: number;
  completed_denominator: number;
  completed_target_pct: number;
  completed_budget_pct: number;
  completed_meets_target: boolean | null;
  completed_incomplete: boolean;
  unclosed_sessions_count: number;
  unclosed_session_ids: string[];
  dislikes_count: number | null;
  feedback_total: number;
  dislikes_weekly_budget: number;
  dislikes_within_budget: boolean | null;
  dislikes_incomplete: boolean;
}

export interface OperatorFormatBreakdown {
  denominator: number;
  format_valid_count: number;
  format_valid_pct: number | null;
  fmt_json_fail_count: number;
  fmt_json_fail_pct: number | null;
  fmt_json_incomplete_reasons: string[];
  fmt_schema_fail_count: number;
  fmt_schema_fail_pct: number | null;
  fmt_schema_incomplete_reasons: string[];
  incomplete: boolean;
}

export interface OperatorTokensSummary {
  prompt_tokens_confirmed: number;
  completion_tokens_confirmed: number;
  prompt_measured_attempts: number;
  completion_measured_attempts: number;
  both_measured_attempts: number;
  coverage_denominator: number;
  coverage_ratio: number | null;
  coverage_label: string;
  total_prompt_tokens: number | null;
  total_completion_tokens: number | null;
}

export interface OperatorTtftSummary {
  unit: "ms";
  method: "linear_interpolation";
  p50_ms: number | null;
  p95_ms: number | null;
  min_ms: number | null;
  max_ms: number | null;
  measured_attempts: number;
  denominator_attempts: number;
  coverage_ratio: number | null;
  coverage_label: string;
  missing_reasons: Record<string, number>;
}

export interface OperatorAttemptsAndTtft {
  logical_calls: number;
  physical_sends: number;
  retries: number;
  replies_received: number;
  unterminated_attempts: number;
  missing_start_attempts: number;
  preflight_rejections: number;
  preflight_rejection_reasons: Record<string, number>;
  transport_errors: number;
  transport_errors_by_status: Record<string, number>;
  protocol_errors: number;
  cancelled_attempts: number;
  tokens: OperatorTokensSummary;
  ttft: OperatorTtftSummary;
}

export interface OperatorToolClassStats {
  started: number;
  finished_executed: number;
  errors: number;
  error_rate_pct: number | null;
  interrupted: number;
  lost: number;
  rejected: number;
}

export interface OperatorToolsSummary {
  started: number;
  finished_executed: number;
  errors: number;
  error_rate_pct: number | null;
  interrupted: number;
  lost: number;
  rejected: number;
  rejected_by_reason: Record<string, number>;
  executor_exceptions: number;
  ssh_attempts_total: number;
  ssh_attempts_by_outcome: Record<string, number>;
  delegations_started: number;
  delegations_finished: number;
  delegations_interrupted: number;
  agent_runs_total: number;
  by_class: Record<string, OperatorToolClassStats>;
  handles_summary: {
    finished_executed: number;
    errors: number;
    error_rate_pct: number | null;
  };
  errors_by_code_subcode: Array<{
    code: string;
    subcode: string | null;
    count: number;
  }>;
}

export interface OperatorEscalationsAndOutcomes {
  resolved_work_tasks: number;
  work_reject_count: number;
  work_reject_share: number | null;
  work_reject_pct: number | null;
  escalation_count: number;
  work_tasks_with_escalation: number;
  work_escalation_task_share: number | null;
  work_escalation_task_pct: number | null;
  escalations_by_kind: Record<string, number>;
  work_outcomes_breakdown: Record<string, number>;
  resolved_add_tasks: number;
  add_deny_count: number;
  add_deny_share: number | null;
  add_deny_pct: number | null;
  add_deny_reasons: Record<string, number>;
  add_outcomes_breakdown: Record<string, number>;
  resolved_preflight_tasks: number;
  preflight_outcomes_breakdown: Record<string, number>;
  resolved_delete_tasks: number;
  delete_outcomes_breakdown: Record<string, number>;
}

export interface OperatorStepsBucket {
  steps: number;
  count: number;
  trace_ids: string[];
}

export interface OperatorStepsExemplar {
  trace_id: string;
  request_id: string;
  session_id: string | null;
  steps: number;
  duration_ms: number | null;
  path: string;
  outcome: string | null;
}

export interface OperatorStepsSummary {
  unit: "turns";
  method: "linear_interpolation";
  sample_size: number;
  mean: number | null;
  p50: number | null;
  p95: number | null;
  max: number | null;
  distribution: OperatorStepsBucket[];
  tail_exemplars: OperatorStepsExemplar[];
}

export interface OperatorLatencyAggregate {
  sample_size: number;
  missing_count: number;
  min_s: number | null;
  p50_s: number | null;
  p95_s: number | null;
  max_s: number | null;
}

export interface OperatorLatencyExemplar {
  trace_id: string;
  request_id: string;
  session_id: string | null;
  duration_s: number;
  wait_s: number | null;
  steps: number;
  path: string;
  outcome: string | null;
}

export interface OperatorLatenciesSummary {
  unit: "seconds";
  method: "linear_interpolation";
  task_e2e: OperatorLatencyAggregate;
  by_path: Record<string, OperatorLatencyAggregate>;
  by_outcome: Record<
    string,
    {
      sample_size: number;
      missing_count: number;
      p50_s: number | null;
      p95_s: number | null;
    }
  >;
  wait_summary: {
    unit: "seconds";
    tasks_with_wait: number;
    total_wait_s: number;
    p50_wait_s: number | null;
    p95_wait_s: number | null;
    max_wait_s: number | null;
    missing_wait_count: number;
  };
  minimal_path: {
    unit: "seconds";
    method: "linear_interpolation";
    budget_p95_s: number;
    eligible_tasks: number;
    sample_size: number;
    missing_count: number;
    missing_reasons: Record<string, number>;
    p50_s: number | null;
    p95_s: number | null;
    within_budget: boolean | null;
  };
  tail_exemplars: OperatorLatencyExemplar[];
  u_series: {
    sessions_monotonic: {
      unit: "seconds";
      sample_size: number;
      missing_count: number;
      p50_s: number | null;
      p95_s: number | null;
    };
    model_physical_attempts: {
      unit: "seconds";
      sample_size: number;
      missing_count: number;
      p50_s: number | null;
      p95_s: number | null;
    };
    model_logical_calls: {
      unit: "seconds";
      sample_size: number;
      missing_count: number;
      p50_s: number | null;
      p95_s: number | null;
    };
  };
}

export interface OperatorGpuAndCost {
  currency: "USD";
  gpu_hourly_rate_usd: number | null;
  measured_attempts: number;
  total_physical_sends: number;
  attempt_coverage_ratio: number | null;
  attempt_coverage_label: string;
  fully_measured_tasks: number;
  total_gpu_tasks: number;
  task_coverage_ratio: number | null;
  task_coverage_label: string;
  measured_gpu_seconds_lower_bound: number | null;
  measured_gpu_hours_lower_bound: number | null;
  measured_cost_usd_lower_bound: number | null;
  total_gpu_seconds: number | null;
  total_gpu_hours: number | null;
  total_cost_usd: number | null;
  mean_task_gpu_seconds: number | null;
  mean_task_cost_usd: number | null;
}

export interface OperatorSessionsSummary {
  opened_in_window: number;
  closed_in_window: number;
  unclosed_count: number;
  close_reasons_breakdown: Record<string, number>;
  completed_tasks_count: number;
  unterminated_tasks_count: number;
  excluded_contaminated_tasks: number;
  excluded_contaminated_sessions: number;
  excluded_replay_tasks: number;
  duplicate_events_collapsed: number;
}

export type OperatorPhoenixOverviewStatus =
  | "disabled_client"
  | "unconfigured"
  | "configured"
  | "unreachable"
  | "available";

export interface OperatorOverviewResponse {
  snapshot_id: string;
  captured_at_utc: string;
  env: OperatorEnv;
  filters: OperatorFilters;
  slis: OperatorSlis;
  format_breakdown: OperatorFormatBreakdown;
  attempts_and_ttft: OperatorAttemptsAndTtft;
  tools: OperatorToolsSummary;
  escalations_and_outcomes: OperatorEscalationsAndOutcomes;
  steps: OperatorStepsSummary;
  latencies: OperatorLatenciesSummary;
  gpu_and_cost: OperatorGpuAndCost;
  sessions_summary: OperatorSessionsSummary;
  gaps: OperatorGap[];
  phoenix_status: OperatorPhoenixOverviewStatus;
}

export interface OperatorToolProvenance {
  call_id: string | null;
  name: string | null;
  tool_class: string;
  outcome: string | null;
  is_fixture: boolean;
}

export interface OperatorRequestItem {
  trace_id: string;
  request_id: string;
  session_id: string | null;
  scope_kind: string;
  scope_id: string;
  request_kind: string;
  path: string;
  outcome: string | null;
  close_reason: string | null;
  observed_at_utc: string | null;
  started_at_utc: string | null;
  completed: boolean;
  steps: number;
  logical_calls: number;
  physical_sends: number;
  retries: number;
  unterminated_attempts: number;
  tool_calls: number;
  tool_errors: number;
  tool_interrupted: number;
  tool_rejected: number;
  escalations: number;
  duration_ns: number | null;
  duration_ms: number | null;
  duration_reason: string | null;
  wait_ns: number | null;
  wait_ms: number | null;
  wait_reason: string | null;
  ttft_p50_ms: number | null;
  ttft_p95_ms: number | null;
  ttft_measured_attempts: number;
  ttft_denominator_attempts: number;
  ttft_coverage: string;
  gpu_seconds: number | null;
  gpu_cost_usd: number | null;
  gpu_complete: boolean;
  gpu_measured_attempts: number;
  gpu_total_attempts: number;
  gpu_measured_lower_bound_s: number | null;
  minimal_path_eligible: boolean;
  minimal_e2e_ns: number | null;
  minimal_e2e_reason: string | null;
  is_contaminated: boolean;
  has_fixture_events: boolean;
  incomplete: boolean;
  tool_provenance: OperatorToolProvenance[];
}

export interface OperatorRequestsListResponse {
  snapshot_id: string;
  captured_at_utc: string;
  total_count: number;
  items: OperatorRequestItem[];
}

export interface OperatorTraceStep {
  event_id: string;
  seq: number;
  kind: string;
  observed_at_utc: string | null;
  role: string | null;
  turn_id: string | null;
  run_id: string | null;
  call_id: string | null;
  parent_call_id: string | null;
  model_call_id: string | null;
  attempt_no: number | null;
  span_id: string | null;
  parent_span_id: string | null;
  duration_ms: number | null;
  duration_reason: string | null;
  is_fixture: boolean;
  tool_name: string | null;
  tool_class: string | null;
  outcome: string | null;
  status: string | null;
  http_status: number | null;
  error_code: string | null;
  error_subcode: string | null;
  reject_reason: string | null;
  ttft_ms: number | null;
  ttft_missing_reason: string | null;
  gpu_seconds: number | null;
  gpu_complete: boolean | null;
  prompt_eval_count: number | null;
  eval_count: number | null;
  format_valid: boolean | null;
  fmt_json: boolean | null;
  fmt_schema: boolean | null;
  executed: boolean | null;
  ssh_outcome: string | null;
  add_step: string | null;
  escalation_kind: string | null;
  close_reason: string | null;
  phoenix_span_verified: boolean | null;
  phoenix_span_url: string | null;
  thinking?: string | null;
  model_output?: Record<string, unknown> | null;
  model_input_messages?: Array<Record<string, unknown>> | null;
  tool_args?: Record<string, unknown> | null;
  tool_result?: unknown;
  tool_wire_str?: string | null;
  tool_error?: Record<string, unknown> | null;
  first_problem?: Record<string, unknown> | string | null;
  message_kind?: string | null;
  message_content?: Record<string, unknown> | string | null;
  raw_payload?: Record<string, unknown> | null;
}

export interface OperatorTaskDigest {
  user_prompts: string[];
  final_reply: string | null;
  cards_shown: Array<Record<string, unknown>>;
  questions_asked: string[];
  agents_invoked: string[];
  tools_invoked_count: number;
  model_calls_count: number;
  format_retries_count: number;
  errors_count: number;
  total_gpu_seconds: number | null;
  total_gpu_cost_usd: number | null;
}

export type OperatorPhoenixTraceStatus =
  | "disabled_client"
  | "unconfigured"
  | "verified"
  | "missing_in_phoenix"
  | "unreachable"
  | "http_error";

export interface OperatorTraceDetailResponse {
  snapshot_id: string;
  captured_at_utc: string;
  trace_id: string;
  trace_mode: string | null;
  env: OperatorEnv | null;
  request_id: string | null;
  scope_kind: string | null;
  scope_id: string | null;
  session_id: string | null;
  path: string | null;
  outcome: string | null;
  close_reason: string | null;
  correlation_status: string;
  complete: boolean;
  incomplete: boolean;
  duration_ms: number | null;
  duration_reason: string | null;
  wait_ms: number | null;
  wait_reason: string | null;
  steps_count: number;
  phoenix_status: OperatorPhoenixTraceStatus;
  phoenix_url: string | null;
  phoenix_error_reason: string | null;
  task_digest?: OperatorTaskDigest;
  steps: OperatorTraceStep[];
  gaps: OperatorGap[];
  incomplete_reasons: string[];
}

export interface OperatorQueryParams {
  env?: OperatorEnv;
  series?: string;
  build_hash?: string;
  path?: OperatorPathFilter;
  from_utc?: string;
  to_utc?: string;
  include_eval_mixed?: boolean;
  gpu_hourly_rate_usd?: number;
}

export interface OperatorRequestsQueryParams extends OperatorQueryParams {
  sort_by?: OperatorSortKey;
  sort_dir?: OperatorSortDir;
  limit?: number;
  offset?: number;
}
