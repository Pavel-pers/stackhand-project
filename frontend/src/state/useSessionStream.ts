/**
 * Chat registry, session snapshot cache, and single-EventSource SSE synchronization hook.
 */

import type React from "react";
import { useCallback, useEffect, useRef, useState } from "react";

import { type SessionEventStreamHandle, type StackhandApiClient } from "../api/client";
import {
  type ChatRegistryEntry,
  type SessionSnapshotResponse,
  isProtectedInstallSnapshot,
} from "../api/types";
import { type SessionCacheEntry, applySnapshot, applyStreamEvent } from "./sessionModel";

export interface SessionStreamHookOptions {
  api: StackhandApiClient;
  onServerAddedRef: React.MutableRefObject<() => void>;
  onActiveSessionClearedRef: React.MutableRefObject<() => void>;
}

export interface SessionStreamStore {
  activeSessionId: string | null;
  activeSessionIdRef: React.MutableRefObject<string | null>;
  sessions: ChatRegistryEntry[];
  sessionsRef: React.MutableRefObject<ChatRegistryEntry[]>;
  activeSnapshot: SessionSnapshotResponse | null;
  isProtectedInstall: boolean;
  sessionCache: Record<string, SessionCacheEntry>;
  sessionCacheRef: React.MutableRefObject<Record<string, SessionCacheEntry>>;
  sessionLoading: Record<string, boolean>;
  sessionError: Record<string, string | null>;
  setActiveSessionImmediate: (sessionId: string | null) => void;
  updateSessionCacheEntry: (sessionId: string, entry: SessionCacheEntry) => void;
  closeActiveStream: () => void;
  ensureActiveStream: (sessionId: string, cursor: number) => void;
  refreshRegistry: (opts?: { skipStream?: boolean }) => Promise<void>;
  refreshSessionSnapshot: (
    sessionId: string,
    opts?: { ensureStream?: boolean },
  ) => Promise<SessionSnapshotResponse | null>;
}

export function useSessionStream({
  api,
  onServerAddedRef,
  onActiveSessionClearedRef,
}: SessionStreamHookOptions): SessionStreamStore {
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

  // Single active SSE stream handle
  const activeStreamRef = useRef<{ sessionId: string; handle: SessionEventStreamHandle } | null>(
    null,
  );
  const snapshotRefreshInFlightRef = useRef<Record<string, boolean>>({});

  const setActiveSessionImmediate = useCallback((sessionId: string | null) => {
    activeSessionIdRef.current = sessionId;
    setActiveSessionId(sessionId);
  }, []);

  const updateSessionCacheEntry = useCallback((sessionId: string, entry: SessionCacheEntry) => {
    const nextCache = {
      ...sessionCacheRef.current,
      [sessionId]: entry,
    };
    sessionCacheRef.current = nextCache;
    setSessionCache(nextCache);
  }, []);

  const closeActiveStream = useCallback(() => {
    if (activeStreamRef.current) {
      activeStreamRef.current.handle.close();
      activeStreamRef.current = null;
    }
  }, []);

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
              onServerAddedRef.current();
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
    [api, onServerAddedRef],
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
            onServerAddedRef.current();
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
    [api, closeActiveStream, ensureActiveStream, onServerAddedRef],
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
        onActiveSessionClearedRef.current();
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
    [
      api,
      closeActiveStream,
      ensureActiveStream,
      onActiveSessionClearedRef,
      refreshSessionSnapshot,
    ],
  );
  refreshRegistryRef.current = refreshRegistry;

  useEffect(() => {
    return () => {
      closeActiveStream();
    };
  }, [closeActiveStream]);

  const activeSnapshot = activeSessionId
    ? (sessionCache[activeSessionId]?.snapshot ?? null)
    : null;
  const isProtectedInstall = activeSnapshot ? isProtectedInstallSnapshot(activeSnapshot) : false;

  return {
    activeSessionId,
    activeSessionIdRef,
    sessions,
    sessionsRef,
    activeSnapshot,
    isProtectedInstall,
    sessionCache,
    sessionCacheRef,
    sessionLoading,
    sessionError,
    setActiveSessionImmediate,
    updateSessionCacheEntry,
    closeActiveStream,
    ensureActiveStream,
    refreshRegistry,
    refreshSessionSnapshot,
  };
}
