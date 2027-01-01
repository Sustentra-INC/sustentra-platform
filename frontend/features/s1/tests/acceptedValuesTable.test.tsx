/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AcceptedValuesRow, LineSchedule, ScheduleRow } from "../api/evidenceTree";
import { AcceptedValuesTable, acceptedRows } from "../components/AcceptedValuesTable";
import { activityQuantityNote } from "../components/SupportingSchedule";
import type { ReviewValue } from "../types/review";

/** The accepted values table (PRO-105, PRO-64): Claire's "Data Point Review" sheet, rows 8 to 15. */

const row = (over: Partial<ScheduleRow> = {}) =>
  ({
    record_key: "k1", accepted: true, decision: "accepted", date: { start: "2025-01-01", end: "2025-01-31", days: 31, label: "Service period" },
    activity_quantity: { value: 120, unit: "therm" }, cells: {}, saved_by: { name: "M. Osei", at: "2025-03-02T10:00:00" }, document_id: "jan", file_name: "jan.pdf", page: 2, candidate_id: "c1", ...over,
  }) as ScheduleRow;
const record = (over: Partial<AcceptedValuesRow> = {}): AcceptedValuesRow => ({
  period_date: "02/01/25 – 02/28/25", activity_quantity: [{ number: 128.4, unit: "MMBtu" }], other_values: [], description: null,
  source: { document_id: "feb", file_name: "feb.pdf", candidate_id: "c9" }, accepted_by: { name: "Casey Quinn", at: "2025-03-02T14:41:00" }, ...over,
});
const schedule = (rows: AcceptedValuesRow[]) => ({ columns: [{ key: "heat_content", label: "Heat content (HHV)", unit_in_cells: true }], accepted_values: { rows } }) as unknown as LineSchedule;
const shown = (...rows: ScheduleRow[]) => rows.map((r) => ({ row: r, notes: [] }));

afterEach(cleanup);

describe("one row per accepted record", () => {
  it("puts a record and values accepted one by one in one table, earliest first, no date last", () => {
    const rows = acceptedRows(
      schedule([record()]),
      shown(row({ record_key: "none", document_id: "x", file_name: "x.pdf", date: { start: null, end: null, days: null, label: "" } as ScheduleRow["date"] }), row()),
    );
    expect(rows.map((r) => r.fileName)).toEqual(["jan.pdf", "feb.pdf", "x.pdf"]);
  });

  it("does not list a record twice, and keeps the note its row carries", () => {
    const rows = acceptedRows(schedule([record()]), [{ row: row({ document_id: "feb", file_name: "feb.pdf", candidate_id: "c9" }), notes: ["Not counted yet — waiting on Fuel type"] }]);
    expect(rows).toHaveLength(1);
    expect(rows[0].notes).toEqual(["Not counted yet — waiting on Fuel type"]);
  });

  it("shows a quantity as its document prints it, and a second one with it", () => {
    const readings = [{ documentId: "feb", methodologyFieldId: "activity_quantity", value: "128.4", unit: "MMBtu", rawText: "1,284", asPrinted: { value: "1,284", unit: "therm", converted: true } } as unknown as ReviewValue];
    const [r] = acceptedRows(schedule([record({ activity_quantity: [{ number: 128.4, unit: "MMBtu" }, { number: 1246, unit: "ccf" }] })]), [], readings);
    expect(r.quantities.map((q) => q.text)).toEqual(["1,284 therm", "1,246 ccf"]);
  });

  it("leaves out what is empty; a real 0 stays", () => {
    const [empty] = acceptedRows(schedule([record({ activity_quantity: [{ number: null, unit: "therm" }] })]), []);
    expect(empty.quantities).toEqual([]);
    const [zero] = acceptedRows(schedule([record({ activity_quantity: [{ number: 0, unit: "therm" }] })]), []);
    expect(zero.quantities[0].text).toBe("0 therm");
  });
});

describe("the table", () => {
  const draw = (rows: AcceptedValuesRow[]) => {
    const onOpenDocument = vi.fn();
    render(<AcceptedValuesTable rows={acceptedRows(schedule(rows), [])} onOpenDocument={onOpenDocument} />);
    return onOpenDocument;
  };
  const headers = () => screen.getAllByRole("columnheader").map((h) => h.textContent);

  it("has the sheet's columns; Other values and Description only when a row has one", () => {
    draw([record()]);
    expect(headers()).toEqual(["Period / Date", "Activity quantity", "Source", "Accepted by"]);
    cleanup();
    draw([record({ other_values: [{ label: "Heat content (HHV)", number: 1036, unit: "Btu/scf", value: null }, { label: "Meter set", number: null, unit: null, value: "North yard" }], description: "Split between two buildings" })]);
    expect(headers()).toEqual(["Period / Date", "Activity quantity", "Other values", "Description", "Source", "Accepted by"]);
    expect(screen.getByRole("table")).toHaveTextContent("Heat content (HHV): 1,036 Btu/scfMeter set: North yardSplit between two buildings");
  });

  it("each value opens the document at that value, and the file icon opens the file", () => {
    const open = draw([record({ other_values: [{ label: "Meter set", number: null, unit: null, value: "North yard" }] })]);
    fireEvent.click(screen.getByRole("button", { name: "Period / Date 02/01/25 – 02/28/25: open feb.pdf" }));
    expect(open).toHaveBeenLastCalledWith("feb", "record:period");
    fireEvent.click(screen.getByRole("button", { name: "Activity quantity 128.4 MMBtu: open feb.pdf" }));
    expect(open).toHaveBeenLastCalledWith("feb", "record:quantity");
    fireEvent.click(screen.getByRole("button", { name: "Other values Meter set: North yard: open feb.pdf" }));
    expect(open).toHaveBeenLastCalledWith("feb", "record:Meter set");
    fireEvent.click(screen.getByRole("button", { name: "Open feb.pdf" }));
    expect(open).toHaveBeenLastCalledWith("feb", "record:quantity");
  });

  it("a description opens the document at it, and two other values of one name open their own", () => {
    const other = (value: string) => ({ label: "Site load", number: null, unit: null, value });
    const open = draw([record({ other_values: [other("A"), other("B")], description: "Split between two buildings" })]);
    fireEvent.click(screen.getByRole("button", { name: "Description Split between two buildings: open feb.pdf" }));
    expect(open).toHaveBeenLastCalledWith("feb", "record:description");
    fireEvent.click(screen.getByRole("button", { name: "Other values Site load: A: open feb.pdf" }));
    expect(open).toHaveBeenLastCalledWith("feb", "record:Site load");
    fireEvent.click(screen.getByRole("button", { name: "Other values Site load: B: open feb.pdf" }));
    expect(open).toHaveBeenLastCalledWith("feb", "record:Site load#2");
  });

  it("a record that has only a distance has it as its activity quantity", () => {
    const open = draw([record({ activity_quantity: [], other_values: [{ label: "Distance", number: 412, unit: "mi", value: null }] })]);
    expect(headers()).not.toContain("Other values");
    fireEvent.click(screen.getByRole("button", { name: "Activity quantity 412 mi: open feb.pdf" }));
    expect(open).toHaveBeenLastCalledWith("feb", "record:Distance");
  });

  it("says who accepted it on hover and to the keyboard: initials, never an email", () => {
    draw([record({ accepted_by: { name: "casey.quinn@example.com", at: "2025-03-02T14:41:00" } })]);
    const clock = screen.getByRole("img", { name: /^Accepted by CQ · 03\/02\/25, 2:41\sPM$/ });
    expect(clock).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("table")).not.toHaveTextContent("Accepted by CQ");
    fireEvent.focus(clock);
    expect(within(clock).getByText(/^Accepted by CQ/)).toBeInTheDocument();
    fireEvent.blur(clock);
    expect(within(clock).queryByText(/^Accepted by CQ/)).toBeNull();
    expect(document.body.innerHTML).not.toContain("example.com");
  });
});

describe("the activity quantity's name (document review sheet, C43 to C46)", () => {
  const note = (category: string, level2_label: string) => activityQuantityNote({ line: { category, level2_label }, activity_quantity_note: "Activity quantity: from the server" } as LineSchedule);
  it("is the sheet's for the categories it names, and the server's for the rest", () => {
    expect(note("stationary", "Natural gas")).toBe("Activity quantity: Fuel quantity");
    expect(note("mobile", "Diesel")).toBe("Activity quantity: Fuel quantity");
    expect(note("purchased_energy", "Electricity")).toBe("Activity quantity: Electricity quantity");
    expect(note("contractual", "RECs")).toBe("Activity quantity: Certificates retired");
    const distance = { activity_quantity: [], other_values: [{ label: "Distance", number: 412, unit: "mi", value: null }] };
    const mobile = (rows: object[]) => activityQuantityNote({ line: { category: "mobile", level2_label: "Diesel" }, accepted_values: { rows } } as unknown as LineSchedule);
    expect(mobile([distance])).toBe("Activity quantity: Distance");
    expect(mobile([distance, { activity_quantity: [{ number: 5, unit: "gal" }], other_values: [] }])).toBe("Activity quantity: Fuel quantity");
    expect(note("purchased_energy", "Steam")).toBe("Activity quantity: from the server");
    expect(note("fugitive", "R-410A")).toBe("Activity quantity: from the server");
  });
});

describe("PRO-76: the Accepted by clock shows the initials from Setup", () => {
  it("uses the server's initials, not ones worked out from the name", () => {
    const rows = [record({ accepted_by: { name: "Casey Quinn", initials: "KQ", at: "2025-03-02T14:41:00" } })];
    render(<AcceptedValuesTable rows={acceptedRows(schedule(rows), [])} onOpenDocument={vi.fn()} />);
    // The initials are Setup's; on hover and to screen readers the person is named in full.
    const clock = screen.getByRole("img", { name: /^Accepted by Casey Quinn · / });
    expect(clock).not.toHaveAttribute("title"); // one tooltip, not the browser's on top of ours
    fireEvent.focus(clock);
    expect(within(clock).getByText(/^Accepted by Casey Quinn · /)).toBeInTheDocument();
  });
});
