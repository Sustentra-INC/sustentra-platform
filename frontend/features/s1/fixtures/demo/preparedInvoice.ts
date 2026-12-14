import type { EvidenceItem } from "../../types/evidence";
import type { ReviewValue } from "../../types/review";

/**
 * The one prepared document for the demo: Kent Cannery's natural gas bill for June 2025, the
 * month with no bill (the first one was withdrawn and the client re-issued it). It is drawn
 * whole like every other gas bill (DemoDocument), each value highlighted on its figure.
 */

export const DEMO_INVOICE_ID = "DOC-DEMO-INVOICE";
export const DEMO_INVOICE_FILENAME = "kent_gas_jun_2025_reissued.pdf";

export function preparedInvoiceEvidence(now: string): EvidenceItem {
  return {
    documentId: DEMO_INVOICE_ID,
    filename: DEMO_INVOICE_FILENAME,
    downloadUrl: `#/${DEMO_INVOICE_ID}`,
    format: "pdf",
    uploadedBy: { id: "local_reviewer", name: "You", actorType: "reviewer" },
    uploadedAt: now,
    evidenceClass: "main",
    disposition: "active",
    processingState: "not_ingested",
    haltReason: null,
    detectedType: null,
    typeReviewBand: null,
    typeReviewReason: null,
    facilityState: "unresolved",
    facilityId: null,
    facilityName: null,
    facilityCount: null,
    periodState: "unresolved",
    periodStart: null,
    periodEnd: null,
    fieldsExpected: 2,
    fieldsExpectedDisplay: 2,
    fieldsExtracted: 0,
    documentProperties: [],
    relationships: [],
    reviewArea: null,
    note: null,
    notes: [],
    answeredRequestNumber: null,
    arrivedSinceLastVisit: true,
    missingFields: [],
  };
}

/** What the classifier "resolves" the bill to, once analysis finishes. */
export const preparedInvoiceClassified: Partial<EvidenceItem> = {
  processingState: "extracted",
  detectedType: "Natural gas bill",
  facilityState: "resolved",
  facilityId: "facility-kent",
  facilityName: "Kent Cannery",
  periodState: "resolved",
  periodStart: "2025-06-01",
  periodEnd: "2025-06-30",
  fieldsExtracted: 2,
};

function machine(value: string): ReviewValue["record"] {
  return [{ kind: "machine", actor: "System", at: "2025-09-10T08:00:00Z", action: "read", reason: `${value} · from the bill` }];
}

const base = {
  documentId: DEMO_INVOICE_ID,
  filename: DEMO_INVOICE_FILENAME,
  documentType: "Natural gas bill",
  facilityId: "facility-kent",
  period: "Jun 2025",
  reviewState: "to_review" as const,
  sourceKind: "pdf" as const,
  page: 1,
  pageCount: 2,
};

/** The extracted values, each mapped to a highlighted figure on the bill, in the order the scripted beat reveals them. */
export const preparedInvoiceValues: ReviewValue[] = [
  {
    ...base,
    id: "DV-gas-jun",
    whatItIs: "Natural gas consumed",
    scope: "scope1",
    value: "36,000",
    unit: "therms",
    methodologyFieldId: "MF-PLH-natural-gas-consumed",
    record: machine("36,000 therms"),
    span: { page: 1, x: 0.6, y: 0.5, w: 0.28, h: 0.05 },
    requestPreselect: "clarify",
  },
  {
    ...base,
    id: "DV-gas-jun-period",
    whatItIs: "Billing period",
    scope: "general",
    value: "01 Jun – 30 Jun 2025",
    unit: "",
    record: machine("01 Jun – 30 Jun 2025"),
    span: null,
  },
];

/** Short labels for the scripted "values appearing" ticker. */
export const preparedInvoiceFoundOrder = ["Billing period · 01 Jun – 30 Jun 2025", "Natural gas consumed · 36,000 therms"];
