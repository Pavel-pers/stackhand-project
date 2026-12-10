import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../App";
import {
  buildStatusFixture,
  installSandboxFetchMock,
  jsonResponse,
} from "./fixtures";

describe("S-P3-T03: Header /api/status indicators (eval_ready, client_mode, protected_install, offline, Ollama, keys)", () => {
  it("test_header_renders_all_stackhand_states_ollama_and_keys_booleans", async () => {
    const statusSequence = [
      buildStatusFixture(),
      buildStatusFixture({
        stackhand: {
          state: "client_mode",
          url: "http://127.0.0.1:8000",
          env: "client",
          active_session_id: null,
          protected_install: false,
          server_count: 2,
          can_reset: false,
          diagnostic:
            "Stackhand запущен в --env client; сброс недоступен — перезапустите с --env eval.",
        },
        ollama: {
          reachable: false,
          url: "http://127.0.0.1:11434",
          available_models: [],
          running_models: [],
          configured_profiles: [],
          diagnostic: "Ollama недоступна (ConnectError).",
        },
        keys: {
          evalbot_key_present: true,
          eval_seed_key_present: false,
          known_hosts_present: false,
          keys_dir_hint: "infra/keys",
        },
      }),
      buildStatusFixture({
        stackhand: {
          state: "protected_install",
          url: "http://127.0.0.1:8000",
          env: "eval",
          active_session_id: "sess-1",
          protected_install: true,
          server_count: 4,
          can_reset: false,
          diagnostic:
            "В Stackhand идёт защищённая фаза установки тулкита; применение заблокировано (409).",
        },
      }),
      buildStatusFixture({
        stackhand: {
          state: "offline",
          url: "http://127.0.0.1:8000",
          env: null,
          active_session_id: null,
          protected_install: false,
          server_count: null,
          can_reset: false,
          diagnostic: "Stackhand недоступен; доступен SQLite fallback.",
        },
      }),
    ];

    let callIdx = 0;
    installSandboxFetchMock({
      status: () => {
        const next = statusSequence[Math.min(callIdx, statusSequence.length - 1)]!;
        callIdx += 1;
        return jsonResponse(next);
      },
    });

    const user = userEvent.setup();
    render(<App />);

    // 1. eval_ready + Ollama reachable (ps + tags) + Keys OK
    expect(await screen.findByTestId("status-stackhand")).toHaveTextContent(
      "eval готов · 4 серв.",
    );
    expect(screen.getByTestId("status-ollama")).toHaveTextContent(
      "в памяти: qwen3.5:35b-a3b · доступно: 2",
    );
    expect(screen.getByTestId("status-keys")).toHaveTextContent("Ключи: OK");

    const refreshBtn = screen.getByRole("button", {
      name: /Обновить статус окружения/i,
    });

    // 2. client_mode + Ollama unreachable + missing keys (booleans only, 0 secrets)
    await user.click(refreshBtn);
    expect(await screen.findByTestId("status-stackhand")).toHaveTextContent(
      "client — сброс недоступен",
    );
    expect(screen.getByTestId("header-status-warning")).toHaveTextContent(
      "--env client",
    );
    expect(screen.getByTestId("status-ollama")).toHaveTextContent("недоступна");
    expect(screen.getByTestId("status-keys")).toHaveTextContent(
      "Ключи: нет eval-seed, known_hosts",
    );
    expect(document.body.textContent).not.toContain("OPENSSH PRIVATE KEY");

    // 3. protected_install
    await user.click(refreshBtn);
    expect(await screen.findByTestId("status-stackhand")).toHaveTextContent(
      "идёт установка",
    );
    expect(screen.getByTestId("header-status-warning")).toHaveTextContent(
      "Применение временно заблокировано",
    );

    // 4. offline
    await user.click(refreshBtn);
    expect(await screen.findByTestId("status-stackhand")).toHaveTextContent(
      "offline — SQLite fallback",
    );
    expect(screen.queryByTestId("header-status-warning")).not.toBeInTheDocument();
  });
});
