// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { recordMarks } from "../document-panel/highlights";
import { FieldNotes, RecordNotes } from "../document-panel/notes";
import type { RecordFields } from "../document-panel/recordClient";
import type { RecordForm } from "../document-panel/recordForm";
import type { ReviewValue } from "../types/review";

/** PRO-176: a Date record of a ticket whose date was read as the start and end of a period. */

const FIELDS = { category: "stationary", quantity_label: "Fuel quantity", level2: false, reference_labels: [], add_a_value: [] } as unknown as RecordFields;
const FORM = { dateKind: "date", start: "", end: "", date: "03/07/25", dateLocation: null, periodLocation: null,
  quantity: { number: "", unit: "", numberLocation: null, unitLocation: null }, second: null, others: [], references: [], description: "" } as unknown as RecordForm;
const reading = (field: string, over: Partial<ReviewValue> = {}) =>
  ({ id: field, documentId: "d1", methodologyFieldId: field, value: "2025-03-07", page: 1, record: [], reviewState: "to_review", whatItIs: field,
    anchor: { kind: "cell", sheet: "Ticket", row: 3, column: 2 }, ...over }) as unknown as ReviewValue;
const dateMarks = (...readings: ReviewValue[]) => recordMarks(FORM, FIELDS, readings, false).filter((m) => m.field === "period").map((m) => m.id);

afterEach(cleanup);

describe("a Date record read as one printed date", () => {
  it("highlights where the date was read", () => {
    expect(dateMarks(reading("service_period_start"), reading("service_period_end"))).toHaveLength(1);
  });

  it("highlights the transaction date where there is one", () => {
    const transaction = reading("transaction_date", { anchor: { kind: "cell", sheet: "Ticket", row: 9, column: 1 } });
    const marks = recordMarks(FORM, FIELDS, [transaction, reading("service_period_start")], false).filter((m) => m.field === "period");
    expect(marks.map((m) => m.anchor)).toEqual([transaction.anchor]);
  });

  it("does not say the date is not found when the Date box holds it", () => {
    render(
      <RecordNotes form={FORM} fields={FIELDS} readings={[reading("service_period_start", { missing: true }), reading("service_period_end", { missing: true })]} accepted={false}>
        <FieldNotes field="period" />
      </RecordNotes>
    );
    expect(screen.queryByText("Not found on the document")).toBeNull();
  });
});

describe("a period read from a table of one date per row (flag 272)", () => {
  const PERIOD = { ...FORM, dateKind: "period", start: "01/07/25", end: "03/07/25" } as unknown as RecordForm;
  const at = (field: string, iso: string, row: number) =>
    reading(field, { id: `${field}-${row}`, value: iso, anchor: { kind: "cell", sheet: "Log", row, column: 0 } });
  const rows = (field: string) => {
    const readings = [at(field, "2025-01-07", 2), at(field, "2025-02-07", 3), at(field, "2025-03-07", 4)];
    const total = [{ field: "quantity" as const, text: "9", span: null, anchor: { kind: "cell" as const, sheet: "Log", row: 5, column: 1 }, rawText: "9" }];
    const form = { ...PERIOD, quantity: { number: "9", unit: "", numberLocation: null, unitLocation: null } } as unknown as RecordForm;
    return recordMarks(form, FIELDS, readings, false, total).filter((m) => m.field === "period").map((m) => (m.anchor as { row: number }).row);
  };

  it.each(["service_period_start", "service_period_end"])("marks both ends when only %s dates were read", (field) => {
    expect(rows(field)).toEqual([2, 4]);
  });
});
