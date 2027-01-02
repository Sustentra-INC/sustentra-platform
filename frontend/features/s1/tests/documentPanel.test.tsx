/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// The page's words come from pdf.js, which needs a real browser: here every page is a scan.
vi.mock("../document-panel/pdfText", () => ({ pageWords: async () => [] }));

import { DocumentPanel, DocumentReview, type LeaveGuard } from "../document-panel/DocumentPanel";
import { TypedGuard } from "../document-panel/leave";
import type { DocumentRecord, RecordAnswer } from "../document-panel/recordClient";
import { ExtractionReview } from "../components/ExtractionReview";
import { engagementConfig } from "../fixtures/engagementConfig";
import { ApiError } from "../../../lib/api";
import { clearKeptEdits } from "../document-panel/useDocumentRecord";
import type { ReviewValue } from "../types/review";
import { said } from "./said";

/**
 * The document panel over a server that keeps one record per document as the real one does: it un-accepts on an edit,
 * refuses an incomplete Accept, and refuses a version that is not the document's (PRO-100 to PRO-103, PRO-124).
 */

const RECORD: DocumentRecord = {
  fuel: "Natural gas", date_kind: "period", period_start: "2024-01-03", period_end: "2024-02-01", date: null, fuel_location: null, period_location: null, date_location: null,
  quantity: { number: 1284, unit: "therm", number_location: null, unit_location: null }, quantity_second: null, other_values: [], description: null,
  reference: [{ id: "ref-account_number", label: "Account number", value: "88-1", location: null }],
};
const FIELDS: RecordAnswer["fields"] = {
  category: "stationary", quantity_label: "Fuel quantity", quantity_second_label: "Fuel quantity (second unit)", level2: true, reference_labels: [],
  add_a_value: [
    { type: "quantity_second", label: "Fuel quantity (second unit)", has_unit: true },
    { type: "heat_content", label: "Heat content (HHV)", has_unit: true },
    { type: "other_value", label: "Other value", has_unit: false },
  ],
};

const server = {
  record: RECORD as DocumentRecord,
  accepted: null as RecordAnswer["accepted"],
  byValues: null as RecordAnswer["accepted"],
  version: "1",
  secondInMain: false,
  fields: FIELDS,
  others: [] as number[],
  gap: null as RecordAnswer["quantity_gap"],
  /** Answers the next call of a kind with this instead. */
  refuse: {} as Partial<Record<"GET" | "PUT" | "accept" | "undo" | "undoValues", { status: number; body: unknown } | "offline">>,
  calls: [] as string[],
  puts: [] as (DocumentRecord & { version: string })[],
  /** Holds each save until it is let go. */
  hold: null as Promise<void> | null,
  open: 0,
  most: 0,
};
const answer = (): RecordAnswer => ({
  document_id: "d1", record: server.record, accepted: server.accepted, accepted_by_values: server.byValues, can_undo_accept: Boolean(server.accepted), counted_in_total: [], other_records: server.others, quantity_gap: server.gap, version: server.version, fields: server.fields, second_in_main: server.secondInMain,
});
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

async function serve(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  if (!/\/record(\/|$)/.test(String(input))) return respond(input, init);
  server.open += 1;
  server.most = Math.max(server.most, server.open);
  await new Promise((r) => setTimeout(r, 1));
  if (init?.method === "PUT" && server.hold) await server.hold;
  try {
    return await respond(input, init);
  } finally {
    server.open -= 1;
  }
}

async function respond(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const path = String(input);
  if (path.endsWith("/pages")) return json(200, { pages: 1 });
  if (!/\/record(\/|$)/.test(path)) return json(404, { detail: "Not found." });
  const kind = path.endsWith("/undo-value-accepts") ? "undoValues" : path.endsWith("/undo-accept") ? "undo" : path.endsWith("/accept") ? "accept" : ((init?.method ?? "GET") as "GET" | "PUT");
  server.calls.push(kind);
  const refuse = server.refuse[kind];
  if (refuse) delete server.refuse[kind];
  if (refuse === "offline") throw new TypeError("Failed to fetch");
  if (refuse) return json(refuse.status, refuse.body);
  const body = init?.body ? JSON.parse(String(init.body)) : null;
  if (body && body.version !== server.version) return json(409, { detail: "record_out_of_date", fields: [] });
  if (kind === "PUT") {
    server.puts.push(body);
    server.record = { ...body };
    delete (server.record as { version?: string }).version;
    server.accepted = null;
  }
  if (kind === "accept") server.accepted = { by: "Casey Quinn", at: "2026-12-27T14:41:00" };
  if (kind === "undo") server.accepted = null;
  if (kind === "undoValues") server.byValues = null;
  return json(200, answer());
}

const reading = (over: Partial<ReviewValue>) => ({ id: "v", documentId: "d1", filename: "jan.pdf", value: "", unit: "", page: 1, record: [], reviewState: "to_review", ...over }) as ReviewValue;
const READINGS = [
  reading({ id: "candidate:q", methodologyFieldId: "activity_quantity", value: "1284", unit: "therm", rawText: "1,284", span: { page: 1, x: 0.1, y: 0.1, w: 0.1, h: 0.02 } }),
  reading({ id: "candidate:u", methodologyFieldId: "activity_unit", value: "therm", span: { page: 1, x: 0.3, y: 0.1, w: 0.1, h: 0.02 } }),
  reading({ id: "candidate:a", methodologyFieldId: "account_number", value: "88-1", span: { page: 1, x: 0.1, y: 0.5, w: 0.1, h: 0.02 } }),
];

type ReviewProps = React.ComponentProps<typeof DocumentReview>;
const guard: { current: LeaveGuard | null } = { current: null };

function Harness({ over, onClosed }: { over: Partial<ReviewProps>; onClosed: () => void }) {
  const [open, setOpen] = useState(false);
  const close = () => void (guard.current?.ask() ?? Promise.resolve(true)).then((ok) => {
    if (!ok) return;
    setOpen(false);
    onClosed();
  });
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>jan.pdf row</button>
      {open ? (
        <DocumentPanel title="jan.pdf" documentId="d1" onClose={close}>
          <DocumentReview
            engagementId="e1"
            file={{ documentId: "d1", filename: "jan.pdf", format: "pdf" } as ReviewProps["file"]}
            readings={READINGS}
            revision="r1"
            lines={[{ key: "l1", label: "Kent · Natural gas" }]}
            fieldReview={(line) => <p>{`Values one by one: ${line ? line.records.join(",") : "all"}`}</p>}
            onGuard={(g) => {
              guard.current = g;
            }}
            {...over}
          />
        </DocumentPanel>
      ) : null}
    </>
  );
}

async function openPanel(over: Partial<ReviewProps> = {}) {
  const onClosed = vi.fn();
  const view = render(<Harness over={over} onClosed={onClosed} />);
  const row = screen.getByRole("button", { name: "jan.pdf row" });
  row.focus();
  fireEvent.click(row);
  await screen.findByRole("dialog", { name: "jan.pdf" });
  return { onClosed, row, ...view };
}
const box = (name: string) => screen.getByRole<HTMLInputElement>("textbox", { name });
const type = (name: string, value: string) => fireEvent.change(box(name), { target: { value } });
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));
const ready = () => screen.findByRole("textbox", { name: "Fuel quantity" });
/** Everything typed is on the server. */
const saved = (n = 1) => waitFor(() => expect(server.puts.length).toBeGreaterThanOrEqual(n), { timeout: 3000 });

beforeEach(() => {
  Object.assign(server, { record: RECORD, accepted: null, byValues: null, version: "1", secondInMain: false, fields: FIELDS, others: [], gap: null, refuse: {}, calls: [], puts: [], hold: null, open: 0, most: 0 });
  guard.current = null;
  clearKeptEdits();
  vi.stubGlobal("fetch", vi.fn(serve));
  Element.prototype.scrollIntoView = () => undefined; // jsdom has none
});
afterEach(async () => {
  cleanup();
  // A panel that goes away saves what is unsaved: its calls end before the next test's server starts.
  await waitFor(async () => {
    expect(server.open).toBe(0);
    await new Promise((r) => setTimeout(r, 5));
    expect(server.open).toBe(0);
  });
  vi.unstubAllGlobals();
});

describe("the panel (PRO-100)", () => {
  it("takes the focus, is not modal, closes on Escape and gives the focus back to the row", async () => {
    const { onClosed, row } = await openPanel();
    const panel = screen.getByRole("dialog", { name: "jan.pdf" });
    expect(panel).toHaveAttribute("aria-modal", "false");
    expect(panel.contains(document.activeElement)).toBe(true);
    await ready();
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    await waitFor(() => expect(onClosed).toHaveBeenCalled());
    await waitFor(() => expect(row).toHaveFocus());
  });

  it("shows today's review for a type that has no record", async () => {
    server.refuse.GET = { status: 409, body: { detail: "no_record_for_type" } };
    await openPanel();
    expect(await screen.findByText("Values one by one: all")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
  });

  it("says why when the record does not open, and opens it on Try again", async () => {
    server.refuse.GET = { status: 500, body: { detail: "Internal" } };
    await openPanel();
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't open the record. Something went wrong on our side. Try again.");
    press("Try again");
    await ready();
  });

  it("can only be looked at when read only", async () => {
    await openPanel({ readOnly: true });
    expect(await ready()).toHaveAttribute("readonly");
    expect(screen.getByRole("button", { name: "Accept" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: /^\+ Add/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Delete/ })).toBeNull();
    // No value was asked for, so none is missing its place.
    expect(screen.queryByText(/position was not recorded/)).toBeNull();
  });
});

describe("the record card (PRO-101, PRO-103)", () => {
  it("shows the sheet's fields: Level 2 with no label on screen, period, quantity and unit, then reference information", async () => {
    await openPanel();
    await ready();
    expect(box("Level 2")).toHaveValue("Natural gas");
    expect(screen.queryByText("Level 2")).toBeNull();
    expect([box("Start date").value, box("End date").value]).toEqual(["01/03/24", "02/01/24"]);
    // As the document prints it.
    expect([box("Fuel quantity").value, box("Fuel quantity unit").value]).toEqual(["1,284", "therm"]);
    expect(within(screen.getByRole("region", { name: "Reference information" })).getByRole("textbox", { name: "Account number" })).toHaveValue("88-1");
  });

  it("drops Level 2 for Scope 2, and names the quantity by its category", async () => {
    server.fields = { ...FIELDS, category: "electricity", quantity_label: "Electricity quantity", level2: false };
    await openPanel();
    await screen.findByRole("textbox", { name: "Electricity quantity" });
    expect(screen.queryByRole("textbox", { name: "Level 2" })).toBeNull();
  });

  it("accepts with one click: the stamp has initials and the time, and Undo accept takes it back", async () => {
    const onChanged = vi.fn();
    await openPanel({ onChanged });
    await ready();
    press("Accept");
    expect(await screen.findByText(said(/^Accepted by CQ · 12\/27\/26, 2:41\sPM$/))).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledWith("accepted");
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
    expect(server.puts).toHaveLength(0);
    press("Undo accept");
    expect(await screen.findByRole("button", { name: "Accept" })).toBeEnabled();
    expect(screen.queryByText(/^Accepted by/)).toBeNull();
  });

  it("PRO-76: the stamp shows the initials the server sends from Setup", async () => {
    server.accepted = { by: "Jordan Dale", initials: "JAD", at: "2026-12-27T15:00:00" };
    await openPanel();
    expect(await screen.findByText(said(/^Accepted by JAD · /))).toBeInTheDocument();
  });

  it("shows a record accepted through its values alone as accepted, and Undo accept takes those back", async () => {
    server.byValues = { by: "Casey Quinn", at: "2026-12-10T14:41:00" };
    await openPanel();
    expect(await screen.findByText(said(/^Accepted by CQ/))).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
    press("Undo accept");
    expect(await screen.findByRole("button", { name: "Accept" })).toBeInTheDocument();
    expect(server.calls).toContain("undoValues");
    expect(server.calls).not.toContain("undo");
  });

  it("Undo accept leaves a newer Accept the page has not seen, and says the document changed", async () => {
    await openPanel();
    await ready();
    press("Accept");
    await screen.findByText(said(/^Accepted by CQ/));
    server.version = "2"; // a colleague changed the record and accepted it again
    server.accepted = { by: "Jordan Dale", at: "2026-12-27T15:00:00" };
    press("Undo accept");
    expect(await screen.findByText("The document changed. Check the record, then accept it again.")).toBeInTheDocument();
    expect(screen.getByText(said(/^Accepted by JD/))).toBeInTheDocument();
    press("Undo accept");
    expect(await screen.findByRole("button", { name: "Accept" })).toBeEnabled();
  });

  it("says a unit that is there can't be read, not that it is empty", async () => {
    server.refuse.accept = { status: 422, body: { detail: "record_incomplete", missing: ["quantity.unit"] } };
    await openPanel();
    await ready();
    press("Accept");
    expect(await screen.findByText("The calculation can't read this unit. Correct the unit first.")).toBeInTheDocument();
    expect(screen.queryByText(/A required field is empty/)).toBeNull();
  });

  it("names what is empty, then the unit that can't be read", async () => {
    server.refuse.accept = { status: 422, body: { detail: "record_incomplete", missing: ["other_values.gone.value", "quantity.unit"] } };
    await openPanel();
    await ready();
    press("Accept");
    expect(await screen.findByText("A required field is empty: Other. The calculation can't read this unit. Correct the unit first.")).toBeInTheDocument();
  });

  it("says the same of an other value's unit", async () => {
    server.record = { ...server.record, other_values: [{ id: "o1", type: "heat_content", label: "Heat content (HHV)", number: 1.037,
      unit: "MMBtu/'000 scf", value: null, number_location: null, unit_location: null, location: null }] };
    server.refuse.accept = { status: 422, body: { detail: "record_incomplete", missing: ["other_values.o1.unit"] } };
    await openPanel();
    await ready();
    press("Accept");
    expect(await screen.findByText("The calculation can't read this unit. Correct the unit first.")).toBeInTheDocument();
    expect(screen.queryByText(/A required field is empty/)).toBeNull();
  });

  it("never shows an email in the stamp", async () => {
    server.accepted = { by: "jordan.dale@example.com", at: "2026-12-27T14:41:00" };
    await openPanel();
    await ready();
    expect(screen.getByText(said(/^Accepted by JD · /))).toBeInTheDocument();
    expect(screen.queryByText(/example\.com/)).toBeNull();
  });

  it("does not accept with a required field empty: it turns red and takes the focus", async () => {
    await openPanel();
    await ready();
    type("Fuel quantity unit", "");
    expect(box("Fuel quantity unit")).not.toHaveAttribute("aria-invalid");
    press("Accept");
    await waitFor(() => expect(box("Fuel quantity unit")).toHaveAttribute("aria-invalid", "true"));
    await waitFor(() => expect(box("Fuel quantity unit")).toHaveFocus());
    expect(box("Fuel quantity unit")).toHaveAccessibleDescription("Required");
    expect(server.calls).not.toContain("accept");
    type("Fuel quantity unit", "therm");
    expect(box("Fuel quantity unit")).not.toHaveAttribute("aria-invalid");
  });

  it("shows the fields the server says are missing", async () => {
    server.refuse.accept = { status: 422, body: { detail: "record_incomplete", missing: ["period_end"] } };
    await openPanel();
    await ready();
    press("Accept");
    await waitFor(() => expect(box("End date")).toHaveAttribute("aria-invalid", "true"));
    expect(screen.queryByText(/^Accepted by/)).toBeNull();
  });

  it("says so when the empty field has no box here", async () => {
    server.fields = { ...FIELDS, level2: false };
    server.refuse.accept = { status: 422, body: { detail: "record_incomplete", missing: ["fuel"] } };
    await openPanel();
    await ready();
    press("Accept");
    expect(await screen.findByText("A required field is empty: Level 2.")).toBeInTheDocument();
  });

  it("an edit un-accepts at once and saves by itself, keeping what was typed", async () => {
    server.accepted = { by: "Casey Quinn", at: "2026-12-27T14:41:00" };
    await openPanel();
    await ready();
    type("Fuel quantity", "1,300");
    expect(screen.queryByText(/^Accepted by/)).toBeNull();
    expect(screen.getByRole("button", { name: "Accept" })).toBeInTheDocument();
    await saved();
    expect(server.puts[0]).toMatchObject({ version: "1", quantity: { number: "1,300", unit: "therm" } });
    expect(box("Fuel quantity")).toHaveValue("1,300");
  });

  it("does not save a number that is none: it says what the box takes", async () => {
    await openPanel();
    await ready();
    type("Fuel quantity", "lots");
    expect(await screen.findByText("Enter a number, such as 5,130")).toBeInTheDocument();
    await act(async () => void (await new Promise((r) => setTimeout(r, 900))));
    expect(server.puts).toHaveLength(0);
    expect(box("Fuel quantity")).toHaveValue("lots");
  });

  it("undoes and redoes, from the buttons and the keyboard; typing on is one step", async () => {
    await openPanel();
    await ready();
    expect(screen.getByRole("button", { name: "Undo" })).toBeDisabled();
    type("Level 2", "Prop");
    type("Level 2", "Propane");
    press("Undo");
    expect(box("Level 2")).toHaveValue("Natural gas");
    press("Redo");
    expect(box("Level 2")).toHaveValue("Propane");
    fireEvent.keyDown(box("Level 2"), { key: "z", metaKey: true });
    expect(box("Level 2")).toHaveValue("Natural gas");
    fireEvent.keyDown(box("Level 2"), { key: "z", metaKey: true, shiftKey: true });
    expect(box("Level 2")).toHaveValue("Propane");
  });

  it("switches between a period and a date", async () => {
    await openPanel();
    await ready();
    press("Date");
    expect(box("Date")).toHaveValue("");
    type("Date", "3/5/2024");
    fireEvent.blur(box("Date"));
    expect(box("Date")).toHaveValue("03/05/24");
    await saved();
    expect(server.puts.at(-1)).toMatchObject({ date_kind: "date", date: "2024-03-05", period_start: null, period_end: null });
  });

  it("adds a value and deletes it, with the focus following", async () => {
    await openPanel();
    await ready();
    fireEvent.click(screen.getByRole("button", { name: /Add a value/ }));
    fireEvent.click(await screen.findByRole("option", { name: "Heat content (HHV)" }));
    await waitFor(() => expect(box("Heat content (HHV)")).toHaveFocus());
    press("Delete Heat content (HHV)");
    expect(screen.queryByRole("textbox", { name: "Heat content (HHV)" })).toBeNull();
    await waitFor(() => expect(screen.getByRole("button", { name: /Add a value/ })).toHaveFocus());
  });

  it("adds a description and reference information of the reviewer's own", async () => {
    await openPanel();
    await ready();
    press("+ Add a description to this document");
    await waitFor(() => expect(box("Description (optional)")).toHaveFocus());
    type("Description (optional)", "Estimated by the site team");
    press("+ Add reference information");
    await waitFor(() => expect(box("Reference label")).toHaveFocus());
    type("Reference label", "Meter set");
    type("Meter set", "North yard");
    await saved();
    await waitFor(() => expect(server.puts.at(-1)?.reference.at(-1)).toMatchObject({ label: "Meter set", value: "North yard" }), { timeout: 3000 });
    expect(server.puts.at(-1)?.description).toBe("Estimated by the site team");
  });
});

describe("nothing typed is lost", () => {
  it("a failed save says so, keeps the text, and Retry saves it", async () => {
    await openPanel();
    await ready();
    server.refuse.PUT = "offline";
    type("Fuel quantity", "1,300");
    expect(await screen.findByText(/^Not saved: Check your connection and try again\./, undefined, { timeout: 3000 })).toBeInTheDocument();
    expect(box("Fuel quantity")).toHaveValue("1,300");
    press("Retry");
    await saved();
    await waitFor(() => expect(screen.queryByText(/^Not saved/)).toBeNull());
  });

  it("closing with edits that cannot be saved asks; Go back stays, Close without saving closes", async () => {
    const { onClosed } = await openPanel();
    await ready();
    type("Fuel quantity", "lots");
    fireEvent.keyDown(box("Fuel quantity"), { key: "Escape" });
    const ask = await screen.findByRole("dialog", { name: "Your changes aren't saved" });
    fireEvent.click(within(ask).getByRole("button", { name: "Go back" }));
    expect(onClosed).not.toHaveBeenCalled();
    expect(box("Fuel quantity")).toHaveValue("lots");
    press("Close document view");
    fireEvent.click(await screen.findByRole("button", { name: "Close without saving" }));
    await waitFor(() => expect(onClosed).toHaveBeenCalled());
    expect(server.puts).toHaveLength(0);
  });

  it("closing with edits that can be saved saves them first", async () => {
    const { onClosed } = await openPanel();
    await ready();
    type("Fuel quantity", "1,300");
    press("Close document view");
    await waitFor(() => expect(onClosed).toHaveBeenCalled());
    expect(server.puts).toHaveLength(1);
  });

  it("edits a failed save left when the screen went away are back when the document opens again", async () => {
    const onLeft = vi.fn();
    const first = await openPanel({ onLeft });
    await ready();
    server.refuse.GET = "offline";
    type("Fuel quantity", "1,300");
    first.unmount();
    await waitFor(() => expect(onLeft).toHaveBeenCalled());
    await openPanel();
    await waitFor(() => expect(box("Fuel quantity")).toHaveValue("1,300"));
    await saved();
  });

  it("a colleague's change to another field goes under the reviewer's, and is said", async () => {
    await openPanel();
    await ready();
    server.record = { ...RECORD, fuel: "Propane" };
    type("Fuel quantity", "1,300");
    await saved();
    expect(server.puts[0]).toMatchObject({ fuel: "Propane", quantity: { number: "1,300" } });
    expect(box("Level 2")).toHaveValue("Propane");
    expect(screen.getByRole("alert")).toHaveTextContent("The document changed: Natural gas is now Propane.");
  });

  it("both changed the same field: the reviewer chooses, and theirs is one Undo away", async () => {
    await openPanel();
    await ready();
    server.record = { ...RECORD, quantity: { ...RECORD.quantity, number: 2200 } };
    type("Fuel quantity", "1,300");
    expect(await screen.findByText("The record changed before your changes were saved: Fuel quantity is now 2,200 therm.", undefined, { timeout: 3000 })).toBeInTheDocument();
    expect(server.puts).toHaveLength(0);
    expect(box("Fuel quantity")).toHaveValue("1,300");
    press("Use the changed record");
    expect(box("Fuel quantity")).toHaveValue("2,200");
    press("Undo");
    expect(box("Fuel quantity")).toHaveValue("1,300");
  });

  it("keeps the reviewer's when they say so", async () => {
    await openPanel();
    await ready();
    server.record = { ...RECORD, quantity: { ...RECORD.quantity, number: 2200 } };
    type("Fuel quantity", "1,300");
    fireEvent.click(await screen.findByRole("button", { name: "Keep my changes" }, { timeout: 3000 }));
    await saved();
    expect(server.puts[0].quantity.number).toBe("1,300");
  });

  it("a colleague accepted first: their stamp shows, and the document is not accepted twice", async () => {
    await openPanel();
    await ready();
    server.accepted = { by: "Jordan Dale", at: "2026-12-27T09:00:00" };
    press("Accept");
    expect(await screen.findByText(said(/^Accepted by JD · /))).toBeInTheDocument();
    expect(server.calls).not.toContain("accept");
  });

  it("the document was read again just as Accept was pressed: the new figures show, and nothing is accepted", async () => {
    await openPanel();
    await ready();
    server.refuse.accept = { status: 409, body: { detail: "record_out_of_date", fields: [] } };
    press("Accept");
    expect(await screen.findByText("The document changed. Check the record, then accept it again.")).toBeInTheDocument();
    expect(server.accepted).toBeNull();
    server.record = { ...RECORD, quantity: { ...RECORD.quantity, number: 900 } };
    server.version = "2";
    press("Accept");
    expect(await screen.findByText("The document changed: Fuel quantity is now 900 therm.")).toBeInTheDocument();
    expect(box("Fuel quantity")).toHaveValue("900");
    expect(server.accepted).toBeNull();
    press("Accept");
    expect(await screen.findByText(said(/^Accepted by CQ/))).toBeInTheDocument();
  });

  it("a refused Accept says why in words", async () => {
    server.refuse.accept = { status: 409, body: { detail: "category_locked" } };
    await openPanel();
    await ready();
    press("Accept");
    expect(await screen.findByText("The document is in a locked category.")).toBeInTheDocument();
  });
});

describe("two people, one record", () => {
  const wait = (ms: number) => act(async () => void (await new Promise((r) => setTimeout(r, ms))));

  it("Accept saves what is typed first, one call after another", async () => {
    await openPanel();
    await ready();
    type("Fuel quantity", "1,300");
    press("Accept");
    expect(await screen.findByText(said(/^Accepted by CQ/))).toBeInTheDocument();
    expect(server.calls.filter((c) => c !== "GET")).toEqual(["PUT", "accept"]);
    expect(server.puts[0].quantity.number).toBe("1,300");
    expect(server.most).toBe(1);
  });

  it("Accept stops when saving first took in a colleague's change: it shows, and Accept is pressed again", async () => {
    await openPanel();
    await ready();
    server.record = { ...RECORD, fuel: "Propane" };
    type("Fuel quantity", "1,300");
    press("Accept");
    expect(await screen.findByText("The document changed: Natural gas is now Propane.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Accept" })).toBeEnabled());
    expect(server.puts).toHaveLength(1);
    expect(server.calls).not.toContain("accept");
    press("Accept");
    expect(await screen.findByText(said(/^Accepted by CQ/))).toBeInTheDocument();
    expect(server.record.fuel).toBe("Propane");
  });

  it("Accept pressed while a save is on its way waits for it, and stops for the change that came with it", async () => {
    await openPanel();
    await ready();
    let go = () => undefined as void;
    server.hold = new Promise((r) => (go = r));
    type("Fuel quantity", "1,300");
    await waitFor(() => expect(server.most).toBe(1));
    await wait(750);
    server.record = { ...RECORD, fuel: "Propane" };
    server.version = "2";
    press("Accept");
    server.hold = null;
    go();
    expect(await screen.findByText("The document changed: Natural gas is now Propane.")).toBeInTheDocument();
    await wait(50);
    expect(server.calls).not.toContain("accept");
    expect(server.most).toBe(1);
  });

  it("a second change under the notice is added to it, not put in its place", async () => {
    await openPanel();
    await ready();
    server.record = { ...RECORD, fuel: "Propane" };
    type("Fuel quantity", "1,300");
    await saved();
    server.record = { ...server.record, period_end: "2024-02-02" };
    type("Fuel quantity", "1,301");
    await saved(2);
    expect(screen.getByRole("alert")).toHaveTextContent("Natural gas is now Propane");
    expect(screen.getByRole("alert")).toHaveTextContent("02/02/24");
  });

  it("typing on while a save is on its way is saved next, and never called a failure", async () => {
    await openPanel();
    await ready();
    for (let n = 0; n < 7; n += 1) {
      let go = () => undefined as void;
      server.hold = new Promise((r) => (go = r));
      type("Fuel quantity", `1,30${n}`);
      await wait(760);
      expect(server.open).toBe(1); // the save is on its way
      type("Fuel quantity", `1,31${n}`);
      go();
      await wait(20);
      expect(screen.queryByText(/^Not saved/)).toBeNull();
    }
    server.hold = null;
    await waitFor(() => expect(server.record.quantity.number).toBe("1,316"), { timeout: 3000 });
    expect(screen.queryByText(/^Not saved/)).toBeNull();
    expect(server.most).toBe(1);
  }, 15000);

  it("nothing is saved while the reviewer chooses between two versions", async () => {
    await openPanel();
    await ready();
    server.record = { ...RECORD, quantity: { ...RECORD.quantity, number: 2200 } };
    type("Fuel quantity", "1,300");
    await screen.findByRole("button", { name: "Keep my changes" }, { timeout: 3000 });
    const asked = server.calls.length;
    type("Fuel quantity", "1,301");
    await wait(800);
    expect(server.calls).toHaveLength(asked);
    expect(server.puts).toHaveLength(0);
    press("Keep my changes");
    await saved();
    expect(server.puts[0].quantity.number).toBe("1,301");
  });

  it("the choice also says what else changed there", async () => {
    await openPanel();
    await ready();
    server.record = { ...RECORD, fuel: "Propane", quantity: { ...RECORD.quantity, number: 2200 } };
    type("Fuel quantity", "1,300");
    fireEvent.click(await screen.findByRole("button", { name: "Keep my changes" }, { timeout: 3000 }));
    expect(await screen.findByText("The document changed: Natural gas is now Propane.")).toBeInTheDocument();
  });

  // PRO-134: the server refuses a save made on a version from before the Accept
  it("a colleague's Accept lands between the page's last read and its save: refused, the text stays, and they choose", async () => {
    await openPanel();
    await ready();
    let arrive = () => {};
    server.hold = new Promise<void>((r) => (arrive = r));
    type("Fuel quantity", "1,300");
    await waitFor(() => expect(server.open).toBe(1), { timeout: 3000 });
    await waitFor(() => expect(server.calls.filter((c) => c === "GET").length).toBeGreaterThanOrEqual(2), { timeout: 3000 });
    await wait(20); // the save is on its way
    server.accepted = { by: "Jordan Dale", at: "2026-12-28T09:00:00" };
    server.version = "2";
    arrive();
    server.hold = null;
    expect(await screen.findByRole("button", { name: "Keep my changes" }, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.getByText(said(/^The record changed before your changes were saved: accepted by/))).toBeInTheDocument();
    expect(box("Fuel quantity")).toHaveValue("1,300");
    expect(server.puts).toHaveLength(0);
    expect(server.accepted).not.toBeNull();
    press("Keep my changes");
    await saved();
    expect(server.puts[0]).toMatchObject({ version: "2", quantity: { number: "1,300" } });
    expect(server.accepted).toBeNull();
  });

  it("a colleague accepted while the reviewer typed: they choose, and the Accept is not overwritten unasked", async () => {
    await openPanel();
    await ready();
    server.accepted = { by: "Jordan Dale", at: "2026-12-27T09:00:00" };
    type("Fuel quantity", "1,300");
    expect(await screen.findByText(/Jordan Dale|JD/, undefined, { timeout: 3000 })).toBeInTheDocument();
    expect(server.puts).toHaveLength(0);
    expect(server.accepted).not.toBeNull();
  });

  it("back in this window, a colleague's Accept shows", async () => {
    await openPanel();
    await ready();
    server.accepted = { by: "Jordan Dale", at: "2026-12-27T09:00:00" };
    fireEvent(document, new Event("visibilitychange"));
    expect(await screen.findByText(said(/^Accepted by JD · /))).toBeInTheDocument();
  });

  it("Close without saving drops the edits: the record opens as it is saved", async () => {
    const { onClosed, unmount } = await openPanel();
    await ready();
    type("Fuel quantity", "lots");
    press("Close document view");
    fireEvent.click(await screen.findByRole("button", { name: "Close without saving" }));
    await waitFor(() => expect(onClosed).toHaveBeenCalled());
    await wait(20);
    unmount();
    await openPanel();
    await ready();
    expect(box("Fuel quantity")).toHaveValue("1,284");
  });

  it("edits left behind come back only on their own document, in their own engagement", async () => {
    const onLeft = vi.fn();
    const first = await openPanel({ onLeft });
    await ready();
    server.refuse.GET = "offline";
    type("Fuel quantity", "1,300");
    first.unmount();
    await waitFor(() => expect(onLeft).toHaveBeenCalled());
    for (const over of [{ engagementId: "e2" }, { file: { documentId: "d2", filename: "feb.pdf", format: "pdf" } as ReviewProps["file"] }]) {
      const other = await openPanel(over);
      await ready();
      expect(box("Fuel quantity")).toHaveValue("1,284");
      other.unmount();
    }
    await openPanel();
    await waitFor(() => expect(box("Fuel quantity")).toHaveValue("1,300"));
  });

  it("Undo accept is off for someone who can only read", async () => {
    server.accepted = { by: "Casey Quinn", at: "2026-12-27T14:41:00" };
    await openPanel({ readOnly: true });
    await ready();
    expect(screen.getByRole("button", { name: "Undo accept" })).toBeDisabled();
  });
});

describe("a value reviewed one by one in the panel", () => {
  const review: ReviewProps["fieldReview"] = (_line, onGuard) => (
    <TypedGuard onGuard={onGuard}>
      {(onTyped) => <ExtractionReview engagement={engagementConfig} values={[{ ...READINGS[0], whatItIs: "Fuel quantity", period: "2024-01-03 to 2024-02-01" } as ReviewValue]} onValuesChange={() => undefined} initialDocumentId="d1" onSaveAsk={vi.fn()} onTyped={onTyped} />}
    </TypedGuard>
  );
  const correct = async () => {
    server.refuse.GET = { status: 409, body: { detail: "no_record_for_type" } };
    const view = await openPanel({ fieldReview: review });
    fireEvent.click(await screen.findByRole("button", { name: "Correct" }));
    const value = document.querySelector<HTMLInputElement>(".s1-xr-edit input")!;
    fireEvent.change(value, { target: { value: "1,300" } });
    return { ...view, value };
  };

  it("closing with a correction typed asks; Go back keeps it, Close without saving closes", async () => {
    const { onClosed, value } = await correct();
    expect(guard.current?.unsaved()).toBe(true); // what a session that ends asks
    press("Close document view");
    const ask = await screen.findByRole("dialog", { name: "Your changes aren't saved" });
    fireEvent.click(within(ask).getByRole("button", { name: "Go back" }));
    expect(value).toHaveValue("1,300");
    expect(onClosed).not.toHaveBeenCalled();
    press("Close document view");
    fireEvent.click(await screen.findByRole("button", { name: "Close without saving" }));
    await waitFor(() => expect(onClosed).toHaveBeenCalled());
  });

  it("Escape in the form leaves the form only; after that nothing is asked", async () => {
    const { onClosed, value } = await correct();
    fireEvent.keyDown(value, { key: "Escape" });
    await waitFor(() => expect(document.querySelector(".s1-xr-edit")).toBeNull());
    expect(screen.getByRole("dialog", { name: "jan.pdf" })).toBeInTheDocument();
    expect(onClosed).not.toHaveBeenCalled();
    fireEvent.keyDown(document.body, { key: "Escape" });
    await waitFor(() => expect(onClosed).toHaveBeenCalled());
  });
});

describe("why something is missing or not saved", () => {
  it("a credit read from the document saves, and a field that blocks the save is named", async () => {
    server.record = { ...RECORD, quantity: { ...RECORD.quantity, number: -1284 } };
    await openPanel({ readings: [reading({ id: "candidate:q", methodologyFieldId: "activity_quantity", value: "-1284", unit: "therm" })] });
    await ready();
    expect(box("Fuel quantity")).toHaveValue("-1,284");
    type("Level 2", "Propane");
    await saved();
    expect(server.puts[0].quantity.number).toBe(-1284);
    type("Fuel quantity", "lots");
    expect(await screen.findByText("Not saved. Fuel quantity: Enter a number, such as 5,130.", undefined, { timeout: 3000 })).toBeInTheDocument();
  });

  it("says why the quantity of several records is empty, until it is filled in", async () => {
    server.record = { ...RECORD, quantity: { number: null, unit: null, number_location: null, unit_location: null } };
    server.gap = "units_differ";
    await openPanel();
    await ready();
    expect(screen.getByText("Not added up: the records have different units.")).toBeInTheDocument();
    type("Fuel quantity", "10");
    expect(screen.queryByText(/^Not added up/)).toBeNull();
  });

  it("a mobile document with only a distance shows only that; the fuel quantity can be added", async () => {
    server.fields = { ...FIELDS, category: "mobile" };
    server.record = {
      ...RECORD, quantity: { number: null, unit: null, number_location: null, unit_location: null },
      other_values: [{ id: "o1", type: "distance", label: "Distance", number: 412, unit: "mi", value: null, number_location: null, unit_location: null, location: null }],
    } as DocumentRecord;
    await openPanel({ readings: [] });
    expect(await screen.findByRole("textbox", { name: "Distance" })).toHaveValue("412");
    expect(screen.queryByRole("textbox", { name: "Fuel quantity" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Add a value/ }));
    fireEvent.click(await screen.findByRole("option", { name: "Fuel quantity" }));
    await waitFor(() => expect(box("Fuel quantity")).toHaveFocus());
  });
});

describe("highlights and selected text (PRO-102)", () => {
  const marks = () => screen.findAllByRole("button", { name: /^Select / });

  it("a field circles where it was read, number and unit both; a highlight goes to its field", async () => {
    await openPanel();
    fireEvent.focus(await ready());
    await waitFor(async () => expect((await marks()).filter((b) => b.getAttribute("aria-current") === "true")).toHaveLength(2));
    fireEvent.click(screen.getByRole("button", { name: /^Select Account number/ }));
    await waitFor(() => expect(box("Account number")).toHaveFocus());
  });

  it("opens at the value a link names", async () => {
    await openPanel({ valueId: "candidate:q" });
    await ready();
    await waitFor(async () => expect((await marks()).filter((b) => b.getAttribute("aria-current") === "true")).toHaveLength(2));
  });

  /** Draws a box on the page, which is 100 by 100 here. */
  async function draw() {
    const layer = await screen.findByTestId("page-text");
    layer.getBoundingClientRect = () => ({ left: 0, top: 0, right: 100, bottom: 100, width: 100, height: 100, x: 0, y: 0, toJSON() {} }) as DOMRect;
    fireEvent.pointerDown(layer, { button: 0, clientX: 10, clientY: 20 });
    fireEvent.pointerMove(layer, { clientX: 30, clientY: 40 });
    fireEvent.pointerUp(layer, { clientX: 30, clientY: 40 });
    return screen.findByRole("menubar", { name: "Selected text" });
  }

  it("a box drawn on a scan offers Record and Reference information, and links the place", async () => {
    await openPanel();
    await ready();
    const bar = await draw();
    fireEvent.click(within(bar).getByRole("menuitem", { name: /^Record/ }));
    fireEvent.click(within(bar).getByRole("menuitem", { name: /^Fuel quantity ?▸?$/ }));
    fireEvent.click(within(bar).getByRole("menuitem", { name: "Number" }));
    expect(screen.queryByRole("menubar")).toBeNull();
    await waitFor(() => expect(box("Fuel quantity")).toHaveFocus());
    await saved();
    expect(server.puts[0].quantity.number_location).toMatchObject({ kind: "page", page: 1 });
    expect(server.puts[0].quantity.unit_location).toBeNull();
  });

  it("works without a mouse, and Escape puts the toolbar away before it closes the panel", async () => {
    const { onClosed } = await openPanel();
    await ready();
    const bar = await draw();
    fireEvent.keyDown(document.body, { key: "Tab" });
    expect(within(bar).getByRole("menuitem", { name: /^Record/ })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: "ArrowRight" });
    fireEvent.keyDown(document.activeElement!, { key: "Enter" });
    await waitFor(() => expect(within(bar).getByRole("menuitem", { name: "Account number" })).toHaveFocus());
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    expect(within(bar).getByRole("menuitem", { name: "New pair" })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(within(bar).getByRole("menuitem", { name: /^Reference information/ })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("menubar")).toBeNull());
    expect(onClosed).not.toHaveBeenCalled();
  });
});

describe("a document with records of several fuels", () => {
  it("two sites of one fuel are named too: the server says which records the record does not hold", async () => {
    server.others = [2];
    await openPanel({
      readings: [1, 2].flatMap((n) => [
        reading({ id: `candidate:s${n}`, recordIndex: n, methodologyFieldId: "service_address", value: `${n} Main St` }),
        reading({ id: `candidate:q${n}`, recordIndex: n, methodologyFieldId: "activity_quantity", value: String(100 * n), span: { page: 1, x: 0.1, y: 0.1 * n, w: 0.1, h: 0.02 } }),
      ]),
    });
    await ready();
    // Only the record's own quantity is marked.
    expect(await screen.findAllByRole("button", { name: /^Select Fuel quantity/ })).toHaveLength(1);
    const picks = await screen.findByRole("group", { name: "Records on this document" });
    fireEvent.click(within(picks).getByRole("button", { name: "Record 2" }));
    expect(await screen.findByText("Values one by one: 2")).toBeInTheDocument();
  });

  it("records that are one total show no choice, whatever their fuels are called", async () => {
    await openPanel({ readings: ["natural_gas", "Natural Gas"].map((value, n) => reading({ id: `candidate:n${n}`, recordIndex: n + 1, methodologyFieldId: "fuel_type", value })) });
    await ready();
    expect(screen.queryByRole("group", { name: "Records on this document" })).toBeNull();
  });

  const several = [1, 2, 3].flatMap((n) => [
    reading({ id: `candidate:f${n}`, recordIndex: n, methodologyFieldId: "fuel_type", value: n === 1 ? "natural_gas" : "diesel" }),
  ]);
  it("the record is the first one's, as the server says; the others are reviewed one by one, and named", async () => {
    server.others = [2, 3];
    await openPanel({ readings: several });
    await ready();
    const picks = await screen.findByRole("group", { name: "Records on this document" });
    expect(within(picks).getByRole("button", { name: "Record 1" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(within(picks).getByRole("button", { name: "Records 2 to 3" }));
    expect(await screen.findByText("Values one by one: 2,3")).toBeInTheDocument();
    fireEvent.click(within(picks).getByRole("button", { name: "Record 1" }));
    await ready();
  });

  it("opens on the record a link names", async () => {
    server.others = [2, 3];
    await openPanel({ readings: several, valueId: "candidate:f3" });
    expect(await screen.findByText("Values one by one: 2,3")).toBeInTheDocument();
  });
});

describe("what the read says about a value, under its field", () => {
  const field = (name: string) => document.querySelector<HTMLElement>(`[data-field="${name}"]`)!;
  const recordBox = () => screen.getByRole("region", { name: "Record" });
  const quantity = (over: Partial<ReviewValue>) => reading({ id: "candidate:q", whatItIs: "Fuel quantity", methodologyFieldId: "activity_quantity", value: "1284", unit: "therm", ...over });
  const TWO = { ...RECORD, quantity_second: { number: 128.4, unit: "MMBtu", number_location: null, unit_location: null } };

  it("says what the other reader read, until the box holds it", async () => {
    await openPanel({ readings: [quantity({ ai: { disagrees: { value: "1248", unit: "therm", quote: "Usage 1,248", page: 2 } } })] });
    await ready();
    expect(within(field("quantity")).getByText("Sustentra's AI read a different value here")).toBeInTheDocument();
    expect(field("quantity")).toHaveTextContent("1248 therm · “Usage 1,248” · page 2");
    type("Fuel quantity", "1,248");
    expect(screen.queryByText("Sustentra's AI read a different value here")).toBeNull();
  });

  it("PRO-179: says nothing of an AI suggestion, and keeps an estimated reading and a warning, while the box holds what was read", async () => {
    await openPanel({
      readings: [quantity({ ai: { suggested: true }, snippet: "Usage 1,284 therms", sourceKind: "pdf", estimatedRead: true, warnings: ["estimated_read", "unit_ambiguous", "type_unconfirmed"] })],
    });
    await ready();
    const under = within(field("quantity"));
    expect(under.queryByText(/Suggested by/)).toBeNull();
    expect(field("quantity")).not.toHaveTextContent("Usage 1,284 therms");
    expect(under.getByText("Estimated read")).toBeInTheDocument();
    expect(under.getByText("unit unclear")).toBeInTheDocument();
    expect(field("quantity")).not.toHaveTextContent("used in the calculation");
    type("Fuel quantity", "1,300");
    for (const words of ["Estimated read", "unit unclear"]) expect(screen.queryByText(words)).toBeNull();
  });

  it("shows both of two readings, and says a repeated warning once", async () => {
    await openPanel({
      readings: [
        quantity({ ai: { conflict: true }, warnings: ["unit_ambiguous"] }),
        quantity({ id: "candidate:q2", value: "1300", ai: { suggested: true, conflict: true }, snippet: "Total 1,300" }),
        reading({ id: "candidate:u", methodologyFieldId: "activity_unit", value: "therm", warnings: ["unit_ambiguous"] }),
      ],
    });
    await ready();
    expect(field("quantity")).toHaveTextContent("1300 therm · “Total 1,300” · page 1");
    expect(within(field("quantity")).getAllByText("Sustentra's AI read two different values here").length).toBeGreaterThan(0);
  });

  it("says a warning both the quantity and its unit carry once, under Fuel quantity, with no label for the unit", async () => {
    const both = { ai: { suggested: true }, snippet: "Usage 1,284 therms", warnings: ["unit_ambiguous"] };
    await openPanel({ readings: [reading({ id: "candidate:u", whatItIs: "Activity unit", methodologyFieldId: "activity_unit", value: "therm", ...both, snippet: "Billed in therms" }), quantity(both)] });
    await ready();
    expect(within(recordBox()).getAllByText("unit unclear")).toHaveLength(1);
    expect(within(field("quantity")).getByText("unit unclear")).toBeInTheDocument();
    expect(within(recordBox()).queryByText("Activity unit")).toBeNull();
  });

  it("still says a warning that only the unit carries", async () => {
    await openPanel({
      readings: [quantity({ warnings: ["format_mismatch"] }), reading({ id: "candidate:u", whatItIs: "Activity unit", methodologyFieldId: "activity_unit", value: "therm", warnings: ["unit_ambiguous"] })],
    });
    await ready();
    expect(within(field("quantity")).getByText("unit unclear")).toBeInTheDocument();
    expect(within(field("quantity")).getByText("unexpected format")).toBeInTheDocument();
  });

  it("says nothing of a value that was not found, and what a re-read changed", async () => {
    server.record = { ...RECORD, period_end: null };
    await openPanel({
      readings: [
        reading({ id: "candidate:e", whatItIs: "Service period end", methodologyFieldId: "service_period_end", missing: true }),
        reading({ id: "candidate:s", methodologyFieldId: "service_period_start", value: "2024-01-03", rereadChanged: true }),
      ],
    });
    await ready();
    expect(screen.queryByText("Not found on the document")).toBeNull();
    expect(screen.queryByText("Service period end")).toBeNull();
    expect(within(field("period")).getByText("The document was re-read and this value changed. Review it again.")).toBeInTheDocument();
  });

  it("puts a warning with no field at the top of the Record box, named, and nothing for a value taken out of the record", async () => {
    await openPanel({
      readings: [
        reading({ id: "candidate:d", whatItIs: "Statement date", methodologyFieldId: "statement_date", value: "2024-02-03", outsideRecord: "no_place", warnings: ["format_mismatch"] }),
        reading({ id: "candidate:m", whatItIs: "Meter number", methodologyFieldId: "meter_number", value: "M-9", warnings: ["format_mismatch"] }),
        reading({ id: "candidate:l", whatItIs: "Fueling location", methodologyFieldId: "fueling_location", value: "", missing: true, outsideRecord: "no_place" }),
      ],
      notes: { typeItem: { detectedType: "Natural gas bill", typeConfirmed: false, aiType: { quote: "Fuel oil", page: 1, typeName: "Fuel oil invoice", used: false, disagrees: true } } },
    });
    await ready();
    const top = recordBox();
    const reference = screen.getByRole("region", { name: "Reference information" });
    expect(within(reference).getByText("Statement date: 2024-02-03")).toBeInTheDocument();
    expect(within(top).queryByText(/Statement date/)).toBeNull();
    expect(within(reference).getAllByText("unexpected format")).toHaveLength(1);
    expect(within(top).queryByText("unexpected format")).toBeNull();
    expect(within(top).queryByText(/Meter number/)).toBeNull();
    expect(within(top).queryByText("Fueling location")).toBeNull(); // the record has no place for it: nothing is missing
    expect(within(top).getByText("Type to check")).toBeInTheDocument();
    expect(within(top).queryByText(/The rules chose/)).toBeNull();
    press("Accept");
    await waitFor(() => expect(screen.queryByText("unexpected format")).toBeNull());
  });

  it("asks which of two printed quantities counts, and saves the choice", async () => {
    server.record = TWO;
    const onChooseQuantity = vi.fn(async () => undefined);
    const basis = reading({ id: "candidate:b", methodologyFieldId: "quantity_basis", value: "primary", warnings: ["two_quantities"] });
    await openPanel({ readings: [...READINGS, basis], notes: { onChooseQuantity } });
    await ready();
    const under = within(field("quantity_second"));
    expect(under.getByText("This bill prints two quantities: choose the one to count")).toBeInTheDocument();
    expect(under.getByRole("button", { name: "1,284 therm" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(under.getByRole("button", { name: "128.4 MMBtu" }));
    await waitFor(() => expect(onChooseQuantity).toHaveBeenCalledWith(basis, "alternate", expect.any(Function)));
  });

  it("shows as chosen the quantity that counts, when the line's company unit decides it", async () => {
    server.record = TWO;
    server.secondInMain = true;
    const basis = reading({ id: "candidate:b", methodologyFieldId: "quantity_basis", value: "primary", warnings: ["two_quantities"] });
    await openPanel({ readings: [...READINGS, basis], notes: { onChooseQuantity: vi.fn(async () => undefined) } });
    await ready();
    const chosen = within(screen.getByRole("group", { name: "Quantity to count" })).getAllByRole("button");
    expect(chosen.map((b) => b.getAttribute("aria-pressed"))).toEqual(["false", "true"]);

  });

  it("says what the server holds back where no field says it, and why an archived engagement takes no Accept", async () => {
    const check = vi.fn(async () => ({
      would_accept: 0, fields: [], document_id: "d1",
      skipped: [{ field: "candidate:q", reason: "partly_read" as const }, { field: "candidate:a", reason: "partly_read" as const }, { field: "candidate:u", reason: "already_decided" as const }],
    }));
    const first = await openPanel({ notes: { check } });
    expect(await screen.findByText("Left for you: 2 from a read that stopped partway.")).toBeInTheDocument();
    expect(check).toHaveBeenCalledTimes(1);
    first.unmount();
    await openPanel({ readOnly: true, notes: { check: async () => Promise.reject(new ApiError(409, "Conflict", { detail: "engagement_archived" }, null)) } });
    expect(await screen.findByText("This engagement is archived, so values can't be accepted.")).toBeInTheDocument();
  });

  it("folds a long list and says nothing where there is nothing to say", async () => {
    const many = Array.from({ length: 12 }, (_, n) => quantity({ id: `candidate:q${n}`, recordIndex: n + 1, value: String(100 + n), ai: { disagrees: { value: String(900 + n), unit: "therm", quote: `Row ${n}`, page: 1 } } }));
    const first = await openPanel({ readings: many });
    await ready();
    fireEvent.click(within(field("quantity")).getByRole("button", { name: "Show all 12" }));
    expect(within(field("quantity")).getAllByText("Sustentra's AI read a different value here")).toHaveLength(12);
    first.unmount();
    await openPanel();
    await ready();
    expect(document.querySelector(".s1-dp-notes")).toBeNull();
  });
});
