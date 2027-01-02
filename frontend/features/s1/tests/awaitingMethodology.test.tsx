/* @vitest-environment jsdom */
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { openScope1 } from "./scope1";
import { afterEach, describe, expect, it, vi } from "vitest";

const responses = vi.hoisted(() => ({ byPath: {} as Record<string, unknown> }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => Promise.resolve(responses.byPath[path])),
}));

import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import type { CalculationLine, Recalculation, RecalculationReference } from "../api/recalculation";
import { BackendVerificationResults } from "../components/BackendVerificationResults";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EngagementConfig } from "../types";
import { buildResultBoxes } from "../utils/verificationTable";
import { useVerificationStore } from "../verification/verificationStore";
import calcLines from "./fixtures/calculationLines.json";
import liveExample from "./fixtures/recalculationLive.json";

/*
 * Claire's Q2 rule stays: until the GWP set and the emission factor sources are accepted on Methodology review, no CO2e is
 * served. The Verification page must still list every calculation line with its Step 1 activity, say once per category
 * that it awaits Accept, keep the company's reported figure, and let a reviewer open the line.
 */
const MESSAGE = "Awaiting Accept on Methodology review: accept the Scope 1 emission factor source there to calculate this.";

function gated(): Recalculation {
  const base = JSON.parse(JSON.stringify(liveExample)) as Recalculation;
  const lines = (JSON.parse(JSON.stringify(calcLines)) as CalculationLine[]).map((line) => ({
    ...line,
    results: { ...line.results, sum_co2e_t: null, total_co2e_t: null },
    difference_t: null,
    status: "awaiting_review" as const,
    recomputed_awaiting: { reason: "methodology_not_accepted", awaiting: ["ef_source_s1"], message: MESSAGE },
  }));
  const rollup = base.rollup!;
  for (const key of ["stationary_combustion", "mobile_combustion", "purchased_electricity"] as const) {
    rollup.categories[key] = { ...rollup.categories[key], status: "awaiting_methodology", message: MESSAGE };
  }
  for (const node of Object.values(rollup.nodes)) if (node.scope === "scope1") Object.assign(node, { co2e_t: null, status: "incomplete" });
  for (const output of rollup.final_outputs) {
    if (["scope1_total", "stationary_combustion_total", "mobile_combustion_total"].includes(output.key)) {
      Object.assign(output, { recalculated: null, difference: null, difference_pct: null, status: "incomplete", reason: "methodology_not_accepted" });
    }
  }
  return {
    ...base,
    engagement_id: "ENG-1",
    categories: { ...base.categories, stationary_combustion: null, mobile_combustion: null },
    calculation_lines: lines,
    methodology_gate: { awaiting: ["ef_source_s1"], messages: [MESSAGE], categories: {} },
  } as unknown as Recalculation;
}

describe("the Verification table while Methodology review has not accepted the sources", () => {
  const result = gated();
  const { lines, boxTotals } = liveResultsFromRecalculation(result);
  const line = Object.fromEntries(lines.map((l) => [l.id, l]));

  it("keeps every calculation line as a row with its Step 1 activity and no CO2e", () => {
    const stationary = line["s1-stationary"];
    expect(stationary.facilities).not.toBeNull();
    const own = (calcLines as unknown as CalculationLine[]).filter((l) => l.counts_toward === "stationary" && l.category !== "biogenic");
    expect(stationary.facilities?.map((f) => f.facilityId)).toEqual(own.map((l) => l.key));
    for (const facility of stationary.facilities ?? []) {
      expect(facility.recomputed).toBeNull();
      expect(facility.note).toMatch(/^Step 1: [\d,.]+ \S+/);
    }
    expect(stationary.recomputed).toBeNull();
    expect(line["s1-mobile"].facilities?.length).toBe(1);
  });

  it("does not crash on a Step 1 with no total, ignores renamed labels, and skips lines outside the boundary", () => {
    const next = gated();
    const base = next.calculation_lines!;
    const elec = base.find((l) => l.counts_toward === "purchased_energy")!;
    next.calculation_lines = [
      ...base.map((l) =>
        l.counts_toward === "stationary" && l.category !== "biogenic"
          ? { ...l, step1: { ...l.step1, total: { quantity: null, unit: null } } }
          : l.key === elec.key
            ? { ...l, level2: "Power (renamed)" }
            : l,
      ),
      { ...base.find((l) => l.counts_toward === "stationary" && l.category !== "biogenic")!, key: "s1:stationary:natural-gas:out", excluded_from_boundary: true },
      { ...base.find((l) => l.counts_toward === "stationary" && l.category !== "biogenic")!, key: "s1:stationary:natural-gas:unmapped", share_unmapped: true },
    ] as unknown as CalculationLine[];
    const built = Object.fromEntries(liveResultsFromRecalculation(next).lines.map((l) => [l.id, l]));
    const stationary = built["s1-stationary"].facilities ?? [];
    expect(stationary.map((f) => f.facilityId)).not.toContain("s1:stationary:natural-gas:out");
    expect(stationary.map((f) => f.facilityId)).not.toContain("s1:stationary:natural-gas:unmapped");
    expect(new Set(stationary.map((f) => f.facilityId)).size).toBe(stationary.length);
    expect(stationary[0].note).toBe("Step 1: units differ");
    // the electricity line is found by its key, not by its renameable label
    expect(built["s2l-electricity"].facilities?.map((f) => f.facilityId)).toContain(elec.key);
  });

  it("asks for no accept when the gate's sentence says the accepted source cannot be read (flag 65)", () => {
    const said = "The year of the accepted source \u201cEPA Hub\u201d is unclear.";
    const unread = JSON.parse(JSON.stringify(result).split(JSON.stringify(MESSAGE).slice(1, -1)).join(said)) as Recalculation;
    const built = liveResultsFromRecalculation(unread);
    expect(built.lines.find((l) => l.id === "s1-stationary")?.state).toMatchObject({ label: "Awaiting review", detail: said });
    expect(built.boxTotals.scope1?.state).toMatchObject({ label: "Awaiting review", detail: said });
    expect(built.boxTotals.scope1?.recomputed).toBeNull();
  });

  it("says Awaiting Methodology accept once per category, with the gate's message", () => {
    expect(line["s1-stationary"].state).toMatchObject({ label: "Awaiting Methodology accept", detail: MESSAGE });
    expect(boxTotals.scope1?.state).toMatchObject({ label: "Awaiting Methodology accept", detail: MESSAGE });
    expect(boxTotals.scope1?.recomputed).toBeNull();
    // A category with nothing waiting keeps its own state.
    expect(line["s1-fugitive"].state?.label).not.toBe("Awaiting Methodology accept");
  });

  it("says Awaiting review on the row and the total when nothing is left to accept, only a choice on a line", () => {
    const next = gated();
    next.methodology_gate!.awaiting = [];
    const built = liveResultsFromRecalculation(next);
    expect(built.lines.find((l) => l.id === "s1-stationary")!.state).toMatchObject({ label: "Awaiting review", detail: MESSAGE });
    expect(built.boxTotals.scope1?.state).toMatchObject({ label: "Awaiting review", detail: MESSAGE });
  });

  it("keeps the company's reported figure and the row is not the greyed Not reported row", () => {
    expect(line["s1-stationary"].reported).toBe(1250);
    const boxes = buildResultBoxes(lines, undefined, boxTotals);
    const row = boxes.find((b) => b.key === "scope1")!.rows.find((r) => r.key === "s1-stationary")!;
    expect(row.notReported).toBe(false);
    expect(row.facilities).toBeGreaterThan(0);
    expect(row.recomputed).toBeNull();
    expect(row.difference).toBeNull();
  });
});

describe("opening a line with the gate closed", () => {
  afterEach(cleanup);

  function Page() {
    const store = useVerificationStore();
    const engagement = { ...(engagementConfig as EngagementConfig), engagementId: "ENG-1" };
    return <BackendVerificationResults engagement={engagement} store={store} onSaveInputs={async () => undefined} onError={() => false} />;
  }

  it("opens the right-side panel from the category row, listing the line with its Step 1 unit", async () => {
    responses.byPath["/engagements/ENG-1/recalculation"] = gated();
    responses.byPath["/reference/recalculation"] = { dataset: "x", gwp_sets: ["AR5"], egrid_subregions: [], stationary_fuels: [], mobile_fuels: [], reported_data_points: [] } as RecalculationReference;
    render(<Page />);
    openScope1(await screen.findByRole("region", { name: "Reported vs recomputed" }), "Stationary combustion");
    const panel = await waitFor(() => screen.getByRole("region", { name: "Scope 1 › Stationary combustion by line" }));
    expect(within(panel).getByRole("button", { name: "Kent Cannery · MMBtu" })).toBeTruthy();
  });
});
