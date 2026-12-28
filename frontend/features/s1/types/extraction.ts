import type { FieldState, ReviewStatus, ValueProperty } from "./states";

export interface SourceLocationPage {
  kind: "page";
  page: number;
  region: { x: number; y: number; w: number; h: number } | null;
}

export interface SourceLocationCells {
  kind: "cells";
  sheet: string;
  range: string;
}

/** Where a reviewer put a value (B-1), in the source-reference form. */
export type ReviewedLocation =
  | { kind: "page"; page_number: number; bounding_box: { x: number; y: number; width: number; height: number } }
  | { kind: "cell"; sheet_name: string | null; cell_or_range: string }
  | { kind: "line"; line: number };

export type SourceLocation = SourceLocationPage | SourceLocationCells;

export interface ExtractedField {
  documentId: string;
  canonicalTypeId: string | null;
  fieldKey: string;
  reviewToken?: string;
  fieldLabel: string;
  value: string | null;
  unit: string | null;
  /** A converted second quantity: the unit word the bill prints for it. */
  printedUnit?: string;
  valueProperties: ValueProperty[];
  /** Flag ai_disagrees: the other reader's value (the value above is unchanged). `readBy: "rules"`: AI-first mode,
   *  the value above is Sustentra's AI's and this one the existing reader's; null: this one is Sustentra's AI's. */
  aiAlternative?: { value: string | null; unit: string | null; quote: string | null; page: number | null; readBy?: "rules" | null };
  fieldState: FieldState;
  snippet: string | null;
  snippetContext: string | null;
  location: SourceLocation | null;
  reviewStatus: ReviewStatus;
  correctedValue: string | null;
  /** The unit the reviewer set when correcting, if they changed it. */
  correctedUnit?: string | null;
  /** Every validation flag the backend set on this value, as sent (valueProperties keeps only the known ones). */
  validationFlags?: string[];
  /** Why the reviewer rejected the value (the decision's note). */
  rejectionReason?: string | null;
  /** Who made the latest review decision, and when (from the API). */
  reviewedBy?: string | null;
  /** The reviewer's initials, as the server says them (Engagement setup). */
  reviewedByInitials?: string | null;
  reviewedAt?: string | null;
  /** When the system read this value off the document (the read's own time, not the upload's). */
  readAt?: string | null;
  valueOrigin: "extracted" | "computed" | "verifier_determined" | "assigned";
  /** Which record of the document this value belongs to (a bill can hold several); null for a single record. */
  recordIndex?: number | null;
  /** B-1: where a reviewer put this value on the file; the box is drawn here, not at the read's own place. */
  reviewedLocation?: ReviewedLocation | null;
  /** B-1: the decision a reviewer made through the highlighter; DELETE …/added-values takes it back. */
  addedDecisionId?: string;
  /** B-1: a record or field the read missed, added by hand (no read value behind it). */
  addedByHand?: boolean;
  /** The identity of a hand-made record, to group its fields by (never the record number). */
  addedRecord?: string | null;
  /** A reviewer rejected this value or asked for more evidence: it must not decide which facility a bill is on. */
  placementBlocked?: boolean;
  /** The document was re-read and an earlier decision on this value no longer applies: it needs review again. */
  rereadChanged?: boolean;
  /** The document's record leaves this value out of the review counts. */
  outsideRecord?: "no_place" | "taken_out";
  /** A correction or rejection carried over a re-read, but the extracted value changed since it was made. */
  valueChangedSinceReview?: boolean;
}

export interface ReviewQueueItem {
  documentId: string;
  filename: string;
  facility: string;
  period: string;
  reviewedCount: number;
  fieldCount: number;
}
