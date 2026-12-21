/**
 * Focused hook for server inventory, server detail fetching, server deletion,
 * and add-server preflight/replacement flows.
 *
 * Security invariant: SSH private keys are NEVER stored in React state or refs —
 * `AddFormDraft`, `LocalAddFormSummary`, and `PendingAddReplace` strictly hold
 * only non-secret metadata (`ip`, `user`, `description`, `admissionId`).
 */

import type React from "react";
import { useCallback, useEffect, useRef, useState } from "react";

import { type StackhandApiClient } from "../api/client";
import {
  type ServerDetailResponse,
  type ServerListItem,
  isProtectedInstallSnapshot,
} from "../api/types";
import { generateCommandId } from "../utils/commandId";
import { type SessionStreamStore } from "./useSessionStream";
import { type AppView } from "./useShellNavigation";

export interface AddFormDraft {
  ip: string;
  user: string;
  description: string;
}

export interface LocalAddFormSummary {
  ip: string;
  user: string;
  description: string;
}

export interface ServerListState {
  status: "idle" | "loading" | "loaded" | "error";
  items: ServerListItem[];
  error: string | null;
}

export interface ServerDetailState {
  serverId: string | null;
  status: "idle" | "loading" | "loaded" | "not_found" | "error";
  data: ServerDetailResponse | null;
  error: string | null;
}

export interface RegistryWarning {
  id: number;
  serverName: string;
  message: string;
}

export type ServerListFocusRequest =
  | { kind: "delete-trigger"; serverId: string }
  | { kind: "tile"; serverId: string }
  | { kind: "add-server" };

export interface PendingAddReplace {
  admissionId: string;
  ip: string;
  user: string;
  description: string;
  targetReplaceSessionId: string;
  targetTitle: string;
  createCommandId: string;
}

export interface AddPreflightOutcome {
  ok: boolean;
  status: number;
  errorField?: "ip" | "user" | "key" | "description";
  errorMessage?: string;
  openedReplaceModal?: boolean;
}

const EMPTY_ADD_DRAFT: AddFormDraft = { ip: "", user: "", description: "" };

export interface ServersStoreHookOptions {
  api: StackhandApiClient;
  stream: SessionStreamStore;
  viewRef: React.MutableRefObject<AppView>;
  setView: React.Dispatch<React.SetStateAction<AppView>>;
  showToast: (msg: string) => void;
}

export interface ServersStore {
  serverList: ServerListState;
  serverDetail: ServerDetailState;
  loadServers: () => Promise<ServerListItem[] | null>;
  fetchServerDetail: (serverId: string) => Promise<void>;
  retryServerDetail: () => Promise<void>;
  deleteTarget: ServerListItem | null;
  isDeletingServer: boolean;
  requestDeleteServer: (server: ServerListItem) => void;
  cancelDeleteServer: () => void;
  clearDeleteTarget: () => void;
  confirmDeleteServer: () => Promise<boolean>;
  pendingServerListFocus: ServerListFocusRequest | null;
  clearPendingServerListFocus: () => void;
  registryWarning: RegistryWarning | null;
  dismissRegistryWarning: () => void;
  addFormDraft: AddFormDraft;
  updateAddFormField: (field: keyof AddFormDraft, value: string) => void;
  resetAddFormDraft: () => void;
  localAddFormSummaries: Record<string, LocalAddFormSummary>;
  pendingAddReplace: PendingAddReplace | null;
  clearPendingAddReplace: () => void;
  isConfirmingAddReplace: boolean;
  preflightAndStartAdd: (params: {
    ip: string;
    user: string;
    sshKey: string;
    description: string;
  }) => Promise<AddPreflightOutcome>;
  cancelAddReplace: () => void;
  confirmAddReplace: () => Promise<{ ok: boolean; errorMessage?: string }>;
}

export function useServersStore({
  api,
  stream,
  viewRef,
  setView,
  showToast,
}: ServersStoreHookOptions): ServersStore {
  const {
    activeSessionIdRef,
    sessionsRef,
    sessionCacheRef,
    setActiveSessionImmediate,
    ensureActiveStream,
    refreshRegistry,
    refreshSessionSnapshot,
  } = stream;

  const [serverList, setServerList] = useState<ServerListState>({
    status: "idle",
    items: [],
    error: null,
  });
  const serverListRef = useRef<ServerListState>(serverList);
  serverListRef.current = serverList;

  const [serverDetail, setServerDetail] = useState<ServerDetailState>({
    serverId: null,
    status: "idle",
    data: null,
    error: null,
  });
  const detailRequestSeqRef = useRef(0);
  const detailAbortRef = useRef<AbortController | null>(null);

  const [deleteTarget, setDeleteTarget] = useState<ServerListItem | null>(null);
  const deleteTargetRef = useRef<ServerListItem | null>(null);
  deleteTargetRef.current = deleteTarget;

  const [isDeletingServer, setIsDeletingServer] = useState(false);
  const isDeletingServerRef = useRef(false);

  const [pendingServerListFocus, setPendingServerListFocus] =
    useState<ServerListFocusRequest | null>(null);

  const [registryWarning, setRegistryWarning] = useState<RegistryWarning | null>(null);
  const registryWarningSeqRef = useRef(0);
  const registryWarningTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Add server form (strictly 3 non-secret fields; NEVER sshKey) & local add-chat summary
  const [addFormDraft, setAddFormDraft] = useState<AddFormDraft>(EMPTY_ADD_DRAFT);
  const [localAddFormSummaries, setLocalAddFormSummaries] = useState<
    Record<string, LocalAddFormSummary>
  >({});
  const [pendingAddReplace, setPendingAddReplace] = useState<PendingAddReplace | null>(null);
  const [isConfirmingAddReplace, setIsConfirmingAddReplace] = useState(false);

  useEffect(() => {
    return () => {
      if (detailAbortRef.current) {
        detailAbortRef.current.abort();
      }
      if (registryWarningTimerRef.current) {
        clearTimeout(registryWarningTimerRef.current);
      }
    };
  }, []);

  const showRegistryWarning = useCallback((serverName: string, message: string) => {
    if (registryWarningTimerRef.current) {
      clearTimeout(registryWarningTimerRef.current);
      registryWarningTimerRef.current = null;
    }
    const nextId = registryWarningSeqRef.current + 1;
    registryWarningSeqRef.current = nextId;
    setRegistryWarning({ id: nextId, serverName, message });
    registryWarningTimerRef.current = setTimeout(() => {
      setRegistryWarning((curr) => (curr && curr.id === nextId ? null : curr));
      if (registryWarningSeqRef.current === nextId) {
        registryWarningTimerRef.current = null;
      }
    }, 8500);
  }, []);

  const dismissRegistryWarning = useCallback(() => {
    if (registryWarningTimerRef.current) {
      clearTimeout(registryWarningTimerRef.current);
      registryWarningTimerRef.current = null;
    }
    setRegistryWarning(null);
  }, []);

  const clearPendingServerListFocus = useCallback(() => {
    setPendingServerListFocus(null);
  }, []);

  const clearDeleteTarget = useCallback(() => {
    deleteTargetRef.current = null;
    setDeleteTarget(null);
  }, []);

  const clearPendingAddReplace = useCallback(() => {
    setPendingAddReplace(null);
  }, []);

  const resetAddFormDraft = useCallback(() => {
    setAddFormDraft(EMPTY_ADD_DRAFT);
  }, []);

  const loadServers = useCallback(async (): Promise<ServerListItem[] | null> => {
    setServerList((prev) => ({
      ...prev,
      status: prev.status === "loaded" ? "loaded" : "loading",
      error: null,
    }));
    const res = await api.listServers();
    if (res.ok) {
      setServerList({ status: "loaded", items: res.data, error: null });
      return res.data;
    }
    setServerList({
      status: "error",
      items: [],
      error: res.message || "Не удалось загрузить список серверов.",
    });
    return null;
  }, [api]);

  const fetchServerDetail = useCallback(
    async (serverId: string) => {
      if (detailAbortRef.current) {
        detailAbortRef.current.abort();
      }
      const controller = new AbortController();
      detailAbortRef.current = controller;
      const reqSeq = detailRequestSeqRef.current + 1;
      detailRequestSeqRef.current = reqSeq;

      setServerDetail({
        serverId,
        status: "loading",
        data: null,
        error: null,
      });

      try {
        const res = await api.getServer(serverId, controller.signal);
        if (reqSeq !== detailRequestSeqRef.current) {
          return;
        }
        if (res.ok) {
          setServerDetail({
            serverId,
            status: "loaded",
            data: res.data,
            error: null,
          });
        } else if (res.status === 404) {
          setServerDetail({
            serverId,
            status: "not_found",
            data: null,
            error: null,
          });
        } else {
          setServerDetail({
            serverId,
            status: "error",
            data: null,
            error: res.message || "Не удалось загрузить сведения о сервере.",
          });
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        if (reqSeq !== detailRequestSeqRef.current) {
          return;
        }
        setServerDetail({
          serverId,
          status: "error",
          data: null,
          error: "Не удалось загрузить сведения о сервере.",
        });
      }
    },
    [api],
  );

  const retryServerDetail = useCallback(async () => {
    const current = viewRef.current;
    if (current.kind === "server-detail") {
      await fetchServerDetail(current.serverId);
    }
  }, [fetchServerDetail, viewRef]);

  // Server deletion
  const requestDeleteServer = useCallback(
    (server: ServerListItem) => {
      dismissRegistryWarning();
      setPendingServerListFocus(null);
      deleteTargetRef.current = server;
      setDeleteTarget(server);
    },
    [dismissRegistryWarning],
  );

  const cancelDeleteServer = useCallback(() => {
    if (isDeletingServerRef.current) {
      return;
    }
    const target = deleteTargetRef.current;
    deleteTargetRef.current = null;
    setDeleteTarget(null);
    if (target) {
      setPendingServerListFocus({ kind: "delete-trigger", serverId: target.server_id });
    }
  }, []);

  const confirmDeleteServer = useCallback(async (): Promise<boolean> => {
    const target = deleteTargetRef.current;
    if (!target || isDeletingServerRef.current) {
      return false;
    }
    const deletedIndex = serverListRef.current.items.findIndex(
      (item) => item.server_id === target.server_id,
    );
    isDeletingServerRef.current = true;
    setIsDeletingServer(true);
    try {
      const res = await api.deleteServer(target.server_id);
      deleteTargetRef.current = null;
      setDeleteTarget(null);
      if (res.ok) {
        const refreshed = await loadServers();
        if (refreshed !== null) {
          if (refreshed.length === 0) {
            setPendingServerListFocus({ kind: "add-server" });
          } else {
            const nextIdx =
              deletedIndex >= 0 && deletedIndex < refreshed.length
                ? deletedIndex
                : refreshed.length - 1;
            const nextServer = refreshed[nextIdx];
            if (nextServer) {
              setPendingServerListFocus({ kind: "tile", serverId: nextServer.server_id });
            }
          }
        }
        if (res.data.warning) {
          showRegistryWarning(target.server_name, res.data.warning);
        } else {
          showToast(`Запись ${target.server_name} удалена`);
        }
        return true;
      }
      await loadServers();
      showToast(res.message || "Не удалось удалить сервер.");
      return false;
    } finally {
      isDeletingServerRef.current = false;
      setIsDeletingServer(false);
    }
  }, [api, loadServers, showRegistryWarning, showToast]);

  // Add server form
  const updateAddFormField = useCallback((field: keyof AddFormDraft, value: string) => {
    setAddFormDraft((prev) => ({ ...prev, [field]: value }));
    // Modifying any field invalidates any previously held replacement admission.
    setPendingAddReplace(null);
  }, []);

  const openCreatedAddSession = useCallback(
    async (sessionId: string, summary: LocalAddFormSummary): Promise<void> => {
      setActiveSessionImmediate(sessionId);
      setLocalAddFormSummaries((prev) => ({ ...prev, [sessionId]: summary }));
      setAddFormDraft(EMPTY_ADD_DRAFT);
      setPendingAddReplace(null);
      setView({ kind: "session", sessionId, isArchiveView: false });

      await refreshRegistry();
      const snap = await refreshSessionSnapshot(sessionId, { ensureStream: true });
      if (snap && snap.closed === null && activeSessionIdRef.current === sessionId) {
        ensureActiveStream(sessionId, snap.cursor);
      }
    },
    [
      activeSessionIdRef,
      ensureActiveStream,
      refreshRegistry,
      refreshSessionSnapshot,
      setActiveSessionImmediate,
      setView,
    ],
  );

  const preflightAndStartAdd = useCallback(
    async (params: {
      ip: string;
      user: string;
      sshKey: string;
      description: string;
    }): Promise<AddPreflightOutcome> => {
      // Never proceed during protected installation.
      const curActiveId = activeSessionIdRef.current;
      const curActiveSnap = curActiveId ? sessionCacheRef.current[curActiveId]?.snapshot : null;
      if (curActiveSnap && isProtectedInstallSnapshot(curActiveSnap)) {
        return {
          ok: false,
          status: 409,
          errorMessage: "Сейчас устанавливаются логгеры. Дождитесь завершения установки.",
        };
      }

      // Discard any prior admission before starting a fresh preflight check.
      setPendingAddReplace(null);

      const preflightRes = await api.preflightServer({
        "conn-ip": params.ip,
        "conn-user": params.user,
        "conn-ssh-key": params.sshKey,
        description: params.description,
      });

      if (!preflightRes.ok) {
        if (preflightRes.status === 409) {
          void loadServers();
          return {
            ok: false,
            status: 409,
            errorField: "ip",
            errorMessage: preflightRes.message,
          };
        }
        return {
          ok: false,
          status: preflightRes.status,
          errorMessage: preflightRes.message,
        };
      }

      const admissionId = preflightRes.data.admission_id;
      const canonicalIp = preflightRes.data.ip;
      const canonicalUser = preflightRes.data.user;

      // Re-check active session after async preflight.
      const activeAfterPreflight = activeSessionIdRef.current;
      const activeSnapAfter = activeAfterPreflight
        ? sessionCacheRef.current[activeAfterPreflight]?.snapshot
        : null;

      if (activeAfterPreflight !== null) {
        if (activeSnapAfter && isProtectedInstallSnapshot(activeSnapAfter)) {
          return {
            ok: false,
            status: 409,
            errorMessage: "Сейчас устанавливаются логгеры. Дождитесь завершения установки.",
          };
        }
        const entry = sessionsRef.current.find((s) => s.session_id === activeAfterPreflight);
        setPendingAddReplace({
          admissionId,
          ip: canonicalIp,
          user: canonicalUser,
          description: params.description,
          targetReplaceSessionId: activeAfterPreflight,
          targetTitle: entry?.title ?? "Текущий чат",
          createCommandId: generateCommandId("create-add"),
        });
        return { ok: true, status: 200, openedReplaceModal: true };
      }

      // No active session -> create `add` session directly (ZERO `prompt` input sent!).
      const createRes = await api.createSession({
        mode: "add",
        command_id: generateCommandId("create-add"),
        admission_id: admissionId,
      });

      if (!createRes.ok) {
        if (createRes.status === 409) {
          await refreshRegistry();
          if (activeSessionIdRef.current) {
            await refreshSessionSnapshot(activeSessionIdRef.current, { ensureStream: true });
          }
        }
        return {
          ok: false,
          status: createRes.status,
          errorMessage: createRes.message,
        };
      }

      await openCreatedAddSession(createRes.data.session_id, {
        ip: canonicalIp,
        user: canonicalUser,
        description: params.description,
      });
      return { ok: true, status: 200, openedReplaceModal: false };
    },
    [
      activeSessionIdRef,
      api,
      loadServers,
      openCreatedAddSession,
      refreshRegistry,
      refreshSessionSnapshot,
      sessionCacheRef,
      sessionsRef,
    ],
  );

  const cancelAddReplace = useCallback(() => {
    if (!isConfirmingAddReplace) {
      // Discarding pendingAddReplace ensures old admission_id is NEVER reused after cancel/edit.
      setPendingAddReplace(null);
    }
  }, [isConfirmingAddReplace]);

  const confirmAddReplace = useCallback(async (): Promise<{
    ok: boolean;
    errorMessage?: string;
  }> => {
    const pending = pendingAddReplace;
    if (!pending || isConfirmingAddReplace) {
      return { ok: false };
    }

    const activeSnap = activeSessionIdRef.current
      ? sessionCacheRef.current[activeSessionIdRef.current]?.snapshot
      : null;
    if (activeSnap && isProtectedInstallSnapshot(activeSnap)) {
      setPendingAddReplace(null);
      showToast("Сейчас устанавливаются логгеры. Дождитесь завершения установки.");
      return { ok: false, errorMessage: "Сейчас устанавливаются логгеры." };
    }

    setIsConfirmingAddReplace(true);
    try {
      const createRes = await api.createSession({
        mode: "add",
        command_id: pending.createCommandId,
        admission_id: pending.admissionId,
        replace_session_id: pending.targetReplaceSessionId,
      });

      if (!createRes.ok) {
        setPendingAddReplace(null);
        if (createRes.status === 409) {
          await refreshRegistry();
          if (activeSessionIdRef.current) {
            await refreshSessionSnapshot(activeSessionIdRef.current, { ensureStream: true });
          }
        }
        showToast(createRes.message);
        return { ok: false, errorMessage: createRes.message };
      }

      await openCreatedAddSession(createRes.data.session_id, {
        ip: pending.ip,
        user: pending.user,
        description: pending.description,
      });
      return { ok: true };
    } finally {
      setIsConfirmingAddReplace(false);
    }
  }, [
    activeSessionIdRef,
    api,
    isConfirmingAddReplace,
    openCreatedAddSession,
    pendingAddReplace,
    refreshRegistry,
    refreshSessionSnapshot,
    sessionCacheRef,
    showToast,
  ]);

  return {
    serverList,
    serverDetail,
    loadServers,
    fetchServerDetail,
    retryServerDetail,
    deleteTarget,
    isDeletingServer,
    requestDeleteServer,
    cancelDeleteServer,
    clearDeleteTarget,
    confirmDeleteServer,
    pendingServerListFocus,
    clearPendingServerListFocus,
    registryWarning,
    dismissRegistryWarning,
    addFormDraft,
    updateAddFormField,
    resetAddFormDraft,
    localAddFormSummaries,
    pendingAddReplace,
    clearPendingAddReplace,
    isConfirmingAddReplace,
    preflightAndStartAdd,
    cancelAddReplace,
    confirmAddReplace,
  };
}
