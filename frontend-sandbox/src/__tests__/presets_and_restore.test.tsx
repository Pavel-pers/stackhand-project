import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import type { ApplyJobState } from "../api/types";
import { DbOnlyServerList } from "../components/DbOnlyServerList";
import { LiveServerTile } from "../components/LiveServerTile";
import {
  formatModifiedHostsRu,
  formatRecordsCountRu,
  pluralizeRu,
} from "../utils/sandbox";
import {
  MockEventSource,
  buildStandFixture,
  installSandboxFetchMock,
  jsonResponse,
} from "./fixtures";

const sandboxCss = readFileSync(
  resolve(__dirname, "../styles/sandbox.css"),
  "utf-8",
);

function countRequests(
  fetchMock: ReturnType<typeof vi.fn>,
  method: string,
  pathname: string,
): number {
  return fetchMock.mock.calls.filter(([input, init]) => {
    const urlStr = typeof input === "string" ? input : input.toString();
    const url = new URL(urlStr, "http://127.0.0.1:8090");
    const reqMethod = (init?.method ?? "GET").toUpperCase();
    return reqMethod === method.toUpperCase() && url.pathname === pathname;
  }).length;
}

describe("S-P4: CP-S2 UX fixes (F1..F6), capability-scoped presets & safe Stand I restore", () => {
  beforeEach(() => {
    MockEventSource.reset();
    vi.stubGlobal("EventSource", MockEventSource);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("test_cp_s2_f1_sticky_action_bar_css_and_layout_shell", async () => {
    const actionBarBlock = sandboxCss.match(/\.sb-action-bar\s*\{[^}]*\}/)?.[0] ?? "";
    expect(actionBarBlock).toContain("position: sticky");
    expect(actionBarBlock).toContain("bottom: 0");
    expect(actionBarBlock).not.toContain("position: fixed");

    const mainBlock = sandboxCss.match(/\.sb-main\s*\{[^}]*\}/)?.[0] ?? "";
    expect(mainBlock).toContain("flex: 1");
    expect(mainBlock).not.toContain("104px");

    const shellBlock = sandboxCss.match(/\.sb-app,\s*\.sb-shell\s*\{[^}]*\}/)?.[0] ?? "";
    expect(shellBlock).toContain("min-height: 100vh");
    expect(shellBlock).toContain("flex-direction: column");

    installSandboxFetchMock();
    const { container } = render(<App />);
    await screen.findByTestId("server-tile-web-01");

    const shell = container.querySelector(".sb-shell");
    expect(shell).not.toBeNull();
    expect(shell?.querySelector("main.sb-main")).not.toBeNull();
    expect(screen.getByTestId("sticky-action-bar")).toBeInTheDocument();
  });

  it("test_cp_s2_f2_whole_tile_and_db_row_click_and_keyboard", async () => {
    const user = userEvent.setup();

    // 1. Direct spy check on LiveServerTile: click, Enter, Space, and inner button stopPropagation (single fire)
    const onConfigureTile = vi.fn();
    const standM = buildStandFixture("M", "public");
    const web01 = standM.servers[0]!;
    const { unmount: unmountTile } = render(
      <LiveServerTile
        server={web01}
        modified={false}
        onConfigure={onConfigureTile}
      />,
    );

    const tileEl = screen.getByTestId("server-tile-web-01");
    expect(tileEl).toHaveAttribute("role", "button");
    expect(tileEl).toHaveAttribute("tabindex", "0");

    await user.click(tileEl);
    expect(onConfigureTile).toHaveBeenCalledTimes(1);

    tileEl.focus();
    await user.keyboard("{Enter}");
    expect(onConfigureTile).toHaveBeenCalledTimes(2);

    tileEl.focus();
    await user.keyboard(" ");
    expect(onConfigureTile).toHaveBeenCalledTimes(3);

    // Inner button MUST NOT double-fire the outer tile onClick
    await user.click(screen.getByTestId("configure-web-01"));
    expect(onConfigureTile).toHaveBeenCalledTimes(4);
    unmountTile();

    // 2. Direct spy check on DbOnlyServerList: whole row click, Enter, Space, and inner button stopPropagation
    const onConfigureDb = vi.fn();
    const standK = buildStandFixture("K", "public");
    const dbRows = standK.servers.filter((s) => s.host_kind === "db_only");
    const { unmount: unmountDb } = render(
      <DbOnlyServerList
        standId="K"
        cafeCount={null}
        servers={dbRows}
        modifiedHostNames={new Set()}
        disabledControls={false}
        onChangeCafeCount={() => undefined}
        onConfigure={onConfigureDb}
      />,
    );

    const rowEl = screen.getByTestId("db-row-office-01");
    expect(rowEl).toHaveAttribute("role", "button");
    expect(rowEl).toHaveAttribute("tabindex", "0");

    await user.click(rowEl);
    expect(onConfigureDb).toHaveBeenCalledTimes(1);

    rowEl.focus();
    await user.keyboard("{Enter}");
    expect(onConfigureDb).toHaveBeenCalledTimes(2);

    rowEl.focus();
    await user.keyboard(" ");
    expect(onConfigureDb).toHaveBeenCalledTimes(3);

    await user.click(screen.getByTestId("configure-office-01"));
    expect(onConfigureDb).toHaveBeenCalledTimes(4);
    unmountDb();

    // 3. Integrated in App: clicking tile body & pressing Enter opens ServerConfigDrawer
    installSandboxFetchMock();
    render(<App />);
    const appTile = await screen.findByTestId("server-tile-acc-01");
    await user.click(appTile);
    expect(screen.getByTestId("server-config-drawer")).toHaveTextContent("acc-01");
    await user.click(screen.getByTestId("drawer-close-btn"));
    expect(screen.queryByTestId("server-config-drawer")).not.toBeInTheDocument();

    appTile.focus();
    fireEvent.keyDown(appTile, { key: "Enter" });
    expect(screen.getByTestId("server-config-drawer")).toHaveTextContent("acc-01");
  });

  it("test_cp_s2_f3_job_log_auto_collapses_on_success_and_stays_open_on_running_or_failure", async () => {
    let applyCount = 0;
    installSandboxFetchMock({
      onApply: (state) => {
        applyCount += 1;
        return jsonResponse(
          {
            job_id: `job-f3-${applyCount}`,
            stand_id: state.stand_id,
            connection_mode: state.connection_mode,
            dry_run: true,
            status: "running",
            started_at: "2026-12-10T12:00:00Z",
            finished_at: null,
            applied_vps_count: 0,
            total_vps_count: 4,
            authorized_count: 4,
            unauthorized_count: 0,
            steps: [],
            errors: [],
            summary_message: null,
          } satisfies ApplyJobState,
          202,
        );
      },
    });

    const user = userEvent.setup();
    render(<App />);
    await screen.findByTestId("server-tile-web-01");

    // 1. Start Apply -> while running, step log is expanded automatically
    await user.click(screen.getByTestId("btn-apply-state"));
    const es1 = MockEventSource.instances[0]!;
    act(() => {
      es1.emitStep({
        seq: 1,
        job_id: "job-f3-1",
        step: "step0_quiesce",
        target: null,
        status: "completed",
        message: "Шаг 0 завершён",
        timestamp: "2026-12-10T12:00:01Z",
        progress_pct: 50,
      });
      es1.emitStep({
        seq: 2,
        job_id: "job-f3-1",
        step: "vps:web-01",
        target: "web-01",
        status: "completed",
        message: "web-01 готов",
        timestamp: "2026-12-10T12:00:02Z",
        progress_pct: 100,
      });
    });

    expect(screen.getByTestId("apply-step-log")).toBeInTheDocument();

    // 2. Complete successfully -> step log auto-collapses into a 1-line toggle bar
    act(() => {
      es1.emitComplete({
        job_id: "job-f3-1",
        stand_id: "M",
        connection_mode: "public",
        dry_run: true,
        status: "completed",
        started_at: "2026-12-10T12:00:00Z",
        finished_at: "2026-12-10T12:00:03Z",
        applied_vps_count: 4,
        total_vps_count: 4,
        authorized_count: 4,
        unauthorized_count: 0,
        steps: [],
        errors: [],
        summary_message: "Применено успешно",
      });
    });

    expect(await screen.findByTestId("post-apply-banner")).toBeInTheDocument();
    const toggleBtn = screen.getByTestId("toggle-job-log");
    expect(toggleBtn).toHaveAttribute("aria-expanded", "false");
    expect(toggleBtn).toHaveTextContent("Журнал выполнения · готово 2/2");
    expect(toggleBtn).toHaveTextContent("Показать подробности ▾");
    expect(screen.queryByTestId("apply-step-log")).not.toBeInTheDocument();

    // Clicking toggle expands the log; clicking again collapses it
    await user.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute("aria-expanded", "true");
    expect(toggleBtn).toHaveTextContent("Скрыть подробности ▴");
    expect(screen.getByTestId("apply-step-log")).toBeInTheDocument();

    await user.click(toggleBtn);
    expect(screen.queryByTestId("apply-step-log")).not.toBeInTheDocument();

    // 3. Start second Apply that ends with partial failure -> step log MUST stay expanded
    await user.click(screen.getByTestId("btn-apply-state"));
    const es2 = MockEventSource.instances[1]!;
    act(() => {
      es2.emitStep({
        seq: 1,
        job_id: "job-f3-2",
        step: "vps:gw-01",
        target: "gw-01",
        status: "failed",
        message: "SSH connection failed",
        timestamp: "2026-12-10T12:01:02Z",
        progress_pct: 100,
      });
      es2.emitComplete({
        job_id: "job-f3-2",
        stand_id: "M",
        connection_mode: "public",
        dry_run: true,
        status: "failed",
        started_at: "2026-12-10T12:01:00Z",
        finished_at: "2026-12-10T12:01:03Z",
        applied_vps_count: 3,
        total_vps_count: 4,
        authorized_count: 4,
        unauthorized_count: 0,
        steps: [],
        errors: ["gw-01: SSH connection failed"],
        summary_message: "Частичный сбой",
      });
    });

    expect(await screen.findByTestId("apply-failed-banner")).toBeInTheDocument();
    expect(screen.getByTestId("apply-step-log")).toBeInTheDocument();
    expect(screen.queryByTestId("toggle-job-log")).not.toBeInTheDocument();
  });

  it("test_cp_s2_f4_clean_russian_host_role_labels", async () => {
    installSandboxFetchMock();
    const user = userEvent.setup();
    render(<App />);

    await screen.findByTestId("server-tile-web-01");

    // Stand M tile footers show clean Russian labels (never raw English "Stand M/I...")
    expect(screen.getByTestId("tile-role-web-01")).toHaveTextContent(
      "Веб-сервер Nginx / PHP",
    );
    expect(screen.getByTestId("tile-role-srv-1c")).toHaveTextContent(
      "Сервер 1С + PostgreSQL",
    );
    expect(screen.getByTestId("tile-role-acc-01")).toHaveTextContent(
      "Docker-хост сервисов",
    );
    expect(screen.getByTestId("tile-role-gw-01")).toHaveTextContent(
      "WireGuard-шлюз",
    );
    expect(document.body.textContent).not.toContain("Stand M/I");

    // Drawer subtitle also shows the clean Russian role label
    await user.click(screen.getByTestId("server-tile-web-01"));
    expect(screen.getByTestId("drawer-server-role")).toHaveTextContent(
      "Веб-сервер Nginx / PHP",
    );
    await user.click(screen.getByTestId("drawer-close-btn"));

    // Stand K: cafe-05 + DB-only office-01 / cafe-01 drawer subtitles
    await user.click(screen.getByTestId("stand-tab-K"));
    expect(await screen.findByTestId("tile-role-cafe-05")).toHaveTextContent(
      "Мини-сервер кафе",
    );
    expect(document.body.textContent).not.toContain("Stand K cafe");

    await user.click(screen.getByTestId("db-row-office-01"));
    expect(screen.getByTestId("drawer-server-role")).toHaveTextContent(
      "Офисный сервер (только БД)",
    );
    await user.click(screen.getByTestId("drawer-close-btn"));

    await user.click(screen.getByTestId("db-row-cafe-01"));
    expect(screen.getByTestId("drawer-server-role")).toHaveTextContent(
      "Сервер кафе (только БД)",
    );
  });

  it("test_cp_s2_f5_honest_live_load_badge_states", async () => {
    installSandboxFetchMock();
    const user = userEvent.setup();
    render(<App />);

    await screen.findByTestId("server-tile-web-01");

    // load_worker_enabled === false -> muted "Нагрузка: штатно", NEVER misleading "CPU 8% · RAM 22%"
    const webLoadBadge = screen.getByTestId("load-badge-web-01");
    expect(webLoadBadge).toHaveTextContent("Нагрузка: штатно");
    expect(webLoadBadge.textContent).not.toMatch(/CPU\s+8%/i);

    // Enable live load worker via drawer preset -> highlighted "Воркер: CPU 78% · RAM 35%"
    await user.click(screen.getByTestId("server-tile-web-01"));
    await user.click(
      await screen.findByTestId("server-preset-host_cpu_peak_and_load"),
    );
    await user.click(screen.getByTestId("drawer-done-btn"));

    expect(screen.getByTestId("load-badge-web-01")).toHaveTextContent(
      "Воркер: CPU 78% · RAM 35%",
    );
  });

  it("test_cp_s2_f6_russian_pluralization_and_stable_refresh_button", async () => {
    // 1. Direct unit checks for Russian pluralization rules
    expect(pluralizeRu(1, "запись", "записи", "записей")).toBe("запись");
    expect(formatRecordsCountRu(1)).toBe("1 запись");
    expect(formatRecordsCountRu(4)).toBe("4 записи");
    expect(formatRecordsCountRu(5)).toBe("5 записей");
    expect(formatRecordsCountRu(11)).toBe("11 записей");
    expect(formatRecordsCountRu(21)).toBe("21 запись");
    expect(formatRecordsCountRu(22)).toBe("22 записи");

    expect(formatModifiedHostsRu(1)).toBe("изменён 1 хост");
    expect(formatModifiedHostsRu(2)).toBe("изменены 2 хоста");
    expect(formatModifiedHostsRu(4)).toBe("изменены 4 хоста");
    expect(formatModifiedHostsRu(5)).toBe("изменено 5 хостов");
    expect(formatModifiedHostsRu(11)).toBe("изменено 11 хостов");
    expect(formatModifiedHostsRu(21)).toBe("изменён 21 хост");

    // 2. CSS check for fixed refresh icon button dimensions (no layout shift)
    const iconBtnBlock = sandboxCss.match(/\.sb-icon-btn\s*\{[^}]*\}/)?.[0] ?? "";
    expect(iconBtnBlock).toContain("width: 32px");
    expect(iconBtnBlock).toContain("height: 32px");
    expect(iconBtnBlock).toContain("flex-shrink: 0");

    // 3. UI check: refresh button aria-label, 1 vs 2 modified hosts, K-20 "21 запись"
    installSandboxFetchMock();
    const user = userEvent.setup();
    render(<App />);
    await screen.findByTestId("server-tile-web-01");

    const refreshBtn = screen.getByRole("button", { name: "Обновить статус" });
    expect(refreshBtn).toBeInTheDocument();

    // Edit 1 host -> "изменён 1 хост"
    await user.click(screen.getByTestId("server-tile-web-01"));
    await user.click(await screen.findByTestId("server-preset-web_expiring_tls"));
    await user.click(screen.getByTestId("drawer-done-btn"));
    expect(screen.getByTestId("applied-draft-strip")).toHaveTextContent(
      "изменён 1 хост",
    );

    // Edit 2nd host -> "изменены 2 хоста"
    await user.click(screen.getByTestId("server-tile-gw-01"));
    await user.click(
      await screen.findByTestId("server-preset-host_logger_stale"),
    );
    await user.click(screen.getByTestId("drawer-done-btn"));
    expect(screen.getByTestId("applied-draft-strip")).toHaveTextContent(
      "изменены 2 хоста",
    );

    // Stand K-20 -> "Показать все 21 запись"
    await user.click(screen.getByTestId("stand-tab-K-20"));
    expect(await screen.findByTestId("db-only-expand-toggle")).toHaveTextContent(
      "Показать все 21 запись",
    );
  });

  it("test_s_p4_t03_drawer_capability_scoped_presets_draft_only", async () => {
    const { fetchMock } = installSandboxFetchMock();
    const user = userEvent.setup();
    render(<App />);

    await screen.findByTestId("server-tile-web-01");

    // 1. web-01: has web + host presets; NO docker / 1c presets
    await user.click(screen.getByTestId("server-tile-web-01"));
    const webPresets = await screen.findByTestId("drawer-server-presets");
    expect(
      within(webPresets).getByTestId("server-preset-web_expiring_tls"),
    ).toBeInTheDocument();
    expect(
      within(webPresets).getByTestId("server-preset-web_5xx_spike"),
    ).toBeInTheDocument();
    expect(
      within(webPresets).queryByTestId("server-preset-docker_container_oom"),
    ).not.toBeInTheDocument();
    expect(
      within(webPresets).queryByTestId("server-preset-backup_moved_1c"),
    ).not.toBeInTheDocument();

    // Apply expiring TLS preset -> mutates draft ONLY, marks modified, 0 POST /api/apply
    await user.click(
      within(webPresets).getByTestId("server-preset-web_expiring_tls"),
    );
    expect(
      screen.getByTestId("drawer-preset-applied-note"),
    ).toHaveTextContent(/применён к черновику/i);
    await user.click(screen.getByTestId("drawer-done-btn"));

    expect(screen.getByTestId("modified-badge-web-01")).toHaveTextContent(
      "Изменён",
    );
    expect(screen.getByTestId("server-tile-web-01")).toHaveTextContent("TLS 5д");
    expect(countRequests(fetchMock, "POST", "/api/apply")).toBe(0);

    // 2. srv-1c: has 1c + web + host presets; NO docker preset
    await user.click(screen.getByTestId("server-tile-srv-1c"));
    const oneCPresets = await screen.findByTestId("drawer-server-presets");
    expect(
      within(oneCPresets).getByTestId("server-preset-backup_moved_1c"),
    ).toBeInTheDocument();
    expect(
      within(oneCPresets).queryByTestId("server-preset-docker_container_oom"),
    ).not.toBeInTheDocument();
    await user.click(screen.getByTestId("drawer-close-btn"));

    // 3. acc-01: has docker + host presets; NO web / 1c presets
    await user.click(screen.getByTestId("server-tile-acc-01"));
    const accPresets = await screen.findByTestId("drawer-server-presets");
    expect(
      within(accPresets).getByTestId("server-preset-docker_container_oom"),
    ).toBeInTheDocument();
    expect(
      within(accPresets).queryByTestId("server-preset-web_expiring_tls"),
    ).not.toBeInTheDocument();
    expect(
      within(accPresets).queryByTestId("server-preset-backup_moved_1c"),
    ).not.toBeInTheDocument();
    await user.click(screen.getByTestId("drawer-close-btn"));

    // 4. gw-01: ONLY host + reset presets; ZERO web/docker/1c presets
    await user.click(screen.getByTestId("server-tile-gw-01"));
    const gwPresets = await screen.findByTestId("drawer-server-presets");
    expect(
      within(gwPresets).getByTestId("server-preset-host_cpu_peak_and_load"),
    ).toBeInTheDocument();
    expect(
      within(gwPresets).getByTestId("server-preset-host_log_permission_denied"),
    ).toBeInTheDocument();
    expect(
      within(gwPresets).getByTestId("server-preset-host_logger_stale"),
    ).toBeInTheDocument();
    expect(
      within(gwPresets).getByTestId("server-preset-host_reset_normal"),
    ).toBeInTheDocument();
    expect(
      within(gwPresets).queryByTestId("server-preset-web_expiring_tls"),
    ).not.toBeInTheDocument();
    expect(
      within(gwPresets).queryByTestId("server-preset-web_5xx_spike"),
    ).not.toBeInTheDocument();
    expect(
      within(gwPresets).queryByTestId("server-preset-docker_container_oom"),
    ).not.toBeInTheDocument();
    expect(
      within(gwPresets).queryByTestId("server-preset-backup_moved_1c"),
    ).not.toBeInTheDocument();
    await user.click(screen.getByTestId("drawer-close-btn"));

    // 5. cafe-05 on Stand K: docker OOM preset targets cafe-05's own container (`orders`), NOT `acc-worker`
    await user.click(screen.getByTestId("stand-tab-K"));
    await screen.findByTestId("server-tile-cafe-05");
    await user.click(screen.getByTestId("server-tile-cafe-05"));
    await user.click(
      await screen.findByTestId("server-preset-docker_container_oom"),
    );
    await user.click(screen.getByTestId("drawer-tab-live"));
    expect(screen.getByTestId("docker-container-row-orders")).toBeInTheDocument();
    expect(
      screen.queryByTestId("docker-container-row-acc-worker"),
    ).not.toBeInTheDocument();
    await user.click(screen.getByTestId("drawer-done-btn"));

    expect(screen.getByTestId("server-tile-cafe-05")).toHaveTextContent(
      "Docker: 2/3",
    );
    expect(countRequests(fetchMock, "POST", "/api/apply")).toBe(0);
  });

  it("test_s_p4_t04_stand_demo_presets_update_draft_only", async () => {
    const { fetchMock } = installSandboxFetchMock();
    const user = userEvent.setup();
    render(<App />);

    const strip = await screen.findByTestId("demo-scenarios-strip");
    expect(
      within(strip).getByTestId("stand-preset-demo_morning_tls"),
    ).toBeInTheDocument();
    expect(
      within(strip).getByTestId("stand-preset-demo_mixed_add_gw01"),
    ).toBeInTheDocument();
    expect(
      within(strip).getByTestId("stand-preset-demo_1c_backup_disk"),
    ).toBeInTheDocument();
    expect(
      within(strip).getByTestId("stand-preset-demo_logs_denied_docker_down"),
    ).toBeInTheDocument();

    // Click demo_morning_tls -> draft mutated, web-01 marked modified, toast shown, 0 POST /api/apply
    await user.click(
      within(strip).getByTestId("stand-preset-demo_morning_tls"),
    );
    expect(screen.getByTestId("modified-badge-web-01")).toHaveTextContent(
      "Изменён",
    );
    expect(screen.getByTestId("server-tile-web-01")).toHaveTextContent("TLS 5д");
    expect(screen.getByTestId("server-tile-web-01")).toHaveTextContent(
      "HTTP 503",
    );
    expect(screen.getByTestId("load-badge-web-01")).toHaveTextContent(
      "Воркер: CPU 78% · RAM 35%",
    );
    expect(screen.getByTestId("preset-toast")).toHaveTextContent(
      /применён к черновику/i,
    );
    expect(countRequests(fetchMock, "POST", "/api/apply")).toBe(0);

    // Click demo_mixed_add_gw01 -> gw-01 becomes Неизвестен & absent, 0 POST /api/apply
    await user.click(
      within(strip).getByTestId("stand-preset-demo_mixed_add_gw01"),
    );
    expect(screen.getByTestId("modified-badge-gw-01")).toHaveTextContent(
      "Изменён",
    );
    expect(screen.getByTestId("server-tile-gw-01")).toHaveTextContent(
      "Неизвестен",
    );
    expect(screen.getByTestId("server-tile-gw-01")).toHaveTextContent(
      "Без тулкита",
    );
    expect(countRequests(fetchMock, "POST", "/api/apply")).toBe(0);
  });

  it("test_s_p4_t05_restore_stand_i_dialog_cancel_escape_and_confirm_flow", async () => {
    const standIDefaults = buildStandFixture("I", "public");
    const restoreCalls: Array<{ connection_mode: string }> = [];

    const mock = installSandboxFetchMock({
      initialState: {
        applied_stand: "M",
        applied_at: "2026-12-10T11:00:00Z",
        applied_state: buildStandFixture("M", "public"),
        active_job: null,
      },
      onRestoreStandI: (req) => {
        restoreCalls.push({ connection_mode: req.connection_mode });
        return jsonResponse(
          {
            job_id: "job-restore-i-1",
            stand_id: "I",
            connection_mode: req.connection_mode,
            dry_run: false,
            status: "running",
            started_at: "2026-12-10T12:10:00Z",
            finished_at: null,
            applied_vps_count: 0,
            total_vps_count: 5,
            authorized_count: 0,
            unauthorized_count: 5,
            steps: [],
            errors: [],
            summary_message: null,
          } satisfies ApplyJobState,
          202,
        );
      },
    });

    const user = userEvent.setup();
    render(<App />);
    await screen.findByTestId("server-tile-web-01");
    expect(screen.getByTestId("applied-draft-strip")).toHaveTextContent(
      "Сейчас на стенде: M",
    );

    // 1. Open dialog -> Cancel makes 0 calls to POST /api/restore-stand-i
    await user.click(screen.getByTestId("btn-restore-stand-i"));
    const dialog = screen.getByRole("alertdialog");
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog).toHaveTextContent(/telegraf/i);
    expect(dialog).toHaveTextContent("clean-probe");
    expect(dialog).toHaveTextContent("bastion-svc");
    expect(dialog).toHaveTextContent("wg-stand");

    await user.click(screen.getByTestId("btn-cancel-restore-stand-i"));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(restoreCalls).toHaveLength(0);

    // 2. Open dialog -> Escape makes 0 calls to POST /api/restore-stand-i
    await user.click(screen.getByTestId("btn-restore-stand-i"));
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(restoreCalls).toHaveLength(0);

    // 3. Open dialog -> Confirm calls POST /api/restore-stand-i, streams SSE, syncs state & draft to Stand I
    await user.click(screen.getByTestId("btn-restore-stand-i"));
    await user.click(screen.getByTestId("btn-confirm-restore-stand-i"));

    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(restoreCalls).toEqual([{ connection_mode: "public" }]);

    expect(MockEventSource.instances).toHaveLength(1);
    const es = MockEventSource.instances[0]!;
    expect(es.url).toBe("/api/jobs/job-restore-i-1/events");

    act(() => {
      es.emitStep({
        seq: 1,
        job_id: "job-restore-i-1",
        step: "vps:web-01",
        target: "web-01",
        status: "completed",
        message: "web-01 очищен (telegraf удалён)",
        timestamp: "2026-12-10T12:10:03Z",
        progress_pct: 60,
      });
    });
    expect(screen.getByTestId("apply-host-status-web-01")).toHaveTextContent(
      "web-01: готово",
    );

    mock.setStateSnapshot({
      applied_stand: "I",
      applied_at: "2026-12-10T12:10:08Z", // 15:10 MSK
      applied_state: standIDefaults,
      active_job: null,
    });

    act(() => {
      es.emitComplete({
        job_id: "job-restore-i-1",
        stand_id: "I",
        connection_mode: "public",
        dry_run: false,
        status: "completed",
        started_at: "2026-12-10T12:10:00Z",
        finished_at: "2026-12-10T12:10:08Z",
        applied_vps_count: 5,
        total_vps_count: 5,
        authorized_count: 0,
        unauthorized_count: 5,
        steps: [],
        errors: [],
        summary_message:
          "Стенд возвращён в чистый Stand I (15:10 MSK): 5/5 VPS очищены (telegraf удалён).",
      });
    });

    expect(await screen.findByTestId("post-apply-banner")).toHaveTextContent(
      "Стенд I",
    );
    expect(await screen.findByTestId("applied-draft-strip")).toHaveTextContent(
      "Сейчас на стенде: I (15:10 MSK)",
    );
    expect(screen.getByTestId("applied-draft-strip")).toHaveTextContent(
      "без изменений",
    );
    // Draft synced to clean Stand I: web-01 is unauthorized & logger absent
    expect(screen.getByTestId("server-tile-web-01")).toHaveTextContent(
      "Неизвестен",
    );
    expect(screen.getByTestId("server-tile-web-01")).toHaveTextContent(
      "Без тулкита",
    );
  });
});
