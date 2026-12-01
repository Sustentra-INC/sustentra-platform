import type { ReviewValue } from "../types/review";
import type { RequestThreads } from "./threads";
import { valueCards } from "../utils/valueCards";

/**
 * Documents that arrived on Supporting documents from Requests (W-08, Claire's artboard 6): a reply
 * file saved to a folder, or one that replaced a document. Worked out from the request threads'
 * file actions and the documents' values, so it is the same in the demo and live.
 */

export interface RequestArrival {
  documentId: string;
  fileName: string;
  kind: "saved" | "replaced";
  /** Where it went, as a path. Live mode doesn't send the folder yet, so it shows as Supporting documents. */
  path: string;
  oldFile: string | null;
  oldDocumentId: string | null;
  /** How many values the replaced document had. */
  oldValues: number;
  by: string;
  at: string;
  /** Its values, counted as the document view's cards (as Accept all counts them). */
  values: number;
  /** Cards still waiting for a person: neither accepted nor corrected. */
  waiting: number;
}

const decided = (v: ReviewValue) => v.reviewState === "accepted" || v.reviewState === "corrected";

/**
 * Every document saved or replaced from a request reply, newest first (one per document). Live mode passes the
 * Supporting documents tree's counts (`values`, `valuesToAccept`), so every number comes from the server; the demo
 * counts the document view's cards.
 */
export function requestArrivals(
  threads: RequestThreads,
  values: ReviewValue[],
  serverCounts?: ReadonlyMap<string, { values: number; toAccept: number }>
): RequestArrival[] {
  const byDoc = new Map<string, ReviewValue[]>();
  for (const v of values) byDoc.set(v.documentId, [...(byDoc.get(v.documentId) ?? []), v]);
  const out = new Map<string, RequestArrival>();
  for (const thread of Object.values(threads)) {
    const names = new Map([...(thread.requestFiles ?? []), ...thread.messages.flatMap((m) => m.files)].map((f) => [f.id, f.name]));
    for (const [fileId, action] of Object.entries(thread.fileActions ?? {})) {
      const own = byDoc.get(action.documentId) ?? [];
      const arrival: RequestArrival = {
        documentId: action.documentId,
        fileName: action.fileName ?? names.get(fileId) ?? action.documentId,
        kind: action.kind,
        path: action.filed && action.path ? action.path : "Supporting documents",
        oldFile: action.oldFile ?? null,
        oldDocumentId: action.oldDocumentId ?? null,
        oldValues: !action.oldDocumentId
          ? 0
          : serverCounts
            ? (serverCounts.get(action.oldDocumentId)?.values ?? 0)
            : valueCards(byDoc.get(action.oldDocumentId) ?? []).length,
        by: action.by,
        at: action.at,
        values: serverCounts ? (serverCounts.get(action.documentId)?.values ?? 0) : valueCards(own).length,
        waiting: serverCounts ? (serverCounts.get(action.documentId)?.toAccept ?? 0) : valueCards(own.filter((v) => !decided(v))).length,
      };
      const seen = out.get(action.documentId);
      if (!seen || seen.at < arrival.at) out.set(action.documentId, arrival);
    }
  }
  return [...out.values()].sort((a, b) => b.at.localeCompare(a.at));
}

/** The banner shows while a document has values waiting, unless it was dismissed and nothing new arrived since. */
export function bannerArrivals(arrivals: RequestArrival[], dismissed: string[]): RequestArrival[] {
  const waiting = arrivals.filter((a) => a.waiting > 0);
  const seen = new Set(dismissed);
  return waiting.some((a) => !seen.has(a.documentId)) ? waiting : [];
}

/** When it was saved: "Nov 28, 11:20 AM", the year only when it is not this one. */
export function formatSavedAt(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    ...(d.getFullYear() === new Date().getFullYear() ? {} : { year: "numeric" }),
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

/** The documents a from-request document replaced, by the replaced document's id. */
export function replacedBy(arrivals: RequestArrival[]): Map<string, RequestArrival> {
  return new Map(arrivals.filter((a) => a.oldDocumentId).map((a) => [a.oldDocumentId!, a]));
}

/** A document replaced from Requests stays on record and opens read-only: its values are set aside. */
export function markReplaced(values: ReviewValue[], threads: RequestThreads): ReviewValue[] {
  const by = new Map<string, string>();
  for (const thread of Object.values(threads)) {
    const names = new Map([...(thread.requestFiles ?? []), ...thread.messages.flatMap((m) => m.files)].map((f) => [f.id, f.name]));
    for (const [fileId, action] of Object.entries(thread.fileActions ?? {})) {
      if (action.oldDocumentId) by.set(action.oldDocumentId, action.fileName ?? names.get(fileId) ?? "a newer document");
    }
  }
  if (!by.size) return values;
  return values.map((v) =>
    by.has(v.documentId) ? { ...v, withdrawn: true, withdrawnReason: `Superseded by ${by.get(v.documentId)}. Kept on record.` } : v
  );
}
