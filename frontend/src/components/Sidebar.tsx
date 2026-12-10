import React, { useEffect, useRef } from "react";

import { useStackhand } from "../state/store";
import { handleFocusTrapKeyDown } from "../utils/focusTrap";
import { Icon, StackhandLogo } from "./Icons";

export interface SidebarProps {
  inert?: boolean;
}

export function Sidebar({ inert = false }: SidebarProps): React.ReactElement {
  const {
    view,
    drawerOpen,
    setDrawerOpen,
    navigateTo,
    openSession,
    openAddServerForm,
    activeSessionId,
    sessions,
    isProtectedInstall,
  } = useStackhand();

  const asideRef = useRef<HTMLElement | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!drawerOpen) {
      return;
    }
    closeBtnRef.current?.focus({ preventScroll: true });

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setDrawerOpen(false);
        return;
      }
      handleFocusTrapKeyDown(event, asideRef.current);
    };

    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [drawerOpen, setDrawerOpen]);

  const activeEntry = activeSessionId
    ? sessions.find((entry) => entry.session_id === activeSessionId) ?? null
    : null;
  const historyEntries = sessions.filter((entry) => entry.session_id !== activeSessionId);

  const selectedSessionId = view.kind === "session" ? view.sessionId : null;

  return (
    <>
      {drawerOpen && (
        <button
          type="button"
          className="drawer-bg"
          aria-label="Закрыть меню"
          onClick={() => setDrawerOpen(false)}
        />
      )}
      <aside
        ref={asideRef}
        className="sh-sidebar"
        aria-label="Навигация"
        inert={inert}
      >
        <div className="sh-brand">
          <StackhandLogo size={30} />
          <span>Stackhand</span>
          <button
            ref={closeBtnRef}
            type="button"
            className="drawer-close"
            aria-label="Закрыть меню"
            onClick={() => setDrawerOpen(false)}
          >
            <Icon name="x" size={20} />
          </button>
        </div>

        <button
          type="button"
          className={`sh-nav sh-new${view.kind === "new-chat" ? " sh-on-nav" : ""}`}
          onClick={() => navigateTo({ kind: "new-chat" })}
        >
          <Icon name="edit" size={19} />
          Новый чат
        </button>

        <button
          type="button"
          className={`sh-nav${view.kind === "chats" ? " sh-on-nav" : ""}`}
          onClick={() => navigateTo({ kind: "chats" })}
        >
          <Icon name="chat" size={19} />
          Чаты
        </button>

        <button
          type="button"
          className={`sh-nav${view.kind === "servers" || view.kind === "server-detail" ? " sh-on-nav" : ""}`}
          onClick={() => navigateTo({ kind: "servers" })}
        >
          <Icon name="server" size={19} />
          Серверы
        </button>

        <button
          type="button"
          className={`sh-nav${view.kind === "add-server" ? " sh-on-nav" : ""}`}
          disabled={isProtectedInstall}
          title={isProtectedInstall ? "Идёт установка логгеров" : undefined}
          onClick={openAddServerForm}
        >
          <Icon name="plus" size={19} />
          Добавить сервер
        </button>

        <div className="sidebar-scroll">
          {activeEntry && (
            <>
              <div className="sh-hlabel">Текущий чат</div>
              <button
                type="button"
                className={`sh-hitem${selectedSessionId === activeEntry.session_id ? " sh-on" : ""}`}
                title={activeEntry.title}
                onClick={() => openSession(activeEntry.session_id)}
              >
                <i aria-hidden="true" />
                <span className="row-title">{activeEntry.title}</span>
              </button>
            </>
          )}

          <div className="sh-hlabel">История чатов</div>
          {historyEntries.map((entry) => (
            <button
              key={entry.session_id}
              type="button"
              className={`sh-hitem${selectedSessionId === entry.session_id ? " sh-on" : ""}`}
              title={entry.title}
              onClick={() => openSession(entry.session_id)}
            >
              <span className="row-title">{entry.title}</span>
            </button>
          ))}
        </div>

        <div className="sh-foot">
          <Icon name="checkshield" size={18} />
          <div>
            <b>Локальная LLM</b>
            Запросы и действия записываются в журнал.
          </div>
        </div>
      </aside>
    </>
  );
}
