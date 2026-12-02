/* @vitest-environment jsdom */
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { TeamMemberPicker, type TeamDirectory } from "../components/TeamMemberPicker";

afterEach(cleanup);

function directory(over: Partial<TeamDirectory> = {}): TeamDirectory {
  return {
    orgName: "Acme Foods",
    canInvite: true,
    invite: vi.fn().mockResolvedValue(undefined),
    members: [
      { id: "1", email: "meg@acme.test", name: "Meg Member", status: "active" },
      { id: "2", email: "ivy@acme.test", name: "Ivy Invited", status: "invited" },
    ],
    ...over,
  };
}

/** Opens "Add member" (the shared Dropdown) and types in its search. */
function type(value: string) {
  if (!document.querySelector(".s1-dd__search")) fireEvent.click(screen.getByRole("button", { name: "Add a team member" }));
  fireEvent.change(document.querySelector(".s1-dd__search")!, { target: { value } });
}
const option = (name: RegExp | string) => screen.getByRole("option", { name });

describe("Setup team picker", () => {
  it("searches members by name or email, asks the server with q, and fills the row from the directory", () => {
    const onPick = vi.fn();
    const dir = directory({ search: vi.fn() });
    render(<TeamMemberPicker directory={dir} taken={[]} onPick={onPick} />);
    type("meg");
    expect(dir.search).toHaveBeenLastCalledWith("meg");
    expect(screen.queryByRole("option", { name: /Ivy Invited/ })).toBeNull();
    fireEvent.click(option(/Meg Member/));
    expect(onPick).toHaveBeenCalledWith({ name: "Meg Member", login: "meg@acme.test", email: "meg@acme.test", userId: "1" });
  });

  it("gives an invited person no userId (the API takes only an active user's)", () => {
    const onPick = vi.fn();
    render(<TeamMemberPicker directory={directory()} taken={[]} onPick={onPick} />);
    type("ivy");
    fireEvent.click(option(/Ivy Invited/));
    expect(onPick).toHaveBeenCalledWith({ name: "Ivy Invited", login: "ivy@acme.test", email: "ivy@acme.test" });
  });

  it("leaves out people already on the team", () => {
    render(<TeamMemberPicker directory={directory()} taken={["MEG@acme.test"]} onPick={vi.fn()} />);
    type("meg");
    expect(screen.queryByRole("option", { name: /Meg Member/ })).toBeNull();
  });

  it("offers an invite for an unknown address, sends it, then adds them to the team", async () => {
    const dir = directory();
    const onPick = vi.fn();
    render(<TeamMemberPicker directory={dir} taken={[]} onPick={onPick} />);
    type("New.Hire@acme.test");
    fireEvent.click(option("Invite new.hire@acme.test to Acme Foods"));
    await waitFor(() => expect(onPick).toHaveBeenCalledWith({ name: "new.hire@acme.test", login: "new.hire@acme.test", email: "new.hire@acme.test" }));
    expect(dir.invite).toHaveBeenCalledWith("new.hire@acme.test");
  });

  it("does not invite for an existing member's address, nor for half an address", () => {
    render(<TeamMemberPicker directory={directory()} taken={[]} onPick={vi.fn()} />);
    type("meg@acme.test");
    expect(screen.queryByRole("option", { name: /^Invite/ })).toBeNull();
    type("new.hire@");
    expect(screen.queryByRole("option", { name: /^Invite/ })).toBeNull();
  });

  it("tells a non-admin to ask an admin instead of inviting", () => {
    render(<TeamMemberPicker directory={directory({ canInvite: false })} taken={[]} onPick={vi.fn()} />);
    type("new.hire@acme.test");
    expect(screen.queryByRole("option", { name: /^Invite/ })).toBeNull();
    expect(screen.getByText(/Ask an org admin/)).toBeInTheDocument();
  });

  it("shows the reason and adds no one when the invite fails", async () => {
    const onPick = vi.fn();
    const dir = directory({ invite: vi.fn().mockRejectedValue(new Error("No seats left.")) });
    render(<TeamMemberPicker directory={dir} taken={[]} onPick={onPick} />);
    type("new.hire@acme.test");
    fireEvent.click(option(/^Invite/));
    expect(await screen.findByRole("alert")).toHaveTextContent("No seats left.");
    expect(onPick).not.toHaveBeenCalled();
  });
});

describe("who may invite (S-02 follow-up)", () => {
  it("offers Invite only to an org admin: the directory says so by role", async () => {
    const { renderHook } = await import("@testing-library/react");
    const { useTeamDirectory } = await import("../hooks/useTeamDirectory");
    for (const [role, can] of [["org_admin", true], ["org_member", false], ["provider_admin", false], [undefined, false]] as const) {
      const { result, unmount } = renderHook(() => useTeamDirectory("org-1", role));
      expect(result.current?.canInvite).toBe(can);
      unmount();
    }
  });
});
