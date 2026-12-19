import type {
  OperatorTaskDigest,
  OperatorTraceDetailResponse,
  OperatorTraceStep,
} from "./types";

export type TraceCategoryFilter = "all" | "model" | "tools" | "messages" | "errors";

export interface StructuredServerCard {
  serverName: string;
  shortDesc: string | null;
  tags: string[];
  tagsShortDesc: Array<[string, string]>;
  consentText: string | null;
  revision: number | null;
  waitId: string | null;
}

export interface StepInlinePreview {
  headline: string | null;
  alertLine: string | null;
}

export function isRecord(val: unknown): val is Record<string, unknown> {
  return typeof val === "object" && val !== null && !Array.isArray(val);
}

export function safeJsonPretty(val: unknown): string {
  try {
    return JSON.stringify(val, null, 2) ?? String(val);
  } catch {
    return String(val);
  }
}

export function truncateInline(raw: string, maxLen = 100): string {
  const singleLine = raw.replace(/\s+/g, " ").trim();
  if (singleLine.length <= maxLen) {
    return singleLine;
  }
  return `${singleLine.slice(0, Math.max(1, maxLen - 1)).trimEnd()}…`;
}

export function safeJsonCompact(val: unknown, maxLen = 84): string {
  try {
    const raw = JSON.stringify(val);
    if (raw === undefined) {
      return "";
    }
    return truncateInline(raw, maxLen);
  } catch {
    return truncateInline(String(val), maxLen);
  }
}

export function isErrorOrRejectStep(st: OperatorTraceStep): boolean {
  const k = st.kind.trim().toLowerCase();
  if (k === "tool.rejected") {
    return true;
  }
  if (k === "turn.finished" && st.outcome === "retry") {
    return true;
  }
  if (k === "tool.finished" && (st.outcome === "error" || st.error_code !== null)) {
    return true;
  }
  if (
    k.startsWith("model.") &&
    ((st.status !== null && st.status !== "ok") ||
      st.format_valid === false ||
      st.outcome === "retry" ||
      st.outcome === "rejected")
  ) {
    return true;
  }
  if (
    k === "ssh.attempt" &&
    ((st.ssh_outcome !== null && st.ssh_outcome !== "ok") ||
      (st.outcome !== null && st.outcome !== "ok"))
  ) {
    return true;
  }
  if (k === "system.error") {
    return true;
  }
  if (
    k === "add.step" &&
    st.outcome !== null &&
    (st.outcome.startsWith("failed") ||
      st.outcome === "error" ||
      st.outcome === "deny" ||
      st.outcome === "denied")
  ) {
    return true;
  }
  return false;
}

export function matchesTraceCategory(
  st: OperatorTraceStep,
  category: TraceCategoryFilter,
): boolean {
  const k = st.kind.trim().toLowerCase();
  switch (category) {
    case "all":
      return true;
    case "model":
      return k.startsWith("model.");
    case "tools":
      return k.startsWith("tool.") || k === "ssh.attempt" || k.startsWith("ssh.");
    case "messages":
      return k === "message" || k === "feedback";
    case "errors":
      return isErrorOrRejectStep(st);
  }
}

export function hasExpandableStepContent(st: OperatorTraceStep): boolean {
  if (typeof st.thinking === "string" && st.thinking.length > 0) {
    return true;
  }
  if (st.model_output !== null && st.model_output !== undefined) {
    return true;
  }
  if (Array.isArray(st.model_input_messages) && st.model_input_messages.length > 0) {
    return true;
  }
  if (st.tool_args !== null && st.tool_args !== undefined) {
    return true;
  }
  if (st.tool_result !== null && st.tool_result !== undefined) {
    return true;
  }
  if (typeof st.tool_wire_str === "string" && st.tool_wire_str.length > 0) {
    return true;
  }
  if (st.tool_error !== null && st.tool_error !== undefined) {
    return true;
  }
  if (st.first_problem !== null && st.first_problem !== undefined) {
    return true;
  }
  if (st.message_content !== null && st.message_content !== undefined) {
    return true;
  }
  if (isRecord(st.raw_payload) && Object.keys(st.raw_payload).length > 0) {
    return true;
  }
  return false;
}

export function formatFirstProblemLine(
  fp: Record<string, unknown> | string | null | undefined,
): string | null {
  if (fp === null || fp === undefined) {
    return null;
  }
  if (typeof fp === "string") {
    const t = fp.trim();
    return t.length > 0 ? t : null;
  }
  if (!isRecord(fp)) {
    return null;
  }
  const kind = typeof fp.kind === "string" ? fp.kind.trim() : "";
  const path = typeof fp.path === "string" && fp.path.trim().length > 0 ? fp.path.trim() : "";
  const msg =
    typeof fp.message === "string"
      ? fp.message.trim()
      : typeof fp.cause === "string"
        ? fp.cause.trim()
        : typeof fp.reason === "string"
          ? fp.reason.trim()
          : "";
  const head = kind ? (path ? `${kind} (${path})` : kind) : path;
  if (head && msg) {
    return `${head}: ${msg}`;
  }
  if (head) {
    return head;
  }
  if (msg) {
    return msg;
  }
  return safeJsonCompact(fp, 120);
}

export function extractCardFields(raw: Record<string, unknown>): StructuredServerCard {
  const serverName =
    typeof raw.server_name === "string" && raw.server_name.trim().length > 0
      ? raw.server_name.trim()
      : "Без имени";
  const shortDesc =
    typeof raw.short_desc === "string" && raw.short_desc.trim().length > 0
      ? raw.short_desc.trim()
      : null;
  const tags = Array.isArray(raw.tags)
    ? raw.tags.filter((t): t is string => typeof t === "string" && t.trim().length > 0)
    : [];
  const tagsShortDesc: Array<[string, string]> = [];
  if (isRecord(raw.tags_short_desc)) {
    for (const [k, v] of Object.entries(raw.tags_short_desc)) {
      if (typeof v === "string" && v.trim().length > 0) {
        tagsShortDesc.push([k, v.trim()]);
      }
    }
  }
  const consentText =
    typeof raw.consent_text === "string" && raw.consent_text.trim().length > 0
      ? raw.consent_text.trim()
      : null;
  const revision = typeof raw.revision === "number" ? raw.revision : null;
  const waitId = typeof raw.wait_id === "string" && raw.wait_id.trim() ? raw.wait_id.trim() : null;

  return {
    serverName,
    shortDesc,
    tags,
    tagsShortDesc,
    consentText,
    revision,
    waitId,
  };
}

export function extractMessageText(
  content: Record<string, unknown> | string | null | undefined,
): string | null {
  if (typeof content === "string") {
    return content;
  }
  if (isRecord(content) && typeof content.text === "string") {
    return content.text;
  }
  return null;
}

function summarizeModelToolCalls(output: Record<string, unknown>): string | null {
  const rawCalls = Array.isArray(output.ollama_tool_calls) && output.ollama_tool_calls.length > 0
    ? output.ollama_tool_calls
    : Array.isArray(output.tool_calls) && output.tool_calls.length > 0
      ? output.tool_calls
      : null;

  if (!rawCalls || rawCalls.length === 0) {
    return null;
  }

  const summaries: string[] = [];
  for (const item of rawCalls.slice(0, 3)) {
    if (!isRecord(item)) {
      continue;
    }
    const fn = isRecord(item.function) ? item.function : item;
    const name = typeof fn.name === "string" ? fn.name : "?";
    const args = fn.arguments !== undefined ? fn.arguments : fn.args;
    const argsStr = args !== undefined ? safeJsonCompact(args, 52) : "{}";
    summaries.push(`${name}(${argsStr})`);
  }
  if (summaries.length === 0) {
    return null;
  }
  const extra = rawCalls.length > 3 ? ` +${rawCalls.length - 3}` : "";
  return `→ ${summaries.join(", ")}${extra}`;
}

export function buildStepInlinePreview(st: OperatorTraceStep): StepInlinePreview {
  const k = st.kind.trim().toLowerCase();
  const fpLine = formatFirstProblemLine(st.first_problem);

  if (k === "tool.started" || k === "tool.finished" || k === "tool.rejected") {
    const argsStr =
      st.tool_args !== null && st.tool_args !== undefined ? safeJsonCompact(st.tool_args, 72) : "";
    const headline = st.tool_name
      ? argsStr
        ? `${st.tool_name}(${argsStr})`
        : st.tool_name
      : null;

    let alertLine: string | null = fpLine ? truncateInline(fpLine, 96) : null;
    if (!alertLine && isRecord(st.tool_error)) {
      const errText =
        typeof st.tool_error.comment === "string"
          ? st.tool_error.comment
          : typeof st.tool_error.message === "string"
            ? st.tool_error.message
            : null;
      if (errText) {
        alertLine = truncateInline(errText, 96);
      }
    }
    return { headline, alertLine };
  }

  if (k === "model.finished" || k === "model.attempt.finished") {
    let headline: string | null = null;
    if (isRecord(st.model_output)) {
      headline = summarizeModelToolCalls(st.model_output);
      if (!headline && typeof st.model_output.content === "string" && st.model_output.content.trim()) {
        headline = truncateInline(st.model_output.content, 88);
      }
    }
    if (!headline && typeof st.thinking === "string" && st.thinking.trim()) {
      const firstLine =
        st.thinking
          .split(/\r?\n/)
          .map((l) => l.trim())
          .find((l) => l.length > 0) ?? st.thinking;
      headline = `💭 ${truncateInline(firstLine, 84)}`;
    }
    if (!headline && isRecord(st.raw_payload) && typeof st.raw_payload.error_detail === "string") {
      return {
        headline: null,
        alertLine: truncateInline(st.raw_payload.error_detail, 96),
      };
    }
    return {
      headline,
      alertLine: fpLine ? truncateInline(fpLine, 96) : null,
    };
  }

  if (k === "model.started" || k === "model.attempt.started") {
    const msgs = st.model_input_messages;
    if (Array.isArray(msgs) && msgs.length > 0) {
      const lastNonSys = [...msgs]
        .reverse()
        .find((m) => String(m.role ?? m.type ?? "").toLowerCase() !== "system");
      const lastPreview =
        lastNonSys && typeof lastNonSys.content === "string" && lastNonSys.content.trim()
          ? ` · ${String(lastNonSys.role ?? "msg")}: ${truncateInline(lastNonSys.content, 54)}`
          : "";
      return {
        headline: `сообщений: ${msgs.length}${lastPreview}`,
        alertLine: null,
      };
    }
    return { headline: null, alertLine: null };
  }

  if (k === "message") {
    if (st.message_kind === "card" && isRecord(st.message_content)) {
      const card = extractCardFields(st.message_content);
      const revSuffix = card.revision !== null ? ` #${card.revision}` : "";
      const descSuffix = card.shortDesc ? ` — ${truncateInline(card.shortDesc, 48)}` : "";
      return {
        headline: `[card${revSuffix}] ${card.serverName}${descSuffix}`,
        alertLine: null,
      };
    }
    const text = extractMessageText(st.message_content);
    if (st.message_kind === "question") {
      return {
        headline: `[вопрос] ${text ? truncateInline(text, 80) : ""}`.trim(),
        alertLine: null,
      };
    }
    const prefix = st.message_kind ? `[${st.message_kind}]` : "[message]";
    return {
      headline: text ? `${prefix} ${truncateInline(text, 80)}` : prefix,
      alertLine: null,
    };
  }

  if (k === "add.step" && isRecord(st.raw_payload)) {
    const parts: string[] = [];
    if (typeof st.raw_payload.server_name === "string" && st.raw_payload.server_name.trim()) {
      parts.push(st.raw_payload.server_name.trim());
    }
    if (typeof st.raw_payload.reason === "string" && st.raw_payload.reason.trim()) {
      parts.push(st.raw_payload.reason.trim());
    }
    if (typeof st.raw_payload.detail === "string" && st.raw_payload.detail.trim()) {
      parts.push(truncateInline(st.raw_payload.detail, 64));
    }
    return {
      headline: parts.length > 0 ? parts.join(" · ") : null,
      alertLine: null,
    };
  }

  if (k === "turn.finished") {
    const parts: string[] = [];
    if (isRecord(st.raw_payload)) {
      if (typeof st.raw_payload.action_name === "string" && st.raw_payload.action_name.trim()) {
        parts.push(st.raw_payload.action_name.trim());
      }
      if (typeof st.raw_payload.next_node === "string" && st.raw_payload.next_node.trim()) {
        parts.push(`→ ${st.raw_payload.next_node.trim()}`);
      }
      if (
        typeof st.raw_payload.transition_reason === "string" &&
        st.raw_payload.transition_reason.trim()
      ) {
        parts.push(truncateInline(st.raw_payload.transition_reason, 48));
      }
    }
    return {
      headline: parts.length > 0 ? parts.join(" · ") : null,
      alertLine: fpLine ? truncateInline(fpLine, 96) : null,
    };
  }

  if (k === "agent.started" && isRecord(st.raw_payload)) {
    const srv = typeof st.raw_payload.server_id === "string" ? st.raw_payload.server_id : "";
    const task = typeof st.raw_payload.task === "string" ? truncateInline(st.raw_payload.task, 68) : "";
    return {
      headline: [srv, task].filter(Boolean).join(": ") || null,
      alertLine: null,
    };
  }

  if (k === "agent.finished" && isRecord(st.raw_payload)) {
    const res = isRecord(st.raw_payload.result) ? st.raw_payload.result : null;
    const txt = res && typeof res.text === "string" ? truncateInline(res.text, 80) : null;
    return { headline: txt, alertLine: null };
  }

  if (k === "ssh.attempt" && isRecord(st.raw_payload)) {
    const host =
      typeof st.raw_payload.host === "string"
        ? st.raw_payload.host
        : typeof st.raw_payload.ip === "string"
          ? st.raw_payload.ip
          : "";
    const err =
      typeof st.raw_payload.error_detail === "string"
        ? truncateInline(st.raw_payload.error_detail, 64)
        : typeof st.raw_payload.detail === "string"
          ? truncateInline(st.raw_payload.detail, 64)
          : null;
    return {
      headline: host || null,
      alertLine: err,
    };
  }

  if ((k === "state.read" || k === "state.write") && isRecord(st.raw_payload)) {
    const fn = typeof st.raw_payload.field_name === "string" ? st.raw_payload.field_name : "";
    const extra =
      typeof st.raw_payload.phase === "string"
        ? st.raw_payload.phase
        : typeof st.raw_payload.source === "string"
          ? st.raw_payload.source
          : "";
    return {
      headline: [fn, extra].filter(Boolean).join(" · ") || null,
      alertLine: null,
    };
  }

  if (k === "status" && isRecord(st.raw_payload) && typeof st.raw_payload.text === "string") {
    return { headline: truncateInline(st.raw_payload.text, 80), alertLine: null };
  }

  if (k === "system.error" && isRecord(st.raw_payload)) {
    const step = typeof st.raw_payload.step === "string" ? st.raw_payload.step : "";
    const detail = typeof st.raw_payload.detail === "string" ? st.raw_payload.detail : "";
    return {
      headline: step || null,
      alertLine: detail ? truncateInline(detail, 92) : null,
    };
  }

  return {
    headline: null,
    alertLine: fpLine ? truncateInline(fpLine, 96) : null,
  };
}

export function deriveEffectiveTaskDigest(
  detail: OperatorTraceDetailResponse,
  gpuHourlyRateUsd: number | null,
): OperatorTaskDigest {
  if (detail.task_digest) {
    return detail.task_digest;
  }
  const agents: string[] = [];
  const seenAgents = new Set<string>();
  const toolKeys = new Set<string>();
  const modelKeys = new Set<string>();
  let retries = 0;
  let errors = 0;
  let gpuSum = 0;
  let gpuMeasured = 0;
  let gpuCompleteAll = true;

  for (const st of detail.steps) {
    if (st.role && !seenAgents.has(st.role)) {
      seenAgents.add(st.role);
      agents.push(st.role);
    }
    if (st.kind === "tool.started" || st.kind === "tool.finished") {
      toolKeys.add(`${st.run_id ?? ""}:${st.call_id ?? st.event_id}`);
    }
    if (st.kind === "model.started" || st.kind === "model.finished") {
      modelKeys.add(`${st.model_call_id ?? st.event_id}:${st.attempt_no ?? 1}`);
    }
    if (st.kind === "model.finished") {
      if (st.gpu_seconds !== null && st.gpu_complete !== false) {
        gpuSum += st.gpu_seconds;
        gpuMeasured += 1;
      } else {
        gpuCompleteAll = false;
      }
    }
    if (
      (st.kind === "turn.finished" && st.outcome === "retry") ||
      st.kind === "tool.rejected" ||
      st.format_valid === false
    ) {
      retries += 1;
    }
    if (isErrorOrRejectStep(st)) {
      errors += 1;
    }
  }

  const totalGpuSeconds =
    modelKeys.size > 0 && gpuCompleteAll && gpuMeasured === modelKeys.size ? gpuSum : null;
  const totalGpuCostUsd =
    totalGpuSeconds !== null && gpuHourlyRateUsd !== null
      ? (totalGpuSeconds * gpuHourlyRateUsd) / 3600
      : null;

  return {
    user_prompts: [],
    final_reply: null,
    cards_shown: [],
    questions_asked: [],
    agents_invoked: agents,
    tools_invoked_count: toolKeys.size,
    model_calls_count: modelKeys.size,
    format_retries_count: retries,
    errors_count: errors,
    total_gpu_seconds: totalGpuSeconds,
    total_gpu_cost_usd: totalGpuCostUsd,
  };
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // fall through
    }
  }
  return false;
}
