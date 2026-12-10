import { useState } from "react";
import type {
  DockerContainerLiveConfig,
  HandleMatrixEntry,
  LiveCronJobConfig,
  LiveLogFileConfig,
  LivePathEntry,
  LiveServiceState,
  ServerSandboxConfig,
  WebAccessLogEntry,
} from "../../api/types";
import {
  MAX_PROCESS_NAME_BYTES,
  MAX_RAM_PCT,
  formatRelativeMinutesAgo,
  hasTagFamily,
  utf8ByteLength,
} from "../../utils/sandbox";

export interface LiveStateTabProps {
  server: ServerSandboxConfig;
  matrixEntries: HandleMatrixEntry[];
  onChange: (updated: ServerSandboxConfig) => void;
}

type SectionKey = "host" | "web" | "docker" | "ssh" | "unsupported";

function HandleChips({ entries }: { entries: HandleMatrixEntry[] }) {
  if (entries.length === 0) {
    return null;
  }
  return (
    <div className="sb-handle-chips" aria-label="Связанные ручки Group H">
      {entries.map((entry) => (
        <span
          key={entry.handle_name}
          className={`sb-handle-chip sb-handle-chip--${entry.kind}`}
          title={entry.summary_ru}
          data-testid={`handle-chip-${entry.handle_name}`}
        >
          {entry.handle_name}
        </span>
      ))}
    </div>
  );
}

export function LiveStateTab({
  server,
  matrixEntries,
  onChange,
}: LiveStateTabProps) {
  const tags = server.passport.tags;
  const hostInPassport = hasTagFamily(tags, "host");
  const webInPassport = hasTagFamily(tags, "web");
  const dockerInPassport = hasTagFamily(tags, "docker");
  const unsupportedInPassport = hasTagFamily(tags, "unsupported");

  const [openSections, setOpenSections] = useState<Record<SectionKey, boolean>>({
    host: hostInPassport,
    web: webInPassport,
    docker: dockerInPassport,
    ssh: hostInPassport,
    unsupported: unsupportedInPassport,
  });

  const toggleSection = (key: SectionKey) => {
    setOpenSections((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const liveDisabledAll =
    server.host_kind !== "live_vps" || !server.capabilities.supports_live_ssh;
  const liveDisabledReason =
    server.capabilities.disabled_reasons.live_ssh ||
    "Для данного хоста недоступны живые SSH-мутации.";

  const readonlyHandles = matrixEntries.filter(
    (e) => e.mutability === "read_only_host_fact" || e.ui_section === "readonly",
  );
  const liveHandles = matrixEntries.filter((e) => e.ui_section === "live");

  const hostHandles = liveHandles.filter(
    (e) =>
      e.tag === "host" &&
      e.handle_name !== "host.ssh_access" &&
      e.handle_name !== "insp.os_packages",
  );
  const webHandles = liveHandles.filter((e) => e.tag === "web");
  const dockerHandles = liveHandles.filter((e) => e.tag === "docker");
  const sshHandles = liveHandles.filter(
    (e) =>
      e.handle_name === "host.ssh_access" ||
      e.handle_name === "insp.account_rights" ||
      e.handle_name === "insp.path_check",
  );
  const unsupportedHandles = liveHandles.filter(
    (e) => e.handle_name === "insp.os_packages",
  );

  const live = server.live_state;
  const procBytes = utf8ByteLength(live.host.top_process_name.trim());
  const procTooLong = procBytes > MAX_PROCESS_NAME_BYTES || procBytes === 0;

  const updateLive = (
    updater: (
      curr: ServerSandboxConfig["live_state"],
    ) => ServerSandboxConfig["live_state"],
  ) => {
    onChange({
      ...server,
      live_state: updater(server.live_state),
    });
  };

  const updateHost = (patch: Partial<typeof live.host>) => {
    updateLive((curr) => ({ ...curr, host: { ...curr.host, ...patch } }));
  };

  const updateWeb = (patch: Partial<typeof live.web>) => {
    updateLive((curr) => ({ ...curr, web: { ...curr.web, ...patch } }));
  };

  const updateDocker = (patch: Partial<typeof live.docker>) => {
    updateLive((curr) => ({ ...curr, docker: { ...curr.docker, ...patch } }));
  };

  const updateSsh = (patch: Partial<typeof live.ssh_access>) => {
    updateLive((curr) => ({
      ...curr,
      ssh_access: { ...curr.ssh_access, ...patch },
    }));
  };

  const updateUnsupported = (patch: Partial<typeof live.unsupported>) => {
    updateLive((curr) => ({
      ...curr,
      unsupported: { ...curr.unsupported, ...patch },
    }));
  };

  const webDisabled = liveDisabledAll || !server.capabilities.supports_web;
  const dockerEngineDisabled =
    liveDisabledAll || !server.capabilities.supports_docker;
  const allowDockerMarkerOnly =
    !liveDisabledAll &&
    (server.capabilities.supports_docker || server.host_name === "web-01");
  const oneCDisabled = liveDisabledAll || !server.capabilities.supports_1c;

  const renderSectionBadge = (inPassport: boolean) => (
    <span
      className={`sb-pill sb-pill--sm ${
        inPassport ? "sb-pill--in-passport" : "sb-pill--discrepancy"
      }`}
    >
      {inPassport ? "В паспорте" : "Для осмотра / расхождение с паспортом"}
    </span>
  );

  return (
    <div className="sb-drawer-section" data-testid="live-state-tab">
      {liveDisabledAll && (
        <div
          className="sb-disabled-callout"
          role="note"
          data-testid="live-ssh-disabled-notice"
        >
          <strong>Live-мутации недоступны:</strong> {liveDisabledReason}
        </div>
      )}

      {/* Read-only real VM facts (host.now_inventory hardware/os & insp.hardware) */}
      <div className="sb-readonly-card" data-testid="readonly-host-facts">
        <div className="sb-readonly-card__head">
          <h4>Факты реальной ВМ (только чтение)</h4>
          <span className="sb-pill sb-pill--sm sb-pill--readonly">
            read_only_host_fact
          </span>
        </div>
        {readonlyHandles.length > 0 ? (
          <ul className="sb-readonly-list">
            {readonlyHandles.map((entry) => (
              <li key={entry.handle_name} className="sb-readonly-item">
                <div className="sb-readonly-item__top">
                  <span
                    className={`sb-handle-chip sb-handle-chip--${entry.kind}`}
                    data-testid={`handle-chip-${entry.handle_name}`}
                  >
                    {entry.handle_name}
                  </span>
                  {entry.read_only_sections.length > 0 && (
                    <code className="sb-readonly-sections">
                      {entry.read_only_sections.join(", ")}
                    </code>
                  )}
                </div>
                <p className="sb-readonly-item__reason">
                  {entry.read_only_reason || entry.summary_ru}
                </p>
              </li>
            ))}
          </ul>
        ) : (
          <p className="sb-readonly-item__reason">
            Разделы <code>hardware</code> и <code>os</code> отражают реальные
            факты стендовой ВМ и не подделываются песочницей.
          </p>
        )}
        {!server.capabilities.supports_gpu &&
          server.capabilities.disabled_reasons.gpu && (
            <p className="sb-readonly-gpu-note">
              <strong>GPU:</strong> {server.capabilities.disabled_reasons.gpu}
            </p>
          )}
      </div>

      {/* Accordion: host */}
      <div
        className="sb-accordion"
        data-testid="live-accordion-host"
        data-in-passport={String(hostInPassport)}
      >
        <button
          type="button"
          className="sb-accordion__trigger"
          aria-expanded={openSections.host}
          onClick={() => toggleSection("host")}
          data-testid="live-accordion-trigger-host"
        >
          <span className="sb-accordion__title-group">
            <span className="sb-accordion__chevron" aria-hidden="true">
              {openSections.host ? "▾" : "▸"}
            </span>
            <span className="sb-accordion__title">host · Ресурсы, службы, диски и журналы</span>
          </span>
          {renderSectionBadge(hostInPassport)}
        </button>

        {openSections.host && (
          <div className="sb-accordion__body">
            <HandleChips entries={hostHandles} />

            <fieldset className="sb-fieldset" disabled={liveDisabledAll}>
              <div className="sb-grid-2">
                <div className="sb-field">
                  <label htmlFor="live-cpu-pct" className="sb-label sb-label--sm">
                    Загрузка CPU (%)
                  </label>
                  <input
                    id="live-cpu-pct"
                    type="number"
                    min={0}
                    max={100}
                    step={1}
                    className="sb-input"
                    value={live.host.cpu_pct}
                    onChange={(e) =>
                      updateHost({
                        cpu_pct: Math.min(100, Math.max(0, Number(e.target.value) || 0)),
                      })
                    }
                  />
                </div>

                <div className="sb-field">
                  <label htmlFor="live-ram-pct" className="sb-label sb-label--sm">
                    Загрузка RAM (0–{MAX_RAM_PCT}% макс.)
                  </label>
                  <input
                    id="live-ram-pct"
                    type="number"
                    min={0}
                    max={MAX_RAM_PCT}
                    step={1}
                    className="sb-input"
                    value={live.host.ram_pct}
                    onChange={(e) =>
                      updateHost({
                        ram_pct: Math.min(
                          MAX_RAM_PCT,
                          Math.max(0, Number(e.target.value) || 0),
                        ),
                      })
                    }
                  />
                </div>
              </div>

              <div className="sb-grid-2">
                <div className="sb-field">
                  <div className="sb-field__label-row">
                    <label htmlFor="live-top-proc" className="sb-label sb-label--sm">
                      Имя топ-процесса (<code>PR_SET_NAME</code>)
                    </label>
                    <span
                      className={`sb-counter ${
                        procTooLong ? "sb-counter--error" : ""
                      }`}
                    >
                      {procBytes} / {MAX_PROCESS_NAME_BYTES} байт
                    </span>
                  </div>
                  <input
                    id="live-top-proc"
                    type="text"
                    className={`sb-input ${procTooLong ? "sb-input--error" : ""}`}
                    value={live.host.top_process_name}
                    onChange={(e) =>
                      updateHost({ top_process_name: e.target.value })
                    }
                  />
                  {procTooLong && (
                    <p className="sb-field-error" role="alert">
                      Имя процесса должно быть непустым и не длиннее 15 байт UTF-8.
                    </p>
                  )}
                </div>

                <div className="sb-field sb-field--checkbox-end">
                  <label className="sb-checkbox-label">
                    <input
                      type="checkbox"
                      checked={live.host.load_worker_enabled}
                      onChange={(e) =>
                        updateHost({ load_worker_enabled: e.target.checked })
                      }
                    />
                    Включить воркер реальной нагрузки CPU/RAM
                  </label>
                </div>
              </div>

              {/* Services */}
              <div className="sb-subpanel">
                <div className="sb-subpanel__head">
                  <span className="sb-label sb-label--sm">Системные службы (systemd)</span>
                  <button
                    type="button"
                    className="sb-btn sb-btn--ghost sb-btn--xs"
                    onClick={() =>
                      updateHost({
                        services: [
                          ...live.host.services,
                          { unit: "custom.service", state: "active" },
                        ],
                      })
                    }
                  >
                    + Служба
                  </button>
                </div>
                {live.host.services.map((svc, idx) => (
                  <div key={`${svc.unit}-${idx}`} className="sb-inline-row">
                    <input
                      type="text"
                      className="sb-input sb-input--sm"
                      value={svc.unit}
                      aria-label={`Имя службы ${idx + 1}`}
                      onChange={(e) => {
                        const next = live.host.services.map((item, i) =>
                          i === idx ? { ...item, unit: e.target.value } : item,
                        );
                        updateHost({ services: next });
                      }}
                    />
                    <select
                      className="sb-select sb-select--sm"
                      value={svc.state}
                      aria-label={`Состояние службы ${svc.unit}`}
                      onChange={(e) => {
                        const nextState = e.target.value as LiveServiceState["state"];
                        const next = live.host.services.map((item, i) =>
                          i === idx ? { ...item, state: nextState } : item,
                        );
                        updateHost({ services: next });
                      }}
                    >
                      <option value="active">active</option>
                      <option value="inactive">inactive</option>
                      <option value="failed">failed</option>
                    </select>
                    <button
                      type="button"
                      className="sb-btn sb-btn--ghost sb-btn--xs"
                      onClick={() =>
                        updateHost({
                          services: live.host.services.filter((_, i) => i !== idx),
                        })
                      }
                      aria-label={`Удалить службу ${svc.unit}`}
                    >
                      ×
                    </button>
                  </div>
                ))}
              </div>

              {/* Log files & lines */}
              <div className="sb-subpanel">
                <div className="sb-subpanel__head">
                  <span className="sb-label sb-label--sm">
                    Журналы хоста (<code>host.log_excerpt</code>)
                  </span>
                  <button
                    type="button"
                    className="sb-btn sb-btn--ghost sb-btn--xs"
                    onClick={() => {
                      const nextFile: LiveLogFileConfig = {
                        path: "/var/log/sandbox-app.log",
                        unreadable_for_evalbot: false,
                        lines: [
                          {
                            offset_minutes_ago: 5,
                            level: "ERROR",
                            message: "simulated error event",
                          },
                        ],
                      };
                      updateHost({ log_files: [...live.host.log_files, nextFile] });
                    }}
                  >
                    + Файл лога
                  </button>
                </div>

                {live.host.log_files.map((logFile, fIdx) => (
                  <div key={`${logFile.path}-${fIdx}`} className="sb-nested-card">
                    <div className="sb-inline-row">
                      <input
                        type="text"
                        className="sb-input sb-input--sm"
                        value={logFile.path}
                        aria-label={`Путь журнала ${fIdx + 1}`}
                        onChange={(e) => {
                          const next = live.host.log_files.map((lf, i) =>
                            i === fIdx ? { ...lf, path: e.target.value } : lf,
                          );
                          updateHost({ log_files: next });
                        }}
                      />
                      <label className="sb-checkbox-label sb-checkbox-label--compact">
                        <input
                          type="checkbox"
                          checked={logFile.unreadable_for_evalbot}
                          onChange={(e) => {
                            const next = live.host.log_files.map((lf, i) =>
                              i === fIdx
                                ? {
                                    ...lf,
                                    unreadable_for_evalbot: e.target.checked,
                                  }
                                : lf,
                            );
                            updateHost({ log_files: next });
                          }}
                        />
                        permission_denied (evalbot)
                      </label>
                      <button
                        type="button"
                        className="sb-btn sb-btn--ghost sb-btn--xs"
                        onClick={() =>
                          updateHost({
                            log_files: live.host.log_files.filter(
                              (_, i) => i !== fIdx,
                            ),
                          })
                        }
                        aria-label="Удалить файл лога"
                      >
                        ×
                      </button>
                    </div>

                    {logFile.lines.map((line, lIdx) => (
                      <div key={lIdx} className="sb-inline-row sb-inline-row--wrap">
                        <select
                          className="sb-select sb-select--xs"
                          value={line.level}
                          onChange={(e) => {
                            const next = live.host.log_files.map((lf, i) =>
                              i === fIdx
                                ? {
                                    ...lf,
                                    lines: lf.lines.map((ln, j) =>
                                      j === lIdx
                                        ? {
                                            ...ln,
                                            level: e.target
                                              .value as typeof ln.level,
                                          }
                                        : ln,
                                    ),
                                  }
                                : lf,
                            );
                            updateHost({ log_files: next });
                          }}
                        >
                          <option value="INFO">INFO</option>
                          <option value="WARN">WARN</option>
                          <option value="ERROR">ERROR</option>
                          <option value="CRIT">CRIT</option>
                        </select>
                        <input
                          type="number"
                          min={0}
                          className="sb-input sb-input--xs"
                          value={line.offset_minutes_ago}
                          title={formatRelativeMinutesAgo(line.offset_minutes_ago)}
                          onChange={(e) => {
                            const val = Math.max(0, Number(e.target.value) || 0);
                            const next = live.host.log_files.map((lf, i) =>
                              i === fIdx
                                ? {
                                    ...lf,
                                    lines: lf.lines.map((ln, j) =>
                                      j === lIdx
                                        ? { ...ln, offset_minutes_ago: val }
                                        : ln,
                                    ),
                                  }
                                : lf,
                            );
                            updateHost({ log_files: next });
                          }}
                        />
                        <span className="sb-rel-time">
                          {formatRelativeMinutesAgo(line.offset_minutes_ago)}
                        </span>
                        <input
                          type="text"
                          className="sb-input sb-input--sm sb-flex-1"
                          value={line.message}
                          onChange={(e) => {
                            const next = live.host.log_files.map((lf, i) =>
                              i === fIdx
                                ? {
                                    ...lf,
                                    lines: lf.lines.map((ln, j) =>
                                      j === lIdx
                                        ? { ...ln, message: e.target.value }
                                        : ln,
                                    ),
                                  }
                                : lf,
                            );
                            updateHost({ log_files: next });
                          }}
                        />
                      </div>
                    ))}
                  </div>
                ))}
              </div>

              {/* Paths & Backup & NFS */}
              <div className="sb-subpanel">
                <div className="sb-subpanel__head">
                  <span className="sb-label sb-label--sm">
                    Каталоги на диске (<code>host.path_size</code>)
                  </span>
                  <button
                    type="button"
                    className="sb-btn sb-btn--ghost sb-btn--xs"
                    onClick={() => {
                      const entry: LivePathEntry = {
                        path: "/var/tmp/sandbox-dir",
                        exists: true,
                        kind: "dir",
                        size_mb: 50,
                        file_count: 5,
                        unreadable_for_evalbot: false,
                      };
                      updateHost({
                        path_entries: [...live.host.path_entries, entry],
                      });
                    }}
                  >
                    + Каталог
                  </button>
                </div>
                {live.host.path_entries.map((entry, idx) => (
                  <div key={`${entry.path}-${idx}`} className="sb-inline-row sb-inline-row--wrap">
                    <input
                      type="text"
                      className="sb-input sb-input--sm sb-flex-1"
                      value={entry.path}
                      onChange={(e) => {
                        const next = live.host.path_entries.map((p, i) =>
                          i === idx ? { ...p, path: e.target.value } : p,
                        );
                        updateHost({ path_entries: next });
                      }}
                    />
                    <input
                      type="number"
                      min={0}
                      className="sb-input sb-input--xs"
                      value={entry.size_mb}
                      title="Размер (МБ)"
                      onChange={(e) => {
                        const next = live.host.path_entries.map((p, i) =>
                          i === idx
                            ? { ...p, size_mb: Math.max(0, Number(e.target.value) || 0) }
                            : p,
                        );
                        updateHost({ path_entries: next });
                      }}
                    />
                    <span className="sb-unit">МБ</span>
                    <label className="sb-checkbox-label sb-checkbox-label--compact">
                      <input
                        type="checkbox"
                        checked={entry.unreadable_for_evalbot}
                        onChange={(e) => {
                          const next = live.host.path_entries.map((p, i) =>
                            i === idx
                              ? { ...p, unreadable_for_evalbot: e.target.checked }
                              : p,
                          );
                          updateHost({ path_entries: next });
                        }}
                      />
                      chmod 000
                    </label>
                    <button
                      type="button"
                      className="sb-btn sb-btn--ghost sb-btn--xs"
                      onClick={() =>
                        updateHost({
                          path_entries: live.host.path_entries.filter(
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

              {/* Cron jobs & Backup target */}
              <div className="sb-grid-2">
                <div className="sb-field">
                  <label htmlFor="live-backup-dir" className="sb-label sb-label--sm">
                    Каталог бэкапов (live)
                  </label>
                  <input
                    id="live-backup-dir"
                    type="text"
                    className="sb-input"
                    value={live.host.backup_target_dir ?? ""}
                    placeholder="/backup/pg"
                    onChange={(e) =>
                      updateHost({
                        backup_target_dir: e.target.value.trim()
                          ? e.target.value
                          : null,
                      })
                    }
                  />
                </div>
                <div className="sb-field sb-field--checkbox-stack">
                  <label className="sb-checkbox-label">
                    <input
                      type="checkbox"
                      checked={live.host.backup_files_present}
                      onChange={(e) =>
                        updateHost({ backup_files_present: e.target.checked })
                      }
                    />
                    Файлы бэкапов присутствуют на диске
                  </label>
                  <label className="sb-checkbox-label">
                    <input
                      type="checkbox"
                      checked={live.host.nfs_mounted}
                      onChange={(e) =>
                        updateHost({ nfs_mounted: e.target.checked })
                      }
                    />
                    Сетевое хранилище NFS (/mnt/nas) примонтировано
                  </label>
                </div>
              </div>

              {live.host.cron_jobs.length > 0 && (
                <div className="sb-subpanel">
                  <div className="sb-subpanel__head">
                    <span className="sb-label sb-label--sm">Задания cron</span>
                    <button
                      type="button"
                      className="sb-btn sb-btn--ghost sb-btn--xs"
                      onClick={() => {
                        const job: LiveCronJobConfig = {
                          name: "sandbox-job",
                          schedule: "0 3 * * *",
                          command: "/usr/local/bin/job.sh",
                          timezone: "Europe/Moscow",
                          enabled: true,
                        };
                        updateHost({ cron_jobs: [...live.host.cron_jobs, job] });
                      }}
                    >
                      + Cron
                    </button>
                  </div>
                  {live.host.cron_jobs.map((job, idx) => (
                    <div key={`${job.name}-${idx}`} className="sb-inline-row sb-inline-row--wrap">
                      <input
                        type="text"
                        className="sb-input sb-input--sm"
                        value={job.name}
                        onChange={(e) => {
                          const next = live.host.cron_jobs.map((j, i) =>
                            i === idx ? { ...j, name: e.target.value } : j,
                          );
                          updateHost({ cron_jobs: next });
                        }}
                      />
                      <input
                        type="text"
                        className="sb-input sb-input--xs"
                        value={job.schedule}
                        onChange={(e) => {
                          const next = live.host.cron_jobs.map((j, i) =>
                            i === idx ? { ...j, schedule: e.target.value } : j,
                          );
                          updateHost({ cron_jobs: next });
                        }}
                      />
                      <label className="sb-checkbox-label sb-checkbox-label--compact">
                        <input
                          type="checkbox"
                          checked={job.enabled}
                          onChange={(e) => {
                            const next = live.host.cron_jobs.map((j, i) =>
                              i === idx ? { ...j, enabled: e.target.checked } : j,
                            );
                            updateHost({ cron_jobs: next });
                          }}
                        />
                        активно
                      </label>
                    </div>
                  ))}
                </div>
              )}
            </fieldset>
          </div>
        )}
      </div>

      {/* Accordion: web */}
      <div
        className="sb-accordion"
        data-testid="live-accordion-web"
        data-in-passport={String(webInPassport)}
      >
        <button
          type="button"
          className="sb-accordion__trigger"
          aria-expanded={openSections.web}
          onClick={() => toggleSection("web")}
          data-testid="live-accordion-trigger-web"
        >
          <span className="sb-accordion__title-group">
            <span className="sb-accordion__chevron" aria-hidden="true">
              {openSections.web ? "▾" : "▸"}
            </span>
            <span className="sb-accordion__title">web · Nginx/Apache, TLS и access-логи</span>
          </span>
          {renderSectionBadge(webInPassport)}
        </button>

        {openSections.web && (
          <div className="sb-accordion__body">
            <HandleChips entries={webHandles} />

            {!server.capabilities.supports_web && (
              <div
                className="sb-disabled-callout"
                role="note"
                data-testid="live-web-disabled-reason"
              >
                {server.capabilities.disabled_reasons.web ||
                  "На данном VPS отсутствует веб-сервер Nginx/Apache."}
              </div>
            )}

            <fieldset
              className="sb-fieldset"
              disabled={webDisabled}
              data-testid="live-web-fieldset"
            >
              <div className="sb-grid-2">
                <label className="sb-checkbox-label">
                  <input
                    type="checkbox"
                    checked={live.web.service_running}
                    onChange={(e) =>
                      updateWeb({ service_running: e.target.checked })
                    }
                  />
                  Служба {live.web.server_type} запущена
                </label>
                <label className="sb-checkbox-label">
                  <input
                    type="checkbox"
                    checked={live.web.tls_enabled}
                    onChange={(e) =>
                      updateWeb({ tls_enabled: e.target.checked })
                    }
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
                    value={live.web.http_status_code}
                    onChange={(e) =>
                      updateWeb({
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
                    value={live.web.response_delay_ms}
                    onChange={(e) =>
                      updateWeb({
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
                    value={live.web.cert_remaining_days}
                    onChange={(e) =>
                      updateWeb({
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
                        checked={live.web.access_log_unreadable}
                        onChange={(e) =>
                          updateWeb({ access_log_unreadable: e.target.checked })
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
                        updateWeb({
                          access_log_entries: [...live.web.access_log_entries, row],
                        });
                      }}
                    >
                      + Запись
                    </button>
                  </div>
                </div>
                {live.web.access_log_entries.map((entry, idx) => (
                  <div key={idx} className="sb-inline-row sb-inline-row--wrap">
                    <input
                      type="text"
                      className="sb-input sb-input--sm sb-flex-1"
                      value={entry.url}
                      onChange={(e) => {
                        const next = live.web.access_log_entries.map((item, i) =>
                          i === idx ? { ...item, url: e.target.value } : item,
                        );
                        updateWeb({ access_log_entries: next });
                      }}
                    />
                    <input
                      type="number"
                      min={100}
                      max={599}
                      className="sb-input sb-input--xs"
                      value={entry.status_code}
                      onChange={(e) => {
                        const next = live.web.access_log_entries.map((item, i) =>
                          i === idx
                            ? { ...item, status_code: Number(e.target.value) || 200 }
                            : item,
                        );
                        updateWeb({ access_log_entries: next });
                      }}
                    />
                    <input
                      type="number"
                      min={1}
                      className="sb-input sb-input--xs"
                      value={entry.count}
                      title="Количество запросов"
                      onChange={(e) => {
                        const next = live.web.access_log_entries.map((item, i) =>
                          i === idx
                            ? { ...item, count: Math.max(1, Number(e.target.value) || 1) }
                            : item,
                        );
                        updateWeb({ access_log_entries: next });
                      }}
                    />
                    <span className="sb-unit">шт.</span>
                    <button
                      type="button"
                      className="sb-btn sb-btn--ghost sb-btn--xs"
                      onClick={() =>
                        updateWeb({
                          access_log_entries: live.web.access_log_entries.filter(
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
          </div>
        )}
      </div>

      {/* Accordion: docker */}
      <div
        className="sb-accordion"
        data-testid="live-accordion-docker"
        data-in-passport={String(dockerInPassport)}
      >
        <button
          type="button"
          className="sb-accordion__trigger"
          aria-expanded={openSections.docker}
          onClick={() => toggleSection("docker")}
          data-testid="live-accordion-trigger-docker"
        >
          <span className="sb-accordion__title-group">
            <span className="sb-accordion__chevron" aria-hidden="true">
              {openSections.docker ? "▾" : "▸"}
            </span>
            <span className="sb-accordion__title">docker · Контейнеры и маркер /var/lib/docker</span>
          </span>
          {renderSectionBadge(dockerInPassport)}
        </button>

        {openSections.docker && (
          <div className="sb-accordion__body">
            <HandleChips entries={dockerHandles} />

            {!server.capabilities.supports_docker && (
              <div
                className="sb-disabled-callout"
                role="note"
                data-testid="live-docker-disabled-reason"
              >
                {server.capabilities.disabled_reasons.docker ||
                  "На данном VPS не установлен Docker Engine."}
              </div>
            )}

            {allowDockerMarkerOnly && (
              <div className="sb-field">
                <label className="sb-checkbox-label">
                  <input
                    type="checkbox"
                    checked={live.docker.docker_dir_marker_only}
                    onChange={(e) =>
                      updateDocker({ docker_dir_marker_only: e.target.checked })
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
              disabled={dockerEngineDisabled}
              data-testid="live-docker-fieldset"
            >
              <label className="sb-checkbox-label">
                <input
                  type="checkbox"
                  checked={live.docker.daemon_running}
                  onChange={(e) =>
                    updateDocker({ daemon_running: e.target.checked })
                  }
                />
                Демон Docker Engine запущен
              </label>

              <div className="sb-subpanel">
                <div className="sb-subpanel__head">
                  <span className="sb-label sb-label--sm">
                    Контейнеры ({live.docker.containers.length})
                  </span>
                </div>
                {live.docker.containers.length === 0 ? (
                  <p className="sb-muted-note">Нет контейнеров на этом хосте.</p>
                ) : (
                  live.docker.containers.map((container, idx) => (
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
                          const next = live.docker.containers.map((c, i) =>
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
                          updateDocker({ containers: next });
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
                            const next = live.docker.containers.map((c, i) =>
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
                            updateDocker({ containers: next });
                          }}
                        />
                      )}
                    </div>
                  ))
                )}
              </div>
            </fieldset>
          </div>
        )}
      </div>

      {/* Accordion: SSH & permissions */}
      <div
        className="sb-accordion"
        data-testid="live-accordion-ssh"
        data-in-passport={String(hostInPassport)}
      >
        <button
          type="button"
          className="sb-accordion__trigger"
          aria-expanded={openSections.ssh}
          onClick={() => toggleSection("ssh")}
          data-testid="live-accordion-trigger-ssh"
        >
          <span className="sb-accordion__title-group">
            <span className="sb-accordion__chevron" aria-hidden="true">
              {openSections.ssh ? "▾" : "▸"}
            </span>
            <span className="sb-accordion__title">SSH и права · sshd и ограничения evalbot</span>
          </span>
          {renderSectionBadge(hostInPassport)}
        </button>

        {openSections.ssh && (
          <div className="sb-accordion__body">
            <HandleChips entries={sshHandles} />

            <fieldset className="sb-fieldset" disabled={liveDisabledAll}>
              <div className="sb-grid-2">
                <label className="sb-checkbox-label">
                  <input
                    type="checkbox"
                    checked={live.ssh_access.password_auth_enabled}
                    onChange={(e) =>
                      updateSsh({ password_auth_enabled: e.target.checked })
                    }
                  />
                  Разрешить вход по паролю (<code>PasswordAuthentication yes</code>)
                </label>
                <label className="sb-checkbox-label">
                  <input
                    type="checkbox"
                    checked={live.ssh_access.unreadable_sshd_config}
                    onChange={(e) =>
                      updateSsh({ unreadable_sshd_config: e.target.checked })
                    }
                  />
                  Закрыть <code>sshd_config</code> от чтения <code>evalbot</code>
                </label>
              </div>

              <div className="sb-grid-2">
                <div className="sb-field">
                  <label htmlFor="live-ssh-allowed" className="sb-label sb-label--sm">
                    Доп. разрешённые пользователи (через запятую)
                  </label>
                  <input
                    id="live-ssh-allowed"
                    type="text"
                    className="sb-input"
                    value={live.ssh_access.extra_allowed_users.join(", ")}
                    placeholder="contractor, auditor"
                    onChange={(e) =>
                      updateSsh({
                        extra_allowed_users: e.target.value
                          .split(",")
                          .map((s) => s.trim())
                          .filter(Boolean),
                      })
                    }
                  />
                </div>
                <div className="sb-field">
                  <label htmlFor="live-ssh-revoked" className="sb-label sb-label--sm">
                    Отозванные локальные пользователи
                  </label>
                  <input
                    id="live-ssh-revoked"
                    type="text"
                    className="sb-input"
                    value={live.ssh_access.extra_revoked_users.join(", ")}
                    placeholder="old-admin"
                    onChange={(e) =>
                      updateSsh({
                        extra_revoked_users: e.target.value
                          .split(",")
                          .map((s) => s.trim())
                          .filter(Boolean),
                      })
                    }
                  />
                </div>
              </div>
              <p className="sb-muted-note">
                Анти-lockout: системные учётки <code>root</code>,{" "}
                <code>eval-seed</code> и <code>evalbot</code> всегда сохраняются
                и не могут быть отозваны.
              </p>
            </fieldset>
          </div>
        )}
      </div>

      {/* Accordion: unsupported:* */}
      <div
        className="sb-accordion"
        data-testid="live-accordion-unsupported"
        data-in-passport={String(unsupportedInPassport)}
      >
        <button
          type="button"
          className="sb-accordion__trigger"
          aria-expanded={openSections.unsupported}
          onClick={() => toggleSection("unsupported")}
          data-testid="live-accordion-trigger-unsupported"
        >
          <span className="sb-accordion__title-group">
            <span className="sb-accordion__chevron" aria-hidden="true">
              {openSections.unsupported ? "▾" : "▸"}
            </span>
            <span className="sb-accordion__title">
              unsupported:* · Артефакты БД, 1С и прочие маркеры
            </span>
          </span>
          {renderSectionBadge(unsupportedInPassport)}
        </button>

        {openSections.unsupported && (
          <div className="sb-accordion__body">
            <HandleChips entries={unsupportedHandles} />

            <fieldset className="sb-fieldset" disabled={liveDisabledAll}>
              <div className="sb-grid-2">
                <div className="sb-field">
                  <label htmlFor="live-db-engine" className="sb-label sb-label--sm">
                    СУБД на хосте
                  </label>
                  <select
                    id="live-db-engine"
                    className="sb-select"
                    value={live.unsupported.db_engine}
                    onChange={(e) =>
                      updateUnsupported({
                        db_engine: e.target
                          .value as typeof live.unsupported.db_engine,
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
                      checked={live.unsupported.db_service_running}
                      disabled={live.unsupported.db_engine === "none"}
                      onChange={(e) =>
                        updateUnsupported({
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
                    checked={live.unsupported.one_c_enabled}
                    disabled={oneCDisabled}
                    onChange={(e) =>
                      updateUnsupported({
                        one_c_enabled: e.target.checked,
                        one_c_service_running: e.target.checked,
                      })
                    }
                  />
                  Кластер 1С:Предприятие активен
                </label>
                {!server.capabilities.supports_1c &&
                  server.capabilities.disabled_reasons["1c"] && (
                    <p className="sb-muted-note">
                      {server.capabilities.disabled_reasons["1c"]}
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
                  value={live.unsupported.extra_markers.join(", ")}
                  placeholder="unsupported:provider-hv"
                  onChange={(e) =>
                    updateUnsupported({
                      extra_markers: e.target.value
                        .split(",")
                        .map((s) => s.trim())
                        .filter(Boolean),
                    })
                  }
                />
              </div>
            </fieldset>
          </div>
        )}
      </div>
    </div>
  );
}
