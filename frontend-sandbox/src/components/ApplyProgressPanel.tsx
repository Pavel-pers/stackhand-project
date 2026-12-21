import { useEffect, useState } from "react";
import type { ApplyJobState, ApplyStepEvent, ValidationIssue } from "../api/types";
import { STACKHAND_UI_URL, formatMskTime } from "../utils/sandbox";

export interface ApplyPanelError {
  status?: number;
  code: string;
  message: string;
  issues: ValidationIssue[];
}

export interface ApplyProgressPanelProps {
  job: ApplyJobState | null;
  steps: ApplyStepEvent[];
  error: ApplyPanelError | null;
  usingPollingFallback: boolean;
  stackhandUrl?: string | undefined;
  onDismiss: () => void;
}

const STEP_STATUS_LABELS: Record<ApplyStepEvent["status"], string> = {
  pending: "ожидание",
  running: "выполняется",
  completed: "готово",
  failed: "ошибка",
  skipped: "пропущено",
};

export function ApplyProgressPanel({
  job,
  steps,
  error,
  usingPollingFallback,
  stackhandUrl,
  onDismiss,
}: ApplyProgressPanelProps) {
  const [logExpanded, setLogExpanded] = useState<boolean>(
    job?.status !== "completed",
  );

  // CP-S2-F3: Auto-collapse completed-success job log into a 1-line toggle bar;
  // stay expanded automatically while queued/running or on failed/partial_failure.
  useEffect(() => {
    if (!job) {
      return;
    }
    if (job.status === "completed") {
      setLogExpanded(false);
    } else {
      setLogExpanded(true);
    }
  }, [job?.job_id, job?.status]);

  if (!job && !error) {
    return null;
  }

  const effectiveSteps = steps.length > 0 ? steps : (job?.steps ?? []);
  const latestProgress =
    job?.status === "completed" || job?.status === "failed"
      ? 100
      : (effectiveSteps[effectiveSteps.length - 1]?.progress_pct ?? 5);

  // Latest status per unique step key (clean N/N summary without double-counting running+completed)
  const latestByStep = new Map<string, ApplyStepEvent["status"]>();
  const hostStatuses = new Map<string, ApplyStepEvent["status"]>();
  for (const step of effectiveSteps) {
    latestByStep.set(step.step, step.status);
    if (step.target) {
      hostStatuses.set(step.target, step.status);
    } else if (step.step.startsWith("vps:")) {
      hostStatuses.set(step.step.slice(4), step.status);
    }
  }
  const uniqueTotalSteps =
    latestByStep.size > 0 ? latestByStep.size : (job?.total_vps_count ?? 0);
  const uniqueCompletedSteps =
    latestByStep.size > 0
      ? Array.from(latestByStep.values()).filter((s) => s === "completed").length
      : (job?.applied_vps_count ?? 0);

  const isRunning = job?.status === "running" || job?.status === "pending";
  const isCompleted = job?.status === "completed";
  const isFailed = job?.status === "failed";
  const isPartialFailure =
    isFailed &&
    job !== null &&
    job.total_vps_count > 0 &&
    job.applied_vps_count > 0 &&
    job.applied_vps_count < job.total_vps_count;

  const appliedTimeMsk = formatMskTime(job?.finished_at ?? job?.started_at ?? null);
  const stackhandHref = stackhandUrl || STACKHAND_UI_URL;

  return (
    <section
      className="sb-apply-panel"
      aria-live="polite"
      data-testid="apply-progress-panel"
    >
      {/* API Error (403/409/422/network) */}
      {error && (
        <div
          className="sb-apply-alert sb-apply-alert--error"
          role="alert"
          data-testid="apply-error-banner"
        >
          <div className="sb-apply-alert__head">
            <div>
              <h3 className="sb-apply-alert__title">
                Не удалось запустить применение
                {error.status ? ` (HTTP ${error.status})` : ""}
              </h3>
              <p className="sb-apply-alert__msg">{error.message}</p>
            </div>
            <button
              type="button"
              className="sb-btn sb-btn--ghost sb-btn--xs"
              onClick={onDismiss}
              aria-label="Скрыть сообщение об ошибке"
            >
              Скрыть
            </button>
          </div>

          {error.issues.length > 0 && (
            <ul className="sb-issue-list" data-testid="apply-error-issues">
              {error.issues.map((issue, idx) => (
                <li key={`${issue.path}-${idx}`}>
                  <code>{issue.path}</code>: {issue.message}
                </li>
              ))}
            </ul>
          )}

          <p className="sb-apply-alert__preserve">
            Черновик сохранён без изменений — исправьте причину и повторите
            применение.
          </p>
        </div>
      )}

      {/* Completed Banner */}
      {isCompleted && job && (
        <div
          className="sb-apply-alert sb-apply-alert--success"
          role="status"
          data-testid="post-apply-banner"
        >
          <div className="sb-apply-alert__head">
            <div>
              <h3 className="sb-apply-alert__title">
                Применено в {appliedTimeMsk} · Стенд {job.stand_id}
                {job.dry_run ? " (dry-run)" : ""}
              </h3>
              <p className="sb-apply-alert__msg">
                VPS: {job.applied_vps_count}/{job.total_vps_count} ·
                авторизовано: {job.authorized_count}, неизвестно:{" "}
                {job.unauthorized_count}
              </p>
              {job.summary_message && (
                <p className="sb-apply-alert__detail">{job.summary_message}</p>
              )}
              <p className="sb-apply-alert__f5" data-testid="f5-reminder">
                Если вкладка Stackhand уже открыта, обновите её (F5).
              </p>
            </div>
            <div className="sb-apply-alert__actions">
              <a
                href={stackhandHref}
                target="_blank"
                rel="noopener noreferrer"
                className="sb-btn sb-btn--primary sb-btn--sm"
                data-testid="post-apply-open-stackhand"
              >
                Открыть Stackhand (:8000) ↗
              </a>
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={onDismiss}
              >
                Скрыть
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Failed / Partial Failure Job Banner */}
      {isFailed && job && (
        <div
          className="sb-apply-alert sb-apply-alert--error"
          role="alert"
          data-testid="apply-failed-banner"
        >
          <div className="sb-apply-alert__head">
            <div>
              <h3 className="sb-apply-alert__title">
                {isPartialFailure
                  ? `Частичный сбой применения стенда ${job.stand_id} (${job.applied_vps_count}/${job.total_vps_count} VPS)`
                  : `Ошибка применения стенда ${job.stand_id}`}
              </h3>
              {job.summary_message && (
                <p className="sb-apply-alert__msg">{job.summary_message}</p>
              )}
            </div>
            <button
              type="button"
              className="sb-btn sb-btn--ghost sb-btn--xs"
              onClick={onDismiss}
            >
              Скрыть
            </button>
          </div>

          {job.errors.length > 0 && (
            <ul className="sb-issue-list" data-testid="apply-job-errors">
              {job.errors.map((errText, idx) => (
                <li key={idx}>{errText}</li>
              ))}
            </ul>
          )}

          <p className="sb-apply-alert__preserve">
            Черновик сохранён без изменений — вы можете исправить конфигурацию и
            повторить применение.
          </p>
        </div>
      )}

      {/* Live progress + Collapsible completed step log */}
      {job && (
        <div
          className={`sb-progress-card ${
            isCompleted && !logExpanded ? "sb-progress-card--collapsed" : ""
          }`}
          data-testid="apply-progress-card"
        >
          {isCompleted ? (
            <button
              type="button"
              className="sb-progress-toggle"
              aria-expanded={logExpanded}
              onClick={() => setLogExpanded((prev) => !prev)}
              data-testid="toggle-job-log"
            >
              <span className="sb-progress-toggle__left">
                <span className="sb-progress-toggle__label">
                  Журнал выполнения · готово {uniqueCompletedSteps}/
                  {uniqueTotalSteps}
                </span>
                {usingPollingFallback && (
                  <span className="sb-pill sb-pill--sm sb-pill--neutral">
                    polling fallback
                  </span>
                )}
              </span>
              <span className="sb-progress-toggle__action">
                {logExpanded
                  ? "Скрыть подробности ▴"
                  : "Показать подробности ▾"}
              </span>
            </button>
          ) : (
            <div className="sb-progress-card__top">
              <div className="sb-progress-card__meta">
                <span className="sb-progress-card__title">
                  {isRunning
                    ? `Применение стенда ${job.stand_id}…`
                    : `Журнал задачи ${job.job_id}`}
                </span>
                {usingPollingFallback && (
                  <span className="sb-pill sb-pill--sm sb-pill--neutral">
                    polling fallback
                  </span>
                )}
              </div>
              <span className="sb-progress-card__pct">{latestProgress}%</span>
            </div>
          )}

          {(!isCompleted || logExpanded) && (
            <>
              <div
                className="sb-progress-bar"
                role="progressbar"
                aria-valuenow={latestProgress}
                aria-valuemin={0}
                aria-valuemax={100}
              >
                <div
                  className={`sb-progress-bar__fill ${
                    isFailed
                      ? "sb-progress-bar__fill--failed"
                      : isCompleted
                        ? "sb-progress-bar__fill--done"
                        : ""
                  }`}
                  style={{ width: `${latestProgress}%` }}
                />
              </div>

              {hostStatuses.size > 0 && (
                <div
                  className="sb-host-status-strip"
                  data-testid="apply-host-statuses"
                >
                  {Array.from(hostStatuses.entries()).map(([host, status]) => (
                    <span
                      key={host}
                      className={`sb-host-badge sb-host-badge--${status}`}
                      data-testid={`apply-host-status-${host}`}
                    >
                      {host}: {STEP_STATUS_LABELS[status]}
                    </span>
                  ))}
                </div>
              )}

              {effectiveSteps.length > 0 && (
                <ol className="sb-step-log" data-testid="apply-step-log">
                  {effectiveSteps.map((ev) => (
                    <li
                      key={`${ev.seq}-${ev.step}`}
                      className={`sb-step-row sb-step-row--${ev.status}`}
                    >
                      <span className="sb-step-row__badge">
                        {STEP_STATUS_LABELS[ev.status]}
                      </span>
                      <code className="sb-step-row__step">{ev.step}</code>
                      <span className="sb-step-row__msg">{ev.message}</span>
                    </li>
                  ))}
                </ol>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
}
