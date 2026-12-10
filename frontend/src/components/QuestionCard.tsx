import React, { useEffect, useRef } from "react";

import type { QuestionItemView } from "../state/sessionModel";
import { autoGrowTextarea } from "../utils/focusTrap";
import { Icon, StackhandLogo } from "./Icons";

export interface QuestionCardProps {
  question: QuestionItemView;
  isActiveWait: boolean;
  draft: string;
  submitting: boolean;
  onDraftChange: (value: string) => void;
  onSubmit: () => void;
}

export function QuestionCard({
  question,
  isActiveWait,
  draft,
  submitting,
  onDraftChange,
  onSubmit,
}: QuestionCardProps): React.ReactElement {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const answered = question.reply !== null;
  const canEdit = !answered && isActiveWait;
  const canSend = canEdit && !submitting && draft.trim().length > 0;

  useEffect(() => {
    if (canEdit) {
      autoGrowTextarea(textareaRef.current);
    }
  }, [canEdit, draft]);

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.nativeEvent.isComposing) {
      return;
    }
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (event.repeat || !canSend) {
        return;
      }
      onSubmit();
    }
  };

  return (
    <div
      className={`qs-current wk-card ${
        answered ? "is-done" : canEdit ? "is-open" : "is-done wk-unanswered"
      }`}
    >
      <div className="qs-identity">
        <StackhandLogo size={answered ? 22 : 24} />
        Stackhand
      </div>

      <div className="qs-content">
        <div className="qs-ask qs-text">{question.text}</div>

        {question.options.length > 0 && (
          <ul className="qs-options">
            {question.options.map((opt, idx) => (
              <li key={`${question.waitId}-opt-${String(idx)}`}>{opt}</li>
            ))}
          </ul>
        )}

        {answered && (
          <div className="qs-field qs-filled">
            <div className="vf-sent">
              <Icon name="check" size={16} />
              Вы
            </div>
            <div className="qs-value qs-text">{question.reply}</div>
          </div>
        )}

        {canEdit && (
          <div
            className="qs-field"
            onClick={(e) => {
              if (
                !(e.target instanceof HTMLButtonElement) &&
                !(e.target as HTMLElement).closest("button")
              ) {
                textareaRef.current?.focus();
              }
            }}
          >
            <textarea
              ref={textareaRef}
              className="qs-value qs-text"
              aria-label="Ваш ответ"
              placeholder="Ваш ответ…"
              rows={1}
              data-grow=""
              value={draft}
              disabled={submitting}
              onChange={(e) => onDraftChange(e.target.value)}
              onKeyDown={handleKeyDown}
            />
            <button
              type="button"
              className="wk-send"
              aria-label="Отправить ответ"
              title="Отправить ответ"
              disabled={!canSend}
              onClick={onSubmit}
            >
              <Icon name="arrowup" size={21} color="#fff" strokeWidth={2} />
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
