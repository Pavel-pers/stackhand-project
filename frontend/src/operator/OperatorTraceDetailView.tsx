import React, { useEffect, useMemo, useRef, useState } from "react";

import { fmtUtcShort } from "./formatters";
import { isSafeExternalHttpUrl } from "./routing";
import { CopyButton } from "./trace/CopyButton";
import { TraceKpiGrid } from "./trace/TraceKpiGrid";
import { TraceStepsTable } from "./trace/TraceStepsTable";
import { TraceTaskDigestCard } from "./trace/TraceTaskDigestCard";
import { deriveEffectiveTaskDigest } from "./traceHelpers";
import type { OperatorPhoenixTraceStatus, OperatorTraceDetailResponse } from "./types";

export interface OperatorTraceDetailViewProps {
  traceId: string;
  traceDetail: OperatorTraceDetailResponse | null;
  loading: boolean;
  error: string | null;
  gpuHourlyRateUsd: number | null;
  onBack: () => void;
  onRefresh: () => void;
}

function isDegradedPhoenixStatus(status: OperatorPhoenixTraceStatus): boolean {
  return status === "unreachable" || status === "http_error" || status === "missing_in_phoenix";
}

function phoenixTraceStatusBadge(status: OperatorPhoenixTraceStatus): {
  label: string;
  className: string;
} {
  switch (status) {
    case "disabled_client":
      return {
        label: "Локально (SQLite) · Phoenix отключён",
        className: "op-pill op-pill-phoenix-neutral",
      };
    case "unconfigured":
      return {
        label: "Локально (SQLite) · Phoenix не настроен",
        className: "op-pill op-pill-phoenix-neutral",
      };
    case "unreachable":
      return {
        label: "Phoenix недоступен",
        className: "op-pill op-pill-phoenix-warn",
      };
    case "http_error":
      return {
        label: "Ошибка HTTP Phoenix",
        className: "op-pill op-pill-phoenix-warn",
      };
    case "missing_in_phoenix":
      return {
        label: "Не найден в Phoenix",
        className: "op-pill op-pill-phoenix-warn",
      };
    case "verified":
      return {
        label: "Phoenix: ссылка недоступна",
        className: "op-pill op-pill-phoenix-neutral",
      };
  }
}

function phoenixDegradedDescription(
  status: OperatorPhoenixTraceStatus,
  errorReason: string | null,
): string | null {
  switch (status) {
    case "unreachable":
      return `Arize Phoenix недоступен (${errorReason ?? "unreachable"}) — показаны локальные шаги из SQLite.`;
    case "http_error":
      return `Ошибка HTTP при обращении к Arize Phoenix (${errorReason ?? "http_error"}) — показаны локальные шаги из SQLite.`;
    case "missing_in_phoenix":
      return "Трейс не найден в Arize Phoenix — показаны локальные шаги из SQLite.";
    default:
      return null;
  }
}

export function OperatorTraceDetailView({
  traceId,
  traceDetail,
  loading,
  error,
  gpuHourlyRateUsd,
  onBack,
  onRefresh,
}: OperatorTraceDetailViewProps): React.ReactElement {
  const [digestExpanded, setDigestExpanded] = useState<boolean>(true);
  const digestAutoInitTraceRef = useRef<string | null>(null);

  // Reset digest auto-init ref when navigating to another trace
  useEffect(() => {
    digestAutoInitTraceRef.current = null;
  }, [traceId]);

  const allSteps = useMemo(() => traceDetail?.steps ?? [], [traceDetail]);

  const effectiveDigest = useMemo(
    () => (traceDetail ? deriveEffectiveTaskDigest(traceDetail, gpuHourlyRateUsd) : null),
    [gpuHourlyRateUsd, traceDetail],
  );

  const hasDigestContent = Boolean(
    effectiveDigest &&
      (effectiveDigest.user_prompts.length > 0 ||
        effectiveDigest.questions_asked.length > 0 ||
        effectiveDigest.cards_shown.length > 0 ||
        effectiveDigest.final_reply !== null),
  );

  // Auto-expand Task Digest card whenever loaded trace has prompt/question/card/reply
  useEffect(() => {
    if (traceDetail && digestAutoInitTraceRef.current !== traceDetail.trace_id) {
      digestAutoInitTraceRef.current = traceDetail.trace_id;
      setDigestExpanded(hasDigestContent);
    }
  }, [hasDigestContent, traceDetail]);

  const hasValidTracePhoenixUrl = Boolean(
    traceDetail && isSafeExternalHttpUrl(traceDetail.phoenix_url),
  );
  const phxStatusBadge = traceDetail ? phoenixTraceStatusBadge(traceDetail.phoenix_status) : null;
  const phxDegradedText = traceDetail
    ? phoenixDegradedDescription(traceDetail.phoenix_status, traceDetail.phoenix_error_reason)
    : null;
  const showGapsAlert = Boolean(
    traceDetail &&
      (traceDetail.gaps.length > 0 ||
        traceDetail.incomplete_reasons.length > 0 ||
        isDegradedPhoenixStatus(traceDetail.phoenix_status)),
  );

  const effectiveGpuRate = useMemo(() => {
    if (gpuHourlyRateUsd !== null && Number.isFinite(gpuHourlyRateUsd) && gpuHourlyRateUsd > 0) {
      return gpuHourlyRateUsd;
    }
    if (
      effectiveDigest &&
      effectiveDigest.total_gpu_seconds !== null &&
      effectiveDigest.total_gpu_seconds > 0 &&
      effectiveDigest.total_gpu_cost_usd !== null &&
      Number.isFinite(effectiveDigest.total_gpu_cost_usd)
    ) {
      return (effectiveDigest.total_gpu_cost_usd * 3600) / effectiveDigest.total_gpu_seconds;
    }
    return null;
  }, [effectiveDigest, gpuHourlyRateUsd]);

  const displayTraceId = traceDetail?.trace_id ?? traceId;

  return (
    <div className="op-container op-container-trace" data-testid="operator-trace-page">
      {/* Top Navigation & Trace Header */}
      <header className="op-trace-header">
        <div className="op-trace-topbar">
          <div className="op-trace-nav-group">
            <button
              type="button"
              className="sh-btn sh-secondary op-back-btn"
              data-testid="trace-back-btn"
              onClick={onBack}
            >
              ← Назад к сводке
            </button>
            <div className="op-trace-heading">
              <div className="op-trace-breadcrumb">
                <span>Панель оператора</span>
                <span aria-hidden="true">/</span>
                <span>Трейс задачи</span>
              </div>
              <div className="op-title-row">
                <h1 className="op-title">Инспектор трейса</h1>
                <span className="op-pill op-pill-readonly" data-testid="operator-readonly-badge">
                  Только чтение
                </span>
                {traceDetail?.env && (
                  <span
                    className={`op-pill ${
                      traceDetail.env === "eval" ? "op-pill-env-eval" : "op-pill-env-client"
                    }`}
                    data-testid="trace-env-pill"
                  >
                    Среда: {traceDetail.env}
                  </span>
                )}
              </div>
            </div>
          </div>

          <div className="op-trace-actions" data-testid="trace-phoenix-section">
            {traceDetail && hasValidTracePhoenixUrl && traceDetail.phoenix_url && (
              <a
                className="sh-btn sh-primary op-phoenix-btn"
                href={traceDetail.phoenix_url}
                target="_blank"
                rel="noopener noreferrer"
                data-testid="trace-phoenix-link"
              >
                Открыть в Arize Phoenix ↗
              </a>
            )}
            {traceDetail && !hasValidTracePhoenixUrl && phxStatusBadge && (
              <span className={phxStatusBadge.className} data-testid="trace-phoenix-status-badge">
                {phxStatusBadge.label}
              </span>
            )}
            <button
              type="button"
              className="sh-btn sh-secondary"
              data-testid="trace-refresh-btn"
              disabled={loading}
              onClick={onRefresh}
            >
              {loading ? "Обновление..." : "Обновить"}
            </button>
          </div>
        </div>

        <div className="op-trace-id-bar">
          <span className="op-trace-id-label">trace_id</span>
          <code className="op-trace-id-value op-mono" data-testid="trace-detail-id">
            {displayTraceId}
          </code>
          <CopyButton
            text={displayTraceId}
            label="Копировать"
            testId="trace-copy-id-btn"
            compact
          />
          {traceDetail && (
            <span className="op-trace-snapshot-meta">
              Срез: {fmtUtcShort(traceDetail.captured_at_utc)} ·{" "}
              <span className="op-mono">{traceDetail.snapshot_id}</span>
            </span>
          )}
        </div>
      </header>

      {/* Loading & Error states */}
      {loading && !traceDetail && (
        <div className="op-panel">
          <div className="op-empty">Загрузка шагов трейса из SQLite...</div>
        </div>
      )}

      {error && (
        <div className="op-banner op-banner-error" role="alert" data-testid="trace-error-banner">
          <strong>Ошибка загрузки трейса:</strong> {error}
        </div>
      )}

      {traceDetail && effectiveDigest && (
        <>
          {/* KPI Summary Strip (always reflects full trace, invariant under quick filters) */}
          <TraceKpiGrid
            traceDetail={traceDetail}
            effectiveDigest={effectiveDigest}
            totalEventsCount={allSteps.length}
          />

          {/* Collapsible Task Digest Summary Card: «Суть задачи: Вход → Ответ / Карточка» */}
          <TraceTaskDigestCard
            effectiveDigest={effectiveDigest}
            hasDigestContent={hasDigestContent}
            expanded={digestExpanded}
            onToggleExpanded={() => setDigestExpanded((prev) => !prev)}
          />

          {/* Explicit Data Gaps & Degraded Phoenix Alert Box */}
          {showGapsAlert && (
            <section
              className="op-banner op-banner-gaps"
              role="status"
              data-testid="trace-gaps-alert"
            >
              <strong>
                Диагностические предупреждения и пробелы данных
                {traceDetail.gaps.length > 0 ? ` (${traceDetail.gaps.length})` : ""}:
              </strong>
              <ul className="op-gaps-list">
                {phxDegradedText && (
                  <li data-testid="trace-phoenix-degraded-notice">
                    <span className="op-mono">phoenix_{traceDetail.phoenix_status}</span>:{" "}
                    {phxDegradedText}
                  </li>
                )}
                {traceDetail.gaps.map((g, i) => (
                  <li key={`${g.code}-${g.event_id ?? g.model_call_id ?? i}`}>
                    <span className="op-mono">{g.code}</span>: {g.reason}
                    {g.count > 1 ? ` (×${g.count})` : ""}
                  </li>
                ))}
                {traceDetail.incomplete_reasons.length > 0 && (
                  <li>
                    <span className="op-mono">incomplete_reasons</span>:{" "}
                    {traceDetail.incomplete_reasons.join(", ")}
                  </li>
                )}
              </ul>
            </section>
          )}

          {/* Full-Width Step Chronology Panel (Legend -> Tester Filter Toolbar -> 12-Col Expandable Table) */}
          <TraceStepsTable
            traceId={traceId}
            steps={allSteps}
            effectiveGpuRate={effectiveGpuRate}
          />
        </>
      )}
    </div>
  );
}
