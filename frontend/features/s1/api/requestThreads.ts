import { api, apiPath, ApiError } from "../../../lib/api";
import type { TreeRequest } from "./requestTree";

/**
 * A request's thread (requests.md, "Threads and replies"): replies oldest first, each with 0-10 files. Replies never
 * change a request's state. Live and demo answer the same routes.
 */

export interface ReplyFile {
  id: string;
  name: string;
  type: string;
  size: number;
  pageCount?: number | null;
}

export interface Reply {
  id: string;
  askId: string;
  /** Null on a system line. */
  authorUserId: string | null;
  authorName: string | null;
  authorKind: "team" | "client" | "system";
  /** Null once deleted. */
  body: string | null;
  createdAt: string;
  editedAt: null;
  deleted: boolean;
  deletedAt: string | null;
  files: ReplyFile[];
}

export interface ThreadResponse {
  ask: TreeRequest;
  replies: Reply[];
}

const one = (engagementId: string, askId: string) =>
  `/engagements/${encodeURIComponent(engagementId)}/requests/${encodeURIComponent(askId)}`;

export function getThread(engagementId: string, askId: string): Promise<ThreadResponse> {
  return api<ThreadResponse>(`${one(engagementId, askId)}/thread`);
}

/** Posts a reply: multipart (the browser sets the boundary), `body` and each file as a `files` part. The same
 *  `idempotencyKey` on a retry of the same submit returns the first reply. */
export function postReply(engagementId: string, askId: string, body: string, files: File[], idempotencyKey: string): Promise<Reply> {
  const form = new FormData();
  form.append("body", body);
  for (const f of files) form.append("files", f, f.name);
  return api<Reply>(`${one(engagementId, askId)}/replies`, { method: "POST", body: form, headers: { "Idempotency-Key": idempotencyKey } });
}

/** Deletes one of my replies: the answer is its tombstone. */
export function deleteReply(engagementId: string, askId: string, replyId: string): Promise<Reply> {
  return api<Reply>(`${one(engagementId, askId)}/replies/${encodeURIComponent(replyId)}`, { method: "DELETE" });
}

/** The download route of a reply's file (a normal same-origin link). */
export function replyFileDownloadPath(engagementId: string, askId: string, replyId: string, fileId: string): string {
  return apiPath(`${one(engagementId, askId)}/replies/${encodeURIComponent(replyId)}/files/${encodeURIComponent(fileId)}/download`);
}

/** A new idempotency key: one per submit, reused on a retry of that submit. */
export function newIdempotencyKey(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `k-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

/** A refusal from the thread, reply or resolve routes, as a short sentence (requests.md codes). */
const CODE_TEXT: Record<string, string> = {
  request_not_sent: "Send the request to the client first to reply to them.",
  idempotency_key_reused: "That reply was already sent with another request. Write it again to send it here.",
  engagement_archived: "This engagement is archived: nothing can be added to it.",
  file_too_large: "A file is over the 25 MB limit.",
  unsupported_type: "A file isn't a type that can be attached (or its content doesn't match its name).",
  empty_file: "A file is empty.",
  empty_reply: "Write a reply or attach a file.",
  too_many_files: "Attach at most 10 files to one reply.",
  invalid_file_name: "A file has no extension or a name that can't be saved.",
  not_author: "Only the person who wrote a reply can delete it.",
  reply_not_found: "That reply is no longer there. Reload the thread.",
  request_not_found: "That request is no longer there. Reload Requests.",
};

export function threadMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = (error.body as { detail?: unknown } | null)?.detail;
    if (typeof detail === "string" && CODE_TEXT[detail]) return CODE_TEXT[detail];
    if (error.status === 403) return "Your role can read this thread but not write in it.";
    return error.detail;
  }
  return error instanceof Error ? error.message : "That didn't go through.";
}
