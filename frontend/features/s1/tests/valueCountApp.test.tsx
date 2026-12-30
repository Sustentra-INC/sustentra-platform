/* @vitest-environment jsdom */
/** PRO-125: Dashboard, Requests and Findings show the one count the Evidence tree carries. */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../components/BackendMethodologyReview", async (importActual) => ({
  ...(await importActual<typeof import("../components/BackendMethodologyReview")>()),
  BackendMethodologyReview: ({ onActivity }: { onActivity?: (entries: never[]) => void }) => <button onClick={() => onActivity?.([])}>Methodology changed</button>,
}));

import { S1WorkpaperApp } from "../pages/S1WorkpaperApp";
import { viewToSearch } from "../utils/viewHistory";
import liveExample from "./fixtures/recalculationLive.json";

const USER = { email: "m.osei@example.com", firstName: "Mary", role: "org_member" as const, orgSlug: "acme" };
const ENGAGEMENT = {
  id: "ENG-1", org_id: "ORG-1", name: "FY2025 inventory", client_name: "Acme Foods", reporting_period_start: "2025-01-01",
  reporting_period_end: "2025-12-31", status: "active", settings: {}, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
};
const DOC = { document_id: "BILL", evidence_id: "EV-1", file_name: "bill.pdf", mime_type: "application/pdf", uploaded_by: USER.email, uploaded_at: "2026-10-28T10:00:00Z", processing_status: "completed" };

// The server: one count, which a saved decision changes. ``release`` holds a save open until it is called.
const server = { approach: null as string | null, accepted: 4, toReview: 5, treeFails: false, release: null as null | (() => void), saveStarted: false, split: false };
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const empty = { documents: 0, values: 0, accepted: 0, to_review: 0, issues: 0, pct_accepted: 0 };
const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const path = String(input).replace(/^\/api\/v1/, "");
  if (path === "/auth/me") return json(200, { email: USER.email, role: USER.role });
  if (path === "/engagements") return json(200, { items: [ENGAGEMENT] });
  if (path === "/engagements/ENG-1") return json(200, ENGAGEMENT);
  if (path === "/engagements/ENG-1/documents") return json(200, { items: [DOC] });
  if (path === "/engagements/ENG-1/processing-runs") return json(200, { engagement_id: "ENG-1", items: [] });
  if (path.startsWith("/engagements/ENG-1/workpaper-items")) return json(200, { items: [] });
  if (path.startsWith("/engagements/ENG-1/evidence-activity")) return json(200, { items: [], next_cursor: null });
  if (path.endsWith("/methodology-review/boundary-approach")) return json(200, { approach: server.approach });
  if (path === "/engagements/ENG-1/recalculation") return json(200, { ...liveExample, engagement_id: "ENG-1" });
  if (path.startsWith("/engagements/ENG-1/evidence-tree")) {
    if (server.treeFails) return json(500, { detail: "The evidence service is not answering." });
    return json(200, {
      value_totals: { accepted: server.accepted, to_review: server.toReview },
      // split: record 2 of BILL sits in Block 1, record 1 does not
      blocks: { summary: server.split ? [{ document_id: "BILL", file_name: "bill.pdf", summary_record_indexes: [2], also_in: [], flags: [] }] : [], summary_counts: empty, unassigned: [], unassigned_counts: empty, supporting: { scopes: [], unassigned: [], unassigned_counts: empty } },
      facilities: [], lines: [], set_aside: [],
    });
  }
  if (path === "/engagements/ENG-1/documents/review-state") {
    return json(200, {
      engagement_id: "ENG-1",
      items: [{
        document_id: "BILL", evidence_id: "EV-1", reviews: [],
        latest_run: { evidence_id: "EV-1", document_id: "BILL", canonical_type_id: "CT-S2-ELEC", target_count: 1, candidate_count: 1, found_candidate_count: 1, status: "completed" },
        extraction_result: {
          evidence_id: "EV-1", document_id: "BILL", canonical_type_id: "CT-S2-ELEC", candidate_count: 1,
          items: (server.split ? [2, 1] : [null]).map((record_index) => ({ candidate_id: `c${record_index ?? 1}`, record_index, evidence_id: "EV-1", document_id: "BILL", field_name: "activity_quantity", display_label: "Quantity", normalized_value: record_index === 2 ? 777 : 500, unit: "kWh", source_reference: { page_number: 1 } })),
        },
      }],
    });
  }
  if (path.endsWith("/record")) return json(409, { detail: "no_record_for_type" }); // its values are reviewed one by one
  if (path.endsWith("/review") && init?.method === "PUT") {
    server.saveStarted = true;
    await new Promise<void>((resolve) => (server.release = resolve));
    server.accepted += 1;
    server.toReview -= 1;
    return json(200, {});
  }
  return json(404, { detail: "Not found." });
});

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  Object.assign(server, { approach: null, accepted: 4, toReview: 5, treeFails: false, release: null, saveStarted: false, split: false });
  window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  Element.prototype.scrollTo = (() => {}) as unknown as typeof Element.prototype.scrollTo;
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

vi.setConfig({ testTimeout: 30_000 });
const SOON = { timeout: 8_000 };
const nav = (name: RegExp) => fireEvent.click(screen.getAllByRole("button", { name })[0]);
const text = () => (document.body.textContent ?? "").replace(/\s+/g, " ");
const shows = (...parts: string[]) => waitFor(() => parts.forEach((part) => expect(text()).toContain(part)), SOON);
const dashboard = (accepted: number, left: number) => shows(`${accepted} / ${accepted + left}`, `${left} left`);
const findings = (accepted: number, left: number) => shows(`${accepted} of ${accepted + left} values reviewed`);
const requests = (left: number) => shows(`${left} values waiting for review`);

const start = (view: Parameters<typeof viewToSearch>[0]) => {
  window.history.replaceState(null, "", `/?${viewToSearch(view)}&e=ENG-1`);
  return render(<S1WorkpaperApp user={USER} />);
};

describe("one value count on Dashboard, Requests and Findings", () => {
  it("is the same on all three, before and after a decision that saves after the reviewer has left", async () => {
    const { container } = start({ name: "extraction", documentId: "BILL", mode: "snippet" });
    await waitFor(() => expect(container.querySelectorAll(".s1-xr-card").length).toBeGreaterThan(0), SOON);
    fireEvent.click(screen.getAllByRole("button", { name: /^Accept( |$)/ })[0]);
    await waitFor(() => expect(server.saveStarted).toBe(true), SOON);
    nav(/^Dashboard/);
    await dashboard(4, 5);
    server.release!();
    await dashboard(5, 4);
    nav(/^Requests/);
    await requests(4);
    nav(/^Findings and conclusions/);
    await findings(5, 4);
  });

  it("agrees on a plain read", async () => {
    start({ name: "dashboard" });
    await dashboard(4, 5);
    nav(/^Requests/);
    await requests(5);
    nav(/^Findings and conclusions/);
    await findings(4, 5);
  });

  it("shows no number anywhere when the count can't be read", async () => {
    server.treeFails = true;
    start({ name: "dashboard" });
    await shows("Couldn’t load this card.");
    expect(text()).not.toContain("4 / 9");
    nav(/^Requests/);
    await shows("Requests");
    expect(text()).not.toContain("waiting for review");
    nav(/^Findings and conclusions/);
    await shows("Draft working paper");
    expect(text()).not.toContain("values reviewed");
  });

  it.each([
    ["Requests", /^Requests/, () => requests(7)],
    ["Findings", /^Findings and conclusions/, () => findings(2, 7)],
  ] as const)("is read again when %s is opened", async (_, button, shown) => {
    start({ name: "dashboard" });
    await dashboard(4, 5);
    Object.assign(server, { accepted: 2, toReview: 7 }); // changed elsewhere, nothing done on this screen
    nav(button);
    await shown();
  });

  it("gives the header each Methodology change, so it reads the accepted approach again", async () => {
    start({ name: "methodology" });
    fireEvent.click(await screen.findByRole("button", { name: /Details/ }, SOON));
    await shows("Organizational boundary approachNot set");
    server.approach = "Equity Share";
    fireEvent.click(screen.getByRole("button", { name: "Methodology changed" }));
    await shows("Organizational boundary approachEquity Share");
  });

  it("offers the values of a split document's records outside Block 1 only, and opens the waiting one", async () => {
    server.split = true;
    const { container } = start({ name: "dashboard" });
    await dashboard(4, 5);
    fireEvent.click(await screen.findByRole("button", { name: "Review values" }, SOON));
    await waitFor(() => expect(container.querySelectorAll(".s1-xr-card")).toHaveLength(1), SOON);
    const card = container.querySelector(".s1-xr-card")!.textContent;
    expect(card).toContain("500");
    expect(card).not.toContain("777");
  });
});
