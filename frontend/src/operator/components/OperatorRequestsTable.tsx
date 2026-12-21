import React, { useMemo } from "react";

import { OutcomeEnumPill, PathEnumPill, RequestsEnumLegend } from "../EnumBadges";
import { fmtNum, fmtSecondsFromMs, fmtUsd, fmtUtcShort } from "../formatters";
import type { OperatorRequestItem, OperatorSortDir, OperatorSortKey } from "../types";

export interface OperatorRequestsTableProps {
  requests: OperatorRequestItem[];
  totalRequestsCount: number;
  selectedTraceId: string | null;
  tableSearch: string;
  onTableSearchChange: (value: string) => void;
  tableOutcomeFilter: string;
  onTableOutcomeFilterChange: (value: string) => void;
  sortBy: OperatorSortKey;
  sortDir: OperatorSortDir;
  onSortHeader: (key: OperatorSortKey) => void;
  onOpenTrace: (traceId: string) => void;
}

export function OperatorRequestsTable({
  requests,
  totalRequestsCount,
  selectedTraceId,
  tableSearch,
  onTableSearchChange,
  tableOutcomeFilter,
  onTableOutcomeFilterChange,
  sortBy,
  sortDir,
  onSortHeader,
  onOpenTrace,
}: OperatorRequestsTableProps): React.ReactElement {
  // Client-side sorted & display-filtered rows (strictly over current displayed snapshot!)
  const displayedRequests = useMemo(() => {
    const q = tableSearch.trim().toLowerCase();
    const filtered = requests.filter((item) => {
      if (tableOutcomeFilter !== "all" && (item.outcome ?? "unterminated") !== tableOutcomeFilter) {
        return false;
      }
      if (!q) {
        return true;
      }
      return (
        item.trace_id.toLowerCase().includes(q) ||
        item.request_id.toLowerCase().includes(q) ||
        (item.session_id ?? "").toLowerCase().includes(q) ||
        item.path.toLowerCase().includes(q) ||
        (item.outcome ?? "").toLowerCase().includes(q)
      );
    });

    const mult = sortDir === "desc" ? -1 : 1;
    const sorted = [...filtered].sort((a, b) => {
      const getVal = (row: OperatorRequestItem): number | string | null => {
        switch (sortBy) {
          case "observed_at_utc":
            return row.observed_at_utc;
          case "duration_ns":
            return row.duration_ns;
          case "steps":
            return row.steps;
          case "wait_ns":
            return row.wait_ns;
          case "ttft_ms":
            return row.ttft_p50_ms;
          case "gpu_cost_usd":
            return row.gpu_cost_usd;
        }
      };
      const va = getVal(a);
      const vb = getVal(b);
      if (va === null && vb === null) {
        return a.trace_id.localeCompare(b.trace_id);
      }
      if (va === null) {
        return 1;
      }
      if (vb === null) {
        return -1;
      }
      if (typeof va === "string" && typeof vb === "string") {
        const cmp = va.localeCompare(vb);
        return cmp !== 0 ? cmp * mult : a.trace_id.localeCompare(b.trace_id);
      }
      const diff = Number(va) - Number(vb);
      return diff !== 0 ? diff * mult : a.trace_id.localeCompare(b.trace_id);
    });
    return sorted;
  }, [requests, sortBy, sortDir, tableOutcomeFilter, tableSearch]);

  const distinctOutcomes = useMemo(() => {
    const set = new Set<string>();
    for (const r of requests) {
      set.add(r.outcome ?? "unterminated");
    }
    return Array.from(set).sort();
  }, [requests]);

  return (
    <section className="op-panel" aria-label="Таблица задач среза">
      <div className="op-table-toolbar">
        <div>
          <h2 className="op-panel-title">
            Задачи в срезе ({displayedRequests.length} из {totalRequestsCount})
          </h2>
          <span className="op-panel-note">
            Поиск и сортировка сужают таблицу просмотра и не меняют знаменатели SLI.
          </span>
        </div>
        <div className="op-table-toolbar-controls">
          <input
            type="search"
            className="op-input op-table-search-input"
            data-testid="operator-table-search"
            placeholder="Фильтр по trace_id, session_id, исходу..."
            value={tableSearch}
            onChange={(e) => onTableSearchChange(e.target.value)}
          />
          <select
            className="op-select"
            data-testid="operator-table-outcome-filter"
            value={tableOutcomeFilter}
            onChange={(e) => onTableOutcomeFilterChange(e.target.value)}
          >
            <option value="all">Все исходы</option>
            {distinctOutcomes.map((o) => (
              <option key={o} value={o}>
                {o}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* Visible Structured Enum Legend ABOVE Requests Table */}
      <RequestsEnumLegend />

      <div className="op-table-wrap">
        {displayedRequests.length === 0 ? (
          <div className="op-empty">Нет задач в выбранном срезе.</div>
        ) : (
          <table className="op-table op-requests-table" data-testid="operator-requests-table">
            <thead>
              <tr>
                <th>
                  <button
                    type="button"
                    className="op-sort-btn"
                    data-testid="sort-observed_at_utc"
                    onClick={() => onSortHeader("observed_at_utc")}
                  >
                    Время (UTC){" "}
                    {sortBy === "observed_at_utc" ? (sortDir === "desc" ? "↓" : "↑") : ""}
                  </button>
                </th>
                <th>Путь</th>
                <th className="op-group-end">Исход</th>
                <th>
                  <button
                    type="button"
                    className="op-sort-btn"
                    data-testid="sort-steps"
                    onClick={() => onSortHeader("steps")}
                  >
                    Шаги {sortBy === "steps" ? (sortDir === "desc" ? "↓" : "↑") : ""}
                  </button>
                </th>
                <th>Вызовы / Отпр.</th>
                <th className="op-group-end">
                  <button
                    type="button"
                    className="op-sort-btn"
                    data-testid="sort-ttft_ms"
                    onClick={() => onSortHeader("ttft_ms")}
                  >
                    TTFT P50 (мс) {sortBy === "ttft_ms" ? (sortDir === "desc" ? "↓" : "↑") : ""}
                  </button>
                </th>
                <th>
                  <button
                    type="button"
                    className="op-sort-btn"
                    data-testid="sort-duration_ns"
                    onClick={() => onSortHeader("duration_ns")}
                  >
                    e2e (с) {sortBy === "duration_ns" ? (sortDir === "desc" ? "↓" : "↑") : ""}
                  </button>
                </th>
                <th>
                  <button
                    type="button"
                    className="op-sort-btn"
                    data-testid="sort-wait_ns"
                    onClick={() => onSortHeader("wait_ns")}
                  >
                    Ожидание {sortBy === "wait_ns" ? (sortDir === "desc" ? "↓" : "↑") : ""}
                  </button>
                </th>
                <th>Ошибки ручек</th>
                <th className="op-group-end">Эск.</th>
                <th>
                  <button
                    type="button"
                    className="op-sort-btn"
                    data-testid="sort-gpu_cost_usd"
                    onClick={() => onSortHeader("gpu_cost_usd")}
                  >
                    GPU / USD {sortBy === "gpu_cost_usd" ? (sortDir === "desc" ? "↓" : "↑") : ""}
                  </button>
                </th>
                <th>Трейс</th>
              </tr>
            </thead>
            <tbody>
              {displayedRequests.map((item) => (
                <tr
                  key={`${item.trace_id}::${item.request_id}`}
                  data-testid={`request-row-${item.trace_id}`}
                  className={selectedTraceId === item.trace_id ? "is-selected" : ""}
                  onClick={() => onOpenTrace(item.trace_id)}
                >
                  <td className="op-mono">{fmtUtcShort(item.observed_at_utc)}</td>
                  <td>
                    <PathEnumPill value={item.path} />
                  </td>
                  <td className="op-group-end">
                    <div className="op-req-outcome-cell">
                      <OutcomeEnumPill value={item.outcome ?? "in_progress"} />
                      {item.has_fixture_events && (
                        <span className="op-fixture-tag">fixture</span>
                      )}
                    </div>
                  </td>
                  <td>{item.steps}</td>
                  <td>
                    {item.logical_calls} / {item.physical_sends}
                    {item.retries > 0 ? ` (+${item.retries})` : ""}
                  </td>
                  <td className="op-group-end">
                    {item.ttft_p50_ms !== null ? fmtNum(item.ttft_p50_ms) : "н/д"} (
                    {item.ttft_coverage})
                  </td>
                  <td>
                    {item.duration_ms !== null
                      ? fmtSecondsFromMs(item.duration_ms)
                      : `н/д (${item.duration_reason ?? "нет замера"})`}
                  </td>
                  <td>{fmtSecondsFromMs(item.wait_ms)}</td>
                  <td>
                    {item.tool_errors}/{item.tool_calls}
                  </td>
                  <td className="op-group-end">{item.escalations}</td>
                  <td>
                    {item.gpu_cost_usd !== null
                      ? fmtUsd(item.gpu_cost_usd)
                      : item.gpu_measured_lower_bound_s !== null
                        ? `н/д (≥ ${fmtNum(item.gpu_measured_lower_bound_s)} с)`
                        : "н/д"}
                  </td>
                  <td>
                    <button
                      type="button"
                      className="op-open-btn"
                      data-testid={`open-trace-${item.trace_id}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        onOpenTrace(item.trace_id);
                      }}
                    >
                      Открыть
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
