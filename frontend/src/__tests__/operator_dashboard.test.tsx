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
import { OperatorDashboardApp } from "../operator/OperatorDashboardApp";
import type { OperatorApiClient } from "../operator/api";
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
    phoenix_span_url: `http://127.0.0.1:6006/projects/stackhand/traces/${traceId}?spanId=000000000000000${i + 1}`,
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
    phoenix_url: `http://127.0.0.1:6006/projects/stackhand/traces/${traceId}`,
    phoenix_error_reason: null,
    steps,
    gaps: [],
    incomplete_reasons: [],
    ...overrides,
  };
}

describe("Operator Dashboard (O-05 / RD-008)", () => {
  beforeEach(() => {
    mockChartRecords.length = 0;
  });

  afterEach(() => {
    vi.restoreAllMocks();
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

    // Trigger ECharts click on the 9-turn bar in the steps distribution chart (reading params.data.traceId!)
    const stepsRecord = mockChartRecords.find(
      (r) => r.container.getAttribute("data-testid") === "echart-steps",
    );
    expect(stepsRecord).toBeDefined();
    const stepsOpt = stepsRecord!.lastOption as {
      series: Array<{ data: Array<{ steps: number; traceId: string; traceIds: string[] }> }>;
    };
    const bar9 = stepsOpt.series[0]?.data.find((d) => d.steps === 9);
    expect(bar9?.traceId).toBe(trace9);

    for (const handler of stepsRecord!.clickHandlers) {
      handler({ data: bar9, seriesName: "Задачи по числу шагов", dataIndex: 2 });
    }

    await waitFor(() => {
      expect(screen.getByTestId("operator-trace-drawer")).toBeInTheDocument();
      expect(screen.getByTestId("drawer-steps-count")).toHaveTextContent("9");
    });

    expect(getTraceDetail).toHaveBeenCalledWith(trace9);
    const stepRows = within(screen.getByTestId("drawer-steps-table")).getAllByRole("row");
    // 1 header row + 9 distinct turn rows
    expect(stepRows).toHaveLength(10);
    expect(screen.getByTestId("drawer-phoenix-link")).toHaveAttribute(
      "href",
      `http://127.0.0.1:6006/projects/stackhand/traces/${trace9}`,
    );

    // Unmounting disposes every ECharts instance cleanly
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

    // Clear filter and click each identical-duration task -> each opens its OWN exact trace_id
    fireEvent.change(screen.getByTestId("operator-table-search"), { target: { value: "" } });
    fireEvent.click(screen.getByTestId(`request-row-${traceAlpha}`));
    await waitFor(() => {
      expect(screen.getByTestId("operator-trace-drawer")).toHaveTextContent(traceAlpha);
      expect(screen.getByTestId("operator-trace-drawer")).toHaveTextContent("req-alpha");
    });

    fireEvent.click(screen.getByTestId("close-trace-drawer-btn"));
    fireEvent.click(screen.getByTestId(`request-row-${traceBeta}`));
    await waitFor(() => {
      expect(screen.getByTestId("operator-trace-drawer")).toHaveTextContent(traceBeta);
      expect(screen.getByTestId("operator-trace-drawer")).toHaveTextContent("req-beta");
    });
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

    // Opening drill-down while Phoenix is unreachable STILL displays local SQLite steps + explicit notice
    fireEvent.click(screen.getByTestId("request-row-22222222222222222222222222222222"));
    await waitFor(() => {
      expect(screen.getByTestId("drawer-phoenix-section")).toHaveTextContent("Phoenix недоступен");
      expect(screen.getByTestId("drawer-steps-table")).toBeInTheDocument();
    });
  });
});
