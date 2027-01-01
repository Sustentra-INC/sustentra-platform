import { describe, expect, it } from "vitest";
import { fieldsFromExtraction } from "../api/s1Backend";

const item = (record_index: number, record_type: string, unit: string) => ({
  candidate_id: `candidate::E::D::activity_quantity::r${record_index}`,
  evidence_id: "E",
  document_id: "D",
  field_name: "activity_quantity",
  display_label: "Activity quantity",
  normalized_value: 10,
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
});
