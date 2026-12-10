/**
 * Typed production REST & SSE client built strictly on generated OpenAPI schemas (`types.ts`).
 */

import {
  type ChatRegistryResponse,
  type CommandReceipt,
  type CreateSessionRequest,
  type DeleteServerResponse,
  type ErrorDetailResponse,
  type FeedbackRequest,
  type FeedbackResponse,
  type PreflightRequest,
  type PreflightResponse,
  type PublicEventData,
  type PublicEventEnvelope,
  type ServerDetailResponse,
  type ServerListItem,
  type ServerNotFoundErrorResponse,
  type ServerReadErrorResponse,
  type SessionInputRequest,
  type SessionSnapshotResponse,
  type ValidationErrorResponse,
  encodeServerIdPath,
  encodeSessionEventsPath,
  encodeSessionFeedbackPath,
  encodeSessionInputPath,
  encodeSessionPath,
  parsePublicEventData,
} from "./types";

export type ApiCallResult<T, E = ErrorDetailResponse | ValidationErrorResponse> =
  | { ok: true; status: 200; data: T }
  | { ok: false; status: number; error: E | null; message: string; networkError: boolean };

function extractErrorMessage(payload: unknown, fallback: string): string {
  if (typeof payload === "object" && payload !== null) {
    const rec = payload as Record<string, unknown>;
    if (typeof rec["message"] === "string" && rec["message"].trim()) {
      return rec["message"];
    }
    if (Array.isArray(rec["errors"]) && rec["errors"].length > 0) {
      const first = rec["errors"][0] as Record<string, unknown> | undefined;
      if (first && typeof first["msg"] === "string" && first["msg"].trim()) {
        return first["msg"];
      }
    }
  }
  return fallback;
}

async function safeParseJson(res: Response): Promise<unknown> {
  try {
    return await res.json();
  } catch {
    return null;
  }
}

export interface SessionEventStreamHandle {
  readonly source: EventSource;
  close: () => void;
}

export interface SessionEventHandlers {
  onEvent: (envelope: PublicEventEnvelope) => void;
  onError: (source: EventSource) => void;
}

export class StackhandApiClient {
  private readonly baseUrl: string;

  constructor(baseUrl = "") {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
  }

  private url(path: string): string {
    return `${this.baseUrl}${path}`;
  }

  async listServers(signal?: AbortSignal): Promise<ApiCallResult<ServerListItem[], ServerReadErrorResponse>> {
    try {
      const init: RequestInit = signal ? { cache: "no-store", signal } : { cache: "no-store" };
      const res = await fetch(this.url("/servers"), init);
      const parsed = await safeParseJson(res);
      if (res.status === 200 && Array.isArray(parsed)) {
        return { ok: true, status: 200, data: parsed as ServerListItem[] };
      }
      return {
        ok: false,
        status: res.status,
        error: parsed as ServerReadErrorResponse | null,
        message: "Не удалось загрузить список серверов.",
        networkError: false,
      };
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        throw err;
      }
      return {
        ok: false,
        status: 0,
        error: null,
        message: "Не удалось загрузить список серверов. Проверьте соединение.",
        networkError: true,
      };
    }
  }

  async getServer(
    serverId: string,
    signal?: AbortSignal,
  ): Promise<ApiCallResult<ServerDetailResponse, ServerNotFoundErrorResponse | ServerReadErrorResponse>> {
    try {
      const init: RequestInit = signal ? { cache: "no-store", signal } : { cache: "no-store" };
      const res = await fetch(this.url(encodeServerIdPath(serverId)), init);
      const parsed = await safeParseJson(res);
      if (res.status === 200 && parsed !== null) {
        return { ok: true, status: 200, data: parsed as ServerDetailResponse };
      }
      if (res.status === 404) {
        return {
          ok: false,
          status: 404,
          error: parsed as ServerNotFoundErrorResponse | null,
          message: "Сервера нет в списке.",
          networkError: false,
        };
      }
      return {
        ok: false,
        status: res.status,
        error: parsed as ServerReadErrorResponse | null,
        message: "Не удалось загрузить сведения о сервере.",
        networkError: false,
      };
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        throw err;
      }
      return {
        ok: false,
        status: 0,
        error: null,
        message: "Не удалось загрузить сведения о сервере. Проверьте соединение.",
        networkError: true,
      };
    }
  }

  async preflightServer(
    body: PreflightRequest,
  ): Promise<ApiCallResult<PreflightResponse, ErrorDetailResponse | ValidationErrorResponse>> {
    try {
      const res = await fetch(this.url("/servers/preflight"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const parsed = await safeParseJson(res);
      if (res.status === 200 && parsed !== null) {
        return { ok: true, status: 200, data: parsed as PreflightResponse };
      }
      return {
        ok: false,
        status: res.status,
        error: parsed as ErrorDetailResponse | ValidationErrorResponse | null,
        message: extractErrorMessage(
          parsed,
          "Не удалось проверить доступ по SSH и права установки.",
        ),
        networkError: false,
      };
    } catch {
      return {
        ok: false,
        status: 0,
        error: null,
        message: "Не удалось связаться с сервером для проверки доступа.",
        networkError: true,
      };
    }
  }

  async deleteServer(
    serverId: string,
  ): Promise<ApiCallResult<DeleteServerResponse, ServerNotFoundErrorResponse | ErrorDetailResponse>> {
    try {
      const res = await fetch(this.url(encodeServerIdPath(serverId)), {
        method: "DELETE",
      });
      const parsed = await safeParseJson(res);
      if (res.status === 200 && parsed !== null) {
        return { ok: true, status: 200, data: parsed as DeleteServerResponse };
      }
      return {
        ok: false,
        status: res.status,
        error: parsed as ServerNotFoundErrorResponse | ErrorDetailResponse | null,
        message: extractErrorMessage(parsed, "Не удалось удалить запись сервера."),
        networkError: false,
      };
    } catch {
      return {
        ok: false,
        status: 0,
        error: null,
        message: "Не удалось удалить запись сервера. Проверьте соединение.",
        networkError: true,
      };
    }
  }

  async listSessions(): Promise<ApiCallResult<ChatRegistryResponse, ErrorDetailResponse>> {
    try {
      const res = await fetch(this.url("/sessions"), { cache: "no-store" });
      const parsed = await safeParseJson(res);
      if (res.status === 200 && parsed !== null) {
        return { ok: true, status: 200, data: parsed as ChatRegistryResponse };
      }
      return {
        ok: false,
        status: res.status,
        error: parsed as ErrorDetailResponse | null,
        message: extractErrorMessage(parsed, "Не удалось загрузить список чатов."),
        networkError: false,
      };
    } catch {
      return {
        ok: false,
        status: 0,
        error: null,
        message: "Не удалось загрузить список чатов. Проверьте соединение.",
        networkError: true,
      };
    }
  }

  async createSession(
    body: CreateSessionRequest,
  ): Promise<ApiCallResult<CommandReceipt, ErrorDetailResponse | ValidationErrorResponse>> {
    try {
      const res = await fetch(this.url("/sessions"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const parsed = await safeParseJson(res);
      if (res.status === 200 && parsed !== null) {
        return { ok: true, status: 200, data: parsed as CommandReceipt };
      }
      return {
        ok: false,
        status: res.status,
        error: parsed as ErrorDetailResponse | ValidationErrorResponse | null,
        message: extractErrorMessage(parsed, "Не удалось создать чат."),
        networkError: false,
      };
    } catch {
      return {
        ok: false,
        status: 0,
        error: null,
        message: "Не удалось создать чат. Проверьте соединение.",
        networkError: true,
      };
    }
  }

  async getSession(
    sessionId: string,
  ): Promise<ApiCallResult<SessionSnapshotResponse, ErrorDetailResponse>> {
    try {
      const res = await fetch(this.url(encodeSessionPath(sessionId)), { cache: "no-store" });
      const parsed = await safeParseJson(res);
      if (res.status === 200 && parsed !== null) {
        return { ok: true, status: 200, data: parsed as SessionSnapshotResponse };
      }
      return {
        ok: false,
        status: res.status,
        error: parsed as ErrorDetailResponse | null,
        message: extractErrorMessage(parsed, "Не удалось загрузить состояние чата."),
        networkError: false,
      };
    } catch {
      return {
        ok: false,
        status: 0,
        error: null,
        message: "Не удалось загрузить состояние чата. Проверьте соединение.",
        networkError: true,
      };
    }
  }

  async sendSessionInput(
    sessionId: string,
    body: SessionInputRequest,
  ): Promise<ApiCallResult<CommandReceipt, ErrorDetailResponse | ValidationErrorResponse>> {
    try {
      const res = await fetch(this.url(encodeSessionInputPath(sessionId)), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const parsed = await safeParseJson(res);
      if (res.status === 200 && parsed !== null) {
        return { ok: true, status: 200, data: parsed as CommandReceipt };
      }
      return {
        ok: false,
        status: res.status,
        error: parsed as ErrorDetailResponse | ValidationErrorResponse | null,
        message: extractErrorMessage(parsed, "Не удалось отправить команду в чат."),
        networkError: false,
      };
    } catch {
      return {
        ok: false,
        status: 0,
        error: null,
        message: "Не удалось отправить команду. Проверьте соединение и повторите.",
        networkError: true,
      };
    }
  }

  async sendFeedback(
    sessionId: string,
    body: FeedbackRequest,
  ): Promise<ApiCallResult<FeedbackResponse, ErrorDetailResponse | ValidationErrorResponse>> {
    try {
      const res = await fetch(this.url(encodeSessionFeedbackPath(sessionId)), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const parsed = await safeParseJson(res);
      if (res.status === 200 && parsed !== null) {
        return { ok: true, status: 200, data: parsed as FeedbackResponse };
      }
      return {
        ok: false,
        status: res.status,
        error: parsed as ErrorDetailResponse | ValidationErrorResponse | null,
        message: extractErrorMessage(parsed, "Не удалось отправить отзыв."),
        networkError: false,
      };
    } catch {
      return {
        ok: false,
        status: 0,
        error: null,
        message: "Не удалось отправить отзыв. Проверьте соединение и повторите.",
        networkError: true,
      };
    }
  }

  openSessionEvents(
    sessionId: string,
    afterCursor: number,
    handlers: SessionEventHandlers,
  ): SessionEventStreamHandle {
    const streamUrl = this.url(encodeSessionEventsPath(sessionId, afterCursor));
    const source = new EventSource(streamUrl);
    const kinds: PublicEventData["kind"][] = ["status", "question", "card", "message", "closed"];

    const listener = (evt: Event) => {
      const msgEvt = evt as MessageEvent<string>;
      const rawId = msgEvt.lastEventId;
      const seq = Number.parseInt(rawId, 10);
      if (!Number.isFinite(seq) || seq < 0) {
        return;
      }
      try {
        const data = parsePublicEventData(msgEvt.data);
        handlers.onEvent({ seq, data });
      } catch {
        // Ignore malformed SSE frames without crashing the active view.
      }
    };

    for (const kind of kinds) {
      source.addEventListener(kind, listener);
    }
    source.onerror = () => {
      handlers.onError(source);
    };

    return {
      source,
      close: () => {
        for (const kind of kinds) {
          source.removeEventListener(kind, listener);
        }
        source.onerror = null;
        source.close();
      },
    };
  }
}

export const defaultApiClient = new StackhandApiClient();
