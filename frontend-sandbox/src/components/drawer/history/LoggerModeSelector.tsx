import type { HistoryStateConfig, LoggerMode } from "../../../api/types";
import {
  ALL_17_TYPE_A_SOURCES,
  LOGGER_MODE_OPTIONS,
  formatRelativeHoursAgo,
} from "../../../utils/sandbox";

export interface LoggerModeSelectorProps {
  hostName: string;
  history: HistoryStateConfig;
  disabled: boolean;
  onUpdateHistory: (
    updater: (curr: HistoryStateConfig) => HistoryStateConfig,
  ) => void;
}

export function LoggerModeSelector({
  hostName,
  history,
  disabled,
  onUpdateHistory,
}: LoggerModeSelectorProps) {
  const toggleDeniedSource = (src: string) => {
    const exists = history.permission_denied_sources.includes(src);
    onUpdateHistory((curr) => ({
      ...curr,
      permission_denied_sources: exists
        ? curr.permission_denied_sources.filter((s) => s !== src)
        : [...curr.permission_denied_sources, src],
    }));
  };

  return (
    <fieldset
      className="sb-fieldset sb-logger-fieldset"
      disabled={disabled}
    >
      <legend className="sb-subhead">
        Режим логгера Type A (<code>logger_mode</code>)
      </legend>

      <div
        className="sb-logger-grid"
        role="radiogroup"
        aria-label="Режим логгера"
        data-testid="logger-mode-group"
      >
        {LOGGER_MODE_OPTIONS.map((opt) => {
          const selected = history.logger_mode === opt.value;
          return (
            <label
              key={opt.value}
              className={`sb-logger-card ${
                selected ? "sb-logger-card--selected" : ""
              }`}
              data-testid={`logger-mode-${opt.value}`}
            >
              <input
                type="radio"
                name={`logger-mode-${hostName}`}
                value={opt.value}
                checked={selected}
                onChange={() =>
                  onUpdateHistory((curr) => ({
                    ...curr,
                    logger_mode: opt.value as LoggerMode,
                  }))
                }
              />
              <div className="sb-logger-card__body">
                <div className="sb-logger-card__title">{opt.label}</div>
                <div className="sb-logger-card__desc">{opt.description}</div>
              </div>
            </label>
          );
        })}
      </div>

      {history.logger_mode === "stale" && (
        <div className="sb-conditional-box" data-testid="stale-hours-box">
          <div className="sb-field">
            <div className="sb-field__label-row">
              <label
                htmlFor="history-stale-hours"
                className="sb-label sb-label--sm"
              >
                Устаревание журнала (<code>stale_hours</code>)
              </label>
              <span className="sb-rel-time" data-testid="stale-hours-relative">
                Последняя запись: {formatRelativeHoursAgo(history.stale_hours)}
              </span>
            </div>
            <input
              id="history-stale-hours"
              type="number"
              min={0.5}
              step={0.5}
              className="sb-input"
              value={history.stale_hours}
              onChange={(e) =>
                onUpdateHistory((curr) => ({
                  ...curr,
                  stale_hours: Math.max(0.5, Number(e.target.value) || 1),
                }))
              }
            />
          </div>
        </div>
      )}

      {history.logger_mode === "permission_denied" && (
        <div
          className="sb-conditional-box"
          data-testid="permission-denied-sources-box"
        >
          <div className="sb-label sb-label--sm">
            Источники Type A без прав чтения для <code>evalbot</code> (
            {history.permission_denied_sources.length} выбрано):
          </div>
          <div className="sb-source-chips">
            {ALL_17_TYPE_A_SOURCES.map((meta) => {
              const checked = history.permission_denied_sources.includes(
                meta.src,
              );
              return (
                <label
                  key={meta.src}
                  className={`sb-source-chip ${
                    checked ? "sb-source-chip--active" : ""
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => toggleDeniedSource(meta.src)}
                  />
                  <span>{meta.src}</span>
                </label>
              );
            })}
          </div>
        </div>
      )}

      {(history.logger_mode === "absent" ||
        history.logger_mode === "empty") && (
        <p className="sb-muted-note">
          В режиме <code>{history.logger_mode}</code> исторические файлы не
          генерируются; параметры ниже сохраняются в черновике при переключении
          на синтетику.
        </p>
      )}
    </fieldset>
  );
}
