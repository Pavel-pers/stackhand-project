import { afterEach, describe, expect, it, vi } from "vitest";

import { StackhandApiClient } from "../api/client";
import { jsonResponse } from "./testUtils";

describe("StackhandApiClient requestJson parity", () => {
  const originalFetch = globalThis.fetch;

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("listServers validates array response, keeps fixed HTTP error message, handles network errors, and rethrows AbortError", async () => {
    const client = new StackhandApiClient("http://api.local/");

    // 1. 200 array succeeds with cache: no-store
    const fetchMock = vi.fn<typeof fetch>();
    globalThis.fetch = fetchMock;
    fetchMock.mockResolvedValueOnce(
      jsonResponse(200, [{ server_id: "s1", server_name: "web-1", ip: "10.0.0.1" }]),
    );
    const okRes = await client.listServers();
    expect(okRes).toEqual({
      ok: true,
      status: 200,
      data: [{ server_id: "s1", server_name: "web-1", ip: "10.0.0.1" }],
    });
    expect(fetchMock).toHaveBeenCalledWith("http://api.local/servers", { cache: "no-store" });

    // 2. 200 non-array fails with fixed message
    fetchMock.mockResolvedValueOnce(jsonResponse(200, { unexpected: true }));
    const nonArrRes = await client.listServers();
    expect(nonArrRes).toEqual({
      ok: false,
      status: 200,
      error: { unexpected: true },
      message: "Не удалось загрузить список серверов.",
      networkError: false,
    });

    // 3. 500 with server `message` still returns fixed Russian message (extractServerError=false parity)
    fetchMock.mockResolvedValueOnce(
      jsonResponse(500, { code: "storage_unavailable", message: "Custom backend error" }),
    );
    const errRes = await client.listServers();
    expect(errRes).toEqual({
      ok: false,
      status: 500,
      error: { code: "storage_unavailable", message: "Custom backend error" },
      message: "Не удалось загрузить список серверов.",
      networkError: false,
    });

    // 4. Network error returns networkError=true with exact fallback message
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    const netRes = await client.listServers();
    expect(netRes).toEqual({
      ok: false,
      status: 0,
      error: null,
      message: "Не удалось загрузить список серверов. Проверьте соединение.",
      networkError: true,
    });

    // 5. AbortError propagates instead of being converted to networkError
    const controller = new AbortController();
    fetchMock.mockRejectedValueOnce(new DOMException("Aborted", "AbortError"));
    await expect(client.listServers(controller.signal)).rejects.toThrow("Aborted");
  });

  it("getServer preserves 404 override, fixed 500 message, network fallback, and AbortError propagation", async () => {
    const client = new StackhandApiClient();
    const fetchMock = vi.fn<typeof fetch>();
    globalThis.fetch = fetchMock;

    // 404 override
    fetchMock.mockResolvedValueOnce(
      jsonResponse(404, { code: "server_not_found", message: "Server missing" }),
    );
    const res404 = await client.getServer("A+б?#");
    expect(fetchMock).toHaveBeenCalledWith("/servers/A%2B%D0%B1%3F%23", { cache: "no-store" });
    expect(res404).toEqual({
      ok: false,
      status: 404,
      error: { code: "server_not_found", message: "Server missing" },
      message: "Сервера нет в списке.",
      networkError: false,
    });

    // 500 fixed message (does not extract payload.message)
    fetchMock.mockResolvedValueOnce(
      jsonResponse(500, { code: "server_read_failed", message: "DB failed" }),
    );
    const res500 = await client.getServer("srv-1");
    expect(res500).toEqual({
      ok: false,
      status: 500,
      error: { code: "server_read_failed", message: "DB failed" },
      message: "Не удалось загрузить сведения о сервере.",
      networkError: false,
    });

    // Network error
    fetchMock.mockRejectedValueOnce(new Error("offline"));
    const resNet = await client.getServer("srv-1");
    expect(resNet).toEqual({
      ok: false,
      status: 0,
      error: null,
      message: "Не удалось загрузить сведения о сервере. Проверьте соединение.",
      networkError: true,
    });

    // AbortError rethrow
    const controller = new AbortController();
    fetchMock.mockRejectedValueOnce(new DOMException("Cancelled", "AbortError"));
    await expect(client.getServer("srv-1", controller.signal)).rejects.toThrow("Cancelled");
  });

  it("extracts server message / validation errors and preserves exact fallback & network messages across mutations and session reads", async () => {
    const client = new StackhandApiClient();
    const fetchMock = vi.fn<typeof fetch>();
    globalThis.fetch = fetchMock;

    // ValidationErrorResponse `errors[0].msg` extraction on preflightServer
    fetchMock.mockResolvedValueOnce(
      jsonResponse(422, { errors: [{ loc: ["body", "conn-ip"], msg: "Неверный IP", type: "value_error" }] }),
    );
    const prefVal = await client.preflightServer({
      "conn-ip": "bad",
      "conn-user": "ops",
      "conn-ssh-key": "k",
      description: "d",
    });
    expect(prefVal.ok).toBe(false);
    if (!prefVal.ok) {
      expect(prefVal.status).toBe(422);
      expect(prefVal.message).toBe("Неверный IP");
      expect(prefVal.networkError).toBe(false);
    }

    // Invalid JSON error body falls back to method-specific Russian message
    fetchMock.mockResolvedValueOnce(new Response("not-json", { status: 502 }));
    const prefFallback = await client.preflightServer({
      "conn-ip": "10.0.0.1",
      "conn-user": "ops",
      "conn-ssh-key": "k",
      description: "d",
    });
    expect(prefFallback).toEqual({
      ok: false,
      status: 502,
      error: null,
      message: "Не удалось проверить доступ по SSH и права установки.",
      networkError: false,
    });

    // Network failure on preflightServer
    fetchMock.mockRejectedValueOnce(new TypeError("net down"));
    const prefNet = await client.preflightServer({
      "conn-ip": "10.0.0.1",
      "conn-user": "ops",
      "conn-ssh-key": "k",
      description: "d",
    });
    expect(prefNet.ok).toBe(false);
    if (!prefNet.ok) {
      expect(prefNet.message).toBe("Не удалось связаться с сервером для проверки доступа.");
      expect(prefNet.networkError).toBe(true);
    }

    // deleteServer server message extraction + fallback network message
    fetchMock.mockResolvedValueOnce(
      jsonResponse(404, { code: "server_not_found", message: "Сервер уже удалён" }),
    );
    const del404 = await client.deleteServer("srv-1");
    expect(del404.ok).toBe(false);
    if (!del404.ok) {
      expect(del404.status).toBe(404);
      expect(del404.message).toBe("Сервер уже удалён");
    }

    fetchMock.mockRejectedValueOnce(new Error("down"));
    const delNet = await client.deleteServer("srv-1");
    expect(delNet.ok).toBe(false);
    if (!delNet.ok) {
      expect(delNet.message).toBe("Не удалось удалить запись сервера. Проверьте соединение.");
      expect(delNet.networkError).toBe(true);
    }

    // listSessions, createSession, getSession, sendSessionInput, sendFeedback fallback & network parity
    const cases: Array<{
      run: () => Promise<{ ok: boolean; message?: string; networkError?: boolean }>;
      httpFallback: string;
      netFallback: string;
    }> = [
      {
        run: () => client.listSessions(),
        httpFallback: "Не удалось загрузить список чатов.",
        netFallback: "Не удалось загрузить список чатов. Проверьте соединение.",
      },
      {
        run: () => client.createSession({ command_id: "c1", mode: "work" }),
        httpFallback: "Не удалось создать чат.",
        netFallback: "Не удалось создать чат. Проверьте соединение.",
      },
      {
        run: () => client.getSession("sess-1"),
        httpFallback: "Не удалось загрузить состояние чата.",
        netFallback: "Не удалось загрузить состояние чата. Проверьте соединение.",
      },
      {
        run: () =>
          client.sendSessionInput("sess-1", {
            command_id: "c2",
            input: { kind: "stop" },
          }),
        httpFallback: "Не удалось отправить команду в чат.",
        netFallback: "Не удалось отправить команду. Проверьте соединение и повторите.",
      },
      {
        run: () =>
          client.sendFeedback("sess-1", {
            command_id: "c3",
            message_id: "m1",
            rating: "up",
          }),
        httpFallback: "Не удалось отправить отзыв.",
        netFallback: "Не удалось отправить отзыв. Проверьте соединение и повторите.",
      },
    ];

    for (const c of cases) {
      fetchMock.mockResolvedValueOnce(new Response("", { status: 500 }));
      const httpErr = await c.run();
      expect(httpErr.ok).toBe(false);
      expect(httpErr.message).toBe(c.httpFallback);
      expect(httpErr.networkError).toBe(false);

      fetchMock.mockRejectedValueOnce(new TypeError("network"));
      const netErr = await c.run();
      expect(netErr.ok).toBe(false);
      expect(netErr.message).toBe(c.netFallback);
      expect(netErr.networkError).toBe(true);
    }
  });
});
