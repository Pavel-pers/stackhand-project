"""O-05 (05.7): Strictly read-only, secret-safe Operator Dashboard API (`/api/operator/...`).

Security & isolation invariants (RD-008 item 4):
- All routes are mounted with ``include_in_schema=False`` so ``frontend/openapi.json`` and
  ``frontend/src/api/generated.ts`` stay 100% isolated from operator metrics.
- Every response carries ``Cache-Control: no-store`` and validates through strict Pydantic v2
  models (``ConfigDict(extra="forbid")``).
- ZERO SSH keys, ZERO chat message texts, ZERO prompts/thinking, ZERO raw tool outputs,
  ZERO IPs, ZERO usernames, and ZERO ``fixture_ref`` paths ever leave this boundary.
- In ``env == "client"``, ZERO outbound network calls are performed (``phoenix_status="disabled_client"``).
- In ``env == "eval"``, Phoenix checks strictly use ``trust_env=False``, ``follow_redirects=False``,
  and explicit allowlisted headers (01c / 05.7), degrading gracefully to local SQLite metrics if
  Phoenix is unreachable.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Annotated, Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from fastapi import APIRouter, Path, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from stackhand.app.config import DEFAULT_GPU_HOURLY_RATE_USD
from stackhand.app.db import utc_now_iso
from stackhand.app.journal import assert_no_secrets
from stackhand.app.metrics import (
    _classify_tool_name,
    _coerce_binary_flag,
    _extract_measured_gpu_seconds,
    _extract_ttft_ns,
    _extract_usage_counts,
    _infer_task_path,
    _is_non_neg_int,
    _normalize_raw_event,
    _resolve_event_utc,
    compute_operator_overview,
    list_operator_requests,
)
from stackhand.app.telemetry import lookup_trace
from stackhand.observability.contracts import is_otel_trace_id, normalize_role_name
from stackhand.observability.safe_log import contains_secret_or_forbidden_material

if TYPE_CHECKING:
    from stackhand.app.api import AppServices

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_SAFE_ERROR_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")


# ---------------------------------------------------------------------------
# Strict Read-Only Pydantic v2 Response Models (`extra="forbid"`)
# ---------------------------------------------------------------------------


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
    steps: list[OperatorTraceStepResponse]
    gaps: list[OperatorGapResponse]
    incomplete_reasons: list[str]


# ---------------------------------------------------------------------------
# Internal Helpers (Phoenix 01c / Safe Step Projection)
# ---------------------------------------------------------------------------


def _derive_phoenix_base_url(services: AppServices) -> str | None:
    raw: str | None = getattr(services, "phoenix_base_url", None)
    if not raw and services.telemetry is not None:
        raw = services.telemetry.phoenix_otlp_endpoint
    if not raw and services.config is not None:
        raw = services.config.phoenix_otlp_endpoint
    if not isinstance(raw, str) or not raw.strip():
        return None
    parsed = urlsplit(raw.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    clean_path = parsed.path.rstrip("/").removesuffix("/v1/traces")
    return f"{parsed.scheme}://{parsed.netloc}{clean_path}"


def _derive_phoenix_headers(services: AppServices) -> dict[str, str]:
    headers: dict[str, str] = {"accept": "application/json"}
    if services.config is not None and services.config.phoenix_api_key is not None:
        token = services.config.phoenix_api_key.get_secret_value().strip()
        if token and "\r" not in token and "\n" not in token:
            headers["authorization"] = f"Bearer {token}"
    return headers


def _probe_phoenix_health(
    base_url: str,
    *,
    headers: Mapping[str, str],
    transport: httpx.BaseTransport | None = None,
    timeout_s: float = 1.5,
) -> tuple[Literal["available", "unreachable"], str | None]:
    """Check Phoenix health strictly obeying 01c (`trust_env=False`, `follow_redirects=False`, explicit headers)."""
    try:
        with httpx.Client(
            base_url=base_url,
            trust_env=False,
            follow_redirects=False,
            headers=dict(headers),
            timeout=timeout_s,
            transport=transport,
        ) as http:
            resp = http.get("/healthz")
            if 300 <= resp.status_code < 400:
                return "unreachable", "phoenix_redirect_blocked"
            if resp.status_code == 200:
                return "available", None
            return "unreachable", "phoenix_http_error"
    except httpx.TimeoutException:
        return "unreachable", "phoenix_timeout"
    except (httpx.TransportError, OSError):
        return "unreachable", "phoenix_unreachable"


def _safe_code(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    stripped = raw.strip()
    if not stripped or not _SAFE_ERROR_CODE_RE.fullmatch(stripped):
        return None
    if contains_secret_or_forbidden_material(stripped):
        return None
    return stripped


def _project_safe_trace_step(
    ev: Mapping[str, Any],
    *,
    mdv_by_key: Mapping[tuple[str, str, str], Mapping[str, Any]],
    verified_span_ids: set[str] | None,
    phoenix_trace_url: str | None,
    phoenix_span_urls: Mapping[str, str] | None = None,
) -> OperatorTraceStepResponse:
    """Project ONE journal event into strictly safe technical fields (ZERO prompts/text/keys/IPs/raw outputs)."""
    kind = str(ev["kind"])
    p = ev["payload"] if isinstance(ev.get("payload"), Mapping) else {}
    eff_utc, _ = _resolve_event_utc(ev)

    norm_role: str | None = None
    if isinstance(ev.get("role"), str):
        try:
            norm_role = normalize_role_name(ev["role"])
        except ValueError:
            norm_role = None

    dur_ns = ev.get("duration_ns")
    if not _is_non_neg_int(dur_ns) and kind == "model.finished" and _is_non_neg_int(p.get("elapsed_ns")):
        dur_ns = int(p["elapsed_ns"])
    dur_ms = (float(dur_ns) / 1e6) if _is_non_neg_int(dur_ns) else None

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

    if kind in ("tool.started", "tool.finished", "tool.rejected"):
        raw_tname = p.get("name")
        if isinstance(raw_tname, str) and raw_tname.strip() and not contains_secret_or_forbidden_material(raw_tname):
            tool_name = raw_tname.strip()
            tool_class = _classify_tool_name(tool_name, p.get("tool_class"))
        if kind == "tool.finished":
            outcome = _safe_code(p.get("outcome"))
            executed = bool(p.get("executed", True))
            err_obj = p.get("error")
            if isinstance(err_obj, Mapping):
                error_code = _safe_code(err_obj.get("code"))
                error_subcode = _safe_code(err_obj.get("subcode"))
        elif kind == "tool.rejected":
            outcome = "rejected"
            executed = False
            reject_reason = _safe_code(p.get("reason"))
            fv_r = _coerce_binary_flag(p.get("format_valid"))
            fj_r = _coerce_binary_flag(p.get("fmt_json"))
            fs_r = _coerce_binary_flag(p.get("fmt_schema"))
            format_valid = fv_r if isinstance(fv_r, bool) else None
            fmt_json = fj_r if isinstance(fj_r, bool) else None
            fmt_schema = fs_r if isinstance(fs_r, bool) else None

    elif kind == "model.finished":
        status = _safe_code(p.get("status"))
        raw_http = p.get("http_status")
        if isinstance(raw_http, int) and not isinstance(raw_http, bool):
            http_status = raw_http
        ttft_ns_val, ttft_miss = _extract_ttft_ns(p)
        if ttft_ns_val is not None:
            ttft_ms = ttft_ns_val / 1e6
        else:
            ttft_missing_reason = _safe_code(ttft_miss)
        gpu_seconds = _extract_measured_gpu_seconds(p)
        if isinstance(p.get("gpu_complete"), bool):
            gpu_complete = bool(p["gpu_complete"])
        elif gpu_seconds is not None:
            gpu_complete = True
        prompt_eval_count, eval_count = _extract_usage_counts(p)

        mcid = ev.get("model_call_id")
        mdv = mdv_by_key.get((str(ev["scope_kind"]), str(ev["scope_id"]), str(mcid))) if mcid else None
        if mdv is not None:
            fv = _coerce_binary_flag(mdv.get("format_valid"))
            fj = _coerce_binary_flag(mdv.get("fmt_json"))
            fs = _coerce_binary_flag(mdv.get("fmt_schema"))
            ex = _coerce_binary_flag(mdv.get("executed"))
            format_valid = fv if isinstance(fv, bool) else None
            fmt_json = fj if isinstance(fj, bool) else None
            fmt_schema = fs if isinstance(fs, bool) else None
            executed = ex if isinstance(ex, bool) else None
        elif int(ev.get("schema_version", 2)) < 2:
            fv_leg = _coerce_binary_flag(p.get("format_valid"))
            format_valid = fv_leg if isinstance(fv_leg, bool) else None

    elif kind == "model.preflight":
        outcome = "sent" if p.get("sent") is True else "rejected"
        reject_reason = _safe_code(p.get("reason"))

    elif kind == "agent.finished":
        res_obj = p.get("result")
        raw_out = p.get("outcome") or (res_obj.get("action") if isinstance(res_obj, Mapping) else None)
        outcome = _safe_code(raw_out)
        raw_ek = p.get("escalation_kind") or (res_obj.get("kind") if isinstance(res_obj, Mapping) else None)
        escalation_kind = _safe_code(raw_ek)
        close_reason = _safe_code(p.get("close_reason"))

    elif kind == "ssh.attempt":
        ssh_outcome = _safe_code(p.get("outcome"))
        outcome = ssh_outcome
        error_code = _safe_code(p.get("error_code"))

    elif kind == "add.step":
        add_step = _safe_code(p.get("step"))
        outcome = _safe_code(p.get("outcome"))
        error_code = _safe_code(p.get("code"))

    elif kind == "turn.finished":
        outcome = _safe_code(p.get("outcome"))

    elif kind == "request.finished":
        outcome = _safe_code(p.get("outcome"))
        close_reason = _safe_code(p.get("close_reason"))

    elif kind == "session.closed":
        close_reason = _safe_code(p.get("reason"))
        outcome = close_reason

    elif kind == "feedback":
        outcome = _safe_code(p.get("rating"))

    elif kind == "system.error":
        outcome = "error"
        error_code = _safe_code(p.get("code"))

    raw_span_id = ev.get("span_id")
    span_id = str(raw_span_id).strip() if raw_span_id is not None and str(raw_span_id).strip() else None
    parent_span_id = str(ev["parent_span_id"]) if ev.get("parent_span_id") is not None else None
    phx_span_verified: bool | None = None
    phx_span_url: str | None = None
    if span_id is not None:
        lower_sid = span_id.lower()
        if verified_span_ids is not None:
            phx_span_verified = lower_sid in verified_span_ids
        if phoenix_trace_url is not None:
            if phoenix_span_urls is not None and lower_sid in phoenix_span_urls:
                phx_span_url = phoenix_span_urls[lower_sid]
            else:
                phx_span_url = phoenix_trace_url

    step = OperatorTraceStepResponse(
        event_id=str(ev["event_id"]),
        seq=int(ev["seq"]),
        kind=kind,
        observed_at_utc=eff_utc,
        role=norm_role,
        turn_id=str(ev["turn_id"]) if ev.get("turn_id") is not None else None,
        run_id=str(ev["run_id"]) if ev.get("run_id") is not None else None,
        call_id=str(ev["call_id"]) if ev.get("call_id") is not None else None,
        parent_call_id=str(ev["parent_call_id"]) if ev.get("parent_call_id") is not None else None,
        model_call_id=str(ev["model_call_id"]) if ev.get("model_call_id") is not None else None,
        attempt_no=int(ev["attempt_no"]) if isinstance(ev.get("attempt_no"), int) else None,
        span_id=span_id,
        parent_span_id=parent_span_id,
        duration_ms=dur_ms,
        duration_reason=_safe_code(ev.get("duration_reason")),
        is_fixture=bool(ev.get("is_fixture", False) or p.get("is_fixture") is True),
        tool_name=tool_name,
        tool_class=tool_class,
        outcome=outcome,
        status=status,
        http_status=http_status,
        error_code=error_code,
        error_subcode=error_subcode,
        reject_reason=reject_reason,
        ttft_ms=ttft_ms,
        ttft_missing_reason=ttft_missing_reason,
        gpu_seconds=gpu_seconds,
        gpu_complete=gpu_complete,
        prompt_eval_count=prompt_eval_count,
        eval_count=eval_count,
        format_valid=format_valid,
        fmt_json=fmt_json,
        fmt_schema=fmt_schema,
        executed=executed,
        ssh_outcome=ssh_outcome,
        add_step=add_step,
        escalation_kind=escalation_kind,
        close_reason=close_reason,
        phoenix_span_verified=phx_span_verified,
        phoenix_span_url=phx_span_url,
    )
    assert_no_secrets(step.model_dump())
    return step


# ---------------------------------------------------------------------------
# FastAPI Router Builder (Mounted with `include_in_schema=False`)
# ---------------------------------------------------------------------------


def build_operator_router(
    services: AppServices,
    *,
    effective_env: Literal["client", "eval"],
) -> APIRouter:
    """Build strictly read-only `/api/operator/...` router hidden from public OpenAPI."""
    router = APIRouter(prefix="/api/operator", include_in_schema=False)

    def _resolve_query_env(requested_env: Literal["client", "eval"] | None) -> Literal["client", "eval"]:
        if requested_env is None:
            return effective_env
        if effective_env == "client" and requested_env != "client":
            raise ValueError("Client environment forbids querying eval telemetry.")
        return requested_env

    def _resolve_gpu_rate(requested_rate: float | None) -> float | None:
        if requested_rate is not None:
            return requested_rate
        if services.config is not None:
            return services.config.gpu_hourly_rate_usd
        return DEFAULT_GPU_HOURLY_RATE_USD

    @router.get(
        "/overview",
        response_model=OperatorOverviewResponse,
        include_in_schema=False,
    )
    async def get_operator_overview(
        response: Response,
        env: Literal["client", "eval"] | None = Query(default=None),
        series: str | None = Query(default=None),
        build_hash: str | None = Query(default=None),
        path: Literal["all", "work", "add", "preflight", "delete"] = Query(default="all"),
        from_utc: str | None = Query(default=None),
        to_utc: str | None = Query(default=None),
        include_eval_mixed: bool = Query(default=False),
        gpu_hourly_rate_usd: float | None = Query(default=None, ge=0.0),
        check_phoenix: bool = Query(default=True),
    ) -> OperatorOverviewResponse | JSONResponse:
        try:
            query_env = _resolve_query_env(env)
            eff_mixed = bool(include_eval_mixed) if query_env == "eval" else False
            eff_rate = _resolve_gpu_rate(gpu_hourly_rate_usd)
            report = compute_operator_overview(
                services.engine,
                env=query_env,
                from_utc=from_utc,
                to_utc=to_utc,
                series_id=series,
                build_hash=build_hash,
                path=path,
                include_eval_mixed=eff_mixed,
                gpu_hourly_rate_usd=eff_rate,
            )
        except ValueError as exc:
            return JSONResponse(
                status_code=400,
                content=OperatorErrorResponse(code="invalid_query", message=str(exc)).model_dump(),
                headers=_NO_STORE_HEADERS,
            )
        except (SQLAlchemyError, OSError):
            return JSONResponse(
                status_code=500,
                content=OperatorErrorResponse(
                    code="storage_unavailable",
                    message="Хранилище журнала временно недоступно.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        payload = report.to_dict(include_requests=False)
        gaps_list = list(payload["gaps"])

        phoenix_status: Literal["disabled_client", "unconfigured", "configured", "unreachable", "available"]
        if effective_env == "client" or query_env == "client":
            phoenix_status = "disabled_client"
        else:
            phx_base = _derive_phoenix_base_url(services)
            if phx_base is None:
                phoenix_status = "unconfigured"
            elif not check_phoenix:
                phoenix_status = "configured"
            else:
                phx_transport = getattr(services, "phoenix_transport", None)
                phx_health, phx_err = _probe_phoenix_health(
                    phx_base,
                    headers=_derive_phoenix_headers(services),
                    transport=phx_transport,
                )
                phoenix_status = phx_health
                if phx_err is not None:
                    gaps_list.append(
                        {
                            "code": phx_err,
                            "reason": "Arize Phoenix недоступен; показаны локальные расчёты SQLite.",
                            "count": 1,
                            "event_id": None,
                            "trace_id": None,
                            "model_call_id": None,
                        }
                    )

        payload["phoenix_status"] = phoenix_status
        payload["gaps"] = gaps_list
        validated = OperatorOverviewResponse.model_validate(payload)
        assert_no_secrets(validated.model_dump())
        response.headers["Cache-Control"] = "no-store"
        return validated

    @router.get(
        "/requests",
        response_model=OperatorRequestsListResponse,
        include_in_schema=False,
    )
    async def get_operator_requests(
        response: Response,
        env: Literal["client", "eval"] | None = Query(default=None),
        series: str | None = Query(default=None),
        build_hash: str | None = Query(default=None),
        path: Literal["all", "work", "add", "preflight", "delete"] = Query(default="all"),
        from_utc: str | None = Query(default=None),
        to_utc: str | None = Query(default=None),
        include_eval_mixed: bool = Query(default=False),
        gpu_hourly_rate_usd: float | None = Query(default=None, ge=0.0),
        sort_by: Literal[
            "observed_at_utc", "duration_ns", "steps", "wait_ns", "ttft_ms", "gpu_cost_usd"
        ] = Query(default="observed_at_utc"),
        sort_dir: Literal["asc", "desc"] = Query(default="desc"),
        limit: int = Query(default=200, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
    ) -> OperatorRequestsListResponse | JSONResponse:
        try:
            query_env = _resolve_query_env(env)
            eff_mixed = bool(include_eval_mixed) if query_env == "eval" else False
            eff_rate = _resolve_gpu_rate(gpu_hourly_rate_usd)
            snap_id, captured_at, total_count, items = list_operator_requests(
                services.engine,
                env=query_env,
                from_utc=from_utc,
                to_utc=to_utc,
                series_id=series,
                build_hash=build_hash,
                path=path,
                include_eval_mixed=eff_mixed,
                gpu_hourly_rate_usd=eff_rate,
                sort_by=sort_by,
                sort_dir=sort_dir,
                limit=limit,
                offset=offset,
            )
        except ValueError as exc:
            return JSONResponse(
                status_code=400,
                content=OperatorErrorResponse(code="invalid_query", message=str(exc)).model_dump(),
                headers=_NO_STORE_HEADERS,
            )
        except (SQLAlchemyError, OSError):
            return JSONResponse(
                status_code=500,
                content=OperatorErrorResponse(
                    code="storage_unavailable",
                    message="Хранилище журнала временно недоступно.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        validated = OperatorRequestsListResponse.model_validate(
            {
                "snapshot_id": snap_id,
                "captured_at_utc": captured_at,
                "total_count": total_count,
                "items": [it.to_dict() for it in items],
            }
        )
        assert_no_secrets(validated.model_dump())
        response.headers["Cache-Control"] = "no-store"
        return validated

    @router.get(
        "/traces/{trace_id}",
        response_model=OperatorTraceDetailResponse,
        include_in_schema=False,
    )
    async def get_operator_trace_detail(
        trace_id: Annotated[str, Path(min_length=1, max_length=160)],
        response: Response,
    ) -> OperatorTraceDetailResponse | JSONResponse:
        clean_tid = trace_id.strip()
        if not clean_tid or contains_secret_or_forbidden_material(clean_tid):
            return JSONResponse(
                status_code=400,
                content=OperatorErrorResponse(
                    code="invalid_trace_id",
                    message="Некорректный идентификатор трейса.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        snap_id = f"snap-{uuid4().hex[:16]}"
        captured_at = utc_now_iso()

        try:
            # 1. Local SQLite lookup inside a single consistent read snapshot.
            with services.engine.connect() as conn, conn.begin():
                req_row = conn.execute(
                    text("SELECT * FROM request_records WHERE trace_id = :tid LIMIT 1"),
                    {"tid": clean_tid},
                ).mappings().first()

                if req_row is not None:
                    ev_rows = conn.execute(
                        text(
                            "SELECT * FROM journal_events "
                            "WHERE trace_id = :tid OR request_id = :rid "
                            "ORDER BY scope_kind ASC, scope_id ASC, seq ASC, event_id ASC"
                        ),
                        {"tid": clean_tid, "rid": str(req_row["request_id"])},
                    ).mappings().all()
                else:
                    ev_rows = conn.execute(
                        text(
                            "SELECT * FROM journal_events "
                            "WHERE trace_id = :tid "
                            "ORDER BY scope_kind ASC, scope_id ASC, seq ASC, event_id ASC"
                        ),
                        {"tid": clean_tid},
                    ).mappings().all()

                mdv_rows = conn.execute(
                    text(
                        "SELECT scope_kind, scope_id, model_call_id, format_valid, fmt_json, fmt_schema, executed "
                        "FROM model_dispatch_validations"
                    )
                ).mappings().all()

                session_mode_val: str | None = None
                target_sid = (
                    str(req_row["session_id"])
                    if (req_row is not None and req_row.get("session_id"))
                    else next(
                        (str(r["scope_id"]) for r in ev_rows if r.get("scope_kind") == "session"),
                        None,
                    )
                )
                if target_sid is not None:
                    open_row = conn.execute(
                        text(
                            "SELECT payload FROM journal_events "
                            "WHERE scope_kind = 'session' AND scope_id = :sid AND kind = 'session.opened' "
                            "LIMIT 1"
                        ),
                        {"sid": target_sid},
                    ).first()
                    if open_row is not None:
                        try:
                            open_p = json.loads(str(open_row[0]))
                            if isinstance(open_p, Mapping) and isinstance(open_p.get("mode"), str):
                                session_mode_val = open_p["mode"]
                        except ValueError:
                            pass

            # Local lookup_trace (never calls Phoenix directly here; Phoenix is verified below strictly in eval!)
            lookup_rep = lookup_trace(clean_tid, engine=services.engine)
        except (SQLAlchemyError, OSError):
            return JSONResponse(
                status_code=500,
                content=OperatorErrorResponse(
                    code="storage_unavailable",
                    message="Хранилище журнала временно недоступно.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        if req_row is None and not ev_rows:
            return JSONResponse(
                status_code=404,
                content=OperatorErrorResponse(
                    code="trace_not_found",
                    message="Трейс не найден в локальном журнале.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        # Enforce client contour boundary: client app cannot view eval traces.
        resolved_env = lookup_rep.env
        if effective_env == "client" and resolved_env == "eval":
            return JSONResponse(
                status_code=404,
                content=OperatorErrorResponse(
                    code="trace_not_found",
                    message="Трейс не найден в клиентском контуре.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        norm_events = [
            _normalize_raw_event(dict(r), default_env=resolved_env or effective_env)
            for r in ev_rows
        ]
        mdv_map: dict[tuple[str, str, str], dict[str, Any]] = {
            (str(r["scope_kind"]), str(r["scope_id"]), str(r["model_call_id"])): dict(r)
            for r in mdv_rows
        }

        gaps_out: list[OperatorGapResponse] = [
            OperatorGapResponse(
                code=g.code,
                reason=g.detail_code or g.code,
                count=1,
                event_id=g.event_id,
                trace_id=clean_tid,
                model_call_id=None,
            )
            for g in lookup_rep.gaps
        ]
        incomplete_reasons = list(lookup_rep.incomplete_reasons)

        # Optional Phoenix verification strictly in eval mode (01c / 05.7)!
        phoenix_status: Literal[
            "disabled_client",
            "unconfigured",
            "verified",
            "missing_in_phoenix",
            "unreachable",
            "http_error",
        ]
        phoenix_url: str | None = None
        phoenix_span_urls: dict[str, str] | None = None
        phoenix_err_reason: str | None = None
        verified_span_ids: set[str] | None = None

        if effective_env == "client" or resolved_env == "client" or lookup_rep.trace_mode == "local_client":
            phoenix_status = "disabled_client"
        else:
            phx_base = _derive_phoenix_base_url(services)
            if phx_base is None or not is_otel_trace_id(clean_tid):
                phoenix_status = "unconfigured"
            else:
                from stackhand.observability.phoenix import (
                    build_phoenix_trace_url,
                    fetch_phoenix_trace_spans,
                    resolve_phoenix_project_node_id,
                    verify_phoenix_span_exists,
                )

                project_identifier = "default"
                phx_timeout_s = 3.0
                phx_headers = _derive_phoenix_headers(services)
                phx_transport = getattr(services, "phoenix_transport", None)
                fetch_res = fetch_phoenix_trace_spans(
                    phx_base,
                    project_identifier=project_identifier,
                    trace_id=clean_tid,
                    limit=1000,
                    timeout_s=phx_timeout_s,
                    headers=phx_headers,
                    mode="auto",
                    transport=phx_transport,
                )
                if not fetch_res.ok:
                    phoenix_err_reason = fetch_res.error_reason or "phoenix_unreachable"
                    phoenix_status = (
                        "http_error" if phoenix_err_reason == "phoenix_http_error" else "unreachable"
                    )
                    gaps_out.append(
                        OperatorGapResponse(
                            code=phoenix_err_reason,
                            reason="Не удалось получить спаны из Arize Phoenix; показаны локальные шаги SQLite.",
                            count=1,
                            trace_id=clean_tid,
                        )
                    )
                    if phoenix_err_reason not in incomplete_reasons:
                        incomplete_reasons.append(phoenix_err_reason)
                else:
                    verified_span_ids = {
                        sp.span_id.lower()
                        for sp in fetch_res.spans
                        if sp.trace_id.lower() == clean_tid.lower()
                    }
                    root_span_id = (
                        str(req_row["root_span_id"]).lower()
                        if (req_row is not None and req_row.get("root_span_id"))
                        else None
                    )
                    span_found = bool(verified_span_ids)
                    if root_span_id is not None and root_span_id not in verified_span_ids:
                        exists_ok, exists_err = verify_phoenix_span_exists(
                            phx_base,
                            project_identifier=project_identifier,
                            trace_id=clean_tid,
                            span_id=root_span_id,
                            timeout_s=phx_timeout_s,
                            headers=phx_headers,
                            mode="auto",
                            transport=phx_transport,
                        )
                        if exists_ok:
                            verified_span_ids.add(root_span_id)
                            span_found = True
                        elif exists_err and exists_err != "span_not_found":
                            phoenix_err_reason = exists_err

                    if span_found:
                        phoenix_status = "verified"
                        project_node_id = resolve_phoenix_project_node_id(
                            phx_base,
                            project_name=project_identifier,
                            timeout_s=min(phx_timeout_s, 3.0),
                            headers=phx_headers,
                            transport=phx_transport,
                        )
                        if project_node_id:
                            phoenix_url = build_phoenix_trace_url(
                                phx_base,
                                project_node_id=project_node_id,
                                trace_id=clean_tid,
                            )
                            phoenix_span_urls = {
                                sid.lower(): build_phoenix_trace_url(
                                    phx_base,
                                    project_node_id=project_node_id,
                                    trace_id=clean_tid,
                                    span_node_id=node_id,
                                )
                                for sid, node_id in fetch_res.span_node_ids.items()
                                if isinstance(sid, str)
                                and sid.strip()
                                and isinstance(node_id, str)
                                and node_id.strip()
                            }
                    else:
                        phoenix_status = "missing_in_phoenix"
                        phoenix_err_reason = "span_not_found"
                        gaps_out.append(
                            OperatorGapResponse(
                                code="phoenix_span_missing",
                                reason="Трейс не найден в индексе Arize Phoenix; показаны локальные шаги SQLite.",
                                count=1,
                                trace_id=clean_tid,
                            )
                        )
                        if "phoenix_span_missing" not in incomplete_reasons:
                            incomplete_reasons.append("phoenix_span_missing")

        steps = [
            _project_safe_trace_step(
                ev,
                mdv_by_key=mdv_map,
                verified_span_ids=verified_span_ids,
                phoenix_trace_url=phoenix_url,
                phoenix_span_urls=phoenix_span_urls,
            )
            for ev in norm_events
        ]

        # Count unique role turns (same definition as steps metric!)
        turn_keys: set[tuple[str, str, str, str]] = set()
        for ev in norm_events:
            if ev["kind"] in ("turn.started", "turn.finished", "model.started", "model.finished"):
                raw_r = ev.get("role")
                raw_t = ev.get("turn_id")
                if isinstance(raw_r, str) and isinstance(raw_t, str) and raw_t.strip():
                    try:
                        turn_keys.add((clean_tid, normalize_role_name(raw_r), ev.get("run_id") or "", raw_t.strip()))
                    except ValueError:
                        continue

        scope_kind = lookup_rep.scope_kind or (
            str(req_row["scope_kind"]) if req_row is not None else (norm_events[0]["scope_kind"] if norm_events else None)
        )
        scope_id = lookup_rep.scope_id or (
            str(req_row["scope_id"]) if req_row is not None else (norm_events[0]["scope_id"] if norm_events else None)
        )
        session_id = (
            str(req_row["session_id"])
            if (req_row is not None and req_row.get("session_id"))
            else (scope_id if scope_kind == "session" else None)
        )
        t_path = _infer_task_path(
            request_kind=str(req_row["request_kind"]) if (req_row is not None and req_row.get("request_kind")) else None,
            scope_kind=scope_kind or "session",
            session_mode=session_mode_val,
            events=norm_events,
        )

        dur_ns = req_row.get("duration_ns") if req_row is not None else None
        dur_ms = (float(dur_ns) / 1e6) if _is_non_neg_int(dur_ns) else None
        dur_reason = _safe_code(req_row.get("duration_reason")) if (req_row is not None and dur_ms is None) else None

        wait_ns = req_row.get("wait_ns") if req_row is not None else None
        wait_ms = (float(wait_ns) / 1e6) if _is_non_neg_int(wait_ns) else None
        wait_reason = _safe_code(req_row.get("wait_reason")) if (req_row is not None and wait_ms is None) else None

        outcome_val = _safe_code(req_row.get("outcome")) if req_row is not None else None
        close_reason_val = _safe_code(req_row.get("close_reason")) if req_row is not None else None

        detail = OperatorTraceDetailResponse(
            snapshot_id=snap_id,
            captured_at_utc=captured_at,
            trace_id=clean_tid,
            trace_mode=lookup_rep.trace_mode,
            env=resolved_env,
            request_id=lookup_rep.request_id,
            scope_kind=scope_kind,
            scope_id=scope_id,
            session_id=session_id,
            path=t_path,
            outcome=outcome_val,
            close_reason=close_reason_val,
            correlation_status=lookup_rep.correlation_status,
            complete=lookup_rep.complete and phoenix_status not in ("missing_in_phoenix", "unreachable", "http_error"),
            incomplete=lookup_rep.incomplete or phoenix_status in ("missing_in_phoenix", "unreachable", "http_error"),
            duration_ms=dur_ms,
            duration_reason=dur_reason,
            wait_ms=wait_ms,
            wait_reason=wait_reason,
            steps_count=len(turn_keys),
            phoenix_status=phoenix_status,
            phoenix_url=phoenix_url,
            phoenix_error_reason=phoenix_err_reason,
            steps=steps,
            gaps=gaps_out,
            incomplete_reasons=incomplete_reasons,
        )
        assert_no_secrets(detail.model_dump())
        response.headers["Cache-Control"] = "no-store"
        return detail

    return router


__all__ = [
    "OperatorAttemptsAndTtftResponse",
    "OperatorErrorResponse",
    "OperatorEscalationsAndOutcomesResponse",
    "OperatorFiltersResponse",
    "OperatorFormatBreakdownResponse",
    "OperatorGapResponse",
    "OperatorGpuAndCostResponse",
    "OperatorHandlesSummaryResponse",
    "OperatorLatenciesResponse",
    "OperatorOverviewResponse",
    "OperatorRequestItemResponse",
    "OperatorRequestsListResponse",
    "OperatorSessionsSummaryResponse",
    "OperatorSlisResponse",
    "OperatorStepsResponse",
    "OperatorToolsResponse",
    "OperatorTraceDetailResponse",
    "OperatorTraceStepResponse",
    "build_operator_router",
]
