import {
  SANDBOX_API_ROUTES,
  type AppliedStateSnapshot,
  type ApplyJobState,
  type ApplyStepEvent,
  type ConnectionMode,
  type HandlesMatrixResponse,
  type PresetsCatalogResponse,
  type RestoreStandIRequest,
  type SandboxDesiredState,
  type SandboxErrorResponse,
  type SandboxStatusResponse,
  type StandId,
  type StandsListResponse,
  type ValidationIssue,
  type ValidationResponse,
} from "./types";

export class SandboxApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly issues: ValidationIssue[];

  constructor(
    status: number,
    code: string,
    message: string,
    issues: ValidationIssue[] = [],
  ) {
    super(message);
    this.name = "SandboxApiError";
    this.status = status;
    this.code = code;
    this.issues = issues;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isValidationIssueArray(value: unknown): value is ValidationIssue[] {
  return (
    Array.isArray(value) &&
    value.every(
      (item) =>
        isRecord(item) &&
        typeof item.path === "string" &&
        typeof item.code === "string" &&
        typeof item.message === "string",
    )
  );
}

async function parseErrorResponse(resp: Response): Promise<SandboxApiError> {
  let rawText = "";
  try {
    rawText = await resp.text();
  } catch {
    rawText = "";
  }

  let parsed: unknown = null;
  if (rawText.trim()) {
    try {
      parsed = JSON.parse(rawText);
    } catch {
      parsed = null;
    }
  }

  if (isRecord(parsed)) {
    // 422 ValidationResponse: { valid: false, issues: [...] }
    if (parsed.valid === false && isValidationIssueArray(parsed.issues)) {
      const firstMsg =
        parsed.issues[0]?.message ??
        `Ошибка валидации конфигурации (HTTP ${resp.status}).`;
      return new SandboxApiError(
        resp.status,
        "validation_error",
        firstMsg,
        parsed.issues,
      );
    }

    // 403/404/409 SandboxErrorResponse: { code, message, issues }
    if (typeof parsed.code === "string" && typeof parsed.message === "string") {
      const errBody = parsed as unknown as SandboxErrorResponse;
      return new SandboxApiError(
        resp.status,
        errBody.code,
        errBody.message,
        Array.isArray(errBody.issues) ? errBody.issues : [],
      );
    }

    if (typeof parsed.detail === "string") {
      return new SandboxApiError(resp.status, `http_${resp.status}`, parsed.detail);
    }
  }

  return new SandboxApiError(
    resp.status,
    `http_${resp.status}`,
    rawText.trim() || `Ошибка запроса к Sandbox API (HTTP ${resp.status}).`,
  );
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (init?.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  const resp = await fetch(url, {
    ...init,
    headers: {
      ...headers,
      ...(init?.headers as Record<string, string> | undefined),
    },
  });

  if (!resp.ok) {
    throw await parseErrorResponse(resp);
  }

  return (await resp.json()) as T;
}

export async function fetchStands(): Promise<StandsListResponse> {
  return requestJson<StandsListResponse>(SANDBOX_API_ROUTES.stands);
}

export async function fetchStandDefaults(
  standId: StandId,
  connectionMode: ConnectionMode = "public",
  cafeCount = 20,
): Promise<SandboxDesiredState> {
  return requestJson<SandboxDesiredState>(
    SANDBOX_API_ROUTES.standDefaults(standId, connectionMode, cafeCount),
  );
}

export async function fetchHandlesMatrix(): Promise<HandlesMatrixResponse> {
  return requestJson<HandlesMatrixResponse>(SANDBOX_API_ROUTES.handlesMatrix);
}

export async function fetchPresets(
  connectionMode: ConnectionMode = "public",
): Promise<PresetsCatalogResponse> {
  return requestJson<PresetsCatalogResponse>(
    `${SANDBOX_API_ROUTES.presets}?connection_mode=${encodeURIComponent(connectionMode)}`,
  );
}

export async function fetchStatus(): Promise<SandboxStatusResponse> {
  return requestJson<SandboxStatusResponse>(SANDBOX_API_ROUTES.status, {
    cache: "no-store",
  });
}

export async function fetchState(): Promise<AppliedStateSnapshot> {
  return requestJson<AppliedStateSnapshot>(SANDBOX_API_ROUTES.state, {
    cache: "no-store",
  });
}

export async function validateState(
  state: SandboxDesiredState,
): Promise<ValidationResponse> {
  return requestJson<ValidationResponse>(SANDBOX_API_ROUTES.validate, {
    method: "POST",
    body: JSON.stringify(state),
  });
}

export async function applyState(
  state: SandboxDesiredState,
): Promise<ApplyJobState> {
  return requestJson<ApplyJobState>(SANDBOX_API_ROUTES.apply, {
    method: "POST",
    body: JSON.stringify(state),
  });
}

export async function restoreStandI(
  connectionMode: ConnectionMode = "public",
): Promise<ApplyJobState> {
  const payload: RestoreStandIRequest = { connection_mode: connectionMode };
  return requestJson<ApplyJobState>(SANDBOX_API_ROUTES.restoreStandI, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchJob(jobId: string): Promise<ApplyJobState> {
  return requestJson<ApplyJobState>(SANDBOX_API_ROUTES.job(jobId), {
    cache: "no-store",
  });
}

export interface JobEventCallbacks {
  onStep?: (event: ApplyStepEvent) => void;
  onJobSnapshot?: (job: ApplyJobState) => void;
  onComplete?: (job: ApplyJobState) => void;
  onFallbackPolling?: () => void;
  onError?: (error: Error) => void;
}

export interface SubscribeJobEventsOptions {
  pollIntervalMs?: number;
}

/**
 * Subscribe to SSE `/api/jobs/{jobId}/events` (`step` + `complete` events) with
 * automatic fallback polling via `GET /api/jobs/{jobId}` if EventSource is
 * unavailable or disconnects prematurely before reaching a terminal status.
 */
export function subscribeJobEvents(
  jobId: string,
  callbacks: JobEventCallbacks,
  options: SubscribeJobEventsOptions = {},
): () => void {
  const pollIntervalMs = options.pollIntervalMs ?? 700;
  let closed = false;
  let finished = false;
  let lastSeq = 0;
  let source: EventSource | null = null;
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let pollingActive = false;

  const stopAll = () => {
    closed = true;
    if (source !== null) {
      source.close();
      source = null;
    }
    if (pollTimer !== null) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  };

  const emitStepIfNew = (ev: ApplyStepEvent) => {
    if (ev.seq <= lastSeq) {
      return;
    }
    lastSeq = ev.seq;
    callbacks.onStep?.(ev);
  };

  const finishJob = (job: ApplyJobState) => {
    if (finished || closed) {
      return;
    }
    finished = true;
    for (const step of job.steps) {
      emitStepIfNew(step);
    }
    stopAll();
    callbacks.onComplete?.(job);
  };

  const startPollingFallback = () => {
    if (closed || finished || pollingActive) {
      return;
    }
    pollingActive = true;
    if (source !== null) {
      source.close();
      source = null;
    }
    callbacks.onFallbackPolling?.();

    const pollOnce = async () => {
      if (closed || finished) {
        return;
      }
      try {
        const snapshot = await fetchJob(jobId);
        if (closed || finished) {
          return;
        }
        for (const step of snapshot.steps) {
          emitStepIfNew(step);
        }
        callbacks.onJobSnapshot?.(snapshot);
        if (snapshot.status === "completed" || snapshot.status === "failed") {
          finishJob(snapshot);
          return;
        }
      } catch (err) {
        if (closed || finished) {
          return;
        }
        callbacks.onError?.(
          err instanceof Error ? err : new Error(String(err)),
        );
      }

      if (!closed && !finished) {
        pollTimer = setTimeout(() => {
          void pollOnce();
        }, pollIntervalMs);
      }
    };

    void pollOnce();
  };

  if (typeof EventSource === "undefined") {
    startPollingFallback();
    return stopAll;
  }

  try {
    source = new EventSource(SANDBOX_API_ROUTES.jobEvents(jobId));
  } catch {
    startPollingFallback();
    return stopAll;
  }

  source.addEventListener("step", (rawEvent: Event) => {
    if (closed || finished) {
      return;
    }
    const msgEvent = rawEvent as MessageEvent<string>;
    try {
      const parsed = JSON.parse(msgEvent.data) as ApplyStepEvent;
      emitStepIfNew(parsed);
    } catch {
      // Ignore malformed SSE frame and allow stream or polling to recover.
    }
  });

  source.addEventListener("complete", (rawEvent: Event) => {
    if (closed || finished) {
      return;
    }
    const msgEvent = rawEvent as MessageEvent<string>;
    try {
      const parsed = JSON.parse(msgEvent.data) as ApplyJobState;
      finishJob(parsed);
    } catch {
      startPollingFallback();
    }
  });

  source.onerror = () => {
    if (closed || finished) {
      return;
    }
    startPollingFallback();
  };

  return stopAll;
}
