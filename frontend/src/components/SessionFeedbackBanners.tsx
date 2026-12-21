import React from "react";

import type { SessionSnapshotResponse } from "../api/types";
import type { SystemMessageView } from "../state/sessionModel";
import { Icon, StackhandLogo } from "./Icons";

export interface SessionFeedbackBannersProps {
  mode: "work" | "add";
  snapshot: SessionSnapshotResponse;
  nonClosingMessages: readonly SystemMessageView[];
  closedText: string | null;
  inputError: string | null;
  isActiveLive: boolean;
  isArchiveMode: boolean;
  isInterruptedArchive: boolean;
  afterStatusSlot?: React.ReactNode;
}

export function SessionFeedbackBanners({
  mode,
  snapshot,
  nonClosingMessages,
  closedText,
  inputError,
  isActiveLive,
  isArchiveMode,
  isInterruptedArchive,
  afterStatusSlot,
}: SessionFeedbackBannersProps): React.ReactElement {
  return (
    <>
      {nonClosingMessages.map((msg) => (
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
        <div className={mode === "add" ? "ob-status sr-status" : "sr-status"} role="status">
          <StackhandLogo size={24} />
          <span>{snapshot.current_status.text}</span>
          <Icon name="loader" size={18} />
        </div>
      )}

      {afterStatusSlot}

      {isInterruptedArchive && (
        <div className="an-closed">
          <Icon name="archive" size={16} />
          Работа чата была прервана до фиксации итога.
        </div>
      )}

      {snapshot.closed !== null &&
        closedText &&
        (mode === "work" ? (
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
        ) : (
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
              <Icon
                name={snapshot.closed.reason === "added" ? "checkcircle" : "info"}
                size={20}
              />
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
        ))}
    </>
  );
}
