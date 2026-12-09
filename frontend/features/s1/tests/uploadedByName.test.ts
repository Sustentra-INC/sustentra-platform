import { describe, expect, it } from "vitest";

import { mapBackendDocumentToEvidenceItem } from "../adapters/evidenceAdapter";

const document = { document_id: "D1", file_name: "bill.pdf", uploaded_by: "mia@acme.test", uploaded_at: "2026-12-01T10:00:00Z", processing_status: "processed" };

describe("who uploaded a document (uploaded_by_name)", () => {
  it("shows the uploader's name in place of the email", () => {
    expect(mapBackendDocumentToEvidenceItem({ ...document, uploaded_by_name: "Mia Chen" }, null).uploadedBy).toMatchObject({ id: "mia@acme.test", name: "Mia Chen" });
  });

  it("keeps the email where the account has no name", () => {
    expect(mapBackendDocumentToEvidenceItem({ ...document, uploaded_by_name: null }, null).uploadedBy.name).toBe("mia@acme.test");
    expect(mapBackendDocumentToEvidenceItem(document, null).uploadedBy.name).toBe("mia@acme.test");
  });
});
