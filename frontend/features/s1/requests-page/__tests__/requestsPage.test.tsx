/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { engagementConfig } from "../../fixtures/engagementConfig";
import type { Ask } from "../../types/requests";
import type { ListItem } from "../api";
import { useRequestsPageState } from "../pageState";
import { RequestsPage } from "../RequestsPage";

const LONG = "A very long title ".repeat(15).trim();

function item(id: string, over: Partial<ListItem> = {}): ListItem {
  return {
    id,
    number: 1,
    title: `Title ${id}`,
    text: `Text ${id}`,
    type: "missing_document",
    category: { key: "stationary:natural-gas", label: "Natural Gas" },
    facility: "North Plant",
    period: "Aug 2031",
    from: "requests",
    source: { documentId: null, fieldKey: null, lineKey: null, inputId: null },
    state: "requested",
    status: "sent",
    tab: "awaiting",
    reminderDays: 3,
    followUpOn: "2031-01-16",
    followUpDue: false,
    sentAt: "2031-01-09T09:49:00.000Z",
    lastActivityAt: "2031-01-09T09:49:00.000Z",
    lastReplyKind: null,
    hasNewClientFile: false,
    conclusion: null,
    resolution: null,
    withdrawReason: null,
    ...over,
  };
}

const ask = (i: ListItem): Ask => ({
  id: i.id,
  type: "missing_document",
  whatIsNeeded: i.text!,
  source: { origin: "requests_tab", itemLabel: i.title!, facilityName: null, period: null },
  raisedByName: "Dana Ortiz",
  raisedByLogin: "dana@example.test",
  raisedAt: "2031-01-01T09:00:00.000Z",
  state: i.state as Ask["state"],
  requestNumber: i.number,
  lineNumber: 1,
  history: [],
});

let items: ListItem[];
let calls: { method: string; path: string; body: unknown; headers: Headers }[];
/** A path suffix that answers with this status instead. */
let fail: Record<string, number>;

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

beforeEach(() => {
  items = [];
  calls = [];
  fail = {};
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const path = url.replace("/api/v1/engagements/" + encodeURIComponent(engagementConfig.engagementId), "");
    const method = init.method ?? "GET";
    const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
    calls.push({ method, path, body, headers: new Headers(init.headers) });
    const failed = Object.keys(fail).find((suffix) => path.endsWith(suffix));
    if (failed) return json({ detail: "Refused for the test." }, fail[failed]);
    if (path === "/requests/list") {
      const counts = { review: 0, awaiting: 0, closed: 0 };
      items.forEach((i) => (counts[i.tab] += 1));
      return json({ items, counts });
    }
    const thread = path.match(/^\/requests\/([^/]+)\/thread$/);
    if (thread) return json({ ask: { raisedBy: "Dana Ortiz" }, replies: [] });
    if (path.startsWith("/requests/tree")) return json({ detail: "no" }, 404);
    return json({});
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const store = {
  saveAsk: vi.fn(),
  editAsk: vi.fn(async () => {}),
  withdrawAsk: vi.fn(async () => {}),
  reopenAsk: vi.fn(async () => {}),
};

function Host() {
  const [page, update] = useRequestsPageState(engagementConfig.engagementId);
  const asks = items.map(ask);
  return (
    <RequestsPage
      engagement={engagementConfig}
      asks={asks}
      store={store}
      onChanged={() => {}}
      page={page}
      update={update}
      threads={{}}
      onThreadsChange={() => {}}
      openFrom={() => null}
    />
  );
}

const tab = (name: RegExp) => screen.getByRole("tab", { name });
const row = (id: string) => document.querySelector<HTMLButtonElement>(`[data-request="${id}"]`)!;
const show = async () => {
  render(<Host />);
  await screen.findByRole("tab", { name: /Review\s*\d/ });
};
const open = async (id: string) => {
  fireEvent.click(row(id));
  await screen.findByRole("region", { name: `Request: Title ${id}` });
};
const posted = (suffix: string) => calls.filter((c) => c.method !== "GET" && c.path.endsWith(suffix));

describe("Requests page", () => {
  it("shows each request in the tab the server gives it, with the status word on the mark", async () => {
    items = [
      item("D", { status: "draft", tab: "review", state: "not_yet_sent", number: null }),
      item("P", { status: "pending", tab: "review", followUpDue: true, lastReplyKind: "team" }),
      item("S"),
      item("C", { status: "closed", tab: "closed", state: "resolved" }),
      item("W", { status: "withdrawn", tab: "closed", state: "withdrawn" }),
    ];
    await show();
    expect(tab(/Review/)).toHaveTextContent("2");
    expect(within(row("P")).getByRole("img", { name: "Pending" })).toHaveAttribute("title", "Pending");
    expect(within(row("P")).getByText("Today")).toBeInTheDocument();
    expect(within(row("D")).getByRole("img", { name: "Draft" })).toBeInTheDocument();
    expect(row("S")).toBeNull();
    fireEvent.keyDown(tab(/Review/), { key: "ArrowRight" });
    expect(within(row("S")).getByText("16 Jan")).toBeInTheDocument();
    fireEvent.click(tab(/Closed/));
    expect(row("C")).not.toBeNull();
    expect(within(row("W")).getByRole("img", { name: "Withdrawn" })).toBeInTheDocument();
  });

  it("never reads a failed list as empty or zero", async () => {
    fail = { "/requests/list": 500 };
    render(<Host />);
    expect(await screen.findByText("Couldn’t load Requests")).toBeInTheDocument();
    expect(screen.queryByText("No requests.")).toBeNull();
    expect(tab(/Review/).textContent).toBe("Review");
    fail = {};
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("No requests.")).toBeInTheDocument();
  });

  it("filters by search and keeps a long title readable", async () => {
    items = [item("A", { tab: "review", status: "pending", title: LONG }), item("B", { tab: "review", status: "pending" })];
    await show();
    expect(row("A").title).toContain(LONG);
    fireEvent.change(screen.getByRole("searchbox", { name: "Search requests" }), { target: { value: "nothing like it" } });
    expect(screen.getByText("No requests match.")).toBeInTheDocument();
  });

  it("keeps typed text with its own request when another is opened", async () => {
    items = [item("A"), item("B")];
    await show();
    fireEvent.click(tab(/Awaiting/));
    await open("A");
    fireEvent.change(screen.getByRole("textbox", { name: "Chase the client" }), { target: { value: "for A only" } });
    await open("B");
    expect(screen.getByRole("textbox", { name: "Chase the client" })).toHaveValue("");
    await open("A");
    expect(screen.getByRole("textbox", { name: "Chase the client" })).toHaveValue("for A only");
  });

  it("keeps a failed reply, says so from another request, and retries with the same key", async () => {
    items = [item("A"), item("B")];
    await show();
    fireEvent.click(tab(/Awaiting/));
    await open("A");
    fail = { "/A/replies": 500 };
    fireEvent.change(screen.getByRole("textbox", { name: "Chase the client" }), { target: { value: "any news?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await open("B");
    expect(await screen.findByRole("button", { name: /^Title A: / })).toBeInTheDocument();
    await open("A");
    expect(screen.getByRole("textbox", { name: "Chase the client" })).toHaveValue("any news?");
    fail = {};
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(screen.getByRole("textbox", { name: "Chase the client" })).toHaveValue(""));
    const [first, second] = posted("/A/replies");
    expect(second.headers.get("Idempotency-Key")).toBe(first.headers.get("Idempotency-Key"));
    expect(posted("/B/replies")).toHaveLength(0);
  });

  it("has no conclusion card on a draft, and sends only after the person presses Send in the window", async () => {
    items = [item("D", { status: "draft", tab: "review", state: "not_yet_sent", number: null })];
    await show();
    await open("D");
    expect(screen.queryByText("Conclusion · Not sent to the client")).toBeNull();
    expect(screen.getByRole("textbox", { name: "What is needed" })).toHaveValue("Text D");
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    const panel = await screen.findByRole("dialog", { name: "Send requests" });
    expect(posted("/requests/send")).toHaveLength(0);
    await act(async () => {
      fireEvent.click(within(panel).getByRole("button", { name: /^(Send|Record as sent)$/ }));
    });
    expect(posted("/requests/send")[0].body).toMatchObject({ askIds: ["D"], reminderDays: 3 });
  });

  it("closes only with a complete answer and a reason, and shows no result of its own", async () => {
    items = [item("A")];
    await show();
    fireEvent.click(tab(/Awaiting/));
    await open("A");
    const close = screen.getByRole("button", { name: "Close request" });
    expect(close).toBeDisabled();
    fireEvent.click(screen.getByRole("radio", { name: "Misstatement" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Why?" }), { target: { value: "Checked." } });
    expect(close).toBeDisabled();
    fireEvent.click(within(screen.getByRole("group", { name: "Did the client correct it?" })).getByRole("radio", { name: "No" }));
    expect(close).toBeDisabled();
    fireEvent.click(within(screen.getByRole("group", { name: "Is it above materiality?" })).getByRole("radio", { name: "Yes" }));
    expect(screen.queryByText(/Material misstatement/)).toBeNull();
    await act(async () => {
      fireEvent.click(close);
    });
    expect(posted("/A/conclude")[0].body).toEqual({ outcome: "misstatement", corrected: false, material: true, reason: "Checked." });
  });

  it("shows an old closed request with its note and no result", async () => {
    items = [
      item("C", { status: "closed", tab: "closed", state: "resolved", resolution: { at: "2031-01-09T10:00:00.000Z", by: "Dana Ortiz", note: "Came by post." } }),
    ];
    await show();
    fireEvent.click(tab(/Closed/));
    await open("C");
    expect(screen.getByText("Came by post.")).toBeInTheDocument();
    expect(screen.queryByText(/^Conclusion/)).toBeNull();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Reopen" }));
    });
    expect(store.reopenAsk).toHaveBeenCalledWith("C");
  });

  it("shows the server's result on a concluded request", async () => {
    items = [
      item("C", {
        status: "closed",
        tab: "closed",
        state: "resolved",
        conclusion: { result: "no_evidence", label: "No evidence", reason: "Nothing came.", reasonDraftedByAi: true, by: "Dana Ortiz", at: "2031-01-09T10:00:00.000Z" },
      }),
    ];
    await show();
    fireEvent.click(tab(/Closed/));
    await open("C");
    expect(screen.getByText("Conclusion: No evidence")).toBeInTheDocument();
    expect(screen.getByText(/drafted by Sustentra's AI/)).toBeInTheDocument();
    expect(screen.getAllByRole("img", { name: "Dana Ortiz" })[0]).toHaveTextContent("DO");
  });
});
