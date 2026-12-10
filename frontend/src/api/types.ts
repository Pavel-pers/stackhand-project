/**
 * Shared TypeScript API types and URL encoding helpers derived from FastAPI OpenAPI (`generated.ts`).
 *
 * Used by U-P2 typecheck verification (`U-P2-T16`) and frontend phases `U-P3..U-P6`.
 */

import type { components, operations, paths } from "./generated";

export type { components, operations, paths };

// ---------------------------------------------------------------------------
// Server Inventory & Lifecycle Schemas
// ---------------------------------------------------------------------------

export type ServerListItem = components["schemas"]["ServerListItem"];
export type ServerDetailResponse = components["schemas"]["ServerDetailResponse"];
export type ServerNotFoundErrorResponse = components["schemas"]["ServerNotFoundErrorResponse"];
export type ServerReadErrorResponse = components["schemas"]["ServerReadErrorResponse"];
export type PreflightRequest = components["schemas"]["PreflightRequest"];
export type PreflightResponse = components["schemas"]["PreflightResponse"];
export type DeleteServerResponse = components["schemas"]["DeleteServerResponse"];

// ---------------------------------------------------------------------------
// Session Commands, Snapshots, Registry & Feedback Schemas
// ---------------------------------------------------------------------------

export type CreateSessionRequest = components["schemas"]["CreateSessionRequest"];
export type CommandReceipt = components["schemas"]["CommandReceipt"];
export type PromptInput = components["schemas"]["PromptInput"];
export type ReplyInput = components["schemas"]["ReplyInput"];
export type RemarkInput = components["schemas"]["RemarkInput"];
export type ConfirmInput = components["schemas"]["ConfirmInput"];
export type DeclineInput = components["schemas"]["DeclineInput"];
export type StopInput = components["schemas"]["StopInput"];
export type SessionInputRequest = components["schemas"]["SessionInputRequest"];
export type SessionInputPayload = SessionInputRequest["input"];
export type PendingWait = components["schemas"]["PendingWait"];
export type ChatRegistryEntry = components["schemas"]["ChatRegistryEntryResponse"];
export type ChatRegistryResponse = components["schemas"]["ChatRegistryResponse"];
export type SessionSnapshotResponse = components["schemas"]["SessionSnapshotResponse"];
export type FeedbackRequest = components["schemas"]["FeedbackRequest"];
export type FeedbackResponse = components["schemas"]["FeedbackResponse"];

// ---------------------------------------------------------------------------
// Shared Snapshot & SSE Public Event Types
// ---------------------------------------------------------------------------

export type StatusEventData = components["schemas"]["StatusEventData"];
export type QuestionEventData = components["schemas"]["QuestionEventData"];
export type CardEventData = components["schemas"]["CardEventData"];
export type MessageEventData = components["schemas"]["MessageEventData"];
export type ClosedEventData = components["schemas"]["ClosedEventData"];
export type PublicEventData = components["schemas"]["PublicEventData"];
export type PublicEventEnvelope = components["schemas"]["PublicEventEnvelope"];
export type PublicEventKind = PublicEventData["kind"];
export type CloseReason = ClosedEventData["reason"];

// ---------------------------------------------------------------------------
// Error Schemas
// ---------------------------------------------------------------------------

export type ErrorDetailResponse = components["schemas"]["ErrorDetailResponse"];
export type ValidationFieldError = components["schemas"]["ValidationFieldError"];
export type ValidationErrorResponse = components["schemas"]["ValidationErrorResponse"];

// ---------------------------------------------------------------------------
// Single-Segment Path Encoding Helpers (`session-api.md` / `U-P2-T16`)
// ---------------------------------------------------------------------------

/** Encode an opaque `server_id` (e.g. `"A+б?#"`) as a single URL path segment. */
export function encodeServerIdPath(serverId: string): string {
  return `/servers/${encodeURIComponent(serverId)}`;
}

export function encodeSessionPath(sessionId: string): string {
  return `/sessions/${encodeURIComponent(sessionId)}`;
}

export function encodeSessionInputPath(sessionId: string): string {
  return `/sessions/${encodeURIComponent(sessionId)}/input`;
}

export function encodeSessionFeedbackPath(sessionId: string): string {
  return `/sessions/${encodeURIComponent(sessionId)}/feedback`;
}

export function encodeSessionEventsPath(sessionId: string, after?: number): string {
  const base = `/sessions/${encodeURIComponent(sessionId)}/events`;
  if (after === undefined) {
    return base;
  }
  return `${base}?after=${encodeURIComponent(String(after))}`;
}

/** Detect the protected installation phase strictly per `session-api.md` (without parsing status text). */
export function isProtectedInstallSnapshot(snapshot: SessionSnapshotResponse): boolean {
  return (
    snapshot.mode === "add" &&
    snapshot.pending === null &&
    snapshot.closed === null &&
    snapshot.can_stop === false &&
    snapshot.current_status !== null &&
    snapshot.current_status.can_stop === false
  );
}

/** Parse one SSE `data` JSON frame into the shared `PublicEventData` discriminated union. */
export function parsePublicEventData(rawJson: string): PublicEventData {
  const parsed: unknown = JSON.parse(rawJson);
  if (typeof parsed !== "object" || parsed === null || !("kind" in parsed)) {
    throw new Error("Invalid public event payload: missing discriminator 'kind'.");
  }
  const kind = (parsed as { kind: unknown }).kind;
  if (
    kind !== "status" &&
    kind !== "question" &&
    kind !== "card" &&
    kind !== "message" &&
    kind !== "closed"
  ) {
    throw new Error(`Unsupported public event kind: ${String(kind)}`);
  }
  return parsed as PublicEventData;
}
