import React, { useState } from "react";

import {
  REQUESTS_OUTCOME_LEGEND_ITEMS,
  REQUESTS_PATH_LEGEND_ITEMS,
  TRACE_ENUM_LEGEND_SECTIONS,
  lookupOutcomeEnum,
  lookupPathEnum,
  type OperatorEnumTone,
  type OperatorLegendItem,
} from "./enums";

function toneClass(tone: OperatorEnumTone): string {
  switch (tone) {
    case "ok":
      return "op-enum-tone-ok";
    case "warn":
      return "op-enum-tone-warn";
    case "fail":
      return "op-enum-tone-fail";
    case "info":
      return "op-enum-tone-info";
    case "neutral":
      return "op-enum-tone-neutral";
  }
}

export function OutcomeEnumPill({
  value,
  compact = false,
  toneOverride,
  shortRuOverride,
  titleOverride,
}: {
  value: string;
  compact?: boolean;
  toneOverride?: OperatorEnumTone;
  shortRuOverride?: string | null;
  titleOverride?: string;
}): React.ReactElement {
  const meta = lookupOutcomeEnum(value);
  const effectiveTone = toneOverride ?? meta.tone;
  const effectiveShortRu = shortRuOverride !== undefined ? shortRuOverride : meta.shortRu;
  const effectiveTitle = titleOverride ?? `${meta.code}: ${meta.descriptionRu}`;
  return (
    <span
      className={`op-enum-pill ${toneClass(effectiveTone)}${compact ? " op-enum-pill-stacked" : ""}`}
      title={effectiveTitle}
      data-enum-code={meta.code}
      data-enum-tone={effectiveTone}
    >
      <span className="op-enum-code op-mono">{meta.code}</span>
      {effectiveShortRu && <span className="op-enum-ru">{effectiveShortRu}</span>}
    </span>
  );
}

export function PathEnumPill({ value }: { value: string }): React.ReactElement {
  const meta = lookupPathEnum(value);
  return (
    <span
      className={`op-enum-pill op-enum-pill-inline ${toneClass(meta.tone)}`}
      title={`${meta.code}: ${meta.descriptionRu}`}
      data-enum-code={meta.code}
    >
      <span className="op-enum-code op-mono">{meta.code}</span>
      {meta.shortRu && <span className="op-enum-ru">{meta.shortRu}</span>}
    </span>
  );
}

function LegendChip({ item }: { item: OperatorLegendItem }): React.ReactElement {
  return (
    <span className="op-legend-entry">
      <span className={`op-legend-code op-mono ${toneClass(item.tone)}`}>
        {item.codes.join(" / ")}
      </span>
      <span className="op-legend-desc">{item.descriptionRu}</span>
    </span>
  );
}

export function RequestsEnumLegend(): React.ReactElement {
  return (
    <section
      className="op-legend-card op-legend-requests"
      aria-label="Справочник обозначений таблицы задач"
      data-testid="requests-enum-legend"
    >
      <div className="op-legend-row">
        <span className="op-legend-row-label">
          Путь <span className="op-mono">(path)</span>
        </span>
        <div className="op-legend-items">
          {REQUESTS_PATH_LEGEND_ITEMS.map((item) => (
            <LegendChip key={item.codes.join("/")} item={item} />
          ))}
        </div>
      </div>
      <div className="op-legend-row">
        <span className="op-legend-row-label">
          Исход <span className="op-mono">(outcome)</span>
        </span>
        <div className="op-legend-items">
          {REQUESTS_OUTCOME_LEGEND_ITEMS.map((item) => (
            <LegendChip key={item.codes.join("/")} item={item} />
          ))}
        </div>
      </div>
    </section>
  );
}

export function TraceEnumLegend(): React.ReactElement {
  const [expanded, setExpanded] = useState<boolean>(true);

  return (
    <section
      className="op-legend-card op-legend-trace"
      aria-label="Справочник статусов и переходов трейса"
      data-testid="trace-enum-legend"
    >
      <div className="op-legend-trace-header">
        <span className="op-legend-trace-title">
          Справочник статусов и переходов
          {!expanded && (
            <span className="op-legend-trace-collapsed-hint op-mono">
              {" "}
              · turn / model / tool / ssh / add.step / session
            </span>
          )}
        </span>
        <button
          type="button"
          className="op-legend-toggle-btn"
          aria-expanded={expanded}
          data-testid="trace-enum-legend-toggle"
          onClick={() => setExpanded((prev) => !prev)}
        >
          <span className="op-chevron" aria-hidden="true">
            {expanded ? "▾" : "▸"}
          </span>
          <span>{expanded ? "Свернуть справку" : "Показать справку"}</span>
        </button>
      </div>
      {expanded && (
        <div className="op-legend-trace-grid" data-testid="trace-enum-legend-body">
          {TRACE_ENUM_LEGEND_SECTIONS.map((sec) => (
            <div key={sec.id} className="op-legend-col" data-testid={`trace-legend-${sec.id}`}>
              <div className="op-legend-col-head">
                <span className="op-legend-col-title">{sec.title}</span>
                <span className="op-legend-col-sub op-mono">{sec.subtitle}</span>
              </div>
              <ul className="op-legend-list">
                {sec.items.map((item) => (
                  <li key={item.codes.join("/")} className="op-legend-list-item">
                    <span className={`op-legend-code op-mono ${toneClass(item.tone)}`}>
                      {item.codes.join(" / ")}
                    </span>
                    <span className="op-legend-desc">{item.descriptionRu}</span>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
