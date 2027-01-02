import type { ProvenanceAction } from "../components/ProvenanceLabel";
import type { SourceAnchor } from "../utils/sourceAnchor";
import type { RequestType } from "./requests";

/** Scope placement of a value. Line 2 of a card never goes blank. `scope2_both`: one reading
 *  that feeds Scope 2 location- and market-based alike (a backend electricity quantity). */
export type ScopePlacement = "general" | "scope1" | "scope2_location" | "scope2_market" | "scope2_both" | "not_placed";

export type ValueReviewState = "to_review" | "accepted" | "corrected" | "requested" | "rejected";

export type SourceKind = "pdf" | "image" | "spreadsheet" | "text";

export interface ValueRecordEntry {
  kind: "machine" | "human";
  actor: string;
  /** The actor's initials, as the server says them. */
  initials?: string;
  at: string;
  action: string;
  /** What the person did, as a code (never read from `action`'s words). Without one, no provenance label is drawn for it. */
  code?: ProvenanceAction;
  reason?: string;
  /** The ask this entry added the value to, so the card can say whether it was sent. */
  askId?: string;
  /** The ask whose outcome (resolved, withdrawn) this entry records. */
  outcomeOf?: string;
  /** Part of one "Accept all" (W-11): the Activity log shows the batch as one line. `card` is the
   *  first value of the card it was accepted with, so the line counts cards as the list does. */
  batch?: { id: string; card: string };
}

/** A value drawn on its document in the source pane: clicking it selects the value. A PDF
 *  or image value has a box on its page (`span`); a workbook, CSV or Word value has a cell,
 *  row or line (`anchor`) and the text it was read as (`rawText`). */
export interface PageMark {
  id: string;
  span: ReviewSpan | null;
  anchor?: SourceAnchor | null;
  rawText?: string | null;
  /** What the value is, for the box's tooltip and screen readers. */
  label: string;
  reviewState: ValueReviewState;
  /** Reference information has a dashed underline in place of the fill of a value. */
  kind?: "record" | "reference";
}

/** Normalized 0..1 rectangle over the rendered page — ready for real geometry. */
export interface ReviewSpan {
  page: number;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface ReviewValue {
  id: string;
  documentId: string;
  filename: string;
  documentType: string;

  // navigator placement
  facilityId: string | null;
  entityLevel?: boolean;
  notYetKnown?: boolean;
  /** Workbook section, used as the navigator child in place of a type. */
  section?: "general" | "scope1" | "scope2";

  // card content
  period: string;
  /** This value's own record's period, on a document with several records: shown on its card instead of `period`. */
  recordPeriod?: string;
  whatItIs: string;
  scope: ScopePlacement;
  value: string;
  unit: string;
  /**
   * The methodology field this value maps to — the id the backend's
   * MethodologyValue keys off. Accept carries it through so the S1->S2 handoff
   * is not a retrofit. Placeholder until the real field list arrives.
   */
  methodologyFieldId?: string;

  // review
  reviewState: ValueReviewState;
  /** When corrected, the machine value stays visible beside the change. */
  originalValue?: string | null;
  /** That value as the untouched card showed it, with its unit. */
  originalAs?: { value: string; unit: string; converted?: boolean };
  /** The unit the read gave ("" for none, and for a value added by hand). */
  readUnit?: string;
  record: ValueRecordEntry[];
  requestPreselect?: RequestType;
  /** The document was withdrawn while open: cards grey, actions disabled. */
  withdrawn?: boolean;
  withdrawnReason?: string;

  // source
  sourceKind: SourceKind;
  page: number;
  pageCount: number;
  /** null → the extractor gave no span; show the snippet and say so. */
  span?: ReviewSpan | null;
  snippet?: string | null;
  sheet?: string | null;
  cell?: string | null;
  /** Workbook, CSV, Word: the cell, row or line the value was read from. */
  anchor?: SourceAnchor | null;
  /** The text as read on the document ("96,000"), to find it within its row or line. */
  rawText?: string | null;
  /** Demo documents: where on the drawn page a reviewer highlighted this value. */
  docAnchor?: string;
  /** Backend values only: the candidate a review decision is recorded against. */
  reviewToken?: string;
  /** Backend values: which record of the document this value belongs to (null for a single record). */
  recordIndex?: number | null;
  /** B-1: the highlighter decision that made this value; "Remove" takes it back. */
  addedDecisionId?: string;
  /** B-1: no read value is behind it (a record or field the read missed). */
  addedByHand?: boolean;
  /** The extractor did not find this value on the document; the reviewer can enter it. */
  missing?: boolean;
  /**
   * Backend values: the value as the document prints it, when that reads differently from
   * `value` ("01 Feb 2025" for 2025-02-01, "182,400" kWh for 182.4 MWh). The card shows it;
   * `value` and `unit` stay what Accept records. `converted`: the unit was converted for the
   * calculation, so a quantity or heat content is corrected in the printed unit. `unitGuessed`:
   * the server sent no printed unit and `unit` is the unit field's word, which may not be what the
   * number is in ("'000 kWh" read as kWh): the card says what is used, and nothing is typed or
   * quoted in it.
   */
  asPrinted?: { value: string; unit: string; converted?: boolean; unitGuessed?: boolean };
  /** The bill says this reading was estimated by the utility, not read from the meter (backend flag `estimated_read`). The value is as printed. */
  estimatedRead?: boolean;
  /** Backend values: the reading's validation flags that are warnings (see utils/valueWarnings.ts), so
   *  "Accept all" leaves the value for the reviewer. Absent when there are none. */
  warnings?: string[];
  /** The document was re-read and an earlier decision on this value no longer applies (the card is to review). */
  rereadChanged?: boolean;
  /** Backend values: the document's record leaves this value out (it has no box there, or the reviewer took it out of the
   *  record they accepted), so it is no value to review and no count holds it. */
  outsideRecord?: "no_place" | "taken_out";
  /** A correction or rejection carried over a re-read although the extracted value changed. */
  valueChangedSinceReview?: boolean;
  /**
   * Claude read this value (backend services/ai_extraction.py). `suggested`: Claude read it where the
   * rules found nothing, so it is never pre-accepted and needs a reviewer. `conflict`: Claude read
   * another, different value elsewhere. `disagrees`: the rules read this value and Claude read another.
   */
  ai?: {
    suggested?: boolean;
    conflict?: boolean;
    disagrees?: { value: string; unit: string; quote: string; page: number | null; readBy?: "rules" | null };
  };
}
