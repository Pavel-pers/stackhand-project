import React, { useEffect, useRef } from "react";

import type { SessionSnapshotResponse } from "../api/types";
import { buildWorkTimeline, formatCloseFallback } from "../state/sessionModel";
import { useStackhand } from "../state/store";
import { autoGrowTextarea } from "../utils/focusTrap";
import { AssistantText } from "./AssistantText";
import { FeedbackControl } from "./FeedbackControl";
import { Icon, StackhandLogo } from "./Icons";
import { QuestionCardList } from "./QuestionCardList";
import { SessionFeedbackBanners } from "./SessionFeedbackBanners";

export interface WorkSessionBodyProps {
  sessionId: string;
  snapshot: SessionSnapshotResponse;
  isArchiveMode: boolean;
  isActiveLive: boolean;
  isInterruptedArchive: boolean;
}

export function WorkSessionBody({
  sessionId,
  snapshot,
  isArchiveMode,
  isActiveLive,
  isInterruptedArchive,
}: WorkSessionBodyProps): React.ReactElement {
  const {
    replyDrafts,
    setReplyDraft,
    continuationOpen,
    setContinuationOpen,
    continuationDrafts,
    setContinuationDraft,
    submittingInput,
    sessionInputError,
    sendReply,
    sendContinuationPrompt,
  } = useStackhand();

  const contTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const timeline = buildWorkTimeline(snapshot.events);
  const isSubmitting = !!submittingInput[sessionId];
  const inputError = sessionInputError[sessionId] ?? null;

  const firstTurn = timeline.turns[0];
  const hasInitialCards = (firstTurn?.questions.length ?? 0) > 0;
  const dense = (firstTurn?.questions.length ?? 0) > 2 || isArchiveMode;

  const canContinue =
    isActiveLive && !isSubmitting && snapshot.pending?.kind === "prompt" && timeline.turns.length > 0;
  const contExpanded = !!continuationOpen[sessionId];
  const contDraft = continuationDrafts[sessionId] ?? "";

  useEffect(() => {
    if (canContinue && contExpanded) {
      autoGrowTextarea(contTextareaRef.current);
    }
  }, [canContinue, contExpanded, contDraft]);

  const handleContKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.nativeEvent.isComposing) {
      return;
    }
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (event.repeat || !contDraft.trim() || isSubmitting || snapshot.pending?.kind !== "prompt") {
        return;
      }
      void sendContinuationPrompt(sessionId, snapshot.pending.id);
    }
  };

  const finalSystemMsg =
    timeline.systemMessages.length > 0
      ? timeline.systemMessages[timeline.systemMessages.length - 1]!.text
      : null;
  const closedText =
    snapshot.closed !== null
      ? (finalSystemMsg ?? formatCloseFallback(snapshot.closed.reason))
      : null;
  const nonClosingMessages =
    snapshot.closed === null ? timeline.systemMessages : timeline.systemMessages.slice(0, -1);

  const wrapperClass = hasInitialCards
    ? `qs-root qs-B vf ${firstTurn!.questions.length === 1 ? "qs-single" : "qs-feed"}${dense ? " vf-dense" : ""}${
        isArchiveMode ? " vf-archive" : ""
      }`
    : `an-wrap an-A${isArchiveMode ? " vf-archive" : ""}`;

  const handleQuestionSubmit = (sid: string, waitId: string) => {
    void sendReply(sid, waitId);
  };

  const continuationControl =
    canContinue && snapshot.pending?.kind === "prompt" ? (
      !contExpanded ? (
        <button
          type="button"
          className="wk-continue"
          onClick={() => {
            setContinuationOpen(sessionId, true);
            queueMicrotask(() => contTextareaRef.current?.focus({ preventScroll: true }));
          }}
        >
          <Icon name="corner" size={15} />
          Продолжить запрос
        </button>
      ) : (
        <div className="sr-next sr-next-A wk-next">
          <div
            className="sh-composer"
            onClick={(e) => {
              if (
                !(e.target instanceof HTMLButtonElement) &&
                !(e.target as HTMLElement).closest("button")
              ) {
                contTextareaRef.current?.focus();
              }
            }}
          >
            <textarea
              ref={contTextareaRef}
              rows={1}
              data-grow=""
              className="sh-input"
              aria-label="Продолжение запроса"
              placeholder="Уточните запрос…"
              value={contDraft}
              disabled={isSubmitting}
              onChange={(e) => setContinuationDraft(sessionId, e.target.value)}
              onKeyDown={handleContKeyDown}
            />
            <div className="sh-compose-end">
              <span className="sh-flag">Продолжение запроса</span>
              <button
                type="button"
                className="sh-arrow"
                title="Отправить вопрос"
                aria-label="Отправить вопрос"
                disabled={!contDraft.trim() || isSubmitting}
                onClick={() => void sendContinuationPrompt(sessionId, snapshot.pending!.id)}
              >
                <Icon name="arrowup" size={22} color="currentColor" strokeWidth={2} />
              </button>
            </div>
          </div>
        </div>
      )
    ) : null;

  return (
    <div className="wk-chat">
      <div className={wrapperClass}>
        {isArchiveMode && (
          <div className="vf-head">
            <h1>Архив чата</h1>
            <span>
              <Icon name="lock" size={15} />
              Только просмотр
            </span>
          </div>
        )}

        {hasInitialCards && firstTurn && (
          <>
            {firstTurn.promptText && (
              <div className="qs-context">
                <div className="qs-intro">
                  <div className="qs-label">Вы</div>
                  <div className="qs-prompt qs-text">{firstTurn.promptText}</div>
                </div>
              </div>
            )}

            <QuestionCardList
              sessionId={sessionId}
              questions={firstTurn.questions}
              pending={snapshot.pending}
              isActiveLive={isActiveLive}
              replyDrafts={replyDrafts}
              submitting={isSubmitting}
              onDraftChange={setReplyDraft}
              onSubmit={handleQuestionSubmit}
            />

            {firstTurn.answers.map((ans) => (
              <div key={ans.messageId} className="an-utterance an-agent an-answer">
                <div className="an-name">
                  <StackhandLogo size={23} />
                  Stackhand
                </div>
                <AssistantText text={ans.text} />
                <FeedbackControl sessionId={sessionId} messageId={ans.messageId} />
              </div>
            ))}
          </>
        )}

        {timeline.turns.slice(hasInitialCards ? 1 : 0).map((turn, idx) => (
          <div
            key={`${String(turn.promptSeq)}-${String(idx)}`}
            className={`an-exchange${hasInitialCards ? " an-A wk-extra" : ""}`}
          >
            {turn.promptText && (
              <div className="an-utterance an-owner">
                <div className="an-name">
                  <Icon name="user" size={19} />
                  Вы
                </div>
                <div className="an-copy">{turn.promptText}</div>
              </div>
            )}

            {turn.questions.length > 0 && (
              <QuestionCardList
                sessionId={sessionId}
                questions={turn.questions}
                pending={snapshot.pending}
                isActiveLive={isActiveLive}
                replyDrafts={replyDrafts}
                submitting={isSubmitting}
                onDraftChange={setReplyDraft}
                onSubmit={handleQuestionSubmit}
                style={{ marginTop: 16 }}
              />
            )}

            {turn.answers.map((ans) => (
              <div key={ans.messageId} className="an-utterance an-agent an-answer">
                <div className="an-name">
                  <StackhandLogo size={23} />
                  Stackhand
                </div>
                <AssistantText text={ans.text} />
                <FeedbackControl sessionId={sessionId} messageId={ans.messageId} />
              </div>
            ))}
          </div>
        ))}

        <SessionFeedbackBanners
          mode="work"
          snapshot={snapshot}
          nonClosingMessages={nonClosingMessages}
          closedText={closedText}
          inputError={inputError}
          isActiveLive={isActiveLive}
          isArchiveMode={isArchiveMode}
          isInterruptedArchive={isInterruptedArchive}
          afterStatusSlot={continuationControl}
        />
      </div>
    </div>
  );
}
