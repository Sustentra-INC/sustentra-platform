import type { EvidenceTree, TreeCounts } from "./evidenceTree";
import type { MethodologyReviewData } from "./methodologyReview";
import type { ProcessingRunView } from "./processingRuns";
import type { Recalculation } from "./recalculation";
import type { RequestTreeResponse } from "./requestTree";
import type { SignoffState } from "./signoffs";

/**
 * The dashboard has no route of its own (dashboard.md): it is built in the browser from the reads its target pages
 * make; utils/dashboardCounts.ts works the figures out. The engagement's value counts, which other screens share, are here.
 */

/** What each read answered; undefined while it loads or when it failed (the section says which). */
export interface DashboardReads {
  runs?: ProcessingRunView[];
  tree?: EvidenceTree;
  methodology?: MethodologyReviewData;
  recalculation?: Recalculation;
  signoffs?: SignoffState[];
  /** One tree per Requests sub-tab. */
  requests?: RequestTreeResponse[];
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
