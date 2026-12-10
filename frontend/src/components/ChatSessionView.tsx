import React, { useEffect, useRef } from "react";

import type { SessionSnapshotResponse } from "../api/types";
import {
  buildAddTimeline,
  buildWorkTimeline,
  formatCloseFallback,
} from "../state/sessionModel";
import {
  type LocalAddFormSummary,
  makeWaitDraftKey,
  useStackhand,
} from "../state/store";
import { autoGrowTextarea } from "../utils/focusTrap";
import { AssistantText } from "./AssistantText";
import { CardReadOnlySheet, CardReviewPanel } from "./CardReviewPanel";
import { FeedbackControl } from "./FeedbackControl";
import { Icon, StackhandLogo } from "./Icons";
import { QuestionCard } from "./QuestionCard";

export interface ChatSessionViewProps {
  sessionId: string;
  isArchiveView: boolean;
}

function LocalSubmittedFormBlock({ summary }: { summary: LocalAddFormSummary }): React.ReactElement {
  return (
    <div className="ob-chat ob-cA">
      <div className="ob-turn">
        <div className="ob-stamp">
          <b>Вы</b>
          <span>Данные отправленной формы</span>
        </div>
        <div className="ob-message">
          <div className="ob-creds">
            <div className="ob-item ob-it-ip">
              <div className="ob-caption">IP-адрес</div>
              <div className="ob-value">{summary.ip}</div>
            </div>
            <div className="ob-item ob-it-user">
              <div className="ob-caption">Пользователь SSH</div>
              <div className="ob-value">{summary.user}</div>
            </div>
            <div className="ob-item ob-it-key">
              <div className="ob-caption">SSH-ключ</div>
              <div className="ob-value">
                <span className="ob-hidden">
                  <Icon name="lock" size={15} />
                  Скрыт
                </span>
              </div>
            </div>
          </div>
          <div className="ob-item ob-it-desc">
            <div className="ob-caption">Описание сервера</div>
            <div className="ob-value">{summary.description}</div>
          </div>
        </div>
      </div>
    </div>
  );
}

function WorkSessionBody({
  sessionId,
  snapshot,
  isArchiveMode,
  isActiveLive,
  isInterruptedArchive,
}: {
  sessionId: string;
  snapshot: SessionSnapshotResponse;
  isArchiveMode: boolean;
  isActiveLive: boolean;
  isInterruptedArchive: boolean;
}): React.ReactElement {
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

  const wrapperClass = hasInitialCards
    ? `qs-root qs-B vf ${firstTurn!.questions.length === 1 ? "qs-single" : "qs-feed"}${dense ? " vf-dense" : ""}${
        isArchiveMode ? " vf-archive" : ""
      }`
    : `an-wrap an-A${isArchiveMode ? " vf-archive" : ""}`;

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

            <div className="vf-cards">
              {firstTurn.questions.map((q) => {
                const isThisWait =
                  isActiveLive &&
                  snapshot.pending?.kind === "question" &&
                  snapshot.pending.id === q.waitId;
                const draftKey = makeWaitDraftKey(sessionId, q.waitId);
                return (
                  <QuestionCard
                    key={q.waitId}
                    question={q}
                    isActiveWait={isThisWait}
                    draft={replyDrafts[draftKey] ?? ""}
                    submitting={isSubmitting}
                    onDraftChange={(val) => setReplyDraft(sessionId, q.waitId, val)}
                    onSubmit={() => void sendReply(sessionId, q.waitId)}
                  />
                );
              })}
            </div>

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
              <div className="vf-cards" style={{ marginTop: 16 }}>
                {turn.questions.map((q) => {
                  const isThisWait =
                    isActiveLive &&
                    snapshot.pending?.kind === "question" &&
                    snapshot.pending.id === q.waitId;
                  const draftKey = makeWaitDraftKey(sessionId, q.waitId);
                  return (
                    <QuestionCard
                      key={q.waitId}
                      question={q}
                      isActiveWait={isThisWait}
                      draft={replyDrafts[draftKey] ?? ""}
                      submitting={isSubmitting}
                      onDraftChange={(val) => setReplyDraft(sessionId, q.waitId, val)}
                      onSubmit={() => void sendReply(sessionId, q.waitId)}
                    />
                  );
                })}
              </div>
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

        {/* Any non-closing system messages (final closing message renders once in .sr-end / .an-closed) */}
        {(snapshot.closed === null
          ? timeline.systemMessages
          : timeline.systemMessages.slice(0, -1)
        ).map((msg) => (
          <div key={msg.messageId} className="sr-system sr-neutral">
            <Icon name="info" size={20} />
            <div>{msg.text}</div>
          </div>
        ))}

        {inputError && (
          <div className="ob-alert" role="alert">
            <Icon name="alert" size={18} />
            <span>{inputError}</span>
          </div>
        )}

        {isActiveLive && snapshot.current_status !== null && (
          <div className="sr-status" role="status">
            <StackhandLogo size={24} />
            <span>{snapshot.current_status.text}</span>
            <Icon name="loader" size={18} />
          </div>
        )}

        {canContinue && snapshot.pending?.kind === "prompt" && (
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
        )}

        {isInterruptedArchive && (
          <div className="an-closed">
            <Icon name="archive" size={16} />
            Работа чата была прервана до фиксации итога.
          </div>
        )}

        {snapshot.closed !== null && closedText && (
          isArchiveMode ? (
            <div className="an-closed">
              <Icon name="archive" size={16} />
              {closedText}
            </div>
          ) : (
            <div className="sr-end">
              <div
                className={`sr-system ${
                  snapshot.closed.reason === "internal_error" ? "sr-error" : "sr-neutral"
                }`}
                role="status"
              >
                <Icon name="info" size={20} />
                <div>{closedText}</div>
              </div>
              <div className="sr-foot">
                <Icon name="lock" size={15} />
                Чат закрыт. Продолжить можно в новом чате.
              </div>
            </div>
          )
        )}
      </div>
    </div>
  );
}

function AddSessionBody({
  sessionId,
  snapshot,
  isArchiveMode,
  isActiveLive,
  isInterruptedArchive,
}: {
  sessionId: string;
  snapshot: SessionSnapshotResponse;
  isArchiveMode: boolean;
  isActiveLive: boolean;
  isInterruptedArchive: boolean;
}): React.ReactElement {
  const {
    localAddFormSummaries,
    replyDrafts,
    setReplyDraft,
    remarkDrafts,
    setRemarkDraft,
    submittingInput,
    sessionInputError,
    sendReply,
    sendCardConfirm,
    sendCardRemark,
    sendCardDecline,
  } = useStackhand();

  const timeline = buildAddTimeline(snapshot.events);
  const localSummary = !isArchiveMode ? (localAddFormSummaries[sessionId] ?? null) : null;
  const isSubmitting = !!submittingInput[sessionId];
  const inputError = sessionInputError[sessionId] ?? null;

  const nonFinalMessages =
    snapshot.closed !== null
      ? timeline.nonUserMessages.slice(0, -1)
      : timeline.nonUserMessages;
  const finalMsg =
    timeline.nonUserMessages.length > 0
      ? timeline.nonUserMessages[timeline.nonUserMessages.length - 1]!.text
      : null;
  const closedText =
    snapshot.closed !== null
      ? (finalMsg ?? formatCloseFallback(snapshot.closed.reason))
      : null;

  const previousCards = timeline.cards.length > 1 ? timeline.cards.slice(0, -1) : [];
  const latestCard =
    timeline.cards.length > 0 ? timeline.cards[timeline.cards.length - 1]! : null;
  const isLatestCardActiveWait =
    latestCard !== null &&
    latestCard.remark === null &&
    isActiveLive &&
    snapshot.pending?.kind === "card" &&
    snapshot.pending.id === latestCard.card.wait_id;

  return (
    <div className="ix-add-thread">
      {isArchiveMode ? (
        <div className="sr-archive">
          <b>Архив чата</b>
          <span>
            <Icon name="lock" size={16} />
            Только просмотр
          </span>
        </div>
      ) : (
        localSummary && <LocalSubmittedFormBlock summary={localSummary} />
      )}

      {timeline.questions.length > 0 && (
        <div className="qs-root qs-B qs-feed vf ix-ask">
          <div className="vf-cards">
            {timeline.questions.map((q) => {
              const isThisWait =
                isActiveLive &&
                snapshot.pending?.kind === "question" &&
                snapshot.pending.id === q.waitId;
              const draftKey = makeWaitDraftKey(sessionId, q.waitId);
              return (
                <QuestionCard
                  key={q.waitId}
                  question={q}
                  isActiveWait={isThisWait}
                  draft={replyDrafts[draftKey] ?? ""}
                  submitting={isSubmitting}
                  onDraftChange={(val) => setReplyDraft(sessionId, q.waitId, val)}
                  onSubmit={() => void sendReply(sessionId, q.waitId)}
                />
              );
            })}
          </div>
        </div>
      )}

      {latestCard &&
        (isLatestCardActiveWait ? (
          <CardReviewPanel
            previousCards={previousCards}
            card={latestCard.card}
            draft={remarkDrafts[makeWaitDraftKey(sessionId, latestCard.card.wait_id)] ?? ""}
            submitting={isSubmitting}
            onDraftChange={(val) => setRemarkDraft(sessionId, latestCard.card.wait_id, val)}
            onConfirm={() => void sendCardConfirm(sessionId, latestCard.card.wait_id)}
            onRemark={(text) => void sendCardRemark(sessionId, latestCard.card.wait_id, text)}
            onDecline={() => void sendCardDecline(sessionId, latestCard.card.wait_id)}
          />
        ) : (
          <CardReadOnlySheet previousCards={previousCards} latestCard={latestCard} />
        ))}

      {nonFinalMessages.map((msg) => (
        <div key={msg.messageId} className="sr-system sr-neutral">
          <Icon name="info" size={20} />
          <div>{msg.text}</div>
        </div>
      ))}

      {inputError && (
        <div className="ob-alert" role="alert">
          <Icon name="alert" size={18} />
          <span>{inputError}</span>
        </div>
      )}

      {isActiveLive && snapshot.current_status !== null && (
        <div className="ob-status sr-status" role="status">
          <StackhandLogo size={24} />
          <span>{snapshot.current_status.text}</span>
          <Icon name="loader" size={18} />
        </div>
      )}

      {isInterruptedArchive && (
        <div className="an-closed">
          <Icon name="archive" size={16} />
          Работа чата была прервана до фиксации итога.
        </div>
      )}

      {snapshot.closed !== null && closedText && (
        <div className="sr-end">
          <div
            className={`sr-system ${
              snapshot.closed.reason === "added"
                ? "sr-ok"
                : snapshot.closed.reason === "internal_error" ||
                    snapshot.closed.reason === "install_failed"
                  ? "sr-error"
                  : "sr-neutral"
            }`}
            role="status"
          >
            <Icon name={snapshot.closed.reason === "added" ? "checkcircle" : "info"} size={20} />
            <div>{closedText}</div>
          </div>
          {!isArchiveMode && (
            <div className="sr-foot">
              <Icon name="lock" size={15} />
              {snapshot.closed.reason === "last_card"
                ? "Чат закрыт. Сервер не добавлен"
                : "Чат закрыт. Продолжить можно в новом чате."}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function ChatSessionView({
  sessionId,
  isArchiveView,
}: ChatSessionViewProps): React.ReactElement {
  const { activeSessionId, sessionCache, sessionLoading, sessionError, refreshSessionSnapshot } =
    useStackhand();

  const cached = sessionCache[sessionId];
  const loading = !!sessionLoading[sessionId];
  const error = sessionError[sessionId] ?? null;

  if (!cached) {
    if (error) {
      return (
        <section className="sr-index sr-index-A">
          <div className="v5-error-box" role="alert">
            <Icon name="alert" size={24} />
            <p>{error}</p>
            <button
              type="button"
              className="sh-btn sh-primary"
              onClick={() => void refreshSessionSnapshot(sessionId)}
            >
              Повторить
            </button>
          </div>
        </section>
      );
    }
    return (
      <section className="sr-index sr-index-A">
        <div className="sr-status" role="status">
          <StackhandLogo size={24} />
          <span>{loading ? "Загружаю чат…" : "Подготовка чата…"}</span>
          <Icon name="loader" size={18} />
        </div>
      </section>
    );
  }

  const snapshot = cached.snapshot;
  const isInterruptedArchive = snapshot.closed === null && sessionId !== activeSessionId;
  const isArchiveMode = isArchiveView || isInterruptedArchive;
  const isActiveLive =
    !isArchiveMode && sessionId === activeSessionId && snapshot.closed === null;

  if (snapshot.mode === "add") {
    return (
      <AddSessionBody
        sessionId={sessionId}
        snapshot={snapshot}
        isArchiveMode={isArchiveMode}
        isActiveLive={isActiveLive}
        isInterruptedArchive={isInterruptedArchive}
      />
    );
  }

  return (
    <WorkSessionBody
      sessionId={sessionId}
      snapshot={snapshot}
      isArchiveMode={isArchiveMode}
      isActiveLive={isActiveLive}
      isInterruptedArchive={isInterruptedArchive}
    />
  );
}
