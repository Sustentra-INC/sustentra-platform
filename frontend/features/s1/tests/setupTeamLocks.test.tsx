/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

const org = vi.hoisted(() => ({ listMembers: vi.fn(() => Promise.resolve({ org_name: "Acme", items: [] })) }));
vi.mock("../../admin/orgApi", () => ({ listMembers: org.listMembers, bulkInvite: vi.fn() }));

import { SetupScreen } from "../components/SetupScreen";
import type { SetupSaveInfo } from "../components/SetupSaveStatus";
import type { TeamDirectory } from "../components/TeamMemberPicker";
import { engagementConfig } from "../fixtures/engagementConfig";
import { useTeamDirectory } from "../hooks/useTeamDirectory";
import type { EngagementConfig, TeamMember } from "../types";

/** Flag 215: which saved team members are locked, and a renamed account's refused name. */

afterEach(cleanup);

// A typed member of an older engagement whose sign-in is an email (the server answers it as their email too).
const typed: TeamMember = { id: "a", name: "Olive Typed", initials: "OT", login: "meg@acme.test", email: "meg@acme.test" };
const byAddress: TeamMember = { id: "b", name: "new@acme.test", initials: "N", login: "new@acme.test", email: "new@acme.test" };
const fromList: TeamMember = { id: "c", name: "Ivy Invited", initials: "II", login: "ivy@acme.test", email: "ivy@acme.test" };

const directory = (over: Partial<TeamDirectory> = {}): TeamDirectory => ({
  orgName: "Acme",
  canInvite: false,
  invite: vi.fn(),
  members: [
    { id: "1", email: "meg@acme.test", name: "Meg Member", status: "active" },
    { id: "2", email: "ivy@acme.test", name: "Ivy Invited", status: "invited" },
  ],
  ...over,
});

function Setup({ team, list, save }: { team: TeamMember[]; list: TeamDirectory; save?: SetupSaveInfo }) {
  const [engagement, setEngagement] = useState<EngagementConfig>({ ...engagementConfig, engagementTeam: team });
  return <SetupScreen engagement={engagement} onChange={setEngagement} inScopeFields={[]} onInScopeChange={vi.fn()} teamDirectory={list} save={save} />;
}
const names = () => screen.getAllByRole<HTMLInputElement>("textbox", { name: "Name" }).filter((el) => el.className.includes("s1-people__name"));
const locked = (el: HTMLInputElement) => el.readOnly;

describe("a saved team member whose sign-in is their email (invited, or picked before they joined)", () => {
  // The lock reads the row, not the people list: a search, a slow load or a renamed account leave it on.
  it.each([
    ["the whole list", directory()],
    ["a search that left them out", directory({ members: [] })],
    ["a list still loading", directory({ orgName: "", members: [] })],
    ["a renamed account", directory({ members: [{ id: "2", email: "ivy@acme.test", name: "Ivy Married", status: "active" }] })],
  ])("stays locked with %s", (_, list) => {
    render(<Setup team={[byAddress, fromList]} list={list} />);
    expect(names().slice(-2).map(locked)).toEqual([true, true]);
  });

  it("stays locked when the list fails to load, sign-in too, where the row itself says invited", () => {
    render(<Setup team={[typed, byAddress]} list={directory({ members: [], error: "Couldn't load." })} />);
    expect(names().slice(-2).map(locked)).toEqual([false, true]);
    expect(screen.getAllByRole<HTMLInputElement>("textbox", { name: "Login" }).map(locked)).toEqual([false, true]);
  });
});

describe("a name the server refuses", () => {
  it("reads the people list again", () => {
    const reload = vi.fn();
    const save: SetupSaveInfo = { state: "error", savedAt: null, problems: {}, message: null, onSaveNow: vi.fn(), error: { place: "member-name", message: "This name can't be saved." } };
    render(<Setup team={[typed]} list={directory({ reload })} save={save} />);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("which asks the server, not the list already here", async () => {
    const { result } = renderHook(() => useTeamDirectory("org-1", "org_member"));
    await waitFor(() => expect(org.listMembers).toHaveBeenCalledTimes(1));
    result.current!.reload!();
    await waitFor(() => expect(org.listMembers).toHaveBeenCalledTimes(2));
  });
});
