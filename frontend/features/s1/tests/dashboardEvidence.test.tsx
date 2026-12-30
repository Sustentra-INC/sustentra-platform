import { describe, expect, it, vi } from "vitest";


import {
  coverageFromRecalculation,
  METHOD_CHECK_RULE_IDS,
  missingReportedTotals,
  type Recalculation,
} from "../api/recalculation";
import { coverageRules } from "../fixtures/verification/coverageRules";
import { dashboardFigures } from "../utils/engagementActivity";
import workbookExample from "./fixtures/recalculationWorkbookExample.json";

// These tests cover the coverage checks themselves: run them with coverage shown (constants/features.ts).
vi.mock("../constants/features", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../constants/features")>()),
  SHOW_COVERAGE: true,
}));

/** Claire's workbook example: reviewed gas and electricity bills, reported totals entered. */
const RESULT = workbookExample as unknown as Recalculation;

/** What the backend returns for a brand-new engagement: no documents, a start date and no end date. */
const EMPTY: Recalculation = {
  engagement_id: "ENG-NEW",
  gwp_set: "AR5",
  reporting_period: { start: "2026-10-08", end: null },
  tolerance_pct: 5,
  categories: {
    stationary_combustion: null,
    mobile_combustion: null,
    purchased_electricity_location_based: null,
    purchased_electricity_market_based: null,
  },
  scope_totals: { scope1: null, scope2_location: null, scope2_market: null },
  comparisons: [],
  needs_input: [],
  awaiting_review: [],
  excluded: [],
  not_recalculated: ["Scope 1 process sources"],
  documents_considered: 0,
};

/** The workbook example with no reported total for the given headline data points. */
const withoutReported = (...keys: string[]): Recalculation => ({
  ...RESULT,
  comparisons: RESULT.comparisons.map((c) =>
    keys.includes(c.key) ? { ...c, reported: null, difference: null, difference_pct: null, status: "not_reported" } : c
  ),
});

/** Setup takes these data points out of scope, as `outOfScopeDataPoints` does. */
const withoutScope = (result: Recalculation, ...keys: string[]): Recalculation => {
  const stub = (key: string) => ({
    ...result.comparisons[0],
    key,
    data_point: key,
    reported: null,
    recalculated: null,
    difference: null,
    difference_pct: null,
  });
  // The backend lists every data point; the older fixture lacks some, so add what is missing.
  const have = new Set(result.comparisons.map((c) => c.key));
  const all = [...result.comparisons, ...keys.filter((k) => !have.has(k)).map(stub)];
  return { ...result, comparisons: all.map((c) => (keys.includes(c.key) ? { ...c, status: "not_in_scope" as const } : c)) };
};
/** The workbook example covers gas and electricity only: the other two sources are out of scope. */
const GAS_AND_ELECTRICITY = (result: Recalculation) => withoutScope(result, "mobile_combustion_total", "fugitive_total");

const figuresFor = (coverage: Parameters<typeof dashboardFigures>[0]["coverage"]) =>
  dashboardFigures({ evidence: [], values: [], asks: [], findings: [], coverage });

describe("dashboard evidence figures: live coverage", () => {
  it("counts only evidence checks, not the method checks Coverage & requests also lists", () => {
    const rules = coverageFromRecalculation(EMPTY);
    // The live rules include a GWP basis (always present) and an unset period (missing) ...
    expect(rules.find((r) => r.ruleId === "COV-GWP")?.status).toBe("inputs_present");
    expect(rules.find((r) => r.ruleId === "COV-PERIOD")?.status).toBe("inputs_missing");

    // ... and neither is evidence for a data point. With nothing uploaded, the four in-scope
    // sources have no documents yet.
    expect(figuresFor(rules).coverage).toMatchObject({ present: 0, missing: 4, inScope: 4 });
  });

  it("flags a missing reported total on its own rule, not as a data point missing evidence", () => {
    const result = GAS_AND_ELECTRICITY(withoutReported("scope1_total"));
    const rules = coverageFromRecalculation(result);
    expect(rules.find((r) => r.ruleId === "COV-REPORTED")).toMatchObject({
      status: "inputs_missing",
      reason: "Reported value not entered for Scope 1 (Total).",
    });
    expect(missingReportedTotals(result)).toEqual(["Scope 1 (Total)"]);
    // Gas, location-based and market-based electricity: the evidence checks with inputs present.
    expect(figuresFor(rules).coverage).toMatchObject({ present: 3, missing: 0 });
  });

  it("names every method check the recalculation can produce", () => {
    const everything: Recalculation = {
      ...RESULT,
      excluded: [{ document_id: "GAS-1", record: "gas.pdf", canonical_type_id: "CT-S1-FUELQTY", period: "", reason: "withdrawn" }],
    };
    const ids = coverageFromRecalculation(everything).map((r) => r.ruleId);
    expect(METHOD_CHECK_RULE_IDS.filter((id) => !ids.includes(id))).toEqual([]);
  });
});

describe("dashboard evidence figures: demo coverage", () => {
  it("counts every fixture rule, as before", () => {
    expect(coverageRules.some((r) => METHOD_CHECK_RULE_IDS.includes(r.ruleId))).toBe(false);
    const figures = figuresFor(coverageRules);
    const count = (status: string) => coverageRules.filter((r) => r.status === status).length;
    expect(figures.coverage).toEqual({
      present: count("inputs_present"),
      awaitingReview: 0,
      needsChoice: 0,
      missing: count("inputs_missing"),
      obtained: count("inputs_present"),
      inScope: count("inputs_present") + count("inputs_missing"),
      notApplicable: count("not_applicable"),
      outOfScope: count("out_of_scope"),
    });
    // The live dashboard's own rows; the demo sets neither.
    expect(figures.reportingPeriodIncomplete).toBeUndefined();
    expect(figures.reportedTotalsMissing).toBeUndefined();

  });
});
