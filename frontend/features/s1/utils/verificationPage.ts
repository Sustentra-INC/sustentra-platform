import type { EvidenceTree } from "../api/evidenceTree";
import { isLockedLine, type CalculationLine } from "../api/recalculation";
import { signaturesOf, signoffKey, type Signature, type SignoffState } from "../api/signoffs";

/**
 * The Verification page's own arithmetic: which rows Scope 1 has, what each row shows, and how differences and
 * percentages are worked out. It changes no calculated figure: every number is the server's, only added up here.
 * Everything is worked from full-precision numbers; rounding is for display alone.
 */

/* ------------------------------------- figures ------------------------------------- */

export interface Figures {
  reported: number | null;
  recomputed: number | null;
  /** Σ |Recomputed − Reported| of the lines beneath; null where one of them lacks either. */
  absolute: number | null;
  /** The server calls this total incomplete: its figures show, and nothing is compared with them. */
  partial?: boolean;
}

export const NO_FIGURES: Figures = { reported: null, recomputed: null, absolute: null };

/** The sum, or null when there is nothing to add or any part is missing: never a partial total. */
export function sumAll(values: (number | null)[]): number | null {
  if (!values.length) return null;
  let total = 0;
  for (const value of values) {
    if (value === null) return null;
    total += value;
  }
  return total;
}

/** Two figures that are the same but for the order they were added in. */
export const sameTonnes = (a: number, b: number) => Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(a), Math.abs(b));

/** One row's figures from what is reported and recomputed for it alone. */
export function ownFigures(reported: number | null, recomputed: number | null): Figures {
  return { reported, recomputed, absolute: reported === null || recomputed === null ? null : Math.abs(recomputed - reported) };
}

/** A higher row's figures: Reported and Recomputed only when every row beneath has one. */
export function addFigures(parts: Figures[]): Figures {
  return {
    reported: sumAll(parts.map((p) => p.reported)),
    recomputed: sumAll(parts.map((p) => p.recomputed)),
    absolute: sumAll(parts.map((p) => p.absolute)),
    ...(parts.some((p) => p.partial) ? { partial: true } : {}),
  };
}

export type DifferenceMode = "net" | "absolute";

export function differenceOf(row: Figures, mode: DifferenceMode): number | null {
  if (row.partial || row.reported === null || row.recomputed === null) return null;
  const net = row.recomputed - row.reported;
  if (mode === "net") return net;
  // The lines' absolute differences cannot come to less than |Net|: where they do, the lines are not all of the row.
  return row.absolute !== null && (row.absolute >= Math.abs(net) || sameTonnes(row.absolute, Math.abs(net))) ? row.absolute : null;
}

/* ---------------------------------- the % columns ---------------------------------- */

export type Numerator = "difference" | "reported" | "recomputed";
export type Denominator = "row_reported" | "row_recomputed" | "total_reported" | "total_recomputed";

export interface PercentColumn {
  id: string;
  name: string;
  num: Numerator;
  den: Denominator;
}

export interface TablePrefs {
  mode: DifferenceMode;
  columns: PercentColumn[];
}

/** The column every table starts with: the only one that highlights. */
export const DIFFERENCE_COLUMN_ID = "pct";

export const DEFAULT_PREFS: TablePrefs = {
  mode: "net",
  columns: [{ id: DIFFERENCE_COLUMN_ID, name: "% Difference", num: "difference", den: "row_reported" }],
};

export const NUMERATORS: { value: Numerator; label: string }[] = [
  { value: "difference", label: "Difference" },
  { value: "reported", label: "Reported" },
  { value: "recomputed", label: "Recomputed" },
];

export const DENOMINATORS: { value: Denominator; label: string; words: string }[] = [
  { value: "row_reported", label: "This row, reported", words: "row reported" },
  { value: "row_recomputed", label: "This row, recomputed", words: "row recomputed" },
  { value: "total_reported", label: "Scope total, reported", words: "scope total reported" },
  { value: "total_recomputed", label: "Scope total, recomputed", words: "scope total recomputed" },
];

/** The header's subtext: "Difference ÷ row reported". */
export function formulaOf(column: PercentColumn): string {
  return `${NUMERATORS.find((n) => n.value === column.num)?.label} ÷ ${DENOMINATORS.find((d) => d.value === column.den)?.words}`;
}

/** The cell as a fraction; null where a value it needs is missing or the denominator is 0. */
export function percentOf(column: PercentColumn, row: Figures, total: Figures, mode: DifferenceMode): number | null {
  if (row.partial || (total.partial && column.den === "total_recomputed")) return null;
  const num = column.num === "difference" ? differenceOf(row, mode) : row[column.num];
  const of = column.den.startsWith("row_") ? row : total;
  const den = column.den.endsWith("_reported") ? of.reported : of.recomputed;
  return num === null || den === null || den === 0 ? null : num / den;
}

/** Beyond the materiality threshold either way (a percentage, 5 for 5%); exactly at it is not, as the server judges. */
export function isHighlighted(column: PercentColumn, fraction: number | null, tolerancePct: number): boolean {
  if (column.id !== DIFFERENCE_COLUMN_ID || column.num !== "difference" || fraction === null) return false;
  return Math.abs(fraction * 100) > tolerancePct;
}

/* ------------------------------- the choices, kept here ------------------------------ */

export type PagePrefs = Record<string, TablePrefs>;

/** Kept in this browser, for this engagement and person only. */
export const prefsKey = (engagementId: string, userId: string | null) => `s1.verification.columns|${engagementId}|${userId ?? ""}`;

function isColumn(value: unknown): value is PercentColumn {
  const c = value as Partial<PercentColumn> | null;
  return Boolean(
    c && typeof c.id === "string" && typeof c.name === "string" && c.name &&
    NUMERATORS.some((n) => n.value === c.num) && DENOMINATORS.some((d) => d.value === c.den)
  );
}

/** What was kept; anything unreadable is left out, so a table never breaks on it. */
export function readPrefs(key: string): PagePrefs {
  try {
    const saved: unknown = JSON.parse(window.localStorage.getItem(key) ?? "{}");
    if (!saved || typeof saved !== "object") return {};
    const out: PagePrefs = {};
    for (const [table, value] of Object.entries(saved as Record<string, Partial<TablePrefs> | null>)) {
      if (!value || !Array.isArray(value.columns)) continue;
      out[table] = { mode: value.mode === "absolute" ? "absolute" : "net", columns: value.columns.filter(isColumn) };
    }
    return out;
  } catch {
    return {};
  }
}

export function writePrefs(key: string, prefs: PagePrefs): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(prefs));
  } catch {
    /* storage unavailable: the choices last until the page is left */
  }
}

/* ------------------------------------ Scope 1 rows ----------------------------------- */

export interface AcceptedCount {
  accepted: number;
  total: number;
}

export interface LineRow {
  key: string;
  name: string;
  /** The recalculation's line: its panel. Null for a line the tree lists and the recalculation does not: nothing to open. */
  line: CalculationLine | null;
  locked: boolean;
  /** Not in scope by a tree that has since failed to re-read: nothing is said of the line. */
  unknown?: boolean;
  /** The standing Accept, when the line has one that needs no review again. */
  signature: Signature | null;
  figures: Figures;
}

export interface Level2Row {
  id: string;
  name: string;
  lines: LineRow[];
  figures: Figures;
  count: AcceptedCount;
}

export interface CategoryRow {
  category: string;
  name: string;
  locked: boolean;
  unknown?: boolean;
  level2s: Level2Row[];
  figures: Figures;
  count: AcceptedCount;
}

export interface ScopeRows {
  categories: CategoryRow[];
  count: AcceptedCount;
  /** The sums over every line: the total row's Reported is the company's own, never this. */
  figures: Figures;
}

/** A line is accepted by its calculation panel's sign-off; one that needs review again is not accepted. */
export function acceptedBy(states: ReadonlyMap<string, SignoffState> | undefined, lineKey: string): Signature | null {
  return signaturesOf(states?.get(signoffKey({ type: "calc_line", key: lineKey }))).find((s) => !s.stale) ?? null;
}

/** The Total (mtCO₂e) the line's panel shows; null where it shows none. */
export function lineTotal(line: CalculationLine): number | null {
  const noFactor = line.counts_toward === "stationary" && (line.failed_runs ?? []).some((f) => f.no_factor);
  if (line.flags?.includes("refrigerant_gwp_needed")) return null;
  if (line.smb?.mixed || (noFactor && (line.results?.total_co2e_t ?? null) === null)) return null;
  return line.results?.total_co2e_t ?? null;
}

export const CATEGORY_NAMES: Record<string, string> = {
  stationary: "Stationary combustion",
  mobile: "Mobile combustion",
  fugitive: "Fugitive emissions",
  process: "Process emissions",
  agricultural: "Agricultural emissions",
};

/**
 * Scope 1's rows: the Supporting documents tree's categories, their Level 2 items and their calculation lines, by the
 * same names in the same order. A Scope 1 line the recalculation has and the tree does not is added under its own
 * category and Level 2, so no line is lost; a line is drawn once.
 */
export function scope1Rows(
  tree: EvidenceTree | null,
  calcLines: CalculationLine[],
  states: ReadonlyMap<string, SignoffState> | undefined,
  /** The tree's last read failed and this is the one before: its "not in scope" is no longer known to hold. */
  oldTree = false
): ScopeRows {
  const byKey = new Map(calcLines.map((l) => [l.key, l]));
  const scopes = tree?.blocks?.supporting?.scopes ?? [];
  // A line the tree lists under any scope has its place there.
  const listed = new Set(scopes.flatMap((s) => s.categories.flatMap((c) => c.level2s.flatMap((l) => l.lines.map((n) => n.line.key)))));

  const row = (key: string, name: string, locked: boolean): LineRow => {
    const line = byKey.get(key) ?? null;
    const stub = line !== null && isLockedLine(line);
    const off = locked || stub;
    const unknown = oldTree && locked && !stub;
    const signature = off || !line ? null : acceptedBy(states, key);
    return {
      key,
      name,
      line: off && !(unknown && line) ? null : line,
      locked: off,
      ...(unknown ? { unknown } : {}),
      signature,
      figures: off ? NO_FIGURES : ownFigures(line?.reported_total_co2e_t ?? null, line && signature ? lineTotal(line) : null),
    };
  };

  type Draft = { category: string; name: string; locked: boolean; level2s: Map<string, { name: string; lines: LineRow[] }> };
  const drafts = new Map<string, Draft>();
  const draft = (category: string, name: string, locked: boolean) => {
    let found = drafts.get(category);
    if (!found) drafts.set(category, (found = { category, name, locked, level2s: new Map() }));
    return found;
  };
  const level2 = (of: Draft, id: string, name: string) => {
    let found = of.level2s.get(id);
    if (!found) of.level2s.set(id, (found = { name, lines: [] }));
    return found;
  };
  const drawn = new Set<string>();

  for (const category of scopes.find((s) => s.scope === "s1")?.categories ?? []) {
    const of = draft(category.category, category.label, Boolean(category.locked));
    for (const item of category.level2s) {
      const under = level2(of, item.level2, item.label);
      for (const { line } of item.lines) {
        if (drawn.has(line.key)) continue;
        drawn.add(line.key);
        under.lines.push(row(line.key, line.label, Boolean(category.locked || (line as { locked?: boolean }).locked)));
      }
    }
  }
  for (const line of calcLines) {
    if (line.scope !== "s1" || line.category === "biogenic" || listed.has(line.key) || drawn.has(line.key)) continue;
    drawn.add(line.key);
    const of = draft(line.category, CATEGORY_NAMES[line.category] ?? line.category, false);
    level2(of, line.level2_key || line.level2, line.level2).lines.push(row(line.key, line.label, of.locked));
  }

  /** Lines that count: a category not in scope is listed, and is in no total and no count. */
  const counted = (lines: LineRow[]) => lines.filter((l) => !l.locked);
  const summed = (lines: LineRow[]) => ({
    figures: addFigures(counted(lines).map((l) => l.figures)),
    count: { accepted: counted(lines).filter((l) => l.signature).length, total: counted(lines).length },
  });
  const categories = [...drafts.values()].map((d): CategoryRow => {
    const level2s = [...d.level2s].map(([id, item]) => ({ id, name: item.name, lines: item.lines, ...summed(item.lines) }));
    // The recalculation's own stubs still say it: every line of the category is one.
    const held = level2s.flatMap((l) => l.lines);
    const unknown = oldTree && d.locked && !(held.length && held.every((l) => l.locked && !l.unknown));
    return { category: d.category, name: d.name, locked: d.locked, ...(unknown ? { unknown } : {}), level2s, ...summed(level2s.flatMap((l) => l.lines)) };
  });
  return { categories, ...summed(categories.flatMap((c) => c.level2s.flatMap((l) => l.lines))) };
}

/**
 * The categories the server has a row for and the tree and the lines do not (records on no calculation line, or a
 * category figure alone): each gets its row, in the usual order, with no lines under it.
 */
export function withCategories(rows: CategoryRow[], categories: string[]): CategoryRow[] {
  const order = Object.keys(CATEGORY_NAMES);
  const out = [...rows];
  for (const category of categories) {
    if (out.some((c) => c.category === category)) continue;
    const at = out.findIndex((c) => order.indexOf(c.category) > order.indexOf(category));
    out.splice(at < 0 ? out.length : at, 0, { category, name: CATEGORY_NAMES[category] ?? category, locked: false, level2s: [], figures: NO_FIGURES, count: { accepted: 0, total: 0 } });
  }
  return out;
}
