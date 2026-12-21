import type {
  DockerEventHistoryEntry,
  DockerHistoryState,
  HandleMatrixEntry,
  ServerSandboxConfig,
} from "../../../api/types";
import { formatRelativeHoursAgo } from "../../../utils/sandbox";
import { HandleChips } from "../HandleChips";

export interface DockerHistorySectionProps {
  docker: DockerHistoryState;
  capabilities: ServerSandboxConfig["capabilities"];
  handles: HandleMatrixEntry[];
  disabled: boolean;
  onChangeDocker: (patch: Partial<DockerHistoryState>) => void;
}

export function DockerHistorySection({
  docker,
  capabilities,
  handles,
  disabled,
  onChangeDocker,
}: DockerHistorySectionProps) {
  return (
    <>
      <HandleChips entries={handles} variant="history" />

      {!capabilities.supports_docker && (
        <div
          className="sb-disabled-callout"
          role="note"
          data-testid="history-docker-disabled-reason"
        >
          {capabilities.disabled_reasons.docker ||
            "На данном VPS не установлен Docker Engine."}
        </div>
      )}

      <fieldset className="sb-fieldset" disabled={disabled}>
        <div className="sb-subpanel">
          <div className="sb-subpanel__head">
            <span className="sb-label sb-label--sm">
              Ресурсы контейнеров ({docker.container_resources.length})
            </span>
          </div>
          {docker.container_resources.map((res, idx) => (
            <div
              key={res.container}
              className="sb-inline-row sb-inline-row--wrap"
            >
              <code className="sb-container-name">{res.container}</code>
              <label className="sb-inline-num">
                CPU %
                <input
                  type="number"
                  min={0}
                  max={100}
                  className="sb-input sb-input--xs"
                  value={res.cpu_pct}
                  onChange={(e) => {
                    const next = docker.container_resources.map((r, i) =>
                      i === idx
                        ? {
                            ...r,
                            cpu_pct: Math.min(
                              100,
                              Math.max(0, Number(e.target.value) || 0),
                            ),
                          }
                        : r,
                    );
                    onChangeDocker({ container_resources: next });
                  }}
                />
              </label>
              <label className="sb-inline-num">
                RAM МБ
                <input
                  type="number"
                  min={0}
                  className="sb-input sb-input--xs"
                  value={res.mem_mb}
                  onChange={(e) => {
                    const next = docker.container_resources.map((r, i) =>
                      i === idx
                        ? {
                            ...r,
                            mem_mb: Math.max(0, Number(e.target.value) || 0),
                          }
                        : r,
                    );
                    onChangeDocker({ container_resources: next });
                  }}
                />
              </label>
            </div>
          ))}
        </div>

        <div className="sb-subpanel">
          <div className="sb-subpanel__head">
            <span className="sb-label sb-label--sm">
              События контейнеров ({docker.container_events.length})
            </span>
            <button
              type="button"
              className="sb-btn sb-btn--ghost sb-btn--xs"
              onClick={() => {
                const defaultName =
                  capabilities.default_containers[0] ?? "worker";
                const ev: DockerEventHistoryEntry = {
                  container: defaultName,
                  action: "oom",
                  restarts: 2,
                  exit_code: 137,
                  hours_ago: 1.5,
                };
                onChangeDocker({
                  container_events: [...docker.container_events, ev],
                });
              }}
            >
              + Событие
            </button>
          </div>
          {docker.container_events.map((ev, idx) => (
            <div key={idx} className="sb-inline-row sb-inline-row--wrap">
              <code className="sb-container-name">{ev.container}</code>
              <select
                className="sb-select sb-select--xs"
                value={ev.action}
                onChange={(e) => {
                  const next = docker.container_events.map((item, i) =>
                    i === idx
                      ? {
                          ...item,
                          action: e.target
                            .value as DockerEventHistoryEntry["action"],
                        }
                      : item,
                  );
                  onChangeDocker({ container_events: next });
                }}
              >
                <option value="oom">oom</option>
                <option value="die">die</option>
                <option value="restart">restart</option>
                <option value="stop">stop</option>
                <option value="start">start</option>
              </select>
              <span className="sb-rel-time">
                {formatRelativeHoursAgo(ev.hours_ago)}
              </span>
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={() =>
                  onChangeDocker({
                    container_events: docker.container_events.filter(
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
