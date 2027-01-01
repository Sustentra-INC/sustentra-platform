/**
 * The step-level calculation trace carried as `trace` on each recalculation line
 * (backend/app/services/calc_trace/model.py; contracts/calculation_trace.schema.json).
 *
 * A trace restates what the calculators already produced, step by step, so one renderer can show any
 * panel. It never feeds a number back into a total. The recalculation response does not carry traces
 * (it is fetched by Results, the dashboard and the Evidence tree): a panel fetches its own line's trace
 * with `getLineTrace` when the line is expanded. Numbers arrive at full precision; display rounding is
 * the renderer's (`TraceColumn.display`). A field the backend has no value for is absent, not null, except
 * where null is the answer (a term's first operator, an operand's or side's value, the line result).
 */

import { api } from "../../../lib/api";

export const TRACE_VERSION = 1;

export type TracePanel =
  | "stationary"
  | "mobile"
  | "fugitive"
  | "purchased_gases"
  | "electricity"
  | "steam"
  | "heat"
  | "cooling";

/** blocked = a required input has no accepted value; partial = some of the line could not be calculated. */
export type TraceState = "complete" | "blocked" | "partial";

export type TraceTag = "detected_from_evidence" | "not_used_for_this_line";

export type TraceSideStatus =
  | "not_reported"
  | "suggested"
  | "accepted"
  | "edited"
  | "rejected"
  | "reference"
  | "derived"
  | "awaiting_review";

export type TraceInputKind =
  | "evidence_sum"
  | "reference"
  | "reviewer_entered"
  | "company_input"
  | "methodology"
  | "constant";

/** "×", "÷", "+", "−" (U+2212). */
export type TraceOpSymbol = "×" | "÷" | "+" | "−";

/** The sign a Step 1 record counts with. */
export type TraceOperator = Extract<TraceOpSymbol, "+" | "−">;

export type TraceSourceKind =
  | "document"
  | "workbook_cell"
  | "reference"
  | "methodology"
  | "entered"
  | "derived";

/** Where a value comes from. `kind` says which of the other fields are present. */
export interface TraceSourceRef {
  kind: TraceSourceKind;
  document_id?: string;
  candidate_id?: string;
  file_name?: string;
  page?: number;
  quote?: string;
  sheet?: string;
  cell?: string;
  dataset?: string;
  table?: string;
  row?: number;
  edition?: string;
  citation?: string;
  field?: string;
  label?: string;
  by?: string;
  at?: string;
  reason?: string;
  from?: string[];
  /** The workbook this value was accepted from was withdrawn, marked a duplicate or replaced since. */
  set_aside?: "withdrawn" | "duplicate" | "superseded";
}

export interface TraceSuggestion {
  origin: "ai";
  value: string | number;
  unit?: string;
  reason: string;
  quote: string;
  source: TraceSourceRef;
  model: string;
  request_id: string;
  suggested_at: string;
}

export interface TraceDecision {
  status: "pending" | "accepted" | "edited" | "rejected";
  value?: string | number | null;
  unit?: string;
  reason?: string;
  document_id?: string;
  /** Set on an edit: typed by a reviewer on the recomputed side, or a company input. */
  kind?: "reviewer_entered" | "company_input";
  by: string;
  at: string;
}

/** A company value judged against the recomputed one (verification.md). In the recomputed unit; `converted_from` is the
 *  number as the company wrote it, present only when a conversion happened (E3). */
export interface TraceComparison {
  recomputed?: number;
  recomputed_unit?: string;
  company?: number;
  difference?: number | null;
  difference_pct?: number | null;
  status?: string;
  tolerance_pct?: number;
  converted_from?: { value: number; unit: string };
}

export interface TraceSide {
  value: number | string | null;
  unit?: string;
  status: TraceSideStatus;
  comparison?: TraceComparison;
  source?: TraceSourceRef;
  suggestion?: TraceSuggestion;
  decision?: TraceDecision;
}

/** One month, delivery, meter, service event or equipment unit of a summed input. */
export interface TraceInputRow {
  id: string;
  label: string;
  company?: TraceSide;
  recomputed?: TraceSide;
  difference?: number;
  /** A stationary Step 1 record's Period / Date, "MM/DD/YY" or "MM/DD/YY – MM/DD/YY"; absent when the record has no date. */
  period?: string;
  /** The record has no accepted date; it still counts. */
  date_missing?: boolean;
  /** Whether the record is added or subtracted at its size: always set on a stationary line. */
  operator?: TraceOperator;
  /** Who switched `operator`, when and why; present only once a reviewer has. */
  operator_decision?: TraceDecision;
}

export interface TraceInput {
  id: string;
  label: string;
  symbol?: string;
  kind: TraceInputKind;
  required_for: string[];
  company?: TraceSide;
  recomputed?: TraceSide;
  /** For non-numeric inputs (grid region): whether the two sides differ. */
  differs?: boolean;
  /** recomputed − company, only when both are numbers in the same unit. */
  difference?: number;
  rows?: TraceInputRow[];
  /** Whether a reviewer can accept or edit the recomputed value for this line (the POST answers 409 otherwise). */
  decidable?: boolean;
  /** Why not, when `decidable` is false (e.g. "the GWP is chosen for the whole engagement on Methodology review"). */
  why_not?: string | null;
  /** A default the line uses where nothing is stated yet, until a reviewer decides the input:
   *  "Default: <value> (<source>) · not confirmed". */
  assumption?: string | null;
  /** Where a reviewer finds the value ("inventory count"): the entry form asks "Its source (…)". */
  source_hint?: string | null;
  /** The value follows a Methodology review decision (E9): drawn in the Methodology purple. */
  depends_on?: MethodologyDependency[];
}

export type MethodologyDependency = "method" | "ef_source" | "gwp_set" | "share";

export interface TraceChoiceOption {
  id: string;
  label: string;
  equation?: string;
  available: boolean;
  why_unavailable?: string;
  detection?: TraceTag;
  required_inputs: string[];
  citation?: TraceSourceRef;
  /** Steam and heat emission factor options: physical counts in location- and market-based; contractual (a
   *  certificate, a green tariff) in market-based only. */
  basis?: "physical" | "contractual" | null;
}

export interface TraceChoice {
  id: string;
  label: string;
  options: TraceChoiceOption[];
  /** The option the recomputed side used. An AI suggestion never sets it. */
  chosen: string;
  /** "company": the default is what the company's workbook shows it used (stationary equations, heat content, Step 2). */
  chosen_by: "default" | "company" | "reviewer";
  /** The choice follows a Methodology review decision (E9): its chosen option is drawn in the Methodology purple. */
  depends_on?: MethodologyDependency[];
  company?: string;
  /** The company value ("hhv.1") to accept before `company` becomes the default. Absent: nothing waits. */
  company_awaits?: string;
  suggestion?: TraceSuggestion;
  decision?: TraceDecision;
}

export interface TraceOperand {
  /** A `TraceColumn.key` of the block. */
  column: string;
  value: number | string | null;
  unit?: string;
  /** Dotted underline: opens `inputs[input_id]`'s source. */
  input_id?: string;
  /** The result of another step or block (no popover). */
  step_ref?: string;
  /** Recomputed row only: recomputed − company, in the recomputed unit. */
  difference?: number;
  differs?: boolean;
  /** Stationary, company row only: the workbook cell the value was read from, or who entered it. */
  source?: TraceSourceRef;
}

export interface TraceTerm {
  /** null on the first term. */
  op: TraceOpSymbol | null;
  operand: TraceOperand;
}

/** `terms` evaluated left to right give `result`. */
export interface TraceOperation {
  terms: TraceTerm[];
  result: TraceOperand;
}

export interface TraceColumn {
  key: string;
  label: string;
  unit?: string;
  is_result: boolean;
  display?: { dp?: number; sig?: number };
  /** The unit to print in place of `unit` (verification.md): "mt" for "t", "mtCO₂e" for "t CO2e". */
  display_unit?: string;
}

/**
 * One box of a step. A stationary line's Results holds, per gas, `results.gas.<gas>.mass` and `.co2e` (the gas's figure
 * × share = its share-adjusted figure), and `results.gas_total`, which adds the share-adjusted CO₂e of the three gases.
 */
export interface TraceBlock {
  id: string;
  label: string;
  /** The name to print in place of `label`, when the server sets one: "Total mtCO₂e of <facility> / <fuel> / Scope 1". */
  display_name?: string;
  tag?: TraceTag;
  /** The choice whose pills are shown above the block. */
  choice_id?: string;
  /** A default the working uses that has no input of its own, shown as a muted tag. A default an input holds is the
   *  input's `assumption` (the single source): the panel draws it on the blocks that read the input. */
  assumption?: string;
  /** Something a reviewer should check about this block's input, shown as a warning: "Capacities differ between records (…)". */
  warning?: string;
  columns: TraceColumn[];
  /** Absent: the company did not report this block ("not reported" row). */
  company?: TraceOperation;
  recomputed?: TraceOperation;
  /** The box's notes thread (comment target `calc_box`), posted exactly as given; null when the box takes no notes. */
  notes_key?: string | null;
  notes_count?: number;
}

export interface TraceStep {
  id: string;
  /** 1 to 4; null for Results. */
  n: 1 | 2 | 3 | 4 | null;
  title: string;
  note?: string;
  blocks: TraceBlock[];
}

export interface TraceBlocking {
  input_id: string;
  message: string;
}

export interface TraceResult {
  unit: "t CO2e";
  display_unit?: string;
  company: number | null;
  recomputed: number | null;
  difference: number | null;
}

/** One company value read from the company's workbook (backend docs/company-column.md); display and review data only. */
export interface CompanyValue {
  id: string;
  level: "line" | "engagement";
  step: string;
  label: string;
  gas?: "CO2" | "CH4" | "N2O";
  status: "not_searched" | "not_found" | "suggested" | "accepted" | "edited" | "rejected";
  value: number | string | null;
  unit: string | null;
  comparison?: { recomputed?: number; company?: number; difference?: number | null; difference_pct?: number | null; status?: string };
  /** An accepted or edited value linked to its workbook cell (absent for a typed value, `entered_by_reviewer`). */
  source?: TraceSourceRef;
  entered_by_reviewer?: boolean;
  /** An activity record's own period: as printed, and its dates (ISO) where the workbook says one period. */
  period?: { text: string; start?: string; end?: string };
  /** An activity record: the Step 1 record for the same period. Absent: it is shown on a row of its own. */
  row_id?: string;
  /** What the locator found; `value` is read from the workbook and is not counted until accepted. */
  suggestion?: { value?: number | string | null; unit?: string | null; source?: TraceSourceRef; [k: string]: unknown };
  decision?: { status: string; by: string; at: string; value?: number | string | null; unit?: string | null; reason?: string | null; document_id?: string; sheet?: string; cell?: string; kind?: string } | null;
}

export interface LineTrace {
  trace_version: typeof TRACE_VERSION;
  line_key: string;
  panel: TracePanel;
  state: TraceState;
  blocking: TraceBlocking[];
  choices: TraceChoice[];
  inputs: Record<string, TraceInput>;
  steps: TraceStep[];
  result: TraceResult;
  method_mismatch: boolean;
  flags: string[];
  /** Stationary lines only: the notes threads of the boxes that are no block of the trace. */
  box_notes?: Record<"method" | "step3", { notes_key: string | null; notes_count: number }>;
  /** Stationary lines only: the company workbook's values for the line. */
  company_values?: CompanyValue[];
  /** Stationary lines only: Step 1 and Step 2 in the unit the documents print, by Step 1 input ("activity.total"). Every
   *  operand stays in the unit the line is worked in. */
  as_printed?: Record<string, PrintedActivity>;
}

export interface PrintedActivity {
  /** "therms", and the server's own name for it ("therm"), sent with an edit. */
  unit: string;
  unit_id: string;
  total: number;
  /** From the printed unit to the line's, or the Step 2 factor a reviewer typed from it. */
  factor: number;
  /** By row id. */
  rows: Record<string, number>;
}

/** GET /engagements/{id}/recalculation/lines/{line_key}/trace. `trace` is null when the line cannot be traced. */
export interface LineTraceResponse {
  line_key: string;
  trace: LineTrace | null;
  /** Present only when the line has decisions. */
  decisions?: LineDecisions;
}

/** What the automatic working gave when a decision was made, or gives now (a choice: the option id). */
export type AutomaticFigure = string | { value?: number | string | null; unit?: string | null; source?: unknown; grid_region?: string | null };

/** A decision the working used (`applied`) or did not (`not_applied`), with why. */
export interface DecisionEntry {
  target: "choice" | "input";
  id: string;
  side: "company" | "recomputed" | "operator" | null;
  status: string;
  /** The value an applied input or operator decision uses. */
  value?: number | string;
  reason?: string;
  message?: string;
  /** On an applied entry the working does not use as it stands: what counts instead ("held: …", or a fugitive line's
   * blocked screening, "Screening is chosen but blocked (…). Counting the simplified material balance (54.11 t) until then."). */
  uses?: string;
  /** Only on a `stale` entry: the automatic value when the decision was made, and now. */
  automatic_then?: AutomaticFigure;
  automatic_now?: AutomaticFigure;
  /** Only on a `stale` factor or GWP of a stationary line: what the reviewer typed, kept and not in use. */
  entered?: { value: number; unit?: string | null };
}

/** A line's decisions: on the trace response and on each recalculation `calculation_lines[]` entry. */
export interface LineDecisions {
  applied: DecisionEntry[];
  not_applied: DecisionEntry[];
}

/** The `code` of a 409 from a decision POST; a 409 without one is a plain change of state. */
export type DecisionRefusal = "mixed_line" | "stale" | "not_decidable" | "no_working" | "not_counted";

export function getLineTrace(engagementId: string, lineKey: string): Promise<LineTraceResponse> {
  return api<LineTraceResponse>(
    `/engagements/${encodeURIComponent(engagementId)}/recalculation/lines/${encodeURIComponent(lineKey)}/trace`,
  );
}

/* ------------------------------------------ reviewer decisions ------------------------------------------ */
/* backend/app/api/calculation_line_review.py. Who acted and when come from the session, never the body. */

export type ChoiceAction = "accept" | "choose" | "reject" | "revert";
export type InputAction = "accept" | "edit" | "reject" | "revert";

export interface ChoiceDecisionBody {
  action: ChoiceAction;
  option_id?: string;
  reason?: string;
}

export interface InputDecisionBody {
  action: InputAction;
  value?: number | string;
  unit?: string;
  reason?: string;
  document_id?: string;
}

const lineBase = (engagementId: string, lineKey: string) =>
  `/engagements/${encodeURIComponent(engagementId)}/calculation-lines/${encodeURIComponent(lineKey)}`;

/** POST .../choices/{choice_id}. 409: the state changed or the option is unavailable; 422: a reason is missing. */
export function decideChoice(engagementId: string, lineKey: string, choiceId: string, body: ChoiceDecisionBody): Promise<unknown> {
  return api(`${lineBase(engagementId, lineKey)}/choices/${encodeURIComponent(choiceId)}`, { method: "POST", body });
}

/**
 * POST .../inputs/{input_id}/{side}. An input's row is "<input>/<row id>": its slash stays a path separator.
 * Side "operator" switches a stationary Step 1 record between + and −: an edit with the operator as `value` and a reason.
 */
export function decideInput(engagementId: string, lineKey: string, inputId: string, side: "company" | "recomputed" | "operator", body: InputDecisionBody): Promise<unknown> {
  const id = inputId.split("/").map(encodeURIComponent).join("/");
  return api(`${lineBase(engagementId, lineKey)}/inputs/${id}/${side}`, { method: "POST", body });
}

/* ------------------------------------------ company workbook ------------------------------------------ */
/* backend/app/api/company_column.py; docs/api-contracts/verification.md (company-workbook). */

export type CompanyValueAction = "accept" | "edit" | "reject" | "revert";

/** POST .../company-workbook/locate answer: what the locator found per line. Nothing is decided by it. */
export interface CompanyWorkbookLocated {
  document_id: string;
  file_name: string | null;
  ai: "off" | "not_needed" | "used" | "limit_reached" | "failed";
  read_in_part: boolean;
  lines: { line_key: string; found: string[]; not_found: string[]; ambiguous: string[] }[];
  engagement: { found?: string[]; not_found?: string[]; ambiguous?: string[] };
}

/** GET .../company-workbook answer: every company value, per line and engagement-wide. */
export interface CompanyWorkbook {
  /** The documents read as the company's inventory workbook: what Read workbook starts on. */
  inventory_workbooks?: string[];
  document_id: string | null;
  located_at: string | null;
  lines: Record<string, CompanyValue[]>;
  engagement: CompanyValue[];
}

export interface CompanyValueDecisionBody {
  /** A line's value; leave out for an engagement-wide one. */
  line_key?: string | null;
  action: CompanyValueAction;
  value?: number | string;
  unit?: string;
  /** edit: link the workbook cell the value sits in. */
  document_id?: string;
  sheet?: string;
  cell?: string;
  /** Required on reject. */
  reason?: string;
}

export interface CompanyValueDecided {
  line_key: string | null;
  id: string;
  seq: number;
  suggestion: unknown;
  decision: CompanyValue["decision"];
  history: unknown[];
  value_history: unknown[];
}

const workbookBase = (engagementId: string) => `/engagements/${encodeURIComponent(engagementId)}/company-workbook`;

const SPREADSHEET_MIME_TYPES = new Set([
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  "application/vnd.ms-excel.sheet.macroenabled.12",
  "application/vnd.ms-excel",
]);

/** Whether a stored file is an Excel workbook: its name ends .xlsx, .xlsm or .xls in any case, or (a file with no
 *  such name) its stored MIME type is a spreadsheet type. Mirrors the backend's own check (ParserService.parser_kind). */
export function isWorkbookFile(fileName: string | null | undefined, mimeType?: string | null): boolean {
  if (/\.(xlsx|xlsm|xls)$/i.test((fileName ?? "").trim())) return true;
  const mime = (mimeType ?? "").split(";", 1)[0].trim().toLowerCase();
  return SPREADSHEET_MIME_TYPES.has(mime);
}

/** The engagement's Excel workbooks (.xlsx, .xlsm, .xls, or a spreadsheet MIME type), from GET /engagements/{id}/documents: what Read workbook can be pointed at. */
export async function listWorkbookDocuments(engagementId: string): Promise<{ document_id: string; file_name: string; excluded?: boolean }[]> {
  const res = await api<{ items?: { document_id: string; file_name: string; mime_type?: string | null; set_aside?: string | null }[] }>(`/engagements/${encodeURIComponent(engagementId)}/documents`);
  return (res?.items ?? [])
    .filter((d) => isWorkbookFile(d.file_name, d.mime_type))
    .map((d) => ({ document_id: d.document_id, file_name: d.file_name, ...(d.set_aside ? { excluded: true } : {}) }));
}

/** POST .../company-workbook/locate. 404/422: not a workbook of this engagement; 409: no stationary lines or category locked. */
export function locateCompanyWorkbook(engagementId: string, documentId: string): Promise<CompanyWorkbookLocated> {
  return api<CompanyWorkbookLocated>(`${workbookBase(engagementId)}/locate`, { method: "POST", body: { document_id: documentId } });
}

/** GET .../company-workbook. */
export function getCompanyWorkbook(engagementId: string): Promise<CompanyWorkbook> {
  return api<CompanyWorkbook>(workbookBase(engagementId));
}

/** POST .../company-workbook/values/{value_id}. 409: not located yet, nothing to accept or already decided; 422: the cell check or the input failed. */
export function decideCompanyValue(engagementId: string, valueId: string, body: CompanyValueDecisionBody): Promise<CompanyValueDecided> {
  return api<CompanyValueDecided>(`${workbookBase(engagementId)}/values/${encodeURIComponent(valueId)}`, { method: "POST", body });
}

/* ------------------------------------------ line history ------------------------------------------ */
/* GET .../calculation-lines/{line_key}/history (backend/app/api/calculation_line_review.py). */

export interface LineHistoryEntry {
  /** ISO time of the move, and the name of who made it. */
  at: string;
  by: string;
  target: "choice" | "input" | "company";
  id: string;
  side: "company" | "recomputed" | "operator" | null;
  /** Counts up from 1 per decided box. */
  seq: number;
  /** "accept" | "edit" | "reject" | "revert" (choosing an option is saved as an "edit"). */
  action: string;
  old_status: string | null;
  old_value: number | string | null;
  old_unit: string | null;
  new_status: string;
  new_value: number | string | null;
  new_unit: string | null;
  reason: string | null;
  /** On a revert: what it went back to. */
  restored?: "previous" | "detected" | "empty";
}

export interface LineHistory {
  line_key: string;
  /** Newest first. Empty when nothing was ever decided on the line. */
  history: LineHistoryEntry[];
}

/** One line's whole decision history, newest first: choices, inputs and company values. */
export function getLineHistory(engagementId: string, lineKey: string): Promise<LineHistory> {
  return api<LineHistory>(`${lineBase(engagementId, lineKey)}/history`);
}
