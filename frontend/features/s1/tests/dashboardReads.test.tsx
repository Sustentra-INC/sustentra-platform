/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn(),
}));

import { api } from "../../../lib/api";
import { dashboardFiguresFromReads, percentLabel, treeDocumentsNeedingYou, treeValueTotals } from "../api/dashboard";
import type { EvidenceTree, TreeCounts, TreeDocRow } from "../api/evidenceTree";
import type { ProcessingRunView } from "../api/processingRuns";
import type { RequestTreeResponse } from "../api/requestTree";
import { BackendDashboard } from "../components/BackendDashboard";
import { engagementConfig } from "../fixtures/engagementConfig";
import workbookExample from "./fixtures/recalculationWorkbookExample.json";

const SOON = { timeout: 5000 };
const counts = (accepted: number, to_review: number): TreeCounts => ({ documents: 1, values: accepted + to_review, accepted, to_review, issues: 0, pct_accepted: 0 });
const row = (id: string, over: Partial<TreeDocRow> = {}): TreeDocRow =>
  ({ document_id: id, file_name: `${id}.pdf`, period_start: null, period_end: null, facility_id: "F1", facility_name: "Kent", processing_status: "completed", detected_type: "Gas bill", also_in: [], values: 1, accepted: 0, flags: [], ...over }) as TreeDocRow;

/** A tree with one open category, one locked one, Block 2 and supporting unassigned rows. */
const TREE = {
  blocks: {
    summary: [],
    unassigned: [row("U1", { detected_type: null })],
    unassigned_counts: counts(0, 1),
    supporting: {
      unassigned: [row("S1", { facility_id: null, facility_note: "Account on two facilities" })],
      unassigned_counts: counts(1, 2),
      scopes: [
        {
          scope: "s1",
          label: "Scope 1",
          categories: [
            { category: "stationary", label: "Stationary", counts: counts(5, 3), level2s: [{ level2: "gas", label: "Gas", counts: counts(5, 3), lines: [{ line: {}, counts: counts(5, 3), documents: [row("L1"), row("L2", { facility_id: null, facility_suggestion: { facility_id: "F1" } as never })] }] }] },
            { category: "process", label: "Process", locked: true, counts: counts(9, 9), level2s: [] },
          ],
        },
      ],
    },
  },
  facilities: [],
  lines: [],
  set_aside: [],
} as unknown as EvidenceTree;

const tab = (draft: number, awaiting_client: number, awaiting_review = 0): RequestTreeResponse =>
  ({ statusCounts: { all: draft + awaiting_client + awaiting_review, draft, awaiting_client, awaiting_review, closed: 0 } }) as RequestTreeResponse;

describe("the dashboard's figures, from the §5 reads", () => {
  it("sums values over Block 2, supporting unassigned and the in-scope categories, never a locked one", () => {
    expect(treeValueTotals(TREE)).toEqual({ accepted: 6, toReview: 6 });
  });

  it("counts a document needing a person once: no type yet, or no facility with a suggestion or a note", () => {
    expect(treeDocumentsNeedingYou(TREE)).toBe(3);
  });

  it("counts a halted document as blocked, whatever its status says, and not as readable", () => {
    const doc = (id: string, extra: object = {}) => ({ document_id: id, file_name: `${id}.pdf`, uploaded_by: "x", uploaded_at: "", processing_status: "completed", ...extra });
    const figures = dashboardFiguresFromReads({
      documents: [
        doc("A"),
        doc("B", { halted: true, halt_code: "ocr_required", halt_reason: "Photo or scan." }),
        doc("C", { halted: true, halt_code: "split_into_documents" }),
        doc("D", { halted: false }),
      ],
    });
    expect(figures).toMatchObject({ documents: 4, documentsReadable: 2, blockedDocuments: 1, blockedDocumentName: "B.pdf" });
  });

  it("counts documents, blocked ones (failed status or failed run), requests across the three tabs, and the period", () => {
    const figures = dashboardFiguresFromReads(
      {
        documents: [
          { document_id: "A", file_name: "a.pdf", uploaded_by: "x", uploaded_at: "", processing_status: "completed" },
          { document_id: "B", file_name: "b.pdf", uploaded_by: "x", uploaded_at: "", processing_status: "completed" },
          { document_id: "C", file_name: "c.pdf", uploaded_by: "x", uploaded_at: "", processing_status: "in_progress" },
        ],
        runs: [{ run_id: "r", document_id: "B", engagement_id: "E", evidence_id: null, status: "failed", started_at: null, completed_at: null } as ProcessingRunView],
        tree: TREE,
        requests: [tab(1, 2), tab(0, 1, 4), tab(2, 0)],
      },
      { engagementId: "E", reportingPeriod: { start: "2025-01-01", end: null } }
    );
    expect(figures).toMatchObject({
      documents: 3,
      documentsReadable: 2,
      blockedDocuments: 1,
      blockedDocumentName: "b.pdf",
      documentsNeedingYou: 3,
      valuesReviewed: 6,
      valuesToReview: 6,
      requestsNotSent: 3,
      requestsAwaitingClient: 3,
      reportingPeriodIncomplete: true,
    });
  });

  it("prints a share above 0 and under 1% as <1%", () => {
    expect(percentLabel(1, 300)).toBe("<1%");
    expect(percentLabel(0, 300)).toBe("0%");
    expect(percentLabel(3, 300)).toBe("1%");
    expect(percentLabel(1, 4)).toBe("25%");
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
      case "documents":
        return Promise.resolve({ items: [{ document_id: "U1", file_name: "u1.pdf", processing_status: "completed" }, { document_id: "L1", file_name: "l1.pdf", processing_status: "completed" }] });
      case "processing-runs":
        return Promise.resolve({ items: [] });
      case "evidence-tree":
        return Promise.resolve(TREE);
      case "recalculation":
        return Promise.resolve({ ...(workbookExample as object), engagement_id: engagementConfig.engagementId });
      case "workpaper-items":
        return Promise.resolve({ items: [] });
      case "requests":
        return Promise.resolve(tab(2, 1));
      default:
        return Promise.reject(new Error(`unexpected ${path}`));
    }
  }) as typeof api);
  return calls;
}

const card = (name: string) => screen.getByText(name).closest(".s1-stage-card") as HTMLElement;

describe("the dashboard on its reads", () => {
  beforeEach(() => {
    vi.mocked(api).mockReset();
  });

  it("loads every read in parallel and draws each card from its own", async () => {
    const calls = serve();
    render(<BackendDashboard engagement={engagementConfig} refreshKey="" onError={() => false} />);
    await waitFor(() => expect(card("Review")).toHaveTextContent("50%"), SOON);
    expect(card("Evidence intake")).toHaveTextContent("2 of 2 documents");
    expect(screen.getByText(/requests? not sent yet/)).toBeInTheDocument();
    expect(screen.getByText(/requests? waiting on the client/)).toBeInTheDocument();
    for (const path of ["/documents", "/processing-runs", "/evidence-tree", "/recalculation", "/workpaper-items?kind=examination"]) {
      expect(calls.some((c) => c.endsWith(path))).toBe(true);
    }
    // One tree read: its tabCounts carry the three sub-tabs.
    expect(calls.filter((c) => c.includes("/requests/tree?tab="))).toEqual([`/engagements/${engagementConfig.engagementId}/requests/tree?tab=documents`]);
  });

  it("sums the request figures over the three sub-tabs from one answer's tabCounts", async () => {
    const counts = (t: RequestTreeResponse) => ({ openCount: 0, closedCount: 0, statusCounts: t.statusCounts! });
    const calls = serve(new Set(), { requests: { ...tab(2, 1), tabCounts: { documents: counts(tab(2, 1)), methodology: counts(tab(0, 3)), verification: counts(tab(4, 0)) } } });
    render(<BackendDashboard engagement={engagementConfig} refreshKey="" onError={() => false} />);
    // Each figure's own row: its number in the tile, then its words.
    const tile = (text: RegExp) => screen.getByText(text).closest(".s1-queue__row")?.querySelector(".s1-queue__tile");
    await waitFor(() => expect(tile(/requests not sent yet/)).toHaveTextContent("6"), SOON);
    expect(tile(/requests waiting on the client/)).toHaveTextContent("4");
    expect(calls.filter((c) => c.includes("/requests/tree?tab="))).toHaveLength(1);
  });

  it("keeps drawing when one read fails: that card says so, with Try again, and recovers", async () => {
    serve(new Set(["evidence-tree"]));
    render(<BackendDashboard engagement={engagementConfig} refreshKey="" onError={() => false} />);
    await waitFor(() => expect(card("Review")).toHaveTextContent("Couldn’t load this card."), SOON);
    // The other cards draw from their own reads.
    expect(card("Evidence intake")).toHaveTextContent("2 of 2 documents");
    expect(card("Assessment")).not.toHaveTextContent("Couldn’t load");
    expect(screen.getByText("Couldn't check documents and values waiting for you.")).toBeInTheDocument();

    serve();
    fireEvent.click(within(card("Review")).getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(card("Review")).toHaveTextContent("50%"), SOON);
    expect(screen.queryByText("Couldn't check documents and values waiting for you.")).toBeNull();
  });

  it("draws a new engagement's empty answers as empty states, not errors", async () => {
    const emptyTree = { blocks: { summary: [], unassigned: [], supporting: { scopes: [], unassigned: [] } }, facilities: [], lines: [], set_aside: [] };
    serve(new Set(), { documents: { items: [] }, "evidence-tree": emptyTree, requests: tab(0, 0) });
    render(<BackendDashboard engagement={engagementConfig} refreshKey="" onError={() => false} />);
    await waitFor(() => expect(card("Evidence intake")).toHaveTextContent("Upload documents to begin"), SOON);
    expect(card("Review")).toHaveTextContent("No values to review yet");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("reads again after the user's own action, and polls only processing-runs while a read is in flight", async () => {
    let runs = 0;
    const calls = serve(new Set(), {
      "processing-runs": () => {
        runs += 1;
        return { items: [{ run_id: "r", document_id: "L1", engagement_id: "E", evidence_id: null, status: runs < 2 ? "in_progress" : "completed", started_at: null, completed_at: null }] };
      },
    });
    const { rerender } = render(<BackendDashboard engagement={engagementConfig} refreshKey="a" onError={() => false} />);
    await waitFor(() => expect(runs).toBe(2), { timeout: 6000 });
    const treeReads = () => calls.filter((c) => c.endsWith("/evidence-tree")).length;
    const recalcReads = () => calls.filter((c) => c.endsWith("/recalculation")).length;
    // The read finished: the documents and the tree are read once more; the recalculation is never polled.
    await waitFor(() => expect(treeReads()).toBe(2), SOON);
    expect(recalcReads()).toBe(1);
    rerender(<BackendDashboard engagement={engagementConfig} refreshKey="b" onError={() => false} />);
    await waitFor(() => expect(recalcReads()).toBe(2), SOON);
  }, 20000);
});

describe("the dashboard's Details, boundary approach (PRO-125)", () => {
  const shownAfter = async (fail: Set<string>, over: Record<string, unknown>) => {
    serve(fail, over);
    render(<BackendDashboard engagement={{ ...engagementConfig, engagementId: "ENG-1", boundaryApproach: "" }} refreshKey="1" onError={() => false} />);
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    return () => screen.getByText("Organizational boundary approach").parentElement?.textContent;
  };

  it("shows the accepted approach", async () => {
    const value = await shownAfter(new Set(), { recalculation: { ...workbookExample, consolidation_approach: "Financial Control" } });
    await waitFor(() => expect(value()).toBe("Organizational boundary approachFinancial Control"), SOON);
  });

  it("says Couldn't load when the results can't be read", async () => {
    const value = await shownAfter(new Set(["recalculation"]), {});
    await waitFor(() => expect(value()).toBe("Organizational boundary approachCouldn't load"), SOON);
  });
});
