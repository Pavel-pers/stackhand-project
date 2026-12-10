import type {
  ChatRegistryResponse,
  DeleteServerResponse,
  PublicEventData,
  ServerDetailResponse,
  ServerListItem,
  SessionSnapshotResponse,
} from "../api/types";

export class MockEventSource {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;

  static instances: MockEventSource[] = [];

  readonly CONNECTING = 0;
  readonly OPEN = 1;
  readonly CLOSED = 2;

  readonly url: string;
  readyState: number = MockEventSource.OPEN;
  onerror: ((ev: Event) => unknown) | null = null;
  onopen: ((ev: Event) => unknown) | null = null;
  onmessage: ((ev: MessageEvent) => unknown) | null = null;

  private listeners = new Map<string, Set<EventListener>>();

  constructor(url: string | URL) {
    this.url = String(url);
    MockEventSource.instances.push(this);
  }

  addEventListener(type: string, listener: EventListener): void {
    let bucket = this.listeners.get(type);
    if (!bucket) {
      bucket = new Set();
      this.listeners.set(type, bucket);
    }
    bucket.add(listener);
  }

  removeEventListener(type: string, listener: EventListener): void {
    this.listeners.get(type)?.delete(listener);
  }

  close(): void {
    this.readyState = MockEventSource.CLOSED;
  }

  emit(seq: number, data: PublicEventData): void {
    if (this.readyState === MockEventSource.CLOSED) {
      return;
    }
    const bucket = this.listeners.get(data.kind);
    if (!bucket) {
      return;
    }
    const evt = new MessageEvent<string>(data.kind, {
      data: JSON.stringify(data),
      lastEventId: String(seq),
    });
    for (const fn of Array.from(bucket)) {
      fn(evt);
    }
  }

  triggerConnectingError(): void {
    this.readyState = MockEventSource.CONNECTING;
    if (this.onerror) {
      this.onerror(new Event("error"));
    }
  }

  triggerClosedError(): void {
    this.readyState = MockEventSource.CLOSED;
    if (this.onerror) {
      this.onerror(new Event("error"));
    }
  }
}

export interface RecordedRequest {
  method: string;
  url: string;
  body: unknown;
}

export interface Deferred<T> {
  promise: Promise<T>;
  resolve: (val: T) => void;
  reject: (err: unknown) => void;
}

export function createDeferred<T>(): Deferred<T> {
  let resolve!: (val: T) => void;
  let reject!: (err: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

export function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json",
      "Cache-Control": "no-store",
    },
  });
}

export type RouteOverride = (
  method: string,
  url: string,
  body: unknown,
  signal?: AbortSignal | null,
) => Promise<Response> | Response | undefined;

export interface StatefulMockBackend {
  requests: RecordedRequest[];
  servers: ServerListItem[];
  serverDetails: Record<string, ServerDetailResponse>;
  registry: ChatRegistryResponse;
  snapshots: Record<string, SessionSnapshotResponse>;
  feedbackRecords: Array<{
    sessionId: string;
    command_id: string;
    message_id: string;
    rating: "up" | "down";
    comment?: string;
  }>;
  routeOverride: RouteOverride | null;
  install: () => () => void;
}

export function createMockBackend(initial?: {
  servers?: ServerListItem[];
  serverDetails?: Record<string, ServerDetailResponse>;
  registry?: ChatRegistryResponse;
  snapshots?: Record<string, SessionSnapshotResponse>;
}): StatefulMockBackend {
  const backend: StatefulMockBackend = {
    requests: [],
    servers: initial?.servers ? [...initial.servers] : [],
    serverDetails: initial?.serverDetails ? { ...initial.serverDetails } : {},
    registry: initial?.registry
      ? {
          active_session_id: initial.registry.active_session_id,
          sessions: [...initial.registry.sessions],
        }
      : { active_session_id: null, sessions: [] },
    snapshots: initial?.snapshots ? { ...initial.snapshots } : {},
    feedbackRecords: [],
    routeOverride: null,
    install: () => {
      MockEventSource.instances = [];
      const origFetch = globalThis.fetch;
      const origES = globalThis.EventSource;

      (globalThis as unknown as { EventSource: typeof MockEventSource }).EventSource =
        MockEventSource;

      globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
        const method = (init?.method ?? "GET").toUpperCase();
        let parsedBody: unknown = undefined;
        if (typeof init?.body === "string") {
          try {
            parsedBody = JSON.parse(init.body);
          } catch {
            parsedBody = init.body;
          }
        }
        backend.requests.push({ method, url, body: parsedBody });

        if (backend.routeOverride) {
          const overridden = await backend.routeOverride(method, url, parsedBody, init?.signal);
          if (overridden !== undefined) {
            return overridden;
          }
        }

        // Default stateful U03 endpoints
        if (method === "GET" && url === "/servers") {
          return jsonResponse(200, backend.servers);
        }
        if (method === "GET" && url.startsWith("/servers/")) {
          const sid = decodeURIComponent(url.slice("/servers/".length));
          const detail = backend.serverDetails[sid];
          if (!detail) {
            return jsonResponse(404, { code: "server_not_found" });
          }
          return jsonResponse(200, detail);
        }
        if (method === "DELETE" && url.startsWith("/servers/")) {
          const sid = decodeURIComponent(url.slice("/servers/".length));
          const idx = backend.servers.findIndex((s) => s.server_id === sid);
          if (idx === -1) {
            return jsonResponse(404, { code: "server_not_found" });
          }
          const [removed] = backend.servers.splice(idx, 1);
          delete backend.serverDetails[sid];
          const res: DeleteServerResponse = {
            server_id: removed!.server_id,
            server_name: removed!.server_name,
            ip: removed!.ip,
            host_reachable: true,
            cleanup_outcome: "cleaned",
            residual: [],
            warning: null,
          };
          return jsonResponse(200, res);
        }
        if (method === "GET" && url === "/sessions") {
          return jsonResponse(200, backend.registry);
        }
        if (method === "GET" && url.startsWith("/sessions/") && !url.includes("/events")) {
          const sid = decodeURIComponent(url.slice("/sessions/".length));
          const snap = backend.snapshots[sid];
          if (!snap) {
            return jsonResponse(404, { code: "session_not_found", message: "Сессия не найдена." });
          }
          return jsonResponse(200, snap);
        }
        if (method === "POST" && url.endsWith("/feedback")) {
          const sid = decodeURIComponent(url.slice("/sessions/".length, -"/feedback".length));
          const fb = parsedBody as {
            command_id: string;
            message_id: string;
            rating: "up" | "down";
            comment?: string;
          };
          const existing = backend.feedbackRecords.find(
            (r) => r.sessionId === sid && r.command_id === fb.command_id,
          );
          if (!existing) {
            backend.feedbackRecords.push({
              sessionId: sid,
              command_id: fb.command_id,
              message_id: fb.message_id,
              rating: fb.rating,
              ...(fb.comment !== undefined ? { comment: fb.comment } : {}),
            });
          }
          return jsonResponse(200, {
            session_id: sid,
            command_id: fb.command_id,
            message_id: fb.message_id,
            rating: fb.rating,
            comment: fb.comment ?? null,
            ts: "2026-12-10T05:00:00Z",
          });
        }

        return jsonResponse(404, { code: "not_found", message: `Unhandled route ${method} ${url}` });
      }) as typeof fetch;

      return () => {
        globalThis.fetch = origFetch;
        globalThis.EventSource = origES;
        MockEventSource.instances = [];
      };
    },
  };

  return backend;
}
