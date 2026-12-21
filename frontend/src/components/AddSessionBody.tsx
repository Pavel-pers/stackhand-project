import React from "react";

import type { SessionSnapshotResponse } from "../api/types";
import { buildAddTimeline, formatCloseFallback } from "../state/sessionModel";
import {
  type LocalAddFormSummary,
  makeWaitDraftKey,
  useStackhand,
} from "../state/store";
import { CardReadOnlySheet, CardReviewPanel } from "./CardReviewPanel";
import { Icon } from "./Icons";
import { QuestionCardList } from "./QuestionCardList";
import { SessionFeedbackBanners } from "./SessionFeedbackBanners";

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

export interface AddSessionBodyProps {
  sessionId: string;
  snapshot: SessionSnapshotResponse;
  isArchiveMode: boolean;
  isActiveLive: boolean;
  isInterruptedArchive: boolean;
}

export function AddSessionBody({
  sessionId,
  snapshot,
  isArchiveMode,
  isActiveLive,
  isInterruptedArchive,
}: AddSessionBodyProps): React.ReactElement {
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

  const handleQuestionSubmit = (sid: string, waitId: string) => {
    void sendReply(sid, waitId);
  };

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
          <QuestionCardList
            sessionId={sessionId}
            questions={timeline.questions}
            pending={snapshot.pending}
            isActiveLive={isActiveLive}
            replyDrafts={replyDrafts}
            submitting={isSubmitting}
            onDraftChange={setReplyDraft}
            onSubmit={handleQuestionSubmit}
          />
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

      <SessionFeedbackBanners
        mode="add"
        snapshot={snapshot}
        nonClosingMessages={nonFinalMessages}
        closedText={closedText}
        inputError={inputError}
        isActiveLive={isActiveLive}
        isArchiveMode={isArchiveMode}
        isInterruptedArchive={isInterruptedArchive}
      />
    </div>
  );
}
