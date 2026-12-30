import type { EvidenceItem } from "../types";
import { apiPath } from "../../../lib/api";
import { AI_TYPE, HALT_REASONS } from "../constants/copy";
import type { ProcessingRunView } from "../api/processingRuns";

export interface BackendDocumentLike {
  document_id: string;
  file_name: string;
  mime_type?: string | null;
  uploaded_by: string;
  /** The uploader's name (R-6): shown in place of the email; null when the account has none. */
  uploaded_by_name?: string | null;
  uploaded_at: string;
  processing_status: string;
  evidence_id?: string | null;
  /** The read the upload queued, when the API runs reads in the background. */
  processing_run?: ProcessingRunView | null;
  /** The latest read stopped with nothing to review (supporting-documents.md): blocked whatever the status says. */
  halted?: boolean;
  halt_code?: string | null;
  halt_reason?: string | null;
}

export function mapBackendDocumentToEvidenceItem(
  document: BackendDocumentLike,
  summary?: {
    canonical_type_id?: string | null;
    target_count?: number | null;
    candidate_count?: number | null;
    found_candidate_count?: number | null;
    canonical_type_name?: string | null;
    type_name?: string | null;
    display_name?: string | null;
    status?: string | null;
    warnings?: string[] | null;
    errors?: string[] | null;
    /** Why the pipeline stopped before reviewable candidates (unreadable / unsupported). */
    halt_reason?: { code?: string | null; message?: string | null } | null;
    /** "ai" when Claude set the type, which the reviewer confirms. */
    canonical_type_source?: string | null;
    /** What Claude cited for the type (present when it set it, or disagreed with the rules). */
    ai_routing?: {
      canonical_type_id: string;
      quote: string;
      page_number?: number | null;
      used: boolean;
      disagrees?: boolean;
      other_types?: string[] | null;
      read_in_part?: string | null;
    } | null;
  } | null
): EvidenceItem {
  const hasType = Boolean(summary?.canonical_type_id);
  const routing = summary?.ai_routing ?? null;
  const aiSetType = hasType && summary?.canonical_type_source === "ai" && routing?.used === true;
  // The rules placed the type and Sustentra's AI read another one: the type stands, and a person checks it.
  const aiDisagrees = hasType && !aiSetType && routing?.used === false && routing?.disagrees === true;
  const summaryWarnings = summary?.warnings ?? [];
  const noExtractionTargets =
    summary?.status === "partial" &&
    Number(summary?.candidate_count ?? 0) === 0 &&
    Number(summary?.target_count ?? 0) === 0;
  const halt = haltReasonFromCode(summary?.halt_reason?.code, summary?.halt_reason?.message);
  const unreadPages = unreadPagesFromWarnings(summaryWarnings);
  const heldReason = heldReasonFromWarnings(summaryWarnings);
  const processingState =
    document.processing_status === "failed" || halt
      ? "blocked"
      : noExtractionTargets
        ? "blocked"
      : document.processing_status === "completed"
        ? "extracted"
        : document.processing_status === "not_started"
          ? "not_ingested"
          : "ingested";

  // A multi-record document (12 monthly readings, several fuel purchases) has one set of
  // targets per record, so the expected count is every candidate, not one record's targets.
  const fieldsExpected = Math.max(Number(summary?.candidate_count ?? 0), Number(summary?.target_count ?? 0));

  return {
    documentId: document.document_id,
    filename: document.file_name,
    downloadUrl: apiPath(`/documents/${encodeURIComponent(document.document_id)}/download`),
    format: resolveFormat(document.file_name, document.mime_type),
    uploadedBy: { id: document.uploaded_by, name: document.uploaded_by_name || document.uploaded_by, actorType: "preparer" },
    uploadedAt: document.uploaded_at,
    evidenceClass: "main",
    disposition: "active",
    processingState,
    haltReason: halt
      ? halt
      : document.processing_status === "failed" || noExtractionTargets
        ? mapHaltReason({
            noExtractionTargets,
            typed: hasType,
            // An email or PDF divided into other documents says so itself (backend document_split).
            splitMessage: summary?.halt_reason?.code === "split_into_documents" ? summary.halt_reason.message : null,
            details: [...(summary?.errors ?? []), ...summaryWarnings],
          })
        : null,
    detectedType: resolveCanonicalTypeDisplayName(summary),
    typeReviewBand: aiSetType || aiDisagrees ? "needs_review" : hasType ? "auto_accepted" : null,
    typeReviewReason: aiSetType ? AI_TYPE.suggested : aiDisagrees ? AI_TYPE.toCheck : null,
    ...(routing && (aiSetType || routing.disagrees)
      ? {
          aiType: {
            quote: routing.quote,
            page: routing.page_number ?? null,
            typeName:
              resolveCanonicalTypeDisplayName({ canonical_type_id: routing.canonical_type_id }) ?? "another type",
            used: routing.used,
            disagrees: Boolean(routing.disagrees),
            otherTypes: (routing.other_types ?? []).map(
              (id) => resolveCanonicalTypeDisplayName({ canonical_type_id: id }) ?? "another type"
            ),
            readInPart: routing.read_in_part ?? null,
          },
        }
      : {}),
    facilityState: "unresolved",
    facilityId: null,
    facilityName: null,
    facilityCount: null,
    periodState: "unresolved",
    periodStart: null,
    periodEnd: null,
    fieldsExpected,
    fieldsExpectedDisplay: fieldsExpected === 0 ? null : fieldsExpected,
    fieldsExtracted: Number(summary?.found_candidate_count ?? 0),
    documentProperties: [],
    relationships: [],
    reviewArea: null,
    note: null,
    unreadPages,
    heldReason,
  };
}

const CANONICAL_TYPE_DISPLAY_NAMES: Record<string, string> = {
  "CT-S1-FUELQTY": "Stationary fuel consumption record",
  "CT-S1-MOBFUEL": "Mobile fuel consumption record",
  "CT-S1-REFRSVC": "Refrigerant service record",
  "CT-S2-ELEC": "Purchased electricity record",
  "CT-S2-THERMAL": "Purchased steam, heat or cooling record",
  // The types read by field list, named as the contract names them (supporting-documents.md, "Document types read by field list").
  "CT-S2-EAC": "Energy attribute certificate",
  "CT-S2-PPA": "Power purchase agreement",
  "CT-S2-SUPPFACTOR": "Supplier-specific emission rate",
  "CT-S2-COC": "Chain-of-custody attestation",
  "CT-S2-SELFGEN": "Self-generation certificate sale",
  "CT-S1-TRANSACT": "Mobile transport activity record",
  "CT-S1-MOBASSET": "Owned or controlled mobile asset register",
  "CT-S1-FGASINV": "Fluorinated gas equipment inventory",
  "CT-S1-ELECSF6": "Electrical equipment SF6 record",
  "CT-S1-EQUIPLEAK": "Equipment leak inspection or repair record",
  "CT-S1-GASFUG": "Gas transport, storage or processing fugitives record",
  "CT-GHG-FACSRCLIST": "Facility list",
  "CT-S1-EFREF": "Emission factor selection record",
  "CT-S1-FUELPROP": "Fuel property or analysis record",
  "CT-S1-DIRMON": "Direct emissions monitoring (CEMS) record",
  "CT-S1-ONSGEN": "On-site generation operations record",
  "CT-S1-MEASCAL": "Measurement calibration record",
  "CT-S1-PROCACT": "Process production or activity record",
  // The documents a company prepares for its own inventory, named as the server names them (calculation_lines.py SUMMARY_TYPES).
  "CT-GHG-WORKBOOK": "Inventory workbook",
  "CT-GHG-ORGBOUND": "Organizational boundary statement",
  "CT-S1-METHODDOC": "Inventory methodology statement",
  "CT-GHG-BASEYEAR": "Prior-year inventory or report",
};

export function resolveCanonicalTypeDisplayName(
  summary?: {
    canonical_type_id?: string | null;
    canonical_type_name?: string | null;
    type_name?: string | null;
    display_name?: string | null;
  } | null
): string | null {
  const backendName = summary?.canonical_type_name ?? summary?.type_name ?? summary?.display_name;
  if (backendName) return backendName;

  const canonicalTypeId = summary?.canonical_type_id;
  if (!canonicalTypeId) return null;
  return CANONICAL_TYPE_DISPLAY_NAMES[canonicalTypeId] ?? "Unmapped document type";
}

/** The page ranges a chunked read could not read, as the server wrote them ("11-20, 51"), from the
 *  pipeline run's `pages_unread: Pages <ranges> could not be read...` warning. No arithmetic here. */
/** AI-first (backend ai_first_extraction): the reason the document is held for a person, from the warning
 *  "ai_first_held: Held for a person: ...", or null. */
export function heldReasonFromWarnings(warnings: string[]): string | null {
  for (const warning of warnings) {
    const match = /^ai_first_held:\s*(.+)$/.exec(warning);
    if (match) return match[1].trim();
  }
  return null;
}

export function unreadPagesFromWarnings(warnings: string[]): string | null {
  for (const warning of warnings) {
    const match = /^pages_unread: Pages (.+?) could not be read/.exec(warning);
    if (match) return match[1];
  }
  return null;
}

/** The pipeline's structured halt (pipeline_run.halt_reason.code), when it gives one. */
export function haltReasonFromCode(code: string | null | undefined, message?: string | null): string | null {
  if (code === "document_too_long") return message?.trim() || HALT_REASONS.documentTooLong;
  if (code === "unreadable_document") return HALT_REASONS.unreadable;
  if (code === "ocr_required") return HALT_REASONS.ocrRequired;
  if (code === "scan_limit_reached") return HALT_REASONS.scanLimitReached;
  if (code === "scan_limit_unchecked") return HALT_REASONS.scanLimitUnchecked;
  if (code === "password_protected") return HALT_REASONS.passwordProtected;
  if (code === "unsupported_document") return HALT_REASONS.typeUnknown;
  return null;
}

export function mapHaltReason({
  noExtractionTargets,
  typed,
  splitMessage,
  details,
}: {
  noExtractionTargets: boolean;
  typed?: boolean;
  splitMessage?: string | null;
  details: string[];
}): string {
  if (noExtractionTargets) return splitMessage?.trim() || (typed ? HALT_REASONS.noTemplate : HALT_REASONS.typeUnknown);

  const detail = details.find(Boolean)?.toLowerCase() ?? "";
  if (detail.includes("unsupported") || detail.includes("format")) {
    return HALT_REASONS.unsupportedFormat;
  }
  if (detail.includes("unreadable") || detail.includes("could not be read")) {
    return HALT_REASONS.unreadable;
  }
  if (detail.includes("ocr") || detail.includes("text could not be extracted")) {
    return HALT_REASONS.ocrFailed;
  }
  if (detail.includes("multi-facility") || detail.includes("multiple facilit")) {
    return HALT_REASONS.multiFacility;
  }
  if (detail) {
    console.warn("Unmapped S1 halt reason from backend", detail);
  }
  return HALT_REASONS.pipeline;
}

export function inlineDocumentUrl(documentId: string): string {
  return apiPath(`/documents/${encodeURIComponent(documentId)}/preview`);
}

function resolveFormat(filename: string, mimeType?: string | null): EvidenceItem["format"] {
  const lower = filename.toLowerCase();
  if (lower.endsWith(".xlsx") || lower.endsWith(".xlsm") || lower.endsWith(".xls")) return "xlsx";
  if (lower.endsWith(".csv") || mimeType === "text/csv") return "csv";
  if (lower.endsWith(".png") || lower.endsWith(".jpg") || lower.endsWith(".jpeg")) return "image";
  if (lower.endsWith(".pdf") || mimeType === "application/pdf") return "pdf";
  if (lower.endsWith(".docx")) return "docx";
  return "other";
}

/** The batch API words a halt as one sentence with no code. The internal wording of the
 *  unsupported-type halt ("the closest match was CT-S1-..., with confidence 0.48") is never shown:
 *  it becomes the plain sentence. The structured code is used wherever the API gives one
 *  (see haltReasonFromCode); this prefix check is only for the batch sentence, which has none. */
export function plainBatchHalt(message: string | null | undefined, code?: string | null): string | null {
  // The server sends a code and a plain sentence; the code wins, so the screen and the API agree.
  const fromCode = haltReasonFromCode(code, message);
  if (fromCode) return fromCode;
  const text = message?.trim();
  if (!text) return null;
  if (/^Unsupported document type\b/i.test(text)) return HALT_REASONS.typeUnknown;
  return text;
}
