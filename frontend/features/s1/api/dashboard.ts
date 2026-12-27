import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import type { BackendDocumentLike } from "../adapters/evidenceAdapter";
import { api } from "../../../lib/api";
import type { Examination } from "../types/verification";
import { testedExaminationKeys } from "../utils/verificationTable";
import { dashboardFigures, type DashboardFigures } from "../utils/engagementActivity";
import type { EvidenceTree, TreeCounts, TreeDocRow } from "./evidenceTree";
import type { ProcessingRunView } from "./processingRuns";
import { coverageFromRecalculation, missingReportedTotals, type Recalculation } from "./recalculation";
import type { StatusCounts } from "./requestTree";

/**
 * The dashboard has no route of its own (dashboard.md): it is built in the browser from reads other screens use. This
 * file holds the two reads no other screen makes in this shape (the plain documents list and the examination items)
 * and the one place every figure is worked out from what the reads answered.
 */

export function getEngagementDocuments(engagementId: string): Promise<BackendDocumentLike[]> {
  return api<{ items: BackendDocumentLike[] }>(`/engagements/${encodeURIComponent(engagementId)}/documents`).then((a) => a.items ?? []);
}

/** The examination states (workpaper items, kind=examination): what "results examined" counts. */
export function getExaminations(engagementId: string): Promise<Record<string, Examination>> {
  return api<{ items: { kind: string; payload: Record<string, unknown> }[] }>(
    `/engagements/${encodeURIComponent(engagementId)}/workpaper-items?kind=examination`
  ).then(({ items }) => {
    const out: Record<string, Examination> = {};
    for (const item of items ?? []) {
      const { dataPointId, ...examination } = item.payload as unknown as Examination & { dataPointId: string };
      if (dataPointId) out[dataPointId] = examination;
    }
    return out;
  });
}

/** What each read answered; undefined while it loads or when it failed (the card says which). */
export interface DashboardReads {
  documents?: BackendDocumentLike[];
  runs?: ProcessingRunView[];
  tree?: EvidenceTree;
  recalculation?: Recalculation;
  examinations?: Record<string, Examination>;
  /** The three Requests sub-tabs' counts, from one tree read's tabCounts. */
  requests?: { statusCounts?: StatusCounts | null }[];
}

const EMPTY_COUNTS: Pick<TreeCounts, "accepted" | "to_review"> = { accepted: 0, to_review: 0 };

export interface ValueTotals {
  accepted: number;
  toReview: number;
}

/** The server's value counts, or null when the tree has none (the demo's). */
export function serverValueTotals(tree: EvidenceTree): ValueTotals | null {
  return tree.value_totals ? { accepted: tree.value_totals.accepted, toReview: tree.value_totals.to_review } : null;
}

/** Values reviewed and waiting, as the server counts them (`value_totals`). Without that, summed over the tree: Block 2,
 *  the supporting unassigned rows and every category that is in scope. A locked category (not in scope for this
 *  engagement) adds nothing, never a 0 of its own. Summary documents carry no values. */
export function treeValueTotals(tree: EvidenceTree): ValueTotals {
  const counted = serverValueTotals(tree);
  if (counted) return counted;
  const parts: Pick<TreeCounts, "accepted" | "to_review">[] = [tree.blocks.unassigned_counts ?? EMPTY_COUNTS, tree.blocks.supporting.unassigned_counts ?? EMPTY_COUNTS];
  for (const scope of tree.blocks.supporting.scopes) for (const category of scope.categories) if (!category.locked) parts.push(category.counts);
  return parts.reduce((sum, c) => ({ accepted: sum.accepted + (c.accepted ?? 0), toReview: sum.toReview + (c.to_review ?? 0) }), { accepted: 0, toReview: 0 });
}

/** Documents that need a person: no type yet (Block 2), or no facility with a suggestion or a note why (dashboard.md). */
export function treeDocumentsNeedingYou(tree: EvidenceTree): number {
  const ids = new Set(tree.blocks.unassigned.map((d) => d.document_id));
  const rows: TreeDocRow[] = [...tree.blocks.supporting.unassigned];
  for (const scope of tree.blocks.supporting.scopes)
    for (const category of scope.categories) {
      for (const l2 of category.level2s) for (const line of l2.lines) rows.push(...line.documents);
      rows.push(...(category.general?.documents ?? []));
    }
  for (const row of rows) if (row.facility_id === null && (row.facility_suggestion || row.facility_note)) ids.add(row.document_id);
  return ids.size;
}

/** The figures the dashboard draws, from whatever has answered. A read that hasn't answered adds nothing. */
export function dashboardFiguresFromReads(
  reads: DashboardReads,
  /** The open engagement (it came from GET /engagements/{id}): a Setup save reaches the period row at once. */
  engagement?: { engagementId: string; reportingPeriod: { start: string | null; end: string | null } }
): DashboardFigures {
  const documents = reads.documents ?? [];
  const failedRun = new Set((reads.runs ?? []).filter((r) => r.status === "failed").map((r) => r.document_id));
  // A halted read is blocked whatever the status says (supporting-documents.md). A file split into its parts counts
  // nothing: its parts are documents of their own.
  const halted = (d: BackendDocumentLike) => d.halted === true && d.halt_code !== "split_into_documents";
  const blocked = documents.filter((d) => d.processing_status === "failed" || failedRun.has(d.document_id) || halted(d));
  const values = reads.tree ? treeValueTotals(reads.tree) : { accepted: 0, toReview: 0 };
  const calculated = reads.recalculation ? testedExaminationKeys(liveResultsFromRecalculation(reads.recalculation).lines) : [];
  const examinations = reads.examinations ?? {};
  const sum = (status: "draft" | "awaiting_client" | "awaiting_review" | "closed") =>
    (reads.requests ?? []).reduce((n, tab) => n + (tab.statusCounts?.[status] ?? 0), 0);
  return {
    documents: documents.length,
    documentsReadable: documents.filter((d) => d.processing_status === "completed" && !d.halted).length,
    blockedDocuments: blocked.length,
    ...(blocked.length === 1 ? { blockedDocumentName: blocked[0].file_name } : {}),
    documentsNeedingYou: reads.tree ? treeDocumentsNeedingYou(reads.tree) : 0,
    valuesReviewed: values.accepted,
    valuesToReview: values.toReview,
    requestsNotSent: sum("draft"),
    requestsAwaitingClient: sum("awaiting_client"),
    requestsResolved: sum("closed"),
    requestsRaised: sum("draft") + sum("awaiting_client") + sum("awaiting_review") + sum("closed"),
    // The evidence checks by data point (shown only with SHOW_COVERAGE): from the recalculation, once a document is in.
    coverage:
      reads.recalculation && documents.length
        ? dashboardFigures({ evidence: [], values: [], asks: [], findings: [], coverage: coverageFromRecalculation(reads.recalculation) }).coverage
        : null,
    reportingPeriodIncomplete: Boolean(engagement?.engagementId) && (!engagement?.reportingPeriod.start || !engagement?.reportingPeriod.end),
    reportedTotalsMissing: reads.recalculation ? missingReportedTotals(reads.recalculation).length : 0,
    dataPointsCalculated: calculated.length,
    dataPointsExamined: calculated.filter((id) => examinations[id] && examinations[id].examinationState !== "not_examined").length,
    findings: 0,
  };
}

/** A share as the cards print it: "<1%" for anything above 0 and under 1%, else the whole percent. */
export function percentLabel(done: number, total: number): string {
  if (total <= 0 || done <= 0) return "0%";
  const pct = (done / total) * 100;
  return pct < 1 ? "<1%" : `${Math.round(pct)}%`;
}
