/**
 * Focused hook for new-chat creation, in-session drafts, and idempotent session input commands.
 * Preserves command_id reuse on retry and isProtectedInstallSnapshot guards.
 */

import type React from "react";
import { useCallback, useRef, useState } from "react";

import { type StackhandApiClient } from "../api/client";
import { type SessionInputPayload, isProtectedInstallSnapshot } from "../api/types";
import { generateCommandId } from "../utils/commandId";
import { type SessionCacheEntry } from "./sessionModel";
import { type SessionStreamStore } from "./useSessionStream";
import { type AppView } from "./useShellNavigation";

export function makeWaitDraftKey(sessionId: string, waitId: string): string {
  return `${sessionId}:${waitId}`;
}

export interface SessionCommandsHookOptions {
  api: StackhandApiClient;
  stream: SessionStreamStore;
  setView: React.Dispatch<React.SetStateAction<AppView>>;
}

export interface SessionCommandsStore {
  submittingInput: Record<string, boolean>;
  sessionInputError: Record<string, string | null>;
  newPromptDraft: string;
  setNewPromptDraft: (val: string) => void;
  inlineReplaceWarning: boolean;
  setInlineReplaceWarning: React.Dispatch<React.SetStateAction<boolean>>;
  dismissInlineReplaceWarning: () => void;
  newChatError: string | null;
  isCreatingWork: boolean;
  submitNewPrompt: (confirmReplace?: boolean) => Promise<void>;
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
}

export function useSessionCommands({
  api,
  stream,
  setView,
}: SessionCommandsHookOptions): SessionCommandsStore {
  const {
    activeSessionIdRef,
    sessionCacheRef,
    setActiveSessionImmediate,
    updateSessionCacheEntry,
    ensureActiveStream,
    refreshRegistry,
    refreshSessionSnapshot,
  } = stream;

  const [submittingInput, setSubmittingInput] = useState<Record<string, boolean>>({});
  const submittingInputRef = useRef<Record<string, boolean>>({});
  const [sessionInputError, setSessionInputError] = useState<Record<string, string | null>>({});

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
          setActiveSessionImmediate(sid);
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
    [
      activeSessionIdRef,
      api,
      ensureActiveStream,
      refreshRegistry,
      refreshSessionSnapshot,
      sessionCacheRef,
      setActiveSessionImmediate,
      setView,
    ],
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
          updateSessionCacheEntry(sessionId, cleared);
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
    [
      activeSessionIdRef,
      api,
      refreshRegistry,
      refreshSessionSnapshot,
      sessionCacheRef,
      updateSessionCacheEntry,
    ],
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
    [dispatchAddressedInput, sessionCacheRef],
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
    [dispatchAddressedInput, sessionCacheRef],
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
    [dispatchAddressedInput, sessionCacheRef],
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
    [dispatchAddressedInput, sessionCacheRef],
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
    [dispatchAddressedInput, sessionCacheRef],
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
    [dispatchAddressedInput, sessionCacheRef],
  );

  return {
    submittingInput,
    sessionInputError,
    newPromptDraft,
    setNewPromptDraft,
    inlineReplaceWarning,
    setInlineReplaceWarning,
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
  };
}
