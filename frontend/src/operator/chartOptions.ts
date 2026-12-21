import type { OperatorChartOption } from "./EChartSvg";
import type { OperatorOverviewResponse, OperatorRequestItem } from "./types";

/**
 * Chart 1: Steps distribution & P95 tail exemplars (NO trace_id in axis labels!).
 */
export function buildStepsChartOption(
  overview: OperatorOverviewResponse | null,
): OperatorChartOption {
  const dist = overview?.steps.distribution ?? [];
  const p95 = overview?.steps.p95 ?? null;
  const categories = dist.map((b) => String(b.steps));
  const barData = dist.map((b) => ({
    value: b.count,
    steps: b.steps,
    trace_id: b.trace_ids[0] ?? null,
    trace_ids: b.trace_ids,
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
}

/**
 * Chart 2: Task e2e latencies (seconds) & P95 markLine (NO trace_id in axis labels!).
 */
export function buildLatencyChartOption(
  overview: OperatorOverviewResponse | null,
  requests: OperatorRequestItem[],
): OperatorChartOption {
  const p95s = overview?.latencies.task_e2e.p95_s ?? null;
  const measured = requests.filter((r) => r.duration_ms !== null);
  const points = measured.map((r, idx) => {
    const durS = Number(((r.duration_ms ?? 0) / 1000).toFixed(3));
    const isTail = p95s !== null && durS >= p95s;
    return {
      value: [idx + 1, durS],
      trace_id: r.trace_id,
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
          data?: {
            value?: [number, number];
            path?: string;
            steps?: number;
            waitS?: number | null;
          };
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
}

/**
 * Chart 3: Tool execution outcomes by tool_class.
 */
export function buildToolsChartOption(
  overview: OperatorOverviewResponse | null,
): OperatorChartOption {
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
      {
        name: "interrupted",
        type: "bar",
        stack: "tools",
        data: intData,
        itemStyle: { color: "#d18f1b" },
      },
      {
        name: "rejected",
        type: "bar",
        stack: "tools",
        data: rejData,
        itemStyle: { color: "#65758a" },
      },
    ],
  };
}
