import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { App } from "../App";
import type { ServerDetailResponse, ServerListItem, SessionSnapshotResponse } from "../api/types";
import { ReplaceChatModal } from "../components/AddServerFormView";
import { normalizeClientIp } from "../utils/ip";
import {
  createDeferred,
  createMockBackend,
  jsonResponse,
} from "./testUtils";

const SAME_NAME_SERVERS: ServerListItem[] = [
  { server_id: "srv+A?#1", server_name: "Бухгалтерия", ip: "10.0.1.5" },
  { server_id: "srv+B?#2", server_name: "Бухгалтерия", ip: "10.0.1.6" },
];

const SAME_NAME_DETAILS: Record<string, ServerDetailResponse> = {
  "srv+A?#1": {
    server_name: "Бухгалтерия",
    ip: "10.0.1.5",
    short_desc: "Основной сервер 1С бухгалтерии",
    tags: ["host", "unsupported:1c"],
    tags_short_desc: {
      host: "Ubuntu 24.04, 16 ядер",
      "unsupported:1c": "Платформа 1С Предприятие",
    },
  },
  "srv+B?#2": {
    server_name: "Бухгалтерия",
    ip: "10.0.1.6",
    short_desc: "Резервный сервер бухгалтерии с PostgreSQL и Nginx",
    tags: ["host", "web", "unsupported:db"],
    tags_short_desc: {
      host: "Debian 12, 8 ядер",
      web: "Nginx для личного кабинета",
      "unsupported:db": "PostgreSQL 16 для баз бухгалтерии",
    },
  },
};

describe("IPv4 / IPv6 canonical normalizer", () => {
  it("matches U01 strict IPv4 and RFC 5952 IPv6 canonical compression rules", () => {
    expect(normalizeClientIp("10.0.1.5")).toBe("10.0.1.5");
    expect(normalizeClientIp("  0.0.0.0  ")).toBe("0.0.0.0");
    expect(normalizeClientIp("999.1.1.1")).toBeNull();
    expect(normalizeClientIp("01.2.3.4")).toBeNull();
    expect(normalizeClientIp("10.0.1")).toBeNull();

    expect(normalizeClientIp("2001:0db8:0000::0001")).toBe("2001:db8::1");
    expect(normalizeClientIp("2001:DB8:0:0:0:0:2:1")).toBe("2001:db8::2:1");
    expect(normalizeClientIp("2001:db8:0:1:1:1:1:1")).toBe("2001:db8:0:1:1:1:1:1");
    expect(normalizeClientIp("::1")).toBe("::1");
    expect(normalizeClientIp("fe80::1%eth0")).toBeNull();
    expect(normalizeClientIp("2001:db8:::1")).toBeNull();
  });
});

describe("U-P4 Servers, Detail Race Guards, Add Form & Replacement (U-P4-T07..U-P4-T12)", () => {
  it("U-P4-T07: same-name servers across all 4 chat states with delayed 200/404/500 stale-response protection & preserved session/wait_id", async () => {
    const scenarios: Array<{
      name: string;
      activeId: string | null;
      snapshot: SessionSnapshotResponse | null;
      firstResponseStatus: 200 | 404 | 500;
      expectedWaitId?: string;
    }> = [
      { name: "no-chat + delayed 200", activeId: null, snapshot: null, firstResponseStatus: 200 },
      {
        name: "open-question + delayed 404",
        activeId: "sess-q",
        snapshot: {
          session_id: "sess-q",
          mode: "work",
          cursor: 2,
          pending: { id: "wait-q-keep", kind: "question" },
          can_stop: true,
          current_status: null,
          events: [
            { seq: 1, data: { kind: "message", message_id: "u1", speaker: "user", text: "Проверь диски" } },
            { seq: 2, data: { kind: "question", wait_id: "wait-q-keep", text: "Какой хост?", options: [] } },
          ],
          closed: null,
        },
        firstResponseStatus: 404,
        expectedWaitId: "wait-q-keep",
      },
      {
        name: "open-card + delayed 500",
        activeId: "sess-card",
        snapshot: {
          session_id: "sess-card",
          mode: "add",
          cursor: 1,
          pending: { id: "wait-card-keep", kind: "card" },
          can_stop: true,
          current_status: null,
          events: [
            {
              seq: 1,
              data: {
                kind: "card",
                wait_id: "wait-card-keep",
                revision: 1,
                server_name: "acc-01",
                short_desc: "Микросервисы",
                tags: ["host", "docker"],
                tags_short_desc: { host: "Debian 12", docker: "Docker Engine" },
                consent_text: "Разрешите установку для host и docker.",
              },
            },
          ],
          closed: null,
        },
        firstResponseStatus: 500,
      },
      {
        name: "protected-install + delayed 200",
        activeId: "sess-inst",
        snapshot: {
          session_id: "sess-inst",
          mode: "add",
          cursor: 2,
          pending: null,
          can_stop: false,
          current_status: { kind: "status", text: "Устанавливаю логгеры…", can_stop: false },
          events: [],
          closed: null,
        },
        firstResponseStatus: 200,
      },
    ];

    for (const sc of scenarios) {
      const firstDeferred = createDeferred<Response>();
      const backend = createMockBackend({
        servers: SAME_NAME_SERVERS,
        serverDetails: SAME_NAME_DETAILS,
        registry: sc.activeId
          ? {
              active_session_id: sc.activeId,
              sessions: [
                {
                  session_id: sc.activeId,
                  mode: sc.snapshot!.mode,
                  title: sc.snapshot!.mode === "add" ? "Добавление сервера" : "Проверь диски",
                },
              ],
            }
          : { active_session_id: null, sessions: [] },
        snapshots: sc.activeId && sc.snapshot ? { [sc.activeId]: sc.snapshot } : {},
      });

      const encodedFirst = `/servers/${encodeURIComponent("srv+A?#1")}`;
      const encodedSecond = `/servers/${encodeURIComponent("srv+B?#2")}`;
      let detailCalls: string[] = [];

      backend.routeOverride = (method, url) => {
        if (method === "GET" && url === encodedFirst) {
          detailCalls.push(url);
          return firstDeferred.promise;
        }
        if (method === "GET" && url === encodedSecond) {
          detailCalls.push(url);
          return jsonResponse(200, SAME_NAME_DETAILS["srv+B?#2"]);
        }
        return undefined;
      };

      const cleanup = backend.install();
      let unmount: (() => void) | null = null;
      try {
        const user = userEvent.setup();
        ({ unmount } = render(
          <App
            initialView={
              sc.activeId
                ? { kind: "session", sessionId: sc.activeId, isArchiveView: false }
                : { kind: "new-chat" }
            }
          />,
        ));

        const sidebar = screen.getByRole("complementary", { name: "Навигация" });
        await user.click(within(sidebar).getByRole("button", { name: "Серверы" }));

        await waitFor(() => {
          expect(screen.getByText("10.0.1.5")).toBeInTheDocument();
          expect(screen.getByText("10.0.1.6")).toBeInTheDocument();
        });

        // Click first same-name server (`srv+A?#1` -> slow in-flight), go back to list, click second (`srv+B?#2`)
        await user.click(screen.getByText("10.0.1.5").closest("button")!);
        await user.click(screen.getByRole("button", { name: /К списку серверов/ }));
        await waitFor(() => {
          expect(screen.getByText("10.0.1.6")).toBeInTheDocument();
        });
        await user.click(screen.getByText("10.0.1.6").closest("button")!);

        await waitFor(() => {
          expect(
            screen.getByText("Резервный сервер бухгалтерии с PostgreSQL и Nginx"),
          ).toBeInTheDocument();
        });

        // Resolve the stale delayed response (200, 404, OR 500) for server 1 AFTER server 2 is already shown!
        firstDeferred.resolve(
          sc.firstResponseStatus === 200
            ? jsonResponse(200, SAME_NAME_DETAILS["srv+A?#1"])
            : sc.firstResponseStatus === 404
              ? jsonResponse(404, { code: "server_not_found" })
              : jsonResponse(500, { code: "server_read_failed" }),
        );
        await Promise.resolve();
        await new Promise((r) => setTimeout(r, 10));

        // Second server MUST still be displayed intact — stale 200/404/500 never hijacks the screen!
        expect(
          screen.getByText("Резервный сервер бухгалтерии с PostgreSQL и Nginx"),
        ).toBeInTheDocument();
        expect(screen.getByText("10.0.1.6")).toBeInTheDocument();
        expect(screen.getByText("Debian 12, 8 ядер")).toBeInTheDocument();
        expect(screen.getByText("Nginx для личного кабинета")).toBeInTheDocument();
        expect(screen.getByText("PostgreSQL 16 для баз бухгалтерии")).toBeInTheDocument();
        expect(screen.getByText("Обнаружен, не обслуживается")).toBeInTheDocument();
        // Raw server_id NEVER leaks into UI
        expect(document.body.textContent).not.toContain("srv+B?#2");
        expect(detailCalls).toEqual([encodedFirst, encodedSecond]);

        // Return to active chat if present -> exact same session & wait preserved, ZERO /input calls!
        if (sc.activeId) {
          const activeTitle = sc.snapshot!.mode === "add" ? "Добавление сервера" : "Проверь диски";
          await user.click(within(sidebar).getByRole("button", { name: activeTitle }));
          if (sc.expectedWaitId) {
            await waitFor(() => {
              expect(screen.getByRole("textbox", { name: "Ваш ответ" })).toBeInTheDocument();
            });
          } else if (sc.activeId === "sess-inst") {
            await waitFor(() => {
              expect(screen.getByText("Установка")).toBeInTheDocument();
            });
          }
          expect(backend.requests.filter((r) => r.url.endsWith("/input"))).toHaveLength(0);
        }
      } finally {
        unmount?.();
        cleanup();
      }
    }
  });

  it("U-P4-T08: empty list 200 [], unknown ID 404 -> back to refreshed list, and 500 on BOTH GETs with retry recovery (never 'Серверов пока нет' on 500)", async () => {
    const backend = createMockBackend();
    let listShouldFail = true;
    let detailMode: "500" | "200" | "404" = "500";

    backend.routeOverride = (method, url) => {
      if (method === "GET" && url === "/servers") {
        if (listShouldFail) {
          return jsonResponse(500, { code: "server_read_failed" });
        }
        return jsonResponse(200, backend.servers);
      }
      if (method === "GET" && url === "/servers/srv-1") {
        if (detailMode === "500") {
          return jsonResponse(500, { code: "server_read_failed" });
        }
        if (detailMode === "404") {
          return jsonResponse(404, { code: "server_not_found" });
        }
        return jsonResponse(200, {
          server_name: "web-01",
          ip: "10.0.1.12",
          short_desc: "Основной сайт",
          tags: ["host", "web"],
          tags_short_desc: { host: "Ubuntu 24.04", web: "Nginx" },
        });
      }
      return undefined;
    };

    const cleanup = backend.install();
    try {
      const user = userEvent.setup();
      render(<App initialView={{ kind: "servers" }} />);

      // 1. 500 on GET /servers -> shows role="alert" + "Повторить", NEVER "Серверов пока нет"!
      await waitFor(() => {
        expect(screen.getByRole("alert")).toBeInTheDocument();
      });
      expect(screen.queryByText("Серверов пока нет")).toBeNull();

      // 2. Recover DB returning 200 [] -> NOW shows "Серверов пока нет"!
      listShouldFail = false;
      backend.servers = [];
      await user.click(screen.getByRole("button", { name: "Повторить" }));
      await waitFor(() => {
        expect(screen.getByText("Серверов пока нет")).toBeInTheDocument();
      });

      // 3. Seed one server, open detail with 500 -> error + retry -> recovers to 200!
      backend.servers = [{ server_id: "srv-1", server_name: "web-01", ip: "10.0.1.12" }];
      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      await user.click(within(sidebar).getByRole("button", { name: "Серверы" }));
      await waitFor(() => {
        expect(screen.getByText("web-01")).toBeInTheDocument();
      });

      await user.click(screen.getByText("web-01").closest("button")!);
      await waitFor(() => {
        expect(screen.getByRole("alert")).toBeInTheDocument();
      });
      expect(screen.queryByText("Сервера нет в списке")).toBeNull();

      detailMode = "200";
      await user.click(screen.getByRole("button", { name: "Повторить" }));
      await waitFor(() => {
        expect(screen.getByText("Основной сайт")).toBeInTheDocument();
      });

      // 4. Open again when server returns 404 -> "Сервера нет в списке" + "Вернуться к списку" refreshes list!
      detailMode = "404";
      backend.servers = []; // Deleted on server
      await user.click(screen.getByRole("button", { name: /К списку серверов/ }));
      // Force direct open of now-missing ID via another route: temporarily put stale item in list first
      backend.servers = [{ server_id: "srv-1", server_name: "web-01", ip: "10.0.1.12" }];
      await user.click(within(sidebar).getByRole("button", { name: "Серверы" }));
      await waitFor(() => {
        expect(screen.getByText("web-01")).toBeInTheDocument();
      });
      // Now remove on server before clicking -> GET /servers/srv-1 returns 404
      backend.servers = [];
      await user.click(screen.getByText("web-01").closest("button")!);

      await waitFor(() => {
        expect(screen.getByText("Сервера нет в списке")).toBeInTheDocument();
      });
      await user.click(screen.getByRole("button", { name: /Вернуться к списку/ }));
      await waitFor(() => {
        expect(screen.getByText("Серверов пока нет")).toBeInTheDocument();
      });
    } finally {
      cleanup();
    }
  });

  it("U-P4-T09: Add Form ordered local validation, IPv6 duplicate blocked locally, parallel 409 preflight, delete -> freed IP passes fresh preflight", async () => {
    const backend = createMockBackend({
      servers: [
        { server_id: "srv-v6", server_name: "ipv6-box", ip: "2001:db8::1" },
      ],
    });

    let parallelDupServer: ServerListItem | null = {
      server_id: "srv-par",
      server_name: "parallel-web",
      ip: "10.0.9.9",
    };
    const preflightCalls: unknown[] = [];

    backend.routeOverride = (method, url, body) => {
      if (method === "POST" && url === "/servers/preflight") {
        preflightCalls.push(body);
        const req = body as { "conn-ip": string; "conn-user": string };
        if (parallelDupServer && req["conn-ip"] === parallelDupServer.ip) {
          // Parallel duplicate added after initial list load -> server returns 409!
          if (!backend.servers.some((s) => s.server_id === parallelDupServer!.server_id)) {
            backend.servers.push(parallelDupServer);
          }
          return jsonResponse(409, {
            code: "duplicate_ip",
            message: "Сервер с таким IP-адресом уже добавлен в список.",
          });
        }
        return jsonResponse(200, {
          admission_id: "adm-freed-1",
          operation_id: "op-freed-1",
          ip: req["conn-ip"],
          user: req["conn-user"],
        });
      }
      if (method === "DELETE" && url === "/servers/srv-par") {
        parallelDupServer = null;
        backend.servers = backend.servers.filter((s) => s.server_id !== "srv-par");
        return jsonResponse(200, {
          server_id: "srv-par",
          server_name: "parallel-web",
          ip: "10.0.9.9",
          host_reachable: true,
          cleanup_outcome: "cleaned",
          residual: [],
          warning: null,
        });
      }
      if (method === "POST" && url === "/sessions") {
        backend.registry = {
          active_session_id: "sess-add-freed",
          sessions: [{ session_id: "sess-add-freed", mode: "add", title: "Добавление сервера" }],
        };
        backend.snapshots["sess-add-freed"] = {
          session_id: "sess-add-freed",
          mode: "add",
          cursor: 1,
          pending: null,
          can_stop: true,
          current_status: { kind: "status", text: "Осматриваю сервер…", can_stop: true },
          events: [],
          closed: null,
        };
        return jsonResponse(200, { session_id: "sess-add-freed", cursor: 1 });
      }
      return undefined;
    };

    const cleanup = backend.install();
    try {
      const user = userEvent.setup();
      render(<App initialView={{ kind: "add-server" }} />);

      const ipInput = screen.getByRole("textbox", { name: "IP-адрес" });
      const userInput = screen.getByRole("textbox", { name: "Пользователь SSH" });
      const keyInput = screen.getByRole("textbox", { name: "SSH-ключ" });
      const descInput = screen.getByRole("textbox", { name: "Описание сервера" });

      // Ensure SSH key is a multiline textarea, NOT <input type="password">!
      expect(keyInput.tagName).toBe("TEXTAREA");

      // Wait for initial GET /servers to populate known IPv6 list
      await waitFor(() => {
        expect(backend.requests.some((r) => r.method === "GET" && r.url === "/servers")).toBe(true);
      });

      // 1. Invalid IPs -> aria-invalid + focus on IP input, 0 preflight calls
      for (const badIp of ["999.1.1.1", "01.2.3.4", "fe80::1%eth0"]) {
        await user.clear(ipInput);
        await user.type(ipInput, badIp);
        await user.click(screen.getByRole("button", { name: /Проверить/ }));
        expect(ipInput).toHaveAttribute("aria-invalid", "true");
        expect(document.activeElement).toBe(ipInput);
        expect(screen.getByRole("alert")).toBeInTheDocument();
        expect(preflightCalls).toHaveLength(0);
      }

      // 2. Known duplicate IPv6 in non-compressed form (`2001:0db8:0000::0001` == `2001:db8::1`) with DIFFERENT SSH user -> blocked locally!
      await user.clear(ipInput);
      await user.type(ipInput, "2001:0db8:0000::0001");
      await user.type(userInput, "another-user");
      await user.click(screen.getByRole("button", { name: /Проверить/ }));
      expect(ipInput).toHaveAttribute("aria-invalid", "true");
      expect(document.activeElement).toBe(ipInput);
      expect(screen.getByRole("alert")).toHaveTextContent(/уже есть в списке/i);
      expect(preflightCalls).toHaveLength(0);

      // 3. Empty fields checked strictly in order: user -> key -> description
      await user.clear(ipInput);
      await user.type(ipInput, "10.0.9.9");
      await user.clear(userInput);
      await user.click(screen.getByRole("button", { name: /Проверить/ }));
      expect(userInput).toHaveAttribute("aria-invalid", "true");
      expect(document.activeElement).toBe(userInput);

      await user.type(userInput, "ops");
      await user.click(screen.getByRole("button", { name: /Проверить/ }));
      expect(keyInput).toHaveAttribute("aria-invalid", "true");
      expect(document.activeElement).toBe(keyInput);

      fireEvent.input(keyInput, { target: { value: "-----BEGIN OPENSSH PRIVATE KEY-----\nLINE1\n-----END OPENSSH PRIVATE KEY-----" } });
      await user.click(screen.getByRole("button", { name: /Проверить/ }));
      expect(descInput).toHaveAttribute("aria-invalid", "true");
      expect(document.activeElement).toBe(descInput);

      // 4. Parallel duplicate added after initial list load -> server returns 409 displayed on form!
      await user.type(descInput, "Веб-сервер");
      await user.click(screen.getByRole("button", { name: /Проверить/ }));
      await waitFor(() => {
        expect(screen.getByRole("alert")).toHaveTextContent(
          "Сервер с таким IP-адресом уже добавлен в список.",
        );
      });
      expect(ipInput).toHaveAttribute("aria-invalid", "true");
      expect(preflightCalls).toHaveLength(1);

      // 5. Navigate to Servers, delete parallel duplicate `10.0.9.9`, return to Add form -> fresh preflight succeeds (200)!
      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      await user.click(within(sidebar).getByRole("button", { name: "Серверы" }));
      await waitFor(() => {
        expect(screen.getByText("10.0.9.9")).toBeInTheDocument();
      });
      await user.click(
        screen.getByRole("button", { name: "Удалить сервер parallel-web (10.0.9.9)" }),
      );
      await user.click(screen.getByRole("button", { name: "Да" }));
      await waitFor(() => {
        expect(screen.queryByText("10.0.9.9")).toBeNull();
      });

      await user.click(within(sidebar).getByRole("button", { name: "Добавить сервер" }));
      // Non-secret fields were preserved in tab draft; re-enter SSH key (never persisted in draft!)
      const keyInput2 = screen.getByRole("textbox", { name: "SSH-ключ" });
      expect((keyInput2 as HTMLTextAreaElement).value).toBe("");
      fireEvent.input(keyInput2, {
        target: { value: "-----BEGIN OPENSSH PRIVATE KEY-----\nFREED\n-----END OPENSSH PRIVATE KEY-----" },
      });
      await user.click(screen.getByRole("button", { name: /Проверить/ }));

      await waitFor(() => {
        expect(screen.getByText("Данные отправленной формы")).toBeInTheDocument();
      });
      expect(preflightCalls).toHaveLength(2);
    } finally {
      cleanup();
    }
  });

  it("U-P4-T11: cancel replace + edit triggers FRESH preflight (old admission_id never reused), multiline key intact, 'Скрыт' in add chat, zero canary leaks", async () => {
    const CANARY_KEY =
      "-----BEGIN OPENSSH PRIVATE KEY-----\nCANARY-LINE-1-SECRET-999\nCANARY-LINE-2-MULTILINE\n-----END OPENSSH PRIVATE KEY-----";

    const backend = createMockBackend({
      registry: {
        active_session_id: "sess-work-old",
        sessions: [{ session_id: "sess-work-old", mode: "work", title: "Старый рабочий чат" }],
      },
      snapshots: {
        "sess-work-old": {
          session_id: "sess-work-old",
          mode: "work",
          cursor: 1,
          pending: { id: "w-old", kind: "prompt" },
          can_stop: true,
          current_status: null,
          events: [],
          closed: null,
        },
      },
    });

    const preflightBodies: Array<Record<string, unknown>> = [];
    const createBodies: Array<Record<string, unknown>> = [];
    let admCounter = 0;

    backend.routeOverride = (method, url, body) => {
      if (method === "POST" && url === "/servers/preflight") {
        admCounter += 1;
        const req = body as Record<string, unknown>;
        preflightBodies.push(req);
        return jsonResponse(200, {
          admission_id: `adm-fresh-${String(admCounter)}`,
          operation_id: `op-${String(admCounter)}`,
          ip: req["conn-ip"],
          user: req["conn-user"],
        });
      }
      if (method === "POST" && url === "/sessions") {
        const req = body as Record<string, unknown>;
        createBodies.push(req);
        const sid = `sess-add-${String(createBodies.length)}`;
        backend.registry = {
          active_session_id: sid,
          sessions: [
            { session_id: sid, mode: "add", title: "Добавление сервера" },
            ...backend.registry.sessions,
          ],
        };
        backend.snapshots[sid] = {
          session_id: sid,
          mode: "add",
          cursor: 1,
          pending: null,
          can_stop: true,
          current_status: { kind: "status", text: "Осматриваю сервер…", can_stop: true },
          events: [],
          closed: null,
        };
        return jsonResponse(200, { session_id: sid, cursor: 1 });
      }
      return undefined;
    };

    const cleanup = backend.install();
    try {
      const user = userEvent.setup();
      render(<App initialView={{ kind: "add-server" }} />);

      await waitFor(() => {
        expect(backend.requests.some((r) => r.method === "GET" && r.url === "/sessions")).toBe(true);
      });

      const ipInput = screen.getByRole("textbox", { name: "IP-адрес" });
      const userInput = screen.getByRole("textbox", { name: "Пользователь SSH" });
      const keyInput = screen.getByRole("textbox", { name: "SSH-ключ" });
      const descInput = screen.getByRole("textbox", { name: "Описание сервера" });

      await user.type(ipInput, "10.0.1.5");
      await user.type(userInput, "ops");
      fireEvent.input(keyInput, { target: { value: CANARY_KEY } });
      await user.type(descInput, "Сервер 1С, ночные копии в /backup.");

      // First preflight -> opens replacement modal (`adm-fresh-1`)
      await user.click(screen.getByRole("button", { name: "Проверить доступ" }));
      await waitFor(() => {
        expect(screen.getByRole("alertdialog")).toBeInTheDocument();
      });
      expect(screen.getByText("Прервать текущий чат?")).toBeInTheDocument();
      expect(document.activeElement).toBe(
        within(screen.getByRole("alertdialog")).getByRole("button", { name: "Отмена" }),
      );

      // Cancel replacement modal -> modifies form -> MUST trigger FRESH preflight (`adm-fresh-2`), NEVER reuse `adm-fresh-1`!
      await user.click(
        within(screen.getByRole("alertdialog")).getByRole("button", { name: "Отмена" }),
      );
      expect(screen.queryByRole("alertdialog")).toBeNull();

      await user.type(descInput, " Уточнение.");
      await user.click(screen.getByRole("button", { name: "Проверить доступ" }));
      await waitFor(() => {
        expect(screen.getByRole("alertdialog")).toBeInTheDocument();
      });
      expect(preflightBodies).toHaveLength(2);
      // Multiline SSH key preserved byte-for-byte with `\n`!
      expect(preflightBodies[1]!["conn-ssh-key"]).toBe(CANARY_KEY);

      // Confirm replacement -> uses ONLY `adm-fresh-2`, sends ZERO `prompt` input!
      await user.click(screen.getByRole("button", { name: "Прервать и добавить" }));
      await waitFor(() => {
        expect(screen.getByText("Данные отправленной формы")).toBeInTheDocument();
      });

      expect(createBodies).toHaveLength(1);
      expect(createBodies[0]).toMatchObject({
        mode: "add",
        admission_id: "adm-fresh-2",
        replace_session_id: "sess-work-old",
      });
      expect(backend.requests.filter((r) => r.url.endsWith("/input"))).toHaveLength(0);

      // Local summary displays lock + "Скрыт", and canary is 100% ABSENT from DOM & browser storage!
      expect(screen.getByText("Скрыт")).toBeInTheDocument();
      expect(screen.getByText("10.0.1.5")).toBeInTheDocument();
      expect(document.body.innerHTML).not.toContain("CANARY-LINE-1-SECRET-999");
      expect(document.body.innerHTML).not.toContain("CANARY-LINE-2-MULTILINE");
      expect(JSON.stringify(window.localStorage)).not.toContain("CANARY-LINE");
      expect(JSON.stringify(window.sessionStorage)).not.toContain("CANARY-LINE");

      // Also exercise S06 (`10.0.1.12`) and S07 (`10.0.1.7`) add forms with distinct multiline canary keys
      for (const [label, ip, desc] of [
        ["S06", "10.0.1.12", "Основной сайт компании на nginx и Docker."],
        ["S07", "10.0.1.7", "Микросервисы бухгалтерии в Docker."],
      ] as const) {
        const keyForForm = `-----BEGIN OPENSSH PRIVATE KEY-----\nCANARY-${label}-LINE1\nCANARY-${label}-LINE2\n-----END OPENSSH PRIVATE KEY-----`;
        const sidebar = screen.getByRole("complementary", { name: "Навигация" });
        await user.click(within(sidebar).getByRole("button", { name: "Добавить сервер" }));

        await user.type(screen.getByRole("textbox", { name: "IP-адрес" }), ip);
        await user.type(screen.getByRole("textbox", { name: "Пользователь SSH" }), "ops");
        fireEvent.input(screen.getByRole("textbox", { name: "SSH-ключ" }), {
          target: { value: keyForForm },
        });
        await user.type(screen.getByRole("textbox", { name: "Описание сервера" }), desc);

        await user.click(screen.getByRole("button", { name: "Проверить доступ" }));
        await waitFor(() => {
          expect(screen.getByRole("alertdialog")).toBeInTheDocument();
        });
        await user.click(screen.getByRole("button", { name: "Прервать и добавить" }));
        await waitFor(() => {
          expect(screen.getByText(ip)).toBeInTheDocument();
        });
        expect(screen.getByText("Скрыт")).toBeInTheDocument();
        expect(preflightBodies[preflightBodies.length - 1]!["conn-ssh-key"]).toBe(keyForForm);
        expect(document.body.innerHTML).not.toContain(`CANARY-${label}-LINE1`);
      }

      // Zero `prompt` inputs sent across all S04, S06, S07 add sessions!
      expect(backend.requests.filter((r) => r.url.endsWith("/input"))).toHaveLength(0);
    } finally {
      cleanup();
    }
  });

  it("Invariant 1: background session completion never hijacks current screen (Servers stays visible while registry & list refresh)", async () => {
    const { MockEventSource } = await import("./testUtils");
    const { act } = await import("@testing-library/react");

    const backend = createMockBackend({
      servers: [{ server_id: "srv-1", server_name: "web-01", ip: "10.0.1.12" }],
      registry: {
        active_session_id: "sess-bg-add",
        sessions: [{ session_id: "sess-bg-add", mode: "add", title: "Добавление сервера" }],
      },
      snapshots: {
        "sess-bg-add": {
          session_id: "sess-bg-add",
          mode: "add",
          cursor: 2,
          pending: null,
          can_stop: false,
          current_status: { kind: "status", text: "Устанавливаю логгеры…", can_stop: false },
          events: [],
          closed: null,
        },
      },
    });

    const cleanup = backend.install();
    try {
      const user = userEvent.setup();
      render(<App initialView={{ kind: "servers" }} />);

      await waitFor(() => {
        expect(screen.getByRole("heading", { name: "Серверы" })).toBeInTheDocument();
        expect(MockEventSource.instances).toHaveLength(1);
      });

      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      expect(within(sidebar).getByText("Текущий чат")).toBeInTheDocument();

      // Background add session finishes with `added` and commits new server `srv-2`
      backend.servers = [
        { server_id: "srv-1", server_name: "web-01", ip: "10.0.1.12" },
        { server_id: "srv-2", server_name: "acc-01", ip: "10.0.1.7" },
      ];
      backend.registry = {
        active_session_id: null,
        sessions: [{ session_id: "sess-bg-add", mode: "add", title: "Добавление сервера" }],
      };
      backend.snapshots["sess-bg-add"] = {
        ...backend.snapshots["sess-bg-add"]!,
        cursor: 4,
        can_stop: false,
        current_status: null,
        closed: { kind: "closed", reason: "added" },
      };

      act(() => {
        MockEventSource.instances[0]!.emit(3, {
          kind: "message",
          message_id: "m-added",
          speaker: "system",
          text: "Сервер acc-01 добавлен. Логгеры установлены.",
        });
        MockEventSource.instances[0]!.emit(4, { kind: "closed", reason: "added" });
      });

      // Screen MUST remain on "Серверы" (NO navigation hijack!), new server appears, and "Текущий чат" disappears!
      await waitFor(() => {
        expect(screen.getByText("acc-01")).toBeInTheDocument();
        expect(within(sidebar).queryByText("Текущий чат")).toBeNull();
      });
      expect(screen.getByRole("heading", { name: "Серверы" })).toBeInTheDocument();
      // Opening archived add session does NOT show "Данные отправленной формы"
      await user.click(within(sidebar).getByRole("button", { name: "Добавление сервера" }));
      await waitFor(() => {
        expect(screen.getByText("Архив чата")).toBeInTheDocument();
      });
      expect(screen.queryByText("Данные отправленной формы")).toBeNull();
    } finally {
      cleanup();
    }
  });

  it("U-P4-T12: cancel & confirm inline and modal replacements, 409 on swapped active chat before confirm, and protected install disables Stop/replace/both Add entry points", async () => {
    // Part A: Inline replacement cancel & 409 when active chat swapped before confirm
    const backend = createMockBackend({
      registry: {
        active_session_id: "sess-A",
        sessions: [{ session_id: "sess-A", mode: "work", title: "Чат A" }],
      },
      snapshots: {
        "sess-A": {
          session_id: "sess-A",
          mode: "work",
          cursor: 1,
          pending: { id: "w-a", kind: "prompt" },
          can_stop: true,
          current_status: null,
          events: [{ seq: 1, data: { kind: "message", message_id: "m-a", speaker: "user", text: "Чат A" } }],
          closed: null,
        },
        "sess-B": {
          session_id: "sess-B",
          mode: "work",
          cursor: 1,
          pending: { id: "w-b", kind: "prompt" },
          can_stop: true,
          current_status: null,
          events: [{ seq: 1, data: { kind: "message", message_id: "m-b", speaker: "user", text: "Чат B" } }],
          closed: null,
        },
      },
    });

    let activeSwappedToB = false;
    backend.routeOverride = (method, url, body) => {
      if (method === "POST" && url === "/sessions") {
        const req = body as { replace_session_id?: string };
        if (activeSwappedToB && req.replace_session_id === "sess-A") {
          backend.registry = {
            active_session_id: "sess-B",
            sessions: [
              { session_id: "sess-B", mode: "work", title: "Чат B" },
              { session_id: "sess-A", mode: "work", title: "Чат A" },
            ],
          };
          return jsonResponse(409, {
            code: "replace_session_mismatch",
            message: "Активный чат изменился. Подтвердите замену снова.",
          });
        }
        // Confirmed replacement of sess-B -> closes sess-B with `new_chat`
        backend.registry = {
          active_session_id: "sess-C",
          sessions: [
            { session_id: "sess-C", mode: "work", title: "Новый чат" },
            { session_id: "sess-B", mode: "work", title: "Чат B" },
            { session_id: "sess-A", mode: "work", title: "Чат A" },
          ],
        };
        backend.snapshots["sess-B"] = {
          ...backend.snapshots["sess-B"]!,
          cursor: 2,
          pending: null,
          can_stop: false,
          closed: { kind: "closed", reason: "new_chat" },
        };
        backend.snapshots["sess-C"] = {
          session_id: "sess-C",
          mode: "work",
          cursor: 0,
          pending: { id: "w-c", kind: "prompt" },
          can_stop: true,
          current_status: null,
          events: [],
          closed: null,
        };
        return jsonResponse(200, { session_id: "sess-C", cursor: 0 });
      }
      if (method === "POST" && url === "/sessions/sess-C/input") {
        backend.snapshots["sess-C"] = {
          ...backend.snapshots["sess-C"]!,
          cursor: 1,
          pending: null,
          events: [{ seq: 1, data: { kind: "message", message_id: "mc1", speaker: "user", text: "Новый вопрос" } }],
        };
        return jsonResponse(200, { session_id: "sess-C", cursor: 1 });
      }
      return undefined;
    };

    const cleanup = backend.install();
    let unmountA: (() => void) | null = null;
    try {
      const user = userEvent.setup();
      ({ unmount: unmountA } = render(<App initialView={{ kind: "new-chat" }} />));

      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      await waitFor(() => {
        expect(within(sidebar).getByText("Чат A")).toBeInTheDocument();
      });

      const composer = screen.getByRole("textbox", { name: "Вопрос о серверах" });
      await user.type(composer, "Новый вопрос");
      await user.click(screen.getByRole("button", { name: "Отправить вопрос" }));

      // Inline warning appears; Escape dismisses keeping active chat A
      await waitFor(() => {
        expect(screen.getByText(/Открыт чат «Чат A»/)).toBeInTheDocument();
      });
      fireEvent.keyDown(document, { key: "Escape" });
      expect(screen.queryByText(/Открыт чат «Чат A»/)).toBeNull();
      expect(backend.requests.filter((r) => r.method === "POST")).toHaveLength(0);

      // Re-open inline warning, swap active chat to B on server before confirm -> 409 refreshes registry without sending input to B!
      await user.click(screen.getByRole("button", { name: "Отправить вопрос" }));
      activeSwappedToB = true;
      await user.click(screen.getByRole("button", { name: "Прервать и отправить" }));

      await waitFor(() => {
        expect(within(sidebar).getByText("Чат B")).toBeInTheDocument();
      });
      expect(backend.requests.filter((r) => r.url.endsWith("/input"))).toHaveLength(0);

      // Now confirm replacing the newly shown active chat B -> succeeds & closes B with `new_chat`!
      await user.click(screen.getByRole("button", { name: "Отправить вопрос" }));
      await waitFor(() => {
        expect(screen.getByText(/Открыт чат «Чат B»/)).toBeInTheDocument();
      });
      await user.click(screen.getByRole("button", { name: "Прервать и отправить" }));
      await waitFor(() => {
        expect(backend.snapshots["sess-B"]!.closed?.reason).toBe("new_chat");
      });
    } finally {
      unmountA?.();
      cleanup();
    }

    // Part B: Protected installation snapshot -> Stop, replacement, and BOTH `Добавить сервер` entry points disabled/blocked!
    const installBackend = createMockBackend({
      registry: {
        active_session_id: "sess-install",
        sessions: [{ session_id: "sess-install", mode: "add", title: "Добавление сервера" }],
      },
      snapshots: {
        "sess-install": {
          session_id: "sess-install",
          mode: "add",
          cursor: 3,
          pending: null,
          can_stop: false,
          current_status: { kind: "status", text: "Устанавливаю логгеры…", can_stop: false },
          events: [],
          closed: null,
        },
      },
    });
    const cleanupInst = installBackend.install();
    try {
      const user = userEvent.setup();
      render(
        <App initialView={{ kind: "session", sessionId: "sess-install", isArchiveView: false }} />,
      );

      await waitFor(() => {
        expect(screen.getByText("Установка")).toBeInTheDocument();
      });
      // 1. Stop button absent during protected install
      expect(screen.queryByRole("button", { name: "Остановить" })).toBeNull();

      // 2. Sidebar "Добавить сервер" disabled
      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      expect(within(sidebar).getByRole("button", { name: "Добавить сервер" })).toBeDisabled();

      // 3. Servers page "Добавить сервер" ALSO disabled
      await user.click(within(sidebar).getByRole("button", { name: "Серверы" }));
      await waitFor(() => {
        expect(screen.getByRole("heading", { name: "Серверы" })).toBeInTheDocument();
      });
      const main = screen.getByRole("main");
      expect(within(main).getByRole("button", { name: "Добавить сервер" })).toBeDisabled();

      // 4. New Chat blocks replacement — shows ONLY "Открыть чат", NO "Прервать и отправить"!
      await user.click(within(sidebar).getByRole("button", { name: "Новый чат" }));
      await user.type(screen.getByRole("textbox", { name: "Вопрос о серверах" }), "Новый запрос");
      await user.click(screen.getByRole("button", { name: "Отправить вопрос" }));
      await waitFor(() => {
        expect(screen.getByText(/Сейчас устанавливаются логгеры/)).toBeInTheDocument();
      });
      expect(screen.getByRole("button", { name: /Открыть чат/ })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Прервать и отправить" })).toBeNull();
    } finally {
      cleanupInst();
    }
  });

  it("WB-07: ReplaceChatModal blocks Escape and backdrop dismissal while confirming is true", () => {
    const onCancel = vi.fn();
    const onConfirm = vi.fn();
    const pending = {
      admissionId: "adm-1",
      ip: "192.0.2.50",
      user: "ops",
      description: "Тестовый сервер",
      targetReplaceSessionId: "sess-active-1",
      targetTitle: "Текущий чат",
      createCommandId: "cmd-create-1",
    };

    const { rerender, container } = render(
      <ReplaceChatModal
        pending={pending}
        confirming={true}
        onCancel={onCancel}
        onConfirm={onConfirm}
      />,
    );

    fireEvent.keyDown(document, { key: "Escape" });
    const backdrop = container.querySelector(".registry-shade");
    expect(backdrop).not.toBeNull();
    fireEvent.click(backdrop!);
    expect(onCancel).not.toHaveBeenCalled();

    rerender(
      <ReplaceChatModal
        pending={pending}
        confirming={false}
        onCancel={onCancel}
        onConfirm={onConfirm}
      />,
    );

    fireEvent.keyDown(document, { key: "Escape" });
    expect(onCancel).toHaveBeenCalledTimes(1);
    fireEvent.click(backdrop!);
    expect(onCancel).toHaveBeenCalledTimes(2);
  });
});
