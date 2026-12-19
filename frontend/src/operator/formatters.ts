export function fmtPct(val: number | null): string {
  if (val === null || !Number.isFinite(val)) {
    return "н/д";
  }
  return `${val.toFixed(1)}%`;
}

export function fmtNum(val: number | null, digits = 1): string {
  if (val === null || !Number.isFinite(val)) {
    return "н/д";
  }
  return val.toFixed(digits);
}

export function fmtUsd(val: number | null): string {
  if (val === null || !Number.isFinite(val)) {
    return "н/д";
  }
  return `$${val.toFixed(4)}`;
}

export function fmtSecondsFromMs(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms)) {
    return "н/д";
  }
  return `${(ms / 1000).toFixed(2)} с`;
}

export function fmtMsCompact(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms)) {
    return "—";
  }
  if (ms >= 10_000) {
    return `${(ms / 1000).toFixed(2)} с`;
  }
  if (ms >= 100) {
    return `${Math.round(ms)} мс`;
  }
  return `${ms.toFixed(1)} мс`;
}

export function fmtUtcShort(iso: string | null): string {
  if (!iso) {
    return "н/д";
  }
  return iso.replace("T", " ").replace(/\.\d+Z$/, " UTC").replace(/Z$/, " UTC");
}

const ISO_TIME_RE = /T(\d{2}:\d{2}:\d{2})(?:\.(\d+))?/;

/**
 * Format an ISO-8601 UTC timestamp into compact `HH:MM:SS.mmm` for high-density step chronologies.
 */
export function fmtUtcTimeMs(iso: string | null): string {
  if (!iso) {
    return "—";
  }
  const match = ISO_TIME_RE.exec(iso);
  if (!match || !match[1]) {
    return iso;
  }
  const frac = (match[2] ?? "000").padEnd(3, "0").slice(0, 3);
  return `${match[1]}.${frac}`;
}

/**
 * Shorten long event IDs for compact inline tag display while keeping full ID in `title`.
 */
export function shortenEventId(eventId: string, maxLen = 14): string {
  if (eventId.length <= maxLen) {
    return eventId;
  }
  return `${eventId.slice(0, maxLen - 2)}…`;
}
