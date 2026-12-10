import React, { useEffect, useRef } from "react";

import { useStackhand } from "../state/store";
import { autoGrowTextarea } from "../utils/focusTrap";
import { Icon, StackhandLogo } from "./Icons";

export function NewChatView(): React.ReactElement {
  const {
    newPromptDraft,
    setNewPromptDraft,
    inlineReplaceWarning,
    dismissInlineReplaceWarning,
    newChatError,
    isCreatingWork,
    submitNewPrompt,
    activeSessionId,
    sessions,
    isProtectedInstall,
    openSession,
  } = useStackhand();

  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    autoGrowTextarea(textareaRef.current);
  }, [newPromptDraft]);

  useEffect(() => {
    if (!inlineReplaceWarning) {
      return;
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        dismissInlineReplaceWarning();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [inlineReplaceWarning, dismissInlineReplaceWarning]);

  const hasText = newPromptDraft.trim().length > 0;
  const activeEntry = activeSessionId
    ? sessions.find((s) => s.session_id === activeSessionId) ?? null
    : null;

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.nativeEvent.isComposing) {
      return;
    }
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (event.repeat || !hasText || isCreatingWork) {
        return;
      }
      void submitNewPrompt(false);
    }
  };

  return (
    <section className="sh-home sh-home-a">
      <div className="sh-art">
        <StackhandLogo size={52} />
      </div>
      <h1>Что проверим на серверах?</h1>

      <div
        className={`sh-composer${hasText ? "" : " sh-composer-empty"}`}
        onClick={(e) => {
          if (!(e.target instanceof HTMLButtonElement) && !(e.target as HTMLElement).closest("button")) {
            textareaRef.current?.focus();
          }
        }}
      >
        <textarea
          ref={textareaRef}
          className="sh-input"
          rows={2}
          data-grow=""
          aria-label="Вопрос о серверах"
          placeholder="Задайте вопрос о серверах…"
          value={newPromptDraft}
          disabled={isCreatingWork}
          onChange={(e) => setNewPromptDraft(e.target.value)}
          onKeyDown={handleKeyDown}
        />
        <div className="sh-compose-end">
          <span className="sh-flag">{hasText ? "Отправить вопрос" : ""}</span>
          <button
            type="button"
            className="sh-arrow"
            aria-label="Отправить вопрос"
            title="Отправить вопрос (Enter)"
            disabled={!hasText || isCreatingWork}
            onClick={() => void submitNewPrompt(false)}
          >
            <Icon name="arrowup" size={22} color="currentColor" strokeWidth={2} />
          </button>
        </div>
      </div>

      {newChatError && (
        <div className="ob-alert" role="alert">
          <Icon name="alert" size={18} />
          <span>{newChatError}</span>
        </div>
      )}

      {inlineReplaceWarning && activeSessionId ? (
        <div className="v5-blocker" role="alert">
          <div className="v5-sign">
            <Icon name="alert" size={18} />
          </div>
          <div className="v5-block-copy">
            <strong className="v5-target">
              Открыт чат «{activeEntry?.title ?? "Текущий чат"}»
            </strong>
            <p>
              {isProtectedInstall
                ? "Сейчас устанавливаются логгеры. Новый запрос можно отправить после завершения установки."
                : "Если отправить новый запрос, текущий чат закроется и останется в истории."}
            </p>
          </div>
          <div className="v5-act">
            <button
              type="button"
              className="sh-btn sh-secondary"
              onClick={() => openSession(activeSessionId)}
            >
              Открыть чат
              <Icon name="arrowright" size={16} />
            </button>
            {!isProtectedInstall && (
              <button
                type="button"
                className="sh-btn sh-primary"
                disabled={isCreatingWork}
                onClick={() => void submitNewPrompt(true)}
              >
                Прервать и отправить
              </button>
            )}
          </div>
        </div>
      ) : (
        <p className="sh-tip">Укажите сервер или опишите, за что он отвечает.</p>
      )}
    </section>
  );
}
