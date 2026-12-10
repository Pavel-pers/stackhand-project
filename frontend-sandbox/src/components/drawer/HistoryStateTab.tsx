import { useState } from "react";
import type {
  AuthEventHistoryEntry,
  BackupFileHistoryEntry,
  DockerEventHistoryEntry,
  HandleMatrixEntry,
  LogErrorHistoryEntry,
  LoggerMode,
  ResourcePeakEvent,
  ServerSandboxConfig,
  ServiceEventHistoryEntry,
  WebErrorHistoryEntry,
  WebProbeOutageEntry,
} from "../../api/types";
import {
  ALL_17_TYPE_A_SOURCES,
  LOGGER_MODE_OPTIONS,
  formatRelativeHoursAgo,
  hasTagFamily,
} from "../../utils/sandbox";

export interface HistoryStateTabProps {
  server: ServerSandboxConfig;
  matrixEntries: HandleMatrixEntry[];
  onChange: (updated: ServerSandboxConfig) => void;
}

type HistorySectionKey = "host" | "web" | "docker";

function HistoryHandleChips({ entries }: { entries: HandleMatrixEntry[] }) {
  if (entries.length === 0) {
    return null;
  }
  return (
    <div className="sb-handle-chips" aria-label="Связанные Type-A ручки Group H">
      {entries.map((entry) => (
        <span
          key={entry.handle_name}
          className="sb-handle-chip sb-handle-chip--A"
          title={`${entry.summary_ru}${
            entry.sources.length ? ` · источники: ${entry.sources.join(", ")}` : ""
          }`}
          data-testid={`handle-chip-${entry.handle_name}`}
        >
          {entry.handle_name}
        </span>
      ))}
    </div>
  );
}

export function HistoryStateTab({
  server,
  matrixEntries,
  onChange,
}: HistoryStateTabProps) {
  const tags = server.passport.tags;
  const hostInPassport = hasTagFamily(tags, "host");
  const webInPassport = hasTagFamily(tags, "web");
  const dockerInPassport = hasTagFamily(tags, "docker");

  const [openSections, setOpenSections] = useState<
    Record<HistorySectionKey, boolean>
  >({
    host: hostInPassport,
    web: webInPassport,
    docker: dockerInPassport,
  });

  const toggleSection = (key: HistorySectionKey) => {
    setOpenSections((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const historyDisabledAll =
    server.host_kind !== "live_vps" || !server.capabilities.supports_live_ssh;
  const disabledReason =
    server.capabilities.disabled_reasons.live_ssh ||
    "Историческая синтетика Type A доступна только для живых VPS.";

  const history = server.history_state;
  const typeAHandles = matrixEntries.filter((e) => e.ui_section === "history");
  const hostHandles = typeAHandles.filter((e) => e.tag === "host");
  const webHandles = typeAHandles.filter((e) => e.tag === "web");
  const dockerHandles = typeAHandles.filter((e) => e.tag === "docker");

  const updateHistory = (
    updater: (
      curr: ServerSandboxConfig["history_state"],
    ) => ServerSandboxConfig["history_state"],
  ) => {
    onChange({
      ...server,
      history_state: updater(server.history_state),
    });
  };

  const updateHostHist = (patch: Partial<typeof history.host>) => {
    updateHistory((curr) => ({ ...curr, host: { ...curr.host, ...patch } }));
  };

  const updateWebHist = (patch: Partial<typeof history.web>) => {
    updateHistory((curr) => ({ ...curr, web: { ...curr.web, ...patch } }));
  };

  const updateDockerHist = (patch: Partial<typeof history.docker>) => {
    updateHistory((curr) => ({
      ...curr,
      docker: { ...curr.docker, ...patch },
    }));
  };

  const toggleDeniedSource = (src: string) => {
    const exists = history.permission_denied_sources.includes(src);
    updateHistory((curr) => ({
      ...curr,
      permission_denied_sources: exists
        ? curr.permission_denied_sources.filter((s) => s !== src)
        : [...curr.permission_denied_sources, src],
    }));
  };

  const renderSectionBadge = (inPassport: boolean) => (
    <span
      className={`sb-pill sb-pill--sm ${
        inPassport ? "sb-pill--in-passport" : "sb-pill--discrepancy"
      }`}
    >
      {inPassport ? "В паспорте" : "Для осмотра / расхождение с паспортом"}
    </span>
  );

  const webDisabled = historyDisabledAll || !server.capabilities.supports_web;
  const dockerDisabled =
    historyDisabledAll || !server.capabilities.supports_docker;

  return (
    <div className="sb-drawer-section" data-testid="history-state-tab">
      {historyDisabledAll && (
        <div
          className="sb-disabled-callout"
          role="note"
          data-testid="history-disabled-notice"
        >
          <strong>Исторические данные недоступны:</strong> {disabledReason}
        </div>
      )}

      {/* 6-mode LoggerMode selector */}
      <fieldset
        className="sb-fieldset sb-logger-fieldset"
        disabled={historyDisabledAll}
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
                  name={`logger-mode-${server.host_name}`}
                  value={opt.value}
                  checked={selected}
                  onChange={() =>
                    updateHistory((curr) => ({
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
                <label htmlFor="history-stale-hours" className="sb-label sb-label--sm">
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
                  updateHistory((curr) => ({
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
            генерируются; параметры ниже сохраняются в черновике при
            переключении на синтетику.
          </p>
        )}
      </fieldset>

      <div className="sb-anchor-hint">
        Все временные метки привязаны относительно момента нажатия «Применить» (
        <code>apply_started_at</code>): вопросы Stackhand «за последний час /
        сутки / неделю» всегда попадают в окно данных.
      </div>

      {/* Accordion: host Type A */}
      <div
        className="sb-accordion"
        data-testid="history-accordion-host"
        data-in-passport={String(hostInPassport)}
      >
        <button
          type="button"
          className="sb-accordion__trigger"
          aria-expanded={openSections.host}
          onClick={() => toggleSection("host")}
          data-testid="history-accordion-trigger-host"
        >
          <span className="sb-accordion__title-group">
            <span className="sb-accordion__chevron" aria-hidden="true">
              {openSections.host ? "▾" : "▸"}
            </span>
            <span className="sb-accordion__title">
              host · Пики нагрузки, тома 14д, бэкапы и события
            </span>
          </span>
          {renderSectionBadge(hostInPassport)}
        </button>

        {openSections.host && (
          <div className="sb-accordion__body">
            <HistoryHandleChips entries={hostHandles} />

            <fieldset className="sb-fieldset" disabled={historyDisabledAll}>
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
                    value={history.host.cpu_baseline_pct}
                    onChange={(e) =>
                      updateHostHist({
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
                    value={history.host.mem_baseline_pct}
                    onChange={(e) =>
                      updateHostHist({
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
                    value={history.host.diskio_baseline_pct}
                    onChange={(e) =>
                      updateHostHist({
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
                    Пики нагрузки CPU ({history.host.cpu_peaks.length})
                  </span>
                  <button
                    type="button"
                    className="sb-btn sb-btn--ghost sb-btn--xs"
                    onClick={() => {
                      const peak: ResourcePeakEvent = {
                        hours_ago: 2,
                        duration_minutes: 30,
                        peak_pct: 94,
                        process_name: server.live_state.host.top_process_name || "worker",
                      };
                      updateHostHist({
                        cpu_peaks: [...history.host.cpu_peaks, peak],
                      });
                    }}
                    data-testid="add-cpu-peak"
                  >
                    + Пик CPU
                  </button>
                </div>
                {history.host.cpu_peaks.map((peak, idx) => (
                  <div key={idx} className="sb-inline-row sb-inline-row--wrap">
                    <input
                      type="number"
                      min={0}
                      step={0.5}
                      className="sb-input sb-input--xs"
                      value={peak.hours_ago}
                      aria-label={`Пик CPU ${idx + 1}: часов назад`}
                      onChange={(e) => {
                        const next = history.host.cpu_peaks.map((p, i) =>
                          i === idx
                            ? {
                                ...p,
                                hours_ago: Math.max(0, Number(e.target.value) || 0),
                              }
                            : p,
                        );
                        updateHostHist({ cpu_peaks: next });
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
                        const next = history.host.cpu_peaks.map((p, i) =>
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
                        updateHostHist({ cpu_peaks: next });
                      }}
                    />
                    <span className="sb-unit">%</span>
                    <input
                      type="text"
                      className="sb-input sb-input--sm sb-flex-1"
                      value={peak.process_name}
                      title="Процесс в пике"
                      onChange={(e) => {
                        const next = history.host.cpu_peaks.map((p, i) =>
                          i === idx ? { ...p, process_name: e.target.value } : p,
                        );
                        updateHostHist({ cpu_peaks: next });
                      }}
                    />
                    <button
                      type="button"
                      className="sb-btn sb-btn--ghost sb-btn--xs"
                      onClick={() =>
                        updateHostHist({
                          cpu_peaks: history.host.cpu_peaks.filter(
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

              {/* 14d Volume Growth */}
              <div className="sb-subpanel">
                <div className="sb-subpanel__head">
                  <span className="sb-label sb-label--sm">
                    Тома и рост за 14 дней (<code>host.volumes_usage</code>)
                  </span>
                </div>
                {history.host.volumes.map((vol, idx) => {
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
                              const next = history.host.volumes.map((v, i) =>
                                i === idx ? { ...v, mountpoint: e.target.value } : v,
                              );
                              updateHostHist({ volumes: next });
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
                              const next = history.host.volumes.map((v, i) =>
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
                              updateHostHist({ volumes: next });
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
                              const next = history.host.volumes.map((v, i) =>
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
                              updateHostHist({ volumes: next });
                            }}
                          />
                        </div>
                        <div className="sb-field">
                          <label className="sb-label sb-label--xs">Рост (ГиБ/сут)</label>
                          <input
                            type="number"
                            min={0}
                            step={0.05}
                            className="sb-input sb-input--sm"
                            value={vol.growth_gib_per_day}
                            onChange={(e) => {
                              const next = history.host.volumes.map((v, i) =>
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
                              updateHostHist({ volumes: next });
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
                      updateHostHist({
                        backup_files: [...history.host.backup_files, file],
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
                      value={history.host.backup_dir ?? ""}
                      placeholder="/backup/pg"
                      onChange={(e) =>
                        updateHostHist({
                          backup_dir: e.target.value.trim()
                            ? e.target.value
                            : null,
                        })
                      }
                    />
                  </div>
                  <div className="sb-field sb-field--checkbox-end">
                    <label className="sb-checkbox-label">
                      <input
                        type="checkbox"
                        checked={history.sync_backup_path_with_passport}
                        onChange={(e) =>
                          updateHistory((curr) => ({
                            ...curr,
                            sync_backup_path_with_passport: e.target.checked,
                          }))
                        }
                        data-testid="toggle-sync-backup-path"
                      />
                      Синхронизировать путь бэкапов с паспортом
                    </label>
                  </div>
                </div>

                {history.host.backup_files.map((bf, idx) => (
                  <div key={`${bf.filename}-${idx}`} className="sb-inline-row sb-inline-row--wrap">
                    <input
                      type="text"
                      className="sb-input sb-input--sm sb-flex-1"
                      value={bf.filename}
                      onChange={(e) => {
                        const next = history.host.backup_files.map((item, i) =>
                          i === idx ? { ...item, filename: e.target.value } : item,
                        );
                        updateHostHist({ backup_files: next });
                      }}
                    />
                    <input
                      type="number"
                      min={0}
                      step={0.5}
                      className="sb-input sb-input--xs"
                      value={bf.age_hours}
                      onChange={(e) => {
                        const next = history.host.backup_files.map((item, i) =>
                          i === idx
                            ? {
                                ...item,
                                age_hours: Math.max(0, Number(e.target.value) || 0),
                              }
                            : item,
                        );
                        updateHostHist({ backup_files: next });
                      }}
                    />
                    <span className="sb-rel-time">
                      {formatRelativeHoursAgo(bf.age_hours)}
                    </span>
                    <button
                      type="button"
                      className="sb-btn sb-btn--ghost sb-btn--xs"
                      onClick={() =>
                        updateHostHist({
                          backup_files: history.host.backup_files.filter(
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

              {/* Scheduled jobs relative timestamps */}
              {history.host.sched_jobs.length > 0 && (
                <div className="sb-subpanel">
                  <span className="sb-label sb-label--sm">
                    История запусков cron (<code>host.sched_jobs</code>)
                  </span>
                  {history.host.sched_jobs.map((job, idx) => (
                    <div key={`${job.name}-${idx}`} className="sb-inline-row sb-inline-row--wrap">
                      <code className="sb-container-name">{job.name}</code>
                      <span className="sb-rel-time" data-testid={`sched-job-rel-${job.name}`}>
                        последний запуск: {formatRelativeHoursAgo(job.last_run_hours_ago)}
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
                            const next = history.host.sched_jobs.map((j, i) =>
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
                            updateHostHist({ sched_jobs: next });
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
                        updateHostHist({
                          service_events: [...history.host.service_events, ev],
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
                        updateHostHist({
                          auth_events: [...history.host.auth_events, ev],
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
                        updateHostHist({
                          log_errors: [...history.host.log_errors, ev],
                        });
                      }}
                    >
                      + Ошибка журнала
                    </button>
                  </div>
                </div>

                {history.host.service_events.map((ev, idx) => (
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
                        updateHostHist({
                          service_events: history.host.service_events.filter(
                            (_, i) => i !== idx,
                          ),
                        })
                      }
                    >
                      ×
                    </button>
                  </div>
                ))}

                {history.host.auth_events.map((ev, idx) => (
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
                        updateHostHist({
                          auth_events: history.host.auth_events.filter(
                            (_, i) => i !== idx,
                          ),
                        })
                      }
                    >
                      ×
                    </button>
                  </div>
                ))}

                {history.host.log_errors.map((ev, idx) => (
                  <div key={`logerr-${idx}`} className="sb-inline-row sb-inline-row--wrap">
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
                        updateHostHist({
                          log_errors: history.host.log_errors.filter(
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

              {!server.capabilities.supports_gpu &&
                server.capabilities.disabled_reasons.gpu && (
                  <p className="sb-muted-note">
                    <strong>GPU:</strong> {server.capabilities.disabled_reasons.gpu}
                  </p>
                )}
            </fieldset>
          </div>
        )}
      </div>

      {/* Accordion: web Type A */}
      <div
        className="sb-accordion"
        data-testid="history-accordion-web"
        data-in-passport={String(webInPassport)}
      >
        <button
          type="button"
          className="sb-accordion__trigger"
          aria-expanded={openSections.web}
          onClick={() => toggleSection("web")}
          data-testid="history-accordion-trigger-web"
        >
          <span className="sb-accordion__title-group">
            <span className="sb-accordion__chevron" aria-hidden="true">
              {openSections.web ? "▾" : "▸"}
            </span>
            <span className="sb-accordion__title">
              web · История HTTP-ошибок и проб доступности
            </span>
          </span>
          {renderSectionBadge(webInPassport)}
        </button>

        {openSections.web && (
          <div className="sb-accordion__body">
            <HistoryHandleChips entries={webHandles} />

            {!server.capabilities.supports_web && (
              <div className="sb-disabled-callout" role="note">
                {server.capabilities.disabled_reasons.web ||
                  "На данном VPS отсутствует веб-сервер."}
              </div>
            )}

            <fieldset className="sb-fieldset" disabled={webDisabled}>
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
                    value={history.web.probe_success_rate_pct}
                    onChange={(e) =>
                      updateWebHist({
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
                    value={history.web.probe_avg_latency_ms}
                    onChange={(e) =>
                      updateWebHist({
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
                    HTTP-ошибки ({history.web.error_events.length})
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
                      updateWebHist({
                        error_events: [...history.web.error_events, ev],
                      });
                    }}
                  >
                    + HTTP-ошибка
                  </button>
                </div>
                {history.web.error_events.map((ev, idx) => (
                  <div key={idx} className="sb-inline-row sb-inline-row--wrap">
                    <input
                      type="number"
                      min={400}
                      max={599}
                      className="sb-input sb-input--xs"
                      value={ev.status_code}
                      onChange={(e) => {
                        const next = history.web.error_events.map((item, i) =>
                          i === idx
                            ? {
                                ...item,
                                status_code: Number(e.target.value) || 502,
                              }
                            : item,
                        );
                        updateWebHist({ error_events: next });
                      }}
                    />
                    <input
                      type="text"
                      className="sb-input sb-input--sm sb-flex-1"
                      value={ev.top_url}
                      onChange={(e) => {
                        const next = history.web.error_events.map((item, i) =>
                          i === idx ? { ...item, top_url: e.target.value } : item,
                        );
                        updateWebHist({ error_events: next });
                      }}
                    />
                    <span className="sb-rel-time">
                      {formatRelativeHoursAgo(ev.first_hours_ago)}
                    </span>
                    <button
                      type="button"
                      className="sb-btn sb-btn--ghost sb-btn--xs"
                      onClick={() =>
                        updateWebHist({
                          error_events: history.web.error_events.filter(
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

              <div className="sb-subpanel">
                <div className="sb-subpanel__head">
                  <span className="sb-label sb-label--sm">
                    Провалы HTTP-проб ({history.web.probe_outages.length})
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
                      updateWebHist({
                        probe_outages: [...history.web.probe_outages, out],
                      });
                    }}
                  >
                    + Провал пробы
                  </button>
                </div>
                {history.web.probe_outages.map((out, idx) => (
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
                        updateWebHist({
                          probe_outages: history.web.probe_outages.filter(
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

      {/* Accordion: docker Type A */}
      <div
        className="sb-accordion"
        data-testid="history-accordion-docker"
        data-in-passport={String(dockerInPassport)}
      >
        <button
          type="button"
          className="sb-accordion__trigger"
          aria-expanded={openSections.docker}
          onClick={() => toggleSection("docker")}
          data-testid="history-accordion-trigger-docker"
        >
          <span className="sb-accordion__title-group">
            <span className="sb-accordion__chevron" aria-hidden="true">
              {openSections.docker ? "▾" : "▸"}
            </span>
            <span className="sb-accordion__title">
              docker · События и ресурсы контейнеров
            </span>
          </span>
          {renderSectionBadge(dockerInPassport)}
        </button>

        {openSections.docker && (
          <div className="sb-accordion__body">
            <HistoryHandleChips entries={dockerHandles} />

            {!server.capabilities.supports_docker && (
              <div
                className="sb-disabled-callout"
                role="note"
                data-testid="history-docker-disabled-reason"
              >
                {server.capabilities.disabled_reasons.docker ||
                  "На данном VPS не установлен Docker Engine."}
              </div>
            )}

            <fieldset className="sb-fieldset" disabled={dockerDisabled}>
              <div className="sb-subpanel">
                <div className="sb-subpanel__head">
                  <span className="sb-label sb-label--sm">
                    Ресурсы контейнеров ({history.docker.container_resources.length})
                  </span>
                </div>
                {history.docker.container_resources.map((res, idx) => (
                  <div key={res.container} className="sb-inline-row sb-inline-row--wrap">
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
                          const next = history.docker.container_resources.map(
                            (r, i) =>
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
                          updateDockerHist({ container_resources: next });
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
                          const next = history.docker.container_resources.map(
                            (r, i) =>
                              i === idx
                                ? {
                                    ...r,
                                    mem_mb: Math.max(
                                      0,
                                      Number(e.target.value) || 0,
                                    ),
                                  }
                                : r,
                          );
                          updateDockerHist({ container_resources: next });
                        }}
                      />
                    </label>
                  </div>
                ))}
              </div>

              <div className="sb-subpanel">
                <div className="sb-subpanel__head">
                  <span className="sb-label sb-label--sm">
                    События контейнеров ({history.docker.container_events.length})
                  </span>
                  <button
                    type="button"
                    className="sb-btn sb-btn--ghost sb-btn--xs"
                    onClick={() => {
                      const defaultName =
                        server.capabilities.default_containers[0] ?? "worker";
                      const ev: DockerEventHistoryEntry = {
                        container: defaultName,
                        action: "oom",
                        restarts: 2,
                        exit_code: 137,
                        hours_ago: 1.5,
                      };
                      updateDockerHist({
                        container_events: [
                          ...history.docker.container_events,
                          ev,
                        ],
                      });
                    }}
                  >
                    + Событие
                  </button>
                </div>
                {history.docker.container_events.map((ev, idx) => (
                  <div key={idx} className="sb-inline-row sb-inline-row--wrap">
                    <code className="sb-container-name">{ev.container}</code>
                    <select
                      className="sb-select sb-select--xs"
                      value={ev.action}
                      onChange={(e) => {
                        const next = history.docker.container_events.map(
                          (item, i) =>
                            i === idx
                              ? {
                                  ...item,
                                  action: e.target
                                    .value as DockerEventHistoryEntry["action"],
                                }
                              : item,
                        );
                        updateDockerHist({ container_events: next });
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
                        updateDockerHist({
                          container_events:
                            history.docker.container_events.filter(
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
    </div>
  );
}
