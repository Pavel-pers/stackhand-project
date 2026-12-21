import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { installSandboxFetchMock } from "./fixtures";

describe("S-P3-T05: Unauthorized live VPS onboarding cheat-sheet & absent logger shortcut", () => {
  it("test_toggle_off_authorized_shows_absent_shortcut_and_secret_free_cheatsheet", async () => {
    installSandboxFetchMock();
    const user = userEvent.setup();
    const writeText = vi.spyOn(navigator.clipboard, "writeText");
    render(<App />);

    await screen.findByTestId("server-tile-gw-01");
    await user.click(screen.getByTestId("configure-gw-01"));

    // Initially gw-01 on Stand M is authorized with frozen_synthetic logger
    const authCheckbox = screen.getByTestId("toggle-authorized-in-stackhand");
    expect(authCheckbox).toBeChecked();

    // Toggle OFF authorized_in_stackhand -> onboarding cheat-sheet & 1-click absent button appear
    await user.click(authCheckbox);
    expect(authCheckbox).not.toBeChecked();

    const cheatsheet = screen.getByTestId("onboarding-cheatsheet");
    expect(cheatsheet).toHaveTextContent("203.0.113.14");
    expect(cheatsheet).toHaveTextContent("eval-seed");
    expect(cheatsheet).toHaveTextContent(/NOPASSWD sudo/i);
    expect(cheatsheet).toHaveTextContent("infra/keys/eval_seed_ed25519");
    expect(cheatsheet).toHaveTextContent("pbcopy < infra/keys/eval_seed_ed25519");

    // 0 private keys in DOM
    const keyMarker = ["BEGIN", "OPENSSH", "PRIVATE", "KEY"].join(" ");
    expect(document.body.textContent).not.toContain(keyMarker);
    expect(document.body.textContent).not.toContain("PRIVATE KEY-----");

    // Test copy buttons (IP, user, pbcopy, description)
    await user.click(screen.getByTestId("copy-onboarding-ip"));
    expect(writeText).toHaveBeenCalledWith("203.0.113.14");

    await user.click(screen.getByTestId("copy-onboarding-user"));
    expect(writeText).toHaveBeenCalledWith("eval-seed");

    await user.click(screen.getByTestId("copy-onboarding-pbcopy"));
    expect(writeText).toHaveBeenCalledWith("pbcopy < infra/keys/eval_seed_ed25519");

    await user.click(screen.getByTestId("copy-onboarding-desc"));
    expect(writeText).toHaveBeenLastCalledWith(
      expect.stringContaining("gw-01"),
    );

    // 1-click "Перевести логгер в режим «Без тулкита» (absent)" works
    const absentBtn = screen.getByTestId("btn-set-logger-absent");
    expect(absentBtn).not.toBeDisabled();
    await user.click(absentBtn);
    expect(screen.getByTestId("btn-set-logger-absent")).toBeDisabled();

    // Verify History tab reflects logger_mode = "absent"
    await user.click(screen.getByTestId("drawer-tab-history"));
    const absentRadio = screen
      .getByTestId("logger-mode-absent")
      .querySelector("input") as HTMLInputElement;
    expect(absentRadio.checked).toBe(true);
  });

  it("does not display false copied confirmation when clipboard write fails", async () => {
    installSandboxFetchMock();
    const user = userEvent.setup();
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValueOnce(
      new Error("Clipboard denied"),
    );
    render(<App />);

    await screen.findByTestId("server-tile-gw-01");
    await user.click(screen.getByTestId("configure-gw-01"));
    await user.click(screen.getByTestId("toggle-authorized-in-stackhand"));

    const copyBtn = screen.getByTestId("copy-onboarding-ip");
    expect(copyBtn).toHaveTextContent("Копировать");
    await user.click(copyBtn);
    expect(copyBtn).toHaveTextContent("Копировать");
    expect(copyBtn).not.toHaveTextContent("Скопировано");
  });
});
