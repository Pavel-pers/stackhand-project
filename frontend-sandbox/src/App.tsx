import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  SandboxApiError,
  applyState,
  fetchHandlesMatrix,
  fetchPresets,
  fetchStandDefaults,
  fetchStands,
  fetchState,
  fetchStatus,
  restoreStandI,
  subscribeJobEvents,
} from "./api/client";
import type {
  AppliedStateSnapshot,
  ApplyJobState,
  ApplyStepEvent,
  ConnectionMode,
  HandleMatrixEntry,
  SandboxDesiredState,
  SandboxStatusResponse,
  ServerIncidentPreset,
  ServerSandboxConfig,
  StandDemoPreset,
  StandId,
  StandSummary,
} from "./api/types";
import {
  ApplyProgressPanel,
  type ApplyPanelError,
} from "./components/ApplyProgressPanel";
import { DbOnlyServerList } from "./components/DbOnlyServerList";
import { DemoScenariosStrip } from "./components/DemoScenariosStrip";
import { LiveServerTile } from "./components/LiveServerTile";
import { RestoreStandIDialog } from "./components/RestoreStandIDialog";
import { SandboxHeader } from "./components/SandboxHeader";
import { ServerConfigDrawer } from "./components/ServerConfigDrawer";
import { applyServerIncidentPreset } from "./utils/presets";
import {
  deepClone,
  formatMskTime,
  formatModifiedHostsRu,
  isServerModified,
  validateServerLocal,
} from "./utils/sandbox";

function mergeSteps(
  existing: ApplyStepEvent[],
  incoming: ApplyStepEvent,
): ApplyStepEvent[] {
  if (existing.some((ev) => ev.seq === incoming.seq)) {
    return existing;
  }
  return [...existing, incoming].sort((a, b) => a.seq - b.seq);
}

export function App() {
  const [stands, setStands] = useState<StandSummary[]>([]);
  const [matrixEntries, setMatrixEntries] = useState<HandleMatrixEntry[]>([]);
  const [serverPresets, setServerPresets] = useState<ServerIncidentPreset[]>(
    [],
  );
  const [standPresets, setStandPresets] = useState<StandDemoPreset[]>([]);
  const [activePresetId, setActivePresetId] = useState<string | null>(null);
  const [presetToast, setPresetToast] = useState<string | null>(null);

  const [status, setStatus] = useState<SandboxStatusResponse | null>(null);
  const [statusLoading, setStatusLoading] = useState(false);
  const [statusError, setStatusError] = useState<string | null>(null);

  const [appliedSnapshot, setAppliedSnapshot] =
    useState<AppliedStateSnapshot | null>(null);
  const [standDefaults, setStandDefaults] =
    useState<SandboxDesiredState | null>(null);
  const [draft, setDraft] = useState<SandboxDesiredState | null>(null);
  const [bootLoading, setBootLoading] = useState(true);
  const [bootError, setBootError] = useState<string | null>(null);
  const [switchingStand, setSwitchingStand] = useState(false);

  const [selectedHostName, setSelectedHostName] = useState<string | null>(null);

  const [activeJob, setActiveJob] = useState<ApplyJobState | null>(null);
  const [jobSteps, setJobSteps] = useState<ApplyStepEvent[]>([]);
  const [applyError, setApplyError] = useState<ApplyPanelError | null>(null);
  const [usingPollingFallback, setUsingPollingFallback] = useState(false);
  const [submittingApply, setSubmittingApply] = useState(false);

  const [restoreDialogOpen, setRestoreDialogOpen] = useState(false);
  const [submittingRestore, setSubmittingRestore] = useState(false);

  const unsubscribeRef = useRef<(() => void) | null>(null);

  const stopJobSubscription = useCallback(() => {
    if (unsubscribeRef.current !== null) {
      unsubscribeRef.current();
      unsubscribeRef.current = null;
    }
  }, []);

  const loadPresetsForMode = useCallback(async (mode: ConnectionMode) => {
    try {
      const catalog = await fetchPresets(mode);
      setServerPresets(catalog.server_presets);
      setStandPresets(catalog.stand_presets);
    } catch {
      // Presets are optional convenience helpers; keep workspace usable if unavailable.
    }
  }, []);

  const refreshStatus = useCallback(async () => {
    setStatusLoading(true);
    try {
      const nextStatus = await fetchStatus();
      setStatus(nextStatus);
      setStatusError(null);
    } catch (err) {
      setStatusError(
        err instanceof Error
          ? err.message
          : "Не удалось получить статус окружения.",
      );
    } finally {
      setStatusLoading(false);
    }
  }, []);

  const attachToJob = useCallback(
    (
      job: ApplyJobState,
      options: { syncDraftToAppliedOnComplete?: boolean } = {},
    ) => {
      stopJobSubscription();
      setActiveJob(job);
      setJobSteps(job.steps ?? []);
      setUsingPollingFallback(false);

      if (job.status === "completed" || job.status === "failed") {
        return;
      }

      unsubscribeRef.current = subscribeJobEvents(job.job_id, {
        onStep: (ev) => {
          setJobSteps((prev) => mergeSteps(prev, ev));
        },
        onJobSnapshot: (snapshot) => {
          setActiveJob(snapshot);
          if (snapshot.steps.length > 0) {
            setJobSteps(snapshot.steps);
          }
        },
        onFallbackPolling: () => {
          setUsingPollingFallback(true);
        },
        onComplete: (finalJob) => {
          setActiveJob(finalJob);
          if (finalJob.steps.length > 0) {
            setJobSteps(finalJob.steps);
          }
          unsubscribeRef.current = null;
          if (finalJob.status === "completed") {
            void fetchState()
              .then(async (snap) => {
                setAppliedSnapshot(snap);
                if (options.syncDraftToAppliedOnComplete) {
                  setSelectedHostName(null);
                  setActivePresetId(null);
                  setPresetToast(null);
                  if (snap.applied_state) {
                    setDraft(deepClone(snap.applied_state));
                    try {
                      const defaults = await fetchStandDefaults(
                        snap.applied_state.stand_id,
                        snap.applied_state.connection_mode,
                        snap.applied_state.cafe_count ?? 20,
                      );
                      setStandDefaults(deepClone(defaults));
                    } catch {
                      setStandDefaults(deepClone(snap.applied_state));
                    }
                  } else {
                    try {
                      const defaults = await fetchStandDefaults(
                        finalJob.stand_id,
                        finalJob.connection_mode,
                        20,
                      );
                      setStandDefaults(deepClone(defaults));
                      setDraft(deepClone(defaults));
                    } catch {
                      // Ignore fallback fetch errors.
                    }
                  }
                }
              })
              .catch(() => {
                // Keep UI responsive even if state refresh transiently fails.
              });
          }
          void refreshStatus();
        },
        onError: (err) => {
          setApplyError({
            code: "job_stream_error",
            message: err.message,
            issues: [],
          });
        },
      });
    },
    [refreshStatus, stopJobSubscription],
  );

  // Initial load: GET /api/state, /api/status, /api/stands, /api/handles-matrix
  useEffect(() => {
    let cancelled = false;

    const bootstrap = async () => {
      setBootLoading(true);
      setBootError(null);

      const [stateRes, statusRes, standsRes, matrixRes] =
        await Promise.allSettled([
          fetchState(),
          fetchStatus(),
          fetchStands(),
          fetchHandlesMatrix(),
        ]);

      if (cancelled) {
        return;
      }

      if (standsRes.status === "fulfilled") {
        setStands(standsRes.value.stands);
      }

      if (matrixRes.status === "fulfilled") {
        setMatrixEntries(matrixRes.value.entries);
      }

      if (statusRes.status === "fulfilled") {
        setStatus(statusRes.value);
        setStatusError(null);
      } else {
        setStatusError(
          statusRes.reason instanceof Error
            ? statusRes.reason.message
            : "Не удалось проверить /api/status.",
        );
      }

      let initialSnapshot: AppliedStateSnapshot | null = null;
      if (stateRes.status === "fulfilled") {
        initialSnapshot = stateRes.value;
        setAppliedSnapshot(initialSnapshot);
      }

      try {
        const initialMode: ConnectionMode =
          initialSnapshot?.applied_state?.connection_mode ?? "public";
        void loadPresetsForMode(initialMode);

        if (initialSnapshot?.applied_state) {
          const applied = initialSnapshot.applied_state;
          setDraft(deepClone(applied));
          const defaults = await fetchStandDefaults(
            applied.stand_id,
            applied.connection_mode,
            applied.cafe_count ?? 20,
          );
          if (!cancelled) {
            setStandDefaults(deepClone(defaults));
          }
        } else {
          const defaults = await fetchStandDefaults("M", "public", 20);
          if (!cancelled) {
            setStandDefaults(deepClone(defaults));
            setDraft(deepClone(defaults));
          }
        }

        if (!cancelled && initialSnapshot?.active_job) {
          attachToJob(initialSnapshot.active_job);
        }
      } catch (err) {
        if (!cancelled) {
          setBootError(
            err instanceof Error
              ? err.message
              : "Не удалось загрузить начальное состояние стенда.",
          );
        }
      } finally {
        if (!cancelled) {
          setBootLoading(false);
        }
      }
    };

    void bootstrap();

    return () => {
      cancelled = true;
      stopJobSubscription();
    };
  }, [attachToJob, loadPresetsForMode, stopJobSubscription]);

  const loadStandDefaults = useCallback(
    async (
      standId: StandId,
      connectionMode: ConnectionMode,
      cafeCount = 20,
    ) => {
      setSwitchingStand(true);
      setSelectedHostName(null);
      setActivePresetId(null);
      setPresetToast(null);
      try {
        const defaults = await fetchStandDefaults(
          standId,
          connectionMode,
          cafeCount,
        );
        setStandDefaults(deepClone(defaults));
        setDraft(deepClone(defaults));
      } catch (err) {
        setApplyError({
          code: "load_defaults_error",
          message:
            err instanceof Error
              ? err.message
              : `Не удалось загрузить дефолты стенда ${standId}.`,
          issues: [],
        });
      } finally {
        setSwitchingStand(false);
      }
    },
    [],
  );

  const handleSelectStand = (standId: StandId) => {
    const mode: ConnectionMode = draft?.connection_mode ?? "public";
    const cafeCount = standId === "K-20" ? (draft?.cafe_count ?? 20) : 20;
    void loadStandDefaults(standId, mode, cafeCount);
  };

  const handleSelectConnectionMode = (mode: ConnectionMode) => {
    if (!draft || draft.connection_mode === mode) {
      return;
    }
    const cafeCount = draft.stand_id === "K-20" ? (draft.cafe_count ?? 20) : 20;
    void loadPresetsForMode(mode);
    void loadStandDefaults(draft.stand_id, mode, cafeCount);
  };

  const handleChangeCafeCount = (count: number) => {
    if (!draft || draft.stand_id !== "K-20") {
      return;
    }
    void loadStandDefaults("K-20", draft.connection_mode, count);
  };

  const handleUpdateServer = (updated: ServerSandboxConfig) => {
    setActivePresetId(null);
    setDraft((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        servers: prev.servers.map((srv) =>
          srv.host_name === updated.host_name ? updated : srv,
        ),
      };
    });
  };

  const handleApplyServerPreset = (
    hostName: string,
    preset: ServerIncidentPreset,
  ) => {
    setActivePresetId(null);
    const defaultSrv = standDefaults?.servers.find(
      (s) => s.host_name === hostName,
    );
    setDraft((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        servers: prev.servers.map((srv) =>
          srv.host_name === hostName
            ? applyServerIncidentPreset(srv, preset, defaultSrv)
            : srv,
        ),
      };
    });
  };

  const handleSelectStandPreset = async (preset: StandDemoPreset) => {
    if (isJobRunning || switchingStand) {
      return;
    }
    setSelectedHostName(null);
    setActivePresetId(preset.preset_id);
    const targetMode = preset.desired_state.connection_mode;
    const needsNewDefaults =
      !standDefaults ||
      standDefaults.stand_id !== preset.stand_id ||
      standDefaults.connection_mode !== targetMode;

    setDraft(deepClone(preset.desired_state));
    setPresetToast(
      `Пресет «${preset.title}» применён к черновику — нажмите «Применить состояние» для разворачивания.`,
    );

    if (needsNewDefaults) {
      try {
        const defaults = await fetchStandDefaults(
          preset.stand_id,
          targetMode,
          preset.desired_state.cafe_count ?? 20,
        );
        setStandDefaults(deepClone(defaults));
      } catch {
        // Draft already reflects the selected demo preset.
      }
    }
  };

  const isSameStandContextAsApplied = Boolean(
    draft &&
      appliedSnapshot?.applied_state &&
      draft.stand_id === appliedSnapshot.applied_state.stand_id &&
      draft.connection_mode === appliedSnapshot.applied_state.connection_mode &&
      draft.cafe_count === appliedSnapshot.applied_state.cafe_count,
  );

  const baselineState: SandboxDesiredState | null = isSameStandContextAsApplied
    ? (appliedSnapshot?.applied_state ?? standDefaults)
    : standDefaults;

  const modifiedHostNames = useMemo(() => {
    const set = new Set<string>();
    if (!draft || !baselineState) {
      return set;
    }
    const baseByName = new Map(
      baselineState.servers.map((s) => [s.host_name, s]),
    );
    for (const srv of draft.servers) {
      if (isServerModified(srv, baseByName.get(srv.host_name))) {
        set.add(srv.host_name);
      }
    }
    return set;
  }, [draft, baselineState]);

  const modifiedCount =
    draft &&
    baselineState &&
    (draft.stand_id !== baselineState.stand_id ||
      draft.connection_mode !== baselineState.connection_mode ||
      draft.cafe_count !== baselineState.cafe_count)
      ? draft.servers.length
      : modifiedHostNames.size;

  const handleResetSingleServer = (hostName: string) => {
    const baseServer =
      baselineState?.servers.find((s) => s.host_name === hostName) ??
      standDefaults?.servers.find((s) => s.host_name === hostName);
    if (!baseServer) {
      return;
    }
    handleUpdateServer(deepClone(baseServer));
  };

  // «Отменить правки»: returns draft to applied_state (including its stand!) when present, else current stand defaults.
  const handleRevertDraft = async () => {
    setSelectedHostName(null);
    setActivePresetId(null);
    setPresetToast(null);
    if (appliedSnapshot?.applied_state) {
      const applied = appliedSnapshot.applied_state;
      setDraft(deepClone(applied));
      try {
        const defaults = await fetchStandDefaults(
          applied.stand_id,
          applied.connection_mode,
          applied.cafe_count ?? 20,
        );
        setStandDefaults(deepClone(defaults));
      } catch {
        // Applied snapshot already restored into draft; keep it intact.
      }
      return;
    }
    if (standDefaults) {
      setDraft(deepClone(standDefaults));
    }
  };

  // «Сбросить к дефолтам стенда»: reloads pristine defaults for currently selected stand.
  const handleResetToStandDefaults = () => {
    if (!draft) return;
    const cafeCount = draft.stand_id === "K-20" ? (draft.cafe_count ?? 20) : 20;
    void loadStandDefaults(draft.stand_id, draft.connection_mode, cafeCount);
  };

  const handleReturnToAppliedStand = () => {
    void handleRevertDraft();
  };

  const totalLocalErrors = useMemo(() => {
    if (!draft) return 0;
    return draft.servers.reduce(
      (acc, srv) => acc + validateServerLocal(srv).length,
      0,
    );
  }, [draft]);

  const isJobRunning =
    submittingApply ||
    submittingRestore ||
    activeJob?.status === "running" ||
    activeJob?.status === "pending";

  const handleConfirmRestoreStandI = async () => {
    if (isJobRunning) {
      return;
    }
    const mode: ConnectionMode = draft?.connection_mode ?? "public";
    setSubmittingRestore(true);
    setApplyError(null);
    try {
      const startedJob = await restoreStandI(mode);
      setRestoreDialogOpen(false);
      attachToJob(startedJob, { syncDraftToAppliedOnComplete: true });
    } catch (err) {
      setRestoreDialogOpen(false);
      if (err instanceof SandboxApiError) {
        setApplyError({
          status: err.status,
          code: err.code,
          message: err.message,
          issues: err.issues,
        });
      } else {
        setApplyError({
          code: "restore_request_error",
          message:
            err instanceof Error
              ? err.message
              : "Ошибка сети при отправке POST /api/restore-stand-i.",
          issues: [],
        });
      }
    } finally {
      setSubmittingRestore(false);
    }
  };

  const handleApply = async () => {
    if (!draft || isJobRunning) {
      return;
    }

    if (totalLocalErrors > 0) {
      const issues = draft.servers.flatMap((srv, idx) =>
        validateServerLocal(srv).map((msg) => ({
          path: `servers[${idx}] (${srv.host_name})`,
          code: "local_validation",
          message: msg,
        })),
      );
      setApplyError({
        status: 422,
        code: "local_validation",
        message:
          "Исправьте ошибки валидации U01/live в карточках серверов перед применением.",
        issues,
      });
      return;
    }

    setSubmittingApply(true);
    setApplyError(null);
    try {
      const startedJob = await applyState(draft);
      attachToJob(startedJob);
    } catch (err) {
      if (err instanceof SandboxApiError) {
        setApplyError({
          status: err.status,
          code: err.code,
          message: err.message,
          issues: err.issues,
        });
      } else {
        setApplyError({
          code: "apply_request_error",
          message:
            err instanceof Error
              ? err.message
              : "Ошибка сети при отправке POST /api/apply.",
          issues: [],
        });
      }
      // Draft is NEVER reset on error.
    } finally {
      setSubmittingApply(false);
    }
  };

  const tier1Servers = useMemo(
    () =>
      (draft?.servers ?? []).filter(
        (s) => s.host_kind === "live_vps" || s.host_kind === "virtual_target",
      ),
    [draft],
  );

  const tier2Servers = useMemo(
    () => (draft?.servers ?? []).filter((s) => s.host_kind === "db_only"),
    [draft],
  );

  const selectedServer = useMemo(
    () =>
      draft?.servers.find((s) => s.host_name === selectedHostName) ?? null,
    [draft, selectedHostName],
  );

  const appliedStand = appliedSnapshot?.applied_stand ?? null;
  const hasCrossStandDivergence = Boolean(
    appliedStand && draft && draft.stand_id !== appliedStand,
  );

  const activeStandSummary = stands.find(
    (s) => s.stand_id === (draft?.stand_id ?? "M"),
  );

  const statusWarningForBar =
    status?.stackhand.state === "protected_install"
      ? "В Stackhand идёт установка тулкита — применение заблокировано (409)."
      : status?.stackhand.state === "client_mode"
        ? "Stackhand работает в --env client — сброс БД недоступен."
        : null;

  return (
    <div className="sb-app sb-shell">
      <SandboxHeader
        stands={stands}
        activeStandId={draft?.stand_id ?? "M"}
        connectionMode={draft?.connection_mode ?? "public"}
        status={status}
        statusLoading={statusLoading}
        statusError={statusError}
        disabledSwitching={isJobRunning || switchingStand}
        onSelectStand={handleSelectStand}
        onSelectConnectionMode={handleSelectConnectionMode}
        onRefreshStatus={() => void refreshStatus()}
      />

      <main className="sb-main">
        {/* Applied vs Draft Status Strip */}
        <div className="sb-status-strip" data-testid="applied-draft-strip">
          <div className="sb-status-strip__primary">
            {appliedStand ? (
              <>
                <span>
                  Сейчас на стенде: <strong>{appliedStand}</strong> (
                  {formatMskTime(appliedSnapshot?.applied_at)})
                </span>
                <span className="sb-sep" aria-hidden="true">
                  ·
                </span>
                <span>
                  В черновике:{" "}
                  {hasCrossStandDivergence ? (
                    <strong>
                      стенд {draft?.stand_id}
                      {modifiedCount > 0
                        ? ` (${formatModifiedHostsRu(modifiedCount)})`
                        : " (дефолты)"}
                    </strong>
                  ) : modifiedCount > 0 ? (
                    <strong>{formatModifiedHostsRu(modifiedCount)}</strong>
                  ) : (
                    <span>без изменений</span>
                  )}
                </span>
              </>
            ) : (
              <>
                <span>Стенд ещё не применялся</span>
                {draft && (
                  <>
                    <span className="sb-sep" aria-hidden="true">
                      ·
                    </span>
                    <span>
                      В черновике: стенд <strong>{draft.stand_id}</strong> (
                      {modifiedCount > 0
                        ? formatModifiedHostsRu(modifiedCount)
                        : "без изменений"}
                      )
                    </span>
                  </>
                )}
              </>
            )}
          </div>

          {activeStandSummary && (
            <div className="sb-status-strip__desc">
              {activeStandSummary.description}
            </div>
          )}
        </div>

        {/* Cross-Stand Divergence Banner */}
        {hasCrossStandDivergence && draft && appliedStand && (
          <div
            className="sb-divergence-banner"
            role="status"
            data-testid="cross-stand-banner"
          >
            <div>
              <strong>Расхождение со стендом:</strong> Сейчас на серверах
              применён стенд <strong>{appliedStand}</strong>, а вы редактируете
              черновик стенда <strong>{draft.stand_id}</strong>.
            </div>
            <button
              type="button"
              className="sb-btn sb-btn--amber sb-btn--sm"
              onClick={handleReturnToAppliedStand}
              disabled={isJobRunning}
              data-testid="return-to-applied-stand-btn"
            >
              Вернуться к стенду {appliedStand}
            </button>
          </div>
        )}

        {/* Apply Progress / Post-Apply / Error Panel */}
        <ApplyProgressPanel
          job={activeJob}
          steps={jobSteps}
          error={applyError}
          usingPollingFallback={usingPollingFallback}
          stackhandUrl={status?.stackhand.url}
          onDismiss={() => {
            setApplyError(null);
            if (!isJobRunning) {
              setActiveJob(null);
              setJobSteps([]);
            }
          }}
        />

        {bootLoading ? (
          <div className="sb-loading-card">Загрузка конфигурации стенда…</div>
        ) : bootError || !draft ? (
          <div className="sb-apply-alert sb-apply-alert--error" role="alert">
            <strong>Ошибка инициализации:</strong>{" "}
            {bootError ?? "Не удалось получить состояние песочницы."}
          </div>
        ) : (
          <div className="sb-workspace">
            {/* 1-Click Stand Demo Scenarios (draft-only) */}
            <DemoScenariosStrip
              presets={standPresets}
              activePresetId={activePresetId}
              disabled={isJobRunning || switchingStand}
              toastMessage={presetToast}
              onSelectPreset={(preset) => void handleSelectStandPreset(preset)}
              onDismissToast={() => setPresetToast(null)}
            />

            {/* Tier 1 — Live VPS & Virtual Targets */}
            <section
              className="sb-section"
              aria-labelledby="tier1-heading"
              data-testid="tier1-live-vps"
            >
              <div className="sb-section__header">
                <div>
                  <h2 id="tier1-heading" className="sb-section__title">
                    Живые VPS стенда
                    <span className="sb-section__count">
                      {tier1Servers.length}
                    </span>
                  </h2>
                  <p className="sb-section__subtitle">
                    Нажмите на карточку хоста или кнопку «Настроить», чтобы
                    изменить присутствие в Stackhand, паспорт U01,
                    live-состояние и синтетику Type A.
                  </p>
                </div>
              </div>

              {tier1Servers.length === 0 ? (
                <div
                  className="sb-empty-card sb-empty-card--k20"
                  data-testid="tier1-empty-k20"
                >
                  В стенде {draft.stand_id} нет живых VPS (0 SSH-мутаций,
                  мгновенное применение) — все серверы ниже являются записями
                  только в БД Stackhand.
                </div>
              ) : (
                <div className="sb-tile-grid">
                  {tier1Servers.map((srv) => (
                    <LiveServerTile
                      key={srv.host_name}
                      server={srv}
                      modified={modifiedHostNames.has(srv.host_name)}
                      onConfigure={setSelectedHostName}
                    />
                  ))}
                </div>
              )}
            </section>

            {/* Tier 2 — DB-only records */}
            {tier2Servers.length > 0 && (
              <DbOnlyServerList
                standId={draft.stand_id}
                cafeCount={draft.cafe_count}
                servers={tier2Servers}
                modifiedHostNames={modifiedHostNames}
                disabledControls={isJobRunning || switchingStand}
                onChangeCafeCount={handleChangeCafeCount}
                onConfigure={setSelectedHostName}
              />
            )}
          </div>
        )}
      </main>

      {/* Sticky Bottom Action Bar (CP-S2-F1: position: sticky inside flex column shell) */}
      <footer className="sb-action-bar" data-testid="sticky-action-bar">
        <div className="sb-action-bar__inner">
          <div className="sb-action-bar__info">
            {statusWarningForBar ? (
              <span
                className="sb-action-bar__warn"
                data-testid="action-bar-warning"
              >
                ⚠ {statusWarningForBar}
              </span>
            ) : totalLocalErrors > 0 ? (
              <span className="sb-action-bar__warn">
                ⚠ Найдено ошибок валидации в черновике: {totalLocalErrors}
              </span>
            ) : draft ? (
              <span className="sb-action-bar__summary">
                Черновик: стенд <strong>{draft.stand_id}</strong> (
                <code>{draft.connection_mode}</code>) · серверов:{" "}
                {draft.servers.length}
                {modifiedCount > 0 && (
                  <> · {formatModifiedHostsRu(modifiedCount)}</>
                )}
              </span>
            ) : null}
          </div>

          <div className="sb-action-bar__buttons">
            <button
              type="button"
              className="sb-btn sb-btn--warning-outline"
              onClick={() => setRestoreDialogOpen(true)}
              disabled={isJobRunning || switchingStand}
              data-testid="btn-restore-stand-i"
            >
              Вернуть стенд в чистый Stand I
            </button>

            <button
              type="button"
              className="sb-btn sb-btn--ghost"
              onClick={handleResetToStandDefaults}
              disabled={!draft || isJobRunning || switchingStand}
              data-testid="btn-reset-stand-defaults"
            >
              Сбросить к дефолтам стенда
            </button>

            <button
              type="button"
              className="sb-btn sb-btn--secondary"
              onClick={() => void handleRevertDraft()}
              disabled={!draft || isJobRunning || switchingStand}
              data-testid="btn-revert-draft"
            >
              Отменить правки
            </button>

            <button
              type="button"
              className="sb-btn sb-btn--primary"
              onClick={() => void handleApply()}
              disabled={!draft || isJobRunning || switchingStand}
              data-testid="btn-apply-state"
            >
              {isJobRunning ? "Применение…" : "Применить состояние"}
            </button>
          </div>
        </div>
      </footer>

      <ServerConfigDrawer
        server={selectedServer}
        matrixEntries={matrixEntries}
        serverPresets={serverPresets}
        onChange={handleUpdateServer}
        onApplyServerPreset={handleApplyServerPreset}
        onResetServer={handleResetSingleServer}
        onClose={() => setSelectedHostName(null)}
      />

      <RestoreStandIDialog
        open={restoreDialogOpen}
        connectionMode={draft?.connection_mode ?? "public"}
        busy={submittingRestore}
        onCancel={() => setRestoreDialogOpen(false)}
        onConfirm={() => void handleConfirmRestoreStandI()}
      />
    </div>
  );
}

export default App;
