import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { createOperatorApiClient, type OperatorApiClient } from "./api";
import { OperatorChartsGrid } from "./components/OperatorChartsGrid";
import {
  OperatorFilterBar,
  computePresetBounds,
  type PeriodPreset,
} from "./components/OperatorFilterBar";
import { OperatorKpiGrid } from "./components/OperatorKpiGrid";
import { OperatorRequestsTable } from "./components/OperatorRequestsTable";
import { fmtUtcShort } from "./formatters";
import { useOperatorRoute } from "./hooks/useOperatorRoute";
import "./operator.css";
import { OperatorTraceDetailView } from "./OperatorTraceDetailView";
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

export interface OperatorDashboardAppProps {
  apiClient?: OperatorApiClient;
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

export function OperatorDashboardApp({
  apiClient,
}: OperatorDashboardAppProps): React.ReactElement {
  const client = useMemo(() => apiClient ?? createOperatorApiClient(), [apiClient]);
  const shellRef = useRef<HTMLDivElement | null>(null);
  const overviewLoadedClientRef = useRef<OperatorApiClient | null>(null);
  const traceRequestSeqRef = useRef<number>(0);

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

  // Full-page trace detail view state (`/operator` <-> `/operator/traces/<trace_id>`)
  const [traceDetail, setTraceDetail] = useState<OperatorTraceDetailResponse | null>(null);
  const [traceLoading, setTraceLoading] = useState<boolean>(false);
  const [traceError, setTraceError] = useState<string | null>(null);

  const scrollShellToTop = useCallback((): void => {
    if (shellRef.current) {
      shellRef.current.scrollTop = 0;
    }
  }, []);

  const { selectedTraceId, openTrace, closeTrace } = useOperatorRoute(scrollShellToTop);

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

  // Load overview snapshot once on initial `/operator` view (or when returning from a direct trace URL)
  useEffect(() => {
    if (selectedTraceId === null && overviewLoadedClientRef.current !== client) {
      overviewLoadedClientRef.current = client;
      void loadSnapshot({ path: "all", include_eval_mixed: false });
    }
  }, [client, loadSnapshot, selectedTraceId]);

  const fetchTraceDetail = useCallback(
    async (traceId: string): Promise<void> => {
      const seq = ++traceRequestSeqRef.current;
      setTraceDetail((prev) => (prev?.trace_id === traceId ? prev : null));
      setTraceError(null);
      setTraceLoading(true);
      try {
        const detail = await client.getTraceDetail(traceId);
        if (traceRequestSeqRef.current === seq) {
          setTraceDetail(detail);
        }
      } catch (err) {
        if (traceRequestSeqRef.current === seq) {
          const msg = err instanceof Error ? err.message : "Не удалось загрузить шаги трейса.";
          setTraceError(msg);
        }
      } finally {
        if (traceRequestSeqRef.current === seq) {
          setTraceLoading(false);
        }
      }
    },
    [client],
  );

  // Load trace detail whenever active route selects a trace ID (direct URL, click, or popstate)
  useEffect(() => {
    if (selectedTraceId !== null) {
      void fetchTraceDetail(selectedTraceId);
      return () => {
        traceRequestSeqRef.current += 1;
      };
    }
    traceRequestSeqRef.current += 1;
    setTraceLoading(false);
    setTraceError(null);
    return undefined;
  }, [fetchTraceDetail, selectedTraceId]);

  const handleSelectPreset = useCallback((nextPreset: PeriodPreset): void => {
    setPreset(nextPreset);
    if (nextPreset !== "custom") {
      const bounds = computePresetBounds(nextPreset);
      setFromUtc(bounds.fromUtc);
      setToUtc(bounds.toUtc);
    }
  }, []);

  const handleFromUtcChange = useCallback((value: string): void => {
    setPreset("custom");
    setFromUtc(value);
  }, []);

  const handleToUtcChange = useCallback((value: string): void => {
    setPreset("custom");
    setToUtc(value);
  }, []);

  const handleSortHeader = useCallback(
    (key: OperatorSortKey): void => {
      if (sortBy === key) {
        setSortDir((prev) => (prev === "desc" ? "asc" : "desc"));
      } else {
        setSortBy(key);
        setSortDir("desc");
      }
    },
    [sortBy],
  );

  const phxBadge = overview ? phoenixBadgeLabel(overview.phoenix_status) : null;

  return (
    <div className="op-shell" ref={shellRef} data-testid="operator-dashboard">
      {selectedTraceId !== null ? (
        <OperatorTraceDetailView
          traceId={selectedTraceId}
          traceDetail={traceDetail}
          loading={traceLoading}
          error={traceError}
          gpuHourlyRateUsd={overview?.gpu_and_cost.gpu_hourly_rate_usd ?? null}
          onBack={closeTrace}
          onRefresh={() => {
            void fetchTraceDetail(selectedTraceId);
          }}
        />
      ) : (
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
                    Исключено смешанных/тестовых:{" "}
                    {overview.sessions_summary.excluded_contaminated_tasks} задач /{" "}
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
          <OperatorFilterBar
            preset={preset}
            fromUtc={fromUtc}
            toUtc={toUtc}
            pathFilter={pathFilter}
            seriesFilter={seriesFilter}
            buildHashFilter={buildHashFilter}
            includeEvalMixed={includeEvalMixed}
            isEvalEnv={overview?.env === "eval"}
            loading={loading}
            onSelectPreset={handleSelectPreset}
            onFromUtcChange={handleFromUtcChange}
            onToUtcChange={handleToUtcChange}
            onPathFilterChange={setPathFilter}
            onSeriesFilterChange={setSeriesFilter}
            onBuildHashFilterChange={setBuildHashFilter}
            onIncludeEvalMixedChange={setIncludeEvalMixed}
            onApply={() => void loadSnapshot()}
          />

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
          {overview && <OperatorKpiGrid overview={overview} />}

          {/* Interactive Local ECharts SVG Panels */}
          {overview && (
            <OperatorChartsGrid
              overview={overview}
              requests={requests}
              onOpenTrace={openTrace}
            />
          )}

          {/* Sortable & Filterable Requests Table */}
          <OperatorRequestsTable
            requests={requests}
            totalRequestsCount={totalRequestsCount}
            selectedTraceId={selectedTraceId}
            tableSearch={tableSearch}
            onTableSearchChange={setTableSearch}
            tableOutcomeFilter={tableOutcomeFilter}
            onTableOutcomeFilterChange={setTableOutcomeFilter}
            sortBy={sortBy}
            sortDir={sortDir}
            onSortHeader={handleSortHeader}
            onOpenTrace={openTrace}
          />
        </div>
      )}
    </div>
  );
}

export default OperatorDashboardApp;
