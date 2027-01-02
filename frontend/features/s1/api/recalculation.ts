import { api } from "../../../lib/api";
import { count } from "../utils/count";
import type { DecisionEntry, LineDecisions } from "./calcTrace";
import type {
  CheckOutcome,
  CoverageRule,
  InScopeField,
  MaterialityFigures,
  ResultLayer,
  VerificationRow,
  WorkingSpec,
} from "../types";

/**
 * Emissions recalculation for an engagement (GET /engagements/{id}/recalculation).
 * The backend recalculates Scope 1 and Scope 2 from reviewed evidence only, on the
 * 2025 GHG Emission Factors Hub, following the equations in Claire's GHG Required
 * Data workbook, and compares each reported data point to the recalculated value.
 * Its inputs live in the engagement's settings.recalculation.
 */

export interface RecalcInput {
  value: number;
  unit: string;
  source: string | null;
}

export interface RecalcStep {
  label: string;
  formula: string;
  inputs: Record<string, RecalcInput>;
  /** null: a factor it needs is not available. */
  result: number | null;
  result_unit: string;
}

export interface RecalcLine {
  key: string;
  equations: Record<string, string>;
  /** null: no factor for that gas (market-based), so no figure. */
  mass_t: Record<string, number | null>;
  steps: RecalcStep[];
  flags: string[];
  biogenic_co2_t: number;
}

export interface RecalcDocument {
  document_id: string;
  record: string;
  quantity: number;
  unit: string;
  share_in_period?: number;
  /** Refrigerant records: service, installation or disposal. */
  service_type?: string;
}

export interface RecalcCategory {
  category: string;
  lines: RecalcLine[];
  total_mass_t: Record<string, number | null>;
  total_co2e_t: Record<string, number | null>;
  total_co2e: number | null;
  gwp: Record<string, { value: number; source: string }>;
  biogenic_co2_t: number;
  steps: RecalcStep[];
  flags: string[];
  details: {
    inputs?: {
      fuel: string;
      unit: string;
      quantity: number;
      documents: RecalcDocument[];
      /** Electricity: the facility's eGRID subregion and where it came from. */
      grid_region?: string;
      grid_region_source?: string | null;
    }[];
    covered_mwh?: number;
    /** Market-based: a residual mix source is accepted, so the uncovered MWh read its factors. */
    residual_mix?: boolean;
    total_mwh?: number;
    coverage?: number;
    /** CO₂e that a calculation line's own GWP set or typed GWP adds over the engagement's set; `category_line` is the
     *  index in `lines`; no `gwp_set` on a typed GWP. */
    line_gwp?: { line_key: string; gas: string; gwp: number; co2e_t: number; gwp_set?: string; category_line?: number }[];
    [key: string]: unknown;
  };
  gwp_set: string;
}

export type ComparisonStatus =
  | "within_tolerance"
  | "exceeds_tolerance"
  | "not_reported"
  | "no_evidence"
  | "not_recalculated"
  /** Setup says the engagement does not cover it: shown, never judged. */
  | "not_in_scope";

/** A figure the company reported in a summary document and a reviewer accepted, in tonnes. */
export interface ReportedDocumentFigure {
  value: number;
  /** How a per-gas figure was reported: tonnes of the gas, or of CO2e. */
  unit: "t" | "t CO2e";
  document_id: string;
  file_name: string;
  page: number | null;
  /** The figure as the reviewer accepted it ("1.2 MtCO2e"), before it was normalised to tonnes. */
  printed: string;
  label: string;
  /** The year its table (or the accepted reporting year) names; null when none is stated. */
  year?: number | null;
}

/** Where a Reported value came from. A typed figure always wins; the document's is shown beside it. */
export interface ReportedSource {
  document: ReportedDocumentFigure | null;
  manual: number | null;
  used: "manual" | "document" | null;
  /** Both exist and differ. */
  differs: boolean;
  /** Two accepted documents disagree: nothing from documents is used. */
  conflict?: ReportedDocumentFigure[];
  /** Why the document's figure is not compared: "Different year (2023) \u2014 not compared", "Year not stated". */
  excluded?: string | null;
}

/** "From <file>, page N": where a reported figure was read. */
export function reportedSourceWords(figure: ReportedDocumentFigure): string {
  return `From ${figure.file_name || "the document"}${figure.page ? `, page ${figure.page}` : ""}`;
}

export interface RecalcComparison {
  key: string;
  /** Present when an accepted summary-document figure is, or could have been, the Reported value. */
  reported_source?: ReportedSource;
  data_point: string;
  workbook_row: number;
  unit: string;
  reported: number | null;
  recalculated: number | null;
  difference: number | null;
  difference_pct: number | null;
  status: ComparisonStatus | "incomplete";
  /** Why there is no recalculated figure, when the server says. */
  reason?: string;
  message?: string;
  tolerance_pct?: number;
  inputs_incomplete: boolean;
}

export interface RecalcNeedsInput {
  kind:
    | "grid_region"
    | "fuel_choice"
    | "quantity"
    | "fuel_line"
    | "mobile"
    | "refrigerant_gwp"
    | "refrigerant_gwp_not_used"
    | "vehicle_group"
    | "vehicle_data"
    | "refrigerant_record"
    | "steam_heat_content"
    | "thermal_type"
    | "company_activity"
    | "calculation_lines"
    | "possible_double_count"
    | "ef_source_not_picked"
    | "scope2_ef_source";
  /** Absent on a calculation_lines item (the lines could not be built at all). */
  key?: string;
  /** grid_region and steam_heat_content: what the facility is shown as. `key` is what the answer is saved under. */
  facility?: string;
  message?: string;
  /** A refrigerant_gwp item: the GWP is asked because the reference data has none. */
  not_in_reference?: boolean;
  /** The record's document, on an item about one record. */
  document_id?: string;
  /** possible_double_count: the finding's short label, id, trigger and documents (absent from an older backend). */
  title?: string;
  finding_id?: string;
  trigger?: string;
  document_refs?: { document_id: string; file_name: string }[];
  options?: string[];
  /** The roll-up source the question holds open (absent from older results). */
  category?: RollupSourceKey;
}

export interface RecalcAwaitingReview {
  document_id: string;
  record: string;
  canonical_type_id: string;
  fields: string[];
  /** The roll-up source the record belongs to (absent from older results). */
  category?: RollupSourceKey;
}

/** Why a reviewed record was left out of the numbers. */
export type ExcludedReason =
  | "withdrawn"
  | "duplicate"
  | "superseded"
  | "montreal_protocol_gas"
  | "outside_seven_gases"
  | "purchased_cooling_not_calculated"
  | "not_on_a_calculation_line";

const EXCLUDED_LABEL: Record<ExcludedReason, string> = {
  withdrawn: "withdrawn by the reviewer",
  duplicate: "marked as a duplicate",
  superseded: "superseded by a newer document",
  montreal_protocol_gas: "a CFC or HCFC, which Scope 1 leaves out",
  outside_seven_gases: "not one of the seven gases",
  purchased_cooling_not_calculated: "purchased cooling, which is not calculated yet",
  not_on_a_calculation_line: "not on a calculation line",
};

export interface ExcludedRecord {
  document_id: string;
  record: string;
  canonical_type_id: string;
  period: string;
  reason: ExcludedReason;
  /** The refrigerant left out as a Montreal Protocol gas, or as none of the seven gases. */
  gas?: string;
}

/** "1 withdrawn by the reviewer, 2 marked as a duplicate". */
export function describeLeftOut(items: { reason: ExcludedReason }[]): string {
  const counts = new Map<ExcludedReason, number>();
  items.forEach((item) => counts.set(item.reason, (counts.get(item.reason) ?? 0) + 1));
  return [...counts].map(([reason, n]) => `${n} ${EXCLUDED_LABEL[reason]}`).join(", ");
}

export function leftOutMessage(item: { record: string; period: string; reason: ExcludedReason; gas?: string }): string {
  const reason = item.reason;
  if (reason === "montreal_protocol_gas") {
    return `${item.record}: ${item.gas ?? "the refrigerant"} is a CFC or HCFC (a Montreal Protocol gas). The GHG ` +
      "Protocol reports these outside Scope 1, so it is not counted.";
  }
  if (reason === "outside_seven_gases") {
    return `${item.record}: ${item.gas ?? "the refrigerant"} is not one of the seven gases, so it is not counted.`;
  }
  if (reason === "purchased_cooling_not_calculated") {
    return `${item.record}: purchased cooling (chilled water) is not calculated yet. The 2025 GHG Emission Factors Hub has no ` +
      "default factor for it, so it is not counted.";
  }
  return `${item.record} is ${EXCLUDED_LABEL[reason]}, so it is not counted.`;
}

export type CategoryKey =
  | "stationary_combustion"
  | "mobile_combustion"
  | "fugitive_refrigerants"
  | "purchased_electricity_location_based"
  | "purchased_electricity_market_based"
  | "purchased_steam_location_based"
  | "purchased_steam_market_based"
  | "purchased_heating_location_based"
  | "purchased_heating_market_based";

/** Categories added after the first results: older results do not have them. */
type LaterCategory =
  | "fugitive_refrigerants"
  | "purchased_steam_location_based"
  | "purchased_steam_market_based"
  | "purchased_heating_location_based"
  | "purchased_heating_market_based";

/**
 * Calculation lines (backend/app/services/recalculation_lines.py; docs/api_contract.md, "calculation
 * lines"). Every number and status is the backend's: the frontend only formats and lays them out.
 */
export type CalcGas = "CO2" | "CH4" | "N2O";

export interface CalcQuantity {
  quantity: number;
  unit: string;
}

export interface CalcLineStep2 {
  /** A stationary line that mixes units or fuels: one conversion each, the first being this one. */
  runs?: { activity: { quantity: number; unit: string }; from_unit: string; to_unit: string; factor: number; result: { quantity: number; unit: string } }[];
  from_unit: string;
  to_unit: string;
  /** 1 when the unit needs no conversion. */
  factor: number;
  /** Cites the unit conversion; null when the factor is 1. */
  source: string | null;
  result: CalcQuantity;
  /** On-road mobile: the distance the vehicle group states (an input, not a conversion). */
  distance: { quantity: number; unit: string; source: string } | null;
  /** That distance over the fuel on the line: a reasonableness check only; null when it can't be judged. */
  implied_fuel_economy: { value: number; unit: string; role: "reasonableness_check" } | null;
}

/** The backend's verdict on a line's difference against the tolerance. */
/** `awaiting_review`: no recomputed total yet (nothing accepted on the line, or a Methodology choice awaits Accept). */
export type CalcLineStatus = "within" | "above" | "not_reported" | "awaiting_review" | "negative_activity_total" | "no_factor_in_source";

export interface CalcLineGas {
  gas: CalcGas;
  activity: { value: number; unit: string };
  ef: { value: number; unit: string; source: string };
  unit_conversion: number;
  mass_t: number;
  gwp: { value: number; source: string };
  co2e_t: number;
  /** Biomass fuel CO2: mass_t is biogenic CO2 and co2e_t is 0. */
  biogenic: boolean;
  /** Only when the line has a company side. */
  company_co2e_t?: number | null;
  difference_to_company_t?: number | null;
}

export interface CalcLineResults {
  /** A gas is null while the figure waits for Methodology review (see `recomputed_awaiting` on the line). */
  mass_t: Record<CalcGas, number | null>;
  gas_co2e_t: Record<CalcGas, number | null>;
  /** Null when nothing is accepted on the line, or while a Methodology choice it depends on awaits Accept. */
  sum_co2e_t: number | null;
  /** Sum times the consolidated share. Null as `sum_co2e_t`. */
  total_co2e_t: number | null;
  biogenic_co2_t: number;
  /** A stationary line only: each gas after the consolidated share. Null while the figures wait. */
  share_adjusted?: { mass_t: Record<CalcGas, number | null>; co2e_t: Record<CalcGas, number | null>; biogenic_co2_t: number | null } | null;
  company_total_co2e_t?: number | null;
  company_gas_co2e_t?: Record<CalcGas, number | null> | null;
  difference_to_company_t?: number | null;
}

export interface CalcLineStep1Row {
  period_start: string | null;
  period_end: string | null;
  document_id: string;
  /** Always null for now: the app has no evidence codes for documents. */
  evidence_code: string | null;
  file_name: string | null;
  candidate_id: string | null;
  review: "accepted" | "edited";
  /** Null for a month with no numeric quantity. */
  quantity: number | null;
  unit: string;
  share_in_period: number;
  counted_quantity: number;
  /** counted_quantity in the line's total unit; null when the record's unit can't be converted. */
  counted_in_base: number | null;
  /** Duplicate and overlap flags on this record; present only on a flagged record (verification.md). */
  quality?: RecordQualityFlag[];
  /** True when the record has no accepted service period. The server decides; the page never works it out. */
  date_missing?: boolean;
  /** Whether the record is added or subtracted at its size. */
  operator?: "+" | "−";
  /** The calculation of the line the record is in (`step1.runs[].run`); null when it is in none. */
  run?: number | null;
  /** The record as its document prints it ("1,284" therms), when it is counted in another unit. Display only. */
  printed?: { quantity: number; unit: string };
}

/** The company's side of a line: its annual activity run through the same steps and factors. */
export interface CalcLineCompany {
  activity: CalcQuantity;
  step2: CalcLineStep2;
  step3: { gases: CalcLineGas[] };
  results: CalcLineResults;
}

export type CalcCountsToward = "stationary" | "mobile" | "purchased_energy" | "fugitive" | "steam";

/** One calculation line: a facility's (or vehicle group's) fuel, substance or energy. */
export interface CalculationLine {
  key: string;
  scope: "s1" | "s2" | "biogenic";
  category: CalcCountsToward | "biogenic";
  /** The category total this line rolls into (a biogenic line counts toward stationary or mobile). */
  counts_toward: CalcCountsToward;
  level2: string;
  level2_key: string;
  /** The facility or vehicle group. */
  label: string;
  facility_id: string | null;
  /** Null for a facility with no share entered yet: its share-adjusted figures are null too. */
  consolidated_share_pct: number | null;
  /** Where the share comes from; "entered" when a reviewer typed it on this line (it is then not the company's share). */
  consolidated_share_source?: { kind: string };
  /** A line whose records add up to 0 or less is served without `method`, `step2` and `step3`, with `results` null and a
   *  Step 1 total that can have no quantity: check them before reading a line that may be one. */
  method: { route: string; equations: Partial<Record<CalcGas, string>> };
  /** `runs`: the line's calculations, one per fuel or unit; `calculated` is false for one that could not be worked. */
  step1: { rows: CalcLineStep1Row[]; total: CalcQuantity; runs?: { run: number; calculated: boolean }[] };
  step2: CalcLineStep2;
  step3: { gases: CalcLineGas[] };
  results: CalcLineResults;
  company: CalcLineCompany | null;
  reported_total_co2e_t: number | null;
  /** Where the line's company figures came from; null when it shows none. */
  company_source?: "workbook" | "typed" | null;
  difference_t: number | null;
  /** The backend's verdict on `difference_t`; the frontend applies no tolerance of its own. */
  status: CalcLineStatus;
  /** The difference as a percentage of the reported base (for example 4.6). */
  difference_pct_of_base: number | null;
  /** The line's category still has open needs_input or awaiting_review items. */
  inputs_incomplete: boolean;
  /** A stationary line a reviewer moved to another GWP set than Methodology review's: absent on every other line. */
  gwp_set?: { id: string; scope_default: string | null; chosen_by: "reviewer" };
  /** Present while a Methodology choice this line's CO2e depends on awaits Accept: the figures are empty. */
  excluded_from_boundary?: boolean;
  share_unmapped?: boolean;
  recomputed_awaiting?: { reason: string; awaiting: string[]; message: string };
  flags: string[];
  /** The parts of the line that could not be calculated. `no_factor`: the accepted source has no factor for it. */
  failed_runs?: CalcLineFailedRun[];
  /** Reviewer decisions on this line's working that were applied or not (only when it has decisions). */
  decisions?: LineDecisions;
  /**
   * A fugitive line only: its simplified material balance (backend calc_trace/fugitive.py). `results.mass_t` is then
   * keyed by the refrigerant ("R-404A"), not by CO₂, CH₄ and N₂O; `gwp` is null when nothing counts yet.
   */
  smb?: CalcLineSmb;
  /** A steam line only (backend calc_trace/steam.py): its MMBtu, net enthalpy and emission factor option. */
  steam?: CalcLineSteam;
  /** Every line says whether its category is locked. A locked line is a stub: status "locked", `results` null, no
   *  steps, and `records` (how many records it holds). Use `isLockedLine` before reading anything else. */
  locked?: boolean;
  records?: number;
}

export interface CalcLineFailedRun {
  /** The reason alone, and the reason with the fuel and unit it is about in front. */
  why: string;
  message: string;
  no_factor?: boolean;
}

/** A calculation line whose category is not in scope for this engagement: a stub with no numbers to read. */
export function isLockedLine(line: Pick<CalculationLine, "locked"> & { status?: unknown }): boolean {
  return line.locked === true || line.status === "locked";
}

export interface CalcLineSteam {
  facility: string;
  mass_mlb: number;
  energy_mmbtu: number;
  mmbtu: number;
  /** Btu/lb; null while steam billed by weight awaits its enthalpy. */
  enthalpy: { value: number; source: string | null } | null;
  option: "supplier_specific" | "chp_allocated" | "fuel_and_efficiency" | "epa_table7";
  factors: Record<"CO2" | "CH4" | "N2O", number>;
  gwp_set: string;
  awaiting?: string;
}

export interface CalcLineSmb {
  gas: string;
  unit: string;
  terms: Record<"P_N" | "C_N" | "P_S" | "C_D" | "R_D", number>;
  emitted: number;
  factor: number;
  emitted_t: number;
  gwp: { value: number; source: string | null } | null;
  gwp_set: string;
  /** Set once the line counts from its decided component GWPs (`gwp` stays null: the reference has none). */
  decided_gwp?: { value: number; source: string | null };
  /** What a line with no GWP waits for: "component GWPs" or "a GWP". */
  awaiting?: string;
  /** The line holds records of more than one refrigerant (`gases`): it is blocked and has no total of its own. */
  mixed?: boolean;
  gases?: string[];
}

export type CalcUnplacedReason =
  | "unknown_line"
  | "moved_to_another_place"
  | "fuel_shared_by_vehicle_groups"
  | "no_vehicle_group"
  | "no_facility_match"
  | "identifier_on_two_facilities"
  | "row_names_other_facility"
  | "no_calculation_line";

/** Records on no calculation line: reported on their own, never dropped. */
export type CalcUnplaced = Omit<CalculationLine, "key" | "company"> & {
  key: null;
  company: null;
  reason: CalcUnplacedReason;
  target: string | null;
};

/** Company figures and shares that match nothing, to warn about. */
export interface CalcLineInputs {
  consolidated_shares: Record<string, number>;
  unknown_line_keys: { setting: string; key: string }[];
  unknown_facility_ids: string[];
}

export type UncountedReason =
  | "not_on_a_line"
  | "awaiting_reread"
  | "no_vehicle_group"
  | "fuel_shared_by_vehicle_groups"
  | "facility_not_in_setup"
  | "identifier_on_several_facilities"
  | "facility_ambiguous"
  | "facility_lines_disagree"
  | "facility_suggested_not_confirmed"
  | "row_names_other_facility"
  | "no_calculation_line";

export interface UncountedValues {
  /** Records with an accepted value whose document is on no calculation line. */
  accepted_records: number;
  /** One entry per document and reason. */
  documents: { document_id: string; file_name: string; reason: UncountedReason; accepted_records: number }[];
}

export const UNCOUNTED_REASON: Record<UncountedReason, string> = {
  not_on_a_line: "not on a calculation line yet",
  awaiting_reread: "moved onto a line of another type and not read as that type yet",
  no_vehicle_group: "not on a calculation line yet",
  fuel_shared_by_vehicle_groups: "not on a calculation line yet",
  facility_not_in_setup: "facility not in Methodology review",
  identifier_on_several_facilities: "the account or meter number is on more than one listed facility",
  facility_ambiguous: "more than one listed facility matches the name or address",
  facility_lines_disagree: "more than one listed facility matches the name or address",
  facility_suggested_not_confirmed: "Sustentra's AI suggested a facility and nobody has confirmed it",
  row_names_other_facility: "the whole document was placed on one facility, but the row names another",
  no_calculation_line: "no calculation line for it yet",
};

/** What to do about it (the backend's NOT_ON_A_LINE_HINT), worded for one record or several. */
export function uncountedHint(reason: UncountedReason, records: number): string {
  const one = records === 1;
  const it = one ? "it" : "them";
  const hints: Record<UncountedReason, string> = {
    not_on_a_line: `Place ${it} in Supporting documents.`,
    awaiting_reread: "Re-read in Supporting documents.",
    no_calculation_line: `Open ${it} from Supporting documents, correct ${one ? "its" : "their"} fuel, energy or refrigerant type, and accept ${it}.`,
    no_vehicle_group: `Place ${it} in Supporting documents.`,
    fuel_shared_by_vehicle_groups: `Place ${it} in Supporting documents.`,
    facility_not_in_setup: `Add ${it} in Methodology review.`,
    identifier_on_several_facilities: `Choose the facility in Supporting documents (${one ? "its" : "their"} account or meter number is on more than one facility in Methodology review).`,
    facility_ambiguous: "Choose the facility in Supporting documents.",
    facility_lines_disagree: "Choose the facility in Supporting documents.",
    facility_suggested_not_confirmed: "Confirm the suggested facility in Supporting documents.",
    row_names_other_facility: `Remove the document's facility choice, or move ${it} to the facility ${one ? "its row names" : "their rows name"}, in Supporting documents.`,
  };
  return hints[reason];
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** The Results notice for accepted records the totals leave out; null when there are none. */
export function uncountedMessage(uncounted: UncountedValues | undefined): string | null {
  const records = uncounted?.accepted_records ?? 0;
  if (!uncounted || records <= 0) return null;
  const documents = new Set(uncounted.documents.map((d) => d.document_id)).size;
  return `${plural(records, "accepted record", "accepted records")} in ${plural(documents, "document", "documents")} not counted in the totals.`;
}

/** The left-out documents grouped by why, in a stable order. */
export function uncountedGroups(uncounted: UncountedValues | undefined) {
  const groups = new Map<UncountedReason, { reason: UncountedReason; records: number; documents: UncountedValues["documents"] }>();
  for (const d of uncounted?.documents ?? []) {
    const group = groups.get(d.reason) ?? { reason: d.reason, records: 0, documents: [] };
    group.records += d.accepted_records;
    group.documents.push(d);
    groups.set(d.reason, group);
  }
  return [...groups.values()].sort((a, b) => a.reason.localeCompare(b.reason));
}

export { plural as pluralCount };

/** An emission factor source as the server names it (verification.md, `ef_sources_used`): `label` is the words to print. */
export interface EfSourceUsed {
  id: string;
  label: string;
  edition: string;
}

/** R-6: a total that adds a category not built, or with no evidence, as 0. The server sets the flag; the page never works it out. */
export interface CountedAsZeroTotal {
  includes_counted_as_zero: boolean;
  counted_as_zero: { source: string; label: string; reason: string }[];
}

export type CountedAsZeroKey = "scope1" | "scope2_location" | "scope2_market" | "inventory_location" | "inventory_market";

export interface Recalculation {
  engagement_id: string;
  /** Facility id to what its figures are shown under. Absent on an older server. */
  facility_labels?: Record<string, string>;
  /** The organizational boundary approach accepted on Methodology review; null while none is. */
  consolidation_approach?: string | null;
  /** R-6: per total, whether it includes categories counted as 0, and which. Absent on an older server. */
  totals_counted_as_zero?: Partial<Record<CountedAsZeroKey, CountedAsZeroTotal>>;
  /** R-3: the factor sources the counted lines were calculated on, default first; `[]` where nothing is counted. */
  ef_sources_used?: {
    scopes: { scope1: EfSourceUsed[]; scope2_location: EfSourceUsed[]; scope2_market: EfSourceUsed[] };
    categories: Record<string, EfSourceUsed[]>;
  };
  /** The set the numbers use: the one accepted in Methodology review (null: none, and nothing that needs it is calculated). */
  gwp_set: string | null;
  /** The Methodology review row that drove the choice (null: nothing accepted). */
  gwp_row?: string | null;
  /** The set the refrigerant GWPs use: another one when a use note limits a set to refrigerants. */
  /** @deprecated One GWP set per engagement (Claire's Q5): always equal to `gwp_set`. */
  gwp_refrigerant_set?: string | null;
  gwp_refrigerant_row?: string | null;
  /** Confirmed sets that drive nothing (embedded in third-party factors), as sentences. */
  gwp_info?: string[];
  gwp_horizon?: string;
  /** What Results and the workpaper print: the set, and where it came from. */
  gwp_label?: string;
  gwp_source?: "methodology" | "none";
  /** Set when the Methodology choice cannot be calculated (e.g. a 500-year horizon); nothing is calculated then. */
  gwp_blocked?: string | null;
  reporting_period: { start: string | null; end: string | null };
  tolerance_pct: number;
  /** Later categories (refrigerants, steam, heating) are missing from results computed before them. */
  categories: Record<Exclude<CategoryKey, LaterCategory>, RecalcCategory | null> &
    Partial<Record<LaterCategory, RecalcCategory | null>>;
  /** Null when everything in the scope is locked; `excludes_locked` when it leaves some category out. */
  scope_totals: Record<"scope1" | "scope2_location" | "scope2_market", { total_co2e: number | null; excludes_locked?: string[] } | null>;
  /** The categories not in scope for this engagement (sorted); only when something is locked. */
  locked_categories?: string[];
  comparisons: RecalcComparison[];
  needs_input: RecalcNeedsInput[];
  awaiting_review: RecalcAwaitingReview[];
  /** Reviewed records left out of the numbers, each with why. */
  excluded?: ExcludedRecord[];
  not_recalculated: string[];
  /** Documents read: every document whose records fed the recalculation, reviewed or not. */
  documents_considered: number;
  /** Of those, the fully reviewed documents: nothing open on any record (no value awaiting
   *  review, no question about one of its values). A partly reviewed document is not counted,
   *  although its reviewed values feed the totals. Absent from results computed before it. */
  documents_reviewed?: number;
  /** Missing months, duplicates, overlapping and cross-year bills (formula library checks).
   *  Absent from results computed before the checks. */
  quality_checks?: QualityCheck[];
  /** Category results to Scope 1, Scope 2 and inventory totals, then the final outputs.
   *  Absent from results computed before the roll-up; fall back to `comparisons`. */
  rollup?: Rollup;
  /** Reported figures from accepted summary documents, by data point key (Verification results' Reported side). */
  reported_sources?: Record<string, ReportedSource>;
  /** Reported, never compared (Scope 3: it is not recalculated). */
  reported_only?: (ReportedDocumentFigure & { key: string; excluded?: string | null })[];
  /** Accepted values whose documents are not on a calculation line (Unassigned supporting evidence, or
   *  moved off their line): counted nowhere until the document is placed. Absent from older results. */
  uncounted_values?: UncountedValues;
  /** Per-line calculations behind stationary, mobile and electricity. Absent from older results. */
  calculation_lines?: CalculationLine[];
  /** Which Methodology choices are not accepted yet, and the categories whose CO2e waits for them. */
  methodology_gate?: { awaiting: string[]; messages: string[]; categories: Record<string, { reason: string; awaiting: string[]; message: string }> };
  /** Decisions across lines: how many lines have them, those not applied (each with its line key), and orphaned ones. */
  calculation_line_decisions?: { lines_with_decisions: number; not_applied: (DecisionEntry & { line_key: string })[]; orphaned: unknown[] };
  /** Records on no calculation line, with why. */
  calculation_unplaced?: CalcUnplaced[];
  calculation_line_inputs?: CalcLineInputs;
}

/** A data quality signal for the reviewer (backend/app/services/data_quality_checks.py):
 *  never a conclusion, and it changes no number. */
export interface QualityCheck {
  /** Formula library id: Q-001 completeness, Q-003 duplicates, Q-004 overlaps, Q-005 cross-year,
   *  N-003 missing service period. */
  check: "Q-001" | "Q-003" | "Q-004" | "Q-005" | "N-003";
  trigger: string;
  /** warning: likely wrong numbers; review: confirm with the client; info: how it was handled. */
  severity: "warning" | "review" | "info";
  category: string;
  facility: string;
  documents: string[];
  records: string[];
  /** The full explanation: shown behind "Details". */
  message: string;
  /** A short label of 2 to 5 words (absent from an older backend: the message is shown instead). */
  title?: string;
  /** The key fact in a few words ("Mar, Apr", "14 of 31 days in the period"), shown after the title. */
  summary?: string;
  /** The documents the finding names, with their file names (empty for missing months and gaps: no document is the problem). */
  document_refs?: { document_id: string; file_name: string }[];
  detail: Record<string, unknown>;
  /** The finding's id, for the resolve route. Duplicate and overlap findings only (verification.md). */
  id?: string;
  /** Duplicate and overlap findings: still open, or what a reviewer resolved it as. */
  open?: boolean;
  resolved?: QualityResolved | null;
}

/** Who resolved a possible duplicate or overlap, when and as what: the server sets who and when. */
export interface QualityResolved {
  by: string;
  at: string;
  resolution: "not_duplicate" | "separate_meters";
  reason: string;
}

export type QualityResolution = "not_duplicate" | "separate_meters" | "reopen";

/** A duplicate or overlap flag on one record (schedule rows and values, calculation line records): verification.md. */
export interface RecordQualityFlag {
  finding_id: string;
  flag: "possible_duplicate_of" | "overlaps_with";
  trigger?: string;
  severity?: string;
  other_record_key?: string;
  other_document_id?: string;
  other_label?: string;
  /** The server's sentence, shown as sent (behind "Details" when `title` is there). */
  reason: string;
  title?: string;
  resolved?: QualityResolved | null;
  open?: boolean;
}

// ---------------------------------------------------------------------------------------
// Emissions roll-up (backend/app/services/emissions_rollup.py). Numbers are unrounded
// metric tonnes. A category that is not built or has no evidence is null ("not available")
// and counts as 0 in every total, which lists it under counted_as_zero (Claire, 22 Oct).
// ---------------------------------------------------------------------------------------
/** The 7 gases every scope reports; anything else is excluded from the totals. */
export type GasGroup = "CO2" | "CH4" | "N2O" | "HFCs" | "PFCs" | "SF6" | "NF3";

export type RollupSourceKey =
  | "stationary_combustion"
  | "mobile_combustion"
  | "process_sources"
  | "fugitive_refrigerants"
  | "fugitive_purchased_gases"
  | "agricultural_sources"
  | "purchased_electricity"
  | "purchased_steam"
  | "purchased_heating"
  | "purchased_cooling";

/** calculated / partial carry numbers; confirmed_absent is a true 0 (the reviewer said the
 *  company has none); the rest are null. */
export type SourceStatus =
  | "calculated"
  | "partial"
  | "awaiting_inputs"
  | "confirmed_absent"
  | "no_evidence"
  | "not_built"
  /** Its evidence is worked but its CO2e waits for Accept on Methodology review (the GWP set, the factor source). */
  | "awaiting_methodology"
  /** The category is not enabled for this engagement (locked-categories.md): no numbers. */
  | "locked";

/** `locked`: made only of categories not in scope for this engagement (figures null). */
export type NodeStatus = "complete" | "partial" | "not_available" | "locked";

export type MissingReason =
  | "not_built"
  | "no_evidence"
  | "awaiting_inputs"
  | "inputs_open"
  | "vehicle_groups_missing"
  | "vehicle_data_missing"
  | "gas_split_unknown"
  | "factor_not_available";

/** The comparison statuses plus incomplete (a partial total: never within tolerance) and
 *  needs_unit (a per-gas row whose unit, t or t CO2e, is not set). */
export type OutputStatus = ComparisonStatus | "incomplete" | "needs_unit" | "locked";

export interface GasAmount {
  mass_t: number;
  co2e_t: number;
}

export interface RollupCategory {
  label: string;
  scope: "scope1" | "scope2";
  /** Row in "Data from summary documents" (43-51 since Scope 1 NF3 took row 29). */
  workbook_row: number;
  built: boolean;
  backend_categories: Partial<Record<"location" | "market", string>>;
  gases: GasGroup[];
  status: SourceStatus;
  open_items: number;
  gaps: { gap: MissingReason; gases: GasGroup[]; affects_total: boolean }[];
  absent_reason: string | null;
  flags: string[];
  /** Not in scope for this engagement (status "locked"). */
  locked?: boolean;
  /** `awaiting_methodology`: what the reviewer accepts on Methodology review to calculate it. */
  message?: string;
  /** `factor_not_available` on a held category: the source is accepted and has no factor. */
  reason?: string;
  /** Fugitive refrigerants: each line split into the 7 gases, and what falls outside them. */
  gas_split?: Record<
    string,
    {
      /** `co2e_t` is null when the accepted GWP set cannot split the blend; `unsplit_co2e_t` then counts it. */
      /** Both are null for a refrigerant whose make-up is unknown (HFCs and PFCs). */
      groups: Partial<Record<GasGroup, { mass_t: number | null; co2e_t: number | null }>>;
      flags: string[];
      excluded: GasAmount;
      unsplit_co2e_t?: number;
    }
  >;
  /** Fugitive refrigerants: gases outside the 7 (HFOs, ammonia, a blend's HCFC share), in no total. */
  excluded?: GasAmount;
}

export interface RollupTerm {
  /** "category:<source>" or "node:<node key>". */
  ref: string;
  co2e_t: number | null;
  mass_t?: number | null;
  status: SourceStatus | NodeStatus;
  /** Partial: the category keys this term leaves out because they are not in scope. */
  excludes_locked?: string[];
}

export interface RollupMissing {
  /** "biogenic_combustion": the biogenic CO2 placeholder, not built yet. */
  source: RollupSourceKey | "biogenic_combustion";
  reason: MissingReason;
}

export interface RollupNode {
  step: "step_1a" | "step_1b" | "step_2";
  label: string;
  kind: "category" | "gas" | "total" | "memo";
  scope: "scope1" | "scope2_location" | "scope2_market" | "inventory_location" | "inventory_market";
  unit: string;
  formula: string;
  co2e_t: number | null;
  /** Gas nodes only: tonnes of the gas itself. */
  gas?: GasGroup;
  mass_t?: number | null;
  status: NodeStatus;
  terms: RollupTerm[];
  missing: RollupMissing[];
  /** A partial value that can only grow (no negative contributions). */
  lower_bound: boolean;
  /** Why the figure is held: `methodology_not_accepted` or `factor_not_available`. */
  reason?: string;
  flags: string[];
  /** Category nodes: all 7 gases, each with its mass and CO2e. */
  /** A gas's `co2e_t` is null when the accepted GWP set cannot split a blend. */
  gases?: Partial<Record<GasGroup, { mass_t: number | null; co2e_t: number | null }>>;
  basis?: "structural_zero";
  /** Not built, or no evidence: not available, added as 0 (every node but the biogenic memo). */
  counted_as_zero?: RollupMissing[];
  /** Made only of categories not in scope: status "locked", co2e_t and gases null. */
  locked?: boolean;
  /** Partial: the category keys left out because they are not in scope (the figure is kept). */
  excludes_locked?: string[];
}

export interface RollupFinalOutput {
  key: string;
  label: string;
  workbook_row: number;
  requirement: "Required" | "Optional";
  node: string;
  measure: "co2e_t" | "mass_t" | null;
  unit: "t CO2e" | "t" | null;
  reported: number | null;
  reported_unit: "t" | "t CO2e" | null;
  reported_source?: ReportedSource;
  recalculated: number | null;
  difference: number | null;
  difference_pct: number | null;
  tolerance_pct: number;
  within_threshold: boolean | null;
  status: OutputStatus;
  reason: string | null;
  completeness: NodeStatus;
  missing: RollupMissing[];
  /** Sources not available (not built, no evidence) that the value counts as 0. */
  counted_as_zero?: RollupMissing[];
  flags: string[];
  /** Per-gas rows: both measures, until the reported unit is known. */
  candidates?: { mass_t: number | null; co2e_t: number | null };
  unit_hint?: "t" | "t CO2e" | null;
  /** Not in scope for this engagement: status and completeness "locked", the figures null. */
  locked?: boolean;
  /** Partial (completeness "partial"): the category keys left out; a judged status becomes incomplete with reason
   *  "locked_categories_excluded". */
  excludes_locked?: string[];
}

/** Steps 1a and 1b run side by side; Step 2 runs after both. The final outputs are a list,
 *  not a step. */
export interface RollupStep {
  key: "step_1a" | "step_1b" | "step_2";
  label: string;
  order: number;
  /** Steps that must finish first. */
  after: RollupStep["key"][];
  node_keys: string[];
}

/** The GWP set as Results and the workpaper name it (the server's wording, else the set alone). */
/** The names of the factor sources the scopes were calculated on, each once, in the server's order; none when it lists none. */
export function efSourceLabels(result: Pick<Recalculation, "ef_sources_used">): string[] {
  const scopes = result.ef_sources_used?.scopes;
  if (!scopes) return [];
  return [...new Set([...(scopes.scope1 ?? []), ...(scopes.scope2_location ?? []), ...(scopes.scope2_market ?? [])].map((s) => s.label))];
}

/** R-3: the factor source each scope was calculated on, as the workpaper's Summary lists it: "Emission factors, Scope 1".
 *  A scope with nothing counted says "Not calculated". Empty when the server sends no `ef_sources_used`. */
export function efSourceRows(result: Pick<Recalculation, "ef_sources_used">): { label: string; value: string }[] {
  const scopes = result.ef_sources_used?.scopes;
  if (!scopes) return [];
  const names = { scope1: "Scope 1", scope2_location: "Scope 2 location-based", scope2_market: "Scope 2 market-based" } as const;
  return (Object.keys(names) as (keyof typeof names)[]).map((key) => ({
    label: `Emission factors, ${names[key]}`,
    value: (scopes[key] ?? []).map((s) => s.label).join("; ") || "Not calculated",
  }));
}

/** The GWP set in Claire's words ("IPCC AR6"); null while none is accepted. */
export function gwpSetName(result: Pick<Recalculation, "gwp_set">): string | null {
  return result.gwp_set ? `IPCC ${result.gwp_set}` : null;
}

export function gwpLabel(result: Pick<Recalculation, "gwp_set" | "gwp_label">): string {
  return result.gwp_label ?? result.gwp_set ?? "not set";
}

/** "Natural gas · Kent Cannery": the fuel and the facility of a line. */
export const lineName = (line: Pick<CalculationLine, "level2" | "label">): string => `${line.level2} · ${line.label}`;

/** The GWP set the totals are worked on, and each line that is worked on a set of its own. */
export function gwpBasis(result: Pick<Recalculation, "gwp_set" | "gwp_label" | "calculation_lines">): string {
  const own = (result.calculation_lines ?? []).filter((line) => line.gwp_set && line.results && line.gwp_set.id !== line.gwp_set.scope_default);
  return [gwpLabel(result), ...own.map((line) => `IPCC ${line.gwp_set?.id} · ${lineName(line)}`)].join("; ");
}

export interface Rollup {
  version: number;
  gwp_set: string;
  tolerance_pct: number;
  gas_groups: GasGroup[];
  steps: RollupStep[];
  categories: Record<RollupSourceKey, RollupCategory>;
  nodes: Record<string, RollupNode>;
  final_outputs: RollupFinalOutput[];
  /** Each total against the sum of its gases, and each inventory total against its scopes. */
  checks: { key: string; total: number; sum: number; ok: boolean }[];
}

/** The roll-up's structure with no values (GET /v1/reference/recalculation). */
export interface RollupLayout {
  version: number;
  steps: RollupStep[];
  sources: { key: RollupSourceKey; label: string; scope: "scope1" | "scope2"; workbook_row: number; built: boolean;
    gases: GasGroup[] }[];
  nodes: { key: string; step: RollupNode["step"]; label: string; unit: string; kind: RollupNode["kind"];
    scope: RollupNode["scope"]; gas: GasGroup | null; formula: string; terms: string[]; structural_zero: boolean }[];
  final_outputs: { key: string; label: string; workbook_row: number; requirement: "Required" | "Optional";
    node: string; default_measure: "co2e_t" | "mass_t" | null; unit: "t CO2e" | "t" | null;
    unit_settable: boolean }[];
}

/** A vehicle type with CH4/N2O factors: on-road (Tables 3-4) or non-road (Table 5). */
export interface VehicleTypeOption {
  vehicle_type: string;
  fuel_type: string;
  on_road: boolean;
  by_model_year: boolean;
  first_model_year: number | null;
  last_model_year: number | null;
}

/** A reported data point in the GHG Required Data workbook (rows 22-38 and 43-51). */
export interface DataPointOption {
  key: string;
  label: string;
  workbook_row: number;
  unit: string;
  layer: "scope1" | "scope2";
  requirement: "Required" | "Optional";
  check: "recalculated" | "compared_under_fugitive" | "not_recalculated";
}

export interface RecalculationReference {
  dataset: string;
  gwp_sets: string[];
  egrid_subregions: { egrid_subregion: string; name: string }[];
  stationary_fuels: string[];
  mobile_fuels: string[];
  /** Absent from an API that predates vehicle groups. */
  vehicle_types?: VehicleTypeOption[];
  reported_data_points: { key: string; label: string; workbook_row: number; unit: string }[];
  /** Absent from an API that predates the in-scope list. */
  data_points?: DataPointOption[];
  /** Absent from an API that predates the roll-up. */
  rollup_layout?: RollupLayout;
}

const CHECKED_BY: Record<DataPointOption["check"], string> = {
  recalculated: "Recalculated from reviewed evidence",
  compared_under_fugitive: "Compared under fugitive sources",
  not_recalculated: "Not recalculated yet",
};

/** Setup's in-scope rows from the workbook's data points and the engagement's choices. */
export function inScopeFieldsFrom(points: DataPointOption[], outOfScope: string[] | undefined): InScopeField[] {
  const out = new Set(outOfScope ?? []);
  return points.map((p) => ({
    methodologyFieldId: p.key,
    label: p.label,
    layer: p.layer,
    requirementLevel: p.requirement,
    valueOrigin: null,
    inScope: !out.has(p.key),
    completenessStatus: null,
    workbookRow: p.workbook_row,
    checkedBy: CHECKED_BY[p.check],
  }));
}

export function getRecalculation(engagementId: string): Promise<Recalculation> {
  return api<Recalculation>(`/engagements/${encodeURIComponent(engagementId)}/recalculation`);
}

/** Resolve a possible duplicate or overlap, or take the resolution back ("reopen"). A reason is required unless reopening. */
export function resolveQualityFinding(
  engagementId: string,
  findingId: string,
  resolution: QualityResolution,
  reason?: string
): Promise<{ finding_id: string; resolution: QualityResolution; resolved: QualityResolved | null }> {
  return api(`/engagements/${encodeURIComponent(engagementId)}/quality-findings/${encodeURIComponent(findingId)}/resolve`, {
    method: "POST",
    body: resolution === "reopen" ? { resolution } : { resolution, reason },
  });
}

export function getRecalculationReference(): Promise<RecalculationReference> {
  return api<RecalculationReference>("/reference/recalculation");
}

/** The ZIP code ending a US address ("Albany, NY 12207-1234" -> "12207"). A 5-digit number
 *  elsewhere is a street number ("12345 Main St"), never a ZIP code. Same rule as the backend. */
export function zipFromAddress(address: string | null | undefined): string | null {
  const text = (address ?? "").split(/\s+/).filter(Boolean).join(" ");
  const match = /(?<![\d-])(\d{5})(?:-\d{4})?\s*(?:,?\s*(?:USA|U\.S\.A\.|US|United States))?\s*$/i.exec(text);
  return match ? match[1] : null;
}

/** eGRID subregions for a ZIP code (eGRID2023); [] when EPA does not list it. */
export function lookupEgridZip(zip: string): Promise<string[]> {
  return api<{ zip: string; subregions: string[] }>(`/reference/egrid-zip/${encodeURIComponent(zip)}`).then(
    (body) => body.subregions,
    () => []
  );
}

// --- comparison → Verification Results row ---------------------------------------------

const SCOPE2_LOCATION: CategoryKey[] = [
  "purchased_electricity_location_based",
  "purchased_steam_location_based",
  "purchased_heating_location_based",
];

/** Which calculation each reported data point comes from. */
const SOURCES: Record<string, CategoryKey[]> = {
  scope1_total: ["stationary_combustion", "mobile_combustion", "fugitive_refrigerants"],
  scope1_co2: ["stationary_combustion", "mobile_combustion"],
  scope1_ch4: ["stationary_combustion", "mobile_combustion"],
  scope1_n2o: ["stationary_combustion", "mobile_combustion"],
  biogenic_co2: ["stationary_combustion", "mobile_combustion"],
  stationary_combustion_total: ["stationary_combustion"],
  mobile_combustion_total: ["mobile_combustion"],
  fugitive_total: ["fugitive_refrigerants"],
  scope2_location_total: [...SCOPE2_LOCATION],
  scope2_co2: [...SCOPE2_LOCATION],
  scope2_ch4: [...SCOPE2_LOCATION],
  scope2_n2o: [...SCOPE2_LOCATION],
  purchased_electricity_total: ["purchased_electricity_location_based"],
  purchased_steam_total: ["purchased_steam_location_based"],
  purchased_heating_total: ["purchased_heating_location_based"],
  scope2_market_total: ["purchased_electricity_market_based", "purchased_steam_market_based", "purchased_heating_market_based"],
};

const THERMAL_FORMULA =
  "Per facility: gas mass = MMBtu delivered × EF (2025 GHG Emission Factors Hub, Table 7: 66.33 kg CO₂, 1.25 g CH₄, 0.125 g N₂O per MMBtu; " +
  "steam by weight × its heat content). CO₂e = Σ gas mass × GWP.";

const RESIDUAL_FORMULA =
  "Certificate coverage = certificate MWh ÷ consumption (max 100%). Per facility: uncovered MWh × residual mix factor " +
  "(lb/MWh) ÷ 2,204.62. CO₂e = Σ gas mass × GWP.";

const FORMULA: Record<CategoryKey, string> = {
  stationary_combustion:
    "Per fuel: CO₂ = fuel × EF (Eq 1, heat content or carbon content where given); CH₄, N₂O = fuel × EF. " +
    "CO₂e = Σ gas mass × GWP.",
  mobile_combustion:
    "Per fuel: CO₂ = fuel (gal or scf) × EF. CH₄, N₂O need distance by vehicle type and model year (Eq 4) or " +
    "non-road fuel use (Eq 5). CO₂e = Σ gas mass × GWP.",
  fugitive_refrigerants:
    "Per refrigerant (simplified material balance): emissions = (P_N − C_N) + P_S + (C_D − R_D). P_S is " +
    "refrigerant added when servicing; P_N and C_N are refrigerant charged into new equipment and its full charge; " +
    "C_D and R_D are the full charge of retired equipment and what was recovered. CO₂e = mass × GWP (GWP (Global-Warming-Potential) " +
    "Values (August 2024); blends 2025 GHG Emission Factors Hub, Table 12).",
  purchased_electricity_location_based:
    "Per facility: gas mass (t) = MWh × eGRID subregion factor (lb/MWh) ÷ 2,204.62. CO₂e = Σ gas mass × GWP.",
  purchased_electricity_market_based:
    "Certificate coverage = certificate MWh ÷ consumption (max 100%). Per facility: uncovered MWh × eGRID factor " +
    "(lb/MWh) ÷ 2,204.62. CO₂e = Σ gas mass × GWP.",
  purchased_steam_location_based: THERMAL_FORMULA,
  purchased_steam_market_based: `${THERMAL_FORMULA} No supplier factor is read yet, so market-based equals location-based.`,
  purchased_heating_location_based: THERMAL_FORMULA,
  purchased_heating_market_based: `${THERMAL_FORMULA} No supplier factor is read yet, so market-based equals location-based.`,
};

/** The reason a market-based figure with no residual mix factor carries. */
export const FACTOR_NOT_AVAILABLE = "factor_not_available";
export const NO_MARKET_FACTOR =
  "No residual mix factor is available for part of the market-based figure, so there is no market-based total.";

export const FLAG_NOTE: Record<string, string> = {
  no_supplier_factor_market_equals_location:
    "No supplier-specific steam or heat factor is read yet, so market-based uses the EPA factor (same as location-based).",
  fuel_auto_matched: "Fuel matched to the EPA fuel automatically.",
  fuel_chosen_by_reviewer: "EPA fuel chosen by the reviewer.",
  diesel_matched_to_distillate_fuel_oil_no_2: "Stationary diesel treated as Distillate Fuel Oil No. 2.",
  no_service_period: "A bill had no service period, so all of it was counted.",
  no_reporting_period: "The engagement has no reporting period.",
  service_period_reversed: "A bill's service period ends before it starts; all of it was counted.",
  biogenic_co2_reported_separately: "Biomass CO₂ is reported separately as biogenic, not in the total.",
  ch4_n2o_need_vehicle_groups:
    "CH₄ and N₂O are not calculated.",
  ch4_n2o_need_vehicle_data:
    "CH₄ and N₂O are not calculated for some records.",
  model_year_newer_than_table:
    "A vehicle newer than the EPA table's latest model year uses that latest year's factor.",
  model_year_older_than_table:
    "A vehicle older than the EPA table's first model year uses that first year's factor.",
  no_certificates_market_equals_location: "No certificates entered, so market-based equals location-based.",
  no_residual_mix_factor: NO_MARKET_FACTOR,
  grid_region_from_zip: "A facility's eGRID subregion came from its ZIP code (eGRID2023).",
  certificates_exceed_consumption: "Certificates exceed consumption; coverage was capped at 100%.",
  unit_converted: "Quantities were converted to the EPA factor's unit.",
  negative_refrigerant_emissions:
    "A refrigerant's balance is negative (more recovered than the retired equipment held, or new equipment charged " +
    "below its full charge). Check those records.",
};

const SCOPE2 = new Set(["scope2_location_total", "scope2_market_total", "scope2_co2", "scope2_ch4", "scope2_n2o",
  "purchased_electricity_total"]);

/** Two decimals for tonnes and MWh ("243.70"); small gas masses keep their significant digits. */
export function formatNumber(n: number): string {
  if (Math.abs(n) >= 1 || n === 0) return n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return n.toLocaleString("en-US", { maximumSignificantDigits: 4 });
}

/** Inputs and factors as the source states them: no padding, up to four decimals ("1,200", "240.99"). */
function formatQuantity(n: number): string {
  return n.toLocaleString("en-US", { maximumFractionDigits: 4 });
}

function formatPct(n: number): string {
  return `${n > 0 ? "+" : ""}${n.toFixed(2)}%`;
}

function signed(n: number, text: string): string {
  return n > 0 ? `+${text}` : text;
}

function unitLabel(unit: string): string {
  return unit === "t CO2e" ? "tCO₂e" : unit;
}

/** Which document type feeds each category-level data point (for "why is there no number"). */
const DATA_POINT_TYPE: Record<string, string> = {
  stationary_combustion_total: "CT-S1-FUELQTY",
  mobile_combustion_total: "CT-S1-MOBFUEL",
  fugitive_total: "CT-S1-REFRSVC",
  purchased_electricity_total: "CT-S2-ELEC",
  scope2_location_total: "CT-S2-ELEC",
  scope2_market_total: "CT-S2-ELEC",
  purchased_steam_total: "CT-S2-THERMAL",
  purchased_heating_total: "CT-S2-THERMAL",
};

/** The data points with a field of their own on Verification (NeededInputs); a scope's total and its gases have none. */
const CATEGORY_TOTAL = /^(stationary_combustion|mobile_combustion|fugitive|purchased_(electricity|steam|heating|cooling))_total$/;

function outcomeOf(c: RecalcComparison, result?: Recalculation): { outcome: CheckOutcome; reason: string } {
  const tolerance = c.tolerance_pct ?? 5;
  if (c.status === "not_in_scope") {
    return { outcome: "out_of_scope", reason: "Not in scope for this engagement (set in Engagement setup)." };
  }
  if (c.reason === FACTOR_NOT_AVAILABLE) {
    return { outcome: "could_not_check", reason: c.message ?? NO_MARKET_FACTOR };
  }
  if (c.status === "not_recalculated") {
    return {
      outcome: "out_of_scope",
      reason: "Per-gas HFC, PFC and SF6 totals are not compared yet. Refrigerant emissions are recalculated under " +
        "Direct emissions from fugitive sources.",
    };
  }
  if (c.status === "no_evidence") {
    const typeId = DATA_POINT_TYPE[c.key];
    const leftOut = typeId ? (result?.excluded ?? []).filter((e) => e.canonical_type_id === typeId) : [];
    return {
      outcome: "could_not_check",
      reason: leftOut.length
        ? `Every reviewed record for this is left out (${describeLeftOut(leftOut)}), so none are counted.`
        : "No reviewed evidence feeds this data point yet.",
    };
  }
  if (c.inputs_incomplete) {
    return {
      outcome: "could_not_check",
      reason: "Recalculation incomplete: some evidence is awaiting review or an input is missing.",
    };
  }
  if (c.status === "not_reported") {
    return { outcome: "could_not_check", reason: CATEGORY_TOTAL.test(c.key)
      ? "Enter the reported value in the inputs on its row on Verification."
      : "Accept the client's reported total on its summary document in Supporting documents." };
  }
  const pct = c.difference_pct ?? 0;
  return c.status === "within_tolerance"
    ? { outcome: "held", reason: `Within the ±${tolerance}% materiality tolerance.` }
    : { outcome: "exception", reason: `Exceeds the ±${tolerance}% materiality tolerance by ${(Math.abs(pct) - tolerance).toFixed(2)} points.` };
}

/** Which refrigerant records feed each material-balance term. */
const TERM_SERVICE: Record<string, string> = { P_S: "service", P_N: "installation", C_N: "installation",
  C_D: "disposal", R_D: "disposal" };

function sourceOf(category: RecalcCategory, line: RecalcLine, term?: string): string | undefined {
  const input = category.details.inputs?.find((item) => item.fuel === line.key);
  if (!input) return undefined;
  const serviceType = term ? TERM_SERVICE[term.slice(0, 3)] : undefined;
  const region = input.grid_region
    ? ` · subregion ${input.grid_region}${input.grid_region_source?.startsWith("ZIP")
      ? ` from ${input.grid_region_source.split(" (")[0]}`
      : input.grid_region_source ? ` ${input.grid_region_source}` : ""}`
    : "";
  return input.documents
    .filter((doc) => !serviceType || !doc.service_type || doc.service_type === serviceType)
    .map((doc) => doc.record)
    .join(" · ") + region;
}

function workingFor(c: RecalcComparison, result: Recalculation): WorkingSpec | undefined {
  const categories = (SOURCES[c.key] ?? [])
    .map((key) => [key, result.categories[key] ?? null] as const)
    .filter((entry): entry is readonly [CategoryKey, RecalcCategory] => entry[1] !== null);
  if (categories.length === 0) return undefined;

  const inputs: WorkingSpec["inputs"] = [];
  const factors = new Map<string, { label: string; value: string; source: string }>();
  const references = new Set<string>();
  const notes = new Set<string>();

  for (const [, category] of categories) {
    for (const line of category.lines) {
      if (category.category === "fugitive_refrigerants") {
        // Every material-balance term the records gave: "R-410A · P_S (added when servicing)".
        for (const [term, input] of Object.entries(line.steps[0]?.inputs ?? {})) {
          inputs.push({ label: `${line.key} · ${term}`, value: `${formatQuantity(input.value)} ${input.unit}`,
            source: sourceOf(category, line, term) });
        }
      }
      const activity = category.category === "fugitive_refrigerants" ? undefined : Object.values(line.steps[0]?.inputs ?? {})[0];
      if (activity) {
        inputs.push({
          label: line.key,
          value: `${formatQuantity(activity.value)} ${activity.unit}`,
          source: sourceOf(category, line),
        });
      }
      for (const step of line.steps) {
        // A refrigerant's amounts are inputs (listed above) and its GWP is listed once per gas below.
        if (category.category === "fugitive_refrigerants") continue;
        for (const [name, input] of Object.entries(step.inputs)) {
          if (!input.source) continue;
          const label = `${line.key} · ${step.label.replace(/ in metric tons$/, "")}`;
          factors.set(`${label}|${name}`, {
            label: name === "EF" ? label : `${label} · ${name}`,
            value: `${formatQuantity(input.value)} ${input.unit}`,
            source: input.source,
          });
          references.add(input.source.replace(/, row \d+.*$/, ""));
        }
      }
      line.flags.forEach((flag) => FLAG_NOTE[flag] && notes.add(FLAG_NOTE[flag]));
    }
    category.flags.forEach((flag) => FLAG_NOTE[flag] && notes.add(FLAG_NOTE[flag]));
    for (const [gas, gwp] of Object.entries(category.gwp)) {
      factors.set(`GWP|${gas}`, { label: `GWP ${gas} (${category.gwp_set})`, value: String(gwp.value), source: gwp.source });
      if (category.category === "fugitive_refrigerants") references.add(gwp.source.replace(/, row \d+.*$/, ""));
    }
    const coverage = category.details.coverage;
    if (typeof coverage === "number") {
      inputs.push({
        label: "Certificates",
        value: `${formatQuantity(category.details.covered_mwh ?? 0)} of ${formatQuantity(category.details.total_mwh ?? 0)} MWh`,
        source: `${formatQuantity(coverage * 100)}% coverage, applied pro rata to each facility`,
      });
    }
  }

  const unit = unitLabel(c.unit);
  let resultText: string | undefined;
  if (c.recalculated !== null) {
    resultText = `Recalculated ${formatNumber(c.recalculated)} ${unit}`;
    if (c.reported !== null && c.difference !== null) {
      resultText += ` vs reported ${formatNumber(c.reported)} ${unit}: difference ${signed(c.difference, formatNumber(c.difference))} ${unit}`;
      if (c.difference_pct !== null) resultText += ` (${formatPct(c.difference_pct)})`;
      resultText += c.status === "exceeds_tolerance" ? ", exceeds tolerance." : ", within tolerance.";
    } else {
      resultText += ". Reported value not entered yet.";
    }
  }

  return {
    formula: categories
      .map(([key, category]) => (category.details.residual_mix ? RESIDUAL_FORMULA : FORMULA[key]))
      .join(" "),
    inputs,
    factors: Array.from(factors.values()),
    result: resultText,
    references: [
      ...Array.from(references),
      `GHG Required Data workbook, row ${c.workbook_row} (${c.data_point})`,
    ],
    note: notes.size ? Array.from(notes).join(" ") : undefined,
  };
}

export function recalculationRows(result: Recalculation): VerificationRow[] {
  return result.comparisons.map((c) => {
    const layer: ResultLayer = SCOPE2.has(c.key) ? "scope2" : "scope1";
    const { outcome, reason } = outcomeOf(c, result);
    const scopeBasis = c.key === "scope2_market_total" ? "market" : SCOPE2.has(c.key) ? "location" : undefined;
    return {
      dataPointId: `RECALC-${c.key}`,
      methodologyFieldId: c.key,
      label: c.data_point,
      layer,
      scopeBasis,
      reportedValue: c.reported !== null ? formatNumber(c.reported) : "",
      unit: unitLabel(c.unit),
      recomputed: c.recalculated !== null ? formatNumber(c.recalculated) : null,
      recomputeReason: c.recalculated === null
        ? c.reason === FACTOR_NOT_AVAILABLE
          ? "not available"
          : c.status === "not_in_scope"
          ? "not in scope"
          : c.status === "not_recalculated"
          ? "compared under fugitive sources"
          : c.reason === "partial_total"
          ? "not available"
          : DATA_POINT_TYPE[c.key] && (result.excluded ?? []).some((e) => e.canonical_type_id === DATA_POINT_TYPE[c.key])
            ? "its records are left out (see why)"
            : "no reviewed evidence yet"
        : undefined,
      delta: c.difference_pct !== null ? formatPct(c.difference_pct) : null,
      checkOutcome: outcome,
      checkReason: reason,
      working: workingFor(c, result),
    };
  });
}

/** The documents read that are not fully reviewed: "3 more with values awaiting review, 1 more
 *  needing an input". A document with even one value awaiting review counts here, not as
 *  fully reviewed, although its reviewed values already feed the totals; so the two counts
 *  never overlap. Empty when nothing is open, or for results without documents_reviewed. */
export function documentsStillOpen(result: Recalculation): string {
  const reviewed = result.documents_reviewed;
  if (reviewed === undefined) return "";
  const awaiting = new Set(result.awaiting_review.map((a) => a.document_id)).size;
  // Read, nothing awaiting review, but a question about one of its values is open.
  const needInput = Math.max(0, result.documents_considered - reviewed - awaiting);
  const more = reviewed > 0 ? " more" : "";
  return [
    awaiting ? `${awaiting}${more} with values awaiting review` : "",
    needInput ? `${needInput}${more} needing an input` : "",
  ]
    .filter(Boolean)
    .join(", ");
}

/** "1 fully reviewed document (3 more with values awaiting review)": the documents with
 *  nothing open on any record, then the documents read that are still open. Results computed
 *  before documents_reviewed existed keep the old wording. */
export function documentsBasis(result: Recalculation): string {
  const reviewed = result.documents_reviewed;
  if (reviewed === undefined) return `${result.documents_considered} document(s) with reviewed values`;
  const open = documentsStillOpen(result);
  return `${reviewed} fully reviewed ${reviewed === 1 ? "document" : "documents"}` + (open ? ` (${open})` : "");
}

/** Materiality on the headline totals only (Scope 1 + Scope 2 location-based), so nothing is
 *  counted twice. The total is what was reported; where a total was not entered yet, the
 *  recalculated one stands in (and the label says so) rather than shrinking the threshold. */
export function recalculationMateriality(result: Recalculation): MaterialityFigures {
  const headline = result.comparisons.filter(
    (c) =>
      (c.key === "scope1_total" || c.key === "scope2_location_total") &&
      c.status !== "not_in_scope" &&
      (c.reported !== null || c.recalculated !== null)
  );
  const total = headline.reduce((sum, c) => sum + (c.reported ?? c.recalculated ?? 0), 0);
  const allReported = headline.every((c) => c.reported !== null);
  const checked = headline.filter((c) => c.difference !== null && !c.inputs_incomplete);
  const misstatement = checked.reduce((sum, c) => sum + Math.abs(c.difference ?? 0), 0);
  const uncorrected = checked
    .filter((c) => c.status === "exceeds_tolerance")
    .reduce((sum, c) => sum + Math.abs(c.difference ?? 0), 0);
  const open = result.needs_input.length + result.awaiting_review.length;
  return {
    total,
    totalBasis: allReported
      ? "Scope 1 + Scope 2, as reported"
      : "Scope 1 + Scope 2: reported where entered, recalculated otherwise",
    tolerancePct: result.tolerance_pct,
    misstatement,
    uncorrected,
    note:
      `Misstatement is the difference between reported and recalculated Scope 1 and Scope 2 (location-based) ` +
      `totals, from ${documentsBasis(result)}, GWP set ${gwpBasis(result)}. ` +
      (open
        ? `${open} item(s) still need an input or a review, so the conclusion stays provisional.`
        : allReported
          ? "Nothing is waiting on an input or a review."
          : "Enter every reported total to compare them all; until then the threshold uses the recalculated figure."),
  };
}

// --- recalculation → Check coverage ----------------------------------------------------

const TYPE_LABEL: Record<string, string> = {
  "CT-S1-FUELQTY": "stationary fuel",
  "CT-S1-MOBFUEL": "vehicle fuel",
  "CT-S1-REFRSVC": "refrigerant",
  "CT-S2-ELEC": "electricity",
  "CT-S2-THERMAL": "steam, heat or cooling",
};

function awaitingFor(result: Recalculation, typeId: string): string[] {
  return result.awaiting_review.filter((a) => a.canonical_type_id === typeId).map((a) => a.record);
}

/** The documents with records of this type awaiting review, once each. */
function awaitingDocuments(result: Recalculation, typeId: string): string[] {
  return [...new Set(result.awaiting_review.filter((a) => a.canonical_type_id === typeId).map((a) => a.document_id))];
}

function listed(items: string[], max = 3): string {
  const unique = Array.from(new Set(items));
  return unique.length <= max ? unique.join(", ") : `${unique.slice(0, max).join(", ")} and ${unique.length - max} more`;
}

/** The coverage row that says whether the reporting period has both its dates. */
export const REPORTING_PERIOD_RULE_ID = "COV-PERIOD";

/** The coverage row that says whether the client's reported totals are entered. */
export const REPORTED_TOTALS_RULE_ID = "COV-REPORTED";

/** The headline totals the recalculation produced, each with a reported total to compare. */
function headlineTotals(result: Recalculation): RecalcComparison[] {
  return ["scope1_total", "scope2_location_total", "scope2_market_total"]
    .map((key) => result.comparisons.find((c) => c.key === key))
    .filter((c): c is RecalcComparison => !!c && c.status !== "not_in_scope" && c.recalculated !== null);
}

/** The data points whose reported total is not entered yet, as the reported-totals row lists them. */
export function missingReportedTotals(result: Recalculation): string[] {
  return headlineTotals(result)
    .filter((c) => c.reported === null)
    .map((c) => c.data_point);
}

/**
 * Coverage rows that check the method, not the evidence: the reporting period, the GWP
 * basis, the client's reported totals and the reviewer's decisions on documents. Coverage
 * & requests lists them with the rest; the dashboard leaves them out of its evidence
 * figures, so a GWP basis never counts as evidence obtained and a missing end date never
 * counts as a data point missing evidence.
 */
export const METHOD_CHECK_RULE_IDS: readonly string[] = [
  REPORTING_PERIOD_RULE_ID,
  "COV-GWP",
  REPORTED_TOTALS_RULE_ID,
  "COV-DECISIONS",
];

interface ScopeKey {
  /** The data point's key in Setup's in-scope list. */
  dataPoint: string;
  /** The roll-up source, where the reviewer can confirm the company has none. */
  source: RollupSourceKey;
}
const STATIONARY_SCOPE: ScopeKey = { dataPoint: "stationary_combustion_total", source: "stationary_combustion" };
const MOBILE_SCOPE: ScopeKey = { dataPoint: "mobile_combustion_total", source: "mobile_combustion" };
const ELECTRICITY_SCOPE: ScopeKey = { dataPoint: "purchased_electricity_total", source: "purchased_electricity" };
const REFRIGERANT_SCOPE: ScopeKey = { dataPoint: "fugitive_total", source: "fugitive_refrigerants" };

/**
 * A rule with nothing counted for it (no reviewed record, none awaiting review, no choice open).
 * It is not applicable only when Setup takes the data point out of scope or the reviewer
 * confirmed the company has none. Otherwise the evidence is missing: either no documents at all,
 * or every record was left out of the numbers (and the reason is said).
 */
function nothingCounted(
  result: Recalculation,
  scope: ScopeKey,
  noun: string,
  leftOut: { reason: ExcludedReason }[]
): Pick<CoverageRule, "status" | "reason" | "missingBecause"> {
  if (result.comparisons.some((c) => c.key === scope.dataPoint && c.status === "not_in_scope")) {
    return { status: "not_applicable", reason: "Engagement setup marks this data point as not in scope for the engagement." };
  }
  const absent = result.rollup?.categories?.[scope.source];
  if (absent?.status === "confirmed_absent") {
    return {
      status: "not_applicable",
      reason: `The reviewer confirmed the company has none${absent.absent_reason ? `: ${absent.absent_reason}` : "."}`,
    };
  }
  return {
    status: "inputs_missing",
    missingBecause: "no_evidence",
    reason: leftOut.length
      ? `Every ${noun} record is left out (${describeLeftOut(leftOut)}), so none are counted.`
      : `No documents for ${noun} yet.`,
  };
}

/**
 * What the recalculation could and could not check, from its own result: which inputs
 * are present, which are missing and why. Nothing here is a guess about rules that did
 * not run; every row restates something the backend reported.
 */
export function coverageFromRecalculation(result: Recalculation): CoverageRule[] {
  const rules: CoverageRule[] = [];

  const fuelRule = (
    ruleId: string,
    assertion: string,
    category: RecalcCategory | null,
    typeId: string,
    kind: "stationary" | "mobile",
    appliesTo: string[]
  ) => {
    const waiting = awaitingFor(result, typeId);
    const choices = result.needs_input.filter(
      (n) => (n.key ?? "").startsWith(`${kind}:`) || (kind === "mobile" && (n.kind === "mobile" || n.kind === "vehicle_group"))
    );
    if (waiting.length || choices.length) {
      const parts = [
        category ? `Recalculated so far: ${category.lines.map((l) => l.key).join(", ")}` : "",
        waiting.length ? `${count(waiting.length, "record")} awaiting review (${listed(waiting)})` : "",
        choices.length ? choices.map((c) => c.message).join(" ") : "",
      ].filter(Boolean);
      rules.push({
        ruleId,
        assertion,
        appliesTo,
        status: "inputs_missing",
        reason: parts.join(". "),
        missingBecause: waiting.length ? "awaiting_review" : "needs_input",
        awaitingDocumentIds: awaitingDocuments(result, typeId),
      });
    } else if (category) {
      const docs = (category.details.inputs ?? []).reduce((n, i) => n + i.documents.length, 0);
      const vehicles = category.flags.includes("ch4_n2o_need_vehicle_groups")
        ? " CH4 and N2O are not included for every fuel."
        : category.flags.includes("ch4_n2o_need_vehicle_data")
          ? " CH4 and N2O are not calculated for some records."
          : "";
      rules.push({
        ruleId,
        assertion,
        appliesTo,
        status: "inputs_present",
        reason: `${category.lines.map((l) => l.key).join(", ")} from ${count(docs, "reviewed record")}.${vehicles}`,
      });
    } else {
      const leftOut = (result.excluded ?? []).filter((e) => e.canonical_type_id === typeId);
      rules.push({
        ruleId,
        assertion,
        appliesTo,
        ...nothingCounted(result, kind === "stationary" ? STATIONARY_SCOPE : MOBILE_SCOPE, TYPE_LABEL[typeId], leftOut),
      });
    }
  };

  fuelRule(
    "COV-S1-STATIONARY",
    "Fuel burned on site is recalculated from reviewed bills with 2025 GHG Emission Factors Hub, Table 1 factors",
    result.categories.stationary_combustion,
    "CT-S1-FUELQTY",
    "stationary",
    ["Direct emissions from stationary combustion", "Scope 1 (Total)"]
  );
  fuelRule(
    "COV-S1-MOBILE",
    "Vehicle fuel is recalculated from reviewed fuel records with 2025 GHG Emission Factors Hub, Table 2 factors",
    result.categories.mobile_combustion,
    "CT-S1-MOBFUEL",
    "mobile",
    ["Direct emissions from mobile combustion", "Scope 1 (Total)"]
  );

  const regions = result.needs_input.filter((n) => n.kind === "grid_region");
  const elecWaiting = awaitingFor(result, "CT-S2-ELEC");
  const location = result.categories.purchased_electricity_location_based;
  const elecAppliesTo = ["Scope 2 (Total), location-based", "Indirect emissions from purchased electricity"];
  if (regions.length || elecWaiting.length) {
    rules.push({
      ruleId: "COV-S2-LOCATION",
      assertion: "Purchased electricity is recalculated with each facility's eGRID subregion factor (2025 GHG Emission Factors Hub, Table 6)",
      appliesTo: elecAppliesTo,
      status: "inputs_missing",
      missingBecause: elecWaiting.length ? "awaiting_review" : "needs_input",
      awaitingDocumentIds: awaitingDocuments(result, "CT-S2-ELEC"),
      reason: [
        regions.length ? `Grid region not chosen for ${listed(regions.map((r) => r.facility ?? r.key ?? ""))}` : "",
        elecWaiting.length ? `${count(elecWaiting.length, "bill")} awaiting review (${listed(elecWaiting)})` : "",
      ].filter(Boolean).join(". "),
    });
  } else if (location) {
    rules.push({
      ruleId: "COV-S2-LOCATION",
      assertion: "Purchased electricity is recalculated with each facility's eGRID subregion factor (2025 GHG Emission Factors Hub, Table 6)",
      appliesTo: elecAppliesTo,
      status: "inputs_present",
      reason: `${location.lines.length} facilit${location.lines.length === 1 ? "y" : "ies"}: ${location.lines.map((l) => l.key).join(", ")}.`,
    });
  } else {
    rules.push({
      ruleId: "COV-S2-LOCATION",
      assertion: "Purchased electricity is recalculated with each facility's eGRID subregion factor (2025 GHG Emission Factors Hub, Table 6)",
      appliesTo: elecAppliesTo,
      ...nothingCounted(
        result,
        ELECTRICITY_SCOPE,
        TYPE_LABEL["CT-S2-ELEC"],
        (result.excluded ?? []).filter((e) => e.canonical_type_id === "CT-S2-ELEC")
      ),
    });
  }

  const market = result.categories.purchased_electricity_market_based;
  if (market) {
    const noCerts = market.flags.includes("no_certificates_market_equals_location");
    // at a 0% share the total is a true 0 and nothing is missing from it
    const noFactor = market.total_co2e === null && market.flags.includes("no_residual_mix_factor");
    rules.push({
      ruleId: "COV-S2-MARKET",
      assertion: "Market-based Scope 2 applies renewable energy certificates pro rata to each facility",
      appliesTo: ["Scope 2 (Total), market-based"],
      status: noFactor ? "inputs_missing" : "inputs_present",
      reason: noCerts
        ? "No certificates entered, so market-based equals location-based."
        : `${formatQuantity(market.details.covered_mwh ?? 0)} of ${formatQuantity(market.details.total_mwh ?? 0)} MWh covered by certificates.` +
          (noFactor ? ` ${NO_MARKET_FACTOR}` : ""),
    });
  }

  const headline = headlineTotals(result);
  const missingReported = missingReportedTotals(result);
  if (headline.length) {
    rules.push({
      ruleId: REPORTED_TOTALS_RULE_ID,
      assertion: "The client's reported totals are compared with the recalculation at the materiality tolerance",
      appliesTo: headline.map((c) => c.data_point),
      status: missingReported.length ? "inputs_missing" : "inputs_present",
      reason: missingReported.length
        ? `Reported value not entered for ${listed(missingReported)}.`
        : `All entered; tolerance ±${result.tolerance_pct}%.`,
    });
  }

  const setAside = (result.excluded ?? []).filter((e) =>
    ["withdrawn", "duplicate", "superseded"].includes(e.reason)
  );
  if (setAside.length) {
    rules.push({
      ruleId: "COV-DECISIONS",
      assertion: "Documents the reviewer withdrew, marked as duplicates or replaced are left out of the numbers",
      appliesTo: ["All recalculated data points"],
      status: "inputs_present",
      reason: setAside.map((e) => `${e.record} (${EXCLUDED_LABEL[e.reason]})`).join("; ") + ".",
    });
  }
  rules.push({
    ruleId: REPORTING_PERIOD_RULE_ID,
    assertion: "The reporting period has a start and an end date",
    appliesTo: ["All recalculated data points"],
    status: result.reporting_period.start && result.reporting_period.end ? "inputs_present" : "inputs_missing",
    reason:
      result.reporting_period.start && result.reporting_period.end
        ? `${result.reporting_period.start} to ${result.reporting_period.end}.`
        : "Set the reporting period in Engagement setup.",
  });

  rules.push({
    ruleId: "COV-GWP",
    assertion: "CH4, N2O and other gases are converted to CO2e on one documented GWP basis",
    appliesTo: ["All CO2e data points"],
    status: "inputs_present",
    reason: `${gwpLabel(result)}.`,
  });

  rules.push(refrigerantRule(result));

  for (const item of result.not_recalculated) {
    rules.push({
      ruleId: `COV-NOT-${item.replace(/\W+/g, "-").toUpperCase()}`,
      assertion: `Recalculating ${item}`,
      appliesTo: [item],
      status: "out_of_scope",
      reason: "Not built yet.",
    });
  }

  return rules;
}

/** Refrigerants and fire suppression: reviewed service records through the material balance. */
function refrigerantRule(result: Recalculation): CoverageRule {
  const base = {
    ruleId: "COV-S1-FUGITIVE",
    assertion: "Refrigerant and fire-suppression gas emissions are recalculated with the simplified material balance",
    appliesTo: ["Direct emissions from fugitive sources", "Scope 1 (Total)"],
  };
  const category = result.categories.fugitive_refrigerants ?? null;
  const waiting = awaitingFor(result, "CT-S1-REFRSVC");
  const gwps = result.needs_input.filter((n) => n.kind === "refrigerant_gwp");
  const unusedGwps = result.needs_input.filter((n) => n.kind === "refrigerant_gwp_not_used");
  const amounts = result.needs_input.filter((n) => n.kind === "quantity" && /refrigerant|equipment_capacity/.test(n.key ?? ""));
  const unlisted = gwps.filter((g) => g.not_in_reference);
  const otherGwps = gwps.filter((g) => !g.not_in_reference);
  const hcfcs = (result.excluded ?? []).filter((e) => e.reason === "montreal_protocol_gas");
  const others = (result.excluded ?? []).filter((e) => e.reason === "outside_seven_gases");
  const mixed = result.needs_input.filter((n) => n.kind === "refrigerant_record" && !n.document_id);
  const hcfcNote = (hcfcs.length
    ? ` ${hcfcs.length} record(s) of CFCs or HCFCs (${listed(hcfcs.map((e) => e.gas ?? e.record))}) are listed but not counted in Scope 1.`
    : "") + (others.length
    ? ` ${others.length} record(s) of gases outside the seven (${listed(others.map((e) => e.gas ?? e.record))}) are listed but not counted in Scope 1.`
    : "");
  if (waiting.length || gwps.length || amounts.length || unusedGwps.length || mixed.length) {
    return {
      ...base,
      status: "inputs_missing",
      missingBecause: waiting.length ? "awaiting_review" : "needs_input",
      awaitingDocumentIds: awaitingDocuments(result, "CT-S1-REFRSVC"),
      reason: [
        category ? `Recalculated so far: ${category.lines.map((l) => l.key).join(", ")}` : "",
        waiting.length ? `${count(waiting.length, "record")} awaiting review (${listed(waiting)})` : "",
        unlisted.length ? `GWP needed for ${listed(unlisted.map((g) => g.key ?? ""))} (not in GWP (Global-Warming-Potential) Values (August 2024))` : "",
        otherGwps.length ? `GWP needed for ${listed(otherGwps.map((g) => g.key ?? ""))}` : "",
        amounts.length ? amounts.map((a) => a.message).join(" ") : "",
      ].filter(Boolean).join(". ") + "." + [...mixed, ...unusedGwps].map((n) => ` ${n.message}`).join("") + hcfcNote,
    };
  }
  if (category) {
    const docs = (category.details.inputs ?? []).reduce((n, i) => n + i.documents.length, 0);
    return {
      ...base,
      status: "inputs_present",
      reason: `${category.lines.map((l) => l.key).join(", ")} from ${docs} reviewed record(s).${hcfcNote}`,
    };
  }
  const leftOut = (result.excluded ?? []).filter(
    (e) => e.canonical_type_id === "CT-S1-REFRSVC" && e.reason !== "montreal_protocol_gas" && e.reason !== "outside_seven_gases"
  );
  const nothing = nothingCounted(result, REFRIGERANT_SCOPE, "refrigerant", leftOut);
  return { ...base, ...nothing, reason: `${nothing.reason}${hcfcNote}` };
}
