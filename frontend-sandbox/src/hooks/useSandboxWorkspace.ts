import { useCallback, useEffect, useMemo, useState } from "react";
import {
  fetchHandlesMatrix,
  fetchPresets,
  fetchStandDefaults,
  fetchStands,
  fetchState,
  fetchStatus,
} from "../api/client";
import type {
  AppliedStateSnapshot,
  ApplyJobState,
  ConnectionMode,
  HandleMatrixEntry,
  SandboxDesiredState,
  SandboxStatusResponse,
  ServerIncidentPreset,
  ServerSandboxConfig,
  StandDemoPreset,
  StandId,
  StandSummary,
} from "../api/types";
import type { ApplyPanelError } from "../components/ApplyProgressPanel";
import { applyServerIncidentPreset } from "../utils/presets";
import {
  deepClone,
  isServerModified,
  validateServerLocal,
} from "../utils/sandbox";
import type { JobAttachOptions } from "./useApplyJob";

export function useSandboxWorkspace() {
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
  const [initialActiveJob, setInitialActiveJob] =
    useState<ApplyJobState | null>(null);
  const [standDefaults, setStandDefaults] =
    useState<SandboxDesiredState | null>(null);
  const [draft, setDraft] = useState<SandboxDesiredState | null>(null);
  const [bootLoading, setBootLoading] = useState(true);
  const [bootError, setBootError] = useState<string | null>(null);
  const [switchingStand, setSwitchingStand] = useState(false);
  const [workspaceError, setWorkspaceError] = useState<ApplyPanelError | null>(
    null,
  );

  const [selectedHostName, setSelectedHostName] = useState<string | null>(null);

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

  const syncFromCompletedJob = useCallback(
    (finalJob: ApplyJobState, options: JobAttachOptions) => {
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
    },
    [],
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
          setInitialActiveJob(initialSnapshot.active_job);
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
    };
  }, [loadPresetsForMode]);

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
      setWorkspaceError(null);
      try {
        const defaults = await fetchStandDefaults(
          standId,
          connectionMode,
          cafeCount,
        );
        setStandDefaults(deepClone(defaults));
        setDraft(deepClone(defaults));
      } catch (err) {
        setWorkspaceError({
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

  const handleSelectStand = useCallback(
    (standId: StandId) => {
      const mode: ConnectionMode = draft?.connection_mode ?? "public";
      const cafeCount = standId === "K-20" ? (draft?.cafe_count ?? 20) : 20;
      void loadStandDefaults(standId, mode, cafeCount);
    },
    [draft, loadStandDefaults],
  );

  const handleSelectConnectionMode = useCallback(
    (mode: ConnectionMode) => {
      if (!draft || draft.connection_mode === mode) {
        return;
      }
      const cafeCount =
        draft.stand_id === "K-20" ? (draft.cafe_count ?? 20) : 20;
      void loadPresetsForMode(mode);
      void loadStandDefaults(draft.stand_id, mode, cafeCount);
    },
    [draft, loadPresetsForMode, loadStandDefaults],
  );

  const handleChangeCafeCount = useCallback(
    (count: number) => {
      if (!draft || draft.stand_id !== "K-20") {
        return;
      }
      void loadStandDefaults("K-20", draft.connection_mode, count);
    },
    [draft, loadStandDefaults],
  );

  const handleUpdateServer = useCallback((updated: ServerSandboxConfig) => {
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
  }, []);

  const handleApplyServerPreset = useCallback(
    (hostName: string, preset: ServerIncidentPreset) => {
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
    },
    [standDefaults],
  );

  const handleSelectStandPreset = useCallback(
    async (preset: StandDemoPreset, disabled: boolean) => {
      if (disabled || switchingStand) {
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
    },
    [standDefaults, switchingStand],
  );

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

  // Single JSON.stringify pass per server; modifiedCount derives directly from modifiedHostNames.size.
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

  const handleResetSingleServer = useCallback(
    (hostName: string) => {
      const baseServer =
        baselineState?.servers.find((s) => s.host_name === hostName) ??
        standDefaults?.servers.find((s) => s.host_name === hostName);
      if (!baseServer) {
        return;
      }
      handleUpdateServer(deepClone(baseServer));
    },
    [baselineState, standDefaults, handleUpdateServer],
  );

  // «Отменить правки»: returns draft to applied_state (including its stand!) when present, else current stand defaults.
  const handleRevertDraft = useCallback(async () => {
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
  }, [appliedSnapshot, standDefaults]);

  // «Сбросить к дефолтам стенда»: reloads pristine defaults for currently selected stand.
  const handleResetToStandDefaults = useCallback(() => {
    if (!draft) return;
    const cafeCount = draft.stand_id === "K-20" ? (draft.cafe_count ?? 20) : 20;
    void loadStandDefaults(draft.stand_id, draft.connection_mode, cafeCount);
  }, [draft, loadStandDefaults]);

  const handleReturnToAppliedStand = useCallback(() => {
    void handleRevertDraft();
  }, [handleRevertDraft]);

  const totalLocalErrors = useMemo(() => {
    if (!draft) return 0;
    return draft.servers.reduce(
      (acc, srv) => acc + validateServerLocal(srv).length,
      0,
    );
  }, [draft]);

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
    () => draft?.servers.find((s) => s.host_name === selectedHostName) ?? null,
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

  const clearWorkspaceError = useCallback(() => {
    setWorkspaceError(null);
  }, []);

  return {
    stands,
    matrixEntries,
    serverPresets,
    standPresets,
    activePresetId,
    presetToast,
    setPresetToast,
    status,
    statusLoading,
    statusError,
    refreshStatus,
    appliedSnapshot,
    initialActiveJob,
    draft,
    bootLoading,
    bootError,
    switchingStand,
    workspaceError,
    clearWorkspaceError,
    setSelectedHostName,
    selectedServer,
    tier1Servers,
    tier2Servers,
    modifiedHostNames,
    modifiedCount,
    totalLocalErrors,
    appliedStand,
    hasCrossStandDivergence,
    activeStandSummary,
    statusWarningForBar,
    syncFromCompletedJob,
    handleSelectStand,
    handleSelectConnectionMode,
    handleChangeCafeCount,
    handleUpdateServer,
    handleApplyServerPreset,
    handleSelectStandPreset,
    handleResetSingleServer,
    handleRevertDraft,
    handleResetToStandDefaults,
    handleReturnToAppliedStand,
  };
}
