import React, { useEffect, useRef } from "react";

import type { CardEventData } from "../api/types";
import type { AddCardItemView } from "../state/sessionModel";
import { autoGrowTextarea } from "../utils/focusTrap";
import { Icon, iconForTag } from "./Icons";

export const LAST_CARD_WARNING_TEXT =
  "Это последняя редакция. Если отправить возражение, чат закроется без добавления сервера";

function tagClassForCard(tag: string): string {
  if (tag === "host") return "ix-host";
  if (tag === "web" || tag.startsWith("web/")) return "ix-web";
  if (tag === "docker") return "ix-docker";
  return "ix-off";
}

export function PriorCardRevisions({
  items,
}: {
  items: readonly AddCardItemView[];
}): React.ReactElement | null {
  if (items.length === 0) {
    return null;
  }
  return (
    <div className="ap-history">
      {items.map((item) => (
        <div key={item.card.wait_id} className="ap-exchange">
          <div className="ap-oldrow">
            <Icon name="server" size={16} />
            <b>Редакция {item.card.revision}</b>
            <span>{item.card.server_name}</span>
            <span>{item.card.short_desc}</span>
          </div>
          {item.remark && <div className="ap-quote">{item.remark}</div>}
        </div>
      ))}
    </div>
  );
}

export function CardFieldsBody({
  card,
  active,
}: {
  card: CardEventData;
  active: boolean;
}): React.ReactElement {
  const hasUnsupported = card.tags.some((t) => t.startsWith("unsupported:"));
  const body = (
    <>
      <h1>{card.server_name}</h1>
      <p className="ap-desc">{card.short_desc}</p>
      <div className={`ap-tags ap-rows${hasUnsupported ? " ap-wide" : ""}`}>
        {card.tags.map((tag) => {
          const isUnsupported = tag.startsWith("unsupported:");
          return (
            <div key={tag} className="ap-item">
              <div className="ap-key">
                <span className={`sh-tag ${tagClassForCard(tag)}`}>
                  <Icon name={iconForTag(tag)} size={14} />
                  {tag}
                </span>
              </div>
              <div className="ap-tag-copy">
                <p>{card.tags_short_desc[tag] ?? ""}</p>
                {isUnsupported && (
                  <span className="sd-unsupported">
                    <Icon name="info" size={14} />
                    Обнаружен, не обслуживается
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>
      <div className="ap-consent">
        <Icon name="checkshield" size={21} />
        <div>{card.consent_text}</div>
      </div>
    </>
  );

  return (
    <>
      <div className="ap-meta">
        <span>
          <Icon name="server" size={18} />
          Карточка сервера
        </span>
        <span className="ap-rev">Редакция {card.revision} из 3</span>
      </div>
      {active ? <div className="ap-body">{body}</div> : body}
    </>
  );
}

export function CardReadOnlySheet({
  previousCards,
  latestCard,
}: {
  previousCards: readonly AddCardItemView[];
  latestCard: AddCardItemView;
}): React.ReactElement {
  return (
    <div className="sr-read sr-read-A">
      <PriorCardRevisions items={previousCards} />
      <div className="sr-sheet">
        <CardFieldsBody card={latestCard.card} active={false} />
      </div>
      {latestCard.remark && <div className="sr-you">{latestCard.remark}</div>}
    </div>
  );
}

export interface CardReviewPanelProps {
  previousCards: readonly AddCardItemView[];
  card: CardEventData;
  draft: string;
  submitting: boolean;
  onDraftChange: (value: string) => void;
  onConfirm: () => void;
  onRemark: (text: string) => void;
  onDecline: () => void;
}

export function CardReviewPanel({
  previousCards,
  card,
  draft,
  submitting,
  onDraftChange,
  onConfirm,
  onRemark,
  onDecline,
}: CardReviewPanelProps): React.ReactElement {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const trimmedDraft = draft.trim();
  const hasRemark = trimmedDraft.length > 0;

  useEffect(() => {
    autoGrowTextarea(textareaRef.current);
  }, [draft, card.wait_id]);

  const handlePrimaryAction = () => {
    if (submitting) {
      return;
    }
    if (hasRemark) {
      onRemark(trimmedDraft);
    } else {
      onConfirm();
    }
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.nativeEvent.isComposing) {
      return;
    }
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (event.repeat || submitting) {
        return;
      }
      handlePrimaryAction();
    }
  };

  return (
    <div
      className={`ap-page ap-A ap-n${String(card.revision)}${previousCards.length > 0 ? " ap-has" : ""}`}
    >
      <div className="ap-wrap">
        <PriorCardRevisions items={previousCards} />
        <div className="ap-paper ix-paper">
          <CardFieldsBody card={card} active={true} />
          <div className="ap-foot">
            <div className="ap-decision">
              {card.revision === 3 && (
                <div className="ap-limit" role="note">
                  <Icon name="info" size={17} />
                  <span>{LAST_CARD_WARNING_TEXT}</span>
                </div>
              )}

              <label
                className="ap-field"
                onClick={(e) => {
                  if (
                    !(e.target instanceof HTMLTextAreaElement) &&
                    !(e.target instanceof HTMLButtonElement)
                  ) {
                    textareaRef.current?.focus();
                  }
                }}
              >
                <textarea
                  ref={textareaRef}
                  className="ap-copy"
                  rows={2}
                  data-grow=""
                  aria-label="Возражение к карточке"
                  placeholder="Напишите возражение, если нужно что-то уточнить"
                  value={draft}
                  disabled={submitting}
                  onChange={(e) => onDraftChange(e.target.value)}
                  onKeyDown={handleKeyDown}
                />
                <span className="ap-hint">
                  Возражения принимаются только к имени и краткому описанию сервера.
                </span>
              </label>

              <div className="ap-tools">
                <button
                  type="button"
                  className="sh-btn sh-ghost"
                  disabled={submitting}
                  onClick={() => {
                    if (!submitting) {
                      onDecline();
                    }
                  }}
                >
                  Отказаться
                </button>
                <button
                  type="button"
                  className="sh-btn sh-primary"
                  disabled={submitting}
                  onClick={handlePrimaryAction}
                >
                  <span>{hasRemark ? "Отправить возражение" : "Подтвердить"}</span>
                  <Icon name="arrowup" size={17} />
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
