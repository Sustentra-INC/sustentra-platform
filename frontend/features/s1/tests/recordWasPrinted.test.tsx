// @vitest-environment jsdom
import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { encodeReviewCandidateToken, type BackendExtractionCandidateLike } from "../adapters/fieldAdapter";
import { reviewValuesFromFields } from "../adapters/reviewValueAdapter";
import { FieldNotes, RecordNotes } from "../document-panel/notes";
import type { RecordFields } from "../document-panel/recordClient";
import type { RecordForm } from "../document-panel/recordForm";
import type { ExtractedField } from "../types";

/** PRO-161: "was …" under an edited value is what the document prints, and is not said of an edit that equals it. */

const FIELDS = {
  category: "stationary", quantity_label: "Fuel quantity", quantity_second_label: null, level2: true, reference_labels: [], add_a_value: [],
  units: {
    quantity: [{ unit: "MMBtu", names: ["mmbtu"] }, { unit: "therms", names: ["therm", "therms", "thm"] }, { unit: "CCF", names: ["ccf"] }],
    heat_content: { energy: [{ unit: "MMBtu", names: ["mmbtu"] }, { unit: "therms", names: ["therm", "therms"] }], per: [{ unit: "scf", names: ["scf"] }, { unit: "CCF", names: ["ccf"] }] },
  },
} as unknown as RecordFields;
const pair = { number: "1", unit: "therms", numberLocation: null, unitLocation: null };
const FORM = { dateKind: "period", start: "", end: "", date: "", quantity: pair, second: null, secondInMain: false, description: "", reference: [],
  others: [{ id: "other-heat_content", type: "heat_content", label: "Heat content (HHV)", value: "", number: "1", unit: "" }] } as unknown as RecordForm;

interface Edit { name: string; raw: string; stored: string | number; unit: string | null; to: string; toUnit?: string; printedUnit?: string; converted?: boolean; accepted?: boolean }

function was(...edits: Edit[]): string[] {
  const fields = edits.map(({ name, raw, stored, unit, to, toUnit, printedUnit, converted = true, accepted = false }) => {
    const candidate = { candidate_id: `candidate::E::D::${name}`, evidence_id: "E", document_id: "D", field_name: name, display_label: name,
      raw_value: raw, normalized_value: stored, unit, validation_flags: converted ? ["unit_converted"] : [] } as BackendExtractionCandidateLike;
    return { documentId: "D", canonicalTypeId: "CT-S1-FUELQTY", fieldKey: `candidate:${candidate.candidate_id}`, reviewToken: encodeReviewCandidateToken(candidate),
      fieldLabel: name, value: String(stored), unit, ...(printedUnit ? { printedUnit } : {}), valueProperties: [], fieldState: "populated", snippet: null,
      reviewStatus: accepted ? "accepted" : "corrected", correctedValue: accepted ? null : to, correctedUnit: toUnit ?? null, valueOrigin: "extracted", recordIndex: null } as unknown as ExtractedField;
  });
  const readings = reviewValuesFromFields(fields, []);
  render(
    <RecordNotes form={FORM} fields={FIELDS} readings={readings} accepted={false}>
      {["quantity", "other:other-heat_content", "top"].map((f) => <FieldNotes key={f} field={f} />)}
    </RecordNotes>
  );
  const said = [...document.querySelectorAll(".s1-xr-was")].map((n) => n.textContent ?? "");
  cleanup();
  return said.sort();
}

const quantity = (to: string, toUnit: string, raw = "2468", stored = 246.8): Edit => ({ name: "activity_quantity", raw, stored, unit: "MMBtu", to, toUnit, printedUnit: "therms" });
const unitWord = (to: string): Edit => ({ name: "activity_unit", raw: "therms", stored: "MMBtu", unit: null, to });
const heat = (to: string, toUnit: string, printedUnit: string | undefined = "therms/CCF"): Edit => ({ name: "heat_content", raw: "1.0370", stored: 0.001037, unit: "MMBtu/scf", to, toUnit, printedUnit });

afterEach(cleanup);

describe("was, under an edited value", () => {
  it.each([["2468", "therm"], ["2,468", "therms"], ["246.8", "MMBtu"]])("says nothing of an edit to %s %s, which is what is printed", (to, unit) => {
    expect(was(quantity(to, unit), unitWord(unit === "MMBtu" ? "MMBtu" : unit))).toEqual([]);
  });

  it("says the printed number of a real change", () => {
    expect(was(quantity("1781", "therm", "9781", 978.1), unitWord("therm"))).toEqual(["was 9,781"]);
    expect(was(quantity("246.8", "therms"))).toEqual(["was 2,468"]); // the stored number in another unit is a change
  });

  it("says the printed unit of a real change of unit", () => {
    expect(was(unitWord("CCF"))).toEqual(["was therms"]);
  });

  it("says the printed unit when the same number is put in the unit it is stored in", () => {
    expect(was(quantity("2468", "MMBtu"), unitWord("MMBtu"))).toEqual(["was therms"]);
    // as Accept saves it: the unit equals the stored one, so it is accepted and only the number is edited
    expect(was(quantity("2468", "MMBtu"), { ...unitWord("MMBtu"), accepted: true })).toEqual(["was therms"]);
    expect(was(quantity("2468", "CCF"), unitWord("CCF"))).toEqual(["was therms"]);
    expect(was(unitWord("MMBtu"))).toEqual(["was therms"]);
  });

  it("says both when the number is another one and the unit is the stored one", () => {
    const accepted = { ...unitWord("MMBtu"), accepted: true };
    expect(was(quantity("999", "MMBtu"), accepted)).toEqual(["was 2,468", "was therms"]);
    // The quantity kept its printed unit: the accepted unit has nothing to say.
    expect(was(quantity("999", "therms"), accepted)).toEqual(["was 2,468"]);
  });

  it("says a credit printed in brackets as it is printed, not the converted figure", () => {
    const credit = (to: string) => quantity(to, "MMBtu", "(120)", -12);
    expect(was(credit("-15"), { ...unitWord("MMBtu"), accepted: true })).toContain("was (120)");
    expect(was(credit("-15"))).not.toContain("was -12");
  });

  it("says the unit of a heat content when only that was changed, and the number when no unit is printed", () => {
    expect(was(heat("1.0370", "MMBtu/CCF"))).toEqual(["was therms/CCF"]);
    expect(was(heat("1.037", "MMBtu/scf", ""))).toEqual(["was 1.0370"]);
  });

  it("is the same for a figure stored as it is printed", () => {
    const ccf = { name: "activity_quantity", raw: "9781", stored: 9781, unit: "ccf", converted: false };
    expect(was({ ...ccf, to: "1781" })).toEqual(["was 9,781"]);
    expect(was({ ...ccf, to: "9,781", toUnit: "CCF" })).toEqual([]);
  });

  it.each([["0.001037", "MMBtu/scf"], ["1.037", "therms/CCF"], ["1.0370", "therm/ccf"]])("says nothing of a heat content put back as %s %s", (to, unit) => {
    expect(was(heat(to, unit))).toEqual([]);
  });

  it("says the printed heat content of a real change, with a printed unit or none", () => {
    expect(was(heat("1.05", "therms/CCF"))).toEqual(["was 1.0370"]);
    expect(was(heat("0.00105", "MMBtu/scf", ""))).toEqual(["was 1.0370"]);
    expect(was(heat("1.037", "", ""))).toEqual([]);
  });
});
