/* @vitest-environment jsdom */
import { cleanup, render, renderHook, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const server = vi.hoisted(() => ({ result: null as unknown }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => Promise.resolve(path.includes("/workpaper-copies") ? { items: [], total: 0, limit: 20, offset: 0 } : path.startsWith("/reference") ? { reported_data_points: [] } : server.result)),
}));

import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import type { Recalculation } from "../api/recalculation";
import { BackendOutputScreen } from "../components/BackendOutputScreen";
import { BackendVerificationResults } from "../components/BackendVerificationResults";
import { engagementConfig } from "../fixtures/engagementConfig";
import { useVerificationStore } from "../verification/verificationStore";
import liveExample from "./fixtures/recalculationLive.json";
import waitingRegion from "./fixtures/recalculationWaitingRegion.json";

afterEach(cleanup);

/** PRO-130: Scope 2 as the server sends it with electricity still waiting for an input and nothing else there. */
function emptyScope2(): Recalculation {
  const r = structuredClone(liveExample) as unknown as Recalculation;
  const missing = [{ source: "purchased_electricity", reason: "awaiting_inputs" }];
  for (const [key, node] of Object.entries(r.rollup!.nodes))
    if (key.startsWith("scope2_") || key.startsWith("purchased_"))
      Object.assign(node, { co2e_t: null, status: "not_available", missing, counted_as_zero: [], includes_counted_as_zero: false });
  for (const out of r.rollup!.final_outputs)
    if (out.key.startsWith("scope2_") || out.key.startsWith("purchased_"))
      Object.assign(out, { recalculated: null, difference: null, difference_pct: null, status: "no_evidence", reason: "awaiting_inputs" });
  r.categories.purchased_electricity_location_based = r.categories.purchased_electricity_market_based = null;
  r.calculation_lines = [];
  return r;
}

describe("a scope with nothing calculated (PRO-130)", () => {
  it("has no figure and says it awaits review, as its category does", () => {
    const results = liveResultsFromRecalculation(emptyScope2());
    for (const box of ["scope2_location", "scope2_market"] as const) {
      expect(results.boxTotals[box]).toMatchObject({ recomputed: null, state: { label: "Awaiting review" } });
      expect(results.boxTotals[box]!.state!.detail ?? "").not.toMatch(/at least|0 tCO/);
    }
    expect(results.boxTotals.scope1!.recomputed).not.toBeNull();
  });

  it("shows Not available on Verification and on Findings, never 0", async () => {
    const result = emptyScope2();
    server.result = result;
    const engagement = { ...engagementConfig, engagementId: result.engagement_id };
    const store = renderHook(() => useVerificationStore()).result.current;
    render(<BackendVerificationResults engagement={engagement} store={store} onSaveInputs={async () => {}} onError={() => false} />);
    const box = await screen.findByRole("button", { name: /Scope 2.*location-based/i });
    expect(box.textContent).toMatch(/RecomputedNot available/);
    expect(box.textContent).toContain("Awaiting review");
    cleanup();

    render(<BackendOutputScreen engagement={engagement} evidence={[]} values={[]} asks={[]} findings={[]} onError={() => false} />);
    const cells = (await screen.findAllByRole("row")).filter((r) => /^Scope 2|^Total Scope 2/.test(r.textContent ?? "")).map((r) => within(r).getAllByRole("cell")[3]?.textContent);
    expect(cells.length).toBeGreaterThan(0);
    expect(new Set(cells)).toEqual(new Set(["Not available"]));
  });
});

describe("a category with nothing reported and nothing calculated", () => {
  it("shows the input it waits for, on its own row", async () => {
    // The message sends the reviewer to "the inputs on the Fugitive emissions row": they have to be there.
    const result = structuredClone(liveExample) as unknown as Recalculation;
    for (const [key, node] of Object.entries(result.rollup!.nodes))
      if (key.startsWith("fugitive")) Object.assign(node, { co2e_t: null, status: "not_available", missing: [{ source: "fugitive_refrigerants", reason: "awaiting_inputs" }] });
    for (const out of result.rollup!.final_outputs)
      if (out.key.startsWith("fugitive")) Object.assign(out, { reported: null, recalculated: null, status: "no_evidence", reason: "awaiting_inputs" });
    result.categories.fugitive_refrigerants = null;
    result.needs_input = [{ kind: "refrigerant_gwp", key: "R-9999", message: "R-9999 has no GWP." } as (typeof result.needs_input)[number]];
    server.result = result;
    const engagement = { ...engagementConfig, engagementId: result.engagement_id };
    const store = renderHook(() => useVerificationStore()).result.current;
    render(<BackendVerificationResults engagement={engagement} store={store} onSaveInputs={async () => {}} onError={() => false} />);
    const row = (await screen.findAllByText("Fugitive emissions")).map((e) => e.closest("tr")).find(Boolean)!;
    expect(row.className).toContain("is-unreported");
    expect(within(row).getByRole("button", { name: /1 input needed/i })).toBeTruthy();
    expect(screen.getByLabelText("GWP of R-9999")).toBeTruthy();
  });
});

describe("what the rows of an empty scope say (a gas bill calculated, an electricity bill with no grid region)", () => {
  const waiting = () => structuredClone(waitingRegion) as unknown as Recalculation;
  const COUNTS = /count it as 0/;

  it("never says the totals count a category as 0 where the scope has no total", () => {
    const { lines } = liveResultsFromRecalculation(waiting());
    const said = (box: string) => lines.filter((l) => l.box === box).map((l) => l.state?.detail ?? "");
    for (const box of ["scope2_location", "scope2_market"]) {
      expect(said(box).join(" ")).not.toMatch(COUNTS);
      expect(said(box).filter((d) => /^No reviewed evidence feeds this yet\.$/.test(d)).length).toBeGreaterThan(0);
    }
    expect(lines.find((l) => l.id === "s2l-electricity")!.state).toMatchObject({ label: "Awaiting review" });
    // Scope 1 has a total, and it does count them.
    expect(said("scope1").filter((d) => COUNTS.test(d)).length).toBeGreaterThan(1);
  });

  it("says a gas awaits review while its scope waits, and no reviewed evidence only where there is none", () => {
    const rows = liveResultsFromRecalculation(waiting()).gasRows.filter((r) => r.group.startsWith("Scope 2"));
    expect(rows.length).toBeGreaterThan(5);
    expect(new Set(rows.map((r) => r.state?.label))).toEqual(new Set(["Awaiting review"]));
    const none = waiting();
    for (const out of none.rollup!.final_outputs) if (out.key.startsWith("scope2")) out.reason = "no_evidence";
    expect(new Set(liveResultsFromRecalculation(none).gasRows.filter((r) => r.group.startsWith("Scope 2")).map((r) => r.state?.label))).toEqual(new Set(["No reviewed evidence"]));
  });
});
