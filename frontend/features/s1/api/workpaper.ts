import { api } from "../../../lib/api";
import type { DocumentDecision } from "../types";
import type { Ask } from "../types/requests";
import type { Examination, Finding } from "../types/verification";

/**
 * The verifier's own work on an engagement, saved in the backend (migration 0012):
 * evidence requests, findings and examination states. One item per object, keyed by
 * its id; saving an item again replaces it.
 */

export type WorkpaperKind = "ask" | "finding" | "examination" | "document";

export interface WorkpaperItem {
  kind: WorkpaperKind;
  item_key: string;
  payload: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface SavedWorkpaper {
  asks: Ask[];
  findings: Finding[];
  examinations: Record<string, Examination>;
  documents: Record<string, DocumentDecision>;
}

/** Item keys allow letters, digits and : . _ - only. */
export function workpaperKey(id: string): string {
  return id.replace(/[^A-Za-z0-9:._-]/g, "_").slice(0, 200) || "item";
}

export async function loadWorkpaper(engagementId: string): Promise<SavedWorkpaper> {
  const { items } = await api<{ items: WorkpaperItem[] }>(
    `/engagements/${encodeURIComponent(engagementId)}/workpaper-items`
  );
  const saved: SavedWorkpaper = { asks: [], findings: [], examinations: {}, documents: {} };
  for (const item of items) {
    if (item.kind === "ask") saved.asks.push(item.payload as unknown as Ask);
    else if (item.kind === "finding") saved.findings.push(item.payload as unknown as Finding);
    else if (item.kind === "document") {
      const decision = item.payload as unknown as DocumentDecision;
      saved.documents[decision.documentId] = decision;
    } else if (item.kind === "examination") {
      const { dataPointId, ...examination } = item.payload as unknown as Examination & { dataPointId: string };
      saved.examinations[dataPointId] = examination;
    }
  }
  return saved;
}

/** Who did it and when are the server's to say (R-1): it sets these on a finding and an examination, so a save never
 *  sends them, and the answer carries them. */
const SERVER_STAMPS: Partial<Record<WorkpaperKind, readonly string[]>> = {
  finding: ["registeredBy", "registeredAt", "recordedBy", "recordedAt"],
  examination: ["examinedBy", "examinedByLogin", "examinedAt", "recordedBy", "recordedAt"],
};

type Note = { id?: unknown } & Record<string, unknown>;

/** The item as a save sends it: no actor or time. A document's notes go as their id and text (the server stamps a new
 *  one and keeps a stored one); an older note with no id goes whole, because the server finds it by its author, time and
 *  text. */
export function withoutServerStamps(kind: WorkpaperKind, payload: object): object {
  const fields = SERVER_STAMPS[kind];
  const rest: Record<string, unknown> = { ...(payload as Record<string, unknown>) };
  if (fields) for (const field of fields) delete rest[field];
  if (kind === "document" && Array.isArray(rest.notes)) {
    rest.notes = (rest.notes as Note[]).map((n) => (typeof n?.id === "string" ? { id: n.id, text: n.text } : n));
  }
  return rest;
}

export function saveWorkpaperItem(
  engagementId: string,
  kind: WorkpaperKind,
  id: string,
  payload: object
): Promise<WorkpaperItem> {
  // A document's placements change only through the Evidence move and delete actions; the server keeps what
  // it has stored, so they are not sent here (a stale copy could never undo a move).
  const stripped = withoutServerStamps(kind, payload);
  const { placements: _placements, folderId: _folderId, rereadPending: _pending, ...rest } = stripped as {
    placements?: unknown;
    folderId?: unknown;
    rereadPending?: unknown;
  };
  void [_placements, _folderId, _pending];
  return api<WorkpaperItem>(
    `/engagements/${encodeURIComponent(engagementId)}/workpaper-items/${kind}/${encodeURIComponent(workpaperKey(id))}`,
    { method: "PUT", body: { payload: kind === "document" ? rest : stripped } }
  );
}

/** The notes on screen with what the server stored: a note with a string id takes the stored one of that id; a note with
 *  no id is never matched to, or replaced by, another. */
export function mergeStoredNotes<T extends { id?: unknown }>(held: T[], stored: T[]): T[] {
  const byId = new Map(stored.filter((n) => typeof n.id === "string").map((n) => [n.id as string, n]));
  return held.map((n) => (typeof n.id === "string" ? (byId.get(n.id) ?? n) : n));
}
