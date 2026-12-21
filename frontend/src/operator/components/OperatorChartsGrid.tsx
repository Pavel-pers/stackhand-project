import React, { useCallback, useMemo } from "react";

import {
  buildLatencyChartOption,
  buildStepsChartOption,
  buildToolsChartOption,
} from "../chartOptions";
import { EChartSvg, type EChartClickPayload } from "../EChartSvg";
import { fmtNum } from "../formatters";
import { extractTraceIdFromClickData } from "../routing";
import type { OperatorOverviewResponse, OperatorRequestItem } from "../types";

export interface OperatorChartsGridProps {
  overview: OperatorOverviewResponse;
  requests: OperatorRequestItem[];
  onOpenTrace: (traceId: string) => void;
}

export function OperatorChartsGrid({
  overview,
  requests,
  onOpenTrace,
}: OperatorChartsGridProps): React.ReactElement {
  const stepsChartOption = useMemo(() => buildStepsChartOption(overview), [overview]);
  const latencyChartOption = useMemo(
    () => buildLatencyChartOption(overview, requests),
    [overview, requests],
  );
  const toolsChartOption = useMemo(() => buildToolsChartOption(overview), [overview]);

  const handleChartDataClick = useCallback(
    (payload: EChartClickPayload): void => {
      const tid = extractTraceIdFromClickData(payload.data);
      if (tid) {
        onOpenTrace(tid);
      }
    },
    [onOpenTrace],
  );

  return (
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
                onClick={() => onOpenTrace(ex.trace_id)}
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
                onClick={() => onOpenTrace(ex.trace_id)}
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
  );
}
