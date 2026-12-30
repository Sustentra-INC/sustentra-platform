import { ApiError, api } from "../../../lib/api";

/**
 * Internal notes (comments-and-signoff.md, Comments): team-only notes on a Methodology review or Verification item,
 * a document, or a request.
 * An edit adds a version; a delete is a tombstone (the row stays, its text is hidden). Errors are codes.
 */

export type CommentTargetType =
  | "methodology_field"
  | "methodology_section"
  | "calc_line"
  | "verification_block"
  | "document"
  | "data_point"
  | "page"
  | "calc_box"
  /** A team-only note on a request (DA-1): the key is the request's id. A client never sees one. */
  | "request";

/** What a note is about: the contract's target. The key is never built here; it is the server's id for the item, or
 *  the stable key the contract lets the page choose (verification_block). */
export interface CommentTarget {
  type: CommentTargetType;
  key: string;
}

export interface Comment {
  id: string;
  engagement_id: string;
  target_type: CommentTargetType;
  target_key: string;
  /** Null once deleted. */
  body: string | null;
  /** Null when the author was erased. */
  author_user_id: string | null;
  author_name: string;
  /** The initials the engagement's Setup team has for the author. Absent on an older server. */
  author_initials?: string;
  created_at: string;
  edited: boolean;
  edited_at: string | null;
  deleted: boolean;
  deleted_at: string | null;
  deleted_by: string | null;
}

export interface CommentList {
  /** Oldest first; tombstones included. */
  items: Comment[];
  /** Live (not deleted) comments matching the filters. */
  total: number;
  truncated: boolean;
}

export interface CommentSummaryItem {
  target_type: CommentTargetType;
  target_key: string;
  count: number;
  latest_created_at: string;
}

export interface CommentVersions {
  comment_id: string;
  deleted: boolean;
  items: { version: number; body: string | null; created_at: string; created_by: string | null }[];
}

const base = (engagementId: string) => `/engagements/${encodeURIComponent(engagementId)}/comments`;

export function listComments(engagementId: string, target: CommentTarget): Promise<CommentList> {
  const q = new URLSearchParams({ target_type: target.type, target_key: target.key });
  return api<CommentList>(`${base(engagementId)}?${q}`);
}

/** Live counts per target, for the note badges (only targets with at least one live note). */
export function commentSummary(engagementId: string): Promise<{ items: CommentSummaryItem[] }> {
  return api<{ items: CommentSummaryItem[] }>(`${base(engagementId)}/summary`);
}

/** 201 a new note; 200 the note already there (the same text from the same author within 10 seconds). */
export function addComment(engagementId: string, target: CommentTarget, body: string): Promise<Comment> {
  return api<Comment>(base(engagementId), { method: "POST", body: { target_type: target.type, target_key: target.key, body } });
}

/** The author only. */
export function editComment(engagementId: string, commentId: string, body: string): Promise<Comment> {
  return api<Comment>(`${base(engagementId)}/${encodeURIComponent(commentId)}`, { method: "PATCH", body: { body } });
}

/** The author or an org admin. The answer is the tombstone. */
export function deleteComment(engagementId: string, commentId: string): Promise<Comment> {
  return api<Comment>(`${base(engagementId)}/${encodeURIComponent(commentId)}`, { method: "DELETE" });
}

export function commentVersions(engagementId: string, commentId: string): Promise<CommentVersions> {
  return api<CommentVersions>(`${base(engagementId)}/${encodeURIComponent(commentId)}/versions`);
}

/** The code a comment route answered with ({"detail": "<code>"}), if any. */
export function commentCode(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const body = error.body as { detail?: unknown } | null;
  return typeof body?.detail === "string" ? body.detail : error.detail || null;
}

/** What the popover says for a code. The user's text is kept whatever happened. */
const COMMENT_TEXT: Record<string, string> = {
  invalid_body: "A note needs some text, at most 5000 characters.",
  invalid_target_type: "Notes can't be added here.",
  invalid_target_key: "Notes can't be added here.",
  engagement_archived: "This engagement is archived. Notes can be read, not changed.",
  not_author: "Only the person who wrote this note can edit it.",
  not_author_or_admin: "Only the person who wrote this note, or an admin, can delete it.",
  comment_deleted: "This note was deleted meanwhile.",
  comment_not_found: "This note is no longer there.",
  document_not_found: "This document is no longer in the engagement.",
  calc_line_not_found: "This calculation line is no longer in the engagement.",
  calc_box_not_found: "This box is no longer part of the line's calculation.",
  request_not_found: "This request is no longer in the engagement.",
  category_locked: "This category is not in scope for this engagement.",
  too_many_comments: "Too many notes in the last hour. Try again in a minute.",
  engagement_not_found: "This engagement is no longer available.",
};

export function commentMessage(error: unknown): string {
  const code = commentCode(error);
  if (code && COMMENT_TEXT[code]) return COMMENT_TEXT[code];
  if (error instanceof ApiError && error.status === 403) return "You can read notes here but not change them.";
  return "The note wasn't saved. Try again.";
}

/** The summary as a lookup: "<type>|<key>" → live count. */
/** The first line of a note moved from a Verification examination (migration 0054), then a blank line, then the note. */
export const MOVED_NOTE_PREFIX = "[Moved from the examination note]";

/** A moved examination note's own text, without its first line; null for any other note. */
export function movedNoteText(body: string | null): string | null {
  if (!body?.startsWith(MOVED_NOTE_PREFIX)) return null;
  return body.slice(MOVED_NOTE_PREFIX.length).trim();
}

export const summaryKey = (t: { type?: string; target_type?: string; key?: string; target_key?: string }) =>
  `${t.type ?? t.target_type}|${t.key ?? t.target_key}`;
