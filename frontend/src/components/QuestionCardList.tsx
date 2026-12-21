import React from "react";

import type { PendingWait } from "../api/types";
import type { QuestionItemView } from "../state/sessionModel";
import { makeWaitDraftKey } from "../state/store";
import { QuestionCard } from "./QuestionCard";

export interface QuestionCardListProps {
  sessionId: string;
  questions: readonly QuestionItemView[];
  pending: PendingWait | null;
  isActiveLive: boolean;
  replyDrafts: Record<string, string>;
  submitting: boolean;
  onDraftChange: (sessionId: string, waitId: string, val: string) => void;
  onSubmit: (sessionId: string, waitId: string) => void;
  style?: React.CSSProperties;
}

export function QuestionCardList({
  sessionId,
  questions,
  pending,
  isActiveLive,
  replyDrafts,
  submitting,
  onDraftChange,
  onSubmit,
  style,
}: QuestionCardListProps): React.ReactElement {
  return (
    <div className="vf-cards" style={style}>
      {questions.map((q) => {
        const isThisWait =
          isActiveLive && pending?.kind === "question" && pending.id === q.waitId;
        const draftKey = makeWaitDraftKey(sessionId, q.waitId);
        return (
          <QuestionCard
            key={q.waitId}
            question={q}
            isActiveWait={isThisWait}
            draft={replyDrafts[draftKey] ?? ""}
            submitting={submitting}
            onDraftChange={(val) => onDraftChange(sessionId, q.waitId, val)}
            onSubmit={() => onSubmit(sessionId, q.waitId)}
          />
        );
      })}
    </div>
  );
}
