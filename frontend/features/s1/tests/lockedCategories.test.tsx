/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { render, renderHook, screen, within } from "@testing-library/react";
import { scope1Lines } from "./scope1";
import { describe, expect, it, vi } from "vitest";

const responses = vi.hoisted(() => ({ byPath: {} as Record<string, unknown> }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => Promise.resolve(responses.byPath[path])),
}));

import { ApiError } from "../../../lib/api";
// The demo backend registers its routes from its index; load it before one of its modules.
import "../demo-backend";
import { buildRecalculation, DEMO_LOCKED_CATEGORIES } from "../demo-backend/recalcDataRollup";
import { buildTree } from "../demo-backend/evidenceTree";
import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import { userFacingApiError } from "../api/s1Backend";
import type { CalculationLine, Recalculation, RecalculationReference } from "../api/recalculation";
import { BackendVerificationResults } from "../components/BackendVerificationResults";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EngagementConfig } from "../types";
import { useVerificationStore } from "../verification/verificationStore";
import { testedExaminationKeys } from "../utils/verificationTable";

const NOT_IN_SCOPE = "Not in scope for this engagement";

describe("the demo locks Process emissions, in the contract's shape", () => {
  it("on the tree, the roll-up, the scope total and the recalculation", () => {
    expect(DEMO_LOCKED_CATEGORIES).toEqual(["process"]);
    const process = buildTree(null).blocks.supporting.scopes.flatMap((s) => s.categories).find((c) => c.category === "process")!;
    expect(process.locked).toBe(true);

    const r = buildRecalculation(engagementConfig.engagementId);
    expect(r.locked_categories).toEqual(["process"]);
    expect(r.rollup!.categories.process_sources).toMatchObject({ status: "locked", locked: true });
    expect(r.rollup!.nodes.process_total).toMatchObject({ status: "locked", locked: true, co2e_t: null });
    expect(r.rollup!.final_outputs.find((o) => o.key === "process_total")).toMatchObject({
      status: "locked", completeness: "locked", locked: true, recalculated: null, difference: null, difference_pct: null,
    });
    // Scope 1 leaves it out and keeps its figure.
    expect(r.rollup!.nodes.scope1_total).toMatchObject({ status: "partial", excludes_locked: ["process"] });
    expect(r.rollup!.nodes.scope1_total.co2e_t).not.toBeNull();
    expect(r.scope_totals.scope1?.excludes_locked).toEqual(["process"]);
    expect(r.calculation_lines!.every((l) => l.locked === false)).toBe(true);
  });
});

describe("the results read a locked category as not in scope, never 0", () => {
  const live = liveResultsFromRecalculation(buildRecalculation(engagementConfig.engagementId));

  it("a locked line: the words, no figures, not compared, nothing to examine", () => {
    const process = live.lines.find((l) => l.id === "s1-process")!;
    expect(process).toMatchObject({ locked: true, recomputed: null, facilities: null, inconclusive: true, state: { label: NOT_IN_SCOPE, tone: "na" } });
    expect(testedExaminationKeys([process])).toEqual([]);
  });

  it("a total that leaves one out keeps its figure and names what it leaves out", () => {
    expect(live.boxTotals.scope1?.recomputed).not.toBeNull();
    expect(live.boxTotals.scope1?.excludesLocked).toEqual(["Process emissions"]);
    expect(live.inventory.location.excludesLocked).toEqual(["Process emissions"]);
  });

  it("a box made only of locked categories has no figure and nothing to examine", () => {
    const r = buildRecalculation(engagementConfig.engagementId);
    const out = r.rollup!.final_outputs.find((o) => o.key === "scope2_market_total")!;
    Object.assign(out, { status: "locked", completeness: "locked", locked: true, recalculated: null, difference: null, difference_pct: null });
    Object.assign(r.rollup!.nodes.scope2_market_total, { status: "locked", locked: true, co2e_t: null });
    const box = liveResultsFromRecalculation(r).boxTotals.scope2_market!;
    expect(box).toMatchObject({ locked: true, recomputed: null, state: { label: NOT_IN_SCOPE } });
  });

  it("a partial only from a lock gets no 'Partial' word: the note says it", () => {
    const r = buildRecalculation(engagementConfig.engagementId);
    Object.assign(r.rollup!.nodes.mobile_combustion_total, { status: "partial", excludes_locked: ["contractual"], missing: [] });
    const out = r.rollup!.final_outputs.find((o) => o.key === "mobile_combustion_total")!;
    Object.assign(out, { completeness: "partial", excludes_locked: ["contractual"], status: "incomplete", reason: "locked_categories_excluded" });
    const mobile = liveResultsFromRecalculation(r).lines.find((l) => l.id === "s1-mobile")!;
    expect(mobile.state).toBeUndefined();
    expect(mobile.excludesLocked).toEqual(["Contractual instruments"]);
    expect(mobile.recomputed).not.toBeNull();
  });
});

describe("Verification on screen", () => {
  const ENGAGEMENT: EngagementConfig = { ...engagementConfig, engagementId: "ENG-1", engagementTeam: [{ name: "Dana", login: "dana" }], signedInLogin: "dana" };
  const REFERENCE: RecalculationReference = {
    dataset: "2025 GHG Emission Factors Hub", gwp_sets: ["AR5"], egrid_subregions: [],
    stationary_fuels: ["Natural Gas"], mobile_fuels: ["Diesel Fuel"], reported_data_points: [],
  };

  it("shows the locked line's words, the scope total's note, and lists a locked calculation line with no figures", async () => {
    const r: Recalculation = { ...buildRecalculation(engagementConfig.engagementId), engagement_id: "ENG-1" };
    const first = r.calculation_lines![0];
    const stub = { key: "s1:process:lime:fac-1", scope: "s1", category: "stationary", level2: "Lime kiln", label: "Kent Cannery", locked: true, status: "locked", results: null, records: 3 } as unknown as CalculationLine;
    r.calculation_lines = [first, stub];
    responses.byPath["/engagements/ENG-1/recalculation"] = r;
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const store = renderHook(() => useVerificationStore()).result;
    render(<BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} />);
    const boxes = await screen.findByRole("region", { name: "Reported vs recomputed" });
    expect(screen.getAllByText("Excludes categories not in scope")[0]).toHaveAttribute("title", "Process emissions");
    scope1Lines(boxes, "Stationary combustion");
    const locked = [...boxes.querySelectorAll<HTMLElement>(".s1-vp-line")].find((r) => r.textContent!.includes(NOT_IN_SCOPE));
    expect(locked!.textContent).toContain(NOT_IN_SCOPE);
    expect(within(locked!).queryByRole("button")).toBeNull();
  });
});

describe("the lock's 409s", () => {
  it("say what the contract means, where the action was tried", () => {
    const refused = (detail: string) => new ApiError(409, detail, { detail }, null);
    expect(userFacingApiError(refused("category_locked"))).toBe("This category is not in scope for this engagement, so this can't be saved here. Nothing was saved.");
    expect(userFacingApiError(refused("category_check_failed"))).toBe("Couldn't check whether this category is in scope for this engagement. Nothing was saved.");
  });
});
