import type { FacilityOption } from "../types";
import type { AcceptedFacilityList, RecalculationSettings } from "../types/engagement";
import { api } from "../../../lib/api";
import type { StoredPlace } from "../utils/sourceAnchor";
import { NO_REASON, type AiExplanation } from "./aiExplanation";

/**
 * Methodology review in the backend (docs/api_contract.md, "Methodology review"). One record
 * per decision field; the catalog, with the allowed values and the editors of each value,
 * comes from the API, so nothing here lists a field or a vocabulary. Who decided and when
 * is recorded by the server: no body below carries a name, a login or a time.
 */

export type MethodologyValue = string | number | boolean | null | string[] | MethodologyValue[] | { [key: string]: MethodologyValue };

export interface FieldPart {
  key: string;
  label: string;
  kind: "text" | "list" | "percent" | "enum" | string;
  allowed?: string[];
  /** The words each allowed value shows as; without them the value itself shows. */
  allowed_labels?: Record<string, string>;
  /** An enum or number the document may not give: the editor offers "Not stated" and sends null. */
  optional?: boolean;
  /** Shown in the editor only when the value already has it (kept apart from the editable fields). */
  show_if_present?: boolean;
}

export interface CatalogField {
  fieldId: string;
  group: string;
  groupLabel: string;
  label: string;
  kind: "text" | "enum" | "entity" | "factor" | "gwp" | "year" | string;
  /** The id of the box the field is drawn in (`boxes[].box`); a reviewer-added row carries its group's box. */
  box?: string;
  /** An enum's values; for gwp `{set, horizon}`; for an entity `{operational_control}`. */
  allowed?: string[] | Record<string, string[]>;
  /** Display names of allowed values, e.g. `{set: {AR5: "..."}}` for gwp. */
  allowedLabels?: Record<string, Record<string, string>>;
  /** The value's editors (entity, factor, gwp), so a blank row can be drawn. */
  parts?: FieldPart[];
  userAdded: boolean;
  /** "Must appear" (true or missing) rows are always on the page; false rows show only once they have a value or were added. */
  required?: boolean;
  /** A multi-select that also takes options of the reviewer's own. */
  free?: boolean;
  /** A short note shown beside the value ("Boundary sentence only"). */
  value_note?: string;
  /** Free text plus a weblink (Process-specific calculations): the value is `{text, url}`, `url` blank when there is no link. */
  link?: boolean;
}

export interface MethodologySourceReference {
  page_number?: number | null;
  sheet_name?: string | null;
  cell_or_range?: string | null;
  text_snippet?: string | null;
  [key: string]: unknown;
}

/** The plain location shown after the file name: "page 4", "Sheet1, B12", or "" when unknown. */
export function sourceLocation(ref: MethodologySuggestion["source_reference"] | undefined): string {
  if (typeof ref === "string") return ref.trim();
  if (!ref || typeof ref !== "object") return "";
  const sheet = typeof ref.sheet_name === "string" ? ref.sheet_name.trim() : "";
  const cell = typeof ref.cell_or_range === "string" ? ref.cell_or_range.trim() : "";
  if (sheet || cell) return [sheet, cell].filter(Boolean).join(", ");
  const page = ref.page_number;
  return typeof page === "number" && Number.isInteger(page) && page > 0 ? `page ${page}` : "";
}

/**
 * The explanation to show for a suggestion: the server's, or (a demo, an older server) one made from the stored
 * suggestion alone: its reason when it has one, its quote and place, and no checks (none are claimed).
 */
export function explanationOf(record: Pick<MethodologyRecord, "suggestion" | "explanation">): AiExplanation | null {
  if (record.explanation) return record.explanation;
  const s = record.suggestion;
  if (!s) return null;
  const sources = s.evidence?.length ? s.evidence : [{ label: "", ...s }];
  const items = sources.map((e) => ({
    label: e.label || null,
    reason: e.reason || null,
    quote: e.quote,
    document_id: e.document_id,
    file_name: e.file_name,
    page: typeof e.source_reference === "object" && e.source_reference ? (e.source_reference.page_number ?? null) : null,
    location: sourceLocation(e.source_reference),
    checks: [],
    implied: [],
  }));
  const reason = items.find((i) => i.reason)?.reason ?? null;
  return { reason, reason_note: reason ? null : NO_REASON, read_at: s.suggested_at, model: s.model, items };
}

/** The quote behind one entry or option of a list suggestion. */
export interface MethodologyEvidence {
  label: string;
  quote: string;
  document_id: string;
  file_name: string;
  source_reference?: MethodologySourceReference | string | null;
  /** True when this quote was cut at 1,000 characters. */
  quote_truncated?: boolean;
  /** The AI's reason for this entry (at most 240 characters); missing on a suggestion saved before reasons were kept. */
  reason?: string;
}

export interface MethodologySuggestion {
  value: MethodologyValue;
  quote: string;
  document_id: string;
  file_name: string;
  /** An object from the backend; an older record may hold a plain string. */
  source_reference: MethodologySourceReference | string | null;
  /** A list suggestion (entries, options): one quote per entry, in the value's order. */
  evidence?: MethodologyEvidence[];
  /** Entries left out because their quotes did not fit the record (the first ones are kept). */
  entries_omitted?: number;
  /** True when the stored quote was cut at 1,000 characters (it was verified whole). */
  quote_truncated?: boolean;
  /** "ai", "rules", "setup" (made from Engagement setup) or "evidence" (made from the supporting documents). */
  origin: string;
  /** With origin "evidence": the documents placed in the category (at most 5) and how many there are in all. */
  documents?: { document_id: string; file_name: string }[];
  documents_total?: number;
  /** With origin "setup" or "evidence": where it came from, in words. */
  from?: string;
  model: string;
  request_id: string;
  suggested_at: string;
  /** The AI's reason (at most 240 characters); missing on a suggestion saved before reasons were kept. */
  reason?: string;
  /** Parts of the documents state different answers (MVP-237): the reviewer chooses. */
  conflicting?: boolean;
  /** "Part 2 says Yes (p. 4); part 7 says No (p. 31)". */
  conflict_note?: string;
  conflicts?: { value: string; quote: string; document_id: string; file_name: string; page: number | null; part: number | null }[];
}

export interface MethodologyDecision {
  status: "pending" | "accepted" | "edited" | "rejected" | string;
  /** null when rejected. */
  value: MethodologyValue;
  reason?: string | null;
  /** True on an edit: while the status is "edited" it waits for Accept and counts for nothing; after Accept the status is "accepted" and this stays true. */
  edited?: true;
  by: { name: string; login: string };
  at: string;
  /** Who accepted it and when (PRO-172). `by` and `at` are the last change, which a Revert moves to whoever reverted;
   *  this stays with the Accept. For a decision saved before it was kept, the read sends it where the history proves it. */
  accepted?: { by: { name: string; login: string }; at: string };
}

/** A line the reviewer must look at before it can be accepted: an emission factor or GWP row (red box). */
export interface MethodologyIssue {
  /** "mismatch" (the statement and the company's workbook disagree) or "not_100_year"; a code this screen does not know still shows `message`. */
  code: "mismatch" | "not_100_year" | string;
  message: string;
  /** True once the reviewer clicked Resolve; the issue opens again when what it compares changes. */
  resolved: boolean;
  resolved_by: { name: string; login: string } | null;
  resolved_at: string | null;
}

/** The words in the red box's heading. */
export const ISSUE_WORD: Record<string, string> = { mismatch: "Mismatch", not_100_year: "Not 100-year" };

/** The issue a line still has open (resolved or none: null). */
export const openIssue = (record: Pick<MethodologyRecord, "issue"> | undefined): MethodologyIssue | null => (record?.issue && !record.issue.resolved ? record.issue : null);

export interface MethodologyRecord {
  fieldId: string;
  /** Emission factor and GWP rows only; null (or missing) when the line has none. */
  issue?: MethodologyIssue | null;
  /** Emission factor rows only: the listed source's full name, when the row's value names one. */
  databaseName?: string | null;
  /** The sources the calculation reads the row's value as: the editor shows them as selected when the row stores none. */
  databaseSources?: { id: string; name: string }[];
  /** Only rows the reviewer added can be removed. */
  userAdded: boolean;
  /** What an empty row reads: not checked yet (no Claude run), not detected (a run found nothing), or it has a value. */
  displayState?: "not_checked" | "not_detected" | "has_value" | string;
  /** False for an optional row that is hidden until it has a value or the reviewer adds it. */
  shown?: boolean;
  suggestion: MethodologySuggestion | null;
  /** Why the AI suggested it, built by the server from the stored suggestion (null with no suggestion). */
  explanation?: AiExplanation | null;
  decision: MethodologyDecision | null;
  history: {
    at: string;
    by: { name: string; login: string };
    action: "accept" | "edit" | "reject" | "revert" | "add_row" | "remove_row" | string;
    to?: unknown;
  }[];
}

/** An entity row. PRO-4: no screen draws one, so none counts as waiting; the server accepts none. */
export const isEntityRow = (fieldId: string): boolean => fieldId.startsWith("entity:");

/**
 * A box is accepted when at least one of its lines is accepted and none waits: no edit, no open suggestion, no open issue.
 * A line with no value does not count either way (the server has nothing to accept on it), nor does an entity row.
 */
export function boxAccepted(records: (MethodologyRecord | undefined)[]): boolean {
  const waits = (r: MethodologyRecord | undefined) => {
    const status = r?.decision?.status ?? "pending";
    return status === "edited" || (status === "pending" && (r?.suggestion != null || r?.decision?.value != null)) || openIssue(r) !== null;
  };
  const drawn = records.filter((r) => !r || !isEntityRow(r.fieldId));
  return drawn.some((r) => r?.decision?.status === "accepted") && !drawn.some(waits);
}

/** The sheet's top level (column A: "Inventory Boundary > Organizational boundary"): a plain heading above the first box
 *  of each section on Methodology review, and the three lines of the Dashboard's Methodology review section. */
export const SECTION_OF: Record<string, string> = {
  boundary: "Inventory Boundary", gases: "Inventory Boundary", scope1: "Inventory Boundary", scope2_location: "Inventory Boundary",
  scope2_market: "Inventory Boundary", biogenic: "Inventory Boundary", exclusions: "Inventory Boundary",
  factors_scope1: "Methods", factors_scope2: "Methods", gwp: "Methods", calculation: "Methods", base_year: "Base year and recalculation",
};

/** The boxes Methodology review draws, each with its fields, in the server's order (the Dashboard reads the same). */
export function methodologyBoxViews(data: MethodologyReviewData | null, showBiogenic: boolean): { box: MethodologyBox; defs: CatalogField[] }[] {
  const records = new Map((data?.fields ?? []).map((r) => [r.fieldId, r]));
  // A server that sends no boxes gets one box per group, so the page still shows.
  const boxList: MethodologyBox[] = data?.boxes.length
    ? data.boxes
    : (data?.groups ?? []).map((g) => ({ box: g.group, label: g.label, fieldIds: [], rowGroups: [], shown: true, notesKey: g.group, requestKey: `box:${g.group}` }));
  return (
    boxList
      .filter((box) => box.shown !== false && (showBiogenic || box.box !== "biogenic"))
      .map((box) => {
        const all = (data?.catalog ?? []).filter((d) => (d.box ?? d.group) === box.box && records.has(d.fieldId) && records.get(d.fieldId)?.shown !== false);
        // The box's fixed fields come in the server's order; rows added or found (entities, factor sources, GWP sets) follow in catalog order.
        const rank = (d: CatalogField) => (box.fieldIds.includes(d.fieldId) ? box.fieldIds.indexOf(d.fieldId) : box.fieldIds.length);
        return { box, defs: box.fieldIds.length ? [...all].sort((x, y) => rank(x) - rank(y)) : all };
      })
      // "Must appear" boxes always draw: the two emission factors boxes hold only rows, so they have none until one is read or added.
      .filter((v) => v.defs.length > 0 || v.box.box === "factors_scope1" || v.box.box === "factors_scope2")
  );
}

/** The Organizational boundary box holds the facility list: true while the saved list waits for the box's Accept. */
export function boundaryListWaits(data: MethodologyReviewData | null, listed: { name?: string }[]): boolean {
  // every facility of an accepted list was removed
  if (listed.length === 0) return Boolean(data?.facilityShares?.emptied);
  return (
    !!data?.facilityShares &&
    (data.facilityList?.state === "pending" || data.facilityShares.state !== "accepted" || listed.some((f) => !String(f?.name ?? "").trim()))
  );
}

export type AiReasonCode = "off" | "not_configured" | "cap_reached" | "no_documents";

export interface AiStatus {
  enabled: boolean;
  /** null when Claude can be asked; a code this screen does not know still shows `reason`. */
  reason_code: AiReasonCode | string | null;
  /** The sentence to show. */
  reason: string | null;
  provider?: string | null;
  model?: string | null;
  /** What Sustentra's AI cost this month. */
  month_spend_usd?: number | null;
  /** What Textract scans cost this month, and how many pages. Both count toward the one limit. */
  scan_spend_usd?: number | null;
  scan_pages?: number | null;
  cap_usd?: number | null;
}

/** Sustentra's AI reading the engagement's summary documents by itself, after an upload (`waiting`: until the batch
 *  is complete; `reading`: the call is made; `skipped`: it did not start, `failed`: it started and did not finish, including a stopped read ("Reading was interrupted"); `reason` says why). */
export interface AutoRead {
  state: "waiting" | "reading" | "skipped" | "failed" | "done";
  file_names: string[];
  reason: string | null;
  /** A finished read (`done`): each document it did not read to the end, with its sentence. */
  not_read?: DocumentRead[];
}

/** One document of a read. `note` ("Read in part: pages 8–12 not read because ...") when the read stopped in it. */
export interface DocumentRead {
  document_id: string;
  file_name: string;
  truncated: boolean;
  not_read?: string;
  note?: string;
}

/** Whether a read is waiting or running now. */
export const autoReadActive = (a: AutoRead | null | undefined): boolean => a?.state === "waiting" || a?.state === "reading";

/** One box of the page, in the order the server sends them (Claire's sheet). */
export interface MethodologyBox {
  box: string;
  label: string;
  fieldIds: string[];
  rowGroups: string[];
  /** False for a scope box that Scopes covered leaves out: the box is not drawn. */
  shown: boolean;
  /** The `target_key` of a `methodology_section` note on the box. */
  notesKey: string;
  /** The `source.fieldKey` of a client request on the whole box (`box:<id>`). */
  requestKey: string;
  /** The box's decisions as this page read them: Undo accept is refused when they have moved since. */
  version?: string;
}

/** Notes filed under a section that is no longer a box (the old combined Scope 2): counts only. */
export interface UnplacedNote {
  notesKey: string;
  notesCount: number;
  latestNoteAt: string | null;
  /** An entity row's note (PRO-4): the line it was filed on, and its name. Absent for a section's note. */
  targetType?: "methodology_field";
  label?: string;
}

/** One facility's share in the Organizational boundary box (PRO-20, the server's `facility_shares.rows`). */
export interface FacilityShareRow {
  facilityId: string;
  /** What it counts at: 100 under either control approach or with no approach; the entered share under Equity Share (null: none entered). */
  sharePct: number | null;
  /** Shown as "Changed from [x]%" until the list is accepted: the approach changed this share. */
  changedFromPct: number | null;
  /** Shown as "Corrected from [x]%": a reviewer changed a share accepted earlier under the same approach. */
  correctedFromPct: number | null;
}

/** The facility share list: the approach that names the column, its rows, and the one Accept's state. */
export interface FacilityShares {
  approach: string | null;
  state: "no_approach" | "pending" | "accepted";
  rows: FacilityShareRow[];
  /** By facility id: the % a facility of the shown list counts at while none is entered (PRO-4; Equity Share only). */
  carried?: Record<string, number>;
  /** Every facility of an accepted list has been removed: the box waits for Accept again. */
  emptied?: boolean;
  /** Of an accepted list: when it was accepted, and by whom (an Accept made before PRO-172 kept no name). */
  acceptedAt?: string;
  acceptedBy?: { name: string; login: string };
}

/** One facility of the company's list, with where the documents name it. One a reviewer added or accepted, which no document
 *  names, has no `source`. */
export type SuggestedFacility = FacilityOption & { source?: { documentId: string; fileName: string; quote: string; reference?: StoredPlace } };

/** The company's facility list as its documents give it (PRO-121). "pending": it waits for the box's Accept. */
export interface FacilityList {
  state: "pending" | "accepted" | "none";
  signature: string;
  facilities: SuggestedFacility[];
  /** Facilities the company lists as out of scope: not in the list. */
  excluded: { name: string }[];
  /** The names (`listKey`) of the company's facilities a reviewer removed: they stay out of the list. */
  removed?: string[];
  /** How many rows could not be read as a facility; while there is one, no facility is left out. */
  unread?: number;
  /** Those rows by file (null: an entry of the exclusions field), each with the text of its first ones. */
  unread_rows?: { file_name: string | null; count: number; rows: string[] }[];
  /** Workbooks that could not be read at all, by file name. */
  unread_documents?: string[];
  /** Of an accepted list: the unreadable workbooks that hold back an updated one. */
  blocked_by?: string[];
}

export interface MethodologyReviewData {
  facilityList?: FacilityList;
  /** The facility share list (PRO-20). Absent on a server that does not send it. */
  facilityShares?: FacilityShares;
  /** The page's boxes, in order. Empty only on a server that does not send them. */
  boxes: MethodologyBox[];
  unplacedNotes: UnplacedNote[];
  /** The automatic read of summary documents, when one is waiting, running or was skipped just now. */
  autoRead?: AutoRead | null;
  fields: MethodologyRecord[];
  catalog: CatalogField[];
  groups: { group: string; label: string }[];
  rowGroups: string[];
  ai: AiStatus;
}

export interface PrefillResult {
  suggested: number;
  dropped: Record<string, number>;
  kept_reviewer_decision: number;
  documents_read: DocumentRead[];
  cost_usd: number;
  model: string | null;
  /** True when nothing changed since the last successful read, so the AI was not asked again. */
  reused?: boolean;
  /** When that last read ran (set with `reused`). */
  read_at?: string;
  /** The read runs on the background reader: `started`, or `joined` (one was already running). The page polls the
   *  marker (`auto_read`) to its end. */
  state?: "started" | "joined";
  auto_read?: AutoRead | null;
}

const base = (engagementId: string) => `/engagements/${encodeURIComponent(engagementId)}/methodology-review`;
const field = (engagementId: string, fieldId: string) => `${base(engagementId)}/${encodeURIComponent(fieldId)}`;

type WireRecord = { field_id: string; user_added?: boolean; display_state?: string; database_name?: string | null; database_sources?: { id: string; name: string }[] } & Omit<
  MethodologyRecord,
  "fieldId" | "userAdded" | "displayState" | "databaseName" | "databaseSources"
>;
type WireBox = { box: string; label: string; field_ids: string[]; row_groups?: string[]; shown: boolean; notes_key: string; request_key: string; version?: string };
type WireUnplaced = { notes_key: string; notes_count: number; latest_note_at?: string | null; target_type?: "methodology_field"; label?: string };
type WireDef = { field_id: string; group_label: string; allowed_labels?: CatalogField["allowedLabels"]; user_added?: boolean } & Omit<
  CatalogField,
  "fieldId" | "groupLabel" | "allowedLabels" | "userAdded"
>;

function readRecord({ field_id, user_added, display_state, database_name, database_sources, ...rest }: WireRecord): MethodologyRecord {
  return { ...rest, fieldId: field_id, userAdded: Boolean(user_added), displayState: display_state, databaseName: database_name, databaseSources: database_sources };
}

function readBox(b: WireBox): MethodologyBox {
  return { box: b.box, label: b.label, fieldIds: b.field_ids, rowGroups: b.row_groups ?? [], shown: b.shown, notesKey: b.notes_key, requestKey: b.request_key, version: b.version };
}

function readDef({ field_id, group_label, allowed_labels, user_added, ...rest }: WireDef): CatalogField {
  return { ...rest, fieldId: field_id, groupLabel: group_label, allowedLabels: allowed_labels, userAdded: Boolean(user_added) };
}

type WireFacilityShares = {
  approach: string | null;
  state: FacilityShares["state"];
  rows: { facility_id: string; share_pct: number | null; changed_from_pct: number | null; corrected_from_pct: number | null }[];
  carried?: Record<string, number>;
  emptied?: boolean;
  accepted_at?: string | null;
  accepted_by_name?: string;
  accepted_by_login?: string;
};

function readFacilityShares(wire: WireFacilityShares): FacilityShares {
  return {
    approach: wire.approach,
    state: wire.state,
    rows: wire.rows.map((r) => ({ facilityId: r.facility_id, sharePct: r.share_pct, changedFromPct: r.changed_from_pct, correctedFromPct: r.corrected_from_pct })),
    ...(wire.carried ? { carried: wire.carried } : {}),
    ...(wire.emptied ? { emptied: true } : {}),
    ...(wire.accepted_at ? { acceptedAt: wire.accepted_at } : {}),
    ...(wire.accepted_by_name ? { acceptedBy: { name: wire.accepted_by_name, login: wire.accepted_by_login ?? "" } } : {}),
  };
}

type WireSource = {
  document_id?: string | null;
  file_name?: string | null;
  quote?: string | null;
  source_reference?: StoredPlace | null;
};
type WireFacilityList = Omit<FacilityList, "facilities"> & { facilities?: (FacilityOption & { source?: WireSource | null })[] };

function readFacilityList(wire: WireFacilityList): FacilityList {
  return {
    ...wire,
    facilities: (wire.facilities ?? []).map(({ source, ...f }) =>
      source?.document_id
        ? {
            ...f,
            source: {
              documentId: source.document_id,
              fileName: source.file_name ?? "",
              quote: source.quote ?? "",
              ...(source.source_reference ? { reference: source.source_reference } : {}),
            },
          }
        : f
    ),
  };
}

/** The facility list after an Accept, the server's record of which list it is, and the engagement it leaves. */
export interface AcceptedFacilities {
  facilities?: FacilityOption[];
  facilityList?: AcceptedFacilityList;
  /** The recalculation inputs as they follow the list: what was saved for a facility goes by its id. */
  recalculation?: RecalculationSettings;
  rev?: string;
  updatedAt?: string;
}

type WireAcceptedShares = WireFacilityShares & { facilities?: FacilityOption[]; accepted_list?: AcceptedFacilityList | null; recalculation?: RecalculationSettings; facilities_rev?: string; updated_at?: string };

function readAcceptedShares(wire: WireAcceptedShares): FacilityShares & AcceptedFacilities {
  return {
    ...readFacilityShares(wire),
    ...(wire.facilities ? { facilities: wire.facilities } : {}),
    ...(wire.accepted_list ? { facilityList: wire.accepted_list } : {}),
    ...(wire.recalculation ? { recalculation: wire.recalculation } : {}),
    rev: wire.facilities_rev,
    updatedAt: wire.updated_at,
  };
}

/** The one Accept for the whole facility list, as the page shows it. A suggested one takes over the facility list (the
 *  answer's `facilities`). A 409 (no approach accepted, a share missing, the server's list is another) throws an ApiError
 *  with the server's sentence. */
export async function acceptFacilityShares(
  engagementId: string,
  shown: { signature: string; facilities: FacilityOption[] }
): Promise<FacilityShares & AcceptedFacilities> {
  return readAcceptedShares(await api<WireAcceptedShares>(`${base(engagementId)}/facility-shares/accept`, { method: "POST", body: shown }));
}

/** The server names a field `field_id`; the screen reads it as `fieldId`, the methodology review's own id (not an extraction field). */
export async function getMethodologyReview(engagementId: string, options?: { background: boolean }): Promise<MethodologyReviewData> {
  const wire = await api<{
    fields: WireRecord[];
    catalog: WireDef[];
    groups: { group: string; label: string }[];
    row_groups: string[];
    ai: AiStatus;
    auto_read?: AutoRead | null;
    boxes?: WireBox[];
    unplaced_notes?: WireUnplaced[];
    facility_shares?: WireFacilityShares;
    facility_list?: WireFacilityList;
  }>(base(engagementId), options);
  return {
    ...(wire.facility_shares ? { facilityShares: readFacilityShares(wire.facility_shares) } : {}),
    ...(wire.facility_list ? { facilityList: readFacilityList(wire.facility_list) } : {}),
    boxes: (wire.boxes ?? []).map(readBox),
    unplacedNotes: (wire.unplaced_notes ?? []).map((n) => ({ notesKey: n.notes_key, notesCount: n.notes_count, latestNoteAt: n.latest_note_at ?? null, ...(n.target_type ? { targetType: n.target_type, label: n.label } : {}) })),
    autoRead: wire.auto_read ?? null, ai: wire.ai, groups: wire.groups, rowGroups: wire.row_groups, catalog: wire.catalog.map(readDef), fields: wire.fields.map(readRecord) };
}

/** The small status the Evidence page polls: is Sustentra's AI reading summary documents by itself? */
export async function getAutoRead(engagementId: string): Promise<AutoRead | null> {
  const wire = await api<{ auto_read?: AutoRead | null }>(`${base(engagementId)}/auto-read`, { share: true, background: true });
  return wire.auto_read ?? null;
}

export const editField = (engagementId: string, fieldId: string, value: MethodologyValue) =>
  api<unknown>(`${field(engagementId, fieldId)}/edit`, { method: "POST", body: { value } });

/** Clears the red box of a line; it does not accept the line. */
export const resolveField = (engagementId: string, fieldId: string) =>
  api<unknown>(`${field(engagementId, fieldId)}/resolve`, { method: "POST", body: {} });

export const rejectField = (engagementId: string, fieldId: string, reason: string) =>
  api<unknown>(`${field(engagementId, fieldId)}/reject`, { method: "POST", body: { reason } });

export const revertField = (engagementId: string, fieldId: string) =>
  api<unknown>(`${field(engagementId, fieldId)}/revert`, { method: "POST", body: {} });

/** `group` is one of the GET's `row_groups`. */
export const addRow = (engagementId: string, group: string) =>
  api<unknown>(`${base(engagementId)}/rows`, { method: "POST", body: { group } });

export const removeRow = (engagementId: string, fieldId: string) =>
  api<unknown>(field(engagementId, fieldId), { method: "DELETE" });

/** "Add an item": show a hidden optional row, ready for a value. The server remembers it. */
export const revealField = (engagementId: string, fieldId: string) =>
  api<unknown>(`${field(engagementId, fieldId)}/reveal`, { method: "POST", body: {} });

export const prefillMethodology = (engagementId: string) =>
  api<PrefillResult>(`${base(engagementId)}/prefill`, { method: "POST", body: {} });

/** Where a methodology source was clicked from: which field, which of its list entries, and the page it cites. */
export interface SourceAt {
  fieldId: string;
  /** The index of the list entry the quote belongs to; null for the suggestion's own quote. */
  entry: number | null;
  page: number | null;
}

/** The cited page of a source reference, or null when it names none. */
export function pageOf(ref: MethodologySuggestion["source_reference"] | undefined): number | null {
  if (!ref || typeof ref !== "object") return null;
  const page = ref.page_number;
  return typeof page === "number" && Number.isInteger(page) && page > 0 ? page : null;
}

export interface PageRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** One quote read from a document, and where the document's own text puts it (nothing when it is not printed there). */
/** A cell, CSV row or line of a file with no pages, as the server numbers them (GET /documents/{id}/content). */
export type QuoteAnchor =
  | { kind: "cell"; sheet: string; cell: string }
  | { kind: "row"; row: number; column: number | null }
  | { kind: "line"; line: number; text: string | null };

export interface QuoteLocation {
  /** A workbook, CSV, Word or text file: where the quote is. Empty or absent for a PDF. */
  anchors?: QuoteAnchor[];
  /** A quote not located in a workbook: the visible sheet and the cell its link names. */
  place?: { sheet: string; cell: string } | null;
  fieldId: string;
  entry: number | null;
  page: number | null;
  located: boolean;
  rects: PageRect[];
}

/** The methodology suggestions read from one document, each located on its PDF page. */
export async function getDocumentLocations(engagementId: string, documentId: string): Promise<QuoteLocation[]> {
  const wire = await api<{ items: { field_id: string; entry: number | null; page: number | null; located: boolean; rects: PageRect[]; anchors?: QuoteAnchor[]; place?: { sheet: string; cell: string } | null }[] }>(
    `${base(engagementId)}/documents/${encodeURIComponent(documentId)}/locations`
  );
  return wire.items.map(({ field_id, ...rest }) => ({ ...rest, fieldId: field_id }));
}

/** A field a whole-box Accept left alone, with the server's sentence for why. */
export interface BoxSkipped {
  fieldId: string;
  label: string;
  code: string;
  reason: string;
}

export interface BoxAcceptResult {
  box: string;
  label: string;
  accepted: string[];
  skipped: BoxSkipped[];
  /** The facility list's Accept, when the Organizational boundary box's Accept made it too. */
  facilities?: (FacilityShares & AcceptedFacilities) | null;
  /** Why the list was not accepted with the box's fields. */
  listRefused?: string | null;
}

type WireSkipped = { field_id: string; label: string; code: string; reason: string };

export const readSkipped = (items: unknown): BoxSkipped[] =>
  Array.isArray(items) ? (items as WireSkipped[]).map((s) => ({ fieldId: s.field_id, label: s.label, code: s.code, reason: s.reason })) : [];

/** Accept every pending field of a box that has something to accept. A 409 (nothing to accept, the box is hidden, someone else is saving)
 *  throws an ApiError whose message is the server's sentence; its `body.detail.skipped` says what was left. */
export async function acceptBox(engagementId: string, box: string, shown?: { signature: string; facilities: FacilityOption[] }): Promise<BoxAcceptResult> {
  const wire = await api<{ box: string; label: string; accepted: string[]; skipped: WireSkipped[]; facility_shares?: WireAcceptedShares | null; list_refused?: string | null }>(`${base(engagementId)}/boxes/${encodeURIComponent(box)}/accept`, { method: "POST", body: shown ?? {} });
  return {
    box: wire.box, label: wire.label, accepted: wire.accepted ?? [], skipped: readSkipped(wire.skipped),
    facilities: wire.facility_shares ? readAcceptedShares(wire.facility_shares) : null,
    listRefused: wire.list_refused ?? null,
  };
}

/** "Undo accept" on a whole box: every field of its latest Accept goes back to what it was just before it, values kept.
 *  A 409 (somebody changed the box since `version` was read) throws an ApiError with the server's sentence. */
export async function undoAcceptBox(engagementId: string, box: string, version: string): Promise<void> {
  await api(`${base(engagementId)}/boxes/${encodeURIComponent(box)}/undo-accept`, { method: "POST", body: { version } });
}

/** The skipped list a 409 carries in `detail`. */
export function skippedOfError(error: unknown): BoxSkipped[] {
  const body = (error as { body?: { detail?: { skipped?: unknown } } } | null)?.body;
  return readSkipped(body?.detail?.skipped);
}

/** One line of a box's edit log, newest first. A whole-box Accept has `scope: "box"` and only `text`. */
export interface BoxHistoryEntry {
  scope: "field" | "box" | string;
  at: string;
  by: { name: string; login: string } | null;
  label: string;
  fromText: string | null;
  toText: string | null;
  text: string;
}

export async function getBoxHistory(engagementId: string, box: string): Promise<BoxHistoryEntry[]> {
  const wire = await api<{ items: { scope: string; at: string; by?: { name: string; login: string } | null; label?: string; from_text?: string | null; to_text?: string | null; text?: string }[] }>(
    `${base(engagementId)}/boxes/${encodeURIComponent(box)}/history`
  );
  return wire.items.map((i) => ({ scope: i.scope, at: i.at, by: i.by ?? null, label: i.label ?? "", fromText: i.from_text ?? null, toText: i.to_text ?? null, text: i.text ?? "" }));
}
