/* @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { ApiError } from "../../../lib/api";
import { addRequestPeople, followUpRequest, requestActionMessage } from "../api/requests";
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
  const all = {
    followUp: vi.fn(async () => ({ notified: 1 })),
    addPeople: vi.fn(async () => ({ contacts_added: 1, contacts_emailed: 1 })),
    refresh: vi.fn(async () => ({ ...ask, ...over })),
    ...actions,
  };
  render(<RequestPeopleBar ask={{ ...ask, ...over }} engagement={engagement} actions={all} />);
  return all;
}

describe("the routes", () => {
  it("posts the confirmed contacts with a follow-up, and posts the people to add", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(new Response("{}")));
    await followUpRequest("E", "A", ["c1"]);
    await addRequestPeople("E", "A", { client_contacts: ["c2"] });
    const [post, add] = fetchMock.mock.calls as [string, RequestInit][];
    expect(post[0]).toContain("/engagements/E/requests/A/follow-up");
    expect([post[1].method, JSON.parse(post[1].body as string)]).toEqual(["POST", { client_contacts: ["c1"] }]);
    expect(add[0]).toContain("/engagements/E/requests/A/people");
    expect([add[1].method, JSON.parse(add[1].body as string)]).toEqual(["POST", { client_contacts: ["c2"] }]);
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
    const dialog = await screen.findByRole("dialog", { name: "Send a follow-up?" });
    expect(dialog).toHaveTextContent("Only contacts with portal access are emailed.");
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

  it("sends nothing when cancelled", async () => {
    const actions = show();
    fireEvent.click(screen.getByRole("button", { name: "Follow up" }));
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(actions.followUp).not.toHaveBeenCalled();
  });

  it("says when nobody could be emailed", async () => {
    show({}, { followUp: vi.fn(async () => ({ notified: 0 })) });
    fireEvent.click(screen.getByRole("button", { name: "Follow up" }));
    fireEvent.click(await screen.findByRole("button", { name: "Send follow-up" }));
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
  const open = async () => {
    fireEvent.click(screen.getByRole("button", { name: "Add people" }));
    return screen.findByRole("dialog", { name: "Add people" });
  };

  it("confirms by name before adding a client contact to a sent request, sending only who is added", async () => {
    const actions = show();
    const dialog = await open();
    expect(actions.refresh).toHaveBeenCalledWith(ask.id);
    expect(within(dialog).getByRole("checkbox", { name: /Dana Whitfield/ })).toBeDisabled();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /Lee Park/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    const confirm = screen.getByRole("dialog", { name: "Add to this request?" });
    expect(confirm).toHaveTextContent("This adds Lee Park (lee@client.test) to this request and emails them. Only contacts with portal access are emailed.");
    expect(actions.addPeople).not.toHaveBeenCalled();
    fireEvent.click(within(confirm).getByRole("button", { name: "Add and email" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(actions.addPeople).toHaveBeenCalledTimes(1);
    expect(actions.addPeople).toHaveBeenCalledWith(ask.id, { client_contacts: ["c2"], confirmed_contacts: ["c2"] });
  });

  it("says the team member is emailed before adding one", async () => {
    const actions = show({}, { addPeople: vi.fn(async () => ({ contacts_added: 0, contacts_emailed: 0 })) });
    const dialog = await open();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "M. Osei" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    const confirm = screen.getByRole("dialog", { name: "Add to this request?" });
    expect(confirm).toHaveTextContent("This emails the team members you add, except yourself: M. Osei.");
    expect(actions.addPeople).not.toHaveBeenCalled();
    fireEvent.click(within(confirm).getByRole("button", { name: "Add and email" }));
    await waitFor(() => expect(actions.addPeople).toHaveBeenCalledWith(ask.id, { assignees: ["u1"] }));
  });

  it("says afterwards when the contact added could not be emailed", async () => {
    show({}, { addPeople: vi.fn(async () => ({ contacts_added: 1, contacts_emailed: 0 })) });
    const dialog = await open();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /Lee Park/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    fireEvent.click(screen.getByRole("button", { name: "Add and email" }));
    expect(await screen.findByRole("status")).toHaveTextContent("No client contact was emailed");
  });

  it("is not offered on a closed request", () => {
    show({ state: "resolved" });
    expect(screen.queryByRole("button")).toBeNull();
  });
});
