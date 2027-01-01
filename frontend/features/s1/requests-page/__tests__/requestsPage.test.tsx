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
/** The code a failing path answers with. */
let failCode: string;
/** A path suffix whose answer never comes (the connection drops), after running `lost[suffix]`. */
let lost: Record<string, () => void>;
/** How many contacts the follow-up route says it told. */
let notified: number;
let contacts: NonNullable<typeof engagementConfig.clientContacts> | undefined;
/** The replies of each request's thread. */
let replies: Record<string, unknown[]>;
/** Each request's raised-on document, as the Supporting documents tree names it. */
let raisedOn: Record<string, string>;
const counted = vi.fn();
/** The time zone each read of the list named. */
let zones: (string | null)[];

const fileReply = (askId: string, name = "meter_august.pdf") => ({
  id: `reply-${askId}`,
  authorKind: "client",
  authorName: "Morgan Osei",
  authorUserId: "client-1",
  body: "Attached.",
  createdAt: "2031-01-10T09:00:00.000Z",
  deleted: false,
  files: [{ id: `file-${askId}`, name, type: "application/pdf", size: 2048, pageCount: 1 }],
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

beforeEach(() => {
  items = [];
  calls = [];
  fail = {};
  failCode = "Refused for the test.";
  replies = {};
  lost = {};
  notified = 1;
  contacts = undefined;
  raisedOn = {};
  vi.clearAllMocks();
  zones = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const full = url.replace("/api/v1/engagements/" + encodeURIComponent(engagementConfig.engagementId), "");
    const [path, query] = full.split("?");
    const method = init.method ?? "GET";
    const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
    calls.push({ method, path, body, headers: new Headers(init.headers) });
    const dropped = method === "GET" ? undefined : Object.keys(lost).find((suffix) => path.endsWith(suffix));
    if (dropped) {
      lost[dropped]();
      throw new TypeError("Failed to fetch");
    }
    const failed = Object.keys(fail).find((suffix) => path.endsWith(suffix));
    if (failed) return new Response(JSON.stringify({ detail: failCode }), { status: fail[failed], headers: { "Retry-After": "1800" } });
    if (path === "/inquiry") return json({ notDone: 0, build: { documents: 0, contacts: 0, lines: [] }, track: { groups: [], toCome: 0, inRequests: 0, toCheck: 0 } });
    if (path === "/requests/list") {
      zones.push(new URLSearchParams(query).get("tz"));
      const counts = { review: 0, awaiting: 0, closed: 0 };
      items.forEach((i) => (counts[i.tab] += 1));
      return json({ items, counts });
    }
    const thread = path.match(/^\/requests\/([^/]+)\/thread$/);
    if (path.endsWith("/follow-up")) return json({ notified });
    if (thread) return json({ ask: { raisedBy: "Dana Ortiz" }, replies: replies[thread[1]] ?? [] });
    if (path.startsWith("/requests/tree")) {
      const requests = Object.entries(raisedOn).map(([id, fileName]) => ({ id, fileName }));
      const uncategorised = { key: "root:documents", label: "Uncategorised", kind: "system", children: [], requests, openCount: 0, closedCount: 0 };
      return json({ tab: "documents", nodes: [], uncategorised, openCount: 0, closedCount: 0 });
    }
    if (path.endsWith("/preview")) return new Response("%PDF", { headers: { "Content-Type": "application/pdf" } });
    if (path.endsWith("/placement-suggestions"))
      return json({
        folder: { key: "f-gas", path: ["Scope 1", "Natural Gas"] },
        folders: [{ key: "f-gas", path: ["Scope 1", "Natural Gas"] }],
        replace: null,
        documents: [{ document_id: "doc-old", file_name: "old_bill.pdf", facility: "North Plant", period: "Aug 2031" }],
        ai_used: false,
        ai_pending: false,
      });
    if (path.endsWith("/save") || path.endsWith("/replace"))
      return json(
        {
          document_id: "doc-new",
          document: { document_id: "doc-new", file_name: "meter_august.pdf", processing_run: {} },
          already_saved: false,
          action: path.endsWith("/save") ? "saved" : "replaced",
          folder_key: "f-gas",
          folder_path: ["Scope 1", "Natural Gas"],
        },
        201
      );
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

const filed = vi.fn();

function Host() {
  const [page, update] = useRequestsPageState(engagementConfig.engagementId);
  const asks = items.map(ask);
  return (
    <RequestsPage
      engagement={contacts ? { ...engagementConfig, clientContacts: contacts } : engagementConfig}
      asks={asks}
      store={store}
      onChanged={() => {}}
      page={page}
      update={update}
      threads={{}}
      onThreadsChange={() => {}}
      openFrom={() => null}
      onReplyFileFiled={filed}
      onReviewCount={counted}
    />
  );
}

const tab = (name: RegExp) => screen.getByRole("tab", { name });
const row = (id: string) => document.querySelector<HTMLButtonElement>(`[data-request="${id}"]`)!;
const show = async () => {
  render(<Host />);
  fireEvent.click(screen.getByRole("tab", { name: /^Requests/ }));
  await screen.findByRole("tab", { name: /Review\s*\d/ });
};
const open = async (id: string) => {
  fireEvent.click(row(id));
  await screen.findByRole("region", { name: `Request: Title ${id}` });
};
const posted = (suffix: string) => calls.filter((c) => c.method !== "GET" && c.path.endsWith(suffix));

describe("Requests page", () => {
  it("names the viewer's time zone on every read of the list, for the follow-up days", async () => {
    items = [item("S")];
    await show();
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    expect(zones.length).toBeGreaterThan(0);
    expect(zones.every((z) => z === zone)).toBe(true);
  });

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
    fireEvent.click(tab(/^Requests/));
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
    expect(await screen.findByText("No requests match.")).toBeInTheDocument();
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
    const answered = { tab: "review", status: "pending", lastReplyKind: "client" } as const;
    items = [item("A", answered), item("B", answered)];
    await show();
    await open("A");
    fail = { "/A/replies": 500 };
    fireEvent.change(screen.getByRole("textbox", { name: "Reply to the client" }), { target: { value: "any news?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await open("B");
    expect(await screen.findByRole("button", { name: /^Title A: / })).toBeInTheDocument();
    await open("A");
    expect(screen.getByRole("textbox", { name: "Reply to the client" })).toHaveValue("any news?");
    fail = {};
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(screen.getByRole("textbox", { name: "Reply to the client" })).toHaveValue(""));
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

  it("closes only with a complete answer and a reason, showing the result first", async () => {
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
    expect(screen.getByText("Result: Material misstatement")).toBeInTheDocument();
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

const attach = (name: string) => {
  const input = document.querySelector<HTMLInputElement>('input[type="file"]')!;
  fireEvent.change(input, { target: { files: [new File(["x"], name)] } });
};
const openAwaiting = async (id: string) => {
  await show();
  fireEvent.click(tab(/Awaiting/));
  await open(id);
};
const chaser = () => screen.getByRole("textbox", { name: "Chase the client" });

describe("Requests page: files", () => {
  beforeEach(() => {
    URL.createObjectURL = vi.fn(() => "blob:preview");
    URL.revokeObjectURL = vi.fn();
    items = [item("A", { status: "pending", tab: "review", lastReplyKind: "client" })];
    replies = { A: [fileReply("A")] };
  });
  const openFile = async () => {
    await show();
    await open("A");
    await screen.findByText("meter_august.pdf");
  };

  it("previews a file from the conversation", async () => {
    await openFile();
    fireEvent.click(screen.getByRole("button", { name: "Preview meter_august.pdf" }));
    const panel = await screen.findByRole("dialog", { name: "Preview meter_august.pdf" });
    await waitFor(() => expect(within(panel).getByTitle("meter_august.pdf")).toHaveAttribute("src", "blob:preview"));
  });

  it("saves a file to the folder picked", async () => {
    await openFile();
    fireEvent.click(screen.getByRole("button", { name: "Save meter_august.pdf to Supporting documents" }));
    await screen.findByRole("radio", { name: /Natural Gas/ });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
    });
    expect(posted("/files/file-A/save")[0].body).toEqual({ folder_key: "f-gas", new_folder_label: null });
    await waitFor(() => expect(filed).toHaveBeenCalledWith(expect.objectContaining({ askId: "A" })));
  });

  it("replaces the document picked", async () => {
    await openFile();
    fireEvent.click(screen.getByRole("button", { name: "Replace a document with meter_august.pdf" }));
    fireEvent.click(await screen.findByRole("radio", { name: /old_bill\.pdf/ }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Replace" }));
    });
    expect(posted("/files/file-A/replace")[0].body).toEqual({ document_id: "doc-old" });
    expect(await screen.findByText("Replaced old_bill.pdf")).toBeInTheDocument();
  });

  it("finds a request by the name of a file, raised on it or in a conversation read", async () => {
    items = [...items, item("B", { status: "pending", tab: "review" })];
    raisedOn = { B: "scan_of_the_boiler.pdf" };
    await openFile();
    const search = screen.getByRole("searchbox", { name: "Search requests" });
    fireEvent.change(search, { target: { value: "boiler" } });
    await waitFor(() => expect(row("B")).not.toBeNull());
    expect(row("A")).toBeNull();
    fireEvent.change(search, { target: { value: "meter_august" } });
    await waitFor(() => expect(row("A")).not.toBeNull());
    expect(row("B")).toBeNull();
  });
});

describe("Requests page: chasing, replying and the rest", () => {
  it("sends a chaser by the follow-up route and says when it is too soon", async () => {
    items = [item("A", { followUpDue: true })];
    await openAwaiting("A");
    fireEvent.change(chaser(), { target: { value: "any news?" } });
    fail = { "/follow-up": 429 };
    failCode = "follow_up_too_soon";
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Send" }));
    });
    expect(screen.getByText("A follow-up already went out on this request in the last hour. Try again in 30 minutes.")).toBeInTheDocument();
    expect(chaser()).toHaveValue("any news?");
    expect(posted("/follow-up")[0].body).toEqual({ message: "any news?" });
    expect(posted("/replies")).toHaveLength(0);
  });

  it("sends a chaser as a reply when no contact is tagged", async () => {
    items = [item("A", { followUpDue: true })];
    await openAwaiting("A");
    fireEvent.change(chaser(), { target: { value: "noted" } });
    fail = { "/follow-up": 422 };
    failCode = "no_client_contacts";
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Send" }));
    });
    expect(posted("/replies")).toHaveLength(1);
    await waitFor(() => expect(chaser()).toHaveValue(""));
  });

  it("answers a client by the reply route, with the attached file", async () => {
    items = [item("A", { status: "pending", tab: "review", lastReplyKind: "client" })];
    await show();
    await open("A");
    attach("answer.pdf");
    expect(screen.getByRole("button", { name: "Remove answer.pdf" })).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Send" }));
    });
    expect((posted("/replies")[0].body as FormData).getAll("files")).toHaveLength(1);
    expect(posted("/follow-up")).toHaveLength(0);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Remove answer.pdf" })).toBeNull());
  });

  it("withdraws with a reason", async () => {
    items = [item("A")];
    await openAwaiting("A");
    fireEvent.click(screen.getByRole("button", { name: "Actions for Title A" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Withdraw" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Reason (required)" }), { target: { value: "Not needed" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Withdraw" }));
    });
    expect(store.withdrawAsk).toHaveBeenCalledWith("A", "Not needed");
  });

  it("adds a new request with its file and opens it under Review", async () => {
    store.saveAsk.mockImplementation(async () => {
      const made = item("N", { status: "draft", tab: "review", state: "not_yet_sent", number: null });
      items = [made];
      return ask(made);
    });
    await show();
    fireEvent.click(screen.getByRole("button", { name: "New request" }));
    const dialog = screen.getByRole("dialog", { name: "New request" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "What is needed" }), { target: { value: "The September bill" } });
    attach("note.pdf");
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Add request" }));
    });
    expect(store.saveAsk).toHaveBeenCalledWith(
      expect.objectContaining({ origin: "requests_tab", whatIsNeeded: "The September bill", type: "clarify" }),
      expect.objectContaining({ files: [expect.any(File)], idempotencyKey: expect.any(String) })
    );
    expect(await screen.findByRole("region", { name: "Request: Title N" })).toBeInTheDocument();
  });

  it("sends several drafts together, leaving out the one unticked", async () => {
    const draft = (id: string) => item(id, { status: "draft", tab: "review", state: "not_yet_sent", number: null });
    items = [draft("D"), draft("E"), draft("F")];
    await show();
    await waitFor(() => expect(counted).toHaveBeenLastCalledWith(3));
    fireEvent.click(screen.getByRole("button", { name: "Send 3 not yet sent" }));
    const panel = await screen.findByRole("dialog", { name: "Send requests" });
    fireEvent.click(within(panel).getByRole("checkbox", { name: "Title E" }));
    await act(async () => {
      fireEvent.click(within(panel).getByRole("button", { name: /^(Send|Record as sent)$/ }));
    });
    expect(posted("/requests/send")[0].body).toMatchObject({ askIds: ["D", "F"], lineNumbers: { D: 1, F: 2 }, reminderDays: 3 });
  });
});

const press = async (name: string | RegExp) => {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name }));
  });
};

describe("Requests page: nothing typed or sent goes wrong unnoticed", () => {
  it("sends an ordinary message by the reply route, as often as needed, while no follow-up is due", async () => {
    items = [item("A")];
    await openAwaiting("A");
    for (const words of ["first", "second"]) {
      fireEvent.change(chaser(), { target: { value: words } });
      await press("Send");
      await waitFor(() => expect(chaser()).toHaveValue(""));
    }
    expect(posted("/replies")).toHaveLength(2);
    expect(posted("/follow-up")).toHaveLength(0);
  });

  it("says a follow-up that reached nobody sent no email", async () => {
    items = [item("A", { followUpDue: true })];
    notified = 0;
    await openAwaiting("A");
    fireEvent.change(chaser(), { target: { value: "any news?" } });
    await press("Send");
    expect(await screen.findByText("No email was sent.")).toBeInTheDocument();
  });

  it("does not send a follow-up twice when it was stored but no answer came", async () => {
    items = [item("A", { followUpDue: true })];
    await openAwaiting("A");
    fireEvent.change(chaser(), { target: { value: "any news?" } });
    lost = {
      "/follow-up": () => {
        replies.A = [{ id: "r1", authorKind: "team", authorName: "Dana Ortiz", body: "any news?", createdAt: new Date().toISOString(), deleted: false, files: [] }];
        items = [item("A")];
      },
    };
    await press("Send");
    lost = {};
    if ((chaser() as HTMLTextAreaElement).value) await press("Send");
    await waitFor(() => expect(chaser()).toHaveValue(""));
    expect(posted("/follow-up")).toHaveLength(1);
    expect(posted("/replies")).toHaveLength(0);
  });

  it("reports a failed Send on the Inquiry list too, and its click opens the request", async () => {
    items = [item("A", { tab: "awaiting" })];
    await openAwaiting("A");
    fail = { "/A/replies": 500 };
    fireEvent.change(chaser(), { target: { value: "any news?" } });
    await press("Send");
    fireEvent.click(tab(/Review/));
    fireEvent.click(tab(/^Inquiry/));
    await press(/^Title A: /);
    expect(tab(/^Requests/)).toHaveAttribute("aria-selected", "true");
    expect(tab(/Awaiting/)).toHaveAttribute("aria-selected", "true");
    expect(chaser()).toHaveValue("any news?");
  });

  it("closes with no question while a reply is unsent, and shows the words that were not sent", async () => {
    items = [item("A")];
    await openAwaiting("A");
    fireEvent.change(chaser(), { target: { value: "half written" } });
    fireEvent.click(screen.getByRole("radio", { name: "No issue" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Why?" }), { target: { value: "Checked." } });
    await press("Close request");
    expect(screen.queryByRole("dialog")).toBeNull(); // nothing would be lost, so nothing is asked
    expect(posted("/conclude")).toHaveLength(1);
    items = [item("A", { status: "closed", tab: "closed", state: "resolved" })];
    fireEvent.click(tab(/Closed/));
    await waitFor(() => expect(screen.queryByRole("textbox", { name: "Chase the client" })).toBeNull());
    expect(screen.getByText(/half written/)).toBeInTheDocument();
  });

  it("gives the keyboard back to Send when the send window is cancelled", async () => {
    contacts = [{ id: "c1", name: "Morgan Osei", email: "morgan@example.test", company: "Alder", title: "Finance" }];
    items = [item("D", { status: "draft", tab: "review", state: "not_yet_sent", number: null })];
    await show();
    await open("D");
    const send = screen.getByRole("button", { name: "Send" });
    send.focus();
    await press("Send");
    const panel = await screen.findByRole("dialog", { name: "Send requests" });
    fireEvent.click(within(panel).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(document.activeElement).toBe(send);
  });

  it("draws no empty heading for a request without a title", async () => {
    items = [item("A", { title: null })];
    await show();
    fireEvent.click(tab(/Awaiting/));
    fireEvent.click(row("A"));
    await screen.findByText("Text A");
    expect(screen.queryAllByRole("heading", { level: 2 }).filter((h) => !h.textContent)).toEqual([]);
  });

  it("keeps an edit of a draft that someone else sent meanwhile", async () => {
    items = [item("D", { status: "draft", tab: "review", state: "not_yet_sent", number: null })];
    await show();
    await open("D");
    fireEvent.change(screen.getByRole("textbox", { name: "What is needed" }), { target: { value: "My longer question" } });
    items = [item("D", { status: "sent", tab: "awaiting" })];
    fireEvent.click(tab(/Awaiting/));
    expect(await screen.findByText(/My longer question/)).toBeInTheDocument();
    expect(screen.getByText("That change wasn't saved")).toBeInTheDocument();
  });
});
