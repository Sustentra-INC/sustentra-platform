/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { engagementFromBackend, engagementToBackend, rebaseFacilities, withLaterList, type BackendEngagement } from "../api/engagements";
import { S1WorkpaperApp, setupGapWarning } from "../pages/S1WorkpaperApp";
import type { EngagementConfig } from "../types";
import { BACKEND_TYPE_IDS } from "../utils/documentView";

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
/** Answers a PATCH gets instead of the usual one, in order. */
let answers: ((row: BackendEngagement) => BackendEngagement)[] = [];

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
    if (answers.length) return json(200, (row = answers.shift()!(row)));
    // As the server does (facility_list.merge_save): facilities and draft stay when not sent; accepted ones merge by id.
    const { facilities, facilityDraft, facilityList, ...rest } = body.settings as Settings;
    const kept = { facilities: row.settings.facilities, facilityList: row.settings.facilityList, facilityDraft: facilityDraft ?? row.settings.facilityDraft };
    const current = (kept.facilities ?? []) as Facility[];
    const merged = kept.facilityList ? current.map((f) => ({ ...f, ...(facilityList ? facilities?.find((x) => x.facilityId === f.facilityId) : {}) })) : (facilities ?? current);
    row = { ...row, facilities_not_saved: null, settings: { ...rest, ...kept, facilities: merged } };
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
  answers = [];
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
    expect(sent.facilities).toEqual([{ facilityId: "facility-reno", sharePct: 25 }]); // only what this page changed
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
    expect(screen.getByText("The facility list changed or isn't saved yet. Check it, then accept again.")).toBeInTheDocument();
  }, 20000);
});

describe("Facility changes someone else made", () => {
  const LIST = [{ facilityId: "facility-kent", name: "Kent", sharePct: 100 }, { facilityId: "facility-reno", name: "Reno", sharePct: 100 }];

  it("says so when this page's changes were not taken, and shows the server's list", async () => {
    await open({ facilities: LIST, facilityList: ACCEPTED });
    const newer = { ...ACCEPTED, signature: "s2", at: "2026-12-28T10:00:00Z" };
    const sentence = "The facility list changed after you opened it, so your facility changes were not saved.";
    answers = [(r) => ({ ...r, facilities_not_saved: sentence, settings: { ...r.settings, facilities: [{ ...LIST[0], sharePct: 75 }], facilityList: newer } })];
    fireEvent.change(share("Kent"), { target: { value: "60" } });
    await settle(900);
    expect(screen.getByRole("alert")).toHaveTextContent(`Not saved: ${sentence}`);
    expect(share("Kent").value).toBe("75");
    expect(screen.queryByLabelText("Share (Equity Share), Reno")).toBeNull();
    await settle(900);
    expect(calls).toHaveLength(1); // nothing is sent over it
    // The next change is saved, and only then does the note go.
    fireEvent.change(share("Kent"), { target: { value: "70" } });
    await settle(900);
    expect(calls).toHaveLength(2);
    expect(screen.queryByRole("alert")).toBeNull();
  }, 20000);

  it("keeps a colleague's newer share when this page saves another one", async () => {
    await open({ facilities: LIST, facilityList: ACCEPTED });
    row = { ...row, settings: { ...row.settings, facilities: [{ ...LIST[0], sharePct: 0 }, LIST[1]] } };
    fireEvent.change(share("Reno"), { target: { value: "25" } });
    await settle(900);
    expect((row.settings.facilities as Facility[]).map((f) => f.sharePct)).toEqual([0, 25]);
    expect(share("Kent").value).toBe("0");
  }, 20000);

  it("nothing can be changed or accepted while an Accept runs", async () => {
    await open({ facilities: [] });
    let release!: () => void;
    hold = new Promise<void>((resolve) => (release = resolve));
    fireEvent.change(share("Kent"), { target: { value: "60" } });
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    await settle();
    expect(screen.getByRole("button", { name: "Accept" })).toBeDisabled();
    expect(share("Kent")).toBeDisabled();
    release();
    hold = null;
    await settle(50);
    expect(calls.filter((c) => c.what === "accept")).toHaveLength(1);
  }, 20000);
});

describe("What a save carries of the facility list", () => {
  const settings = { regulation: "SB 253", facilities: [{ facilityId: "F1", name: "Kent", sharePct: 50, gridRegion: "NWPP" }], facilityList: ACCEPTED, facilityDraft: { signature: "s2", facilities: LISTED, rev: "r1", by: "u2" } };
  const server = (over: Record<string, unknown> = {}) => ({ id: "ENG-1", name: "FY2025", updated_at: "2", settings: { ...settings, ...over } }) as unknown as BackendEngagement;
  const sent = (page: EngagementConfig, base: Record<string, unknown> = settings) => engagementToBackend(page, base).settings;

  it("nothing when this page did not change it", () => {
    const body = sent({ ...engagementFromBackend(server()), regulation: "CSRD" });
    for (const key of ["facilities", "facilityDraft", "facilityList"]) expect(body).not.toHaveProperty(key);
    expect(body.regulation).toBe("CSRD");
  });

  it("an empty list when every facility was removed before any Accept", () => {
    const base = { facilities: LISTED };
    const page = engagementFromBackend({ ...server(), settings: base } as unknown as BackendEngagement);
    expect(sent({ ...page, facilities: [] }, base).facilities).toEqual([]);
  });

  it("only the changed fields, null for one that was cleared, with the record of the list", () => {
    const page = engagementFromBackend(server());
    const body = sent({ ...page, facilities: [{ facilityId: "F1", name: "Kent", sharePct: 0 }] });
    expect(body.facilities).toEqual([{ facilityId: "F1", sharePct: 0, gridRegion: null }]);
    expect(body.facilityList).toEqual(ACCEPTED);
    expect(body).not.toHaveProperty("facilityDraft");
  });

  it("a changed draft with the one it was made from", () => {
    const page = engagementFromBackend(server());
    const body = sent({ ...page, facilityDraft: { signature: "s2", facilities: LISTED.slice(1) } });
    expect(body.facilityDraft).toEqual({ signature: "s2", facilities: LISTED.slice(1), was: "r1" });
    expect(body).not.toHaveProperty("facilities");
  });

  it("a page opened before the Accept takes the accepted list, and says its own changes are lost", () => {
    const before = { facilities: [{ facilityId: "OLD", name: "Typed in" }] };
    const page = engagementFromBackend({ ...server(), settings: before } as BackendEngagement);
    expect(rebaseFacilities(page, before, settings)).toMatchObject({ lost: false, config: { facilities: settings.facilities, facilityList: ACCEPTED } });
    expect(rebaseFacilities({ ...page, facilities: [] }, before, settings).lost).toBe(true);
  });

  it("an older answer never brings back the list an Accept replaced", () => {
    const old = { ...server(), settings: { facilities: [] } } as BackendEngagement;
    expect(withLaterList(old, server()).settings.facilities).toEqual(settings.facilities);
    expect(withLaterList(server(), old).settings.facilities).toEqual(settings.facilities);
  });
});

describe("Getting the facility list in", () => {
  it("a reviewer can say a document is the facility list", () => {
    expect(BACKEND_TYPE_IDS["Facility list"]).toBe("CT-GHG-FACSRCLIST");
  });

  it("the upload window says what to do while there are no facilities", () => {
    const page = engagementFromBackend({ id: "ENG-1", name: "FY2025", settings: {}, reporting_period_start: "2025-01-01", reporting_period_end: "2025-12-31" } as unknown as BackendEngagement);
    const none = { start: "", end: "" };
    expect(setupGapWarning(page)).toBe("Upload the company's facility list, then accept it on Methodology review.");
    expect(setupGapWarning({ ...page, reportingPeriod: none })).toBe("Add the reporting period, then upload the company's facility list and accept it on Methodology review.");
    expect(setupGapWarning({ ...page, reportingPeriod: none, facilities: [{ facilityId: "F1", name: "Kent" }] })).toBe("Add the reporting period first, so documents can be checked against the year.");
    expect(setupGapWarning({ ...page, facilities: [{ facilityId: "F1", name: "Kent" }] })).toBeNull();
  });
});
