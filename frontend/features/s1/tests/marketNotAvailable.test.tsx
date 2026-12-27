import { describe, expect, it } from "vitest";

import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import { NO_MARKET_FACTOR, recalculationRows, type Recalculation } from "../api/recalculation";
import { buildRecalculation } from "../demo-backend/recalcDataRollup";

/** A market-based figure with no residual mix factor, as the server sends it (PRO-117): null, with the reason. */
function withoutResidual(): Recalculation {
  const r = structuredClone(buildRecalculation("ENG-CASCADE-2025"));
  const market = r.categories.purchased_electricity_market_based!;
  market.total_co2e = null;
  market.total_mass_t = { CO2: null, CH4: null, N2O: null };
  market.total_co2e_t = { CO2: null, CH4: null, N2O: null };
  market.lines.forEach((l) => (l.mass_t = { CO2: null, CH4: null, N2O: null }));
  const missing = [{ source: "purchased_electricity" as const, reason: "factor_not_available" as const }];
  for (const key of ["purchased_electricity_market_total", "scope2_market_total"]) {
    Object.assign(r.rollup!.nodes[key], { co2e_t: null, status: "incomplete", missing });
  }
  for (const o of r.rollup!.final_outputs.filter((f) => f.key.startsWith("scope2_market"))) {
    Object.assign(o, { recalculated: null, difference: null, difference_pct: null, status: "incomplete", reason: "factor_not_available" });
  }
  Object.assign(r.comparisons.find((c) => c.key === "scope2_market_total")!, {
    recalculated: null, difference: null, difference_pct: null, status: "not_recalculated", reason: "factor_not_available",
  });
  return r;
}

describe("market-based with no residual mix factor", () => {
  const results = liveResultsFromRecalculation(withoutResidual());
  const electricity = results.lines.find((l) => l.id === "s2m-electricity")!;

  it("shows no figure, never a 0, and says why", () => {
    expect(electricity.recomputed).toBeNull();
    expect(electricity.state).toMatchObject({ label: "Not available", detail: NO_MARKET_FACTOR });
    expect(electricity.facilities!.every((f) => f.recomputed === null)).toBe(true);
    expect(results.boxTotals.scope2_market!.recomputed).toBeNull();
    expect(results.boxTotals.scope2_market!.state).toMatchObject({ label: "Not available" });
  });

  it("leaves location-based as it was", () => {
    expect(results.boxTotals.scope2_location!.recomputed).not.toBeNull();
  });

  it("words the comparison row the same way", () => {
    const row = recalculationRows(withoutResidual()).find((r) => r.methodologyFieldId === "scope2_market_total")!;
    expect(row).toMatchObject({ recomputed: null, recomputeReason: "not available", checkReason: NO_MARKET_FACTOR });
  });
});
