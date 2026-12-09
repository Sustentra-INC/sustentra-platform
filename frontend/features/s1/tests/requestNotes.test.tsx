/* @vitest-environment jsdom */
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { ApiError } from "../../../lib/api";
import { movedNoteText, summaryKey, type Comment, type CommentTarget, type CommentVersions } from "../api/comments";
import { EvidenceRequests } from "../components/EvidenceRequests";
import { NoteButton, NotesContext, type NotesApi } from "../components/Notes";
import { demoApi } from "../demo-backend";
import { demoCommentsSnapshot, setDemoComments } from "../demo-backend/comments";
import { setDemoRequests } from "../demo-backend/requestsTree";
import { DEMO_USER_ID } from "../demo-backend/requestThreads";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import type { Ask } from "../types/requests";
import { demoThreadApi, demoTreeApi, resetDemoReplies } from "./demoRequestTree";

/** S-20 Part A: team-only Notes on a request (DA-1), the same Notes as everywhere else, and the moved-note label. */

const E = engagementConfig.engagementId;
const [SCAN, KENT] = seedAsks; // requested (with the seeded client reply) and not yet sent
const SOON = { timeout: 5000 };

/** The comment routes through the demo backend, each call kept. */
function demoNotesApi() {
  const base = `/engagements/${E}/comments`;
  const added: CommentTarget[] = [];
  const api: NotesApi = {
    list: (t) => demoApi<{ items: Comment[] }>(`${base}?target_type=${t.type}&target_key=${encodeURIComponent(t.key)}`),
    add: (t, body) => {
      added.push(t);
      return demoApi<Comment>(base, { method: "POST", body: { target_type: t.type, target_key: t.key, body } });
    },
    edit: (id, body) => demoApi<Comment>(`${base}/${id}`, { method: "PATCH", body: { body } }),
    remove: (id) => demoApi<Comment>(`${base}/${id}`, { method: "DELETE" }),
    versions: (id) => demoApi<CommentVersions>(`${base}/${id}/versions`),
  };
  return { api, added };
}

/** The app's part: the summary read for the badges, and again after a note change. */
function WithNotes({ api, onSummary, children }: { api: NotesApi; onSummary?: () => void; children: ReactNode }) {
  const [counts, setCounts] = useState<ReadonlyMap<string, number>>(new Map());
  const read = useCallback(() => {
    onSummary?.();
    void demoApi<{ items: { target_type: string; target_key: string; count: number }[] }>(`/engagements/${E}/comments/summary`).then(({ items }) =>
      setCounts(new Map(items.map((i) => [summaryKey(i), i.count])))
    );
  }, [onSummary]);
  useEffect(read, [read]);
  return <NotesContext.Provider value={{ api, counts, me: { userId: DEMO_USER_ID, isAdmin: false }, onChanged: read }}>{children}</NotesContext.Provider>;
}

function setup(asks: Ask[] = seedAsks) {
  const notes = demoNotesApi();
  const summaries = vi.fn();
  const threads = demoThreadApi();
  setDemoRequests(asks, {});
  render(
    <WithNotes api={notes.api} onSummary={summaries}>
      <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks })).api}
        threadApi={threads.api}
        myUserId={DEMO_USER_ID}
        engagement={engagementConfig}
        asks={asks}
        coverage={{ rules: [] }}
        onSaveAsk={vi.fn()}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onReopen={vi.fn()}
        onOpenSource={vi.fn()}
      />
    </WithNotes>
  );
  return { ...notes, summaries };
}

// The request's own title carries the full text on hover; its second line says the document.
const row = (file: string) =>
  [...document.querySelectorAll("tr.s1-req-row")].find(
    (r) => r.textContent?.includes(file) || r.querySelector("[data-thread-for]")?.getAttribute("title")?.includes(file)
  ) as HTMLElement;
const thread = (file: string) => screen.getByRole("region", { name: `Thread: ${file}` });
const openThread = (file: string) => fireEvent.click(row(file).querySelector("[data-thread-for]")!);
const seedNote = (key: string, body: string, id = "cmt-req-1") => {
  const at = "2026-11-28T10:05:00.000Z";
  setDemoComments([
    ...demoCommentsSnapshot(),
    {
      comment: { id, engagement_id: E, target_type: "request", target_key: key, body, author_user_id: DEMO_USER_ID, author_name: "M. Osei", created_at: at, edited: false, edited_at: null, deleted: false, deleted_at: null, deleted_by: null },
      versions: [{ version: 1, body, created_at: at, created_by: DEMO_USER_ID }],
    },
  ]);
};

beforeEach(() => {
  resetDemoReplies();
  setDemoComments(null);
});
afterEach(() => {
  setDemoComments(null);
  setDemoRequests([], {});
});

describe("Notes on a request", () => {
  it("sits in the request's own header in the thread, named by the request, and posts with the request target", async () => {
    const { added } = setup();
    openThread("scan_0417.pdf");
    const first = within(thread("scan_0417.pdf")).getAllByRole("listitem")[0];
    const button = within(first).getByRole("button", { name: `Add a note on ${SCAN.whatIsNeeded}` });
    fireEvent.click(button);
    const pop = await screen.findByRole("dialog", { name: `Notes · ${SCAN.whatIsNeeded}` });
    fireEvent.change(within(pop).getByRole("textbox", { name: `Add a note on ${SCAN.whatIsNeeded}` }), { target: { value: "Chase Dana on Friday." } });
    fireEvent.click(within(pop).getByRole("button", { name: "Add note" }));
    await waitFor(() => expect(within(pop).getByRole("list", { name: "Notes" })).toHaveTextContent("Chase Dana on Friday."), SOON);
    expect(added).toEqual([{ type: "request", key: SCAN.id }]);
  });

  it("shows its badge from the comments summary, read again after a note change; nothing enters the thread", async () => {
    seedNote(SCAN.id, "First note.");
    const { summaries } = setup();
    openThread("scan_0417.pdf");
    const t = thread("scan_0417.pdf");
    const button = await within(t).findByRole("button", { name: `1 note on ${SCAN.whatIsNeeded}` }, SOON);
    const before = summaries.mock.calls.length;
    const messages = within(t).getAllByRole("listitem").length;
    fireEvent.click(button);
    const pop = await screen.findByRole("dialog", { name: `Notes · ${SCAN.whatIsNeeded}` });
    fireEvent.change(within(pop).getByRole("textbox", { name: `Add a note on ${SCAN.whatIsNeeded}` }), { target: { value: "Second note." } });
    fireEvent.click(within(pop).getByRole("button", { name: "Add note" }));
    await within(t).findByRole("button", { name: `2 notes on ${SCAN.whatIsNeeded}` }, SOON);
    expect(summaries.mock.calls.length).toBeGreaterThan(before);
    // The thread is unchanged: no note, no reply, the same status.
    expect(within(t).getAllByRole("listitem")).toHaveLength(messages);
    expect(t).not.toHaveTextContent("Second note.");
    expect(row("scan_0417.pdf").querySelector(".s1-req-state__label")).toHaveTextContent("Awaiting your review");
  });

  it("takes a note on a request not yet sent, too", async () => {
    const { added } = setup();
    openThread("kent_gas_sep_2025.pdf");
    fireEvent.click(within(thread("kent_gas_sep_2025.pdf")).getByRole("button", { name: `Add a note on ${KENT.whatIsNeeded}` }));
    const pop = await screen.findByRole("dialog", { name: `Notes · ${KENT.whatIsNeeded}` });
    fireEvent.change(within(pop).getByRole("textbox"), { target: { value: "Wait for the September bill." } });
    fireEvent.click(within(pop).getByRole("button", { name: "Add note" }));
    await waitFor(() => expect(within(pop).getByRole("list", { name: "Notes" })).toHaveTextContent("Wait for the September bill."), SOON);
    expect(added).toEqual([{ type: "request", key: KENT.id }]);
  });
});

describe("the Notes popover's helper line", () => {
  function Popover({ target }: { target: CommentTarget }) {
    const [api] = useState(() => demoNotesApi().api);
    return (
      <WithNotes api={api}>
        <NoteButton target={target} name="Item" />
      </WithNotes>
    );
  }
  it("says the client never sees a request's notes, and only on a request", async () => {
    setDemoRequests(seedAsks, {});
    const { unmount } = render(<Popover target={{ type: "request", key: SCAN.id }} />);
    fireEvent.click(screen.getByRole("button", { name: "Add a note on Item" }));
    expect(await screen.findByRole("dialog", { name: "Notes · Item" })).toHaveTextContent("Team only. The client never sees these.");
    unmount();
    render(<Popover target={{ type: "methodology_section", key: "boundary" }} />);
    fireEvent.click(screen.getByRole("button", { name: "Add a note on Item" }));
    const pop = await screen.findByRole("dialog", { name: "Notes · Item" });
    expect(pop).toHaveTextContent("Team only.");
    expect(pop).not.toHaveTextContent("The client never sees these.");
  });
});

describe("a moved examination note", () => {
  const MOVED = "[Moved from the examination note]\n\nAgreed the service log top-ups to the workbook.";

  it("is recognised by its exact first line only", () => {
    expect(movedNoteText(MOVED)).toBe("Agreed the service log top-ups to the workbook.");
    expect(movedNoteText("Moved from the examination note: a note")).toBeNull();
    expect(movedNoteText(" [Moved from the examination note]\n\nx")).toBeNull();
    expect(movedNoteText(null)).toBeNull();
  });

  it("shows a small muted label, then its text; an edit starts from the whole body, prefix included", async () => {
    setDemoRequests(seedAsks, {});
    seedNote(SCAN.id, MOVED, "cmt-moved");
    function Page() {
      const [api] = useState(() => demoNotesApi().api);
      return (
        <WithNotes api={api}>
          <NoteButton target={{ type: "request", key: SCAN.id }} name="Item" />
        </WithNotes>
      );
    }
    render(<Page />);
    fireEvent.click(await screen.findByRole("button", { name: "1 note on Item" }, SOON));
    const pop = await screen.findByRole("dialog", { name: "Notes · Item" });
    const note = await within(pop).findByRole("listitem");
    const label = within(note).getByText("Moved from examination note");
    expect(label).toHaveClass("s1-muted");
    expect(within(note).getByText("Agreed the service log top-ups to the workbook.")).toHaveClass("s1-notepop__textline");
    expect(note).not.toHaveTextContent("[Moved from the examination note]");
    fireEvent.click(within(note).getByRole("button", { name: "Edit" }));
    expect(within(note).getByRole("textbox", { name: "Edit note" })).toHaveValue(MOVED);
  });
});

describe("the demo backend's request notes (comments-and-signoff.md, DA-1)", () => {
  const base = `/engagements/${E}/comments`;
  const add = (key: string) => demoApi<Comment>(base, { method: "POST", body: { target_type: "request", target_key: key, body: "Team only." } });
  const code = (p: Promise<unknown>) => p.then(() => "ok", (e: ApiError) => `${e.status} ${e.detail}`);

  it("takes a note on a request in any state, and answers 404 request_not_found for an unknown or impossible id", async () => {
    const withdrawn: Ask = { ...SCAN, id: "ASK-W", state: "withdrawn" };
    const resolved: Ask = { ...SCAN, id: "ASK-R", state: "resolved", resolution: { at: "2025-09-20T10:00:00Z", by: "M. Osei", link: null, note: null } };
    setDemoRequests([SCAN, KENT, withdrawn, resolved], {});
    for (const id of [SCAN.id, KENT.id, "ASK-W", "ASK-R"]) expect(await add(id)).toMatchObject({ target_type: "request", target_key: id });
    expect(await code(add("ASK-NONE"))).toBe("404 request_not_found");
    expect(await code(add("-x"))).toBe("404 request_not_found");
    expect(await code(add("ASK..1"))).toBe("422 invalid_target_key");
    const { items } = await demoApi<{ items: { target_type: string; target_key: string; count: number }[] }>(`${base}/summary`);
    expect(items).toContainEqual(expect.objectContaining({ target_type: "request", target_key: SCAN.id, count: 1 }));
    const list = await demoApi<{ items: Comment[] }>(`${base}?target_type=request&target_key=${KENT.id}`);
    expect(list.items.map((c) => c.body)).toEqual(["Team only."]);
  });
});
