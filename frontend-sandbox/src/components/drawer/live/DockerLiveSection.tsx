import type {
  DockerContainerLiveConfig,
  DockerLiveState,
  HandleMatrixEntry,
  ServerSandboxConfig,
} from "../../../api/types";
import { HandleChips } from "../HandleChips";

export interface DockerLiveSectionProps {
  docker: DockerLiveState;
  capabilities: ServerSandboxConfig["capabilities"];
  handles: HandleMatrixEntry[];
  engineDisabled: boolean;
  allowMarkerOnly: boolean;
  onChange: (patch: Partial<DockerLiveState>) => void;
}

export function DockerLiveSection({
  docker,
  capabilities,
  handles,
  engineDisabled,
  allowMarkerOnly,
  onChange,
}: DockerLiveSectionProps) {
  return (
    <>
      <HandleChips entries={handles} />

      {!capabilities.supports_docker && (
        <div
          className="sb-disabled-callout"
          role="note"
          data-testid="live-docker-disabled-reason"
        >
          {capabilities.disabled_reasons.docker ||
            "На данном VPS не установлен Docker Engine."}
        </div>
      )}

      {allowMarkerOnly && (
        <div className="sb-field">
          <label className="sb-checkbox-label">
            <input
              type="checkbox"
              checked={docker.docker_dir_marker_only}
              onChange={(e) =>
                onChange({ docker_dir_marker_only: e.target.checked })
              }
              data-testid="toggle-docker-dir-marker"
            />
            Остаток каталога <code>/var/lib/docker</code> без{" "}
            <code>docker.sock</code> (сценарий расхождения при осмотре)
          </label>
        </div>
      )}

      <fieldset
        className="sb-fieldset"
        disabled={engineDisabled}
        data-testid="live-docker-fieldset"
      >
        <label className="sb-checkbox-label">
          <input
            type="checkbox"
            checked={docker.daemon_running}
            onChange={(e) => onChange({ daemon_running: e.target.checked })}
          />
          Демон Docker Engine запущен
        </label>

        <div className="sb-subpanel">
          <div className="sb-subpanel__head">
            <span className="sb-label sb-label--sm">
              Контейнеры ({docker.containers.length})
            </span>
          </div>
          {docker.containers.length === 0 ? (
            <p className="sb-muted-note">Нет контейнеров на этом хосте.</p>
          ) : (
            docker.containers.map((container, idx) => (
              <div
                key={container.name}
                className="sb-inline-row sb-inline-row--wrap"
                data-testid={`docker-container-row-${container.name}`}
              >
                <code className="sb-container-name">{container.name}</code>
                <select
                  className="sb-select sb-select--sm"
                  value={container.status}
                  aria-label={`Статус контейнера ${container.name}`}
                  onChange={(e) => {
                    const nextStatus = e.target
                      .value as DockerContainerLiveConfig["status"];
                    const next = docker.containers.map((c, i) =>
                      i === idx
                        ? {
                            ...c,
                            status: nextStatus,
                            exit_code:
                              nextStatus === "exited" && c.exit_code === 0
                                ? 137
                                : nextStatus === "running"
                                  ? 0
                                  : c.exit_code,
                          }
                        : c,
                    );
                    onChange({ containers: next });
                  }}
                >
                  <option value="running">running</option>
                  <option value="exited">exited</option>
                  <option value="restarting">restarting</option>
                  <option value="paused">paused</option>
                </select>
                {container.status === "exited" && (
                  <input
                    type="number"
                    min={0}
                    max={255}
                    className="sb-input sb-input--xs"
                    value={container.exit_code}
                    title="Exit code"
                    onChange={(e) => {
                      const next = docker.containers.map((c, i) =>
                        i === idx
                          ? {
                              ...c,
                              exit_code: Math.min(
                                255,
                                Math.max(0, Number(e.target.value) || 0),
                              ),
                            }
                          : c,
                      );
                      onChange({ containers: next });
                    }}
                  />
                )}
              </div>
            ))
          )}
        </div>
      </fieldset>
    </>
  );
}
