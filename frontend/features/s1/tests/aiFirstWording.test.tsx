import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { aiDisagreesText } from "../api/acceptAll";
import { heldReasonFromWarnings, mapBackendDocumentToEvidenceItem } from "../adapters/evidenceAdapter";
import { mapBackendCandidateToExtractedField, type BackendExtractionCandidateLike } from "../adapters/fieldAdapter";
import { reviewValuesFromFields } from "../adapters/reviewValueAdapter";
import { AiValueNote } from "../components/AiValueNote";
import type { EvidenceItem } from "../types";
import { warningFlags, warningWords } from "../utils/valueWarnings";

/** AI-first reading (backend ai_first_extraction): the value is Sustentra's AI's, and `ai_alternative` with
 *  `read_by: "rules"` is the existing reader's. Fictional values only. */

const candidate = (over: Partial<BackendExtractionCandidateLike>): BackendExtractionCandidateLike => ({
  candidate_id: "candidate::EV-1::DOC-1::activity_quantity",
  evidence_id: "EV-1",
  document_id: "DOC-1",
  field_name: "activity_quantity",
  display_label: "Activity quantity",
  raw_value: "1,401",
  normalized_value: "140.1",
  unit: "MMBtu",
  confidence: 0.6,
  validation_flags: ["ai_disagrees"],
  source_reference: { text_snippet: "Corrected usage for March 1,401 therms", page_number: 1 },
  ...over,
});

const pdf = { documentId: "DOC-1", filename: "bill.pdf", format: "pdf" } as unknown as EvidenceItem;
const cardOf = (c: BackendExtractionCandidateLike) =>
  reviewValuesFromFields([mapBackendCandidateToExtractedField(c, "CT-S1-FUELQTY")], [pdf])[0];

describe("AI-first wording", () => {
  it("shows only the other value and its place on the page when the rules read it, naming no reader", () => {
    const card = cardOf(candidate({
      ai_alternative: { value: 141, unit: "MMBtu", read_by: "rules",
        source_reference: { text_snippet: "1,410", page_number: 2 } },
    }));
    expect(card.ai?.disagrees).toEqual({ value: "141", unit: "MMBtu", quote: "1,410", page: 2, readBy: "rules" });
    const html = renderToStaticMarkup(<AiValueNote value={card} />);
    expect(html).not.toContain("reader");
    expect(html).toContain("141 MMBtu");
    expect(html).toContain("1,410");
    expect(html).toContain("page 2");
    expect(html).not.toContain("Sustentra&#x27;s AI read a different value here");
  });

  it("keeps today's wording when the alternative is Sustentra's AI's", () => {
    const card = cardOf(candidate({ ai_alternative: { value: 141, unit: "MMBtu" } }));
    expect(card.ai?.disagrees?.readBy).toBeUndefined();
    const html = renderToStaticMarkup(<AiValueNote value={card} />);
    expect(html).toContain("Sustentra&#x27;s AI read a different value here");
  });

  it("Accept all shows the other value, and names only the AI as its reader", () => {
    expect(aiDisagreesText({ ai_alternative: { value: 141, unit: "MMBtu", read_by: "rules" } }))
      .toBe("141 MMBtu here: check it");
    expect(aiDisagreesText({ ai_alternative: { value: 141, unit: "MMBtu" } }))
      .toBe("Sustentra's AI read 141 MMBtu here: check it");
  });

  it("gives the AI-first flags their own plain words, and holds them back", () => {
    const flags = ["ai_rules_contradict", "ai_quote_not_found", "ai_did_not_read", "ai_disagrees"];
    expect(warningFlags(flags)).toEqual(flags);
    expect(warningWords(flags)).toEqual([
      "the two readers disagree on the facility, fuel or kind of bill",
      "not found on the page",
      "the two readers read different values",
    ]);
    expect(warningWords(flags)).not.toContain("flagged by the reading");
    // Only the rules read it: still held back, with nothing written about it.
    expect(warningFlags(["ai_did_not_read"])).toEqual(["ai_did_not_read"]);
    expect(warningWords(["ai_did_not_read"])).toEqual([]);
  });

  it("shows why a document is held", () => {
    const reason = "Held for a person: the two readers read a different facility. Nothing from this document counts " +
      "until a person checks it and accepts the values.";
    expect(heldReasonFromWarnings(["ai_first: counts", `ai_first_held: ${reason}`])).toBe(reason);
    expect(heldReasonFromWarnings(["ai_first: counts"])).toBeNull();
    const item = mapBackendDocumentToEvidenceItem(
      { document_id: "DOC-1", file_name: "bill.pdf", uploaded_by: "u", uploaded_at: "2026-12-15T00:00:00Z",
        processing_status: "completed", evidence_id: "EV-1" },
      { canonical_type_id: "CT-S1-FUELQTY", status: "partial", candidate_count: 9, target_count: 9, warnings: [`ai_first_held: ${reason}`] },
    );
    expect(item.heldReason).toBe(reason);
    expect(item.haltReason).toBeNull(); // the values stay on the page for the person to check
  });
});
