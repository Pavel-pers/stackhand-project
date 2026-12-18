import type {
  OperatorOverviewResponse,
  OperatorQueryParams,
  OperatorRequestsListResponse,
  OperatorRequestsQueryParams,
  OperatorTraceDetailResponse,
} from "./types";

export class OperatorApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "OperatorApiError";
    this.status = status;
    this.code = code;
  }
}

export interface OperatorApiClient {
  getOverview(params?: OperatorQueryParams): Promise<OperatorOverviewResponse>;
  getRequests(params?: OperatorRequestsQueryParams): Promise<OperatorRequestsListResponse>;
  getTraceDetail(traceId: string): Promise<OperatorTraceDetailResponse>;
}

function buildSearchParams(params?: OperatorRequestsQueryParams): string {
  if (!params) {
    return "";
  }
  const sp = new URLSearchParams();
  if (params.env !== undefined) {
    sp.set("env", params.env);
  }
  if (params.series !== undefined && params.series.trim() !== "") {
    sp.set("series", params.series.trim());
  }
  if (params.build_hash !== undefined && params.build_hash.trim() !== "") {
    sp.set("build_hash", params.build_hash.trim());
  }
  if (params.path !== undefined) {
    sp.set("path", params.path);
  }
  if (params.from_utc !== undefined && params.from_utc.trim() !== "") {
    sp.set("from_utc", params.from_utc.trim());
  }
  if (params.to_utc !== undefined && params.to_utc.trim() !== "") {
    sp.set("to_utc", params.to_utc.trim());
  }
  if (params.include_eval_mixed !== undefined) {
    sp.set("include_eval_mixed", params.include_eval_mixed ? "true" : "false");
  }
  if (params.gpu_hourly_rate_usd !== undefined) {
    sp.set("gpu_hourly_rate_usd", String(params.gpu_hourly_rate_usd));
  }
  if (params.sort_by !== undefined) {
    sp.set("sort_by", params.sort_by);
  }
  if (params.sort_dir !== undefined) {
    sp.set("sort_dir", params.sort_dir);
  }
  if (params.limit !== undefined) {
    sp.set("limit", String(params.limit));
  }
  if (params.offset !== undefined) {
    sp.set("offset", String(params.offset));
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

async function fetchJsonReadOnly<T>(url: string, fetchImpl: typeof fetch): Promise<T> {
  const res = await fetchImpl(url, {
    method: "GET",
    cache: "no-store",
    headers: {
      Accept: "application/json",
    },
  });
  const text = await res.text();
  if (!res.ok) {
    let code = "operator_api_error";
    let message = `Ошибка запроса (${res.status})`;
    try {
      const parsed = JSON.parse(text) as { code?: string; message?: string };
      if (typeof parsed.code === "string") {
        code = parsed.code;
      }
      if (typeof parsed.message === "string") {
        message = parsed.message;
      }
    } catch {
      // keep default error text
    }
    throw new OperatorApiError(res.status, code, message);
  }
  return JSON.parse(text) as T;
}

export function createOperatorApiClient(
  baseUrl = "",
  fetchImpl: typeof fetch = globalThis.fetch.bind(globalThis),
): OperatorApiClient {
  const normalizedBase = baseUrl.replace(/\/+$/, "");

  return {
    getOverview(params?: OperatorQueryParams): Promise<OperatorOverviewResponse> {
      const qs = buildSearchParams(params);
      return fetchJsonReadOnly<OperatorOverviewResponse>(
        `${normalizedBase}/api/operator/overview${qs}`,
        fetchImpl,
      );
    },

    getRequests(params?: OperatorRequestsQueryParams): Promise<OperatorRequestsListResponse> {
      const qs = buildSearchParams(params);
      return fetchJsonReadOnly<OperatorRequestsListResponse>(
        `${normalizedBase}/api/operator/requests${qs}`,
        fetchImpl,
      );
    },

    getTraceDetail(traceId: string): Promise<OperatorTraceDetailResponse> {
      const encoded = encodeURIComponent(traceId);
      return fetchJsonReadOnly<OperatorTraceDetailResponse>(
        `${normalizedBase}/api/operator/traces/${encoded}`,
        fetchImpl,
      );
    },
  };
}
