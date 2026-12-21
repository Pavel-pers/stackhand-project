import React from "react";

import { OutcomeEnumPill } from "../EnumBadges";
import { resolveStepOutcomeMeta } from "../enums";
import { shortenEventId } from "../formatters";
import { buildStepInlinePreview } from "../traceHelpers";
import type { OperatorTraceStep } from "../types";

export function renderStepDetails(st: OperatorTraceStep): React.ReactElement {
  const preview = buildStepInlinePreview(st);
  const primaryParts: React.ReactNode[] = [];

  if (st.tool_name) {
    primaryParts.push(
      <span key="tool" className="op-step-detail-main">
        <strong className="op-mono">{preview.headline ?? st.tool_name}</strong>
        {st.tool_class && (
          <span className="op-step-pill op-step-pill-neutral">{st.tool_class}</span>
        )}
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

export function renderStepOutcome(st: OperatorTraceStep): React.ReactElement {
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

export function renderStepFormat(st: OperatorTraceStep): React.ReactElement {
  if (st.format_valid === null && st.fmt_json === null && st.fmt_schema === null) {
    return <span className="op-muted-dash">—</span>;
  }

  return (
    <div className="op-step-stack">
      {st.format_valid !== null && (
        <span
          className={
            st.format_valid ? "op-step-pill op-step-pill-ok" : "op-step-pill op-step-pill-fail"
          }
          title={`format_valid=${String(st.format_valid)}`}
        >
          {st.format_valid ? "OK" : "FAIL"}
        </span>
      )}
      {st.fmt_json !== null && (
        <span
          className={
            st.fmt_json ? "op-step-pill op-step-pill-ok" : "op-step-pill op-step-pill-fail"
          }
          title={`fmt_json=${String(st.fmt_json)}`}
        >
          {st.fmt_json ? "JSON✓" : "JSON✗"}
        </span>
      )}
      {st.fmt_schema !== null && (
        <span
          className={
            st.fmt_schema ? "op-step-pill op-step-pill-ok" : "op-step-pill op-step-pill-fail"
          }
          title={`fmt_schema=${String(st.fmt_schema)}`}
        >
          {st.fmt_schema ? "SCH✓" : "SCH✗"}
        </span>
      )}
    </div>
  );
}
