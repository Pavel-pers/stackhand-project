import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../App";
import { installSandboxFetchMock } from "./fixtures";

describe("S-P3-T06: Live & History tabs (passport badges, handles matrix, disabled caps, read-only facts, 6 logger modes)", () => {
  it("test_live_tab_passport_accordions_handles_disabled_caps_and_readonly_facts", async () => {
    installSandboxFetchMock();
    const user = userEvent.setup();
    render(<App />);

    await screen.findByTestId("server-tile-web-01");

    // 1. Open web-01 -> Live tab: host & web in passport (expanded), docker NOT in passport (collapsed)
    await user.click(screen.getByTestId("configure-web-01"));
    await user.click(screen.getByTestId("drawer-tab-live"));

    // Read-only VM facts block from /api/handles-matrix
    const readonlyCard = screen.getByTestId("readonly-host-facts");
    expect(readonlyCard).toHaveTextContent("read_only_host_fact");
    expect(within(readonlyCard).getByTestId("handle-chip-host.now_inventory")).toBeInTheDocument();
    expect(within(readonlyCard).getByTestId("handle-chip-insp.hardware")).toBeInTheDocument();
    expect(readonlyCard).toHaveTextContent("hardware, os");

    // web accordion is expanded by default with "В паспорте" and web handles
    const webTrigger = screen.getByTestId("live-accordion-trigger-web");
    expect(webTrigger).toHaveAttribute("aria-expanded", "true");
    expect(webTrigger).toHaveTextContent("В паспорте");
    expect(screen.getByTestId("handle-chip-web.now_probe")).toBeInTheDocument();
    expect(screen.getByTestId("handle-chip-web.cert_expiry")).toBeInTheDocument();

    // docker accordion on web-01 is collapsed with "Для осмотра / расхождение с паспортом"
    const dockerTriggerWeb01 = screen.getByTestId("live-accordion-trigger-docker");
    expect(dockerTriggerWeb01).toHaveAttribute("aria-expanded", "false");
    expect(dockerTriggerWeb01).toHaveTextContent("Для осмотра / расхождение с паспортом");

    // Expanding docker on web-01 shows disabled Docker Engine reason + enabled /var/lib/docker marker toggle
    await user.click(dockerTriggerWeb01);
    expect(screen.getByTestId("live-docker-disabled-reason")).toHaveTextContent(
      /нет Docker Engine/i,
    );
    expect(screen.getByTestId("toggle-docker-dir-marker")).not.toBeDisabled();
    expect(screen.getByTestId("live-docker-fieldset")).toBeDisabled();

    await user.click(screen.getByTestId("drawer-close-btn"));

    // 2. Open acc-01 -> Live tab: docker is in passport (expanded) with 5 containers; web collapsed & disabled
    await user.click(screen.getByTestId("configure-acc-01"));
    await user.click(screen.getByTestId("drawer-tab-live"));

    const dockerTriggerAcc = screen.getByTestId("live-accordion-trigger-docker");
    expect(dockerTriggerAcc).toHaveAttribute("aria-expanded", "true");
    expect(dockerTriggerAcc).toHaveTextContent("В паспорте");
    expect(screen.getByTestId("handle-chip-docker.now_containers")).toBeInTheDocument();
    expect(screen.getByTestId("docker-container-row-acc-api")).toBeInTheDocument();
    expect(screen.getByTestId("docker-container-row-postgres")).toBeInTheDocument();

    await user.click(screen.getByTestId("drawer-close-btn"));

    // 3. Open gw-01 -> Live tab: docker & web collapsed; expanding docker shows explicit disabled explanation & disabled controls
    await user.click(screen.getByTestId("configure-gw-01"));
    await user.click(screen.getByTestId("drawer-tab-live"));

    const dockerTriggerGw = screen.getByTestId("live-accordion-trigger-docker");
    expect(dockerTriggerGw).toHaveAttribute("aria-expanded", "false");
    expect(dockerTriggerGw).toHaveTextContent("Для осмотра / расхождение с паспортом");
    await user.click(dockerTriggerGw);
    expect(screen.getByTestId("live-docker-disabled-reason")).toHaveTextContent(
      /На gw-01 не установлен Docker Engine/i,
    );
    expect(screen.getByTestId("live-docker-fieldset")).toBeDisabled();
  });

  it("test_history_tab_all_six_logger_modes_handles_and_relative_time_offsets", async () => {
    installSandboxFetchMock();
    const user = userEvent.setup();
    render(<App />);

    await screen.findByTestId("server-tile-web-01");
    await user.click(screen.getByTestId("configure-web-01"));
    await user.click(screen.getByTestId("drawer-tab-history"));

    // All 6 LoggerMode options are rendered
    const allSixModes = [
      "frozen_synthetic",
      "live_telegraf",
      "stale",
      "empty",
      "permission_denied",
      "absent",
    ] as const;
    for (const mode of allSixModes) {
      expect(screen.getByTestId(`logger-mode-${mode}`)).toBeInTheDocument();
    }

    // Selecting stale shows stale_hours input & human relative offset label
    await user.click(screen.getByTestId("logger-mode-stale"));
    expect(screen.getByTestId("stale-hours-box")).toBeInTheDocument();
    expect(screen.getByTestId("stale-hours-relative")).toHaveTextContent(
      "за 6 ч до применения",
    );

    // Selecting permission_denied shows 17 Type-A sources selector
    await user.click(screen.getByTestId("logger-mode-permission_denied"));
    const deniedBox = screen.getByTestId("permission-denied-sources-box");
    expect(deniedBox).toHaveTextContent("web_errors");
    expect(deniedBox).toHaveTextContent("container_events");

    // Host accordion expanded ("В паспорте"), Type-A handle chips present, human relative offsets shown
    expect(screen.getByTestId("handle-chip-host.load_peaks")).toBeInTheDocument();
    expect(screen.getByTestId("handle-chip-host.volumes_usage")).toBeInTheDocument();
    expect(screen.getByTestId("handle-chip-host.backup_files")).toBeInTheDocument();
    expect(screen.getByTestId("toggle-sync-backup-path")).toBeChecked();
    expect(screen.getByTestId("sched-job-rel-import_price")).toHaveTextContent(
      "за 0.5 ч до применения",
    );

    // Web history accordion expanded on web-01 with web Type-A handles
    expect(screen.getByTestId("history-accordion-trigger-web")).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(screen.getByTestId("handle-chip-web.errors")).toBeInTheDocument();
    expect(screen.getByTestId("handle-chip-web.probes")).toBeInTheDocument();

    // Docker history accordion collapsed on web-01 with discrepancy badge
    const dockerHistTrigger = screen.getByTestId("history-accordion-trigger-docker");
    expect(dockerHistTrigger).toHaveAttribute("aria-expanded", "false");
    expect(dockerHistTrigger).toHaveTextContent("Для осмотра / расхождение с паспортом");
  });
});
