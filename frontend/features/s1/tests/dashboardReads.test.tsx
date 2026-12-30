/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn(),
}));

import { api } from "../../../lib/api";
import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import { treeValueTotals } from "../api/dashboard";
import type { EvidenceTree, TreeCounts, TreeDocRow } from "../api/evidenceTree";
import type { MethodologyReviewData } from "../api/methodologyReview";
import type { Recalculation } from "../api/recalculation";
import type { RequestTreeResponse, ServerStatus } from "../api/requestTree";
import type { SignoffState, SignoffTargetType } from "../api/signoffs";
import { BackendDashboard } from "../components/BackendDashboard";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EvidenceItem } from "../types";
import { methodologyStatus, requestCounts, shareLabel, summaryCounts, supportingCounts, verificationLines } from "../utils/dashboardCounts";
import { formatTonnes } from "../utils/verificationTable";
import workbookExample from "./fixtures/recalculationWorkbookExample.json";

const SOON = { timeout: 5000 };
const counts = (documents: number, accepted = 0, to_review = 0): TreeCounts => ({ documents, values: accepted + to_review, accepted, to_review, issues: 0, pct_accepted: 0 });
const row = (id: string, values = 0, accepted = 0, over: Partial<TreeDocRow> = {}): TreeDocRow =>
  ({ document_id: id, file_name: `${id}.pdf`, processing_status: "completed", values, accepted, flags: [], ...over }) as TreeDocRow;
const category = (lines: TreeDocRow[], general: TreeDocRow[] = []) => ({ category: "c", label: "C", counts: counts(0), level2s: [{ level2: "f", label: "F", counts: counts(0), lines: [{ line: {}, counts: counts(0), documents: lines }] }], general: { documents: general } });

/** Scope 1: A all accepted, B one value waiting, C nothing to accept, A again in the category's Unassigned folder.
 *  Scope 2: D accepted here but not in Scope 1 (so not as a whole). Biogenic: nothing. */
const TREE = {
  blocks: {
    summary: [row("R1", 0, 0, { accepted_by_preparer: { by: "M", initials: "M", at: "" } }), row("R2", 0, 0, { accepted_by_preparer: { by: "M", initials: "M", at: "" } }), row("R3", 0, 0, { accepted_by_preparer: null })],
    summary_counts: counts(3),
    unassigned: [row("U1", 1)],
    unassigned_counts: counts(1),
    supporting: {
      unassigned: [row("S1", 1), row("S2", 1)],
      unassigned_counts: counts(2),
      scopes: [
        { scope: "s1", label: "Scope 1", counts: counts(4), categories: [category([row("A", 2, 2), row("B", 2, 1), row("C"), row("D", 1, 0)], [row("A", 1, 1)])] },
        { scope: "s2", label: "Scope 2", counts: counts(1), categories: [category([row("D", 1, 1)])] },
      ],
    },
  },
  facilities: [],
  lines: [],
  set_aside: [{ document_id: "X", file_name: "x.pdf", reason: "duplicate" }],
} as unknown as EvidenceTree;

const EMPTY_TREE = { blocks: { summary: [], unassigned: [], supporting: { scopes: [], unassigned: [] } }, facilities: [], lines: [], set_aside: [] } as unknown as EvidenceTree;

const signed = (target_type: SignoffTargetType, target_key: string, stale = false): SignoffState =>
  ({ target_type, target_key, role: "reviewer", signed: true, by: { name: "M", initials: "M", user_id: null }, at: "", stale, stale_reason: null, stale_parts: [] });

const tabCounts = (awaiting_client: number, awaiting_review: number, closed: number, draft = 0) => ({ openCount: 0, closedCount: closed, statusCounts: { all: 0, draft, awaiting_client, awaiting_review, closed } });
/** One tree answer carries the three sub-tabs' counts. */
const REQUESTS = { tab: "documents", nodes: [], tabCounts: { documents: tabCounts(1200, 1, 1, 4), methodology: tabCounts(1, 0, 0), verification: tabCounts(1, 0, 0) } } as unknown as RequestTreeResponse;

const LINES = [
  { key: "l1", category: "stationary", counts_toward: "stationary" },
  { key: "l2", category: "mobile", counts_toward: "mobile" },
  { key: "bio", category: "biogenic", counts_toward: "stationary" },
  { key: "e1", category: "purchased_energy", counts_toward: "purchased_energy" },
  { key: "st", category: "purchased_energy", counts_toward: "steam" },
  { key: "gone", category: "process", counts_toward: "process", locked: true },
];
const RECALC = { ...(workbookExample as object), engagement_id: engagementConfig.engagementId, calculation_lines: LINES } as unknown as Recalculation;

const record = (fieldId: string, status: string) => ({ fieldId, shown: true, suggestion: { value: "x" }, decision: { status }, issue: null });
const box = (id: string) => ({ box: id, label: id, fieldIds: [`${id}:1`], rowGroups: [], shown: true, notesKey: id, requestKey: id });
const methodology = (status: Record<string, string>): MethodologyReviewData =>
  ({
    boxes: ["boundary", "gases", "gwp", "base_year"].map(box),
    catalog: ["boundary", "gases", "gwp", "base_year"].map((id) => ({ fieldId: `${id}:1`, box: id, group: id })),
    fields: Object.entries(status).map(([id, s]) => record(`${id}:1`, s)),
    groups: [],
  }) as unknown as MethodologyReviewData;

describe("the dashboard's counts", () => {
  it("takes each sub-tab's counts from the server, drafts in none, and adds the three up", () => {
    expect(requestCounts(REQUESTS)).toEqual({
      total: { awaiting_client: 1202, awaiting_review: 1, closed: 1 },
      documents: { awaiting_client: 1200, awaiting_review: 1, closed: 1 },
      methodology: { awaiting_client: 1, awaiting_review: 0, closed: 0 },
      verification: { awaiting_client: 1, awaiting_review: 0, closed: 0 },
    });
  });

  it("counts summary documents: accepted, reviewed with a current sign-off only, unassigned and excluded apart", () => {
    const signoffs = [signed("summary_document", "R1"), signed("summary_document", "R2", true)];
    expect(summaryCounts(TREE, signoffs)).toEqual({ total: 3, accepted: 2, reviewed: 1, unassigned: 1, excluded: 1 });
    expect(summaryCounts(EMPTY_TREE, [])).toEqual({ total: 0, accepted: 0, reviewed: 0, unassigned: 0, excluded: 0 });
  });

  it("counts supporting evidence by document, accepted only when every value of it is, wherever it sits", () => {
    expect(supportingCounts(TREE)).toEqual({
      scopes: { s1: { total: 4, accepted: 1 }, s2: { total: 1, accepted: 0 }, biogenic: { total: 0, accepted: 0 } },
      unassigned: 2,
      excluded: 1,
    });
  });

  it("never reads 100% or NaN with no documents, and only reads 100% when all are done", () => {
    expect(shareLabel(0, 0)).toBe("—");
    expect(shareLabel(199, 200)).toBe("99%");
    expect(shareLabel(1, 300)).toBe("<1%");
    expect(shareLabel(2, 2)).toBe("100%");
  });

  it("reads a methodology section Pending, Accepted when every box of it is, Reviewed under the page's sign-off", () => {
    const data = methodology({ boundary: "accepted", gases: "pending", gwp: "accepted", base_year: "accepted" });
    expect(methodologyStatus(data, [], [], false)).toEqual({ "Inventory Boundary": "Pending", Methods: "Accepted", "Base year and recalculation": "Accepted" });
    expect(methodologyStatus(data, [], [signed("page", "methodology_review")], false)["Inventory Boundary"]).toBe("Reviewed");
    expect(methodologyStatus(data, [], [signed("page", "methodology_review", true)], false)["Inventory Boundary"]).toBe("Pending");
  });

  it("counts each box's calculation lines and the accepted ones; market-based has none of its own", () => {
    const signoffs = [signed("calc_line", "l1"), signed("calc_line", "l2", true), signed("verification_block", "scope1")];
    expect(verificationLines(RECALC, "scope1", signoffs)).toEqual({ lines: 2, accepted: 1, reviewed: true });
    expect(verificationLines(RECALC, "biogenic", signoffs)).toEqual({ lines: 1, accepted: 0, reviewed: false });
    expect(verificationLines(RECALC, "scope2_location", signoffs)).toEqual({ lines: 2, accepted: 0, reviewed: false });
    expect(verificationLines(RECALC, "scope2_market", signoffs).lines).toBeNull();
  });

  it("keeps the engagement's value counts other screens share", () => {
    const value = { blocks: { unassigned_counts: counts(1, 0, 1), supporting: { unassigned_counts: counts(1, 1, 2), scopes: [{ categories: [{ counts: counts(1, 5, 3) }, { locked: true, counts: counts(1, 9, 9) }] }] } } };
    expect(treeValueTotals(value as unknown as EvidenceTree)).toEqual({ accepted: 6, toReview: 6 });
  });
});

/** Every read answered by path; `fail` names the reads that answer with an error. */
function serve(fail: Set<string> = new Set(), over: Record<string, unknown> = {}) {
  const calls: string[] = [];
  vi.mocked(api).mockImplementation(((path: string) => {
    calls.push(path);
    const key = path.includes("/requests/tree") ? "requests" : path.split("?")[0].split("/").at(-1)!;
    if (fail.has(key)) return Promise.reject(new Error("down"));
    if (key in over) return Promise.resolve(typeof over[key] === "function" ? (over[key] as () => unknown)() : over[key]);
    switch (key) {
      case "processing-runs":
        return Promise.resolve({ items: [] });
      case "evidence-tree":
        return Promise.resolve(TREE);
      case "recalculation":
        return Promise.resolve(RECALC);
      case "signoffs":
        return Promise.resolve({ items: [signed("summary_document", "R1")] });
      case "methodology-review":
        return Promise.resolve({ boxes: [], catalog: [], fields: [], groups: [] });
      case "requests":
        return Promise.resolve(REQUESTS);
      default:
        return Promise.reject(new Error(`unexpected ${path}`));
    }
  }) as typeof api);
  return calls;
}

const item = (documentId: string, processingState: string, disposition = "active") => ({ documentId, processingState, disposition }) as EvidenceItem;
/** Blocked and listed: A. Blocked but excluded from the tree: X. */
const EVIDENCE = [item("A", "blocked"), item("B", "extracted"), item("X", "blocked")];

const draw = (onOpen = vi.fn(), evidence = EVIDENCE, refreshKey = "a") => <BackendDashboard engagement={engagementConfig} evidence={evidence} refreshKey={refreshKey} onOpen={onOpen} onError={() => false} />;
const section = (name: string) => screen.getByRole("region", { name });
const button = (name: string) => screen.getByRole("button", { name });

describe("the dashboard on its reads", () => {
  beforeEach(() => {
    vi.mocked(api).mockReset();
  });

  it("draws the sheet's sections from their reads, and each opens its page", async () => {
    serve();
    const onOpen = vi.fn();
    render(draw(onOpen));
    await waitFor(() => expect(section("Blocking intake")).toHaveTextContent("1 document can't be read"), SOON);
    await waitFor(() => expect(section("Requests")).toHaveTextContent("Total requests1,20211"), SOON);
    expect(section("Requests")).toHaveTextContent("Verification100");
    await waitFor(() => expect(button("Summary documents and workbook")).toHaveTextContent("% Reviewed33%"), SOON);
    expect(button("Summary documents and workbook")).toHaveTextContent("Total3 documentsAccepted2 documentsReviewed1 document");
    expect(button("Supporting evidence")).toHaveTextContent("Scope 14 documents1 document25%");
    expect(button("Supporting evidence")).toHaveTextContent("Biogenic CO₂0 documents0 documents—");
    const reported = liveResultsFromRecalculation(RECALC).boxTotals.scope1!.reported;
    await waitFor(() => expect(button("Scope 1")).toHaveTextContent(`Reported${reported === null ? "Not entered" : formatTonnes(reported)}`), SOON);
    expect(button("Scope 1")).toHaveTextContent("Calculation lines2% Accepted0%Review statusPending");
    expect(button("Scope 2, market-based")).toHaveTextContent("Calculation lines—% Accepted—");
    expect(section("Methodology review")).toHaveTextContent("Inventory BoundaryPendingMethodPendingBase year and recalculationPending");
    // A screen reader hears each button's name and then its figures.
    expect(button("Requests")).toHaveAccessibleDescription(/Total requests\s*1,202/);
    expect(button("Scope 1")).toHaveAccessibleDescription(/Review status\s*Pending/);
    expect(button("Engagement information")).toHaveAccessibleDescription(/Data scope\s*Scope 1 & 2/);
    for (const gone of ["Your queue", "Details", "Evidence intake", "Opinion", "Setup complete"]) expect(screen.queryByText(gone)).toBeNull();

    for (const [name, target] of [
      ["Engagement information", { to: "setup" }],
      ["Requests", { to: "requests" }],
      ["Summary documents and workbook", { to: "summary" }],
      ["Supporting evidence", { to: "supporting" }],
      ["Methodology review", { to: "methodology" }],
      ["Scope 2, market-based", { to: "verification", box: "scope2_market" }],
      ["Biogenic CO₂", { to: "verification", box: "biogenic" }],
      ["Blocking intake", { to: "blocked" }],
    ] as const) {
      fireEvent.click(screen.getByRole("button", { name }));
      expect(onOpen).toHaveBeenLastCalledWith(target);
    }
  });

  it("shows no number while the reads are out", () => {
    vi.mocked(api).mockImplementation((() => new Promise(() => {})) as typeof api);
    render(draw());
    for (const name of ["Requests", "Supporting documents", "Methodology review", "Verification", "Blocking intake"]) {
      expect(section(name)).toHaveTextContent("Loading");
      expect(section(name).textContent).not.toMatch(/\d/);
    }
  });

  it("says a section couldn't load, never 0, and recovers with Try again", async () => {
    serve(new Set(["evidence-tree", "requests"]));
    render(draw());
    await waitFor(() => expect(section("Blocking intake")).toHaveTextContent("Couldn’t load this card."), SOON);
    expect(section("Requests")).toHaveTextContent("Couldn’t load this card.");
    expect(section("Requests").textContent).not.toMatch(/\d/);
    expect(section("Supporting documents").textContent).not.toMatch(/\d/);
    await waitFor(() => expect(button("Scope 1")).toBeInTheDocument(), SOON);

    serve();
    fireEvent.click(within(section("Blocking intake")).getByRole("button", { name: "Try again" }));
    expect(section("Blocking intake")).toHaveTextContent("Loading");
    expect(screen.queryByText(/can't be read/)).toBeNull();
    await waitFor(() => expect(section("Blocking intake")).toHaveTextContent("1 document can't be read"), SOON);
  });

  it("draws a new engagement's empty answers as zeros with no share, and no error", async () => {
    serve(new Set(), { "evidence-tree": EMPTY_TREE, signoffs: { items: [] } });
    render(draw(vi.fn(), []));
    await waitFor(() => expect(button("Summary documents and workbook")).toHaveTextContent("% Reviewed—Total0 documents"), SOON);
    expect(section("Supporting documents").textContent).not.toMatch(/NaN|100%/);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows only the engagement information before there is an engagement", () => {
    serve();
    render(<BackendDashboard engagement={{ ...engagementConfig, engagementId: "", clientName: "" }} evidence={[]} refreshKey="" onError={() => false} />);
    expect(screen.getByRole("heading", { name: "New engagement" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Requests" })).toBeNull();
    expect(api).not.toHaveBeenCalled();
  });

  it("reads again after the user's own action, and polls only processing-runs while a read is in flight", async () => {
    let runs = 0;
    const calls = serve(new Set(), {
      "processing-runs": () => {
        runs += 1;
        return { items: [{ run_id: "r", document_id: "A", engagement_id: "E", evidence_id: null, status: runs < 2 ? "in_progress" : "completed", started_at: null, completed_at: null }] };
      },
    });
    const { rerender } = render(draw());
    await waitFor(() => expect(runs).toBe(2), { timeout: 6000 });
    const reads = (end: string) => calls.filter((c) => c.endsWith(end)).length;
    await waitFor(() => expect(reads("/evidence-tree")).toBe(2), SOON);
    expect(reads("/recalculation")).toBe(1);
    rerender(draw(vi.fn(), EVIDENCE, "b"));
    await waitFor(() => expect(reads("/recalculation")).toBe(2), SOON);
  }, 20000);
});
