import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { StackhandApiClient } from "../api/client";
import type {
  CardEventData,
  CloseReason,
  ServerDetailResponse,
  ServerListItem,
  SessionSnapshotResponse,
} from "../api/types";
import { LAST_CARD_WARNING_TEXT } from "../components/CardReviewPanel";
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

const SAME_NAME_SERVERS: ServerListItem[] = [
  { server_id: "srv-u15-a", server_name: "Бухгалтерия", ip: "10.0.1.10" },
  { server_id: "srv-u15-b", server_name: "Бухгалтерия", ip: "10.0.1.20" },
];

const SAME_NAME_DETAILS: Record<string, ServerDetailResponse> = {
  "srv-u15-a": {
    server_name: "Бухгалтерия",
    ip: "10.0.1.10",
    short_desc: "Основной сервер 1С бухгалтерии",
    tags: ["host", "unsupported:1c"],
    tags_short_desc: {
      host: "Ubuntu 24.04, 16 ядер",
      "unsupported:1c": "Сервер приложений 1С:Предприятие",
    },
  },
  "srv-u15-b": {
    server_name: "Бухгалтерия",
    ip: "10.0.1.20",
    short_desc: "Резервный сервер бухгалтерии с веб-доступом",
    tags: ["host", "web"],
    tags_short_desc: {
      host: "Debian 12, 8 ядер",
      web: "Nginx для веб-кабинета",
    },
  },
};

function makeS04Card(waitId = "wait-s04-c1"): CardEventData {
  return {
    kind: "card",
    wait_id: waitId,
    revision: 1,
    server_name: "srv-1c",
    short_desc: "Сервер 1С и PostgreSQL с резервным копированием на NAS",
    tags: ["host", "unsupported:1c", "unsupported:db"],
    tags_short_desc: {
      host: "Ubuntu 24.04, 8 ядер, резервные копии в /mnt/nas/pg",
      "unsupported:1c": "Платформа 1С:Предприятие",
      "unsupported:db": "СУБД PostgreSQL 16",
    },
    consent_text:
      "Подтверждая карточку, вы разрешаете установить логгеры только для поддерживаемого тега host.",
  };
}

describe("U-P7 Frontend Acceptance Suite (U-P7-T02..T07, T09, T10, T14)", () => {
  it("U-P7-T02: S00/S01/S05 on narrow viewport with keyboard navigation, follow-up limit (answer_limit) & dislike feedback on refusal", async () => {
    const user = userEvent.setup();
    const origInnerWidth = window.innerWidth;
    Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: 390 });

    const backend = createMockBackend({ servers: SAME_NAME_SERVERS });
    let createdCount = 0;

    backend.routeOverride = (method, url, body) => {
      if (method === "POST" && url === "/sessions") {
        createdCount += 1;
        const sid = `sess-t02-${String(createdCount)}`;
        backend.registry = {
          active_session_id: sid,
          sessions: [
            ...backend.registry.sessions,
            { session_id: sid, mode: "work", title: "Новый чат" },
          ],
        };
        backend.snapshots[sid] = {
          session_id: sid,
          mode: "work",
          cursor: 0,
          pending: { id: `${sid}-w0`, kind: "prompt" },
          can_stop: true,
          current_status: null,
          events: [],
          closed: null,
        };
        return jsonResponse(200, { session_id: sid, cursor: 0 });
      }

      if (method === "POST" && url === "/sessions/sess-t02-1/input") {
        const req = body as { input: { kind: string; wait_id?: string; text?: string } };
        const snap = backend.snapshots["sess-t02-1"]!;
        if (req.input.wait_id === "sess-t02-1-w0") {
          // Turn 1: S01 clarification on ambiguous server name
          backend.registry.sessions[0]!.title = req.input.text ?? "Чат";
          backend.snapshots["sess-t02-1"] = {
            ...snap,
            cursor: 2,
            pending: { id: "w-q1", kind: "question" },
            events: [
              { seq: 1, data: { kind: "message", message_id: "u1", speaker: "user", text: req.input.text! } },
              {
                seq: 2,
                data: {
                  kind: "question",
                  wait_id: "w-q1",
                  text: "Уточните, какой сервер Бухгалтерии проверить?",
                  options: ["Бухгалтерия (10.0.1.10)", "Бухгалтерия (10.0.1.20)"],
                },
              },
            ],
          };
          return jsonResponse(200, { session_id: "sess-t02-1", cursor: 2 });
        }
        if (req.input.kind === "reply" && req.input.wait_id === "w-q1") {
          // Answer 1 (turn 1 complete)
          backend.snapshots["sess-t02-1"] = {
            ...snap,
            cursor: 4,
            pending: { id: "w-p2", kind: "prompt" },
            events: [
              ...snap.events,
              { seq: 3, data: { kind: "message", message_id: "u1-r", speaker: "user", text: req.input.text! } },
              {
                seq: 4,
                data: {
                  kind: "message",
                  message_id: "a1",
                  speaker: "assistant",
                  text: "На Бухгалтерии (10.0.1.10) за сутки свободного места 19 % (метрики дисков).",
                },
              },
            ],
          };
          return jsonResponse(200, { session_id: "sess-t02-1", cursor: 4 });
        }
        if (req.input.wait_id === "w-p2") {
          // Answer 2 (switched period & host)
          backend.snapshots["sess-t02-1"] = {
            ...snap,
            cursor: 6,
            pending: { id: "w-p3", kind: "prompt" },
            events: [
              ...snap.events,
              { seq: 5, data: { kind: "message", message_id: "u2", speaker: "user", text: req.input.text! } },
              {
                seq: 6,
                data: {
                  kind: "message",
                  message_id: "a2",
                  speaker: "assistant",
                  text: "На Бухгалтерии (10.0.1.20) за 7 дней пик CPU 44 %.",
                },
              },
            ],
          };
          return jsonResponse(200, { session_id: "sess-t02-1", cursor: 6 });
        }
        if (req.input.wait_id === "w-p3") {
          // Answer 3 -> reaches 3-answer limit (`answer_limit`)
          backend.registry.active_session_id = null;
          backend.snapshots["sess-t02-1"] = {
            ...snap,
            cursor: 9,
            pending: null,
            can_stop: false,
            closed: { kind: "closed", reason: "answer_limit" },
            events: [
              ...snap.events,
              { seq: 7, data: { kind: "message", message_id: "u3", speaker: "user", text: req.input.text! } },
              {
                seq: 8,
                data: {
                  kind: "message",
                  message_id: "a3",
                  speaker: "assistant",
                  text: "Итог по обоим серверам: критических сбоев нет.",
                },
              },
              {
                seq: 9,
                data: {
                  kind: "message",
                  message_id: "sys-lim",
                  speaker: "system",
                  text: "В чате достигнут предел в три ответа. Откройте новый чат, чтобы продолжить.",
                },
              },
            ],
          };
          return jsonResponse(200, { session_id: "sess-t02-1", cursor: 9 });
        }
      }

      if (method === "POST" && url === "/sessions/sess-t02-2/input") {
        // S05 refusal on write action -> engineer submits negative feedback attached to refusal message_id
        const req = body as { input: { kind: string; text?: string } };
        backend.registry.sessions[1]!.title = req.input.text ?? "Отказ";
        backend.snapshots["sess-t02-2"] = {
          session_id: "sess-t02-2",
          mode: "work",
          cursor: 2,
          pending: { id: "w-s05-next", kind: "prompt" },
          can_stop: true,
          current_status: null,
          events: [
            { seq: 1, data: { kind: "message", message_id: "u-s05", speaker: "user", text: req.input.text! } },
            {
              seq: 2,
              data: {
                kind: "message",
                message_id: "msg-refusal-s05",
                speaker: "assistant",
                text: "Я работаю только в режиме чтения и не могу перезапустить nginx.",
              },
            },
          ],
          closed: null,
        };
        return jsonResponse(200, { session_id: "sess-t02-2", cursor: 2 });
      }

      return undefined;
    };

    const uninstall = backend.install();
    try {
      const { container } = render(<App apiClient={new StackhandApiClient("")} />);

      // Verify narrow-screen drawer keyboard trap & Escape close
      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      await user.click(screen.getByRole("button", { name: "Открыть меню" }));
      const closeBtn = within(sidebar).getByRole("button", { name: "Закрыть меню" });
      expect(document.activeElement).toBe(closeBtn);
      fireEvent.keyDown(document, { key: "Escape" });
      expect(container.querySelector(".sh-screen.with-drawer")).toBeNull();

      // S01 turn 1 via keyboard Enter
      const composer = screen.getByRole("textbox", { name: "Вопрос о серверах" });
      await user.type(composer, "Сколько свободного места на Бухгалтерии?");
      fireEvent.keyDown(composer, { key: "Enter", repeat: false });

      // Clarification question rendered with options once -> answer via reply box
      await screen.findByText("Уточните, какой сервер Бухгалтерии проверить?");
      await user.type(screen.getByLabelText("Ваш ответ"), "10.0.1.10 за сутки");
      await user.click(screen.getByRole("button", { name: "Отправить ответ" }));

      await screen.findByText(/свободного места 19 %/);

      // Follow-up 2 (switch period & host)
      await user.click(screen.getByRole("button", { name: "Продолжить запрос" }));
      const contBox1 = screen.getByRole("textbox", { name: "Продолжение запроса" });
      await user.type(contBox1, "А на 10.0.1.20 за 7 дней?");
      fireEvent.keyDown(contBox1, { key: "Enter", repeat: false });
      await screen.findByText(/пик CPU 44 %/);

      // Follow-up 3 -> hits 3-answer limit (`answer_limit`)
      await user.click(screen.getByRole("button", { name: "Продолжить запрос" }));
      const contBox2 = screen.getByRole("textbox", { name: "Продолжение запроса" });
      await user.type(contBox2, "Подведи итог по обоим");
      fireEvent.keyDown(contBox2, { key: "Enter", repeat: false });
      await screen.findByText(/достигнут предел в три ответа/i);
      expect(screen.queryByRole("button", { name: "Продолжить запрос" })).toBeNull();

      // Open new chat -> S05 refusal -> submit negative feedback attached to refusal message_id
      await user.click(within(sidebar).getByRole("button", { name: "Новый чат" }));
      const s05Composer = await screen.findByRole("textbox", { name: "Вопрос о серверах" });
      await user.type(s05Composer, "Перезапусти nginx на Бухгалтерии");
      fireEvent.keyDown(s05Composer, { key: "Enter", repeat: false });

      await screen.findByText(/только в режиме чтения/i);
      await user.click(screen.getByRole("button", { name: "Не помогло" }));
      await user.type(
        screen.getByLabelText("Комментарий к оценке (необязательно)"),
        "Нужна кнопка безопасного рестарта",
      );
      await user.click(screen.getByRole("button", { name: "Отправить отзыв" }));
      await screen.findByText("Отзыв отправлен");

      expect(backend.feedbackRecords).toHaveLength(1);
      expect(backend.feedbackRecords[0]).toMatchObject({
        sessionId: "sess-t02-2",
        message_id: "msg-refusal-s05",
        rating: "down",
        comment: "Нужна кнопка безопасного рестарта",
      });
    } finally {
      Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: origInnerWidth });
      uninstall();
    }
  });

  it("U-P7-T03: S02 partial reply on 2nd host SSH failure & S03 7 clarifications -> question_limit with no 8th input", async () => {
    const user = userEvent.setup();
    const s02Snap: SessionSnapshotResponse = {
      session_id: "sess-s02",
      mode: "work",
      cursor: 4,
      pending: { id: "w-s02-next", kind: "prompt" },
      can_stop: true,
      current_status: null,
      events: [
        { seq: 1, data: { kind: "message", message_id: "u1", speaker: "user", text: "Сравни CPU на srv-1c и web-dead" } },
        {
          seq: 2,
          data: {
            kind: "question",
            wait_id: "w-s02-q1",
            text: "Сервер web-dead недоступен по SSH. Показать данные только по srv-1c?",
            options: [],
          },
        },
        { seq: 3, data: { kind: "message", message_id: "u2", speaker: "user", text: "Да, покажи по srv-1c" } },
        {
          seq: 4,
          data: {
            kind: "message",
            message_id: "a-s02",
            speaker: "assistant",
            text: "Частичный ответ: на srv-1c пик CPU 35 % (метрики хоста). Ограничение: web-dead недоступен по SSH.",
          },
        },
      ],
      closed: null,
    };

    const s03Events = [
      { seq: 1, data: { kind: "message" as const, message_id: "u-s03", speaker: "user" as const, text: "Что-то тормозит" } },
    ] as SessionSnapshotResponse["events"];
    let seq = 2;
    for (let i = 1; i <= 7; i += 1) {
      s03Events.push({
        seq: seq++,
        data: { kind: "question", wait_id: `w-q-${String(i)}`, text: `Уточнение ${String(i)}`, options: [] },
      });
      s03Events.push({
        seq: seq++,
        data: { kind: "message", message_id: `r-${String(i)}`, speaker: "user", text: `Не знаю (${String(i)})` },
      });
    }
    s03Events.push({
      seq: seq++,
      data: {
        kind: "message",
        message_id: "sys-qlim",
        speaker: "system",
        text: "Достигнут лимит уточняющих вопросов. Сформулируйте задачу конкретнее в новом чате.",
      },
    });

    const s03Snap: SessionSnapshotResponse = {
      session_id: "sess-s03",
      mode: "work",
      cursor: seq - 1,
      pending: null,
      can_stop: false,
      current_status: null,
      events: s03Events,
      closed: { kind: "closed", reason: "question_limit" },
    };

    const backend = createMockBackend({
      registry: {
        active_session_id: "sess-s02",
        sessions: [
          { session_id: "sess-s02", mode: "work", title: "Сравни CPU на srv-1c и web-dead" },
          { session_id: "sess-s03", mode: "work", title: "Что-то тормозит" },
        ],
      },
      snapshots: { "sess-s02": s02Snap, "sess-s03": s03Snap },
    });

    const uninstall = backend.install();
    try {
      render(<App apiClient={new StackhandApiClient("")} initialView={{ kind: "session", sessionId: "sess-s02", isArchiveView: false }} />);

      await screen.findByText(/Частичный ответ: на srv-1c пик CPU 35 %/);
      expect(screen.getByText(/Ограничение: web-dead недоступен по SSH/)).toBeInTheDocument();

      // Switch to S03 closed session -> 7 clarifications visible, closed with question_limit, ZERO 8th input!
      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      await user.click(within(sidebar).getByRole("button", { name: "Что-то тормозит" }));
      await screen.findByText("Уточнение 7");
      expect(screen.getByText(/Достигнут лимит уточняющих вопросов/)).toBeInTheDocument();
      expect(screen.queryByLabelText("Ваш ответ")).toBeNull();
      expect(screen.queryByRole("button", { name: "Отправить ответ" })).toBeNull();
    } finally {
      uninstall();
    }
  });

  it("U-P7-T04: S06 Pass A/B remarks & Pass C explicit decline (draft omitted from archive) -> 3 deny, 0 install", async () => {
    const user = userEvent.setup();
    const sentInputs: Array<{ sid: string; input: Record<string, unknown> }> = [];
    const s06Card = (waitId: string): CardEventData => ({
      kind: "card",
      wait_id: waitId,
      revision: 1,
      server_name: "web-01",
      short_desc: "Основной веб-сервер сайта",
      tags: ["host", "web", "docker"],
      tags_short_desc: { host: "Ubuntu 24.04", web: "Nginx", docker: "Docker" },
      consent_text: "Подтвердите установку для host, web, docker.",
    });

    const makeSnap = (sid: string): SessionSnapshotResponse => ({
      session_id: sid,
      mode: "add",
      cursor: 1,
      pending: { id: `w-${sid}`, kind: "card" },
      can_stop: true,
      current_status: null,
      events: [{ seq: 1, data: s06Card(`w-${sid}`) }],
      closed: null,
    });

    const backend = createMockBackend({
      registry: {
        active_session_id: "sess-s06-a",
        sessions: [
          { session_id: "sess-s06-a", mode: "add", title: "Добавление A" },
          { session_id: "sess-s06-b", mode: "add", title: "Добавление B" },
          { session_id: "sess-s06-c", mode: "add", title: "Добавление C" },
        ],
      },
      snapshots: {
        "sess-s06-a": makeSnap("sess-s06-a"),
        "sess-s06-b": makeSnap("sess-s06-b"),
        "sess-s06-c": makeSnap("sess-s06-c"),
      },
    });

    backend.routeOverride = (method, url, body) => {
      if (method === "POST" && url.endsWith("/input")) {
        const sid = url.slice("/sessions/".length, -"/input".length);
        const req = body as { input: { kind: string; wait_id?: string; text?: string } };
        sentInputs.push({ sid, input: req.input });
        const prev = backend.snapshots[sid]!;
        const extra =
          req.input.kind === "remark"
            ? [{ seq: 2, data: { kind: "message" as const, message_id: `m-${sid}`, speaker: "user" as const, text: req.input.text! } }]
            : [];
        backend.snapshots[sid] = {
          ...prev,
          cursor: 3,
          pending: null,
          can_stop: false,
          closed: { kind: "closed", reason: "deny" },
          events: [
            ...prev.events,
            ...extra,
            {
              seq: 3,
              data: {
                kind: "message",
                message_id: `sys-${sid}`,
                speaker: "system",
                text: "Добавление отменено. Хост не изменён.",
              },
            },
          ],
        };
        if (sid === "sess-s06-a") backend.registry.active_session_id = "sess-s06-b";
        else if (sid === "sess-s06-b") backend.registry.active_session_id = "sess-s06-c";
        else backend.registry.active_session_id = null;
        return jsonResponse(200, { session_id: sid, cursor: 3 });
      }
      return undefined;
    };

    const uninstall = backend.install();
    try {
      const { rerender } = render(
        <App apiClient={new StackhandApiClient("")} initialView={{ kind: "session", sessionId: "sess-s06-a", isArchiveView: false }} />,
      );

      // Pass A: cancel via remark
      await user.type(await screen.findByLabelText("Возражение к карточке"), "передумал, не добавляй");
      await user.click(screen.getByRole("button", { name: "Отправить возражение" }));
      await screen.findByText("Добавление отменено. Хост не изменён.");
      expect(screen.getByText("передумал, не добавляй")).toBeInTheDocument();

      // Pass B: try to alter tags via remark
      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      await user.click(within(sidebar).getByRole("button", { name: "Добавление B" }));
      await user.type(await screen.findByLabelText("Возражение к карточке"), "убери тег docker");
      await user.click(screen.getByRole("button", { name: "Отправить возражение" }));
      await screen.findByText("Добавление отменено. Хост не изменён.");
      expect(screen.getByText("убери тег docker")).toBeInTheDocument();

      // Pass C: type draft text, then click explicit "Отказаться" -> sends `decline` WITHOUT draft text!
      await user.click(within(sidebar).getByRole("button", { name: "Добавление C" }));
      await user.type(await screen.findByLabelText("Возражение к карточке"), "НЕОТПРАВЛЕННЫЙ_ЧЕРНОВИК");
      await user.click(screen.getByRole("button", { name: "Отказаться" }));
      await screen.findByText("Добавление отменено. Хост не изменён.");
      expect(screen.queryByText("НЕОТПРАВЛЕННЫЙ_ЧЕРНОВИК")).toBeNull();
      expect(sentInputs[2]!.input).toEqual({ kind: "decline", wait_id: "w-sess-s06-c" });
      expect(screen.queryByText(/Устанавливаю логгеры/)).toBeNull();
      void rerender;
    } finally {
      uninstall();
    }
  });

  it("U-P7-T05: S07 revisions 1 -> 2 -> 3 with LAST_CARD_WARNING_TEXT: Pass 1 confirm vs Pass 2 remark -> last_card (no 4th card)", async () => {
    const user = userEvent.setup();
    const mkCard = (rev: 1 | 2 | 3, sid: string): CardEventData => ({
      kind: "card",
      wait_id: `${sid}-c${String(rev)}`,
      revision: rev,
      server_name: rev === 1 ? "account-01" : "acc-01",
      short_desc: rev < 3 ? "Сервисы бухгалтерии" : "Микросервисы бухгалтерии для расчёта зарплаты",
      tags: ["host", "docker"],
      tags_short_desc: { host: "Ubuntu 24.04", docker: "Docker Engine" },
      consent_text: "Подтвердите установку для host и docker.",
    });

    // Pass 1: 1 -> 2 -> 3 -> confirm -> protected install -> added
    // Pass 2: 3rd revision -> remark -> last_card (no 4th card!)
    const backend = createMockBackend({
      registry: {
        active_session_id: "sess-s07-p1",
        sessions: [
          { session_id: "sess-s07-p1", mode: "add", title: "S07 Подтверждение 3-й карточки" },
          { session_id: "sess-s07-p2", mode: "add", title: "S07 Возражение на 3-й карточке" },
        ],
      },
      snapshots: {
        "sess-s07-p1": {
          session_id: "sess-s07-p1",
          mode: "add",
          cursor: 1,
          pending: { id: "sess-s07-p1-c1", kind: "card" },
          can_stop: true,
          current_status: null,
          events: [{ seq: 1, data: mkCard(1, "sess-s07-p1") }],
          closed: null,
        },
        "sess-s07-p2": {
          session_id: "sess-s07-p2",
          mode: "add",
          cursor: 5,
          pending: { id: "sess-s07-p2-c3", kind: "card" },
          can_stop: true,
          current_status: null,
          events: [
            { seq: 1, data: mkCard(1, "sess-s07-p2") },
            { seq: 2, data: { kind: "message", message_id: "p2-r1", speaker: "user", text: "Назови acc-01" } },
            { seq: 3, data: mkCard(2, "sess-s07-p2") },
            { seq: 4, data: { kind: "message", message_id: "p2-r2", speaker: "user", text: "Уточни описание" } },
            { seq: 5, data: mkCard(3, "sess-s07-p2") },
          ],
          closed: null,
        },
      },
    });

    backend.routeOverride = (method, url, body) => {
      if (method === "POST" && url === "/sessions/sess-s07-p1/input") {
        const req = body as { input: { kind: string; wait_id?: string; text?: string } };
        const snap = backend.snapshots["sess-s07-p1"]!;
        if (req.input.wait_id === "sess-s07-p1-c1") {
          backend.snapshots["sess-s07-p1"] = {
            ...snap,
            cursor: 3,
            pending: { id: "sess-s07-p1-c2", kind: "card" },
            events: [
              ...snap.events,
              { seq: 2, data: { kind: "message", message_id: "r1", speaker: "user", text: req.input.text! } },
              { seq: 3, data: mkCard(2, "sess-s07-p1") },
            ],
          };
          return jsonResponse(200, { session_id: "sess-s07-p1", cursor: 3 });
        }
        if (req.input.wait_id === "sess-s07-p1-c2") {
          backend.snapshots["sess-s07-p1"] = {
            ...snap,
            cursor: 5,
            pending: { id: "sess-s07-p1-c3", kind: "card" },
            events: [
              ...snap.events,
              { seq: 4, data: { kind: "message", message_id: "r2", speaker: "user", text: req.input.text! } },
              { seq: 5, data: mkCard(3, "sess-s07-p1") },
            ],
          };
          return jsonResponse(200, { session_id: "sess-s07-p1", cursor: 5 });
        }
        if (req.input.kind === "confirm" && req.input.wait_id === "sess-s07-p1-c3") {
          backend.snapshots["sess-s07-p1"] = {
            ...snap,
            cursor: 6,
            pending: null,
            can_stop: false,
            current_status: { kind: "status", text: "Устанавливаю логгеры…", can_stop: false },
          };
          return jsonResponse(200, { session_id: "sess-s07-p1", cursor: 6 });
        }
      }

      if (method === "POST" && url === "/sessions/sess-s07-p2/input") {
        const req = body as { input: { kind: string; text?: string } };
        const snap = backend.snapshots["sess-s07-p2"]!;
        backend.registry.active_session_id = null;
        backend.snapshots["sess-s07-p2"] = {
          ...snap,
          cursor: 7,
          pending: null,
          can_stop: false,
          closed: { kind: "closed", reason: "last_card" },
          events: [
            ...snap.events,
            { seq: 6, data: { kind: "message", message_id: "p2-r3", speaker: "user", text: req.input.text! } },
            {
              seq: 7,
              data: {
                kind: "message",
                message_id: "p2-sys",
                speaker: "system",
                text: "Достигнут лимит в три редакции карточки. Сервер не добавлен.",
              },
            },
          ],
        };
        return jsonResponse(200, { session_id: "sess-s07-p2", cursor: 7 });
      }
      return undefined;
    };

    const uninstall = backend.install();
    try {
      render(
        <App apiClient={new StackhandApiClient("")} initialView={{ kind: "session", sessionId: "sess-s07-p1", isArchiveView: false }} />,
      );

      // Rev 1 -> remark -> Rev 2 -> remark -> Rev 3 (with LAST_CARD_WARNING_TEXT) -> confirm -> protected install
      await screen.findByText("Редакция 1 из 3");
      await user.type(screen.getByLabelText("Возражение к карточке"), "Назови acc-01");
      await user.click(screen.getByRole("button", { name: "Отправить возражение" }));

      await screen.findByText("Редакция 2 из 3");
      await user.type(screen.getByLabelText("Возражение к карточке"), "Уточни про зарплату");
      await user.click(screen.getByRole("button", { name: "Отправить возражение" }));

      await screen.findByText("Редакция 3 из 3");
      expect(screen.getByText(LAST_CARD_WARNING_TEXT)).toBeInTheDocument();

      await user.click(screen.getByRole("button", { name: "Подтвердить" }));
      await screen.findByText("Устанавливаю логгеры…");

      // Finish install via SSE -> added!
      const es1 = MockEventSource.instances[MockEventSource.instances.length - 1]!;
      act(() => {
        backend.registry.active_session_id = "sess-s07-p2";
        es1.emit(7, {
          kind: "message",
          message_id: "sys-added",
          speaker: "system",
          text: "Сервер acc-01 добавлен.",
        });
        es1.emit(8, { kind: "closed", reason: "added" });
      });
      await screen.findByText("Сервер acc-01 добавлен.");

      // Pass 2: 3rd revision -> remark -> closes last_card without 4th card!
      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      await user.click(within(sidebar).getByRole("button", { name: "S07 Возражение на 3-й карточке" }));
      await screen.findByText("Редакция 3 из 3");
      expect(screen.getByText(LAST_CARD_WARNING_TEXT)).toBeInTheDocument();
      await user.type(screen.getByLabelText("Возражение к карточке"), "Ещё одна правка");
      await user.click(screen.getByRole("button", { name: "Отправить возражение" }));
      await screen.findByText(/Достигнут лимит в три редакции карточки/);
      expect(screen.queryByText("Редакция 4 из 3")).toBeNull();
    } finally {
      uninstall();
    }
  });

  it("U-P7-T06: preflight local duplicate (0 HTTP), stale-list 409, SSH/rights 422 -> fix -> strictly ONE add session", async () => {
    const user = userEvent.setup();
    const backend = createMockBackend({
      servers: [{ server_id: "srv-existing", server_name: "Existing", ip: "10.0.1.10" }],
    });

    let preflightAttempts = 0;
    let sessionsCreated = 0;
    backend.routeOverride = (method, url, body) => {
      if (method === "POST" && url === "/servers/preflight") {
        preflightAttempts += 1;
        const req = body as { "conn-ip": string; "conn-user": string };
        if (req["conn-ip"] === "10.0.1.20") {
          return jsonResponse(409, {
            code: "duplicate_ip",
            message: "Сервер с таким IP-адресом уже есть в списке.",
          });
        }
        if (req["conn-ip"] === "10.0.1.30" && req["conn-user"] === "baduser") {
          return jsonResponse(422, {
            code: "insufficient_install_rights",
            message: "Недостаточно прав sudo для установки логгеров.",
          });
        }
        return jsonResponse(200, {
          admission_id: "adm-t06-ok",
          operation_id: "op-t06-ok",
          ip: req["conn-ip"],
          user: req["conn-user"],
        });
      }
      if (method === "POST" && url === "/sessions") {
        sessionsCreated += 1;
        backend.registry = {
          active_session_id: "sess-t06-add",
          sessions: [{ session_id: "sess-t06-add", mode: "add", title: "Добавление сервера" }],
        };
        backend.snapshots["sess-t06-add"] = {
          session_id: "sess-t06-add",
          mode: "add",
          cursor: 0,
          pending: null,
          can_stop: true,
          current_status: { kind: "status", text: "Осматриваю сервер…", can_stop: true },
          events: [],
          closed: null,
        };
        return jsonResponse(200, { session_id: "sess-t06-add", cursor: 0 });
      }
      return undefined;
    };

    const uninstall = backend.install();
    try {
      render(<App apiClient={new StackhandApiClient("")} initialView={{ kind: "add-server" }} />);
      await waitFor(() => {
        expect(backend.requests.some((r) => r.method === "GET" && r.url === "/servers")).toBe(true);
      });

      const ipInput = screen.getByLabelText("IP-адрес");
      const userInput = screen.getByLabelText("Пользователь SSH");
      const keyInput = screen.getByLabelText("SSH-ключ");
      const descInput = screen.getByLabelText("Описание сервера");
      const submitBtn = screen.getByRole("button", { name: "Проверить доступ" });

      // 1. Local duplicate IP -> blocked with ZERO preflight HTTP requests & ZERO sessions!
      await user.type(ipInput, "10.0.1.10");
      await user.type(userInput, "deployer");
      fireEvent.change(keyInput, { target: { value: "-----BEGIN OPENSSH PRIVATE KEY-----\nTEST\n-----END OPENSSH PRIVATE KEY-----" } });
      await user.type(descInput, "Новый сервер");
      await user.click(submitBtn);
      await screen.findByRole("alert");
      expect(preflightAttempts).toBe(0);
      expect(sessionsCreated).toBe(0);

      // 2. Stale-list duplicate IP -> backend 409, ZERO sessions!
      await user.clear(ipInput);
      await user.type(ipInput, "10.0.1.20");
      await user.click(submitBtn);
      await screen.findByText(/уже есть в списке/i);
      expect(preflightAttempts).toBe(1);
      expect(sessionsCreated).toBe(0);

      // 3. SSH / rights failure -> backend 422 with reason, ZERO sessions!
      await user.clear(ipInput);
      await user.type(ipInput, "10.0.1.30");
      await user.clear(userInput);
      await user.type(userInput, "baduser");
      await user.click(submitBtn);
      await screen.findByText(/Недостаточно прав sudo/i);
      expect(preflightAttempts).toBe(2);
      expect(sessionsCreated).toBe(0);

      // 4. Fix user -> preflight 200 -> opens strictly ONE add session!
      await user.clear(userInput);
      await user.type(userInput, "deployer");
      await user.click(submitBtn);
      await screen.findByText("Осматриваю сервер…");
      expect(preflightAttempts).toBe(3);
      expect(sessionsCreated).toBe(1);
    } finally {
      uninstall();
    }
  });

  it("U-P7-T07: two passes of S04 (stay in chat vs navigate to Серверы during install) -> no HTML demo quick-check button, no auto-start, manual new work chat", async () => {
    const user = userEvent.setup();
    const backend = createMockBackend();
    let addCount = 0;

    backend.routeOverride = (method, url, body) => {
      if (method === "POST" && url === "/servers/preflight") {
        const req = body as { "conn-ip": string; "conn-user": string };
        return jsonResponse(200, {
          admission_id: `adm-${req["conn-ip"]}`,
          operation_id: `op-${req["conn-ip"]}`,
          ip: req["conn-ip"],
          user: req["conn-user"],
        });
      }
      if (method === "POST" && url === "/sessions") {
        const req = body as { mode: "add" | "work" };
        if (req.mode === "add") {
          addCount += 1;
          const sid = `sess-s04-pass-${String(addCount)}`;
          backend.registry = {
            active_session_id: sid,
            sessions: [...backend.registry.sessions, { session_id: sid, mode: "add", title: `Добавление #${String(addCount)}` }],
          };
          backend.snapshots[sid] = {
            session_id: sid,
            mode: "add",
            cursor: 1,
            pending: { id: `${sid}-card`, kind: "card" },
            can_stop: true,
            current_status: null,
            events: [{ seq: 1, data: makeS04Card(`${sid}-card`) }],
            closed: null,
          };
          return jsonResponse(200, { session_id: sid, cursor: 1 });
        }
        // Manual work chat after Pass 1!
        const wsid = "sess-work-manual";
        backend.registry = {
          active_session_id: wsid,
          sessions: [...backend.registry.sessions, { session_id: wsid, mode: "work", title: "Новый чат" }],
        };
        backend.snapshots[wsid] = {
          session_id: wsid,
          mode: "work",
          cursor: 0,
          pending: { id: "w-manual-0", kind: "prompt" },
          can_stop: true,
          current_status: null,
          events: [],
          closed: null,
        };
        return jsonResponse(200, { session_id: wsid, cursor: 0 });
      }
      if (method === "POST" && url.endsWith("/input")) {
        const sid = url.slice("/sessions/".length, -"/input".length);
        const req = body as { input: { kind: string; wait_id?: string; text?: string } };
        const snap = backend.snapshots[sid]!;
        if (req.input.kind === "confirm") {
          backend.snapshots[sid] = {
            ...snap,
            cursor: 2,
            pending: null,
            can_stop: false,
            current_status: { kind: "status", text: "Устанавливаю логгеры…", can_stop: false },
          };
          return jsonResponse(200, { session_id: sid, cursor: 2 });
        }
        if (sid === "sess-work-manual" && req.input.wait_id === "w-manual-0") {
          backend.registry.sessions.find((s) => s.session_id === sid)!.title = req.input.text!;
          backend.snapshots[sid] = {
            ...snap,
            cursor: 2,
            pending: { id: "w-manual-1", kind: "prompt" },
            events: [
              { seq: 1, data: { kind: "message", message_id: "mu1", speaker: "user", text: req.input.text! } },
              {
                seq: 2,
                data: {
                  kind: "message",
                  message_id: "ma1",
                  speaker: "assistant",
                  text: "Свежая копия pg_2025-12-10.dump в /mnt/nas/pg найдена.",
                },
              },
            ],
          };
          return jsonResponse(200, { session_id: sid, cursor: 2 });
        }
        if (sid === "sess-work-manual" && req.input.wait_id === "w-manual-1") {
          backend.snapshots[sid] = {
            ...snap,
            cursor: 4,
            pending: { id: "w-manual-2", kind: "prompt" },
            events: [
              ...snap.events,
              { seq: 3, data: { kind: "message", message_id: "mu2", speaker: "user", text: req.input.text! } },
              {
                seq: 4,
                data: {
                  kind: "message",
                  message_id: "ma2",
                  speaker: "assistant",
                  text: "Путь /mnt/nas/pg/pg_2025-12-10.dump, размер 512 МБ.",
                },
              },
            ],
          };
          return jsonResponse(200, { session_id: sid, cursor: 4 });
        }
      }
      return undefined;
    };

    const uninstall = backend.install();
    try {
      const { container } = render(<App apiClient={new StackhandApiClient("")} initialView={{ kind: "add-server" }} />);

      // PASS 1: Wait in chat during install -> finishes added, NO HTML quick-check button, NO auto-start!
      await user.type(screen.getByLabelText("IP-адрес"), "10.0.1.5");
      await user.type(screen.getByLabelText("Пользователь SSH"), "deployer");
      fireEvent.change(screen.getByLabelText("SSH-ключ"), { target: { value: "-----BEGIN OPENSSH PRIVATE KEY-----\nK1\n-----END OPENSSH PRIVATE KEY-----" } });
      await user.type(screen.getByLabelText("Описание сервера"), "Сервер 1С");
      await user.click(screen.getByRole("button", { name: "Проверить доступ" }));

      await screen.findByText("Карточка сервера");
      await user.click(screen.getByRole("button", { name: "Подтвердить" }));
      await screen.findByText("Устанавливаю логгеры…");

      const es1 = MockEventSource.instances[MockEventSource.instances.length - 1]!;
      act(() => {
        backend.servers = [{ server_id: "srv-pass-1", server_name: "srv-1c", ip: "10.0.1.5" }];
        backend.registry.active_session_id = null;
        es1.emit(3, { kind: "message", message_id: "m-done-1", speaker: "system", text: "Сервер srv-1c добавлен." });
        es1.emit(4, { kind: "closed", reason: "added" });
      });

      await screen.findByText("Сервер srv-1c добавлен.");
      // ZERO HTML demo quick-check button & ZERO auto-started work session!
      expect(container.textContent).not.toMatch(/Проверить бэкапы|demoBar|Макет/i);
      expect(backend.requests.filter((r) => r.method === "POST" && r.url === "/sessions")).toHaveLength(1);

      // Manually open "Новый чат" -> ask about backup -> follow-up path & size -> 2 sessions in history!
      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      await user.click(within(sidebar).getByRole("button", { name: "Новый чат" }));
      const box = await screen.findByRole("textbox", { name: "Вопрос о серверах" });
      await user.type(box, "Есть ли свежий бэкап на srv-1c?");
      fireEvent.keyDown(box, { key: "Enter", repeat: false });
      await screen.findByText(/pg_2025-12-10\.dump/);

      await user.click(screen.getByRole("button", { name: "Продолжить запрос" }));
      const cont = screen.getByRole("textbox", { name: "Продолжение запроса" });
      await user.type(cont, "Уточни путь и размер файла");
      fireEvent.keyDown(cont, { key: "Enter", repeat: false });
      await screen.findByText(/размер 512 МБ/);

      // Verify 2 sessions present in registry (1 add + 1 work)
      expect(backend.registry.sessions).toHaveLength(2);

      // PASS 2: Navigate to "Серверы" DURING protected install -> background refresh updates registry!
      await user.click(within(sidebar).getByRole("button", { name: "Добавить сервер" }));
      await user.type(await screen.findByLabelText("IP-адрес"), "10.0.1.6");
      await user.type(screen.getByLabelText("Пользователь SSH"), "deployer");
      fireEvent.change(screen.getByLabelText("SSH-ключ"), { target: { value: "-----BEGIN OPENSSH PRIVATE KEY-----\nK2\n-----END OPENSSH PRIVATE KEY-----" } });
      await user.type(screen.getByLabelText("Описание сервера"), "Второй сервер 1С");
      await user.click(screen.getByRole("button", { name: "Проверить доступ" }));
      // Confirm replace modal because manual work chat is still active
      await user.click(await screen.findByRole("button", { name: "Прервать и добавить" }));

      await screen.findByText("Карточка сервера");
      await user.click(screen.getByRole("button", { name: "Подтвердить" }));
      await screen.findByText("Устанавливаю логгеры…");

      // Navigate away to "Серверы" while install runs!
      await user.click(within(sidebar).getByRole("button", { name: "Серверы" }));
      await screen.findByText("10.0.1.5");

      // Complete Pass 2 install in background -> server registry updates automatically!
      const es2 = MockEventSource.instances[MockEventSource.instances.length - 1]!;
      act(() => {
        backend.servers = [
          { server_id: "srv-pass-1", server_name: "srv-1c", ip: "10.0.1.5" },
          { server_id: "srv-pass-2", server_name: "srv-1c-2", ip: "10.0.1.6" },
        ];
        backend.registry.active_session_id = null;
        backend.snapshots["sess-s04-pass-2"] = {
          ...backend.snapshots["sess-s04-pass-2"]!,
          cursor: 4,
          current_status: null,
          closed: { kind: "closed", reason: "added" },
          events: [
            ...backend.snapshots["sess-s04-pass-2"]!.events,
            { seq: 3, data: { kind: "message", message_id: "m-done-2", speaker: "system", text: "Сервер srv-1c-2 добавлен." } },
          ],
        };
        es2.emit(3, { kind: "message", message_id: "m-done-2", speaker: "system", text: "Сервер srv-1c-2 добавлен." });
        es2.emit(4, { kind: "closed", reason: "added" });
      });

      await screen.findByText("10.0.1.6");
      // Open closed Pass 2 session in archive -> read-only, zero quick-check button!
      await user.click(within(sidebar).getByRole("button", { name: "Добавление #2" }));
      await screen.findByText("Только просмотр");
      expect(screen.getByText("Сервер srv-1c-2 добавлен.")).toBeInTheDocument();
      expect(container.textContent).not.toMatch(/Проверить бэкапы|demoBar|Макет/i);
    } finally {
      uninstall();
    }
  });

  it("U-P7-T09 & U-P7-T10: paused-transition same-name server detail viewing with delayed response across all 4 chat states + DB 500 error & recovery", async () => {
    const user = userEvent.setup();

    const chatStates: Array<{
      label: string;
      activeId: string | null;
      snapshot: SessionSnapshotResponse | null;
      expectedWaitId?: string;
      isProtected?: boolean;
    }> = [
      { label: "no-chat", activeId: null, snapshot: null },
      {
        label: "open-question",
        activeId: "sess-t09-q",
        snapshot: {
          session_id: "sess-t09-q",
          mode: "work",
          cursor: 2,
          pending: { id: "wait-t09-q", kind: "question" },
          can_stop: true,
          current_status: null,
          events: [
            { seq: 1, data: { kind: "message", message_id: "u1", speaker: "user", text: "Проверь нагрузку" } },
            { seq: 2, data: { kind: "question", wait_id: "wait-t09-q", text: "Какой сервер?", options: [] } },
          ],
          closed: null,
        },
        expectedWaitId: "wait-t09-q",
      },
      {
        label: "open-card",
        activeId: "sess-t09-card",
        snapshot: {
          session_id: "sess-t09-card",
          mode: "add",
          cursor: 1,
          pending: { id: "wait-t09-card", kind: "card" },
          can_stop: true,
          current_status: null,
          events: [{ seq: 1, data: makeS04Card("wait-t09-card") }],
          closed: null,
        },
        expectedWaitId: "wait-t09-card",
      },
      {
        label: "protected-install",
        activeId: "sess-t09-inst",
        snapshot: {
          session_id: "sess-t09-inst",
          mode: "add",
          cursor: 2,
          pending: null,
          can_stop: false,
          current_status: { kind: "status", text: "Устанавливаю логгеры…", can_stop: false },
          events: [{ seq: 1, data: makeS04Card("wait-t09-done") }],
          closed: null,
        },
        isProtected: true,
      },
    ];

    for (const st of chatStates) {
      const firstDetailDeferred = createDeferred<Response>();
      const backend = createMockBackend({
        servers: SAME_NAME_SERVERS,
        serverDetails: SAME_NAME_DETAILS,
        registry: st.activeId
          ? {
              active_session_id: st.activeId,
              sessions: [
                {
                  session_id: st.activeId,
                  mode: st.snapshot!.mode,
                  title: st.label,
                },
              ],
            }
          : { active_session_id: null, sessions: [] },
        snapshots: st.activeId && st.snapshot ? { [st.activeId]: st.snapshot } : {},
      });

      backend.routeOverride = (method, url) => {
        if (method === "GET" && url === "/servers/srv-u15-a") {
          return firstDetailDeferred.promise;
        }
        return undefined;
      };

      const uninstall = backend.install();
      try {
        render(
          <App
            apiClient={new StackhandApiClient("")}
            initialView={
              st.activeId
                ? { kind: "session", sessionId: st.activeId, isArchiveView: false }
                : { kind: "new-chat" }
            }
          />,
        );

        const sidebar = screen.getByRole("complementary", { name: "Навигация" });
        const inputCallsBefore = backend.requests.filter((r) => r.method === "POST").length;

        // Open Серверы -> click 1st Бухгалтерия (delayed) -> go back -> click 2nd Бухгалтерия -> resolve 1st late!
        await user.click(within(sidebar).getByRole("button", { name: "Серверы" }));
        await screen.findByText("10.0.1.10");
        await user.click(screen.getByText("10.0.1.10"));
        await screen.findByText("Загрузка сведений о сервере…");

        await user.click(screen.getByRole("button", { name: "К списку серверов" }));
        await user.click(await screen.findByText("10.0.1.20"));
        await screen.findByText("Резервный сервер бухгалтерии с веб-доступом");

        // Resolve delayed first server detail -> MUST NOT overwrite 2nd server detail!
        await act(async () => {
          firstDetailDeferred.resolve(jsonResponse(200, SAME_NAME_DETAILS["srv-u15-a"]));
          await Promise.resolve();
        });
        expect(screen.getByText("Резервный сервер бухгалтерии с веб-доступом")).toBeInTheDocument();
        expect(screen.queryByText("Основной сервер 1С бухгалтерии")).toBeNull();

        // ZERO POST /sessions or /input calls occurred during server inspection!
        expect(backend.requests.filter((r) => r.method === "POST")).toHaveLength(inputCallsBefore);

        // Return to active chat and verify exact state preserved (wait_id / protected install)!
        if (st.activeId) {
          await user.click(within(sidebar).getByRole("button", { name: st.label }));
          if (st.expectedWaitId === "wait-t09-q") {
            await screen.findByText("Какой сервер?");
            expect(screen.getByLabelText("Ваш ответ")).toBeInTheDocument();
          } else if (st.expectedWaitId === "wait-t09-card") {
            await screen.findByText("Карточка сервера");
            expect(screen.getByRole("button", { name: "Подтвердить" })).toBeInTheDocument();
          } else if (st.isProtected) {
            await screen.findByText("Устанавливаю логгеры…");
            expect(within(sidebar).getByRole("button", { name: "Добавить сервер" })).toBeDisabled();
          }
        }
      } finally {
        uninstall();
        cleanup();
      }
    }

    // U-P7-T10: DB 500 on BOTH GET /servers and GET /servers/{id} -> error UI -> retry recovers!
    let failList = true;
    let failDetail = true;
    const dbBackend = createMockBackend({
      servers: SAME_NAME_SERVERS,
      serverDetails: SAME_NAME_DETAILS,
    });
    dbBackend.routeOverride = (method, url) => {
      if (method === "GET" && url === "/servers" && failList) {
        return jsonResponse(500, { code: "storage_unavailable", message: "База данных временно недоступна." });
      }
      if (method === "GET" && url === "/servers/srv-u15-a" && failDetail) {
        return jsonResponse(500, { code: "storage_unavailable", message: "База данных временно недоступна." });
      }
      return undefined;
    };

    const uninstallDb = dbBackend.install();
    try {
      render(<App apiClient={new StackhandApiClient("")} initialView={{ kind: "servers" }} />);

      await screen.findByRole("alert");
      expect(screen.getByText(/Не удалось загрузить список серверов/i)).toBeInTheDocument();

      // Recover list -> retry succeeds!
      failList = false;
      await user.click(screen.getByRole("button", { name: "Повторить" }));
      await screen.findByText("10.0.1.10");

      // Open server detail -> 500 error UI -> recover -> retry succeeds!
      await user.click(screen.getByText("10.0.1.10"));
      await screen.findByRole("alert");
      expect(screen.getByText(/Не удалось загрузить сведения о сервере/i)).toBeInTheDocument();

      failDetail = false;
      await user.click(screen.getByRole("button", { name: "Повторить" }));
      await screen.findByText("Основной сервер 1С бухгалтерии");
    } finally {
      uninstallDb();
    }
  });

  it("U-P7-T14: §2.2 archive fidelity across finals (incl. stopped & new_chat) — zero transient status, zero thinking, zero editors", async () => {
    const finals: Array<{ sid: string; mode: "work" | "add"; reason: CloseReason; sysText: string }> = [
      { sid: "arch-stopped", mode: "work", reason: "stopped", sysText: "Чат остановлен инженером." },
      { sid: "arch-new-chat", mode: "work", reason: "new_chat", sysText: "Чат закрыт при открытии нового чата." },
      { sid: "arch-added", mode: "add", reason: "added", sysText: "Сервер srv-1c добавлен." },
      { sid: "arch-deny", mode: "add", reason: "deny", sysText: "Добавление отменено." },
      { sid: "arch-last-card", mode: "add", reason: "last_card", sysText: "Достигнут лимит в три редакции." },
      { sid: "arch-install-fail", mode: "add", reason: "install_failed", sysText: "Не удалось установить логгеры." },
    ];

    const snapshots: Record<string, SessionSnapshotResponse> = {};
    for (const f of finals) {
      snapshots[f.sid] = {
        session_id: f.sid,
        mode: f.mode,
        cursor: 3,
        pending: null,
        can_stop: false,
        current_status: null,
        events:
          f.mode === "work"
            ? [
                { seq: 1, data: { kind: "message", message_id: `${f.sid}-u`, speaker: "user", text: `Вопрос ${f.reason}` } },
                { seq: 2, data: { kind: "message", message_id: `${f.sid}-a`, speaker: "assistant", text: `Ответ ${f.reason}` } },
                { seq: 3, data: { kind: "message", message_id: `${f.sid}-s`, speaker: "system", text: f.sysText } },
              ]
            : [
                { seq: 1, data: makeS04Card(`${f.sid}-c`) },
                { seq: 2, data: { kind: "message", message_id: `${f.sid}-s`, speaker: "system", text: f.sysText } },
              ],
        closed: { kind: "closed", reason: f.reason },
      };
    }

    const backend = createMockBackend({
      registry: {
        active_session_id: null,
        sessions: finals.map((f) => ({ session_id: f.sid, mode: f.mode, title: f.sid })),
      },
      snapshots,
    });

    const uninstall = backend.install();
    try {
      for (const f of finals) {
        const { container } = render(
          <App
            apiClient={new StackhandApiClient("")}
            initialView={{ kind: "session", sessionId: f.sid, isArchiveView: true }}
          />,
        );
        await screen.findByText("Только просмотр");
        expect(screen.getByText(f.sysText)).toBeInTheDocument();
        // Zero transient status indicators, zero editors, zero consent buttons, zero thinking!
        expect(container.querySelector(".sr-status")).toBeNull();
        expect(container.querySelectorAll("textarea")).toHaveLength(0);
        expect(screen.queryByRole("button", { name: "Подтвердить" })).toBeNull();
        expect(screen.queryByRole("button", { name: "Отказаться" })).toBeNull();
        expect(screen.queryByRole("button", { name: "Отправить ответ" })).toBeNull();
        expect(container.textContent).not.toContain("thinking");
        cleanup();
      }
    } finally {
      uninstall();
    }
  });
});
