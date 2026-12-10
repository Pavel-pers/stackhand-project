import React from "react";

import { useStackhand } from "../state/store";
import { Icon } from "./Icons";

export function ChatHistoryView(): React.ReactElement {
  const { sessions, activeSessionId, openSession } = useStackhand();
  const historyEntries = sessions.filter((entry) => entry.session_id !== activeSessionId);

  return (
    <section className="sr-index sr-index-A">
      <h1>История чатов</h1>
      {historyEntries.length === 0 ? (
        <div className="v5-empty">История чатов пока пуста</div>
      ) : (
        <div className="sr-slots">
          {historyEntries.map((entry) => (
            <button
              key={entry.session_id}
              type="button"
              className="sr-slot"
              title={entry.title}
              onClick={() => openSession(entry.session_id)}
            >
              <span className="sr-chip">
                <Icon name={entry.mode === "work" ? "chat" : "server"} size={18} />
              </span>
              <span className="row-title">{entry.title}</span>
              <Icon name="right" size={16} />
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
