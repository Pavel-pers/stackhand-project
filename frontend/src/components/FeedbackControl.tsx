import React, { useEffect, useRef } from "react";

import { makeFeedbackKey, useStackhand } from "../state/store";
import { Icon } from "./Icons";

export interface FeedbackControlProps {
  sessionId: string;
  messageId: string;
}

export function FeedbackControl({
  sessionId,
  messageId,
}: FeedbackControlProps): React.ReactElement {
  const {
    feedbackState,
    selectFeedbackRating,
    setFeedbackComment,
    cancelFeedback,
    submitFeedback,
  } = useStackhand();

  const key = makeFeedbackKey(sessionId, messageId);
  const entry = feedbackState[key];
  const rating = entry?.rating ?? null;
  const comment = entry?.comment ?? "";
  const submitting = entry?.submitting ?? false;
  const error = entry?.error ?? null;
  const submittedRating = entry?.submittedRating ?? null;

  const commentRef = useRef<HTMLTextAreaElement | null>(null);
  const upBtnRef = useRef<HTMLButtonElement | null>(null);
  const prevRatingRef = useRef<"up" | "down" | null>(rating);

  useEffect(() => {
    const prev = prevRatingRef.current;
    prevRatingRef.current = rating;
    if (prev === null && rating !== null) {
      commentRef.current?.focus({ preventScroll: true });
    }
  }, [rating]);

  if (submittedRating !== null) {
    return (
      <div className="wk-feedback" data-message-id={messageId}>
        <div className="wk-rated" role="status">
          <Icon name={submittedRating === "up" ? "thumbup" : "thumbdown"} size={16} />
          Отзыв отправлен
        </div>
      </div>
    );
  }

  const handleCancel = () => {
    cancelFeedback(sessionId, messageId);
    upBtnRef.current?.focus({ preventScroll: true });
  };

  const handleCommentKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.nativeEvent.isComposing) {
      return;
    }
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (event.repeat || submitting || !rating) {
        return;
      }
      void submitFeedback(sessionId, messageId);
    }
  };

  return (
    <div className="wk-feedback" data-message-id={messageId}>
      <div className="an-feedback" role="group" aria-label="Оцените ответ">
        <button
          ref={upBtnRef}
          type="button"
          className="an-vote"
          aria-label="Полезно"
          title="Полезно"
          aria-pressed={rating === "up"}
          disabled={submitting}
          onClick={() => selectFeedbackRating(sessionId, messageId, "up")}
        >
          <Icon name="thumbup" size={17} />
        </button>
        <button
          type="button"
          className="an-vote"
          aria-label="Не помогло"
          title="Не помогло"
          aria-pressed={rating === "down"}
          disabled={submitting}
          onClick={() => selectFeedbackRating(sessionId, messageId, "down")}
        >
          <Icon name="thumbdown" size={17} />
        </button>
      </div>

      {rating !== null && (
        <div className="wk-comment">
          <label>
            Комментарий к оценке (необязательно)
            <textarea
              ref={commentRef}
              rows={2}
              value={comment}
              disabled={submitting}
              onChange={(e) => setFeedbackComment(sessionId, messageId, e.target.value)}
              onKeyDown={handleCommentKeyDown}
            />
          </label>
          {error && (
            <div className="wk-feedback-error" role="alert">
              {error}
            </div>
          )}
          <button
            type="button"
            className="sh-btn sh-ghost"
            disabled={submitting}
            onClick={handleCancel}
          >
            Отмена
          </button>
          <button
            type="button"
            className="sh-btn sh-primary"
            disabled={submitting}
            onClick={() => void submitFeedback(sessionId, messageId)}
          >
            Отправить отзыв
          </button>
        </div>
      )}
    </div>
  );
}
