import React from "react";

import { useStackhand } from "../state/store";
import { AddSessionBody } from "./AddSessionBody";
import { Icon, StackhandLogo } from "./Icons";
import { WorkSessionBody } from "./WorkSessionBody";

export interface ChatSessionViewProps {
  sessionId: string;
  isArchiveView: boolean;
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
