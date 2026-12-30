/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

// PRO-149: a box's "Source" list names each entry's document and page, and choosing one opens that document there.

const mock = vi.hoisted(() => ({ data: null as unknown }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn(() => Promise.resolve(mock.data)),
}));

import { BackendMethodologyReview, sourceOptions } from "../components/BackendMethodologyReview";
import type { CatalogField, MethodologyRecord } from "../api/methodologyReview";

afterEach(cleanup);

const FIELDS = ["boundary:acquisitions", "boundary:leased_space"];
const LABELS = ["Acquisitions and divestitures", "Treatment of leased space"];

function review() {
  return {
    ai: { enabled: true, reason_code: null, reason: null },
    auto_read: null,
    groups: [{ group: "boundary", label: "Organizational boundary" }],
    row_groups: [],
    catalog: FIELDS.map((id, i) => ({ field_id: id, group: "boundary", group_label: "x", user_added: false, label: LABELS[i], kind: "text" })),
    fields: FIELDS.map((id, i) => ({
      field_id: id,
      user_added: false,
      decision: null,
      history: [],
      suggestion: { value: `v${i}`, quote: "q", document_id: `d${i}`, file_name: `statement_${i}.pdf`, source_reference: { page_number: 1 }, origin: "ai", model: "m", request_id: "r", suggested_at: "2026-11-01T10:00:00Z" },
    })),
  };
}

const source = (id: string, fileName: string, place = "page 1") => ({ def: { fieldId: id, label: "Scope 2 emission factor source", group: "factor:scope2" } as unknown as CatalogField, fileName, place });
const records = (values: Record<string, string>) =>
  new Map(Object.entries(values).map(([id, value]) => [id, { suggestion: { value } } as unknown as MethodologyRecord]));

describe("the Source list", () => {
  it("names each entry's document and page, and opens that document at that place", async () => {
    mock.data = review();
    const open = vi.fn();
    render(<BackendMethodologyReview engagementId="e1" onOpenDocument={open} />);
    fireEvent.click(await screen.findByRole("button", { name: "Source: Organizational boundary" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([
      `${LABELS[0]} · statement_0.pdf, page 1`,
      `${LABELS[1]} · statement_1.pdf, page 1`,
    ]);
    fireEvent.click(screen.getByRole("option", { name: `${LABELS[1]} · statement_1.pdf, page 1` }));
    expect(open).toHaveBeenCalledWith("d1", { fieldId: FIELDS[1], entry: null, page: 1 });
  });

  it("keeps two lines from one page of one document apart by what each read, else by number", () => {
    const two = [source("a", "factors.pdf"), source("b", "factors.pdf")];
    expect(sourceOptions(two, records({ a: "eGRID2021", b: "eGRID2023" })).map((o) => o.label)).toEqual([
      "Scope 2 emission factor source · eGRID2021 · factors.pdf, page 1",
      "Scope 2 emission factor source · eGRID2023 · factors.pdf, page 1",
    ]);
    expect(sourceOptions(two, records({ a: "eGRID", b: "eGRID" })).map((o) => o.label)).toEqual([
      "Scope 2 emission factor source · eGRID · factors.pdf, page 1 (1)",
      "Scope 2 emission factor source · eGRID · factors.pdf, page 1 (2)",
    ]);
  });
});
