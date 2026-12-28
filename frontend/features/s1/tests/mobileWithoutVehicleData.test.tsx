import { describe, expect, it } from "vitest";

import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import { buildRecalculation } from "../demo-backend/recalcDataRollup";

/** PRO-97: a fuel no record gives vehicle data for has CO2 only; its CH4 and N2O are empty, as the server sends them. */
function twoFuels() {
  const r = structuredClone(buildRecalculation("ENG-CASCADE-2025"));
  const mobile = r.categories.mobile_combustion!;
  const step = (label: string, result: number) => ({ label, formula: "Fuel x EF", inputs: {}, result, result_unit: "t" });
  const base = { ...mobile.lines[0], biogenic_co2_t: 0 };
  mobile.lines = [
    { ...base, key: "Diesel Fuel", flags: ["ch4_n2o_need_vehicle_data"], mass_t: { CO2: 1.021, CH4: null, N2O: null },
      steps: [step("CO2 (Eq 1)", 1.021)] },
    { ...base, key: "Motor Gasoline", flags: [], mass_t: { CO2: 0.878, CH4: 0.000005, N2O: 0.000002 },
      steps: [step("CO2 (Eq 1)", 0.878), step("CH4 (Eq 4) Cars", 0.000005), step("N2O (Eq 4) Cars", 0.000002)] },
  ];
  delete r.rollup!.categories.mobile_combustion!.gas_split;
  return r;
}

describe("a vehicle fuel with no CH4 or N2O", () => {
  it("keeps its figure and its total step, so both fuels are there to examine", () => {
    const mobile = liveResultsFromRecalculation(twoFuels()).lines.find((l) => l.id === "s1-mobile")!;
    expect(mobile.facilities!.map((f) => f.recomputed !== null)).toEqual([true, true]);
    expect(mobile.facilities![0].recomputed).toBeCloseTo(1.021, 6);
    expect(mobile.facilities!.map((f) => f.steps!.at(-1)!.step)).toEqual(["Total CO₂e", "Total CO₂e"]);
  });

  it("still gives no total when a gas with a working has no factor", () => {
    const r = twoFuels();
    r.categories.mobile_combustion!.lines[1].mass_t.CH4 = null;
    const mobile = liveResultsFromRecalculation(r).lines.find((l) => l.id === "s1-mobile")!;
    expect(mobile.facilities![1].recomputed).toBeNull();
  });
});
