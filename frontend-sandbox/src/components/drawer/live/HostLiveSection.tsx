import type {
  HandleMatrixEntry,
  HostLiveState,
  LiveCronJobConfig,
  LiveLogFileConfig,
  LivePathEntry,
  LiveServiceState,
} from "../../../api/types";
import {
  MAX_PROCESS_NAME_BYTES,
  MAX_RAM_PCT,
  formatRelativeMinutesAgo,
  utf8ByteLength,
} from "../../../utils/sandbox";
import { HandleChips } from "../HandleChips";

export interface HostLiveSectionProps {
  host: HostLiveState;
  handles: HandleMatrixEntry[];
  disabled: boolean;
  onChange: (patch: Partial<HostLiveState>) => void;
}

export function HostLiveSection({
  host,
  handles,
  disabled,
  onChange,
}: HostLiveSectionProps) {
  const procBytes = utf8ByteLength(host.top_process_name.trim());
  const procTooLong = procBytes > MAX_PROCESS_NAME_BYTES || procBytes === 0;

  return (
    <>
      <HandleChips entries={handles} />

      <fieldset className="sb-fieldset" disabled={disabled}>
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
              value={host.cpu_pct}
              onChange={(e) =>
                onChange({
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
              value={host.ram_pct}
              onChange={(e) =>
                onChange({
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
                className={`sb-counter ${procTooLong ? "sb-counter--error" : ""}`}
              >
                {procBytes} / {MAX_PROCESS_NAME_BYTES} байт
              </span>
            </div>
            <input
              id="live-top-proc"
              type="text"
              className={`sb-input ${procTooLong ? "sb-input--error" : ""}`}
              value={host.top_process_name}
              onChange={(e) => onChange({ top_process_name: e.target.value })}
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
                checked={host.load_worker_enabled}
                onChange={(e) =>
                  onChange({ load_worker_enabled: e.target.checked })
                }
              />
              Включить воркер реальной нагрузки CPU/RAM
            </label>
          </div>
        </div>

        {/* Services */}
        <div className="sb-subpanel">
          <div className="sb-subpanel__head">
            <span className="sb-label sb-label--sm">
              Системные службы (systemd)
            </span>
            <button
              type="button"
              className="sb-btn sb-btn--ghost sb-btn--xs"
              onClick={() =>
                onChange({
                  services: [
                    ...host.services,
                    { unit: "custom.service", state: "active" },
                  ],
                })
              }
            >
              + Служба
            </button>
          </div>
          {host.services.map((svc, idx) => (
            <div key={`${svc.unit}-${idx}`} className="sb-inline-row">
              <input
                type="text"
                className="sb-input sb-input--sm"
                value={svc.unit}
                aria-label={`Имя службы ${idx + 1}`}
                onChange={(e) => {
                  const next = host.services.map((item, i) =>
                    i === idx ? { ...item, unit: e.target.value } : item,
                  );
                  onChange({ services: next });
                }}
              />
              <select
                className="sb-select sb-select--sm"
                value={svc.state}
                aria-label={`Состояние службы ${svc.unit}`}
                onChange={(e) => {
                  const nextState = e.target.value as LiveServiceState["state"];
                  const next = host.services.map((item, i) =>
                    i === idx ? { ...item, state: nextState } : item,
                  );
                  onChange({ services: next });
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
                  onChange({
                    services: host.services.filter((_, i) => i !== idx),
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
                onChange({ log_files: [...host.log_files, nextFile] });
              }}
            >
              + Файл лога
            </button>
          </div>

          {host.log_files.map((logFile, fIdx) => (
            <div key={`${logFile.path}-${fIdx}`} className="sb-nested-card">
              <div className="sb-inline-row">
                <input
                  type="text"
                  className="sb-input sb-input--sm"
                  value={logFile.path}
                  aria-label={`Путь журнала ${fIdx + 1}`}
                  onChange={(e) => {
                    const next = host.log_files.map((lf, i) =>
                      i === fIdx ? { ...lf, path: e.target.value } : lf,
                    );
                    onChange({ log_files: next });
                  }}
                />
                <label className="sb-checkbox-label sb-checkbox-label--compact">
                  <input
                    type="checkbox"
                    checked={logFile.unreadable_for_evalbot}
                    onChange={(e) => {
                      const next = host.log_files.map((lf, i) =>
                        i === fIdx
                          ? {
                              ...lf,
                              unreadable_for_evalbot: e.target.checked,
                            }
                          : lf,
                      );
                      onChange({ log_files: next });
                    }}
                  />
                  permission_denied (evalbot)
                </label>
                <button
                  type="button"
                  className="sb-btn sb-btn--ghost sb-btn--xs"
                  onClick={() =>
                    onChange({
                      log_files: host.log_files.filter((_, i) => i !== fIdx),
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
                      const next = host.log_files.map((lf, i) =>
                        i === fIdx
                          ? {
                              ...lf,
                              lines: lf.lines.map((ln, j) =>
                                j === lIdx
                                  ? {
                                      ...ln,
                                      level: e.target.value as typeof ln.level,
                                    }
                                  : ln,
                              ),
                            }
                          : lf,
                      );
                      onChange({ log_files: next });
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
                      const next = host.log_files.map((lf, i) =>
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
                      onChange({ log_files: next });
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
                      const next = host.log_files.map((lf, i) =>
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
                      onChange({ log_files: next });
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
                onChange({
                  path_entries: [...host.path_entries, entry],
                });
              }}
            >
              + Каталог
            </button>
          </div>
          {host.path_entries.map((entry, idx) => (
            <div
              key={`${entry.path}-${idx}`}
              className="sb-inline-row sb-inline-row--wrap"
            >
              <input
                type="text"
                className="sb-input sb-input--sm sb-flex-1"
                value={entry.path}
                onChange={(e) => {
                  const next = host.path_entries.map((p, i) =>
                    i === idx ? { ...p, path: e.target.value } : p,
                  );
                  onChange({ path_entries: next });
                }}
              />
              <input
                type="number"
                min={0}
                className="sb-input sb-input--xs"
                value={entry.size_mb}
                title="Размер (МБ)"
                onChange={(e) => {
                  const next = host.path_entries.map((p, i) =>
                    i === idx
                      ? {
                          ...p,
                          size_mb: Math.max(0, Number(e.target.value) || 0),
                        }
                      : p,
                  );
                  onChange({ path_entries: next });
                }}
              />
              <span className="sb-unit">МБ</span>
              <label className="sb-checkbox-label sb-checkbox-label--compact">
                <input
                  type="checkbox"
                  checked={entry.unreadable_for_evalbot}
                  onChange={(e) => {
                    const next = host.path_entries.map((p, i) =>
                      i === idx
                        ? { ...p, unreadable_for_evalbot: e.target.checked }
                        : p,
                    );
                    onChange({ path_entries: next });
                  }}
                />
                chmod 000
              </label>
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={() =>
                  onChange({
                    path_entries: host.path_entries.filter((_, i) => i !== idx),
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
              value={host.backup_target_dir ?? ""}
              placeholder="/backup/pg"
              onChange={(e) =>
                onChange({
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
                checked={host.backup_files_present}
                onChange={(e) =>
                  onChange({ backup_files_present: e.target.checked })
                }
              />
              Файлы бэкапов присутствуют на диске
            </label>
            <label className="sb-checkbox-label">
              <input
                type="checkbox"
                checked={host.nfs_mounted}
                onChange={(e) => onChange({ nfs_mounted: e.target.checked })}
              />
              Сетевое хранилище NFS (/mnt/nas) примонтировано
            </label>
          </div>
        </div>

        {host.cron_jobs.length > 0 && (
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
                  onChange({ cron_jobs: [...host.cron_jobs, job] });
                }}
              >
                + Cron
              </button>
            </div>
            {host.cron_jobs.map((job, idx) => (
              <div
                key={`${job.name}-${idx}`}
                className="sb-inline-row sb-inline-row--wrap"
              >
                <input
                  type="text"
                  className="sb-input sb-input--sm"
                  value={job.name}
                  onChange={(e) => {
                    const next = host.cron_jobs.map((j, i) =>
                      i === idx ? { ...j, name: e.target.value } : j,
                    );
                    onChange({ cron_jobs: next });
                  }}
                />
                <input
                  type="text"
                  className="sb-input sb-input--xs"
                  value={job.schedule}
                  onChange={(e) => {
                    const next = host.cron_jobs.map((j, i) =>
                      i === idx ? { ...j, schedule: e.target.value } : j,
                    );
                    onChange({ cron_jobs: next });
                  }}
                />
                <label className="sb-checkbox-label sb-checkbox-label--compact">
                  <input
                    type="checkbox"
                    checked={job.enabled}
                    onChange={(e) => {
                      const next = host.cron_jobs.map((j, i) =>
                        i === idx ? { ...j, enabled: e.target.checked } : j,
                      );
                      onChange({ cron_jobs: next });
                    }}
                  />
                  активно
                </label>
              </div>
            ))}
          </div>
        )}
      </fieldset>
    </>
  );
}
