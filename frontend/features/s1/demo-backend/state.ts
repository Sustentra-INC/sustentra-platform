/**
 * What the demo backend remembers for the tab: the engagement settings the screens save
 * (lines added in Evidence, recalculation inputs) and each document's saved decision
 * (placement moves). The app writes the engagement here in fixture mode instead of PATCHing it.
 */
import type { EngagementConfig } from "../types/engagement";
import type { DocumentDecision, EvidenceItem } from "../types/evidence";
import type { ReviewValue } from "../types/review";
import type { TreeFromRequest } from "../api/evidenceTree";

/**
 * What a sign-off depends on (comments-and-signoff.md, stale_parts), as change counters: each goes up when that part of
 * the engagement changes, so the demo's sign-offs go stale as the server's do. The first hand-over of a part (on load)
 * is not a change. Saved with the demo's sign-offs, so a reload keeps them.
 */
export type DemoPart = "methodology" | "values" | "lines" | "settings" | "documents";
const NO_CHANGES: Record<DemoPart, number> = { methodology: 0, values: 0, lines: 0, settings: 0, documents: 0 };
let changes: Record<DemoPart, number> = { ...NO_CHANGES };

export function bumpDemoPart(part: DemoPart): void {
  changes = { ...changes, [part]: changes[part] + 1 };
}

export function demoParts(): Readonly<Record<DemoPart, number>> {
  return changes;
}

export function setDemoParts(saved: unknown): void {
  const s = (saved ?? {}) as Partial<Record<DemoPart, unknown>>;
  changes = Object.fromEntries((Object.keys(NO_CHANGES) as DemoPart[]).map((p) => [p, typeof s[p] === "number" ? s[p] : 0])) as Record<DemoPart, number>;
}

/** A part's fingerprint as last handed over: a different one later is a change. */
const seen = new Map<DemoPart | "addedDocs", string>();
function handOver(part: DemoPart, key: DemoPart | "addedDocs", fingerprint: string): void {
  const before = seen.get(key);
  seen.set(key, fingerprint);
  if (before !== undefined && before !== fingerprint) bumpDemoPart(part);
}

let engagement: EngagementConfig | null = null;
const decisions = new Map<string, DocumentDecision>();

/** The Supporting documents structure (lines, folders, fuel names) is the documents part; the rest is Setup's. */
const DOCUMENT_KEYS = new Set(["evidenceLines", "evidenceFolders", "evidenceLevel2Names"]);

export function setDemoEngagement(next: EngagementConfig): void {
  engagement = next;
  const entries = Object.entries(next as unknown as Record<string, unknown>);
  handOver("settings", "settings", JSON.stringify(entries.filter(([k]) => !DOCUMENT_KEYS.has(k))));
  handOver("documents", "documents", JSON.stringify(entries.filter(([k]) => DOCUMENT_KEYS.has(k))));
}

export function demoEngagement(): EngagementConfig | null {
  return engagement;
}

export function saveDemoDecision(decision: DocumentDecision): void {
  decisions.set(decision.documentId, decision);
  bumpDemoPart("documents");
}

export function demoDecisions(): ReadonlyMap<string, DocumentDecision> {
  return decisions;
}

/** The decisions a reload brings back (saved with the demo's state). A hand-over, not a change: no counter moves. */
export function setDemoDecisions(saved: Record<string, DocumentDecision> | null | undefined): void {
  decisions.clear();
  for (const decision of Object.values(saved ?? {})) if (decision?.documentId) decisions.set(decision.documentId, decision);
}

/** Every saved decision, for the demo's saved state. */
export function demoDecisionsSnapshot(): Record<string, DocumentDecision> {
  return Object.fromEntries(decisions);
}

/**
 * Documents the demo added after it loaded: reply files saved or replaced from Requests (W-07),
 * with their values as the app holds them (so accepting one counts). The app hands them over
 * whenever its documents change; the line model reads them with the fixture documents.
 */
let added: { items: EvidenceItem[]; values: ReviewValue[] } = { items: [], values: [] };

export function setDemoAddedDocuments(items: EvidenceItem[], values: ReviewValue[]): void {
  added = { items, values };
  handOver("documents", "addedDocs", items.map((d) => d.documentId).join("|"));
}

export function demoAddedDocuments(): { items: EvidenceItem[]; values: ReviewValue[] } {
  return added;
}

/**
 * Every value as the app holds it, accepts and corrections included (W-13): the Supporting
 * documents tree counts accepted values from these for every document. Null until the app hands
 * them over (then the fixtures are read); Reset brings the app back to the fixtures.
 */
let appValues: ReviewValue[] | null = null;

export function setDemoValues(values: ReviewValue[] | null): void {
  appValues = values;
  // An accept, a correction or Accept all: the values part changed.
  if (values) handOver("values", "values", values.map((v) => `${v.id}:${v.reviewState}:${v.value}`).join("|"));
}

export function demoValues(): ReviewValue[] | null {
  return appValues;
}

/**
 * The values as the document view shows them (requests and replaced documents applied): what the demo's Accept all
 * preview and POST read, as the server reads its own. Null until the app hands them over.
 */
let reviewView: ReviewValue[] | null = null;

export function setDemoReviewView(values: ReviewValue[] | null): void {
  reviewView = values;
}

export function demoReviewView(): ReviewValue[] | null {
  return reviewView;
}

/**
 * Documents saved or replaced from a request's reply (W-07), by document id: the tree's `fromRequest` and the
 * arrivals' source. The request threads module writes it whenever a file is placed (and when its state is read back).
 */
let fromRequests = new Map<string, TreeFromRequest & { fileName: string; folderPath: string[]; byUserId: string }>();

export function setDemoFromRequests(next: typeof fromRequests): void {
  fromRequests = next;
}

export function demoFromRequests(): ReadonlyMap<string, TreeFromRequest & { fileName: string; folderPath: string[]; byUserId: string }> {
  return fromRequests;
}

/** When this user last dismissed the "arrived from requests" banner (the demo has one user). */
let arrivalsDismissedAt: string | null = null;
const arrivalsOpened = new Set<string>();
export const demoArrivalsOpened = (): string[] => [...arrivalsOpened].sort();
export function addDemoArrivalOpened(documentId: string): void {
  arrivalsOpened.add(documentId);
}
export function setDemoArrivalsOpened(documentIds: string[]): void {
  arrivalsOpened.clear();
  documentIds.forEach((d) => arrivalsOpened.add(d));
}

export function setDemoArrivalsDismissedAt(at: string | null): void {
  arrivalsDismissedAt = at;
}

export function demoArrivalsDismissedAt(): string | null {
  return arrivalsDismissedAt;
}
