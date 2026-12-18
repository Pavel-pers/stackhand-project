import React, { useCallback, useEffect, useMemo, useState } from "react";

import { createOperatorApiClient, type OperatorApiClient } from "./api";
import { EChartSvg, type EChartClickPayload, type OperatorChartOption } from "./EChartSvg";
import "./operator.css";
import type {
  OperatorOverviewResponse,
  OperatorPathFilter,
  OperatorPhoenixOverviewStatus,
  OperatorQueryParams,
  OperatorRequestItem,
  OperatorSortDir,
  OperatorSortKey,
  OperatorTraceDetailResponse,
} from "./types";

type PeriodPreset = "all" | "24h" | "7d" | "30d" | "custom";

export interface OperatorDashboardAppProps {
  apiClient?: OperatorApiClient;
}

function fmtPct(val: number | null): string {
  if (val === null || !Number.isFinite(val)) {
    return "н/д";
  }
  return `${val.toFixed(1)}%`;
}

function fmtNum(val: number | null, digits = 1): string {
  if (val === null || !Number.isFinite(val)) {
    return "н/д";
  }
  return val.toFixed(digits);
}

function fmtUsd(val: number | null): string {
  if (val === null || !Number.isFinite(val)) {
    return "н/д";
  }
  return `$${val.toFixed(4)}`;
}

function fmtSecondsFromMs(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms)) {
    return "н/д";
  }
  return `${(ms / 1000).toFixed(2)} с`;
}

function fmtUtcShort(iso: string | null): string {
  if (!iso) {
    return "н/д";
  }
  return iso.replace("T", " ").replace(/\.\d+Z$/, " UTC").replace(/Z$/, " UTC");
}

function phoenixBadgeLabel(status: OperatorPhoenixOverviewStatus): {
  label: string;
  className: string;
} {
  switch (status) {
    case "disabled_client":
      return {
        label: "Phoenix: отключён (клиент)",
        className: "op-pill op-pill-phoenix-neutral",
      };
    case "available":
      return {
        label: "Phoenix: доступен",
        className: "op-pill op-pill-phoenix-ok",
      };
    case "configured":
      return {
        label: "Phoenix: настроен",
        className: "op-pill op-pill-phoenix-ok",
      };
    case "unreachable":
      return {
        label: "Phoenix: недоступен",
        className: "op-pill op-pill-phoenix-warn",
      };
    case "unconfigured":
      return {
        label: "Phoenix: не настроен",
        className: "op-pill op-pill-phoenix-neutral",
      };
  }
}

function computePresetBounds(preset: PeriodPreset): { fromUtc: string; toUtc: string } {
  if (preset === "all" || preset === "custom") {
    return { fromUtc: "", toUtc: "" };
  }
  const now = new Date();
  const hours = preset === "24h" ? 24 : preset === "7d" ? 24 * 7 : 24 * 30;
  const from = new Date(now.getTime() - hours * 3600 * 1000);
  return {
    fromUtc: from.toISOString(),
    toUtc: now.toISOString(),
  };
}

function extractTraceIdFromClickData(data: unknown): string | null {
  if (typeof data !== "object" || data === null) {
    return null;
  }
  const rec = data as Record<string, unknown>;
  if (typeof rec["traceId"] === "string" && rec["traceId"].length > 0) {
    return rec["traceId"];
  }
  const list = rec["traceIds"];
  if (Array.isArray(list) && typeof list[0] === "string" && list[0].length > 0) {
    return list[0];
  }
  return null;
}

export function OperatorDashboardApp({
  apiClient,
}: OperatorDashboardAppProps): React.ReactElement {
  const client = useMemo(() => apiClient ?? createOperatorApiClient(), [apiClient]);

  // Query filter inputs
  const [preset, setPreset] = useState<PeriodPreset>("all");
  const [fromUtc, setFromUtc] = useState<string>("");
  const [toUtc, setToUtc] = useState<string>("");
  const [pathFilter, setPathFilter] = useState<OperatorPathFilter>("all");
  const [seriesFilter, setSeriesFilter] = useState<string>("");
  const [buildHashFilter, setBuildHashFilter] = useState<string>("");
  const [includeEvalMixed, setIncludeEvalMixed] = useState<boolean>(false);

  // Active snapshot state (never mutates until explicit Refresh / Apply!)
  const [overview, setOverview] = useState<OperatorOverviewResponse | null>(null);
  const [requests, setRequests] = useState<OperatorRequestItem[]>([]);
  const [totalRequestsCount, setTotalRequestsCount] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Display-only table controls (narrow display without changing SLI denominators!)
  const [tableSearch, setTableSearch] = useState<string>("");
  const [tableOutcomeFilter, setTableOutcomeFilter] = useState<string>("all");
  const [sortBy, setSortBy] = useState<OperatorSortKey>("observed_at_utc");
  const [sortDir, setSortDir] = useState<OperatorSortDir>("desc");

  // Trace drill-down drawer state
  const [selectedTraceId, setSelectedTraceId] = useState<string | null>(null);
  const [traceDetail, setTraceDetail] = useState<OperatorTraceDetailResponse | null>(null);
  const [traceLoading, setTraceLoading] = useState<boolean>(false);
  const [traceError, setTraceError] = useState<string | null>(null);

  const buildCurrentQuery = useCallback((): OperatorQueryParams => {
    const q: OperatorQueryParams = {
      path: pathFilter,
      include_eval_mixed: includeEvalMixed,
    };
    if (fromUtc.trim() !== "") {
      q.from_utc = fromUtc.trim();
    }
    if (toUtc.trim() !== "") {
      q.to_utc = toUtc.trim();
    }
    if (seriesFilter.trim() !== "") {
      q.series = seriesFilter.trim();
    }
    if (buildHashFilter.trim() !== "") {
      q.build_hash = buildHashFilter.trim();
    }
    return q;
  }, [buildHashFilter, fromUtc, includeEvalMixed, pathFilter, seriesFilter, toUtc]);

  const loadSnapshot = useCallback(
    async (queryOverride?: OperatorQueryParams): Promise<void> => {
      const q = queryOverride ?? buildCurrentQuery();
      setLoading(true);
      setErrorMessage(null);
      try {
        const [ov, reqList] = await Promise.all([
          client.getOverview(q),
          client.getRequests({
            ...q,
            sort_by: sortBy,
            sort_dir: sortDir,
            limit: 500,
            offset: 0,
          }),
        ]);
        setOverview(ov);
        setRequests(reqList.items);
        setTotalRequestsCount(reqList.total_count);
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Не удалось загрузить срез оператора.";
        setErrorMessage(msg);
      } finally {
        setLoading(false);
      }
    },
    [buildCurrentQuery, client, sortBy, sortDir],
  );

  useEffect(() => {
    void loadSnapshot({ path: "all", include_eval_mixed: false });
    // Load initial snapshot once on mount; subsequent updates happen on explicit Refresh/Apply.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client]);

  const openTrace = useCallback(
    async (traceId: string): Promise<void> => {
      setSelectedTraceId(traceId);
      setTraceDetail(null);
      setTraceError(null);
      setTraceLoading(true);
      try {
        const detail = await client.getTraceDetail(traceId);
        setTraceDetail(detail);
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Не удалось загрузить шаги трейса.";
        setTraceError(msg);
      } finally {
        setTraceLoading(false);
      }
    },
    [client],
  );

  const handleSelectPreset = (nextPreset: PeriodPreset): void => {
    setPreset(nextPreset);
    if (nextPreset !== "custom") {
      const bounds = computePresetBounds(nextPreset);
      setFromUtc(bounds.fromUtc);
      setToUtc(bounds.toUtc);
    }
  };

  const handleSortHeader = (key: OperatorSortKey): void => {
    if (sortBy === key) {
      setSortDir((prev) => (prev === "desc" ? "asc" : "desc"));
    } else {
      setSortBy(key);
      setSortDir("desc");
    }
  };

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

  // ------------------------------------------------------------------
  // Chart 1: Steps distribution & P95 tail exemplars (NO trace_id in axis labels!)
  // ------------------------------------------------------------------
  const stepsChartOption = useMemo<OperatorChartOption>(() => {
    const dist = overview?.steps.distribution ?? [];
    const p95 = overview?.steps.p95 ?? null;
    const categories = dist.map((b) => String(b.steps));
    const barData = dist.map((b) => ({
      value: b.count,
      steps: b.steps,
      traceId: b.trace_ids[0] ?? null,
      traceIds: b.trace_ids,
      itemStyle: {
        color: p95 !== null && b.steps >= p95 ? "#ab4441" : "#225fce",
        borderRadius: [4, 4, 0, 0],
      },
    }));

    return {
      animation: false,
      grid: { left: 42, right: 20, top: 28, bottom: 38 },
      tooltip: {
        trigger: "item",
        formatter: (params: unknown) => {
          const p = params as { data?: { steps?: number; value?: number } };
          const s = p.data?.steps ?? "?";
          const c = p.data?.value ?? 0;
          return `Шагов: ${s}<br/>Задач: ${c}`;
        },
      },
      xAxis: {
        type: "category",
        name: "Шаги (ходы)",
        nameLocation: "middle",
        nameGap: 24,
        data: categories,
      },
      yAxis: {
        type: "value",
        name: "Задачи",
        minInterval: 1,
      },
      series: [
        {
          name: "Задачи по числу шагов",
          type: "bar",
          data: barData,
          ...(p95 !== null
            ? {
                markLine: {
                  silent: true,
                  symbol: "none",
                  label: { position: "insideEndTop", formatter: `P95 = ${p95.toFixed(1)}` },
                  lineStyle: { color: "#ab4441", type: "dashed" },
                  data: [{ xAxis: String(Math.ceil(p95)) }],
                },
              }
            : {}),
        },
      ],
    };
  }, [overview]);

  // ------------------------------------------------------------------
  // Chart 2: Task e2e latencies (seconds) & P95 markLine (NO trace_id in axis labels!)
  // ------------------------------------------------------------------
  const latencyChartOption = useMemo<OperatorChartOption>(() => {
    const p95s = overview?.latencies.task_e2e.p95_s ?? null;
    const measured = requests.filter((r) => r.duration_ms !== null);
    const points = measured.map((r, idx) => {
      const durS = Number(((r.duration_ms ?? 0) / 1000).toFixed(3));
      const isTail = p95s !== null && durS >= p95s;
      return {
        value: [idx + 1, durS],
        traceId: r.trace_id,
        requestId: r.request_id,
        path: r.path,
        steps: r.steps,
        waitS: r.wait_ms !== null ? Number((r.wait_ms / 1000).toFixed(2)) : null,
        itemStyle: {
          color: isTail ? "#ab4441" : "#0c786c",
        },
      };
    });

    return {
      animation: false,
      grid: { left: 48, right: 20, top: 28, bottom: 38 },
      tooltip: {
        trigger: "item",
        formatter: (params: unknown) => {
          const p = params as {
            data?: { value?: [number, number]; path?: string; steps?: number; waitS?: number | null };
          };
          const dur = p.data?.value?.[1] ?? 0;
          const waitStr = p.data?.waitS != null ? `${p.data.waitS} с` : "н/д";
          return `e2e: ${dur} с<br/>Ожидание: ${waitStr}<br/>Путь: ${p.data?.path ?? "?"} · Шаги: ${p.data?.steps ?? 0}`;
        },
      },
      xAxis: {
        type: "value",
        name: "Задача №",
        nameLocation: "middle",
        nameGap: 24,
        minInterval: 1,
      },
      yAxis: {
        type: "value",
        name: "e2e (с)",
      },
      series: [
        {
          name: "Длительность задач",
          type: "scatter",
          symbolSize: 11,
          data: points,
          ...(p95s !== null
            ? {
                markLine: {
                  silent: true,
                  symbol: "none",
                  label: { position: "insideEndTop", formatter: `P95 = ${p95s.toFixed(1)} с` },
                  lineStyle: { color: "#ab4441", type: "dashed" },
                  data: [{ yAxis: p95s }],
                },
              }
            : {}),
        },
      ],
    };
  }, [overview, requests]);

  // ------------------------------------------------------------------
  // Chart 3: Tool execution outcomes by tool_class
  // ------------------------------------------------------------------
  const toolsChartOption = useMemo<OperatorChartOption>(() => {
    const classOrder = ["role_action", "delegate", "handle_a", "handle_b", "handle_insp"];
    const byClass = overview?.tools.by_class ?? {};
    const okData = classOrder.map((c) => {
      const s = byClass[c];
      return s ? Math.max(0, s.finished_executed - s.errors) : 0;
    });
    const errData = classOrder.map((c) => byClass[c]?.errors ?? 0);
    const intData = classOrder.map((c) => byClass[c]?.interrupted ?? 0);
    const rejData = classOrder.map((c) => byClass[c]?.rejected ?? 0);

    return {
      animation: false,
      grid: { left: 42, right: 20, top: 24, bottom: 38 },
      tooltip: { trigger: "axis" },
      xAxis: {
        type: "category",
        data: classOrder,
      },
      yAxis: {
        type: "value",
        minInterval: 1,
      },
      series: [
        { name: "ok", type: "bar", stack: "tools", data: okData, itemStyle: { color: "#0c786c" } },
        { name: "error", type: "bar", stack: "tools", data: errData, itemStyle: { color: "#ab4441" } },
        { name: "interrupted", type: "bar", stack: "tools", data: intData, itemStyle: { color: "#d18f1b" } },
        { name: "rejected", type: "bar", stack: "tools", data: rejData, itemStyle: { color: "#65758a" } },
      ],
    };
  }, [overview]);

  const handleChartDataClick = useCallback(
    (payload: EChartClickPayload): void => {
      const tid = extractTraceIdFromClickData(payload.data);
      if (tid) {
        void openTrace(tid);
      }
    },
    [openTrace],
  );

  const phxBadge = overview ? phoenixBadgeLabel(overview.phoenix_status) : null;

  return (
    <div className="op-shell" data-testid="operator-dashboard">
      <div className="op-container">
        {/* Header */}
        <header className="op-header">
          <div className="op-header-left">
            <div className="op-title-row">
              <h1 className="op-title">Stackhand</h1>
              <span className="op-pill op-pill-readonly" data-testid="operator-readonly-badge">
                Панель оператора · только чтение
              </span>
              {overview && (
                <span
                  className={`op-pill ${
                    overview.env === "eval" ? "op-pill-env-eval" : "op-pill-env-client"
                  }`}
                  data-testid="operator-env-pill"
                >
                  Среда: {overview.env}
                </span>
              )}
              {phxBadge && (
                <span className={phxBadge.className} data-testid="operator-phoenix-pill">
                  {phxBadge.label}
                </span>
              )}
            </div>
            <div className="op-meta-row">
              <span data-testid="operator-snapshot-ts">
                Срез: {overview ? fmtUtcShort(overview.captured_at_utc) : "загрузка..."}
              </span>
              {overview && (
                <span className="op-mono" data-testid="operator-snapshot-id">
                  ID: {overview.snapshot_id}
                </span>
              )}
              {overview && (
                <span>
                  Исключено смешанных/тестовых: {overview.sessions_summary.excluded_contaminated_tasks} задач /{" "}
                  {overview.sessions_summary.excluded_contaminated_sessions} сессий
                </span>
              )}
            </div>
          </div>

          <div className="op-header-actions">
            <button
              type="button"
              className="sh-btn sh-primary"
              data-testid="operator-refresh-btn"
              disabled={loading}
              onClick={() => void loadSnapshot()}
            >
              {loading ? "Обновление..." : "Обновить срез"}
            </button>
          </div>
        </header>

        {/* Filter Bar */}
        <section className="op-filters" aria-label="Фильтры среза">
          <div className="op-filter-group">
            <span className="op-filter-label">Период</span>
            <div className="op-presets">
              {(
                [
                  ["all", "Всё время"],
                  ["24h", "24 ч"],
                  ["7d", "7 дней"],
                  ["30d", "30 дней"],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  className={`op-preset-btn${preset === key ? " is-active" : ""}`}
                  onClick={() => handleSelectPreset(key)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <label className="op-filter-group">
            <span className="op-filter-label">От (UTC ISO)</span>
            <input
              type="text"
              className="op-input op-mono"
              placeholder="2026-12-01T00:00:00Z"
              value={fromUtc}
              onChange={(e) => {
                setPreset("custom");
                setFromUtc(e.target.value);
              }}
            />
          </label>

          <label className="op-filter-group">
            <span className="op-filter-label">До (UTC ISO, искл.)</span>
            <input
              type="text"
              className="op-input op-mono"
              placeholder="2026-12-31T00:00:00Z"
              value={toUtc}
              onChange={(e) => {
                setPreset("custom");
                setToUtc(e.target.value);
              }}
            />
          </label>

          <label className="op-filter-group">
            <span className="op-filter-label">Путь</span>
            <select
              className="op-select"
              value={pathFilter}
              onChange={(e) => setPathFilter(e.target.value as OperatorPathFilter)}
            >
              <option value="all">Все</option>
              <option value="work">work</option>
              <option value="add">add</option>
              <option value="preflight">preflight</option>
              <option value="delete">delete</option>
            </select>
          </label>

          <label className="op-filter-group">
            <span className="op-filter-label">Серия</span>
            <input
              type="text"
              className="op-input"
              placeholder="series_id"
              value={seriesFilter}
              onChange={(e) => setSeriesFilter(e.target.value)}
            />
          </label>

          <label className="op-filter-group">
            <span className="op-filter-label">Сборка (hash)</span>
            <input
              type="text"
              className="op-input op-mono"
              placeholder="build_hash"
              value={buildHashFilter}
              onChange={(e) => setBuildHashFilter(e.target.value)}
            />
          </label>

          {overview?.env === "eval" && (
            <label className="op-checkbox-label">
              <input
                type="checkbox"
                checked={includeEvalMixed}
                onChange={(e) => setIncludeEvalMixed(e.target.checked)}
              />
              <span>Смешанные задачи eval</span>
            </label>
          )}

          <button
            type="button"
            className="sh-btn sh-secondary"
            data-testid="operator-apply-filters-btn"
            disabled={loading}
            onClick={() => void loadSnapshot()}
          >
            Применить
          </button>
        </section>

        {/* Error Banner */}
        {errorMessage && (
          <div className="op-banner op-banner-error" role="alert">
            <strong>Ошибка загрузки:</strong> {errorMessage}
          </div>
        )}

        {/* Gaps Banner */}
        {overview && overview.gaps.length > 0 && (
          <section className="op-banner op-banner-gaps" data-testid="operator-gaps-banner">
            <strong>Обнаружены пробелы данных ({overview.gaps.length}):</strong>
            <ul className="op-gaps-list">
              {overview.gaps.map((gap, idx) => (
                <li key={`${gap.code}-${gap.event_id ?? gap.model_call_id ?? idx}`}>
                  <span className="op-mono">{gap.code}</span>: {gap.reason}
                  {gap.count > 1 ? ` (×${gap.count})` : ""}
                </li>
              ))}
            </ul>
          </section>
        )}

        {/* SLI & Diagnostic KPI Cards */}
        {overview && (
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
                fmt_json fail: {overview.format_breakdown.fmt_json_fail_pct !== null
                  ? `${overview.format_breakdown.fmt_json_fail_count}/${overview.format_breakdown.denominator} (${fmtPct(overview.format_breakdown.fmt_json_fail_pct)})`
                  : "н/д"}{" "}
                · fmt_schema fail: {overview.format_breakdown.fmt_schema_fail_pct !== null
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
                Без internal_error: {overview.slis.completed_numerator}/{overview.slis.completed_denominator} ·
                Незакрытых: {overview.slis.unclosed_sessions_count}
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
                {overview.attempts_and_ttft.physical_sends} · Повторов: {overview.attempts_and_ttft.retries} ·
                До POST: {overview.attempts_and_ttft.preflight_rejections}
              </div>
              {overview.attempts_and_ttft.ttft.p50_ms === null && (
                <div className="op-card-reason">
                  Причина:{" "}
                  {Object.keys(overview.attempts_and_ttft.ttft.missing_reasons).join(", ") || "нет меток O-02"}
                </div>
              )}
            </article>

            {/* 5. Monotonic e2e, Wait & Minimal Path */}
            <article className="op-card" data-testid="kpi-latency">
              <div className="op-card-head">
                <span className="op-card-title">e2e P50 / P95 (с)</span>
                <span
                  className={
                    overview.latencies.minimal_path.within_budget === true
                      ? "op-badge-ok"
                      : overview.latencies.minimal_path.within_budget === false
                        ? "op-badge-fail"
                        : "op-badge-na"
                  }
                >
                  Мин. путь ≤ 120 с:{" "}
                  {overview.latencies.minimal_path.p95_s !== null
                    ? `${fmtNum(overview.latencies.minimal_path.p95_s)} с`
                    : "н/д"}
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
                Уникальные ходы ролей · Завершённых: {overview.sessions_summary.completed_tasks_count} ·
                В работе: {overview.sessions_summary.unterminated_tasks_count}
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
                Ручки: {overview.tools.handles_summary.errors}/{overview.tools.handles_summary.finished_executed} ·
                Отклонено: {overview.tools.rejected} · Прервано: {overview.tools.interrupted} · SSH:{" "}
                {overview.tools.ssh_attempts_total}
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
        )}

        {/* Interactive Local ECharts SVG Panels */}
        {overview && (
          <section className="op-charts-grid" aria-label="Графики распределения">
            {/* Panel 1: Steps distribution & P95 tail exemplars */}
            <div className="op-panel" data-testid="panel-steps-chart">
              <div className="op-panel-head">
                <h2 className="op-panel-title">Распределение шагов и хвост P95</h2>
                <span className="op-panel-note">
                  P95 = {fmtNum(overview.steps.p95)} · Клик по столбцу открывает задачу
                </span>
              </div>
              <EChartSvg
                option={stepsChartOption}
                ariaLabel="График распределения шагов задач"
                testId="echart-steps"
                onDataClick={handleChartDataClick}
              />
              {overview.steps.tail_exemplars.length > 0 && (
                <div className="op-exemplar-row" data-testid="steps-tail-exemplars">
                  <span className="op-panel-note">Хвост ≥ P95:</span>
                  {overview.steps.tail_exemplars.slice(0, 6).map((ex) => (
                    <button
                      key={ex.trace_id}
                      type="button"
                      className="op-exemplar-chip"
                      data-testid={`steps-exemplar-${ex.trace_id}`}
                      onClick={() => void openTrace(ex.trace_id)}
                    >
                      <span>{ex.steps} шагов</span>
                      <span className="op-mono">{ex.trace_id.slice(0, 12)}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>

            {/* Panel 2: Task e2e latencies */}
            <div className="op-panel" data-testid="panel-latency-chart">
              <div className="op-panel-head">
                <h2 className="op-panel-title">Задержки задач e2e (с) и хвост P95</h2>
                <span className="op-panel-note">
                  P50 = {fmtNum(overview.latencies.task_e2e.p50_s)} с · P95 ={" "}
                  {fmtNum(overview.latencies.task_e2e.p95_s)} с
                </span>
              </div>
              <EChartSvg
                option={latencyChartOption}
                ariaLabel="График длительности задач e2e"
                testId="echart-latency"
                onDataClick={handleChartDataClick}
              />
              {overview.latencies.tail_exemplars.length > 0 && (
                <div className="op-exemplar-row" data-testid="latency-tail-exemplars">
                  <span className="op-panel-note">Медленные ≥ P95:</span>
                  {overview.latencies.tail_exemplars.slice(0, 6).map((ex) => (
                    <button
                      key={ex.trace_id}
                      type="button"
                      className="op-exemplar-chip"
                      data-testid={`latency-exemplar-${ex.trace_id}`}
                      onClick={() => void openTrace(ex.trace_id)}
                    >
                      <span>{ex.duration_s.toFixed(1)} с</span>
                      <span className="op-mono">{ex.trace_id.slice(0, 12)}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>

            {/* Panel 3: Tools by class */}
            <div className="op-panel" data-testid="panel-tools-chart">
              <div className="op-panel-head">
                <h2 className="op-panel-title">Инструменты по классам</h2>
                <span className="op-panel-note">ok / error / interrupted / rejected</span>
              </div>
              <EChartSvg
                option={toolsChartOption}
                ariaLabel="График исходов инструментов по классам"
                testId="echart-tools"
              />
            </div>
          </section>
        )}

        {/* Sortable & Filterable Requests Table */}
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
            <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
              <input
                type="search"
                className="op-input"
                data-testid="operator-table-search"
                placeholder="Фильтр по trace_id, session_id, исходу..."
                value={tableSearch}
                onChange={(e) => setTableSearch(e.target.value)}
              />
              <select
                className="op-select"
                data-testid="operator-table-outcome-filter"
                value={tableOutcomeFilter}
                onChange={(e) => setTableOutcomeFilter(e.target.value)}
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

          <div className="op-table-wrap">
            {displayedRequests.length === 0 ? (
              <div className="op-empty">Нет задач в выбранном срезе.</div>
            ) : (
              <table className="op-table" data-testid="operator-requests-table">
                <thead>
                  <tr>
                    <th>
                      <button
                        type="button"
                        className="op-sort-btn"
                        data-testid="sort-observed_at_utc"
                        onClick={() => handleSortHeader("observed_at_utc")}
                      >
                        Время (UTC) {sortBy === "observed_at_utc" ? (sortDir === "desc" ? "↓" : "↑") : ""}
                      </button>
                    </th>
                    <th>Путь</th>
                    <th>Исход</th>
                    <th>
                      <button
                        type="button"
                        className="op-sort-btn"
                        data-testid="sort-steps"
                        onClick={() => handleSortHeader("steps")}
                      >
                        Шаги {sortBy === "steps" ? (sortDir === "desc" ? "↓" : "↑") : ""}
                      </button>
                    </th>
                    <th>Вызовы / Отпр.</th>
                    <th>
                      <button
                        type="button"
                        className="op-sort-btn"
                        data-testid="sort-ttft_ms"
                        onClick={() => handleSortHeader("ttft_ms")}
                      >
                        TTFT P50 (мс) {sortBy === "ttft_ms" ? (sortDir === "desc" ? "↓" : "↑") : ""}
                      </button>
                    </th>
                    <th>
                      <button
                        type="button"
                        className="op-sort-btn"
                        data-testid="sort-duration_ns"
                        onClick={() => handleSortHeader("duration_ns")}
                      >
                        e2e (с) {sortBy === "duration_ns" ? (sortDir === "desc" ? "↓" : "↑") : ""}
                      </button>
                    </th>
                    <th>
                      <button
                        type="button"
                        className="op-sort-btn"
                        data-testid="sort-wait_ns"
                        onClick={() => handleSortHeader("wait_ns")}
                      >
                        Ожидание {sortBy === "wait_ns" ? (sortDir === "desc" ? "↓" : "↑") : ""}
                      </button>
                    </th>
                    <th>Ошибки ручек</th>
                    <th>Эск.</th>
                    <th>
                      <button
                        type="button"
                        className="op-sort-btn"
                        data-testid="sort-gpu_cost_usd"
                        onClick={() => handleSortHeader("gpu_cost_usd")}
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
                      onClick={() => void openTrace(item.trace_id)}
                    >
                      <td className="op-mono">{fmtUtcShort(item.observed_at_utc)}</td>
                      <td>{item.path}</td>
                      <td>
                        {item.outcome ?? "в работе"}
                        {item.has_fixture_events && (
                          <>
                            {" "}
                            <span className="op-fixture-tag">fixture</span>
                          </>
                        )}
                      </td>
                      <td>{item.steps}</td>
                      <td>
                        {item.logical_calls} / {item.physical_sends}
                        {item.retries > 0 ? ` (+${item.retries})` : ""}
                      </td>
                      <td>
                        {item.ttft_p50_ms !== null ? fmtNum(item.ttft_p50_ms) : "н/д"} ({item.ttft_coverage})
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
                      <td>{item.escalations}</td>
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
                            void openTrace(item.trace_id);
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
      </div>

      {/* Trace Drill-Down Drawer */}
      {selectedTraceId !== null && (
        <div
          className="op-drawer-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="Детализация трейса"
          data-testid="operator-trace-drawer"
          onClick={() => {
            setSelectedTraceId(null);
            setTraceDetail(null);
          }}
        >
          <div className="op-drawer" onClick={(e) => e.stopPropagation()}>
            <div className="op-drawer-head">
              <div>
                <h2 className="op-panel-title">Трейс задачи</h2>
                <div className="op-mono" style={{ fontSize: "12px", color: "var(--muted)" }}>
                  {selectedTraceId}
                </div>
              </div>
              <button
                type="button"
                className="sh-btn sh-secondary"
                data-testid="close-trace-drawer-btn"
                onClick={() => {
                  setSelectedTraceId(null);
                  setTraceDetail(null);
                }}
              >
                Закрыть
              </button>
            </div>

            <div className="op-drawer-body">
              {traceLoading && <div className="op-empty">Загрузка шагов из SQLite...</div>}
              {traceError && (
                <div className="op-banner op-banner-error" role="alert">
                  {traceError}
                </div>
              )}

              {traceDetail && (
                <>
                  <div className="op-detail-grid">
                    <div className="op-detail-cell">
                      <span className="op-detail-k">Request ID</span>
                      <span className="op-detail-v op-mono">{traceDetail.request_id ?? "н/д"}</span>
                    </div>
                    <div className="op-detail-cell">
                      <span className="op-detail-k">Сессия</span>
                      <span className="op-detail-v op-mono">{traceDetail.session_id ?? "н/д"}</span>
                    </div>
                    <div className="op-detail-cell">
                      <span className="op-detail-k">Путь / Исход</span>
                      <span className="op-detail-v">
                        {traceDetail.path ?? "н/д"} · {traceDetail.outcome ?? "н/д"}
                      </span>
                    </div>
                    <div className="op-detail-cell">
                      <span className="op-detail-k">Уникальных ходов</span>
                      <span className="op-detail-v" data-testid="drawer-steps-count">
                        {traceDetail.steps_count}
                      </span>
                    </div>
                    <div className="op-detail-cell">
                      <span className="op-detail-k">e2e / Ожидание</span>
                      <span className="op-detail-v">
                        {fmtSecondsFromMs(traceDetail.duration_ms)} / {fmtSecondsFromMs(traceDetail.wait_ms)}
                      </span>
                    </div>
                    <div className="op-detail-cell">
                      <span className="op-detail-k">Корреляция</span>
                      <span className="op-detail-v">{traceDetail.correlation_status}</span>
                    </div>
                  </div>

                  {/* Phoenix link or local-only notice */}
                  <div className="op-detail-cell" data-testid="drawer-phoenix-section">
                    <span className="op-detail-k">Arize Phoenix</span>
                    {traceDetail.phoenix_status === "disabled_client" && (
                      <span className="op-detail-v">
                        Локальный просмотр SQLite (в клиентском контуре экспорт и внешние запросы отключены).
                      </span>
                    )}
                    {traceDetail.phoenix_status === "verified" && traceDetail.phoenix_url && (
                      <a
                        className="op-phoenix-link"
                        href={traceDetail.phoenix_url}
                        target="_blank"
                        rel="noreferrer"
                        data-testid="drawer-phoenix-link"
                      >
                        Открыть проверенный трейс в Arize Phoenix
                      </a>
                    )}
                    {traceDetail.phoenix_status === "unreachable" && (
                      <span className="op-card-reason">
                        Phoenix недоступен ({traceDetail.phoenix_error_reason ?? "unreachable"}) — показаны
                        локальные шаги из SQLite.
                      </span>
                    )}
                    {traceDetail.phoenix_status === "http_error" && (
                      <span className="op-card-reason">
                        Ошибка HTTP при обращении к Phoenix — показаны локальные шаги из SQLite.
                      </span>
                    )}
                    {traceDetail.phoenix_status === "missing_in_phoenix" && (
                      <span className="op-card-reason">
                        Спан не найден в Phoenix — показаны локальные шаги из SQLite.
                      </span>
                    )}
                    {traceDetail.phoenix_status === "unconfigured" && (
                      <span className="op-detail-v">Phoenix не настроен для этой сессии.</span>
                    )}
                  </div>

                  {traceDetail.gaps.length > 0 && (
                    <div className="op-banner op-banner-gaps">
                      <strong>Пробелы трейса:</strong>
                      <ul className="op-gaps-list">
                        {traceDetail.gaps.map((g, i) => (
                          <li key={`${g.code}-${i}`}>
                            <span className="op-mono">{g.code}</span>: {g.reason}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  <div className="op-table-wrap">
                    <table className="op-table" data-testid="drawer-steps-table">
                      <thead>
                        <tr>
                          <th>#</th>
                          <th>Событие</th>
                          <th>Роль / Ход</th>
                          <th>Инструмент / Попытка</th>
                          <th>Исход / Формат</th>
                          <th>TTFT / Длит.</th>
                          <th>GPU / Токены</th>
                          <th>Источник</th>
                          <th>event_id</th>
                        </tr>
                      </thead>
                      <tbody>
                        {traceDetail.steps.map((st) => (
                          <tr key={st.event_id}>
                            <td>{st.seq}</td>
                            <td className="op-mono">{st.kind}</td>
                            <td>
                              {st.role ?? "—"}
                              {st.turn_id ? ` / ${st.turn_id}` : ""}
                            </td>
                            <td>
                              {st.tool_name
                                ? `${st.tool_name} (${st.tool_class ?? "?"})`
                                : st.model_call_id
                                  ? `${st.model_call_id} #${st.attempt_no ?? 1}`
                                  : st.add_step ?? "—"}
                            </td>
                            <td>
                              {st.outcome ?? st.status ?? st.close_reason ?? "—"}
                              {st.error_code ? ` [${st.error_code}${st.error_subcode ? `/${st.error_subcode}` : ""}]` : ""}
                              {st.escalation_kind ? ` (эск: ${st.escalation_kind})` : ""}
                              {st.format_valid !== null
                                ? ` · fmt=${st.format_valid ? "ok" : "fail"}`
                                : ""}
                            </td>
                            <td>
                              {st.ttft_ms !== null ? `TTFT ${fmtNum(st.ttft_ms)} мс` : ""}
                              {st.duration_ms !== null
                                ? `${st.ttft_ms !== null ? " · " : ""}${fmtNum(st.duration_ms)} мс`
                                : st.ttft_ms === null
                                  ? "—"
                                  : ""}
                            </td>
                            <td>
                              {st.gpu_seconds !== null ? `${fmtNum(st.gpu_seconds, 2)} с` : "—"}
                              {st.prompt_eval_count !== null || st.eval_count !== null
                                ? ` · ${st.prompt_eval_count ?? "?"}/${st.eval_count ?? "?"}`
                                : ""}
                            </td>
                            <td>
                              {st.is_fixture ? (
                                <span className="op-fixture-tag">fixture</span>
                              ) : (
                                <span className="op-live-tag">live</span>
                              )}
                            </td>
                            <td className="op-mono">
                              {st.phoenix_span_url ? (
                                <a
                                  className="op-phoenix-link"
                                  href={st.phoenix_span_url}
                                  target="_blank"
                                  rel="noreferrer"
                                >
                                  {st.event_id}
                                </a>
                              ) : (
                                st.event_id
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default OperatorDashboardApp;
