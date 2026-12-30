/* @vitest-environment jsdom */
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const response = vi.hoisted(() => ({ body: {} as unknown, copies: { items: [], total: 0, limit: 20, offset: 0 } as unknown }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => Promise.resolve(path.includes("/workpaper-copies") ? response.copies : response.body)),
}));

import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import type { Recalculation } from "../api/recalculation";
import { BackendOutputScreen, liveOutputFrom } from "../components/BackendOutputScreen";
import { OutputScreen, type LiveOutput } from "../components/OutputScreen";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EngagementConfig, EvidenceItem } from "../types";
import type { Finding } from "../types/verification";
import type { ResultLine } from "../types/verificationResults";
import { liveStatementFigures, type LiveStatementFigures } from "../utils/outputStatement";

const liveOutput = (statement: LiveStatementFigures): LiveOutput => ({
  statement, exportHref: "/api/v1/engagements/ENG-1/export", gwpBasis: "AR5", efSources: [], findings: [], basisLines: [],
});
import liveExample from "./fixtures/recalculationLive.json";
import workbookExample from "./fixtures/recalculationWorkbookExample.json";

const RESULT = workbookExample as unknown as Recalculation;
/** The backend's own response for a mid-review engagement (see liveResults.test.tsx). */
const LIVE = liveExample as unknown as Recalculation;
const pending = (document_id: string) => ({
  document_id, record: `${document_id}.pdf`, canonical_type_id: "CT-S2-ELEC", fields: ["activity_quantity"],
});

function renderOutput(result: Recalculation, extra: Partial<EngagementConfig> = {}, findings: Finding[] = []) {
  response.body = result;
  return render(
    <BackendOutputScreen
      engagement={{ ...engagementConfig, engagementId: result.engagement_id, ...extra }}
      evidence={Array.from({ length: 5 }, () => ({}) as EvidenceItem)}
      values={[]}
      asks={[]}
      findings={findings}
      onError={() => false}
    />
  );
}

async function basisLines(result: Recalculation): Promise<string[]> {
  renderOutput(result);
  const heading = await screen.findByRole("heading", { name: "Basis of evidence" });
  return within(heading.parentElement as HTMLElement).getAllByRole("listitem").map((li) => li.textContent ?? "");
}

// These render the real app or a whole screen: about 1-2 s alone, but over the 5 s default when the
// full suite runs on a loaded machine. A longer limit for this file only; a hang still fails.
vi.setConfig({ testTimeout: 30_000 });

describe("basis of evidence on Output", () => {
  it("heads the page with its title alone, no line under it", async () => {
    renderOutput(RESULT);
    const heading = await screen.findByRole("heading", { name: "Findings and conclusions" });
    expect(heading.parentElement?.textContent).toBe("Findings and conclusions");
  });

  it("counts fully reviewed documents, then the ones with values awaiting review", async () => {
    // 4 documents read: 1 fully reviewed; a partly reviewed CSV and two scans still have values awaiting review.
    const lines = await basisLines({
      ...RESULT,
      documents_considered: 4,
      documents_reviewed: 1,
      awaiting_review: [pending("SCAN-1"), pending("SCAN-2"), pending("DIESEL-CSV")],
    });
    expect(lines[0]).toBe("5 source documents");
    expect(lines).toContain("1 fully reviewed document (3 more with values awaiting review)");
  });

  it("keeps the old wording for results without documents_reviewed", async () => {
    expect(RESULT.documents_reviewed).toBeUndefined();
    expect(await basisLines(RESULT)).toContain("4 document(s) with reviewed values");
  });
});

describe("records left out on Output", () => {
  const out = (document_id: string, reason: "withdrawn" | "duplicate") => ({
    document_id, record: `${document_id}.pdf`, canonical_type_id: "CT-S2-ELEC", period: "", reason,
  });

  it("names the actual reasons, and no date reason", async () => {
    const lines = await basisLines({ ...RESULT, excluded: [out("A", "withdrawn"), out("B", "duplicate"), out("C", "duplicate")] });
    expect(lines).toContain("3 documents or records left out (1 withdrawn by the reviewer, 2 marked as a duplicate)");
    expect(lines.join(" ")).not.toContain("outside the period");
  });
});

describe("the live statement", () => {
  const live = liveResultsFromRecalculation(LIVE);
  const statement = liveStatementFigures(live.lines, live.boxTotals, live.inventory, LIVE.tolerance_pct);

  it("adds up Scope 1 and Scope 2 from the roll-up, against both reported scope totals", () => {
    expect(statement.location).toMatchObject({ reported: 2020, partial: true });
    expect(statement.location.recomputed).toBeCloseTo(1842.902, 3);
    expect(statement.market).toMatchObject({ reported: 1900, partial: true });
    // Scope 1 is still incomplete, so the misstatement is not compared yet: no figure.
    expect(statement).toMatchObject({
      misstatement: null,
      misstatementPct: null,
      misstatementReason: "Open items remain in Scope 1 or Scope 2 (location-based)",
    });
    expect(statement.materialityTonnes).toBeCloseTo(101, 6);
    expect(statement.materialityBase).toBe("reported");
  });

  it("lists categories and scope totals with honest outcomes", () => {
    const row = Object.fromEntries(statement.rows.map((r) => [`${r.label}|${r.basis}`, r]));
    expect(row["Scope 1 · stationary combustion|Natural Gas"]).toMatchObject({ reported: 1250, outcome: null, state: { label: "Partial · 1 open" } });
    expect(row["Scope 1 · fugitive emissions|R-410A"]).toMatchObject({ reported: null, reportedNote: "Not entered", outcome: null });
    expect(row["Scope 1 total|"]).toMatchObject({ total: true, reported: 1600, state: { label: "Incomplete" } });
    expect(row["Scope 2 · electricity|Location-based"]).toMatchObject({ reported: 348.14, outcome: "agrees" });
    expect(row["Scope 2 location-based total|"]).toMatchObject({ reported: 420, outcome: "differs" });
    expect(row["Scope 2 · electricity|Market-based"]).toMatchObject({ reported: null, reportedNote: "Total only" });
    expect(row["Scope 2 market-based total|"]).toMatchObject({ reported: 300, outcome: "material" });
    // Rows with only a state keep their row and chip, as on Verification results.
    expect(row["Scope 1 · process emissions|Process sources"]).toMatchObject({
      reported: null, verified: null, outcome: null, state: { label: "Not calculated yet" },
    });
    expect(row["Scope 1 · agricultural emissions|Agricultural sources"]).toMatchObject({ outcome: null, state: { label: "Not in scope" } });
    expect(row["Scope 2 · heating|Location-based"]).toMatchObject({ outcome: null, state: { label: "No reviewed evidence" } });
    expect(row["Scope 2 · cooling|Market-based"]).toMatchObject({ reportedNote: "Total only", state: { label: "Not calculated yet" } });
  });

  it("drafts the conclusion from what compares, and names what cannot be compared yet", () => {
    expect(statement.materialBoxes).toEqual([
      { title: "Scope 2, market-based", pctMaterial: expect.closeTo(0.089, 3), difference: expect.closeTo(26.701, 3) },
    ]);
    expect(statement.openBoxes).toEqual([{ title: "Scope 1", state: expect.objectContaining({ label: "Incomplete" }) }]);
    // Only what compares is a difference found: not Scope 1 (incomplete), not stationary (still partial).
    expect(statement.differences.map((d) => [d.label, d.outcome])).toEqual([
      ["Scope 2 market-based total", "material"],
      ["Scope 2 location-based total", "differs"],
    ]);
  });

  it("calls a reported 0 that the evidence does not match above materiality, as the backend does", () => {
    const zeroed = { ...live.boxTotals, scope2_market: { ...live.boxTotals.scope2_market!, reported: 0, material: true } };
    const figures = liveStatementFigures(live.lines, zeroed, live.inventory, LIVE.tolerance_pct);
    expect(figures.materialBoxes).toContainEqual({ title: "Scope 2, market-based", pctMaterial: null, difference: expect.closeTo(326.701, 3) });
    expect(figures.rows.find((r) => r.label === "Scope 2 market-based total")?.outcome).toBe("material");
    // The Conclusion states the evidence's total unsigned: it is a total, not a difference.
    render(<OutputScreen live={liveOutput(figures)} />);
    expect(screen.getByText(/Scope 2, market-based is reported as 0 while the evidence gives 327 tCO2e, above the 5\.0%/)).toBeTruthy();
  });

  it("states a line's difference as a % of the base its outcome is judged on", () => {
    // Mobile combustion 100 → 110 (+10%) inside a Scope 1 reported at 2,000: +0.5% of Scope 1, below 5%.
    const mobile: ResultLine = {
      id: "s1-mobile", box: "scope1", category: "Mobile combustion", activity: "Diesel Fuel", noBoundaryShare: true, reported: 100, recomputed: 110,
      facilities: [{ facilityId: "diesel", facility: "All facilities", reported: null, recomputed: 110, steps: [], cause: "" }],
    };
    const figures = liveStatementFigures(
      [mobile],
      { scope1: { reported: 2000, recomputed: 2010, material: false } },
      { location: { reported: null, recomputed: null, partial: false }, market: { reported: null, recomputed: null, partial: false } },
      5
    );
    expect(figures.differences[0]).toMatchObject({ label: "Scope 1 · mobile combustion", outcome: "differs", pctOf: "Scope 1" });
    render(<OutputScreen live={liveOutput(figures)} />);
    expect(
      screen.getByText("Scope 1 · mobile combustion, +10 tCO2e (+0.5% of Scope 1): below the 5.0% materiality threshold")
    ).toBeTruthy();
    expect(screen.queryByText(/\+10\.0%/)).toBeNull();
  });

  it("names a missing reported total as the reason the misstatement is not compared", () => {
    const entered = { ...live.boxTotals, scope1: { ...live.boxTotals.scope1!, state: undefined } };
    const missing = liveStatementFigures(live.lines, entered, {
      location: { reported: null, recomputed: 1842.9, partial: false },
      market: { reported: null, recomputed: 1738.5, partial: false },
    }, 5);
    expect(missing).toMatchObject({ misstatement: null, misstatementReason: "Reported total not entered" });
    render(<OutputScreen live={liveOutput(missing)} />);
    const tile = screen.getByText("Uncorrected misstatement").closest(".s1-out-tile") as HTMLElement;
    expect(tile.textContent).toContain("Not compared yet");
    expect(tile.textContent).toContain("Reported total not entered");
    expect(tile.textContent).not.toContain("Open items remain");
  });

  it("names the emission factor sources the server lists, and 'Not set' when it lists none", async () => {
    const hub = { id: "epa_ghg_hub_2024", label: "EPA GHG Emission Factors Hub 2024", edition: "Hub 2024" };
    const cfr = { id: "epa_40cfr98_subpart_c", label: "EPA 40 CFR 98 Subpart C", edition: "Table C-1" };
    const { unmount } = renderOutput({ ...RESULT, ef_sources_used: { scopes: { scope1: [hub, cfr], scope2_location: [hub], scope2_market: [] }, categories: {} } });
    // One line per scope, as the workpaper's Summary lists them.
    const scope1 = await screen.findByText("Emission factors, Scope 1");
    expect(scope1.parentElement?.textContent).toContain("EPA GHG Emission Factors Hub 2024; EPA 40 CFR 98 Subpart C");
    expect((await screen.findByText("Emission factors, Scope 2 location-based")).parentElement?.textContent).toContain("EPA GHG Emission Factors Hub 2024");
    expect((await screen.findByText("Emission factors, Scope 2 market-based")).parentElement?.textContent).toContain("Not calculated");
    expect(screen.getByText(/recalculated from reviewed evidence on the EPA GHG Emission Factors Hub 2024, EPA 40 CFR 98 Subpart C\./)).toBeTruthy();
    expect(screen.queryByText(/Hub 2025/)).toBeNull();
    unmount();
    renderOutput({ ...RESULT, ef_sources_used: { scopes: { scope1: [], scope2_location: [], scope2_market: [] }, categories: {} } });
    expect((await screen.findByText("Emission factors, Scope 1")).parentElement?.textContent).toContain("Not calculated");
    expect(screen.queryByText(/Emission Factors Hub/)).toBeNull();
  });

  it("says 'Not set' for the boundary approach, without pointing to Setup (it has no such field)", async () => {
    renderOutput(LIVE, { boundaryApproach: "" });
    const item = (await screen.findByText("Organizational boundary approach")).parentElement as HTMLElement;
    expect(item.textContent).toContain("Not set");
    expect(item.textContent).not.toContain("Engagement setup");
  });

  it("renders as the demo's document: draft band, real Excel download, recalculated figures, honest sign-off", async () => {
    const finding: Finding = {
      id: "F-1", dataPointId: "vr:s1-stationary:natural-gas", dataPointLabel: "Natural gas", sentence: "April bill missing.",
      cause: "Completeness", magnitude: "n/a", status: "Open", withClientSince: null, registeredBy: "Dana",
    };
    renderOutput(
      { ...LIVE, consolidation_approach: "Operational Control" },
      {
        clientName: "Acme Foods",
        signedInName: "Dana",
        signedInLogin: "dana@verifier.test",
        boundaryApproach: "Operational control",
        engagementTeam: [{ name: "Dana Reyes", login: "dana@verifier.test" }],
      },
      [finding]
    );
    await screen.findByText("Draft working paper · not an assurance opinion");
    // A button that fetches the file (so a refusal shows its words), not a plain link.
    expect(screen.getByRole("button", { name: /Download workpaper \(Excel\)/ })).toBeTruthy();
    // The demo's toast-only exports are not offered here.
    expect(screen.queryByRole("button", { name: /Corrections register|Evidence index|Download statement/ })).toBeNull();
    // PRO-125: the approach accepted on Methodology review, not the old Setup field.
    expect(screen.getByText("Operational Control")).toBeTruthy();
    expect(screen.queryByText("Operational control")).toBeNull();
    expect(screen.getByText(/differs from the evidence by \+8\.9% of its reported total/)).toBeTruthy();
    expect(screen.getByText(/Not compared yet: Scope 1 \(incomplete\)/)).toBeTruthy();
    expect(screen.getByText(/The verifier writes the conclusion when the report is issued/)).toBeTruthy();
    expect(screen.queryByText(/nothing has come to our attention/)).toBeNull();
    expect(screen.getAllByText("1,843")).toHaveLength(2); // the accent tile and the table's footer, whole tonnes
    expect(screen.getByText("Reported 2,020 · partial: at least this")).toBeTruthy();
    // The misstatement is not compared while Scope 1 is open: no figure.
    const tile = screen.getByText("Uncorrected misstatement").closest(".s1-out-tile") as HTMLElement;
    expect(tile.textContent).toContain("Not compared yet");
    expect(tile.textContent).not.toMatch(/177|−\d/);
    // §7: the system's notes, figures and differences are labelled as the system's.
    for (const heading of ["Conclusion", "Recalculated emissions", "Differences found"]) {
      const section = screen.getByRole("heading", { name: heading }).parentElement as HTMLElement;
      expect(within(section).getByText("Checked by system"), heading).toBeTruthy();
    }
    expect(screen.getByText(/April bill missing\./)).toBeTruthy();
    // The system drafts the page: no one is named as its preparer, least of all whoever opens it.
    const signoff = screen.getByText("Not signed").closest("section") as HTMLElement;
    expect(within(signoff).getByText("Not issued")).toBeTruthy();
    expect(signoff.textContent).not.toMatch(/Prepared by|Dana|dana@verifier\.test/);
    expect(screen.queryByText(/dana@verifier\.test/)).toBeNull();
    // None of the demo's hard-coded identity.
    expect(screen.getByRole("heading", { name: "Acme Foods" })).toBeTruthy();
    expect(screen.getByText("Dana Reyes")).toBeTruthy(); // the engagement team, in place of the demo's verifier firm
    expect(screen.queryByText(/Meridian|M\. Osei|Cascade Provisions/)).toBeNull();
  });
});

describe("saved copies need a real backend", () => {
  it("lists them for the engagement on staging, and not at all on the demo site", () => {
    expect(liveOutputFrom(LIVE, [], []).live.savedCopiesFor).toBe(LIVE.engagement_id);
    vi.stubEnv("NEXT_PUBLIC_S1_DATA_MODE", "fixture");
    try {
      expect(liveOutputFrom(LIVE, [], []).live.savedCopiesFor).toBeUndefined();
    } finally {
      vi.unstubAllEnvs();
    }
  });
});
