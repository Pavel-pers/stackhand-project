import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { App } from "../App";
import { AssistantText, parseInlineBold } from "../components/AssistantText";
import { createMockBackend } from "./testUtils";

const PRODUCTION_SOURCES = import.meta.glob<string>(
  [
    "../App.tsx",
    "../main.tsx",
    "../components/**/*.{ts,tsx}",
    "../state/**/*.{ts,tsx}",
    "../utils/**/*.{ts,tsx}",
  ],
  { query: "?raw", import: "default", eager: true },
);

describe("U-P8 Task 1: Safe inline **bold** rendering for assistant replies", () => {
  describe("parseInlineBold linear-time pure parser", () => {
    it("parses multiple bold spans on a single line and preserves surrounding text & punctuation", () => {
      expect(parseInlineBold("**web-01** и **acc-01** работают")).toEqual([
        { kind: "bold", text: "web-01" },
        { kind: "text", text: " и " },
        { kind: "bold", text: "acc-01" },
        { kind: "text", text: " работают" },
      ]);

      expect(parseInlineBold("**web-01**: **Итог:** CPU 92%.")).toEqual([
        { kind: "bold", text: "web-01" },
        { kind: "text", text: ": " },
        { kind: "bold", text: "Итог:" },
        { kind: "text", text: " CPU 92%." },
      ]);
    });

    it("does not span across newlines so unclosed ** on line 1 cannot swallow line 2", () => {
      const input = "Первая строка **незакрытый маркер\nВторая строка **web-01** работает\n**Итог:** ок";
      expect(parseInlineBold(input)).toEqual([
        { kind: "text", text: "Первая строка **незакрытый маркер\nВторая строка " },
        { kind: "bold", text: "web-01" },
        { kind: "text", text: " работает\n" },
        { kind: "bold", text: "Итог:" },
        { kind: "text", text: " ок" },
      ]);
    });

    it("leaves single asterisks (cron, bullets, multiplication) untouched", () => {
      const cron = "0 2 * * * /usr/local/bin/backup.sh\n* * * * * root /bin/true";
      expect(parseInlineBold(cron)).toEqual([{ kind: "text", text: cron }]);

      const bullets = "* первый пункт\n* второй пункт\n2 * 3 = 6";
      expect(parseInlineBold(bullets)).toEqual([{ kind: "text", text: bullets }]);

      // Single `*` inside bold does not prematurely terminate `**...**`.
      expect(parseInlineBold("Расписание: **cron * * * * * активен**")).toEqual([
        { kind: "text", text: "Расписание: " },
        { kind: "bold", text: "cron * * * * * активен" },
      ]);
    });

    it("keeps unmatched **, empty ****, longer runs, and whitespace-only ** ** literal with zero dropped chars", () => {
      expect(parseInlineBold("Одиночный ** маркер")).toEqual([
        { kind: "text", text: "Одиночный ** маркер" },
      ]);
      expect(parseInlineBold("****")).toEqual([{ kind: "text", text: "****" }]);
      expect(parseInlineBold("Пароль: **** и **web-01**")).toEqual([
        { kind: "text", text: "Пароль: **** и " },
        { kind: "bold", text: "web-01" },
      ]);
      expect(parseInlineBold("******")).toEqual([{ kind: "text", text: "******" }]);
      expect(parseInlineBold("Пустые **   ** и **acc-01**")).toEqual([
        { kind: "text", text: "Пустые **   ** и " },
        { kind: "bold", text: "acc-01" },
      ]);
      expect(parseInlineBold("**ok** и **dangling")).toEqual([
        { kind: "bold", text: "ok" },
        { kind: "text", text: " и **dangling" },
      ]);
      expect(parseInlineBold("***web-01***")).toEqual([
        { kind: "text", text: "*" },
        { kind: "bold", text: "web-01" },
        { kind: "text", text: "*" },
      ]);
      expect(parseInlineBold("")).toEqual([]);
    });

    it("runs in linear O(N) time on adversarial asterisk payloads", () => {
      const t0 = performance.now();
      const longStars = "**".repeat(25_000);
      const longUnclosed = `**unclosed ${"a".repeat(50_000)}`;
      const manyPairs = "**web-01** ".repeat(5_000);

      expect(parseInlineBold(longStars)).toEqual([{ kind: "text", text: longStars }]);
      expect(parseInlineBold(longUnclosed)).toEqual([{ kind: "text", text: longUnclosed }]);
      const pairs = parseInlineBold(manyPairs);
      expect(pairs.filter((s) => s.kind === "bold")).toHaveLength(5_000);
      expect(performance.now() - t0).toBeLessThan(1_000);
    });
  });

  describe("DOM rendering, XSS safety, live & archived chat views, and plain user messages", () => {
    it("neutralizes XSS payloads in DOM with zero injected elements", () => {
      const payload = "**<script>alert(1)</script>** и <img src=x onerror=alert(1)>";
      const { container } = render(<AssistantText text={payload} />);

      expect(container.querySelectorAll("script")).toHaveLength(0);
      expect(container.querySelectorAll("img")).toHaveLength(0);

      const copy = container.querySelector(".an-copy");
      expect(copy).not.toBeNull();
      const strongs = copy!.querySelectorAll("strong");
      expect(strongs).toHaveLength(1);
      expect(strongs[0]!.textContent).toBe("<script>alert(1)</script>");
      expect(copy!.textContent).toBe("<script>alert(1)</script> и <img src=x onerror=alert(1)>");
    });

    it("contains zero dangerouslySetInnerHTML occurrences across frontend/src", () => {
      const entries = Object.entries(PRODUCTION_SOURCES);
      expect(entries.length).toBeGreaterThan(5);
      for (const [filePath, source] of entries) {
        expect(source, `${filePath} must not use dangerouslySetInnerHTML`).not.toContain(
          "dangerouslySetInnerHTML",
        );
      }
    });

    it("renders **bold** as <strong> in live chat (both standard and post-question turns) while keeping user prompts plain text", async () => {
      const backend = createMockBackend();
      const sid = "sess-live-bold";
      backend.registry = {
        active_session_id: sid,
        sessions: [{ session_id: sid, mode: "work", title: "Проверка серверов" }],
      };
      backend.snapshots[sid] = {
        session_id: sid,
        mode: "work",
        cursor: 6,
        pending: { id: "wait-next", kind: "prompt" },
        can_stop: true,
        current_status: null,
        events: [
          {
            seq: 1,
            data: {
              kind: "message",
              message_id: "u-1",
              speaker: "user",
              text: "Проверь **web-01** и **acc-01**",
            },
          },
          {
            seq: 2,
            data: {
              kind: "question",
              wait_id: "q-1",
              text: "Уточните период проверки",
              options: ["24 часа"],
            },
          },
          {
            seq: 3,
            data: {
              kind: "message",
              message_id: "u-reply-1",
              speaker: "user",
              text: "**24 часа**",
            },
          },
          {
            seq: 4,
            data: {
              kind: "message",
              message_id: "a-1",
              speaker: "assistant",
              text: "**web-01**: норма, **acc-01** и **Итог:** диск 81%.\nCron: 0 2 * * * /backup.sh",
            },
          },
          {
            seq: 5,
            data: {
              kind: "message",
              message_id: "u-2",
              speaker: "user",
              text: "А проверь **foo** на втором ходу",
            },
          },
          {
            seq: 6,
            data: {
              kind: "message",
              message_id: "a-2",
              speaker: "assistant",
              text: "**<script>alert(1)</script>** на **web-01** без <img src=x onerror=alert(1)>",
            },
          },
        ],
        closed: null,
      };

      const cleanup = backend.install();
      try {
        const { container } = render(
          <App initialView={{ kind: "session", sessionId: sid, isArchiveView: false }} />,
        );

        await waitFor(() => {
          expect(container.querySelectorAll(".an-agent .an-copy")).toHaveLength(2);
        });

        // 1. User messages stay strictly plain text (both initial `.qs-prompt` and `.an-owner .an-copy`).
        const initialPrompt = container.querySelector(".qs-prompt");
        expect(initialPrompt?.textContent).toBe("Проверь **web-01** и **acc-01**");
        expect(initialPrompt?.querySelectorAll("strong")).toHaveLength(0);

        const secondUserCopy = container.querySelector(".an-owner .an-copy");
        expect(secondUserCopy?.textContent).toBe("А проверь **foo** на втором ходу");
        expect(secondUserCopy?.querySelectorAll("strong")).toHaveLength(0);

        // 2. First turn assistant reply (post-question-card branch in ChatSessionView) renders `<strong>`.
        const agentCopies = container.querySelectorAll(".an-agent .an-copy");
        const firstAns = agentCopies[0]!;
        expect(Array.from(firstAns.querySelectorAll("strong")).map((el) => el.textContent)).toEqual([
          "web-01",
          "acc-01",
          "Итог:",
        ]);
        expect(firstAns.textContent).not.toContain("**");
        expect(firstAns.textContent).toContain("0 2 * * * /backup.sh");

        // 3. Second turn assistant reply (standard/subsequent branch in ChatSessionView) renders `<strong>` + safe XSS text.
        const secondAns = agentCopies[1]!;
        expect(container.querySelectorAll("script")).toHaveLength(0);
        expect(container.querySelectorAll("img")).toHaveLength(0);
        expect(Array.from(secondAns.querySelectorAll("strong")).map((el) => el.textContent)).toEqual([
          "<script>alert(1)</script>",
          "web-01",
        ]);
        expect(secondAns.textContent).toBe(
          "<script>alert(1)</script> на web-01 без <img src=x onerror=alert(1)>",
        );
      } finally {
        cleanup();
      }
    });

    it("renders **bold** as <strong> in archived chat views (both standard and post-question archives)", async () => {
      const backend = createMockBackend();
      const archStandard = "sess-arch-std";
      const archWithCard = "sess-arch-card";
      backend.registry = {
        active_session_id: null,
        sessions: [
          { session_id: archStandard, mode: "work", title: "Архив обычный" },
          { session_id: archWithCard, mode: "work", title: "Архив с уточнением" },
        ],
      };
      backend.snapshots[archStandard] = {
        session_id: archStandard,
        mode: "work",
        cursor: 3,
        pending: null,
        can_stop: false,
        current_status: null,
        events: [
          {
            seq: 1,
            data: {
              kind: "message",
              message_id: "au-1",
              speaker: "user",
              text: "Посмотри **acc-01**",
            },
          },
          {
            seq: 2,
            data: {
              kind: "message",
              message_id: "aa-1",
              speaker: "assistant",
              text: "**Итог:** сервер **acc-01** доступен, маркер **** сохранён.",
            },
          },
          {
            seq: 3,
            data: { kind: "closed", reason: "stopped" },
          },
        ],
        closed: { kind: "closed", reason: "stopped" },
      };
      backend.snapshots[archWithCard] = {
        session_id: archWithCard,
        mode: "work",
        cursor: 5,
        pending: null,
        can_stop: false,
        current_status: null,
        events: [
          {
            seq: 1,
            data: {
              kind: "message",
              message_id: "cu-1",
              speaker: "user",
              text: "Что с **web-01**?",
            },
          },
          {
            seq: 2,
            data: {
              kind: "question",
              wait_id: "cq-1",
              text: "Какой сервис?",
              options: ["nginx"],
            },
          },
          {
            seq: 3,
            data: {
              kind: "message",
              message_id: "cr-1",
              speaker: "user",
              text: "nginx",
            },
          },
          {
            seq: 4,
            data: {
              kind: "message",
              message_id: "ca-1",
              speaker: "assistant",
              text: "На **web-01** сервис **nginx** активен.",
            },
          },
          {
            seq: 5,
            data: { kind: "closed", reason: "stopped" },
          },
        ],
        closed: { kind: "closed", reason: "stopped" },
      };

      const cleanup = backend.install();
      try {
        // 1. Standard archived work session
        const firstRender = render(
          <App initialView={{ kind: "session", sessionId: archStandard, isArchiveView: true }} />,
        );
        await waitFor(() => {
          expect(screen.getByText("Архив чата")).toBeInTheDocument();
        });

        const stdUserCopy = firstRender.container.querySelector(".an-owner .an-copy");
        expect(stdUserCopy?.textContent).toBe("Посмотри **acc-01**");
        expect(stdUserCopy?.querySelectorAll("strong")).toHaveLength(0);

        const stdAgentCopy = firstRender.container.querySelector(".an-agent .an-copy");
        expect(
          Array.from(stdAgentCopy!.querySelectorAll("strong")).map((el) => el.textContent),
        ).toEqual(["Итог:", "acc-01"]);
        expect(stdAgentCopy!.textContent).toBe("Итог: сервер acc-01 доступен, маркер **** сохранён.");
        firstRender.unmount();

        // 2. Archived work session with initial clarifying question card
        const secondRender = render(
          <App initialView={{ kind: "session", sessionId: archWithCard, isArchiveView: true }} />,
        );
        await waitFor(() => {
          expect(secondRender.container.querySelector(".an-agent .an-copy")).not.toBeNull();
        });

        const cardUserPrompt = secondRender.container.querySelector(".qs-prompt");
        expect(cardUserPrompt?.textContent).toBe("Что с **web-01**?");
        expect(cardUserPrompt?.querySelectorAll("strong")).toHaveLength(0);

        const cardAgentCopy = secondRender.container.querySelector(".an-agent .an-copy");
        expect(
          Array.from(cardAgentCopy!.querySelectorAll("strong")).map((el) => el.textContent),
        ).toEqual(["web-01", "nginx"]);
        expect(cardAgentCopy!.textContent).toBe("На web-01 сервис nginx активен.");
        secondRender.unmount();
      } finally {
        cleanup();
      }
    });
  });
});
