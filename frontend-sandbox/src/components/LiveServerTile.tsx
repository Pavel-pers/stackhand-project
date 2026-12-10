import type { KeyboardEvent } from "react";
import type { ServerSandboxConfig } from "../api/types";
import {
  getLoggerModeLabel,
  getRussianHostRole,
  validateServerLocal,
} from "../utils/sandbox";

export interface LiveServerTileProps {
  server: ServerSandboxConfig;
  modified: boolean;
  onConfigure: (hostName: string) => void;
}

export function LiveServerTile({
  server,
  modified,
  onConfigure,
}: LiveServerTileProps) {
  const isVirtual = server.host_kind === "virtual_target";
  const localErrors = validateServerLocal(server);
  const runningContainers = server.live_state.docker.containers.filter(
    (c) => c.status === "running",
  ).length;
  const totalContainers = server.live_state.docker.containers.length;
  const russianRole = getRussianHostRole(server);

  const displayName =
    server.passport.server_name &&
    server.passport.server_name !== server.host_name
      ? `${server.host_name} (${server.passport.server_name})`
      : server.host_name;

  const handleTileKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.target !== event.currentTarget) {
      return;
    }
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onConfigure(server.host_name);
    }
  };

  return (
    <article
      className={`sb-tile sb-tile--interactive ${modified ? "sb-tile--modified" : ""} ${
        isVirtual ? "sb-tile--virtual" : ""
      }`}
      role="button"
      tabIndex={0}
      aria-label={`Настроить сервер ${server.host_name}`}
      onClick={() => onConfigure(server.host_name)}
      onKeyDown={handleTileKeyDown}
      data-testid={`server-tile-${server.host_name}`}
    >
      <div className="sb-tile__header">
        <div className="sb-tile__identity">
          <div className="sb-tile__name-row">
            <h3 className="sb-tile__name">{displayName}</h3>
            {modified && (
              <span
                className="sb-pill sb-pill--modified"
                data-testid={`modified-badge-${server.host_name}`}
              >
                Изменён
              </span>
            )}
            {localErrors.length > 0 && (
              <span
                className="sb-pill sb-pill--danger"
                title={localErrors.join("\n")}
              >
                Ошибки: {localErrors.length}
              </span>
            )}
          </div>
          <code className="sb-tile__ip">{server.ip}</code>
        </div>

        <div className="sb-tile__badges">
          {isVirtual && (
            <span className="sb-pill sb-pill--virtual">
              Виртуальная цель (stand_wg)
            </span>
          )}
          <span
            className={`sb-pill ${
              server.authorized_in_stackhand
                ? "sb-pill--authorized"
                : "sb-pill--unknown"
            }`}
          >
            {server.authorized_in_stackhand ? "В Stackhand" : "Неизвестен"}
          </span>
        </div>
      </div>

      <p className="sb-tile__desc">
        {server.passport.short_desc || russianRole}
      </p>

      <div className="sb-tile__tags" aria-label="Теги паспорта">
        {server.passport.tags.map((tag) => (
          <span
            key={tag}
            className={`sb-tag-chip ${
              tag.startsWith("unsupported:") ? "sb-tag-chip--unsupported" : ""
            }`}
          >
            {tag}
          </span>
        ))}
      </div>

      <div className="sb-tile__metrics">
        <span
          className={`sb-logger-pill sb-logger-pill--${server.history_state.logger_mode}`}
          title={`Режим логгера: ${server.history_state.logger_mode}`}
        >
          Логгер: {getLoggerModeLabel(server.history_state.logger_mode)}
        </span>

        {!isVirtual && (
          <span
            className={`sb-metric-chip ${
              server.live_state.host.load_worker_enabled
                ? "sb-metric-chip--active-load"
                : "sb-metric-chip--muted"
            }`}
            data-testid={`load-badge-${server.host_name}`}
          >
            {server.live_state.host.load_worker_enabled
              ? `Воркер: CPU ${Math.round(server.live_state.host.cpu_pct)}% · RAM ${Math.round(server.live_state.host.ram_pct)}%`
              : "Нагрузка: штатно"}
          </span>
        )}

        {!isVirtual && server.live_state.web.enabled && (
          <span className="sb-metric-chip">
            {server.live_state.web.server_type}{" "}
            {server.live_state.web.service_running
              ? `HTTP ${server.live_state.web.http_status_code}`
              : "остановлен"}
            {server.live_state.web.tls_enabled
              ? ` · TLS ${server.live_state.web.cert_remaining_days}д`
              : ""}
          </span>
        )}

        {!isVirtual && server.live_state.docker.enabled && (
          <span className="sb-metric-chip">
            Docker: {runningContainers}/{totalContainers}
          </span>
        )}

        {!isVirtual &&
          !server.live_state.docker.enabled &&
          server.live_state.docker.docker_dir_marker_only && (
            <span className="sb-metric-chip sb-metric-chip--warn">
              маркер /var/lib/docker
            </span>
          )}
      </div>

      <div className="sb-tile__footer">
        <span
          className="sb-tile__role"
          title={russianRole}
          data-testid={`tile-role-${server.host_name}`}
        >
          {russianRole}
        </span>
        <button
          type="button"
          className="sb-btn sb-btn--secondary sb-btn--sm"
          onClick={(e) => {
            e.stopPropagation();
            onConfigure(server.host_name);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.stopPropagation();
            }
          }}
          data-testid={`configure-${server.host_name}`}
        >
          Настроить
        </button>
      </div>
    </article>
  );
}
