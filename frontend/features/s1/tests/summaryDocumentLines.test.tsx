/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mock = vi.hoisted(() => ({ review: null as unknown, locations: [] as unknown[] }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string, options?: { method?: string }) => {
    if (options?.method) return Promise.resolve({});
    return Promise.resolve(path.endsWith("/locations") ? { items: mock.locations } : mock.review);
  }),
}));

import { api } from "../../../lib/api";
import { BackendMethodologyReview } from "../components/BackendMethodologyReview";
import { SummaryDocumentReview, WithMethodologyFacts, type MethodologyFacts, type SummaryViewerProps } from "../components/SummaryDocumentReview";
import { parseViewFromSearch, viewToSearch } from "../utils/viewHistory";

afterEach(cleanup);

const BASE = "/engagements/e1/methodology-review";
const by = { name: "M. Osei", login: "mosei" };
const ref = (page: number) => ({ page_number: page });
const sug = (value: string, quote: string, page: number, extra: Record<string, unknown> = {}) => ({
  ...extra,
  value,
  quote,
  document_id: "d1",
  file_name: "GHG statement.pdf",
  source_reference: ref(page),
  origin: "ai",
  model: "m",
  request_id: "r",
  suggested_at: "2026-11-01T10:00:00Z",
});

function review(consolidation: Record<string, unknown>) {
  const def = { group_label: "x", user_added: false };
  return {
    ai: { enabled: true, reason_code: null, reason: null },
    groups: [{ group: "boundary", label: "Organizational boundary" }],
    row_groups: [],
    catalog: [{ ...def, field_id: "consolidation_approach", group: "boundary", label: "Consolidation approach", kind: "enum", allowed: ["Equity Share", "Operational Control"] }],
    fields: [{ field_id: "consolidation_approach", user_added: false, history: [], ...consolidation }],
  };
}

const loc = (fieldId: string, page: number, located: boolean) => ({
  field_id: fieldId,
  entry: null,
  page,
  located,
  rects: located ? [{ x: 0.1, y: 0.2, w: 0.4, h: 0.02 }] : [],
});

let latest: SummaryViewerProps | null = null;
function viewer(props: SummaryViewerProps): ReactNode {
  latest = props;
  return (
    <div data-testid="viewer" data-page={props.page ?? ""}>
      <span data-testid="marks">{props.marks.map((m) => `${m.id}@p${m.span?.page}:${m.reviewState}`).join(",")}</span>
      <span data-testid="selected">{props.selectedMarkIds.join(",")}</span>
      {props.pageNote ? <p role="status">{props.pageNote}</p> : null}
    </div>
  );
}


function open() {
  render(<SummaryDocumentReview engagementId="e1" documentId="d1" fileName="GHG statement.pdf" backLabel="methodology" onBack={vi.fn()} renderViewer={viewer} />);
}

beforeEach(() => {
  mock.locations = [loc("consolidation_approach", 2, true)];
});

describe("the summary document's side panel keeps its three notes", () => {
  it("says the documents disagree", async () => {
    mock.review = review({ suggestion: sug("Operational Control", "We use the operational control approach.", 2, { conflicting: true, conflict_note: "Part 2 says Yes (p. 4); part 7 says No (p. 31)" }), decision: null });
    open();
    expect(await screen.findByText(/The documents disagree: Part 2 says Yes \(p\. 4\); part 7 says No \(p\. 31\)\. Check both before you accept\./)).toBeTruthy();
  });

  it("says some entries were found but not shown", async () => {
    mock.review = review({ suggestion: sug("Operational Control", "We use the operational control approach.", 2, { entries_omitted: 2, evidence: [{ quote: "Operational control.", file_name: "GHG statement.pdf", document_id: "d1", source_reference: ref(2) }] }), decision: null });
    open();
    expect(await screen.findByText(/2 more entries were found but not shown/)).toBeTruthy();
  });

  it("gives the reason under a rejected value", async () => {
    mock.review = review({ suggestion: null, decision: { status: "rejected", value: null, reason: "It is last year's statement.", by, at: "2026-11-02T10:00:00Z" } });
    open();
    expect(await screen.findByText("Reason: It is last year's statement.")).toBeTruthy();
  });
});
