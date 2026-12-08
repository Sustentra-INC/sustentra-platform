import { describe, expect, it } from "vitest";

import { preselectType } from "../components/EvidenceWorkspace";
import { sixDocumentEvidence } from "../fixtures/evidence/sixDocuments";
import type { EvidenceItem } from "../types";

const clean = (periodStart: string): EvidenceItem => ({
  ...sixDocumentEvidence[0],
  processingState: "extracted",
  fieldsExpectedDisplay: 4,
  fieldsExtracted: 4,
  periodStart,
  periodEnd: periodStart,
});

describe("the request type offered first for a document", () => {
  it("offers replace document only when the document is dated before the engagement's reporting period", () => {
    // An FY2024 engagement: a 2024 bill is in the period, a 2023 bill is not.
    expect(preselectType(clean("2024-06-01"), "2024-01-01")).toBe("clarify");
    expect(preselectType(clean("2023-12-01"), "2024-01-01")).toBe("replace_document");
    // An FY2026 engagement: a 2025 bill is before it.
    expect(preselectType(clean("2025-06-01"), "2026-01-01")).toBe("replace_document");
    expect(preselectType(clean("2025-06-01"), "2025-01-01")).toBe("clarify");
  });
});
