/**
 * The document record's API (docs/api-contracts/supporting-documents.md, "Document record"): the one place the panel
 * talks to it. Shapes are the server's own; `recordForm.ts` turns a record into what the boxes show and back.
 */
import { api, ApiError } from "../../../lib/api";
import { answered } from "./afterLeaving";
import type { AddedValueLocation } from "../api/addedValues";

export type RecordLocation = AddedValueLocation;

export type OtherValueType =
  | "heat_content"
  | "carbon_content"
  | "distance"
  | "vehicle_type"
  | "model_year"
  | "other_value"
  | "other_value_unit";

export interface RecordPair {
  number: number | string | null;
  unit: string | null;
  number_location: RecordLocation | null;
  unit_location: RecordLocation | null;
}

export interface RecordOtherValue {
  id: string;
  type: OtherValueType;
  label: string | null;
  number: number | string | null;
  unit: string | null;
  value: string | null;
  number_location: RecordLocation | null;
  unit_location: RecordLocation | null;
  location: RecordLocation | null;
}

export interface RecordReference {
  id: string;
  label: string | null;
  value: string | null;
  location: RecordLocation | null;
}

export interface DocumentRecord {
  /** The document's Level 2 ("Natural gas"); always null when `fields.level2` is false (Scope 2). */
  fuel: string | null;
  date_kind: "period" | "date";
  period_start: string | null;
  period_end: string | null;
  date: string | null;
  fuel_location: RecordLocation | null;
  period_location: RecordLocation | null;
  date_location: RecordLocation | null;
  quantity: RecordPair;
  quantity_second: RecordPair | null;
  other_values: RecordOtherValue[];
  description: string | null;
  reference: RecordReference[];
  /** On a save: the answer's `second_in_main` of the boxes these figures were typed in. */
  second_in_main?: boolean;
}

export interface AddValueOption {
  type: "quantity_second" | OtherValueType;
  label: string;
  has_unit: boolean;
}

/** A unit the calculation reads, in its standard spelling, with the other ways it is written. */
export interface UnitWord {
  unit: string;
  names: string[];
}

/** What the document prints for a stored figure of the record: "43,067" therms for 4306.7 MMBtu. */
export interface PrintedFigure {
  field: "quantity" | "heat_content";
  number: number;
  unit: string;
  printed_number: string;
  /** Null: the document prints the number and nothing on it says its unit. */
  printed_unit: string | null;
}

/** The total the document's table prints under the figures the record adds up. */
export interface PrintedTotal {
  field: "quantity" | "quantity_second";
  number: string;
  /** The figures added up, as printed. */
  sum: string;
  unit: string;
  matches: boolean;
  place: {
    page_number: number | null;
    sheet_name: string | null;
    cell_or_range: string | null;
    bounding_box: { x: number; y: number; width: number; height: number } | null;
    parser_block_ids: string[] | null;
  };
}

/** The document's category as the boxes render it. */
export interface RecordFields {
  category: string;
  quantity_label: string;
  quantity_second_label: string;
  add_a_value: AddValueOption[];
  reference_labels: string[];
  level2: boolean;
  /** The units a quantity and a heat content can be in. */
  units?: { quantity: UnitWord[]; heat_content: { energy: UnitWord[]; per: UnitWord[] } };
}

export interface RecordAnswer {
  document_id: string;
  record: DocumentRecord;
  /** A bill with two quantities: the main box (`record.quantity`) holds the read's second one, the one that counts. */
  second_in_main?: boolean;
  accepted: { by: string; initials?: string; at: string } | null;
  /** No Accept of the record, but each value one would write was already accepted as shown: the panel reads as accepted. */
  accepted_by_values?: { by: string; initials?: string; at: string } | null;
  /** An Accept can be taken back: the record is accepted, or an earlier Accept that no longer holds is still kept. */
  can_undo_accept: boolean;
  /** The read's records counted inside the accepted total. */
  counted_in_total: number[];
  /** The document's records this record does not hold: it is then the first one's own values, and these are reviewed one by one. */
  other_records: number[];
  /** Why the quantity is empty, when the records it is made of say so. */
  quantity_gap: "units_differ" | "unit_missing" | "number_missing" | null;
  /** What the document prints for the stored figures. Display only: the record is saved and accepted in the stored units. */
  printed?: PrintedFigure[];
  /** At most one for each quantity. */
  printed_totals?: PrintedTotal[];
  /** Sent with every save and Accept: the server refuses when the document's values changed since. */
  version: string;
  fields: RecordFields;
}

const base = (engagementId: string, documentId: string) =>
  `/engagements/${encodeURIComponent(engagementId)}/documents/${encodeURIComponent(documentId)}/record`;

/** A record accepted through its values alone shows as any accepted record; `accepted_by_values` says how to undo it. */
const read = (answer: Promise<RecordAnswer>): Promise<RecordAnswer> =>
  answer.then((a) => (a?.accepted_by_values ? { ...a, accepted: a.accepted_by_values } : a));

export function getRecord(engagementId: string, documentId: string): Promise<RecordAnswer> {
  return read(api<RecordAnswer>(base(engagementId, documentId)));
}

export function putRecord(engagementId: string, documentId: string, record: DocumentRecord, version: string): Promise<RecordAnswer> {
  return answered(read(api<RecordAnswer>(base(engagementId, documentId), { method: "PUT", body: { ...record, version } })));
}

export function acceptRecord(engagementId: string, documentId: string, version: string): Promise<RecordAnswer> {
  return answered(read(api<RecordAnswer>(`${base(engagementId, documentId)}/accept`, { method: "POST", body: { version } })));
}

export function undoAcceptRecord(engagementId: string, documentId: string, version: string): Promise<RecordAnswer> {
  return answered(read(api<RecordAnswer>(`${base(engagementId, documentId)}/undo-accept`, { method: "POST", body: { version } })));
}

export function undoValueAccepts(engagementId: string, documentId: string, version: string): Promise<RecordAnswer> {
  return answered(read(api<RecordAnswer>(`${base(engagementId, documentId)}/undo-value-accepts`, { method: "POST", body: { version } })));
}

/** The code of a refusal: `{"detail": "<code>"}` or `{"detail": {"code": "<code>", …}}`. */
function codeOf(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const detail = (error.body as { detail?: unknown } | null | undefined)?.detail;
  if (typeof detail === "string") return detail;
  const code = (detail as { code?: unknown } | null | undefined)?.code;
  return typeof code === "string" ? code : null;
}

export const isOutOfDate = (error: unknown) => codeOf(error) === "record_out_of_date";
/** The document's type has no record: its values are reviewed one by one. */
export const hasNoRecord = (error: unknown) => codeOf(error) === "no_record_for_type";
export const isNotRead = (error: unknown) => codeOf(error) === "document_not_read";

/** The empty required fields a refused Accept names, or null when that is not why it was refused. */
export function missingFields(error: unknown): string[] | null {
  if (codeOf(error) !== "record_incomplete") return null;
  const missing = ((error as ApiError).body as { missing?: unknown }).missing;
  return Array.isArray(missing) ? missing.filter((m): m is string => typeof m === "string") : [];
}

const REFUSED: Record<string, string> = {
  value_invalid: "A value isn't valid for its field.",
  duplicate_value: "That value is on the record already.",
  too_many_values: "The record holds as many values as it can.",
  location_invalid: "That place isn't on the document.",
  page_not_found: "The document has no such page.",
  sheet_not_found: "That sheet isn't in the file.",
  cell_not_found: "That cell isn't in the file.",
  file_unreadable: "The file can't be read.",
  document_processing: "The document is still being read.",
  document_set_aside: "The document is set aside.",
  reference_document: "This is a reference document.",
  category_locked: "The document is in a locked category.",
  document_not_read: "The document hasn't been read yet.",
  engagement_archived: "This engagement is archived, so its values can't change.",
  busy_try_again: "The server was busy. Try again.",
  too_many_saved_changes: "The record is too long to save.",
  not_accepted: "The record isn't accepted.",
  counted_in_total: "This value is counted in the document's total. Undo accept to change it.",
  id_repeated: "The same value is on the record twice. Close the document and open it again.",
  sheet_required: "Select the value on its sheet again.",
  invalid_cell: "Select the value's cell again.",
};

/** What a failed call says: the refusal's sentence, or the server's own. */
export function recordMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "Check your connection and try again.";
  const code = codeOf(error);
  if (code && Object.hasOwn(REFUSED, code)) return REFUSED[code];
  if (error.status === 403) return "You can't change this engagement.";
  if (error.status >= 500) return "Something went wrong on our side. Try again.";
  return error.detail && !/^Request failed|^[a-z0-9_]+$/.test(error.detail) ? error.detail : "Try again.";
}
