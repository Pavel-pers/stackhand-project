import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { App } from "../App";
import type { SessionSnapshotResponse } from "../api/types";
import {
  MockEventSource,
  createMockBackend,
  jsonResponse,
} from "./testUtils";

describe("U-P4 Shell & Working Chat (U-P4-T01..U-P4-T06)", () => {
  it("U-P4-T01: menu drawer, Tab/Shift+Tab focus trap, Escape, .sh-foot local LLM notice, whitespace guard, Shift+Enter, held Enter & IME", async () => {
    const backend = createMockBackend();
    let createdCount = 0;
    let promptInputs: Array<{ command_id: string; input: { kind: string; wait_id?: string; text?: string } }> = [];

    backend.routeOverride = (method, url, body) => {
      if (method === "POST" && url === "/sessions") {
        createdCount += 1;
        const sid = `sess-t01-${String(createdCount)}`;
        backend.registry = {
          active_session_id: sid,
          sessions: [{ session_id: sid, mode: "work", title: "Новый чат" }],
        };
        backend.snapshots[sid] = {
          session_id: sid,
          mode: "work",
          cursor: 0,
          pending: { id: "wait-p1", kind: "prompt" },
          can_stop: true,
          current_status: null,
          events: [],
          closed: null,
        };
        return jsonResponse(200, { session_id: sid, cursor: 0 });
      }
      if (method === "POST" && url.endsWith("/input")) {
        const sid = url.slice("/sessions/".length, -"/input".length);
        const payload = body as { command_id: string; input: { kind: string; wait_id?: string; text?: string } };
        promptInputs.push(payload);
        backend.registry = {
          active_session_id: sid,
          sessions: [{ session_id: sid, mode: "work", title: payload.input.text ?? "Чат" }],
        };
        backend.snapshots[sid] = {
          session_id: sid,
          mode: "work",
          cursor: 2,
          pending: null,
          can_stop: true,
          current_status: { kind: "status", text: "Читаю описания серверов…", can_stop: true },
          events: [
            {
              seq: 1,
              data: {
                kind: "message",
                message_id: "m-user-1",
                speaker: "user",
                text: payload.input.text ?? "",
              },
            },
          ],
          closed: null,
        };
        return jsonResponse(200, { session_id: sid, cursor: 2 });
      }
      return undefined;
    };

    const cleanup = backend.install();
    try {
      const user = userEvent.setup();
      render(<App />);

      // 1. Sidebar footer discloses local LLM + journal logging with zero demo wording
      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      expect(within(sidebar).getByText("Локальная LLM")).toBeInTheDocument();
      expect(
        within(sidebar).getByText(/запросы и действия записываются в журнал/i),
      ).toBeInTheDocument();
      expect(sidebar.textContent).not.toMatch(/Макет|В рабочей версии|demoBar/i);

      // 2. Narrow-screen drawer open -> initial focus on `Закрыть меню`, Tab/Shift+Tab trapped inside sidebar, Escape closes
      const openMenuBtn = screen.getByRole("button", { name: "Открыть меню" });
      await user.click(openMenuBtn);

      const closeMenuBtn = within(sidebar).getByRole("button", { name: "Закрыть меню" });
      expect(document.activeElement).toBe(closeMenuBtn);

      // Shift+Tab from first control in sidebar wraps to last control inside sidebar
      fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
      expect(sidebar.contains(document.activeElement)).toBe(true);
      expect(document.activeElement).not.toBe(closeMenuBtn);

      // Tab from last control in sidebar wraps back to first (`Закрыть меню`)
      fireEvent.keyDown(document, { key: "Tab", shiftKey: false });
      expect(document.activeElement).toBe(closeMenuBtn);

      // Escape closes drawer cleanly
      fireEvent.keyDown(document, { key: "Escape" });
      expect(document.querySelector(".sh-screen.with-drawer")).toBeNull();

      // 3. Empty & whitespace-only input blocked from sending
      const composer = screen.getByRole("textbox", { name: "Вопрос о серверах" });
      const sendBtn = screen.getByRole("button", { name: "Отправить вопрос" });
      expect(sendBtn).toBeDisabled();

      await user.type(composer, "   \n   ");
      expect(sendBtn).toBeDisabled();
      fireEvent.keyDown(composer, { key: "Enter" });
      expect(createdCount).toBe(0);

      // 4. Shift+Enter preserves newline; IME composition & held Enter (`repeat: true`) ignored
      await user.clear(composer);
      await user.type(composer, "Первая строка{Shift>}{Enter}{/Shift}Вторая строка");
      expect((composer as HTMLTextAreaElement).value).toBe("Первая строка\nВторая строка");
      expect(createdCount).toBe(0);

      // IME composing Enter -> ignored
      fireEvent.keyDown(composer, { key: "Enter", isComposing: true });
      expect(createdCount).toBe(0);

      // Held Enter (`repeat: true`) -> ignored
      fireEvent.keyDown(composer, { key: "Enter", repeat: true });
      expect(createdCount).toBe(0);

      // Real Enter -> exactly ONE POST /sessions + ONE `prompt` input preserving newline!
      fireEvent.keyDown(composer, { key: "Enter", repeat: false });
      await waitFor(() => {
        expect(screen.getByRole("status")).toHaveTextContent("Читаю описания серверов…");
      });

      expect(createdCount).toBe(1);
      expect(promptInputs).toHaveLength(1);
      expect(promptInputs[0]!.input).toEqual({
        kind: "prompt",
        wait_id: "wait-p1",
        text: "Первая строка\nВторая строка",
      });
    } finally {
      cleanup();
    }
  });

  it("U-P4-T02: S01 options in text (options=[]) vs options only in options[] (rendered once, 1 input) & S02 partial-answer preservation", async () => {
    // Part A: S01 with options embedded in `text` and `options: []`
    const runS01 = async (questionText: string, options: string[]) => {
      const backend = createMockBackend();
      const sentReplies: unknown[] = [];

      backend.registry = {
        active_session_id: "sess-s01",
        sessions: [
          { session_id: "sess-s01", mode: "work", title: "Сколько места на сервере бухгалтерии?" },
        ],
      };
      backend.snapshots["sess-s01"] = {
        session_id: "sess-s01",
        mode: "work",
        cursor: 2,
        pending: { id: "w-s01", kind: "question" },
        can_stop: true,
        current_status: null,
        events: [
          {
            seq: 1,
            data: {
              kind: "message",
              message_id: "m-u1",
              speaker: "user",
              text: "Сколько места на сервере бухгалтерии?",
            },
          },
          {
            seq: 2,
            data: {
              kind: "question",
              wait_id: "w-s01",
              text: questionText,
              options,
            },
          },
        ],
        closed: null,
      };

      backend.routeOverride = (method, url, body) => {
        if (method === "POST" && url === "/sessions/sess-s01/input") {
          sentReplies.push(body);
          backend.snapshots["sess-s01"] = {
            ...backend.snapshots["sess-s01"]!,
            cursor: 4,
            pending: { id: "w-p2", kind: "prompt" },
            events: [
              ...backend.snapshots["sess-s01"]!.events,
              {
                seq: 3,
                data: { kind: "message", message_id: "m-u2", speaker: "user", text: "На сервере 1С." },
              },
              {
                seq: 4,
                data: {
                  kind: "message",
                  message_id: "m-a1",
                  speaker: "assistant",
                  text: "По журналу дисков за 9 декабря к 14:22 на srv-1c было свободно 84 ГБ из 200 ГБ.",
                },
              },
            ],
          };
          return jsonResponse(200, { session_id: "sess-s01", cursor: 4 });
        }
        return undefined;
      };

      const cleanup = backend.install();
      let unmount: (() => void) | null = null;
      try {
        const user = userEvent.setup();
        ({ unmount } = render(
          <App initialView={{ kind: "session", sessionId: "sess-s01", isArchiveView: false }} />,
        ));

        await waitFor(() => {
          expect(screen.getByRole("textbox", { name: "Ваш ответ" })).toBeInTheDocument();
        });

        // Verify exact single free-text input and options never duplicated
        expect(screen.getAllByRole("textbox", { name: "Ваш ответ" })).toHaveLength(1);
        const card = document.querySelector(".wk-card")!;
        expect(card.textContent?.match(/srv-1c/g)?.length).toBe(1);
        expect(card.textContent?.match(/acc-01/g)?.length).toBe(1);
        if (options.length === 0) {
          expect(card.querySelector(".qs-options")).toBeNull();
        } else {
          expect(card.querySelectorAll(".qs-options li")).toHaveLength(options.length);
        }

        await user.type(screen.getByRole("textbox", { name: "Ваш ответ" }), "На сервере 1С.");
        await user.click(screen.getByRole("button", { name: "Отправить ответ" }));

        await waitFor(() => {
          expect(
            screen.getByText(
              "По журналу дисков за 9 декабря к 14:22 на srv-1c было свободно 84 ГБ из 200 ГБ.",
            ),
          ).toBeInTheDocument();
        });
        expect(sentReplies).toHaveLength(1);
      } finally {
        unmount?.();
        cleanup();
      }
    };

    await runS01(
      "Где проверить свободное место — на srv-1c (10.0.1.5) или на acc-01 (10.0.1.7)?",
      [],
    );
    await runS01("На каком сервере проверить свободное место?", [
      "srv-1c (10.0.1.5) — 1С Бухгалтерия",
      "acc-01 (10.0.1.7) — Docker микросервисы",
    ]);

    // Part B: S02 partial-answer flow preserving period, numbers, and partial limitation verbatim
    const backendS02 = createMockBackend();
    backendS02.registry = {
      active_session_id: "sess-s02",
      sessions: [
        {
          session_id: "sess-s02",
          mode: "work",
          title: "Сравните загрузку CPU за сутки на сервере 1С и на сайте.",
        },
      ],
    };
    const partialQuestion =
      "По журналу нагрузки за 8 декабря средняя загрузка CPU на srv-1c составила 38 %. Сервер web-01 дважды не ответил по SSH.\nОтветить только по srv-1c?";
    const partialAnswer =
      "По журналу нагрузки за 8 декабря средняя загрузка CPU на srv-1c составила 38 %. Сравнить её с нагрузкой на web-01 не удалось. Сервер сайта недоступен по SSH.";

    backendS02.snapshots["sess-s02"] = {
      session_id: "sess-s02",
      mode: "work",
      cursor: 2,
      pending: { id: "w-s02", kind: "question" },
      can_stop: true,
      current_status: null,
      events: [
        {
          seq: 1,
          data: {
            kind: "message",
            message_id: "m-u1",
            speaker: "user",
            text: "Сравните загрузку CPU за сутки на сервере 1С и на сайте.",
          },
        },
        {
          seq: 2,
          data: { kind: "question", wait_id: "w-s02", text: partialQuestion, options: [] },
        },
      ],
      closed: null,
    };

    backendS02.routeOverride = (method, url) => {
      if (method === "POST" && url === "/sessions/sess-s02/input") {
        backendS02.snapshots["sess-s02"] = {
          ...backendS02.snapshots["sess-s02"]!,
          cursor: 4,
          pending: { id: "w-p2", kind: "prompt" },
          events: [
            ...backendS02.snapshots["sess-s02"]!.events,
            {
              seq: 3,
              data: {
                kind: "message",
                message_id: "m-u2",
                speaker: "user",
                text: "Ответьте по тому, что есть.",
              },
            },
            {
              seq: 4,
              data: {
                kind: "message",
                message_id: "m-a1",
                speaker: "assistant",
                text: partialAnswer,
              },
            },
          ],
        };
        return jsonResponse(200, { session_id: "sess-s02", cursor: 4 });
      }
      return undefined;
    };

    const cleanupS02 = backendS02.install();
    let unmountS02: (() => void) | null = null;
    try {
      const user = userEvent.setup();
      ({ unmount: unmountS02 } = render(
        <App initialView={{ kind: "session", sessionId: "sess-s02", isArchiveView: false }} />,
      ));

      await waitFor(() => {
        expect(screen.getByText(/Ответить только по srv-1c\?/)).toBeInTheDocument();
      });
      // Question card is NOT a final answer -> zero feedback buttons yet
      expect(screen.queryByRole("button", { name: "Полезно" })).toBeNull();

      await user.type(
        screen.getByRole("textbox", { name: "Ваш ответ" }),
        "Ответьте по тому, что есть.",
      );
      await user.click(screen.getByRole("button", { name: "Отправить ответ" }));

      await waitFor(() => {
        expect(screen.getByText(partialAnswer)).toBeInTheDocument();
      });
      expect(screen.getByRole("button", { name: "Полезно" })).toBeInTheDocument();
    } finally {
      unmountS02?.();
      cleanupS02();
    }
  });

  it("U-P4-T03: S03 7 clarifications -> question_limit (no 8th editor/no feedback), S05 3 exchanges in 1 session, S00 refusal feedback only on answers/refusals", async () => {
    // Part A: S03 7 answered clarifications ending with `question_limit`
    const s03Events: SessionSnapshotResponse["events"] = [
      {
        seq: 1,
        data: { kind: "message", message_id: "m-u0", speaker: "user", text: "Что там у нас с нагрузкой?" },
      },
    ];
    let seq = 2;
    for (let i = 1; i <= 7; i++) {
      s03Events.push({
        seq: seq++,
        data: { kind: "question", wait_id: `w-q${String(i)}`, text: `Уточнение ${String(i)}?`, options: [] },
      });
      s03Events.push({
        seq: seq++,
        data: { kind: "message", message_id: `m-r${String(i)}`, speaker: "user", text: `Ответ ${String(i)}` },
      });
    }
    s03Events.push({
      seq: seq++,
      data: { kind: "message", message_id: "m-sys", speaker: "system", text: "Исчерпан лимит уточнений" },
    });
    s03Events.push({
      seq: seq++,
      data: { kind: "closed", reason: "question_limit" },
    });

    const backendS03 = createMockBackend({
      registry: {
        active_session_id: null,
        sessions: [{ session_id: "sess-s03", mode: "work", title: "Что там у нас с нагрузкой?" }],
      },
      snapshots: {
        "sess-s03": {
          session_id: "sess-s03",
          mode: "work",
          cursor: seq - 1,
          pending: null,
          can_stop: false,
          current_status: null,
          events: s03Events,
          closed: { kind: "closed", reason: "question_limit" },
        },
      },
    });

    const cleanupS03 = backendS03.install();
    let unmountS03: (() => void) | null = null;
    try {
      ({ unmount: unmountS03 } = render(
        <App initialView={{ kind: "session", sessionId: "sess-s03", isArchiveView: false }} />,
      ));
      await waitFor(() => {
        expect(screen.getByText("Исчерпан лимит уточнений")).toBeInTheDocument();
      });
      expect(document.querySelectorAll(".wk-card")).toHaveLength(7);
      // No 8th editor, no continuation, NO feedback buttons on questions/user/system messages!
      expect(screen.queryByRole("textbox", { name: "Ваш ответ" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Продолжить запрос" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Полезно" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Не помогло" })).toBeNull();
    } finally {
      unmountS03?.();
      cleanupS03();
    }

    // Part B: S05 3 exchanges in ONE session + S00 refusal feedback check
    const backendS05 = createMockBackend();
    backendS05.registry = {
      active_session_id: "sess-s05",
      sessions: [
        { session_id: "sess-s05", mode: "work", title: "Какая нагрузка на сервере 1С за сутки?" },
      ],
    };
    backendS05.snapshots["sess-s05"] = {
      session_id: "sess-s05",
      mode: "work",
      cursor: 2,
      pending: { id: "wait-p2", kind: "prompt" },
      can_stop: true,
      current_status: null,
      events: [
        {
          seq: 1,
          data: {
            kind: "message",
            message_id: "u1",
            speaker: "user",
            text: "Какая нагрузка на сервере 1С за сутки?",
          },
        },
        {
          seq: 2,
          data: {
            kind: "message",
            message_id: "a1",
            speaker: "assistant",
            text: "По журналу нагрузки за 8 декабря средняя загрузка CPU на srv-1c составила 38 %.",
          },
        },
      ],
      closed: null,
    };

    const inputSids: string[] = [];
    let exchange = 1;
    backendS05.routeOverride = (method, url, body) => {
      if (method === "POST" && url === "/sessions/sess-s05/input") {
        exchange += 1;
        inputSids.push("sess-s05");
        const req = body as { input: { kind: string; wait_id: string; text: string } };
        const prev = backendS05.snapshots["sess-s05"]!;
        if (exchange === 2) {
          backendS05.snapshots["sess-s05"] = {
            ...prev,
            cursor: 4,
            pending: { id: "wait-p3", kind: "prompt" },
            events: [
              ...prev.events,
              { seq: 3, data: { kind: "message", message_id: "u2", speaker: "user", text: req.input.text } },
              {
                seq: 4,
                data: {
                  kind: "message",
                  message_id: "a2",
                  speaker: "assistant",
                  text: "За 2–8 декабря у srv-1c 42 %, у web-01 26 %.",
                },
              },
            ],
          };
          return jsonResponse(200, { session_id: "sess-s05", cursor: 4 });
        }
        // Exchange 3: refusal (counts as 3rd answer/refusal -> answer_limit close)
        backendS05.registry = {
          active_session_id: null,
          sessions: backendS05.registry.sessions,
        };
        backendS05.snapshots["sess-s05"] = {
          ...prev,
          cursor: 8,
          pending: null,
          can_stop: false,
          closed: { kind: "closed", reason: "answer_limit" },
          events: [
            ...prev.events,
            { seq: 5, data: { kind: "message", message_id: "u3", speaker: "user", text: req.input.text } },
            {
              seq: 6,
              data: {
                kind: "message",
                message_id: "a3-refusal",
                speaker: "assistant",
                text: "Проверки PostgreSQL пока недоступны. Данных о блокировках у меня нет.",
              },
            },
            {
              seq: 7,
              data: {
                kind: "message",
                message_id: "sys-limit",
                speaker: "system",
                text: "Лимит исчерпан, попробуйте снова",
              },
            },
            { seq: 8, data: { kind: "closed", reason: "answer_limit" } },
          ],
        };
        return jsonResponse(200, { session_id: "sess-s05", cursor: 8 });
      }
      return undefined;
    };

    const cleanupS05 = backendS05.install();
    try {
      const user = userEvent.setup();
      render(<App initialView={{ kind: "session", sessionId: "sess-s05", isArchiveView: false }} />);

      // Exchange 2
      await waitFor(() => {
        expect(screen.getByRole("button", { name: "Продолжить запрос" })).toBeInTheDocument();
      });
      await user.click(screen.getByRole("button", { name: "Продолжить запрос" }));
      await user.type(
        screen.getByRole("textbox", { name: "Продолжение запроса" }),
        "А за неделю и на сервере сайта?",
      );
      await user.click(screen.getByRole("button", { name: "Отправить вопрос" }));

      await waitFor(() => {
        expect(screen.getByText("За 2–8 декабря у srv-1c 42 %, у web-01 26 %.")).toBeInTheDocument();
      });

      // Exchange 3 (refusal)
      await user.click(screen.getByRole("button", { name: "Продолжить запрос" }));
      await user.type(
        screen.getByRole("textbox", { name: "Продолжение запроса" }),
        "Сколько было блокировок в базе за сутки?",
      );
      await user.click(screen.getByRole("button", { name: "Отправить вопрос" }));

      await waitFor(() => {
        expect(screen.getByText("Лимит исчерпан, попробуйте снова")).toBeInTheDocument();
      });

      // All 3 exchanges stayed in ONE session, single close outcome
      expect(inputSids).toEqual(["sess-s05", "sess-s05"]);
      expect(screen.getAllByText("Лимит исчерпан, попробуйте снова")).toHaveLength(1);
      // Feedback controls exist on all 3 assistant answers/refusal ONLY (not on system limit message or user prompts)
      expect(screen.getAllByRole("group", { name: "Оцените ответ" })).toHaveLength(3);

      // Evaluate refusal (`a3-refusal`) cleanly even after close!
      const refusalBlock = document.querySelector('[data-message-id="a3-refusal"]') as HTMLElement;
      await user.click(within(refusalBlock).getByRole("button", { name: "Полезно" }));
      await user.click(within(refusalBlock).getByRole("button", { name: "Отправить отзыв" }));
      await waitFor(() => {
        expect(within(refusalBlock).getByText("Отзыв отправлен")).toBeInTheDocument();
      });
      expect(backendS05.feedbackRecords).toHaveLength(1);
      expect(backendS05.feedbackRecords[0]!.message_id).toBe("a3-refusal");
    } finally {
      cleanupS05();
    }
  });

  it("U-P4-T04: feedback thumb switch preserving comment, Cancel with 0 HTTP calls, archive rating, lost-receipt retry preserving command_id, open wait untouched", async () => {
    const backend = createMockBackend({
      registry: {
        active_session_id: "sess-live",
        sessions: [
          { session_id: "sess-live", mode: "work", title: "Живой чат" },
          { session_id: "sess-arch", mode: "work", title: "Архивный чат" },
        ],
      },
      snapshots: {
        "sess-live": {
          session_id: "sess-live",
          mode: "work",
          cursor: 3,
          pending: { id: "wait-open-q", kind: "question" },
          can_stop: true,
          current_status: null,
          events: [
            { seq: 1, data: { kind: "message", message_id: "u1", speaker: "user", text: "Вопрос 1" } },
            { seq: 2, data: { kind: "message", message_id: "ans-1", speaker: "assistant", text: "Ответ 1" } },
            { seq: 3, data: { kind: "question", wait_id: "wait-open-q", text: "Уточнить период?", options: [] } },
          ],
          closed: null,
        },
        "sess-arch": {
          session_id: "sess-arch",
          mode: "work",
          cursor: 3,
          pending: null,
          can_stop: false,
          current_status: null,
          events: [
            { seq: 1, data: { kind: "message", message_id: "au1", speaker: "user", text: "Архивный вопрос" } },
            { seq: 2, data: { kind: "message", message_id: "ans-arch", speaker: "assistant", text: "Архивный ответ" } },
            { seq: 3, data: { kind: "closed", reason: "stopped" } },
          ],
          closed: { kind: "closed", reason: "stopped" },
        },
      },
    });

    let dropNextFeedback = false;
    const seenFeedbackCmds: Array<{ sid: string; command_id: string; message_id: string; rating: string; comment?: string }> = [];

    backend.routeOverride = (method, url, body) => {
      if (method === "POST" && url.endsWith("/feedback")) {
        const sid = url.slice("/sessions/".length, -"/feedback".length);
        const fb = body as { command_id: string; message_id: string; rating: string; comment?: string };
        seenFeedbackCmds.push({ sid, ...fb });
        if (dropNextFeedback) {
          dropNextFeedback = false;
          return Promise.reject(new TypeError("Simulated dropped receipt"));
        }
      }
      return undefined;
    };

    const cleanup = backend.install();
    try {
      const user = userEvent.setup();
      render(<App initialView={{ kind: "session", sessionId: "sess-live", isArchiveView: false }} />);

      await waitFor(() => {
        expect(screen.getByText("Ответ 1")).toBeInTheDocument();
      });

      const fb1 = document.querySelector('[data-message-id="ans-1"]') as HTMLElement;

      // 1. Select down, type comment, switch to up -> comment preserved, Cancel -> ZERO HTTP call!
      await user.click(within(fb1).getByRole("button", { name: "Не помогло" }));
      const commentBox = within(fb1).getByRole("textbox");
      await user.type(commentBox, "Нужно подробнее");
      await user.click(within(fb1).getByRole("button", { name: "Полезно" }));
      expect((within(fb1).getByRole("textbox") as HTMLTextAreaElement).value).toBe("Нужно подробнее");
      await user.click(within(fb1).getByRole("button", { name: "Отмена" }));
      expect(seenFeedbackCmds).toHaveLength(0);
      expect(within(fb1).queryByRole("textbox")).toBeNull();

      // 2. Submit with comment after simulated dropped receipt -> retries with IDENTICAL command_id; mark ONLY after 200!
      await user.click(within(fb1).getByRole("button", { name: "Полезно" }));
      await user.type(within(fb1).getByRole("textbox"), "Точный ответ");

      dropNextFeedback = true;
      await user.click(within(fb1).getByRole("button", { name: "Отправить отзыв" }));

      await waitFor(() => {
        expect(within(fb1).getByRole("alert")).toBeInTheDocument();
      });
      // Receipt was lost -> MUST NOT show "Отзыв отправлен" yet!
      expect(within(fb1).queryByText("Отзыв отправлен")).toBeNull();

      // Retry -> SAME command_id & payload!
      await user.click(within(fb1).getByRole("button", { name: "Отправить отзыв" }));
      await waitFor(() => {
        expect(within(fb1).getByText("Отзыв отправлен")).toBeInTheDocument();
      });
      expect(seenFeedbackCmds).toHaveLength(2);
      expect(seenFeedbackCmds[0]!.command_id).toBe(seenFeedbackCmds[1]!.command_id);
      expect(seenFeedbackCmds[1]!.message_id).toBe("ans-1");
      expect(seenFeedbackCmds[1]!.comment).toBe("Точный ответ");

      // Open pending question wait in live session is 100% UNTOUCHED!
      expect(screen.getByRole("textbox", { name: "Ваш ответ" })).toBeInTheDocument();
      expect(backend.requests.filter((r) => r.url.endsWith("/input"))).toHaveLength(0);

      // 3. Open archived chat and submit feedback WITHOUT comment -> zero graph resume!
      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      await user.click(within(sidebar).getByRole("button", { name: "Архивный чат" }));
      await waitFor(() => {
        expect(screen.getByText("Архив чата")).toBeInTheDocument();
      });
      const fbArch = document.querySelector('[data-message-id="ans-arch"]') as HTMLElement;
      await user.click(within(fbArch).getByRole("button", { name: "Не помогло" }));
      await user.click(within(fbArch).getByRole("button", { name: "Отправить отзыв" }));
      await waitFor(() => {
        expect(within(fbArch).getByText("Отзыв отправлен")).toBeInTheDocument();
      });
      expect(backend.feedbackRecords).toHaveLength(2);
      expect(backend.feedbackRecords[1]).toMatchObject({
        sessionId: "sess-arch",
        message_id: "ans-arch",
        rating: "down",
      });
      expect(backend.feedbackRecords[1]!.comment).toBeUndefined();
      expect(backend.requests.filter((r) => r.url.endsWith("/input"))).toHaveLength(0);
    } finally {
      cleanup();
    }
  });

  it("U-P4-T05: SSE gap/duplicate/stale-snapshot/disconnect recovery & wait_id-scoped draft preservation across archive round-trip", async () => {
    const backend = createMockBackend({
      registry: {
        active_session_id: "sess-t05",
        sessions: [
          { session_id: "sess-t05", mode: "work", title: "Тест потока" },
          { session_id: "sess-old", mode: "work", title: "Старый архив" },
        ],
      },
      snapshots: {
        "sess-t05": {
          session_id: "sess-t05",
          mode: "work",
          cursor: 2,
          pending: null,
          can_stop: true,
          current_status: { kind: "status", text: "Уточняю сервер…", can_stop: true },
          events: [
            { seq: 1, data: { kind: "message", message_id: "m-u1", speaker: "user", text: "Проверь диск" } },
            { seq: 2, data: { kind: "message", message_id: "m-a0", speaker: "assistant", text: "Предварительный ответ" } },
          ],
          closed: null,
        },
        "sess-old": {
          session_id: "sess-old",
          mode: "work",
          cursor: 2,
          pending: null,
          can_stop: false,
          current_status: null,
          events: [
            { seq: 1, data: { kind: "message", message_id: "ou1", speaker: "user", text: "Архив" } },
            { seq: 2, data: { kind: "closed", reason: "stopped" } },
          ],
          closed: { kind: "closed", reason: "stopped" },
        },
      },
    });

    // Simulate snapshot response sequence: first stale cursor=2 (after SSE already pushed seq=3), then fresh cursor=3
    let snapshotCallNum = 0;
    const snapWithWait1: SessionSnapshotResponse = {
      session_id: "sess-t05",
      mode: "work",
      cursor: 3,
      pending: { id: "wait-q1", kind: "question" },
      can_stop: true,
      current_status: null,
      events: [
        ...backend.snapshots["sess-t05"]!.events,
        {
          seq: 3,
          data: { kind: "question", wait_id: "wait-q1", text: "Какой сервер проверить?", options: [] },
        },
      ],
      closed: null,
    };

    backend.routeOverride = (method, url) => {
      if (method === "GET" && url === "/sessions/sess-t05") {
        snapshotCallNum += 1;
        if (snapshotCallNum === 1) {
          return jsonResponse(200, backend.snapshots["sess-t05"]);
        }
        if (snapshotCallNum === 2) {
          // Stale older snapshot (cursor=2) returned AFTER SSE already advanced cursor to 3!
          return jsonResponse(200, backend.snapshots["sess-t05"]);
        }
        return jsonResponse(200, backend.snapshots["sess-t05"]);
      }
      return undefined;
    };

    const cleanup = backend.install();
    try {
      const user = userEvent.setup();
      render(<App initialView={{ kind: "session", sessionId: "sess-t05", isArchiveView: false }} />);

      await waitFor(() => {
        expect(MockEventSource.instances).toHaveLength(1);
      });
      const es1 = MockEventSource.instances[0]!;
      expect(es1.url).toBe("/sessions/sess-t05/events?after=2");

      // Event seq=3 arrives between snapshot N=2 and SSE subscribe, THEN duplicate seq=3 arrives!
      act(() => {
        es1.emit(3, {
          kind: "question",
          wait_id: "wait-q1",
          text: "Какой сервер проверить?",
          options: [],
        });
        es1.emit(3, {
          kind: "question",
          wait_id: "wait-q1",
          text: "Какой сервер проверить?",
          options: [],
        });
      });

      // Stale snapshot (call 2, cursor=2) was ignored -> question stays rendered ONCE!
      await waitFor(() => {
        expect(screen.getAllByText("Какой сервер проверить?")).toHaveLength(1);
      });

      // Transient CONNECTING error keeps single subscription (NO parallel EventSource!)
      act(() => {
        es1.triggerConnectingError();
      });
      expect(MockEventSource.instances).toHaveLength(1);

      // Permanent CLOSED error recovers via fresh snapshot (now cursor=3 with pending=wait-q1) and opens ONE replacement stream at after=3!
      backend.snapshots["sess-t05"] = snapWithWait1;
      act(() => {
        es1.triggerClosedError();
      });

      await waitFor(() => {
        expect(MockEventSource.instances).toHaveLength(2);
      });
      expect(MockEventSource.instances[1]!.url).toBe("/sessions/sess-t05/events?after=3");
      expect(screen.getAllByText("Какой сервер проверить?")).toHaveLength(1);
      expect(screen.getAllByRole("textbox", { name: "Ваш ответ" })).toHaveLength(1);
      // Zero automatic input submitted!
      expect(backend.requests.filter((r) => r.url.endsWith("/input"))).toHaveLength(0);

      // Type drafts: reply draft for wait-q1, feedback draft on m-a0, and new-chat prompt draft!
      await user.type(screen.getByRole("textbox", { name: "Ваш ответ" }), "Черновик для wait-q1");
      const fbBlock = document.querySelector('[data-message-id="m-a0"]') as HTMLElement;
      await user.click(within(fbBlock).getByRole("button", { name: "Полезно" }));
      await user.type(within(fbBlock).getByRole("textbox"), "Черновик отзыва");

      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      await user.click(within(sidebar).getByRole("button", { name: "Новый чат" }));
      await user.type(
        screen.getByRole("textbox", { name: "Вопрос о серверах" }),
        "Черновик нового запроса",
      );

      // Visit archive and return to active chat while SAME wait-q1 is still open
      await user.click(within(sidebar).getByRole("button", { name: "Старый архив" }));
      await waitFor(() => {
        expect(screen.getByText("Архив чата")).toBeInTheDocument();
      });
      await user.click(within(sidebar).getByRole("button", { name: "Тест потока" }));

      await waitFor(() => {
        expect((screen.getByRole("textbox", { name: "Ваш ответ" }) as HTMLTextAreaElement).value).toBe(
          "Черновик для wait-q1",
        );
      });
      const fbAfterReturn = document.querySelector('[data-message-id="m-a0"]') as HTMLElement;
      expect((within(fbAfterReturn).getByRole("textbox") as HTMLTextAreaElement).value).toBe(
        "Черновик отзыва",
      );

      // Verify New Chat draft preserved too
      await user.click(within(sidebar).getByRole("button", { name: "Новый чат" }));
      expect(
        (screen.getByRole("textbox", { name: "Вопрос о серверах" }) as HTMLTextAreaElement).value,
      ).toBe("Черновик нового запроса");

      // Now go to archive while a NEW wait_id (`wait-q2`) replaces `wait-q1` on the server
      await user.click(within(sidebar).getByRole("button", { name: "Старый архив" }));
      backend.snapshots["sess-t05"] = {
        ...snapWithWait1,
        cursor: 5,
        pending: { id: "wait-q2", kind: "question" },
        events: [
          ...snapWithWait1.events,
          { seq: 4, data: { kind: "message", message_id: "m-r1", speaker: "user", text: "web-01" } },
          {
            seq: 5,
            data: { kind: "question", wait_id: "wait-q2", text: "За какой период проверить?", options: [] },
          },
        ],
      };

      await user.click(within(sidebar).getByRole("button", { name: "Тест потока" }));
      await waitFor(() => {
        expect(screen.getByText("За какой период проверить?")).toBeInTheDocument();
      });
      // Old reply draft for `wait-q1` MUST NOT prefill into `wait-q2`!
      expect((screen.getByRole("textbox", { name: "Ваш ответ" }) as HTMLTextAreaElement).value).toBe("");
    } finally {
      cleanup();
    }
  });

  it("U-P4-T06: Stop during active work, Stop during open wait, and crashed process archive without close reason or transient statuses", async () => {
    // Part A: Stop during active work -> single `stopped` outcome
    const runStopCase = async (snap: SessionSnapshotResponse) => {
      const backend = createMockBackend({
        registry: {
          active_session_id: snap.session_id,
          sessions: [{ session_id: snap.session_id, mode: "work", title: "Тест остановки" }],
        },
        snapshots: { [snap.session_id]: snap },
      });
      const stopPayloads: unknown[] = [];

      backend.routeOverride = (method, url, body) => {
        if (method === "POST" && url === `/sessions/${snap.session_id}/input`) {
          stopPayloads.push(body);
          backend.registry = {
            active_session_id: null,
            sessions: backend.registry.sessions,
          };
          backend.snapshots[snap.session_id] = {
            ...snap,
            cursor: snap.cursor + 2,
            pending: null,
            can_stop: false,
            current_status: null,
            closed: { kind: "closed", reason: "stopped" },
            events: [
              ...snap.events,
              {
                seq: snap.cursor + 1,
                data: {
                  kind: "message",
                  message_id: "m-stop",
                  speaker: "system",
                  text: "Работа остановлена инженером.",
                },
              },
              { seq: snap.cursor + 2, data: { kind: "closed", reason: "stopped" } },
            ],
          };
          return jsonResponse(200, { session_id: snap.session_id, cursor: snap.cursor + 2 });
        }
        return undefined;
      };

      const cleanup = backend.install();
      let unmount: (() => void) | null = null;
      try {
        const user = userEvent.setup();
        ({ unmount } = render(
          <App
            initialView={{ kind: "session", sessionId: snap.session_id, isArchiveView: false }}
          />,
        ));

        await waitFor(() => {
          expect(screen.getByRole("button", { name: "Остановить" })).toBeInTheDocument();
        });
        await user.click(screen.getByRole("button", { name: "Остановить" }));

        await waitFor(() => {
          expect(screen.getByText("Работа остановлена инженером.")).toBeInTheDocument();
        });
        expect(stopPayloads).toHaveLength(1);
        expect((stopPayloads[0] as { input: unknown }).input).toEqual({ kind: "stop" });
        expect(screen.getAllByText("Работа остановлена инженером.")).toHaveLength(1);
        expect(screen.queryByRole("button", { name: "Остановить" })).toBeNull();
        expect(screen.queryByRole("textbox", { name: "Ваш ответ" })).toBeNull();
      } finally {
        unmount?.();
        cleanup();
      }
    };

    // 1. Stop during active background work
    await runStopCase({
      session_id: "sess-stop-work",
      mode: "work",
      cursor: 1,
      pending: null,
      can_stop: true,
      current_status: { kind: "status", text: "Опрашиваю web-01…", can_stop: true },
      events: [{ seq: 1, data: { kind: "message", message_id: "u1", speaker: "user", text: "Проверь web-01" } }],
      closed: null,
    });

    // 2. Stop during open wait (question) -> wait cleared cleanly
    await runStopCase({
      session_id: "sess-stop-wait",
      mode: "work",
      cursor: 2,
      pending: { id: "w-1", kind: "question" },
      can_stop: true,
      current_status: null,
      events: [
        { seq: 1, data: { kind: "message", message_id: "u1", speaker: "user", text: "Проверь нагрузку" } },
        { seq: 2, data: { kind: "question", wait_id: "w-1", text: "На каком сервере?", options: [] } },
      ],
      closed: null,
    });

    // 3. Process crashed before writing `closed` -> read-only archive with saved replies, interrupted marker, ZERO transient statuses & ZERO fabricated close reason!
    const crashBackend = createMockBackend({
      registry: {
        active_session_id: null,
        sessions: [{ session_id: "sess-crashed", mode: "work", title: "Прерванный чат" }],
      },
      snapshots: {
        "sess-crashed": {
          session_id: "sess-crashed",
          mode: "work",
          cursor: 2,
          pending: null,
          can_stop: false,
          current_status: null,
          events: [
            { seq: 1, data: { kind: "message", message_id: "cu1", speaker: "user", text: "Запрос до сбоя" } },
            { seq: 2, data: { kind: "message", message_id: "ca1", speaker: "assistant", text: "Сохранённый ответ до сбоя" } },
          ],
          closed: null,
        },
      },
    });
    const cleanupCrash = crashBackend.install();
    try {
      const user = userEvent.setup();
      render(<App />);
      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      await waitFor(() => {
        expect(within(sidebar).getByRole("button", { name: "Прерванный чат" })).toBeInTheDocument();
      });
      await user.click(within(sidebar).getByRole("button", { name: "Прерванный чат" }));

      await waitFor(() => {
        expect(screen.getByText("Сохранённый ответ до сбоя")).toBeInTheDocument();
      });
      expect(screen.getByText("Архив чата")).toBeInTheDocument();
      expect(screen.getByText("Только просмотр")).toBeInTheDocument();
      expect(screen.getByText(/прервана до фиксации итога/i)).toBeInTheDocument();
      expect(document.querySelector(".sr-status")).toBeNull();
      expect(screen.queryByText(/Работа остановлена|Лимит исчерпан|Внутренняя ошибка/)).toBeNull();
    } finally {
      cleanupCrash();
    }
  });
});
