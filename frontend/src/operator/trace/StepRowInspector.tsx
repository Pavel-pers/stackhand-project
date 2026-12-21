import React from "react";

import {
  extractMessageText,
  formatFirstProblemLine,
  isRecord,
  safeJsonPretty,
} from "../traceHelpers";
import type { OperatorTraceStep } from "../types";
import { CopyButton } from "./CopyButton";
import { ModelInputMessagesInspector } from "./ModelInputMessagesInspector";
import { ServerCardPreview } from "./ServerCardPreview";

export interface StepRowInspectorProps {
  st: OperatorTraceStep;
}

export function StepRowInspector({ st }: StepRowInspectorProps): React.ReactElement {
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
          <div
            className="op-inspector-block op-inspector-thinking"
            data-testid={`step-thinking-${st.event_id}`}
          >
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
              <span className="op-inspector-block-title">
                Вызов инструмента / Вывод модели (output)
              </span>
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
        {k === "tool.rejected" &&
          isRecord(st.raw_payload) &&
          Object.keys(st.raw_payload).length > 0 && (
            <div className="op-inspector-block" data-testid={`step-raw-payload-${st.event_id}`}>
              <div className="op-inspector-block-head">
                <span className="op-inspector-block-title">
                  Подробности отклонения (raw_payload)
                </span>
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
              <CopyButton
                text={safeJsonPretty(st.message_content)}
                label="Копировать JSON"
                compact
              />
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
            <CopyButton text={msgText ?? safeJsonPretty(st.message_content)} compact />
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
