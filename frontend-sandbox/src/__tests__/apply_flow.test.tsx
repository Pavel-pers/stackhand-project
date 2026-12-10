import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import type { ApplyJobState } from "../api/types";
import {
  MockEventSource,
  buildStandFixture,
  installSandboxFetchMock,
  jsonResponse,
} from "./fixtures";

describe("S-P3-T07: Apply SSE progress, post-apply MSK summary + F5 reminder, partial failure & 409 draft preservation", () => {
  beforeEach(() => {
    MockEventSource.reset();
    vi.stubGlobal("EventSource", MockEventSource);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("test_apply_sse_progress_msk_summary_and_f5_reminder", async () => {
    const appliedM = buildStandFixture("M", "public");
    const mock = installSandboxFetchMock({
      onApply: (state) => {
        const started: ApplyJobState = {
          job_id: "job-sse-ok",
          stand_id: state.stand_id,
          connection_mode: state.connection_mode,
          dry_run: false,
          status: "running",
          started_at: "2026-12-10T11:30:00Z",
          finished_at: null,
          applied_vps_count: 0,
          total_vps_count: 4,
          authorized_count: 4,
          unauthorized_count: 0,
          steps: [],
          errors: [],
          summary_message: null,
        };
        return jsonResponse(started, 202);
      },
    });

    const user = userEvent.setup();
    render(<App />);
    await screen.findByTestId("server-tile-web-01");

    await user.click(screen.getByTestId("btn-apply-state"));

    // EventSource opened for /api/jobs/job-sse-ok/events
    expect(MockEventSource.instances).toHaveLength(1);
    const es = MockEventSource.instances[0]!;
    expect(es.url).toBe("/api/jobs/job-sse-ok/events");

    // Emit live SSE step events
    act(() => {
      es.emitStep({
        seq: 1,
        job_id: "job-sse-ok",
        step: "step0_quiesce",
        target: null,
        status: "completed",
        message: "Шаг 0 завершён",
        timestamp: "2026-12-10T11:30:01Z",
        progress_pct: 20,
      });
      es.emitStep({
        seq: 2,
        job_id: "job-sse-ok",
        step: "vps:web-01",
        target: "web-01",
        status: "completed",
        message: "VPS web-01 настроен",
        timestamp: "2026-12-10T11:30:05Z",
        progress_pct: 60,
      });
    });

    expect(screen.getByTestId("apply-host-status-web-01")).toHaveTextContent(
      "web-01: готово",
    );
    expect(screen.getByTestId("apply-step-log")).toHaveTextContent("VPS web-01 настроен");

    // Update mocked /api/state before emitting complete event
    mock.setStateSnapshot({
      applied_stand: "M",
      applied_at: "2026-12-10T11:35:00Z", // 14:35 MSK
      applied_state: appliedM,
      active_job: null,
    });

    act(() => {
      es.emitComplete({
        job_id: "job-sse-ok",
        stand_id: "M",
        connection_mode: "public",
        dry_run: false,
        status: "completed",
        started_at: "2026-12-10T11:30:00Z",
        finished_at: "2026-12-10T11:35:00Z",
        applied_vps_count: 4,
        total_vps_count: 4,
        authorized_count: 4,
        unauthorized_count: 0,
        steps: [],
        errors: [],
        summary_message: "Применено в 14:35 MSK · 4/4 VPS",
      });
    });

    const banner = await screen.findByTestId("post-apply-banner");
    expect(banner).toHaveTextContent("Применено в 14:35 MSK");
    expect(banner).toHaveTextContent("VPS: 4/4");
    expect(banner).toHaveTextContent("авторизовано: 4, неизвестно: 0");
    expect(screen.getByTestId("f5-reminder")).toHaveTextContent(
      "Если вкладка Stackhand уже открыта, обновите её (F5).",
    );
    const link = screen.getByTestId("post-apply-open-stackhand");
    expect(link).toHaveAttribute("href", "http://127.0.0.1:8000");
    expect(link).toHaveAttribute("target", "_blank");
  });

  it("test_partial_failure_and_409_conflict_preserve_draft", async () => {
    let applyAttempt = 0;
    installSandboxFetchMock({
      onApply: (state) => {
        applyAttempt += 1;
        // First click: 409 protected_install conflict
        if (applyAttempt === 1) {
          return jsonResponse(
            {
              code: "apply_conflict",
              message:
                "В Stackhand идёт защищённая фаза установки тулкита (protected_install); повторите позже.",
              issues: [],
            },
            409,
          );
        }
        // Second click: job starts and ends with partial VPS failure
        return jsonResponse(
          {
            job_id: "job-partial-fail",
            stand_id: state.stand_id,
            connection_mode: state.connection_mode,
            dry_run: false,
            status: "running",
            started_at: "2026-12-10T11:40:00Z",
            finished_at: null,
            applied_vps_count: 0,
            total_vps_count: 4,
            authorized_count: 4,
            unauthorized_count: 0,
            steps: [],
            errors: [],
            summary_message: null,
          } satisfies ApplyJobState,
          202,
        );
      },
    });

    const user = userEvent.setup();
    render(<App />);
    await screen.findByTestId("server-tile-web-01");

    // Edit web-01 short_desc in draft BEFORE applying
    await user.click(screen.getByTestId("configure-web-01"));
    const shortInput = screen.getByLabelText(/Краткое описание \(short_desc\)/i);
    await user.clear(shortInput);
    await user.type(shortInput, "Уникальная правка черновика web-01");
    await user.click(screen.getByTestId("drawer-done-btn"));
    expect(screen.getByTestId("modified-badge-web-01")).toBeInTheDocument();

    // 1. Trigger 409 protected_install -> exact error shown AND draft preserved!
    await user.click(screen.getByTestId("btn-apply-state"));
    const errBanner = await screen.findByTestId("apply-error-banner");
    expect(errBanner).toHaveTextContent("HTTP 409");
    expect(errBanner).toHaveTextContent(/protected_install/i);
    expect(screen.getByTestId("server-tile-web-01")).toHaveTextContent(
      "Уникальная правка черновика web-01",
    );
    expect(screen.getByTestId("modified-badge-web-01")).toBeInTheDocument();

    // 2. Trigger partial VPS failure via SSE complete -> error shown AND draft preserved!
    await user.click(screen.getByTestId("btn-apply-state"));
    const es = MockEventSource.instances[MockEventSource.instances.length - 1]!;

    act(() => {
      es.emitStep({
        seq: 1,
        job_id: "job-partial-fail",
        step: "vps:gw-01",
        target: "gw-01",
        status: "failed",
        message: "SSH timeout on gw-01",
        timestamp: "2026-12-10T11:40:10Z",
        progress_pct: 75,
      });
      es.emitComplete({
        job_id: "job-partial-fail",
        stand_id: "M",
        connection_mode: "public",
        dry_run: false,
        status: "failed",
        started_at: "2026-12-10T11:40:00Z",
        finished_at: "2026-12-10T11:40:12Z",
        applied_vps_count: 3,
        total_vps_count: 4,
        authorized_count: 4,
        unauthorized_count: 0,
        steps: [],
        errors: ["gw-01: SSH timeout on gw-01"],
        summary_message: "Применение стенда M завершено с ошибками: 3/4 VPS",
      });
    });

    const failBanner = await screen.findByTestId("apply-failed-banner");
    expect(failBanner).toHaveTextContent("Частичный сбой применения стенда M (3/4 VPS)");
    expect(screen.getByTestId("apply-job-errors")).toHaveTextContent(
      "gw-01: SSH timeout on gw-01",
    );
    // Draft edit MUST remain completely intact!
    expect(screen.getByTestId("server-tile-web-01")).toHaveTextContent(
      "Уникальная правка черновика web-01",
    );
    expect(screen.getByTestId("modified-badge-web-01")).toBeInTheDocument();
  });

  it("test_sse_error_falls_back_to_job_polling", async () => {
    installSandboxFetchMock({
      onApply: (state) =>
        jsonResponse(
          {
            job_id: "job-poll-fallback",
            stand_id: state.stand_id,
            connection_mode: state.connection_mode,
            dry_run: true,
            status: "running",
            started_at: "2026-12-10T11:50:00Z",
            finished_at: null,
            applied_vps_count: 0,
            total_vps_count: 4,
            authorized_count: 4,
            unauthorized_count: 0,
            steps: [],
            errors: [],
            summary_message: null,
          } satisfies ApplyJobState,
          202,
        ),
      onJob: () =>
        jsonResponse({
          job_id: "job-poll-fallback",
          stand_id: "M",
          connection_mode: "public",
          dry_run: true,
          status: "completed",
          started_at: "2026-12-10T11:50:00Z",
          finished_at: "2026-12-10T11:51:00Z",
          applied_vps_count: 4,
          total_vps_count: 4,
          authorized_count: 4,
          unauthorized_count: 0,
          steps: [
            {
              seq: 1,
              job_id: "job-poll-fallback",
              step: "done",
              target: null,
              status: "completed",
              message: "Завершено через polling fallback",
              timestamp: "2026-12-10T11:51:00Z",
              progress_pct: 100,
            },
          ],
          errors: [],
          summary_message: "Dry-run завершён",
        } satisfies ApplyJobState),
    });

    const user = userEvent.setup();
    render(<App />);
    await screen.findByTestId("server-tile-web-01");

    await user.click(screen.getByTestId("btn-apply-state"));
    const es = MockEventSource.instances[0]!;

    // Simulate premature EventSource disconnect -> polling fallback fetches /api/jobs/job-poll-fallback
    act(() => {
      es.emitError();
    });

    const banner = await screen.findByTestId("post-apply-banner");
    expect(banner).toHaveTextContent("Применено в 14:51 MSK");
    expect(screen.getByTestId("apply-progress-panel")).toHaveTextContent(
      "polling fallback",
    );
  });
});
