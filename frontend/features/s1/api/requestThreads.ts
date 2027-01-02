import { api, apiPath, ApiError } from "../../../lib/api";
import type { DocumentContent } from "../components/DocumentContentView";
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
  /** Team thread only: the file was already saved or used to replace a document (it is placed once). */
  placed?: PlacedFile;
}

export interface PlacedFile {
  action: "saved" | "replaced";
  documentId: string;
  at: string;
  by: string | null;
  /** Where it was filed, as the thread's line said it. Empty on files placed before this was kept. */
  folderPath: string[];
  replacedName: string | null;
  replacedDocumentId: string | null;
  setAside: number;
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
  /** DA-2: the files the request was created with, its opening message: at most one, always first, never deleted,
   *  not counted in replyCount or fileCount, and its files can't be saved or used to replace a document. */
  opening?: boolean;
  /** A response the client gave outside the portal, added by the team (`authorName` is who added it). */
  clientResponse?: boolean;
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
export function postReply(engagementId: string, askId: string, body: string, files: File[], idempotencyKey: string, clientResponse = false): Promise<Reply> {
  const form = new FormData();
  form.append("body", body);
  // An answer the client gave outside the portal, added by the team: nobody is emailed.
  if (clientResponse) form.append("clientResponse", "true");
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
  opening_files_locked: "The files a request was added with stay with it. Withdraw the request instead.",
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

/* ------------------------------------------------ a reply's file: preview, save, replace */

const fileRoute = (engagementId: string, askId: string, replyId: string, fileId: string) =>
  `${one(engagementId, askId)}/replies/${encodeURIComponent(replyId)}/files/${encodeURIComponent(fileId)}`;

/** The file inline (PDF, PNG, JPEG), as a file to show. 415 preview_not_available for anything else. */
export async function getReplyFilePreview(engagementId: string, askId: string, replyId: string, fileId: string): Promise<Blob> {
  const path = `${fileRoute(engagementId, askId, replyId, fileId)}/preview`;
  // The demo backend answers with the file itself; live, the route serves the bytes, read here as a file.
  if (process.env.NEXT_PUBLIC_S1_DATA_MODE === "fixture") return api<Blob>(path);
  const res = await fetch(apiPath(path), { credentials: "same-origin", cache: "no-store" });
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    const detail = typeof body?.detail === "string" ? body.detail : `Request failed (${res.status})`;
    throw new ApiError(res.status, detail, body, null);
  }
  return res.blob();
}

/** What a CSV, Excel, Word, text or email reply file holds, in the shape of `GET /documents/{id}/content`. `sheet` and
 *  `cell` (A1) open a workbook at that cell. 415 for a PDF or an image (use the preview). */
export function getReplyFileContent(
  engagementId: string,
  askId: string,
  replyId: string,
  fileId: string,
  at?: { sheet: string; cell: string }
): Promise<DocumentContent> {
  const query = at ? `?sheet=${encodeURIComponent(at.sheet)}&cell=${encodeURIComponent(at.cell)}` : "";
  return api<DocumentContent>(`${fileRoute(engagementId, askId, replyId, fileId)}/content${query}`);
}

/** Page n (from 1) of a PDF as a PNG: the address for an <img>. */
export function replyFilePagePath(engagementId: string, askId: string, replyId: string, fileId: string, page: number): string {
  return apiPath(`${fileRoute(engagementId, askId, replyId, fileId)}/pages/${page}/image`);
}

export interface SuggestedFolder {
  key: string;
  path: string[];
  reason?: string;
}

export interface ReplaceChoice {
  document_id: string;
  file_name: string;
  facility: string | null;
  period: string | null;
  period_start?: string | null;
  period_end?: string | null;
  folder?: string[];
  /** The suggested document only. */
  accepted_values?: number;
  reason?: string;
}

/** Where a reply's file could go (requests.md, placement-suggestions). */
export interface PlacementSuggestions {
  folder: SuggestedFolder | null;
  /** Every valid folder_key, with its path. */
  folders: SuggestedFolder[];
  replace: ReplaceChoice | null;
  documents: ReplaceChoice[];
  /** The suggestion used what Sustentra's AI read in the file (else it is the structural one). */
  ai_used: boolean;
  /** The file is still being read: ask again later. */
  ai_pending: boolean;
}

export interface FiledAnswer {
  document_id: string;
  document: { document_id: string; file_name: string; processing_run: unknown | null };
  already_saved: boolean;
  action: "saved" | "replaced";
  folder_key: string;
  folder_path: string[];
  created_folder?: { id: string; name: string };
  /** Replace only. */
  replaced_document_id?: string;
  old_accepted_values_set_aside?: number;
}

export function getPlacementSuggestions(engagementId: string, askId: string, replyId: string, fileId: string, options?: { background: boolean }): Promise<PlacementSuggestions> {
  return api<PlacementSuggestions>(`${fileRoute(engagementId, askId, replyId, fileId)}/placement-suggestions`, options);
}

/** Save the file into a folder: folder_key from folders[]; a new folder's name only under block:summary. */
export function saveReplyFile(engagementId: string, askId: string, replyId: string, fileId: string, folderKey: string, newFolderLabel: string | null): Promise<FiledAnswer> {
  return api<FiledAnswer>(`${fileRoute(engagementId, askId, replyId, fileId)}/save`, {
    method: "POST",
    body: { folder_key: folderKey, new_folder_label: newFolderLabel },
  });
}

/** Replace a document with the file: document_id from documents[] (or replace). */
export function replaceWithReplyFile(engagementId: string, askId: string, replyId: string, fileId: string, documentId: string): Promise<FiledAnswer> {
  return api<FiledAnswer>(`${fileRoute(engagementId, askId, replyId, fileId)}/replace`, { method: "POST", body: { document_id: documentId } });
}

/** A Save to / Replace refusal, by the contract's code. */
const FILE_CODE_TEXT: Record<string, string> = {
  already_placed: "This file was already saved or used to replace a document. The thread shows where.",
  invalid_folder: "That folder is no longer there. Pick another one.",
  invalid_folder_label: "That folder name can't be used.",
  new_folder_not_allowed: "A new folder can only be made under Summary documents and workbook.",
  too_many_folders: "Summary documents and workbook has the most folders it can have.",
  folder_exists: "A folder with that name is already there.",
  empty_file: "The file is empty.",
  invalid_file: "The file can't be read.",
  file_changed: "The file changed since it was sent. Reload the thread.",
  already_superseded: "That document was already replaced by another one.",
  document_set_aside: "That document was withdrawn or marked as a duplicate, so it can't be replaced.",
  kind_mismatch: "A summary document is replaced only by a summary file, and a supporting document only by a supporting file.",
  document_not_found: "That document is no longer in this engagement.",
  preview_not_available: "Preview isn't available for this file type. Download it to open it.",
  opening_file_not_placeable: "This file came with the request, not from the client, so it can't be saved or used to replace a document.",
};

export function replyFileMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = (error.body as { detail?: unknown } | null)?.detail;
    if (typeof detail === "string" && FILE_CODE_TEXT[detail]) return FILE_CODE_TEXT[detail];
  }
  return threadMessage(error);
}
