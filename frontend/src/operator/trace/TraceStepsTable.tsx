import React, { useCallback, useEffect, useMemo, useState } from "react";

import { TraceEnumLegend } from "../EnumBadges";
import { classifyEventFamily, isKeyTraceEventKind } from "../enums";
import { fmtMsCompact, fmtNum, fmtUsd, fmtUtcTimeMs } from "../formatters";
import { isSafeExternalHttpUrl } from "../routing";
import {
  hasExpandableStepContent,
  isErrorOrRejectStep,
  matchesTraceCategory,
  type TraceCategoryFilter,
} from "../traceHelpers";
import type { OperatorTraceStep } from "../types";
import { renderStepDetails, renderStepFormat, renderStepOutcome } from "./stepCellRenderers";
import { StepRowInspector } from "./StepRowInspector";

export type TraceEventMode = "key" | "all";

export interface TraceStepsTableProps {
  traceId: string;
  steps: OperatorTraceStep[];
  effectiveGpuRate: number | null;
}

export function TraceStepsTable({
  traceId,
  steps,
  effectiveGpuRate,
}: TraceStepsTableProps): React.ReactElement {
  // Default ON: "Ключевые шаги" hides verbose state.read / state.write / status chatter!
  const [eventMode, setEventMode] = useState<TraceEventMode>("key");
  const [categoryFilter, setCategoryFilter] = useState<TraceCategoryFilter>("all");
  const [roleFilter, setRoleFilter] = useState<string>("all");
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());

  // Reset filters and expansion state when navigating to another trace
  useEffect(() => {
    setEventMode("key");
    setCategoryFilter("all");
    setRoleFilter("all");
    setExpandedIds(new Set());
  }, [traceId]);

  const keyStepsCount = useMemo(
    () => steps.filter((st) => isKeyTraceEventKind(st.kind)).length,
    [steps],
  );

  const errorStepsCount = useMemo(
    () => steps.filter((st) => isErrorOrRejectStep(st)).length,
    [steps],
  );

  const fixtureCount = useMemo(() => steps.filter((st) => st.is_fixture).length, [steps]);

  const distinctRoles = useMemo(() => {
    const counts = new Map<string, number>();
    for (const st of steps) {
      if (st.role) {
        counts.set(st.role, (counts.get(st.role) ?? 0) + 1);
      }
    }
    return Array.from(counts.entries()).sort((a, b) => a[0].localeCompare(b[0]));
  }, [steps]);

  const displayedSteps = useMemo(() => {
    return steps.filter((st) => {
      if (eventMode === "key" && !isKeyTraceEventKind(st.kind)) {
        return false;
      }
      if (!matchesTraceCategory(st, categoryFilter)) {
        return false;
      }
      if (roleFilter !== "all" && st.role !== roleFilter) {
        return false;
      }
      return true;
    });
  }, [categoryFilter, eventMode, roleFilter, steps]);

  const visibleExpandableIds = useMemo(
    () => displayedSteps.filter((st) => hasExpandableStepContent(st)).map((st) => st.event_id),
    [displayedSteps],
  );

  const allVisibleExpanded =
    visibleExpandableIds.length > 0 &&
    visibleExpandableIds.every((id) => expandedIds.has(id));

  const toggleRowExpanded = useCallback((eventId: string): void => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(eventId)) {
        next.delete(eventId);
      } else {
        next.add(eventId);
      }
      return next;
    });
  }, []);

  const handleToggleExpandAll = useCallback((): void => {
    if (allVisibleExpanded) {
      setExpandedIds((prev) => {
        const next = new Set(prev);
        for (const id of visibleExpandableIds) {
          next.delete(id);
        }
        return next;
      });
    } else {
      setExpandedIds((prev) => {
        const next = new Set(prev);
        for (const id of visibleExpandableIds) {
          next.add(id);
        }
        return next;
      });
    }
  }, [allVisibleExpanded, visibleExpandableIds]);

  const isFiltered = eventMode !== "key" || categoryFilter !== "all" || roleFilter !== "all";

  return (
    <section className="op-panel op-steps-panel" aria-label="Хронология шагов трейса">
      <div className="op-panel-head">
        <div>
          <h2 className="op-panel-title">
            Хронология шагов ({displayedSteps.length} из {steps.length})
          </h2>
          <span className="op-panel-note">
            Нажмите на любую строку, чтобы раскрыть thinking / промпт / аргументы / результат · Esc
            возвращает к сводке
          </span>
        </div>
        {fixtureCount > 0 && (
          <span className="op-fixture-tag">fixture событий: {fixtureCount}</span>
        )}
      </div>

      {/* Visible Structured 3-Column Enum Legend ABOVE the Chronology Table */}
      <TraceEnumLegend />

      {/* Actionable Tester Filter Toolbar directly above Chronology Table */}
      <div
        className="op-trace-quickbar"
        role="toolbar"
        aria-label="Фильтры хронологии шагов"
        data-testid="trace-quick-filter-bar"
      >
        <div className="op-trace-quickbar-left">
          <div className="op-segmented" data-testid="trace-event-mode-toggle">
            <button
              type="button"
              className={`op-seg-btn${eventMode === "key" ? " is-active" : ""}`}
              aria-pressed={eventMode === "key"}
              data-testid="trace-filter-key"
              onClick={() => setEventMode("key")}
            >
              Ключевые шаги ({keyStepsCount})
            </button>
            <button
              type="button"
              className={`op-seg-btn${eventMode === "all" ? " is-active" : ""}`}
              aria-pressed={eventMode === "all"}
              data-testid="trace-filter-all"
              onClick={() => setEventMode("all")}
            >
              Все события ({steps.length})
            </button>
          </div>

          <div className="op-category-chips" data-testid="trace-category-chips">
            {(
              [
                ["all", "Все"],
                ["model", "Модель (LLM)"],
                ["tools", "Ручки и SSH"],
                ["messages", "Сообщения"],
                ["errors", `Ошибки и отказы (${errorStepsCount})`],
              ] as const
            ).map(([catKey, label]) => (
              <button
                key={catKey}
                type="button"
                className={`op-cat-chip${categoryFilter === catKey ? " is-active" : ""}${
                  catKey === "errors" && errorStepsCount > 0 ? " is-errors" : ""
                }`}
                aria-pressed={categoryFilter === catKey}
                data-testid={`trace-cat-${catKey}`}
                onClick={() => setCategoryFilter(catKey)}
              >
                {label}
              </button>
            ))}
          </div>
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

          <button
            type="button"
            className="op-preset-btn"
            data-testid="trace-expand-all-btn"
            disabled={visibleExpandableIds.length === 0}
            onClick={handleToggleExpandAll}
          >
            {allVisibleExpanded ? "Свернуть все" : "Развернуть все детали"}
          </button>

          {isFiltered && (
            <button
              type="button"
              className="op-preset-btn"
              data-testid="trace-filter-reset"
              onClick={() => {
                setEventMode("key");
                setCategoryFilter("all");
                setRoleFilter("all");
              }}
            >
              Сбросить
            </button>
          )}
        </div>
      </div>

      {steps.length === 0 ? (
        <div className="op-empty">Для этого трейса не найдено событий в SQLite.</div>
      ) : displayedSteps.length === 0 ? (
        <div className="op-empty" data-testid="trace-steps-filtered-empty">
          Нет событий, подходящих под выбранный фильтр (
          {eventMode === "key" ? "Ключевые шаги" : "Все события"}
          {categoryFilter !== "all" ? `, категория: ${categoryFilter}` : ""}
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
                <th className="op-group-end">Действие / Аргументы / Кратко</th>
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
                  effectiveGpuRate !== null &&
                  Number.isFinite(effectiveGpuRate) &&
                  effectiveGpuRate > 0
                    ? (st.gpu_seconds / 3600) * effectiveGpuRate
                    : null;
                const hasValidSpanUrl = isSafeExternalHttpUrl(st.phoenix_span_url);
                const family = classifyEventFamily(st.kind, st.outcome, st.error_code);
                const expandable = hasExpandableStepContent(st);
                const isExpanded = expandable && expandedIds.has(st.event_id);

                return (
                  <React.Fragment key={st.event_id}>
                    <tr
                      className={`op-step-row op-row-family-${family}${
                        expandable ? " is-expandable" : ""
                      }${isExpanded ? " is-expanded" : ""}`}
                      data-event-family={family}
                      data-testid={`trace-step-row-${st.event_id}`}
                      onClick={expandable ? () => toggleRowExpanded(st.event_id) : undefined}
                    >
                      <td className="op-mono op-cell-num op-cell-seq">
                        <div className="op-seq-inner">
                          {expandable ? (
                            <button
                              type="button"
                              className="op-row-expand-btn"
                              aria-expanded={isExpanded}
                              aria-label={
                                isExpanded ? "Свернуть детали шага" : "Развернуть детали шага"
                              }
                              data-testid={`step-toggle-${st.event_id}`}
                              onClick={(e) => {
                                e.stopPropagation();
                                toggleRowExpanded(st.event_id);
                              }}
                            >
                              {isExpanded ? "▾" : "▸"}
                            </button>
                          ) : (
                            <span className="op-row-expand-spacer" aria-hidden="true" />
                          )}
                          <span>{st.seq}</span>
                        </div>
                      </td>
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
                            onClick={(e) => e.stopPropagation()}
                          >
                            Спан ↗
                          </a>
                        ) : (
                          <span className="op-muted-dash">—</span>
                        )}
                      </td>
                    </tr>

                    {isExpanded && (
                      <tr
                        className="op-step-detail-row"
                        data-testid={`trace-step-detail-${st.event_id}`}
                      >
                        <td colSpan={12} className="op-step-detail-cell">
                          <StepRowInspector st={st} />
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
