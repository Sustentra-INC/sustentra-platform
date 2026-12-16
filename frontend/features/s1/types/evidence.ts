import type { Actor } from "./engagement";
import type {
  FacilityState,
  PeriodState,
  ProcessingState,
  TypeReviewBand,
  EvidenceDisposition,
} from "./states";

export type EvidenceClass = "main" | "supportive";
export type EvidenceFormat = "pdf" | "image" | "xlsx" | "csv" | "docx" | "other";

export type RelationshipKind =
  | "duplicate"
  | "superseded_by"
  | "supersedes"
  | "conflicting_value";

export type DocumentProperty =
  | "poor_scan"
  | "foreign_language"
  | "password_protected";

export interface EvidenceRelationship {
  kind: RelationshipKind;
  otherDocumentId: string;
  fieldKey?: string;
}

export interface NoteEntry {
  id: string;
  author: string;
  /** ISO timestamp. */
  at: string;
  text: string;
}

export interface AiTypeReading {
  /** The words Claude cited, printed on the document. */
  quote: string;
  page: number | null;
  /** The type Claude named, as its display name (never the id). */
  typeName: string;
  used: boolean;
  disagrees: boolean;
  /** Other types parts of the document were read as (display names): it may hold several documents. */
  otherTypes?: string[];
  /** What the type read did not reach ("pages 12–40"), when it stopped in the document. */
  readInPart?: string | null;
}

export interface EvidenceItem {
  documentId: string;
  filename: string;
  downloadUrl?: string;
  format: EvidenceFormat;
  uploadedBy: Actor;
  uploadedAt: string;
  evidenceClass: EvidenceClass;
  disposition: EvidenceDisposition;
  processingState: ProcessingState;
  haltReason: string | null;
  /** Page ranges (as the server wrote them) a chunked read could not read; the values on them are missing. */
  unreadPages?: string | null;
  /** AI-first: the readers contradict on facility, fuel or kind, so the document is held for a person (the reason). */
  heldReason?: string | null;
  detectedType: string | null;
  typeReviewBand: TypeReviewBand;
  typeReviewReason: string | null;
  /** The reviewer chose or confirmed this type, so it is no longer the machine's guess. */
  typeConfirmed?: boolean;
  /** Claude's reading of the type: it set the type (`used`, to confirm) or only disagreed with the rules. */
  aiType?: AiTypeReading;
  facilityState: FacilityState;
  /**
   * Claude's suggested facility for a bill that names none: shown with its quote while the bill is unplaced and the
   * reviewer has not chosen one (utils/documentView.ts decides when). A suggestion, never a placement.
   */
  facilitySuggestion?: {
    facilityId: string;
    quote: string;
    where: string;
    /** What the facility read did not reach ("pages 12–40"). */
    readInPart?: string | null;
    /** Every facility the document's parts point at, when more than one. */
    candidates?: { facility_id: string; quote: string; page: number | null }[];
  };
  /** The account and meter number read from the bill, for the provisional placement step (utils/facilityNumbers.ts). */
  accountNumber?: string | null;
  meterNumber?: string | null;
  facilityId: string | null;
  facilityName: string | null;
  facilityCount: number | null;
  /** How a resolved facility was found: the reviewer chose it, or the document's name or address matched. */
  facilitySource?: "reviewer" | "matched";
  /**
   * Every facility this file covers, by id. Set for multi-facility files (a
   * workbook covering three sites) so the file appears under each of those
   * facilities in the filter and the Screen 3 navigator, not only under
   * "Multiple facilities". Optional; the backend adapter does not set it yet.
   */
  facilityIds?: string[];
  periodState: PeriodState;
  periodStart: string | null;
  periodEnd: string | null;
  fieldsExpected: number;
  fieldsExpectedDisplay: number | null;
  fieldsExtracted: number;
  documentProperties: DocumentProperty[];
  relationships: EvidenceRelationship[];
  reviewArea: string | null;
  note: string | null;

  // --- Revised-spec (09/16) additions. All optional so the backend adapter,
  // which does not yet populate them, keeps compiling. ---

  /** Full note history; the column shows the latest, the row expansion all. */
  notes?: NoteEntry[];
  /** How the file arrived: null = uploaded; a number = answered request n. */
  answeredRequestNumber?: number | null;
  /** Whether the file arrived since the verifier's last visit (header count). */
  arrivedSinceLastVisit?: boolean;
  /** For "partially extracted": the required fields the extractor did not find. */
  missingFields?: string[];
  /** Saved from a request's reply file (W-07): the request it answers. W-08 shows it as "New from request". */
  fromRequestId?: string;
  /** Demo only: the Supporting documents folder it was saved to (the demo's placement moves don't survive a refresh). */
  requestPlacement?: string;
  /**
   * Backend mode only: the document is waiting to be read or being read, so the row says
   * "Reading…". Set while its processing run is active; never stored.
   */
  reading?: "queued" | "in_progress";
}

/**
 * What the reviewer decided about a document, saved in the backend (workpaper item
 * "document") and laid over the machine's view of it. The recalculation honours it:
 * withdrawn, duplicate and superseded documents are left out, and the facility is used.
 */
export interface DocumentDecision {
  documentId: string;
  facilityId?: string | null;
  disposition?: EvidenceDisposition;
  note?: string | null;
  notes?: NoteEntry[];
  relationships?: EvidenceItem["relationships"];
  /** The type the reviewer set (display name); the document was re-read as that type. */
  detectedType?: string | null;
  /** The reviewer confirmed the type (the one set, or the machine's as it stood). */
  typeConfirmed?: boolean;
  /** Moves of this document between calculation lines and blocks, applied in order to where the
   *  backend first placed it. Saved with the rest of this payload, which must be merged, not replaced. */
  placements?: { from: string; to: string }[];
  /** A re-read a move asked for that has not finished; set and cleared by the server only (a save never sends it). */
  rereadPending?: { canonical_type_id: string; type_name: string; requested_at: string; error: string | null } | null;
  /** The Block 1 folder this summary document sits in; set only by the Evidence folder actions (the server keeps it). */
  folderId?: string;
}
