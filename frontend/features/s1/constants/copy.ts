export const HALT_REASONS = {
  unsupportedFormat: "File format not supported.",
  unreadable: "File could not be read.",
  ocrFailed: "Text could not be extracted. Request a better scan, or enter values manually.",
  ocrRequired: "Photo or scan: its text is read once OCR is switched on. Ask for a text PDF meanwhile.",
  scanLimitReached: "Not read: this month's AI and scan limit is reached. It can be read later.",
  scanLimitUnchecked: "Not read: the scan limit could not be checked. It will be retried.",
  passwordProtected: "Password-protected: ask the client for a copy without a password.",
  noTemplate: "No extraction template exists for this document type.",
  typeUnknown: "We couldn't tell what kind of document this is. Choose its type in Supporting documents.",
  multiFacility: "Multi-facility document · splitting is not supported in V1.",
  pipeline: "Processing failed. Retry available.",
  documentTooLong: "Too many pages to read in one file. Split it into smaller files and upload them separately.",
} as const;

/** Claude's reading of a document's type (backend services/ai_routing.py). */
export const AI_TYPE = {
  suggested: "Type suggested by Sustentra's AI, please confirm",
  toCheck: "Type to check",
  disagreesOn: (rulesType: string, claudeType: string) =>
    `The rules chose ${rulesType}, but Sustentra's AI read the document as ${claudeType}. The type was not changed.`,
  otherTypes: (names: string[]) => `Parts of this document read as ${names.join(", ")}: it may hold several documents.`,
} as const;

/** A read by Sustentra's AI that stopped before the end of the document (backend document_parts.read_in_part). */
export const READ_IN_PART = {
  pages: (notRead: string) => `Read in part: ${notRead} not read.`,
} as const;

/** Claude's facility suggestion for a bill that names none (backend services/ai_facility.py). */
export const AI_FACILITY = {
  suggested: "Facility suggested by Sustentra's AI",
  place: (facilityName: string) => `Place on ${facilityName}`,
  several: (quotes: string[]) => `The document points at more than one facility: ${quotes.join("; ")}. Choose the right one.`,
} as const;

/** Claude's reading of a value (backend services/ai_extraction.py). */
export const AI_VALUE = {
  suggested: "Suggested by Sustentra's AI",
  suggestedHelp: "Sustentra's AI read this where the rules found nothing. Check it against the page, then accept or correct it.",
  conflict: "Sustentra's AI read two different values here",
  conflictHelp: "Sustentra's AI read another value for this field elsewhere in the document. Check the page.",
  disagrees: "Sustentra's AI read a different value here",
  disagreesHelp: "The rules read the value above and kept it. Sustentra's AI read another: check the page.",
  /** AI-first mode (ai_alternative.read_by "rules"): the value above is Sustentra's AI's, the other the existing reader's. */
  rulesDisagree: "The existing reader read a different value here",
  rulesDisagreeHelp: "Sustentra's AI read the value above. The existing reader read another: check the page.",
  readBy: "Read by Sustentra's AI",
} as const;

/** Rejecting a value read from a document (a reviewer's decision, with a reason). */
export const REJECT = {
  button: "Reject",
  prompt: "Why is this value not used?",
  confirm: "Reject value",
  notUsed: "Not used in the calculation.",
  failed: "Reject not saved, back to review.",
} as const;

/** "Accept all" leaves out a value the reading flagged; the note says how many and why. */
/** "Accept all N" on a document: why it leaves values, and why it isn't offered (supporting-documents.md, accept-all). */
export const ACCEPT_ALL = {
  /** skipped[].reason, for the values that need a look first. */
  reasons: {
    flagged: "with a warning",
    ai_reading: "suggested by Sustentra's AI",
    ai_disagrees: "where the two readers read different values",
    date_missing: "on a bill with no accepted service dates",
    empty: "not found on the document",
    invalid: "that can't be read as a value",
    category_locked: "in a locked category",
    partly_read: "from a read that stopped partway",
    awaiting_evidence: "waiting for the client's evidence",
    edit_not_accepted: "with a saved edit that isn't accepted",
  } as Record<string, string>,
  /** A held value Sustentra's AI read differently: what it read, or null when the server sent none. */
  aiDisagrees: (read: string | null) => `Sustentra's AI read ${read ?? "a different value"} here: check it`,
  /** AI-first mode: the held value is Sustentra's AI's, and the existing reader read another. */
  rulesDisagree: (read: string | null) => `The existing reader read ${read ?? "a different value"} here: check it`,
  left: (parts: string[]) => `Left for you: ${parts.join(", ")}.`,
  processing: "Still being read. Accept all is available when the read finishes.",
  document_set_aside: "This document is in Excluded documents, so its values can't be accepted.",
  reference_document: "A summary document is kept for reference: its values aren't accepted.",
  engagement_archived: "This engagement is archived, so values can't be accepted.",
  busy: "Someone else was saving on this document at the same moment.",
  failed: "Couldn't check what Accept all would take.",
  changed: (values: string) => `The document changed. ${values} now.`,
} as const;

/** The popover that explains an AI suggestion (backend services/methodology_explanation.py). */
export const AI_EXPLAIN = {
  why: "Why",
  evidence: "Evidence",
  checks: "Checks passed",
  implied: "Implied",
  noChecks: "No further checks are recorded for this suggestion.",
  noEvidence: "No quote is recorded for this suggestion.",
  readBy: (when: string) => `Read by Sustentra's AI${when ? ` \u00b7 ${when}` : ""}`,
  dialog: "Why Sustentra's AI suggested this",
} as const;

/** A re-read changed what a reviewer had decided on (backend S1-BE-014). */
export const REREAD = {
  again: "Review it again",
  reviewAgain: "The document was re-read and this value changed. Review it again.",
  valueChanged: "The document was re-read and the extracted value changed since this was reviewed.",
} as const;

export const EXACT_COPY = {
  noEvidenceYet: "No evidence yet",
  noDocumentsMatch: "No documents match this filter",
  filterActive: "Counts above are engagement-wide. The table below is filtered.",
  railMagnitude: "not yet evaluated",
  sourceLocationMissing: "page location not available",
  valueAbsent: "not found",
  dependencyBlocked:
    "In-scope field list is not available yet. Completeness will render here when the dependency is available.",
  manualEntryHeader: "Opened for manual entry · no machine read this document.",
  manualEntryFieldList:
    "Every field is empty and enterable · extraction never ran on this document, so there is no machine reading to check. The field list is the one this document type is defined as carrying.",
  manualEntrySource:
    "No extracted span for any field on this document · extraction was blocked, so nothing was read. Values keyed here are marked human-keyed permanently.",
  manualEntryInput:
    "Keying the value is the review · you are the source, so there is nothing for a machine reading to be checked against. The field goes straight to reviewed and is marked human-keyed permanently.",
  glossaryIntro:
    "The words are the contract. These terms are not interchangeable, and this is the only place they are defined · no search, no articles, no categories, because a stale explanation is worse than none.",
  manualEntryNoFieldList: "No field list is defined for this document type yet.",
} as const;
