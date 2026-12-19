/**
 * Centralized Stackhand tab state, REST/SSE synchronization, drafts, and idempotent commands.
 */

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import {
  type SessionEventStreamHandle,
  StackhandApiClient,
  defaultApiClient,
} from "../api/client";
import {
  type ChatRegistryEntry,
  type FeedbackRequest,
  type ServerDetailResponse,
  type ServerListItem,
  type SessionInputPayload,
  type SessionSnapshotResponse,
  isProtectedInstallSnapshot,
} from "../api/types";
import { generateCommandId } from "../utils/commandId";
import { type SessionCacheEntry, applySnapshot, applyStreamEvent } from "./sessionModel";

export type AppView =
  | { kind: "new-chat" }
  | { kind: "chats" }
  | { kind: "session"; sessionId: string; isArchiveView: boolean }
  | { kind: "servers" }
  | { kind: "server-detail"; serverId: string }
  | { kind: "add-server" };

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

export interface FeedbackEntryState {
  rating: "up" | "down" | null;
  comment: string;
  submitting: boolean;
  error: string | null;
  submittedRating: "up" | "down" | null;
  pendingCommandId: string | null;
  pendingPayloadKey: string | null;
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

export interface StackhandContextValue {
  api: StackhandApiClient;
  view: AppView;
  drawerOpen: boolean;
  setDrawerOpen: (open: boolean) => void;

  // Navigation
  navigateTo: (next: AppView) => void;
  openSession: (sessionId: string) => void;
  openServerDetail: (serverId: string) => void;
  openAddServerForm: () => void;
  cancelAddServerForm: () => void;

  // Registry & sessions
  activeSessionId: string | null;
  sessions: ChatRegistryEntry[];
  activeSnapshot: SessionSnapshotResponse | null;
  isProtectedInstall: boolean;
  sessionCache: Record<string, SessionCacheEntry>;
  sessionLoading: Record<string, boolean>;
  sessionError: Record<string, string | null>;
  submittingInput: Record<string, boolean>;
  sessionInputError: Record<string, string | null>;
  refreshRegistry: () => Promise<void>;
  refreshSessionSnapshot: (sessionId: string) => Promise<SessionSnapshotResponse | null>;

  // New chat prompt & inline replacement
  newPromptDraft: string;
  setNewPromptDraft: (val: string) => void;
  inlineReplaceWarning: boolean;
  dismissInlineReplaceWarning: () => void;
  newChatError: string | null;
  isCreatingWork: boolean;
  submitNewPrompt: (confirmReplace?: boolean) => Promise<void>;

  // Working/add chat drafts & commands
  replyDrafts: Record<string, string>;
  setReplyDraft: (sessionId: string, waitId: string, val: string) => void;
  remarkDrafts: Record<string, string>;
  setRemarkDraft: (sessionId: string, waitId: string, val: string) => void;
  continuationOpen: Record<string, boolean>;
  setContinuationOpen: (sessionId: string, open: boolean) => void;
  continuationDrafts: Record<string, string>;
  setContinuationDraft: (sessionId: string, val: string) => void;
  sendReply: (sessionId: string, waitId: string) => Promise<void>;
  sendCardConfirm: (sessionId: string, waitId: string) => Promise<void>;
  sendCardRemark: (sessionId: string, waitId: string, text?: string) => Promise<void>;
  sendCardDecline: (sessionId: string, waitId: string) => Promise<void>;
  sendContinuationPrompt: (sessionId: string, waitId: string) => Promise<void>;
  sendStop: (sessionId: string) => Promise<void>;

  // Feedback
  feedbackState: Record<string, FeedbackEntryState>;
  selectFeedbackRating: (sessionId: string, messageId: string, rating: "up" | "down") => void;
  setFeedbackComment: (sessionId: string, messageId: string, comment: string) => void;
  cancelFeedback: (sessionId: string, messageId: string) => void;
  submitFeedback: (sessionId: string, messageId: string) => Promise<void>;

  // Servers & deletion
  serverList: ServerListState;
  serverDetail: ServerDetailState;
  loadServers: () => Promise<ServerListItem[] | null>;
  retryServerDetail: () => Promise<void>;
  deleteTarget: ServerListItem | null;
  isDeletingServer: boolean;
  requestDeleteServer: (server: ServerListItem) => void;
  cancelDeleteServer: () => void;
  confirmDeleteServer: () => Promise<boolean>;
  pendingServerListFocus: ServerListFocusRequest | null;
  clearPendingServerListFocus: () => void;
  registryWarning: RegistryWarning | null;
  dismissRegistryWarning: () => void;

  // Add server form & replacement modal
  addFormDraft: AddFormDraft;
  updateAddFormField: (field: keyof AddFormDraft, value: string) => void;
  localAddFormSummaries: Record<string, LocalAddFormSummary>;
  pendingAddReplace: PendingAddReplace | null;
  isConfirmingAddReplace: boolean;
  preflightAndStartAdd: (params: {
    ip: string;
    user: string;
    sshKey: string;
    description: string;
    serverName?: string;
  }) => Promise<AddPreflightOutcome>;
  cancelAddReplace: () => void;
  confirmAddReplace: () => Promise<{ ok: boolean; errorMessage?: string }>;

  // Toast
  toastMessage: string | null;
  showToast: (msg: string) => void;
}

const StackhandContext = createContext<StackhandContextValue | null>(null);

const EMPTY_ADD_DRAFT: AddFormDraft = { ip: "", user: "", description: "" };

const DEFAULT_FEEDBACK_ENTRY: FeedbackEntryState = {
  rating: null,
  comment: "",
  submitting: false,
  error: null,
  submittedRating: null,
  pendingCommandId: null,
  pendingPayloadKey: null,
};

export function makeFeedbackKey(sessionId: string, messageId: string): string {
  return `${sessionId}:${messageId}`;
}

export function makeWaitDraftKey(sessionId: string, waitId: string): string {
  return `${sessionId}:${waitId}`;
}

export interface StackhandProviderProps {
  apiClient?: StackhandApiClient;
  initialView?: AppView;
  children: React.ReactNode;
}

export function StackhandProvider({
  apiClient,
  initialView,
  children,
}: StackhandProviderProps): React.ReactElement {
  const api = useMemo(() => apiClient ?? defaultApiClient, [apiClient]);

  const [view, setView] = useState<AppView>(initialView ?? { kind: "new-chat" });
  const viewRef = useRef<AppView>(view);
  viewRef.current = view;
  const previousNonAddViewRef = useRef<AppView>({ kind: "servers" });

  const [drawerOpen, setDrawerOpen] = useState(false);

  // Registry & sessions
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const activeSessionIdRef = useRef<string | null>(null);
  activeSessionIdRef.current = activeSessionId;

  const [sessions, setSessions] = useState<ChatRegistryEntry[]>([]);
  const sessionsRef = useRef<ChatRegistryEntry[]>([]);
  sessionsRef.current = sessions;

  const [sessionCache, setSessionCache] = useState<Record<string, SessionCacheEntry>>({});
  const sessionCacheRef = useRef<Record<string, SessionCacheEntry>>({});
  sessionCacheRef.current = sessionCache;

  const [sessionLoading, setSessionLoading] = useState<Record<string, boolean>>({});
  const [sessionError, setSessionError] = useState<Record<string, string | null>>({});
  const [submittingInput, setSubmittingInput] = useState<Record<string, boolean>>({});
  const submittingInputRef = useRef<Record<string, boolean>>({});
  const [sessionInputError, setSessionInputError] = useState<Record<string, string | null>>({});

  // Single active SSE stream handle
  const activeStreamRef = useRef<{ sessionId: string; handle: SessionEventStreamHandle } | null>(
    null,
  );
  const snapshotRefreshInFlightRef = useRef<Record<string, boolean>>({});

  // New chat prompt & retry state
  const [newPromptDraft, setNewPromptDraftState] = useState("");
  const newPromptDraftRef = useRef("");
  newPromptDraftRef.current = newPromptDraft;

  const [inlineReplaceWarning, setInlineReplaceWarning] = useState(false);
  const [newChatError, setNewChatError] = useState<string | null>(null);
  const [isCreatingWork, setIsCreatingWork] = useState(false);
  const isCreatingWorkRef = useRef(false);

  const pendingWorkAttemptRef = useRef<{
    fingerprint: string;
    createCommandId: string;
    promptCommandId: string;
    createdSessionId: string | null;
  } | null>(null);

  // Per-session/wait drafts & idempotent input command IDs
  const [replyDrafts, setReplyDrafts] = useState<Record<string, string>>({});
  const replyDraftsRef = useRef<Record<string, string>>({});
  replyDraftsRef.current = replyDrafts;

  const [remarkDrafts, setRemarkDrafts] = useState<Record<string, string>>({});
  const remarkDraftsRef = useRef<Record<string, string>>({});
  remarkDraftsRef.current = remarkDrafts;

  const [continuationOpen, setContinuationOpenMap] = useState<Record<string, boolean>>({});
  const [continuationDrafts, setContinuationDrafts] = useState<Record<string, string>>({});
  const continuationDraftsRef = useRef<Record<string, string>>({});
  continuationDraftsRef.current = continuationDrafts;

  const pendingInputCmdRef = useRef<Record<string, { commandId: string; fingerprint: string }>>({});

  // Feedback state
  const [feedbackState, setFeedbackState] = useState<Record<string, FeedbackEntryState>>({});
  const feedbackStateRef = useRef<Record<string, FeedbackEntryState>>({});
  feedbackStateRef.current = feedbackState;

  // Servers & deletion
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

  // Toast
  const [toastMessage, setToastMessage] = useState<string | null>(null);
  const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const showToast = useCallback((msg: string) => {
    if (toastTimerRef.current) {
      clearTimeout(toastTimerRef.current);
    }
    setToastMessage(msg);
    toastTimerRef.current = setTimeout(() => {
      setToastMessage(null);
      toastTimerRef.current = null;
    }, 3500);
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

  const closeActiveStream = useCallback(() => {
    if (activeStreamRef.current) {
      activeStreamRef.current.handle.close();
      activeStreamRef.current = null;
    }
  }, []);

  // Load servers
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

  // Forward-declared refs for mutual recursion between stream handler and snapshot/registry refresh
  const refreshRegistryRef = useRef<(opts?: { skipStream?: boolean }) => Promise<void>>(
    async () => {},
  );
  const refreshSnapshotRef = useRef<
    (sid: string, opts?: { ensureStream?: boolean }) => Promise<SessionSnapshotResponse | null>
  >(async () => null);

  const ensureActiveStream = useCallback(
    (sessionId: string, cursor: number) => {
      // Never subscribe to closed sessions or open duplicate EventSources for the same session.
      const existing = activeStreamRef.current;
      if (existing && existing.sessionId === sessionId) {
        if (existing.handle.source.readyState !== EventSource.CLOSED) {
          return;
        }
        existing.handle.close();
        activeStreamRef.current = null;
      } else if (existing) {
        existing.handle.close();
        activeStreamRef.current = null;
      }

      const handle = api.openSessionEvents(sessionId, cursor, {
        onEvent: (envelope) => {
          // Foreign session guard: ignore events if stream no longer matches this session.
          if (activeStreamRef.current?.sessionId !== sessionId) {
            return;
          }
          const currentEntry = sessionCacheRef.current[sessionId];
          if (!currentEntry) {
            void refreshSnapshotRef.current(sessionId, { ensureStream: false });
            return;
          }
          const applied = applyStreamEvent(currentEntry, envelope);
          if (!applied.applied) {
            return;
          }
          const nextCache = {
            ...sessionCacheRef.current,
            [sessionId]: applied.entry,
          };
          sessionCacheRef.current = nextCache;
          setSessionCache(nextCache);

          if (applied.closedArrived) {
            if (activeStreamRef.current?.sessionId === sessionId) {
              activeStreamRef.current.handle.close();
              activeStreamRef.current = null;
            }
            const closedReason = applied.entry.snapshot.closed?.reason;
            if (applied.entry.snapshot.mode === "add" && closedReason === "added") {
              void loadServers();
            }
            void refreshRegistryRef.current();
            return;
          }

          if (applied.needsSnapshotRefresh) {
            void refreshSnapshotRef.current(sessionId, { ensureStream: false });
          }
        },
        onError: (source) => {
          // While EventSource is automatically reconnecting (`CONNECTING`), preserve the single subscription.
          if (source.readyState !== EventSource.CLOSED) {
            return;
          }
          if (activeStreamRef.current?.handle.source !== source) {
            return;
          }
          activeStreamRef.current.handle.close();
          activeStreamRef.current = null;

          // Permanent disconnect without `closed`: recover from fresh registry + snapshot BEFORE reopening stream.
          void (async () => {
            await refreshRegistryRef.current({ skipStream: true });
            const freshSnap = await refreshSnapshotRef.current(sessionId, { ensureStream: false });
            if (
              freshSnap &&
              freshSnap.closed === null &&
              activeSessionIdRef.current === sessionId
            ) {
              ensureActiveStream(sessionId, freshSnap.cursor);
            }
          })();
        },
      });

      activeStreamRef.current = { sessionId, handle };
    },
    [api, loadServers],
  );

  const refreshSessionSnapshot = useCallback(
    async (
      sessionId: string,
      opts: { ensureStream?: boolean } = {},
    ): Promise<SessionSnapshotResponse | null> => {
      if (snapshotRefreshInFlightRef.current[sessionId] && !opts.ensureStream) {
        return sessionCacheRef.current[sessionId]?.snapshot ?? null;
      }
      snapshotRefreshInFlightRef.current[sessionId] = true;
      if (!sessionCacheRef.current[sessionId]) {
        setSessionLoading((prev) => ({ ...prev, [sessionId]: true }));
      }
      try {
        const res = await api.getSession(sessionId);
        if (!res.ok) {
          setSessionError((prev) => ({ ...prev, [sessionId]: res.message }));
          if (res.status === 404) {
            void refreshRegistryRef.current();
          }
          return null;
        }
        setSessionError((prev) => ({ ...prev, [sessionId]: null }));
        const prevEntry = sessionCacheRef.current[sessionId];
        const nextEntry = applySnapshot(prevEntry, res.data);
        const nextCache = {
          ...sessionCacheRef.current,
          [sessionId]: nextEntry,
        };
        sessionCacheRef.current = nextCache;
        setSessionCache(nextCache);

        const isActive = activeSessionIdRef.current === sessionId;
        const newlyClosed =
          prevEntry !== undefined &&
          prevEntry.snapshot.closed === null &&
          nextEntry.snapshot.closed !== null;
        if (nextEntry.snapshot.closed !== null) {
          if (activeStreamRef.current?.sessionId === sessionId) {
            closeActiveStream();
          }
          if (
            (isActive || newlyClosed) &&
            nextEntry.snapshot.mode === "add" &&
            nextEntry.snapshot.closed.reason === "added"
          ) {
            void loadServers();
          }
          if (isActive) {
            void refreshRegistryRef.current();
          }
        } else if (isActive && opts.ensureStream !== false) {
          ensureActiveStream(sessionId, nextEntry.snapshot.cursor);
        }

        return nextEntry.snapshot;
      } finally {
        snapshotRefreshInFlightRef.current[sessionId] = false;
        setSessionLoading((prev) => ({ ...prev, [sessionId]: false }));
      }
    },
    [api, closeActiveStream, ensureActiveStream, loadServers],
  );
  refreshSnapshotRef.current = refreshSessionSnapshot;

  const refreshRegistry = useCallback(
    async (opts: { skipStream?: boolean } = {}) => {
      const res = await api.listSessions();
      if (!res.ok) {
        return;
      }
      const prevActive = activeSessionIdRef.current;
      const nextActive = res.data.active_session_id;
      activeSessionIdRef.current = nextActive;
      sessionsRef.current = res.data.sessions;
      setActiveSessionId(nextActive);
      setSessions(res.data.sessions);

      if (nextActive === null) {
        closeActiveStream();
        setInlineReplaceWarning(false);
        if (prevActive && sessionCacheRef.current[prevActive]?.snapshot.closed === null) {
          void refreshSessionSnapshot(prevActive, { ensureStream: false });
        }
      } else if (!opts.skipStream) {
        const cached = sessionCacheRef.current[nextActive];
        if (!cached || prevActive !== nextActive) {
          void refreshSessionSnapshot(nextActive, { ensureStream: true });
        } else if (cached.snapshot.closed === null) {
          ensureActiveStream(nextActive, cached.snapshot.cursor);
        }
      }
    },
    [api, closeActiveStream, ensureActiveStream, refreshSessionSnapshot],
  );
  refreshRegistryRef.current = refreshRegistry;

  // Initial load on mount & cleanup on unmount
  useEffect(() => {
    void (async () => {
      await refreshRegistry();
      const initView = viewRef.current;
      if (initView.kind === "session" && !sessionCacheRef.current[initView.sessionId]) {
        await refreshSessionSnapshot(initView.sessionId);
      }
    })();
    void loadServers();
    return () => {
      closeActiveStream();
      if (detailAbortRef.current) {
        detailAbortRef.current.abort();
      }
      if (toastTimerRef.current) {
        clearTimeout(toastTimerRef.current);
      }
      if (registryWarningTimerRef.current) {
        clearTimeout(registryWarningTimerRef.current);
      }
    };
  }, [closeActiveStream, loadServers, refreshRegistry, refreshSessionSnapshot]);

  const activeSnapshot = activeSessionId
    ? (sessionCache[activeSessionId]?.snapshot ?? null)
    : null;
  const isProtectedInstall = activeSnapshot ? isProtectedInstallSnapshot(activeSnapshot) : false;

  // Navigation helpers
  const navigateTo = useCallback(
    (next: AppView) => {
      if (next.kind === "add-server") {
        const curActive = activeSessionIdRef.current;
        const snap = curActive ? sessionCacheRef.current[curActive]?.snapshot : null;
        if (snap && isProtectedInstallSnapshot(snap)) {
          showToast("Дождитесь завершения установки.");
          return;
        }
        if (viewRef.current.kind !== "add-server") {
          previousNonAddViewRef.current = viewRef.current;
        }
      }
      setDrawerOpen(false);
      setInlineReplaceWarning(false);
      setDeleteTarget(null);
      setPendingAddReplace(null);
      setView(next);

      if (next.kind === "servers") {
        void loadServers();
      } else if (next.kind === "chats") {
        void refreshRegistry();
      }
    },
    [loadServers, refreshRegistry, showToast],
  );

  const openSession = useCallback(
    (sessionId: string) => {
      const cachedSnap = sessionCacheRef.current[sessionId]?.snapshot;
      const isLive =
        sessionId === activeSessionIdRef.current &&
        (cachedSnap === undefined || cachedSnap.closed === null);
      setDrawerOpen(false);
      setInlineReplaceWarning(false);
      setDeleteTarget(null);
      setPendingAddReplace(null);
      setView({ kind: "session", sessionId, isArchiveView: !isLive });
      void refreshSessionSnapshot(sessionId, { ensureStream: isLive });
    },
    [refreshSessionSnapshot],
  );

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

  const openServerDetail = useCallback(
    (serverId: string) => {
      dismissRegistryWarning();
      setDrawerOpen(false);
      setDeleteTarget(null);
      setPendingServerListFocus(null);
      setView({ kind: "server-detail", serverId });
      void fetchServerDetail(serverId);
    },
    [dismissRegistryWarning, fetchServerDetail],
  );

  const retryServerDetail = useCallback(async () => {
    const current = viewRef.current;
    if (current.kind === "server-detail") {
      await fetchServerDetail(current.serverId);
    }
  }, [fetchServerDetail]);

  const openAddServerForm = useCallback(() => {
    dismissRegistryWarning();
    setPendingServerListFocus(null);
    navigateTo({ kind: "add-server" });
  }, [dismissRegistryWarning, navigateTo]);

  const cancelAddServerForm = useCallback(() => {
    setAddFormDraft(EMPTY_ADD_DRAFT);
    setPendingAddReplace(null);
    const back = previousNonAddViewRef.current;
    if (back.kind === "server-detail") {
      openServerDetail(back.serverId);
    } else if (back.kind === "session") {
      openSession(back.sessionId);
    } else {
      navigateTo(back.kind === "add-server" ? { kind: "servers" } : back);
    }
  }, [navigateTo, openServerDetail, openSession]);

  // New chat prompt & replacement
  const setNewPromptDraft = useCallback((val: string) => {
    setNewPromptDraftState(val);
    newPromptDraftRef.current = val;
    setInlineReplaceWarning(false);
    setNewChatError(null);
  }, []);

  const dismissInlineReplaceWarning = useCallback(() => {
    setInlineReplaceWarning(false);
  }, []);

  const submitNewPrompt = useCallback(
    async (confirmReplace = false) => {
      const trimmed = newPromptDraftRef.current.trim();
      if (!trimmed || isCreatingWorkRef.current) {
        return;
      }

      const curActiveId = activeSessionIdRef.current;
      const curActiveSnap = curActiveId ? sessionCacheRef.current[curActiveId]?.snapshot : null;

      if (curActiveId !== null) {
        if (curActiveSnap && isProtectedInstallSnapshot(curActiveSnap)) {
          setInlineReplaceWarning(true);
          return;
        }
        if (!confirmReplace) {
          setInlineReplaceWarning(true);
          return;
        }
      }

      const replaceSessionId = confirmReplace && curActiveId ? curActiveId : undefined;
      const fingerprint = `${replaceSessionId ?? ""}\u0000${trimmed}`;
      let attempt = pendingWorkAttemptRef.current;
      if (!attempt || attempt.fingerprint !== fingerprint) {
        attempt = {
          fingerprint,
          createCommandId: generateCommandId("create-work"),
          promptCommandId: generateCommandId("prompt-init"),
          createdSessionId: null,
        };
        pendingWorkAttemptRef.current = attempt;
      }

      isCreatingWorkRef.current = true;
      setIsCreatingWork(true);
      setNewChatError(null);

      try {
        let sid = attempt.createdSessionId;
        if (!sid) {
          const createRes = await api.createSession({
            mode: "work",
            command_id: attempt.createCommandId,
            ...(replaceSessionId ? { replace_session_id: replaceSessionId } : {}),
          });

          if (!createRes.ok) {
            if (createRes.status === 409) {
              pendingWorkAttemptRef.current = null;
              setInlineReplaceWarning(false);
              setNewChatError(createRes.message);
              await refreshRegistry();
              if (activeSessionIdRef.current) {
                await refreshSessionSnapshot(activeSessionIdRef.current, { ensureStream: true });
              }
              return;
            }
            setNewChatError(createRes.message);
            return;
          }

          sid = createRes.data.session_id;
          attempt.createdSessionId = sid;
          activeSessionIdRef.current = sid;
          setActiveSessionId(sid);
        }

        const snap = await refreshSessionSnapshot(sid, { ensureStream: false });
        if (!snap) {
          setNewChatError("Не удалось получить снимок нового чата. Повторите отправку.");
          return;
        }

        if (snap.pending?.kind === "prompt") {
          const inputRes = await api.sendSessionInput(sid, {
            command_id: attempt.promptCommandId,
            input: {
              kind: "prompt",
              wait_id: snap.pending.id,
              text: trimmed,
            },
          });
          if (!inputRes.ok) {
            if (inputRes.status === 409) {
              pendingWorkAttemptRef.current = null;
              await refreshRegistry();
              await refreshSessionSnapshot(sid, { ensureStream: true });
              setNewChatError(inputRes.message);
              return;
            }
            setNewChatError(inputRes.message);
            return;
          }
        }

        // Accepted: clear draft, switch to new live chat, sync registry & SSE.
        pendingWorkAttemptRef.current = null;
        setNewPromptDraftState("");
        newPromptDraftRef.current = "";
        setInlineReplaceWarning(false);
        setNewChatError(null);
        setView({ kind: "session", sessionId: sid, isArchiveView: false });

        await refreshRegistry();
        const postSnap = await refreshSessionSnapshot(sid, { ensureStream: true });
        if (postSnap && postSnap.closed === null && activeSessionIdRef.current === sid) {
          ensureActiveStream(sid, postSnap.cursor);
        }
      } finally {
        isCreatingWorkRef.current = false;
        setIsCreatingWork(false);
      }
    },
    [api, ensureActiveStream, refreshRegistry, refreshSessionSnapshot],
  );

  // In-session drafts
  const setReplyDraft = useCallback((sessionId: string, waitId: string, val: string) => {
    const key = makeWaitDraftKey(sessionId, waitId);
    setReplyDrafts((prev) => {
      const next = { ...prev, [key]: val };
      replyDraftsRef.current = next;
      return next;
    });
    setSessionInputError((prev) => ({ ...prev, [sessionId]: null }));
  }, []);

  const setRemarkDraft = useCallback((sessionId: string, waitId: string, val: string) => {
    const key = makeWaitDraftKey(sessionId, waitId);
    setRemarkDrafts((prev) => {
      const next = { ...prev, [key]: val };
      remarkDraftsRef.current = next;
      return next;
    });
    setSessionInputError((prev) => ({ ...prev, [sessionId]: null }));
  }, []);

  const setContinuationOpen = useCallback((sessionId: string, open: boolean) => {
    setContinuationOpenMap((prev) => ({ ...prev, [sessionId]: open }));
  }, []);

  const setContinuationDraft = useCallback((sessionId: string, val: string) => {
    setContinuationDrafts((prev) => {
      const next = { ...prev, [sessionId]: val };
      continuationDraftsRef.current = next;
      return next;
    });
    setSessionInputError((prev) => ({ ...prev, [sessionId]: null }));
  }, []);

  const dispatchAddressedInput = useCallback(
    async (
      sessionId: string,
      actionKey: string,
      payload: SessionInputPayload,
      onAccepted: () => void,
    ) => {
      if (submittingInputRef.current[sessionId]) {
        return;
      }
      if (activeSessionIdRef.current !== sessionId) {
        return;
      }
      const entry = sessionCacheRef.current[sessionId];
      if (!entry || entry.snapshot.closed !== null) {
        return;
      }

      const fingerprint = JSON.stringify(payload);
      let cmdRecord = pendingInputCmdRef.current[actionKey];
      if (!cmdRecord || cmdRecord.fingerprint !== fingerprint) {
        cmdRecord = { commandId: generateCommandId(payload.kind), fingerprint };
        pendingInputCmdRef.current[actionKey] = cmdRecord;
      }

      submittingInputRef.current[sessionId] = true;
      setSubmittingInput((prev) => ({ ...prev, [sessionId]: true }));
      setSessionInputError((prev) => ({ ...prev, [sessionId]: null }));

      try {
        const res = await api.sendSessionInput(sessionId, {
          command_id: cmdRecord.commandId,
          input: payload,
        });

        if (!res.ok) {
          if (res.status === 409) {
            delete pendingInputCmdRef.current[actionKey];
            await refreshRegistry();
            await refreshSessionSnapshot(sessionId, {
              ensureStream: activeSessionIdRef.current === sessionId,
            });
          }
          setSessionInputError((prev) => ({ ...prev, [sessionId]: res.message }));
          return;
        }

        delete pendingInputCmdRef.current[actionKey];
        onAccepted();

        // Clear consumed wait locally before authoritative snapshot returns (prevents double-click).
        const latest = sessionCacheRef.current[sessionId];
        if (latest && payload.kind !== "stop") {
          const isConfirm = payload.kind === "confirm";
          const protectedStatus =
            latest.snapshot.current_status !== null && !latest.snapshot.current_status.can_stop
              ? latest.snapshot.current_status
              : { kind: "status" as const, text: "Устанавливаю логгеры…", can_stop: false };
          const cleared: SessionCacheEntry = {
            ...latest,
            snapshot: {
              ...latest.snapshot,
              pending: null,
              ...(isConfirm
                ? {
                    can_stop: false,
                    current_status: protectedStatus,
                  }
                : {}),
            },
          };
          sessionCacheRef.current = { ...sessionCacheRef.current, [sessionId]: cleared };
          setSessionCache(sessionCacheRef.current);
        }

        await refreshSessionSnapshot(sessionId, {
          ensureStream: activeSessionIdRef.current === sessionId,
        });
        if (payload.kind === "stop" || payload.kind === "decline") {
          await refreshRegistry();
        }
      } finally {
        submittingInputRef.current[sessionId] = false;
        setSubmittingInput((prev) => ({ ...prev, [sessionId]: false }));
      }
    },
    [api, refreshRegistry, refreshSessionSnapshot],
  );

  const sendReply = useCallback(
    async (sessionId: string, waitId: string) => {
      const entry = sessionCacheRef.current[sessionId];
      if (!entry || entry.snapshot.pending?.kind !== "question" || entry.snapshot.pending.id !== waitId) {
        return;
      }
      const key = makeWaitDraftKey(sessionId, waitId);
      const trimmed = (replyDraftsRef.current[key] ?? "").trim();
      if (!trimmed) {
        return;
      }
      await dispatchAddressedInput(
        sessionId,
        `reply:${sessionId}:${waitId}`,
        { kind: "reply", wait_id: waitId, text: trimmed },
        () => {
          setReplyDrafts((prev) => {
            const next = { ...prev };
            delete next[key];
            replyDraftsRef.current = next;
            return next;
          });
        },
      );
    },
    [dispatchAddressedInput],
  );

  const sendCardConfirm = useCallback(
    async (sessionId: string, waitId: string) => {
      const entry = sessionCacheRef.current[sessionId];
      if (!entry || entry.snapshot.pending?.kind !== "card" || entry.snapshot.pending.id !== waitId) {
        return;
      }
      const key = makeWaitDraftKey(sessionId, waitId);
      await dispatchAddressedInput(
        sessionId,
        `confirm:${sessionId}:${waitId}`,
        { kind: "confirm", wait_id: waitId },
        () => {
          setRemarkDrafts((prev) => {
            if (!(key in prev)) {
              return prev;
            }
            const next = { ...prev };
            delete next[key];
            remarkDraftsRef.current = next;
            return next;
          });
        },
      );
    },
    [dispatchAddressedInput],
  );

  const sendCardRemark = useCallback(
    async (sessionId: string, waitId: string, text?: string) => {
      const entry = sessionCacheRef.current[sessionId];
      if (!entry || entry.snapshot.pending?.kind !== "card" || entry.snapshot.pending.id !== waitId) {
        return;
      }
      const key = makeWaitDraftKey(sessionId, waitId);
      const trimmed = (text ?? remarkDraftsRef.current[key] ?? "").trim();
      if (!trimmed) {
        return;
      }
      await dispatchAddressedInput(
        sessionId,
        `remark:${sessionId}:${waitId}`,
        { kind: "remark", wait_id: waitId, text: trimmed },
        () => {
          setRemarkDrafts((prev) => {
            const next = { ...prev };
            delete next[key];
            remarkDraftsRef.current = next;
            return next;
          });
        },
      );
    },
    [dispatchAddressedInput],
  );

  const sendCardDecline = useCallback(
    async (sessionId: string, waitId: string) => {
      const entry = sessionCacheRef.current[sessionId];
      if (!entry || entry.snapshot.pending?.kind !== "card" || entry.snapshot.pending.id !== waitId) {
        return;
      }
      const key = makeWaitDraftKey(sessionId, waitId);
      await dispatchAddressedInput(
        sessionId,
        `decline:${sessionId}:${waitId}`,
        { kind: "decline", wait_id: waitId },
        () => {
          setRemarkDrafts((prev) => {
            if (!(key in prev)) {
              return prev;
            }
            const next = { ...prev };
            delete next[key];
            remarkDraftsRef.current = next;
            return next;
          });
        },
      );
    },
    [dispatchAddressedInput],
  );

  const sendContinuationPrompt = useCallback(
    async (sessionId: string, waitId: string) => {
      const entry = sessionCacheRef.current[sessionId];
      if (!entry || entry.snapshot.pending?.kind !== "prompt" || entry.snapshot.pending.id !== waitId) {
        return;
      }
      const trimmed = (continuationDraftsRef.current[sessionId] ?? "").trim();
      if (!trimmed) {
        return;
      }
      await dispatchAddressedInput(
        sessionId,
        `prompt:${sessionId}:${waitId}`,
        { kind: "prompt", wait_id: waitId, text: trimmed },
        () => {
          setContinuationOpenMap((prev) => ({ ...prev, [sessionId]: false }));
          setContinuationDrafts((prev) => {
            const next = { ...prev };
            delete next[sessionId];
            continuationDraftsRef.current = next;
            return next;
          });
        },
      );
    },
    [dispatchAddressedInput],
  );

  const sendStop = useCallback(
    async (sessionId: string) => {
      const entry = sessionCacheRef.current[sessionId];
      if (
        !entry ||
        entry.snapshot.closed !== null ||
        !entry.snapshot.can_stop ||
        isProtectedInstallSnapshot(entry.snapshot)
      ) {
        return;
      }
      await dispatchAddressedInput(sessionId, `stop:${sessionId}`, { kind: "stop" }, () => {});
    },
    [dispatchAddressedInput],
  );

  // Feedback handlers (independent of active waits & works in archive)
  const selectFeedbackRating = useCallback(
    (sessionId: string, messageId: string, rating: "up" | "down") => {
      const key = makeFeedbackKey(sessionId, messageId);
      setFeedbackState((prev) => {
        const current = prev[key] ?? DEFAULT_FEEDBACK_ENTRY;
        if (current.submittedRating !== null || current.submitting) {
          return prev;
        }
        const changed = current.rating !== rating;
        const nextEntry: FeedbackEntryState = {
          ...current,
          rating,
          error: null,
          pendingCommandId: changed ? null : current.pendingCommandId,
          pendingPayloadKey: changed ? null : current.pendingPayloadKey,
        };
        const next = { ...prev, [key]: nextEntry };
        feedbackStateRef.current = next;
        return next;
      });
    },
    [],
  );

  const setFeedbackComment = useCallback(
    (sessionId: string, messageId: string, comment: string) => {
      const key = makeFeedbackKey(sessionId, messageId);
      setFeedbackState((prev) => {
        const current = prev[key] ?? DEFAULT_FEEDBACK_ENTRY;
        if (current.submittedRating !== null || current.submitting) {
          return prev;
        }
        const nextEntry: FeedbackEntryState = {
          ...current,
          comment,
          error: null,
          pendingCommandId: null,
          pendingPayloadKey: null,
        };
        const next = { ...prev, [key]: nextEntry };
        feedbackStateRef.current = next;
        return next;
      });
    },
    [],
  );

  const cancelFeedback = useCallback((sessionId: string, messageId: string) => {
    const key = makeFeedbackKey(sessionId, messageId);
    setFeedbackState((prev) => {
      const current = prev[key];
      if (!current || current.submittedRating !== null || current.submitting) {
        return prev;
      }
      const next = { ...prev, [key]: { ...DEFAULT_FEEDBACK_ENTRY } };
      feedbackStateRef.current = next;
      return next;
    });
  }, []);

  const submitFeedback = useCallback(
    async (sessionId: string, messageId: string) => {
      const key = makeFeedbackKey(sessionId, messageId);
      const current = feedbackStateRef.current[key] ?? DEFAULT_FEEDBACK_ENTRY;
      if (!current.rating || current.submittedRating !== null || current.submitting) {
        return;
      }

      const trimmedComment = current.comment.trim();
      const payloadKey = `${current.rating}\u0000${trimmedComment}`;
      const commandId =
        current.pendingCommandId && current.pendingPayloadKey === payloadKey
          ? current.pendingCommandId
          : generateCommandId("fb");

      const body: FeedbackRequest = trimmedComment
        ? {
            command_id: commandId,
            message_id: messageId,
            rating: current.rating,
            comment: trimmedComment,
          }
        : {
            command_id: commandId,
            message_id: messageId,
            rating: current.rating,
          };

      const chosenRating = current.rating;
      setFeedbackState((prev) => {
        const cur = prev[key] ?? DEFAULT_FEEDBACK_ENTRY;
        const next = {
          ...prev,
          [key]: {
            ...cur,
            submitting: true,
            error: null,
            pendingCommandId: commandId,
            pendingPayloadKey: payloadKey,
          },
        };
        feedbackStateRef.current = next;
        return next;
      });

      const res = await api.sendFeedback(sessionId, body);
      if (res.ok) {
        setFeedbackState((prev) => {
          const cur = prev[key] ?? DEFAULT_FEEDBACK_ENTRY;
          const next = {
            ...prev,
            [key]: {
              ...cur,
              submitting: false,
              error: null,
              submittedRating: chosenRating,
              pendingCommandId: null,
              pendingPayloadKey: null,
            },
          };
          feedbackStateRef.current = next;
          return next;
        });
        return;
      }

      setFeedbackState((prev) => {
        const cur = prev[key] ?? DEFAULT_FEEDBACK_ENTRY;
        const next = {
          ...prev,
          [key]: {
            ...cur,
            submitting: false,
            error: res.message || "Не удалось отправить отзыв. Повторите попытку.",
            // Preserve `pendingCommandId` and `pendingPayloadKey` for idempotent retry!
            pendingCommandId: commandId,
            pendingPayloadKey: payloadKey,
          },
        };
        feedbackStateRef.current = next;
        return next;
      });
    },
    [api],
  );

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
    async (
      sessionId: string,
      summary: LocalAddFormSummary,
    ): Promise<void> => {
      activeSessionIdRef.current = sessionId;
      setActiveSessionId(sessionId);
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
    [ensureActiveStream, refreshRegistry, refreshSessionSnapshot],
  );

  const preflightAndStartAdd = useCallback(
    async (params: {
      ip: string;
      user: string;
      sshKey: string;
      description: string;
      serverName?: string;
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
        ...(params.serverName === undefined ? {} : { server_name: params.serverName }),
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
    [api, loadServers, openCreatedAddSession, refreshRegistry, refreshSessionSnapshot],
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
    api,
    isConfirmingAddReplace,
    openCreatedAddSession,
    pendingAddReplace,
    refreshRegistry,
    refreshSessionSnapshot,
    showToast,
  ]);

  const value: StackhandContextValue = {
    api,
    view,
    drawerOpen,
    setDrawerOpen,
    navigateTo,
    openSession,
    openServerDetail,
    openAddServerForm,
    cancelAddServerForm,
    activeSessionId,
    sessions,
    activeSnapshot,
    isProtectedInstall,
    sessionCache,
    sessionLoading,
    sessionError,
    submittingInput,
    sessionInputError,
    refreshRegistry,
    refreshSessionSnapshot,
    newPromptDraft,
    setNewPromptDraft,
    inlineReplaceWarning,
    dismissInlineReplaceWarning,
    newChatError,
    isCreatingWork,
    submitNewPrompt,
    replyDrafts,
    setReplyDraft,
    remarkDrafts,
    setRemarkDraft,
    continuationOpen,
    setContinuationOpen,
    continuationDrafts,
    setContinuationDraft,
    sendReply,
    sendCardConfirm,
    sendCardRemark,
    sendCardDecline,
    sendContinuationPrompt,
    sendStop,
    feedbackState,
    selectFeedbackRating,
    setFeedbackComment,
    cancelFeedback,
    submitFeedback,
    serverList,
    serverDetail,
    loadServers,
    retryServerDetail,
    deleteTarget,
    isDeletingServer,
    requestDeleteServer,
    cancelDeleteServer,
    confirmDeleteServer,
    pendingServerListFocus,
    clearPendingServerListFocus,
    registryWarning,
    dismissRegistryWarning,
    addFormDraft,
    updateAddFormField,
    localAddFormSummaries,
    pendingAddReplace,
    isConfirmingAddReplace,
    preflightAndStartAdd,
    cancelAddReplace,
    confirmAddReplace,
    toastMessage,
    showToast,
  };

  return <StackhandContext.Provider value={value}>{children}</StackhandContext.Provider>;
}

export function useStackhand(): StackhandContextValue {
  const ctx = useContext(StackhandContext);
  if (!ctx) {
    throw new Error("useStackhand must be used within StackhandProvider");
  }
  return ctx;
}
