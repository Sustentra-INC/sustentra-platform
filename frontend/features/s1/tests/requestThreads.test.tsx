/* @vitest-environment jsdom */
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, fireEvent, render, screen, within, waitFor } from "@testing-library/react";

import { ApiError } from "../../../lib/api";
import { EvidenceRequests, type RequestThreadApi } from "../components/EvidenceRequests";
import { demoThread } from "../demo-backend/requestThreads";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import { attachProblem, fileMeta, type RequestThreads } from "../requests/threads";
import type { Ask } from "../types/requests";
import { demoThreadApi, demoTreeApi, resetDemoReplies } from "./demoRequestTree";

const [SCAN, KENT] = seedAsks; // requested (with the seeded client reply) and not yet sent
const resolved: Ask = { ...SCAN, state: "resolved", resolution: { at: "2025-09-20T10:00:00Z", by: "M. Osei" } };
/** Each change re-reads the tree and the thread through the demo backend's latency. */
const SOON = { timeout: 5000 };

beforeEach(() => {
  resetDemoReplies();
  demoTreeApi(() => ({ asks: [] })).reset();
});

describe("a request's thread from the demo backend, in the contract's shape (S-06)", () => {
  it("lists the seeded client reply with its PDF; replies decide the status, a tombstone doesn't count", async () => {
    const tree = demoTreeApi(() => ({ asks: seedAsks }));
    const threads = demoThreadApi();
    tree.api.loadNow!("documents");
    const first = await threads.api.load(SCAN.id);
    expect(first.replies.map((r) => [r.authorKind, r.authorName, r.files.map((f) => f.name)])).toEqual([["client", "Dana Whitfield", ["modesto_electricity_aug_2025.pdf"]]]);
    expect(first.ask).toMatchObject({ status: "awaiting_review", replyCount: 1, fileCount: 1, lastReplyKind: "client", hasNewClientFile: true });

    const mine = await threads.api.reply(SCAN.id, "Thanks Dana. July too?", [new File(["%PDF"], "july.pdf", { type: "application/pdf" })], "key-1");
    expect(mine).toMatchObject({ authorKind: "team", body: "Thanks Dana. July too?", deleted: false });
    // The same key again: the first reply, not a second one.
    expect((await threads.api.reply(SCAN.id, "Thanks Dana. July too?", [], "key-1")).id).toBe(mine.id);
    expect(demoThread("ENG-CASCADE-2025", SCAN.id).ask).toMatchObject({ status: "awaiting_client", replyCount: 2, fileCount: 2 });

    const tombstone = await threads.api.deleteReply(SCAN.id, mine.id);
    expect(tombstone).toMatchObject({ deleted: true, body: null, files: [] });
    expect(demoThread("ENG-CASCADE-2025", SCAN.id).ask).toMatchObject({ status: "awaiting_review", replyCount: 1 });
  });

  it("answers with the contract's codes", async () => {
    demoTreeApi(() => ({ asks: seedAsks })).api.loadNow!("documents");
    const { api } = demoThreadApi();
    const refused = (p: Promise<unknown>, status: number, code: string) => expect(p).rejects.toMatchObject({ status, detail: code });
    await refused(api.reply(KENT.id, "Hello", [], "k-draft"), 409, "request_not_sent");
    await refused(api.reply(SCAN.id, "", [], "k-empty"), 422, "empty_reply");
    await refused(api.reply(SCAN.id, "x", [new File([""], "empty.pdf")], "k-0"), 422, "empty_file");
    await refused(api.reply(SCAN.id, "x", [new File(["x"], "notes.docx")], "k-type"), 415, "unsupported_type");
    // Dana's reply is not mine.
    await refused(api.deleteReply(SCAN.id, "MSG-SEED-1"), 403, "not_author");
    await refused(api.load("ASK-NONE"), 404, "request_not_found");
  });

  it("takes PDF, Excel, CSV, PNG and JPG files up to 25 MB, and words their size", () => {
    expect(attachProblem({ name: "bill.pdf", size: 1000 })).toBeNull();
    expect(attachProblem({ name: "notes.docx", size: 1000 })).toBe("notes.docx can't be attached. Use a PDF, Excel, CSV, PNG or JPG file.");
    expect(fileMeta({ name: "modesto_gas_aug_2025.pdf", size: 290_816 })).toBe("PDF · 284 KB");
  });
});

/** Requests over the demo backend's tree and threads, as the app holds them. */
function setup({
  asks = seedAsks,
  onResolve = vi.fn(),
  onReopen = vi.fn(),
  threadApi,
  people,
}: {
  asks?: Ask[];
  onResolve?: (askId: string, resolution: { link?: string | null; note?: string | null }) => void;
  onReopen?: (askId: string) => void;
  threadApi?: RequestThreadApi;
  /** Adding people and follow-ups, on an engagement whose contact has a server id. */
  people?: Parameters<typeof EvidenceRequests>[0]["peopleActions"];
} = {}) {
  const states: RequestThreads[] = [];
  const threads = demoThreadApi();
  function Page() {
    const [local, setLocal] = useState<RequestThreads>({});
    return (
      <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks, threads: local })).api}
        threadApi={threadApi ?? threads.api}
        myUserId="demo-user-mosei"
        engagement={people ? { ...engagementConfig, clientContacts: [{ id: "c1", name: "Dana Whitfield", email: "dana@client.test", company: "Client" }] } : engagementConfig}
        peopleActions={people}
        asks={asks}
        coverage={{ rules: [] }}
        threads={local}
        onThreadsChange={(next) => {
          states.push(next);
          setLocal(next);
        }}
        onSaveAsk={vi.fn()}
        onSend={vi.fn(() => 1)}
        onResolve={onResolve}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onReopen={onReopen}
        onOpenSource={vi.fn()}
      />
    );
  }
  render(<Page />);
  return { last: () => states[states.length - 1], posts: threads.posts };
}

// The request's own title carries the full text on hover; its second line says the document.
const row = (file: string) =>
  [...document.querySelectorAll("tr.s1-req-row")].find(
    (r) => r.textContent?.includes(file) || r.querySelector("[data-thread-for]")?.getAttribute("title")?.includes(file)
  ) as HTMLElement;
const thread = (file: string) => screen.getByRole("region", { name: `Thread: ${file}` });
const openThread = (file: string) => fireEvent.click(row(file).querySelector("[data-thread-for]")!);
const type = (file: string, text: string) => fireEvent.change(within(thread(file)).getByRole("textbox", { name: "Reply" }), { target: { value: text } });

describe("Requests: the open request", () => {
  it("opens in place with the request, the client's reply and its file, from the thread route", () => {
    setup();
    expect(row("scan_0417.pdf")).toHaveTextContent("New reply with file");
    openThread("scan_0417.pdf");
    const items = within(thread("scan_0417.pdf")).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("M. Osei");
    expect(items[1]).toHaveTextContent("Dana Whitfield");
    expect(items[1]).toHaveTextContent("Client");
    expect(within(items[1]).getByRole("button", { name: "Download modesto_electricity_aug_2025.pdf" })).toBeInTheDocument();
    // Only my own replies can be deleted.
    expect(within(items[1]).queryByRole("button", { name: "Delete" })).toBeNull();
    expect(row("scan_0417.pdf").querySelector(".s1-req-state__label")).toHaveTextContent("Awaiting your review");
  });

  it("offers Follow up in the open request, and sends it from there only once confirmed", async () => {
    const followUp = vi.fn(async () => ({ notified: 1 }));
    const asks = seedAsks.map((a) => (a.state === "requested" ? { ...a, client_contacts: ["c1"] } : a));
    const refresh = vi.fn(async (id: string) => asks.find((a) => a.id === id)!);
    setup({ asks, people: { followUp, addPeople: vi.fn(async () => ({ contacts_added: 0, contacts_emailed: 0 })), refresh } });
    openThread("scan_0417.pdf");
    fireEvent.click(within(thread("scan_0417.pdf")).getByRole("button", { name: "Follow up" }));
    expect(followUp).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByRole("button", { name: "Send follow-up" }));
    expect(await screen.findByText("Follow-up sent to Dana Whitfield (dana@client.test).")).toBeInTheDocument();
    expect(followUp).toHaveBeenCalledTimes(1);
  });

  it("sends a reply with a file through the route: the tree waits on the client, Replies counts it, and I can delete it", async () => {
    const { posts } = setup();
    openThread("scan_0417.pdf");
    type("scan_0417.pdf", "Thanks Dana. Could you send July too?");
    const input = thread("scan_0417.pdf").querySelector<HTMLInputElement>('input[type="file"]')!;
    fireEvent.change(input, { target: { files: [new File(["%PDF"], "july_bill.pdf", { type: "application/pdf" })] } });
    fireEvent.click(within(thread("scan_0417.pdf")).getByRole("button", { name: /Send reply/ }));
    expect(within(thread("scan_0417.pdf")).getByRole("button", { name: /Sending/ })).toBeDisabled();
    expect(posts[0]).toMatchObject({ askId: SCAN.id, body: "Thanks Dana. Could you send July too?", files: ["july_bill.pdf"] });
    expect(posts[0].key).toMatch(/.+/);
    await waitFor(() => expect(row("scan_0417.pdf").querySelector(".s1-req-state__label")).toHaveTextContent("Awaiting client"), SOON);
    expect(row("scan_0417.pdf").querySelector(".s1-reqtree-c-replies")).toHaveTextContent("3 · 2 files");
    expect(within(thread("scan_0417.pdf")).getByRole("textbox", { name: "Reply" })).toHaveValue("");

    const mine = within(thread("scan_0417.pdf")).getAllByRole("listitem")[2];
    fireEvent.click(within(mine).getByRole("button", { name: "Delete" }));
    fireEvent.click(within(within(mine).getByRole("group", { name: "Delete this reply?" })).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(thread("scan_0417.pdf")).toHaveTextContent("Reply deleted."), SOON);
    await waitFor(() => expect(row("scan_0417.pdf").querySelector(".s1-req-state__label")).toHaveTextContent("Awaiting your review"), SOON);
  }, 15_000);

  it("keeps the text and the files when a reply is refused, and sends the same key again on a retry", async () => {
    let fail = true;
    const keys: string[] = [];
    const base = demoThreadApi().api;
    const threadApi: RequestThreadApi = {
      ...base,
      reply: (askId, body, files, key) => {
        keys.push(key);
        if (fail) return Promise.reject(new ApiError(409, "engagement_archived", { detail: "engagement_archived" }, null));
        return base.reply(askId, body, files, key);
      },
    };
    setup({ threadApi });
    openThread("scan_0417.pdf");
    type("scan_0417.pdf", "Hello again");
    fireEvent.click(within(thread("scan_0417.pdf")).getByRole("button", { name: /Send reply/ }));
    expect(await within(thread("scan_0417.pdf")).findByRole("alert")).toHaveTextContent("This engagement is archived: nothing can be added to it.");
    expect(within(thread("scan_0417.pdf")).getByRole("textbox", { name: "Reply" })).toHaveValue("Hello again");
    fail = false;
    await act(async () => fireEvent.click(within(thread("scan_0417.pdf")).getByRole("button", { name: /Send reply/ })));
    expect(keys).toHaveLength(2);
    expect(keys[1]).toBe(keys[0]);
  });

  it("has no internal-note checkbox or chip: the composer sends a reply, and a request not yet sent explains it can't take one", () => {
    setup();
    openThread("scan_0417.pdf");
    const t = thread("scan_0417.pdf");
    expect(within(t).queryByRole("checkbox", { name: "Internal note" })).toBeNull();
    expect(within(t).queryByRole("button", { name: "Add note" })).toBeNull();
    expect(within(t).getByRole("textbox", { name: "Reply" })).toHaveAttribute("placeholder", "Reply to Dana");
    expect(t).not.toHaveTextContent("Internal note");
    openThread("kent_gas_sep_2025.pdf");
    const kent = thread("kent_gas_sep_2025.pdf");
    expect(kent).toHaveTextContent("Send the request to the client first to reply to them.");
    expect(within(kent).queryByRole("textbox", { name: "Reply" })).toBeNull();
    expect(within(kent).queryByRole("button", { name: "Close request" })).toBeNull();
  });

  it("closes from the Close request dialog, sending what answered it and the note", () => {
    const onResolve = vi.fn();
    setup({ onResolve });
    openThread("scan_0417.pdf");
    fireEvent.click(within(thread("scan_0417.pdf")).getByRole("button", { name: "Close request" }));
    const dialog = screen.getByRole("dialog", { name: "Close request" });
    expect(onResolve).not.toHaveBeenCalled();
    fireEvent.change(within(dialog).getByLabelText(/What answered it/), { target: { value: "scan_0417_resent.pdf" } });
    fireEvent.change(within(dialog).getByLabelText(/Note/), { target: { value: "Legible copy" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Close request" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(onResolve).toHaveBeenCalledTimes(1);
    expect(onResolve).toHaveBeenCalledWith(SCAN.id, { link: "scan_0417_resent.pdf", note: "Legible copy" });
  });

  it("closes with neither when both are left empty, and Cancel closes nothing", () => {
    const onResolve = vi.fn();
    setup({ onResolve });
    openThread("scan_0417.pdf");
    fireEvent.click(within(thread("scan_0417.pdf")).getByRole("button", { name: "Close request" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "Close request" })).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(onResolve).not.toHaveBeenCalled();
    fireEvent.click(within(thread("scan_0417.pdf")).getByRole("button", { name: "Close request" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "Close request" })).getByRole("button", { name: "Close request" }));
    expect(onResolve).toHaveBeenCalledWith(SCAN.id, { link: null, note: null });
  });

  it("a closed request shows its closer and Reopen where Close request was, with no Raise follow-up", () => {
    const onReopen = vi.fn();
    setup({ asks: [resolved, KENT], onReopen });
    openThread("scan_0417.pdf");
    const t = within(thread("scan_0417.pdf"));
    expect(t.getByText(/^Closed by M\. Osei · /)).toBeInTheDocument();
    expect(t.queryByRole("textbox", { name: "Reply" })).toBeNull();
    expect(t.queryByRole("button", { name: "Raise follow-up" })).toBeNull();
    const reopen = t.getByRole("button", { name: "Reopen" });
    expect(reopen).toHaveAttribute("title", "Reopens the request and notifies the client.");
    fireEvent.click(reopen);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(onReopen).toHaveBeenCalledWith(SCAN.id);
  });

  it("a withdrawn request says so, with its reason, and offers no Reopen", () => {
    setup({ asks: [{ ...SCAN, state: "withdrawn", withdrawReason: "Raised by mistake" }, KENT] });
    openThread("scan_0417.pdf");
    const t = within(thread("scan_0417.pdf"));
    expect(t.getByText("Withdrawn · Raised by mistake")).toBeInTheDocument();
    expect(t.queryByRole("button", { name: "Reopen" })).toBeNull();
    expect(t.queryByRole("button", { name: "Raise follow-up" })).toBeNull();
  });
});
