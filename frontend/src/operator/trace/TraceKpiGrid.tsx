import React from "react";

import { OutcomeEnumPill, PathEnumPill } from "../EnumBadges";
import { fmtNum, fmtSecondsFromMs, fmtUsd } from "../formatters";
import type { OperatorTaskDigest, OperatorTraceDetailResponse } from "../types";

export interface TraceKpiGridProps {
  traceDetail: OperatorTraceDetailResponse;
  effectiveDigest: OperatorTaskDigest;
  totalEventsCount: number;
}

export function TraceKpiGrid({
  traceDetail,
  effectiveDigest,
  totalEventsCount,
}: TraceKpiGridProps): React.ReactElement {
  const hasIssues = effectiveDigest.errors_count > 0 || effectiveDigest.format_retries_count > 0;

  return (
    <section
      className="op-trace-kpi-grid"
      aria-label="Сводка трейса"
      data-testid="trace-kpi-grid"
    >
      <article className="op-trace-kpi-card">
        <span className="op-detail-k">Путь</span>
        <div className="op-trace-kpi-pill-wrap">
          {traceDetail.path ? (
            <PathEnumPill value={traceDetail.path} />
          ) : (
            <span className="op-trace-kpi-value">н/д</span>
          )}
        </div>
        <span className="op-trace-kpi-sub">
          {traceDetail.scope_kind ? `область: ${traceDetail.scope_kind}` : "—"}
        </span>
      </article>

      <article className="op-trace-kpi-card">
        <span className="op-detail-k">Исход</span>
        <div className="op-trace-kpi-pill-wrap">
          <OutcomeEnumPill
            value={traceDetail.outcome ?? traceDetail.close_reason ?? "in_progress"}
          />
        </div>
        <span className="op-trace-kpi-sub">
          {traceDetail.close_reason && traceDetail.close_reason !== traceDetail.outcome
            ? `закрытие: ${traceDetail.close_reason}`
            : traceDetail.complete
              ? "завершён"
              : "не завершён"}
        </span>
      </article>

      <article className="op-trace-kpi-card">
        <span className="op-detail-k">e2e / Ожидание</span>
        <span className="op-trace-kpi-value">{fmtSecondsFromMs(traceDetail.duration_ms)}</span>
        <span className="op-trace-kpi-sub">
          ожид.: {fmtSecondsFromMs(traceDetail.wait_ms)}
          {traceDetail.wait_reason ? ` (${traceDetail.wait_reason})` : ""}
        </span>
      </article>

      <article className="op-trace-kpi-card">
        <span className="op-detail-k">Ходы</span>
        <span className="op-trace-kpi-value" data-testid="trace-steps-count">
          {traceDetail.steps_count}
        </span>
        <span className="op-trace-kpi-sub" data-testid="trace-total-events-count">
          событий в журнале: {totalEventsCount}
        </span>
      </article>

      <article className="op-trace-kpi-card" data-testid="trace-agents-card">
        <span className="op-detail-k">Агенты</span>
        <div className="op-agents-flow" data-testid="trace-agents-flow">
          {effectiveDigest.agents_invoked.length > 0 ? (
            effectiveDigest.agents_invoked.map((agent, idx) => (
              <React.Fragment key={agent}>
                {idx > 0 && (
                  <span className="op-agents-arrow" aria-hidden="true">
                    →
                  </span>
                )}
                <span className="op-role-pill">{agent}</span>
              </React.Fragment>
            ))
          ) : (
            <span className="op-muted-dash">—</span>
          )}
        </div>
        <span className="op-trace-kpi-sub">
          режим: <span className="op-mono">{traceDetail.trace_mode ?? "н/д"}</span>
        </span>
      </article>

      <article className="op-trace-kpi-card" data-testid="trace-kpi-errors">
        <div className="op-card-head">
          <span className="op-detail-k">Модель / Ручки / Ошибки</span>
          <span className={hasIssues ? "op-badge-fail" : "op-badge-ok"}>
            {hasIssues ? "Есть сбои" : "Чисто"}
          </span>
        </div>
        <span className="op-trace-kpi-value">
          {effectiveDigest.model_calls_count} LLM · {effectiveDigest.tools_invoked_count} ручек
        </span>
        <span className="op-trace-kpi-sub">
          ретраи: {effectiveDigest.format_retries_count} · ошибки: {effectiveDigest.errors_count}
        </span>
      </article>

      <article className="op-trace-kpi-card" data-testid="trace-kpi-gpu">
        <span className="op-detail-k">GPU (с / $)</span>
        <span className="op-trace-kpi-value">
          {effectiveDigest.total_gpu_seconds !== null
            ? `${fmtNum(effectiveDigest.total_gpu_seconds, 2)} с`
            : "н/д"}
        </span>
        <span className="op-trace-kpi-sub">
          {effectiveDigest.total_gpu_cost_usd !== null
            ? fmtUsd(effectiveDigest.total_gpu_cost_usd)
            : "стоимость: н/д"}
        </span>
      </article>

      <article className="op-trace-kpi-card">
        <div className="op-card-head">
          <span className="op-detail-k">Полнота / Запрос</span>
          <span className={traceDetail.incomplete ? "op-badge-fail" : "op-badge-ok"}>
            {traceDetail.incomplete ? "Неполный" : "Полный"}
          </span>
        </div>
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
          sess: {traceDetail.session_id ?? "н/д"} · пробелов: {traceDetail.gaps.length}
        </span>
      </article>
    </section>
  );
}
