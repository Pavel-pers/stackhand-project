import React, { useState } from "react";

import { safeJsonPretty, truncateInline } from "../traceHelpers";
import { CopyButton } from "./CopyButton";

export interface ModelInputMessagesInspectorProps {
  eventId: string;
  messages: Array<Record<string, unknown>>;
}

export function ModelInputMessagesInspector({
  eventId,
  messages,
}: ModelInputMessagesInspectorProps): React.ReactElement {
  // System prompt messages collapsed by default; user / assistant / tool expanded immediately!
  const [openMap, setOpenMap] = useState<Record<number, boolean>>(() => {
    const initial: Record<number, boolean> = {};
    messages.forEach((msg, idx) => {
      const role = String(msg.role ?? msg.type ?? "").trim().toLowerCase();
      initial[idx] = role !== "system";
    });
    return initial;
  });

  const toggleMsg = (idx: number): void => {
    setOpenMap((prev) => ({ ...prev, [idx]: !prev[idx] }));
  };

  return (
    <div className="op-inspector-block" data-testid={`step-input-messages-${eventId}`}>
      <div className="op-inspector-block-head">
        <span className="op-inspector-block-title">
          Входные сообщения промпта (messages · {messages.length})
        </span>
        <CopyButton text={safeJsonPretty(messages)} label="Копировать JSON" compact />
      </div>
      <div className="op-msg-cards-list">
        {messages.map((msg, idx) => {
          const role = String(msg.role ?? msg.type ?? "message").trim().toLowerCase() || "message";
          const isOpen = openMap[idx] ?? role !== "system";
          const contentRaw = msg.content;
          const contentText =
            typeof contentRaw === "string"
              ? contentRaw
              : contentRaw !== undefined && contentRaw !== null
                ? safeJsonPretty(contentRaw)
                : "";
          const thinkingText =
            typeof msg.thinking === "string" && msg.thinking ? msg.thinking : null;
          const toolCalls =
            Array.isArray(msg.ollama_tool_calls) && msg.ollama_tool_calls.length > 0
              ? msg.ollama_tool_calls
              : Array.isArray(msg.tool_calls) && msg.tool_calls.length > 0
                ? msg.tool_calls
                : null;
          const nameLabel =
            typeof msg.name === "string" && msg.name.trim()
              ? msg.name.trim()
              : typeof msg.tool_name === "string" && msg.tool_name.trim()
                ? msg.tool_name.trim()
                : null;
          const toolCallId =
            typeof msg.tool_call_id === "string" && msg.tool_call_id.trim()
              ? msg.tool_call_id.trim()
              : null;

          return (
            <div
              key={`${eventId}-msg-${idx}`}
              className={`op-msg-card op-msg-role-${role}`}
              data-testid={`step-input-msg-${eventId}-${idx}`}
              data-msg-role={role}
              data-expanded={isOpen ? "true" : "false"}
            >
              <div className="op-msg-card-head" onClick={() => toggleMsg(idx)}>
                <button
                  type="button"
                  className="op-msg-card-toggle"
                  aria-expanded={isOpen}
                  data-testid={`step-input-msg-toggle-${eventId}-${idx}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    toggleMsg(idx);
                  }}
                >
                  <span className="op-chevron" aria-hidden="true">
                    {isOpen ? "▾" : "▸"}
                  </span>
                  <span className={`op-msg-role-badge op-msg-role-badge-${role} op-mono`}>
                    {role}
                  </span>
                  <span className="op-msg-index op-mono">#{idx + 1}</span>
                  {nameLabel && (
                    <span className="op-step-pill op-step-pill-neutral op-mono">{nameLabel}</span>
                  )}
                  {toolCallId && (
                    <span className="op-event-id-tag op-mono" title={toolCallId}>
                      call: {toolCallId}
                    </span>
                  )}
                  {!isOpen && (
                    <span className="op-msg-collapsed-preview">
                      {contentText ? truncateInline(contentText, 90) : "(пусто)"}
                    </span>
                  )}
                </button>
                <CopyButton
                  text={contentText || safeJsonPretty(msg)}
                  label="Копировать"
                  compact
                />
              </div>

              {isOpen && (
                <div
                  className="op-msg-card-body"
                  data-testid={`step-input-msg-body-${eventId}-${idx}`}
                >
                  {contentText ? (
                    <pre className="op-pre-text">{contentText}</pre>
                  ) : (
                    <span className="op-muted-dash">(без текста content)</span>
                  )}
                  {thinkingText && (
                    <div className="op-msg-subblock">
                      <div className="op-msg-subblock-label">thinking</div>
                      <pre className="op-pre-text op-pre-thinking">{thinkingText}</pre>
                    </div>
                  )}
                  {toolCalls && (
                    <div className="op-msg-subblock">
                      <div className="op-msg-subblock-label">tool_calls</div>
                      <pre className="op-pre-json">{safeJsonPretty(toolCalls)}</pre>
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
