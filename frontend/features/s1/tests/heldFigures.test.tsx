/**
 * PRO-117 review: an empty figure gives its own total's reason, and a figure that was worked stays on screen.
 * The fixture holds real responses of the recalculation service, one per case.
 */
import { describe, expect, it } from "vitest";

import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import { NO_MARKET_FACTOR, recalculationRows, type Recalculation } from "../api/recalculation";
import fixture from "./responses/heldFigures.json";

const cases = fixture as unknown as Record<"mobileLacking" | "heatingLacking" | "nothingAcceptedBlendOnly" | "blendNoSplit", Recalculation>;
const lineOf = (result: Recalculation, id: string) => liveResultsFromRecalculation(result).lines.find((l) => l.id === id)!;

describe("each empty figure gives its own total's reason", () => {
  const results = liveResultsFromRecalculation(cases.mobileLacking);
  const mobile = cases.mobileLacking.methodology_gate!.categories.mobile_combustion.message;

  it("Scope 1 gas rows name what Scope 1 lacks, never the market-based figure", () => {
    const rows = results.gasRows.filter((r) => r.group === "Scope 1");
    expect(rows.length).toBeGreaterThan(0);
    for (const row of rows) expect(row.state).toMatchObject({ label: "Not available", detail: mobile });
  });

  it("the market-based box never blames a Scope 1 fuel", () => {
    expect(results.boxTotals.scope2_market!.state).toMatchObject({ label: "Not available", detail: NO_MARKET_FACTOR });
  });
});

describe("a category worked beside a held one", () => {
  const results = liveResultsFromRecalculation(cases.heatingLacking);

  it("shows its own figure; only the total is empty, naming what lacks the factor", () => {
    const electricity = lineOf(cases.heatingLacking, "s2l-electricity");
    expect(electricity.recomputed).toBeCloseTo(348.148, 3);
    expect(electricity.state?.label).not.toBe("Not available");
    expect(results.boxTotals.scope2_location!.recomputed).toBeNull();
    expect(results.boxTotals.scope2_location!.state).toMatchObject({
      label: "Not available",
      detail: cases.heatingLacking.methodology_gate!.categories.purchased_heating_location_based.message,
    });
  });
});

describe("lines that no missing factor touches, in a held scope", () => {
  it.each([
    ["mobileLacking", "s1-process"],
    ["mobileLacking", "s1-agricultural"],
    ["heatingLacking", "s2l-cooling"],
    ["heatingLacking", "s2m-cooling"],
  ] as const)("%s: %s says it is not calculated yet, not that a factor is not available", (name, id) => {
    expect(lineOf(cases[name], id).state).toMatchObject({ label: "Not calculated yet" });
  });

  it.each(["s2l-heating", "s2m-heating"])("%s is held and says why", (id) => {
    const basis = id.startsWith("s2m") ? "market" : "location";
    const line = lineOf(cases.heatingLacking, id);
    expect(line.recomputed).toBeNull();
    expect(line.state).toMatchObject({
      label: "Not available",
      detail: cases.heatingLacking.methodology_gate!.categories[`purchased_heating_${basis}_based`].message,
    });
  });
});

describe("an empty market-based facility figure", () => {
  it("says why beside it, not that there is no data quality signal", () => {
    const facilities = lineOf(cases.mobileLacking, "s2m-electricity").facilities!;
    expect(facilities.length).toBeGreaterThan(0);
    for (const facility of facilities) {
      expect(facility.recomputed).toBeNull();
      expect(facility.cause).toContain(NO_MARKET_FACTOR);
      expect(facility.cause).not.toContain("no data quality signal");
    }
  });
});

describe("no Scope 1 source accepted", () => {
  const results = liveResultsFromRecalculation(cases.nothingAcceptedBlendOnly);

  it("the Scope 1 box waits for Methodology review rather than saying there is no evidence", () => {
    const state = results.boxTotals.scope1!.state!;
    expect(state.label).toBe("Awaiting Methodology accept");
    expect(state.detail).toContain("Scope 1 emission factor source");
  });

  it("a worked line beside the held ones says why it is blank", () => {
    const fugitive = lineOf(cases.nothingAcceptedBlendOnly, "s1-fugitive");
    expect(fugitive.recomputed).toBeNull();
    expect(fugitive.state).toMatchObject({ label: "Awaiting Methodology accept" });
  });
});

describe("Data points for Scope 1 HFCs", () => {
  it("say the per-gas total is not compared, in plain words", () => {
    const row = recalculationRows(cases.blendNoSplit).find((r) => r.methodologyFieldId === "scope1_hfcs")!;
    expect(row.checkReason).toContain("Per-gas HFC, PFC and SF6 totals are not compared yet.");
  });

  it("the unsplit blend note keeps 'still counts' only where the total has a figure", () => {
    const gas = (result: Recalculation) => liveResultsFromRecalculation(result).gasRows.find((r) => r.key === "scope1_hfcs")!;
    expect(gas(cases.blendNoSplit).state?.detail).toContain("It still counts in the totals.");
  });
});
