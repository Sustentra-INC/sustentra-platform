/* @vitest-environment jsdom */
import { describe, expect, it } from "vitest";

import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import { FLAG_NOTE, recalculationRows, type Recalculation } from "../api/recalculation";
import liveExample from "./fixtures/recalculationLive.json";

/* V2 (27 Dec): the Recalculation inputs box is off the page, so each message names where its input is now. */
const base = () => structuredClone(liveExample) as unknown as Recalculation;

describe("where a missing input is entered now", () => {
  it("sends a missing scope total to the summary document it is read from", () => {
    const r = base();
    const out = r.rollup!.final_outputs.find((o) => o.key === "scope1_total")!;
    Object.assign(out, { reported: null, status: "not_reported", difference: null, difference_pct: null });
    Object.assign(r.rollup!.nodes.scope1_total, { status: "complete", missing: [] });
    expect(liveResultsFromRecalculation(r).boxTotals.scope1?.state).toMatchObject({
      label: "Reported total not entered",
      detail: "Accept the client's reported total on its summary document in Supporting documents to compare it.",
    });
  });

  it("sends a missing category total to its row, and names no place for vehicle groups", () => {
    const r = base();
    const missing = { reported: null, status: "not_reported", inputs_incomplete: false, reason: undefined };
    r.comparisons = r.comparisons.map((c) => ({ ...c, ...missing }) as typeof c);
    const reason = (key: string) => recalculationRows(r).find((row) => row.methodologyFieldId === key) as unknown as Record<string, unknown>;
    expect(JSON.stringify(reason("stationary_combustion_total"))).toContain("Enter the reported value in the inputs on its row on Verification.");
    expect(JSON.stringify(reason("scope1_total"))).toContain("Accept the client's reported total on its summary document in Supporting documents.");
    expect(FLAG_NOTE.ch4_n2o_need_vehicle_groups).toBe("No usable vehicle group, so CH₄ and N₂O are not calculated.");
  });

  it("names the removed box in no message of the results", () => {
    const r = base();
    for (const o of r.rollup!.final_outputs) if (/_(co2|ch4|n2o)$/.test(o.key)) o.status = "needs_unit";
    for (const c of Object.values(r.rollup!.categories)) c.gaps = [{ gap: "vehicle_groups_missing", gases: ["CH4"], affects_total: true }] as typeof c.gaps;
    const all = JSON.stringify([liveResultsFromRecalculation(r), recalculationRows(r), FLAG_NOTE]);
    expect(all.includes("Unit to confirm")).toBe(true);
    expect(all.match(/.{60}Recalculation inputs.{20}/g)).toBeNull();
  });

  it("says why CH₄ and N₂O are missing only where every vehicle open item is a record without its data (PRO-97)", () => {
    const words = (...keys: string[]) => {
      const r = base();
      r.rollup!.categories.mobile_combustion!.gaps = [{ gap: "vehicle_data_missing", gases: ["CH4", "N2O"], affects_total: true }] as
        NonNullable<typeof r.rollup>["categories"]["mobile_combustion"] extends { gaps: infer G } | undefined ? G : never;
      r.rollup!.nodes.scope1_total.status = "partial";
      r.needs_input = keys.map((key) => ({ kind: "vehicle_data", key, category: "mobile_combustion", message: "Open." })) as typeof r.needs_input;
      return JSON.stringify([liveResultsFromRecalculation(r), recalculationRows(r)]);
    };
    const neutral = "CH₄ and N₂O are not calculated for some records";
    const listed = `${neutral} without their vehicle data (vehicle type, model year, distance)`;
    expect(words("vehicle_data:diesel")).toContain(listed);
    for (const keys of [["vehicle_data:diesel:changed_total"], ["vehicle_data:diesel:earlier_lines"],
      ["vehicle_data:diesel", "vehicle_data:gasoline:changed_total"], []]) {
      expect(words(...keys)).toContain(neutral);
      expect(words(...keys)).not.toContain("without their vehicle data");
    }
    for (const note of [FLAG_NOTE.ch4_n2o_need_vehicle_data]) expect(note).toBe(`${neutral}.`);
  });
});
