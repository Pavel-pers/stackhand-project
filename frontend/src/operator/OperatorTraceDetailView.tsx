import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { OutcomeEnumPill, PathEnumPill, TraceEnumLegend } from "./EnumBadges";
import { classifyEventFamily, isKeyTraceEventKind, resolveStepOutcomeMeta } from "./enums";
import {
  fmtMsCompact,
  fmtNum,
  fmtSecondsFromMs,
  fmtUsd,
  fmtUtcShort,
  fmtUtcTimeMs,
  shortenEventId,
} from "./formatters";
import { isSafeExternalHttpUrl } from "./routing";
import {
  buildStepInlinePreview,
  copyTextToClipboard,
  deriveEffectiveTaskDigest,
  extractCardFields,
  extractMessageText,
  formatFirstProblemLine,
  hasExpandableStepContent,
  isErrorOrRejectStep,
  isRecord,
  matchesTraceCategory,
  safeJsonPretty,
  truncateInline,
  type TraceCategoryFilter,
} from "./traceHelpers";
import type {
  OperatorPhoenixTraceStatus,
  OperatorTraceDetailResponse,
  OperatorTraceStep,
} from "./types";

export interface OperatorTraceDetailViewProps {
  traceId: string;
  traceDetail: OperatorTraceDetailResponse | null;
  loading: boolean;
  error: string | null;
  gpuHourlyRateUsd: number | null;
  onBack: () => void;
  onRefresh: () => void;
}

type TraceEventMode = "key" | "all";

function isDegradedPhoenixStatus(status: OperatorPhoenixTraceStatus): boolean {
  return status === "unreachable" || status === "http_error" || status === "missing_in_phoenix";
}

function phoenixTraceStatusBadge(status: OperatorPhoenixTraceStatus): {
  label: string;
  className: string;
} {
  switch (status) {
    case "disabled_client":
      return {
        label: "Локально (SQLite) · Phoenix отключён",
        className: "op-pill op-pill-phoenix-neutral",
      };
    case "unconfigured":
      return {
        label: "Локально (SQLite) · Phoenix не настроен",
        className: "op-pill op-pill-phoenix-neutral",
      };
    case "unreachable":
      return {
        label: "Phoenix недоступен",
        className: "op-pill op-pill-phoenix-warn",
      };
    case "http_error":
      return {
        label: "Ошибка HTTP Phoenix",
        className: "op-pill op-pill-phoenix-warn",
      };
    case "missing_in_phoenix":
      return {
        label: "Не найден в Phoenix",
        className: "op-pill op-pill-phoenix-warn",
      };
    case "verified":
      return {
        label: "Phoenix: ссылка недоступна",
        className: "op-pill op-pill-phoenix-neutral",
      };
  }
}

function phoenixDegradedDescription(
  status: OperatorPhoenixTraceStatus,
  errorReason: string | null,
): string | null {
  switch (status) {
    case "unreachable":
      return `Arize Phoenix недоступен (${errorReason ?? "unreachable"}) — показаны локальные шаги из SQLite.`;
    case "http_error":
      return `Ошибка HTTP при обращении к Arize Phoenix (${errorReason ?? "http_error"}) — показаны локальные шаги из SQLite.`;
    case "missing_in_phoenix":
      return "Трейс не найден в Arize Phoenix — показаны локальные шаги из SQLite.";
    default:
      return null;
  }
}

function CopyButton({
  text,
  label = "Копировать",
  testId,
  compact = false,
}: {
  text: string;
  label?: string;
  testId?: string;
  compact?: boolean;
}): React.ReactElement {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) {
        clearTimeout(timerRef.current);
      }
    };
  }, []);

  const handleCopy = (e: React.MouseEvent<HTMLButtonElement>): void => {
    e.stopPropagation();
    void copyTextToClipboard(text);
    setCopied(true);
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
    }
    timerRef.current = setTimeout(() => {
      setCopied(false);
    }, 1800);
  };

  return (
    <button
      type="button"
      className={`op-copy-btn${compact ? " op-copy-btn-compact" : ""}${copied ? " is-copied" : ""}`}
      data-testid={testId}
      onClick={handleCopy}
    >
      {copied ? "Скопировано" : label}
    </button>
  );
}

function ServerCardPreview({
  cardRaw,
  testId,
  latestRevisionLabel,
}: {
  cardRaw: Record<string, unknown>;
  testId?: string;
  latestRevisionLabel?: string;
}): React.ReactElement {
  const card = extractCardFields(cardRaw);
  return (
    <div className="op-server-card" data-testid={testId}>
      <div className="op-server-card-head">
        <strong className="op-server-card-name">{card.serverName}</strong>
        <div className="op-server-card-badges">
          {latestRevisionLabel ? (
            <span
              className="op-step-pill op-step-pill-ok op-nowrap"
              data-testid="digest-latest-revision-badge"
            >
              {latestRevisionLabel}
            </span>
          ) : (
            card.revision !== null && (
              <span className="op-step-pill op-step-pill-neutral op-nowrap">
                ревизия #{card.revision}
              </span>
            )
          )}
          {card.waitId && (
            <span className="op-event-id-tag op-mono" title={card.waitId}>
              wait: {card.waitId}
            </span>
          )}
        </div>
      </div>
      {card.shortDesc && <p className="op-server-card-desc">{card.shortDesc}</p>}
      {card.tags.length > 0 && (
        <div className="op-server-card-tags">
          {card.tags.map((tag) => (
            <span key={tag} className="op-tag-pill op-mono">
              {tag}
            </span>
          ))}
        </div>
      )}
      {card.tagsShortDesc.length > 0 && (
        <dl className="op-server-card-tag-descs">
          {card.tagsShortDesc.map(([tag, desc]) => (
            <div key={tag} className="op-server-card-tag-row">
              <dt className="op-mono">{tag}</dt>
              <dd>{desc}</dd>
            </div>
          ))}
        </dl>
      )}
      {card.consentText && <div className="op-server-card-consent">{card.consentText}</div>}
    </div>
  );
}

function ModelInputMessagesInspector({
  eventId,
  messages,
}: {
  eventId: string;
  messages: Array<Record<string, unknown>>;
}): React.ReactElement {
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
          const thinkingText = typeof msg.thinking === "string" && msg.thinking ? msg.thinking : null;
          const toolCalls = Array.isArray(msg.ollama_tool_calls) && msg.ollama_tool_calls.length > 0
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
              <div
                className="op-msg-card-head"
                onClick={() => toggleMsg(idx)}
              >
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
                  {nameLabel && <span className="op-step-pill op-step-pill-neutral op-mono">{nameLabel}</span>}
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
                <div className="op-msg-card-body" data-testid={`step-input-msg-body-${eventId}-${idx}`}>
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

function StepRowInspector({ st }: { st: OperatorTraceStep }): React.ReactElement {
  const k = st.kind.trim().toLowerCase();
  const fpText = formatFirstProblemLine(st.first_problem);

  const firstProblemBox =
    st.first_problem !== null && st.first_problem !== undefined ? (
      <div
        className="op-inspector-block op-inspector-alert-fail"
        data-testid={`step-first-problem-${st.event_id}`}
      >
        <div className="op-inspector-block-head">
          <span className="op-inspector-block-title">Ошибка валидации (first_problem)</span>
          <CopyButton
            text={
              typeof st.first_problem === "string"
                ? st.first_problem
                : safeJsonPretty(st.first_problem)
            }
            compact
          />
        </div>
        {fpText && <div className="op-alert-summary">{fpText}</div>}
        {isRecord(st.first_problem) && (
          <pre className="op-pre-json">{safeJsonPretty(st.first_problem)}</pre>
        )}
      </div>
    ) : null;

  if (k === "model.finished" || k === "model.attempt.finished") {
    return (
      <div className="op-step-inspector">
        {firstProblemBox}
        {typeof st.thinking === "string" && st.thinking.length > 0 && (
          <div className="op-inspector-block op-inspector-thinking" data-testid={`step-thinking-${st.event_id}`}>
            <div className="op-inspector-block-head">
              <span className="op-inspector-block-title">Рассуждения (thinking)</span>
              <CopyButton text={st.thinking} testId={`copy-thinking-${st.event_id}`} compact />
            </div>
            <pre className="op-pre-text op-pre-thinking">{st.thinking}</pre>
          </div>
        )}
        {st.model_output !== null && st.model_output !== undefined && (
          <div className="op-inspector-block" data-testid={`step-model-output-${st.event_id}`}>
            <div className="op-inspector-block-head">
              <span className="op-inspector-block-title">Вызов инструмента / Вывод модели (output)</span>
              <CopyButton text={safeJsonPretty(st.model_output)} compact />
            </div>
            <pre className="op-pre-json">{safeJsonPretty(st.model_output)}</pre>
          </div>
        )}
        {isRecord(st.raw_payload) && Object.keys(st.raw_payload).length > 0 && (
          <div className="op-inspector-block" data-testid={`step-raw-payload-${st.event_id}`}>
            <div className="op-inspector-block-head">
              <span className="op-inspector-block-title">Диагностика попытки (raw_payload)</span>
              <CopyButton text={safeJsonPretty(st.raw_payload)} compact />
            </div>
            <pre className="op-pre-json">{safeJsonPretty(st.raw_payload)}</pre>
          </div>
        )}
      </div>
    );
  }

  if (k === "model.started" || k === "model.attempt.started") {
    return (
      <div className="op-step-inspector">
        {Array.isArray(st.model_input_messages) && st.model_input_messages.length > 0 ? (
          <ModelInputMessagesInspector eventId={st.event_id} messages={st.model_input_messages} />
        ) : isRecord(st.raw_payload) && Object.keys(st.raw_payload).length > 0 ? (
          <div className="op-inspector-block" data-testid={`step-raw-payload-${st.event_id}`}>
            <div className="op-inspector-block-head">
              <span className="op-inspector-block-title">Вход модели (raw_payload)</span>
              <CopyButton text={safeJsonPretty(st.raw_payload)} compact />
            </div>
            <pre className="op-pre-json">{safeJsonPretty(st.raw_payload)}</pre>
          </div>
        ) : null}
      </div>
    );
  }

  if (k === "tool.started" || k === "tool.finished" || k === "tool.rejected") {
    return (
      <div className="op-step-inspector">
        {firstProblemBox}
        {st.tool_args !== null && st.tool_args !== undefined && (
          <div className="op-inspector-block" data-testid={`step-tool-args-${st.event_id}`}>
            <div className="op-inspector-block-head">
              <span className="op-inspector-block-title">Аргументы (args)</span>
              <CopyButton text={safeJsonPretty(st.tool_args)} compact />
            </div>
            <pre className="op-pre-json">{safeJsonPretty(st.tool_args)}</pre>
          </div>
        )}
        {st.tool_error !== null && st.tool_error !== undefined && (
          <div
            className="op-inspector-block op-inspector-alert-fail"
            data-testid={`step-tool-error-${st.event_id}`}
          >
            <div className="op-inspector-block-head">
              <span className="op-inspector-block-title">Ошибка инструмента (error)</span>
              <CopyButton text={safeJsonPretty(st.tool_error)} compact />
            </div>
            <pre className="op-pre-json">{safeJsonPretty(st.tool_error)}</pre>
          </div>
        )}
        {st.tool_result !== null && st.tool_result !== undefined && (
          <div className="op-inspector-block" data-testid={`step-tool-result-${st.event_id}`}>
            <div className="op-inspector-block-head">
              <span className="op-inspector-block-title">Результат (result)</span>
              <CopyButton text={safeJsonPretty(st.tool_result)} compact />
            </div>
            <pre className="op-pre-json">{safeJsonPretty(st.tool_result)}</pre>
          </div>
        )}
        {typeof st.tool_wire_str === "string" && st.tool_wire_str.length > 0 && (
          <div className="op-inspector-block" data-testid={`step-tool-wire-${st.event_id}`}>
            <div className="op-inspector-block-head">
              <span className="op-inspector-block-title">Точная строка ответа (wire_str)</span>
              <CopyButton text={st.tool_wire_str} compact />
            </div>
            <pre className="op-pre-text">{st.tool_wire_str}</pre>
          </div>
        )}
        {k === "tool.rejected" && isRecord(st.raw_payload) && Object.keys(st.raw_payload).length > 0 && (
          <div className="op-inspector-block" data-testid={`step-raw-payload-${st.event_id}`}>
            <div className="op-inspector-block-head">
              <span className="op-inspector-block-title">Подробности отклонения (raw_payload)</span>
              <CopyButton text={safeJsonPretty(st.raw_payload)} compact />
            </div>
            <pre className="op-pre-json">{safeJsonPretty(st.raw_payload)}</pre>
          </div>
        )}
      </div>
    );
  }

  if (k === "message") {
    if (st.message_kind === "card" && isRecord(st.message_content)) {
      return (
        <div className="op-step-inspector">
          <div className="op-inspector-block">
            <div className="op-inspector-block-head">
              <span className="op-inspector-block-title">Карточка сервера (card)</span>
              <CopyButton text={safeJsonPretty(st.message_content)} label="Копировать JSON" compact />
            </div>
            <ServerCardPreview
              cardRaw={st.message_content}
              testId={`step-message-card-${st.event_id}`}
            />
          </div>
        </div>
      );
    }

    const msgText = extractMessageText(st.message_content);
    const options =
      isRecord(st.message_content) && Array.isArray(st.message_content.options)
        ? st.message_content.options.filter((o): o is string => typeof o === "string")
        : [];
    const waitId =
      isRecord(st.message_content) && typeof st.message_content.wait_id === "string"
        ? st.message_content.wait_id
        : null;

    return (
      <div className="op-step-inspector">
        <div className="op-inspector-block" data-testid={`step-message-body-${st.event_id}`}>
          <div className="op-inspector-block-head">
            <span className="op-inspector-block-title">
              Сообщение ({st.message_kind ?? "message"})
              {waitId ? ` · wait: ${waitId}` : ""}
            </span>
            <CopyButton
              text={msgText ?? safeJsonPretty(st.message_content)}
              compact
            />
          </div>
          {msgText !== null ? (
            <pre className="op-pre-text">{msgText}</pre>
          ) : (
            <pre className="op-pre-json">{safeJsonPretty(st.message_content)}</pre>
          )}
          {options.length > 0 && (
            <div className="op-question-options">
              <span className="op-detail-k">Варианты ответа:</span>
              {options.map((opt) => (
                <span key={opt} className="op-tag-pill">
                  {opt}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="op-step-inspector">
      {firstProblemBox}
      {isRecord(st.raw_payload) && Object.keys(st.raw_payload).length > 0 && (
        <div className="op-inspector-block" data-testid={`step-raw-payload-${st.event_id}`}>
          <div className="op-inspector-block-head">
            <span className="op-inspector-block-title">Полезная нагрузка (raw_payload)</span>
            <CopyButton text={safeJsonPretty(st.raw_payload)} compact />
          </div>
          <pre className="op-pre-json">{safeJsonPretty(st.raw_payload)}</pre>
        </div>
      )}
    </div>
  );
}

function renderStepDetails(st: OperatorTraceStep): React.ReactElement {
  const preview = buildStepInlinePreview(st);
  const primaryParts: React.ReactNode[] = [];

  if (st.tool_name) {
    primaryParts.push(
      <span key="tool" className="op-step-detail-main">
        <strong className="op-mono">{preview.headline ?? st.tool_name}</strong>
        {st.tool_class && <span className="op-step-pill op-step-pill-neutral">{st.tool_class}</span>}
      </span>,
    );
  } else if (st.kind === "message" && preview.headline) {
    primaryParts.push(
      <span key="msg" className="op-step-detail-main">
        {preview.headline}
      </span>,
    );
  } else if (st.model_call_id) {
    primaryParts.push(
      <span key="mc" className="op-step-detail-main">
        <span className="op-mono">
          {st.model_call_id}
          {st.attempt_no !== null ? ` #${st.attempt_no}` : ""}
        </span>
        {preview.headline && <span className="op-inline-preview">{preview.headline}</span>}
      </span>,
    );
  } else if (st.add_step) {
    primaryParts.push(
      <span key="add" className="op-step-detail-main">
        add: <span className="op-mono">{st.add_step}</span>
        {preview.headline && <span className="op-inline-preview">· {preview.headline}</span>}
      </span>,
    );
  } else if (preview.headline) {
    primaryParts.push(
      <span key="preview" className="op-step-detail-main">
        {preview.headline}
      </span>,
    );
  }

  const extraFragments: string[] = [];
  if (st.turn_id) {
    extraFragments.push(`ход ${st.turn_id}`);
  }
  if (st.ssh_outcome) {
    extraFragments.push(`ssh=${st.ssh_outcome}`);
  }
  if (st.escalation_kind) {
    extraFragments.push(`эск: ${st.escalation_kind}`);
  }
  if (st.reject_reason) {
    extraFragments.push(`причина: ${st.reject_reason}`);
  }
  if (st.executed === false) {
    extraFragments.push("не выполнено");
  }

  return (
    <div className="op-step-details-cell">
      {primaryParts.length > 0 && <div className="op-step-detail-line">{primaryParts}</div>}
      {preview.alertLine && (
        <div className="op-step-inline-alert" data-testid={`step-inline-alert-${st.event_id}`}>
          {preview.alertLine}
        </div>
      )}
      {extraFragments.length > 0 && (
        <div className="op-step-detail-sub">{extraFragments.join(" · ")}</div>
      )}
      <div className="op-step-detail-meta">
        <span className="op-event-id-tag op-mono" title={st.event_id}>
          {shortenEventId(st.event_id)}
        </span>
        {st.is_fixture && <span className="op-fixture-tag">fixture</span>}
      </div>
    </div>
  );
}

function renderStepOutcome(st: OperatorTraceStep): React.ReactElement {
  const primary = st.outcome ?? st.status ?? st.close_reason;
  const hasHttp = st.http_status !== null;
  const hasErr = st.error_code !== null;

  if (!primary && !hasHttp && !hasErr) {
    return <span className="op-muted-dash">—</span>;
  }

  const resolvedOutcome = primary
    ? resolveStepOutcomeMeta({
        kind: st.kind,
        primaryValue: primary,
        formatValid: st.format_valid,
        httpStatus: st.http_status,
      })
    : null;

  return (
    <div className="op-step-stack">
      {resolvedOutcome && (
        <OutcomeEnumPill
          value={resolvedOutcome.code}
          compact
          toneOverride={resolvedOutcome.tone}
          shortRuOverride={resolvedOutcome.shortRu}
          titleOverride={resolvedOutcome.title}
        />
      )}
      {hasHttp && (
        <span
          className={
            (st.http_status ?? 0) >= 400
              ? "op-step-pill op-step-pill-fail op-mono"
              : "op-step-pill op-step-pill-neutral op-mono"
          }
        >
          HTTP {st.http_status}
        </span>
      )}
      {hasErr && (
        <span className="op-step-pill op-step-pill-fail op-mono">
          {st.error_code}
          {st.error_subcode ? `/${st.error_subcode}` : ""}
        </span>
      )}
    </div>
  );
}

function renderStepFormat(st: OperatorTraceStep): React.ReactElement {
  if (st.format_valid === null && st.fmt_json === null && st.fmt_schema === null) {
    return <span className="op-muted-dash">—</span>;
  }

  return (
    <div className="op-step-stack">
      {st.format_valid !== null && (
        <span
          className={
            st.format_valid
              ? "op-step-pill op-step-pill-ok"
              : "op-step-pill op-step-pill-fail"
          }
          title={`format_valid=${String(st.format_valid)}`}
        >
          {st.format_valid ? "OK" : "FAIL"}
        </span>
      )}
      {st.fmt_json !== null && (
        <span
          className={
            st.fmt_json
              ? "op-step-pill op-step-pill-ok"
              : "op-step-pill op-step-pill-fail"
          }
          title={`fmt_json=${String(st.fmt_json)}`}
        >
          {st.fmt_json ? "JSON✓" : "JSON✗"}
        </span>
      )}
      {st.fmt_schema !== null && (
        <span
          className={
            st.fmt_schema
              ? "op-step-pill op-step-pill-ok"
              : "op-step-pill op-step-pill-fail"
          }
          title={`fmt_schema=${String(st.fmt_schema)}`}
        >
          {st.fmt_schema ? "SCH✓" : "SCH✗"}
        </span>
      )}
    </div>
  );
}

export function OperatorTraceDetailView({
  traceId,
  traceDetail,
  loading,
  error,
  gpuHourlyRateUsd,
  onBack,
  onRefresh,
}: OperatorTraceDetailViewProps): React.ReactElement {
  // Default ON: "Ключевые шаги" hides verbose state.read / state.write / status chatter!
  const [eventMode, setEventMode] = useState<TraceEventMode>("key");
  const [categoryFilter, setCategoryFilter] = useState<TraceCategoryFilter>("all");
  const [roleFilter, setRoleFilter] = useState<string>("all");
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());
  const [digestExpanded, setDigestExpanded] = useState<boolean>(true);
  const digestAutoInitTraceRef = useRef<string | null>(null);

  // Reset filters and expansion state when navigating to another trace
  useEffect(() => {
    setEventMode("key");
    setCategoryFilter("all");
    setRoleFilter("all");
    setExpandedIds(new Set());
    digestAutoInitTraceRef.current = null;
  }, [traceId]);

  const allSteps = useMemo(() => traceDetail?.steps ?? [], [traceDetail]);

  const effectiveDigest = useMemo(
    () => (traceDetail ? deriveEffectiveTaskDigest(traceDetail, gpuHourlyRateUsd) : null),
    [gpuHourlyRateUsd, traceDetail],
  );

  const hasDigestContent = Boolean(
    effectiveDigest &&
      (effectiveDigest.user_prompts.length > 0 ||
        effectiveDigest.questions_asked.length > 0 ||
        effectiveDigest.cards_shown.length > 0 ||
        effectiveDigest.final_reply !== null),
  );

  // Auto-expand Task Digest card whenever loaded trace has prompt/question/card/reply
  useEffect(() => {
    if (traceDetail && digestAutoInitTraceRef.current !== traceDetail.trace_id) {
      digestAutoInitTraceRef.current = traceDetail.trace_id;
      setDigestExpanded(hasDigestContent);
    }
  }, [hasDigestContent, traceDetail]);

  const keyStepsCount = useMemo(
    () => allSteps.filter((st) => isKeyTraceEventKind(st.kind)).length,
    [allSteps],
  );

  const errorStepsCount = useMemo(
    () => allSteps.filter((st) => isErrorOrRejectStep(st)).length,
    [allSteps],
  );

  const fixtureCount = useMemo(
    () => allSteps.filter((st) => st.is_fixture).length,
    [allSteps],
  );

  const distinctRoles = useMemo(() => {
    const counts = new Map<string, number>();
    for (const st of allSteps) {
      if (st.role) {
        counts.set(st.role, (counts.get(st.role) ?? 0) + 1);
      }
    }
    return Array.from(counts.entries()).sort((a, b) => a[0].localeCompare(b[0]));
  }, [allSteps]);

  const displayedSteps = useMemo(() => {
    return allSteps.filter((st) => {
      if (eventMode === "key" && !isKeyTraceEventKind(st.kind)) {
        return false;
      }
      if (!matchesTraceCategory(st, categoryFilter)) {
        return false;
      }
      if (roleFilter !== "all" && st.role !== roleFilter) {
        return false;
      }
      return true;
    });
  }, [allSteps, categoryFilter, eventMode, roleFilter]);

  const visibleExpandableIds = useMemo(
    () => displayedSteps.filter((st) => hasExpandableStepContent(st)).map((st) => st.event_id),
    [displayedSteps],
  );

  const allVisibleExpanded =
    visibleExpandableIds.length > 0 &&
    visibleExpandableIds.every((id) => expandedIds.has(id));

  const toggleRowExpanded = useCallback((eventId: string): void => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(eventId)) {
        next.delete(eventId);
      } else {
        next.add(eventId);
      }
      return next;
    });
  }, []);

  const handleToggleExpandAll = useCallback((): void => {
    if (allVisibleExpanded) {
      setExpandedIds((prev) => {
        const next = new Set(prev);
        for (const id of visibleExpandableIds) {
          next.delete(id);
        }
        return next;
      });
    } else {
      setExpandedIds((prev) => {
        const next = new Set(prev);
        for (const id of visibleExpandableIds) {
          next.add(id);
        }
        return next;
      });
    }
  }, [allVisibleExpanded, visibleExpandableIds]);

  const isFiltered = eventMode !== "key" || categoryFilter !== "all" || roleFilter !== "all";

  const hasValidTracePhoenixUrl = Boolean(
    traceDetail && isSafeExternalHttpUrl(traceDetail.phoenix_url),
  );
  const phxStatusBadge = traceDetail ? phoenixTraceStatusBadge(traceDetail.phoenix_status) : null;
  const phxDegradedText = traceDetail
    ? phoenixDegradedDescription(traceDetail.phoenix_status, traceDetail.phoenix_error_reason)
    : null;
  const showGapsAlert = Boolean(
    traceDetail &&
      (traceDetail.gaps.length > 0 ||
        traceDetail.incomplete_reasons.length > 0 ||
        isDegradedPhoenixStatus(traceDetail.phoenix_status)),
  );

  const effectiveGpuRate = useMemo(() => {
    if (gpuHourlyRateUsd !== null && Number.isFinite(gpuHourlyRateUsd) && gpuHourlyRateUsd > 0) {
      return gpuHourlyRateUsd;
    }
    if (
      effectiveDigest &&
      effectiveDigest.total_gpu_seconds !== null &&
      effectiveDigest.total_gpu_seconds > 0 &&
      effectiveDigest.total_gpu_cost_usd !== null &&
      Number.isFinite(effectiveDigest.total_gpu_cost_usd)
    ) {
      return (effectiveDigest.total_gpu_cost_usd * 3600) / effectiveDigest.total_gpu_seconds;
    }
    return null;
  }, [effectiveDigest, gpuHourlyRateUsd]);

  const hasIssues = Boolean(
    effectiveDigest &&
      (effectiveDigest.errors_count > 0 || effectiveDigest.format_retries_count > 0),
  );

  const displayTraceId = traceDetail?.trace_id ?? traceId;

  return (
    <div className="op-container op-container-trace" data-testid="operator-trace-page">
      {/* Top Navigation & Trace Header */}
      <header className="op-trace-header">
        <div className="op-trace-topbar">
          <div className="op-trace-nav-group">
            <button
              type="button"
              className="sh-btn sh-secondary op-back-btn"
              data-testid="trace-back-btn"
              onClick={onBack}
            >
              ← Назад к сводке
            </button>
            <div className="op-trace-heading">
              <div className="op-trace-breadcrumb">
                <span>Панель оператора</span>
                <span aria-hidden="true">/</span>
                <span>Трейс задачи</span>
              </div>
              <div className="op-title-row">
                <h1 className="op-title">Инспектор трейса</h1>
                <span className="op-pill op-pill-readonly" data-testid="operator-readonly-badge">
                  Только чтение
                </span>
                {traceDetail?.env && (
                  <span
                    className={`op-pill ${
                      traceDetail.env === "eval" ? "op-pill-env-eval" : "op-pill-env-client"
                    }`}
                    data-testid="trace-env-pill"
                  >
                    Среда: {traceDetail.env}
                  </span>
                )}
              </div>
            </div>
          </div>

          <div className="op-trace-actions" data-testid="trace-phoenix-section">
            {traceDetail && hasValidTracePhoenixUrl && traceDetail.phoenix_url && (
              <a
                className="sh-btn sh-primary op-phoenix-btn"
                href={traceDetail.phoenix_url}
                target="_blank"
                rel="noopener noreferrer"
                data-testid="trace-phoenix-link"
              >
                Открыть в Arize Phoenix ↗
              </a>
            )}
            {traceDetail && !hasValidTracePhoenixUrl && phxStatusBadge && (
              <span className={phxStatusBadge.className} data-testid="trace-phoenix-status-badge">
                {phxStatusBadge.label}
              </span>
            )}
            <button
              type="button"
              className="sh-btn sh-secondary"
              data-testid="trace-refresh-btn"
              disabled={loading}
              onClick={onRefresh}
            >
              {loading ? "Обновление..." : "Обновить"}
            </button>
          </div>
        </div>

        <div className="op-trace-id-bar">
          <span className="op-trace-id-label">trace_id</span>
          <code className="op-trace-id-value op-mono" data-testid="trace-detail-id">
            {displayTraceId}
          </code>
          <CopyButton
            text={displayTraceId}
            label="Копировать"
            testId="trace-copy-id-btn"
            compact
          />
          {traceDetail && (
            <span className="op-trace-snapshot-meta">
              Срез: {fmtUtcShort(traceDetail.captured_at_utc)} ·{" "}
              <span className="op-mono">{traceDetail.snapshot_id}</span>
            </span>
          )}
        </div>
      </header>

      {/* Loading & Error states */}
      {loading && !traceDetail && (
        <div className="op-panel">
          <div className="op-empty">Загрузка шагов трейса из SQLite...</div>
        </div>
      )}

      {error && (
        <div className="op-banner op-banner-error" role="alert" data-testid="trace-error-banner">
          <strong>Ошибка загрузки трейса:</strong> {error}
        </div>
      )}

      {traceDetail && effectiveDigest && (
        <>
          {/* KPI Summary Strip (always reflects full trace, invariant under quick filters) */}
          <section
            className="op-trace-kpi-grid"
            aria-label="Сводка трейса"
            data-testid="trace-kpi-grid"
          >
            <article className="op-trace-kpi-card">
              <span className="op-detail-k">Путь</span>
              <div className="op-trace-kpi-pill-wrap">
                {traceDetail.path ? (
                  <PathEnumPill value={traceDetail.path} />
                ) : (
                  <span className="op-trace-kpi-value">н/д</span>
                )}
              </div>
              <span className="op-trace-kpi-sub">
                {traceDetail.scope_kind ? `область: ${traceDetail.scope_kind}` : "—"}
              </span>
            </article>

            <article className="op-trace-kpi-card">
              <span className="op-detail-k">Исход</span>
              <div className="op-trace-kpi-pill-wrap">
                <OutcomeEnumPill
                  value={traceDetail.outcome ?? traceDetail.close_reason ?? "in_progress"}
                />
              </div>
              <span className="op-trace-kpi-sub">
                {traceDetail.close_reason && traceDetail.close_reason !== traceDetail.outcome
                  ? `закрытие: ${traceDetail.close_reason}`
                  : traceDetail.complete
                    ? "завершён"
                    : "не завершён"}
              </span>
            </article>

            <article className="op-trace-kpi-card">
              <span className="op-detail-k">e2e / Ожидание</span>
              <span className="op-trace-kpi-value">
                {fmtSecondsFromMs(traceDetail.duration_ms)}
              </span>
              <span className="op-trace-kpi-sub">
                ожид.: {fmtSecondsFromMs(traceDetail.wait_ms)}
                {traceDetail.wait_reason ? ` (${traceDetail.wait_reason})` : ""}
              </span>
            </article>

            <article className="op-trace-kpi-card">
              <span className="op-detail-k">Ходы</span>
              <span className="op-trace-kpi-value" data-testid="trace-steps-count">
                {traceDetail.steps_count}
              </span>
              <span className="op-trace-kpi-sub" data-testid="trace-total-events-count">
                событий в журнале: {allSteps.length}
              </span>
            </article>

            <article className="op-trace-kpi-card" data-testid="trace-agents-card">
              <span className="op-detail-k">Агенты</span>
              <div className="op-agents-flow" data-testid="trace-agents-flow">
                {effectiveDigest.agents_invoked.length > 0 ? (
                  effectiveDigest.agents_invoked.map((agent, idx) => (
                    <React.Fragment key={agent}>
                      {idx > 0 && (
                        <span className="op-agents-arrow" aria-hidden="true">
                          →
                        </span>
                      )}
                      <span className="op-role-pill">{agent}</span>
                    </React.Fragment>
                  ))
                ) : (
                  <span className="op-muted-dash">—</span>
                )}
              </div>
              <span className="op-trace-kpi-sub">
                режим: <span className="op-mono">{traceDetail.trace_mode ?? "н/д"}</span>
              </span>
            </article>

            <article className="op-trace-kpi-card" data-testid="trace-kpi-errors">
              <div className="op-card-head">
                <span className="op-detail-k">Модель / Ручки / Ошибки</span>
                <span className={hasIssues ? "op-badge-fail" : "op-badge-ok"}>
                  {hasIssues ? "Есть сбои" : "Чисто"}
                </span>
              </div>
              <span className="op-trace-kpi-value">
                {effectiveDigest.model_calls_count} LLM · {effectiveDigest.tools_invoked_count} ручек
              </span>
              <span className="op-trace-kpi-sub">
                ретраи: {effectiveDigest.format_retries_count} · ошибки: {effectiveDigest.errors_count}
              </span>
            </article>

            <article className="op-trace-kpi-card" data-testid="trace-kpi-gpu">
              <span className="op-detail-k">GPU (с / $)</span>
              <span className="op-trace-kpi-value">
                {effectiveDigest.total_gpu_seconds !== null
                  ? `${fmtNum(effectiveDigest.total_gpu_seconds, 2)} с`
                  : "н/д"}
              </span>
              <span className="op-trace-kpi-sub">
                {effectiveDigest.total_gpu_cost_usd !== null
                  ? fmtUsd(effectiveDigest.total_gpu_cost_usd)
                  : "стоимость: н/д"}
              </span>
            </article>

            <article className="op-trace-kpi-card">
              <div className="op-card-head">
                <span className="op-detail-k">Полнота / Запрос</span>
                <span className={traceDetail.incomplete ? "op-badge-fail" : "op-badge-ok"}>
                  {traceDetail.incomplete ? "Неполный" : "Полный"}
                </span>
              </div>
              <span
                className="op-trace-kpi-mono-pair op-mono"
                title={traceDetail.request_id ?? undefined}
              >
                req: {traceDetail.request_id ?? "н/д"}
              </span>
              <span
                className="op-trace-kpi-sub op-mono"
                title={traceDetail.session_id ?? undefined}
              >
                sess: {traceDetail.session_id ?? "н/д"} · пробелов: {traceDetail.gaps.length}
              </span>
            </article>
          </section>

          {/* Collapsible Task Digest Summary Card: «Суть задачи: Вход → Ответ / Карточка» */}
          <section
            className="op-panel op-digest-card"
            aria-label="Суть задачи"
            data-testid="trace-task-digest-card"
          >
            <div className="op-digest-header">
              <button
                type="button"
                className="op-digest-toggle-btn"
                aria-expanded={digestExpanded}
                data-testid="trace-task-digest-toggle"
                onClick={() => setDigestExpanded((prev) => !prev)}
              >
                <span className="op-chevron" aria-hidden="true">
                  {digestExpanded ? "▾" : "▸"}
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
                {digestExpanded ? "Нажмите, чтобы свернуть" : "Нажмите, чтобы развернуть"}
              </span>
            </div>

            {digestExpanded && (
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
                          <CopyButton
                            text={effectiveDigest.user_prompts.join("\n\n")}
                            compact
                          />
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
                        {(() => {
                          const totalCards = effectiveDigest.cards_shown.length;
                          if (totalCards === 1) {
                            const singleCard = effectiveDigest.cards_shown[0];
                            return singleCard ? (
                              <div className="op-digest-cards-list">
                                <ServerCardPreview
                                  cardRaw={singleCard}
                                  testId="digest-server-card-0"
                                />
                              </div>
                            ) : null;
                          }

                          const latestIdx = totalCards - 1;
                          const latestCard = effectiveDigest.cards_shown[latestIdx];
                          if (!latestCard) {
                            return null;
                          }
                          const latestFields = extractCardFields(latestCard);
                          const latestRevNum = latestFields.revision ?? totalCards;
                          const earlierCards = effectiveDigest.cards_shown.slice(0, -1);

                          return (
                            <div className="op-digest-cards-list">
                              <div data-testid="digest-latest-card">
                                <ServerCardPreview
                                  cardRaw={latestCard}
                                  testId={`digest-server-card-${latestIdx}`}
                                  latestRevisionLabel={`Актуальная ревизия (#${latestRevNum})`}
                                />
                              </div>
                              <div
                                className="op-card-history-list"
                                data-testid="digest-earlier-cards"
                              >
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
                                        <ServerCardPreview
                                          cardRaw={prevCard}
                                          testId={`digest-server-card-${idx}`}
                                        />
                                      </div>
                                    </details>
                                  );
                                })}
                              </div>
                            </div>
                          );
                        })()}
                      </div>
                    )}

                    {effectiveDigest.final_reply !== null && (
                      <div className="op-digest-section" data-testid="digest-final-reply">
                        <div className="op-digest-section-head">
                          <span className="op-detail-k">Итоговый ответ</span>
                          <CopyButton text={effectiveDigest.final_reply} compact />
                        </div>
                        <pre className="op-pre-text op-digest-reply">
                          {effectiveDigest.final_reply}
                        </pre>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </section>

          {/* Explicit Data Gaps & Degraded Phoenix Alert Box */}
          {showGapsAlert && (
            <section
              className="op-banner op-banner-gaps"
              role="status"
              data-testid="trace-gaps-alert"
            >
              <strong>
                Диагностические предупреждения и пробелы данных
                {traceDetail.gaps.length > 0 ? ` (${traceDetail.gaps.length})` : ""}:
              </strong>
              <ul className="op-gaps-list">
                {phxDegradedText && (
                  <li data-testid="trace-phoenix-degraded-notice">
                    <span className="op-mono">phoenix_{traceDetail.phoenix_status}</span>:{" "}
                    {phxDegradedText}
                  </li>
                )}
                {traceDetail.gaps.map((g, i) => (
                  <li key={`${g.code}-${g.event_id ?? g.model_call_id ?? i}`}>
                    <span className="op-mono">{g.code}</span>: {g.reason}
                    {g.count > 1 ? ` (×${g.count})` : ""}
                  </li>
                ))}
                {traceDetail.incomplete_reasons.length > 0 && (
                  <li>
                    <span className="op-mono">incomplete_reasons</span>:{" "}
                    {traceDetail.incomplete_reasons.join(", ")}
                  </li>
                )}
              </ul>
            </section>
          )}

          {/* Full-Width Step Chronology Panel (Legend -> Tester Filter Toolbar -> 12-Col Expandable Table) */}
          <section className="op-panel op-steps-panel" aria-label="Хронология шагов трейса">
            <div className="op-panel-head">
              <div>
                <h2 className="op-panel-title">
                  Хронология шагов ({displayedSteps.length} из {allSteps.length})
                </h2>
                <span className="op-panel-note">
                  Нажмите на любую строку, чтобы раскрыть thinking / промпт / аргументы / результат · Esc возвращает к сводке
                </span>
              </div>
              {fixtureCount > 0 && (
                <span className="op-fixture-tag">
                  fixture событий: {fixtureCount}
                </span>
              )}
            </div>

            {/* Visible Structured 3-Column Enum Legend ABOVE the Chronology Table */}
            <TraceEnumLegend />

            {/* Actionable Tester Filter Toolbar directly above Chronology Table */}
            <div
              className="op-trace-quickbar"
              role="toolbar"
              aria-label="Фильтры хронологии шагов"
              data-testid="trace-quick-filter-bar"
            >
              <div className="op-trace-quickbar-left">
                <div className="op-segmented" data-testid="trace-event-mode-toggle">
                  <button
                    type="button"
                    className={`op-seg-btn${eventMode === "key" ? " is-active" : ""}`}
                    aria-pressed={eventMode === "key"}
                    data-testid="trace-filter-key"
                    onClick={() => setEventMode("key")}
                  >
                    Ключевые шаги ({keyStepsCount})
                  </button>
                  <button
                    type="button"
                    className={`op-seg-btn${eventMode === "all" ? " is-active" : ""}`}
                    aria-pressed={eventMode === "all"}
                    data-testid="trace-filter-all"
                    onClick={() => setEventMode("all")}
                  >
                    Все события ({allSteps.length})
                  </button>
                </div>

                <div className="op-category-chips" data-testid="trace-category-chips">
                  {(
                    [
                      ["all", "Все"],
                      ["model", "Модель (LLM)"],
                      ["tools", "Ручки и SSH"],
                      ["messages", "Сообщения"],
                      ["errors", `Ошибки и отказы (${errorStepsCount})`],
                    ] as const
                  ).map(([catKey, label]) => (
                    <button
                      key={catKey}
                      type="button"
                      className={`op-cat-chip${categoryFilter === catKey ? " is-active" : ""}${
                        catKey === "errors" && errorStepsCount > 0 ? " is-errors" : ""
                      }`}
                      aria-pressed={categoryFilter === catKey}
                      data-testid={`trace-cat-${catKey}`}
                      onClick={() => setCategoryFilter(catKey)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="op-trace-quickbar-right">
                <label className="op-quick-role-label">
                  <span>Роль:</span>
                  <select
                    className="op-select op-select-compact"
                    aria-label="Фильтр по роли"
                    data-testid="trace-role-filter"
                    value={roleFilter}
                    onChange={(e) => setRoleFilter(e.target.value)}
                  >
                    <option value="all">Все роли</option>
                    {distinctRoles.map(([role, count]) => (
                      <option key={role} value={role}>
                        {role} ({count})
                      </option>
                    ))}
                  </select>
                </label>

                <button
                  type="button"
                  className="op-preset-btn"
                  data-testid="trace-expand-all-btn"
                  disabled={visibleExpandableIds.length === 0}
                  onClick={handleToggleExpandAll}
                >
                  {allVisibleExpanded ? "Свернуть все" : "Развернуть все детали"}
                </button>

                {isFiltered && (
                  <button
                    type="button"
                    className="op-preset-btn"
                    data-testid="trace-filter-reset"
                    onClick={() => {
                      setEventMode("key");
                      setCategoryFilter("all");
                      setRoleFilter("all");
                    }}
                  >
                    Сбросить
                  </button>
                )}
              </div>
            </div>

            {allSteps.length === 0 ? (
              <div className="op-empty">Для этого трейса не найдено событий в SQLite.</div>
            ) : displayedSteps.length === 0 ? (
              <div className="op-empty" data-testid="trace-steps-filtered-empty">
                Нет событий, подходящих под выбранный фильтр (
                {eventMode === "key" ? "Ключевые шаги" : "Все события"}
                {categoryFilter !== "all" ? `, категория: ${categoryFilter}` : ""}
                {roleFilter !== "all" ? `, роль: ${roleFilter}` : ""}).
              </div>
            ) : (
              <div className="op-steps-table-wrap">
                <table className="op-steps-table" data-testid="trace-steps-table">
                  <colgroup>
                    <col className="op-col-seq" />
                    <col className="op-col-time" />
                    <col className="op-col-role" />
                    <col className="op-col-kind" />
                    <col className="op-col-details" />
                    <col className="op-col-outcome" />
                    <col className="op-col-dur" />
                    <col className="op-col-ttft" />
                    <col className="op-col-tokens" />
                    <col className="op-col-gpu" />
                    <col className="op-col-format" />
                    <col className="op-col-phoenix" />
                  </colgroup>
                  <thead>
                    <tr className="op-thead-groups">
                      <th colSpan={2} className="op-group-head op-group-end">
                        Хронология
                      </th>
                      <th colSpan={3} className="op-group-head op-group-end">
                        Шаг
                      </th>
                      <th colSpan={1} className="op-group-head op-group-end">
                        Результат
                      </th>
                      <th colSpan={5} className="op-group-head op-group-end">
                        Метрики
                      </th>
                      <th colSpan={1} className="op-group-head">
                        Трасса
                      </th>
                    </tr>
                    <tr className="op-thead-cols">
                      <th>#</th>
                      <th className="op-group-end">Время</th>
                      <th>Роль</th>
                      <th>Событие</th>
                      <th className="op-group-end">Действие / Аргументы / Кратко</th>
                      <th className="op-group-end">Исход</th>
                      <th>Длит.</th>
                      <th>TTFT</th>
                      <th>Токены</th>
                      <th>GPU</th>
                      <th className="op-group-end">Формат</th>
                      <th>Phoenix</th>
                    </tr>
                  </thead>
                  <tbody>
                    {displayedSteps.map((st) => {
                      const stepCostUsd =
                        st.gpu_seconds !== null &&
                        effectiveGpuRate !== null &&
                        Number.isFinite(effectiveGpuRate) &&
                        effectiveGpuRate > 0
                          ? (st.gpu_seconds / 3600) * effectiveGpuRate
                          : null;
                      const hasValidSpanUrl = isSafeExternalHttpUrl(st.phoenix_span_url);
                      const family = classifyEventFamily(st.kind, st.outcome, st.error_code);
                      const expandable = hasExpandableStepContent(st);
                      const isExpanded = expandable && expandedIds.has(st.event_id);

                      return (
                        <React.Fragment key={st.event_id}>
                          <tr
                            className={`op-step-row op-row-family-${family}${
                              expandable ? " is-expandable" : ""
                            }${isExpanded ? " is-expanded" : ""}`}
                            data-event-family={family}
                            data-testid={`trace-step-row-${st.event_id}`}
                            onClick={expandable ? () => toggleRowExpanded(st.event_id) : undefined}
                          >
                            <td className="op-mono op-cell-num op-cell-seq">
                              <div className="op-seq-inner">
                                {expandable ? (
                                  <button
                                    type="button"
                                    className="op-row-expand-btn"
                                    aria-expanded={isExpanded}
                                    aria-label={isExpanded ? "Свернуть детали шага" : "Развернуть детали шага"}
                                    data-testid={`step-toggle-${st.event_id}`}
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      toggleRowExpanded(st.event_id);
                                    }}
                                  >
                                    {isExpanded ? "▾" : "▸"}
                                  </button>
                                ) : (
                                  <span className="op-row-expand-spacer" aria-hidden="true" />
                                )}
                                <span>{st.seq}</span>
                              </div>
                            </td>
                            <td
                              className="op-mono op-cell-time op-group-end"
                              title={st.observed_at_utc ?? undefined}
                            >
                              {fmtUtcTimeMs(st.observed_at_utc)}
                            </td>
                            <td>
                              {st.role ? (
                                <span className="op-role-pill">{st.role}</span>
                              ) : (
                                <span className="op-muted-dash">—</span>
                              )}
                            </td>
                            <td className="op-mono op-cell-kind">{st.kind}</td>
                            <td className="op-group-end">{renderStepDetails(st)}</td>
                            <td className="op-group-end">{renderStepOutcome(st)}</td>
                            <td
                              className="op-mono op-cell-num"
                              title={
                                st.duration_ms !== null
                                  ? `${st.duration_ms} мс`
                                  : st.duration_reason ?? undefined
                              }
                            >
                              {fmtMsCompact(st.duration_ms)}
                            </td>
                            <td
                              className="op-mono op-cell-num"
                              title={st.ttft_missing_reason ?? undefined}
                            >
                              {st.ttft_ms !== null ? (
                                fmtMsCompact(st.ttft_ms)
                              ) : (
                                <span className="op-muted-dash">н/д</span>
                              )}
                            </td>
                            <td
                              className="op-mono op-cell-num"
                              title={
                                st.prompt_eval_count !== null || st.eval_count !== null
                                  ? `prompt: ${st.prompt_eval_count ?? "н/д"}, completion: ${st.eval_count ?? "н/д"}`
                                  : undefined
                              }
                            >
                              {st.prompt_eval_count !== null || st.eval_count !== null ? (
                                `${st.prompt_eval_count ?? "?"}/${st.eval_count ?? "?"}`
                              ) : (
                                <span className="op-muted-dash">—</span>
                              )}
                            </td>
                            <td
                              className="op-mono op-cell-num"
                              title={
                                st.gpu_seconds !== null
                                  ? `gpu_complete=${String(st.gpu_complete ?? "unknown")}`
                                  : undefined
                              }
                            >
                              {st.gpu_seconds !== null ? (
                                <div className="op-gpu-cell">
                                  <span>{fmtNum(st.gpu_seconds, 2)} с</span>
                                  {stepCostUsd !== null && (
                                    <span className="op-gpu-cost">
                                      {st.gpu_complete === false ? "≥" : ""}
                                      {fmtUsd(stepCostUsd)}
                                    </span>
                                  )}
                                </div>
                              ) : (
                                <span className="op-muted-dash">—</span>
                              )}
                            </td>
                            <td className="op-group-end">{renderStepFormat(st)}</td>
                            <td className="op-cell-phoenix">
                              {hasValidSpanUrl && st.phoenix_span_url ? (
                                <a
                                  className="op-span-link"
                                  href={st.phoenix_span_url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  data-testid={`step-phoenix-link-${st.event_id}`}
                                  onClick={(e) => e.stopPropagation()}
                                >
                                  Спан ↗
                                </a>
                              ) : (
                                <span className="op-muted-dash">—</span>
                              )}
                            </td>
                          </tr>

                          {isExpanded && (
                            <tr
                              className="op-step-detail-row"
                              data-testid={`trace-step-detail-${st.event_id}`}
                            >
                              <td colSpan={12} className="op-step-detail-cell">
                                <StepRowInspector st={st} />
                              </td>
                            </tr>
                          )}
                        </React.Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
