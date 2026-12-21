/**
 * Shell navigation state (active view, mobile drawer, toast notifications, and protected-phase guards).
 */

import type React from "react";
import { useCallback, useEffect, useRef, useState } from "react";

import { type SessionSnapshotResponse, isProtectedInstallSnapshot } from "../api/types";
import { type SessionCacheEntry } from "./sessionModel";

export type AppView =
  | { kind: "new-chat" }
  | { kind: "chats" }
  | { kind: "session"; sessionId: string; isArchiveView: boolean }
  | { kind: "servers" }
  | { kind: "server-detail"; serverId: string }
  | { kind: "add-server" };

export interface ShellNavigationDeps {
  activeSessionIdRef: React.MutableRefObject<string | null>;
  sessionCacheRef: React.MutableRefObject<Record<string, SessionCacheEntry>>;
  loadServers: () => Promise<unknown>;
  refreshRegistry: (opts?: { skipStream?: boolean }) => Promise<void>;
  refreshSessionSnapshot: (
    sessionId: string,
    opts?: { ensureStream?: boolean },
  ) => Promise<SessionSnapshotResponse | null>;
  fetchServerDetail: (serverId: string) => Promise<void>;
  dismissRegistryWarning: () => void;
  clearPendingServerListFocus: () => void;
  clearDeleteTarget: () => void;
  clearPendingAddReplace: () => void;
  dismissInlineReplaceWarning: () => void;
  resetAddFormDraft: () => void;
}

export interface ShellNavigationStore {
  view: AppView;
  viewRef: React.MutableRefObject<AppView>;
  setView: React.Dispatch<React.SetStateAction<AppView>>;
  drawerOpen: boolean;
  setDrawerOpen: (open: boolean) => void;
  toastMessage: string | null;
  showToast: (msg: string) => void;
  navigateTo: (next: AppView) => void;
  openSession: (sessionId: string) => void;
  openServerDetail: (serverId: string) => void;
  openAddServerForm: () => void;
  cancelAddServerForm: () => void;
}

export function useShellNavigation(
  initialView: AppView | undefined,
  depsRef: React.MutableRefObject<ShellNavigationDeps | null>,
): ShellNavigationStore {
  const [view, setView] = useState<AppView>(initialView ?? { kind: "new-chat" });
  const viewRef = useRef<AppView>(view);
  viewRef.current = view;
  const previousNonAddViewRef = useRef<AppView>({ kind: "servers" });

  const [drawerOpen, setDrawerOpen] = useState(false);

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

  useEffect(() => {
    return () => {
      if (toastTimerRef.current) {
        clearTimeout(toastTimerRef.current);
      }
    };
  }, []);

  const navigateTo = useCallback(
    (next: AppView) => {
      const deps = depsRef.current;
      if (next.kind === "add-server") {
        const curActive = deps?.activeSessionIdRef.current ?? null;
        const snap = curActive ? deps?.sessionCacheRef.current[curActive]?.snapshot : null;
        if (snap && isProtectedInstallSnapshot(snap)) {
          showToast("Дождитесь завершения установки.");
          return;
        }
        if (viewRef.current.kind !== "add-server") {
          previousNonAddViewRef.current = viewRef.current;
        }
      }
      setDrawerOpen(false);
      deps?.dismissInlineReplaceWarning();
      deps?.clearDeleteTarget();
      deps?.clearPendingAddReplace();
      setView(next);

      if (next.kind === "servers") {
        void deps?.loadServers();
      } else if (next.kind === "chats") {
        void deps?.refreshRegistry();
      }
    },
    [depsRef, showToast],
  );

  const openSession = useCallback(
    (sessionId: string) => {
      const deps = depsRef.current;
      const cachedSnap = deps?.sessionCacheRef.current[sessionId]?.snapshot;
      const isLive =
        sessionId === deps?.activeSessionIdRef.current &&
        (cachedSnap === undefined || cachedSnap.closed === null);
      setDrawerOpen(false);
      deps?.dismissInlineReplaceWarning();
      deps?.clearDeleteTarget();
      deps?.clearPendingAddReplace();
      setView({ kind: "session", sessionId, isArchiveView: !isLive });
      void deps?.refreshSessionSnapshot(sessionId, { ensureStream: isLive });
    },
    [depsRef],
  );

  const openServerDetail = useCallback(
    (serverId: string) => {
      const deps = depsRef.current;
      deps?.dismissRegistryWarning();
      setDrawerOpen(false);
      deps?.clearDeleteTarget();
      deps?.clearPendingServerListFocus();
      setView({ kind: "server-detail", serverId });
      void deps?.fetchServerDetail(serverId);
    },
    [depsRef],
  );

  const openAddServerForm = useCallback(() => {
    const deps = depsRef.current;
    deps?.dismissRegistryWarning();
    deps?.clearPendingServerListFocus();
    navigateTo({ kind: "add-server" });
  }, [depsRef, navigateTo]);

  const cancelAddServerForm = useCallback(() => {
    const deps = depsRef.current;
    deps?.resetAddFormDraft();
    deps?.clearPendingAddReplace();
    const back = previousNonAddViewRef.current;
    if (back.kind === "server-detail") {
      openServerDetail(back.serverId);
    } else if (back.kind === "session") {
      openSession(back.sessionId);
    } else {
      navigateTo(back.kind === "add-server" ? { kind: "servers" } : back);
    }
  }, [depsRef, navigateTo, openServerDetail, openSession]);

  return {
    view,
    viewRef,
    setView,
    drawerOpen,
    setDrawerOpen,
    toastMessage,
    showToast,
    navigateTo,
    openSession,
    openServerDetail,
    openAddServerForm,
    cancelAddServerForm,
  };
}
