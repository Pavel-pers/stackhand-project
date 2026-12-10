/**
 * Strict TypeScript verification client for check `U-P2-T16`.
 *
 * Exercises every REST response, error shape (404/409/422/500), every snapshot/SSE event kind
 * with exhaustiveness checking, and single-segment URL encoding for opaque server IDs (`"A+б?#"`).
 */

import {
  type CardEventData,
  type ChatRegistryResponse,
  type CloseReason,
  type ClosedEventData,
  type CommandReceipt,
  type CreateSessionRequest,
  type DeleteServerResponse,
  type ErrorDetailResponse,
  type FeedbackRequest,
  type FeedbackResponse,
  type MessageEventData,
  type PreflightRequest,
  type PreflightResponse,
  type PublicEventData,
  type PublicEventEnvelope,
  type QuestionEventData,
  type ServerDetailResponse,
  type ServerListItem,
  type ServerNotFoundErrorResponse,
  type ServerReadErrorResponse,
  type SessionInputPayload,
  type SessionInputRequest,
  type SessionSnapshotResponse,
  type StatusEventData,
  type ValidationErrorResponse,
  encodeServerIdPath,
  encodeSessionEventsPath,
  encodeSessionFeedbackPath,
  encodeSessionInputPath,
  encodeSessionPath,
  isProtectedInstallSnapshot,
  parsePublicEventData,
} from "../api/types";

export type ApiResult<T, E> =
  | { ok: true; status: 200; data: T }
  | { ok: false; status: number; error: E };

export type GetServersResult = ApiResult<ServerListItem[], ServerReadErrorResponse>;
export type GetServerDetailResult = ApiResult<
  ServerDetailResponse,
  ServerNotFoundErrorResponse | ServerReadErrorResponse
>;
export type PreflightResult = ApiResult<
  PreflightResponse,
  ErrorDetailResponse | ValidationErrorResponse
>;
export type DeleteServerResult = ApiResult<
  DeleteServerResponse,
  ServerNotFoundErrorResponse | ErrorDetailResponse
>;
export type CreateSessionResult = ApiResult<
  CommandReceipt,
  ErrorDetailResponse | ValidationErrorResponse
>;
export type SubmitInputResult = ApiResult<
  CommandReceipt,
  ErrorDetailResponse | ValidationErrorResponse
>;
export type ChatRegistryResult = ApiResult<ChatRegistryResponse, ErrorDetailResponse>;
export type SessionSnapshotResult = ApiResult<SessionSnapshotResponse, ErrorDetailResponse>;
export type FeedbackResult = ApiResult<
  FeedbackResponse,
  ErrorDetailResponse | ValidationErrorResponse
>;

export class StackhandTypecheckClient {
  private readonly baseUrl: string;

  constructor(baseUrl: string) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
  }

  async listServers(): Promise<GetServersResult> {
    const res = await fetch(`${this.baseUrl}/servers`, { cache: "no-store" });
    if (res.status === 200) {
      return { ok: true, status: 200, data: (await res.json()) as ServerListItem[] };
    }
    return { ok: false, status: res.status, error: (await res.json()) as ServerReadErrorResponse };
  }

  async getServer(serverId: string): Promise<GetServerDetailResult> {
    const path = encodeServerIdPath(serverId);
    const res = await fetch(`${this.baseUrl}${path}`, { cache: "no-store" });
    if (res.status === 200) {
      return { ok: true, status: 200, data: (await res.json()) as ServerDetailResponse };
    }
    if (res.status === 404) {
      return {
        ok: false,
        status: 404,
        error: (await res.json()) as ServerNotFoundErrorResponse,
      };
    }
    return {
      ok: false,
      status: res.status,
      error: (await res.json()) as ServerReadErrorResponse,
    };
  }

  async preflight(body: PreflightRequest): Promise<PreflightResult> {
    const res = await fetch(`${this.baseUrl}/servers/preflight`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (res.status === 200) {
      return { ok: true, status: 200, data: (await res.json()) as PreflightResponse };
    }
    return {
      ok: false,
      status: res.status,
      error: (await res.json()) as ErrorDetailResponse | ValidationErrorResponse,
    };
  }

  async deleteServer(serverId: string): Promise<DeleteServerResult> {
    const res = await fetch(`${this.baseUrl}${encodeServerIdPath(serverId)}`, {
      method: "DELETE",
    });
    if (res.status === 200) {
      return { ok: true, status: 200, data: (await res.json()) as DeleteServerResponse };
    }
    return {
      ok: false,
      status: res.status,
      error: (await res.json()) as ServerNotFoundErrorResponse | ErrorDetailResponse,
    };
  }

  async createSession(body: CreateSessionRequest): Promise<CreateSessionResult> {
    const res = await fetch(`${this.baseUrl}/sessions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (res.status === 200) {
      return { ok: true, status: 200, data: (await res.json()) as CommandReceipt };
    }
    return {
      ok: false,
      status: res.status,
      error: (await res.json()) as ErrorDetailResponse | ValidationErrorResponse,
    };
  }

  async submitInput(sessionId: string, body: SessionInputRequest): Promise<SubmitInputResult> {
    const res = await fetch(`${this.baseUrl}${encodeSessionInputPath(sessionId)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (res.status === 200) {
      return { ok: true, status: 200, data: (await res.json()) as CommandReceipt };
    }
    return {
      ok: false,
      status: res.status,
      error: (await res.json()) as ErrorDetailResponse | ValidationErrorResponse,
    };
  }

  async listSessions(): Promise<ChatRegistryResult> {
    const res = await fetch(`${this.baseUrl}/sessions`);
    if (res.status === 200) {
      return { ok: true, status: 200, data: (await res.json()) as ChatRegistryResponse };
    }
    return { ok: false, status: res.status, error: (await res.json()) as ErrorDetailResponse };
  }

  async getSnapshot(sessionId: string): Promise<SessionSnapshotResult> {
    const res = await fetch(`${this.baseUrl}${encodeSessionPath(sessionId)}`);
    if (res.status === 200) {
      return { ok: true, status: 200, data: (await res.json()) as SessionSnapshotResponse };
    }
    return { ok: false, status: res.status, error: (await res.json()) as ErrorDetailResponse };
  }

  async submitFeedback(sessionId: string, body: FeedbackRequest): Promise<FeedbackResult> {
    const res = await fetch(`${this.baseUrl}${encodeSessionFeedbackPath(sessionId)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (res.status === 200) {
      return { ok: true, status: 200, data: (await res.json()) as FeedbackResponse };
    }
    return {
      ok: false,
      status: res.status,
      error: (await res.json()) as ErrorDetailResponse | ValidationErrorResponse,
    };
  }

  openEventStream(
    sessionId: string,
    afterCursor: number,
    onEvent: (envelope: PublicEventEnvelope) => void,
  ): EventSource {
    const url = `${this.baseUrl}${encodeSessionEventsPath(sessionId, afterCursor)}`;
    const source = new EventSource(url);
    const kinds: PublicEventData["kind"][] = ["status", "question", "card", "message", "closed"];
    for (const kind of kinds) {
      source.addEventListener(kind, (evt) => {
        const msgEvent = evt as MessageEvent<string>;
        const seq = Number.parseInt(msgEvent.lastEventId, 10);
        const data = parsePublicEventData(msgEvent.data);
        onEvent({ seq, data });
      });
    }
    return source;
  }
}

/** Exhaustive handler over all 5 shared snapshot/SSE event kinds. */
export function describePublicEvent(event: PublicEventData): string {
  switch (event.kind) {
    case "status": {
      const s: StatusEventData = event;
      return `status:${s.text}:stop=${String(s.can_stop)}`;
    }
    case "question": {
      const q: QuestionEventData = event;
      return `question:${q.wait_id}:${q.text}:${String(q.options.length)}`;
    }
    case "card": {
      const c: CardEventData = event;
      return `card:${c.wait_id}:rev=${String(c.revision)}:${c.server_name}:${c.tags.join(",")}`;
    }
    case "message": {
      const m: MessageEventData = event;
      return `message:${m.message_id}:${m.speaker}:${m.text}`;
    }
    case "closed": {
      const cl: ClosedEventData = event;
      const reason: CloseReason = cl.reason;
      return `closed:${reason}`;
    }
    default: {
      const _exhaustive: never = event;
      return _exhaustive;
    }
  }
}

/** Exhaustive builder over all 6 input payload kinds. */
export function describeInputPayload(payload: SessionInputPayload): string {
  switch (payload.kind) {
    case "prompt":
      return `prompt:${payload.wait_id}:${payload.text}`;
    case "reply":
      return `reply:${payload.wait_id}:${payload.text}`;
    case "remark":
      return `remark:${payload.wait_id}:${payload.text}`;
    case "confirm":
      return `confirm:${payload.wait_id}`;
    case "decline":
      return `decline:${payload.wait_id}`;
    case "stop":
      return "stop";
    default: {
      const _exhaustive: never = payload;
      return _exhaustive;
    }
  }
}

/** Static & runtime verification helper for `U-P2-T16` (`"A+б?#"` single-segment encoding). */
export const SPECIAL_SERVER_ID = "A+б?#";
export const SPECIAL_SERVER_PATH: string = encodeServerIdPath(SPECIAL_SERVER_ID);

export function verifySnapshotAndErrors(
  snapshot: SessionSnapshotResponse,
  notFound: ServerNotFoundErrorResponse,
  readFailed: ServerReadErrorResponse,
): { protectedPhase: boolean; summary: string[]; codes: [string, string] } {
  const protectedPhase = isProtectedInstallSnapshot(snapshot);
  const summary = snapshot.events.map((env) => `${String(env.seq)}:${describePublicEvent(env.data)}`);
  return {
    protectedPhase,
    summary,
    codes: [notFound.code, readFailed.code],
  };
}
