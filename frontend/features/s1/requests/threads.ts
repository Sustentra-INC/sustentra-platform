import type { Ask } from "../types/requests";

/**
 * A request's thread (W-05): everything said after the request itself. The request is the first
 * message and is read from the Ask (who raised it, what is needed, the document it was raised on),
 * so the stored Ask does not change and live mode keeps working on today's data.
 *
 * Demo: threads are saved with the demo state; attached files are kept in the browser
 * (threadFiles.ts). Live: the API stores no thread yet.
 * TODO(backend): store request replies, internal notes, attachments, reopen and the reply
 * read-state, see W-12. Live mode keeps them in the page's state only.
 */

export interface ThreadFile {
  id: string;
  name: string;
  /** MIME type, e.g. "application/pdf". */
  type: string;
  size: number;
  /** A fixed address (the demo's seeded file); null for a file kept in the browser by its id. */
  url: string | null;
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
  /** An internal note: the client can't see it. */
  internal: boolean;
  files: ThreadFile[];
  /** A line the app adds when a file is saved or replaced (W-07): small and muted, not a reply. */
  system?: boolean;
}

/** What was done with a reply file (W-07). */
export interface FileAction {
  kind: "saved" | "replaced";
  /** False in live mode: uploaded, and filed by the backend once it reads it (the folder isn't sent). */
  filed: boolean;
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
  /** Files on the request itself, the first message (a New request's attachment, W-06). */
  requestFiles?: ThreadFile[];
  /** Replies and notes after the request, oldest first. */
  messages: ThreadMessage[];
  /** When the team last opened the thread: a client message after it is new. */
  seenAt?: string | null;
  /** Reopened after it was closed. */
  reopenedAt?: string | null;
  /** Closed again after a reopen (the request's own resolution is the first close). */
  closedAt?: string | null;
  closedBy?: string | null;
  /** Per reply file id: saved to Supporting documents, or replaced a document there. */
  fileActions?: Record<string, FileAction>;
  /** The document that answers the request: the last file saved or replaced. Closing records it. */
  answer?: { fileName: string; documentId: string } | null;
}

export type RequestThreads = Record<string, RequestThread>;

export const EMPTY_THREAD: RequestThread = { messages: [] };

const later = (a?: string | null, b?: string | null) => Boolean(a && (!b || a > b));

/** Closed: resolved and not reopened since, or closed again after a reopen. */
export function isClosed(ask: Ask, thread: RequestThread | undefined): boolean {
  if (ask.state !== "resolved") return false;
  if (!later(thread?.reopenedAt, ask.resolution?.at)) return true;
  return later(thread?.closedAt, thread?.reopenedAt);
}

/** Who closed it and when: the latest close. */
export function closedBy(ask: Ask, thread: RequestThread | undefined): { by: string; at: string } | null {
  if (!isClosed(ask, thread)) return null;
  if (thread?.closedAt && later(thread.reopenedAt, ask.resolution?.at)) return { by: thread.closedBy ?? "", at: thread.closedAt };
  return ask.resolution ? { by: ask.resolution.by, at: ask.resolution.at } : null;
}

/** The last message the client can see, or null. */
export function lastVisible(thread: RequestThread | undefined): ThreadMessage | null {
  const visible = (thread?.messages ?? []).filter((m) => !m.internal && !m.system);
  return visible.length ? visible[visible.length - 1] : null;
}

/** Waiting on the team: the client wrote last (and since any reopen). */
export function awaitsReview(thread: RequestThread | undefined): boolean {
  const last = lastVisible(thread);
  return Boolean(last && last.author.role === "client" && !later(thread?.reopenedAt, last.at));
}

/** A client message the team has not opened yet. */
export function newReply(thread: RequestThread | undefined): { files: boolean } | null {
  const fresh = (thread?.messages ?? []).filter((m) => m.author.role === "client" && !m.system && later(m.at, thread?.seenAt));
  return fresh.length ? { files: fresh.some((m) => m.files.length > 0) } : null;
}

/** Messages the client sees, the request itself included; and their files (not the raised-on document). */
export function replyCounts(thread: RequestThread | undefined): { replies: number; files: number } {
  const visible = (thread?.messages ?? []).filter((m) => !m.internal && !m.system);
  const files = (thread?.requestFiles?.length ?? 0) + visible.reduce((n, m) => n + m.files.length, 0);
  return { replies: 1 + visible.length, files };
}

/** The latest thing that happened to the request. */
export function lastActivity(ask: Ask, thread: RequestThread | undefined): string {
  const times = [
    ask.raisedAt,
    ...ask.history.map((h) => h.at),
    ...(thread?.messages ?? []).map((m) => m.at),
    thread?.reopenedAt ?? "",
    thread?.closedAt ?? "",
  ];
  return times.reduce((a, b) => (b > a ? b : a), "");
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

/* ---------------------------------------------------------------- demo seed */

/** The demo's one client reply: Dana sends the portal copy of the bill the unreadable scan was. */
export const SEED_THREADS: RequestThreads = {
  "ASK-SEED-1": {
    seenAt: null,
    messages: [
      {
        id: "MSG-SEED-1",
        author: { name: "Dana Whitfield", initials: "DW", role: "client", company: "Cascade Provisions Co." },
        at: "2025-09-16T15:40:00Z",
        text: "The scan came off our old office printer. Here is the portal copy of the August electricity bill for Modesto Bottling.",
        internal: false,
        files: [
          {
            id: "FILE-SEED-1",
            name: "modesto_electricity_aug_2025.pdf",
            type: "application/pdf",
            size: 2979,
            url: "/demo/requests/modesto_electricity_aug_2025.pdf",
          },
        ],
      },
    ],
  },
};
