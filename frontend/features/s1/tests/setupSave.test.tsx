/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { setupSavePayload } from "../api/engagements";
import { SetupScreen } from "../components/SetupScreen";
import type { SetupSaveInfo } from "../components/SetupSaveStatus";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EngagementConfig } from "../types";

/** Engagement setup is one page since W-03 (no tabs): every section renders at once. */
function renderSetup(ui: Parameters<typeof render>[0]) {
  return render(ui);
}


function Harness({
  onChange = vi.fn(),
  save,
  team,
}: {
  onChange?: (next: EngagementConfig) => void;
  save?: SetupSaveInfo;
  team?: EngagementConfig["engagementTeam"];
}) {
  const [engagement, setEngagement] = useState<EngagementConfig>({
    ...engagementConfig,
    ...(team ? { engagementTeam: team } : {}),
  });
  return (
    <SetupScreen
      engagement={engagement}
      onChange={(next) => {
        setEngagement(next);
        onChange(next);
      }}
      inScopeFields={[]}
      onInScopeChange={vi.fn()}
      save={save}
    />
  );
}

const last = (onChange: ReturnType<typeof vi.fn>) => onChange.mock.calls.at(-1)?.[0] as EngagementConfig;


describe("Setup save: sections save independently", () => {
  it("holds back only a reporting period that ends before it starts", () => {
    const config: EngagementConfig = { ...engagementConfig, reportingPeriod: { start: "2025-12-31", end: "2025-01-01" }, clientName: "New name" };
    const server: EngagementConfig = { ...engagementConfig, reportingPeriod: { start: "2025-01-01", end: "2025-12-31" } };
    const { payload, problems } = setupSavePayload(config, server);
    expect(payload.clientName).toBe("New name");
    expect(payload.reportingPeriod).toEqual(server.reportingPeriod);
    expect(problems.company).toMatch(/ends before it starts/);
    expect(setupSavePayload(server, server).problems).toEqual({});
  });
});

describe("Setup: inputs keep focus while typing", () => {
  it("shows each team member's login, lets a typed member's login be corrected, and leaves a picked member's alone", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    renderSetup(
      <Harness
        onChange={onChange}
        team={[
          { name: "New member", login: "login1" },
          { name: "Claire Quinn", login: "claire@acme.com", email: "claire@acme.com", userId: "u-1" },
        ]}
      />
    );
    const [typed, picked] = screen.getAllByLabelText("Login") as HTMLInputElement[];
    expect(typed).toHaveValue("login1");
    expect(picked).toHaveValue("claire@acme.com");
    expect(picked).toHaveAttribute("readonly");

    await user.clear(typed);
    await user.type(typed, "ada@acme.com");
    expect(screen.getAllByLabelText("Login")[0]).toBe(typed); // the same element, never re-created
    expect(last(onChange).engagementTeam?.[0]).toMatchObject({ name: "New member", login: "ada@acme.com" });
    expect(last(onChange).engagementTeam?.[1].login).toBe("claire@acme.com");
  });

  // W-03: a team row is Name, Initial and Title, and its Login again (haul 1, 2.8); the row keeps its element while typed in.
  it("the engagement team's title keeps focus across several keystrokes", async () => {
    const user = userEvent.setup();
    renderSetup(<Harness team={[{ name: "Ada", login: "ada@x.org" }, { name: "Bo", login: "bo@x.org" }]} />);
    const title = screen.getAllByLabelText("Title")[0];
    await user.click(title);
    await user.type(title, "abc");
    expect(screen.getAllByLabelText("Title")[0]).toBe(title); // the same element, never re-created
    expect(title).toHaveFocus();
    expect(title).toHaveValue("abc");
  });

  it("the team's name keeps focus too", async () => {
    const user = userEvent.setup();
    renderSetup(<Harness team={[{ name: "Ada", login: "ada@x.org" }]} />);
    for (const input of [
      within(screen.getByText("Engagement team").closest(".s1-setup-card") as HTMLElement).getByLabelText("Name"),
    ]) {
      await user.click(input);
      await user.type(input, "xyz");
      expect(input).toHaveFocus();
      expect(input.isConnected).toBe(true); // the element typed into is still the one on the page
    }
  });

  it("a removed member does not hand its row to the next", () => {
    renderSetup(<Harness team={[{ name: "Ada", login: "ada@x.org" }, { name: "Bo", login: "bo@x.org" }]} />);
    fireEvent.click(screen.getByRole("button", { name: "Remove Ada" }));
    const team = screen.getByText("Engagement team").closest(".s1-setup-card") as HTMLElement;
    expect(within(team).getAllByLabelText("Name")).toHaveLength(1);
    expect(within(team).getByLabelText("Name")).toHaveValue("Bo");
  });
});

describe("Setup save: the save state", () => {
  const info = (over: Partial<SetupSaveInfo> = {}): SetupSaveInfo => ({ state: "idle", savedAt: null, problems: {}, message: null, onSaveNow: vi.fn(), ...over });

  it("says nothing before a change, and nothing at all outside backend mode", () => {
    const { unmount } = renderSetup(<Harness save={info()} />);
    expect(screen.queryByText(/Saving…|Saved ·|Not saved/)).toBeNull();
    expect(screen.getByRole("button", { name: "Save changes" })).toBeInTheDocument();
    unmount();
    renderSetup(<Harness />);
    expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
  });

  it("shows Saving… at the top and on every section", () => {
    renderSetup(<Harness save={info({ state: "saving" })} />);
    // One page since W-03: top, details, contacts, team.
    expect(screen.getAllByText("Saving…")).toHaveLength(4);
    expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
  });

  it("shows Saved with the time", () => {
    renderSetup(<Harness save={info({ state: "saved", savedAt: new Date(2026, 10, 20, 14, 41) })} />);
    expect(screen.getByRole("status", { name: "Setup save state" })).toHaveTextContent("Saved · 2:41 PM"); // one, named
    expect(screen.getAllByText("Saved · 2:41 PM")).toHaveLength(4); // top, details, contacts, team
  });

  it("shows the reason on the section that failed, with Retry, while the others say Saved", () => {
    const onSaveNow = vi.fn();
    renderSetup(
      <Harness
        save={info({ state: "saved", savedAt: new Date(2026, 10, 20, 9, 5), problems: { company: "The reporting period ends before it starts." }, onSaveNow })}
      />
    );
    expect(screen.getAllByText("Saved · 9:05 AM")).toHaveLength(2); // contacts, team
    expect(screen.getAllByText(/Not saved: The reporting period ends before it starts\./)).toHaveLength(2); // top + details
    fireEvent.click(screen.getAllByRole("button", { name: "Retry" })[0]);
    expect(onSaveNow).toHaveBeenCalledTimes(1);
  });

  it("Save changes calls the save at once", () => {
    const onSaveNow = vi.fn();
    renderSetup(<Harness save={info({ onSaveNow })} />);
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(onSaveNow).toHaveBeenCalledTimes(1);
  });
});
