import {
  BOUNDARY_APPROACHES,
  type BoundaryApproach,
  type FactorScope,
  type FacilityRow,
  type MValue,
  type MethodologyState,
} from "../types/methodology";

/**
 * The verifier's review of the methodology, as pure updates: each takes the state and returns
 * the next one, with the change written to the log (name and time). Any edit to a box clears
 * its acceptance. Accept is unavailable while a line in the box still has an issue.
 */

export interface Who {
  by: string;
  at: string;
}

export type Section = "boundary" | "methods" | "base";

export interface BoxDef {
  id: string;
  section: Section;
  title: string;
}

/** The boxes, in the sheet's order. */
export const BOXES: BoxDef[] = [
  { id: "period", section: "boundary", title: "Reporting period" },
  { id: "approach", section: "boundary", title: "Organizational boundary approach" },
  { id: "facilities", section: "boundary", title: "Facilities in the organizational boundary" },
  { id: "excluded", section: "boundary", title: "Regions or specific facilities excluded from organizational boundary" },
  { id: "acquisitions", section: "boundary", title: "Acquisitions and divestitures" },
  { id: "leased", section: "boundary", title: "Treatment of leased space" },
  { id: "gases", section: "boundary", title: "Gases covered, and gases declared absent" },
  { id: "scopes", section: "boundary", title: "Scopes covered" },
  { id: "scope1", section: "boundary", title: "Scope 1 categories included in reporting boundary" },
  { id: "location", section: "boundary", title: "Scope 2 Location-Based categories included in reporting boundary" },
  { id: "market", section: "boundary", title: "Scope 2 Market-Based categories included in reporting boundary" },
  { id: "instruments", section: "boundary", title: "Scope 2 instrument types (market-based)" },
  { id: "biogenic", section: "boundary", title: "Biogenic emissions included in reporting boundary" },
  { id: "exclusions", section: "boundary", title: "Exclusions" },
  { id: "ef1", section: "methods", title: "Emission factors source: Scope 1" },
  { id: "ef2", section: "methods", title: "Emission factors source: Scope 2" },
  { id: "gwp", section: "methods", title: "GWP source" },
  { id: "calc", section: "methods", title: "Calculation methodology" },
  { id: "base", section: "base", title: "Base year and recalculation" },
];

/** Which box a line belongs to. */
export function boxOfLine(id: string): string {
  if (id.startsWith("gas:")) return "gases";
  if (id.startsWith("s1:")) return "scope1";
  if (id.startsWith("loc:")) return "location";
  if (id.startsWith("mkt:")) return "market";
  if (id.startsWith("bio:")) return "biogenic";
  if (id.startsWith("excl:")) return "exclusions";
  if (id.startsWith("calc:")) return "calc";
  if (id.startsWith("base:")) return "base";
  return id;
}

const text = (v: MValue | undefined): string => (typeof v === "string" ? v : "");
const nonEmpty = (v: MValue | undefined): boolean => {
  if (v === undefined) return false;
  if (typeof v === "string") return v.trim() !== "";
  if (Array.isArray(v)) return v.length > 0;
  return Object.values(v).some((p) => (Array.isArray(p) ? p.length > 0 : p.trim() !== ""));
};

export function scopesCovered(state: MethodologyState): string[] {
  const v = state.values.scopes;
  return Array.isArray(v) ? v : [];
}

/** Whether a box shows: its "only if" rule, from the sheet. A "must appear" box always shows. */
export function boxVisible(state: MethodologyState, id: string): boolean {
  const scopes = scopesCovered(state);
  switch (id) {
    case "acquisitions":
    case "leased":
      return Boolean(state.present[id]) || nonEmpty(state.values[id]);
    case "scope1":
      return scopes.includes("Scope 1");
    case "location":
      return scopes.includes("Scope 2 location-based");
    case "market":
      return scopes.includes("Scope 2 market-based");
    case "instruments":
      return scopes.includes("Scope 2 market-based") && (Boolean(state.present.instruments) || nonEmpty(state.values.instruments));
    default:
      return true;
  }
}

/** Lines inside the box that show only if the company has a value (estimation method, source records, restatement). */
export function lineVisible(state: MethodologyState, id: string): boolean {
  if (id === "calc:estimation" || id === "calc:sources" || id === "base:restatement") return Boolean(state.present[id]) || nonEmpty(state.values[id]);
  return true;
}

export function boxStatus(state: MethodologyState, id: string) {
  return state.boxes[id] ?? { accepted: false, requested: false };
}

/** A line of the emission factor or GWP list that still has an issue. */
export function boxHasIssue(state: MethodologyState, id: string): boolean {
  if (id === "ef1") return state.factors.scope1.some((r) => r.issue);
  if (id === "ef2") return state.factors.scope2.some((r) => r.issue);
  if (id === "gwp") return state.gwp.some((r) => r.issue);
  return false;
}

function logged(state: MethodologyState, who: Who, box: string, what: string): MethodologyState {
  return { ...state, log: [...state.log, { at: who.at, who: who.by, what, box }] };
}

function unaccept(state: MethodologyState, box: string): MethodologyState {
  const current = boxStatus(state, box);
  if (!current.accepted) return state;
  return { ...state, boxes: { ...state.boxes, [box]: { ...current, accepted: false } } };
}

/* ---------------------------------- lines ---------------------------------- */

const same = (a: MValue | undefined, b: MValue | undefined) => JSON.stringify(a) === JSON.stringify(b);

export function setValue(state: MethodologyState, id: string, value: MValue, who: Who, label: string): MethodologyState {
  if (same(state.values[id], value)) return state;
  const box = boxOfLine(id);
  const earlier = state.previous[id] ?? [];
  const next: MethodologyState = {
    ...state,
    values: { ...state.values, [id]: value },
    previous: { ...state.previous, [id]: [...earlier, state.values[id] ?? ""] },
  };
  return logged(unaccept(next, box), who, box, `changed ${label}`);
}

export function canRevert(state: MethodologyState, id: string): boolean {
  return (state.previous[id]?.length ?? 0) > 0;
}

export function revertValue(state: MethodologyState, id: string, who: Who, label: string): MethodologyState {
  const earlier = state.previous[id] ?? [];
  if (!earlier.length) return state;
  const box = boxOfLine(id);
  const next: MethodologyState = {
    ...state,
    values: { ...state.values, [id]: earlier[earlier.length - 1] },
    previous: { ...state.previous, [id]: earlier.slice(0, -1) },
  };
  return logged(unaccept(next, box), who, box, `reverted ${label}`);
}

/* --------------------------------- accepting --------------------------------- */

export function acceptBox(state: MethodologyState, id: string, who: Who): MethodologyState {
  if (boxHasIssue(state, id)) return state;
  const current = boxStatus(state, id);
  const facilities = id === "facilities" ? state.facilities.map((f) => ({ ...f, changedFrom: null })) : state.facilities;
  const title = BOXES.find((b) => b.id === id)?.title ?? id;
  return logged({ ...state, facilities, boxes: { ...state.boxes, [id]: { ...current, accepted: true } } }, who, id, `accepted ${title}`);
}

export function markRequested(state: MethodologyState, id: string, who: Who): MethodologyState {
  const current = boxStatus(state, id);
  const title = BOXES.find((b) => b.id === id)?.title ?? id;
  return logged({ ...state, boxes: { ...state.boxes, [id]: { ...current, requested: true } } }, who, id, `added ${title} to the request list`);
}

/* ------------------------------ facility shares ------------------------------ */

export function currentApproach(state: MethodologyState): BoundaryApproach {
  const v = state.values.approach;
  return (BOUNDARY_APPROACHES as readonly string[]).includes(text(v)) ? (v as BoundaryApproach) : "Operational Control";
}

/** The shares the approach allows: Operational 0 or 100; Financial 0, 100 or the JV's %; Equity 0 to 100 (any whole or decimal number). */
export function allowedShares(row: FacilityRow, approach: BoundaryApproach): number[] | null {
  if (approach === "Operational Control") return [0, 100];
  if (approach === "Financial Control") return [...new Set([0, 100, ...(row.jv !== undefined ? [row.jv] : [])])].sort((a, b) => a - b);
  return null;
}

export function validShare(row: FacilityRow, approach: BoundaryApproach, value: number): boolean {
  if (!Number.isFinite(value)) return false;
  const allowed = allowedShares(row, approach);
  return allowed ? allowed.includes(value) : value >= 0 && value <= 100;
}

/** The shares as they stand after moving from one approach to another: each one that differs says what it was. */
function withChangedFrom(facilities: FacilityRow[], from: BoundaryApproach, to: BoundaryApproach): FacilityRow[] {
  return facilities.map((f) => ({ ...f, changedFrom: f.shares[from] !== f.shares[to] ? f.shares[from] : null }));
}

export function setApproach(state: MethodologyState, value: BoundaryApproach, who: Who): MethodologyState {
  const from = currentApproach(state);
  if (value === from) return state;
  const facilities = withChangedFrom(state.facilities, from, value);
  const next = setValue({ ...state, facilities }, "approach", value, who, "the organizational boundary approach");
  // The approach changes the facility list: it needs accepting again.
  return unaccept({ ...next, facilities }, "facilities");
}

/** Revert on the approach: back to the previous one, and the facility list follows it. */
export function revertApproach(state: MethodologyState, who: Who): MethodologyState {
  const earlier = state.previous.approach ?? [];
  if (!earlier.length) return state;
  const from = currentApproach(state);
  const to = earlier[earlier.length - 1] as BoundaryApproach;
  const reverted = revertValue(state, "approach", who, "the organizational boundary approach");
  const facilities = withChangedFrom(reverted.facilities, from, to);
  return unaccept({ ...reverted, facilities }, "facilities");
}

export function setShare(state: MethodologyState, id: string, value: number, who: Who): MethodologyState {
  const approach = currentApproach(state);
  const row = state.facilities.find((f) => f.id === id);
  if (!row || !validShare(row, approach, value) || row.shares[approach] === value) return state;
  const facilities = state.facilities.map((f) =>
    f.id === id
      ? { ...f, shares: { ...f.shares, [approach]: value }, original: { ...f.original, [approach]: f.original[approach] ?? f.shares[approach] } }
      : f
  );
  return logged(unaccept({ ...state, facilities }, "facilities"), who, "facilities", `changed the ${approach} share of ${row.name} from ${row.shares[approach]}% to ${value}%`);
}

export function setFacilityName(state: MethodologyState, id: string, name: string, who: Who): MethodologyState {
  const row = state.facilities.find((f) => f.id === id);
  if (!row || row.name === name) return state;
  const facilities = state.facilities.map((f) => (f.id === id ? { ...f, name, prevNames: [...(f.prevNames ?? []), f.name] } : f));
  return logged(unaccept({ ...state, facilities }, "facilities"), who, "facilities", `renamed facility ${row.name} to ${name}`);
}

/** A facility row has something to revert: a share the verifier set under this approach, or a new name. */
export function canRevertFacility(row: FacilityRow, approach: BoundaryApproach): boolean {
  return row.original[approach] !== undefined || (row.prevNames?.length ?? 0) > 0;
}

/** Revert on a facility row: its share under this approach if the verifier changed it, else its name. */
export function revertFacility(state: MethodologyState, id: string, who: Who): MethodologyState {
  const approach = currentApproach(state);
  const row = state.facilities.find((f) => f.id === id);
  if (!row || !canRevertFacility(row, approach)) return state;
  const restoreShare = row.original[approach] !== undefined;
  const facilities = state.facilities.map((f) => {
    if (f.id !== id) return f;
    if (restoreShare) {
      const original = { ...f.original };
      const back = original[approach] as number;
      delete original[approach];
      return { ...f, shares: { ...f.shares, [approach]: back }, original };
    }
    const names = f.prevNames ?? [];
    return { ...f, name: names[names.length - 1], prevNames: names.slice(0, -1) };
  });
  const what = restoreShare ? `reverted the ${approach} share of ${row.name}` : `reverted the name of ${row.name}`;
  return logged(unaccept({ ...state, facilities }, "facilities"), who, "facilities", what);
}

let facilitySeq = 0;
export function addFacility(state: MethodologyState, who: Who): MethodologyState {
  facilitySeq += 1;
  const row: FacilityRow = {
    id: `f-new-${Date.now().toString(36)}-${facilitySeq}`,
    name: "",
    shares: { "Equity Share": 100, "Financial Control": 100, "Operational Control": 100 },
    changedFrom: null,
    original: {},
    added: true,
  };
  return logged(unaccept({ ...state, facilities: [...state.facilities, row] }, "facilities"), who, "facilities", "added a facility");
}

/** "Corrected from X%" after Accept, for a share the verifier edited. */
export function correctedFrom(row: FacilityRow, approach: BoundaryApproach): number | null {
  const original = row.original[approach];
  return original !== undefined && original !== row.shares[approach] ? original : null;
}

/* ------------------------ emission factors and GWP lists ------------------------ */

export function editFactor(state: MethodologyState, scope: FactorScope, id: string, patch: { database?: string; year?: string }, who: Who): MethodologyState {
  const box = scope === "scope1" ? "ef1" : "ef2";
  const rows = state.factors[scope].map((r) =>
    r.id === id ? { ...r, ...patch, prev: [...r.prev, { database: r.database, year: r.year }] } : r
  );
  return logged(unaccept({ ...state, factors: { ...state.factors, [scope]: rows } }, box), who, box, "edited an emission factor source");
}

export function addFactor(state: MethodologyState, scope: FactorScope, who: Who): MethodologyState {
  const box = scope === "scope1" ? "ef1" : "ef2";
  const id = `${box}-new-${state.factors[scope].length}-${state.log.length}`;
  const rows = [...state.factors[scope], { id, database: "", year: "", issue: null, prev: [] }];
  return logged(unaccept({ ...state, factors: { ...state.factors, [scope]: rows } }, box), who, box, "added an emission factor source");
}

export function revertFactor(state: MethodologyState, scope: FactorScope, id: string, who: Who): MethodologyState {
  const box = scope === "scope1" ? "ef1" : "ef2";
  const rows = state.factors[scope].map((r) => (r.id === id && r.prev.length ? { ...r, ...r.prev[r.prev.length - 1], prev: r.prev.slice(0, -1) } : r));
  return logged(unaccept({ ...state, factors: { ...state.factors, [scope]: rows } }, box), who, box, "reverted an emission factor source");
}

export function resolveFactor(state: MethodologyState, scope: FactorScope, id: string, who: Who): MethodologyState {
  const box = scope === "scope1" ? "ef1" : "ef2";
  const rows = state.factors[scope].map((r) => (r.id === id ? { ...r, issue: null } : r));
  return logged(unaccept({ ...state, factors: { ...state.factors, [scope]: rows } }, box), who, box, "resolved an emission factor source issue");
}

export function editGwp(state: MethodologyState, id: string, patch: { report?: string; horizon?: string }, who: Who): MethodologyState {
  const gwp = state.gwp.map((r) => (r.id === id ? { ...r, ...patch, prev: [...r.prev, { report: r.report, horizon: r.horizon }] } : r));
  return logged(unaccept({ ...state, gwp }, "gwp"), who, "gwp", "edited the GWP source");
}

export function revertGwp(state: MethodologyState, id: string, who: Who): MethodologyState {
  const gwp = state.gwp.map((r) => (r.id === id && r.prev.length ? { ...r, ...r.prev[r.prev.length - 1], prev: r.prev.slice(0, -1) } : r));
  return logged(unaccept({ ...state, gwp }, "gwp"), who, "gwp", "reverted the GWP source");
}

export function resolveGwp(state: MethodologyState, id: string, who: Who): MethodologyState {
  const gwp = state.gwp.map((r) => (r.id === id ? { ...r, issue: null } : r));
  return logged(unaccept({ ...state, gwp }, "gwp"), who, "gwp", "resolved a GWP source issue");
}

/** A saved state from an older version of this screen is not used. */
export function usableMethodology(saved: MethodologyState | undefined | null): MethodologyState | null {
  return saved && saved.v === 2 ? saved : null;
}
