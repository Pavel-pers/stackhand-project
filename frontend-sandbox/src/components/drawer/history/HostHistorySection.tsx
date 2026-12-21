import type {
  AuthEventHistoryEntry,
  BackupFileHistoryEntry,
  HandleMatrixEntry,
  HostHistoryState,
  LogErrorHistoryEntry,
  ResourcePeakEvent,
  ServerSandboxConfig,
  ServiceEventHistoryEntry,
} from "../../../api/types";
import { formatRelativeHoursAgo } from "../../../utils/sandbox";
import { HandleChips } from "../HandleChips";

export interface HostHistorySectionProps {
  host: HostHistoryState;
  syncBackupPathWithPassport: boolean;
  defaultTopProcessName: string;
  capabilities: ServerSandboxConfig["capabilities"];
  handles: HandleMatrixEntry[];
  disabled: boolean;
  onChangeHost: (patch: Partial<HostHistoryState>) => void;
  onChangeSyncBackupPath: (checked: boolean) => void;
}

export function HostHistorySection({
  host,
  syncBackupPathWithPassport,
  defaultTopProcessName,
  capabilities,
  handles,
  disabled,
  onChangeHost,
  onChangeSyncBackupPath,
}: HostHistorySectionProps) {
  return (
    <>
      <HandleChips entries={handles} variant="history" />

      <fieldset className="sb-fieldset" disabled={disabled}>
        <div className="sb-grid-3">
          <div className="sb-field">
            <label htmlFor="hist-cpu-base" className="sb-label sb-label--sm">
              База CPU (%)
            </label>
            <input
              id="hist-cpu-base"
              type="number"
              min={0}
              max={100}
              className="sb-input"
              value={host.cpu_baseline_pct}
              onChange={(e) =>
                onChangeHost({
                  cpu_baseline_pct: Math.min(
                    100,
                    Math.max(0, Number(e.target.value) || 0),
                  ),
                })
              }
            />
          </div>
          <div className="sb-field">
            <label htmlFor="hist-mem-base" className="sb-label sb-label--sm">
              База RAM (%)
            </label>
            <input
              id="hist-mem-base"
              type="number"
              min={0}
              max={100}
              className="sb-input"
              value={host.mem_baseline_pct}
              onChange={(e) =>
                onChangeHost({
                  mem_baseline_pct: Math.min(
                    100,
                    Math.max(0, Number(e.target.value) || 0),
                  ),
                })
              }
            />
          </div>
          <div className="sb-field">
            <label htmlFor="hist-diskio-base" className="sb-label sb-label--sm">
              База Disk I/O (%)
            </label>
            <input
              id="hist-diskio-base"
              type="number"
              min={0}
              max={100}
              className="sb-input"
              value={host.diskio_baseline_pct}
              onChange={(e) =>
                onChangeHost({
                  diskio_baseline_pct: Math.min(
                    100,
                    Math.max(0, Number(e.target.value) || 0),
                  ),
                })
              }
            />
          </div>
        </div>

        {/* CPU Peaks */}
        <div className="sb-subpanel">
          <div className="sb-subpanel__head">
            <span className="sb-label sb-label--sm">
              Пики нагрузки CPU ({host.cpu_peaks.length})
            </span>
            <button
              type="button"
              className="sb-btn sb-btn--ghost sb-btn--xs"
              onClick={() => {
                const peak: ResourcePeakEvent = {
                  hours_ago: 2,
                  duration_minutes: 30,
                  peak_pct: 94,
                  process_name: defaultTopProcessName || "worker",
                };
                onChangeHost({
                  cpu_peaks: [...host.cpu_peaks, peak],
                });
              }}
              data-testid="add-cpu-peak"
            >
              + Пик CPU
            </button>
          </div>
          {host.cpu_peaks.map((peak, idx) => (
            <div key={idx} className="sb-inline-row sb-inline-row--wrap">
              <input
                type="number"
                min={0}
                step={0.5}
                className="sb-input sb-input--xs"
                value={peak.hours_ago}
                aria-label={`Пик CPU ${idx + 1}: часов назад`}
                onChange={(e) => {
                  const next = host.cpu_peaks.map((p, i) =>
                    i === idx
                      ? {
                          ...p,
                          hours_ago: Math.max(0, Number(e.target.value) || 0),
                        }
                      : p,
                  );
                  onChangeHost({ cpu_peaks: next });
                }}
              />
              <span className="sb-rel-time">
                {formatRelativeHoursAgo(peak.hours_ago)}
              </span>
              <input
                type="number"
                min={0}
                max={100}
                className="sb-input sb-input--xs"
                value={peak.peak_pct}
                title="Пик %"
                onChange={(e) => {
                  const next = host.cpu_peaks.map((p, i) =>
                    i === idx
                      ? {
                          ...p,
                          peak_pct: Math.min(
                            100,
                            Math.max(0, Number(e.target.value) || 0),
                          ),
                        }
                      : p,
                  );
                  onChangeHost({ cpu_peaks: next });
                }}
              />
              <span className="sb-unit">%</span>
              <input
                type="text"
                className="sb-input sb-input--sm sb-flex-1"
                value={peak.process_name}
                title="Процесс в пике"
                onChange={(e) => {
                  const next = host.cpu_peaks.map((p, i) =>
                    i === idx ? { ...p, process_name: e.target.value } : p,
                  );
                  onChangeHost({ cpu_peaks: next });
                }}
              />
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={() =>
                  onChangeHost({
                    cpu_peaks: host.cpu_peaks.filter((_, i) => i !== idx),
                  })
                }
              >
                ×
              </button>
            </div>
          ))}
        </div>

        {/* 14d Volume Growth */}
        <div className="sb-subpanel">
          <div className="sb-subpanel__head">
            <span className="sb-label sb-label--sm">
              Тома и рост за 14 дней (<code>host.volumes_usage</code>)
            </span>
          </div>
          {host.volumes.map((vol, idx) => {
            const overflow = vol.used_gib > vol.capacity_gib;
            return (
              <div key={`${vol.mountpoint}-${idx}`} className="sb-nested-card">
                <div className="sb-grid-4">
                  <div className="sb-field">
                    <label className="sb-label sb-label--xs">Точка</label>
                    <input
                      type="text"
                      className="sb-input sb-input--sm"
                      value={vol.mountpoint}
                      onChange={(e) => {
                        const next = host.volumes.map((v, i) =>
                          i === idx ? { ...v, mountpoint: e.target.value } : v,
                        );
                        onChangeHost({ volumes: next });
                      }}
                    />
                  </div>
                  <div className="sb-field">
                    <label className="sb-label sb-label--xs">Ёмкость (ГиБ)</label>
                    <input
                      type="number"
                      min={1}
                      step={1}
                      className="sb-input sb-input--sm"
                      value={vol.capacity_gib}
                      onChange={(e) => {
                        const next = host.volumes.map((v, i) =>
                          i === idx
                            ? {
                                ...v,
                                capacity_gib: Math.max(
                                  1,
                                  Number(e.target.value) || 1,
                                ),
                              }
                            : v,
                        );
                        onChangeHost({ volumes: next });
                      }}
                    />
                  </div>
                  <div className="sb-field">
                    <label className="sb-label sb-label--xs">Занято (ГиБ)</label>
                    <input
                      type="number"
                      min={0}
                      step={0.5}
                      className={`sb-input sb-input--sm ${
                        overflow ? "sb-input--error" : ""
                      }`}
                      value={vol.used_gib}
                      onChange={(e) => {
                        const next = host.volumes.map((v, i) =>
                          i === idx
                            ? {
                                ...v,
                                used_gib: Math.max(
                                  0,
                                  Number(e.target.value) || 0,
                                ),
                              }
                            : v,
                        );
                        onChangeHost({ volumes: next });
                      }}
                    />
                  </div>
                  <div className="sb-field">
                    <label className="sb-label sb-label--xs">
                      Рост (ГиБ/сут)
                    </label>
                    <input
                      type="number"
                      min={0}
                      step={0.05}
                      className="sb-input sb-input--sm"
                      value={vol.growth_gib_per_day}
                      onChange={(e) => {
                        const next = host.volumes.map((v, i) =>
                          i === idx
                            ? {
                                ...v,
                                growth_gib_per_day: Math.max(
                                  0,
                                  Number(e.target.value) || 0,
                                ),
                              }
                            : v,
                        );
                        onChangeHost({ volumes: next });
                      }}
                    />
                  </div>
                </div>
                {overflow && (
                  <p className="sb-field-error" role="alert">
                    Занятый объём не может превышать ёмкость тома.
                  </p>
                )}
              </div>
            );
          })}
        </div>

        {/* Backup dir & sync_backup_path_with_passport */}
        <div className="sb-subpanel">
          <div className="sb-subpanel__head">
            <span className="sb-label sb-label--sm">
              Резервные копии (<code>host.backup_files</code>)
            </span>
            <button
              type="button"
              className="sb-btn sb-btn--ghost sb-btn--xs"
              onClick={() => {
                const file: BackupFileHistoryEntry = {
                  filename: "backup_latest.tar.gz",
                  size_mb: 128,
                  age_hours: 4,
                };
                onChangeHost({
                  backup_files: [...host.backup_files, file],
                });
              }}
            >
              + Файл бэкапа
            </button>
          </div>

          <div className="sb-grid-2">
            <div className="sb-field">
              <label htmlFor="hist-backup-dir" className="sb-label sb-label--xs">
                Каталог бэкапов истории
              </label>
              <input
                id="hist-backup-dir"
                type="text"
                className="sb-input sb-input--sm"
                value={host.backup_dir ?? ""}
                placeholder="/backup/pg"
                onChange={(e) =>
                  onChangeHost({
                    backup_dir: e.target.value.trim() ? e.target.value : null,
                  })
                }
              />
            </div>
            <div className="sb-field sb-field--checkbox-end">
              <label className="sb-checkbox-label">
                <input
                  type="checkbox"
                  checked={syncBackupPathWithPassport}
                  onChange={(e) => onChangeSyncBackupPath(e.target.checked)}
                  data-testid="toggle-sync-backup-path"
                />
                Синхронизировать путь бэкапов с паспортом
              </label>
            </div>
          </div>

          {host.backup_files.map((bf, idx) => (
            <div
              key={`${bf.filename}-${idx}`}
              className="sb-inline-row sb-inline-row--wrap"
            >
              <input
                type="text"
                className="sb-input sb-input--sm sb-flex-1"
                value={bf.filename}
                onChange={(e) => {
                  const next = host.backup_files.map((item, i) =>
                    i === idx ? { ...item, filename: e.target.value } : item,
                  );
                  onChangeHost({ backup_files: next });
                }}
              />
              <input
                type="number"
                min={0}
                step={0.5}
                className="sb-input sb-input--xs"
                value={bf.age_hours}
                onChange={(e) => {
                  const next = host.backup_files.map((item, i) =>
                    i === idx
                      ? {
                          ...item,
                          age_hours: Math.max(0, Number(e.target.value) || 0),
                        }
                      : item,
                  );
                  onChangeHost({ backup_files: next });
                }}
              />
              <span className="sb-rel-time">
                {formatRelativeHoursAgo(bf.age_hours)}
              </span>
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={() =>
                  onChangeHost({
                    backup_files: host.backup_files.filter((_, i) => i !== idx),
                  })
                }
              >
                ×
              </button>
            </div>
          ))}
        </div>

        {/* Scheduled jobs relative timestamps */}
        {host.sched_jobs.length > 0 && (
          <div className="sb-subpanel">
            <span className="sb-label sb-label--sm">
              История запусков cron (<code>host.sched_jobs</code>)
            </span>
            {host.sched_jobs.map((job, idx) => (
              <div
                key={`${job.name}-${idx}`}
                className="sb-inline-row sb-inline-row--wrap"
              >
                <code className="sb-container-name">{job.name}</code>
                <span
                  className="sb-rel-time"
                  data-testid={`sched-job-rel-${job.name}`}
                >
                  последний запуск:{" "}
                  {formatRelativeHoursAgo(job.last_run_hours_ago)}
                </span>
                <label className="sb-inline-num">
                  Ошибок 7д:
                  <input
                    type="number"
                    min={0}
                    max={job.runs_count_7d}
                    className="sb-input sb-input--xs"
                    value={job.failed_runs_7d}
                    onChange={(e) => {
                      const next = host.sched_jobs.map((j, i) =>
                        i === idx
                          ? {
                              ...j,
                              failed_runs_7d: Math.min(
                                j.runs_count_7d,
                                Math.max(0, Number(e.target.value) || 0),
                              ),
                            }
                          : j,
                      );
                      onChangeHost({ sched_jobs: next });
                    }}
                  />
                </label>
              </div>
            ))}
          </div>
        )}

        {/* Service events, SSH auth events, and Journal log errors */}
        <div className="sb-subpanel">
          <div className="sb-subpanel__head">
            <span className="sb-label sb-label--sm">
              События служб, входы SSH и ошибки журнала
            </span>
            <div className="sb-inline-actions">
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={() => {
                  const ev: ServiceEventHistoryEntry = {
                    unit: "nginx.service",
                    transition: "restarted",
                    restarts: 2,
                    hours_ago: 3,
                  };
                  onChangeHost({
                    service_events: [...host.service_events, ev],
                  });
                }}
              >
                + Служба
              </button>
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={() => {
                  const ev: AuthEventHistoryEntry = {
                    username: "root",
                    source_ip: "198.51.100.77",
                    method: "password",
                    outcome: "failed",
                    count: 15,
                    hours_ago: 2,
                  };
                  onChangeHost({
                    auth_events: [...host.auth_events, ev],
                  });
                }}
              >
                + SSH-вход
              </button>
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={() => {
                  const ev: LogErrorHistoryEntry = {
                    unit: "kernel",
                    priority: 3,
                    count: 4,
                    first_hours_ago: 4,
                    last_hours_ago: 1,
                    sample_message: "Out of memory: Killed process",
                  };
                  onChangeHost({
                    log_errors: [...host.log_errors, ev],
                  });
                }}
              >
                + Ошибка журнала
              </button>
            </div>
          </div>

          {host.service_events.map((ev, idx) => (
            <div key={`svc-${idx}`} className="sb-inline-row sb-inline-row--wrap">
              <code className="sb-container-name">{ev.unit}</code>
              <span className="sb-unit">{ev.transition}</span>
              <span className="sb-rel-time">
                {formatRelativeHoursAgo(ev.hours_ago)}
              </span>
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={() =>
                  onChangeHost({
                    service_events: host.service_events.filter(
                      (_, i) => i !== idx,
                    ),
                  })
                }
              >
                ×
              </button>
            </div>
          ))}

          {host.auth_events.map((ev, idx) => (
            <div key={`auth-${idx}`} className="sb-inline-row sb-inline-row--wrap">
              <code className="sb-container-name">{ev.username}</code>
              <span className="sb-unit">
                {ev.outcome} ({ev.method}) ×{ev.count}
              </span>
              <span className="sb-rel-time">
                {formatRelativeHoursAgo(ev.hours_ago)}
              </span>
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={() =>
                  onChangeHost({
                    auth_events: host.auth_events.filter((_, i) => i !== idx),
                  })
                }
              >
                ×
              </button>
            </div>
          ))}

          {host.log_errors.map((ev, idx) => (
            <div
              key={`logerr-${idx}`}
              className="sb-inline-row sb-inline-row--wrap"
            >
              <code className="sb-container-name">{ev.unit}</code>
              <span className="sb-unit">
                p{ev.priority} ×{ev.count}: {ev.sample_message}
              </span>
              <span className="sb-rel-time">
                {formatRelativeHoursAgo(ev.first_hours_ago)}
              </span>
              <button
                type="button"
                className="sb-btn sb-btn--ghost sb-btn--xs"
                onClick={() =>
                  onChangeHost({
                    log_errors: host.log_errors.filter((_, i) => i !== idx),
                  })
                }
              >
                ×
              </button>
            </div>
          ))}
        </div>

        {!capabilities.supports_gpu && capabilities.disabled_reasons.gpu && (
          <p className="sb-muted-note">
            <strong>GPU:</strong> {capabilities.disabled_reasons.gpu}
          </p>
        )}
      </fieldset>
    </>
  );
}
