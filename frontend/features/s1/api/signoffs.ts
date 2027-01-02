import { ApiError, api } from "../../../lib/api";

/**
 * Reviewer sign-off (comments-and-signoff.md, Sign-off): a page, a verification block, a calculation line, or a
 * calculation line's supporting documents (evidence_line), or a summary document (summary_document, keyed by document id;
 * its Accept is the same event with role "preparer", PRO-62). Signing
 * and cancelling are add-only events; a target's state is its latest event. A sign-off goes stale when anything it
 * depends on changed after it was signed; it stays the current one ("signed, needs review again"). Errors are codes.
 */

export type SignoffTargetType = "page" | "verification_block" | "calc_line" | "evidence_line" | "summary_document";

/** The page keys are fixed (methodology_review, verification); a verification block's key is the page's own stable
 *  key (the same as its notes target); a calc_line's and an evidence_line's is the line key. */
export interface SignoffTarget {
  type: SignoffTargetType;
  key: string;
}

export type StalePart = "methodology" | "values" | "lines" | "settings" | "documents" | "reading" | "accept" | "findings" | "conclusions";

/** One person's standing sign-off (PRO-79). */
export interface Signature {
  name: string;
  initials: string;
  user_id: string | null;
  at: string;
  /** The signed-in person's own: the one they can cancel. */
  mine: boolean;
  stale: boolean;
  stale_reason: string | null;
  stale_parts: StalePart[];
}

export interface SignoffState {
  target_type: SignoffTargetType;
  target_key: string;
  role: "reviewer";
  signed: boolean;
  /** Null when the latest event is a cancel. `initials` is "" when the name has no letter (show the name). */
  by: { name: string; initials: string; user_id: string | null } | null;
  at: string | null;
  stale: boolean;
  /** "methodology", "values, documents". */
  stale_reason: string | null;
  stale_parts: StalePart[];
  /** Every standing sign-off, in signing order; the fields above are the latest's. Absent on an older server. */
  signatures?: Signature[];
}

/** The standing sign-offs; an older server's one signature is anyone's to cancel. */
export function signaturesOf(state: SignoffState | null | undefined): Signature[] {
  if (!state?.signed || !state.by) return [];
  return state.signatures ?? [{ ...state.by, at: state.at ?? "", mine: true, stale: state.stale, stale_reason: state.stale_reason, stale_parts: state.stale_parts }];
}

export interface SignoffEvent {
  id: string;
  target_type: SignoffTargetType;
  target_key: string;
  /** Past tense, unlike the POST body. */
  action: "signed" | "cancelled";
  role: "reviewer";
  user_id: string | null;
  name: string;
  initials: string;
  note: string | null;
  at: string;
}

const base = (engagementId: string) => `/engagements/${encodeURIComponent(engagementId)}/signoffs`;

export function getSignoffs(engagementId: string): Promise<{ items: SignoffState[] }> {
  return api<{ items: SignoffState[] }>(base(engagementId));
}

/** What the Findings and conclusions page showed when Accept or Review was pressed (findings-page.md). */
export interface ShownPage {
  basis: string;
  fields: Record<string, number>;
  overview: Record<string, string>;
  findings: { data_point_id: string; label: string; sentence: string; status: string }[];
  accepted: string[];
}

/** 201: the target's new state. 409 already_signed carries `current`; 409 not_signed on a cancel. */
export function postSignoff(engagementId: string, target: SignoffTarget, action: "sign" | "cancel", note?: string | null, role?: "preparer", shown?: ShownPage): Promise<SignoffState> {
  return api<SignoffState>(base(engagementId), {
    method: "POST",
    body: { target_type: target.type, target_key: target.key, action, ...(note ? { note } : {}), ...(role ? { role } : {}), ...(shown ? { shown } : {}) },
  });
}

/** Every sign and cancel, oldest first (no UI reads it yet: the server keeps the track record). */
export function getSignoffHistory(engagementId: string, target?: SignoffTarget): Promise<{ items: SignoffEvent[] }> {
  const q = target ? `?${new URLSearchParams({ target_type: target.type, target_key: target.key })}` : "";
  return api<{ items: SignoffEvent[] }>(`${base(engagementId)}/history${q}`);
}

export const signoffKey = (t: { type?: string; target_type?: string; key?: string; target_key?: string }) =>
  `${t.type ?? t.target_type}|${t.key ?? t.target_key}`;

/** The code a sign-off route answered with ({"detail": "<code>"}), if any. */
export function signoffCode(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const body = error.body as { detail?: unknown } | null;
  return typeof body?.detail === "string" ? body.detail : error.detail || null;
}

/** No connection, or a server that failed: whether the sign-off was saved is not known. A refusal is an answer. */
export const noAnswer = (error: unknown) => !(error instanceof ApiError) || error.status === 0 || error.status >= 500;

/** 409 already_signed: the state someone else just signed. */
export function currentOf(error: unknown): SignoffState | null {
  if (!(error instanceof ApiError)) return null;
  const current = (error.body as { current?: unknown } | null)?.current;
  return current && typeof current === "object" ? (current as SignoffState) : null;
}

const TEXT: Record<string, string> = {
  engagement_archived: "This engagement is archived. Sign-offs can't change.",
  line_not_found: "This calculation line is no longer in the engagement.",
  document_not_found: "This document is no longer in Summary documents and workbook.",
  document_not_accepted: "The document changed. Check it, then accept it again.",
  invalid_target_type: "This can't be signed off.",
  invalid_target_key: "This can't be signed off.",
  invalid_action: "This can't be signed off.",
  invalid_note: "The note is at most 500 characters.",
};

export function signoffMessage(error: unknown): string {
  const code = signoffCode(error);
  if (code && TEXT[code]) return TEXT[code];
  if (error instanceof ApiError && error.status === 403) return "You can see sign-offs here but not change them.";
  return "The sign-off wasn't saved. Try again.";
}
