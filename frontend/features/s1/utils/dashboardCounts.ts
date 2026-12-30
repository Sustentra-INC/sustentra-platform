import type { TreeDocRow, EvidenceTree } from "../api/evidenceTree";
import { requestRowsOf } from "../api/evidenceTree";
import { boundaryListWaits, boxAccepted, methodologyBoxViews, SECTION_OF, type MethodologyReviewData } from "../api/methodologyReview";
import { isLockedLine, type Recalculation } from "../api/recalculation";
import { rowOfLine } from "../adapters/recalculationResultsAdapter";
import { signaturesOf, signoffKey, type SignoffState, type SignoffTarget } from "../api/signoffs";
import type { RequestTreeResponse, ServerStatus, TreeNode } from "../api/requestTree";
import type { RequestTab } from "../requests/requestTree";
import type { AskOrigin } from "../types/requests";
import type { ResultBoxKey } from "../types/verificationResults";

/**
 * The Dashboard's counts (Claire's sheet, "Dashboard"). Each one is read from the answers the target page reads and
 * worked out with that page's own rules, so the two can't disagree. Nothing here runs on an answer that hasn't arrived.
 */

/** A share as printed: "—" with nothing to take a share of, "100%" only when every one is done. */
export function shareLabel(done: number, total: number): string {
  if (total <= 0) return "—";
  if (done >= total) return "100%";
  if (done <= 0) return "0%";
  const pct = (done / total) * 100;
  return pct < 1 ? "<1%" : `${Math.min(99, Math.round(pct))}%`;
}

/** Signed off now: at least one person's sign-off that nothing has changed since ("Needs review again" doesn't count). */
export function signedNow(signoffs: SignoffState[], target: SignoffTarget): boolean {
  const state = signoffs.find((s) => signoffKey(s) === signoffKey(target));
  return signaturesOf(state).some((s) => !s.stale);
}

/* ------------------------------ Requests ------------------------------ */

export type RequestCountKey = Extract<ServerStatus, "awaiting_client" | "awaiting_review" | "closed">;
export type RequestCounts = Record<RequestTab | "total", Record<RequestCountKey, number>>;

/** Which of the three sections a request's From names. A request made on Requests itself ("requests_tab") has none. */
const SECTION_OF_ORIGIN: Partial<Record<AskOrigin, RequestTab>> = {
  workspace_document: "documents",
  review_value: "documents",
  expected_item: "documents",
  data_point: "documents",
  methodology_row: "methodology",
  calculation_line: "verification",
};

/** `trees`: one per sub-tab. A request counts in its From section; with no From among the three, on the sub-tab the
 *  Requests page lists it under. Total is the three added up; drafts are not one of the three figures. */
export function requestCounts(trees: RequestTreeResponse[]): RequestCounts {
  const zero = () => ({ awaiting_client: 0, awaiting_review: 0, closed: 0 });
  const counts: RequestCounts = { total: zero(), documents: zero(), methodology: zero(), verification: zero() };
  const seen = new Set<string>();
  for (const tree of trees) {
    const walk = (node: TreeNode) => {
      for (const request of node.requests) {
        if (seen.has(request.id)) continue;
        seen.add(request.id);
        const status = request.status;
        if (status !== "awaiting_client" && status !== "awaiting_review" && status !== "closed") continue;
        const section = SECTION_OF_ORIGIN[request.origin as AskOrigin] ?? tree.tab;
        counts[section][status] += 1;
        counts.total[status] += 1;
      }
      node.children.forEach(walk);
    };
    [...tree.nodes, tree.uncategorised].forEach(walk);
  }
  return counts;
}

/* -------------------------- Supporting documents -------------------------- */

export interface SummaryCounts {
  total: number;
  accepted: number;
  reviewed: number;
  unassigned: number;
  excluded: number;
}

export function summaryCounts(tree: EvidenceTree, signoffs: SignoffState[]): SummaryCounts {
  const { summary, summary_counts, unassigned, unassigned_counts } = tree.blocks;
  return {
    total: summary_counts?.documents ?? summary.length,
    accepted: summary.filter((d) => d.accepted_by_preparer).length,
    reviewed: summary.filter((d) => signedNow(signoffs, { type: "summary_document", key: d.document_id })).length,
    unassigned: unassigned_counts?.documents ?? unassigned.length,
    excluded: tree.set_aside.length,
  };
}

export type EvidenceScope = "s1" | "s2" | "biogenic";

export interface SupportingCounts {
  scopes: Record<EvidenceScope, { total: number; accepted: number }>;
  unassigned: number;
  excluded: number;
}

export function supportingCounts(tree: EvidenceTree): SupportingCounts {
  const { supporting } = tree.blocks;
  const rowsOfScope = (key: string): TreeDocRow[] => {
    const scope = supporting.scopes.find((s) => s.scope === key);
    return (scope?.categories ?? []).flatMap((c) => [...c.level2s.flatMap((l) => l.lines.flatMap((n) => n.documents)), ...(c.general?.documents ?? [])]);
  };
  // Accepted as a whole: every value of the document is accepted, wherever it sits, and it has at least one.
  const byDocument = new Map<string, { values: number; open: boolean }>();
  for (const row of [...supporting.unassigned, ...supporting.scopes.flatMap((s) => rowsOfScope(s.scope))]) {
    const seen = byDocument.get(row.document_id) ?? { values: 0, open: false };
    byDocument.set(row.document_id, { values: seen.values + row.values, open: seen.open || row.accepted < row.values });
  }
  const whole = (id: string) => {
    const d = byDocument.get(id);
    return Boolean(d && d.values > 0 && !d.open);
  };
  const scopeCounts = (key: EvidenceScope) => {
    const ids = [...new Set(rowsOfScope(key).map((r) => r.document_id))];
    return { total: supporting.scopes.find((s) => s.scope === key)?.counts?.documents ?? ids.length, accepted: ids.filter(whole).length };
  };
  return {
    scopes: { s1: scopeCounts("s1"), s2: scopeCounts("s2"), biogenic: scopeCounts("biogenic") },
    unassigned: supporting.unassigned_counts?.documents ?? supporting.unassigned.length,
    excluded: tree.set_aside.length,
  };
}

/** The documents Supporting documents lists: what its "Blocked" count is taken over. */
export function listedDocumentIds(tree: EvidenceTree): Set<string> {
  return new Set(requestRowsOf(tree).rows.keys());
}

/* -------------------------- Methodology review -------------------------- */

export type SectionStatus = "Pending" | "Accepted" | "Reviewed";
export const METHODOLOGY_SECTIONS = ["Inventory Boundary", "Methods", "Base year and recalculation"] as const;
export type MethodologySection = (typeof METHODOLOGY_SECTIONS)[number];

/** Accepted: every box of the section is accepted. Reviewed: the page's sign-off stands (Review is on the page as a
 *  whole, so it covers every section). */
export function methodologyStatus(
  data: MethodologyReviewData,
  listed: { name?: string }[],
  signoffs: SignoffState[],
  showBiogenic: boolean
): Record<MethodologySection, SectionStatus> {
  const records = new Map(data.fields.map((r) => [r.fieldId, r]));
  const views = methodologyBoxViews(data, showBiogenic);
  const reviewed = signedNow(signoffs, { type: "page", key: "methodology_review" });
  const status = (section: MethodologySection): SectionStatus => {
    if (reviewed) return "Reviewed";
    const own = views.filter((v) => SECTION_OF[v.box.box] === section);
    const accepted = own.every((v) => boxAccepted(v.defs.map((d) => records.get(d.fieldId))) && !(v.box.box === "boundary" && boundaryListWaits(data, listed)));
    return own.length && accepted ? "Accepted" : "Pending";
  };
  return {
    "Inventory Boundary": status("Inventory Boundary"),
    Methods: status("Methods"),
    "Base year and recalculation": status("Base year and recalculation"),
  };
}

/* ------------------------------ Verification ------------------------------ */

export interface VerificationLines {
  /** Null: the box has no calculation lines of its own on Verification (Scope 2 market-based). */
  lines: number | null;
  accepted: number;
  reviewed: boolean;
}

/** A box's calculation lines as Verification lists them, the accepted ones, and whether the box is reviewed. */
export function verificationLines(result: Recalculation, box: ResultBoxKey, signoffs: SignoffState[]): VerificationLines {
  const reviewed = signedNow(signoffs, { type: "verification_block", key: box });
  if (box === "scope2_market") return { lines: null, accepted: 0, reviewed };
  const own = (result.calculation_lines ?? []).filter((line) => {
    if (isLockedLine(line)) return false;
    if (box === "biogenic") return line.category === "biogenic";
    return line.category !== "biogenic" && rowOfLine(line).startsWith(box === "scope1" ? "s1-" : "s2l-");
  });
  return { lines: own.length, accepted: own.filter((line) => signedNow(signoffs, { type: "calc_line", key: line.key })).length, reviewed };
}
