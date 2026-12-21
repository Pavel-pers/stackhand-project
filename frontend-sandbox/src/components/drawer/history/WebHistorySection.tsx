import type {
  HandleMatrixEntry,
  ServerSandboxConfig,
  WebErrorHistoryEntry,
  WebHistoryState,
  WebProbeOutageEntry,
} from "../../../api/types";
import { formatRelativeHoursAgo } from "../../../utils/sandbox";
import { HandleChips } from "../HandleChips";

export interface WebHistorySectionProps {
  web: WebHistoryState;
  capabilities: ServerSandboxConfig["capabilities"];
  handles: HandleMatrixEntry[];
  disabled: boolean;
  onChangeWeb: (patch: Partial<WebHistoryState>) => void;
}

export function WebHistorySection({
  web,
  capabilities,
  handles,
  disabled,
  onChangeWeb,
}: WebHistorySectionProps) {
  return (
    <>
      <HandleChips entries={handles} variant="history" />

      {!capabilities.supports_web && (
        <div className="sb-disabled-callout" role="note">
          {capabilities.disabled_reasons.web ||
            "На данном VPS отсутствует веб-сервер."}
        </div>
      )}

      <fieldset className="sb-fieldset" disabled={disabled}>
        <div className="sb-grid-2">
          <div className="sb-field">
            <label htmlFor="hist-probe-rate" className="sb-label sb-label--sm">
              Успешность проб (%)
            </label>
            <input
              id="hist-probe-rate"
              type="number"
              min={0}
              max={100}
              className="sb-input"
              value={web.probe_success_rate_pct}
              onChange={(e) =>
                onChangeWeb({
                  probe_success_rate_pct: Math.min(
                    100,
                    Math.max(0, Number(e.target.value) || 0),
                  ),
                })
              }
            />
          </div>
          <div className="sb-field">
            <label htmlFor="hist-probe-lat" className="sb-label sb-label--sm">
              Средняя задержка (мс)
            </label>
            <input
              id="hist-probe-lat"
              type="number"
              min={0}
              className="sb-input"
              value={web.probe_avg_latency_ms}
              onChange={(e) =>
                onChangeWeb({
                  probe_avg_latency_ms: Math.max(
                    0,
                    Number(e.target.value) || 0,
                  ),
                })
              }
            />
          </div>
        </div>

        <div className="sb-subpanel">
          <div className="sb-subpanel__head">
            <span className="sb-label sb-label--sm">
              HTTP-ошибки ({web.error_events.length})
            </span>
            <button
              type="button"
              className="sb-btn sb-btn--ghost sb-btn--xs"
              onClick={() => {
                const ev: WebErrorHistoryEntry = {
                  status_code: 502,
                  count: 14,
                  top_url: "/checkout",
                  first_hours_ago: 3,
                  last_hours_ago: 0.5,
                };
                onChangeWeb({
                  error_events: [...web.error_events, ev],
                });
              }}
            >
              + HTTP-ошибка
            </button>
          </div>
          {web.error_events.map((ev, idx) => (
            <div key={idx} className="sb-inline-row sb-inline-row--wrap">
              <input
                type="number"
                min={400}
                max={599}
                className="sb-input sb-input--xs"
                value={ev.status_code}
                onChange={(e) => {
                  const next = web.error_events.map((item, i) =>
                    i === idx
                      ? {
                          ...item,
                          status_code: Number(e.target.value) || 502,
                        }
                      : item,
                  );
                  onChangeWeb({ error_events: next });
                }}
              />
              <input
                type="text"
                className="sb-input sb-input--sm sb-flex-1"
                value={ev.top_url}
                onChange={(e) => {
                  const next = web.error_events.map((item, i) =>
                    i === idx ? { ...item, top_url: e.target.value } : item,
                  );
                  onChangeWeb({ error_events: next });
                }}
              />
              <span className="sb-rel-time">
                {formatRelativeHoursAgo(ev.first_hours_ago)}
              </span>
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={() =>
                  onChangeWeb({
                    error_events: web.error_events.filter((_, i) => i !== idx),
                  })
                }
              >
                ×
              </button>
            </div>
          ))}
        </div>

        <div className="sb-subpanel">
          <div className="sb-subpanel__head">
            <span className="sb-label sb-label--sm">
              Провалы HTTP-проб ({web.probe_outages.length})
            </span>
            <button
              type="button"
              className="sb-btn sb-btn--ghost sb-btn--xs"
              onClick={() => {
                const out: WebProbeOutageEntry = {
                  hours_ago: 2,
                  duration_minutes: 15,
                  status_code: 503,
                };
                onChangeWeb({
                  probe_outages: [...web.probe_outages, out],
                });
              }}
            >
              + Провал пробы
            </button>
          </div>
          {web.probe_outages.map((out, idx) => (
            <div key={idx} className="sb-inline-row sb-inline-row--wrap">
              <span className="sb-rel-time">
                {formatRelativeHoursAgo(out.hours_ago)}
              </span>
              <span className="sb-unit">
                {out.duration_minutes} мин · HTTP {out.status_code}
              </span>
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={() =>
                  onChangeWeb({
                    probe_outages: web.probe_outages.filter(
                      (_, i) => i !== idx,
                    ),
                  })
                }
              >
                ×
              </button>
            </div>
          ))}
        </div>
      </fieldset>
    </>
  );
}
