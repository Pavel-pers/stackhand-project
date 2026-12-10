import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { StackhandApiClient } from "../api/client";
import type { CloseReason, DeleteServerResponse, SessionSnapshotResponse } from "../api/types";
import {
  MockEventSource,
  createDeferred,
  createMockBackend,
  jsonResponse,
} from "./testUtils";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const ALL_12_CLOSE_REASONS: readonly CloseReason[] = [
  "added",
  "deny",
  "last_card",
  "install_failed",
  "inspection_access_lost",
  "answer_limit",
  "question_limit",
  "tool_limit",
  "model_limit",
  "stopped",
  "new_chat",
  "internal_error",
];

describe("U-P6 Server Deletion UX & Complete §2.2 Public Outcomes (U-P6-T01..T04, T07..T09, T11, T13, T17)", () => {
  it("U-P6-T01: two same-name tiles -> modal shows exact IP, traps focus, cancels on Нет/Escape/backdrop & restores focus with 0 DELETEs", async () => {
    const user = userEvent.setup();
    const backend = createMockBackend({
      servers: [
        { server_id: "srv-dup-1", server_name: "Бухгалтерия", ip: "10.0.1.10" },
        { server_id: "srv-dup-2", server_name: "Бухгалтерия", ip: "10.0.1.20" },
      ],
    });
    const uninstall = backend.install();
    try {
      render(<App apiClient={new StackhandApiClient("")} initialView={{ kind: "servers" }} />);

      const delBtn1 = await screen.findByRole("button", {
        name: "Удалить сервер Бухгалтерия (10.0.1.10)",
      });
      const delBtn2 = screen.getByRole("button", {
        name: "Удалить сервер Бухгалтерия (10.0.1.20)",
      });
      expect(delBtn1).toBeInTheDocument();
      expect(delBtn2).toBeInTheDocument();

      // 1. Open on second tile -> verify exact IP, initial focus on safe "Нет", and Tab/Shift+Tab trap.
      await user.click(delBtn2);
      const dialog = screen.getByRole("alertdialog");
      expect(within(dialog).getByText("Удалить сервер Бухгалтерия?")).toBeInTheDocument();
      expect(within(dialog).getByText("IP-адрес 10.0.1.20")).toBeInTheDocument();

      const noBtn = within(dialog).getByRole("button", { name: "Нет" });
      const yesBtn = within(dialog).getByRole("button", { name: "Да" });
      expect(document.activeElement).toBe(noBtn);

      await user.tab();
      expect(document.activeElement).toBe(yesBtn);
      await user.tab();
      expect(document.activeElement).toBe(noBtn);
      await user.tab({ shift: true });
      expect(document.activeElement).toBe(yesBtn);

      // Cancel via "Нет" -> focus returns to exact tile's "Удалить" button!
      await user.click(noBtn);
      await waitFor(() => {
        expect(screen.queryByRole("alertdialog")).toBeNull();
      });
      await waitFor(() => {
        expect(document.activeElement).toBe(
          screen.getByRole("button", { name: "Удалить сервер Бухгалтерия (10.0.1.20)" }),
        );
      });

      // 2. Re-open on second tile -> cancel via Escape -> focus returns!
      await user.click(
        screen.getByRole("button", { name: "Удалить сервер Бухгалтерия (10.0.1.20)" }),
      );
      expect(screen.getByRole("alertdialog")).toBeInTheDocument();
      await user.keyboard("{Escape}");
      await waitFor(() => {
        expect(screen.queryByRole("alertdialog")).toBeNull();
      });
      await waitFor(() => {
        expect(document.activeElement).toBe(
          screen.getByRole("button", { name: "Удалить сервер Бухгалтерия (10.0.1.20)" }),
        );
      });

      // 3. Re-open on second tile -> cancel via backdrop click -> focus returns!
      await user.click(
        screen.getByRole("button", { name: "Удалить сервер Бухгалтерия (10.0.1.20)" }),
      );
      const shade = document.querySelector<HTMLElement>(".registry-shade");
      expect(shade).not.toBeNull();
      await user.click(shade!);
      await waitFor(() => {
        expect(screen.queryByRole("alertdialog")).toBeNull();
      });
      await waitFor(() => {
        expect(document.activeElement).toBe(
          screen.getByRole("button", { name: "Удалить сервер Бухгалтерия (10.0.1.20)" }),
        );
      });

      // ZERO DELETE requests and both tiles remain unchanged!
      expect(backend.requests.filter((r) => r.method === "DELETE")).toHaveLength(0);
      expect(screen.getByText("10.0.1.10")).toBeInTheDocument();
      expect(screen.getByText("10.0.1.20")).toBeInTheDocument();
    } finally {
      uninstall();
    }
  });

  it("U-P6-T02: during active question wait, rapid double-click on Да sends strictly ONE DELETE, preserves wait_id, shows toast", async () => {
    const user = userEvent.setup();
    const deleteGate = createDeferred<Response>();
    const activeQuestionSnap: SessionSnapshotResponse = {
      session_id: "sess-work-q",
      mode: "work",
      cursor: 2,
      pending: { id: "wait-q-99", kind: "question" },
      can_stop: true,
      current_status: null,
      events: [
        {
          seq: 1,
          data: {
            kind: "message",
            message_id: "m-u1",
            speaker: "user",
            text: "Проверь нагрузку бухгалтерии",
          },
        },
        {
          seq: 2,
          data: {
            kind: "question",
            wait_id: "wait-q-99",
            text: "Уточните сервер бухгалтерии?",
            options: ["Бухгалтерия (10.0.1.10)", "Бухгалтерия (10.0.1.20)"],
          },
        },
      ],
      closed: null,
    };

    const backend = createMockBackend({
      servers: [
        { server_id: "srv-1", server_name: "Бухгалтерия", ip: "10.0.1.10" },
        { server_id: "srv-2", server_name: "Бухгалтерия", ip: "10.0.1.20" },
      ],
      registry: {
        active_session_id: "sess-work-q",
        sessions: [
          {
            session_id: "sess-work-q",
            mode: "work",
            title: "Проверь нагрузку бухгалтерии",
          },
        ],
      },
      snapshots: {
        "sess-work-q": activeQuestionSnap,
      },
    });

    let deleteCalls = 0;
    backend.routeOverride = (method, url) => {
      if (method === "DELETE" && url === "/servers/srv-1") {
        deleteCalls += 1;
        return deleteGate.promise;
      }
      return undefined;
    };

    const uninstall = backend.install();
    try {
      render(<App apiClient={new StackhandApiClient("")} initialView={{ kind: "servers" }} />);

      const delBtn1 = await screen.findByRole("button", {
        name: "Удалить сервер Бухгалтерия (10.0.1.10)",
      });
      await user.click(delBtn1);

      const yesBtn = screen.getByRole("button", { name: "Да" });
      // Fire TWO clicks back-to-back in the same tick before React re-renders disabled state!
      fireEvent.click(yesBtn);
      fireEvent.click(yesBtn);

      expect(deleteCalls).toBe(1);
      await waitFor(() => {
        expect(screen.getByRole("button", { name: "Да" })).toBeDisabled();
      });

      // Escape & backdrop must NOT dismiss modal while DELETE is in flight.
      await user.keyboard("{Escape}");
      expect(screen.getByRole("alertdialog")).toBeInTheDocument();

      // Complete clean DELETE on backend.
      backend.servers = backend.servers.filter((s) => s.server_id !== "srv-1");
      const cleanRes: DeleteServerResponse = {
        server_id: "srv-1",
        server_name: "Бухгалтерия",
        ip: "10.0.1.10",
        host_reachable: true,
        cleanup_outcome: "cleaned",
        residual: [],
        warning: null,
      };
      deleteGate.resolve(jsonResponse(200, cleanRes));

      await waitFor(() => {
        expect(screen.queryByRole("alertdialog")).toBeNull();
      });
      expect(deleteCalls).toBe(1);
      expect(screen.queryByText("10.0.1.10")).toBeNull();
      expect(screen.getByText("10.0.1.20")).toBeInTheDocument();

      // Toast confirms clean delete.
      const toast = document.getElementById("toast");
      expect(toast).not.toBeNull();
      expect(toast).not.toHaveAttribute("hidden");
      expect(toast).toHaveTextContent("Запись Бухгалтерия удалена");

      // Navigate back to active chat -> exact question wait_id preserved!
      const sidebar = document.querySelector("aside")!;
      await user.click(within(sidebar).getByText("Проверь нагрузку бухгалтерии"));
      await waitFor(() => {
        expect(screen.getByText("Уточните сервер бухгалтерии?")).toBeInTheDocument();
        expect(screen.getByPlaceholderText("Ваш ответ…")).toBeInTheDocument();
      });
      expect(
        backend.requests.filter((r) => r.method === "POST" && r.url.includes("/sessions")),
      ).toHaveLength(0);
    } finally {
      uninstall();
    }
  });

  it("U-P6-T03: unreachable host delete shows dismissible .registry-warning (8.5 s monotonic timer; old timer never clears newer warning; next action dismisses)", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

    const backend = createMockBackend({
      servers: [
        { server_id: "srv-u1", server_name: "web-01", ip: "10.0.1.31" },
        { server_id: "srv-u2", server_name: "web-02", ip: "10.0.1.32" },
        { server_id: "srv-u3", server_name: "web-03", ip: "10.0.1.33" },
      ],
    });
    backend.routeOverride = (method, url) => {
      if (method === "DELETE" && url.startsWith("/servers/")) {
        const sid = decodeURIComponent(url.slice("/servers/".length));
        const idx = backend.servers.findIndex((s) => s.server_id === sid);
        if (idx === -1) return jsonResponse(404, { code: "server_not_found" });
        const [removed] = backend.servers.splice(idx, 1);
        const res: DeleteServerResponse = {
          server_id: removed!.server_id,
          server_name: removed!.server_name,
          ip: removed!.ip,
          host_reachable: false,
          cleanup_outcome: "host_unreachable",
          residual: [],
          warning: `Хост ${removed!.server_name} недоступен; логгеры остались на сервере.`,
        };
        return jsonResponse(200, res);
      }
      return undefined;
    };
    const uninstall = backend.install();
    try {
      render(<App apiClient={new StackhandApiClient("")} initialView={{ kind: "servers" }} />);

      // 1. Delete web-01 (unreachable) -> .registry-warning appears.
      const btn1 = await screen.findByRole("button", { name: "Удалить сервер web-01 (10.0.1.31)" });
      await user.click(btn1);
      await user.click(screen.getByRole("button", { name: "Да" }));

      await waitFor(() => {
        const warn = document.querySelector(".registry-warning");
        expect(warn).not.toBeNull();
        expect(warn).toHaveTextContent("Запись web-01 удалена");
        expect(warn).toHaveTextContent("логгеры остались на сервере");
      });

      // 2. Advance 5000 ms (before 8.5s expiry) -> trigger next list action (delete web-02) clears old warning immediately!
      await act(async () => {
        vi.advanceTimersByTime(5000);
      });
      await user.click(screen.getByRole("button", { name: "Удалить сервер web-02 (10.0.1.32)" }));
      expect(document.querySelector(".registry-warning")).toBeNull();

      await user.click(screen.getByRole("button", { name: "Да" }));
      await waitFor(() => {
        const warn = document.querySelector(".registry-warning");
        expect(warn).not.toBeNull();
        expect(warn).toHaveTextContent("Запись web-02 удалена");
      });

      // 3. Advance 4000 ms (total 9000 ms since web-01 -> past web-01's 8500 ms timer!): web-02 warning MUST STAY!
      await act(async () => {
        vi.advanceTimersByTime(4000);
      });
      expect(document.querySelector(".registry-warning")).toHaveTextContent("Запись web-02 удалена");

      // 4. Advance another 4600 ms (past web-02's 8500 ms timer) -> auto-dismisses cleanly!
      await act(async () => {
        vi.advanceTimersByTime(4600);
      });
      await waitFor(() => {
        expect(document.querySelector(".registry-warning")).toBeNull();
      });

      // 5. Explicit close button dismisses immediately.
      await user.click(screen.getByRole("button", { name: "Удалить сервер web-03 (10.0.1.33)" }));
      await user.click(screen.getByRole("button", { name: "Да" }));
      await waitFor(() => {
        expect(document.querySelector(".registry-warning")).not.toBeNull();
      });
      await user.click(screen.getByRole("button", { name: "Закрыть предупреждение" }));
      expect(document.querySelector(".registry-warning")).toBeNull();
    } finally {
      uninstall();
    }
  });

  it("U-P6-T04: post-delete focus moves to next tile, previous tile when last deleted, and Добавить сервер when only server deleted with partial cleanup warning", async () => {
    const user = userEvent.setup();
    const backend = createMockBackend({
      servers: [
        { server_id: "srv-a", server_name: "alpha", ip: "10.0.1.41" },
        { server_id: "srv-b", server_name: "beta", ip: "10.0.1.42" },
        { server_id: "srv-c", server_name: "gamma", ip: "10.0.1.43" },
      ],
    });
    backend.routeOverride = (method, url) => {
      if (method === "DELETE" && url === "/servers/srv-a") {
        backend.servers = backend.servers.filter((s) => s.server_id !== "srv-a");
        const partialRes: DeleteServerResponse = {
          server_id: "srv-a",
          server_name: "alpha",
          ip: "10.0.1.41",
          host_reachable: true,
          cleanup_outcome: "partial",
          residual: ["/etc/telegraf/telegraf.d/stackhand-web.conf"],
          warning:
            "Запись удалена, но остались компоненты: /etc/telegraf/telegraf.d/stackhand-web.conf.",
        };
        return jsonResponse(200, partialRes);
      }
      return undefined;
    };
    const uninstall = backend.install();
    try {
      render(<App apiClient={new StackhandApiClient("")} initialView={{ kind: "servers" }} />);

      await screen.findByText("10.0.1.41");

      // 1. Delete middle tile `beta` (index 1) -> focus moves to tile now at index 1 (`gamma`!).
      await user.click(screen.getByRole("button", { name: "Удалить сервер beta (10.0.1.42)" }));
      await user.click(screen.getByRole("button", { name: "Да" }));
      await waitFor(() => {
        expect(screen.queryByText("10.0.1.42")).toBeNull();
        expect(document.activeElement).toHaveTextContent("gamma");
      });

      // 2. Delete last tile `gamma` (index 1 of 2) -> focus moves to previous tile (`alpha`!).
      await user.click(screen.getByRole("button", { name: "Удалить сервер gamma (10.0.1.43)" }));
      await user.click(screen.getByRole("button", { name: "Да" }));
      await waitFor(() => {
        expect(screen.queryByText("10.0.1.43")).toBeNull();
        expect(document.activeElement).toHaveTextContent("alpha");
      });

      // 3. Delete the ONLY remaining server `alpha` with partial cleanup -> warning + empty state + focus on "Добавить сервер"!
      await user.click(screen.getByRole("button", { name: "Удалить сервер alpha (10.0.1.41)" }));
      await user.click(screen.getByRole("button", { name: "Да" }));

      await waitFor(() => {
        expect(screen.getByText("Серверов пока нет")).toBeInTheDocument();
      });
      const warn = document.querySelector(".registry-warning");
      expect(warn).not.toBeNull();
      expect(warn).toHaveTextContent("/etc/telegraf/telegraf.d/stackhand-web.conf");

      const addButtons = screen.getAllByRole("button", { name: "Добавить сервер" });
      const headerAddBtn = addButtons.find((btn) => btn.closest(".sv-head") !== null);
      expect(headerAddBtn).toBeDefined();
      await waitFor(() => {
        expect(document.activeElement).toBe(headerAddBtn);
      });
    } finally {
      uninstall();
    }
  });

  it("U-P6-T07..T09 & T13: UI renders reads, S01 options, S02 partial answer, ratable refusals, answer_limit (feedback on 3rd) & question_limit (7 cards, 0 8th editor)", async () => {
    const user = userEvent.setup();
    const answerLimitSnap: SessionSnapshotResponse = {
      session_id: "sess-t13-ans",
      mode: "work",
      cursor: 10,
      pending: null,
      can_stop: false,
      current_status: null,
      events: [
        { seq: 1, data: { kind: "message", message_id: "u1", speaker: "user", text: "Сколько ошибок на srv-1c?" } },
        {
          seq: 2,
          data: {
            kind: "question",
            wait_id: "w-s01",
            text: "Уточните сервер:",
            options: ["srv-1c (10.0.1.11)", "acc-01 (10.0.1.12)"],
          },
        },
        { seq: 3, data: { kind: "message", message_id: "u1r", speaker: "user", text: "srv-1c" } },
        {
          seq: 4,
          data: {
            kind: "message",
            message_id: "a1",
            speaker: "assistant",
            text: "По системному журналу за последние 24 часа (период по умолчанию): 0 ошибок. По web-01 данных нет.",
          },
        },
        { seq: 5, data: { kind: "message", message_id: "u2", speaker: "user", text: "Перезапусти nginx" } },
        {
          seq: 6,
          data: {
            kind: "message",
            message_id: "a2",
            speaker: "assistant",
            text: "Изменения серверов вне моих задач — я только показываю состояние. Могу показать нагрузку и пики, диски и входы.",
          },
        },
        { seq: 7, data: { kind: "message", message_id: "u3", speaker: "user", text: "А за сентябрь?" } },
        {
          seq: 8,
          data: {
            kind: "message",
            message_id: "a3",
            speaker: "assistant",
            text: "За сентябрь данных о нагрузке srv-1c нет.",
          },
        },
        {
          seq: 9,
          data: {
            kind: "message",
            message_id: "sys-lim",
            speaker: "system",
            text: "Лимит исчерпан, попробуйте снова",
          },
        },
        { seq: 10, data: { kind: "closed", reason: "answer_limit" } },
      ],
      closed: { kind: "closed", reason: "answer_limit" },
    };

    const questionLimitSnap: SessionSnapshotResponse = {
      session_id: "sess-t13-q7",
      mode: "work",
      cursor: 17,
      pending: null,
      can_stop: false,
      current_status: null,
      events: [
        { seq: 1, data: { kind: "message", message_id: "qu0", speaker: "user", text: "Неясный запрос" } },
        ...Array.from({ length: 7 }, (_, i) => [
          {
            seq: 2 + i * 2,
            data: {
              kind: "question" as const,
              wait_id: `wq-${String(i + 1)}`,
              text: `Уточнение №${String(i + 1)}?`,
              options: [],
            },
          },
          {
            seq: 3 + i * 2,
            data: {
              kind: "message" as const,
              message_id: `qr-${String(i + 1)}`,
              speaker: "user" as const,
              text: `Ответ ${String(i + 1)}`,
            },
          },
        ]).flat(),
        {
          seq: 16,
          data: {
            kind: "message",
            message_id: "sys-qlim",
            speaker: "system",
            text: "Исчерпан лимит уточнений",
          },
        },
        { seq: 17, data: { kind: "closed", reason: "question_limit" } },
      ],
      closed: { kind: "closed", reason: "question_limit" },
    };

    const backend = createMockBackend({
      registry: {
        active_session_id: null,
        sessions: [
          { session_id: "sess-t13-ans", mode: "work", title: "Сколько ошибок на srv-1c?" },
          { session_id: "sess-t13-q7", mode: "work", title: "Неясный запрос" },
        ],
      },
      snapshots: {
        "sess-t13-ans": answerLimitSnap,
        "sess-t13-q7": questionLimitSnap,
      },
    });
    const uninstall = backend.install();
    try {
      render(
        <App
          apiClient={new StackhandApiClient("")}
          initialView={{ kind: "session", sessionId: "sess-t13-ans", isArchiveView: false }}
        />,
      );

      await screen.findByText("За сентябрь данных о нагрузке srv-1c нет.");
      // Exactly 3 assistant answers/refusals -> 3 "Полезно" and 3 "Не помогло" buttons (0 on question/system!).
      const upButtons = screen.getAllByRole("button", { name: "Полезно" });
      const downButtons = screen.getAllByRole("button", { name: "Не помогло" });
      expect(upButtons).toHaveLength(3);
      expect(downButtons).toHaveLength(3);

      // Technical closing message appears ONCE and NO continuation button!
      expect(screen.getAllByText("Лимит исчерпан, попробуйте снова")).toHaveLength(1);
      expect(screen.queryByRole("button", { name: "Продолжить запрос" })).toBeNull();

      // Feedback on the 3rd answer after close works cleanly!
      await user.click(upButtons[2]!);
      await user.click(screen.getByRole("button", { name: "Отправить отзыв" }));
      await waitFor(() => {
        expect(backend.feedbackRecords).toHaveLength(1);
        expect(backend.feedbackRecords[0]!.message_id).toBe("a3");
        expect(backend.feedbackRecords[0]!.rating).toBe("up");
      });

      // Open question_limit session -> 7 cards, ZERO 8th editor, ZERO feedback buttons, closing msg ONCE!
      const sidebar = document.querySelector("aside")!;
      await user.click(within(sidebar).getByText("Неясный запрос"));
      await screen.findByText("Исчерпан лимит уточнений");
      expect(screen.getAllByText("Исчерпан лимит уточнений")).toHaveLength(1);
      expect(screen.queryAllByPlaceholderText("Ваш ответ…")).toHaveLength(0);
      expect(screen.queryAllByRole("button", { name: "Полезно" })).toHaveLength(0);
    } finally {
      uninstall();
    }
  });

  it("U-P6-T11: add session rev-3 last_card shows 3 revisions, hidden closed fields & 'Чат закрыт. Сервер не добавлен'", async () => {
    const lastCardSnap: SessionSnapshotResponse = {
      session_id: "sess-t11-last",
      mode: "add",
      cursor: 8,
      pending: null,
      can_stop: false,
      current_status: null,
      events: [
        {
          seq: 1,
          data: {
            kind: "card",
            wait_id: "w-c1",
            revision: 1,
            server_name: "acc-01",
            short_desc: "Редакция 1",
            tags: ["host", "unsupported:1c"],
            tags_short_desc: { host: "Linux", "unsupported:1c": "1С не обслуживается" },
            consent_text: "Установка только для host.",
          },
        },
        { seq: 2, data: { kind: "message", message_id: "r1", speaker: "user", text: "Правка 1" } },
        {
          seq: 3,
          data: {
            kind: "card",
            wait_id: "w-c2",
            revision: 2,
            server_name: "acc-02",
            short_desc: "Редакция 2",
            tags: ["host", "unsupported:1c"],
            tags_short_desc: { host: "Linux", "unsupported:1c": "1С не обслуживается" },
            consent_text: "Установка только для host.",
          },
        },
        { seq: 4, data: { kind: "message", message_id: "r2", speaker: "user", text: "Правка 2" } },
        {
          seq: 5,
          data: {
            kind: "card",
            wait_id: "w-c3",
            revision: 3,
            server_name: "acc-03",
            short_desc: "Редакция 3",
            tags: ["host", "unsupported:1c"],
            tags_short_desc: { host: "Linux", "unsupported:1c": "1С не обслуживается" },
            consent_text: "Установка только для host.",
          },
        },
        { seq: 6, data: { kind: "message", message_id: "r3", speaker: "user", text: "Правка 3" } },
        {
          seq: 7,
          data: {
            kind: "message",
            message_id: "sys-lc",
            speaker: "system",
            text: "Лимит исчерпан, попробуйте снова",
          },
        },
        { seq: 8, data: { kind: "closed", reason: "last_card" } },
      ],
      closed: { kind: "closed", reason: "last_card" },
    };

    const backend = createMockBackend({
      registry: {
        active_session_id: null,
        sessions: [{ session_id: "sess-t11-last", mode: "add", title: "Добавление сервера" }],
      },
      snapshots: { "sess-t11-last": lastCardSnap },
    });
    const uninstall = backend.install();
    try {
      render(
        <App
          apiClient={new StackhandApiClient("")}
          initialView={{ kind: "session", sessionId: "sess-t11-last", isArchiveView: false }}
        />,
      );

      await screen.findByText("Редакция 3 из 3");
      expect(screen.getByText("Чат закрыт. Сервер не добавлен")).toBeInTheDocument();
      expect(screen.getAllByText("Лимит исчерпан, попробуйте снова")).toHaveLength(1);
      expect(screen.queryByRole("button", { name: "Подтвердить" })).toBeNull();
      expect(screen.queryByText("Редакция 4 из 3")).toBeNull();
    } finally {
      uninstall();
    }
  });

  it("U-P6-T17: all 12 close reasons -> SSE replay deduplicates final message (rendered ONCE) & archive hides statuses, editors, thinking & technical IDs", async () => {
    for (const reason of ALL_12_CLOSE_REASONS) {
      const sid = `sess-all12-${reason}`;
      const mode = ["added", "deny", "last_card", "install_failed", "inspection_access_lost"].includes(
        reason,
      )
        ? "add"
        : "work";
      const finalMsgText =
        reason === "internal_error"
          ? "Внутренняя ошибка, попробуйте снова"
          : `Итоговое системное сообщение для причины ${reason}`;

      const liveStartSnap: SessionSnapshotResponse = {
        session_id: sid,
        mode,
        cursor: 1,
        pending: null,
        can_stop: true,
        current_status: { kind: "status", text: "Временный статус…", can_stop: true },
        events:
          mode === "work"
            ? [{ seq: 1, data: { kind: "message", message_id: "m-u", speaker: "user", text: "Запрос" } }]
            : [],
        closed: null,
      };

      const closedSnap: SessionSnapshotResponse = {
        session_id: sid,
        mode,
        cursor: 3,
        pending: null,
        can_stop: false,
        current_status: null,
        events: [
          ...liveStartSnap.events,
          {
            seq: 2,
            data: {
              kind: "message",
              message_id: `m-final-${reason}`,
              speaker: "system",
              text: finalMsgText,
            },
          },
          { seq: 3, data: { kind: "closed", reason } },
        ],
        closed: { kind: "closed", reason },
      };

      const backend = createMockBackend({
        registry: {
          active_session_id: sid,
          sessions: [{ session_id: sid, mode, title: mode === "add" ? "Добавление сервера" : "Запрос" }],
        },
        snapshots: { [sid]: liveStartSnap },
      });
      const uninstall = backend.install();
      try {
        const { unmount } = render(
          <App
            apiClient={new StackhandApiClient("")}
            initialView={{ kind: "session", sessionId: sid, isArchiveView: false }}
          />,
        );

        await waitFor(() => {
          expect(MockEventSource.instances.length).toBeGreaterThanOrEqual(1);
        });
        const es = MockEventSource.instances[MockEventSource.instances.length - 1]!;

        // Simulate SSE delivery + duplicate replay of the SAME seqs!
        backend.snapshots[sid] = closedSnap;
        backend.registry.active_session_id = null;
        act(() => {
          es.emit(2, {
            kind: "message",
            message_id: `m-final-${reason}`,
            speaker: "system",
            text: finalMsgText,
          });
          // Duplicate replay of seq=2 MUST be ignored!
          es.emit(2, {
            kind: "message",
            message_id: `m-final-${reason}`,
            speaker: "system",
            text: finalMsgText,
          });
          es.emit(3, { kind: "closed", reason });
        });

        await waitFor(() => {
          expect(screen.getAllByText(finalMsgText)).toHaveLength(1);
        });
        expect(screen.queryByText("Временный статус…")).toBeNull();
        unmount();

        // Now render the same closed session in Archive view -> clean read-only archive!
        const { unmount: unmountArchive } = render(
          <App
            apiClient={new StackhandApiClient("")}
            initialView={{ kind: "session", sessionId: sid, isArchiveView: true }}
          />,
        );
        await screen.findByText("Архив чата");
        expect(screen.getByText("Только просмотр")).toBeInTheDocument();
        expect(screen.getAllByText(finalMsgText)).toHaveLength(1);
        // Zero editors, zero transient statuses, zero technical IDs/handle names on screen!
        expect(document.querySelectorAll("textarea")).toHaveLength(0);
        expect(document.querySelectorAll(".sr-status")).toHaveLength(0);
        expect(document.body.textContent ?? "").not.toContain(sid);
        expect(document.body.textContent ?? "").not.toContain(`m-final-${reason}`);
        expect(document.body.textContent ?? "").not.toContain("host.load_peaks");
        unmountArchive();
      } finally {
        uninstall();
      }
    }
  });
});
