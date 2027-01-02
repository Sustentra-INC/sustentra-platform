import type { AiExplanation } from "./aiExplanation";
import { api } from "../../../lib/api";
import type { DocumentDecision, EngagementConfig } from "../types";
import type { RecordQualityFlag } from "./recalculation";

/**
 * The Evidence tree and the supporting schedule (backend routes of the calculation-lines work).
 * Every number on these screens is computed by the backend; the frontend only lays it out.
 * Shapes follow the API contract: GET /engagements/{id}/evidence-tree and
 * GET /engagements/{id}/calculation-lines/{line_key}/schedule.
 */

export type AnchorKind = "facility" | "vehicle_group" | "company" | "custom";

export interface CalculationLine {
  key: string;
  scope: string;
  category: string;
  level2: string;
  level2_label: string;
  anchor_kind: AnchorKind;
  anchor_id: string;
  label: string;
  facility_id: string | null;
  created_by_user: boolean;
  /** Reviewer lines only, stamped by the server when the line was added. */
  created_by?: string | null;
  created_at?: string | null;
  /** The creator's name (their login when they have none); null when the user is unknown. */
  created_by_name?: string | null;
  /** The calculation this line feeds; null when none reads it (process, steam…). */
  family?: CalculationFamily | null;
  /** The document type this line holds (id and display name): a document of another type moved here is read again
   *  as this one. Null when no extractor feeds the line (process, contractual). Absent on an older server. */
  read_as_id?: string | null;
  read_as?: string | null;
}

export type CalculationFamily = "stationary" | "mobile" | "electricity" | "fugitive" | "steam";

export interface TreeCounts {
  documents: number;
  values: number;
  accepted: number;
  to_review: number;
  issues: number;
  pct_accepted: number;
}

export interface TreeFacilitySuggestion {
  facility_id: string;
  facility_name: string;
  /** The words, from the file name or the text, that point at the facility. */
  quote: string;
  /** Where the quote is: "the file name", "page 2" or "the text". */
  where: string;
  label: string;
  /** Why the AI suggested it, built by the server from what is stored (reason, quote, checks). */
  explanation?: AiExplanation | null;
}

export interface TreeDocRow {
  document_id: string;
  /** A "Summary documents and workbook" row's Accept (PRO-62); null: not accepted. Absent elsewhere and on an older server. */
  accepted_by_preparer?: { by: string; initials: string; at: string } | null;
  file_name: string;
  period_start: string | null;
  period_end: string | null;
  facility_id: string | null;
  facility_name: string | null;
  /** Why the bill's account or meter number did not place it, e.g. "Account 4417-2290-31 is listed on two facilities". */
  facility_note?: string | null;
  /** Claude's facility suggestion for a bill that names none, while it awaits a decision (the bill is still unplaced). */
  facility_suggestion?: TreeFacilitySuggestion | null;
  processing_status: string;
  detected_type: string | null;
  /** Keys of the other calculation lines this document feeds. */
  also_in: string[];
  values: number;
  accepted: number;
  /** "unknown_line": it was moved to a line that no longer exists, so it sits in Unassigned. */
  flags: string[];
  /** The calculation this row's values feed; null when mixed or when none reads them. */
  value_family?: CalculationFamily | null;
  /** The placement this row stands for, sent as `from` when the row is moved (else the row's line key). */
  placement_from?: string;
  /** A re-read this document's move asked for that has not finished, or failed (kept by the server, so it survives
   *  a reload). Its values count on no line until a read of that type arrives. */
  reread?: { canonical_type_id: string; type_name: string; status: "pending" | "failed"; error: string | null } | null;
  /** Block 1 rows only: the folder the document is in, or null at the top of Block 1. Absent on an older server. */
  folder_id?: string | null;
  /** A Block 1 row of a split document only: the record indexes that sit in Block 1. Its other records are reviewed. */
  summary_record_indexes?: (number | null)[];
  /** Values on this document not decided yet (requests.md, evidence-tree additions). */
  valuesToAccept?: number;
  /** Saved or replaced from a request's reply (requests.md, evidence-tree additions); null otherwise. */
  fromRequest?: TreeFromRequest | null;
  /** A row of `supersededDocuments`: replaced from a request, kept on record where it sat. */
  superseded?: boolean;
  supersededBy?: { document_id: string; file_name: string };
}

/** Where a document came from when a request's reply file was saved or used to replace one (requests.md). */
export interface TreeFromRequest {
  by: string;
  at: string;
  action: "saved" | "replaced";
  askId: string;
  replyId: string;
  fileId: string;
  replacedDocumentId: string | null;
  /** Marked and listed until this user opens it; false on a document saved before that rule. */
  listedUntilOpened?: boolean;
}

/** A folder in Block 1 and how many of its documents the tree shows (the server counts them). */
export interface TreeFolder {
  folder_id: string;
  name: string;
  documents: number;
}

export interface TreeLineNode {
  /** Values marked "needs more evidence": not reviewed yet, so the line can't be signed. Absent on an older server. */
  needsEvidence?: number;
  line: CalculationLine;
  counts: TreeCounts;
  documents: TreeDocRow[];
  /** Values not yet decided on documents that came from requests, rolled up (requests.md): the red dot. */
  pendingFromRequests?: number;
  /** Documents replaced from requests, kept on record where they sat. */
  supersededDocuments?: TreeDocRow[];
}

/** A category's Unassigned folder (key "<category>:general"), exactly as the tree sends it. */
export interface TreeGeneral {
  key: string;
  /** The server's name for it: show this, never a hard-coded one. */
  label: string;
  kind: "general" | "client_uploads";
  /** False: its documents are kept for the category but feed no calculation line. */
  feedsCalculation: boolean;
  counts: TreeCounts;
  documents: TreeDocRow[];
  pendingFromRequests?: number;
  supersededDocuments?: TreeDocRow[];
}

export interface TreeLevel2 {
  /** The fuel's id: it never changes, whatever the fuel is called (it is in every line key under it). */
  level2: string;
  label: string;
  counts: TreeCounts;
  lines: TreeLineNode[];
  pendingFromRequests?: number;
  /** True when every line under it is a reviewer's: only then may it be deleted. Absent on an older server. */
  created_by_user?: boolean;
  created_by?: string | null;
  created_at?: string | null;
  /** The creator's name (their login when they have none); null when the user is unknown. */
  created_by_name?: string | null;
}

export interface TreeCategory {
  category: string;
  label: string;
  counts: TreeCounts;
  level2s: TreeLevel2[];
  pendingFromRequests?: number;
  /** The category's General folder: documents for this category but no one fuel (supporting-documents.md). Its
   *  `key` ("<category>:general") is the placement `to`; never build it. Absent on an older server. */
  general?: TreeGeneral;
  /** Not in scope for this engagement (locked-categories.md): documents still file and read here, but nothing in it
   *  produces numbers. */
  locked?: boolean;
}

export interface TreeScope {
  scope: string;
  label: string;
  counts?: TreeCounts;
  categories: TreeCategory[];
  pendingFromRequests?: number;
}

export interface EvidenceTree {
  /** The engagement's value counts, the one definition for Dashboard, Requests and Findings (PRO-125). */
  value_totals?: { accepted: number; to_review: number };
  blocks: {
    summary: TreeDocRow[];
    summary_counts?: TreeCounts;
    /** The folders of Block 1, one level. Absent on an older server (then Block 1 is flat). */
    summary_folders?: TreeFolder[];
    unassigned: TreeDocRow[];
    unassigned_counts?: TreeCounts;
    supporting: {
      scopes: TreeScope[];
      unassigned: TreeDocRow[];
      /** BE-8: "Uploaded by client", a fixed folder like General. Absent on an older server. */
      client_uploads?: TreeGeneral;
      unassigned_counts?: TreeCounts;
      pendingFromRequests?: number;
      unassigned_pendingFromRequests?: number;
      unassigned_superseded?: TreeDocRow[];
    };
    /** Always 0 (Summary documents carry no values to accept). */
    summary_pendingFromRequests?: number;
    unassigned_pendingFromRequests?: number;
    summary_superseded?: TreeDocRow[];
    unassigned_superseded?: TreeDocRow[];
  };
  /** Vehicle groups from Setup: the anchors a mobile line can sit on. */
  vehicle_groups?: { anchor_id: string; label: string; fuel: string }[];
  /** The anchor id a contractual line uses (its anchor_kind is "company"). */
  anchors_for_contractual?: string;
  /** Set when new summary documents arrived after a line suggestion ran (PRO-97). */
  line_suggestion?: { state: "ask" } | null;
  facilities: { facility_id: string; name: string; address?: string; pendingFromRequests?: number }[];
  lines: CalculationLine[];
  /** Withdrawn, duplicate or superseded documents: filed nowhere. */
  set_aside: {
    document_id: string;
    file_name: string;
    reason: string;
    superseded_by?: { document_id: string; file_name: string };
    /** A duplicate: the document it repeats. `exact` is true when the system found the bytes identical. */
    duplicate_of?: { document_id: string; file_name: string | null; exact: boolean };
    /** The server's sentence for an exact copy, "Exact copy of <file name>". Shown as sent. */
    reason_text?: string;
  }[];
}

export type CoverageStatus = "counted" | "counted_in_part" | "not_reviewed" | "no_document";

export interface LineSchedule {
  line: CalculationLine;
  /** True when the recalculation has this line. Absent on an older server (then treated as true). */
  calculated?: boolean;
  /** Why nothing is calculated: Methodology review chose a GWP set the data cannot calculate. */
  calculation_blocked?: string | null;
  reporting_period: { start: string | null; end: string | null };
  coverage: { month: string; status: CoverageStatus; quantity: number | null; unit: string | null; document_ids: string[]; flags?: string[]; waiting_on?: string[] }[];
  identifiers: { label: string; value: string; documents_with: number; documents_total: number }[];
  values: ScheduleValue[];
  /** Newest first, at most 200; `history_total` is the count before the cap. */
  history: ScheduleHistoryEntry[];
  history_total?: number;
  /** Schedule v2: one row per record, accepted or not. */
  rows: ScheduleRow[];
  /** The ordered column set; Date and Activity quantity first, then only the extras the line has. */
  columns: ScheduleColumn[];
  activity_quantity_note?: string | null;
  /** One row per accepted record (the document's record while its Accept stands), sorted by date. */
  accepted_values?: { columns: string[]; rows: AcceptedValuesRow[] };
  identifier_groups: IdentifierGroup[];
}

export type HistoryAction = "extracted" | "accepted" | "corrected" | "added" | "rejected" | "asked_for_more_evidence";

/** One thing that happened on the line. The page words the sentence; who, when, what and where are fields. */
export interface ScheduleHistoryEntry {
  action: HistoryAction;
  actor_name: string | null;
  /** The person's initials as Setup has them (PRO-76). Absent on an older server. */
  actor_initials?: string;
  at: string | null;
  field: string | null;
  value: string | null;
  unit: string | null;
  file_name: string | null;
  page: number | null;
  /** Values folded into this entry (a bulk accept), or the values extracted by the system entry. */
  count?: number;
  /** Documents the system entry extracted from. */
  documents?: number | null;
  /** Present (true) only when a re-read made this decision void; it is kept in the history. */
  superseded_by_reread?: boolean;
}

export interface AcceptedValuesRow {
  /** "MM/DD/YY" or "MM/DD/YY – MM/DD/YY". */
  period_date: string | null;
  /** The quantity, then the second quantity when there is one. `printed`: as the document prints it, when it is stored in another unit. */
  activity_quantity: { number: number | string | null; unit: string | null; printed?: { number: string; unit: string | null } }[];
  /** A pair has number and unit, a single value has value. */
  other_values: { label: string; number: number | string | null; unit: string | null; value: string | null; printed?: { number: string; unit: string | null } }[];
  description: string | null;
  source: { document_id: string; file_name: string; candidate_id: string | null };
  accepted_by: { name: string; initials?: string; at: string } | null;
}

export interface ScheduleColumn {
  key: string;
  label: string;
  unit_in_cells: boolean;
}

/** Where a value was read: its candidate, and a page (PDF, image) or a sheet and cell (workbook, CSV). */
export interface ValueSource {
  candidate_id?: string | null;
  page?: number | null;
  sheet?: string | null;
  cell?: string | null;
}

export interface ScheduleCell extends ValueSource {
  value: string | number | null;
  unit?: string | null;
}

export interface ScheduleRow {
  record_key: string;
  record_index?: number;
  accepted: boolean;
  /** Absent on an older server; then `accepted` decides. */
  decision?: "not_reviewed" | "rejected" | "needs_more_evidence" | "accepted" | "edited" | "awaiting_other_fields";
  /** Labels of the record's other fields the recalculation still waits on (decision awaiting_other_fields). */
  waiting_on?: string[];
  /** Labels of other fields the reviewer rejected, so the record is not calculated. */
  rejected_fields?: string[];
  /** Present (true) only after a re-read: an earlier decision no longer applies, so the row is unreviewed. */
  reread_changed?: boolean;
  /** Present (true) only after a re-read: an edit or reject carried over but the extracted value changed. */
  value_changed_since_review?: boolean;
  /** `days` is counted by the server; the page never works it out. */
  date: { start: string | null; end: string | null; days: number | null; label: string };
  activity_quantity: { value: number | string | null; unit: string | null } & ValueSource;
  cells: Record<string, ScheduleCell>;
  saved_by: { name: string; initials?: string; at: string | null } | null;
  document_id: string;
  file_name: string;
  page: number | null;
  candidate_id: string | null;
  /** Duplicate and overlap flags on this record; present only on a flagged record (verification.md). */
  quality?: RecordQualityFlag[];
  /** True when the record has no accepted service period. The server decides; the page never works it out. */
  date_missing?: boolean;
  /** B-11: where the record's fuel type came from, when it is not its own decided value. */
  fuel_type_source?: FuelTypeSource;
  /** B-11: `fuel_type_differs_from_line` when the document's own fuel is not the line's. */
  fuel_type_flags?: string[];
}

/** B-11 (changelog): the line's single fuel (`source` "line"), or the document's own value that names another fuel. */
export interface FuelTypeSource {
  source: "line" | "document";
  label: string | null;
  line_key: string;
  fuel: string | null;
  placed_by: string | null;
  placed_at: string | null;
}

export interface IdentifierDocument {
  document_id: string;
  file_name: string;
  matched_by?: string;
  /** Claude read this value and no reviewer has decided it yet (identifiers only; they never feed a number). */
  read_by_claude?: boolean;
}

export interface IdentifierGroup {
  label: string;
  values: { value: string; documents: IdentifierDocument[] }[];
  not_found: IdentifierDocument[];
  documents_with: number;
  documents_total: number;
  /** Facility only: how the match was made. */
  matched_by?: string[];
}

export interface ScheduleValue {
  service_period_start: string;
  service_period_end: string;
  days: number;
  quantity: number;
  unit: string;
  document_id: string;
  file_name: string;
  page: number | null;
  candidate_id: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision: string | null;
  fuel_type_source?: FuelTypeSource;
  fuel_type_flags?: string[];
}

/** One entry of the engagement setting `evidenceLines`: the lines a reviewer added. The server
 *  derives `key` and `level2` from the other parts, so a new line leaves them out. */
export interface EvidenceLineSetting {
  key?: string;
  scope?: string;
  category: string;
  level2?: string;
  level2_label: string;
  anchor_kind: AnchorKind;
  anchor_id: string;
  label: string;
  /** Set by the server and sent back unchanged; the server ignores what a client puts here. */
  created_by?: string;
  created_at?: string;
}

/** One move of one placement, applied in order to the document's default placements. */
export interface Placement {
  from: string;
  to: string;
}

export const BLOCK_SUMMARY = "block:summary";
export const BLOCK_UNASSIGNED = "block:unassigned";
export const SUPPORTING_UNASSIGNED = "supporting:unassigned";

/** The Evidence page's two tabs: Block 1 for reference, and Block 3. Block 2 (unassigned) shows on both. */
export type EvidenceTab = "summary" | "supporting";

/** Where each document sits in the tree: Block 1 ("summary"), Block 2 ("unassigned") or Block 3 ("supporting").
 *  One helper for "is this document in Block 1": placement decides it, never the document's type. "summary" only when
 *  all of it is there: a split document is where its other records are. */
export function placementOfDocuments(tree: EvidenceTree): Map<string, "summary" | "unassigned" | "supporting"> {
  const where = new Map<string, "summary" | "unassigned" | "supporting">();
  for (const d of tree.blocks.supporting.unassigned) where.set(d.document_id, "supporting");
  for (const s of tree.blocks.supporting.scopes)
    for (const c of s.categories)
      for (const l2 of c.level2s) for (const n of l2.lines) for (const d of n.documents) where.set(d.document_id, "supporting");
  for (const d of tree.blocks.unassigned) where.set(d.document_id, "unassigned");
  for (const d of tree.blocks.summary) {
    if (!d.summary_record_indexes) where.set(d.document_id, "summary");
    else if (!where.has(d.document_id)) where.set(d.document_id, "supporting"); // the rest is in a General or client uploads
  }
  return where;
}

/** The split documents' records that sit in Block 1, by document id. */
export function summaryRecordsOfDocuments(tree: EvidenceTree): Map<string, ReadonlySet<number | null>> {
  return new Map(tree.blocks.summary.flatMap((d) => (d.summary_record_indexes ? [[d.document_id, new Set(d.summary_record_indexes)] as const] : [])));
}

/** Block 1 is reference only, record by record: whether this value is one the server neither counts nor accepts. */
export function isReferenceValue(
  value: { documentId: string; recordIndex?: number | null },
  where: ReturnType<typeof placementOfDocuments> | null,
  records: ReturnType<typeof summaryRecordsOfDocuments> | null
): boolean {
  return where?.get(value.documentId) === "summary" || Boolean(records?.get(value.documentId)?.has(value.recordIndex ?? null));
}

/** Every row of the tree (each document once), and every superseded row. */
function treeRows(tree: EvidenceTree): { rows: TreeDocRow[]; superseded: TreeDocRow[] } {
  const rows: TreeDocRow[] = [...tree.blocks.summary, ...tree.blocks.unassigned, ...tree.blocks.supporting.unassigned];
  const superseded: TreeDocRow[] = [
    ...(tree.blocks.summary_superseded ?? []),
    ...(tree.blocks.unassigned_superseded ?? []),
    ...(tree.blocks.supporting.unassigned_superseded ?? []),
  ];
  for (const s of tree.blocks.supporting.scopes)
    for (const c of s.categories) {
      for (const l2 of c.level2s)
        for (const n of l2.lines) {
          rows.push(...n.documents);
          superseded.push(...(n.supersededDocuments ?? []));
        }
      rows.push(...(c.general?.documents ?? []));
      superseded.push(...(c.general?.supersededDocuments ?? []));
    }
  rows.push(...(tree.blocks.supporting.client_uploads?.documents ?? []));
  superseded.push(...(tree.blocks.supporting.client_uploads?.supersededDocuments ?? []));
  const once = (list: TreeDocRow[]) => [...new Map(list.map((d) => [d.document_id, d])).values()];
  return { rows: once(rows), superseded: once(superseded) };
}

/** What the tree says about documents from requests (requests.md, evidence-tree additions), for the screens that
 *  list documents outside the tree: each document's `fromRequest` and `valuesToAccept`, and the superseded rows. */
export interface RequestRows {
  /** By document id: every row the tree has (with its `fromRequest`, `valuesToAccept`, `values`). */
  rows: ReadonlyMap<string, TreeDocRow>;
  /** Replaced documents kept on record, each with `supersededBy`. */
  superseded: TreeDocRow[];
}

export function requestRowsOf(tree: EvidenceTree): RequestRows {
  const { rows, superseded } = treeRows(tree);
  return { rows: new Map(rows.map((d) => [d.document_id, d])), superseded };
}

/** A from-request document whose row stands out: its values still wait (then with "N values to accept" and Review
 *  values), or it is listed until opened and this user has not opened it. `opened` is the arrivals answer's list;
 *  while it is unknown, only waiting values mark a row. */
export const waitingFromRequest = (
  row: TreeDocRow | undefined | null,
  opened?: readonly string[]
): row is TreeDocRow & { fromRequest: TreeFromRequest } =>
  Boolean(row?.fromRequest) && ((row?.valuesToAccept ?? 0) > 0 || (Boolean(row!.fromRequest!.listedUntilOpened) && opened !== undefined && !opened.includes(row!.document_id)));

/** A General folder placement ("<category>:general"). The demo's older "general:<scope>:<category>" is read too. */
export const isGeneralKey = (key: string) => key.startsWith("general:") || key.endsWith(":general");

/** The tree; with a facility, only what belongs to it, recounted by the server. */
export function getEvidenceTree(engagementId: string, facilityId?: string | null): Promise<EvidenceTree> {
  const query = facilityId ? `?facility_id=${encodeURIComponent(facilityId)}` : "";
  return api<EvidenceTree>(`/engagements/${encodeURIComponent(engagementId)}/evidence-tree${query}`, { share: true });
}

export function getLineSchedule(engagementId: string, lineKey: string): Promise<LineSchedule> {
  return api<LineSchedule>(
    `/engagements/${encodeURIComponent(engagementId)}/calculation-lines/${encodeURIComponent(lineKey)}/schedule`
  );
}

/** Whether a saved `evidenceLines` entry is the line the tree shows. The server fills in every key. */
export function isSameLine(entry: EvidenceLineSetting, line: CalculationLine): boolean {
  return entry.key === line.key;
}

/** What to call a line: its label, with the fuel in front unless the label already names it. */
export function lineTitle(line: CalculationLine): string {
  return line.label.toLowerCase().includes(line.level2_label.toLowerCase()) ? line.label : `${line.level2_label} · ${line.label}`;
}

/** The line's name on Supporting documents: a contractual instrument's line has no Level 3 there, so it is its
 *  instrument type alone. */
export const treeLineTitle = (line: CalculationLine): string =>
  line.category === "contractual" && line.anchor_kind === "company" ? line.level2_label : lineTitle(line);

/** What a line action answers: the engagement's reviewer lines as they now stand (the client keeps
 *  them, so a later Setup save sends the same list), plus the line or the count the action concerns. */
export interface LineAnswer {
  evidenceLines: EvidenceLineSetting[];
  line?: EvidenceLineSetting;
  documents_moved?: number;
  /** A delete answers with the saved payload of every document it changed (the set-aside ones too). */
  documents?: Record<string, DocumentDecision>;
}

const lines = (engagementId: string) => `/engagements/${encodeURIComponent(engagementId)}/evidence-lines`;

/** Adds a line. The server builds its key and records who added it; 422 says what is wrong with it. */
export function createEvidenceLine(engagementId: string, entry: EvidenceLineSetting): Promise<LineAnswer> {
  const { key: _key, scope: _scope, level2: _level2, created_by: _by, created_at: _at, ...fields } = entry;
  void [_key, _scope, _level2, _by, _at];
  // The server makes the id of a line the reviewer names, and refuses one sent with it.
  const body = fields.anchor_kind === "custom" ? { ...fields, anchor_id: undefined } : fields;
  return api<LineAnswer>(lines(engagementId), { method: "POST", body });
}

/** Asks Sustentra's AI to suggest the calculation lines again (PRO-97). The run is in the background. */
export function suggestEvidenceLines(engagementId: string): Promise<{ state: "started" | "joined" }> {
  return api(`${lines(engagementId)}/suggest`, { method: "POST" });
}

/** "Not now": the question is not asked again until another summary document arrives. */
export function dismissLineSuggestion(engagementId: string): Promise<{ line_suggestion: null }> {
  return api(`${lines(engagementId)}/suggest/dismiss`, { method: "POST" });
}

export function renameEvidenceLine(engagementId: string, lineKey: string, label: string): Promise<LineAnswer> {
  return api<LineAnswer>(`${lines(engagementId)}/${encodeURIComponent(lineKey)}`, { method: "PATCH", body: { label } });
}

/** Deletes a line; its documents move to Unassigned supporting evidence (the count comes back). */
export function deleteEvidenceLine(engagementId: string, lineKey: string): Promise<LineAnswer> {
  return api<LineAnswer>(`${lines(engagementId)}/${encodeURIComponent(lineKey)}`, { method: "DELETE" });
}

/** What a fuel (Level 2) action answers: a delete moves documents, which come back whole as saved. */
export interface FuelAnswer {
  evidenceLines?: EvidenceLineSetting[];
  /** The renamed fuels as they now stand (the client keeps them, as it keeps the lines). */
  evidenceLevel2Names?: NonNullable<EngagementConfig["evidenceLevel2Names"]>;
  level2?: { category: string; level2: string; label: string };
  documents_moved?: number;
  documents?: Record<string, DocumentDecision>;
}

const fuel = (engagementId: string, category: string, level2: string) =>
  `/engagements/${encodeURIComponent(engagementId)}/evidence-fuels/${encodeURIComponent(category)}/${encodeURIComponent(level2)}`;

/** Renames a fuel. Its id stays, so the documents, lines and decisions under it stay attached. 409 when the
 *  category already has a fuel of that name. */
export function renameEvidenceFuel(engagementId: string, category: string, level2: string, name: string): Promise<FuelAnswer> {
  return api<FuelAnswer>(fuel(engagementId, category, level2), { method: "PATCH", body: { name } });
}

/** Deletes a fuel the reviewers made, with its lines; the documents move to Unassigned supporting evidence. */
export function deleteEvidenceFuel(engagementId: string, category: string, level2: string): Promise<FuelAnswer> {
  return api<FuelAnswer>(fuel(engagementId, category, level2), { method: "DELETE" });
}

/** One entry of the engagement setting `evidenceFolders`; the server makes the id and records who added it. */
export interface EvidenceFolderSetting {
  id: string;
  name: string;
  created_by?: string;
  created_at?: string;
}

/** What a folder action answers: the engagement's folders as they now stand, plus the folder or the count. */
export interface FolderAnswer {
  evidenceFolders: EvidenceFolderSetting[];
  folder?: EvidenceFolderSetting;
  documents_moved?: number;
  /** A delete answers with the saved payload of every document that left the folder. */
  documents?: Record<string, DocumentDecision>;
}

const folders = (engagementId: string) => `/engagements/${encodeURIComponent(engagementId)}/evidence-folders`;

/** Adds a folder to Block 1. 422 says what is wrong with the name; 409 when the name is taken. */
export function createEvidenceFolder(engagementId: string, name: string): Promise<FolderAnswer> {
  return api<FolderAnswer>(folders(engagementId), { method: "POST", body: { name } });
}

export function renameEvidenceFolder(engagementId: string, folderId: string, name: string): Promise<FolderAnswer> {
  return api<FolderAnswer>(`${folders(engagementId)}/${encodeURIComponent(folderId)}`, { method: "PATCH", body: { name } });
}

/** Deletes a folder; its documents go to the top of Block 1 (the count comes back). */
export function deleteEvidenceFolder(engagementId: string, folderId: string): Promise<FolderAnswer> {
  return api<FolderAnswer>(`${folders(engagementId)}/${encodeURIComponent(folderId)}`, { method: "DELETE" });
}

/** Puts a Block 1 document in a folder, or out of it (null: the top of Block 1). Answers the saved payload. */
export function setDocumentFolder(
  engagementId: string,
  documentId: string,
  folderId: string | null
): Promise<{ document_id: string; payload: DocumentDecision }> {
  return api(`/engagements/${encodeURIComponent(engagementId)}/documents/${encodeURIComponent(documentId)}/folder`, {
    method: "POST",
    body: { folder_id: folderId },
  });
}

/** The read a move asks for: the document read again as the type of the line it was moved onto. */
export interface RereadRequest {
  canonical_type_id: string;
  type_name: string;
}

/** Moves one placement of a document. 409 when another tab moved it first. Answers the saved payload, and `reread`
 *  when the document is of another type than the line it was moved onto: the client then asks the extraction queue
 *  to read it as that type (`requestRead`). */
export function moveEvidenceDocument(
  engagementId: string,
  documentId: string,
  move: Placement,
  /** A document that is also on other places must say: "reread" reads it again as the line's type (taking it off
   *  those places), "move_only" moves just this placement and leaves its type alone. */
  reread?: RereadChoice
): Promise<{ document_id: string; payload: DocumentDecision; reread?: RereadRequest | null }> {
  return api(`/engagements/${encodeURIComponent(engagementId)}/documents/${encodeURIComponent(documentId)}/placements`, {
    method: "POST",
    body: reread ? { ...move, reread } : move,
  });
}

export type RereadChoice = "reread" | "move_only";

/** Keeps on the server what became of the read a move asked for: `failed` with the reason (the document stays out of
 *  the calculation), `pending` to try again, `done` when the wait is over. */
export function setRereadState(
  engagementId: string,
  documentId: string,
  state: "pending" | "failed" | "done",
  error?: string
): Promise<{ document_id: string; payload: DocumentDecision }> {
  return api(`/engagements/${encodeURIComponent(engagementId)}/documents/${encodeURIComponent(documentId)}/reread-state`, {
    method: "POST",
    body: error ? { state, error } : { state },
  });
}

/** The reviewer places a document on a Setup facility (their own decision, audited); answers the saved payload. */
export function setDocumentFacility(
  engagementId: string,
  documentId: string,
  facilityId: string,
  /** The facility the page believes the document is on now (null: none): the server refuses (409) when another
   *  reviewer decided meanwhile, instead of overwriting their choice. */
  expectedFacilityId: string | null
): Promise<{ document_id: string; payload: DocumentDecision }> {
  return api(`/engagements/${encodeURIComponent(engagementId)}/documents/${encodeURIComponent(documentId)}/facility`, {
    method: "POST",
    body: { facility_id: facilityId, expected_facility_id: expectedFacilityId },
  });
}

/** One change recorded by the server on the Evidence page. */
export interface EvidenceActivityItem {
  id: string;
  event_type:
    | "evidence_line_created"
    | "evidence_line_renamed"
    | "evidence_line_deleted"
    | "evidence_level2_renamed"
    | "evidence_level2_deleted"
    | "evidence_document_moved"
    | "evidence_document_facility_set"
    | "evidence_folder_created"
    | "evidence_folder_renamed"
    | "evidence_folder_deleted"
    | "evidence_document_folder_set";
  at: string;
  actor_name: string | null;
  line_key?: string;
  label?: string;
  level2_label?: string;
  old_label?: string;
  new_label?: string;
  documents_moved?: number;
  /** A fuel's delete: how many lines went with it. */
  lines_deleted?: number;
  document_id?: string;
  from_label?: string;
  to_label?: string;
  facility_id?: string;
  facility_name?: string;
  /** The move had the document read again as this type (display name). */
  reread_as_label?: string;
  /** "reread" or "move_only": what the reviewer chose for a document that is also on other places. */
  reread_choice?: "reread" | "move_only";
  folder_id?: string | null;
  folder_name?: string;
  /** The reviewer took Claude's suggestion. */
  suggested?: boolean;
}

/** One page (100 at most) of the Evidence changes on the engagement, newest first. `next_cursor` is null on the last. */
export function getEvidenceActivity(
  engagementId: string,
  cursor?: string | null
): Promise<{ items: EvidenceActivityItem[]; next_cursor: string | null }> {
  const query = cursor ? `?limit=100&cursor=${encodeURIComponent(cursor)}` : "?limit=100";
  return api(`/engagements/${encodeURIComponent(engagementId)}/evidence-activity${query}`);
}
