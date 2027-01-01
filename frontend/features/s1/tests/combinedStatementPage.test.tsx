/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("../document-panel/pdfText", () => ({ pageWords: async () => [] }));

import { S1WorkpaperApp } from "../pages/S1WorkpaperApp";

/** PRO-185: on the page, each record of a statement of both services names its own type. */

const USER = { email: "m.osei@example.com", firstName: "Mary", role: "org_member" as const, orgSlug: "acme", orgId: "ORG-1" };
const ENGAGEMENT = {
  id: "ENG-1", org_id: "ORG-1", name: "Acme", client_name: "Acme", reporting_period_start: "2025-01-01", reporting_period_end: "2025-12-31",
  status: "active", settings: {}, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
};
const item = (record_index: number, record_type: string, field_name: string, value: string, unit: string | null) => ({
  candidate_id: `${field_name}-r${record_index}`, evidence_id: "EV-1", document_id: "bill", field_name, display_label: field_name,
  normalized_value: value, unit, record_index, record_type, validation_flags: [], source_reference: { text_snippet: value, page_number: 1 },
});
const record = (n: number, type: string, quantity: string, unit: string, start: string) => [
  item(n, type, "activity_quantity", quantity, unit),
  item(n, type, "service_period_start", start, null),
];
const READ = {
  document_id: "bill", reviews: [],
  latest_run: { run_id: "run-1", status: "completed", canonical_type_id: "CT-S1-FUELQTY", candidate_count: 4, warnings: [], errors: [] },
  extraction_result: {
    canonical_type_id: "CT-S1-FUELQTY", created_at: "2026-10-28T10:01:00Z",
    items: [...record(1, "CT-S1-FUELQTY", "27.6", "MMBtu", "2025-05-03"), ...record(2, "CT-S2-ELEC", "14.36", "MWh", "2025-05-05")],
  },
};
const counts = { documents: 0, values: 0, accepted: 0, to_review: 0, issues: 0, pct_accepted: 0 };
const ROW = {
  document_id: "bill", file_name: "bill.pdf", period_start: null, period_end: null, facility_id: null, facility_name: null,
  processing_status: "completed", detected_type: "Stationary fuel consumption record", also_in: [], values: 4, accepted: 0, flags: [],
  value_family: null, placement_from: "block:unassigned", valuesToAccept: 4,
};
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
  const path = String(input).replace(/^\/api\/v1/, "");
  if (path === "/auth/me") return json(200, { email: USER.email, role: USER.role });
  if (path === "/engagements") return json(200, { items: [ENGAGEMENT] });
  if (path === "/engagements/ENG-1") return json(200, ENGAGEMENT);
  if (path === "/engagements/ENG-1/documents")
    return json(200, { items: [{ document_id: "bill", file_name: "bill.pdf", mime_type: "application/pdf", uploaded_by: USER.email, uploaded_at: "2026-10-28T10:00:00Z", processing_status: "completed", evidence_id: "EV-1" }] });
  if (path === "/engagements/ENG-1/documents/review-state") return json(200, { engagement_id: "ENG-1", items: [READ] });
  if (path.startsWith("/engagements/ENG-1/evidence-tree"))
    return json(200, {
      blocks: { summary: [], summary_counts: counts, unassigned: [ROW], unassigned_counts: { ...counts, documents: 1 }, supporting: { scopes: [], unassigned: [] } },
      facilities: [], lines: [], set_aside: [], value_totals: { accepted: 0, to_review: 4 },
    });
  if (path.startsWith("/engagements/ENG-1/workpaper-items")) return json(200, { items: [] });
  if (path.endsWith("/record")) return json(409, { detail: "no_record_for_type" });
  if (path.endsWith("/pages")) return json(200, { pages: 1 });
  return json(404, { detail: "Not found." });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("names each record's own type on its card's source line", async () => {
  vi.stubGlobal("fetch", fetchMock);
  window.matchMedia ??= ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  Element.prototype.scrollIntoView = () => undefined;
  Element.prototype.scrollTo = (() => undefined) as unknown as typeof Element.prototype.scrollTo;
  window.history.replaceState(null, "", "/?view=review&doc=bill&e=ENG-1");
  const { container } = render(<S1WorkpaperApp user={USER} />);
  for (let i = 0; i < 12; i += 1) await act(async () => void (await new Promise((r) => setTimeout(r, 0))));

  const lines: string[] = [];
  const cards = () => Array.from(container.querySelectorAll<HTMLElement>(".s1-xr-card"));
  for (let i = 0; i < cards().length; i += 1) {
    fireEvent.click(cards()[i]);
    const line = cards()[i].querySelector(".s1-xr-rec__act")?.textContent;
    if (line?.startsWith("System read")) lines.push(line);
  }
  expect(lines).toContain("System read · Stationary fuel consumption record, page 1");
  expect(lines).toContain("System read · Purchased electricity record, page 1");
});
