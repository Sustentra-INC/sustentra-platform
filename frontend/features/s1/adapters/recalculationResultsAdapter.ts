import {
  describeLeftOut,
  FLAG_NOTE,
  isLockedLine,
  lineName,
  type CategoryKey,
  type CountedAsZeroKey,
  FACTOR_NOT_AVAILABLE,
  NO_MARKET_FACTOR,
  type MissingReason,
  type NodeStatus,
  type OutputStatus,
  type RecalcCategory,
  type RecalcInput,
  type RecalcLine,
  type CalculationLine,
  type RecalcStep,
  type Recalculation,
  type RollupCategory,
  type RollupMissing,
  type RollupSourceKey,
} from "../api/recalculation";
import { LOCKED_STATE, lockedCategoryNames } from "../utils/lockedCategories";
import type {
  CalcCell,
  CalcStep,
  EvidenceSource,
  FacilityResult,
  GasResultRow,
  ResultBoxKey,
  ResultBoxTotal,
  ResultLine,
  ResultState,
  Scope1Category,
} from "../types/verificationResults";
import { formatQuantity } from "../utils/calculationChains";
import type { InventoryTotal } from "../utils/outputStatement";
import { differs, formatGasTonnes, formatInputQuantity, formatPercent, formatTonnes } from "../utils/verificationTable";

/**
 * The engagement's live recalculation (GET /engagements/{id}/recalculation) as the demo's
 * Verification results: the same boxes, rows and calculation panel, filled only with what
 * the backend computed from reviewed evidence.
 *
 * What the backend has, and where it goes:
 *  - Recalculated values per category and source (roll-up nodes): the rows; per fuel or
 *    refrigerant (Scope 1, summed across facilities) and per facility (Scope 2): the rows
 *    of the calculation panel.
 *  - The client's reported values only per data point of the GHG Required Data workbook
 *    (scope totals, category rows 43-51), entered on Verification or accepted from a summary document: a line's own
 *    `reported`, and each box's reported total. Nothing is reported per fuel or facility, so
 *    those cells stay empty rather than invented, and the card says why.
 *  - Each panel row's card: the backend's own steps (Recomputed side), its amounts linked to
 *    the reviewed records they are summed from, its factors and GWPs to their citations, and
 *    a cause built only from data quality checks and the recalculation's flags, labelled
 *    "Checked by system".
 *  - What the numbers cannot say (a partial total, no reviewed evidence, not in scope, not
 *    calculated yet) becomes a state with its reason, from the roll-up's per-source status.
 *  - The per-gas data points (rows 23-37) as their own rows, in tonnes of each gas.
 * Results computed before the roll-up fall back to the comparisons and category totals.
 */

export interface LiveResults {
  lines: ResultLine[];
  boxTotals: Partial<Record<ResultBoxKey, ResultBoxTotal>>;
  gasRows: GasResultRow[];
  /** Output's inventory totals (Scope 1 + Scope 2), per Scope 2 basis. */
  inventory: { location: InventoryTotal; market: InventoryTotal };
}

/* ------------------------------ the result, normalised ------------------------------ */

interface Output {
  reported: number | null;
  recalculated: number | null;
  difference: number | null;
  /** A percentage, as the backend gives it (8.9 for +8.9%). */
  differencePct: number | null;
  status: OutputStatus;
  unit: string | null;
  unitHint: string | null;
  /** Not in scope for this engagement: no figures. */
  locked: boolean;
  /** The category names a partial figure leaves out because they are not in scope. */
  excludesLocked: string[];
  reason: string | null;
}

interface NodeValue {
  co2e: number | null;
  status: NodeStatus;
  missing: RollupMissing[];
  countedAsZero: RollupMissing[];
  /** Why the server holds this node's figure, when it does. */
  reason?: string;
  locked: boolean;
  excludesLocked: string[];
}

function outputOf(result: Recalculation, key: string): Output | null {
  const final = result.rollup?.final_outputs.find((o) => o.key === key);
  if (final) {
    return {
      reported: final.reported,
      recalculated: final.recalculated,
      difference: final.difference,
      differencePct: final.difference_pct,
      status: final.status,
      unit: final.unit,
      unitHint: final.unit_hint ?? null,
      locked: final.locked === true || final.status === "locked" || final.completeness === "locked",
      excludesLocked: lockedCategoryNames(final.excludes_locked),
      reason: final.reason,
    };
  }
  const c = result.comparisons.find((item) => item.key === key);
  if (!c) return null;
  // Older results: "inputs incomplete" is engagement-wide, so a comparison it touches is not concluded.
  const concluded = c.status === "within_tolerance" || c.status === "exceeds_tolerance";
  return {
    reported: c.reported,
    recalculated: c.recalculated,
    difference: c.difference,
    differencePct: c.difference_pct,
    status: c.inputs_incomplete && concluded ? "incomplete" : c.status,
    unit: c.unit,
    unitHint: null,
    locked: false,
    excludesLocked: [],
    reason: null,
  };
}

function categoryOf(result: Recalculation, key: CategoryKey): RecalcCategory | null {
  return (result.categories as Partial<Record<CategoryKey, RecalcCategory | null>>)[key] ?? null;
}

/** The sum, or null when any part is not available: never a partial total. */
function sumOrNull(values: (number | null)[]): number | null {
  return values.reduce<number | null>((sum, v) => (sum === null || v === null ? null : sum + v), 0);
}

/** A market-based figure with no residual mix factor. */
const NO_FACTOR_STATE: ResultState = { tone: "open", label: "Not available", detail: NO_MARKET_FACTOR };

const METHODOLOGY_NOT_ACCEPTED = "methodology_not_accepted";

function noFactor(node: NodeValue): boolean {
  return node.co2e === null && node.missing.some((m) => m.reason === FACTOR_NOT_AVAILABLE);
}

function nodeOf(result: Recalculation, key: string, fallback: CategoryKey[]): NodeValue {
  const node = result.rollup?.nodes[key];
  if (node) {
    const locked = node.locked === true || node.status === "locked";
    return {
      co2e: locked ? null : node.co2e_t,
      status: node.status,
      missing: node.missing ?? [],
      reason: node.reason,
      countedAsZero: node.counted_as_zero ?? [],
      locked,
      excludesLocked: lockedCategoryNames(node.excludes_locked),
    };
  }
  const parts = fallback.map((k) => categoryOf(result, k)).filter((c): c is RecalcCategory => c !== null);
  const co2e = outputOf(result, key)?.recalculated ?? (parts.length ? sumOrNull(parts.map((c) => c.total_co2e)) : null);
  return { co2e, status: co2e === null ? "not_available" : "complete", missing: [], countedAsZero: [], locked: false, excludesLocked: [] };
}

/* ------------------------------------- words -------------------------------------- */

const SOURCE_WORDS: Record<RollupSourceKey, string> = {
  stationary_combustion: "stationary combustion",
  mobile_combustion: "mobile combustion",
  process_sources: "process sources",
  fugitive_refrigerants: "refrigerants and fire suppression",
  fugitive_purchased_gases: "purchased industrial gases",
  agricultural_sources: "agricultural sources",
  purchased_electricity: "purchased electricity",
  purchased_steam: "purchased steam",
  purchased_heating: "purchased heating",
  purchased_cooling: "purchased cooling",
};

/** Names that take "are" on their own. */
const PLURAL_SOURCES = new Set<RollupSourceKey>(["process_sources", "fugitive_refrigerants", "fugitive_purchased_gases", "agricultural_sources"]);

/** The document type each source is read from, for "every record is left out". */
const SOURCE_TYPE: Partial<Record<RollupSourceKey, string>> = {
  stationary_combustion: "CT-S1-FUELQTY",
  mobile_combustion: "CT-S1-MOBFUEL",
  fugitive_refrigerants: "CT-S1-REFRSVC",
  purchased_electricity: "CT-S2-ELEC",
  purchased_steam: "CT-S2-THERMAL",
  purchased_heating: "CT-S2-THERMAL",
};

const ZERO_REASON: Partial<Record<MissingReason, string>> = {
  not_built: "not calculated yet",
  no_evidence: "no reviewed evidence",
  awaiting_inputs: "awaiting review",
};

const GAP_WORDS: Partial<Record<MissingReason, string>> = {
  vehicle_groups_missing: "CH₄ and N₂O are not calculated",
  gas_split_unknown: "a refrigerant's gases are not known, so its split into the seven gases is open",
};

/** PRO-97: what is missing is named only where every vehicle open item is a record without its data; a total that was
 * changed, or a line from before the update, has no CH₄ or N₂O although its records have the data. */
function vehicleDataWords(asks: Recalculation["needs_input"]): string {
  const open = asks.filter((a) => a.kind === "vehicle_data");
  const lacking = open.length > 0 && open.every((a) => !/:(changed_total|earlier_lines)$/.test(a.key ?? ""));
  return `CH₄ and N₂O are not calculated for some records${lacking ? " without their vehicle data (vehicle type, model year, distance)" : ""}`;
}

function listed(items: string[], max = 3): string {
  const unique = Array.from(new Set(items));
  return unique.length <= max ? unique.join(", ") : `${unique.slice(0, max).join(", ")} and ${unique.length - max} more`;
}

function sentence(text: string): string {
  return text ? text[0].toUpperCase() + text.slice(1) : text;
}

const NOT_IN_SCOPE: ResultState = {
  tone: "na",
  label: "Not in scope",
  detail: "Engagement setup leaves this data point out of the engagement, so it is shown but not compared.",
};

/** What holds a source open: records awaiting review, open inputs, gaps. */
function openItems(result: Recalculation, sources: RollupSourceKey[]): string[] {
  const own = (category?: RollupSourceKey) => category !== undefined && sources.includes(category);
  const awaiting = result.awaiting_review.filter((a) => own(a.category));
  const asks = result.needs_input.filter((n) => own(n.category));
  const gaps = sources.flatMap((s) => result.rollup?.categories[s]?.gaps ?? []).filter((g) => g.affects_total);
  return [
    awaiting.length ? `${awaiting.length} ${awaiting.length === 1 ? "record" : "records"} awaiting review (${listed(awaiting.map((a) => a.record))})` : "",
    ...asks.map((a) => (a.message ?? "").replace(/\.$/, "")),
    ...gaps.map((g) => (g.gap === "vehicle_data_missing" ? vehicleDataWords(asks) : GAP_WORDS[g.gap] ?? g.gap.replace(/_/g, " "))),
  ].filter(Boolean);
}

/** The end of a row's message: its scope's total counts it as 0, said only where that total has a figure (PRO-130). */
function countedAsZeroWords(result: Recalculation, box: ResultBoxKey): string {
  return result.rollup?.nodes[`${box}_total`]?.co2e_t === null ? "" : ", so the totals count it as 0";
}

function noEvidenceDetail(result: Recalculation, sources: RollupSourceKey[], box: ResultBoxKey): string {
  const types = new Set(sources.map((s) => SOURCE_TYPE[s]).filter(Boolean));
  const leftOut = (result.excluded ?? []).filter((e) => types.has(e.canonical_type_id));
  return leftOut.length
    ? `Every reviewed record for this is left out (${describeLeftOut(leftOut)})${countedAsZeroWords(result, box)}.`
    : `No reviewed evidence feeds this yet${countedAsZeroWords(result, box)}.`;
}

const AWAITING_METHODOLOGY_DETAIL = "Awaiting Accept on Methodology review: accept the GWP set and the emission factor source there to calculate CO₂e.";

/** A figure the gate still holds with nothing left to accept waits for an input (the source to choose among several). */
function heldLabel(result: Recalculation, detail: string): string {
  // A row that is accepted and could not be read asks for no accept: its sentence says why.
  const nothingToAccept = result.methodology_gate?.awaiting.length === 0 || !detail.includes("Awaiting Accept");
  return nothingToAccept ? "Awaiting review" : "Awaiting Methodology accept";
}

/**
 * The gate's message when these sources have evidence worked whose CO₂e waits for Accept on Methodology review
 * (the rollup says so with `awaiting_methodology`); null otherwise. Said once, by the category or scope it covers.
 */
function awaitingMethodology(result: Recalculation, sources: RollupSourceKey[]): ResultState | null {
  const waiting = sources.map((s) => result.rollup?.categories[s]).filter((c): c is RollupCategory => c?.status === "awaiting_methodology");
  if (!waiting.length) return null;
  const detail = Array.from(new Set(waiting.map((c) => c.message).filter(Boolean))).join(" ") || AWAITING_METHODOLOGY_DETAIL;
  // The source is accepted and has no factor: nothing on Methodology review is waiting for an accept.
  const lacking = waiting.every((c) => c.reason === FACTOR_NOT_AVAILABLE);
  return { tone: "open", label: lacking ? "Not available" : heldLabel(result, detail), detail };
}

/** The gate's sentences for these categories only, so a figure never gives another total's reason. */
function gateMessages(result: Recalculation, categories: CategoryKey[], reason: string): string[] {
  const held = categories.map((c) => result.methodology_gate?.categories[c]).filter((c) => c?.reason === reason);
  return Array.from(new Set(held.map((c) => c!.message)));
}

/** A figure empty for a missing factor: why, from its own categories (the gate's, and market-based's own). */
function missingFactorState(result: Recalculation, categories: CategoryKey[]): ResultState {
  const reasons = gateMessages(result, categories, FACTOR_NOT_AVAILABLE);
  const noResidual = categories.some((key) => {
    const category = result.categories[key];
    return category?.total_co2e === null && category.flags.includes("no_residual_mix_factor");
  });
  // an accepted residual mix that can't be read says so in place of the general sentence
  const unread = result.categories.purchased_electricity_market_based?.details.residual_unread as string | undefined;
  if (noResidual) reasons.push(unread ?? NO_MARKET_FACTOR);
  return reasons.length ? { ...NO_FACTOR_STATE, detail: reasons.join(" ") } : NO_FACTOR_STATE;
}

/** Some source of these has evidence: an empty figure beside it is held, never "no evidence". */
function hasEvidence(result: Recalculation, sources: RollupSourceKey[]): boolean {
  return sources.some((s) => ["calculated", "partial", "awaiting_inputs"].includes(result.rollup?.categories[s]?.status ?? ""));
}

/** An empty figure held for Methodology review by another category of its total: the gate says which. */
function heldForMethodology(result: Recalculation, out: Output | null, node: NodeValue, sources: RollupSourceKey[], categories: CategoryKey[]): ResultState | null {
  if (node.co2e !== null || (out?.reason ?? node.reason) !== METHODOLOGY_NOT_ACCEPTED || !hasEvidence(result, sources)) return null;
  const detail = gateMessages(result, categories, METHODOLOGY_NOT_ACCEPTED).join(" ") || AWAITING_METHODOLOGY_DETAIL;
  return { tone: "open", label: heldLabel(result, detail), detail };
}

/** A line's state from its node and sources; none when its numbers say it all. */
function lineState(result: Recalculation, out: Output | null, node: NodeValue, spec: LineSpec): ResultState | undefined {
  const { sources } = spec;
  if (out?.locked || node.locked) return LOCKED_STATE;
  if (out?.status === "not_in_scope") return NOT_IN_SCOPE;
  const awaiting = awaitingMethodology(result, sources);
  if (awaiting) return awaiting;
  const scope = boxCategories(spec.box);
  if (noFactor(node) || (out?.reason ?? node.reason) === FACTOR_NOT_AVAILABLE) {
    const own = spec.categories.some((c) => result.categories[c]?.total_co2e === null || result.methodology_gate?.categories[c]);
    return missingFactorState(result, own ? spec.categories : scope);
  }
  const held = heldForMethodology(result, out, node, sources, scope);
  if (held) return held;
  const words = listed(sources.map((s) => SOURCE_WORDS[s]));
  if (node.status === "not_available") {
    const reasons = new Set([...node.missing, ...node.countedAsZero].map((m) => m.reason));
    if (out?.status === "not_recalculated" || (reasons.size && [...reasons].every((r) => r === "not_built"))) {
      return { tone: "na", label: "Not calculated yet", detail: `Sustentra does not calculate ${words} yet${countedAsZeroWords(result, spec.box)}.` };
    }
    if (reasons.has("awaiting_inputs")) {
      const open = openItems(result, sources);
      const detail = [open.length ? `${sentence(open.join("; "))}.` : "", countedAsZeroWords(result, spec.box) ? "Until then the totals count it as 0." : ""].filter(Boolean).join(" ");
      return { tone: "open", label: "Awaiting review", ...(detail ? { detail } : {}) };
    }
    return { tone: "unverifiable", label: "No reviewed evidence", detail: noEvidenceDetail(result, sources, spec.box) };
  }
  const absent = sources.map((s) => result.rollup?.categories[s]).find((c): c is RollupCategory => c?.status === "confirmed_absent");
  if (absent && node.co2e === 0) {
    return { tone: "resolved", label: "None at the client", detail: absent.absent_reason ?? "Confirmed absent by the reviewer." };
  }
  if (node.status === "partial") {
    const open = openItems(result, sources);
    // Partial only because a category is not in scope: the figure stands, with its note.
    if (!open.length && !node.missing.length && node.excludesLocked.length) return undefined;
    return {
      tone: "open",
      label: open.length ? `Partial · ${open.length} open` : "Partial",
      detail: `A lower bound until this closes: ${open.length ? open.join("; ") : "an input is still open"}.`,
    };
  }
  return undefined;
}

/* ------------------------------------ the lines ------------------------------------ */

/** A stable id for examination keys: letters, digits and dashes (the backend allows : . _ - too). */
function slug(text: string): string {
  return (
    text
      .normalize("NFKD")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 60) || "item"
  );
}

function uniqueIds(names: string[]): string[] {
  const seen = new Map<string, number>();
  return names.map((name) => {
    const base = slug(name);
    const n = (seen.get(base) ?? 0) + 1;
    seen.set(base, n);
    return n === 1 ? base : `${base}-${n}`;
  });
}

/** What calculation lines on their own GWP set, or with a GWP typed on them, add to this category line's CO₂e. */
function ownGwps(category: RecalcCategory, line: RecalcLine) {
  const at = category.lines.indexOf(line);
  return (category.details.line_gwp ?? []).filter((e) => e.category_line === at);
}

/** A line's CO₂e as the totals count it: the roll-up's split into the 7 gases, else mass × GWP. */
function lineCo2e(category: RecalcCategory, line: RecalcLine, rollup: RollupCategory | undefined): number | null {
  const split = rollup?.gas_split?.[line.key];
  if (split) return Object.values(split.groups).reduce((sum, g) => sum + (g?.co2e_t ?? 0), split.unsplit_co2e_t ?? 0);
  const worked = sumOrNull(
    Object.entries(line.mass_t)
      .filter(([gas, mass]) => !(mass === null && notWorked(line, gas)))
      .map(([gas, mass]) => (mass === null ? null : mass * (category.gwp[gas]?.value ?? 0)))
  );
  return worked === null ? null : ownGwps(category, line).reduce((sum, e) => sum + e.co2e_t, worked);
}

/** A vehicle line's CH₄ or N₂O that no record gave: empty, and the line's CO₂e is what was worked. A gas with a
 * working but no figure (a missing factor) still leaves no total. */
function notWorked(line: RecalcLine, gas: string): boolean {
  const vehicle = line.flags.some((flag) => flag === "ch4_n2o_need_vehicle_data" || flag === "ch4_n2o_need_vehicle_groups");
  return vehicle && (gas === "CH4" || gas === "N2O") && !line.steps.some((step) => step.label.startsWith(`${gas} (`));
}

/**
 * The calculation panel's rows: Scope 1 one per fuel or refrigerant, summed across facilities
 * (the backend's grain); Scope 2 one per facility, as Setup names it. Each carries the
 * backend's own steps (the Recomputed side) and what the system found about it.
 */
function breakdown(result: Recalculation, key: CategoryKey, source: RollupSourceKey, byFuel: boolean): FacilityResult[] {
  const category = categoryOf(result, key);
  if (!category) return [];
  const ids = uniqueIds(category.lines.map((l) => l.key));
  return category.lines.map((line, i) => {
    const co2e = lineCo2e(category, line, result.rollup?.categories[source]);
    const input = category.details.inputs?.find((item) => item.fuel === line.key);
    const why = causeOf(result, source, line, input, byFuel ? null : line.key);
    return {
      facilityId: ids[i],
      facility: byFuel ? "All facilities" : line.key,
      ...(byFuel ? { activity: line.key } : {}),
      reported: null,
      recomputed: co2e,
      steps: stepsOf(category, line, input, co2e, result.calculation_lines ?? []),
      cause: why.cause,
      causeBy: "system" as const,
      causeTone: why.tone,
      note: REPORTED_SIDE_NOTE,
    };
  });
}

/**
 * The calculation lines behind a row while its CO₂e waits for Methodology review: the category has no worked figures,
 * but every line is still there with its Step 1 activity and no CO₂e, so a reviewer can open it.
 */
/** A line's Step 1 total in words; the backend serves no total when the records' units do not add (mixed units, steam by weight). */
function step1Note(line: CalculationLine): string {
  const total = line.step1?.total;
  if (!total || total.quantity === null || total.quantity === undefined || !total.unit) return "Step 1: units differ";
  return `Step 1: ${amount(total.quantity, total.unit)}`;
}

export function awaitingFacilities(lines: CalculationLine[], spec: { id: string; box: ResultBoxKey }, detail: string): FacilityResult[] {
  const word = spec.id.slice(4); // "s2l-electricity" -> "electricity"
  const towards =
    spec.id === "s1-stationary" ? "stationary" : spec.id === "s1-mobile" ? "mobile" : spec.id === "s1-fugitive" ? "fugitive" : word === "steam" ? "steam" : "purchased_energy";
  const seen = new Set<string>();
  const own = lines.filter((l) => {
    if (!l.key || seen.has(l.key)) return false; // never a null or repeated React key
    const wanted =
      !isLockedLine(l) &&
      l.category !== "biogenic" &&
      l.counts_toward === towards &&
      // a line outside the boundary or with no share yet counts nowhere, as in the open-gate rows
      !l.excluded_from_boundary &&
      !l.share_unmapped &&
      (spec.box === "scope1" || towards === "steam" || String(l.level2_key ?? "").trim().toLowerCase() === word);
    if (wanted) seen.add(l.key);
    return wanted;
  });
  return own.map((line) => ({
    facilityId: line.key,
    facility: line.label,
    ...(spec.box === "scope1" ? { activity: line.level2 } : {}),
    reported: null,
    recomputed: null,
    steps: [],
    cause: detail,
    causeBy: "system" as const,
    causeTone: "note" as const,
    note: step1Note(line),
  }));
}

/* ---------------------------- the calculation, step by step ---------------------------- */

/** The empty Reported column, said once under the steps. */
export const REPORTED_SIDE_NOTE =
  "Reported: only the client's total is entered, so its own calculation is not shown step by step.";

type CategoryInput = NonNullable<RecalcCategory["details"]["inputs"]>[number];

const SUBSCRIPT: [RegExp, string][] = [
  [/\bCO2e\b/g, "CO₂e"],
  [/\bCO2\b/g, "CO₂"],
  [/\bCH4\b/g, "CH₄"],
  [/\bN2O\b/g, "N₂O"],
  [/\bSF6\b/g, "SF₆"],
  [/\bNF3\b/g, "NF₃"],
];

function chemistry(text: string): string {
  return SUBSCRIPT.reduce((out, [pattern, to]) => out.replace(pattern, to), text);
}

function unitText(unit: string): string {
  return unit === "t CO2e" ? "tCO₂e" : chemistry(unit);
}

/** A factor as its source prints it: up to four decimals; a very small one keeps three significant digits. */
function factorNumber(value: number): string {
  return value !== 0 && Math.abs(value) < 0.01
    ? value.toLocaleString("en-US", { maximumSignificantDigits: 3 })
    : value.toLocaleString("en-US", { maximumFractionDigits: 4 });
}

/** A negative value (a refrigerant balance) takes the true minus sign, as the demo's figures do. */
function minus(text: string): string {
  return text.replace(/^-/, "−");
}

/**
 * A step's result, rounded as the demo card rounds it (utils/calculationChains,
 * utils/verificationTable): tCO₂e in whole tonnes; tonnes of a gas to one decimal, two
 * significant figures below 0.1 t; any other quantity whole from 100 up and to one decimal
 * below, two significant figures for a fraction below 0.1 (0.04 lb never reads "0.0 lb");
 * a fraction as a percentage to one decimal.
 */
function amount(value: number, unit: string): string {
  if (unit === "fraction") return formatPercent(value);
  if (unit === "t CO2e") return `${formatTonnes(value)} tCO₂e`;
  if (unit === "t") return `${formatGasTonnes(value)} t`;
  const small = value !== 0 && Math.abs(value) < 0.1 && !Number.isInteger(value);
  const text = small ? value.toLocaleString("en-US", { maximumSignificantDigits: 2 }) : formatQuantity(value);
  return `${minus(text)} ${unitText(unit)}`.trim();
}

/**
 * A quantity a step multiplies, precise enough that the "how" line re-multiplies by hand to
 * the result shown (formatInputQuantity: "1,234.56 MWh", "0.02427 t"); a fraction as a
 * percentage the same way ("30%"). Results keep the demo's rounding (`amount`).
 */
function inputAmount(value: number, unit: string): string {
  if (unit === "fraction") return `${formatInputQuantity(value * 100)}%`;
  return `${formatInputQuantity(value)} ${unitText(unit)}`.trim();
}

const GAS_ORDER = ["CO2", "CH4", "N2O"];

/** Which material-balance records feed each refrigerant term. */
const TERM_SERVICE: Record<string, string> = { P_S: "service", P_N: "installation", C_N: "installation",
  C_D: "disposal", R_D: "disposal" };

/** The reviewed records behind an evidence input, for the Source pane. */
function evidenceOf(input: CategoryInput | undefined, line: RecalcLine, term?: string): EvidenceSource | undefined {
  if (!input?.documents.length) return undefined;
  const termKey = term?.slice(0, 3);
  const serviceType = termKey ? TERM_SERVICE[termKey] : undefined;
  // The recalculation lists a refrigerant record's charged (P_N, P_S) or recovered (R_D)
  // amount; a full charge (C_N, C_D) is the record's equipment capacity, which it does not
  // list. Those records are shown without amounts rather than with ones that contradict the term.
  const fullCharge = termKey !== undefined && FULL_CHARGE_TERMS.has(termKey);
  const records = input.documents
    .filter((doc) => !serviceType || !doc.service_type || doc.service_type === serviceType)
    .map((doc) => ({
      documentId: doc.document_id,
      record: doc.record,
      quantity: fullCharge ? null : doc.quantity,
      unit: doc.unit,
      ...(doc.service_type ? { serviceType: doc.service_type } : {}),
    }));
  if (!records.length) return undefined;
  const region = input.grid_region ? ` · eGRID ${input.grid_region}` : "";
  // A refrigerant term counts only its own records; a fuel or facility counts them all.
  const total = fullCharge
    ? null
    : serviceType
      ? records.reduce((sum, r) => sum + (r.unit === input.unit ? (r.quantity ?? 0) : 0), 0)
      : input.quantity;
  return {
    kind: "evidence",
    title: `${line.key} · reviewed evidence${region}`,
    unit: input.unit,
    total,
    ...(fullCharge ? { note: "The full charge is each record's equipment capacity: open a record to see it." } : {}),
    records,
  };
}

/** Material-balance terms that are a full charge (equipment capacity), not a listed amount. */
const FULL_CHARGE_TERMS = new Set(["C_N", "C_D"]);

/** An input a reviewed record gave (an amount), not a factor or a figure worked out in a step. */
const EVIDENCE_INPUT = /^(fuel|fuel energy|electricity|thermal energy|[PCR]_[A-Z])/;
const EVIDENCE_SOURCE = /reviewed (record|bill)/i;

function inputCell(name: string, input: RecalcInput, line: RecalcLine, evidence: CategoryInput | undefined): CalcCell {
  const text = inputAmount(input.value, input.unit);
  if ((input.source && EVIDENCE_SOURCE.test(input.source)) || (!input.source && EVIDENCE_INPUT.test(name))) {
    const records = evidenceOf(evidence, line, name);
    return records ? { text, source: records } : { text };
  }
  if (input.source) {
    // A factor, printed as its source prints it; cited, not drawn (no endpoint returns the
    // reference table's rows yet).
    const printed = `${factorNumber(input.value)} ${unitText(input.unit)}`.trim();
    const [title] = input.source.split(", ");
    return { text: printed, source: { kind: "basis", title, text: `${chemistry(name)} = ${printed}, cited from ${input.source}.` } };
  }
  return { text };
}

/** "Fuel x EF1" with its two inputs reads "10,000 gallon × 10.21 kg CO₂ per gallon"; anything else lists them. */
function howCells(step: RecalcStep, line: RecalcLine, evidence: CategoryInput | undefined): CalcCell[] {
  const entries = Object.entries(step.inputs);
  const operands = step.formula.split(" x ");
  const simple = operands.every((op) => /^[A-Za-z][\w ]*( \([A-Za-z]+\))?$|^\d+\/\d+$/.test(op.trim()));
  const cells = entries.map(([name, input]) => inputCell(name, input, line, evidence));
  if (simple && operands.length > 1 && operands.length === entries.length) {
    return cells.flatMap((cell, i) => (i ? [{ text: " × " }, cell] : [cell]));
  }
  return [
    { text: `${chemistry(step.formula)}: ` },
    ...entries.flatMap(([name], i) => [{ text: `${i ? "; " : ""}${chemistry(name)} ` }, cells[i]]),
  ];
}

/** The line's steps as the card's rows; the CO₂e total last, with each GWP underlined to its source. */
function stepsOf(category: RecalcCategory, line: RecalcLine, evidence: CategoryInput | undefined, co2e: number | null, lines: CalculationLine[]): CalcStep[] {
  const steps: CalcStep[] = line.steps.map((step) => ({
    step: chemistry(step.label),
    how: howCells(step, line, evidence),
    reported: null,
    recomputed: { text: step.result === null ? "Not available" : amount(step.result, step.result_unit) },
  }));
  const last = line.steps[line.steps.length - 1];
  if (co2e === null) return steps; // no total when a gas has no factor
  if (last && last.result_unit === "t CO2e" && last.result !== null && Math.abs(last.result - co2e) < 1e-6) {
    steps[steps.length - 1] = { ...steps[steps.length - 1], total: true };
    return steps;
  }
  const order = (gas: string) => (GAS_ORDER.indexOf(gas) + 1 || GAS_ORDER.length + 1);
  const gases = Object.entries(line.mass_t).sort(([a], [b]) => order(a) - order(b));
  const how: CalcCell[] = gases.flatMap(([gas, mass], i) => {
    if (mass === null) return []; // unreachable with a total: a missing gas leaves no total
    const gwp = category.gwp[gas];
    const term: CalcCell[] = [{ text: `${i ? " + " : ""}${chemistry(gas)} ${inputAmount(mass, "t")} × ` }];
    term.push(
      gwp
        ? {
            text: `GWP ${formatQuantity(gwp.value)}`,
            source: { kind: "basis", title: `GWP of ${chemistry(gas)} (${category.gwp_set})`, text: `${factorNumber(gwp.value)}, from ${gwp.source}.` },
          }
        : { text: "GWP not given" }
    );
    return term;
  });
  // By line and set, or typed GWP: the set and the line, or the calculator's own words for a typed one.
  const own = new Map<string, number>();
  for (const e of ownGwps(category, line)) {
    const of = lines.find((l) => l.key === e.line_key);
    const why = e.gwp_set ? [`IPCC ${e.gwp_set}`, ...(of ? [lineName(of)] : [])].join(" · ") : `GWP ${formatQuantity(e.gwp)} entered on the line`;
    own.set(why, (own.get(why) ?? 0) + e.co2e_t);
  }
  for (const [why, co2] of own) if (co2) how.push({ text: ` ${co2 < 0 ? "−" : "+"} ${inputAmount(Math.abs(co2), "t CO2e")} (${why})` });
  steps.push({ step: "Total CO₂e", how, reported: null, recomputed: { text: amount(co2e, "t CO2e") }, total: true });
  return steps;
}

/** What the system found about one row: data quality signals on its records, then the recalculation's flags. */
export function causeOf(
  result: Recalculation,
  source: RollupSourceKey,
  line: RecalcLine,
  input: CategoryInput | undefined,
  facility: string | null
): { cause: string; tone: "note" | "review" } {
  const documents = new Set(input?.documents.map((d) => d.document_id) ?? []);
  const checks = (result.quality_checks ?? []).filter(
    (q) => q.category === source && q.severity !== "info" && (q.documents.some((d) => documents.has(d)) || q.facility === facility)
  );
  const flags = line.flags.map((flag) => FLAG_NOTE[flag]).filter(Boolean);
  const review = checks.length > 0 || line.flags.some((f) => REVIEW_FLAGS.has(f));
  const records = new Set(input?.documents.map((d) => d.record) ?? []).size;
  // A finding is named by its short label, with a count when several share one; its sentence is in Data quality checks.
  const labels = new Map<string, number>();
  for (const q of checks) {
    const label = q.title ? (q.summary ? `${q.title}: ${q.summary}` : q.title) : q.message;
    labels.set(label, (labels.get(label) ?? 0) + 1);
  }
  const named = Array.from(labels, ([label, n]) => (n > 1 ? `${label} (${n})` : label)).join(" · ");
  const parts = [...(named ? [named] : []), ...flags];
  return {
    cause: parts.length
      ? parts.join(" ")
      : `Recalculated from ${records} reviewed ${records === 1 ? "record" : "records"}; no data quality signal.`,
    tone: review ? "review" : "note",
  };
}

/** Flags that ask the reviewer to act, not just say how a value was handled. */
const REVIEW_FLAGS = new Set(["ch4_n2o_need_vehicle_groups", "ch4_n2o_need_vehicle_data", "negative_refrigerant_emissions", "certificates_exceed_consumption",
  "service_period_reversed", "no_service_period"]);

interface LineSpec {
  id: string;
  box: ResultBoxKey;
  category?: Scope1Category;
  activity: string;
  /** The final output with the client's reported value; none for market-based rows. */
  output: string | null;
  node: string;
  sources: RollupSourceKey[];
  /** Recalculation categories behind the line, for the panel's rows and older results. */
  categories: CategoryKey[];
}

function scope1(id: string, category: Scope1Category, output: string, sources: RollupSourceKey[], categories: CategoryKey[]): LineSpec {
  return { id, box: "scope1", category, activity: "", output, node: output, sources, categories };
}

const SPECS: LineSpec[] = [
  scope1("s1-stationary", "Stationary combustion", "stationary_combustion_total", ["stationary_combustion"], ["stationary_combustion"]),
  scope1("s1-mobile", "Mobile combustion", "mobile_combustion_total", ["mobile_combustion"], ["mobile_combustion"]),
  scope1("s1-fugitive", "Fugitive emissions", "fugitive_total", ["fugitive_refrigerants", "fugitive_purchased_gases"], ["fugitive_refrigerants"]),
  scope1("s1-process", "Process emissions", "process_total", ["process_sources"], []),
  scope1("s1-agricultural", "Agricultural emissions", "agricultural_total", ["agricultural_sources"], []),
  ...(
    [
      ["Electricity", "electricity", "purchased_electricity"],
      ["Steam", "steam", "purchased_steam"],
      ["Heating", "heating", "purchased_heating"],
      ["Cooling", "cooling", "purchased_cooling"],
    ] as const
  ).flatMap(([activity, word, source]): LineSpec[] => {
    const built = source !== "purchased_cooling";
    return [
      {
        id: `s2l-${word}`, box: "scope2_location", activity, output: `${source}_total`, node: `${source}_total`,
        sources: [source], categories: built ? [`${source}_location_based` as CategoryKey] : [],
      },
      {
        id: `s2m-${word}`, box: "scope2_market", activity, output: null, node: `${source}_market_total`,
        sources: [source], categories: built ? [`${source}_market_based` as CategoryKey] : [],
      },
    ];
  }),
];

const NO_FUEL: Partial<Record<Scope1Category, string>> = {
  "Stationary combustion": "All fuels",
  "Mobile combustion": "All fuels",
  "Fugitive emissions": "All refrigerants",
};

function lineOf(result: Recalculation, spec: LineSpec): ResultLine {
  const out = spec.output ? outputOf(result, spec.output) : null;
  const node = nodeOf(result, spec.node, spec.categories);
  const state = lineState(result, out, node, spec);
  const [key] = spec.categories;
  const locked = Boolean(out?.locked || node.locked);
  const waiting = locked ? null : awaitingMethodology(result, spec.sources);
  const facilities = waiting
    ? awaitingFacilities(result.calculation_lines ?? [], spec, waiting.detail ?? "")
    : key && !locked
      ? breakdown(result, key, spec.sources[0], spec.box === "scope1")
      : [];
  const reported = out ? out.reported : null;
  const activity =
    spec.box === "scope1"
      ? Array.from(new Set(facilities.map((f) => f.activity))).join(", ") || (NO_FUEL[spec.category as Scope1Category] ?? sentence(SOURCE_WORDS[spec.sources[0]]))
      : spec.activity;
  // Nothing reported and nothing recalculated: a greyed row with its state, nothing to open.
  const empty = locked || (reported === null && node.co2e === null && facilities.length === 0);
  const excludes = out?.excludesLocked.length ? out.excludesLocked : node.excludesLocked;
  return {
    id: spec.id,
    box: spec.box,
    ...(spec.category ? { category: spec.category } : {}),
    activity,
    facilities: empty ? null : facilities,
    reported,
    ...(spec.output ? {} : { reportedNote: "Total only" }),
    recomputed: locked ? null : node.co2e,
    ...(state ? { state } : {}),
    ...(locked ? { locked: true } : {}),
    ...(!locked && excludes.length ? { excludesLocked: excludes } : {}),
    // Still partial, out of scope, or a category not in this engagement: shown, not compared. One rule for Results
    // and Output; the backend never calls a partial value within tolerance, and never judges an out-of-scope one.
    ...(locked || out?.status === "incomplete" || out?.status === "not_in_scope" ? { inconclusive: true } : {}),
    // The backend applies no boundary share: no consolidation is shown, not an assumed 100%.
    noBoundaryShare: true,
    ...(locked ? { calculatedLines: 0, differingLines: 0 } : lineCounts(result, spec.id, facilities, out?.status !== "incomplete" && out?.status !== "not_in_scope" && reported !== null && node.co2e !== null ? node.co2e - reported : null)),
  };
}

/** The calculation lines with a figure behind a row, and how many of them differ. A row holds its own calculation lines
 *  (a stationary row one per facility and fuel); where the server lists none for it (market-based, an older answer), its
 *  figures by fuel or facility stand for them, or the row's own difference where none of those has a reported figure. */
function lineCounts(result: Recalculation, row: string, facilities: FacilityResult[], difference: number | null) {
  const own = (result.calculation_lines ?? []).filter((l) => !isLockedLine(l) && l.category !== "biogenic" && rowOfLine(l) === row);
  // A site excluded from the boundary or at 0% is not a recomputed line, whichever Scope 2 basis lists it.
  const counted = row.startsWith("s2") ? facilities.filter((f) => !countsNothing(result, row.slice(4), f.facility)) : facilities;
  if (own.length) {
    const figured = own.filter((l) => !l.excluded_from_boundary && (l.results?.total_co2e_t ?? null) !== null);
    // A company figure entered for the category only leaves its lines nothing to compare: the category still differs.
    const compared = figured.filter((l) => (l.difference_t ?? null) !== null);
    const differingLines = compared.length ? compared.filter((l) => differs(l.difference_t)).length : differs(difference) ? 1 : 0;
    // One purchased-energy line can hold several sites' bills (the company's, or a named group's). The market-based box
    // has no lines of its own and counts the sites; the location-based box then counts the same sites.
    const sites = row.startsWith("s2l-") && figured.some((l) => !l.facility_id) ? counted.filter((f) => f.recomputed !== null).length : 0;
    // Counting sites, "N differ" (a count of calculation lines) is left out: the row shows its own difference.
    if (sites > figured.length) return { calculatedLines: sites, differingLines: 0, countsSites: true };
    return { calculatedLines: figured.length, differingLines };
  }
  const figured = counted.filter((f) => f.recomputed !== null);
  const compared = figured.filter((f) => f.reported !== null);
  // A row that is not compared (waiting, partial) has no difference, so nothing of it differs.
  const differing = difference === null ? 0
    : compared.length ? compared.filter((f) => differs(f.recomputed! - f.reported!)).length
    : figured.length && differs(difference) ? 1 : 0;
  return { calculatedLines: figured.length, differingLines: differing };
}

/** A site whose Scope 2 figure was taken to nothing by its share (backend share_totals: excluded, 0% or no share). */
function countsNothing(result: Recalculation, energy: string, site: string): boolean {
  const line = categoryOf(result, `purchased_${energy}_location_based` as CategoryKey)?.lines.find((l) => l.key === site);
  return Boolean(line?.flags.includes("consolidated_share_applied") && Object.values(line.mass_t).every((mass) => mass === 0));
}

/** The Results row whose total counts a calculation line. An electricity bill on a Heating or Cooling line counts in
 *  purchased electricity; steam is the only other energy with calculation lines. */
export function rowOfLine(line: Pick<CalculationLine, "counts_toward">): string {
  if (line.counts_toward === "steam") return "s2l-steam";
  if (line.counts_toward !== "purchased_energy") return `s1-${line.counts_toward}`;
  return "s2l-electricity";
}

/* ------------------------------------ the boxes ------------------------------------ */

const BOX_SPECS: { box: ResultBoxKey; output: string; categories: CategoryKey[]; sources: RollupSourceKey[] }[] = [
  {
    box: "scope1", output: "scope1_total", categories: ["stationary_combustion", "mobile_combustion", "fugitive_refrigerants"],
    sources: ["stationary_combustion", "mobile_combustion", "process_sources", "fugitive_refrigerants", "fugitive_purchased_gases", "agricultural_sources"],
  },
  {
    box: "scope2_location", output: "scope2_location_total",
    categories: ["purchased_electricity_location_based", "purchased_steam_location_based", "purchased_heating_location_based"],
    sources: ["purchased_electricity", "purchased_steam", "purchased_heating", "purchased_cooling"],
  },
  {
    box: "scope2_market", output: "scope2_market_total",
    categories: ["purchased_electricity_market_based", "purchased_steam_market_based", "purchased_heating_market_based"],
    sources: ["purchased_electricity", "purchased_steam", "purchased_heating", "purchased_cooling"],
  },
];

function boxCategories(box: ResultBoxKey): CategoryKey[] {
  return BOX_SPECS.find((s) => s.box === box)?.categories ?? [];
}

/** "Counted as 0 (not calculated yet): process sources, agricultural sources". */
function countedAsZero(items: RollupMissing[]): string[] {
  const byReason = new Map<string, string[]>();
  for (const item of items) {
    if (item.source === "biogenic_combustion") continue;
    const reason = ZERO_REASON[item.reason] ?? item.reason.replace(/_/g, " ");
    byReason.set(reason, [...(byReason.get(reason) ?? []), SOURCE_WORDS[item.source]]);
  }
  return [...byReason].map(([reason, sources]) => `Counted as 0 (${reason}): ${listed(sources, 4)}.`);
}

/** The server sent the counted-as-0 data for this total (flag true or false): its line is the one shown. */
function serverZero(result: Recalculation, key: CountedAsZeroKey): boolean {
  return result.totals_counted_as_zero?.[key] !== undefined;
}

/** R-6: the labels of the categories a total counts as 0, when the server's flag says it does; otherwise none. */
function zeroLabels(result: Recalculation, key: CountedAsZeroKey): string[] | undefined {
  const total = result.totals_counted_as_zero?.[key];
  return total?.includes_counted_as_zero ? total.counted_as_zero.map((c) => c.label) : undefined;
}

function boxTotal(result: Recalculation, spec: (typeof BOX_SPECS)[number]): ResultBoxTotal {
  const out = outputOf(result, spec.output);
  const node = nodeOf(result, spec.output, spec.categories);
  // The server's line says it once; the browser-built line stays only where the server sends nothing (older backend, demo).
  const notes = serverZero(result, spec.box as CountedAsZeroKey) ? [] : countedAsZero(node.countedAsZero);
  const reported = out?.reported ?? null;
  const open = [...new Set(node.missing.map((m) => m.source))].filter((s): s is RollupSourceKey => s !== "biogenic_combustion");
  const locked = Boolean(out?.locked || node.locked);
  const excludes = out?.excludesLocked.length ? out.excludesLocked : node.excludesLocked;
  const waiting = locked ? null : awaitingMethodology(result, spec.sources);
  const partialNote =
    node.status === "partial" && open.length && node.co2e !== null
      ? `Partial: at least ${formatTonnes(node.co2e)} tCO₂e while ${listed(open.map((s) => SOURCE_WORDS[s]))} ${open.length === 1 && !PLURAL_SOURCES.has(open[0]) ? "is" : "are"} open.`
      : undefined;
  let state: ResultState | undefined;
  let held: ResultState | null;
  if (locked) state = LOCKED_STATE;
  else if (out?.status === "not_in_scope") state = NOT_IN_SCOPE;
  else if (waiting) state = waiting;
  else if (noFactor(node) || out?.reason === FACTOR_NOT_AVAILABLE) state = missingFactorState(result, spec.categories);
  else if ((held = heldForMethodology(result, out, node, spec.sources, spec.categories))) state = held;
  else if (node.co2e === null && node.missing.some((m) => m.reason === "awaiting_inputs")) {
    // Nothing calculated yet because an input or a review is open: the state its categories show (PRO-130).
    const items = openItems(result, open);
    state = { tone: "open", label: "Awaiting review", ...(items.length ? { detail: `${sentence(items.join("; "))}.` } : {}) };
  } else if (node.co2e === null || (node.co2e === 0 && spec.sources.every((s) => node.countedAsZero.some((z) => z.source === s)))) {
    state = { tone: "unverifiable", label: "No reviewed evidence", detail: "Nothing in this box is recalculated from reviewed evidence yet." };
  } else if (out?.status === "incomplete") {
    const items = openItems(result, open);
    state = !open.length && excludes.length
      ? {
          tone: "open",
          label: "Incomplete",
          detail: "It leaves out categories not in scope for this engagement, so it is not compared.",
        }
      : {
          tone: "open",
          label: "Incomplete",
          detail:
            `Open work on ${listed(open.map((s) => SOURCE_WORDS[s]))}, so the recalculated total is at least ` +
            `${formatTonnes(node.co2e)} tCO₂e and is not compared yet${items.length ? `: ${items.join("; ")}` : ""}.`,
        };
  } else if (reported === null) {
    state = {
      tone: "unverifiable",
      label: "Reported total not entered",
      detail: "Accept the client's reported total on its summary document in Supporting documents to compare it.",
    };
  } else if (node.status === "partial" && open.length) {
    notes.unshift(partialNote!);
  }
  return {
    reported,
    recomputed: locked ? null : node.co2e,
    // Red only where the backend finds the difference beyond tolerance (a reported 0 included).
    material: out?.status === "exceeds_tolerance",
    ...(state ? { state } : {}),
    ...(!locked && notes.length ? { notes } : {}),
    ...(!locked && zeroLabels(result, spec.box as CountedAsZeroKey) ? { countedAsZero: zeroLabels(result, spec.box as CountedAsZeroKey) } : {}),
    ...(!locked && excludes.length ? { excludesLocked: excludes } : {}),
    ...(locked ? { locked: true } : {}),
    // A source is still open, so the figure is a lower bound: a total over it (Inventory totals) does not show it.
    ...(node.status === "partial" && !(excludes.length && !node.missing.length) ? { partial: true } : {}),
    ...(partialNote && !locked ? { partialNote } : {}),
  };
}

const BIOGENIC_STATE: ResultState = {
  tone: "na",
  label: "Not calculated yet",
  detail:
    "Biogenic CO₂ from biomass fuels is a placeholder until its calculation is agreed. It is reported outside the " +
    "scopes and added to no total.",
};

function biogenic(result: Recalculation): { line: ResultLine; total: ResultBoxTotal } {
  const out = outputOf(result, "biogenic_co2");
  const node = nodeOf(result, "biogenic_co2", []);
  const reported = out?.reported ?? null;
  const locked = Boolean(out?.locked || node.locked);
  const state = locked ? LOCKED_STATE : out?.status === "not_in_scope" ? NOT_IN_SCOPE : node.co2e === null ? BIOGENIC_STATE : undefined;
  return {
    line: {
      id: "bio-direct",
      box: "biogenic",
      activity: "Direct",
      facilities: locked || (reported === null && node.co2e === null) ? null : [],
      reported,
      recomputed: locked ? null : node.co2e,
      ...(state ? { state } : {}),
      ...(locked ? { locked: true } : {}),
      ...(locked || out?.status === "incomplete" || out?.status === "not_in_scope" ? { inconclusive: true } : {}),
      noBoundaryShare: true,
    },
    total: { reported, recomputed: locked ? null : node.co2e, ...(state ? { state } : {}) },
  };
}

/* ------------------------------------- by gas -------------------------------------- */

const GAS_LABEL: Record<string, string> = {
  co2: "CO₂", ch4: "CH₄", n2o: "N₂O", hfcs: "HFCs", pfcs: "PFCs", sf6: "SF₆", nf3: "NF₃",
};
const GAS_KEY = /^(scope1|scope2_market|scope2)_(co2|ch4|n2o|hfcs|pfcs|sf6|nf3)$/;
const GAS_GROUP: Record<string, string> = {
  scope1: "Scope 1",
  scope2: "Scope 2, location-based",
  scope2_market: "Scope 2, market-based",
};

function gasState(result: Recalculation, out: Output, box: ResultBoxKey): ResultState | undefined {
  const { tolerance_pct: tolerance, gwp_set: gwpSet } = result;
  if (out.locked) return LOCKED_STATE;
  if (out.reason === FACTOR_NOT_AVAILABLE) return missingFactorState(result, boxCategories(box));
  // With or without a reported value: the reason the recomputed cell is blank.
  if (out.reason === "gas_split_no_component_gwp")
    return {
      tone: "open",
      label: "No gas split",
      detail:
        `Sustentra's reference data has no ${gwpSet} GWP for a component of this blend, so CO₂e is not split by gas.` +
        (result.rollup?.nodes.scope1_total?.co2e_t === null ? "" : " It still counts in the totals."),
    };
  if (out.reason === "gas_split_unknown")
    return {
      tone: "open",
      label: "No gas split",
      detail: "A refrigerant's gases are not known, so its split into the seven gases is open. It still counts in the totals.",
    };
  switch (out.status) {
    case "within_tolerance":
      return { tone: "resolved", label: `Within ±${tolerance}%` };
    case "exceeds_tolerance":
      return { tone: "blocking", label: `Exceeds ±${tolerance}%` };
    case "incomplete":
      return { tone: "open", label: "Incomplete", detail: "A source is still open, so the recalculated value is a lower bound." };
    case "needs_unit":
      return {
        tone: "open",
        label: "Unit to confirm",
        detail:
          "It is not confirmed whether the client reported tonnes of the gas or tonnes of CO₂e." +
          (out.unitHint ? ` The reported value matches ${out.unitHint === "t" ? "tonnes of the gas" : "tonnes of CO₂e"}.` : ""),
      };
    case "not_in_scope":
      return NOT_IN_SCOPE;
    case "no_evidence":
      return out.reason === "awaiting_inputs" ? { tone: "open", label: "Awaiting review" } : { tone: "unverifiable", label: "No reviewed evidence" };
    case "not_recalculated":
      return { tone: "na", label: "Not calculated yet" };
    default:
      // not_reported: the Reported cell says "Not entered".
      return undefined;
  }
}

function gasRows(result: Recalculation): GasResultRow[] {
  const keys = result.rollup ? result.rollup.final_outputs.map((o) => o.key) : result.comparisons.map((c) => c.key);
  return keys.flatMap((key) => {
    const match = GAS_KEY.exec(key);
    const out = match ? outputOf(result, key) : null;
    if (!match || !out) return [];
    const node = result.rollup?.final_outputs.find((o) => o.key === key)?.node;
    // Partial only because a category is not in scope: no "Partial" word, the note says it.
    const rolled = node !== undefined ? result.rollup?.nodes[node] : undefined;
    const partial = rolled?.status === "partial" && !(rolled.excludes_locked?.length && !rolled.missing?.length);
    // A value with no reported figure to compare still says it is a lower bound while its sources are open.
    const state =
      gasState(result, out, match[1] === "scope1" ? "scope1" : match[1] === "scope2" ? "scope2_location" : "scope2_market") ??
      (partial ? { tone: "open" as const, label: "Partial", detail: "A source is still open, so this recalculated value is a lower bound." } : undefined);
    return [{
      key,
      group: GAS_GROUP[match[1]],
      gas: GAS_LABEL[match[2]],
      unit: out.unit === "t CO2e" ? "tCO₂e" : out.unit,
      reported: out.reported,
      recomputed: out.locked ? null : out.recalculated,
      difference: out.locked ? null : out.difference,
      pctDifference: out.locked || out.differencePct === null ? null : out.differencePct / 100,
      ...(state ? { state } : {}),
      ...(!out.locked && out.excludesLocked.length ? { excludesLocked: out.excludesLocked } : {}),
    }];
  });
}

/* --------------------------------------------------------------------------------- */

/** Scope 1 + Scope 2 on one basis: the roll-up's Step 2 total, against both reported scope totals. */
function inventoryTotal(result: Recalculation, basis: "location" | "market"): InventoryTotal {
  const scope2 = basis === "location" ? "scope2_location_total" : "scope2_market_total";
  const parts = [outputOf(result, "scope1_total"), outputOf(result, scope2)];
  const reported = parts.every((p) => p?.reported !== null && p?.reported !== undefined)
    ? parts.reduce((sum, p) => sum + (p?.reported ?? 0), 0)
    : null;
  const node = result.rollup?.nodes[`inventory_${basis}_total`];
  if (node) {
    const locked = node.locked === true || node.status === "locked";
    const excludes = lockedCategoryNames(node.excludes_locked);
    return {
      reported,
      recomputed: locked ? null : node.co2e_t,
      // Open work makes it a lower bound; a category not in scope only leaves it out (the note says so).
      partial: node.status === "partial" && !(excludes.length && !node.missing?.length),
      ...(!locked && zeroLabels(result, `inventory_${basis}`) ? { countedAsZero: zeroLabels(result, `inventory_${basis}`) } : {}),
      ...(excludes.length ? { excludesLocked: excludes } : {}),
    };
  }
  const values = parts.map((p) => p?.recalculated ?? null);
  return {
    reported,
    recomputed: values.every((v) => v !== null) ? values.reduce((sum: number, v) => sum + (v ?? 0), 0) : null,
    partial: parts.some((p) => p?.status === "incomplete"),
    ...(zeroLabels(result, `inventory_${basis}`) ? { countedAsZero: zeroLabels(result, `inventory_${basis}`) } : {}),
  };
}

export function liveResultsFromRecalculation(result: Recalculation): LiveResults {
  const bio = biogenic(result);
  const boxTotals: Partial<Record<ResultBoxKey, ResultBoxTotal>> = { biogenic: bio.total };
  for (const spec of BOX_SPECS) boxTotals[spec.box] = boxTotal(result, spec);
  return {
    lines: [...SPECS.map((spec) => lineOf(result, spec)), bio.line],
    boxTotals,
    gasRows: gasRows(result),
    inventory: { location: inventoryTotal(result, "location"), market: inventoryTotal(result, "market") },
  };
}
