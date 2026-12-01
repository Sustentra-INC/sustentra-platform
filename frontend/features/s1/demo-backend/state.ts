/**
 * What the demo backend remembers for the tab: the engagement settings the screens save
 * (lines added in Evidence, recalculation inputs) and each document's saved decision
 * (placement moves). The app writes the engagement here in fixture mode instead of PATCHing it.
 */
import type { EngagementConfig } from "../types/engagement";
import type { DocumentDecision, EvidenceItem } from "../types/evidence";
import type { ReviewValue } from "../types/review";

let engagement: EngagementConfig | null = null;
const decisions = new Map<string, DocumentDecision>();

export function setDemoEngagement(next: EngagementConfig): void {
  engagement = next;
}

export function demoEngagement(): EngagementConfig | null {
  return engagement;
}

export function saveDemoDecision(decision: DocumentDecision): void {
  decisions.set(decision.documentId, decision);
}

export function demoDecisions(): ReadonlyMap<string, DocumentDecision> {
  return decisions;
}

/**
 * Documents the demo added after it loaded: reply files saved or replaced from Requests (W-07),
 * with their values as the app holds them (so accepting one counts). The app hands them over
 * whenever its documents change; the line model reads them with the fixture documents.
 */
let added: { items: EvidenceItem[]; values: ReviewValue[] } = { items: [], values: [] };

export function setDemoAddedDocuments(items: EvidenceItem[], values: ReviewValue[]): void {
  added = { items, values };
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
