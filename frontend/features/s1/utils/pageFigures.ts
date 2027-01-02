import type { EvidenceTree } from "../api/evidenceTree";
import type { CalculationLine } from "../api/recalculation";
import type { SignoffState } from "../api/signoffs";
import type { ResultBoxKey, ResultLine } from "../types/verificationResults";
import { addFigures, CATEGORY_NAMES, sameTonnes, scope1Rows, sumAll, withCategories, type CategoryRow, type Figures } from "./verificationPage";
import type { ResultBox } from "./verificationTable";

/**
 * The Verification page's figures, worked in one place: the Verification page draws them and Findings and conclusions
 * draws the same ones, so neither works a total out a second time.
 */
export function pageFigures({
  lines,
  boxes,
  tree,
  calcLines,
  states,
  opens,
  rowsIncomplete = false,
  treeOld = false,
}: {
  lines: ResultLine[];
  boxes: ResultBox[];
  tree: EvidenceTree | null;
  calcLines: CalculationLine[];
  /** The sign-offs: undefined while they are not known, and then no line counts as accepted. */
  states: ReadonlyMap<string, SignoffState> | undefined;
  /** The rows that open a calculation panel. */
  opens?: ReadonlySet<string>;
  rowsIncomplete?: boolean;
  treeOld?: boolean;
}) {
  const scope1 = scope1Rows(tree, calcLines, states, treeOld);
  /** The server's row for a Scope 1 category: the company's category figure, and the panel of its records. */
  const serverRow = (category: string) => lines.find((l) => l.id === `s1-${category}`);
  const hasPanel = (l: ResultLine) => l.facilities !== null || Boolean(opens?.has(l.id));
  const categories = withCategories(
    scope1.categories,
    // Only the sheet's four categories: a row with no tree category of its own (agricultural) has no figure to reach.
    lines.filter((l) => l.box === "scope1" && l.id.slice(3) in CATEGORY_NAMES && (hasPanel(l) || l.reported !== null)).map((l) => l.id.slice(3))
  );
  const boxOf = (key: ResultBoxKey) => boxes.find((b) => b.key === key) as ResultBox;

  /** Whether rows add up to what the server counted: where they do not, no short total is shown. */
  const accounts = (sum: number | null, server: ResultLine["recomputed"]) => sum === null || (server !== undefined && server !== null && sameTonnes(sum, server));
  const s1Live = boxOf("scope1").live;
  const s1Sum = rowsIncomplete || (s1Live && !accounts(scope1.figures.recomputed, s1Live.recomputed)) ? null : scope1.figures.recomputed;
  // The server calls its total incomplete: it is shown and not compared (the note under the table says why).
  const s1Partial = Boolean(s1Live?.partial || s1Live?.state?.label === "Incomplete");
  // A category with the company's figure and no line has no differences of its own to add.
  const unlined = categories.some((c) => !c.locked && c.count.total === 0 && Boolean(serverRow(c.category)?.reported));
  const s1Total: Figures = {
    reported: s1Live?.reported ?? null,
    recomputed: s1Sum,
    absolute: s1Sum === null || unlined ? null : scope1.figures.absolute,
    ...(s1Partial ? { partial: true } : {}),
  };
  const s1Notes = [...(s1Live?.notes ?? [])];
  if (s1Partial) {
    const why = s1Live?.state?.detail;
    if (why) s1Notes.push(why);
    if (s1Live?.state?.label !== "Incomplete" && s1Live?.partialNote && !s1Notes.includes(s1Live.partialNote)) s1Notes.push(s1Live.partialNote);
  }

  /** A category's figures: Reported is the company's own for the category; Recomputed its lines', when they are all it counts. */
  const categoryFigures = (category: CategoryRow): Figures => {
    const server = serverRow(category.category);
    const recomputed = server && !accounts(category.figures.recomputed, server.recomputed) ? null : category.figures.recomputed;
    return { reported: server?.reported ?? null, recomputed, absolute: recomputed === null ? null : category.figures.absolute, ...(server?.inconclusive ? { partial: true } : {}) };
  };

  /** Inventory totals on one Scope 2 basis: Scope 1 as its box has it, Scope 2 as the server does, unless still open. */
  const inventory = (boxKey: "scope2_location" | "scope2_market") => {
    const { live, rows } = boxOf(boxKey);
    const recomputed = !live || live.locked || live.partial ? null : live.recomputed;
    const compared = Boolean(live && live.reported !== null && recomputed !== null && !live.state);
    // Every reported row's difference, or none: a row without one (a total-only basis) would leave the sum short.
    const apart = rows.filter((r) => !r.notReported).map((r) => (r.difference === null ? null : Math.abs(r.difference)));
    const absolute = compared ? sumAll(apart) : null;
    const two: Figures = { reported: live?.reported ?? null, recomputed, absolute };
    return { one: s1Total, two, total: addFigures([s1Total, two]), live };
  };

  return { scope1, categories, serverRow, hasPanel, boxOf, s1Live, s1Total, s1Notes, categoryFigures, inventory };
}
