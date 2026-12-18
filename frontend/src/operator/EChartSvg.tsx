import React, { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { BarChart, ScatterChart } from "echarts/charts";
import type { BarSeriesOption, ScatterSeriesOption } from "echarts/charts";
import { GridComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import type {
  GridComponentOption,
  MarkLineComponentOption,
  TooltipComponentOption,
} from "echarts/components";
import { SVGRenderer } from "echarts/renderers";

echarts.use([
  BarChart,
  ScatterChart,
  GridComponent,
  TooltipComponent,
  MarkLineComponent,
  SVGRenderer,
]);

export type OperatorChartOption = echarts.ComposeOption<
  | BarSeriesOption
  | ScatterSeriesOption
  | GridComponentOption
  | TooltipComponentOption
  | MarkLineComponentOption
>;

export interface EChartClickPayload {
  data: unknown;
  seriesName?: string | undefined;
  dataIndex?: number | undefined;
}

export interface EChartSvgProps {
  option: OperatorChartOption;
  height?: number;
  ariaLabel: string;
  testId?: string;
  onDataClick?: (payload: EChartClickPayload) => void;
}

export function EChartSvg({
  option,
  height = 240,
  ariaLabel,
  testId,
  onDataClick,
}: EChartSvgProps): React.ReactElement {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const clickHandlerRef = useRef<typeof onDataClick>(onDataClick);

  useEffect(() => {
    clickHandlerRef.current = onDataClick;
  }, [onDataClick]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) {
      return;
    }

    const chart = echarts.init(el, undefined, { renderer: "svg" });
    chartRef.current = chart;

    const handleClick = (params: {
      data?: unknown;
      seriesName?: string;
      dataIndex?: number;
    }): void => {
      const cb = clickHandlerRef.current;
      if (cb) {
        cb({
          data: params.data,
          seriesName: params.seriesName,
          dataIndex: params.dataIndex,
        });
      }
    };

    chart.on("click", handleClick);

    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(() => {
        chart.resize();
      });
      observer.observe(el);
    }

    return () => {
      if (observer) {
        observer.disconnect();
      }
      chart.off("click", handleClick);
      chart.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) {
      return;
    }
    chart.setOption(option, { notMerge: true });
  }, [option]);

  return (
    <div
      ref={containerRef}
      className="op-chart-canvas"
      style={{ height: `${height}px`, width: "100%" }}
      role="img"
      aria-label={ariaLabel}
      data-testid={testId}
    />
  );
}
