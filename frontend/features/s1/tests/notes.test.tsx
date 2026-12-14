/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { useState, type ReactNode } from "react";
import { act, fireEvent, render, renderHook, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const responses = vi.hoisted(() => ({ byPath: {} as Record<string, unknown> }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => Promise.resolve(responses.byPath[path])),
}));

import type { CalculationLine, Recalculation, RecalculationReference } from "../api/recalculation";
import { BackendVerificationResults } from "../components/BackendVerificationResults";
import { NoteButton, NotesContext } from "../components/Notes";
import { engagementConfig } from "../fixtures/engagementConfig";
import { addNote, deleteNote, editNote, isAuthor, targetId, visibleNotes, type NoteAuthor, type NoteThreads } from "../notes/notes";
import type { EngagementConfig } from "../types";
import { useVerificationStore } from "../verification/verificationStore";
import calcLines from "./fixtures/calculationLines.json";
import liveExample from "./fixtures/recalculationLive.json";

const ME: NoteAuthor = { name: "M. Osei", initials: "MO", login: "mosei" };
const COWORKER: NoteAuthor = { name: "Dana Lee", initials: "DL", login: "dana" };
const BOUNDARY = { screen: "methodology" as const, key: "group:boundary" };

describe("the notes record", () => {
  it("keeps every earlier text when a note is edited, and a deleted note on record", () => {
    let threads: NoteThreads = addNote({}, BOUNDARY, ME, "  Check the JV exclusion.  ", "2026-11-28T10:00:00Z");
    threads = addNote(threads, BOUNDARY, COWORKER, "Agreed.", "2026-11-28T10:05:00Z");
    const [first] = visibleNotes(threads, BOUNDARY);
    expect(first).toMatchObject({ text: "Check the JV exclusion.", history: [] });

    threads = editNote(threads, BOUNDARY, first.id, "JV excluded: confirmed.", "2026-11-28T11:00:00Z");
    threads = editNote(threads, BOUNDARY, first.id, "JV excluded: confirmed in writing.", "2026-11-28T12:00:00Z");
    expect(visibleNotes(threads, BOUNDARY)[0]).toMatchObject({
      text: "JV excluded: confirmed in writing.",
      editedAt: "2026-11-28T12:00:00Z",
      history: [
        { text: "Check the JV exclusion.", at: "2026-11-28T10:00:00Z" },
        { text: "JV excluded: confirmed.", at: "2026-11-28T11:00:00Z" },
      ],
    });

    threads = deleteNote(threads, BOUNDARY, first.id, "2026-11-28T13:00:00Z");
    expect(visibleNotes(threads, BOUNDARY).map((n) => n.text)).toEqual(["Agreed."]);
    expect(threads[targetId(BOUNDARY)]).toHaveLength(2);
    expect(threads[targetId(BOUNDARY)][0].deletedAt).toBe("2026-11-28T13:00:00Z");
  });

  it("lets only the author change a note", () => {
    const [note] = visibleNotes(addNote({}, BOUNDARY, ME, "Mine."), BOUNDARY);
    expect(isAuthor(note, ME)).toBe(true);
    expect(isAuthor(note, COWORKER)).toBe(false);
  });
});

function WithNotes({ initial = {}, children }: { initial?: NoteThreads; children: ReactNode }) {
  const [threads, setThreads] = useState<NoteThreads>(initial);
  return <NotesContext.Provider value={{ threads, me: ME, onChange: (update) => setThreads(update) }}>{children}</NotesContext.Provider>;
}

describe("the note icon and its popover", () => {
  it("shows nothing without the app's notes", () => {
    render(<NoteButton target={BOUNDARY} name="Organizational boundary" />);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("adds a note with Cmd+Enter, then shows the count; Escape closes and gives focus back", () => {
    render(
      <WithNotes>
        <NoteButton target={BOUNDARY} name="Organizational boundary" />
      </WithNotes>
    );
    const icon = screen.getByRole("button", { name: "Add an internal note on Organizational boundary" });
    expect(icon).toHaveAttribute("title", "Add an internal note");
    fireEvent.click(icon);
    const pop = screen.getByRole("dialog", { name: "Internal notes · Organizational boundary" });
    expect(pop).toHaveTextContent("Team only. Not included in the audit file.");
    const box = within(pop).getByRole("textbox", { name: "Add an internal note on Organizational boundary" });
    expect(box).toHaveFocus();
    expect(within(pop).getByRole("button", { name: "Add note" })).toBeDisabled();

    fireEvent.change(box, { target: { value: "Check the JV exclusion." } });
    fireEvent.keyDown(box, { key: "Enter", metaKey: true });
    expect(within(pop).getByText("Check the JV exclusion.")).toBeInTheDocument();
    expect(within(pop).getByText("M. Osei")).toBeInTheDocument();
    expect(box).toHaveValue("");
    const counted = screen.getByRole("button", { name: "1 internal note on Organizational boundary" });
    expect(counted).toHaveAttribute("title", "1 internal note");
    expect(counted).toHaveClass("has-notes");
    expect(counted).toHaveTextContent("1");

    fireEvent.keyDown(pop, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(counted).toHaveFocus();
  });

  it("lets the author edit (marked edited) and delete after confirming; others only read", () => {
    let seed = addNote({}, BOUNDARY, ME, "Mine.", "2026-11-28T10:00:00Z");
    seed = addNote(seed, BOUNDARY, COWORKER, "Theirs.", "2026-11-28T10:05:00Z");
    render(
      <WithNotes initial={seed}>
        <NoteButton target={BOUNDARY} name="Organizational boundary" />
      </WithNotes>
    );
    fireEvent.click(screen.getByRole("button", { name: "2 internal notes on Organizational boundary" }));
    const pop = screen.getByRole("dialog");
    const [mine, theirs] = within(pop).getAllByRole("listitem");
    expect(within(theirs).queryByRole("button", { name: "Edit" })).toBeNull();
    expect(within(theirs).queryByRole("button", { name: "Delete" })).toBeNull();

    fireEvent.click(within(mine).getByRole("button", { name: "Edit" }));
    fireEvent.change(within(mine).getByRole("textbox", { name: "Edit internal note" }), { target: { value: "Mine, corrected." } });
    fireEvent.click(within(mine).getByRole("button", { name: "Save" }));
    expect(within(mine).getByText("Mine, corrected.")).toBeInTheDocument();
    expect(within(mine).getByText("· edited")).toBeInTheDocument();

    fireEvent.click(within(mine).getByRole("button", { name: "Delete" }));
    const confirm = within(mine).getByRole("group", { name: "Delete this note?" });
    fireEvent.click(within(confirm).getByRole("button", { name: "Delete" }));
    expect(within(pop).getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "1 internal note on Organizational boundary" })).toBeInTheDocument();
  });
});

describe("notes on Verification", () => {
  const ENGAGEMENT: EngagementConfig = { ...engagementConfig, engagementId: "ENG-1", engagementTeam: [{ name: "Dana", login: "dana" }], signedInLogin: "dana" };
  const REFERENCE: RecalculationReference = {
    dataset: "EPA GHG Emission Factors Hub 2025",
    gwp_sets: ["AR5"],
    default_gwp_set: "AR5",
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
    const scope1 = await screen.findByRole("button", { name: "Add an internal note on Scope 1" });
    for (const name of ["Scope 2, location-based", "Scope 2, market-based", "Biogenic CO₂"]) {
      expect(screen.getByRole("button", { name: `Add an internal note on ${name}` })).toBeInTheDocument();
    }
    fireEvent.click((await screen.findByText("Stationary combustion", { selector: ".s1-vw-cat" })).closest("tr")!);
    // An opened line carries a Notes button on each of its boxes and one at its foot.
    const region = screen.getByRole("region", { name: "Calculation by line" });
    fireEvent.click(within(region).getByRole("button", { name: /Kent Cannery/ }));
    expect(within(region).getAllByRole("button", { name: /^Add an internal note on Natural gas · Kent Cannery/ })).toHaveLength(6);
    const lineIcons = within(region).getAllByRole("button", { name: /^Add an internal note on (?!Scope)/ });
    expect(lineIcons.length).toBeGreaterThan(0);

    const head = scope1.parentElement!.querySelector<HTMLButtonElement>(".s1-vw-box__head")!;
    const folded = head.getAttribute("aria-expanded");
    act(() => fireEvent.click(scope1));
    expect(head.getAttribute("aria-expanded")).toBe(folded);
    expect(screen.getByRole("dialog", { name: "Internal notes · Scope 1" })).toBeInTheDocument();
  });
});
