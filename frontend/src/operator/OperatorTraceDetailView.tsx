import React, { useEffect, useMemo, useState } from "react";

import { OutcomeEnumPill, TraceEnumLegend } from "./EnumBadges";
import { classifyEventFamily, isKeyTraceEventKind } from "./enums";
import {
  fmtMsCompact,
  fmtNum,
  fmtSecondsFromMs,
  fmtUsd,
  fmtUtcShort,
  fmtUtcTimeMs,
  shortenEventId,
} from "./formatters";
import { isSafeExternalHttpUrl } from "./routing";
import type {
  OperatorPhoenixTraceStatus,
  OperatorTraceDetailResponse,
  OperatorTraceStep,
} from "./types";

export interface OperatorTraceDetailViewProps {
  traceId: string;
  traceDetail: OperatorTraceDetailResponse | null;
  loading: boolean;
  error: string | null;
  gpuHourlyRateUsd: number | null;
  onBack: () => void;
  onRefresh: () => void;
}

type TraceEventMode = "all" | "key";

interface TraceDiagnosticsSummary {
  errorCount: number;
  interruptedCount: number;
  rejectedCount: number;
  escalationCount: number;
  formatFailCount: number;
  fixtureCount: number;
}

function summarizeStepDiagnostics(steps: OperatorTraceStep[]): TraceDiagnosticsSummary {
  let errorCount = 0;
  let interruptedCount = 0;
  let rejectedCount = 0;
  let escalationCount = 0;
  let formatFailCount = 0;
  let fixtureCount = 0;

  for (const st of steps) {
    const isErr =
      st.error_code !== null ||
      st.outcome === "error" ||
      st.outcome === "failed" ||
      st.outcome === "internal_error" ||
      st.status === "error" ||
      st.status === "failed" ||
      (st.http_status !== null && st.http_status >= 400);
    if (isErr) {
      errorCount += 1;
    }
    if (st.outcome === "interrupted" || st.status === "interrupted" || st.status === "cancelled") {
      interruptedCount += 1;
    }
    if (st.outcome === "rejected" || st.outcome === "denied" || st.reject_reason !== null) {
      rejectedCount += 1;
    }
    if (st.escalation_kind !== null) {
      escalationCount += 1;
    }
    if (st.format_valid === false) {
      formatFailCount += 1;
    }
    if (st.is_fixture) {
      fixtureCount += 1;
    }
  }

  return {
    errorCount,
    interruptedCount,
    rejectedCount,
    escalationCount,
    formatFailCount,
    fixtureCount,
  };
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

function renderStepDetails(st: OperatorTraceStep): React.ReactElement {
  const primaryParts: React.ReactNode[] = [];

  if (st.tool_name) {
    primaryParts.push(
      <span key="tool" className="op-step-detail-main">
        <strong className="op-mono">{st.tool_name}</strong>
        {st.tool_class && <span className="op-step-pill op-step-pill-neutral">{st.tool_class}</span>}
      </span>,
    );
  } else if (st.model_call_id) {
    primaryParts.push(
      <span key="mc" className="op-step-detail-main op-mono">
        {st.model_call_id}
        {st.attempt_no !== null ? ` #${st.attempt_no}` : ""}
      </span>,
    );
  } else if (st.add_step) {
    primaryParts.push(
      <span key="add" className="op-step-detail-main">
        add: <span className="op-mono">{st.add_step}</span>
      </span>,
    );
  }

  const extraFragments: string[] = [];
  if (st.turn_id) {
    extraFragments.push(`ход ${st.turn_id}`);
  }
  if (st.ssh_outcome) {
    extraFragments.push(`ssh=${st.ssh_outcome}`);
  }
  if (st.escalation_kind) {
    extraFragments.push(`эск: ${st.escalation_kind}`);
  }
  if (st.reject_reason) {
    extraFragments.push(`причина: ${st.reject_reason}`);
  }
  if (st.executed === false) {
    extraFragments.push("не выполнено");
  }

  return (
    <div className="op-step-details-cell">
      {primaryParts.length > 0 && <div className="op-step-detail-row">{primaryParts}</div>}
      {extraFragments.length > 0 && (
        <div className="op-step-detail-sub">{extraFragments.join(" · ")}</div>
      )}
      <div className="op-step-detail-meta">
        <span className="op-event-id-tag op-mono" title={st.event_id}>
          {shortenEventId(st.event_id)}
        </span>
        {st.is_fixture && <span className="op-fixture-tag">fixture</span>}
      </div>
    </div>
  );
}

function renderStepOutcome(st: OperatorTraceStep): React.ReactElement {
  const primary = st.outcome ?? st.status ?? st.close_reason;
  const hasHttp = st.http_status !== null;
  const hasErr = st.error_code !== null;

  if (!primary && !hasHttp && !hasErr) {
    return <span className="op-muted-dash">—</span>;
  }

  return (
    <div className="op-step-stack">
      {primary && <OutcomeEnumPill value={primary} compact />}
      {hasHttp && (
        <span
          className={
            (st.http_status ?? 0) >= 400
              ? "op-step-pill op-step-pill-fail op-mono"
              : "op-step-pill op-step-pill-neutral op-mono"
          }
        >
          HTTP {st.http_status}
        </span>
      )}
      {hasErr && (
        <span className="op-step-pill op-step-pill-fail op-mono">
          {st.error_code}
          {st.error_subcode ? `/${st.error_subcode}` : ""}
        </span>
      )}
    </div>
  );
}

function renderStepFormat(st: OperatorTraceStep): React.ReactElement {
  if (st.format_valid === null && st.fmt_json === null && st.fmt_schema === null) {
    return <span className="op-muted-dash">—</span>;
  }

  return (
    <div className="op-step-stack">
      {st.format_valid !== null && (
        <span
          className={
            st.format_valid
              ? "op-step-pill op-step-pill-ok"
              : "op-step-pill op-step-pill-fail"
          }
          title={`format_valid=${String(st.format_valid)}`}
        >
          {st.format_valid ? "OK" : "FAIL"}
        </span>
      )}
      {st.fmt_json !== null && (
        <span
          className={
            st.fmt_json
              ? "op-step-pill op-step-pill-ok"
              : "op-step-pill op-step-pill-fail"
          }
          title={`fmt_json=${String(st.fmt_json)}`}
        >
          {st.fmt_json ? "JSON✓" : "JSON✗"}
        </span>
      )}
      {st.fmt_schema !== null && (
        <span
          className={
            st.fmt_schema
              ? "op-step-pill op-step-pill-ok"
              : "op-step-pill op-step-pill-fail"
          }
          title={`fmt_schema=${String(st.fmt_schema)}`}
        >
          {st.fmt_schema ? "SCH✓" : "SCH✗"}
        </span>
      )}
    </div>
  );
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
  // Display-only quick filters (default "all" so nothing is unexpectedly hidden on initial open!)
  const [eventMode, setEventMode] = useState<TraceEventMode>("all");
  const [roleFilter, setRoleFilter] = useState<string>("all");

  // Reset display-only quick filters when navigating to another trace
  useEffect(() => {
    setEventMode("all");
    setRoleFilter("all");
  }, [traceId]);

  const allSteps = useMemo(() => traceDetail?.steps ?? [], [traceDetail]);

  const diagnostics = useMemo(() => summarizeStepDiagnostics(allSteps), [allSteps]);

  const keyStepsCount = useMemo(
    () => allSteps.filter((st) => isKeyTraceEventKind(st.kind)).length,
    [allSteps],
  );

  const distinctRoles = useMemo(() => {
    const counts = new Map<string, number>();
    for (const st of allSteps) {
      if (st.role) {
        counts.set(st.role, (counts.get(st.role) ?? 0) + 1);
      }
    }
    return Array.from(counts.entries()).sort((a, b) => a[0].localeCompare(b[0]));
  }, [allSteps]);

  const displayedSteps = useMemo(() => {
    return allSteps.filter((st) => {
      if (eventMode === "key" && !isKeyTraceEventKind(st.kind)) {
        return false;
      }
      if (roleFilter !== "all" && st.role !== roleFilter) {
        return false;
      }
      return true;
    });
  }, [allSteps, eventMode, roleFilter]);

  const isFiltered = eventMode !== "all" || roleFilter !== "all";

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

  const hasIssues =
    diagnostics.errorCount > 0 ||
    diagnostics.interruptedCount > 0 ||
    diagnostics.rejectedCount > 0 ||
    diagnostics.formatFailCount > 0;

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
                <h1 className="op-title">Детализация трейса</h1>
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
                Открыть трейс в Phoenix ↗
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
            {traceDetail?.trace_id ?? traceId}
          </code>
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

      {traceDetail && (
        <>
          {/* KPI Summary Strip (always reflects full trace, invariant under quick filters) */}
          <section
            className="op-trace-kpi-grid"
            aria-label="Сводка трейса"
            data-testid="trace-kpi-grid"
          >
            <article className="op-trace-kpi-card">
              <span className="op-detail-k">Путь</span>
              <span className="op-trace-kpi-value">{traceDetail.path ?? "н/д"}</span>
              <span className="op-trace-kpi-sub">
                {traceDetail.scope_kind ? `область: ${traceDetail.scope_kind}` : "—"}
              </span>
            </article>

            <article className="op-trace-kpi-card">
              <span className="op-detail-k">Исход</span>
              <span className="op-trace-kpi-value">
                {traceDetail.outcome ?? traceDetail.close_reason ?? "in_progress"}
              </span>
              <span className="op-trace-kpi-sub">
                {traceDetail.close_reason && traceDetail.close_reason !== traceDetail.outcome
                  ? `закрытие: ${traceDetail.close_reason}`
                  : traceDetail.complete
                    ? "завершён"
                    : "не завершён"}
              </span>
            </article>

            <article className="op-trace-kpi-card">
              <span className="op-detail-k">Длительность</span>
              <span className="op-trace-kpi-value">
                {fmtSecondsFromMs(traceDetail.duration_ms)}
              </span>
              <span className="op-trace-kpi-sub">
                {traceDetail.duration_ms !== null
                  ? `${Math.round(traceDetail.duration_ms)} мс`
                  : traceDetail.duration_reason ?? "нет замера"}
              </span>
            </article>

            <article className="op-trace-kpi-card">
              <span className="op-detail-k">Ожидание</span>
              <span className="op-trace-kpi-value">{fmtSecondsFromMs(traceDetail.wait_ms)}</span>
              <span className="op-trace-kpi-sub">
                {traceDetail.wait_reason ??
                  (traceDetail.wait_ms !== null ? `${Math.round(traceDetail.wait_ms)} мс` : "—")}
              </span>
            </article>

            <article className="op-trace-kpi-card">
              <span className="op-detail-k">Шаги</span>
              <span className="op-trace-kpi-value" data-testid="trace-steps-count">
                {traceDetail.steps_count}
              </span>
              <span className="op-trace-kpi-sub" data-testid="trace-total-events-count">
                событий в журнале: {allSteps.length}
              </span>
            </article>

            <article className="op-trace-kpi-card">
              <div className="op-card-head">
                <span className="op-detail-k">Полнота</span>
                <span className={traceDetail.incomplete ? "op-badge-fail" : "op-badge-ok"}>
                  {traceDetail.incomplete ? "Неполный" : "Полный"}
                </span>
              </div>
              <span className="op-trace-kpi-value">пробелов: {traceDetail.gaps.length}</span>
              <span className="op-trace-kpi-sub">
                корреляция: {traceDetail.correlation_status}
              </span>
            </article>

            <article className="op-trace-kpi-card">
              <span className="op-detail-k">Режим трассы</span>
              <span className="op-trace-kpi-value op-mono">{traceDetail.trace_mode ?? "н/д"}</span>
              <span className="op-trace-kpi-sub">среда: {traceDetail.env ?? "н/д"}</span>
            </article>

            <article className="op-trace-kpi-card">
              <span className="op-detail-k">Запрос / Сессия</span>
              <span
                className="op-trace-kpi-mono-pair op-mono"
                title={traceDetail.request_id ?? undefined}
              >
                req: {traceDetail.request_id ?? "н/д"}
              </span>
              <span
                className="op-trace-kpi-sub op-mono"
                title={traceDetail.session_id ?? undefined}
              >
                sess: {traceDetail.session_id ?? "н/д"}
              </span>
            </article>

            <article className="op-trace-kpi-card" data-testid="trace-kpi-errors">
              <div className="op-card-head">
                <span className="op-detail-k">Ошибки / Прерывания</span>
                <span className={hasIssues ? "op-badge-fail" : "op-badge-ok"}>
                  {hasIssues ? "Есть сбои" : "Чисто"}
                </span>
              </div>
              <span className="op-trace-kpi-value">
                {diagnostics.errorCount} ош. · {diagnostics.interruptedCount} прерв.
              </span>
              <span className="op-trace-kpi-sub">
                откл.: {diagnostics.rejectedCount} · эск.: {diagnostics.escalationCount}
                {diagnostics.formatFailCount > 0 ? ` · fmt fail: ${diagnostics.formatFailCount}` : ""}
              </span>
            </article>
          </section>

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

          {/* Full-Width Step Chronology Panel (Legend -> Quick-Filter Bar -> Grouped 12-Col Table) */}
          <section className="op-panel op-steps-panel" aria-label="Хронология шагов трейса">
            <div className="op-panel-head">
              <div>
                <h2 className="op-panel-title">
                  Хронология шагов ({displayedSteps.length} из {allSteps.length})
                </h2>
                <span className="op-panel-note">
                  Локальные события SQLite в строгом порядке seq · клавиша Esc возвращает к сводке
                </span>
              </div>
              {diagnostics.fixtureCount > 0 && (
                <span className="op-fixture-tag">
                  fixture событий: {diagnostics.fixtureCount}
                </span>
              )}
            </div>

            {/* Visible Structured 3-Column Enum Legend ABOVE the Chronology Table */}
            <TraceEnumLegend />

            {/* Compact Quick-Filter Bar directly between Enum Legend and Chronology Table */}
            <div
              className="op-trace-quickbar"
              role="toolbar"
              aria-label="Фильтры хронологии шагов"
              data-testid="trace-quick-filter-bar"
            >
              <div className="op-segmented" data-testid="trace-event-mode-toggle">
                <button
                  type="button"
                  className={`op-seg-btn${eventMode === "all" ? " is-active" : ""}`}
                  aria-pressed={eventMode === "all"}
                  data-testid="trace-filter-all"
                  onClick={() => setEventMode("all")}
                >
                  Все события ({allSteps.length})
                </button>
                <button
                  type="button"
                  className={`op-seg-btn${eventMode === "key" ? " is-active" : ""}`}
                  aria-pressed={eventMode === "key"}
                  data-testid="trace-filter-key"
                  onClick={() => setEventMode("key")}
                >
                  Ключевые шаги ({keyStepsCount})
                </button>
              </div>

              <div className="op-trace-quickbar-right">
                <label className="op-quick-role-label">
                  <span>Роль:</span>
                  <select
                    className="op-select op-select-compact"
                    aria-label="Фильтр по роли"
                    data-testid="trace-role-filter"
                    value={roleFilter}
                    onChange={(e) => setRoleFilter(e.target.value)}
                  >
                    <option value="all">Все роли</option>
                    {distinctRoles.map(([role, count]) => (
                      <option key={role} value={role}>
                        {role} ({count})
                      </option>
                    ))}
                  </select>
                </label>

                {isFiltered && (
                  <button
                    type="button"
                    className="op-preset-btn"
                    data-testid="trace-filter-reset"
                    onClick={() => {
                      setEventMode("all");
                      setRoleFilter("all");
                    }}
                  >
                    Сбросить
                  </button>
                )}
              </div>
            </div>

            {allSteps.length === 0 ? (
              <div className="op-empty">Для этого трейса не найдено событий в SQLite.</div>
            ) : displayedSteps.length === 0 ? (
              <div className="op-empty" data-testid="trace-steps-filtered-empty">
                Нет событий, подходящих под выбранный фильтр ({eventMode === "key" ? "Ключевые шаги" : "Все события"}
                {roleFilter !== "all" ? `, роль: ${roleFilter}` : ""}).
              </div>
            ) : (
              <div className="op-steps-table-wrap">
                <table className="op-steps-table" data-testid="trace-steps-table">
                  <colgroup>
                    <col className="op-col-seq" />
                    <col className="op-col-time" />
                    <col className="op-col-role" />
                    <col className="op-col-kind" />
                    <col className="op-col-details" />
                    <col className="op-col-outcome" />
                    <col className="op-col-dur" />
                    <col className="op-col-ttft" />
                    <col className="op-col-tokens" />
                    <col className="op-col-gpu" />
                    <col className="op-col-format" />
                    <col className="op-col-phoenix" />
                  </colgroup>
                  <thead>
                    <tr className="op-thead-groups">
                      <th colSpan={2} className="op-group-head op-group-end">
                        Хронология
                      </th>
                      <th colSpan={3} className="op-group-head op-group-end">
                        Шаг
                      </th>
                      <th colSpan={1} className="op-group-head op-group-end">
                        Результат
                      </th>
                      <th colSpan={5} className="op-group-head op-group-end">
                        Метрики
                      </th>
                      <th colSpan={1} className="op-group-head">
                        Трасса
                      </th>
                    </tr>
                    <tr className="op-thead-cols">
                      <th>#</th>
                      <th className="op-group-end">Время</th>
                      <th>Роль</th>
                      <th>Событие</th>
                      <th className="op-group-end">Инструмент / детали</th>
                      <th className="op-group-end">Исход</th>
                      <th>Длит.</th>
                      <th>TTFT</th>
                      <th>Токены</th>
                      <th>GPU</th>
                      <th className="op-group-end">Формат</th>
                      <th>Phoenix</th>
                    </tr>
                  </thead>
                  <tbody>
                    {displayedSteps.map((st) => {
                      const stepCostUsd =
                        st.gpu_seconds !== null &&
                        gpuHourlyRateUsd !== null &&
                        Number.isFinite(gpuHourlyRateUsd) &&
                        gpuHourlyRateUsd > 0
                          ? (st.gpu_seconds / 3600) * gpuHourlyRateUsd
                          : null;
                      const hasValidSpanUrl = isSafeExternalHttpUrl(st.phoenix_span_url);
                      const family = classifyEventFamily(st.kind, st.outcome, st.error_code);

                      return (
                        <tr
                          key={st.event_id}
                          className={`op-step-row op-row-family-${family}`}
                          data-event-family={family}
                          data-testid={`trace-step-row-${st.event_id}`}
                        >
                          <td className="op-mono op-cell-num">{st.seq}</td>
                          <td
                            className="op-mono op-cell-time op-group-end"
                            title={st.observed_at_utc ?? undefined}
                          >
                            {fmtUtcTimeMs(st.observed_at_utc)}
                          </td>
                          <td>
                            {st.role ? (
                              <span className="op-role-pill">{st.role}</span>
                            ) : (
                              <span className="op-muted-dash">—</span>
                            )}
                          </td>
                          <td className="op-mono op-cell-kind">{st.kind}</td>
                          <td className="op-group-end">{renderStepDetails(st)}</td>
                          <td className="op-group-end">{renderStepOutcome(st)}</td>
                          <td
                            className="op-mono op-cell-num"
                            title={
                              st.duration_ms !== null
                                ? `${st.duration_ms} мс`
                                : st.duration_reason ?? undefined
                            }
                          >
                            {fmtMsCompact(st.duration_ms)}
                          </td>
                          <td
                            className="op-mono op-cell-num"
                            title={st.ttft_missing_reason ?? undefined}
                          >
                            {st.ttft_ms !== null ? (
                              fmtMsCompact(st.ttft_ms)
                            ) : (
                              <span className="op-muted-dash">н/д</span>
                            )}
                          </td>
                          <td
                            className="op-mono op-cell-num"
                            title={
                              st.prompt_eval_count !== null || st.eval_count !== null
                                ? `prompt: ${st.prompt_eval_count ?? "н/д"}, completion: ${st.eval_count ?? "н/д"}`
                                : undefined
                            }
                          >
                            {st.prompt_eval_count !== null || st.eval_count !== null ? (
                              `${st.prompt_eval_count ?? "?"}/${st.eval_count ?? "?"}`
                            ) : (
                              <span className="op-muted-dash">—</span>
                            )}
                          </td>
                          <td
                            className="op-mono op-cell-num"
                            title={
                              st.gpu_seconds !== null
                                ? `gpu_complete=${String(st.gpu_complete ?? "unknown")}`
                                : undefined
                            }
                          >
                            {st.gpu_seconds !== null ? (
                              <div className="op-gpu-cell">
                                <span>{fmtNum(st.gpu_seconds, 2)} с</span>
                                {stepCostUsd !== null && (
                                  <span className="op-gpu-cost">
                                    {st.gpu_complete === false ? "≥" : ""}
                                    {fmtUsd(stepCostUsd)}
                                  </span>
                                )}
                              </div>
                            ) : (
                              <span className="op-muted-dash">—</span>
                            )}
                          </td>
                          <td className="op-group-end">{renderStepFormat(st)}</td>
                          <td className="op-cell-phoenix">
                            {hasValidSpanUrl && st.phoenix_span_url ? (
                              <a
                                className="op-span-link"
                                href={st.phoenix_span_url}
                                target="_blank"
                                rel="noopener noreferrer"
                                data-testid={`step-phoenix-link-${st.event_id}`}
                              >
                                Спан ↗
                              </a>
                            ) : (
                              <span className="op-muted-dash">—</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
