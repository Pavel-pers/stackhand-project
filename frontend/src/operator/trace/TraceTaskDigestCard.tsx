import React from "react";

import { extractCardFields } from "../traceHelpers";
import type { OperatorTaskDigest } from "../types";
import { CopyButton } from "./CopyButton";
import { ServerCardPreview } from "./ServerCardPreview";

export interface TraceTaskDigestCardProps {
  effectiveDigest: OperatorTaskDigest;
  hasDigestContent: boolean;
  expanded: boolean;
  onToggleExpanded: () => void;
}

function DigestServerCardsList({
  cardsShown,
}: {
  cardsShown: Array<Record<string, unknown>>;
}): React.ReactElement | null {
  const totalCards = cardsShown.length;
  if (totalCards === 1) {
    const singleCard = cardsShown[0];
    return singleCard ? (
      <div className="op-digest-cards-list">
        <ServerCardPreview cardRaw={singleCard} testId="digest-server-card-0" />
      </div>
    ) : null;
  }

  const latestIdx = totalCards - 1;
  const latestCard = cardsShown[latestIdx];
  if (!latestCard) {
    return null;
  }
  const latestFields = extractCardFields(latestCard);
  const latestRevNum = latestFields.revision ?? totalCards;
  const earlierCards = cardsShown.slice(0, -1);

  return (
    <div className="op-digest-cards-list">
      <div data-testid="digest-latest-card">
        <ServerCardPreview
          cardRaw={latestCard}
          testId={`digest-server-card-${latestIdx}`}
          latestRevisionLabel={`Актуальная ревизия (#${latestRevNum})`}
        />
      </div>
      <div className="op-card-history-list" data-testid="digest-earlier-cards">
        {earlierCards.map((prevCard, idx) => {
          const prevFields = extractCardFields(prevCard);
          const prevRevNum = prevFields.revision ?? idx + 1;
          return (
            <details
              key={`card-prev-${idx}`}
              className="op-card-revision-details"
              data-testid={`digest-card-revision-${idx}`}
            >
              <summary
                className="op-card-revision-summary"
                data-testid={`digest-card-revision-summary-${idx}`}
              >
                <span className="op-card-revision-title">
                  Ревизия #{prevRevNum} — {prevFields.serverName}
                </span>
                {prevFields.tags.length > 0 && (
                  <span className="op-card-revision-tags op-mono">
                    {prevFields.tags.join(", ")}
                  </span>
                )}
              </summary>
              <div className="op-card-revision-body">
                <ServerCardPreview cardRaw={prevCard} testId={`digest-server-card-${idx}`} />
              </div>
            </details>
          );
        })}
      </div>
    </div>
  );
}

export function TraceTaskDigestCard({
  effectiveDigest,
  hasDigestContent,
  expanded,
  onToggleExpanded,
}: TraceTaskDigestCardProps): React.ReactElement {
  return (
    <section
      className="op-panel op-digest-card"
      aria-label="Суть задачи"
      data-testid="trace-task-digest-card"
    >
      <div className="op-digest-header">
        <button
          type="button"
          className="op-digest-toggle-btn"
          aria-expanded={expanded}
          data-testid="trace-task-digest-toggle"
          onClick={onToggleExpanded}
        >
          <span className="op-chevron" aria-hidden="true">
            {expanded ? "▾" : "▸"}
          </span>
          <span className="op-panel-title">Суть задачи: Вход → Ответ / Карточка</span>
          <span className="op-digest-counts">
            запросов: {effectiveDigest.user_prompts.length}
            {effectiveDigest.questions_asked.length > 0
              ? ` · вопросов: ${effectiveDigest.questions_asked.length}`
              : ""}
            {effectiveDigest.cards_shown.length > 0
              ? ` · карточек: ${effectiveDigest.cards_shown.length}`
              : ""}
            {effectiveDigest.final_reply !== null ? " · ответ есть" : ""}
          </span>
        </button>
        <span className="op-panel-note">
          {expanded ? "Нажмите, чтобы свернуть" : "Нажмите, чтобы развернуть"}
        </span>
      </div>

      {expanded && (
        <div className="op-digest-body" data-testid="trace-task-digest-body">
          {!hasDigestContent ? (
            <div className="op-digest-empty">
              В этом трейсе нет пользовательских сообщений, карточек или итогового ответа.
            </div>
          ) : (
            <div className="op-digest-grid">
              {effectiveDigest.user_prompts.length > 0 && (
                <div className="op-digest-section" data-testid="digest-user-prompts">
                  <div className="op-digest-section-head">
                    <span className="op-detail-k">Запрос(ы) пользователя</span>
                    <CopyButton text={effectiveDigest.user_prompts.join("\n\n")} compact />
                  </div>
                  <div className="op-digest-items">
                    {effectiveDigest.user_prompts.map((prompt, idx) => (
                      <pre key={`prompt-${idx}`} className="op-pre-text op-digest-prompt">
                        {prompt}
                      </pre>
                    ))}
                  </div>
                </div>
              )}

              {effectiveDigest.questions_asked.length > 0 && (
                <div className="op-digest-section" data-testid="digest-questions">
                  <div className="op-digest-section-head">
                    <span className="op-detail-k">Уточняющие вопросы</span>
                  </div>
                  <ul className="op-digest-questions-list">
                    {effectiveDigest.questions_asked.map((q, idx) => (
                      <li key={`q-${idx}`} className="op-digest-question-item">
                        {q}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {effectiveDigest.cards_shown.length > 0 && (
                <div className="op-digest-section" data-testid="digest-cards">
                  <div className="op-digest-section-head">
                    <span className="op-detail-k">
                      Показанные карточки сервера ({effectiveDigest.cards_shown.length})
                    </span>
                  </div>
                  <DigestServerCardsList cardsShown={effectiveDigest.cards_shown} />
                </div>
              )}

              {effectiveDigest.final_reply !== null && (
                <div className="op-digest-section" data-testid="digest-final-reply">
                  <div className="op-digest-section-head">
                    <span className="op-detail-k">Итоговый ответ</span>
                    <CopyButton text={effectiveDigest.final_reply} compact />
                  </div>
                  <pre className="op-pre-text op-digest-reply">{effectiveDigest.final_reply}</pre>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
