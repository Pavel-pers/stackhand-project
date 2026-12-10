import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "../App";
import { installSandboxFetchMock } from "./fixtures";

describe("S-P3-T04: Passport drawer U01 tag sync, host protection & inline word counters", () => {
  it("test_tag_auto_sync_and_protected_host_tag", async () => {
    installSandboxFetchMock();
    const user = userEvent.setup();
    render(<App />);

    await screen.findByTestId("server-tile-web-01");
    await user.click(screen.getByTestId("configure-web-01"));

    // host tag MUST be protected from deletion
    const hostRemoveBtn = screen.getByTestId("remove-tag-host");
    expect(hostRemoveBtn).toBeDisabled();
    expect(screen.getByTestId("tag-desc-card-host")).toBeInTheDocument();

    // Add docker tag -> automatically populates tags_short_desc['docker'] & tags_full_desc['docker']
    await user.click(screen.getByTestId("quick-add-tag-docker"));
    expect(screen.getByTestId("passport-tag-chip-docker")).toBeInTheDocument();
    const dockerShortInput = screen.getByTestId(
      "input-tag-short-docker",
    ) as HTMLInputElement;
    const dockerFullInput = screen.getByTestId(
      "input-tag-full-docker",
    ) as HTMLTextAreaElement;
    expect(dockerShortInput.value.trim().length).toBeGreaterThan(0);
    expect(dockerFullInput.value.trim().length).toBeGreaterThan(0);
    expect(screen.queryByTestId("error-tag-short-docker")).not.toBeInTheDocument();
    expect(screen.queryByTestId("error-tag-full-docker")).not.toBeInTheDocument();

    // Remove docker tag -> removes both description cards cleanly
    await user.click(screen.getByTestId("remove-tag-docker"));
    expect(screen.queryByTestId("passport-tag-chip-docker")).not.toBeInTheDocument();
    expect(screen.queryByTestId("tag-desc-card-docker")).not.toBeInTheDocument();
  });

  it("test_u01_inline_word_limits_without_false_cap_on_full_desc", async () => {
    installSandboxFetchMock();
    const user = userEvent.setup();
    render(<App />);

    await screen.findByTestId("server-tile-web-01");
    await user.click(screen.getByTestId("configure-web-01"));

    // 1. server_name >= 5 words -> inline error
    const serverNameInput = screen.getByLabelText(/Имя сервера/i);
    fireEvent.change(serverNameInput, {
      target: { value: "один два три четыре пять" },
    });
    expect(screen.getByTestId("counter-server-name")).toHaveTextContent("5 / 4 слов");
    expect(screen.getByTestId("error-server-name")).toBeInTheDocument();

    // 2. short_desc >= 50 words -> inline error
    const fiftyWords = Array.from({ length: 50 }, (_, i) => `слово${i + 1}`).join(" ");
    const shortDescInput = screen.getByLabelText(/Краткое описание \(short_desc\)/i);
    fireEvent.change(shortDescInput, { target: { value: fiftyWords } });
    expect(screen.getByTestId("counter-short-desc")).toHaveTextContent("50 / 49 слов");
    expect(screen.getByTestId("error-short-desc")).toBeInTheDocument();

    // 3. tags_short_desc['host'] > 30 words -> inline error
    const thirtyOneWords = Array.from({ length: 31 }, (_, i) => `тег${i + 1}`).join(" ");
    const hostTagShort = screen.getByTestId("input-tag-short-host");
    fireEvent.change(hostTagShort, { target: { value: thirtyOneWords } });
    expect(screen.getByTestId("counter-tag-short-host")).toHaveTextContent("31 / 30 слов");
    expect(screen.getByTestId("error-tag-short-host")).toBeInTheDocument();

    // 4. full_desc & tags_full_desc with 65 words MUST NOT trigger any false word limit!
    const sixtyFiveWords = Array.from({ length: 65 }, (_, i) => `подробно${i + 1}`).join(" ");
    const fullDescInput = screen.getByLabelText(/Полное описание \(full_desc\)/i);
    fireEvent.change(fullDescInput, { target: { value: sixtyFiveWords } });
    expect(screen.getByTestId("counter-full-desc")).toHaveTextContent("65 слов · без лимита");
    expect(screen.queryByTestId("error-full-desc")).not.toBeInTheDocument();

    const hostTagFull = screen.getByTestId("input-tag-full-host");
    fireEvent.change(hostTagFull, { target: { value: sixtyFiveWords } });
    expect(screen.getByTestId("counter-tag-full-host")).toHaveTextContent("65 слов · без лимита");
    expect(screen.queryByTestId("error-tag-full-host")).not.toBeInTheDocument();
  });
});
