/**
 * A request's thread (W-05): everything said after the request itself. The request is the first
 * message and is read from the Ask (who raised it, what is needed, the document it was raised on),
 * so the stored Ask does not change and live mode keeps working on today's data.
 *
 * The replies are the server's (GET .../thread, api/requestThreads.ts; the demo backend answers the same routes).
 * What the page still keeps per request: the Save to / Replace records (S-07). A New request's files are the server's
 * opening message (DA-2).
 * Team-only notes on a request are Notes (comments API, target `request`), never part of the thread.
 */

export interface ThreadFile {
  id: string;
  name: string;
  /** MIME type, e.g. "application/pdf". */
  type: string;
  size: number;
  /** Where it downloads from: the server's download route (the demo's fixed address); null for a file kept in the
   *  browser by its id (a demo note's file). */
  url: string | null;
  /** The reply it came on: the server's routes (preview, Save to, Replace) name the file by reply and file. */
  replyId?: string;
  /** The server's page count (a PDF's pages; an image is one), when it knows it. */
  pageCount?: number | null;
  /** What the server says became of it: saved or used to replace a document. */
  placed?: FileAction;
}

export interface ThreadAuthor {
  name: string;
  initials: string;
  role: "team" | "client";
  /** A team member's title, e.g. "Engagement Manager". */
  title?: string;
  /** A client's company. */
  company?: string;
}

export interface ThreadMessage {
  id: string;
  author: ThreadAuthor;
  at: string;
  text: string;
  files: ThreadFile[];
  /** A line the app adds when a file is saved or replaced (W-07): small and muted, not a reply. */
  system?: boolean;
  /** A response the client gave outside the portal, added by the team member named as its author. */
  clientResponse?: boolean;
  /** A deleted reply: shown as a tombstone. */
  deleted?: boolean;
  /** Written by the signed-in person: they can delete it. */
  mine?: boolean;
}

/** What was done with a reply file (W-07). */
export interface FileAction {
  kind: "saved" | "replaced";
  /** The reply file's name (the replies themselves are the server's). */
  fileName?: string;
  /** Placed by the server (always, since S-07). */
  filed: boolean;
  /** Replace: how many of the old document's accepted values were set aside. */
  setAside?: number;
  documentId: string;
  /** The Supporting documents folder, as a path: where it was saved, or where the replaced document sat. */
  path?: string;
  /** Replaced: the document it took the place of. */
  oldFile?: string;
  oldDocumentId?: string;
  at: string;
  by: string;
}

export interface RequestThread {
  /** Files on the request itself, the first message: the server's opening message (DA-2), read with the thread. The
   *  page never keeps these. */
  requestFiles?: ThreadFile[];
  /** Replies after the request, oldest first. */
  messages: ThreadMessage[];
  /** Per reply file id: saved to Supporting documents, or replaced a document there. */
  fileActions?: Record<string, FileAction>;
  /** The document that answers the request: the last file saved or replaced. Closing records it. */
  answer?: { fileName: string; documentId: string } | null;
}

export type RequestThreads = Record<string, RequestThread>;

export const EMPTY_THREAD: RequestThread = { messages: [] };

/** Messages the client sees, the request itself included, and their files: before the server's tree has answered. */
export function replyCounts(thread: RequestThread | undefined): { replies: number; files: number } {
  const visible = (thread?.messages ?? []).filter((m) => !m.system && !m.deleted);
  const files = (thread?.requestFiles?.length ?? 0) + visible.reduce((n, m) => n + m.files.length, 0);
  return { replies: 1 + visible.length, files };
}

/** Files a reply can carry. */
export const ATTACH_TYPES: Record<string, string> = {
  pdf: "application/pdf",
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  xls: "application/vnd.ms-excel",
  csv: "text/csv",
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
};
export const ATTACH_MAX_BYTES = 25 * 1024 * 1024;

/** Why a file can't be attached, or null. */
export function attachProblem(file: { name: string; size: number }): string | null {
  const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
  if (!(ext in ATTACH_TYPES)) return `${file.name} can't be attached. Use a PDF, Excel, CSV, PNG or JPG file.`;
  if (file.size > ATTACH_MAX_BYTES) return `${file.name} is over 25 MB.`;
  return null;
}

/** "PDF · 284 KB". */
export function fileMeta(file: { name: string; size: number }): string {
  const ext = (file.name.split(".").pop() ?? "file").toUpperCase();
  const kb = file.size / 1024;
  const size = kb < 1024 ? `${Math.max(1, Math.round(kb))} KB` : `${(kb / 1024).toFixed(1)} MB`;
  return `${ext} · ${size}`;
}
