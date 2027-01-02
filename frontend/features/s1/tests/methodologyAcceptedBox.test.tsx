/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mock = vi.hoisted(() => ({ data: null as unknown, after: null as unknown }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  // A write answers, and the next read gives what the server holds after it.
  api: vi.fn((_path: string, options?: { method?: string }) => {
    if (!options?.method) return Promise.resolve(mock.data);
    mock.data = mock.after;
    return Promise.resolve({ accepted: [], skipped: [], fields: [] });
  }),
}));

import { api } from "../../../lib/api";
import { BackendMethodologyReview, boxAcceptance } from "../components/BackendMethodologyReview";
import type { MethodologyRecord } from "../api/methodologyReview";
import { formatStampTime } from "../document-panel/stamp";

/** PRO-45 (Claire, 17 Dec): an accepted box is in the done colour; an edit in it switches it back. PRO-159: its button is "Undo accept". */

const by = { name: "M. Osei", login: "mosei" };
const at = "2026-12-17T10:00:00Z";
const accepted = (value: unknown, edited = false) => ({ status: "accepted", value, by, at, accepted: { by, at }, ...(edited ? { edited: true } : {}) });
const edited = (value: unknown) => ({ status: "edited", edited: true, value, by, at });
const suggestion = (value: unknown) => ({ value, quote: null, document_id: "d1", file_name: "GHG report.pdf", source_reference: null, origin: "ai", request_id: "r", suggested_at: at });

type Line = { decision?: unknown; suggestion?: unknown; issue?: unknown };
/** One box, "Base year and recalculation" or "GWP source", with the lines given. */
function page(lines: Record<string, Line>) {
  const gwp = "gwp" in lines;
  const [box, label] = gwp ? ["gwp", "GWP source"] : ["base_year", "Base year and recalculation"];
  const names: Record<string, string> = { "base_year:year": "Base year", "base_year:policy": "Recalculation policy", gwp: "GWP set" };
  return {
    ai: { enabled: true, reason_code: null, reason: null },
    groups: [{ group: box, label }],
    row_groups: [],
    boxes: [{ box, label, field_ids: Object.keys(lines), row_groups: [], shown: true, notes_key: box, request_key: `box:${box}` }],
    unplaced_notes: [],
    catalog: Object.keys(lines).map((id) => ({ field_id: id, group: box, group_label: label, box, label: names[id], kind: id === "gwp" ? "gwp" : id === "base_year:year" ? "year" : "text", user_added: false, required: true })),
    fields: Object.entries(lines).map(([id, l]) => ({ field_id: id, shown: true, suggestion: null, decision: null, history: [], ...l })),
  };
}

const BOX = "Base year and recalculation";
const card = (label = BOX) => screen.getByRole("region", { name: label });
const shows = (word: "Accept" | "Undo accept", label = BOX) => within(card(label)).findByRole("button", { name: `${word}: ${label}` });

async function open(data: unknown, label = BOX) {
  mock.data = data;
  render(<BackendMethodologyReview engagementId="e1" onOpenDocument={vi.fn()} />);
  await screen.findByRole("region", { name: label });
}

beforeEach(() => vi.mocked(api).mockClear());
afterEach(cleanup);

describe("an accepted Methodology box (PRO-45)", () => {
  it("reads Undo accept after Accept, switches back on an edit, and again after the next Accept", async () => {
    await open(page({ "base_year:year": { suggestion: suggestion(2019) }, "base_year:policy": { suggestion: suggestion("Five percent") } }));
    expect(await shows("Accept")).toBeEnabled();
    expect(card()).not.toHaveClass("is-accepted");

    mock.after = page({ "base_year:year": { decision: accepted(2019) }, "base_year:policy": { decision: accepted("Five percent") } });
    fireEvent.click(await shows("Accept"));
    const done = await shows("Undo accept");
    expect(done).toBeEnabled();
    expect(done).toHaveTextContent(/^Undo accept$/);
    expect(card()).toHaveClass("is-accepted");

    mock.after = page({ "base_year:year": { decision: edited(2020) }, "base_year:policy": { decision: accepted("Five percent") } });
    fireEvent.click(within(card()).getByText("2019"));
    const input = await within(card()).findByRole("spinbutton");
    fireEvent.change(input, { target: { value: "2020" } });
    fireEvent.click(within(card()).getByRole("button", { name: /^Save/ }));
    await waitFor(() => expect(card()).not.toHaveClass("is-accepted"));
    const again = await shows("Accept");
    await waitFor(() => expect(again).toBeEnabled());
    expect(again).toHaveTextContent(/^Accept$/);
    expect(within(card()).getByText("Edited")).toBeInTheDocument();

    mock.after = page({ "base_year:year": { decision: accepted(2020, true) }, "base_year:policy": { decision: accepted("Five percent") } });
    fireEvent.click(again);
    expect(await shows("Undo accept")).toBeEnabled();
    expect(card()).toHaveClass("is-accepted");
    expect(within(card()).getByText("Edited")).toBeInTheDocument();
  });

  it("Undo accept sends the box as this page read it, and the box is back on Accept", async () => {
    const data = page({ "base_year:year": { decision: accepted(2019) } });
    await open({ ...data, boxes: [{ ...data.boxes[0], version: "v-1" }] });
    mock.after = page({ "base_year:year": { suggestion: suggestion(2019) } });
    fireEvent.click(await shows("Undo accept"));
    expect(await shows("Accept")).toBeEnabled();
    expect(api).toHaveBeenCalledWith("/engagements/e1/methodology-review/boxes/base_year/undo-accept", { method: "POST", body: { version: "v-1" } });
    expect(card()).not.toHaveClass("is-accepted");
  });

  it("is not accepted while an issue is open, even on an accepted line", async () => {
    const issue = { code: "not_100_year", message: "The horizon is 20-year.", resolved: false, resolved_by: null, resolved_at: null };
    await open(page({ gwp: { decision: accepted({ set: "AR5", horizon: "20-year" }), issue } }), "GWP source");
    expect(await shows("Accept", "GWP source")).toBeDisabled();
    expect(card("GWP source")).not.toHaveClass("is-accepted");
  });

  it("is not accepted while only some lines are: a suggestion on another line still waits", async () => {
    await open(page({ "base_year:year": { decision: accepted(2019) }, "base_year:policy": { suggestion: suggestion("Five percent") } }));
    expect(await shows("Accept")).toBeEnabled();
    expect(card()).not.toHaveClass("is-accepted");
  });

  it("has its buttons at the top of the box, before its lines, also when folded (PRO-171)", async () => {
    await open(page({ "base_year:year": { decision: accepted(2019) } }));
    const button = await shows("Undo accept");
    expect(button.closest(".s1-mb-boxhead")).not.toBeNull();
    expect(button.compareDocumentPosition(card().querySelector(".s1-mr-card__body")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(within(card()).getByRole("button", { name: BOX }));
    expect(await shows("Undo accept")).toBeInTheDocument();
  });

  const alice = { by: { name: "Alice Ng", login: "alice@example.com" }, at: "2026-12-30T09:00:00Z" };
  const bob = { name: "Bob Byrne", login: "bob@example.com" };
  const carol = { by: { name: "Carol Cruz", login: "carol@example.com" }, at: "2026-12-30T11:00:00Z" };
  const acceptedBy = (who: typeof alice, changed = who) => ({ status: "accepted", value: "v", ...changed, accepted: who });
  const stampText = async (lines: Record<string, Line>) => {
    cleanup();
    await open(page(lines));
    return card().querySelector(".s1-mb-boxhead .s1-dp-stamp")?.textContent ?? null;
  };
  const says = (initials: string, when: string) => `Accepted by ${initials} · ${formatStampTime(when)}`;

  it("says who accepted it and when, from its latest Accept, and nothing while it waits (PRO-172)", async () => {
    expect(await stampText({ "base_year:year": { decision: acceptedBy(alice) }, "base_year:policy": { decision: acceptedBy(carol) } })).toBe(says("CC", carol.at));
    expect(card().textContent).not.toContain("carol@example.com");
    expect(await stampText({ "base_year:year": { decision: acceptedBy(alice) }, "base_year:policy": { suggestion: suggestion("Five percent") } })).toBeNull();
  });

  it("names who accepted, not who reverted, also after two reverts past a later Accept", async () => {
    const reverted = acceptedBy(alice, { by: bob, at: "2026-12-30T13:00:00Z" });
    const history = [{ action: "accept", ...alice }, { action: "edit", by: bob, at: "2026-12-30T10:00:00Z" }, { action: "accept", ...carol }, { action: "revert", by: bob, at: "2026-12-30T12:00:00Z" }, { action: "revert", by: bob, at: "2026-12-30T13:00:00Z" }];
    expect(await stampText({ "base_year:year": { decision: reverted, history } as Line })).toBe(says("AN", alice.at));
  });

  it("names nobody where a Revert leaves a line unaccepted, or the person was not kept", async () => {
    expect(await stampText({ "base_year:year": { decision: { status: "edited", edited: true, value: 2020, by: bob, at: carol.at } } })).toBeNull();
    expect(await stampText({ "base_year:year": { decision: { status: "accepted", value: 2019, by: bob, at: carol.at } } })).toBeNull();
    // a line with no person kept, changed after the latest one that has: which Accept was last is not known
    expect(await stampText({ "base_year:year": { decision: acceptedBy(alice) }, "base_year:policy": { decision: { status: "accepted", value: "v", by: bob, at: carol.at } } })).toBeNull();
    // changed before it: the kept Accept is the latest
    expect(await stampText({ "base_year:year": { decision: acceptedBy(carol) }, "base_year:policy": { decision: { status: "accepted", value: "v", by: bob, at } } })).toBe(says("CC", carol.at));
  });

  it("gives the full name behind the stamp's initials, on hover and to screen readers", async () => {
    await open(page({ "base_year:year": { decision: acceptedBy(alice) } }));
    const initials = within(card().querySelector<HTMLElement>(".s1-mb-boxhead .s1-dp-stamp")!).getByRole("img", { name: "Alice Ng" });
    expect(initials).toHaveTextContent(/^AN$/);
    expect(initials).toHaveAttribute("title", "Alice Ng");
  });

  // On this page a line says who in the hover of its "Edited" mark (an edit that has been accepted again).
  const tipOf = () => within(card().querySelector<HTMLElement>(".s1-mr-card__body")!).getByText("Edited").getAttribute("title");
  const reverted = { action: "revert", by: bob, at: "2026-12-30T13:00:00Z" };
  const moved = { status: "accepted", value: 2019, edited: true, by: bob, at: reverted.at };

  it("names who accepted on the line's hover after a Revert, as the box does", async () => {
    await open(page({ "base_year:year": { decision: { ...moved, accepted: alice }, history: [reverted] } as Line }));
    expect(tipOf()).toContain("Edited · Accepted by Alice Ng · ");
    expect(tipOf()).not.toContain("Bob");
  });

  it("names nobody on the line's hover where a Revert came last and no Accept was kept", async () => {
    await open(page({ "base_year:year": { decision: moved, history: [reverted] } as Line }));
    expect(tipOf()).toBe("Edited · Accepted by a reviewer");
  });

  it("keeps the person on an older accept with no Revert since", async () => {
    await open(page({ "base_year:year": { decision: { ...moved, at }, history: [{ action: "accept", by: bob, at }] } as Line }));
    expect(tipOf()).toContain("Edited · Accepted by Bob Byrne · ");
  });

  it("names whoever accepted again after an Undo accept", async () => {
    expect(await stampText({ "base_year:year": { decision: acceptedBy(carol), history: [{ action: "accept", ...alice }, { action: "accept", ...carol }] } as Line })).toBe(says("CC", carol.at));
  });

  it("never takes the name from an entity row, which no screen draws", () => {
    const line = { fieldId: "base_year:year", decision: acceptedBy(alice) } as unknown as MethodologyRecord;
    const row = { fieldId: "entity:ab12cd34", decision: acceptedBy(carol) } as unknown as MethodologyRecord;
    expect(boxAcceptance([line, row])).toEqual(alice);
  });

  it("takes the facility list's Accept where that is later, and names nobody for one with no name stored", () => {
    const lines = [{ fieldId: "reporting_period", decision: accepted(2019) } as unknown as MethodologyRecord];
    const list = { approach: "Operational Control", state: "accepted" as const, rows: [], acceptedAt: "2026-12-30T10:00:00Z" };
    expect(boxAcceptance(lines, { ...list, acceptedBy: { name: "Sky Cheng", login: "s" } })).toEqual({ by: { name: "Sky Cheng", login: "s" }, at: list.acceptedAt });
    expect(boxAcceptance(lines, list)).toBeNull();
    expect(boxAcceptance(lines, { ...list, acceptedAt: at })).toEqual({ by, at });
  });

  it("ignores a line with no value, and a box with no value at all stays on Accept", async () => {
    await open(page({ "base_year:year": { decision: accepted(2019) }, "base_year:policy": {} }));
    expect(await shows("Undo accept")).toBeEnabled();
    cleanup();
    await open(page({ "base_year:year": {}, "base_year:policy": {} }));
    expect(await shows("Accept")).toBeEnabled();
    expect(card()).not.toHaveClass("is-accepted");
  });
});
