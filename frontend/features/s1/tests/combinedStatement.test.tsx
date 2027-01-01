import { describe, expect, it } from "vitest";
import { reviewValuesFromFields } from "../adapters/reviewValueAdapter";
import { fieldsFromExtraction } from "../api/s1Backend";

const item = (record_index: number, record_type: string, unit: string, field_name = "activity_quantity", value: string | number = 10) => ({
  candidate_id: `candidate::E::D::${field_name}::r${record_index}`,
  evidence_id: "E",
  document_id: "D",
  field_name,
  display_label: field_name,
  normalized_value: value,
  unit,
  record_index,
  record_type,
});

describe("a statement of both gas and electricity", () => {
  it("types each record's fields by its own service, not the document's", () => {
    const fields = fieldsFromExtraction(
      { items: [item(1, "CT-S1-FUELQTY", "MMBtu"), item(2, "CT-S2-ELEC", "MWh")] },
      [],
      "CT-S1-FUELQTY",
    );
    expect(fields.map((f) => f.canonicalTypeId)).toEqual(["CT-S1-FUELQTY", "CT-S2-ELEC"]);
  });

  it("shows each record's card under its own type and period", () => {
    const record = (n: number, type: string, start: string, end: string) => [
      item(n, type, "MMBtu"),
      item(n, type, "", "service_period_start", start),
      item(n, type, "", "service_period_end", end),
    ];
    const fields = fieldsFromExtraction(
      { items: [...record(1, "CT-S1-FUELQTY", "2025-05-03", "2025-06-02"), ...record(2, "CT-S2-ELEC", "2025-05-05", "2025-06-04")] },
      [],
      "CT-S1-FUELQTY",
    );
    const values = reviewValuesFromFields(fields, [{ documentId: "D", filename: "bill.pdf", detectedType: "Stationary fuel consumption record" } as never]);
    const [gas, power] = values.filter((v) => v.methodologyFieldId === "activity_quantity");
    expect([gas.period, power.period]).toEqual(["2025-05-03 to 2025-06-02", "2025-05-05 to 2025-06-04"]);
    expect(power.documentType).not.toBe(gas.documentType);
  });
});
