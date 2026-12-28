/* @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { ApiError } from "../../../lib/api";
import { followUpRequest, requestActionMessage, setRequestPeople } from "../api/requests";
import { RequestPeopleBar, type RequestPeopleActions } from "../components/RequestPeople";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import type { Ask } from "../types/requests";

afterEach(cleanup);
const fetchMock = vi.fn();
beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

const engagement = {
  ...engagementConfig,
  clientContacts: [
    { id: "c1", name: "Dana Whitfield", email: "dana@client.test", company: "Client" },
    { id: "c2", name: "Lee Park", email: "lee@client.test", company: "Client" },
  ],
  engagementTeam: [{ name: "M. Osei", login: "mosei", userId: "u1" }],
};
const ask: Ask = { ...seedAsks[0], state: "requested", client_contacts: ["c1"], assignees: [] };

function show(over: Partial<Ask> = {}, actions: Partial<RequestPeopleActions> = {}) {
  const all = { followUp: vi.fn(async () => ({ notified: 1 })), setPeople: vi.fn(async () => undefined), ...actions };
  render(<RequestPeopleBar ask={{ ...ask, ...over }} engagement={engagement} actions={all} />);
  return all;
}

describe("the routes", () => {
  it("posts a follow-up with no body and patches the people", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(new Response("{}")));
    await followUpRequest("E", "A");
    await setRequestPeople("E", "A", { client_contacts: ["c1"] });
    const [post, patch] = fetchMock.mock.calls as [string, RequestInit][];
    expect(post[0]).toContain("/engagements/E/requests/A/follow-up");
    expect([post[1].method, post[1].body]).toEqual(["POST", undefined]);
    expect(patch[0]).toContain("/engagements/E/requests/A/people");
    expect([patch[1].method, JSON.parse(patch[1].body as string)]).toEqual(["PATCH", { client_contacts: ["c1"] }]);
  });

  it("says why a follow-up was refused", () => {
    const refused = new ApiError(429, "follow_up_too_soon", { detail: "follow_up_too_soon" }, 1200);
    expect(requestActionMessage(refused, "follow_up")).toBe("A follow-up was already sent on this request in the last hour. Try again in 20 minutes.");
  });
});

describe("follow up", () => {
  it("sends nothing until the confirmation that names the recipients is accepted, then once", async () => {
    let done!: (value: { notified: number }) => void;
    const actions = show({}, { followUp: vi.fn(() => new Promise<{ notified: number }>((r) => (done = r))) });
    expect(actions.followUp).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Follow up" }));
    const dialog = screen.getByRole("dialog", { name: "Send a follow-up?" });
    expect(dialog).toHaveTextContent("Dana Whitfield (dana@client.test)");
    expect(dialog).not.toHaveTextContent("Lee Park");
    expect(actions.followUp).not.toHaveBeenCalled();
    const send = within(dialog).getByRole("button", { name: "Send follow-up" });
    fireEvent.click(send);
    fireEvent.click(send);
    expect(screen.getByRole("button", { name: "Follow up" })).toBeDisabled();
    expect(actions.followUp).toHaveBeenCalledTimes(1);
    done({ notified: 1 });
    expect(await screen.findByRole("status")).toHaveTextContent("Follow-up sent to Dana Whitfield (dana@client.test).");
  });

  it("sends nothing when cancelled", () => {
    const actions = show();
    fireEvent.click(screen.getByRole("button", { name: "Follow up" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(actions.followUp).not.toHaveBeenCalled();
  });

  it("says when nobody could be emailed", async () => {
    show({}, { followUp: vi.fn(async () => ({ notified: 0 })) });
    fireEvent.click(screen.getByRole("button", { name: "Follow up" }));
    fireEvent.click(screen.getByRole("button", { name: "Send follow-up" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Nobody was emailed");
  });

  it("is not offered before the request is sent, or with no client contact on it", () => {
    show({ state: "not_yet_sent" });
    expect(screen.queryByRole("button", { name: "Follow up" })).toBeNull();
    cleanup();
    show({ client_contacts: [] });
    expect(screen.queryByRole("button", { name: "Follow up" })).toBeNull();
  });
});

describe("add people", () => {
  const open = () => {
    fireEvent.click(screen.getByRole("button", { name: "Add people" }));
    return screen.getByRole("dialog", { name: "Add people" });
  };

  it("confirms by name before adding a client contact to a sent request, keeping those already on it", async () => {
    const actions = show();
    const dialog = open();
    expect(within(dialog).getByRole("checkbox", { name: /Dana Whitfield/ })).toBeDisabled();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /Lee Park/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    const confirm = screen.getByRole("dialog", { name: "Add to this request?" });
    expect(confirm).toHaveTextContent("This emails Lee Park (lee@client.test) about this request.");
    expect(actions.setPeople).not.toHaveBeenCalled();
    fireEvent.click(within(confirm).getByRole("button", { name: "Add and email" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(actions.setPeople).toHaveBeenCalledTimes(1);
    expect(actions.setPeople).toHaveBeenCalledWith(ask.id, { client_contacts: ["c1", "c2"] });
  });

  it("adds a team member without asking about client email, and leaves the contacts untouched", async () => {
    const actions = show();
    const dialog = open();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "M. Osei" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(actions.setPeople).toHaveBeenCalledWith(ask.id, { assignees: ["u1"] }));
  });

  it("is not offered on a closed request", () => {
    show({ state: "resolved" });
    expect(screen.queryByRole("button")).toBeNull();
  });
});
