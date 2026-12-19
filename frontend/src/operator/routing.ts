export const OPERATOR_OVERVIEW_PATH = "/operator";

const TRACE_PATH_RE = /^\/operator\/traces\/([^/]+)$/;

/**
 * Extract and safely decode `trace_id` from `/operator/traces/<encoded>` (with optional trailing `/`).
 * Returns `null` for `/operator`, `/operator/`, empty segments, nested paths, or malformed URI encoding.
 */
export function parseOperatorTraceIdFromPathname(pathname: string): string | null {
  const normalized = pathname.replace(/\/+$/, "");
  const match = TRACE_PATH_RE.exec(normalized);
  if (!match || !match[1]) {
    return null;
  }
  try {
    const decoded = decodeURIComponent(match[1]);
    return decoded.trim().length > 0 ? decoded : null;
  } catch {
    return null;
  }
}

/**
 * Build canonical `/operator/traces/<encoded>` path for a trace ID.
 */
export function buildOperatorTracePath(traceId: string): string {
  return `/operator/traces/${encodeURIComponent(traceId)}`;
}

/**
 * Extract trace ID from an ECharts click data payload (`trace_id`, `traceId`, `trace_ids[0]`, `traceIds[0]`).
 */
export function extractTraceIdFromClickData(data: unknown): string | null {
  if (typeof data !== "object" || data === null) {
    return null;
  }
  const rec = data as Record<string, unknown>;
  for (const key of ["trace_id", "traceId"] as const) {
    const val = rec[key];
    if (typeof val === "string" && val.length > 0) {
      return val;
    }
  }
  for (const key of ["trace_ids", "traceIds"] as const) {
    const list = rec[key];
    if (Array.isArray(list) && typeof list[0] === "string" && list[0].length > 0) {
      return list[0];
    }
  }
  return null;
}

/**
 * Validate that a backend-supplied Phoenix URL is a real http:// or https:// URL.
 * Frontend NEVER synthesizes fallback Phoenix URLs.
 */
export function isSafeExternalHttpUrl(url: string | null | undefined): url is string {
  if (typeof url !== "string") {
    return false;
  }
  const trimmed = url.trim();
  if (trimmed.length === 0) {
    return false;
  }
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

/**
 * True when keyboard focus is inside an editable form control where `Escape` should not navigate away.
 */
export function isEditableKeyboardTarget(target: EventTarget | null): boolean {
  if (!target || typeof target !== "object") {
    return false;
  }
  const el = target as { tagName?: unknown; isContentEditable?: unknown };
  if (el.isContentEditable === true) {
    return true;
  }
  if (typeof el.tagName === "string") {
    const tag = el.tagName.toUpperCase();
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
  }
  return false;
}
