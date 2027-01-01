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
