import { CATEGORY_LOCK_ERRORS } from "../utils/lockedCategories";
import { api, ApiError, apiPath, resetSharedReads } from "../../../lib/api";
import { lastRealm, signInPath } from "../../auth/lastRealm";
import { mapBackendDocumentToEvidenceItem, type BackendDocumentLike } from "../adapters/evidenceAdapter";
import { UNIT_FIELDS } from "../adapters/reviewValueAdapter";
import {
  decodeReviewCandidateToken,
  mapBackendCandidateToExtractedField,
  type BackendExtractionCandidateLike,
} from "../adapters/fieldAdapter";
import type { EvidenceItem, ExtractedField } from "../types";
import type { ReviewedLocation } from "../types/extraction";
import { HALT_REASONS } from "../constants/copy";
import { isReadableUpload, MAX_UPLOAD_BYTES, unreadableUploadMessage, UPLOAD_TOO_LARGE } from "../constants/uploads";

export interface PipelineRunSummary {
  evidence_id: string;
  document_id: string;
  canonical_type_id: string | null;
  target_count: number;
  candidate_count: number;
  found_candidate_count: number;
  status: string;
  warnings?: string[];
  errors?: string[];
  halt_reason?: { code: string; message: string } | null;
  canonical_type_source?: string | null;
  ai_routing?: {
    canonical_type_id: string;
    quote: string;
    line: string;
    reason_code: string;
    page_number?: number | null;
    used: boolean;
    disagrees?: boolean;
    review_required?: boolean;
  } | null;
}

export interface BackendExtractionResult {
  evidence_id: string;
  document_id: string;
  canonical_type_id: string | null;
  candidate_count: number;
  /** When this document's read was recorded (not when it was uploaded). */
  created_at?: string | null;
  items: BackendExtractionCandidateLike[];
  /** Claude's facility suggestion for a bill that names none (a suggestion, never a placement). */
  facility_suggestion?: {
    facility_id: string;
    quote: string;
    source: "file_name" | "line";
    page_number?: number | null;
    read_in_part?: string | null;
    several?: boolean;
    candidates?: { facility_id: string; quote: string; page_number?: number | null }[];
  } | null;
}

export interface BackendReviewDecision {
  /** The decision's own id: what DELETE …/added-values takes. */
  review_decision_id?: string;
  candidate_id: string;
  /** B-1: where the reviewer put the value; a hand-made value carries `reviewer_entered`. */
  reviewed_location?: ReviewedLocation | null;
  reviewer_entered?: boolean;
  /** Set on a decision a reviewer has since taken back. */
  removed_by_decision_id?: string;
  /** A record or field the read missed, built by hand (it has no card in the extraction result). */
  added_by_reviewer?: boolean;
  added_record?: string | null;
  /** The record's number to show. */
  record_index_now?: number | null;
  /** On the document's accepted total (PRO-124): a record of its own, not a value that was read. */
  document_total?: boolean;
  /** True only for the latest decision that applies to its candidate (a taking back or a re-read leaves it false). */
  live?: boolean;
  candidate_snapshot?: BackendExtractionCandidateLike | null;
  /**
   * After a re-read: the candidate this decision now applies to (its record moved), or null when it
   * applies to no value of the latest read. Absent when it applies to its own candidate.
   */
  applies_to_candidate_id?: string | null;
  field_name: string;
  decision: "accepted" | "edited" | "rejected" | "needs_more_evidence" | "retracted";
  reviewed_value: string | number | boolean | null;
  reviewed_unit?: string | null;
  reviewer_id?: string | null;
  /** Who decided, as initials (Engagement setup); null when there is no reviewer. */
  reviewer_initials?: string | null;
  reviewed_at?: string | null;
  /** Why a value was rejected (required for a rejection). */
  reviewer_note?: string | null;
}

/** One document's entry in GET /engagements/{id}/documents/review-state: what the three per-document reads answer. */
export interface BackendReviewStateItem {
  document_id: string;
  evidence_id?: string | null;
  latest_run: PipelineRunSummary | null;
  extraction_result: BackendExtractionResult | null;
  reviews: BackendReviewDecision[];
}

/**
 * S1 workpaper data seam (FE-007). Every call goes through the same-origin cookie
 * client (`lib/api.ts` → `/api/v1/*`), so the `__Host-session` cookie rides along
 * and the API scopes the data to the caller's org (SEC-001). A 401 means the
 * session ended: see `isSessionEnded` / `signInAgainPath`.
 */

/**
 * A document's extracted fields with the reviewer's latest decision on each laid over it. A rejected value, or one
 * needing more evidence, is marked ``placementBlocked``: it is never used to place the bill (as on the backend).
 */
export function fieldsFromExtraction(
  extractionResult: Pick<BackendExtractionResult, "items" | "created_at"> | null,
  reviews: BackendReviewDecision[],
  canonicalTypeId: string | null
): ExtractedField[] {
  const latestReviewByCandidate = new Map<string, BackendReviewDecision>();
  for (const review of reviews) {
    // A taking back is a marker, not a decision; a decision that is not live (replaced, taken back) draws nothing.
    // The accepted total's decisions are the record's (document-panel), never a card's.
    if (review.decision === "retracted" || review.live === false || review.document_total) continue;
    // A decision the re-read left on no value stays in the history only: it decides nothing here.
    const target = review.applies_to_candidate_id === undefined ? review.candidate_id : review.applies_to_candidate_id;
    if (target) latestReviewByCandidate.set(target, review);
  }
  const read =
    extractionResult?.items.map((candidate) => {
      const field = {
        ...mapBackendCandidateToExtractedField(candidate, canonicalTypeId),
        ...(extractionResult.created_at ? { readAt: extractionResult.created_at } : {}),
      };
      const review = candidate.candidate_id ? latestReviewByCandidate.get(candidate.candidate_id) : undefined;
      if (!review) return field;
      const who = { reviewedBy: review.reviewer_id ?? null, reviewedByInitials: review.reviewer_initials ?? null, reviewedAt: review.reviewed_at ?? null };
      if (review.decision === "accepted") {
        return { ...field, ...who, reviewStatus: "accepted" as const };
      }
      if (review.decision === "edited") {
        return {
          ...field,
          ...who,
          ...(review.reviewed_location && review.live !== false ? { reviewedLocation: review.reviewed_location } : {}),
          ...(review.reviewer_entered && review.review_decision_id ? { addedDecisionId: review.review_decision_id } : {}),
          correctedUnit: review.reviewed_unit ?? null,
          correctedValue:
            review.reviewed_value === null || review.reviewed_value === undefined ? null : String(review.reviewed_value),
          reviewStatus: field.value === null ? ("keyed_by_reviewer" as const) : ("corrected" as const),
        };
      }
      if (review.decision === "rejected") {
        return { ...field, ...who, reviewStatus: "rejected" as const, rejectionReason: review.reviewer_note ?? null, placementBlocked: true };
      }
      if (review.decision === "needs_more_evidence") {
        return { ...field, ...who, placementBlocked: true };
      }
      return field;
    }) ?? [];
  const recordTypes = new Map(
    (extractionResult?.items ?? []).flatMap((c) => (c.record_type ? [[c.record_index ?? null, c.record_type] as const] : [])),
  );
  const added = handAddedFields(reviews, canonicalTypeId).map((field) => {
    const type = recordTypes.get(field.recordIndex ?? null);
    return type ? { ...field, canonicalTypeId: type } : field;
  });
  return [...read, ...added];
}

/** The records and fields the read missed that a reviewer added by hand: no card in the extraction result, so each is
 *  built, whatever was decided on it last, from its live decision (`reviewer_entered`, `added_by_reviewer`) and its candidate snapshot. A taking back
 *  (`retracted`) and anything that is not live draw nothing. */
export function handAddedFields(reviews: BackendReviewDecision[], canonicalTypeId: string | null): ExtractedField[] {
  const out: ExtractedField[] = [];
  for (const review of reviews) {
    if (review.decision === "retracted" || review.document_total || !review.live || !review.reviewer_entered || !review.added_by_reviewer) continue;
    const snapshot = review.candidate_snapshot;
    const edited = review.decision === "edited";
    if (!snapshot || (edited && (review.reviewed_value === null || review.reviewed_value === undefined))) continue;
    // The unit it was first added with stands in for a later one only on a field that has units: elsewhere it was a
    // slip, and clearing it must stick.
    const unit = UNIT_FIELDS.has(snapshot.field_name ?? "") ? snapshot.unit ?? null : null;
    const base = mapBackendCandidateToExtractedField({ ...snapshot, candidate_id: review.candidate_id, unit }, canonicalTypeId);
    // Remove takes back a value as it was entered or corrected, so an accepted one names the last of those.
    const entered = edited
      ? review
      : reviews.filter((r) => r.candidate_id === review.candidate_id && r.decision === "edited" && r.reviewer_entered && !r.removed_by_decision_id).at(-1);
    const shared = {
      ...base,
      fieldState: "populated" as const,
      recordIndex: review.record_index_now ?? base.recordIndex ?? null,
      reviewedLocation: review.reviewed_location ?? null,
      addedByHand: true,
      addedRecord: review.added_record ?? null,
      ...(entered?.review_decision_id ? { addedDecisionId: entered.review_decision_id } : {}),
    };
    const who = { reviewedBy: review.reviewer_id ?? null, reviewedByInitials: review.reviewer_initials ?? null, reviewedAt: review.reviewed_at ?? null };
    if (edited) {
      out.push({ ...shared, ...who, value: null, correctedValue: String(review.reviewed_value), correctedUnit: review.reviewed_unit ?? unit, reviewStatus: "keyed_by_reviewer" });
    } else if (review.decision === "accepted") {
      out.push({ ...shared, ...who, unit: review.reviewed_unit ?? unit, reviewStatus: "accepted" });
    } else if (review.decision === "rejected") {
      // The value shown is the one first entered: the one Accept brings back.
      out.push({ ...shared, ...who, reviewStatus: "rejected", rejectionReason: review.reviewer_note ?? null, placementBlocked: true });
    } else {
      out.push({ ...shared, placementBlocked: true });
    }
  }
  return out;
}

/** The signed-in user, as the workpaper needs it. */
export interface SignedInUser {
  email: string;
  role: "provider_admin" | "org_admin" | "org_member";
  org_slug?: string | null;
}

/** Check the session up front so a signed-out visitor is sent to log in even
 *  before any engagement data is requested. Throws `ApiError` (401) when signed out. */
export function getSignedInUser(): Promise<SignedInUser> {
  return api<SignedInUser>("/auth/me");
}

export async function listWorkspaceEvidence(engagementId: string): Promise<{
  evidence: EvidenceItem[];
  fields: ExtractedField[];
}> {
  const documents = await api<{ items: BackendDocumentLike[] }>(
    `/engagements/${encodeURIComponent(engagementId)}/documents`
  );

  // One request for what the three per-document reads answer (latest run, latest read, decisions), so the screen
  // loads in two requests whatever the number of documents. A document with no entry has none of the three.
  const state = await api<{ items: BackendReviewStateItem[] }>(
    `/engagements/${encodeURIComponent(engagementId)}/documents/review-state`
  );
  const stateByDocument = new Map(state.items.map((item) => [item.document_id, item]));

  const enriched = documents.items.map((document) => {
    const entry = stateByDocument.get(document.document_id);
    const latestRun = (document.evidence_id ? entry?.latest_run : null) ?? null;
    const extractionResult = entry?.extraction_result ?? null;
    const reviews = entry?.reviews ?? [];
    const canonicalTypeId = extractionResult?.canonical_type_id ?? latestRun?.canonical_type_id ?? null;

    const suggestion = extractionResult?.facility_suggestion;
    return {
      evidence: {
        ...mapBackendDocumentToEvidenceItem(document, latestRun),
        ...(suggestion?.facility_id && suggestion.quote
          ? {
              facilitySuggestion: {
                facilityId: suggestion.facility_id,
                quote: suggestion.quote,
                where:
                  suggestion.source === "file_name" ? "the file name" : suggestion.page_number ? `page ${suggestion.page_number}` : "the text",
                readInPart: suggestion.read_in_part ?? null,
                ...(suggestion.several && suggestion.candidates
                  ? { candidates: suggestion.candidates.map((c) => ({ facility_id: c.facility_id, quote: c.quote, page: c.page_number ?? null })) }
                  : {}),
              },
            }
          : {}),
      },
      fields: fieldsFromExtraction(extractionResult, reviews, canonicalTypeId),
    };
  });

  return {
    evidence: enriched.map((item) => item.evidence),
    fields: enriched.flatMap((item) => item.fields),
  };
}

/** Thrown before an upload is sent when the file is over the size limit. */
/** The connection dropped mid-upload: nothing was stored, and trying again may work. */
export class UploadInterruptedError extends Error {
  constructor() {
    super("The upload was interrupted. Check your connection and try again.");
    this.name = "UploadInterruptedError";
  }
}

export class FileTooLargeError extends Error {
  constructor() {
    super(UPLOAD_TOO_LARGE);
    this.name = "FileTooLargeError";
  }
}

/** Thrown before an upload is sent when no parser can read the file (the API would refuse it with a 415). */
export class UnreadableFileError extends Error {
  constructor(filename: string) {
    super(unreadableUploadMessage(filename));
    this.name = "UnreadableFileError";
  }
}

export async function uploadDocument(engagementId: string, file: File): Promise<BackendDocumentLike> {
  // Fail fast instead of sending the bytes only to have the proxy or API refuse them.
  if (!isReadableUpload(file)) throw new UnreadableFileError(file.name);
  if (file.size > MAX_UPLOAD_BYTES) throw new FileTooLargeError();
  const body = new FormData();
  body.append("file", file);
  body.append("document_role", "source_evidence");

  return api<BackendDocumentLike>(`/engagements/${encodeURIComponent(engagementId)}/documents/upload`, {
    method: "POST",
    body,
  });
}

/**
 * The same upload, reporting progress as the bytes leave the browser (fetch cannot
 * report upload progress, XMLHttpRequest can). `onProgress` gets 0..1.
 */
export function uploadDocumentWithProgress(
  engagementId: string,
  file: File,
  onProgress: (fraction: number) => void,
  /** The batch this file is uploaded in with others (see api/documentBatches.ts). */
  batchId?: string,
  /** A random id made once per file: sent on every attempt, so a retry after a dropped connection
   *  gets the document already stored instead of a second copy. */
  clientUploadId?: string
): Promise<BackendDocumentLike> {
  if (!isReadableUpload(file)) return Promise.reject(new UnreadableFileError(file.name));
  if (file.size > MAX_UPLOAD_BYTES) return Promise.reject(new FileTooLargeError());
  const body = new FormData();
  body.append("file", file);
  body.append("document_role", "source_evidence");
  if (batchId) body.append("batch_id", batchId);
  if (clientUploadId) body.append("client_upload_id", clientUploadId);

  // An upload changes what the reads answer: none already on its way is joined after it starts or ends.
  resetSharedReads();
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", apiPath(`/engagements/${encodeURIComponent(engagementId)}/documents/upload`));
    xhr.withCredentials = true;
    xhr.setRequestHeader("Accept", "application/json");
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) onProgress(event.loaded / event.total);
    };
    xhr.onerror = () => {
      resetSharedReads();
      reject(new UploadInterruptedError());
    };
    xhr.onload = () => {
      resetSharedReads();
      let parsed: unknown = null;
      try {
        parsed = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch {
        parsed = null;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress(1);
        resolve(parsed as BackendDocumentLike);
        return;
      }
      const detail =
        parsed && typeof parsed === "object" && "detail" in parsed && typeof (parsed as { detail: unknown }).detail === "string"
          ? (parsed as { detail: string }).detail
          : `Request failed (${xhr.status})`;
      const retryAfter = Number(xhr.getResponseHeader("Retry-After"));
      reject(new ApiError(xhr.status, detail, parsed, Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : null));
    };
    xhr.send(body);
  });
}

/** Run the pipeline on a document; with a type, it is read as that type instead of the
 *  classifier's guess (the reviewer set it). */
export async function processDocument(documentId: string, canonicalTypeIdOverride?: string): Promise<void> {
  await api(`/documents/${encodeURIComponent(documentId)}/pipeline/process`, {
    method: "POST",
    body: canonicalTypeIdOverride
      ? { persist_run: true, canonical_type_id_override: canonicalTypeIdOverride }
      : { persist_run: true },
  });
}

export async function submitFieldReview({
  field,
  decision,
  reviewedValue,
  reviewedUnit,
  reviewerNote,
}: {
  field: Pick<ExtractedField, "reviewToken">;
  decision: "accepted" | "edited" | "rejected";
  reviewedValue?: string | null;
  /** The unit on screen with a correction. Left out, the server takes the read's (and refuses after another one). */
  reviewedUnit?: string | null;
  reviewerNote?: string | null;
}): Promise<void> {
  const candidate = field.reviewToken ? decodeReviewCandidateToken(field.reviewToken) : null;
  const evidenceId = typeof candidate?.evidence_id === "string" ? candidate.evidence_id : null;
  const fieldName = typeof candidate?.field_name === "string" ? candidate.field_name : null;
  // Never report a review as saved when there is nothing to record it against.
  if (!candidate || !evidenceId || !fieldName) throw new Error("This value has no extraction record to review.");

  await api(`/evidence/${encodeURIComponent(evidenceId)}/fields/${encodeURIComponent(fieldName)}/review`, {
    method: "PUT",
    // The reviewer is the signed-in user; the API records it from the session.
    body: {
      candidate,
      decision,
      reviewed_value: decision === "edited" ? reviewedValue : undefined,
      reviewed_unit: decision === "edited" && reviewedUnit ? reviewedUnit : undefined,
      reviewer_note: reviewerNote || undefined,
    },
  });
}

export function downloadUrl(documentId: string): string {
  return apiPath(`/documents/${encodeURIComponent(documentId)}/download`);
}

/** A 401 from any S1 call: the session expired or the user signed out. */
export function isSessionEnded(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}

/** The login page to send an ended session to (back to `next` afterwards), or
 *  `null` when this browser does not know which org the user belongs to. */
export function signInAgainPath(next = "/"): string | null {
  const realm = lastRealm();
  return realm ? signInPath(realm, next) : null;
}

/** What a provider admin reads where the server answers its shared 403 "Forbidden": they are read-only across client
 *  organizations by design (the report of 6 Dec, section 6, gives the words). */
export const PROVIDER_ADMIN_READ_ONLY = "Provider admins can view but not change client engagements";

// The signed-in user's role, set by the workpaper app: only a provider admin's "Forbidden" is reworded.
let viewerRole: string | null = null;
export function setViewerRole(role: string | null) {
  viewerRole = role;
}

export function userFacingApiError(error: unknown): string {
  if (!(error instanceof Error)) return "Backend request failed.";
  if (viewerRole === "provider_admin" && error instanceof ApiError && error.status === 403 && error.detail === "Forbidden") return PROVIDER_ADMIN_READ_ONLY;
  // A category not in scope for this engagement (locked-categories.md): the contract's meaning, nothing saved.
  if (error instanceof ApiError && error.status === 409) {
    const body = error.body as { detail?: unknown; code?: unknown } | null;
    const code = [body?.code, body?.detail].find((c): c is string => typeof c === "string" && c in CATEGORY_LOCK_ERRORS);
    if (code) return CATEGORY_LOCK_ERRORS[code];
  }
  // 413 from the API (readable detail) or from Caddy (no body): same message.
  if (error instanceof ApiError && error.status === 413) return UPLOAD_TOO_LARGE;
  // 422 from processing = the pipeline halted on this document (see the API's halt message).
  if (error.message.startsWith("Unreadable document")) return HALT_REASONS.unreadable;
  if (error.message.startsWith("Unsupported document type")) return HALT_REASONS.typeUnknown;
  if (error.message.includes(HALT_REASONS.unsupportedFormat)) return HALT_REASONS.unsupportedFormat;
  if (error.message.includes(HALT_REASONS.unreadable)) return HALT_REASONS.unreadable;
  return error.message;
}
