/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { engagementConfig } from "../../fixtures/engagementConfig";
import type { Ask } from "../../types/requests";
import type { ListItem } from "../api";
import { useRequestsPageState } from "../pageState";
import { RequestsPage } from "../RequestsPage";

/** Sustentra's AI drafts on the page, with a stand-in answering in its place. Invented data. */

const ITEM: ListItem = {
  id: "ASK-1", number: 1, title: "August gap", text: "Please send August.", type: "clarify",
  category: { key: "stationary:natural-gas", label: "Natural Gas" }, facility: "North Plant", period: "Aug 2031",
  from: "requests", source: { documentId: null, fieldKey: null, lineKey: null, inputId: null }, state: "requested",
  status: "pending", tab: "review", reminderDays: 3, followUpOn: "2031-01-16", followUpDue: true,
  sentAt: "2031-01-09T09:49:00.000Z", lastActivityAt: "2031-01-09T09:49:00.000Z", lastReplyKind: null,
  hasNewClientFile: false, conclusion: null, resolution: null, withdrawReason: null,
};
const CHASER = "Just following up on August.";
const REASON = "The client sent nothing for August.";

let available: boolean;
let item: ListItem;
let drafted: (body: { kind: string; text?: string }) => Response | Promise<Response>;
let calls: { method: string; path: string; body: Record<string, unknown> }[];
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

beforeEach(() => {
  available = true;
  item = ITEM;
  calls = [];
  drafted = (body) => json({ text: body.kind === "chaser" ? CHASER : body.kind === "reason" ? REASON : "Please send the August bill." });
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const path = url.split("?")[0];
    const body = typeof init.body === "string" ? JSON.parse(init.body) : {};
    calls.push({ method: init.method ?? "GET", path, body });
    if (path.endsWith("/request-drafts")) return json({ available });
    if (path.endsWith("/draft")) return drafted(body as { kind: string });
    if (path.endsWith("/requests/send")) return json({ requestNumber: 1, emails_queued: 0, email_results: [], warning: null });
    if (path.endsWith("/requests/list")) return json({ items: [item], counts: { review: 1, awaiting: 0, closed: 0 } });
    if (path.endsWith("/thread")) return json({ ask: {}, replies: [] });
    if (path.endsWith("/inquiry")) return json({ notDone: 0, build: { documents: 0, contacts: 0, lines: [] }, track: { groups: [], toCome: 0, inRequests: 0, toCheck: 0 } });
    return json({});
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function Host({ canEdit }: { canEdit: boolean }) {
  const [page, update] = useRequestsPageState(engagementConfig.engagementId);
  return (
    <RequestsPage
      engagement={engagementConfig}
      asks={[{
        id: "ASK-1", type: "missing_document", whatIsNeeded: ITEM.text!, state: "not_yet_sent", history: [], lineNumber: 1, requestNumber: 1,
        source: { origin: "requests_tab", itemLabel: "August gap", facilityName: null, period: null },
        raisedByName: "Dana", raisedByLogin: "dana@example.test", raisedAt: "2031-01-01T09:00:00.000Z",
      } as Ask]}
      store={{ saveAsk: vi.fn(), editAsk: vi.fn(), withdrawAsk: vi.fn(), reopenAsk: vi.fn() }}
      onChanged={() => {}}
      page={page}
      update={update}
      threads={{}}
      onThreadsChange={() => {}}
      openFrom={() => null}
      canEdit={canEdit}
    />
  );
}

async function open(canEdit = true) {
  render(<Host canEdit={canEdit} />);
  fireEvent.click(screen.getByRole("tab", { name: /^Requests/ }));
  await waitFor(() => expect(document.querySelector('[data-request="ASK-1"]')).not.toBeNull());
  fireEvent.click(document.querySelector('[data-request="ASK-1"]')!);
  await screen.findByRole("region", { name: "Request: August gap" });
}
const box = () => screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Chase the client" });
const why = () => screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Why?" });
const drafts = () => calls.filter((c) => c.path.endsWith("/draft"));
const writes = () => calls.filter((c) => c.method !== "GET" && !c.path.endsWith("/draft") && !c.path.endsWith("/sync"));

describe("drafts by Sustentra's AI", () => {
  it("draws nothing and asks nothing when it is not there", async () => {
    available = false;
    await open();
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/request-drafts"))).toBe(true));
    expect(screen.queryByRole("button", { name: "Improve draft" })).toBeNull();
    expect(box().placeholder).toBe("");
    expect(drafts()).toHaveLength(0);
  });

  it("does not ask for someone who only reads", async () => {
    await open(false);
    expect(screen.queryByRole("button", { name: "Improve draft" })).toBeNull();
    expect(calls.some((c) => c.path.endsWith("/request-drafts") || c.path.endsWith("/draft"))).toBe(false);
  });

  it("shows the chaser as grey text, which Tab makes typed text, and sends nothing", async () => {
    await open();
    await waitFor(() => expect(box().placeholder).toBe(CHASER));
    expect(box()).toHaveValue("");
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    fireEvent.keyDown(box(), { key: "Tab" });
    expect(box()).toHaveValue(CHASER);
    expect(screen.getByText("Drafted by Sustentra's AI. Check it, then send.")).toBeInTheDocument();
    expect(drafts()).toHaveLength(1);
    expect(writes()).toHaveLength(0);
  });

  it("improves the typed words, and keeps words typed while it was working", async () => {
    await open();
    await waitFor(() => expect(box().placeholder).toBe(CHASER));
    fireEvent.change(box(), { target: { value: "send aug" } });
    expect(box().placeholder).toBe("");
    fireEvent.click(screen.getByRole("button", { name: "Improve draft" }));
    await waitFor(() => expect(box()).toHaveValue("Please send the August bill."));
    expect(drafts().at(-1)!.body).toEqual({ kind: "improve", text: "send aug" });
    expect(screen.getByText("Improved by Sustentra's AI. Check it, then send.")).toBeInTheDocument();

    let answer: (r: Response) => void = () => {};
    drafted = () => new Promise((done) => (answer = done));
    fireEvent.click(screen.getByRole("button", { name: "Improve draft" }));
    await waitFor(() => expect(drafts()).toHaveLength(3));
    fireEvent.change(box(), { target: { value: "my own words" } });
    answer(json({ text: "Something else." }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Improve draft" })).toBeEnabled());
    expect(box()).toHaveValue("my own words");
    expect(writes()).toHaveLength(0);
  });

  it("says so when a draft is refused, and leaves the words", async () => {
    drafted = () => json({ detail: "draft_unsupported" }, 422);
    await open();
    fireEvent.change(box(), { target: { value: "send aug" } });
    fireEvent.click(await screen.findByRole("button", { name: "Improve draft" }));
    expect(await screen.findByText("Sustentra's AI couldn't answer just now. Try again.")).toBeInTheDocument();
    expect(box()).toHaveValue("send aug");
  });

  it("drops an answer that comes after the unsent draft was sent", async () => {
    item = { ...ITEM, status: "draft", state: "not_yet_sent", followUpDue: false, sentAt: null };
    let answer: (r: Response) => void = () => {};
    drafted = () => new Promise((done) => (answer = done));
    await open();
    fireEvent.click(await screen.findByRole("button", { name: "Improve draft" }));
    await waitFor(() => expect(drafts()).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    const window_ = await screen.findByRole("dialog");
    item = { ...ITEM, lastActivityAt: "2031-01-09T10:00:00.000Z", followUpDue: false };
    fireEvent.click(window_.querySelector<HTMLButtonElement>(".s1-button--pri")!);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(box()).toBeInTheDocument());
    answer(json({ text: "A late answer." }));
    await act(async () => void (await new Promise((r) => setTimeout(r, 20))));
    expect(box()).toHaveValue("");
    expect(screen.queryByRole("textbox", { name: "What is needed" })).toBeNull();
    // Nothing of it was kept: words typed now are not said to be improved.
    fireEvent.change(box(), { target: { value: "Any news?" } });
    expect(screen.queryByText("Improved by Sustentra's AI. Check it, then send.")).toBeNull();
  });

  it("drafts Why? once a result is picked, and says so when closing with it", async () => {
    await open();
    await waitFor(() => expect(box().placeholder).toBe(CHASER));
    expect(drafts().map((c) => c.body.kind)).toEqual(["chaser"]);
    fireEvent.click(screen.getByRole("radio", { name: "No issue" }));
    await waitFor(() => expect(why().placeholder).toBe(REASON));
    expect(screen.getByRole("button", { name: "Close request" })).toBeDisabled();
    fireEvent.keyDown(why(), { key: "Tab" });
    fireEvent.click(screen.getByRole("button", { name: "Close request" }));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ outcome: "no_issue", reason: REASON, reasonDraftedByAi: true });
  });

  it("never puts a draft over a typed reason", async () => {
    await open();
    fireEvent.change(why(), { target: { value: "My reason" } });
    fireEvent.click(screen.getByRole("radio", { name: "No issue" }));
    await waitFor(() => expect(box().placeholder).toBe(CHASER));
    expect(why()).toHaveValue("My reason");
    expect(drafts().map((c) => c.body.kind)).toEqual(["chaser"]);
    fireEvent.click(screen.getByRole("button", { name: "Close request" }));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ outcome: "no_issue", reason: "My reason" });
  });
});
