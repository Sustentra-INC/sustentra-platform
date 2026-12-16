import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import { KEY_FIELDS, reviewValuesFromFields } from "../adapters/reviewValueAdapter";
import { mapBackendCandidateToExtractedField, type BackendExtractionCandidateLike } from "../adapters/fieldAdapter";
import type { EvidenceItem } from "../types";

const DOC = { documentId: "D1", filename: "boise-gas-jan.pdf", format: "pdf", uploadedAt: "2026-12-01T00:00:00Z", uploadedBy: { name: "Client" }, detectedType: "Natural gas bill" } as unknown as EvidenceItem;

const candidate = (name: string, value: string | null, flags: string[] = []): BackendExtractionCandidateLike => ({
  candidate_id: name,
  evidence_id: "EV-1",
  document_id: "D1",
  field_name: name,
  display_label: name,
  normalized_value: value,
  unit: null,
  validation_flags: flags,
  source_reference: { text_snippet: name, page_number: 1 },
});

const cards = (cs: BackendExtractionCandidateLike[]) =>
  reviewValuesFromFields(cs.map((c) => mapBackendCandidateToExtractedField(c, "CT-S1-FUELQTY")), [DOC]).map((v) => v.methodologyFieldId);

describe("PRO-94: the document review lists the values the Evidence tree counts", () => {
  it("lists a field the read missed and flagged field_not_found, though it is not a key field", () => {
    // The tree counted it ("120/135 accepted"); the screen had no card for it, so nothing was left to accept.
    expect(cards([candidate("quantity", "1200"), candidate("account_number", null, ["field_not_found"])])).toEqual(["quantity", "account_number"]);
  });

  it("lists a key field the read missed, and no other empty field", () => {
    expect(cards([candidate("service_address", null), candidate("meter_number", null), candidate("rate_schedule", "")])).toEqual(["service_address"]);
  });

  it("keeps its list of key fields equal to the backend's MUST_ENTER_FIELDS", () => {
    const source = readFileSync(new URL("../../../../backend/app/services/reviewed_evidence.py", import.meta.url), "utf8");
    const block = /MUST_ENTER_FIELDS = frozenset\(\{([\s\S]*?)\}\)/.exec(source)?.[1] ?? "";
    const backend = [...block.matchAll(/"([a-z_]+)"/g)].map((m) => m[1]).sort();
    expect(backend.length).toBeGreaterThan(0);
    expect([...KEY_FIELDS].sort()).toEqual(backend);
  });
});
