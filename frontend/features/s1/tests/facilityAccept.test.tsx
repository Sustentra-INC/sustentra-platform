/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { adoptSavedEntries, engagementFromBackend, engagementToBackend, type BackendEngagement } from "../api/engagements";
import { S1WorkpaperApp } from "../pages/S1WorkpaperApp";

/** PRO-121: the page's saves around the facility list's Accept, against a small copy of the server. */

type Facility = Record<string, unknown>;
type Settings = Record<string, unknown> & { facilities?: Facility[] };
const LISTED = [
  { facilityId: "facility-kent", name: "Kent", listKey: "kent", source: { document_id: "d1", file_name: "List.xlsx", quote: "Kent" } },
  { facilityId: "facility-reno", name: "Reno", listKey: "reno", source: { document_id: "d1", file_name: "List.xlsx", quote: "Reno" } },
];
const ACCEPTED = { signature: "s1", by: "u1", at: "2026-12-27T10:00:00Z", names_only: false };

let row: BackendEngagement;
let calls: { what: string; body: Record<string, unknown> }[] = [];
let hold: Promise<void> | null = null;
let refuse = false;

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function methodology() {
  const accepted = Boolean(row.settings.facilityList);
  return {
    ai: { enabled: false, reason_code: "off", reason: "Off." },
    groups: [{ group: "boundary", label: "Organizational boundary" }],
    row_groups: [],
    boxes: [{ box: "boundary", label: "Organizational boundary", field_ids: ["reporting_period"], row_groups: [], shown: true, notes_key: "boundary", request_key: "box:boundary" }],
    unplaced_notes: [],
    catalog: [{ field_id: "reporting_period", group: "boundary", group_label: "Organizational boundary", box: "boundary", label: "Reporting period", kind: "date_range", user_added: false, required: true }],
    fields: [{ field_id: "reporting_period", shown: true, suggestion: null, decision: null, history: [] }],
    facility_shares: { approach: "Equity Share", state: "pending", rows: [] },
    facility_list: { state: accepted ? "accepted" : "pending", signature: "s1", facilities: LISTED, excluded: [], unread: 0, unread_documents: 0, too_large: false },
  };
}

const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const path = String(input).replace(/^\/api\/v1/, "");
  const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
  if (path === "/auth/me") return json(200, { email: "m@example.com", role: "org_member" });
  if (path === "/engagements") return json(200, { items: [row] });
  if (path === "/engagements/ENG-1" && init?.method === "PATCH") {
    calls.push({ what: "save", body });
    if (hold) await hold;
    if (refuse) return json(500, { detail: "Down." });
    row = { ...row, ...(body as Partial<BackendEngagement>) };
    return json(200, row);
  }
  if (path.endsWith("/facility-shares/accept")) {
    calls.push({ what: "accept", body });
    const facilities = (body.facilities as Facility[] | undefined) ?? row.settings.facilities;
    row = { ...row, settings: { ...row.settings, facilities, facilityList: ACCEPTED, facilityDraft: undefined } };
    return json(200, { approach: "Equity Share", state: "accepted", rows: [], facilities, accepted_list: ACCEPTED });
  }
  if (path === "/engagements/ENG-1") return json(200, row);
  if (path === "/engagements/ENG-1/methodology-review") return json(200, methodology());
  if (path === "/engagements/ENG-1/documents") return json(200, { items: [] });
  if (path.startsWith("/engagements/ENG-1/evidence-tree")) return json(200, { blocks: { summary: [], unassigned: [], supporting: { scopes: [], unassigned: [] } }, facilities: [], lines: [], set_aside: [] });
  if (path === "/engagements/ENG-1/workpaper-items") return json(200, { items: [] });
  if (path === "/engagements/ENG-1/documents/review-state") return json(200, { engagement_id: "ENG-1", items: [] });
  return json(404, { detail: "Not found." });
});

async function settle(ms = 0) {
  for (let i = 0; i < 10; i += 1) await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));
  if (ms) await act(async () => new Promise((resolve) => setTimeout(resolve, ms)));
}

const settingsOf = (call: { body: Record<string, unknown> }) => call.body.settings as Settings;
const share = (name: string) => screen.getByLabelText(`Share (Equity Share), ${name}`) as HTMLInputElement;

async function open(settings: Settings) {
  row = {
    id: "ENG-1", org_id: "ORG-1", name: "FY2025", client_name: "Acme", reporting_period_start: "2025-01-01", reporting_period_end: "2025-12-31",
    status: "active", settings, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
  };
  window.history.replaceState(null, "", "/?view=methodology&e=ENG-1");
  render(<S1WorkpaperApp user={{ email: "m@example.com", firstName: "Mary", role: "org_member", orgSlug: "acme", orgId: "ORG-1" }} />);
  await settle(50);
}

beforeEach(() => {
  calls = [];
  hold = null;
  refuse = false;
  vi.stubGlobal("fetch", fetchMock);
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("Accepting the facility list", () => {
  it("saves what is waiting first, then accepts; later saves carry the accepted list and never the old one", async () => {
    await open({ facilities: [{ facilityId: "OLD", name: "Typed in" }] });
    let release!: () => void;
    hold = new Promise<void>((resolve) => (release = resolve));
    fireEvent.change(share("Kent"), { target: { value: "60" } });
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    await settle();
    expect(calls.map((c) => c.what)).toEqual(["save"]); // the Accept waits for the save on its way
    release();
    hold = null;
    await settle(900);
    expect(calls.map((c) => c.what)).toEqual(["save", "accept"]); // and nothing is saved over it afterwards
    expect((calls[1].body.facilities as Facility[]).map((f) => [f.name, f.sharePct])).toEqual([["Kent", 60], ["Reno", undefined]]);

    fireEvent.change(share("Reno"), { target: { value: "25" } });
    await settle(900);
    const sent = settingsOf(calls[2]);
    expect(sent.facilities?.map((f) => [f.facilityId, f.sharePct])).toEqual([["facility-kent", 60], ["facility-reno", 25]]);
    expect(sent.facilityList).toEqual(ACCEPTED);
    expect(sent.facilityDraft).toBeUndefined();
    expect(screen.queryByRole("button", { name: "Remove Kent" })).toBeNull();
  }, 20000);

  it("does not accept shares that could not be saved", async () => {
    await open({ facilities: [{ facilityId: "facility-kent", name: "Kent" }], facilityList: ACCEPTED });
    refuse = true;
    fireEvent.change(share("Kent"), { target: { value: "60" } });
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    await settle(50);
    expect(calls.map((c) => c.what)).toEqual(["save"]);
    expect(screen.getByText("Your last changes aren't saved yet. Save them, then accept.")).toBeInTheDocument();
  }, 20000);
});

describe("A page opened before the Accept", () => {
  const server = (settings: Settings) => ({ id: "ENG-1", name: "FY2025", settings }) as unknown as BackendEngagement;
  const before = server({ facilities: [{ facilityId: "OLD", name: "Typed in" }] });
  const after = server({ facilities: LISTED, facilityList: ACCEPTED });

  it("sends the record of the list its own facilities came from, not the server's latest", () => {
    const page = engagementFromBackend(before);
    expect(engagementToBackend(page, after.settings).settings.facilityList).toBeUndefined();
  });

  it("takes the accepted list from the answer to its save, and an older answer never brings the old one back", () => {
    const page = adoptSavedEntries(engagementFromBackend(before), after);
    expect(page.facilities).toEqual(LISTED);
    expect(page.facilityList).toEqual(ACCEPTED);
    expect(adoptSavedEntries(page, before).facilities).toEqual(LISTED);
  });
});
