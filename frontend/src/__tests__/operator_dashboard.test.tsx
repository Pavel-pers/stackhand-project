import React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// Capture all Apache ECharts SVG init / setOption / click / dispose calls in jsdom
interface MockChartRecord {
  container: HTMLElement;
  opts: unknown;
  lastOption: unknown;
  clickHandlers: Array<(params: unknown) => void>;
  resize: ReturnType<typeof vi.fn>;
  dispose: ReturnType<typeof vi.fn>;
}

const { mockChartRecords, mockUseCalls } = vi.hoisted(() => ({
  mockChartRecords: [] as MockChartRecord[],
  mockUseCalls: [] as unknown[],
}));

vi.mock("echarts/core", () => ({
  use: (components: unknown) => {
    mockUseCalls.push(components);
  },
  init: (container: HTMLElement, _theme?: unknown, opts?: unknown) => {
    const rec: MockChartRecord = {
      container,
      opts,
      lastOption: null,
      clickHandlers: [],
      resize: vi.fn(),
      dispose: vi.fn(),
    };
    mockChartRecords.push(rec);
    return {
      setOption: (option: unknown) => {
        rec.lastOption = option;
      },
      on: (eventName: string, handler: (params: unknown) => void) => {
        if (eventName === "click") {
          rec.clickHandlers.push(handler);
        }
      },
      off: (eventName: string, handler: (params: unknown) => void) => {
        if (eventName === "click") {
          rec.clickHandlers = rec.clickHandlers.filter((h) => h !== handler);
        }
      },
      resize: rec.resize,
      dispose: rec.dispose,
    };
  },
}));

vi.mock("../App", () => ({
  App: () => <div data-testid="user-chat-root">User Chat Shell</div>,
}));

import { RootEntry, isOperatorPathname } from "../main";
import {
  OperatorDashboardApp,
  buildOperatorTracePath,
  isKeyTraceEventKind,
  lookupOutcomeEnum,
  lookupPathEnum,
  parseOperatorTraceIdFromPathname,
} from "../operator/OperatorDashboardApp";
import type { OperatorApiClient } from "../operator/api";
import { resolveStepOutcomeMeta } from "../operator/enums";

async function readOperatorCssSource(): Promise<string> {
  const fsSpecifier: string = "node:fs";
  const pathSpecifier: string = "node:path";
  const fsMod = (await import(/* @vite-ignore */ fsSpecifier)) as {
    existsSync: (p: string) => boolean;
    readFileSync: (p: string, encoding: "utf8") => string;
  };
  const pathMod = (await import(/* @vite-ignore */ pathSpecifier)) as {
    resolve: (...segments: string[]) => string;
  };
  const candidate = pathMod.resolve("src/operator/operator.css");
  const target = fsMod.existsSync(candidate)
    ? candidate
    : pathMod.resolve("frontend/src/operator/operator.css");
  return fsMod.readFileSync(target, "utf8");
}
import type {
  OperatorOverviewResponse,
  OperatorRequestItem,
  OperatorRequestsListResponse,
  OperatorTraceDetailResponse,
  OperatorTraceStep,
} from "../operator/types";

function makeRequestItem(overrides: Partial<OperatorRequestItem> = {}): OperatorRequestItem {
  return {
    trace_id: "11111111111111111111111111111111",
    request_id: "req-1",
    session_id: "sess-1",
    scope_kind: "session",
    scope_id: "sess-1",
    request_kind: "work_prompt",
    path: "work",
    outcome: "answered",
    close_reason: null,
    observed_at_utc: "2026-10-20T12:00:00Z",
    started_at_utc: "2026-10-20T11:59:45Z",
    completed: true,
    steps: 2,
    logical_calls: 2,
    physical_sends: 2,
    retries: 0,
    unterminated_attempts: 0,
    tool_calls: 1,
    tool_errors: 0,
    tool_interrupted: 0,
    tool_rejected: 0,
    escalations: 0,
    duration_ns: 15_000_000_000,
    duration_ms: 15_000,
    duration_reason: null,
    wait_ns: 0,
    wait_ms: 0,
    wait_reason: null,
    ttft_p50_ms: 180.0,
    ttft_p95_ms: 210.0,
    ttft_measured_attempts: 2,
    ttft_denominator_attempts: 2,
    ttft_coverage: "2/2",
    gpu_seconds: 12.0,
    gpu_cost_usd: 0.0017,
    gpu_complete: true,
    gpu_measured_attempts: 2,
    gpu_total_attempts: 2,
    gpu_measured_lower_bound_s: 12.0,
    minimal_path_eligible: false,
    minimal_e2e_ns: null,
    minimal_e2e_reason: null,
    is_contaminated: false,
    has_fixture_events: false,
    incomplete: false,
    tool_provenance: [],
    ...overrides,
  };
}

function makeOverview(overrides: Partial<OperatorOverviewResponse> = {}): OperatorOverviewResponse {
  return {
    snapshot_id: "snap-1",
    captured_at_utc: "2026-10-20T12:00:00Z",
    env: "eval",
    filters: {
      env: "eval",
      series: null,
      build_hash: null,
      path: "all",
      from_utc: null,
      to_utc: null,
      include_eval_mixed: false,
      gpu_hourly_rate_usd: 0.5,
    },
    slis: {
      format_valid_pct: 75.0,
      format_valid_numerator: 3,
      format_valid_denominator: 4,
      format_valid_target_pct: 99.0,
      format_valid_budget_pct: 1.0,
      format_valid_meets_target: false,
      format_valid_incomplete_reasons: [],
      completed_without_internal_error_pct: 100.0,
      completed_numerator: 3,
      completed_denominator: 3,
      completed_target_pct: 97.0,
      completed_budget_pct: 3.0,
      completed_meets_target: true,
      completed_incomplete: false,
      unclosed_sessions_count: 0,
      unclosed_session_ids: [],
      dislikes_count: 1,
      feedback_total: 2,
      dislikes_weekly_budget: 3,
      dislikes_within_budget: true,
      dislikes_incomplete: false,
    },
    format_breakdown: {
      denominator: 4,
      format_valid_count: 3,
      format_valid_pct: 75.0,
      fmt_json_fail_count: 1,
      fmt_json_fail_pct: 25.0,
      fmt_json_incomplete_reasons: [],
      fmt_schema_fail_count: 1,
      fmt_schema_fail_pct: 25.0,
      fmt_schema_incomplete_reasons: [],
      incomplete: false,
    },
    attempts_and_ttft: {
      logical_calls: 4,
      physical_sends: 5,
      retries: 1,
      replies_received: 4,
      unterminated_attempts: 0,
      missing_start_attempts: 0,
      preflight_rejections: 0,
      preflight_rejection_reasons: {},
      transport_errors: 1,
      transport_errors_by_status: { network: 1 },
      protocol_errors: 0,
      cancelled_attempts: 0,
      tokens: {
        prompt_tokens_confirmed: 1000,
        completion_tokens_confirmed: 200,
        prompt_measured_attempts: 4,
        completion_measured_attempts: 4,
        both_measured_attempts: 4,
        coverage_denominator: 5,
        coverage_ratio: 0.8,
        coverage_label: "4/5",
        total_prompt_tokens: null,
        total_completion_tokens: null,
      },
      ttft: {
        unit: "ms",
        method: "linear_interpolation",
        p50_ms: 200.0,
        p95_ms: 290.0,
        min_ms: 100.0,
        max_ms: 300.0,
        measured_attempts: 2,
        denominator_attempts: 3,
        coverage_ratio: 2 / 3,
        coverage_label: "2/3",
        missing_reasons: { first_token_mark_missing: 1 },
      },
    },
    tools: {
      started: 4,
      finished_executed: 4,
      errors: 1,
      error_rate_pct: 25.0,
      interrupted: 0,
      lost: 0,
      rejected: 1,
      rejected_by_reason: { limit: 1 },
      executor_exceptions: 0,
      ssh_attempts_total: 2,
      ssh_attempts_by_outcome: { ok: 2 },
      delegations_started: 1,
      delegations_finished: 1,
      delegations_interrupted: 0,
      agent_runs_total: 1,
      by_class: {
        role_action: {
          started: 1,
          finished_executed: 1,
          errors: 0,
          error_rate_pct: 0,
          interrupted: 0,
          lost: 0,
          rejected: 0,
        },
        delegate: {
          started: 1,
          finished_executed: 1,
          errors: 0,
          error_rate_pct: 0,
          interrupted: 0,
          lost: 0,
          rejected: 0,
        },
        handle_a: {
          started: 1,
          finished_executed: 1,
          errors: 1,
          error_rate_pct: 100,
          interrupted: 0,
          lost: 0,
          rejected: 0,
        },
        handle_b: {
          started: 1,
          finished_executed: 1,
          errors: 0,
          error_rate_pct: 0,
          interrupted: 0,
          lost: 0,
          rejected: 1,
        },
        handle_insp: {
          started: 0,
          finished_executed: 0,
          errors: 0,
          error_rate_pct: null,
          interrupted: 0,
          lost: 0,
          rejected: 0,
        },
      },
      handles_summary: { finished_executed: 2, errors: 1, error_rate_pct: 50.0 },
      errors_by_code_subcode: [{ code: "infra", subcode: "timeout", count: 1 }],
    },
    escalations_and_outcomes: {
      resolved_work_tasks: 3,
      work_reject_count: 1,
      work_reject_share: 1 / 3,
      work_reject_pct: 100 / 3,
      escalation_count: 1,
      work_tasks_with_escalation: 1,
      work_escalation_task_share: 1 / 3,
      work_escalation_task_pct: 100 / 3,
      escalations_by_kind: { infra: 1 },
      work_outcomes_breakdown: { answered: 2, rejected: 1 },
      resolved_add_tasks: 0,
      add_deny_count: 0,
      add_deny_share: null,
      add_deny_pct: null,
      add_deny_reasons: {},
      add_outcomes_breakdown: {},
      resolved_preflight_tasks: 0,
      preflight_outcomes_breakdown: {},
      resolved_delete_tasks: 0,
      delete_outcomes_breakdown: {},
    },
    steps: {
      unit: "turns",
      method: "linear_interpolation",
      sample_size: 3,
      mean: 4.0,
      p50: 2.0,
      p95: 8.3,
      max: 9,
      distribution: [
        { steps: 1, count: 1, trace_ids: ["11111111111111111111111111111111"] },
        { steps: 2, count: 1, trace_ids: ["22222222222222222222222222222222"] },
        { steps: 9, count: 1, trace_ids: ["99999999999999999999999999999999"] },
      ],
      tail_exemplars: [
        {
          trace_id: "99999999999999999999999999999999",
          request_id: "req-9",
          session_id: "sess-9",
          steps: 9,
          duration_ms: 25_000,
          path: "work",
          outcome: "answered",
        },
      ],
    },
    latencies: {
      unit: "seconds",
      method: "linear_interpolation",
      task_e2e: {
        sample_size: 3,
        missing_count: 0,
        min_s: 10.0,
        p50_s: 15.0,
        p95_s: 24.0,
        max_s: 25.0,
      },
      by_path: {
        work: { sample_size: 3, missing_count: 0, min_s: 10.0, p50_s: 15.0, p95_s: 24.0, max_s: 25.0 },
      },
      by_outcome: {
        answered: { sample_size: 2, missing_count: 0, p50_s: 20.0, p95_s: 24.5 },
      },
      wait_summary: {
        unit: "seconds",
        tasks_with_wait: 1,
        total_wait_s: 4.0,
        p50_wait_s: 4.0,
        p95_wait_s: 4.0,
        max_wait_s: 4.0,
        missing_wait_count: 0,
      },
      minimal_path: {
        unit: "seconds",
        method: "linear_interpolation",
        budget_p95_s: 120.0,
        eligible_tasks: 1,
        sample_size: 1,
        missing_count: 0,
        missing_reasons: {},
        p50_s: 25.0,
        p95_s: 25.0,
        within_budget: true,
      },
      tail_exemplars: [
        {
          trace_id: "99999999999999999999999999999999",
          request_id: "req-9",
          session_id: "sess-9",
          duration_s: 25.0,
          wait_s: 0,
          steps: 9,
          path: "work",
          outcome: "answered",
        },
      ],
      u_series: {
        sessions_monotonic: { unit: "seconds", sample_size: 3, missing_count: 0, p50_s: 15.0, p95_s: 24.0 },
        model_physical_attempts: { unit: "seconds", sample_size: 4, missing_count: 0, p50_s: 1.0, p95_s: 2.0 },
        model_logical_calls: { unit: "seconds", sample_size: 4, missing_count: 0, p50_s: 1.0, p95_s: 2.0 },
      },
    },
    gpu_and_cost: {
      currency: "USD",
      gpu_hourly_rate_usd: 0.5,
      measured_attempts: 2,
      total_physical_sends: 2,
      attempt_coverage_ratio: 1.0,
      attempt_coverage_label: "2/2",
      fully_measured_tasks: 1,
      total_gpu_tasks: 1,
      task_coverage_ratio: 1.0,
      task_coverage_label: "1/1",
      measured_gpu_seconds_lower_bound: 36.0,
      measured_gpu_hours_lower_bound: 0.01,
      measured_cost_usd_lower_bound: 0.005,
      total_gpu_seconds: 36.0,
      total_gpu_hours: 0.01,
      total_cost_usd: 0.005,
      mean_task_gpu_seconds: 36.0,
      mean_task_cost_usd: 0.005,
    },
    sessions_summary: {
      opened_in_window: 3,
      closed_in_window: 3,
      unclosed_count: 0,
      close_reasons_breakdown: { stopped: 3 },
      completed_tasks_count: 3,
      unterminated_tasks_count: 0,
      excluded_contaminated_tasks: 1,
      excluded_contaminated_sessions: 1,
      excluded_replay_tasks: 0,
      duplicate_events_collapsed: 0,
    },
    gaps: [],
    phoenix_status: "available",
    ...overrides,
  };
}

function makeNineTurnTraceDetail(
  traceId: string,
  overrides: Partial<OperatorTraceDetailResponse> = {},
): OperatorTraceDetailResponse {
  const steps: OperatorTraceStep[] = Array.from({ length: 9 }, (_, i) => ({
    event_id: `evt-turn-${i + 1}`,
    seq: i + 1,
    kind: "turn.started",
    observed_at_utc: `2026-10-20T12:00:0${i}Z`,
    role: i === 0 || i === 8 ? "orchestrator" : "local",
    turn_id: `turn-${i + 1}`,
    run_id: i === 0 || i === 8 ? null : "run-long",
    call_id: null,
    parent_call_id: null,
    model_call_id: null,
    attempt_no: null,
    span_id: `000000000000000${i + 1}`,
    parent_span_id: null,
    duration_ms: 1200,
    duration_reason: null,
    is_fixture: false,
    tool_name: null,
    tool_class: null,
    outcome: null,
    status: null,
    http_status: null,
    error_code: null,
    error_subcode: null,
    reject_reason: null,
    ttft_ms: null,
    ttft_missing_reason: null,
    gpu_seconds: null,
    gpu_complete: null,
    prompt_eval_count: null,
    eval_count: null,
    format_valid: null,
    fmt_json: null,
    fmt_schema: null,
    executed: null,
    ssh_outcome: null,
    add_step: null,
    escalation_kind: null,
    close_reason: null,
    phoenix_span_verified: true,
    phoenix_span_url: `http://127.0.0.1:6006/projects/UHJvamVjdDox/traces/${traceId}?selectedSpanNodeId=U3BhbjoxMDAw${i + 1}`,
  }));

  return {
    snapshot_id: "snap-trace-1",
    captured_at_utc: "2026-10-20T12:00:09Z",
    trace_id: traceId,
    trace_mode: "eval_traced",
    env: "eval",
    request_id: "req-9",
    scope_kind: "session",
    scope_id: "sess-9",
    session_id: "sess-9",
    path: "work",
    outcome: "answered",
    close_reason: null,
    correlation_status: "verified",
    complete: true,
    incomplete: false,
    duration_ms: 25_000,
    duration_reason: null,
    wait_ms: 0,
    wait_reason: null,
    steps_count: 9,
    phoenix_status: "verified",
    phoenix_url: `http://127.0.0.1:6006/projects/UHJvamVjdDox/traces/${traceId}`,
    phoenix_error_reason: null,
    steps,
    gaps: [],
    incomplete_reasons: [],
    ...overrides,
  };
}

function makeRichDiagnosticTraceDetail(
  traceId: string,
  overrides: Partial<OperatorTraceDetailResponse> = {},
): OperatorTraceDetailResponse {
  const baseStep: Omit<OperatorTraceStep, "event_id" | "seq" | "kind"> = {
    observed_at_utc: "2026-10-20T12:00:01.234Z",
    role: "orchestrator",
    turn_id: "turn-1",
    run_id: null,
    call_id: null,
    parent_call_id: null,
    model_call_id: null,
    attempt_no: null,
    span_id: "0000000000000001",
    parent_span_id: null,
    duration_ms: 120,
    duration_reason: null,
    is_fixture: false,
    tool_name: null,
    tool_class: null,
    outcome: null,
    status: null,
    http_status: null,
    error_code: null,
    error_subcode: null,
    reject_reason: null,
    ttft_ms: null,
    ttft_missing_reason: null,
    gpu_seconds: null,
    gpu_complete: null,
    prompt_eval_count: null,
    eval_count: null,
    format_valid: null,
    fmt_json: null,
    fmt_schema: null,
    executed: null,
    ssh_outcome: null,
    add_step: null,
    escalation_kind: null,
    close_reason: null,
    phoenix_span_verified: true,
    phoenix_span_url: `http://127.0.0.1:6006/projects/UHJvamVjdDox/traces/${traceId}?selectedSpanNodeId=U3Bhbjox`,
  };

  const steps: OperatorTraceStep[] = [
    {
      ...baseStep,
      event_id: "evt-state-read-0001",
      seq: 1,
      kind: "state.read",
      role: "orchestrator",
      observed_at_utc: "2026-10-20T12:00:00.100Z",
      outcome: null,
      phoenix_span_url: null,
    },
    {
      ...baseStep,
      event_id: "evt-turn-continue-0002",
      seq: 2,
      kind: "turn.finished",
      role: "orchestrator",
      observed_at_utc: "2026-10-20T12:00:01.234Z",
      outcome: "continue",
      duration_ms: 450,
    },
    {
      ...baseStep,
      event_id: "evt-model-retry-0003",
      seq: 3,
      kind: "model.attempt.finished",
      role: "orchestrator",
      observed_at_utc: "2026-10-20T12:00:02.500Z",
      model_call_id: "mc-42",
      attempt_no: 1,
      outcome: "retry",
      ttft_ms: 185.0,
      duration_ms: 1420,
      prompt_eval_count: 512,
      eval_count: 128,
      gpu_seconds: 1.42,
      gpu_complete: true,
      format_valid: false,
      fmt_json: true,
      fmt_schema: false,
      phoenix_span_url: `http://127.0.0.1:6006/projects/UHJvamVjdDox/traces/${traceId}?selectedSpanNodeId=U3Bhbjoz`,
    },
    {
      ...baseStep,
      event_id: "evt-tool-rejected-0004",
      seq: 4,
      kind: "tool.rejected",
      role: "local",
      observed_at_utc: "2026-10-20T12:00:03.050Z",
      tool_name: "run_cmd",
      tool_class: "handle_a",
      outcome: "rejected",
      http_status: 422,
      error_code: "policy",
      error_subcode: "quota",
      reject_reason: "quota_exceeded",
      is_fixture: true,
      phoenix_span_url: null,
    },
    {
      ...baseStep,
      event_id: "evt-turn-wait-0005",
      seq: 5,
      kind: "turn.finished",
      role: "local",
      observed_at_utc: "2026-10-20T12:00:04.000Z",
      outcome: "wait",
    },
    {
      ...baseStep,
      event_id: "evt-state-write-0006",
      seq: 6,
      kind: "state.write",
      role: "local",
      observed_at_utc: "2026-10-20T12:00:04.100Z",
      outcome: null,
      phoenix_span_url: null,
    },
    {
      ...baseStep,
      event_id: "evt-status-chatter-0007",
      seq: 7,
      kind: "status",
      role: "system",
      observed_at_utc: "2026-10-20T12:00:04.200Z",
      outcome: "custom_unseen_state",
      phoenix_span_url: null,
    },
  ];

  return {
    snapshot_id: "snap-rich-1",
    captured_at_utc: "2026-10-20T12:00:05Z",
    trace_id: traceId,
    trace_mode: "eval_traced",
    env: "eval",
    request_id: "req-rich",
    scope_kind: "session",
    scope_id: "sess-rich",
    session_id: "sess-rich",
    path: "work",
    outcome: "answered",
    close_reason: null,
    correlation_status: "verified",
    complete: true,
    incomplete: false,
    duration_ms: 4200,
    duration_reason: null,
    wait_ms: 500,
    wait_reason: null,
    steps_count: 2,
    phoenix_status: "verified",
    phoenix_url: `http://127.0.0.1:6006/projects/UHJvamVjdDox/traces/${traceId}`,
    phoenix_error_reason: null,
    steps,
    gaps: [],
    incomplete_reasons: [],
    ...overrides,
  };
}

describe("Operator Dashboard (O-05 / RD-008 / U-P14)", () => {
  beforeEach(() => {
    mockChartRecords.length = 0;
    window.history.replaceState(null, "", "/operator");
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.history.replaceState(null, "", "/operator");
  });

  it("parses and builds operator trace URLs safely and classifies enums/key events cleanly", () => {
    expect(parseOperatorTraceIdFromPathname("/operator")).toBeNull();
    expect(parseOperatorTraceIdFromPathname("/operator/")).toBeNull();
    expect(parseOperatorTraceIdFromPathname("/operator/traces/")).toBeNull();
    expect(parseOperatorTraceIdFromPathname("/operator/traces/a/b")).toBeNull();
    expect(parseOperatorTraceIdFromPathname("/operator/traces/%E0%A4%A")).toBeNull();
    expect(parseOperatorTraceIdFromPathname("/operator/traces/99999999999999999999999999999999")).toBe(
      "99999999999999999999999999999999",
    );
    expect(parseOperatorTraceIdFromPathname("/operator/traces/abc123/")).toBe("abc123");
    expect(buildOperatorTracePath("trace/with space")).toBe(
      "/operator/traces/trace%2Fwith%20space",
    );
    expect(parseOperatorTraceIdFromPathname(buildOperatorTracePath("trace/with space"))).toBe(
      "trace/with space",
    );

    expect(isKeyTraceEventKind("turn.finished")).toBe(true);
    expect(isKeyTraceEventKind("model.attempt.finished")).toBe(true);
    expect(isKeyTraceEventKind("tool.rejected")).toBe(true);
    expect(isKeyTraceEventKind("add.step")).toBe(true);
    expect(isKeyTraceEventKind("ssh.attempt")).toBe(true);
    expect(isKeyTraceEventKind("server.deleted")).toBe(true);
    expect(isKeyTraceEventKind("system.error")).toBe(true);
    expect(isKeyTraceEventKind("feedback")).toBe(true);
    expect(isKeyTraceEventKind("message")).toBe(true);
    expect(isKeyTraceEventKind("state.read")).toBe(false);
    expect(isKeyTraceEventKind("state.write")).toBe(false);
    expect(isKeyTraceEventKind("status")).toBe(false);

    expect(lookupOutcomeEnum("continue")).toMatchObject({
      code: "continue",
      shortRu: "след. шаг",
      tone: "info",
    });
    expect(lookupOutcomeEnum("unseen_custom_code")).toMatchObject({
      code: "unseen_custom_code",
      shortRu: null,
      tone: "neutral",
    });
    expect(lookupPathEnum("work")).toMatchObject({
      code: "work",
      descriptionRu: "рабочий чат",
    });
  });

  it("isolates /operator route from user chat / route without leaking operator elements", async () => {
    expect(isOperatorPathname("/operator")).toBe(true);
    expect(isOperatorPathname("/operator/traces/abc")).toBe(true);
    expect(isOperatorPathname("/")).toBe(false);
    expect(isOperatorPathname("/sessions")).toBe(false);
    expect(isOperatorPathname("/operator-chat")).toBe(false);

    // `/` mounts ONLY <App />, NEVER OperatorDashboardApp
    const { unmount } = render(<RootEntry pathname="/" />);
    expect(screen.getByTestId("user-chat-root")).toBeInTheDocument();
    expect(screen.queryByTestId("operator-dashboard")).not.toBeInTheDocument();
    unmount();

    // `/operator` mounts ONLY OperatorDashboardApp, NEVER <App />
    const mockFetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/api/operator/overview")) {
        return new Response(
          JSON.stringify(makeOverview({ env: "client", phoenix_status: "disabled_client" })),
          {
            status: 200,
            headers: { "Content-Type": "application/json" },
          },
        );
      }
      return new Response(
        JSON.stringify({
          snapshot_id: "snap-1",
          captured_at_utc: "2026-10-20T12:00:00Z",
          total_count: 0,
          items: [],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });

    render(<RootEntry pathname="/operator" />);
    await waitFor(() => {
      expect(screen.getByTestId("operator-dashboard")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("user-chat-root")).not.toBeInTheDocument();
    expect(screen.getByTestId("operator-readonly-badge")).toHaveTextContent(
      "Панель оператора · только чтение",
    );
    expect(mockFetch).toHaveBeenCalled();
  });

  it("renders н/д with explicit coverage denominators and gap reasons for NULL metrics", async () => {
    const base = makeOverview();
    const overviewWithNulls = makeOverview({
      slis: {
        ...base.slis,
        format_valid_pct: null,
        format_valid_meets_target: null,
        format_valid_incomplete_reasons: ["missing_dispatch_validation"],
      },
      format_breakdown: {
        denominator: 2,
        format_valid_count: 1,
        format_valid_pct: null,
        fmt_json_fail_count: 0,
        fmt_json_fail_pct: null,
        fmt_json_incomplete_reasons: ["missing_dispatch_validation"],
        fmt_schema_fail_count: 0,
        fmt_schema_fail_pct: null,
        fmt_schema_incomplete_reasons: ["missing_dispatch_validation"],
        incomplete: true,
      },
      attempts_and_ttft: {
        ...base.attempts_and_ttft,
        ttft: {
          unit: "ms",
          method: "linear_interpolation",
          p50_ms: null,
          p95_ms: null,
          min_ms: null,
          max_ms: null,
          measured_attempts: 0,
          denominator_attempts: 3,
          coverage_ratio: 0,
          coverage_label: "0/3",
          missing_reasons: { both_marks_missing: 3 },
        },
      },
      gpu_and_cost: {
        ...base.gpu_and_cost,
        total_gpu_seconds: null,
        total_gpu_hours: null,
        total_cost_usd: null,
        mean_task_gpu_seconds: null,
        mean_task_cost_usd: null,
        measured_gpu_seconds_lower_bound: 12.0,
        measured_gpu_hours_lower_bound: 12 / 3600,
        measured_cost_usd_lower_bound: 0.0017,
        fully_measured_tasks: 0,
        total_gpu_tasks: 2,
        task_coverage_ratio: 0,
        task_coverage_label: "0/2",
        measured_attempts: 1,
        total_physical_sends: 2,
        attempt_coverage_ratio: 0.5,
        attempt_coverage_label: "1/2",
      },
      gaps: [
        {
          code: "missing_dispatch_validation",
          reason: "model_dispatch_validations row missing for mc-ok",
          count: 1,
          event_id: "evt-mf-1",
          model_call_id: "mc-ok",
          trace_id: "11111111111111111111111111111111",
        },
      ],
    });

    const client: OperatorApiClient = {
      getOverview: vi.fn(async () => overviewWithNulls),
      getRequests: vi.fn(async () => ({
        snapshot_id: "snap-nulls",
        captured_at_utc: "2026-10-20T12:00:00Z",
        total_count: 0,
        items: [],
      })),
      getTraceDetail: vi.fn(async () =>
        makeNineTurnTraceDetail("11111111111111111111111111111111"),
      ),
    };

    render(<OperatorDashboardApp apiClient={client} />);

    await waitFor(() => {
      expect(screen.getByTestId("kpi-format-valid")).toBeInTheDocument();
    });

    expect(
      within(screen.getByTestId("kpi-format-valid")).getAllByText("н/д").length,
    ).toBeGreaterThanOrEqual(1);
    expect(screen.getByTestId("kpi-format-valid")).toHaveTextContent(
      "missing_dispatch_validation",
    );

    expect(screen.getByTestId("kpi-ttft")).toHaveTextContent("0/3");
    expect(screen.getByTestId("kpi-ttft")).toHaveTextContent("н/д");
    expect(screen.getByTestId("kpi-ttft")).toHaveTextContent("both_marks_missing");

    expect(screen.getByTestId("kpi-gpu")).toHaveTextContent("задачи 0/2 · отпр. 1/2");
    expect(screen.getByTestId("kpi-gpu")).toHaveTextContent("12.0 с");
    expect(screen.getByTestId("kpi-gpu")).toHaveTextContent("Полная стоимость неизвестна");

    expect(screen.getByTestId("operator-gaps-banner")).toHaveTextContent(
      "missing_dispatch_validation",
    );
  });

  it("initializes local ECharts SVGRenderer without trace_id on axes and opens 9-turn task on chart click (O-05-T07)", async () => {
    const trace9 = "99999999999999999999999999999999";
    const overview = makeOverview();
    const requestsList: OperatorRequestsListResponse = {
      snapshot_id: "snap-1",
      captured_at_utc: "2026-10-20T12:00:00Z",
      total_count: 3,
      items: [
        makeRequestItem({
          trace_id: "11111111111111111111111111111111",
          request_id: "req-1",
          steps: 1,
        }),
        makeRequestItem({
          trace_id: "22222222222222222222222222222222",
          request_id: "req-2",
          steps: 2,
        }),
        makeRequestItem({
          trace_id: trace9,
          request_id: "req-9",
          session_id: "sess-9",
          steps: 9,
          duration_ms: 25_000,
        }),
      ],
    };
    const getTraceDetail = vi.fn(async (tid: string) => makeNineTurnTraceDetail(tid));

    const client: OperatorApiClient = {
      getOverview: vi.fn(async () => overview),
      getRequests: vi.fn(async () => requestsList),
      getTraceDetail,
    };

    const { unmount } = render(<OperatorDashboardApp apiClient={client} />);

    await waitFor(() => {
      expect(screen.getByTestId("echart-steps")).toBeInTheDocument();
    });

    // All 3 panels initialized with local SVGRenderer!
    expect(mockChartRecords).toHaveLength(3);
    for (const rec of mockChartRecords) {
      expect(rec.opts).toEqual({ renderer: "svg" });
      // Axis category labels MUST NEVER contain raw trace_id strings!
      const opt = rec.lastOption as { xAxis?: { data?: unknown[] } } | null;
      if (opt?.xAxis?.data) {
        const serializedAxis = JSON.stringify(opt.xAxis.data);
        expect(serializedAxis).not.toContain(trace9);
        expect(serializedAxis).not.toContain("11111111111111111111111111111111");
      }
    }

    // Trigger ECharts click on the 9-turn bar in the steps distribution chart (reading params.data.trace_id!)
    const stepsRecord = mockChartRecords.find(
      (r) => r.container.getAttribute("data-testid") === "echart-steps",
    );
    expect(stepsRecord).toBeDefined();
    const stepsOpt = stepsRecord!.lastOption as {
      series: Array<{
        data: Array<{ steps: number; trace_id: string; traceId: string; traceIds: string[] }>;
      }>;
    };
    const bar9 = stepsOpt.series[0]?.data.find((d) => d.steps === 9);
    expect(bar9?.trace_id).toBe(trace9);
    expect(bar9?.traceId).toBe(trace9);

    for (const handler of stepsRecord!.clickHandlers) {
      handler({ data: bar9, seriesName: "Задачи по числу шагов", dataIndex: 2 });
    }

    await waitFor(() => {
      expect(screen.getByTestId("operator-trace-page")).toBeInTheDocument();
      expect(screen.getByTestId("trace-steps-count")).toHaveTextContent("9");
    });

    // URL pushed cleanly to /operator/traces/<trace_id>, and ZERO narrow slide-over drawer exists!
    expect(window.location.pathname).toBe(`/operator/traces/${trace9}`);
    expect(document.querySelector(".op-drawer")).toBeNull();
    expect(document.querySelector(".op-drawer-backdrop")).toBeNull();

    expect(getTraceDetail).toHaveBeenCalledWith(trace9);
    const stepsTable = screen.getByTestId("trace-steps-table");
    // 2 grouped header rows + 9 distinct turn body rows = 11 rows total
    expect(within(stepsTable).getAllByRole("row")).toHaveLength(11);
    expect(stepsTable.querySelectorAll("tbody tr")).toHaveLength(9);
    expect(screen.getByTestId("trace-phoenix-link")).toHaveAttribute(
      "href",
      `http://127.0.0.1:6006/projects/UHJvamVjdDox/traces/${trace9}`,
    );

    // Navigating away from overview already disposed all 3 ECharts instances cleanly (no leaks on unmount)
    unmount();
    for (const rec of mockChartRecords) {
      expect(rec.dispose).toHaveBeenCalledTimes(1);
    }
  });

  it("distinguishes two tasks in the same chat with identical duration and keeps SLI denominators invariant during table filtering", async () => {
    const traceAlpha = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    const traceBeta = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    const overview = makeOverview();
    const requestsList: OperatorRequestsListResponse = {
      snapshot_id: "snap-same-chat",
      captured_at_utc: "2026-10-20T12:00:00Z",
      total_count: 2,
      items: [
        makeRequestItem({
          trace_id: traceAlpha,
          request_id: "req-alpha",
          session_id: "sess-shared-chat",
          scope_id: "sess-shared-chat",
          duration_ns: 15_000_000_000,
          duration_ms: 15_000,
          steps: 2,
          observed_at_utc: "2026-10-20T12:00:00Z",
        }),
        makeRequestItem({
          trace_id: traceBeta,
          request_id: "req-beta",
          session_id: "sess-shared-chat",
          scope_id: "sess-shared-chat",
          duration_ns: 15_000_000_000,
          duration_ms: 15_000,
          steps: 7,
          observed_at_utc: "2026-10-20T12:01:00Z",
        }),
      ],
    };

    const getTraceDetail = vi.fn(async (tid: string) =>
      makeNineTurnTraceDetail(tid, {
        request_id: tid === traceAlpha ? "req-alpha" : "req-beta",
        session_id: "sess-shared-chat",
        steps_count: tid === traceAlpha ? 2 : 7,
      }),
    );

    const client: OperatorApiClient = {
      getOverview: vi.fn(async () => overview),
      getRequests: vi.fn(async () => requestsList),
      getTraceDetail,
    };

    render(<OperatorDashboardApp apiClient={client} />);

    await waitFor(() => {
      expect(screen.getByTestId(`request-row-${traceAlpha}`)).toBeInTheDocument();
      expect(screen.getByTestId(`request-row-${traceBeta}`)).toBeInTheDocument();
    });

    // Visible structured enum legend renders ABOVE the Requests table
    const reqLegend = screen.getByTestId("requests-enum-legend");
    expect(reqLegend).toHaveTextContent("work");
    expect(reqLegend).toHaveTextContent("рабочий чат");
    expect(reqLegend).toHaveTextContent("add");
    expect(reqLegend).toHaveTextContent("preflight");
    expect(reqLegend).toHaveTextContent("delete");
    expect(reqLegend).toHaveTextContent("answered");
    expect(reqLegend).toHaveTextContent("internal_error");
    expect(reqLegend).toHaveTextContent("exhausted");

    // Sort by steps descending then ascending
    fireEvent.click(screen.getByTestId("sort-steps"));
    let bodyRows = within(screen.getByTestId("operator-requests-table"))
      .getAllByRole("row")
      .slice(1);
    expect(bodyRows[0]).toHaveAttribute("data-testid", `request-row-${traceBeta}`);
    expect(bodyRows[1]).toHaveAttribute("data-testid", `request-row-${traceAlpha}`);

    fireEvent.click(screen.getByTestId("sort-steps"));
    bodyRows = within(screen.getByTestId("operator-requests-table"))
      .getAllByRole("row")
      .slice(1);
    expect(bodyRows[0]).toHaveAttribute("data-testid", `request-row-${traceAlpha}`);
    expect(bodyRows[1]).toHaveAttribute("data-testid", `request-row-${traceBeta}`);

    // Filter table down to 1 row -> SLI cards MUST NOT alter denominators!
    fireEvent.change(screen.getByTestId("operator-table-search"), {
      target: { value: "req-alpha" },
    });
    expect(screen.getByTestId(`request-row-${traceAlpha}`)).toBeInTheDocument();
    expect(screen.queryByTestId(`request-row-${traceBeta}`)).not.toBeInTheDocument();
    expect(screen.getByTestId("kpi-format-valid")).toHaveTextContent("75.0%");
    expect(screen.getByTestId("kpi-format-valid")).toHaveTextContent("Валидных: 3/4");

    // Clear filter and click each identical-duration task -> each opens its OWN full-page trace URL
    fireEvent.change(screen.getByTestId("operator-table-search"), { target: { value: "" } });
    fireEvent.click(screen.getByTestId(`request-row-${traceAlpha}`));
    await waitFor(() => {
      expect(screen.getByTestId("operator-trace-page")).toHaveTextContent(traceAlpha);
      expect(screen.getByTestId("operator-trace-page")).toHaveTextContent("req-alpha");
    });
    expect(window.location.pathname).toBe(`/operator/traces/${traceAlpha}`);

    fireEvent.click(screen.getByTestId("trace-back-btn"));
    await waitFor(() => {
      expect(screen.getByTestId(`request-row-${traceBeta}`)).toBeInTheDocument();
    });
    expect(window.location.pathname).toBe("/operator");

    fireEvent.click(screen.getByTestId(`request-row-${traceBeta}`));
    await waitFor(() => {
      expect(screen.getByTestId("operator-trace-page")).toHaveTextContent(traceBeta);
      expect(screen.getByTestId("operator-trace-page")).toHaveTextContent("req-beta");
    });
    expect(window.location.pathname).toBe(`/operator/traces/${traceBeta}`);
    expect(getTraceDetail).toHaveBeenNthCalledWith(1, traceAlpha);
    expect(getTraceDetail).toHaveBeenNthCalledWith(2, traceBeta);
  });

  it("keeps displayed snapshot stable until explicit Refresh and handles unreachable Phoenix gracefully (O-05-T10)", async () => {
    let version = 1;
    const base = makeOverview();
    const getOverview = vi.fn(async () =>
      version === 1
        ? makeOverview({
            snapshot_id: "snap-v1",
            captured_at_utc: "2026-10-20T12:00:00Z",
            phoenix_status: "unreachable",
          })
        : makeOverview({
            snapshot_id: "snap-v2",
            captured_at_utc: "2026-10-20T12:05:00Z",
            phoenix_status: "unreachable",
            sessions_summary: {
              ...base.sessions_summary,
              completed_tasks_count: 4,
            },
          }),
    );

    const getRequests = vi.fn(async () =>
      version === 1
        ? {
            snapshot_id: "snap-v1",
            captured_at_utc: "2026-10-20T12:00:00Z",
            total_count: 1,
            items: [
              makeRequestItem({
                trace_id: "11111111111111111111111111111111",
                request_id: "req-v1",
              }),
            ],
          }
        : {
            snapshot_id: "snap-v2",
            captured_at_utc: "2026-10-20T12:05:00Z",
            total_count: 2,
            items: [
              makeRequestItem({
                trace_id: "11111111111111111111111111111111",
                request_id: "req-v1",
              }),
              makeRequestItem({
                trace_id: "22222222222222222222222222222222",
                request_id: "req-v2",
              }),
            ],
          },
    );

    const getTraceDetail = vi.fn(async (tid: string) =>
      makeNineTurnTraceDetail(tid, {
        phoenix_status: "unreachable",
        phoenix_url: null,
        phoenix_error_reason: "connect_error:connection refused",
        steps: makeNineTurnTraceDetail(tid).steps.map((s) => ({
          ...s,
          phoenix_span_verified: false,
          phoenix_span_url: null,
        })),
      }),
    );

    render(<OperatorDashboardApp apiClient={{ getOverview, getRequests, getTraceDetail }} />);

    await waitFor(() => {
      expect(screen.getByTestId("operator-snapshot-id")).toHaveTextContent("ID: snap-v1");
    });
    expect(screen.getByTestId("operator-phoenix-pill")).toHaveTextContent("Phoenix: недоступен");
    expect(screen.getByTestId("request-row-11111111111111111111111111111111")).toBeInTheDocument();

    // Backend receives a new committed task — UI MUST NOT change before Refresh!
    version = 2;
    expect(screen.getByTestId("operator-snapshot-id")).toHaveTextContent("ID: snap-v1");
    expect(
      screen.queryByTestId("request-row-22222222222222222222222222222222"),
    ).not.toBeInTheDocument();
    expect(getOverview).toHaveBeenCalledTimes(1);

    // Explicit Refresh loads the new consistent snapshot!
    fireEvent.click(screen.getByTestId("operator-refresh-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("operator-snapshot-id")).toHaveTextContent("ID: snap-v2");
      expect(
        screen.getByTestId("request-row-22222222222222222222222222222222"),
      ).toBeInTheDocument();
    });
    expect(screen.getByTestId("operator-snapshot-ts")).toHaveTextContent("2026-10-20 12:05:00 UTC");

    // Opening drill-down while Phoenix is unreachable STILL displays local SQLite steps + degraded notice
    // and NEVER renders external or synthesized /projects/default/... Phoenix links!
    fireEvent.click(screen.getByTestId("request-row-22222222222222222222222222222222"));
    await waitFor(() => {
      expect(screen.getByTestId("trace-phoenix-status-badge")).toHaveTextContent("Phoenix недоступен");
      expect(screen.getByTestId("trace-gaps-alert")).toHaveTextContent("Arize Phoenix недоступен");
      expect(screen.getByTestId("trace-steps-table")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("trace-phoenix-link")).not.toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain("/projects/default/");
  });

  it("loads trace directly on /operator/traces/<trace_id> and fetches overview cleanly on Back", async () => {
    const directTraceId = "588430c759accea0ce47d630bca6aeb9";
    window.history.replaceState(null, "", `/operator/traces/${directTraceId}`);

    const getOverview = vi.fn(async () => makeOverview({ snapshot_id: "snap-after-back" }));
    const getRequests = vi.fn(async () => ({
      snapshot_id: "snap-after-back",
      captured_at_utc: "2026-10-20T12:00:00Z",
      total_count: 1,
      items: [makeRequestItem({ trace_id: directTraceId, request_id: "req-direct" })],
    }));
    const getTraceDetail = vi.fn(async (tid: string) =>
      makeRichDiagnosticTraceDetail(tid, {
        phoenix_status: "disabled_client",
        phoenix_url: null,
        steps: makeRichDiagnosticTraceDetail(tid).steps.map((s) => ({
          ...s,
          phoenix_span_url: null,
          phoenix_span_verified: null,
        })),
      }),
    );

    render(<OperatorDashboardApp apiClient={{ getOverview, getRequests, getTraceDetail }} />);

    // Immediately loads trace detail WITHOUT calling overview first!
    await waitFor(() => {
      expect(screen.getByTestId("operator-trace-page")).toBeInTheDocument();
      expect(screen.getByTestId("trace-detail-id")).toHaveTextContent(directTraceId);
    });
    expect(getTraceDetail).toHaveBeenCalledTimes(1);
    expect(getTraceDetail).toHaveBeenCalledWith(directTraceId);
    expect(getOverview).not.toHaveBeenCalled();

    // Client-only trace renders local-only badge and zero external Phoenix links
    expect(screen.getByTestId("trace-phoenix-status-badge")).toHaveTextContent("Локально (SQLite)");
    expect(screen.queryByTestId("trace-phoenix-link")).not.toBeInTheDocument();

    // Clicking "← Назад к сводке" navigates to /operator and loads overview cleanly on demand
    fireEvent.click(screen.getByTestId("trace-back-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("operator-snapshot-id")).toHaveTextContent("ID: snap-after-back");
    });
    expect(window.location.pathname).toBe("/operator");
    expect(getOverview).toHaveBeenCalledTimes(1);
    expect(getRequests).toHaveBeenCalledTimes(1);
  });

  it("supports P95 exemplar chip click, Escape shortcut (ignoring inputs), and popstate Back/Forward while preserving overview filters & snapshot", async () => {
    const trace9 = "99999999999999999999999999999999";
    const getOverview = vi.fn(async () => makeOverview({ snapshot_id: "snap-preserved" }));
    const getRequests = vi.fn(async () => ({
      snapshot_id: "snap-preserved",
      captured_at_utc: "2026-10-20T12:00:00Z",
      total_count: 1,
      items: [makeRequestItem({ trace_id: trace9, request_id: "req-9", steps: 9 })],
    }));
    const getTraceDetail = vi.fn(async (tid: string) => makeRichDiagnosticTraceDetail(tid));

    render(<OperatorDashboardApp apiClient={{ getOverview, getRequests, getTraceDetail }} />);

    await waitFor(() => {
      expect(screen.getByTestId(`steps-exemplar-${trace9}`)).toBeInTheDocument();
    });

    // Mutate overview table search filter before navigating into trace
    fireEvent.change(screen.getByTestId("operator-table-search"), {
      target: { value: "req-9" },
    });

    // Click P95 exemplar chip -> navigates to /operator/traces/<trace9>
    fireEvent.click(screen.getByTestId(`steps-exemplar-${trace9}`));
    await waitFor(() => {
      expect(screen.getByTestId("operator-trace-page")).toBeInTheDocument();
    });
    expect(window.location.pathname).toBe(`/operator/traces/${trace9}`);

    // Pressing Escape inside a <select> MUST NOT navigate away!
    const roleSelect = screen.getByTestId("trace-role-filter");
    roleSelect.focus();
    fireEvent.keyDown(roleSelect, { key: "Escape" });
    expect(screen.getByTestId("operator-trace-page")).toBeInTheDocument();
    expect(window.location.pathname).toBe(`/operator/traces/${trace9}`);

    // Blur editable element and press Escape -> returns cleanly to /operator preserving filters & snapshot!
    roleSelect.blur();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => {
      expect(screen.getByTestId("operator-snapshot-id")).toHaveTextContent("ID: snap-preserved");
    });
    expect(window.location.pathname).toBe("/operator");
    expect(screen.getByTestId("operator-table-search")).toHaveValue("req-9");
    expect(getOverview).toHaveBeenCalledTimes(1);

    // Browser Forward (popstate to /operator/traces/<trace9>) re-opens trace page
    window.history.replaceState({ traceId: trace9 }, "", `/operator/traces/${trace9}`);
    window.dispatchEvent(new PopStateEvent("popstate"));
    await waitFor(() => {
      expect(screen.getByTestId("operator-trace-page")).toBeInTheDocument();
    });

    // Browser Back (popstate to /operator) returns to overview preserving filters & snapshot!
    window.history.replaceState(null, "", "/operator");
    window.dispatchEvent(new PopStateEvent("popstate"));
    await waitFor(() => {
      expect(screen.getByTestId("operator-snapshot-id")).toHaveTextContent("ID: snap-preserved");
    });
    expect(screen.getByTestId("operator-table-search")).toHaveValue("req-9");
    expect(getOverview).toHaveBeenCalledTimes(1);
  });

  it("renders visible 3-column enum legend, 12-col grouped chronology, semantic outcome pills, and quick filters without mutating KPIs", async () => {
    const traceRich = "cccccccccccccccccccccccccccccccc";
    window.history.replaceState(null, "", `/operator/traces/${traceRich}`);

    const getTraceDetail = vi.fn(async (tid: string) => makeRichDiagnosticTraceDetail(tid));
    const client: OperatorApiClient = {
      getOverview: vi.fn(async () => makeOverview()),
      getRequests: vi.fn(async () => ({
        snapshot_id: "snap-1",
        captured_at_utc: "2026-10-20T12:00:00Z",
        total_count: 0,
        items: [],
      })),
      getTraceDetail,
    };

    render(<OperatorDashboardApp apiClient={client} />);

    await waitFor(() => {
      expect(screen.getByTestId("trace-steps-table")).toBeInTheDocument();
    });

    // 1. Visible 3-column enum legend ABOVE Trace Chronology table
    const legend = screen.getByTestId("trace-enum-legend");
    expect(legend).toHaveTextContent("continue");
    expect(legend).toHaveTextContent("retry");
    expect(legend).toHaveTextContent("wait");
    expect(legend).toHaveTextContent("delegate");
    expect(legend).toHaveTextContent("handoff");
    expect(legend).toHaveTextContent("escalate");
    expect(legend).toHaveTextContent("ok");
    expect(legend).toHaveTextContent("rejected");
    expect(legend).toHaveTextContent("interrupted");
    expect(legend).toHaveTextContent("added");
    expect(legend).toHaveTextContent("deny");
    expect(legend).toHaveTextContent("failed_clean");

    // 2. Two-row grouped headers & exact 12 columns
    const table = screen.getByTestId("trace-steps-table");
    const groupHeaderRow = table.querySelector("thead tr.op-thead-groups");
    const colHeaderRow = table.querySelector("thead tr.op-thead-cols");
    expect(groupHeaderRow).toHaveTextContent("Хронология");
    expect(groupHeaderRow).toHaveTextContent("Шаг");
    expect(groupHeaderRow).toHaveTextContent("Результат");
    expect(groupHeaderRow).toHaveTextContent("Метрики");
    expect(groupHeaderRow).toHaveTextContent("Трасса");
    expect(colHeaderRow?.querySelectorAll("th")).toHaveLength(12);

    // 3. Semantic outcome pills render BOTH enum code AND Russian label + title tooltip
    const rowContinue = screen.getByTestId("trace-step-row-evt-turn-continue-0002");
    expect(rowContinue).toHaveTextContent("continue");
    expect(rowContinue).toHaveTextContent("след. шаг");
    expect(rowContinue.querySelector('[data-enum-code="continue"]')).toHaveAttribute(
      "title",
      expect.stringContaining("следующий шаг"),
    );

    const rowRetry = screen.getByTestId("trace-step-row-evt-model-retry-0003");
    expect(rowRetry).toHaveTextContent("retry");
    expect(rowRetry).toHaveTextContent("повтор");
    expect(rowRetry).toHaveTextContent("512/128");
    expect(rowRetry).toHaveTextContent("1.42 с");
    expect(rowRetry).toHaveTextContent("FAIL");
    expect(rowRetry).toHaveTextContent("JSON✓");
    expect(rowRetry).toHaveTextContent("SCH✗");
    expect(screen.getByTestId("step-phoenix-link-evt-model-retry-0003")).toHaveAttribute(
      "href",
      `http://127.0.0.1:6006/projects/UHJvamVjdDox/traces/${traceRich}?selectedSpanNodeId=U3Bhbjoz`,
    );

    const rowRejected = screen.getByTestId("trace-step-row-evt-tool-rejected-0004");
    expect(rowRejected).toHaveTextContent("rejected");
    expect(rowRejected).toHaveTextContent("отклонён");
    expect(rowRejected).toHaveTextContent("HTTP 422");
    expect(rowRejected).toHaveTextContent("policy/quota");
    expect(rowRejected).toHaveTextContent("fixture");
    expect(screen.queryByTestId("step-phoenix-link-evt-tool-rejected-0004")).not.toBeInTheDocument();

    const rowWait = screen.getByTestId("trace-step-row-evt-turn-wait-0005");
    expect(rowWait).toHaveTextContent("wait");
    expect(rowWait).toHaveTextContent("ждёт");

    // 4. U-P15 Default ON is "Ключевые шаги (4)" -> state.read / state.write / status hidden by default!
    expect(screen.getByTestId("trace-filter-key")).toHaveTextContent("Ключевые шаги (4)");
    expect(screen.getByTestId("trace-filter-key")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("trace-filter-all")).toHaveTextContent("Все события (7)");
    expect(table.querySelectorAll("tbody tr")).toHaveLength(4);
    expect(screen.queryByTestId("trace-step-row-evt-state-read-0001")).not.toBeInTheDocument();
    expect(screen.queryByTestId("trace-step-row-evt-state-write-0006")).not.toBeInTheDocument();
    expect(screen.queryByTestId("trace-step-row-evt-status-chatter-0007")).not.toBeInTheDocument();
    // Header KPIs MUST reflect the full trace (invariant under quick filters!)
    expect(screen.getByTestId("trace-steps-count")).toHaveTextContent("2");
    expect(screen.getByTestId("trace-total-events-count")).toHaveTextContent("событий в журнале: 7");

    // Switch to "Все события (7)" -> reveals state.read, state.write, status (including unseen enum fallback!)
    fireEvent.click(screen.getByTestId("trace-filter-all"));
    expect(table.querySelectorAll("tbody tr")).toHaveLength(7);
    expect(screen.getByTestId("trace-step-row-evt-state-read-0001")).toBeInTheDocument();
    expect(screen.getByTestId("trace-step-row-evt-state-write-0006")).toBeInTheDocument();
    const rowUnknown = screen.getByTestId("trace-step-row-evt-status-chatter-0007");
    expect(rowUnknown).toHaveTextContent("custom_unseen_state");

    // Switch back to "Ключевые шаги (4)" & apply Role filter ("local") -> only 2 local key steps remain!
    fireEvent.click(screen.getByTestId("trace-filter-key"));
    fireEvent.change(screen.getByTestId("trace-role-filter"), { target: { value: "local" } });
    expect(table.querySelectorAll("tbody tr")).toHaveLength(2);
    expect(screen.getByTestId("trace-step-row-evt-tool-rejected-0004")).toBeInTheDocument();
    expect(screen.getByTestId("trace-step-row-evt-turn-wait-0005")).toBeInTheDocument();
    expect(screen.queryByTestId("trace-step-row-evt-model-retry-0003")).not.toBeInTheDocument();
    expect(screen.getByTestId("trace-steps-count")).toHaveTextContent("2");

    // Reset quick filters restores default "Ключевые шаги (4)"
    fireEvent.click(screen.getByTestId("trace-filter-reset"));
    expect(table.querySelectorAll("tbody tr")).toHaveLength(4);
  });

  it("renders U-P15 task digest summary card, agent flow chips, copyable trace_id, and collapsible toggle", async () => {
    const traceDigestId = "dddddddddddddddddddddddddddddddd";
    window.history.replaceState(null, "", `/operator/traces/${traceDigestId}`);

    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const detail = makeRichDiagnosticTraceDetail(traceDigestId, {
      path: "add",
      outcome: "added",
      task_digest: {
        user_prompts: ["Добавь сервер 10.20.30.40 (Бухгалтерия)"],
        questions_asked: ["Подтвердить установку docker-наблюдения?"],
        cards_shown: [
          {
            server_name: "Бухгалтерия Docker",
            short_desc: "Сервер 1С и контейнеров Docker на 10.20.30.40",
            tags: ["docker", "host"],
            tags_short_desc: {
              docker: "Контейнеры 1С",
              host: "Ubuntu 24.04",
            },
            consent_text: "Установить минимальный тулкит?",
            revision: 1,
            wait_id: "w-card-1",
          },
        ],
        final_reply: "Сервер Бухгалтерия Docker успешно добавлен.",
        agents_invoked: ["inspector", "curator"],
        tools_invoked_count: 3,
        model_calls_count: 2,
        format_retries_count: 1,
        errors_count: 1,
        total_gpu_seconds: 36.0,
        total_gpu_cost_usd: 0.005,
      },
    });

    const client: OperatorApiClient = {
      getOverview: vi.fn(async () => makeOverview()),
      getRequests: vi.fn(async () => ({
        snapshot_id: "snap-1",
        captured_at_utc: "2026-10-20T12:00:00Z",
        total_count: 0,
        items: [],
      })),
      getTraceDetail: vi.fn(async () => detail),
    };

    render(<OperatorDashboardApp apiClient={client} />);

    await waitFor(() => {
      expect(screen.getByTestId("trace-task-digest-card")).toBeInTheDocument();
    });

    // Top bar: Phoenix link, agent flow chips, GPU KPI, and 1-click Copy trace_id with feedback
    expect(screen.getByTestId("trace-phoenix-link")).toHaveTextContent("Открыть в Arize Phoenix ↗");
    expect(screen.getByTestId("trace-agents-flow")).toHaveTextContent("inspector");
    expect(screen.getByTestId("trace-agents-flow")).toHaveTextContent("→");
    expect(screen.getByTestId("trace-agents-flow")).toHaveTextContent("curator");
    expect(screen.getByTestId("trace-kpi-gpu")).toHaveTextContent("36.00 с");
    expect(screen.getByTestId("trace-kpi-gpu")).toHaveTextContent("$0.0050");

    const copyBtn = screen.getByTestId("trace-copy-id-btn");
    expect(copyBtn).toHaveTextContent("Копировать");
    fireEvent.click(copyBtn);
    expect(writeText).toHaveBeenCalledWith(traceDigestId);
    expect(copyBtn).toHaveTextContent("Скопировано");

    // Task digest card expanded by default with prompts, questions, structured server card, and final reply
    const digestBody = screen.getByTestId("trace-task-digest-body");
    expect(within(digestBody).getByTestId("digest-user-prompts")).toHaveTextContent(
      "Добавь сервер 10.20.30.40 (Бухгалтерия)",
    );
    expect(within(digestBody).getByTestId("digest-questions")).toHaveTextContent(
      "Подтвердить установку docker-наблюдения?",
    );
    const serverCard = within(digestBody).getByTestId("digest-server-card-0");
    expect(serverCard).toHaveTextContent("Бухгалтерия Docker");
    expect(serverCard).toHaveTextContent("ревизия #1");
    expect(serverCard).toHaveTextContent("Сервер 1С и контейнеров Docker на 10.20.30.40");
    expect(serverCard).toHaveTextContent("docker");
    expect(serverCard).toHaveTextContent("Контейнеры 1С");
    expect(serverCard).toHaveTextContent("Установить минимальный тулкит?");
    expect(within(digestBody).getByTestId("digest-final-reply")).toHaveTextContent(
      "Сервер Бухгалтерия Docker успешно добавлен.",
    );

    // Collapsible toggle hides & re-shows digest body cleanly
    fireEvent.click(screen.getByTestId("trace-task-digest-toggle"));
    expect(screen.queryByTestId("trace-task-digest-body")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("trace-task-digest-toggle"));
    expect(screen.getByTestId("trace-task-digest-body")).toBeInTheDocument();
  });

  it("supports U-P15 tester category chips, expand/collapse all, inline summaries, rich expandable row inspectors, and zero XSS", async () => {
    const traceInspectorId = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee";
    window.history.replaceState(null, "", `/operator/traces/${traceInspectorId}`);

    const xssPayload = "<img src=x onerror=alert(1)>";
    const baseStep: Omit<OperatorTraceStep, "event_id" | "seq" | "kind"> = {
      observed_at_utc: "2026-10-20T12:00:01.000Z",
      role: "inspector",
      turn_id: "turn-1",
      run_id: null,
      call_id: null,
      parent_call_id: null,
      model_call_id: null,
      attempt_no: null,
      span_id: "1111111111111111",
      parent_span_id: null,
      duration_ms: 300,
      duration_reason: null,
      is_fixture: false,
      tool_name: null,
      tool_class: null,
      outcome: null,
      status: null,
      http_status: null,
      error_code: null,
      error_subcode: null,
      reject_reason: null,
      ttft_ms: null,
      ttft_missing_reason: null,
      gpu_seconds: null,
      gpu_complete: null,
      prompt_eval_count: null,
      eval_count: null,
      format_valid: null,
      fmt_json: null,
      fmt_schema: null,
      executed: null,
      ssh_outcome: null,
      add_step: null,
      escalation_kind: null,
      close_reason: null,
      phoenix_span_verified: true,
      phoenix_span_url: null,
    };

    const steps: OperatorTraceStep[] = [
      {
        ...baseStep,
        event_id: "evt-ms-1",
        seq: 1,
        kind: "model.started",
        role: "inspector",
        model_call_id: "mc-1",
        attempt_no: 1,
        model_input_messages: [
          { role: "system", content: "LONG_SYSTEM_PROMPT_RULES" },
          { role: "user", content: "Inspect server 10.20.30.40" },
          { role: "tool", name: "insp.os_info", tool_call_id: "c0", content: '{"os":"ubuntu"}' },
        ],
      },
      {
        ...baseStep,
        event_id: "evt-mf-1",
        seq: 2,
        kind: "model.finished",
        role: "inspector",
        model_call_id: "mc-1",
        attempt_no: 1,
        status: "ok",
        format_valid: false,
        fmt_json: true,
        fmt_schema: false,
        thinking: `Analyzing host 10.20.30.40 ${xssPayload}\nSecond line of thinking`,
        model_output: {
          content: "",
          done_reason: "stop",
          ollama_tool_calls: [{ id: "c1", function: { name: "insp.hardware", arguments: {} } }],
        },
        first_problem: {
          kind: "call_count_multiple",
          path: null,
          message: "получено вызовов — 4",
        },
        phoenix_span_url: `http://127.0.0.1:6006/projects/UHJvamVjdDox/traces/${traceInspectorId}?selectedSpanNodeId=U3Bhbjoy`,
      },
      {
        ...baseStep,
        event_id: "evt-tf-ok",
        seq: 3,
        kind: "tool.finished",
        role: "inspector",
        call_id: "c1",
        tool_name: "insp.hardware",
        tool_class: "handle_insp",
        outcome: "ok",
        executed: true,
        tool_args: { target: "10.20.30.40" },
        tool_result: { data: [{ cpu: 8, note: xssPayload }] },
        tool_wire_str: '{"data":[{"cpu":8}]}',
      },
      {
        ...baseStep,
        event_id: "evt-trej-1",
        seq: 4,
        kind: "tool.rejected",
        role: "curator",
        call_id: "c2",
        tool_name: "propose-card",
        tool_class: "role_action",
        outcome: "rejected",
        executed: false,
        reject_reason: "call_count_multiple",
        format_valid: false,
        tool_args: { server_name: "Бухгалтерия Docker" },
        first_problem: {
          kind: "call_count_multiple",
          path: null,
          message: "получено вызовов — 4",
        },
      },
      {
        ...baseStep,
        event_id: "evt-tf-err",
        seq: 5,
        kind: "tool.finished",
        role: "local",
        call_id: "c3",
        tool_name: "host.volumes_usage",
        tool_class: "handle_a",
        outcome: "error",
        executed: true,
        error_code: "infra",
        error_subcode: "timeout",
        tool_args: { window: "15m" },
        tool_error: {
          code: "infra",
          subcode: "timeout",
          comment: "SSH timeout on 10.20.30.40",
          example: "Retry later",
        },
      },
      {
        ...baseStep,
        event_id: "evt-msg-card",
        seq: 6,
        kind: "message",
        role: "curator",
        message_kind: "card",
        message_content: {
          server_name: "Бухгалтерия Docker",
          short_desc: "Docker + 1C host",
          tags: ["docker", "host"],
          tags_short_desc: { docker: "Контейнеры", host: "База" },
          consent_text: "Установить тулкит?",
          revision: 1,
          wait_id: "w-c1",
        },
      },
      {
        ...baseStep,
        event_id: "evt-add-step",
        seq: 7,
        kind: "add.step",
        role: "curator",
        add_step: "curator_card",
        outcome: "shown",
        raw_payload: { step: "curator_card", outcome: "shown", host_ip: "10.20.30.40" },
      },
      {
        ...baseStep,
        event_id: "evt-state-noise",
        seq: 8,
        kind: "state.read",
        role: "inspector",
        raw_payload: { field_name: "servers", source: "sqlite" },
      },
    ];

    const detail: OperatorTraceDetailResponse = {
      snapshot_id: "snap-p15-ui",
      captured_at_utc: "2026-10-20T12:00:10Z",
      trace_id: traceInspectorId,
      trace_mode: "otel_eval",
      env: "eval",
      request_id: "req-p15-ui",
      scope_kind: "session",
      scope_id: "sess-p15-ui",
      session_id: "sess-p15-ui",
      path: "add",
      outcome: "added",
      close_reason: "added",
      correlation_status: "correlated",
      complete: true,
      incomplete: false,
      duration_ms: 3500,
      duration_reason: null,
      wait_ms: 0,
      wait_reason: null,
      steps_count: 2,
      phoenix_status: "verified",
      phoenix_url: `http://127.0.0.1:6006/projects/UHJvamVjdDox/traces/${traceInspectorId}`,
      phoenix_error_reason: null,
      task_digest: {
        user_prompts: ["Добавь 10.20.30.40"],
        final_reply: "Готово",
        cards_shown: [],
        questions_asked: [],
        agents_invoked: ["inspector", "curator", "local"],
        tools_invoked_count: 2,
        model_calls_count: 1,
        format_retries_count: 1,
        errors_count: 2,
        total_gpu_seconds: 12.0,
        total_gpu_cost_usd: 0.0017,
      },
      steps,
      gaps: [],
      incomplete_reasons: [],
    };

    const client: OperatorApiClient = {
      getOverview: vi.fn(async () => makeOverview()),
      getRequests: vi.fn(async () => ({
        snapshot_id: "snap-1",
        captured_at_utc: "2026-10-20T12:00:00Z",
        total_count: 0,
        items: [],
      })),
      getTraceDetail: vi.fn(async () => detail),
    };

    render(<OperatorDashboardApp apiClient={client} />);

    await waitFor(() => {
      expect(screen.getByTestId("trace-steps-table")).toBeInTheDocument();
    });

    // 1. Default "Ключевые шаги" hides state.read (7 key rows visible, 8 total)
    expect(screen.getByTestId("trace-filter-key")).toHaveTextContent("Ключевые шаги (7)");
    expect(screen.getByTestId("trace-filter-all")).toHaveTextContent("Все события (8)");
    expect(screen.queryByTestId("trace-step-row-evt-state-noise")).not.toBeInTheDocument();

    // 2. Inline previews BEFORE expanding!
    expect(screen.getByTestId("trace-step-row-evt-tf-ok")).toHaveTextContent(
      'insp.hardware({"target":"10.20.30.40"})',
    );
    expect(screen.getByTestId("trace-step-row-evt-trej-1")).toHaveTextContent(
      "call_count_multiple: получено вызовов — 4",
    );
    expect(screen.getByTestId("trace-step-row-evt-msg-card")).toHaveTextContent(
      "[card #1] Бухгалтерия Docker",
    );

    // 3. Quick category chips filter cleanly with exact live error count (3)!
    expect(screen.getByTestId("trace-cat-errors")).toHaveTextContent("Ошибки и отказы (3)");

    fireEvent.click(screen.getByTestId("trace-cat-model"));
    expect(screen.getByTestId("trace-step-row-evt-ms-1")).toBeInTheDocument();
    expect(screen.getByTestId("trace-step-row-evt-mf-1")).toBeInTheDocument();
    expect(screen.queryByTestId("trace-step-row-evt-tf-ok")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("trace-cat-tools"));
    expect(screen.getByTestId("trace-step-row-evt-tf-ok")).toBeInTheDocument();
    expect(screen.getByTestId("trace-step-row-evt-trej-1")).toBeInTheDocument();
    expect(screen.getByTestId("trace-step-row-evt-tf-err")).toBeInTheDocument();
    expect(screen.queryByTestId("trace-step-row-evt-mf-1")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("trace-cat-messages"));
    expect(screen.getByTestId("trace-step-row-evt-msg-card")).toBeInTheDocument();
    expect(screen.queryByTestId("trace-step-row-evt-tf-ok")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("trace-cat-errors"));
    expect(screen.getByTestId("trace-step-row-evt-mf-1")).toBeInTheDocument();
    expect(screen.getByTestId("trace-step-row-evt-trej-1")).toBeInTheDocument();
    expect(screen.getByTestId("trace-step-row-evt-tf-err")).toBeInTheDocument();
    expect(screen.queryByTestId("trace-step-row-evt-tf-ok")).not.toBeInTheDocument();

    // Restore "Все" category
    fireEvent.click(screen.getByTestId("trace-cat-all"));

    // 4. Expand model.finished -> thinking + model_output + red first_problem, and Span link stopPropagation!
    fireEvent.click(screen.getByTestId("trace-step-row-evt-mf-1"));
    expect(screen.getByTestId("trace-step-detail-evt-mf-1")).toBeInTheDocument();
    expect(screen.getByTestId("step-thinking-evt-mf-1")).toHaveTextContent("Analyzing host 10.20.30.40");
    expect(screen.getByTestId("step-thinking-evt-mf-1")).toHaveTextContent(xssPayload);
    expect(screen.getByTestId("step-model-output-evt-mf-1")).toHaveTextContent("insp.hardware");
    expect(screen.getByTestId("step-first-problem-evt-mf-1")).toHaveTextContent(
      "call_count_multiple: получено вызовов — 4",
    );
    // Clicking external Phoenix span link MUST NOT toggle/collapse the row!
    fireEvent.click(screen.getByTestId("step-phoenix-link-evt-mf-1"));
    expect(screen.getByTestId("trace-step-detail-evt-mf-1")).toBeInTheDocument();

    // 5. Expand model.started -> system prompt collapsed by default, user & tool expanded immediately!
    fireEvent.click(screen.getByTestId("trace-step-row-evt-ms-1"));
    expect(screen.getByTestId("step-input-msg-evt-ms-1-0")).toHaveAttribute("data-expanded", "false");
    expect(screen.queryByTestId("step-input-msg-body-evt-ms-1-0")).not.toBeInTheDocument();
    expect(screen.getByTestId("step-input-msg-evt-ms-1-1")).toHaveAttribute("data-expanded", "true");
    expect(screen.getByTestId("step-input-msg-body-evt-ms-1-1")).toHaveTextContent(
      "Inspect server 10.20.30.40",
    );
    expect(screen.getByTestId("step-input-msg-evt-ms-1-2")).toHaveAttribute("data-expanded", "true");
    expect(screen.getByTestId("step-input-msg-body-evt-ms-1-2")).toHaveTextContent('{"os":"ubuntu"}');
    // Expanding the collapsed system message reveals its full prompt!
    fireEvent.click(screen.getByTestId("step-input-msg-toggle-evt-ms-1-0"));
    expect(screen.getByTestId("step-input-msg-evt-ms-1-0")).toHaveAttribute("data-expanded", "true");
    expect(screen.getByTestId("step-input-msg-body-evt-ms-1-0")).toHaveTextContent(
      "LONG_SYSTEM_PROMPT_RULES",
    );

    // 6. Expand tool.finished (ok), tool.rejected, tool.finished (error), message (card), add.step
    fireEvent.click(screen.getByTestId("trace-step-row-evt-tf-ok"));
    expect(screen.getByTestId("step-tool-args-evt-tf-ok")).toHaveTextContent("10.20.30.40");
    expect(screen.getByTestId("step-tool-result-evt-tf-ok")).toHaveTextContent(xssPayload);
    expect(screen.getByTestId("step-tool-wire-evt-tf-ok")).toHaveTextContent('{"data":[{"cpu":8}]}');

    fireEvent.click(screen.getByTestId("trace-step-row-evt-trej-1"));
    expect(screen.getByTestId("step-tool-args-evt-trej-1")).toHaveTextContent("Бухгалтерия Docker");
    expect(screen.getByTestId("step-first-problem-evt-trej-1")).toHaveTextContent("получено вызовов — 4");

    fireEvent.click(screen.getByTestId("trace-step-row-evt-tf-err"));
    expect(screen.getByTestId("step-tool-error-evt-tf-err")).toHaveTextContent(
      "SSH timeout on 10.20.30.40",
    );

    fireEvent.click(screen.getByTestId("trace-step-row-evt-msg-card"));
    expect(screen.getByTestId("step-message-card-evt-msg-card")).toHaveTextContent("Бухгалтерия Docker");
    expect(screen.getByTestId("step-message-card-evt-msg-card")).toHaveTextContent("Docker + 1C host");
    expect(screen.getByTestId("step-message-card-evt-msg-card")).toHaveTextContent("Установить тулкит?");

    fireEvent.click(screen.getByTestId("trace-step-row-evt-add-step"));
    expect(screen.getByTestId("step-raw-payload-evt-add-step")).toHaveTextContent("10.20.30.40");

    // 7. "Свернуть все" / "Развернуть все детали" bulk toggle
    const expandAllBtn = screen.getByTestId("trace-expand-all-btn");
    expect(expandAllBtn).toHaveTextContent("Свернуть все");
    fireEvent.click(expandAllBtn);
    expect(expandAllBtn).toHaveTextContent("Развернуть все детали");
    expect(screen.queryByTestId("trace-step-detail-evt-mf-1")).not.toBeInTheDocument();
    expect(screen.queryByTestId("trace-step-detail-evt-msg-card")).not.toBeInTheDocument();

    fireEvent.click(expandAllBtn);
    expect(expandAllBtn).toHaveTextContent("Свернуть все");
    expect(screen.getByTestId("trace-step-detail-evt-mf-1")).toBeInTheDocument();
    expect(screen.getByTestId("trace-step-detail-evt-msg-card")).toBeInTheDocument();

    // 8. Strict zero-XSS invariant: NO <img> element ever injected into DOM!
    expect(document.querySelectorAll("img")).toHaveLength(0);
  });

  it("U-P16 Fix 1: prevents mid-word enum code splits and uses balanced 4-column Trace Detail KPI strip", async () => {
    const operatorCssRaw = await readOperatorCssSource();
    // Verify real stylesheet rules on .op-enum-code and .op-trace-kpi-grid (+ tablet/mobile breakpoints)
    const enumCodeRule = operatorCssRaw.match(/\.op-enum-code\s*\{[^}]*\}/);
    expect(enumCodeRule).not.toBeNull();
    expect(enumCodeRule![0]).toContain("white-space: nowrap;");
    expect(enumCodeRule![0]).toContain("word-break: normal;");
    expect(enumCodeRule![0]).toContain("overflow-wrap: normal;");
    expect(enumCodeRule![0]).not.toContain("overflow-wrap: anywhere;");

    const traceKpiGridRule = operatorCssRaw.match(/\.op-trace-kpi-grid\s*\{[^}]*\}/);
    expect(traceKpiGridRule).not.toBeNull();
    expect(traceKpiGridRule![0]).toContain("grid-template-columns: repeat(4, minmax(0, 1fr));");
    expect(operatorCssRaw).toMatch(
      /@media\s*\(max-width:\s*899px\)\s*\{[\s\S]*?\.op-trace-kpi-grid\s*\{[\s\S]*?grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\);/,
    );
    expect(operatorCssRaw).toMatch(
      /@media\s*\(max-width:\s*559px\)\s*\{[\s\S]*?\.op-trace-kpi-grid\s*\{[\s\S]*?grid-template-columns:\s*1fr;/,
    );

    // Render an in_progress trace and verify all 8 KPI cards & intact non-splitting enum pill
    const inProgressTraceId = "12121212121212121212121212121212";
    window.history.replaceState(null, "", `/operator/traces/${inProgressTraceId}`);

    const detail = makeRichDiagnosticTraceDetail(inProgressTraceId, {
      outcome: null,
      close_reason: null,
      complete: false,
      incomplete: true,
    });

    const client: OperatorApiClient = {
      getOverview: vi.fn(async () => makeOverview()),
      getRequests: vi.fn(async () => ({
        snapshot_id: "snap-1",
        captured_at_utc: "2026-10-20T12:00:00Z",
        total_count: 0,
        items: [],
      })),
      getTraceDetail: vi.fn(async () => detail),
    };

    render(<OperatorDashboardApp apiClient={client} />);

    await waitFor(() => {
      expect(screen.getByTestId("trace-kpi-grid")).toBeInTheDocument();
    });

    const kpiGrid = screen.getByTestId("trace-kpi-grid");
    expect(kpiGrid.querySelectorAll(".op-trace-kpi-card")).toHaveLength(8);
    const inProgressPill = kpiGrid.querySelector('[data-enum-code="in_progress"]');
    expect(inProgressPill).not.toBeNull();
    expect(inProgressPill?.querySelector(".op-enum-code")).toHaveTextContent("in_progress");
    expect(inProgressPill?.querySelector(".op-enum-ru")).toHaveTextContent("в работе");
  });

  it("U-P16 Fix 2: keeps Overview minimal-path н/д chip non-breaking and widens Requests search input", async () => {
    const base = makeOverview();
    const overviewWithNaMinimal = makeOverview({
      latencies: {
        ...base.latencies,
        minimal_path: {
          ...base.latencies.minimal_path,
          p50_s: null,
          p95_s: null,
          within_budget: null,
          sample_size: 0,
        },
      },
    });

    const client: OperatorApiClient = {
      getOverview: vi.fn(async () => overviewWithNaMinimal),
      getRequests: vi.fn(async () => ({
        snapshot_id: "snap-fix2",
        captured_at_utc: "2026-10-20T12:00:00Z",
        total_count: 1,
        items: [makeRequestItem()],
      })),
      getTraceDetail: vi.fn(async (tid) => makeRichDiagnosticTraceDetail(tid)),
    };

    render(<OperatorDashboardApp apiClient={client} />);

    await waitFor(() => {
      expect(screen.getByTestId("kpi-latency-minimal-badge")).toBeInTheDocument();
    });

    // Overview minimal-path chip renders н/д cleanly inside non-breaking chip + .op-nowrap
    const minimalBadge = screen.getByTestId("kpi-latency-minimal-badge");
    expect(minimalBadge).toHaveClass("op-badge-na");
    expect(minimalBadge).toHaveTextContent("Мин. путь ≤ 120 с: н/д");
    expect(minimalBadge.textContent).toContain("\u00A0н/д");
    const nowrapVal = minimalBadge.querySelector(".op-nowrap");
    expect(nowrapVal).not.toBeNull();
    expect(nowrapVal).toHaveTextContent("н/д");

    // Requests search input carries widened class and unclipped placeholder
    const searchInput = screen.getByTestId("operator-table-search");
    expect(searchInput).toHaveClass("op-input", "op-table-search-input");
    expect(searchInput).toHaveAttribute(
      "placeholder",
      "Фильтр по trace_id, session_id, исходу...",
    );

    // Verify stylesheet guarantees non-breaking KPI badges & widened desktop/responsive search input
    const operatorCssRaw = await readOperatorCssSource();
    const badgeNaRule = operatorCssRaw.match(/\.op-badge-na\s*\{[^}]*\}/);
    expect(badgeNaRule).not.toBeNull();
    expect(badgeNaRule![0]).toContain("white-space: nowrap;");

    const searchInputRule = operatorCssRaw.match(/\.op-table-search-input\s*\{[^}]*\}/);
    expect(searchInputRule).not.toBeNull();
    expect(searchInputRule![0]).toContain("min-width: 280px;");
    expect(searchInputRule![0]).toContain("width: 320px;");
    expect(operatorCssRaw).toMatch(
      /@media\s*\(max-width:\s*899px\)\s*\{[\s\S]*?\.op-table-search-input\s*\{[\s\S]*?flex:\s*1\s+1\s+260px;/,
    );
  });

  it("U-P16 Fix 3: expands latest of 3 card revisions, collapses earlier revisions into <details>, and toggles TraceEnumLegend", async () => {
    const traceMultiCardId = "34343434343434343434343434343434";
    window.history.replaceState(null, "", `/operator/traces/${traceMultiCardId}`);

    const detail = makeRichDiagnosticTraceDetail(traceMultiCardId, {
      path: "add",
      outcome: "added",
      task_digest: {
        user_prompts: ["Добавь сервер 10.20.30.40"],
        questions_asked: [],
        cards_shown: [
          {
            server_name: "Черновик v1",
            short_desc: "Первичная карточка без docker",
            tags: ["host"],
            tags_short_desc: { host: "Ubuntu" },
            consent_text: "Установить тулкит v1?",
            revision: 1,
            wait_id: "w-rev-1",
          },
          {
            server_name: "Бухгалтерия v2",
            short_desc: "Уточнённая карточка с docker",
            tags: ["host", "docker"],
            tags_short_desc: { host: "Ubuntu", docker: "Контейнеры" },
            consent_text: "Установить тулкит v2?",
            revision: 2,
            wait_id: "w-rev-2",
          },
          {
            server_name: "Бухгалтерия Продакшн",
            short_desc: "Финальная согласованная карточка сервера 1С",
            tags: ["host", "docker", "postgres"],
            tags_short_desc: {
              host: "Ubuntu 24.04",
              docker: "Контейнеры 1С",
              postgres: "СУБД 1С",
            },
            consent_text: "Установить минимальный тулкит наблюдения?",
            revision: 3,
            wait_id: "w-rev-3",
          },
        ],
        final_reply: "Сервер Бухгалтерия Продакшн добавлен.",
        agents_invoked: ["inspector", "curator"],
        tools_invoked_count: 4,
        model_calls_count: 3,
        format_retries_count: 0,
        errors_count: 0,
        total_gpu_seconds: 18.5,
        total_gpu_cost_usd: 0.0026,
      },
    });

    const client: OperatorApiClient = {
      getOverview: vi.fn(async () => makeOverview()),
      getRequests: vi.fn(async () => ({
        snapshot_id: "snap-1",
        captured_at_utc: "2026-10-20T12:00:00Z",
        total_count: 0,
        items: [],
      })),
      getTraceDetail: vi.fn(async () => detail),
    };

    render(<OperatorDashboardApp apiClient={client} />);

    await waitFor(() => {
      expect(screen.getByTestId("digest-cards")).toBeInTheDocument();
    });

    // Latest revision (#3) is expanded directly outside any <details>
    const latestWrap = screen.getByTestId("digest-latest-card");
    expect(latestWrap.closest("details")).toBeNull();
    expect(within(latestWrap).getByTestId("digest-latest-revision-badge")).toHaveTextContent(
      "Актуальная ревизия (#3)",
    );
    const latestCard = within(latestWrap).getByTestId("digest-server-card-2");
    expect(latestCard).toHaveTextContent("Бухгалтерия Продакшн");
    expect(latestCard).toHaveTextContent("Финальная согласованная карточка сервера 1С");
    expect(latestCard).toHaveTextContent("postgres");

    // Earlier revisions #1 and #2 sit inside collapsed <details> (open === false) with crisp summaries
    const rev1Details = screen.getByTestId("digest-card-revision-0") as HTMLDetailsElement;
    const rev2Details = screen.getByTestId("digest-card-revision-1") as HTMLDetailsElement;
    expect(rev1Details.tagName).toBe("DETAILS");
    expect(rev2Details.tagName).toBe("DETAILS");
    expect(rev1Details.open).toBe(false);
    expect(rev2Details.open).toBe(false);

    const rev1Summary = screen.getByTestId("digest-card-revision-summary-0");
    const rev2Summary = screen.getByTestId("digest-card-revision-summary-1");
    expect(rev1Summary).toHaveTextContent("Ревизия #1 — Черновик v1");
    expect(rev2Summary).toHaveTextContent("Ревизия #2 — Бухгалтерия v2");
    expect(within(rev1Details).getByTestId("digest-server-card-0")).toHaveTextContent(
      "Первичная карточка без docker",
    );
    expect(within(rev2Details).getByTestId("digest-server-card-1")).toHaveTextContent(
      "Уточнённая карточка с docker",
    );

    // TraceEnumLegend is expanded by default and toggles cleanly via Свернуть справку / Показать справку
    const legendToggle = screen.getByTestId("trace-enum-legend-toggle");
    expect(legendToggle).toHaveAttribute("aria-expanded", "true");
    expect(legendToggle).toHaveTextContent("Свернуть справку");
    expect(screen.getByTestId("trace-enum-legend-body")).toBeInTheDocument();
    expect(screen.getByTestId("trace-legend-turn")).toBeInTheDocument();
    expect(screen.getByTestId("trace-legend-model-tool-ssh")).toBeInTheDocument();
    expect(screen.getByTestId("trace-legend-add-session")).toBeInTheDocument();

    fireEvent.click(legendToggle);
    expect(legendToggle).toHaveAttribute("aria-expanded", "false");
    expect(legendToggle).toHaveTextContent("Показать справку");
    expect(screen.queryByTestId("trace-enum-legend-body")).not.toBeInTheDocument();

    fireEvent.click(legendToggle);
    expect(legendToggle).toHaveAttribute("aria-expanded", "true");
    expect(legendToggle).toHaveTextContent("Свернуть справку");
    expect(screen.getByTestId("trace-enum-legend-body")).toBeInTheDocument();
  });

  it("U-P16 Fix 4: renders amber warning Исход badge for model.finished ok + format_valid=false while keeping valid steps green", async () => {
    // Pure helper unit assertions across format_valid & http_status combinations
    expect(
      resolveStepOutcomeMeta({
        kind: "model.finished",
        primaryValue: "ok",
        formatValid: false,
        httpStatus: 200,
      }),
    ).toMatchObject({
      code: "ok",
      shortRu: "формат ✗",
      tone: "warn",
      title:
        "Модель ответила (status=ok, HTTP 200), но ответ не прошёл проверку формата/схемы (format_valid=false)",
    });

    expect(
      resolveStepOutcomeMeta({
        kind: "model.finished",
        primaryValue: "ok",
        formatValid: false,
        httpStatus: null,
      }),
    ).toMatchObject({
      code: "ok",
      shortRu: "формат ✗",
      tone: "warn",
      title:
        "Модель ответила (status=ok), но ответ не прошёл проверку формата/схемы (format_valid=false)",
    });

    expect(
      resolveStepOutcomeMeta({
        kind: "model.finished",
        primaryValue: "ok",
        formatValid: true,
        httpStatus: 200,
      }),
    ).toMatchObject({
      code: "ok",
      shortRu: "успех",
      tone: "ok",
    });

    expect(
      resolveStepOutcomeMeta({
        kind: "model.finished",
        primaryValue: "ok",
        formatValid: null,
        httpStatus: 200,
      }),
    ).toMatchObject({
      code: "ok",
      shortRu: "успех",
      tone: "ok",
    });

    // Full component render verifying DOM classes, labels, and tooltips in Chronology Table
    const traceFormatId = "56565656565656565656565656565656";
    window.history.replaceState(null, "", `/operator/traces/${traceFormatId}`);

    const baseStep: Omit<OperatorTraceStep, "event_id" | "seq" | "kind"> = {
      observed_at_utc: "2026-10-20T12:00:01.000Z",
      role: "curator",
      turn_id: "turn-1",
      run_id: null,
      call_id: null,
      parent_call_id: null,
      model_call_id: "mc-1",
      attempt_no: 1,
      span_id: "2222222222222222",
      parent_span_id: null,
      duration_ms: 420,
      duration_reason: null,
      is_fixture: false,
      tool_name: null,
      tool_class: null,
      outcome: null,
      status: null,
      http_status: 200,
      error_code: null,
      error_subcode: null,
      reject_reason: null,
      ttft_ms: 110,
      ttft_missing_reason: null,
      gpu_seconds: 0.42,
      gpu_complete: true,
      prompt_eval_count: 200,
      eval_count: 64,
      format_valid: null,
      fmt_json: null,
      fmt_schema: null,
      executed: null,
      ssh_outcome: null,
      add_step: null,
      escalation_kind: null,
      close_reason: null,
      phoenix_span_verified: null,
      phoenix_span_url: null,
    };

    const detail = makeRichDiagnosticTraceDetail(traceFormatId, {
      steps: [
        {
          ...baseStep,
          event_id: "evt-mf-bad-outcome",
          seq: 1,
          kind: "model.finished",
          outcome: "ok",
          status: "ok",
          http_status: 200,
          format_valid: false,
          fmt_json: true,
          fmt_schema: false,
        },
        {
          ...baseStep,
          event_id: "evt-mf-bad-status-only",
          seq: 2,
          kind: "model.finished",
          outcome: null,
          status: "ok",
          http_status: null,
          format_valid: false,
          fmt_json: false,
          fmt_schema: null,
        },
        {
          ...baseStep,
          event_id: "evt-mf-good",
          seq: 3,
          kind: "model.finished",
          outcome: "ok",
          status: "ok",
          http_status: 200,
          format_valid: true,
          fmt_json: true,
          fmt_schema: true,
        },
        {
          ...baseStep,
          event_id: "evt-mf-null-fmt",
          seq: 4,
          kind: "model.finished",
          outcome: "ok",
          status: "ok",
          http_status: 200,
          format_valid: null,
        },
      ],
    });

    const client: OperatorApiClient = {
      getOverview: vi.fn(async () => makeOverview()),
      getRequests: vi.fn(async () => ({
        snapshot_id: "snap-1",
        captured_at_utc: "2026-10-20T12:00:00Z",
        total_count: 0,
        items: [],
      })),
      getTraceDetail: vi.fn(async () => detail),
    };

    render(<OperatorDashboardApp apiClient={client} />);

    await waitFor(() => {
      expect(screen.getByTestId("trace-step-row-evt-mf-bad-outcome")).toBeInTheDocument();
    });

    // 1. model.finished with outcome="ok", http_status=200, format_valid=false -> amber warning pill!
    const badOutcomeRow = screen.getByTestId("trace-step-row-evt-mf-bad-outcome");
    const badOutcomePill = badOutcomeRow.querySelector('[data-enum-code="ok"]');
    expect(badOutcomePill).not.toBeNull();
    expect(badOutcomePill).toHaveClass("op-enum-tone-warn");
    expect(badOutcomePill).not.toHaveClass("op-enum-tone-ok");
    expect(badOutcomePill).toHaveAttribute("data-enum-tone", "warn");
    expect(badOutcomePill).toHaveTextContent("ok");
    expect(badOutcomePill).toHaveTextContent("формат ✗");
    expect(badOutcomePill).toHaveAttribute(
      "title",
      expect.stringContaining("status=ok, HTTP 200"),
    );
    expect(badOutcomePill).toHaveAttribute(
      "title",
      expect.stringContaining("format_valid=false"),
    );

    // 2. model.finished with status="ok" (outcome=null), format_valid=false -> amber warning pill!
    const badStatusRow = screen.getByTestId("trace-step-row-evt-mf-bad-status-only");
    const badStatusPill = badStatusRow.querySelector('[data-enum-code="ok"]');
    expect(badStatusPill).not.toBeNull();
    expect(badStatusPill).toHaveClass("op-enum-tone-warn");
    expect(badStatusPill).not.toHaveClass("op-enum-tone-ok");
    expect(badStatusPill).toHaveTextContent("формат ✗");
    expect(badStatusPill).toHaveAttribute("title", expect.stringContaining("status=ok"));
    expect(badStatusPill).toHaveAttribute("title", expect.stringContaining("format_valid=false"));

    // 3. model.finished with outcome="ok", format_valid=true -> normal green ok успех pill!
    const goodRow = screen.getByTestId("trace-step-row-evt-mf-good");
    const goodPill = goodRow.querySelector('[data-enum-code="ok"]');
    expect(goodPill).not.toBeNull();
    expect(goodPill).toHaveClass("op-enum-tone-ok");
    expect(goodPill).not.toHaveClass("op-enum-tone-warn");
    expect(goodPill).toHaveAttribute("data-enum-tone", "ok");
    expect(goodPill).toHaveTextContent("ok");
    expect(goodPill).toHaveTextContent("успех");

    // 4. model.finished with outcome="ok", format_valid=null -> normal green ok успех pill!
    const nullFmtRow = screen.getByTestId("trace-step-row-evt-mf-null-fmt");
    const nullFmtPill = nullFmtRow.querySelector('[data-enum-code="ok"]');
    expect(nullFmtPill).not.toBeNull();
    expect(nullFmtPill).toHaveClass("op-enum-tone-ok");
    expect(nullFmtPill).not.toHaveClass("op-enum-tone-warn");
    expect(nullFmtPill).toHaveTextContent("успех");
  });
});
