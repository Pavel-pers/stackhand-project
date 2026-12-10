import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { App } from "../App";
import type { CardEventData, SessionSnapshotResponse } from "../api/types";
import { LAST_CARD_WARNING_TEXT } from "../components/CardReviewPanel";
import {
  MockEventSource,
  createDeferred,
  createMockBackend,
  jsonResponse,
} from "./testUtils";

const S04_CARD: CardEventData = {
  kind: "card",
  wait_id: "wait-s04-c1",
  revision: 1,
  server_name: "srv-1c",
  short_desc: "Сервер 1С и PostgreSQL с резервным копированием на NAS.",
  tags: ["host", "unsupported:1c", "unsupported:db"],
  tags_short_desc: {
    host: "Ubuntu Linux, 8 ядер и 32 ГБ памяти.",
    "unsupported:1c": "Сервер приложений 1С:Предприятие.",
    "unsupported:db": "СУБД PostgreSQL для баз 1С.",
  },
  consent_text: "Подтверждая карточку, вы разрешаете установить логгеры только для тега host.",
};

const S06_CARD: CardEventData = {
  kind: "card",
  wait_id: "wait-s06-c1",
  revision: 1,
  server_name: "web-01",
  short_desc: "Основной веб-сервер сайта компании.",
  tags: ["host", "web", "docker"],
  tags_short_desc: {
    host: "Ubuntu Linux, 4 ядра и 8 ГБ памяти.",
    web: "Nginx обслуживает основной сайт.",
    docker: "Вспомогательные контейнеры приложения.",
  },
  consent_text: "Подтверждая карточку, вы разрешаете установить логгеры для тегов host, web, docker.",
};

const S07_TAGS = ["host", "docker"];
const S07_TAGS_SHORT = {
  host: "Ubuntu Linux, 4 ядра и 16 ГБ памяти.",
  docker: "Микросервисы бухгалтерии в Docker.",
};
const S07_CONSENT = "Подтверждая карточку, вы разрешаете установить логгеры для тегов host, docker.";

const S07_CARD_1: CardEventData = {
  kind: "card",
  wait_id: "wait-s07-c1",
  revision: 1,
  server_name: "account-01",
  short_desc: "Сервисы бухгалтерии в Docker.",
  tags: S07_TAGS,
  tags_short_desc: S07_TAGS_SHORT,
  consent_text: S07_CONSENT,
};

const S07_CARD_2: CardEventData = {
  kind: "card",
  wait_id: "wait-s07-c2",
  revision: 2,
  server_name: "acc-01",
  short_desc: "Сервисы бухгалтерии в Docker.",
  tags: S07_TAGS,
  tags_short_desc: S07_TAGS_SHORT,
  consent_text: S07_CONSENT,
};

const S07_CARD_3: CardEventData = {
  kind: "card",
  wait_id: "wait-s07-c3",
  revision: 3,
  server_name: "acc-01",
  short_desc: "Микросервисы бухгалтерии для расчёта зарплаты и экспорта проводок.",
  tags: S07_TAGS,
  tags_short_desc: S07_TAGS_SHORT,
  consent_text: S07_CONSENT,
};

describe("U-P5 Card Consent UI, Revisions 1–3, Protected Install & Add Archive (U08)", () => {
  it("U-P5-T01: S04 narrow viewport flow with NAS question, unsupported:* badges, consent only for host & zero canary SSH key leaks", async () => {
    const user = userEvent.setup();
    const canaryKey = "CANARY_U_P5_T01_FRONTEND_KEY_8821";
    const fullSshKey = `-----BEGIN OPENSSH PRIVATE KEY-----\n${canaryKey}\n-----END OPENSSH PRIVATE KEY-----`;

    // Narrow mobile viewport (<= 432px)
    const origInnerWidth = window.innerWidth;
    Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: 390 });

    const backend = createMockBackend();
    const sid = "sess-s04";
    backend.routeOverride = (method, url, body) => {
      if (method === "POST" && url === "/servers/preflight") {
        return jsonResponse(200, {
          admission_id: "adm-s04",
          operation_id: "op-s04",
          ip: "10.0.1.5",
          user: "ops",
        });
      }
      if (method === "POST" && url === "/sessions") {
        backend.registry = {
          active_session_id: sid,
          sessions: [{ session_id: sid, mode: "add", title: "Добавление сервера" }],
        };
        backend.snapshots[sid] = {
          session_id: sid,
          mode: "add",
          cursor: 1,
          pending: { id: "wait-s04-q1", kind: "question" },
          can_stop: true,
          current_status: null,
          events: [
            {
              seq: 1,
              data: {
                kind: "question",
                wait_id: "wait-s04-q1",
                text: "Каталог /backup не найден, обнаружен /mnt/nas/pg. Это NAS для резервных копий?",
                options: [],
              },
            },
          ],
          closed: null,
        };
        return jsonResponse(200, { session_id: sid, cursor: 1 });
      }
      if (method === "POST" && url === `/sessions/${sid}/input`) {
        const req = body as { input: { kind: string; wait_id?: string; text?: string } };
        if (req.input.kind === "reply") {
          backend.snapshots[sid] = {
            session_id: sid,
            mode: "add",
            cursor: 3,
            pending: { id: S04_CARD.wait_id, kind: "card" },
            can_stop: true,
            current_status: null,
            events: [
              ...backend.snapshots[sid]!.events,
              { seq: 2, data: { kind: "message", message_id: "m-u1", speaker: "user", text: req.input.text! } },
              { seq: 3, data: S04_CARD },
            ],
            closed: null,
          };
          return jsonResponse(200, { session_id: sid, cursor: 2 });
        }
        if (req.input.kind === "confirm") {
          backend.snapshots[sid] = {
            ...backend.snapshots[sid]!,
            cursor: 4,
            pending: null,
            can_stop: false,
            current_status: { kind: "status", text: "Устанавливаю логгеры…", can_stop: false },
          };
          return jsonResponse(200, { session_id: sid, cursor: 4 });
        }
      }
      return undefined;
    };

    const cleanup = backend.install();
    try {
      const { container } = render(<App initialView={{ kind: "add-server" }} />);

      await user.type(screen.getByLabelText("IP-адрес"), "10.0.1.5");
      await user.type(screen.getByLabelText("Пользователь SSH"), "ops");
      fireEvent.change(screen.getByLabelText("SSH-ключ"), { target: { value: fullSshKey } });
      await user.type(screen.getByLabelText("Описание сервера"), "Сервер 1С с бэкапами в /backup");
      await user.click(screen.getByRole("button", { name: "Проверить доступ" }));

      // Local form summary shows "Скрыт", never the canary key!
      await waitFor(() => {
        expect(screen.getByText("Данные отправленной формы")).toBeInTheDocument();
        expect(screen.getByText("Скрыт")).toBeInTheDocument();
      });
      expect(container.textContent).not.toContain(canaryKey);

      // Reply to NAS question
      const replyBox = await screen.findByLabelText("Ваш ответ");
      await user.type(replyBox, "Да, это NAS.");
      await user.click(screen.getByRole("button", { name: "Отправить ответ" }));

      // Card rev 1 shown with host + unsupported:1c + unsupported:db + exact badges
      await waitFor(() => {
        expect(screen.getByText("Карточка сервера")).toBeInTheDocument();
        expect(screen.getByText("Редакция 1 из 3")).toBeInTheDocument();
      });

      const cardPaper = container.querySelector(".ap-paper") as HTMLElement;
      expect(cardPaper).not.toBeNull();
      expect(within(cardPaper).getByRole("heading", { name: "srv-1c" })).toBeInTheDocument();
      expect(within(cardPaper).getByText("host")).toBeInTheDocument();
      expect(within(cardPaper).getByText("unsupported:1c")).toBeInTheDocument();
      expect(within(cardPaper).getByText("unsupported:db")).toBeInTheDocument();
      expect(within(cardPaper).getAllByText("Обнаружен, не обслуживается")).toHaveLength(2);
      expect(within(cardPaper).getByText(S04_CARD.consent_text)).toBeInTheDocument();

      // Card MUST NOT expose IP, SSH credentials, full_desc, or any tag editor!
      expect(cardPaper.textContent).not.toContain("10.0.1.5");
      expect(cardPaper.textContent).not.toContain(canaryKey);
      expect(within(cardPaper).queryAllByRole("textbox")).toHaveLength(1); // ONLY remark textarea

      // Whitespace-only draft still shows "Подтвердить" and pressing Enter sends `confirm`!
      const remarkBox = within(cardPaper).getByLabelText("Возражение к карточке");
      await user.type(remarkBox, "   ");
      expect(within(cardPaper).getByRole("button", { name: "Подтвердить" })).toBeInTheDocument();

      await user.keyboard("{Enter}");
      await waitFor(() => {
        const confirmReq = backend.requests.find(
          (r) =>
            r.method === "POST" &&
            r.url === `/sessions/${sid}/input` &&
            (r.body as { input?: { kind?: string } })?.input?.kind === "confirm",
        );
        expect(confirmReq).toBeDefined();
        expect((confirmReq!.body as { input: { wait_id: string } }).input.wait_id).toBe(S04_CARD.wait_id);
      });

      // Emit added completion via SSE and verify server list refreshes
      backend.servers = [{ server_id: "srv-s04-1c", server_name: "srv-1c", ip: "10.0.1.5" }];
      backend.registry = {
        active_session_id: null,
        sessions: [{ session_id: sid, mode: "add", title: "Добавление сервера" }],
      };
      const es = MockEventSource.instances[MockEventSource.instances.length - 1]!;
      act(() => {
        es.emit(5, {
          kind: "message",
          message_id: "m-added",
          speaker: "system",
          text: "Сервер «srv-1c» добавлен в список. Логгеры установлены.",
        });
        es.emit(6, { kind: "closed", reason: "added" });
      });

      await waitFor(() => {
        expect(screen.getByText(/Сервер «srv-1c» добавлен/)).toBeInTheDocument();
        expect(backend.requests.filter((r) => r.method === "GET" && r.url === "/servers").length).toBeGreaterThanOrEqual(2);
      });

      // Zero canary SSH key anywhere in DOM!
      expect(container.textContent).not.toContain(canaryKey);
    } finally {
      Object.defineProperty(window, "innerWidth", {
        configurable: true,
        writable: true,
        value: origInnerWidth,
      });
      cleanup();
    }
  });

  it("U-P5-T02: Lost access during inspection and pre-card manifest denial render reason with zero card and zero install", async () => {
    const scenarios: Array<{ sid: string; reason: "inspection_access_lost" | "deny"; text: string }> = [
      {
        sid: "sess-t02-lost",
        reason: "inspection_access_lost",
        text: "Доступ к серверу по SSH потерян во время осмотра. Сервер не добавлен.",
      },
      {
        sid: "sess-t02-manifest",
        reason: "deny",
        text: "Учётная запись не имеет прав для выбранного манифеста профиля web.",
      },
    ];

    for (const sc of scenarios) {
      const backend = createMockBackend({
        registry: {
          active_session_id: null,
          sessions: [{ session_id: sc.sid, mode: "add", title: "Добавление сервера" }],
        },
        snapshots: {
          [sc.sid]: {
            session_id: sc.sid,
            mode: "add",
            cursor: 2,
            pending: null,
            can_stop: false,
            current_status: null,
            events: [
              { seq: 1, data: { kind: "message", message_id: `m-${sc.sid}`, speaker: "system", text: sc.text } },
              { seq: 2, data: { kind: "closed", reason: sc.reason } },
            ],
            closed: { kind: "closed", reason: sc.reason },
          },
        },
      });
      const cleanup = backend.install();
      try {
        const { unmount } = render(
          <App initialView={{ kind: "session", sessionId: sc.sid, isArchiveView: false }} />,
        );
        await waitFor(() => {
          expect(screen.getByText(sc.text)).toBeInTheDocument();
        });
        expect(screen.queryByText("Карточка сервера")).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Подтвердить" })).not.toBeInTheDocument();
        expect(screen.queryByText("Установка")).not.toBeInTheDocument();
        unmount();
      } finally {
        cleanup();
      }
    }
  });

  it("U-P5-T03: S06 three passes — remark cancel (A), remark docker tag (B), and Decline with non-empty draft -> archive keeps remark ONLY in A & B", async () => {
    const user = userEvent.setup();

    // Pass A: remark asking to cancel -> button changes to "Отправить возражение", status "Проверяю замечание…", archive has remark
    // Pass B: remark asking to remove docker tag -> Enter sends remark, archive has remark
    // Pass C: non-empty draft + click "Отказаться" -> sends decline WITHOUT draft text, archive has NO remark!
    const runPass = async (mode: "remark_a" | "remark_b" | "decline_with_draft") => {
      const sid = `sess-s06-${mode}`;
      const backend = createMockBackend({
        registry: {
          active_session_id: sid,
          sessions: [{ session_id: sid, mode: "add", title: "Добавление сервера" }],
        },
        snapshots: {
          [sid]: {
            session_id: sid,
            mode: "add",
            cursor: 1,
            pending: { id: S06_CARD.wait_id, kind: "card" },
            can_stop: true,
            current_status: null,
            events: [{ seq: 1, data: S06_CARD }],
            closed: null,
          },
        },
      });

      backend.routeOverride = (method, url, body) => {
        if (method === "POST" && url === `/sessions/${sid}/input`) {
          const req = body as { input: { kind: string; wait_id?: string; text?: string } };
          if (req.input.kind === "remark") {
            backend.snapshots[sid] = {
              session_id: sid,
              mode: "add",
              cursor: 3,
              pending: null,
              can_stop: true,
              current_status: { kind: "status", text: "Проверяю замечание…", can_stop: true },
              events: [
                { seq: 1, data: S06_CARD },
                { seq: 2, data: { kind: "message", message_id: "m-rem", speaker: "user", text: req.input.text! } },
              ],
              closed: null,
            };
            return jsonResponse(200, { session_id: sid, cursor: 2 });
          }
          if (req.input.kind === "decline") {
            backend.registry = {
              active_session_id: null,
              sessions: [{ session_id: sid, mode: "add", title: "Добавление сервера" }],
            };
            backend.snapshots[sid] = {
              session_id: sid,
              mode: "add",
              cursor: 3,
              pending: null,
              can_stop: false,
              current_status: null,
              events: [
                { seq: 1, data: S06_CARD },
                {
                  seq: 2,
                  data: {
                    kind: "message",
                    message_id: "m-dec",
                    speaker: "system",
                    text: "Добавление отменено. Сервер не добавлен, логгеры не установлены.",
                  },
                },
                { seq: 3, data: { kind: "closed", reason: "deny" } },
              ],
              closed: { kind: "closed", reason: "deny" },
            };
            return jsonResponse(200, { session_id: sid, cursor: 3 });
          }
        }
        return undefined;
      };

      const cleanup = backend.install();
      try {
        const { unmount } = render(
          <App initialView={{ kind: "session", sessionId: sid, isArchiveView: false }} />,
        );

        const textarea = await screen.findByLabelText("Возражение к карточке");
        expect(screen.getByRole("button", { name: "Подтвердить" })).toBeInTheDocument();

        if (mode === "remark_a") {
          const text = "Передумал, не добавляйте сервер.";
          await user.type(textarea, text);
          const submitBtn = screen.getByRole("button", { name: "Отправить возражение" });
          await user.click(submitBtn);

          await waitFor(() => {
            expect(screen.getByText("Проверяю замечание…")).toBeInTheDocument();
            expect(screen.getByText(text)).toBeInTheDocument();
          });

          // Close with deny via SSE
          backend.registry = {
            active_session_id: null,
            sessions: [{ session_id: sid, mode: "add", title: "Добавление сервера" }],
          };
          backend.snapshots[sid] = {
            ...backend.snapshots[sid]!,
            cursor: 5,
            can_stop: false,
            current_status: null,
            events: [
              ...backend.snapshots[sid]!.events,
              {
                seq: 4,
                data: {
                  kind: "message",
                  message_id: "m-deny-a",
                  speaker: "system",
                  text: "Добавление отменено. Сервер не добавлен, логгеры не установлены.",
                },
              },
              { seq: 5, data: { kind: "closed", reason: "deny" } },
            ],
            closed: { kind: "closed", reason: "deny" },
          };
          const es = MockEventSource.instances[MockEventSource.instances.length - 1]!;
          act(() => {
            es.emit(4, backend.snapshots[sid]!.events[2]!.data);
            es.emit(5, { kind: "closed", reason: "deny" });
          });

          // Wait for closure + registry sync moving session into "История чатов", then open archive
          await waitFor(() => {
            expect(screen.queryByText("Текущий чат")).not.toBeInTheDocument();
          });
          await user.click(await screen.findByRole("button", { name: "Добавление сервера" }));
          await waitFor(() => {
            expect(screen.getByText("Архив чата")).toBeInTheDocument();
            expect(screen.getByText("Только просмотр")).toBeInTheDocument();
            expect(screen.getByText(text)).toBeInTheDocument();
          });
        } else if (mode === "remark_b") {
          const text = "Уберите тег docker из карточки.";
          await user.type(textarea, text);
          expect(screen.getByRole("button", { name: "Отправить возражение" })).toBeInTheDocument();
          await user.keyboard("{Enter}");

          await waitFor(() => {
            const req = backend.requests.find((r) => r.method === "POST" && r.url === `/sessions/${sid}/input`);
            expect((req!.body as { input: { kind: string; text: string } }).input).toEqual({
              kind: "remark",
              wait_id: S06_CARD.wait_id,
              text,
            });
          });

          backend.registry = {
            active_session_id: null,
            sessions: [{ session_id: sid, mode: "add", title: "Добавление сервера" }],
          };
          backend.snapshots[sid] = {
            ...backend.snapshots[sid]!,
            cursor: 5,
            can_stop: false,
            current_status: null,
            events: [
              ...backend.snapshots[sid]!.events,
              {
                seq: 4,
                data: {
                  kind: "message",
                  message_id: "m-deny-b",
                  speaker: "system",
                  text: "Изменить теги нельзя. Сервер не добавлен, логгеры не установлены.",
                },
              },
              { seq: 5, data: { kind: "closed", reason: "deny" } },
            ],
            closed: { kind: "closed", reason: "deny" },
          };
          const es = MockEventSource.instances[MockEventSource.instances.length - 1]!;
          act(() => {
            es.emit(4, backend.snapshots[sid]!.events[2]!.data);
            es.emit(5, { kind: "closed", reason: "deny" });
          });

          await waitFor(() => {
            expect(screen.queryByText("Текущий чат")).not.toBeInTheDocument();
          });
          await user.click(await screen.findByRole("button", { name: "Добавление сервера" }));
          await waitFor(() => {
            expect(screen.getByText("Архив чата")).toBeInTheDocument();
            expect(screen.getByText(text)).toBeInTheDocument();
          });
        } else {
          // Decline with non-empty draft in textarea -> draft is NOT sent and NOT in archive!
          const unsentDraft = "Неотправленный черновик возражения";
          await user.type(textarea, unsentDraft);
          await user.click(screen.getByRole("button", { name: "Отказаться" }));

          await waitFor(() => {
            const req = backend.requests.find((r) => r.method === "POST" && r.url === `/sessions/${sid}/input`);
            expect(req).toBeDefined();
            const payload = (req!.body as { input: Record<string, unknown> }).input;
            expect(payload).toEqual({ kind: "decline", wait_id: S06_CARD.wait_id });
            expect("text" in payload).toBe(false);
          });

          await waitFor(() => {
            expect(screen.queryByText("Текущий чат")).not.toBeInTheDocument();
          });
          await user.click(await screen.findByRole("button", { name: "Добавление сервера" }));
          await waitFor(() => {
            expect(screen.getByText("Архив чата")).toBeInTheDocument();
          });
          expect(screen.queryByText(unsentDraft)).not.toBeInTheDocument();
        }
        unmount();
      } finally {
        cleanup();
      }
    };

    await runPass("remark_a");
    await runPass("remark_b");
    await runPass("decline_with_draft");
  });

  it("U-P5-T04: S07 curator question -> rev 1 -> rev 2 -> rev 3 with draft isolation, compact prior revisions, rev-3 warning & SSE reconnect", async () => {
    const user = userEvent.setup();
    const sid = "sess-s07";
    const backend = createMockBackend({
      registry: {
        active_session_id: sid,
        sessions: [{ session_id: sid, mode: "add", title: "Добавление сервера" }],
      },
      snapshots: {
        [sid]: {
          session_id: sid,
          mode: "add",
          cursor: 1,
          pending: { id: "wait-s07-q1", kind: "question" },
          can_stop: true,
          current_status: null,
          events: [
            {
              seq: 1,
              data: {
                kind: "question",
                wait_id: "wait-s07-q1",
                text: "На srv-1c тоже работает бухгалтерия. Чем новый сервер отличается от srv-1c?",
                options: [],
              },
            },
          ],
          closed: null,
        },
      },
    });

    backend.routeOverride = (method, url, body) => {
      if (method === "POST" && url === `/sessions/${sid}/input`) {
        const req = body as { input: { kind: string; wait_id?: string; text?: string } };
        if (req.input.kind === "reply" && req.input.wait_id === "wait-s07-q1") {
          backend.snapshots[sid] = {
            session_id: sid,
            mode: "add",
            cursor: 3,
            pending: { id: S07_CARD_1.wait_id, kind: "card" },
            can_stop: true,
            current_status: null,
            events: [
              ...backend.snapshots[sid]!.events,
              { seq: 2, data: { kind: "message", message_id: "m-q1", speaker: "user", text: req.input.text! } },
              { seq: 3, data: S07_CARD_1 },
            ],
            closed: null,
          };
          return jsonResponse(200, { session_id: sid, cursor: 2 });
        }
        if (req.input.kind === "remark" && req.input.wait_id === S07_CARD_1.wait_id) {
          backend.snapshots[sid] = {
            session_id: sid,
            mode: "add",
            cursor: 5,
            pending: { id: S07_CARD_2.wait_id, kind: "card" },
            can_stop: true,
            current_status: null,
            events: [
              ...backend.snapshots[sid]!.events,
              { seq: 4, data: { kind: "message", message_id: "m-r1", speaker: "user", text: req.input.text! } },
              { seq: 5, data: S07_CARD_2 },
            ],
            closed: null,
          };
          return jsonResponse(200, { session_id: sid, cursor: 4 });
        }
        if (req.input.kind === "remark" && req.input.wait_id === S07_CARD_2.wait_id) {
          backend.snapshots[sid] = {
            session_id: sid,
            mode: "add",
            cursor: 7,
            pending: { id: S07_CARD_3.wait_id, kind: "card" },
            can_stop: true,
            current_status: null,
            events: [
              ...backend.snapshots[sid]!.events,
              { seq: 6, data: { kind: "message", message_id: "m-r2", speaker: "user", text: req.input.text! } },
              { seq: 7, data: S07_CARD_3 },
            ],
            closed: null,
          };
          return jsonResponse(200, { session_id: sid, cursor: 6 });
        }
      }
      return undefined;
    };

    const cleanup = backend.install();
    try {
      const { container } = render(
        <App initialView={{ kind: "session", sessionId: sid, isArchiveView: false }} />,
      );

      // 1. Reply to curator question (wait-s07-q1)
      const qBox = await screen.findByLabelText("Ваш ответ");
      await user.type(qBox, "На новом сервере работают только микросервисы в Docker.");
      await user.click(screen.getByRole("button", { name: "Отправить ответ" }));

      // 2. Card rev 1 shown -> type remark, navigate to Servers & back -> draft preserved for C1!
      await waitFor(() => {
        expect(screen.getByText("Редакция 1 из 3")).toBeInTheDocument();
        expect(screen.getByRole("heading", { name: "account-01" })).toBeInTheDocument();
      });
      await user.type(screen.getByLabelText("Возражение к карточке"), "Назовите сервер acc-01.");
      await user.click(screen.getByRole("button", { name: "Серверы" }));
      await waitFor(() => expect(screen.getByRole("heading", { name: "Серверы" })).toBeInTheDocument());
      await user.click(screen.getByRole("button", { name: "Добавление сервера" }));
      expect((await screen.findByLabelText("Возражение к карточке") as HTMLTextAreaElement).value).toBe(
        "Назовите сервер acc-01.",
      );
      await user.click(screen.getByRole("button", { name: "Отправить возражение" }));

      // 3. Card rev 2 shown -> empty textarea (isolated from C1!), compact rev 1 + quote visible!
      await waitFor(() => {
        expect(screen.getByText("Редакция 2 из 3")).toBeInTheDocument();
        expect(screen.getByRole("heading", { name: "acc-01" })).toBeInTheDocument();
      });
      expect((screen.getByLabelText("Возражение к карточке") as HTMLTextAreaElement).value).toBe("");
      expect(screen.getByText("Редакция 1")).toBeInTheDocument();
      expect(screen.getByText("Назовите сервер acc-01.")).toBeInTheDocument();

      // Send remark 2
      await user.type(
        screen.getByLabelText("Возражение к карточке"),
        "Уточните, что здесь рассчитывают зарплату и экспортируют проводки.",
      );
      await user.click(screen.getByRole("button", { name: "Отправить возражение" }));

      // 4. Card rev 3 shown with BOTH edits, compact history 1 & 2, unchanged tags & exact rev-3 warning!
      await waitFor(() => {
        expect(screen.getByText("Редакция 3 из 3")).toBeInTheDocument();
        expect(screen.getByText(LAST_CARD_WARNING_TEXT)).toBeInTheDocument();
      });
      expect(screen.getByText("Редакция 1")).toBeInTheDocument();
      expect(screen.getByText("Редакция 2")).toBeInTheDocument();
      expect(screen.getByText(S07_CARD_3.short_desc)).toBeInTheDocument();

      // 5. Simulate SSE disconnect & reconnect -> rev 3 wait_id, edits, tags & warning preserved!
      const streamsBefore = MockEventSource.instances.length;
      const activeStream = MockEventSource.instances[streamsBefore - 1]!;
      act(() => {
        activeStream.triggerClosedError();
      });

      await waitFor(() => {
        expect(MockEventSource.instances.length).toBeGreaterThan(streamsBefore);
      });
      expect(screen.getByText("Редакция 3 из 3")).toBeInTheDocument();
      expect(screen.getByText(LAST_CARD_WARNING_TEXT)).toBeInTheDocument();
      expect(screen.getByText(S07_CARD_3.short_desc)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Подтвердить" })).toBeInTheDocument();
      expect(container.querySelectorAll(".ap-exchange")).toHaveLength(2);
    } finally {
      cleanup();
    }
  });

  it("U-P5-T05: Revision 3 valid edit closes with last_card & exact footer; tag edit closes with deny (no 4th card)", async () => {
    const user = userEvent.setup();

    for (const outcome of ["last_card", "deny"] as const) {
      const sid = `sess-rev3-${outcome}`;
      const backend = createMockBackend({
        registry: {
          active_session_id: sid,
          sessions: [{ session_id: sid, mode: "add", title: "Добавление сервера" }],
        },
        snapshots: {
          [sid]: {
            session_id: sid,
            mode: "add",
            cursor: 5,
            pending: { id: S07_CARD_3.wait_id, kind: "card" },
            can_stop: true,
            current_status: null,
            events: [
              { seq: 1, data: S07_CARD_1 },
              { seq: 2, data: { kind: "message", message_id: "m1", speaker: "user", text: "Назовите сервер acc-01." } },
              { seq: 3, data: S07_CARD_2 },
              { seq: 4, data: { kind: "message", message_id: "m2", speaker: "user", text: "Уточните описание." } },
              { seq: 5, data: S07_CARD_3 },
            ],
            closed: null,
          },
        },
      });

      backend.routeOverride = (method, url, body) => {
        if (method === "POST" && url === `/sessions/${sid}/input`) {
          const req = body as { input: { kind: string; text?: string } };
          backend.registry = {
            active_session_id: null,
            sessions: [{ session_id: sid, mode: "add", title: "Добавление сервера" }],
          };
          backend.snapshots[sid] = {
            ...backend.snapshots[sid]!,
            cursor: 8,
            pending: null,
            can_stop: false,
            current_status: null,
            events: [
              ...backend.snapshots[sid]!.events,
              { seq: 6, data: { kind: "message", message_id: "m3", speaker: "user", text: req.input.text! } },
              {
                seq: 7,
                data: {
                  kind: "message",
                  message_id: "m-end",
                  speaker: "system",
                  text:
                    outcome === "last_card"
                      ? "Лимит исчерпан, попробуйте снова"
                      : "Изменить теги нельзя. Сервер не добавлен.",
                },
              },
              { seq: 8, data: { kind: "closed", reason: outcome } },
            ],
            closed: { kind: "closed", reason: outcome },
          };
          return jsonResponse(200, { session_id: sid, cursor: 6 });
        }
        return undefined;
      };

      const cleanup = backend.install();
      try {
        const { unmount } = render(
          <App initialView={{ kind: "session", sessionId: sid, isArchiveView: false }} />,
        );

        const textarea = await screen.findByLabelText("Возражение к карточке");
        await user.type(
          textarea,
          outcome === "last_card" ? "Сократите описание." : "Уберите тег docker.",
        );
        await user.click(screen.getByRole("button", { name: "Отправить возражение" }));

        await waitFor(() => {
          expect(screen.queryByLabelText("Возражение к карточке")).not.toBeInTheDocument();
          expect(screen.queryByText("Редакция 4 из 3")).not.toBeInTheDocument();
        });

        if (outcome === "last_card") {
          expect(screen.getByText("Лимит исчерпан, попробуйте снова")).toBeInTheDocument();
          expect(screen.getByText("Чат закрыт. Сервер не добавлен")).toBeInTheDocument();
        } else {
          expect(screen.getByText("Изменить теги нельзя. Сервер не добавлен.")).toBeInTheDocument();
          expect(screen.getByText("Чат закрыт. Продолжить можно в новом чате.")).toBeInTheDocument();
        }
        unmount();
      } finally {
        cleanup();
      }
    }
  });

  it("U-P5-T08: Protected install blocks double-click, strips controls & Stop, disables both Add Server buttons & replacement, survives SSE drop, refreshes servers on background added without switching page", async () => {
    const user = userEvent.setup();
    const sid = "sess-install";
    const confirmDeferred = createDeferred<Response>();

    const backend = createMockBackend({
      registry: {
        active_session_id: sid,
        sessions: [{ session_id: sid, mode: "add", title: "Добавление сервера" }],
      },
      snapshots: {
        [sid]: {
          session_id: sid,
          mode: "add",
          cursor: 1,
          pending: { id: S04_CARD.wait_id, kind: "card" },
          can_stop: true,
          current_status: null,
          events: [{ seq: 1, data: S04_CARD }],
          closed: null,
        },
      },
    });

    backend.routeOverride = (method, url) => {
      if (method === "POST" && url === `/sessions/${sid}/input`) {
        return confirmDeferred.promise;
      }
      return undefined;
    };

    const cleanup = backend.install();
    try {
      render(<App initialView={{ kind: "session", sessionId: sid, isArchiveView: false }} />);

      const confirmBtn = await screen.findByRole("button", { name: "Подтвердить" });
      // Rapid double-click MUST dispatch ONLY ONE confirm request!
      fireEvent.click(confirmBtn);
      fireEvent.click(confirmBtn);

      const confirmCalls = backend.requests.filter(
        (r) => r.method === "POST" && r.url === `/sessions/${sid}/input`,
      );
      expect(confirmCalls).toHaveLength(1);

      // Resolve confirm -> protected install state
      backend.snapshots[sid] = {
        ...backend.snapshots[sid]!,
        cursor: 2,
        pending: null,
        can_stop: false,
        current_status: { kind: "status", text: "Устанавливаю логгеры…", can_stop: false },
      };
      confirmDeferred.resolve(jsonResponse(200, { session_id: sid, cursor: 2 }));

      // Controls & Stop removed, lock "Установка" & install status visible, sidebar Add Server disabled
      await waitFor(() => {
        expect(screen.getByText("Установка")).toBeInTheDocument();
        expect(screen.getByText("Устанавливаю логгеры…")).toBeInTheDocument();
      });
      expect(screen.queryByRole("button", { name: "Подтвердить" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Отказаться" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Остановить" })).not.toBeInTheDocument();

      const sidebar = screen.getByRole("complementary", { name: "Навигация" });
      expect(within(sidebar).getByRole("button", { name: "Добавить сервер" })).toBeDisabled();

      // New Chat replacement is blocked during protected install (NO "Прервать и отправить")
      await user.click(within(sidebar).getByRole("button", { name: "Новый чат" }));
      await user.type(screen.getByLabelText("Вопрос о серверах"), "Проверь нагрузку");
      await user.click(screen.getByRole("button", { name: "Отправить вопрос" }));
      await waitFor(() => {
        expect(screen.getByText(/Сейчас устанавливаются логгеры/)).toBeInTheDocument();
      });
      expect(screen.queryByRole("button", { name: "Прервать и отправить" })).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Открыть чат" })).toBeInTheDocument();

      // Navigate to Servers -> second "Добавить сервер" button is ALSO disabled!
      await user.click(within(sidebar).getByRole("button", { name: "Серверы" }));
      await waitFor(() => {
        expect(screen.getByRole("heading", { name: "Серверы" })).toBeInTheDocument();
      });
      const mainRegion = screen.getByRole("main");
      expect(within(mainRegion).getByRole("button", { name: "Добавить сервер" })).toBeDisabled();
      expect(screen.getByText("Серверов пока нет")).toBeInTheDocument();

      // Drop SSE while viewing Servers AND complete installation on backend -> reconnect detects `added`,
      // refreshes GET /servers, and keeps user on Servers page without switching!
      backend.servers = [{ server_id: "srv-new-1c", server_name: "srv-1c", ip: "10.0.1.5" }];
      backend.registry = {
        active_session_id: null,
        sessions: [{ session_id: sid, mode: "add", title: "Добавление сервера" }],
      };
      backend.snapshots[sid] = {
        ...backend.snapshots[sid]!,
        cursor: 4,
        pending: null,
        can_stop: false,
        current_status: null,
        events: [
          ...backend.snapshots[sid]!.events,
          {
            seq: 3,
            data: {
              kind: "message",
              message_id: "m-bg-added",
              speaker: "system",
              text: "Сервер «srv-1c» добавлен в список.",
            },
          },
          { seq: 4, data: { kind: "closed", reason: "added" } },
        ],
        closed: { kind: "closed", reason: "added" },
      };

      const es = MockEventSource.instances[MockEventSource.instances.length - 1]!;
      act(() => {
        es.triggerClosedError();
      });

      await waitFor(() => {
        // Still on Servers page AND new server appeared automatically!
        expect(screen.getByRole("heading", { name: "Серверы" })).toBeInTheDocument();
        expect(screen.getByText("srv-1c")).toBeInTheDocument();
        expect(within(mainRegion).getByRole("button", { name: "Добавить сервер" })).not.toBeDisabled();
      });
    } finally {
      cleanup();
    }
  });

  it("U-P5-T12: failed_clean and failed_residual render clear failure status and explicit host-remnants warning", async () => {
    const cases = [
      {
        sid: "sess-fail-clean",
        text: "Установка компонентов мониторинга не выполнена. Изменения отменены, сервер не добавлен.",
      },
      {
        sid: "sess-fail-residual",
        text: "Установка компонентов мониторинга не завершена, сервер не добавлен. Предупреждение: на хосте остались компоненты (/etc/telegraf/telegraf.d/stackhand.conf).",
      },
    ];

    for (const c of cases) {
      const backend = createMockBackend({
        registry: {
          active_session_id: null,
          sessions: [{ session_id: c.sid, mode: "add", title: "Добавление сервера" }],
        },
        snapshots: {
          [c.sid]: {
            session_id: c.sid,
            mode: "add",
            cursor: 3,
            pending: null,
            can_stop: false,
            current_status: null,
            events: [
              { seq: 1, data: S04_CARD },
              { seq: 2, data: { kind: "message", message_id: `m-${c.sid}`, speaker: "system", text: c.text } },
              { seq: 3, data: { kind: "closed", reason: "install_failed" } },
            ],
            closed: { kind: "closed", reason: "install_failed" },
          },
        },
      });
      const cleanup = backend.install();
      try {
        const { container, unmount } = render(
          <App initialView={{ kind: "session", sessionId: c.sid, isArchiveView: false }} />,
        );
        await waitFor(() => {
          expect(screen.getByText(c.text)).toBeInTheDocument();
        });
        expect(container.querySelector(".sr-system.sr-error")).not.toBeNull();
        expect(screen.queryByRole("button", { name: "Подтвердить" })).not.toBeInTheDocument();
        unmount();
      } finally {
        cleanup();
      }
    }
  });

  it("U-P5-T14: Post-restart interrupted add-chat archive renders read-only cards/replies, interrupted notice, and zero form summary, statuses, or editors", async () => {
    const sid = "sess-interrupted-add";
    const backend = createMockBackend({
      registry: {
        active_session_id: null,
        sessions: [{ session_id: sid, mode: "add", title: "Добавление сервера" }],
      },
      snapshots: {
        [sid]: {
          session_id: sid,
          mode: "add",
          cursor: 5,
          pending: null,
          can_stop: false,
          current_status: null,
          events: [
            {
              seq: 1,
              data: {
                kind: "question",
                wait_id: "wait-int-q1",
                text: "Чем новый сервер отличается от srv-1c?",
                options: [],
              },
            },
            {
              seq: 2,
              data: {
                kind: "message",
                message_id: "m-int-u1",
                speaker: "user",
                text: "Только микросервисы в Docker.",
              },
            },
            { seq: 3, data: S07_CARD_1 },
            {
              seq: 4,
              data: {
                kind: "message",
                message_id: "m-int-r1",
                speaker: "user",
                text: "Назовите сервер acc-01.",
              },
            },
            { seq: 5, data: S07_CARD_2 },
          ],
          closed: null,
        },
      },
    });

    const cleanup = backend.install();
    try {
      render(<App initialView={{ kind: "session", sessionId: sid, isArchiveView: true }} />);

      await waitFor(() => {
        expect(screen.getByText("Архив чата")).toBeInTheDocument();
        expect(screen.getByText("Только просмотр")).toBeInTheDocument();
      });

      // Preserved question + reply, compact rev 1 + quote, full read-only rev 2, and interrupted notice!
      expect(screen.getByText("Чем новый сервер отличается от srv-1c?")).toBeInTheDocument();
      expect(screen.getByText("Только микросервисы в Docker.")).toBeInTheDocument();
      expect(screen.getByText("Редакция 1")).toBeInTheDocument();
      expect(screen.getByText("Назовите сервер acc-01.")).toBeInTheDocument();
      expect(screen.getByText("Редакция 2 из 3")).toBeInTheDocument();
      expect(screen.getByRole("heading", { name: "acc-01" })).toBeInTheDocument();
      expect(screen.getByText("Работа чата была прервана до фиксации итога.")).toBeInTheDocument();

      // ZERO form summary block, ZERO transient statuses, ZERO editors or buttons!
      expect(screen.queryByText("Данные отправленной формы")).not.toBeInTheDocument();
      expect(screen.queryByLabelText("Возражение к карточке")).not.toBeInTheDocument();
      expect(screen.queryByLabelText("Ваш ответ")).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Подтвердить" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Отказаться" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Остановить" })).not.toBeInTheDocument();
      expect(screen.queryByText("Чат закрыт. Продолжить можно в новом чате.")).not.toBeInTheDocument();
    } finally {
      cleanup();
    }
  });
});
