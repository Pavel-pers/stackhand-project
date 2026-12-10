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

interface RequestJsonOptions {
  init: RequestInit;
  errorMessage: string;
  networkErrorMessage: string;
  extractServerError?: boolean;
  isValidSuccess?: (parsed: unknown) => boolean;
  statusMessages?: Partial<Record<number, string>>;
}

export class StackhandApiClient {
  private readonly baseUrl: string;

  constructor(baseUrl = "") {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
  }

  private url(path: string): string {
    return `${this.baseUrl}${path}`;
  }

  private jsonPostInit(body: unknown): RequestInit {
    return {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    };
  }

  private async requestJson<T, E>(
    path: string,
    options: RequestJsonOptions,
  ): Promise<ApiCallResult<T, E>> {
    const {
      init,
      errorMessage,
      networkErrorMessage,
      extractServerError = true,
      isValidSuccess = (parsed: unknown) => parsed !== null,
      statusMessages,
    } = options;
    try {
      const res = await fetch(this.url(path), init);
      const parsed = await safeParseJson(res);
      if (res.status === 200 && isValidSuccess(parsed)) {
        return { ok: true, status: 200, data: parsed as T };
      }
      const statusMessage = statusMessages?.[res.status];
      const message =
        statusMessage !== undefined
          ? statusMessage
          : extractServerError
            ? extractErrorMessage(parsed, errorMessage)
            : errorMessage;
      return {
        ok: false,
        status: res.status,
        error: parsed as E | null,
        message,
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
        message: networkErrorMessage,
        networkError: true,
      };
    }
  }

  async listServers(signal?: AbortSignal): Promise<ApiCallResult<ServerListItem[], ServerReadErrorResponse>> {
    return this.requestJson<ServerListItem[], ServerReadErrorResponse>("/servers", {
      init: signal ? { cache: "no-store", signal } : { cache: "no-store" },
      isValidSuccess: Array.isArray,
      extractServerError: false,
      errorMessage: "Не удалось загрузить список серверов.",
      networkErrorMessage: "Не удалось загрузить список серверов. Проверьте соединение.",
    });
  }

  async getServer(
    serverId: string,
    signal?: AbortSignal,
  ): Promise<ApiCallResult<ServerDetailResponse, ServerNotFoundErrorResponse | ServerReadErrorResponse>> {
    return this.requestJson<
      ServerDetailResponse,
      ServerNotFoundErrorResponse | ServerReadErrorResponse
    >(encodeServerIdPath(serverId), {
      init: signal ? { cache: "no-store", signal } : { cache: "no-store" },
      extractServerError: false,
      statusMessages: { 404: "Сервера нет в списке." },
      errorMessage: "Не удалось загрузить сведения о сервере.",
      networkErrorMessage: "Не удалось загрузить сведения о сервере. Проверьте соединение.",
    });
  }

  async preflightServer(
    body: PreflightRequest,
  ): Promise<ApiCallResult<PreflightResponse, ErrorDetailResponse | ValidationErrorResponse>> {
    return this.requestJson<PreflightResponse, ErrorDetailResponse | ValidationErrorResponse>(
      "/servers/preflight",
      {
        init: this.jsonPostInit(body),
        errorMessage: "Не удалось проверить доступ по SSH и права установки.",
        networkErrorMessage: "Не удалось связаться с сервером для проверки доступа.",
      },
    );
  }

  async deleteServer(
    serverId: string,
  ): Promise<ApiCallResult<DeleteServerResponse, ServerNotFoundErrorResponse | ErrorDetailResponse>> {
    return this.requestJson<
      DeleteServerResponse,
      ServerNotFoundErrorResponse | ErrorDetailResponse
    >(encodeServerIdPath(serverId), {
      init: { method: "DELETE" },
      errorMessage: "Не удалось удалить запись сервера.",
      networkErrorMessage: "Не удалось удалить запись сервера. Проверьте соединение.",
    });
  }

  async listSessions(): Promise<ApiCallResult<ChatRegistryResponse, ErrorDetailResponse>> {
    return this.requestJson<ChatRegistryResponse, ErrorDetailResponse>("/sessions", {
      init: { cache: "no-store" },
      errorMessage: "Не удалось загрузить список чатов.",
      networkErrorMessage: "Не удалось загрузить список чатов. Проверьте соединение.",
    });
  }

  async createSession(
    body: CreateSessionRequest,
  ): Promise<ApiCallResult<CommandReceipt, ErrorDetailResponse | ValidationErrorResponse>> {
    return this.requestJson<CommandReceipt, ErrorDetailResponse | ValidationErrorResponse>(
      "/sessions",
      {
        init: this.jsonPostInit(body),
        errorMessage: "Не удалось создать чат.",
        networkErrorMessage: "Не удалось создать чат. Проверьте соединение.",
      },
    );
  }

  async getSession(
    sessionId: string,
  ): Promise<ApiCallResult<SessionSnapshotResponse, ErrorDetailResponse>> {
    return this.requestJson<SessionSnapshotResponse, ErrorDetailResponse>(
      encodeSessionPath(sessionId),
      {
        init: { cache: "no-store" },
        errorMessage: "Не удалось загрузить состояние чата.",
        networkErrorMessage: "Не удалось загрузить состояние чата. Проверьте соединение.",
      },
    );
  }

  async sendSessionInput(
    sessionId: string,
    body: SessionInputRequest,
  ): Promise<ApiCallResult<CommandReceipt, ErrorDetailResponse | ValidationErrorResponse>> {
    return this.requestJson<CommandReceipt, ErrorDetailResponse | ValidationErrorResponse>(
      encodeSessionInputPath(sessionId),
      {
        init: this.jsonPostInit(body),
        errorMessage: "Не удалось отправить команду в чат.",
        networkErrorMessage: "Не удалось отправить команду. Проверьте соединение и повторите.",
      },
    );
  }

  async sendFeedback(
    sessionId: string,
    body: FeedbackRequest,
  ): Promise<ApiCallResult<FeedbackResponse, ErrorDetailResponse | ValidationErrorResponse>> {
    return this.requestJson<FeedbackResponse, ErrorDetailResponse | ValidationErrorResponse>(
      encodeSessionFeedbackPath(sessionId),
      {
        init: this.jsonPostInit(body),
        errorMessage: "Не удалось отправить отзыв.",
        networkErrorMessage: "Не удалось отправить отзыв. Проверьте соединение и повторите.",
      },
    );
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
