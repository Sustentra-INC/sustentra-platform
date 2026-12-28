/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// Verification only as far as its save goes.
vi.mock("../components/BackendVerificationResults", async (original) => ({
  ...(await original<typeof import("../components/BackendVerificationResults")>()),
  BackendVerificationResults: ({ onSaveInputs }: { onSaveInputs: (next: object) => Promise<void> }) => (
    <button type="button" onClick={() => void onSaveInputs({ reported: { fugitive_total: 12 } })}>
      Save inputs
    </button>
  ),
}));

import { engagementFromBackend, engagementToBackend, rebaseFacilities, type BackendEngagement } from "../api/engagements";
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
const ACCEPTED = { signature: "s1", by: "u1", at: "2026-12-27T10:00:00Z" };

let row: BackendEngagement;
let calls: { what: string; body: Record<string, unknown> }[] = [];
let hold: Promise<void> | null = null;
let refuse = false;
/** The engagement list held open, or empty. */
let holdList: Promise<void> | null = null;
let noEngagements = false;
/** A read of the engagement, or an Accept, held open: its answer is what the server had when it was asked. */
let holdRead: Promise<void> | null = null;
let holdAccept: Promise<void> | null = null;
let refuseAccept = false;

const boxOfRow = (settings: Settings) => JSON.stringify([settings.facilities, settings.facilityDraft, settings.facilityList]);
/** The list's version, then the inputs saved per facility (`facility_list.rev_of`). */
const revOf = (settings: Settings) => `${boxOfRow(settings)}.${JSON.stringify(settings.recalculation ?? {})}`;
let clock = 0;
/** The engagement with these settings, as the server then answers it. */
const stored = (settings: Settings): BackendEngagement => {
  clock += 1;
  return { ...row, settings, facilities_rev: revOf(settings), updated_at: `2026-10-01T00:00:${String(clock).padStart(2, "0")}Z` };
};
const LATER = "The facility list changed after you opened it, so your facility changes were not saved.";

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
    facility_list: { state: accepted ? "accepted" : "pending", signature: "s1", facilities: LISTED, excluded: [], unread: 0, unread_documents: 0 },
  };
}

/** As the server does (`facility_choices.keep_with_sites`): what was saved by Kent's name goes by its id. */
const moved = (inputs: unknown) => JSON.parse(JSON.stringify(inputs).replaceAll('"Kent":', '"facility-kent":')) as object;

const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const path = String(input).replace(/^\/api\/v1/, "");
  const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
  if (path === "/auth/me") return json(200, { email: "m@example.com", role: "org_member" });
  if (path === "/engagements") {
    if (holdList) await holdList;
    return json(200, { items: noEngagements ? [] : [row, { ...row, id: "ENG-2", name: "Other engagement", settings: {}, facilities_rev: revOf({}) }] });
  }
  if (path === "/engagements/ENG-1" && init?.method === "PATCH") {
    calls.push({ what: "save", body });
    if (hold) await hold;
    if (refuse) return json(500, { detail: "Down." });
    // As the server does (facility_list.merge_save): the box stays when not sent, and is changed only from its own version.
    const sent = body.settings as Settings;
    const box = { facilities: row.settings.facilities, facilityList: row.settings.facilityList, facilityDraft: row.settings.facilityDraft };
    const refused = ("facilities" in sent || "facilityDraft" in sent) && String(body.facilities_rev).split(".")[0] !== boxOfRow(row.settings);
    row = stored({ ...sent, ...box, ...(refused ? {} : { facilities: sent.facilities ?? box.facilities, facilityDraft: sent.facilityDraft ?? box.facilityDraft }) } as Settings);
    if (refused) return json(200, { ...row, facilities_not_saved: LATER });
    return json(200, row);
  }
  if (path.endsWith("/facility-shares/accept")) {
    calls.push({ what: "accept", body });
    if (refuseAccept) return json(409, { detail: { code: "facility_list_changed", message: "The facility list changed, so check it and accept it again." } });
    const facilities = body.facilities as Facility[];
    const recalculation = row.settings.recalculation && moved(row.settings.recalculation);
    row = stored({ ...row.settings, facilities, facilityList: ACCEPTED, facilityDraft: undefined, ...(recalculation ? { recalculation } : {}) });
    if (holdAccept) await holdAccept;
    return json(200, { approach: "Equity Share", state: "accepted", rows: [], facilities, accepted_list: ACCEPTED, recalculation, facilities_rev: row.facilities_rev, updated_at: row.updated_at });
  }
  if (path === "/engagements/ENG-1") {
    const answer = json(200, row);
    if (holdRead) await holdRead;
    return answer;
  }
  if (path === "/engagements/ENG-2") return json(200, { ...row, id: "ENG-2", name: "Other engagement", settings: {}, facilities_rev: revOf({}) });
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
    facilities_rev: revOf(settings),
  };
  window.history.replaceState(null, "", "/?view=methodology&e=ENG-1");
  render(<S1WorkpaperApp user={{ email: "m@example.com", firstName: "Mary", role: "org_member", orgSlug: "acme", orgId: "ORG-1" }} />);
  await settle(50);
}

beforeEach(() => {
  calls = [];
  hold = null;
  refuse = false;
  holdList = null;
  noEngagements = false;
  holdRead = null;
  holdAccept = null;
  refuseAccept = false;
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
    expect((sent.facilities as Facility[]).map((f) => [f.name, f.sharePct])).toEqual([["Kent", 60], ["Reno", 25]]);
    expect(sent.facilityDraft).toBeUndefined();
    expect((row.settings.facilities as Facility[]).map((f) => f.sharePct)).toEqual([60, 25]); // taken: made from the Accept
    expect(screen.queryByText(/Not saved/)).toBeNull();
  }, 20000);

  it("takes over the inputs the server moved to a facility's id, so the next save does not bring its old name back", async () => {
    await open({ facilities: [{ facilityId: "facility-kent", name: "Kent" }], recalculation: { steam_heat_content: { Kent: 1100 }, grid_regions: { Kent: "NWPP" } } });
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    await settle(900);
    fireEvent.change(share("Reno"), { target: { value: "25" } });
    await settle(900);
    expect(calls.map((c) => c.what)).toEqual(["accept", "save"]);
    expect(settingsOf(calls[1]).recalculation).toEqual({ steam_heat_content: { "facility-kent": 1100 }, grid_regions: { "facility-kent": "NWPP" } });
  }, 20000);

  it("does not accept shares that could not be saved", async () => {
    await open({ facilities: [{ facilityId: "facility-kent", name: "Kent" }], facilityList: ACCEPTED });
    refuse = true;
    fireEvent.change(share("Kent"), { target: { value: "60" } });
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    await settle(50);
    expect(calls.map((c) => c.what)).toEqual(["save"]);
    expect(screen.getByText("Your facility changes aren't saved, so the list was not accepted.")).toBeInTheDocument();
  }, 20000);
});

describe("Opening Methodology review by its link", () => {
  const asked = () => fetchMock.mock.calls.map(([url]) => String(url));

  it("asks for the review only once the engagement is known", async () => {
    let release!: () => void;
    holdList = new Promise<void>((resolve) => (release = resolve));
    fetchMock.mockClear();
    await open({ facilities: [] });
    expect(asked().filter((url) => url.includes("methodology-review"))).toEqual([]);
    release();
    await settle(50);
    expect(screen.getAllByLabelText("Facility name")).toHaveLength(2);
    expect(asked().filter((url) => url.includes("/engagements//"))).toEqual([]);
  }, 20000);

  it("with no engagement, says to pick one and asks for nothing", async () => {
    noEngagements = true;
    fetchMock.mockClear();
    await open({ facilities: [] });
    expect(screen.getByText("Pick or create an engagement in Engagement setup to see its methodology review.")).toBeInTheDocument();
    expect(asked().filter((url) => url.includes("methodology-review"))).toEqual([]);
  }, 20000);
});

describe("Facility changes someone else made", () => {
  const LIST = [{ facilityId: "facility-kent", name: "Kent", sharePct: 100 }, { facilityId: "facility-reno", name: "Reno", sharePct: 100 }];

  it("says so when this page's changes were not taken, and shows the server's list", async () => {
    await open({ facilities: LIST, facilityList: ACCEPTED });
    row = stored({ ...row.settings, facilities: [{ ...LIST[0], sharePct: 75 }] }); // a colleague, or this person's second tab
    fireEvent.change(share("Kent"), { target: { value: "60" } });
    await settle(900);
    expect(screen.getByRole("alert")).toHaveTextContent(`Not saved: ${LATER}`);
    expect(share("Kent").value).toBe("75");
    expect(screen.queryByLabelText("Share (Equity Share), Reno")).toBeNull();
    await settle(900);
    expect(calls).toHaveLength(1); // nothing is sent over it
    // The next change is saved, and only then does the note go.
    fireEvent.change(share("Kent"), { target: { value: "70" } });
    await settle(900);
    expect(calls).toHaveLength(2);
    expect((row.settings.facilities as Facility[]).map((f) => f.sharePct)).toEqual([70]);
    expect(screen.queryByRole("alert")).toBeNull();
  }, 20000);

  it("edits made while a save is on its way are kept and saved after it, not taken for someone else's", async () => {
    await open({ facilities: LIST, facilityList: ACCEPTED });
    let release!: () => void;
    hold = new Promise<void>((resolve) => (release = resolve));
    fireEvent.change(share("Kent"), { target: { value: "60" } });
    await settle(900);
    fireEvent.change(share("Reno"), { target: { value: "25" } });
    fireEvent.change(screen.getAllByLabelText("Facility name")[1], { target: { value: "Reno Depot" } });
    await settle(900);
    expect(calls).toHaveLength(1); // one save at a time
    release();
    hold = null;
    await settle(100);
    expect(calls).toHaveLength(2);
    expect((row.settings.facilities as Facility[]).map((f) => [f.name, f.sharePct])).toEqual([["Kent", 60], ["Reno Depot", 25]]);
    expect(share("Reno Depot").value).toBe("25");
    expect(screen.queryByText(/Not saved/)).toBeNull();
  }, 20000);

  it("adds and renames on an accepted list, keeping what is not shown", async () => {
    const full = { ...LIST[0], listKey: "kent", address: "12 Dock Rd", gridRegion: "NWPP", accountNumbers: ["4417-2290"], meterNumbers: ["M-8823"] };
    await open({ facilities: [full], facilityList: ACCEPTED });
    fireEvent.change(screen.getByLabelText("Facility name"), { target: { value: "Kent Main" } });
    fireEvent.click(screen.getByRole("button", { name: "Add a facility" }));
    fireEvent.change(screen.getAllByLabelText("Facility name")[1], { target: { value: "Troy" } });
    await settle(900);
    expect(row.settings.facilities).toEqual([{ ...full, name: "Kent Main" }, { facilityId: expect.stringMatching(/^facility-/), name: "Troy", added: true }]);
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    await settle(100);
    expect(calls.map((c) => c.what)).toEqual(["save", "accept"]);
    expect(calls[1].body.facilities).toEqual(row.settings.facilities); // the Accept says what the page shows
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

/** A promise and its release. */
function held(): [Promise<void>, () => void] {
  let release!: () => void;
  return [new Promise<void>((resolve) => (release = resolve)), () => release()];
}
const go = async (name: string) => {
  fireEvent.click(screen.getByRole("button", { name }));
  await settle(50);
};

describe("Saves, reads and Accepts that cross", () => {
  const LIST = [{ facilityId: "facility-kent", name: "Kent", sharePct: 100 }, { facilityId: "facility-reno", name: "Reno", sharePct: 100 }];
  const list = { facilities: LIST, facilityList: ACCEPTED };
  const shares = () => (row.settings.facilities as Facility[]).map((f) => f.sharePct);

  it("an edit that could not be saved is still there after leaving the page, and Retry saves it", async () => {
    await open(list);
    refuse = true;
    fireEvent.change(share("Kent"), { target: { value: "60" } });
    await settle(900);
    expect(calls).toHaveLength(1);
    await go("Verification");
    await go("Methodology review");
    expect(share("Kent").value).toBe("60");
    expect(shares()).toEqual([100, 100]);
    refuse = false;
    await go("Retry");
    expect(shares()).toEqual([60, 100]);
    expect(share("Kent").value).toBe("60");
    expect(screen.queryByText(/Not saved/)).toBeNull();
  }, 20000);

  it("says that changes were not saved on the engagement they were made in, not on the one open by then", async () => {
    await open(list);
    row = stored({ ...row.settings, facilities: [{ ...LIST[0], sharePct: 75 }] });
    const [wait, release] = held();
    hold = wait;
    fireEvent.change(share("Kent"), { target: { value: "60" } });
    await go("Switch engagement");
    fireEvent.click(screen.getByRole("radio", { name: "Other engagement" }));
    await settle(50);
    await go("Engagement setup");
    release();
    hold = null;
    await settle(50);
    expect((screen.getByLabelText("Engagement name") as HTMLInputElement).value).toBe("Other engagement");
    expect(screen.queryByText(/Not saved/)).toBeNull();
    await go("Switch engagement");
    fireEvent.click(screen.getByRole("radio", { name: "FY2025" }));
    await settle(50);
    await go("Methodology review");
    expect(screen.getByText(`Not saved: ${LATER}`)).toBeInTheDocument();
  }, 20000);

  it("says so for edits still waiting when a read finds that someone else changed the list, and saves nothing over it", async () => {
    const [wait, release] = held();
    await open(list);
    await go("Verification");
    row = stored({ ...row.settings, facilities: [{ ...LIST[0], sharePct: 75 }] });
    holdRead = wait;
    await go("Methodology review");
    fireEvent.change(share("Kent"), { target: { value: "60" } });
    release();
    await settle(900);
    expect(screen.getByText(`Not saved: ${LATER}`)).toBeInTheDocument();
    expect(share("Kent").value).toBe("75");
    for (const call of calls) expect(settingsOf(call)).not.toHaveProperty("facilities");
    expect(shares()).toEqual([75]);
  }, 20000);

  it("a read that answers after a later save does not bring the old list back", async () => {
    const [wait, release] = held();
    holdRead = wait;
    await open(list);
    fireEvent.change(share("Kent"), { target: { value: "60" } });
    await settle(900);
    expect(shares()).toEqual([60, 100]);
    release();
    await settle(50);
    expect(share("Kent").value).toBe("60");
    fireEvent.change(share("Reno"), { target: { value: "25" } });
    await settle(900);
    expect(shares()).toEqual([60, 25]); // made from the save's version, so taken
    expect(screen.queryByText(/Not saved/)).toBeNull();
  }, 20000);

  it("a read that answers during a save is left alone", async () => {
    const [read, answerRead] = held();
    const [save, answerSave] = held();
    holdRead = read;
    await open(list);
    row = stored({ ...row.settings, facilities: LIST });
    hold = save;
    fireEvent.change(share("Kent"), { target: { value: "60" } });
    await settle(900);
    answerRead();
    await settle(50);
    expect(share("Kent").value).toBe("60");
    answerSave();
    hold = null;
    await settle(50);
    expect(share("Kent").value).toBe("60");
    expect(shares()).toEqual([60, 100]);
    expect(screen.queryByText(/Not saved/)).toBeNull();
  }, 20000);

  it("a Setup edit waiting while the Accept answers is saved with the accepted list, not over it", async () => {
    await open({ facilities: [{ facilityId: "OLD", name: "Typed in" }] });
    const [wait, release] = held();
    holdAccept = wait;
    await go("Accept");
    const [read, answerRead] = held();
    holdRead = read; // the Accept answers first
    await go("Engagement setup");
    fireEvent.change(screen.getByLabelText("Engagement name"), { target: { value: "FY2025 inventory" } });
    release();
    await settle(900);
    expect(calls.map((c) => c.what)).toEqual(["accept", "save"]);
    expect(calls[1].body.name).toBe("FY2025 inventory");
    expect(settingsOf(calls[1])).not.toHaveProperty("facilities");
    expect((row.settings.facilities as Facility[]).map((f) => f.name)).toEqual(["Kent", "Reno"]);
    expect(row.settings.facilityList).toEqual(ACCEPTED);
    answerRead();
    await settle(50);
  }, 20000);

  it("a refused Accept reads the list again and shows what someone else left", async () => {
    await open(list);
    row = stored({ ...row.settings, facilities: [{ ...LIST[0], sharePct: 75 }] });
    refuseAccept = true;
    await go("Accept");
    expect(share("Kent").value).toBe("75");
    expect(screen.queryByLabelText("Share (Equity Share), Reno")).toBeNull();
    refuseAccept = false;
    await go("Accept");
    expect((calls[1].body.facilities as Facility[]).map((f) => f.sharePct)).toEqual([75]);
  }, 20000);

  it("the recalculation inputs wait for a facility save on its way and keep it", async () => {
    await open(list);
    const [wait, release] = held();
    hold = wait;
    fireEvent.change(share("Kent"), { target: { value: "60" } });
    await settle(900);
    await go("Verification");
    await go("Save inputs");
    expect(calls).toHaveLength(1);
    release();
    hold = null;
    await settle(50);
    expect(calls).toHaveLength(2);
    expect(settingsOf(calls[1])).not.toHaveProperty("facilities");
    expect(row.settings.recalculation).toEqual({ reported: { fugitive_total: 12 } });
    expect(shares()).toEqual([60, 100]);
    await go("Methodology review");
    expect(screen.queryByText(/Not saved/)).toBeNull();
  }, 20000);
});

describe("What a save carries of the facility list", () => {
  const settings = { regulation: "SB 253", facilities: [{ facilityId: "F1", name: "Kent", sharePct: 50, gridRegion: "NWPP" }], facilityList: ACCEPTED, facilityDraft: { signature: "s2", facilities: LISTED, removed: [] } };
  const server = () => ({ id: "ENG-1", name: "FY2025", updated_at: "2", settings }) as unknown as BackendEngagement;
  const page = engagementFromBackend(server());
  const sent = (config: EngagementConfig) => engagementToBackend(config, settings, "r1");

  it("nothing when this page did not change it", () => {
    const body = sent({ ...page, regulation: "CSRD" });
    for (const key of ["facilities", "facilityDraft", "facilityList"]) expect(body.settings).not.toHaveProperty(key);
    expect(body.settings.regulation).toBe("CSRD");
    expect(body.facilities_rev).toBe("r1"); // the server keeps its inputs per facility when that is an older version
    expect(sent({ ...page, facilities: [{ ...page.facilities[0], listKey: "kent" }] }).settings).not.toHaveProperty("facilities"); // the server's own
  });

  it("the whole changed list, or the changed draft, and the version it was changed from", () => {
    const facilities = [{ facilityId: "F1", name: "Kent", sharePct: 0 }];
    expect(sent({ ...page, facilities })).toMatchObject({ facilities_rev: "r1", settings: { facilities } });
    expect(sent({ ...page, facilities: [] }).settings.facilities).toEqual([]);
    const draft = { signature: "s2", facilities: LISTED.slice(1), removed: ["kent"] };
    const body = sent({ ...page, facilityDraft: draft });
    expect(body).toMatchObject({ facilities_rev: "r1", settings: { facilityDraft: draft } });
    expect(body.settings).not.toHaveProperty("facilities");
  });

  it("a page opened before an Accept takes the accepted list, and says its own changes are lost", () => {
    const before = { facilities: [{ facilityId: "OLD", name: "Typed in" }] };
    const old = engagementFromBackend({ ...server(), settings: before } as unknown as BackendEngagement);
    expect(rebaseFacilities(old, before, settings, false)).toMatchObject({ lost: false, config: { facilities: settings.facilities, facilityList: ACCEPTED } });
    expect(rebaseFacilities({ ...old, facilities: [] }, before, settings, false)).toMatchObject({ lost: true, config: { facilities: settings.facilities } });
    expect(rebaseFacilities({ ...old, facilities: [] }, before, settings, true)).toMatchObject({ lost: false, config: { facilities: [] } });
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
