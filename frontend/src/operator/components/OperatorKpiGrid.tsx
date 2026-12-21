import React from "react";

import { fmtNum, fmtPct, fmtUsd } from "../formatters";
import type { OperatorOverviewResponse } from "../types";

export interface OperatorKpiGridProps {
  overview: OperatorOverviewResponse;
}

export function OperatorKpiGrid({ overview }: OperatorKpiGridProps): React.ReactElement {
  return (
    <section className="op-kpi-grid" aria-label="Показатели SLI и диагностики">
      {/* 1. format_valid SLI */}
      <article className="op-card" data-testid="kpi-format-valid">
        <div className="op-card-head">
          <span className="op-card-title">Формат (SLI ≥ 99%)</span>
          <span
            className={
              overview.slis.format_valid_meets_target === true
                ? "op-badge-ok"
                : overview.slis.format_valid_meets_target === false
                  ? "op-badge-fail"
                  : "op-badge-na"
            }
          >
            {overview.slis.format_valid_meets_target === true
              ? "В норме"
              : overview.slis.format_valid_meets_target === false
                ? "Ниже цели"
                : "н/д"}
          </span>
        </div>
        <div className="op-card-value">{fmtPct(overview.slis.format_valid_pct)}</div>
        <div className="op-card-sub">
          Валидных: {overview.slis.format_valid_numerator}/{overview.slis.format_valid_denominator} ·{" "}
          fmt_json fail:{" "}
          {overview.format_breakdown.fmt_json_fail_pct !== null
            ? `${overview.format_breakdown.fmt_json_fail_count}/${overview.format_breakdown.denominator} (${fmtPct(overview.format_breakdown.fmt_json_fail_pct)})`
            : "н/д"}{" "}
          · fmt_schema fail:{" "}
          {overview.format_breakdown.fmt_schema_fail_pct !== null
            ? `${overview.format_breakdown.fmt_schema_fail_count}/${overview.format_breakdown.denominator} (${fmtPct(overview.format_breakdown.fmt_schema_fail_pct)})`
            : "н/д"}
        </div>
        {overview.slis.format_valid_incomplete_reasons.length > 0 && (
          <div className="op-card-reason">
            Причина: {overview.slis.format_valid_incomplete_reasons.join(", ")}
          </div>
        )}
        {overview.slis.format_valid_denominator === 0 &&
          overview.slis.format_valid_incomplete_reasons.length === 0 && (
            <div className="op-card-sub">Пустой знаменатель (0 ответов с expected_tool=1)</div>
          )}
      </article>

      {/* 2. completed SLI */}
      <article className="op-card" data-testid="kpi-completed">
        <div className="op-card-head">
          <span className="op-card-title">Закрытия без сбоя (SLI ≥ 97%)</span>
          <span
            className={
              overview.slis.completed_meets_target === true
                ? "op-badge-ok"
                : overview.slis.completed_meets_target === false
                  ? "op-badge-fail"
                  : "op-badge-na"
            }
          >
            {overview.slis.completed_meets_target === true
              ? "В норме"
              : overview.slis.completed_meets_target === false
                ? "Ниже цели"
                : "н/д"}
          </span>
        </div>
        <div className="op-card-value">
          {fmtPct(overview.slis.completed_without_internal_error_pct)}
        </div>
        <div className="op-card-sub">
          Без internal_error: {overview.slis.completed_numerator}/{overview.slis.completed_denominator}{" "}
          · Незакрытых: {overview.slis.unclosed_sessions_count}
        </div>
        {overview.slis.completed_incomplete && (
          <div className="op-card-reason">Причина: missing_or_invalid_close_reason</div>
        )}
      </article>

      {/* 3. dislikes SLI */}
      <article className="op-card" data-testid="kpi-dislikes">
        <div className="op-card-head">
          <span className="op-card-title">Дизлайки 👎 (≤ 3 / нед)</span>
          <span
            className={
              overview.slis.dislikes_within_budget === true
                ? "op-badge-ok"
                : overview.slis.dislikes_within_budget === false
                  ? "op-badge-fail"
                  : "op-badge-na"
            }
          >
            {overview.slis.dislikes_within_budget === true
              ? "В бюджете"
              : overview.slis.dislikes_within_budget === false
                ? "Превышение"
                : "н/д"}
          </span>
        </div>
        <div className="op-card-value">
          {overview.slis.dislikes_count !== null ? String(overview.slis.dislikes_count) : "н/д"}
        </div>
        <div className="op-card-sub">Всего уникальных отзывов: {overview.slis.feedback_total}</div>
        {overview.slis.dislikes_incomplete && (
          <div className="op-card-reason">Причина: missing_or_invalid_feedback_rating</div>
        )}
      </article>

      {/* 4. TTFT & Physical Attempts */}
      <article className="op-card" data-testid="kpi-ttft">
        <div className="op-card-head">
          <span className="op-card-title">TTFT P50 / P95 (мс)</span>
          <span className="op-badge-na">{overview.attempts_and_ttft.ttft.coverage_label}</span>
        </div>
        <div className="op-card-value">
          {overview.attempts_and_ttft.ttft.p50_ms !== null
            ? `${fmtNum(overview.attempts_and_ttft.ttft.p50_ms)} / ${fmtNum(overview.attempts_and_ttft.ttft.p95_ms)}`
            : "н/д"}
        </div>
        <div className="op-card-sub">
          Логических: {overview.attempts_and_ttft.logical_calls} · Отправок:{" "}
          {overview.attempts_and_ttft.physical_sends} · Повторов:{" "}
          {overview.attempts_and_ttft.retries} · До POST:{" "}
          {overview.attempts_and_ttft.preflight_rejections}
        </div>
        {overview.attempts_and_ttft.ttft.p50_ms === null && (
          <div className="op-card-reason">
            Причина:{" "}
            {Object.keys(overview.attempts_and_ttft.ttft.missing_reasons).join(", ") ||
              "нет меток O-02"}
          </div>
        )}
      </article>

      {/* 5. Monotonic e2e, Wait & Minimal Path */}
      <article className="op-card" data-testid="kpi-latency">
        <div className="op-card-head">
          <span className="op-card-title">e2e P50 / P95 (с)</span>
          <span
            data-testid="kpi-latency-minimal-badge"
            className={
              overview.latencies.minimal_path.within_budget === true
                ? "op-badge-ok"
                : overview.latencies.minimal_path.within_budget === false
                  ? "op-badge-fail"
                  : "op-badge-na"
            }
          >
            Мин. путь ≤{"\u00A0"}120{"\u00A0"}с:{"\u00A0"}
            <span className="op-nowrap">
              {overview.latencies.minimal_path.p95_s !== null
                ? `${fmtNum(overview.latencies.minimal_path.p95_s)}\u00A0с`
                : "н/д"}
            </span>
          </span>
        </div>
        <div className="op-card-value">
          {overview.latencies.task_e2e.p50_s !== null
            ? `${fmtNum(overview.latencies.task_e2e.p50_s)} / ${fmtNum(overview.latencies.task_e2e.p95_s)}`
            : "н/д"}
        </div>
        <div className="op-card-sub">
          Ожидание человека: {fmtNum(overview.latencies.wait_summary.total_wait_s)} с (
          {overview.latencies.wait_summary.tasks_with_wait} задач) · R-7 по монотонным нс
        </div>
      </article>

      {/* 6. Steps */}
      <article className="op-card" data-testid="kpi-steps">
        <div className="op-card-head">
          <span className="op-card-title">Шаги: ср. / P95 / макс</span>
          <span className="op-badge-na">n={overview.steps.sample_size}</span>
        </div>
        <div className="op-card-value">
          {overview.steps.mean !== null
            ? `${fmtNum(overview.steps.mean)} / ${fmtNum(overview.steps.p95)} / ${overview.steps.max ?? "н/д"}`
            : "н/д"}
        </div>
        <div className="op-card-sub">
          Уникальные ходы ролей · Завершённых: {overview.sessions_summary.completed_tasks_count} · В
          работе: {overview.sessions_summary.unterminated_tasks_count}
        </div>
      </article>

      {/* 7. Tools */}
      <article className="op-card" data-testid="kpi-tools">
        <div className="op-card-head">
          <span className="op-card-title">Ошибки инструментов</span>
          <span className="op-badge-na">
            {overview.tools.errors}/{overview.tools.finished_executed}
          </span>
        </div>
        <div className="op-card-value">{fmtPct(overview.tools.error_rate_pct)}</div>
        <div className="op-card-sub">
          Ручки: {overview.tools.handles_summary.errors}/
          {overview.tools.handles_summary.finished_executed} · Отклонено: {overview.tools.rejected} ·
          Прервано: {overview.tools.interrupted} · SSH: {overview.tools.ssh_attempts_total}
        </div>
      </article>

      {/* 8. Escalations & Outcomes */}
      <article className="op-card" data-testid="kpi-outcomes">
        <div className="op-card-head">
          <span className="op-card-title">Эскалации / Отказы</span>
          <span className="op-badge-na">
            work={overview.escalations_and_outcomes.resolved_work_tasks} · add=
            {overview.escalations_and_outcomes.resolved_add_tasks}
          </span>
        </div>
        <div className="op-card-value">
          {overview.escalations_and_outcomes.escalation_count} эск.
        </div>
        <div className="op-card-sub">
          Задач с эск.: {overview.escalations_and_outcomes.work_tasks_with_escalation}/
          {overview.escalations_and_outcomes.resolved_work_tasks} · work reject:{" "}
          {overview.escalations_and_outcomes.work_reject_count}/
          {overview.escalations_and_outcomes.resolved_work_tasks} · add deny:{" "}
          {overview.escalations_and_outcomes.add_deny_count}/
          {overview.escalations_and_outcomes.resolved_add_tasks}
        </div>
      </article>

      {/* 9. GPU & Cost */}
      <article className="op-card" data-testid="kpi-gpu">
        <div className="op-card-head">
          <span className="op-card-title">GPU и стоимость (USD)</span>
          <span className="op-badge-na">
            задачи {overview.gpu_and_cost.task_coverage_label} · отпр.{" "}
            {overview.gpu_and_cost.attempt_coverage_label}
          </span>
        </div>
        <div className="op-card-value">{fmtUsd(overview.gpu_and_cost.total_cost_usd)}</div>
        <div className="op-card-sub">
          Средняя по полным: {fmtUsd(overview.gpu_and_cost.mean_task_cost_usd)} · Нижняя оценка:{" "}
          {overview.gpu_and_cost.measured_gpu_seconds_lower_bound !== null
            ? `${fmtNum(overview.gpu_and_cost.measured_gpu_seconds_lower_bound)} с (${fmtUsd(overview.gpu_and_cost.measured_cost_usd_lower_bound)})`
            : "н/д"}
        </div>
        {overview.gpu_and_cost.total_cost_usd === null &&
          overview.gpu_and_cost.total_physical_sends > 0 && (
            <div className="op-card-reason">
              Полная стоимость неизвестна: неполный охват GPU или отсутствует тариф
            </div>
          )}
      </article>
    </section>
  );
}
