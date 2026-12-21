/**
 * Centralized Stackhand tab state composition layer.
 * Composes focused domain hooks behind a memoized context value while preserving
 * 100% backwards compatibility for `StackhandProvider`, `useStackhand`, and exported types/helpers.
 */

import React, { createContext, useContext, useEffect, useMemo, useRef } from "react";

import { StackhandApiClient, defaultApiClient } from "../api/client";
import {
  type ChatRegistryEntry,
  type ServerListItem,
  type SessionSnapshotResponse,
} from "../api/types";
import { type SessionCacheEntry } from "./sessionModel";
import {
  type FeedbackEntryState,
  makeFeedbackKey,
  useFeedbackStore,
} from "./useFeedbackStore";
import {
  type AddFormDraft,
  type AddPreflightOutcome,
  type LocalAddFormSummary,
  type PendingAddReplace,
  type RegistryWarning,
  type ServerDetailState,
  type ServerListFocusRequest,
  type ServerListState,
  useServersStore,
} from "./useServersStore";
import { makeWaitDraftKey, useSessionCommands } from "./useSessionCommands";
import { useSessionStream } from "./useSessionStream";
import {
  type AppView,
  type ShellNavigationDeps,
  useShellNavigation,
} from "./useShellNavigation";

export type {
  AddFormDraft,
  AddPreflightOutcome,
  AppView,
  FeedbackEntryState,
  LocalAddFormSummary,
  PendingAddReplace,
  RegistryWarning,
  ServerDetailState,
  ServerListFocusRequest,
  ServerListState,
};
export { makeFeedbackKey, makeWaitDraftKey };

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
  }) => Promise<AddPreflightOutcome>;
  cancelAddReplace: () => void;
  confirmAddReplace: () => Promise<{ ok: boolean; errorMessage?: string }>;

  // Toast
  toastMessage: string | null;
  showToast: (msg: string) => void;
}

const StackhandContext = createContext<StackhandContextValue | null>(null);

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

  const navDepsRef = useRef<ShellNavigationDeps | null>(null);
  const onServerAddedRef = useRef<() => void>(() => {});
  const onActiveSessionClearedRef = useRef<() => void>(() => {});

  const nav = useShellNavigation(initialView, navDepsRef);
  const feedback = useFeedbackStore(api);
  const stream = useSessionStream({
    api,
    onServerAddedRef,
    onActiveSessionClearedRef,
  });
  const commands = useSessionCommands({
    api,
    stream,
    setView: nav.setView,
  });
  const servers = useServersStore({
    api,
    stream,
    viewRef: nav.viewRef,
    setView: nav.setView,
    showToast: nav.showToast,
  });

  // Synchronize cross-hook callbacks on every render so refs never observe stale closures.
  onServerAddedRef.current = () => {
    void servers.loadServers();
  };
  onActiveSessionClearedRef.current = () => {
    commands.setInlineReplaceWarning(false);
  };
  navDepsRef.current = {
    activeSessionIdRef: stream.activeSessionIdRef,
    sessionCacheRef: stream.sessionCacheRef,
    loadServers: servers.loadServers,
    refreshRegistry: stream.refreshRegistry,
    refreshSessionSnapshot: stream.refreshSessionSnapshot,
    fetchServerDetail: servers.fetchServerDetail,
    dismissRegistryWarning: servers.dismissRegistryWarning,
    clearPendingServerListFocus: servers.clearPendingServerListFocus,
    clearDeleteTarget: servers.clearDeleteTarget,
    clearPendingAddReplace: servers.clearPendingAddReplace,
    dismissInlineReplaceWarning: commands.dismissInlineReplaceWarning,
    resetAddFormDraft: servers.resetAddFormDraft,
  };

  // Initial hydration on mount
  const { viewRef } = nav;
  const { refreshRegistry, refreshSessionSnapshot, sessionCacheRef } = stream;
  const { loadServers } = servers;

  useEffect(() => {
    void (async () => {
      await refreshRegistry();
      const initView = viewRef.current;
      if (initView.kind === "session" && !sessionCacheRef.current[initView.sessionId]) {
        await refreshSessionSnapshot(initView.sessionId);
      }
    })();
    void loadServers();
  }, [loadServers, refreshRegistry, refreshSessionSnapshot, sessionCacheRef, viewRef]);

  const value = useMemo<StackhandContextValue>(
    () => ({
      api,
      view: nav.view,
      drawerOpen: nav.drawerOpen,
      setDrawerOpen: nav.setDrawerOpen,
      navigateTo: nav.navigateTo,
      openSession: nav.openSession,
      openServerDetail: nav.openServerDetail,
      openAddServerForm: nav.openAddServerForm,
      cancelAddServerForm: nav.cancelAddServerForm,
      activeSessionId: stream.activeSessionId,
      sessions: stream.sessions,
      activeSnapshot: stream.activeSnapshot,
      isProtectedInstall: stream.isProtectedInstall,
      sessionCache: stream.sessionCache,
      sessionLoading: stream.sessionLoading,
      sessionError: stream.sessionError,
      submittingInput: commands.submittingInput,
      sessionInputError: commands.sessionInputError,
      refreshRegistry: stream.refreshRegistry,
      refreshSessionSnapshot: stream.refreshSessionSnapshot,
      newPromptDraft: commands.newPromptDraft,
      setNewPromptDraft: commands.setNewPromptDraft,
      inlineReplaceWarning: commands.inlineReplaceWarning,
      dismissInlineReplaceWarning: commands.dismissInlineReplaceWarning,
      newChatError: commands.newChatError,
      isCreatingWork: commands.isCreatingWork,
      submitNewPrompt: commands.submitNewPrompt,
      replyDrafts: commands.replyDrafts,
      setReplyDraft: commands.setReplyDraft,
      remarkDrafts: commands.remarkDrafts,
      setRemarkDraft: commands.setRemarkDraft,
      continuationOpen: commands.continuationOpen,
      setContinuationOpen: commands.setContinuationOpen,
      continuationDrafts: commands.continuationDrafts,
      setContinuationDraft: commands.setContinuationDraft,
      sendReply: commands.sendReply,
      sendCardConfirm: commands.sendCardConfirm,
      sendCardRemark: commands.sendCardRemark,
      sendCardDecline: commands.sendCardDecline,
      sendContinuationPrompt: commands.sendContinuationPrompt,
      sendStop: commands.sendStop,
      feedbackState: feedback.feedbackState,
      selectFeedbackRating: feedback.selectFeedbackRating,
      setFeedbackComment: feedback.setFeedbackComment,
      cancelFeedback: feedback.cancelFeedback,
      submitFeedback: feedback.submitFeedback,
      serverList: servers.serverList,
      serverDetail: servers.serverDetail,
      loadServers: servers.loadServers,
      retryServerDetail: servers.retryServerDetail,
      deleteTarget: servers.deleteTarget,
      isDeletingServer: servers.isDeletingServer,
      requestDeleteServer: servers.requestDeleteServer,
      cancelDeleteServer: servers.cancelDeleteServer,
      confirmDeleteServer: servers.confirmDeleteServer,
      pendingServerListFocus: servers.pendingServerListFocus,
      clearPendingServerListFocus: servers.clearPendingServerListFocus,
      registryWarning: servers.registryWarning,
      dismissRegistryWarning: servers.dismissRegistryWarning,
      addFormDraft: servers.addFormDraft,
      updateAddFormField: servers.updateAddFormField,
      localAddFormSummaries: servers.localAddFormSummaries,
      pendingAddReplace: servers.pendingAddReplace,
      isConfirmingAddReplace: servers.isConfirmingAddReplace,
      preflightAndStartAdd: servers.preflightAndStartAdd,
      cancelAddReplace: servers.cancelAddReplace,
      confirmAddReplace: servers.confirmAddReplace,
      toastMessage: nav.toastMessage,
      showToast: nav.showToast,
    }),
    [
      api,
      nav.view,
      nav.drawerOpen,
      nav.setDrawerOpen,
      nav.navigateTo,
      nav.openSession,
      nav.openServerDetail,
      nav.openAddServerForm,
      nav.cancelAddServerForm,
      nav.toastMessage,
      nav.showToast,
      stream.activeSessionId,
      stream.sessions,
      stream.activeSnapshot,
      stream.isProtectedInstall,
      stream.sessionCache,
      stream.sessionLoading,
      stream.sessionError,
      stream.refreshRegistry,
      stream.refreshSessionSnapshot,
      commands.submittingInput,
      commands.sessionInputError,
      commands.newPromptDraft,
      commands.setNewPromptDraft,
      commands.inlineReplaceWarning,
      commands.dismissInlineReplaceWarning,
      commands.newChatError,
      commands.isCreatingWork,
      commands.submitNewPrompt,
      commands.replyDrafts,
      commands.setReplyDraft,
      commands.remarkDrafts,
      commands.setRemarkDraft,
      commands.continuationOpen,
      commands.setContinuationOpen,
      commands.continuationDrafts,
      commands.setContinuationDraft,
      commands.sendReply,
      commands.sendCardConfirm,
      commands.sendCardRemark,
      commands.sendCardDecline,
      commands.sendContinuationPrompt,
      commands.sendStop,
      feedback.feedbackState,
      feedback.selectFeedbackRating,
      feedback.setFeedbackComment,
      feedback.cancelFeedback,
      feedback.submitFeedback,
      servers.serverList,
      servers.serverDetail,
      servers.loadServers,
      servers.retryServerDetail,
      servers.deleteTarget,
      servers.isDeletingServer,
      servers.requestDeleteServer,
      servers.cancelDeleteServer,
      servers.confirmDeleteServer,
      servers.pendingServerListFocus,
      servers.clearPendingServerListFocus,
      servers.registryWarning,
      servers.dismissRegistryWarning,
      servers.addFormDraft,
      servers.updateAddFormField,
      servers.localAddFormSummaries,
      servers.pendingAddReplace,
      servers.isConfirmingAddReplace,
      servers.preflightAndStartAdd,
      servers.cancelAddReplace,
      servers.confirmAddReplace,
    ],
  );

  return <StackhandContext.Provider value={value}>{children}</StackhandContext.Provider>;
}

export function useStackhand(): StackhandContextValue {
  const ctx = useContext(StackhandContext);
  if (!ctx) {
    throw new Error("useStackhand must be used within StackhandProvider");
  }
  return ctx;
}
