/* @vitest-environment jsdom */
/** The new Requests page inside the app: what it must not lose when the person is elsewhere, or leaving. */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const flags = vi.hoisted(() => ({ newRequests: true }));
vi.mock("../../constants/features", async (actual) => ({
  ...(await actual<typeof import("../../constants/features")>()),
  get SHOW_NEW_REQUESTS() {
    return flags.newRequests;
  },
}));

import { S1WorkpaperApp } from "../../pages/S1WorkpaperApp";
import { viewToSearch } from "../../utils/viewHistory";

const USER = { email: "m.osei@example.com", firstName: "Mary", role: "org_member" as const, orgSlug: "acme" };
const ENGAGEMENT = {
  id: "ENG-1", org_id: "ORG-1", name: "FY2025 inventory", client_name: "Acme Foods", reporting_period_start: "2025-01-01",
  reporting_period_end: "2025-12-31", status: "active", settings: {}, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
};
const LINE = {
  id: "a", state: "sent", status: "sent", source: { suggested: true, addedBy: null }, document: "Gas bills", category: "Natural gas",
  facility: "Alder Mill", period: "Jan to Dec 2025", to: { id: "c1", name: "Marta Ibarra", initials: "MI" }, due: "2031-01-15",
  message: "Please send.", draftMessage: "", sentAt: "2031-01-08T12:00:00+00:00", emailResult: null, completed: null, requestId: null,
  version: 1, received: [], coversPeriod: false, missing: "Jan to Dec 2025", missingByFacility: [], noDates: false,
};
const ITEM = {
  id: "A", number: 1, title: "Title A", text: "Text A", type: "missing_document", category: { key: "k", label: "Natural Gas" },
  facility: null, period: null, from: "requests", source: {}, state: "requested", status: "sent", tab: "awaiting", reminderDays: 3,
  followUpOn: null, followUpDue: false, sentAt: "2031-01-09T09:49:00.000Z", lastActivityAt: "2031-01-09T09:49:00.000Z",
  lastReplyKind: null, hasNewClientFile: false, conclusion: null, resolution: null, withdrawReason: null,
};

const server = { ended: false, hold: null as null | Promise<void> };
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const path = String(input).replace(/^\/api\/v1/, "").split("?")[0];
  if (server.ended) return json(401, { detail: "Not authenticated" });
  if (path === "/auth/me") return json(200, { email: USER.email, role: USER.role });
  if (path === "/engagements") return json(200, { items: [ENGAGEMENT] });
  if (path === "/engagements/ENG-1") return json(200, ENGAGEMENT);
  if (path === "/engagements/ENG-1/inquiry" || path === "/engagements/ENG-1/inquiry/sync")
    return json(200, { notDone: 1, build: { documents: 0, contacts: 0, lines: [] }, track: { groups: [{ sentOn: "2031-01-08", lines: [LINE] }], toCome: 1, inRequests: 0, toCheck: 0 } });
  if (path === "/engagements/ENG-1/inquiry/lines/a" && init?.method === "PATCH") {
    await server.hold;
    return json(500, { detail: "boom" });
  }
  if (path === "/engagements/ENG-1/requests/list") return json(200, { items: [ITEM], counts: { review: 0, awaiting: 1, closed: 0 } });
  if (path === "/engagements/ENG-1/requests/A/thread") return json(200, { ask: { raisedBy: "Dana" }, replies: [] });
  if (path === "/engagements/ENG-1/documents") return json(200, { items: [] });
  if (path.startsWith("/engagements/ENG-1/evidence-tree")) {
    const none = { documents: 0, values: 0, accepted: 0, to_review: 0, issues: 0, pct_accepted: 0 };
    return json(200, {
      value_totals: { accepted: 0, to_review: 0 },
      blocks: { summary: [], summary_counts: none, unassigned: [], unassigned_counts: none, supporting: { scopes: [], unassigned: [], unassigned_counts: none } },
      facilities: [], lines: [], set_aside: [],
    });
  }
  if (path.startsWith("/engagements/ENG-1/")) return json(200, { items: [] });
  return json(404, { detail: "Not found." });
});

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  Object.assign(server, { ended: false, hold: null });
  flags.newRequests = true;
  window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  Element.prototype.scrollTo = (() => {}) as unknown as typeof Element.prototype.scrollTo;
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

vi.setConfig({ testTimeout: 30_000 });
const SOON = { timeout: 8_000 };
const nav = (name: RegExp) => fireEvent.click(screen.getAllByRole("button", { name })[0]);
const start = () => {
  window.history.replaceState(null, "", `/?${viewToSearch({ name: "requests" })}&e=ENG-1`);
  return render(<S1WorkpaperApp user={USER} />);
};
const typeReply = async () => {
  start();
  fireEvent.click(await screen.findByRole("tab", { name: /^Requests/ }, SOON));
  fireEvent.click(await screen.findByRole("tab", { name: /Awaiting/ }, SOON));
  await waitFor(() => expect(document.querySelector('[data-request="A"]')).not.toBeNull(), SOON);
  fireEvent.click(document.querySelector('[data-request="A"]')!);
  fireEvent.change(await screen.findByRole("textbox", { name: "Chase the client" }, SOON), { target: { value: "not sent yet" } });
};

describe("the Requests page inside the app", () => {
  it("says a save that failed after the person left, and the alert opens Inquiry on that line", async () => {
    let answer = () => {};
    server.hold = new Promise((resolve) => (answer = resolve));
    start();
    fireEvent.click(await screen.findByRole("tab", { name: /^Track/ }, SOON));
    await waitFor(() => expect(document.querySelector('[data-line="a"]')).not.toBeNull(), SOON);
    fireEvent.click(document.querySelector('[data-line="a"]')!);
    const due = screen.getByLabelText("Due");
    fireEvent.change(due, { target: { value: "2031-02-01" } });
    fireEvent.blur(due);
    nav(/^Glossary/);
    answer();
    fireEvent.click(await screen.findByRole("button", { name: /^Inquiry: / }, SOON));
    expect(await screen.findByRole("region", { name: "Document: Gas bills" }, SOON)).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /^Inquiry/ })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: /^Track/ })).toHaveAttribute("aria-selected", "true");
  });

  it("says text was not saved when the session ends over an unsent reply", async () => {
    await typeReply();
    server.ended = true;
    nav(/^Dashboard/);
    expect(await screen.findByText("Your last change wasn't saved.", {}, SOON)).toBeInTheDocument();
  });

  it("asks before Sign out only in words that are true", async () => {
    await typeReply();
    nav(/^Sign out/);
    const dialog = await screen.findByRole("dialog", { name: "Your changes aren't saved" }, SOON);
    expect(within(dialog).getByText("What you haven't sent will be lost.")).toBeInTheDocument();
    expect(within(dialog).queryByText(/Save what you typed/)).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("textbox", { name: "Chase the client" })).toHaveValue("not sent yet");
  });

  it("does the same for a reply typed on today's Requests screen", async () => {
    flags.newRequests = false;
    const { container } = start();
    await waitFor(() => expect(document.body.textContent).toContain("Requests"), SOON);
    // The reply box of today's screen, which keeps its words to itself.
    const box = document.createElement("div");
    box.className = "s1-reqthread__composer";
    box.innerHTML = "<textarea></textarea>";
    container.appendChild(box);
    box.querySelector("textarea")!.value = "not sent yet";
    server.ended = true;
    nav(/^Dashboard/);
    expect(await screen.findByText("Your last change wasn't saved.", {}, SOON)).toBeInTheDocument();
  });
});
