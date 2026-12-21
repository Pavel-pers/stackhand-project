import type {
  HandleMatrixEntry,
  ServerSandboxConfig,
  WebAccessLogEntry,
  WebLiveState,
} from "../../../api/types";
import { HandleChips } from "../HandleChips";

export interface WebLiveSectionProps {
  web: WebLiveState;
  capabilities: ServerSandboxConfig["capabilities"];
  handles: HandleMatrixEntry[];
  disabled: boolean;
  onChange: (patch: Partial<WebLiveState>) => void;
}

export function WebLiveSection({
  web,
  capabilities,
  handles,
  disabled,
  onChange,
}: WebLiveSectionProps) {
  return (
    <>
      <HandleChips entries={handles} />

      {!capabilities.supports_web && (
        <div
          className="sb-disabled-callout"
          role="note"
          data-testid="live-web-disabled-reason"
        >
          {capabilities.disabled_reasons.web ||
            "На данном VPS отсутствует веб-сервер Nginx/Apache."}
        </div>
      )}

      <fieldset
        className="sb-fieldset"
        disabled={disabled}
        data-testid="live-web-fieldset"
      >
        <div className="sb-grid-2">
          <label className="sb-checkbox-label">
            <input
              type="checkbox"
              checked={web.service_running}
              onChange={(e) => onChange({ service_running: e.target.checked })}
            />
            Служба {web.server_type} запущена
          </label>
          <label className="sb-checkbox-label">
            <input
              type="checkbox"
              checked={web.tls_enabled}
              onChange={(e) => onChange({ tls_enabled: e.target.checked })}
            />
            Включён HTTPS / TLS-сертификат
          </label>
        </div>

        <div className="sb-grid-3">
          <div className="sb-field">
            <label htmlFor="live-web-status" className="sb-label sb-label--sm">
              HTTP статус
            </label>
            <input
              id="live-web-status"
              type="number"
              min={100}
              max={599}
              className="sb-input"
              value={web.http_status_code}
              onChange={(e) =>
                onChange({
                  http_status_code: Number(e.target.value) || 200,
                })
              }
            />
          </div>
          <div className="sb-field">
            <label htmlFor="live-web-delay" className="sb-label sb-label--sm">
              Задержка (мс)
            </label>
            <input
              id="live-web-delay"
              type="number"
              min={0}
              className="sb-input"
              value={web.response_delay_ms}
              onChange={(e) =>
                onChange({
                  response_delay_ms: Math.max(0, Number(e.target.value) || 0),
                })
              }
            />
          </div>
          <div className="sb-field">
            <label htmlFor="live-cert-days" className="sb-label sb-label--sm">
              Сертификат (остаток дней)
            </label>
            <input
              id="live-cert-days"
              type="number"
              min={-365}
              className="sb-input"
              value={web.cert_remaining_days}
              onChange={(e) =>
                onChange({
                  cert_remaining_days: Number(e.target.value) || 0,
                })
              }
            />
          </div>
        </div>

        <div className="sb-subpanel">
          <div className="sb-subpanel__head">
            <span className="sb-label sb-label--sm">
              Записи access-журнала (<code>web.access_excerpt</code>)
            </span>
            <div className="sb-inline-actions">
              <label className="sb-checkbox-label sb-checkbox-label--compact">
                <input
                  type="checkbox"
                  checked={web.access_log_unreadable}
                  onChange={(e) =>
                    onChange({ access_log_unreadable: e.target.checked })
                  }
                />
                permission_denied
              </label>
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={() => {
                  const row: WebAccessLogEntry = {
                    offset_minutes_ago: 5,
                    client_ip: "198.51.100.10",
                    method: "GET",
                    url: "/api/order",
                    status_code: 502,
                    count: 10,
                  };
                  onChange({
                    access_log_entries: [...web.access_log_entries, row],
                  });
                }}
              >
                + Запись
              </button>
            </div>
          </div>
          {web.access_log_entries.map((entry, idx) => (
            <div key={idx} className="sb-inline-row sb-inline-row--wrap">
              <input
                type="text"
                className="sb-input sb-input--sm sb-flex-1"
                value={entry.url}
                onChange={(e) => {
                  const next = web.access_log_entries.map((item, i) =>
                    i === idx ? { ...item, url: e.target.value } : item,
                  );
                  onChange({ access_log_entries: next });
                }}
              />
              <input
                type="number"
                min={100}
                max={599}
                className="sb-input sb-input--xs"
                value={entry.status_code}
                onChange={(e) => {
                  const next = web.access_log_entries.map((item, i) =>
                    i === idx
                      ? { ...item, status_code: Number(e.target.value) || 200 }
                      : item,
                  );
                  onChange({ access_log_entries: next });
                }}
              />
              <input
                type="number"
                min={1}
                className="sb-input sb-input--xs"
                value={entry.count}
                title="Количество запросов"
                onChange={(e) => {
                  const next = web.access_log_entries.map((item, i) =>
                    i === idx
                      ? {
                          ...item,
                          count: Math.max(1, Number(e.target.value) || 1),
                        }
                      : item,
                  );
                  onChange({ access_log_entries: next });
                }}
              />
              <span className="sb-unit">шт.</span>
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={() =>
                  onChange({
                    access_log_entries: web.access_log_entries.filter(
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
