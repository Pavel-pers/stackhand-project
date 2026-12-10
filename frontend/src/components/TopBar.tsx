import React from "react";

import { isProtectedInstallSnapshot } from "../api/types";
import { useStackhand } from "../state/store";
import { Icon } from "./Icons";

export function TopBar(): React.ReactElement {
  const {
    view,
    drawerOpen,
    setDrawerOpen,
    navigateTo,
    activeSessionId,
    sessions,
    sessionCache,
    submittingInput,
    sendStop,
    serverList,
    serverDetail,
  } = useStackhand();

  let parentLabel: string | null = null;
  let parentAction: (() => void) | null = null;
  let title = "";

  if (view.kind === "new-chat") {
    title = "Новый чат";
  } else if (view.kind === "chats") {
    title = "Чаты";
  } else if (view.kind === "servers") {
    title = "Серверы";
  } else if (view.kind === "add-server") {
    parentLabel = "Серверы";
    parentAction = () => navigateTo({ kind: "servers" });
    title = "Добавить сервер";
  } else if (view.kind === "server-detail") {
    parentLabel = "Серверы";
    parentAction = () => navigateTo({ kind: "servers" });
    const detailName =
      serverDetail.serverId === view.serverId && serverDetail.data
        ? serverDetail.data.server_name
        : serverList.items.find((s) => s.server_id === view.serverId)?.server_name ?? "Сервер";
    title = detailName;
  } else if (view.kind === "session") {
    parentLabel = "Чаты";
    parentAction = () => navigateTo({ kind: "chats" });
    const entry = sessions.find((s) => s.session_id === view.sessionId);
    title = entry?.title ?? "Чат";
  }

  let rightControl: React.ReactNode = null;
  if (view.kind === "session" && view.sessionId === activeSessionId) {
    const snap = sessionCache[view.sessionId]?.snapshot;
    if (snap && snap.closed === null) {
      if (isProtectedInstallSnapshot(snap)) {
        rightControl = (
          <span className="sh-sub">
            <Icon name="lock" size={15} />
            Установка
          </span>
        );
      } else if (snap.can_stop) {
        rightControl = (
          <button
            type="button"
            className="sh-btn sh-secondary"
            disabled={!!submittingInput[view.sessionId]}
            onClick={() => void sendStop(view.sessionId)}
          >
            <Icon name="stop" size={15} />
            Остановить
          </button>
        );
      }
    }
  }

  return (
    <header className="sh-top">
      <div className="sh-crumb">
        <button
          type="button"
          className="drawer-open"
          aria-label="Открыть меню"
          aria-expanded={drawerOpen}
          onClick={() => setDrawerOpen(!drawerOpen)}
        >
          <Icon name="list" size={21} />
        </button>

        {parentLabel && parentAction ? (
          <>
            <button type="button" onClick={parentAction}>
              {parentLabel}
            </button>
            <Icon name="right" size={14} />
            <b title={title}>{title}</b>
          </>
        ) : (
          <b title={title}>{title}</b>
        )}
      </div>

      {rightControl}
    </header>
  );
}
