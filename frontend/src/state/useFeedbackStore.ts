/**
 * Focused feedback state hook with idempotent command_id retry preservation.
 * Works independently of active session waits and in archived chats.
 */

import { useCallback, useRef, useState } from "react";

import { type StackhandApiClient } from "../api/client";
import { type FeedbackRequest } from "../api/types";
import { generateCommandId } from "../utils/commandId";

export interface FeedbackEntryState {
  rating: "up" | "down" | null;
  comment: string;
  submitting: boolean;
  error: string | null;
  submittedRating: "up" | "down" | null;
  pendingCommandId: string | null;
  pendingPayloadKey: string | null;
}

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

export interface FeedbackStore {
  feedbackState: Record<string, FeedbackEntryState>;
  selectFeedbackRating: (sessionId: string, messageId: string, rating: "up" | "down") => void;
  setFeedbackComment: (sessionId: string, messageId: string, comment: string) => void;
  cancelFeedback: (sessionId: string, messageId: string) => void;
  submitFeedback: (sessionId: string, messageId: string) => Promise<void>;
}

export function useFeedbackStore(api: StackhandApiClient): FeedbackStore {
  const [feedbackState, setFeedbackState] = useState<Record<string, FeedbackEntryState>>({});
  const feedbackStateRef = useRef<Record<string, FeedbackEntryState>>({});
  feedbackStateRef.current = feedbackState;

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

  return {
    feedbackState,
    selectFeedbackRating,
    setFeedbackComment,
    cancelFeedback,
    submitFeedback,
  };
}
