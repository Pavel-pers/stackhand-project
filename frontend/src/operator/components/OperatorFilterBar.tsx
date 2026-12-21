import React from "react";

import type { OperatorPathFilter } from "../types";

export type PeriodPreset = "all" | "24h" | "7d" | "30d" | "custom";

export function computePresetBounds(preset: PeriodPreset): { fromUtc: string; toUtc: string } {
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

export interface OperatorFilterBarProps {
  preset: PeriodPreset;
  fromUtc: string;
  toUtc: string;
  pathFilter: OperatorPathFilter;
  seriesFilter: string;
  buildHashFilter: string;
  includeEvalMixed: boolean;
  isEvalEnv: boolean;
  loading: boolean;
  onSelectPreset: (preset: PeriodPreset) => void;
  onFromUtcChange: (value: string) => void;
  onToUtcChange: (value: string) => void;
  onPathFilterChange: (value: OperatorPathFilter) => void;
  onSeriesFilterChange: (value: string) => void;
  onBuildHashFilterChange: (value: string) => void;
  onIncludeEvalMixedChange: (checked: boolean) => void;
  onApply: () => void;
}

export function OperatorFilterBar({
  preset,
  fromUtc,
  toUtc,
  pathFilter,
  seriesFilter,
  buildHashFilter,
  includeEvalMixed,
  isEvalEnv,
  loading,
  onSelectPreset,
  onFromUtcChange,
  onToUtcChange,
  onPathFilterChange,
  onSeriesFilterChange,
  onBuildHashFilterChange,
  onIncludeEvalMixedChange,
  onApply,
}: OperatorFilterBarProps): React.ReactElement {
  return (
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
              onClick={() => onSelectPreset(key)}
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
          onChange={(e) => onFromUtcChange(e.target.value)}
        />
      </label>

      <label className="op-filter-group">
        <span className="op-filter-label">До (UTC ISO, искл.)</span>
        <input
          type="text"
          className="op-input op-mono"
          placeholder="2026-12-31T00:00:00Z"
          value={toUtc}
          onChange={(e) => onToUtcChange(e.target.value)}
        />
      </label>

      <label className="op-filter-group">
        <span className="op-filter-label">Путь</span>
        <select
          className="op-select"
          value={pathFilter}
          onChange={(e) => onPathFilterChange(e.target.value as OperatorPathFilter)}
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
          onChange={(e) => onSeriesFilterChange(e.target.value)}
        />
      </label>

      <label className="op-filter-group">
        <span className="op-filter-label">Сборка (hash)</span>
        <input
          type="text"
          className="op-input op-mono"
          placeholder="build_hash"
          value={buildHashFilter}
          onChange={(e) => onBuildHashFilterChange(e.target.value)}
        />
      </label>

      {isEvalEnv && (
        <label className="op-checkbox-label">
          <input
            type="checkbox"
            checked={includeEvalMixed}
            onChange={(e) => onIncludeEvalMixedChange(e.target.checked)}
          />
          <span>Смешанные задачи eval</span>
        </label>
      )}

      <button
        type="button"
        className="sh-btn sh-secondary"
        data-testid="operator-apply-filters-btn"
        disabled={loading}
        onClick={onApply}
      >
        Применить
      </button>
    </section>
  );
}
