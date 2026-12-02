import type { ResultState } from "../types/verificationResults";

/**
 * Emission categories not in scope for this engagement (locked-categories.md). A locked category, line, node or
 * output has no figures: it reads "Not in scope for this engagement", never 0, "0%" or "No reviewed evidence". A total
 * that leaves one out keeps its figure and says so.
 */

export const NOT_IN_SCOPE_FOR_ENGAGEMENT = "Not in scope for this engagement";
export const EXCLUDES_LOCKED = "Excludes categories not in scope";

export const LOCKED_STATE: ResultState = {
  tone: "na",
  label: NOT_IN_SCOPE_FOR_ENGAGEMENT,
  detail: "This emission category is not enabled for this engagement, so nothing in it produces numbers.",
};

/** The seven category keys (the Evidence tree's), as the screens name them. */
const CATEGORY_LABELS: Record<string, string> = {
  stationary: "Stationary combustion",
  mobile: "Mobile combustion",
  fugitive: "Fugitive emissions",
  process: "Process emissions",
  purchased_energy: "Purchased energy",
  contractual: "Contractual instruments",
  biogenic: "Biogenic CO₂",
};

/** The names of the category keys an `excludes_locked` lists, for the note's tooltip. */
export function lockedCategoryNames(keys: readonly string[] | undefined): string[] {
  return (keys ?? []).map((k) => CATEGORY_LABELS[k] ?? k.replace(/_/g, " "));
}

/** The 409s a lock answers with, as the short line shown where the action was tried. Nothing was saved. */
export const CATEGORY_LOCK_ERRORS: Record<string, string> = {
  category_locked: "This category is not in scope for this engagement, so this can't be saved here. Nothing was saved.",
  category_check_failed: "Couldn't check whether this category is in scope for this engagement. Nothing was saved.",
};
