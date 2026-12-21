import type {
  HandleMatrixEntry,
  ServerSandboxConfig,
  UnsupportedLiveState,
} from "../../../api/types";
import { HandleChips } from "../HandleChips";

export interface UnsupportedLiveSectionProps {
  unsupported: UnsupportedLiveState;
  capabilities: ServerSandboxConfig["capabilities"];
  handles: HandleMatrixEntry[];
  disabled: boolean;
  oneCDisabled: boolean;
  onChange: (patch: Partial<UnsupportedLiveState>) => void;
}

export function UnsupportedLiveSection({
  unsupported,
  capabilities,
  handles,
  disabled,
  oneCDisabled,
  onChange,
}: UnsupportedLiveSectionProps) {
  return (
    <>
      <HandleChips entries={handles} />

      <fieldset className="sb-fieldset" disabled={disabled}>
        <div className="sb-grid-2">
          <div className="sb-field">
            <label htmlFor="live-db-engine" className="sb-label sb-label--sm">
              СУБД на хосте
            </label>
            <select
              id="live-db-engine"
              className="sb-select"
              value={unsupported.db_engine}
              onChange={(e) =>
                onChange({
                  db_engine: e.target.value as UnsupportedLiveState["db_engine"],
                })
              }
            >
              <option value="none">Нет (none)</option>
              <option value="mariadb">MariaDB</option>
              <option value="postgresql">PostgreSQL</option>
            </select>
          </div>

          <div className="sb-field sb-field--checkbox-end">
            <label className="sb-checkbox-label">
              <input
                type="checkbox"
                checked={unsupported.db_service_running}
                disabled={unsupported.db_engine === "none"}
                onChange={(e) =>
                  onChange({
                    db_service_running: e.target.checked,
                  })
                }
              />
              Служба СУБД активна
            </label>
          </div>
        </div>

        <div className="sb-field">
          <label className="sb-checkbox-label">
            <input
              type="checkbox"
              checked={unsupported.one_c_enabled}
              disabled={oneCDisabled}
              onChange={(e) =>
                onChange({
                  one_c_enabled: e.target.checked,
                  one_c_service_running: e.target.checked,
                })
              }
            />
            Кластер 1С:Предприятие активен
          </label>
          {!capabilities.supports_1c && capabilities.disabled_reasons["1c"] && (
            <p className="sb-muted-note">
              {capabilities.disabled_reasons["1c"]}
            </p>
          )}
        </div>

        <div className="sb-field">
          <label htmlFor="live-extra-markers" className="sb-label sb-label--sm">
            Дополнительные маркеры (через запятую)
          </label>
          <input
            id="live-extra-markers"
            type="text"
            className="sb-input"
            value={unsupported.extra_markers.join(", ")}
            placeholder="unsupported:provider-hv"
            onChange={(e) =>
              onChange({
                extra_markers: e.target.value
                  .split(",")
                  .map((s) => s.trim())
                  .filter(Boolean),
              })
            }
          />
        </div>
      </fieldset>
    </>
  );
}
