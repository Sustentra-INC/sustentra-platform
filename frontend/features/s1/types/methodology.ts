/**
 * Methodology review, as Claire's sheet (13 Dec 2026) lays it out: what the client's report
 * states about its inventory boundary, methods, and base year, and the verifier's review of it.
 * One state holds the current values; every line keeps the values it had before, so Revert
 * returns to the previous one, and every change is written to the log with name and time.
 */

export const BOUNDARY_APPROACHES = ["Equity Share", "Financial Control", "Operational Control"] as const;
export type BoundaryApproach = (typeof BOUNDARY_APPROACHES)[number];

export const GASES = ["CO2", "CH4", "N2O", "HFCs", "PFCs", "SF6", "NF3"] as const;
export type Gas = (typeof GASES)[number];
export const GAS_STATUSES = ["Included", "Declared absent", "Not mentioned"] as const;
export type GasStatus = (typeof GAS_STATUSES)[number];

export const SCOPES = ["Scope 1", "Scope 2 location-based", "Scope 2 market-based"] as const;
export type ScopeName = (typeof SCOPES)[number];

export const SOURCE_RECORD_OPTIONS = ["Utility invoices", "Meter readings", "Fuel cards", "Fuel receipts or logs", "Landlord reports", "Lease agreements", "Other"] as const;

export const GWP_REPORTS = ["IPCC Fourth Assessment Report (AR4)", "IPCC Fifth Assessment Report (AR5)", "IPCC Sixth Assessment Report (AR6)"] as const;
export const GWP_HORIZONS = ["20-year", "100-year", "500-year"] as const;

/** A line's value: text, a list of choices, or a few named parts. */
export type MValue = string | string[] | { [part: string]: string | string[] };

/** A facility in the organizational boundary, with its share under each approach. */
export interface FacilityRow {
  id: string;
  name: string;
  /** Percent, per approach. */
  shares: Record<BoundaryApproach, number>;
  /** The joint venture's percent, when the facility is one (Financial Control allows it). */
  jv?: number;
  /** The share before the last approach change, until the list is accepted. */
  changedFrom: number | null;
  /** What the share was before the verifier edited it, per approach. */
  original: Partial<Record<BoundaryApproach, number>>;
  /** The verifier's edits to this row, newest last: what each one replaced, for Revert. */
  edits?: ({ kind: "share"; approach: BoundaryApproach; from: number } | { kind: "name"; from: string })[];
  /** Added by the verifier. */
  added?: boolean;
}

export interface FactorRow {
  id: string;
  database: string;
  year: string;
  /** The reason the row has an issue, until it is resolved. */
  issue: string | null;
  prev: { database: string; year: string }[];
}

export interface GwpRow {
  id: string;
  report: string;
  horizon: string;
  issue: string | null;
  prev: { report: string; horizon: string }[];
}

export type FactorScope = "scope1" | "scope2";

export interface BoxStatus {
  accepted: boolean;
  requested: boolean;
}

export interface LogEntry {
  at: string;
  who: string;
  what: string;
  /** The box it happened in, for that box's History. */
  box: string;
}

export interface MethodologyState {
  v: 2;
  values: Record<string, MValue>;
  /** Earlier values of each line, newest last. */
  previous: Record<string, MValue[]>;
  facilities: FacilityRow[];
  factors: Record<FactorScope, FactorRow[]>;
  gwp: GwpRow[];
  boxes: Record<string, BoxStatus>;
  /** Boxes that show only if the company has a value: true when the documents gave one. */
  present: Record<string, boolean>;
  log: LogEntry[];
}
