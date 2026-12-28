import { describe, expect, it } from "vitest";

import { reviewValuesFromFields } from "../adapters/reviewValueAdapter";
import { mapBackendCandidateToExtractedField } from "../adapters/fieldAdapter";
import { fieldOfReading, recordMarks } from "../document-panel/highlights";
import { mergeForms, toForm, toRecord } from "../document-panel/recordForm";
import type { DocumentRecord, RecordFields } from "../document-panel/recordClient";

/* A gas bill that prints 1,000 CCF and "Billed Therms 1,037" (PRO-131): the therms count, so the main box holds them. */
const candidate = (field: string, value: number | string, unit: string | null, raw: string, flags: string[] = [], printed?: string) => ({
  candidate_id: `candidate::EV::DOC::${field}`, evidence_id: "EV", document_id: "DOC", field_name: field, display_label: field,
  raw_value: raw, normalized_value: value, unit, confidence: 0.9, validation_flags: flags,
  source_reference: { document_id: "DOC", page_number: 1, text_snippet: raw, bounding_box: { x: 0.1, y: 0.1, width: 0.1, height: 0.02 } },
  ...(printed ? { printed_unit: printed } : {}),
});

const readings = reviewValuesFromFields(
  [
    candidate("activity_quantity", 1000, "ccf", "1,000"),
    candidate("activity_unit", "ccf", null, "CCF"),
    candidate("alternate_quantity", 103.7, "MMBtu", "1,037", ["unit_converted"], "Therms"),
  ].map((c) => mapBackendCandidateToExtractedField(c, "CT-S1-FUELQTY")),
  []
);
const pair = (number: number, unit: string) => ({ number, unit, number_location: null, unit_location: null });
const record = (quantity: ReturnType<typeof pair>, second: ReturnType<typeof pair>): DocumentRecord => ({
  fuel: null, date_kind: "period", period_start: null, period_end: null, date: null, fuel_location: null, period_location: null,
  date_location: null, quantity, quantity_second: second, other_values: [], description: null, reference: [],
});
const turned = () => toForm(record(pair(103.7, "MMBtu"), pair(1000, "ccf")), readings, true);
const fields: RecordFields = { level2: false, quantity: "Activity quantity" } as unknown as RecordFields;
const reading = (field: string) => readings.find((v) => v.methodologyFieldId === field)!;

describe("a bill with two quantities, the second one counting", () => {
  it("shows the therms as the bill prints them in the main box, and sends them back as they are kept", () => {
    const form = turned();
    expect([form.quantity.number, form.quantity.unit]).toEqual(["1,037", "Therms"]);
    expect([form.second?.number, form.second?.unit]).toEqual(["1,000", "ccf"]);
    const sent = toRecord(form, fields, readings);
    expect([Number(sent.quantity.number), sent.quantity.unit]).toEqual([103.7, "MMBtu"]);
  });

  it("points each read value at the box that holds it", () => {
    const form = turned();
    expect(fieldOfReading(reading("alternate_quantity"), form, fields, readings)).toBe("quantity");
    expect(fieldOfReading(reading("activity_quantity"), form, fields, readings)).toBe("quantity_second");
    expect(fieldOfReading(reading("activity_unit"), form, fields, readings)).toBe("quantity_second");
    const boxes = recordMarks(form, fields, readings, false).map((m) => m.field);
    expect(boxes).toContain("quantity");
    expect(boxes).toContain("quantity_second");
  });

  it("keeps an edit with its quantity when the one that counts changes", () => {
    const before = turned();
    const mine = { ...before, quantity: { ...before.quantity, number: "1100" } };
    const theirs = toForm(record(pair(1000, "ccf"), pair(103.7, "MMBtu")), readings);
    const merged = mergeForms(before, mine, before, theirs);
    expect(merged.conflicts).toEqual([]);
    expect(merged.form.second?.number).toBe("1100");
    expect(merged.form.quantity.number).toBe("1,000");
    expect(merged.form.secondInMain).toBeUndefined();
  });
});
