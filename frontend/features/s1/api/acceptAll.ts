import { api, ApiError } from "../../../lib/api";
import { decodeReviewCandidateToken } from "../adapters/fieldAdapter";
import { ACCEPT_ALL } from "../constants/copy";
import type { ReviewValue } from "../types/review";

/**
 * "Accept all N" on a document (supporting-documents.md, accept-all): the preview says what it would take, the POST
 * takes exactly that number or nothing. Live and demo answer the same paths and shapes.
 */

/** Why the preview leaves a value. `ai_reading`: Sustentra's AI reads are never accepted in bulk. `ai_disagrees`: the rules and Sustentra's AI read different values; a person decides it. */
export type AcceptAllSkipReason =
  | "already_decided"
  | "awaiting_evidence"
  | "flagged"
  | "ai_reading"
  | "ai_disagrees"
  | "date_missing"
  | "empty"
  | "not_selected"
  | "invalid"
  | "category_locked"
  | "partly_read"
  | "edit_not_accepted";

export interface AcceptAllSkip {
  /** The candidate id. */
  field: string;
  reason: AcceptAllSkipReason;
  /** With `ai_disagrees`: the other reader's value, when the read kept it. `read_by: "rules"`: AI-first mode, where it is
   *  the existing reader's (the held value is Sustentra's AI's); absent: it is Sustentra's AI's. */
  ai_alternative?: { value: string | number | boolean | null; unit: string | null; read_by?: string | null } | null;
}

/** What Sustentra's AI read on a held value, as text ("6939.6 therm", as sent); null when the skip carries none. */
export function aiAlternativeText(skip: Pick<AcceptAllSkip, "ai_alternative">): string | null {
  const alt = skip.ai_alternative;
  if (!alt || alt.value === null || alt.value === undefined || alt.value === "") return null;
  return `${String(alt.value)}${alt.unit ? ` ${alt.unit}` : ""}`;
}

/** The sentence for a held value the two readers read differently, naming who read the other value. */
export function aiDisagreesText(skip: Pick<AcceptAllSkip, "ai_alternative">): string {
  const read = aiAlternativeText(skip);
  return skip.ai_alternative?.read_by === "rules" ? ACCEPT_ALL.rulesDisagree(read) : ACCEPT_ALL.aiDisagrees(read);
}

export interface AcceptAllPreview {
  would_accept: number;
  /** Candidate ids it would accept. */
  fields: string[];
  skipped: AcceptAllSkip[];
  /** The values of the document, counted as the Evidence tree counts them: each is accepted, already decided or in `skipped`. */
  values?: number;
  document_id: string;
}

export interface AcceptAllResult {
  accepted: number;
  accepted_fields: string[];
  skipped: AcceptAllSkip[];
  document_id: string;
}

const base = (engagementId: string, documentId: string) =>
  `/engagements/${encodeURIComponent(engagementId)}/documents/${encodeURIComponent(documentId)}/accept-all`;

export function previewAcceptAll(engagementId: string, documentId: string): Promise<AcceptAllPreview> {
  return api<AcceptAllPreview>(`${base(engagementId, documentId)}/preview`);
}

/** `fieldKeys`: only these candidate ids (null: the whole document). */
export function postAcceptAll(engagementId: string, documentId: string, expectedCount: number, fieldKeys: string[] | null = null): Promise<AcceptAllResult> {
  return api<AcceptAllResult>(base(engagementId, documentId), { method: "POST", body: { include_flagged: false, field_keys: fieldKeys, expected_count: expectedCount } });
}

/** The candidate id the accept-all routes name a value by (the demo's values are their own id). */
export function candidateIdOf(value: ReviewValue): string {
  const candidate = value.reviewToken ? decodeReviewCandidateToken(value.reviewToken) : null;
  return typeof candidate?.candidate_id === "string" ? candidate.candidate_id : value.id;
}

/** Skipped values Accept all leaves for a person, each with a reason the screen words: not those already decided or not
 *  asked for. Every other reason is said, so what is accepted plus what is left adds up to the document's values. */
export const NEEDS_A_LOOK: ReadonlySet<AcceptAllSkipReason> = new Set([
  "flagged",
  "ai_reading",
  "ai_disagrees",
  "date_missing",
  "empty",
  "invalid",
  "category_locked",
  "partly_read",
  "awaiting_evidence",
  "edit_not_accepted",
]);

/** The code of an accept-all refusal (`{"detail": "count_changed", "current_count": 9}`), or null. */
export function acceptAllCode(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const detail = (error.body as { detail?: unknown } | null)?.detail;
  return typeof detail === "string" && /^[a-z][a-z0-9_]*$/.test(detail) ? detail : null;
}
