/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { engagementConfig } from "../../fixtures/engagementConfig";
import type { EngagementConfig } from "../../types";
import type { Line } from "../inquiry/api";
import { useRequestsPageState } from "../pageState";
import { RequestsPage } from "../RequestsPage";
import { buildLines } from "../sendMessage";

const engagement: EngagementConfig = {
  ...engagementConfig,
  clientContacts: [{ id: "c1", name: "Marta Ibarra", email: "marta@example.test", company: "Alder", title: "Finance" }],
};

function line(id: string, over: Partial<Line> = {}): Line {
  return {
    id,
    state: "draft",
    status: "draft",
    source: { suggested: true, addedBy: null },
    document: `Gas bills ${id}`,
    category: "Natural gas",
    facility: "Alder Mill",
    period: "Jan to Dec 2025",
    to: { id: "c1", name: "Marta Ibarra", initials: "MI" },
    due: "2031-01-15",
    message: "",
    draftMessage: "Please send the Gas bills.",
    sentAt: null,
    emailResult: null,
    completed: null,
    requestId: null,
    version: 1,
    received: [],
    coversPeriod: false,
    missing: null,
    missingByFacility: [],
    noDates: false,
    ...over,
  };
}
const sentLine = (id: string, over: Partial<Line> = {}) =>
  line(id, { state: "sent", status: "sent", sentAt: "2031-01-08T12:00:00+00:00", message: "Please send.", missing: "Sep to Dec 2025", ...over });
const file = { documentId: "DOC-1", fileName: "alder_jan_aug.pdf", arrivedAt: "2031-01-09T12:00:00+00:00", start: "2025-01-01", end: "2025-08-31", noDates: false };

let lines: Line[];
let calls: { method: string; path: string; body: Record<string, unknown> | undefined }[];
/** "METHOD /path-suffix" to the answer it gets instead. */
let requests: Record<string, unknown>[];
let refuse: Record<string, { status: number; detail: string }>;

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const page = () => {
  const build = lines.filter((l) => l.state === "draft");
  const sent = lines.filter((l) => l.state === "sent");
  return {
    notDone: lines.filter((l) => l.status !== "done").length,
    build: { documents: build.length, contacts: 1, lines: build },
    track: { groups: sent.length ? [{ sentOn: "2031-01-08", lines: sent }] : [], toCome: sent.length, inRequests: 0, toCheck: 0 },
  };
};

let handOver = { draftsMade: 0 };
/** "METHOD /path-suffix" whose answer waits for this. */
let held: Record<string, Promise<void>>;

beforeEach(() => {
  lines = [];
  calls = [];
  refuse = {};
  requests = [];
  held = {};
  canEdit = false;
  handOver = { draftsMade: 0 };
  onChanged.mockClear();
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const path = url.split("?")[0].replace("/api/v1/engagements/" + encodeURIComponent(engagement.engagementId), "");
    const method = init.method ?? "GET";
    const body = typeof init.body === "string" ? JSON.parse(init.body) : undefined;
    calls.push({ method, path, body });
    const wait = Object.entries(held).find(([key]) => key.startsWith(`${method} `) && path.endsWith(key.split(" ")[1]));
    if (wait) await wait[1];
    const refused = Object.entries(refuse).find(([key]) => key.startsWith(`${method} `) && path.endsWith(key.split(" ")[1]));
    if (refused) return json({ detail: refused[1].detail }, refused[1].status);
    if (path === "/requests/list") return json({ items: requests, counts: { review: requests.length, awaiting: 0, closed: 0 } });
    if (path === "/inquiry") return json(page());
    if (path === "/inquiry/sync") return json({ ...page(), ...handOver, draftsRemoved: 0 });
    const m = path.match(/^\/inquiry\/lines\/([^/]+)(?:\/(\w+))?$/);
    const at = m ? lines.findIndex((l) => l.id === m[1]) : -1;
    if (method === "DELETE" && at >= 0) {
      lines.splice(at, 1);
      return new Response(null, { status: 204 });
    }
    if (m && at >= 0) {
      if (method === "PATCH") lines[at] = { ...lines[at], ...body, version: lines[at].version + 1 };
      if (m[2] === "send") {
        lines[at] = { ...lines[at], state: "sent", status: "sent", sentAt: "2031-01-08T12:00:00+00:00", emailResult: "not_sent" };
        return json({ line: lines[at], email: { sent: false, result: "not_sent", note: "No email was sent." } });
      }
      return json({ line: lines[at] });
    }
    return json({});
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const store = { saveAsk: vi.fn(), editAsk: vi.fn(), withdrawAsk: vi.fn(), reopenAsk: vi.fn() };
const onChanged = vi.fn();
let canEdit = false;
function Host() {
  const [state, update] = useRequestsPageState(engagement.engagementId);
  return (
    <RequestsPage
      engagement={engagement}
      asks={[]}
      store={store}
      onChanged={onChanged}
      canEdit={canEdit}
      page={state}
      update={update}
      threads={{}}
      onThreadsChange={() => {}}
      openFrom={() => null}
    />
  );
}

const row = (id: string) => document.querySelector<HTMLButtonElement>(`[data-line="${id}"]`)!;
const step = (name: RegExp) => screen.getByRole("tab", { name });
const show = async () => {
  render(<Host />);
  await screen.findByRole("tab", { name: /^Build\s*\d/ });
};
const open = (id: string) => {
  fireEvent.click(row(id));
  return screen.getByRole("region", { name: /^Document:/ });
};
const writes = () => calls.filter((c) => c.method !== "GET");

describe("Inquiry list", () => {
  it("is where the page opens, and reading it sends and suggests nothing", async () => {
    lines = [line("a")];
    await show();
    expect(step(/^Inquiry/)).toHaveAttribute("aria-selected", "true");
    expect(step(/^Inquiry/)).toHaveTextContent("1");
    expect(writes()).toEqual([]);
  });

  it("never shows a failed read as an empty list", async () => {
    refuse["GET /inquiry"] = { status: 500, detail: "boom" };
    render(<Host />);
    await screen.findByText("Couldn’t load Inquiry");
    expect(screen.queryByText("No documents on the list.")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add" })).not.toBeInTheDocument();
    expect(step(/^Inquiry/).textContent).toBe("Inquiry");
  });

  it("saves a field when it is left, and Tab takes the grey text", async () => {
    lines = [line("a")];
    await show();
    const card = open("a");
    const box = within(card).getByRole("textbox", { name: "Ask Marta Ibarra" });
    expect(within(card).getByRole("button", { name: "Send" })).toBeDisabled();
    fireEvent.keyDown(box, { key: "Tab" });
    expect(box).toHaveValue("Please send the Gas bills.");
    fireEvent.blur(box);
    await waitFor(() => expect(writes()).toEqual([{ method: "PATCH", path: "/inquiry/lines/a", body: { message: "Please send the Gas bills.", version: 1 } }]));
  });

  it("sends only on a person's Send, saving first, and says plainly that no email left", async () => {
    lines = [line("a", { message: "Please send." })];
    await show();
    const card = open("a");
    fireEvent.change(within(card).getByRole("textbox", { name: "Document" }), { target: { value: "Gas invoices" } });
    fireEvent.click(within(card).getByRole("button", { name: "Send" }));
    await screen.findByText("No email was sent.");
    expect(writes().map((c) => [c.method, c.path, c.body?.version])).toEqual([
      ["PATCH", "/inquiry/lines/a", 1],
      ["POST", "/inquiry/lines/a/send", 2],
    ]);
  });

  for (const [button, request] of [["Send", "POST /send"], ["Remove", "DELETE /lines/a"]]) {
    it(`leaves the line being typed in open when a slow ${button} on another comes back`, async () => {
      lines = [line("a", { message: "Please send." }), line("b")];
      let answer = () => {};
      held[request] = new Promise((resolve) => (answer = resolve));
      await show();
      fireEvent.click(within(open("a")).getByRole("button", { name: button }));
      const name = within(open("b")).getByRole("textbox", { name: "Document" });
      fireEvent.change(name, { target: { value: "Words for B" } });
      answer();
      await waitFor(() => expect(row("a")).toBeNull());
      expect(screen.getByRole("textbox", { name: "Document" })).toHaveValue("Words for B");
    });
  }

  it("says a failed Send on the Requests list too, and leads back to the line", async () => {
    lines = [line("a", { message: "Please send." })];
    refuse["POST /send"] = { status: 500, detail: "boom" };
    let answer = () => {};
    held["POST /send"] = new Promise((resolve) => (answer = resolve));
    await show();
    fireEvent.click(within(open("a")).getByRole("button", { name: "Send" }));
    fireEvent.click(step(/^Requests/));
    answer();
    fireEvent.click(await screen.findByRole("button", { name: /^Inquiry: / }));
    expect(step(/^Inquiry/)).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("region", { name: "Document: Gas bills a" })).toBeInTheDocument();
  });

  it("keeps what was typed when someone else saved first, and does not send", async () => {
    lines = [line("a", { message: "Please send." })];
    refuse["PATCH /lines/a"] = { status: 409, detail: "line_changed" };
    await show();
    const card = open("a");
    const name = within(card).getByRole("textbox", { name: "Document" });
    fireEvent.change(name, { target: { value: "Typed by me" } });
    const reads = calls.filter((c) => c.path === "/inquiry").length;
    fireEvent.click(within(card).getByRole("button", { name: "Send" }));
    await within(card).findByText("Someone else was saving on this document at the same moment.");
    expect(name).toHaveValue("Typed by me");
    expect(writes().some((c) => c.path.endsWith("/send"))).toBe(false);
    expect(calls.filter((c) => c.path === "/inquiry").length).toBeGreaterThan(reads);
    // Still there, and said, after looking at the other list.
    fireEvent.click(step(/^Requests/));
    fireEvent.click(step(/^Inquiry/));
    expect(screen.getByRole("textbox", { name: "Document" })).toHaveValue("Typed by me");
  });

  it("shows a due date as written, whatever the time zone", async () => {
    lines = [line("a")];
    await show();
    expect(within(row("a")).getByText("15 Jan")).toBeInTheDocument();
    expect(within(open("a")).getByLabelText("Due")).toHaveValue("2031-01-15");
  });

  it("orders Track Pending, Sent, Done, and a Done line shows no Missing or Due", async () => {
    lines = [
      sentLine("done", { status: "done", missing: null, coversPeriod: true }),
      sentLine("sent"),
      sentLine("pend", { status: "pending", noDates: true, missing: null, received: [{ ...file, noDates: true }] }),
    ];
    await show();
    fireEvent.click(step(/^Track/));
    expect([...document.querySelectorAll("[data-line]")].map((e) => e.getAttribute("data-line"))).toEqual(["pend", "sent", "done"]);
    expect(within(row("sent")).getByText("Sep to Dec 2025")).toBeInTheDocument();
    expect(within(row("pend")).getByText("No dates read")).toBeInTheDocument();
    expect(within(row("done")).queryByText("15 Jan")).not.toBeInTheDocument();
    expect(within(row("done")).getByRole("img", { name: "Done" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add" })).not.toBeInTheDocument();
  });

  it("shows a Company-wide line missing per facility, and not as finished when every sender is complete", async () => {
    lines = [
      sentLine("gap", { facility: "Company-wide", received: [file], missingByFacility: [{ facility: "Kent", missing: "Sep to Dec 2025" }] }),
      sentLine("all", { facility: "Company-wide", received: [file], missing: null }),
    ];
    await show();
    fireEvent.click(step(/^Track/));
    expect(within(open("gap")).getByText("Kent · Missing: Sep to Dec 2025.")).toBeInTheDocument();
    expect(within(row("all")).getByText("Not confirmed")).toBeInTheDocument();
    const card = open("all");
    expect(within(card).getByText(/Nothing missing from the facilities that have sent files/)).toBeInTheDocument();
    expect(within(card).getByRole("img", { name: "Sent" })).toBeInTheDocument();
    expect(within(card).queryByRole("alert")).not.toBeInTheDocument();
    expect(within(card).queryByText(/^Covers/)).not.toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Mark complete" })).toBeEnabled();
  });

  it("removes a document without calling it a failure", async () => {
    lines = [line("a")];
    await show();
    fireEvent.click(within(open("a")).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(row("a")).toBeNull());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("links a line to the request drafted for its gap", async () => {
    requests = [{ id: "ASK-INQ-a", number: 3, status: "draft", tab: "review", type: "missing_document", category: { key: "k", label: "Natural gas" }, from: "inquiry", source: {}, state: "not_yet_sent" }];
    lines = [sentLine("a", { due: "2020-01-15", requestId: "ASK-INQ-a" })];
    await show();
    fireEvent.click(step(/^Track/));
    const card = open("a");
    expect(within(card).getByText("Sep to Dec 2025 was still missing on 15 Jan. Sustentra’s AI drafted a request for it.")).toBeInTheDocument();
    expect(within(card).getByLabelText("Due")).toHaveValue("2020-01-15"); // a wrong date can still be put right
    fireEvent.click(await within(card).findByRole("button", { name: "Request 3" }));
    expect(screen.getByRole("tab", { name: /^Requests/ })).toHaveAttribute("aria-selected", "true");
  });

  it("folds the received files and opens one", async () => {
    lines = [sentLine("a", { received: [file] })];
    await show();
    fireEvent.click(step(/^Track/));
    const card = open("a");
    expect(within(card).getByText("Missing: Sep to Dec 2025.")).toBeInTheDocument();
    expect(within(card).queryByText(file.fileName)).not.toBeInTheDocument();
    fireEvent.click(within(card).getByRole("button", { name: "Received" }));
    expect(within(card).getByText(file.fileName)).toBeInTheDocument();
  });
});

describe("the message a send of requests carries", () => {
  it("adds no full stop after a question mark", () => {
    const ask = {
      id: "A",
      type: "clarify" as const,
      whatIsNeeded: "Is this the whole year?",
      source: { origin: "requests_tab" as const, itemLabel: "Gas", facilityName: null, period: null },
      raisedByName: "D",
      raisedByLogin: "d",
      raisedAt: "2031-01-01T00:00:00Z",
      state: "not_yet_sent" as const,
      requestNumber: null,
      lineNumber: null,
      history: [],
    };
    expect(buildLines([ask])[0].text).toBe("Is this the whole year?");
  });
});

describe("opening Inquiry runs the due-date hand-over", () => {
  const reads = () => calls.filter((c) => c.path.startsWith("/inquiry")).map((c) => `${c.method} ${c.path}`);

  it("calls sync in place of the first read for a person who can edit, and again on opening it again", async () => {
    canEdit = true;
    lines = [line("a")];
    await show();
    expect(reads()).toEqual(["POST /inquiry/sync"]);
    fireEvent.click(step(/^Requests/));
    await waitFor(() => expect(reads()).toEqual(["POST /inquiry/sync", "GET /inquiry"]));
    fireEvent.click(step(/^Inquiry/));
    await waitFor(() => expect(reads()).toEqual(["POST /inquiry/sync", "GET /inquiry", "POST /inquiry/sync"]));
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("reads the requests again when it made a draft", async () => {
    canEdit = true;
    handOver = { draftsMade: 1 };
    await show();
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  it("falls back to the plain read, saying nothing, when sync fails", async () => {
    canEdit = true;
    lines = [line("a")];
    refuse["POST /sync"] = { status: 409, detail: "engagement_archived" };
    await show();
    expect(reads()).toEqual(["POST /inquiry/sync", "GET /inquiry"]);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
