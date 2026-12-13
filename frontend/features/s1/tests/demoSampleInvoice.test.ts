import { afterEach, describe, expect, it } from "vitest";

import { buildRecords } from "../demo-backend/linesModel";
import { setDemoAddedDocuments } from "../demo-backend/state";
import { engagementConfig } from "../fixtures/engagementConfig";
import { DEMO_INVOICE_ID, preparedInvoiceClassified, preparedInvoiceEvidence, preparedInvoiceValues } from "../fixtures/demo/preparedInvoice";

afterEach(() => setDemoAddedDocuments([], []));

describe("the sample invoice in Supporting documents", () => {
  it("is filed on Kent Cannery's electricity line once the demo backend is given it", () => {
    const item = { ...preparedInvoiceEvidence("2026-12-13T10:00:00Z"), ...preparedInvoiceClassified };
    expect(buildRecords(engagementConfig.facilities).records.some((r) => r.documentId === DEMO_INVOICE_ID)).toBe(false);
    setDemoAddedDocuments([item], preparedInvoiceValues);
    const record = buildRecords(engagementConfig.facilities).records.find((r) => r.documentId === DEMO_INVOICE_ID);
    expect(record?.kind).toBe("electricity");
    expect(record?.defaultTarget).toContain("purchased_energy");
    expect(record?.defaultTarget).toContain("facility-kent");
    expect(record?.quantity).toBe(182400);
  });
});
