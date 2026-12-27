import { api, ApiError } from "../../../lib/api";

/**
 * The highlighter (B-1): save a value the reviewer selected on the document, or typed with no place, and take it back.
 * supporting-documents.md, "POST /documents/{id}/added-values". Never retried on its own, except `busy_try_again` once.
 */

/** Where on the file the value is. Page boxes are fractions (0 to 1) of the page image as drawn. */
export type AddedValueLocation =
  | { kind: "page"; page: number; region: { x: number; y: number; width: number; height: number } }
  | { kind: "cell"; sheet?: string; cell: string }
  | { kind: "line"; line: number };

export interface AddedValueBody {
  field_name: string;
  /** null: a field of a record the read has with no record number; a number: that record; "new": a record the read missed;
   *  an `added_record` identity adds to a record made by hand. */
  record_index: number | "new" | null;
  value: string | number;
  unit?: string;
  /** null: a value typed with no place. */
  location: AddedValueLocation | null;
  /** The reason; the Correct reason box is another branch's, so this is sent only when given. */
  note?: string;
}

export interface AddedValueDecision {
  review_decision_id: string;
  candidate_id: string;
  decision: string;
  record_index?: number | null;
  added_record?: string | null;
  decisions?: { review_decision_id: string }[];
}

const base = (documentId: string) => `/documents/${encodeURIComponent(documentId)}/added-values`;

export function postAddedValue(documentId: string, body: AddedValueBody, signal?: AbortSignal): Promise<AddedValueDecision> {
  return api<AddedValueDecision>(base(documentId), { method: "POST", body, signal });
}

export function deleteAddedValue(documentId: string, reviewDecisionId: string, signal?: AbortSignal): Promise<AddedValueDecision> {
  return api<AddedValueDecision>(`${base(documentId)}/${encodeURIComponent(reviewDecisionId)}`, { method: "DELETE", signal });
}

/** What each refusal says. The server sends the bare code, so the sentence is ours. */
const REFUSED: Record<string, string> = {
  field_not_on_type: "That isn't a value this document type has.",
  value_required: "Enter a value.",
  value_invalid: "That value isn't valid for this field.",
  reason_required: "This replaces a value, so it needs a reason.",
  note_invalid: "The reason can't hold control characters. Retype it.",
  location_invalid: "That place isn't on the document.",
  page_not_found: "The document has no such page.",
  record_not_found: "That record isn't on the document.",
  cell_not_found: "That cell isn't in the file.",
  sheet_not_found: "That sheet isn't in the file.",
  invalid_cell: "That isn't a cell.",
  sheet_required: "Choose the sheet.",
  file_unreadable: "The file can't be read.",
  field_repeated: "A field can be added once to a record in one go.",
  document_processing: "The document is still being read.",
  document_set_aside: "The document is in Excluded documents.",
  reference_document: "This is a reference document: its values aren't added by hand.",
  category_locked: "The document is in a locked category.",
  document_not_read: "The document hasn't been read yet.",
  candidate_unusable: "That value can't be added to.",
  busy_try_again: "The server was busy. Try again.",
  added_value_not_found: "That value wasn't added by hand.",
  already_removed: "That value was already taken back.",
};
const ARCHIVED = "This engagement is archived, so its values can't change.";

/** The sentence for a failed add or removal: its code's, or the server's own sentence. */
export function addedValueMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "The value wasn't saved. Check your connection and try again.";
  if (error.status === 403) return "You can't add values on this engagement.";
  const body = error.body as { detail?: unknown } | undefined;
  const code = typeof body?.detail === "string" ? body.detail : null;
  if (code && Object.hasOwn(REFUSED, code)) return REFUSED[code];
  if (error.status === 409 && /archived/i.test(error.detail)) return ARCHIVED;
  if (error.status >= 500) return "Something went wrong on our side, so the value wasn't saved. Try again.";
  return error.detail && !/^Request failed/.test(error.detail) ? error.detail : "The value wasn't saved.";
}
