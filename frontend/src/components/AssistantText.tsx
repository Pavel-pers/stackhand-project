import React from "react";

export type InlineTextSegment =
  | { readonly kind: "text"; readonly text: string }
  | { readonly kind: "bold"; readonly text: string };

function pushText(segments: InlineTextSegment[], value: string): void {
  if (value.length === 0) {
    return;
  }
  const prev = segments[segments.length - 1];
  if (prev && prev.kind === "text") {
    segments[segments.length - 1] = { kind: "text", text: prev.text + value };
  } else {
    segments.push({ kind: "text", text: value });
  }
}

function parseLineInlineBold(line: string, segments: InlineTextSegment[]): void {
  if (!line.includes("**")) {
    pushText(segments, line);
    return;
  }

  let cursor = 0;
  const len = line.length;

  while (cursor < len) {
    const firstMarker = line.indexOf("**", cursor);
    if (firstMarker === -1) {
      pushText(segments, line.slice(cursor));
      break;
    }

    // Count consecutive `*` starting at firstMarker.
    let runEnd = firstMarker + 2;
    while (runEnd < len && line[runEnd] === "*") {
      runEnd += 1;
    }
    const runLen = runEnd - firstMarker;

    // Runs of 4+ asterisks (e.g. `****`, `******`) stay untouched literal text so
    // empty `****` never drops characters or steals a subsequent `**bold**` opener.
    if (runLen >= 4) {
      pushText(segments, line.slice(cursor, runEnd));
      cursor = runEnd;
      continue;
    }

    // For `***word***`, preserve the leading `*` as literal text and parse the inner `**`.
    let openIdx = firstMarker;
    let literalStart = cursor;
    if (runLen === 3) {
      pushText(segments, line.slice(cursor, firstMarker + 1));
      openIdx = firstMarker + 1;
      literalStart = openIdx;
    }

    const closeIdx = line.indexOf("**", openIdx + 2);
    if (closeIdx === -1) {
      // Unmatched `**` on this line: emit the rest of the line literally and stop (strict O(N)).
      pushText(segments, line.slice(literalStart));
      break;
    }

    const inner = line.slice(openIdx + 2, closeIdx);
    if (inner.trim().length === 0) {
      // Whitespace-only or empty span inside `** ... **`: keep untouched literal text.
      pushText(segments, line.slice(literalStart, closeIdx + 2));
      cursor = closeIdx + 2;
      continue;
    }

    pushText(segments, line.slice(literalStart, openIdx));
    segments.push({ kind: "bold", text: inner });
    cursor = closeIdx + 2;
  }
}

/**
 * Worst-case O(N) pure-data inline `**bold**` parser scoped strictly per line.
 * Never parses HTML, never spans across `\n`, leaves single `*`, unmatched `**`,
 * empty `****`, and whitespace-only `** **` untouched with zero dropped characters.
 */
export function parseInlineBold(text: string): InlineTextSegment[] {
  if (text.length === 0) {
    return [];
  }
  if (!text.includes("**")) {
    return [{ kind: "text", text }];
  }

  const segments: InlineTextSegment[] = [];
  const lines = text.split("\n");
  for (let i = 0; i < lines.length; i += 1) {
    if (i > 0) {
      pushText(segments, "\n");
    }
    const line = lines[i];
    if (line !== undefined) {
      parseLineInlineBold(line, segments);
    }
  }
  return segments;
}

/**
 * Pure-React inline `**bold**` renderer. Strictly emits React text nodes and
 * `<strong>` elements with zero raw HTML injection.
 */
export function renderInlineBold(text: string): React.ReactNode {
  if (!text.includes("**")) {
    return text;
  }
  const segments = parseInlineBold(text);
  if (segments.length === 1 && segments[0]?.kind === "text") {
    return segments[0].text;
  }
  return segments.map((seg, idx) =>
    seg.kind === "bold" ? <strong key={`b-${String(idx)}`}>{seg.text}</strong> : seg.text,
  );
}

export interface AssistantTextProps {
  text: string;
}

export function AssistantText({ text }: AssistantTextProps): React.ReactElement {
  return <div className="an-copy">{renderInlineBold(text)}</div>;
}
