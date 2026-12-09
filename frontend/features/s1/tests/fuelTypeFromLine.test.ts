import { describe, expect, it } from "vitest";

import { fuelTypeNotes } from "../components/SupportingSchedule";

const line = { source: "line" as const, label: "From the line", line_key: "s1-stationary-natural-gas", fuel: "Natural Gas", placed_by: "M. Osei", placed_at: "2026-12-02T15:00:00.000Z" };

describe("where a record's fuel type came from (B-11)", () => {
  it("says it was taken from the line, by whom and when", () => {
    const [note] = fuelTypeNotes({ fuel_type_source: line });
    expect(note).toMatch(/^Fuel type taken from the line \(placed by M\. Osei, .+\)$/);
  });

  it("leaves out what the server did not say", () => {
    expect(fuelTypeNotes({ fuel_type_source: { ...line, placed_at: null } })).toEqual(["Fuel type taken from the line (placed by M. Osei)"]);
    expect(fuelTypeNotes({ fuel_type_source: { ...line, placed_by: null, placed_at: null } })).toEqual(["Fuel type taken from the line"]);
  });

  it("says a fuel that differs from the line's needs a check", () => {
    expect(
      fuelTypeNotes({
        fuel_type_source: { source: "document", label: null, line_key: line.line_key, fuel: "Diesel", placed_by: null, placed_at: null },
        fuel_type_flags: ["fuel_type_differs_from_line"],
      })
    ).toEqual(["Fuel type differs from the line: check which is right"]);
  });

  it("says nothing for a record whose fuel is its own", () => {
    expect(fuelTypeNotes({})).toEqual([]);
  });
});
