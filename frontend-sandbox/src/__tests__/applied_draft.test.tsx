import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../App";
import { buildStandFixture, installSandboxFetchMock } from "./fixtures";

describe("S-P3-T02: Applied vs Draft state, cross-stand divergence, dirty badges, revert & reset", () => {
  it("test_initial_load_restores_applied_state_and_cross_stand_banner", async () => {
    const appliedM = buildStandFixture("M", "public");
    appliedM.servers[0]!.passport.short_desc = "Применённое описание web-01 (сохранено на сервере)";

    installSandboxFetchMock({
      initialState: {
        applied_stand: "M",
        applied_at: "2026-12-10T11:15:00Z", // 14:15 MSK
        applied_state: appliedM,
        active_job: null,
      },
    });

    const user = userEvent.setup();
    render(<App />);

    // F5 / initial load restores applied M with MSK timestamp & custom applied description
    const tileWeb01 = await screen.findByTestId("server-tile-web-01");
    expect(tileWeb01).toHaveTextContent("Применённое описание web-01 (сохранено на сервере)");
    const strip = screen.getByTestId("applied-draft-strip");
    expect(strip).toHaveTextContent("Сейчас на стенде: M (14:15 MSK)");
    expect(strip).toHaveTextContent("без изменений");
    expect(screen.queryByTestId("cross-stand-banner")).not.toBeInTheDocument();

    // Switch draft to Stand K -> cross-stand amber divergence banner appears
    await user.click(screen.getByTestId("stand-tab-K"));
    expect(await screen.findByTestId("server-tile-cafe-05")).toBeInTheDocument();

    const banner = screen.getByTestId("cross-stand-banner");
    expect(banner).toHaveTextContent(
      "Сейчас на серверах применён стенд M, а вы редактируете черновик стенда K",
    );
  });

  it("test_edit_tile_dirty_badge_revert_and_reset_to_defaults", async () => {
    const appliedM = buildStandFixture("M", "public");
    appliedM.servers[0]!.passport.short_desc = "Спец-описание web-01 на стенде M";

    installSandboxFetchMock({
      initialState: {
        applied_stand: "M",
        applied_at: "2026-12-10T11:15:00Z",
        applied_state: appliedM,
        active_job: null,
      },
    });

    const user = userEvent.setup();
    render(<App />);
    await screen.findByTestId("server-tile-web-01");

    // Switch to Stand K, edit cafe-05 -> shows "Изменён" badge
    await user.click(screen.getByTestId("stand-tab-K"));
    await screen.findByTestId("server-tile-cafe-05");
    expect(screen.queryByTestId("modified-badge-cafe-05")).not.toBeInTheDocument();

    await user.click(screen.getByTestId("configure-cafe-05"));
    await user.click(screen.getByTestId("toggle-authorized-in-stackhand"));
    await user.click(screen.getByTestId("drawer-done-btn"));

    expect(screen.getByTestId("modified-badge-cafe-05")).toHaveTextContent("Изменён");

    // «Сбросить к дефолтам стенда» resets K to pristine K defaults (stays on K!)
    await user.click(screen.getByTestId("btn-reset-stand-defaults"));
    await screen.findByTestId("server-tile-cafe-05");
    expect(screen.queryByTestId("modified-badge-cafe-05")).not.toBeInTheDocument();
    expect(screen.getByTestId("cross-stand-banner")).toBeInTheDocument();

    // «Отменить правки» returns draft to applied_state (including returning to stand M!)
    await user.click(screen.getByTestId("btn-revert-draft"));
    const restoredWeb01 = await screen.findByTestId("server-tile-web-01");
    expect(restoredWeb01).toHaveTextContent("Спец-описание web-01 на стенде M");
    expect(screen.queryByTestId("cross-stand-banner")).not.toBeInTheDocument();
    expect(screen.queryByTestId("modified-badge-web-01")).not.toBeInTheDocument();
  });
});
