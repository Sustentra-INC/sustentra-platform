/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { act, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const responses = vi.hoisted(() => ({ byPath: {} as Record<string, unknown> }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => Promise.resolve(responses.byPath[path])),
}));

import { ApiError } from "../../../lib/api";
import type { Comment, CommentTarget, CommentVersions } from "../api/comments";
import { summaryKey } from "../api/comments";
import type { CalculationLine, Recalculation, RecalculationReference } from "../api/recalculation";
import { BackendVerificationResults } from "../components/BackendVerificationResults";
import { NoteButton, NotesContext, type NotesApi } from "../components/Notes";
// The demo backend answers the comment routes as staging does (the api() mock above is for the other screens).
import { demoApi } from "../demo-backend";
import { DEMO_MOVED_NOTE_KEY, demoCommentsSnapshot, setDemoComments } from "../demo-backend/comments";
import { DEMO_USER_ID } from "../demo-backend/requestThreads";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedExaminations } from "../fixtures/verification/resultsDataset";
import type { EngagementConfig } from "../types";
import { examinationKey } from "../utils/verificationTable";
import { useVerificationStore } from "../verification/verificationStore";
import calcLines from "./fixtures/calculationLines.json";
import liveExample from "./fixtures/recalculationLive.json";

const E = "ENG-1";
const BOUNDARY: CommentTarget = { type: "methodology_section", key: "boundary" };
const SOON = { timeout: 5000 };

/** The six routes, through the demo backend (as the app sends them). */
function demoNotesApi(engagementId = E): NotesApi {
  const base = `/engagements/${engagementId}/comments`;
  return {
    list: (t) => demoApi<{ items: Comment[] }>(`${base}?target_type=${t.type}&target_key=${encodeURIComponent(t.key)}`),
    add: (t, body) => demoApi<Comment>(base, { method: "POST", body: { target_type: t.type, target_key: t.key, body } }),
    edit: (id, body) => demoApi<Comment>(`${base}/${id}`, { method: "PATCH", body: { body } }),
    remove: (id) => demoApi<Comment>(`${base}/${id}`, { method: "DELETE" }),
    versions: (id) => demoApi<CommentVersions>(`${base}/${id}/versions`),
  };
}

/** A note by someone else, as the server would hold it. */
function seedOthers(body: string, target = BOUNDARY) {
  const at = "2026-11-28T10:05:00.000Z";
  setDemoComments([
    ...demoCommentsSnapshot(),
    {
      comment: { id: `cmt-other-${body.length}`, engagement_id: E, target_type: target.type, target_key: target.key, body, author_user_id: "user-dana", author_name: "Dana Lee", created_at: at, edited: false, edited_at: null, deleted: false, deleted_at: null, deleted_by: null },
      versions: [{ version: 1, body, created_at: at, created_by: "user-dana" }],
    },
  ]);
}

afterEach(() => setDemoComments(null));

/** The app's part: the summary for the badges, read again after a change. */
function WithNotes({ api: given, isAdmin = false, children }: { api?: NotesApi; isAdmin?: boolean; children: ReactNode }) {
  const [api] = useState<NotesApi>(() => given ?? demoNotesApi());
  const [counts, setCounts] = useState<ReadonlyMap<string, number>>(new Map());
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => void (mounted.current = false);
  }, []);
  const read = useCallback(() => {
    void demoApi<{ items: { target_type: string; target_key: string; count: number }[] }>(`/engagements/${E}/comments/summary`).then(({ items }) => {
      if (mounted.current) setCounts(new Map(items.map((i) => [summaryKey(i), i.count]))); // an answer after the test ended has no page
    });
  }, []);
  useEffect(read, [read]);
  return <NotesContext.Provider value={{ api, counts, me: { userId: DEMO_USER_ID, isAdmin }, onChanged: read }}>{children}</NotesContext.Provider>;
}

const code = (p: Promise<unknown>) => p.then(() => "ok", (e: ApiError) => `${e.status} ${e.detail}`);

describe("the comment routes (demo backend, comments-and-signoff.md)", () => {
  it("adds, dedupes a double post within 10 seconds, edits with a version, deletes as a tombstone", async () => {
    const api = demoNotesApi();
    const first = await api.add(BOUNDARY, "  Check the JV exclusion.  ");
    expect(first).toMatchObject({ body: "Check the JV exclusion.", author_user_id: DEMO_USER_ID, edited: false, deleted: false });
    expect((await api.add(BOUNDARY, "Check the JV exclusion.")).id).toBe(first.id);
    const edited = await api.edit(first.id, "JV excluded: confirmed.");
    expect(edited).toMatchObject({ edited: true, body: "JV excluded: confirmed." });
    expect((await api.versions(first.id)).items.map((v) => [v.version, v.body])).toEqual([
      [1, "Check the JV exclusion."],
      [2, "JV excluded: confirmed."],
    ]);
    const gone = await api.remove(first.id);
    expect(gone).toMatchObject({ deleted: true, body: null });
    expect((await api.versions(first.id)).items.every((v) => v.body === null)).toBe(true);
    const list = await demoApi<{ items: Comment[]; total: number }>(`/engagements/${E}/comments?target_type=methodology_section&target_key=boundary`);
    expect(list).toMatchObject({ total: 0 });
    expect(list.items).toHaveLength(1);
    expect((await demoApi<{ items: unknown[] }>(`/engagements/${E}/comments/summary`)).items).toEqual([]);
  });

  it("starts the demo with its one examination note as a data_point note on a facility card it shows (S-17b)", async () => {
    setDemoComments(null);
    const id = engagementConfig.engagementId;
    const key = DEMO_MOVED_NOTE_KEY;
    // R-404A's facility card, which the demo shows.
    expect(key).toBe(examinationKey("s1-fugitive", "r-404a"));
    expect((await demoApi<{ items: unknown[] }>(`/engagements/${id}/comments/summary`)).items).toEqual([
      { target_type: "data_point", target_key: key, count: 1, latest_created_at: "2026-02-03T15:20:00.000Z" },
    ]);
    const { items } = await demoNotesApi(id).list({ type: "data_point", key });
    // Same author and date, moved the way migration 0054 moves one: its first line marks it.
    expect(items).toEqual([
      expect.objectContaining({
        author_name: "R. Iqbal",
        created_at: "2026-02-03T15:20:00.000Z",
        body: "[Moved from the examination note]\n\nAgreed the service log top-ups to the workbook.",
        edited: false,
      }),
    ]);
    expect(Object.keys(items[0]).sort()).toEqual(
      ["author_name", "author_user_id", "body", "created_at", "deleted", "deleted_at", "deleted_by", "edited", "edited_at", "engagement_id", "id", "target_key", "target_type"]
    );
    // The demo's seeded examination is on the same card, keeps its examiner and carries no note.
    const seeded = seedExaminations[key];
    expect(seeded).toMatchObject({ examinedBy: "R. Iqbal" });
    expect(seeded).not.toHaveProperty("note");
  });

  it("answers the contract's codes", async () => {
    const api = demoNotesApi();
    expect(await code(api.add(BOUNDARY, "   "))).toBe("422 invalid_body");
    expect(await code(api.add({ type: "box" as CommentTarget["type"], key: "x" }, "Hi"))).toBe("422 invalid_target_type");
    expect(await code(api.add({ type: "page", key: "a..b" }, "Hi"))).toBe("422 invalid_target_key");
    seedOthers("Theirs.");
    expect(await code(api.edit("cmt-other-7", "Mine now"))).toBe("403 not_author");
    expect(await code(api.remove("cmt-other-7"))).toBe("403 not_author_or_admin");
    expect(await code(api.edit("nope", "x"))).toBe("404 comment_not_found");
    const mine = await api.add(BOUNDARY, "Mine.");
    await api.remove(mine.id);
    expect(await code(api.edit(mine.id, "again"))).toBe("409 comment_deleted");
  });
});

describe("the note icon and its popover", () => {
  it("shows the author's initials as Setup has them, else from the name (flag 42)", async () => {
    seedOthers("Theirs.");
    const api = demoNotesApi();
    render(
      <WithNotes api={{ ...api, list: async (t) => ({ items: (await api.list(t)).items.map((c) => ({ ...c, author_initials: "DXL" })) }) }}>
        <NoteButton target={BOUNDARY} name="Organizational boundary" />
      </WithNotes>
    );
    fireEvent.click(await screen.findByRole("button", { name: "1 note on Organizational boundary" }, SOON));
    expect(await within(screen.getByRole("dialog")).findByText("DXL", {}, SOON)).toBeInTheDocument();
  });

  it("shows nothing without the app's notes", () => {
    render(<NoteButton target={BOUNDARY} name="Organizational boundary" />);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("says Note beside the icon in a header or a foot, and is the icon alone in a table or on a calculation box", () => {
    render(
      <WithNotes>
        <NoteButton target={{ type: "verification_block", key: "scope1" }} name="Scope 1" />
        <NoteButton target={{ type: "calc_line", key: "a" }} name="Foot" />
        <NoteButton target={{ type: "calc_box", key: "b" }} name="Step 1" />
        <table>
          <tbody>
            <tr>
              <td>
                <NoteButton target={{ type: "calc_line", key: "c" }} name="Row" />
              </td>
            </tr>
          </tbody>
        </table>
      </WithNotes>
    );
    const text = (name: string) => screen.getByRole("button", { name: `Add a note on ${name}` }).textContent;
    expect(["Scope 1", "Foot", "Step 1", "Row"].map(text)).toEqual(["Note", "Note", "", ""]);
  });

  it("adds a note with Cmd+Enter; the count comes from the summary; Escape closes and gives focus back", async () => {
    render(
      <WithNotes>
        <NoteButton target={BOUNDARY} name="Organizational boundary" />
      </WithNotes>
    );
    const icon = screen.getByRole("button", { name: "Add a note on Organizational boundary" });
    expect(icon).toHaveAttribute("title", "Add a note");
    fireEvent.click(icon);
    const pop = screen.getByRole("dialog", { name: "Notes · Organizational boundary" });
    expect(pop).toHaveTextContent("Team only.");
    expect(pop).not.toHaveTextContent("audit file");
    const box = within(pop).getByRole("textbox", { name: "Add a note on Organizational boundary" });
    expect(box).toHaveFocus();
    expect(within(pop).getByRole("button", { name: "Add note" })).toBeDisabled();

    fireEvent.change(box, { target: { value: "Check the JV exclusion." } });
    fireEvent.keyDown(box, { key: "Enter", metaKey: true });
    // Add is off while the note is on its way.
    expect(within(pop).getByRole("button", { name: "Add note" })).toBeDisabled();
    expect(await within(pop).findByText("Check the JV exclusion.", {}, SOON)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("dialog")).toHaveTextContent("M. Osei"), SOON);
    expect(box).toHaveValue("");
    const counted = await screen.findByRole("button", { name: "1 note on Organizational boundary" }, SOON);
    expect(counted).toHaveAttribute("title", "1 note");
    expect(counted).toHaveClass("has-notes");
    expect(counted).toHaveTextContent("1");

    fireEvent.keyDown(pop, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(counted).toHaveFocus();
  }, 20000);

  it("lets the author edit (edited, with earlier versions) and delete after confirming (a tombstone); others only read", async () => {
    const api = demoNotesApi();
    await api.add(BOUNDARY, "Mine.");
    seedOthers("Theirs.");
    render(
      <WithNotes>
        <NoteButton target={BOUNDARY} name="Organizational boundary" />
      </WithNotes>
    );
    fireEvent.click(await screen.findByRole("button", { name: "2 notes on Organizational boundary" }, SOON));
    const pop = screen.getByRole("dialog");
    await waitFor(() => expect(within(pop).getAllByRole("listitem")).toHaveLength(2), SOON);
    // Oldest first: the coworker's note was written before.
    const [theirs, mine] = within(pop).getAllByRole("listitem");
    expect(theirs).toHaveTextContent("Dana Lee");
    expect(within(theirs).queryByRole("button", { name: "Edit" })).toBeNull();
    expect(within(theirs).queryByRole("button", { name: "Delete" })).toBeNull();

    fireEvent.click(within(mine).getByRole("button", { name: "Edit" }));
    fireEvent.change(within(mine).getByRole("textbox", { name: "Edit note" }), { target: { value: "Mine, corrected." } });
    fireEvent.click(within(mine).getByRole("button", { name: "Save" }));
    expect(await within(mine).findByText("· edited", {}, SOON)).toBeInTheDocument();
    expect(within(mine).getByText("Mine, corrected.")).toBeInTheDocument();
    fireEvent.click(within(mine).getByRole("button", { name: "View earlier versions" }));
    const versions = await within(mine).findByRole("list", { name: "Earlier versions" }, SOON);
    expect(versions).toHaveTextContent("Version 1");
    expect(versions).toHaveTextContent("Mine.");
    expect(versions).toHaveTextContent("Version 2");

    fireEvent.click(within(mine).getByRole("button", { name: "Delete" }));
    const confirm = within(mine).getByRole("group", { name: "Delete this note?" });
    fireEvent.click(within(confirm).getByRole("button", { name: "Delete" }));
    expect(await within(pop).findByText("Note deleted.", {}, SOON)).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "1 note on Organizational boundary" }, SOON)).toBeInTheDocument();
  }, 20000);

  it("shows Delete, not Edit, on another person's note to an org admin", async () => {
    seedOthers("Theirs.");
    render(
      <WithNotes isAdmin>
        <NoteButton target={BOUNDARY} name="Organizational boundary" />
      </WithNotes>
    );
    fireEvent.click(await screen.findByRole("button", { name: "1 note on Organizational boundary" }, SOON));
    const note = await screen.findByRole("listitem", {}, SOON);
    expect(within(note).queryByRole("button", { name: "Edit" })).toBeNull();
    expect(within(note).getByRole("button", { name: "Delete" })).toBeInTheDocument();
  });

  it("goes read-only on an archived engagement and keeps the text typed", async () => {
    const archived = new ApiError(409, "engagement_archived", { detail: "engagement_archived" }, null);
    const api = { ...demoNotesApi(), add: vi.fn(() => Promise.reject(archived)) };
    render(
      <WithNotes api={api}>
        <NoteButton target={BOUNDARY} name="Organizational boundary" />
      </WithNotes>
    );
    fireEvent.click(screen.getByRole("button", { name: "Add a note on Organizational boundary" }));
    const pop = screen.getByRole("dialog");
    fireEvent.change(within(pop).getByRole("textbox"), { target: { value: "Keep me." } });
    fireEvent.click(within(pop).getByRole("button", { name: "Add note" }));
    expect(await within(pop).findByText("This engagement is archived: its notes can be read, not changed.", {}, SOON)).toBeInTheDocument();
    expect(within(pop).queryByRole("textbox")).toBeNull();
    expect(pop).toHaveTextContent("This engagement is archived. Notes can be read, not changed.");
  });

  it("keeps the text and says why when the server refuses it", async () => {
    const refused = new ApiError(422, "invalid_body", { detail: "invalid_body" }, null);
    const api = { ...demoNotesApi(), add: vi.fn(() => Promise.reject(refused)) };
    render(
      <WithNotes api={api}>
        <NoteButton target={BOUNDARY} name="Organizational boundary" />
      </WithNotes>
    );
    fireEvent.click(screen.getByRole("button", { name: "Add a note on Organizational boundary" }));
    const pop = screen.getByRole("dialog");
    fireEvent.change(within(pop).getByRole("textbox"), { target: { value: "Too long, say." } });
    fireEvent.click(within(pop).getByRole("button", { name: "Add note" }));
    expect(await within(pop).findByText("A note needs some text, at most 5000 characters.", {}, SOON)).toBeInTheDocument();
    expect(within(pop).getByRole("textbox")).toHaveValue("Too long, say.");
  });
});

describe("notes on Verification", () => {
  const ENGAGEMENT: EngagementConfig = { ...engagementConfig, engagementId: "ENG-1", engagementTeam: [{ name: "Dana", login: "dana" }], signedInLogin: "dana" };
  const REFERENCE: RecalculationReference = {
    dataset: "2025 GHG Emission Factors Hub",
    gwp_sets: ["AR5"],
    egrid_subregions: [],
    stationary_fuels: ["Natural Gas"],
    mobile_fuels: ["Diesel Fuel"],
    reported_data_points: [],
  };

  it("puts an icon on every box, calculation panel and line, and the icon doesn't fold its box", async () => {
    responses.byPath["/engagements/ENG-1/recalculation"] = { ...(liveExample as unknown as Recalculation), engagement_id: "ENG-1", calculation_lines: calcLines as unknown as CalculationLine[] };
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const store = renderHook(() => useVerificationStore()).result;
    render(
      <WithNotes>
        <BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} />
      </WithNotes>
    );
    const scope1 = await screen.findByRole("button", { name: "Add a note on Scope 1" });
    for (const name of ["Scope 2, location-based", "Scope 2, market-based", "Biogenic CO₂"]) {
      expect(screen.getByRole("button", { name: `Add a note on ${name}` })).toBeInTheDocument();
    }
    // A line's notes sit in the row of the panels that keep a lines table (Stationary's are inside its line, at the end).
    const boxes = within(screen.getByRole("region", { name: "Reported vs recomputed" }));
    fireEvent.click(boxes.getAllByRole("button", { name: /^Scope 2.*location-based/i }).find((b) => b.hasAttribute("aria-controls"))!);
    fireEvent.click(boxes.getAllByRole("button", { name: "Electricity" })[0]);
    // The category's own notes are in the panel's header.
    expect(screen.getByRole("button", { name: "Add a note on Scope 2 › Purchased electricity" })).toBeInTheDocument();
    const region = screen.getByRole("region", { name: "Scope 2 › Purchased electricity by line" });
    const lineIcons = within(region).getAllByRole("button", { name: /^Add a note on (?!Scope)/ });
    expect(lineIcons.length).toBeGreaterThan(0);

    const head = scope1.closest(".s1-vw-box__headrow")!.querySelector<HTMLButtonElement>(".s1-vp-foldbtn")!;
    const folded = head.getAttribute("aria-expanded");
    act(() => fireEvent.click(scope1));
    expect(head.getAttribute("aria-expanded")).toBe(folded);
    expect(screen.getByRole("dialog", { name: "Notes · Scope 1" })).toBeInTheDocument();
  });
});
