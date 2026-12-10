import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../App";
import { installSandboxFetchMock } from "./fixtures";

describe("S-P3-T01: Stand switching, two-tier workspace, K-20 cafe_count & no clean-probe", () => {
  it("test_stand_switching_and_two_tier_workspace", async () => {
    installSandboxFetchMock();
    const user = userEvent.setup();
    render(<App />);

    // Default initial stand is M with 4 live VPS tiles and no Tier-2 DB-only section
    expect(await screen.findByTestId("server-tile-web-01")).toBeInTheDocument();
    expect(screen.getByTestId("server-tile-srv-1c")).toBeInTheDocument();
    expect(screen.getByTestId("server-tile-acc-01")).toBeInTheDocument();
    expect(screen.getByTestId("server-tile-gw-01")).toBeInTheDocument();
    expect(screen.queryByTestId("tier2-db-only")).not.toBeInTheDocument();

    // Switch to Stand K -> cafe-05 in Tier 1 on top, 5 DB-only records in Tier 2 below
    await user.click(screen.getByTestId("stand-tab-K"));
    const tier1 = await screen.findByTestId("tier1-live-vps");
    expect(within(tier1).getByTestId("server-tile-cafe-05")).toBeInTheDocument();
    expect(within(tier1).queryByTestId("server-tile-web-01")).not.toBeInTheDocument();

    const tier2 = screen.getByTestId("tier2-db-only");
    expect(within(tier2).getByTestId("db-row-office-01")).toBeInTheDocument();
    expect(within(tier2).getByTestId("db-row-cafe-01")).toBeInTheDocument();
    expect(within(tier2).getByTestId("db-row-cafe-04")).toBeInTheDocument();
    expect(within(tier2).queryByTestId("db-row-cafe-05")).not.toBeInTheDocument();
  });

  it("test_k20_cafe_count_collapsible_list_and_search", async () => {
    installSandboxFetchMock();
    const user = userEvent.setup();
    render(<App />);

    await screen.findByTestId("server-tile-web-01");
    await user.click(screen.getByTestId("stand-tab-K-20"));

    // Tier 1 explicitly shows 0 live VPS message for K-20
    expect(await screen.findByTestId("tier1-empty-k20")).toHaveTextContent(
      /нет живых VPS/i,
    );

    // Default K-20 has 21 DB-only records (office-01 + 20 cafes), collapsed to 6 rows
    const list = screen.getByTestId("db-only-list");
    expect(within(list).getAllByRole("listitem")).toHaveLength(6);
    const expandBtn = screen.getByTestId("db-only-expand-toggle");
    expect(expandBtn).toHaveTextContent("Показать все 21 записей");

    // Expand shows all 21 rows
    await user.click(expandBtn);
    expect(within(screen.getByTestId("db-only-list")).getAllByRole("listitem")).toHaveLength(21);
    expect(screen.getByTestId("db-only-expand-toggle")).toHaveTextContent("Свернуть");

    // Switch cafe_count through 4 / 15 / 16 / 20
    await user.click(screen.getByTestId("cafe-count-4"));
    expect(
      await within(screen.getByTestId("db-only-list")).findAllByRole("listitem"),
    ).toHaveLength(5);
    expect(screen.queryByTestId("db-only-expand-toggle")).not.toBeInTheDocument();

    await user.click(screen.getByTestId("cafe-count-15"));
    await screen.findByTestId("db-row-cafe-05");
    expect(screen.getByTestId("db-only-list").querySelectorAll("li").length).toBe(16);

    await user.click(screen.getByTestId("cafe-count-16"));
    await screen.findByTestId("db-row-cafe-16");
    expect(screen.getByTestId("db-only-list").querySelectorAll("li").length).toBe(17);

    // Search filters by hostname / IP / tag
    const search = screen.getByTestId("db-only-search");
    await user.type(search, "cafe-16");
    expect(screen.getByTestId("db-only-list").querySelectorAll("li")).toHaveLength(1);
    expect(screen.getByTestId("db-row-cafe-16")).toBeInTheDocument();

    // Clicking DB-only row opens drawer with passport editable & live SSH disabled
    await user.click(screen.getByTestId("db-row-cafe-16"));
    expect(screen.getByTestId("server-config-drawer")).toBeInTheDocument();
    await user.click(screen.getByTestId("drawer-tab-live"));
    expect(screen.getByTestId("live-ssh-disabled-notice")).toBeInTheDocument();
  });

  it("test_stand_i_wg_virtual_targets_and_no_clean_probe", async () => {
    installSandboxFetchMock();
    const user = userEvent.setup();
    render(<App />);

    await screen.findByTestId("server-tile-web-01");
    await user.click(screen.getByTestId("stand-tab-I"));
    expect(await screen.findByTestId("server-tile-gw-01")).toBeInTheDocument();
    expect(screen.queryByTestId("server-tile-bad-ssh-closed")).not.toBeInTheDocument();

    // Switch network mode to stand_wg -> bad-ssh virtual targets appear
    await user.click(screen.getByTestId("mode-stand_wg"));
    expect(await screen.findByTestId("server-tile-bad-ssh-closed")).toBeInTheDocument();
    expect(screen.getByTestId("server-tile-bad-ssh-key")).toBeInTheDocument();
    expect(screen.getByTestId("server-tile-bad-ssh-closed")).toHaveTextContent(
      "Виртуальная цель (stand_wg)",
    );

    // clean-probe MUST NEVER appear anywhere in DOM across stands
    expect(document.body.textContent).not.toContain("clean-probe");
  });
});
