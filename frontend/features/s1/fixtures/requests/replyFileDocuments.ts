import type { EvidenceItem } from "../../types/evidence";
import type { ReviewValue } from "../../types/review";

/**
 * What the demo "reads" from a reply file once it is saved to Supporting documents (W-07). The demo
 * can't read an arbitrary file, so only the seeded client file has values: the real figures of
 * public/demo/requests/modesto_electricity_aug_2025.pdf. A file a person attaches in the demo
 * becomes a document with no values and no type, like an upload that can't be read.
 */

interface ReplyFileDocument {
  /** The document's fields once read. */
  item: Partial<EvidenceItem>;
  /** Its values, waiting for review, for a document id given when it is saved. */
  values: (documentId: string, fileName: string) => ReviewValue[];
}

const MODESTO = "facility-modesto";
const read = (what: string) => [{ kind: "machine" as const, actor: "System", at: new Date().toISOString(), action: "read", reason: `${what} · from page 1` }];

export const REPLY_FILE_DOCUMENTS: Record<string, ReplyFileDocument> = {
  "modesto_electricity_aug_2025.pdf": {
    item: {
      detectedType: "Electricity bill",
      processingState: "extracted",
      facilityState: "resolved",
      facilityId: MODESTO,
      facilityName: "Modesto Bottling",
      periodState: "resolved",
      periodStart: "2025-08-01",
      periodEnd: "2025-08-31",
      fieldsExpected: 3,
      fieldsExpectedDisplay: 3,
      fieldsExtracted: 3,
    },
    values: (documentId, filename) => {
      const common = {
        documentId,
        filename,
        documentType: "Electricity bill",
        facilityId: MODESTO,
        period: "Aug 2025",
        reviewState: "to_review" as const,
        sourceKind: "pdf" as const,
        page: 1,
        pageCount: 2,
        requestPreselect: "clarify" as const,
      };
      const kwh = { x: 0.62, y: 0.41, w: 0.18, h: 0.03, page: 1 };
      return [
        { ...common, id: `${documentId}-kwh-loc`, methodologyFieldId: "MF-PLH-electricity-consumed-scope2_location", whatItIs: "Electricity consumed", scope: "scope2_location", value: "148,800", unit: "kWh", span: kwh, record: read("148,800 kWh") },
        { ...common, id: `${documentId}-kwh-mkt`, methodologyFieldId: "MF-PLH-electricity-consumed-scope2_market", whatItIs: "Electricity consumed", scope: "scope2_market", value: "148,800", unit: "kWh", span: kwh, record: read("148,800 kWh") },
        { ...common, id: `${documentId}-due`, methodologyFieldId: "MF-PLH-total-amount-due", whatItIs: "Total amount due", scope: "general", value: "24,233.42", unit: "USD", span: { x: 0.62, y: 0.56, w: 0.18, h: 0.03, page: 1 }, record: read("$24,233.42") },
      ];
    },
  },
};
