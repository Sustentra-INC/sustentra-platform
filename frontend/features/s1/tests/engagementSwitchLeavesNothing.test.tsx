/* @vitest-environment jsdom */
/** Another client's data is never on the screen: switching engagement, in every state the new one's reads can be in. */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { VerificationStore } from "../verification/verificationStore";

// Verification's own store, drawn plainly: the rows it marks as examined, and a way to examine one.
vi.mock("../components/BackendVerificationResults", async (importActual) => ({
  ...(await importActual<typeof import("../components/BackendVerificationResults")>()),
  BackendVerificationResults: ({ store, engagement, saveProblem }: { store: VerificationStore; engagement: { engagementId: string }; saveProblem?: { title: string } | null }) => (
    <div data-testid="verification">
      <p>{`Verification of ${engagement.engagementId}`}</p>
      {saveProblem ? <p>{saveProblem.title}</p> : null}
      {store.findings.map((f) => <p key={f.id}>{f.sentence}</p>)}
      {Object.entries(store.examinations).map(([key, e]) => <p key={key}>{`${key} ${e.examinationState} ${e.examinedBy ?? ""}`}</p>)}
      <SignOffControl target={{ type: "page", key: "verification" }} name="Verification" />
      <button onClick={() => store.recordExamination("vr:s1-mobile")}>Examine mobile</button>
    </div>
  ),
}));

// The upload goes over XMLHttpRequest, which jsdom cannot serve.
vi.mock("../api/s1Backend", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/s1Backend")>()),
  uploadDocumentWithProgress: vi.fn(async () => {
    throw new Error("The file was refused.");
  }),
}));

import { SignOffControl } from "../components/SignOff";
import { S1WorkpaperApp } from "../pages/S1WorkpaperApp";
import liveExample from "./fixtures/recalculationLive.json";

const USER = { email: "m.osei@example.com", firstName: "Mary", role: "org_member" as const, orgSlug: "acme", orgId: "ORG-1" };
const row = (id: string, name: string) => ({
  id, org_id: "ORG-1", name, client_name: `${name} client`, reporting_period_start: "2025-01-01", reporting_period_end: "2025-12-31",
  status: "active", settings: {}, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
});
const counts = { documents: 1, values: 0, accepted: 0, to_review: 0, issues: 0, pct_accepted: 0 };
const ASK = {
  id: "ASK-1", type: "missing_document", whatIsNeeded: "ALPHA request", state: "not_yet_sent", requestNumber: null, lineNumber: null, linkedFromAskId: null,
  resolution: null, withdrawReason: null, history: [], raisedByName: "ALPHA person", raisedByLogin: "a@example.com", raisedAt: "2026-10-28T10:04:00Z",
  source: { origin: "workspace_document", documentId: "ALPHA-DOC", fieldKey: null, itemLabel: "ALPHA-bill.pdf", facilityName: "ALPHA plant", period: "Jan 2025", sourcePage: null, arrival: null },
};
const FINDING = { id: "FND-1", dataPointId: "vr:s1-stationary", dataPointLabel: "ALPHA line", sentence: "ALPHA finding", cause: "ALPHA cause", magnitude: "n/a", status: "Open", withClientSince: null };
const item = (kind: string, item_key: string, payload: object) => ({ kind, item_key, payload });

/** What ENG-1 answers: everything that can be recognised says ALPHA. Another engagement answers the same routes, empty. */
function answerOf(id: string, rest: string): unknown {
  const a = id === "ENG-1";
  const signer = { name: "ALPHA signer", initials: "AS", user_id: "U-2" };
  const doc = { document_id: "ALPHA-DOC", file_name: "ALPHA-bill.pdf", also_in: [], flags: [] };
  if (rest === "") return rows().find((r) => r.id === id);
  if (rest === "/documents") return { items: a ? [{ document_id: "ALPHA-DOC", evidence_id: "EV-1", file_name: "ALPHA-bill.pdf", mime_type: "application/pdf", uploaded_by: USER.email, uploaded_at: "2026-10-28T10:00:00Z", processing_status: "completed" }] : [] };
  if (rest === "/documents/review-state") return { engagement_id: id, items: [] };
  if (rest === "/processing-runs") return { engagement_id: id, items: [] };
  if (rest === "/recalculation") return { ...liveExample, engagement_id: id };
  if (rest.startsWith("/evidence-tree")) {
    return {
      value_totals: { accepted: 0, to_review: a ? 77 : 0 },
      blocks: { summary: a ? [doc] : [], summary_counts: counts, unassigned: [], unassigned_counts: counts, supporting: { scopes: [], unassigned: a ? [doc] : [], unassigned_counts: counts } },
      facilities: [], lines: [], set_aside: [],
    };
  }
  if (rest === "/workpaper-items") {
    return { items: a ? [item("ask", ASK.id, ASK), item("finding", FINDING.id, FINDING), item("examination", "ALPHA-row", { dataPointId: "ALPHA-row", examinationState: "examined_no_exceptions", nextActionWith: "none", examinedBy: "ALPHA person" }), ...theirItems] : [] };
  }
  if (rest.startsWith("/workpaper-items/")) return { payload: {} };
  if (rest === "/evidence/arrivals") {
    const arrival = { document_id: "ALPHA-DOC", file_name: "ALPHA-arrived.pdf", action: "saved", replaced_document: null, folder_path: [], by: "ALPHA person", by_user_id: "U-2", at: "2026-10-28T10:00:00Z", values_to_accept: 3, reading: false, ask_id: "ASK-1", reply_id: "R-1", file_id: "F-1" };
    return { arrivals: a ? [arrival] : [], count: a ? 1 : 0, dismissed_at: null };
  }
  if (rest === "/signoffs") {
    return { items: a ? [{ target_type: "page", target_key: "verification", role: "reviewer", signed: true, by: signer, at: "2026-10-28T10:00:00Z", stale: false, stale_reason: null, stale_parts: [] }] : [] };
  }
  if (rest === "/assistant/ask") return { answer: "ALPHA answer", citations: [], draft: null, refused: false };
  return null;
}

const names = [["ENG-1", "First engagement"], ["ENG-2", "Second engagement"], ["ENG-3", "Third engagement"]];
let made: string[][] = [];
/** What a colleague changed on the first engagement since, and the items they saved there. */
let changed: Record<string, unknown> = {};
let theirItems: unknown[] = [];
const rows = () => [...names, ...made].map(([id, name]) => ({ ...row(id, name), ...(id === "ENG-1" ? changed : {}) }));
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
/** How a call is answered: as it is, a server error, or held until `release()`. */
type How = "ok" | "fail" | "hold";
let how: (id: string, rest: string, method: string) => How = () => "ok";
let held: { id: string; rest: string; release: (fail?: boolean) => void }[] = [];
let patches: { id: string; body: Record<string, unknown> }[] = [];
let saves: { id: string; item: string; payload: Record<string, unknown> }[] = [];

const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const path = String(input).replace(/^\/api\/v1/, "");
  const method = init?.method ?? "GET";
  if (path === "/auth/me") return json(200, { email: USER.email, role: USER.role });
  if (path === "/engagements" && method === "POST") {
    made = [["ENG-9", "New engagement"]];
    return json(201, rows().at(-1));
  }
  if (path === "/engagements") return json(200, { items: rows() });
  const m = /^\/engagements\/(ENG-\d)([^?]*)/.exec(path);
  if (!m) return json(404, { detail: "Not found." });
  const [, id, rest] = m;
  if (method === "PUT" && rest.startsWith("/workpaper-items/")) saves.push({ id, item: rest.slice("/workpaper-items/".length), payload: JSON.parse(String(init!.body)).payload });
  if (method === "PATCH") patches.push({ id, body: JSON.parse(String(init!.body)) });
  let way = how(id, rest, method);
  if (way === "hold") way = await new Promise<How>((resolve) => held.push({ id, rest, release: (fail) => resolve(fail ? "fail" : "ok") }));
  const body = way === "ok" ? answerOf(id, rest) : null;
  return way === "fail" ? json(500, { detail: "Server error." }) : body === null ? json(404, { detail: "Not found." }) : json(200, body);
});

async function settle(rounds = 12) {
  for (let i = 0; i < rounds; i += 1) await act(async () => void (await new Promise((resolve) => setTimeout(resolve, 0))));
}
vi.setConfig({ testTimeout: 60_000 });

beforeEach(() => {
  how = () => "ok";
  held = [];
  saves = [];
  patches = [];
  made = [];
  changed = {};
  theirItems = [];
  vi.stubGlobal("fetch", fetchMock);
  window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  Element.prototype.scrollTo = (() => {}) as unknown as typeof Element.prototype.scrollTo;
  Element.prototype.scrollIntoView = (() => {}) as unknown as typeof Element.prototype.scrollIntoView;
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const text = () => (document.body.textContent ?? "").replace(/\s+/g, " ");
const SCREENS = ["Dashboard", "Engagement setup", "Supporting documents", "Requests", "Methodology review", "Verification", "Findings and conclusions"];
async function go(name: string) {
  fireEvent.click(screen.getAllByRole("button", { name: new RegExp(`^${name}`) })[0]);
  await settle(4);
}
async function open(view = "dashboard") {
  window.history.replaceState(null, "", `/?view=${view}&e=ENG-1`);
  render(<S1WorkpaperApp user={USER} />);
  await settle();
}
async function switchTo(name: string) {
  fireEvent.click(screen.getByRole("button", { name: "Switch engagement" }));
  await settle(4);
  fireEvent.click(within(screen.getByRole("dialog", { name: "Switch engagement" })).getByRole("radio", { name }));
  await settle(4);
}
/** Each screen, and what of ENG-1 it says. */
async function leaks() {
  const found: string[] = [];
  for (const name of SCREENS) {
    await go(name);
    const at = text().indexOf("ALPHA");
    if (at >= 0) found.push(`${name}: ${text().slice(at, at + 50)}`);
    if (/\b77 values/.test(text())) found.push(`${name}: value count`);
  }
  fireEvent.click(screen.getAllByRole("button", { name: /^Search/ })[0]);
  fireEvent.change(screen.getByRole("combobox", { name: "Search" }), { target: { value: "bill" } });
  await settle(2);
  if (screen.queryByRole("option", { name: /ALPHA-bill/ })) found.push("Search: ALPHA-bill.pdf");
  fireEvent.click(screen.getByRole("button", { name: "Close search" }));
  return found;
}

describe("switching to another engagement", () => {
  it("the first engagement's work is on its own screens", async () => {
    await open();
    const found = (await leaks()).join("\n");
    for (const name of ["Supporting documents", "Requests", "Verification", "Findings and conclusions", "Search"]) expect(found).toContain(name);
  });

  const only = (...rests: string[]) => (way: How) => (id: string, rest: string): How => (id === "ENG-1" || rest === "" || rests.some((r) => rest.startsWith(r)) ? "ok" : way);
  const cases: [string, typeof how][] = [
    ["while nothing of it has loaded", only()("hold")],
    ["after all its reads failed", only()("fail")],
    ["with its documents and results in and the rest on its way", only("/documents", "/recalculation")("hold")],
    ["with its documents and results in and the rest failed", only("/documents", "/recalculation")("fail")],
    ["with only its saved work failed", (id, rest) => (id !== "ENG-1" && rest === "/workpaper-items" ? "fail" : "ok")],
  ];
  it.each(cases)("shows nothing of the first one %s", async (_name, next) => {
    await open();
    await leaks(); // every screen has been visited: what it read is held
    how = next;
    await switchTo("Second engagement");
    expect(await leaks()).toEqual([]);
  });

  it.each(cases)("a new engagement made on Setup shows nothing of the first one %s", async (_name, next) => {
    await open();
    await leaks();
    await go("Engagement setup");
    how = next;
    fireEvent.click(screen.getByRole("button", { name: "New engagement" }));
    fireEvent.change(screen.getByLabelText("New engagement name"), { target: { value: "New engagement" } });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await settle();
    expect(new URLSearchParams(window.location.search).get("e")).toBe("ENG-9");
    expect(await leaks()).toEqual([]);
  });

  it("drops what the first one answers after the second is open, its failures too", async () => {
    for (const failing of [false, true]) {
      how = (id, rest) => (id === "ENG-1" && rest !== "" ? "hold" : "ok");
      await open("evidence");
      const late = held;
      expect(late.some((h) => h.rest === "/documents")).toBe(true);
      await switchTo("Second engagement");
      how = () => "ok"; // what it asks for next is answered too
      await act(async () => late.forEach((h) => h.release(failing)));
      await settle();
      expect(text()).not.toContain("Couldn't load");
      expect(await leaks()).toEqual([]);
      cleanup();
      held = [];
    }
  });

  it("opens the first one again with everything it had", async () => {
    await open();
    const before = await leaks();
    await switchTo("Second engagement");
    expect(await leaks()).toEqual([]);
    await switchTo("First engagement");
    expect(await leaks()).toEqual(before);
    expect(saves).toEqual([]);
  });

  it("switched with the Activity log open, the first one's page goes, and no two parts of the screen share a key", async () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => undefined);
    await open("requests");
    expect(text()).toContain("ALPHA");
    await go("Activity log");
    expect(screen.getByRole("dialog", { name: "Activity log" })).toBeInTheDocument();
    await switchTo("Second engagement");
    await go("Verification");
    expect(await leaks()).toEqual([]);
    expect(errors.mock.calls.filter(([said]) => /same key/.test(String(said)))).toEqual([]);
    errors.mockRestore();
  });

  it("the open engagement picked again on Setup stays as it is", async () => {
    await open();
    await go("Engagement setup");
    const name = screen.getByLabelText("Engagement name");
    fireEvent.change(name, { target: { value: "Typed just now" } });
    fireEvent.click(screen.getByLabelText("Working on"));
    await settle(4);
    fireEvent.click(screen.getByRole("option", { name: /First engagement/ }));
    await settle();
    expect(name).toHaveValue("Typed just now");
    fireEvent.click(screen.getByRole("button", { name: "Save changes" })); // sent here, not after this test
    await settle();
    expect(patches.map((p) => [p.id, p.body.name])).toEqual([["ENG-1", "Typed just now"]]);
  });

  it("work entered in the second, whose load failed, is never sent to the first; it is saved in the second once that loads", async () => {
    await open();
    how = (id, rest) => (id === "ENG-2" && rest === "/workpaper-items" ? "fail" : "ok");
    await switchTo("Second engagement");
    await go("Verification");
    fireEvent.click(screen.getByRole("button", { name: "Examine mobile" }));
    await settle(4);
    expect(text()).toContain("vr:s1-mobile examined_no_exceptions");
    await switchTo("First engagement");
    await go("Verification");
    await settle();
    expect(text()).not.toContain("vr:s1-mobile");
    expect(saves).toEqual([]);
    how = () => "ok";
    await switchTo("Second engagement");
    await settle();
    expect(saves.map((s) => [s.id, s.item])).toEqual([["ENG-2", "examination/vr%3As1-mobile"]]);
    await go("Verification");
    expect(text()).toContain("vr:s1-mobile examined_no_exceptions");
  });

  it("the answers of Sustentra's AI and the files of an upload stay with the first", async () => {
    await open();
    fireEvent.click(screen.getAllByRole("button", { name: /^Ask Sustentra/ })[0]);
    fireEvent.change(screen.getByRole("textbox", { name: "Ask the assistant" }), { target: { value: "ALPHA question" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await settle(4);
    expect(text()).toContain("ALPHA question");
    await go("Upload");
    fireEvent.change(document.querySelector<HTMLInputElement>('input[type="file"]')!, { target: { files: [new File(["x"], "ALPHA-upload.pdf", { type: "application/pdf" })] } });
    await settle();
    expect(text()).toContain("ALPHA-upload.pdf");
    how = (id) => (id === "ENG-1" ? "ok" : "fail");
    await switchTo("Second engagement");
    expect(text()).not.toContain("ALPHA");
  });

  const LOST = "Your last change wasn't saved";
  const lostNotices = () => screen.queryAllByRole("alert").filter((a) => a.textContent?.startsWith(LOST));

  it.each([["while the second is open", false], ["once the first is open again", true]])("a Setup save of the first that fails %s is said at once, and never puts a colleague's period back", async (_when, backFirst) => {
    await open("setup");
    const name = () => screen.getByLabelText("Engagement name") as HTMLInputElement;
    how = (_id, _rest, method) => (method === "PATCH" ? "hold" : "ok");
    fireEvent.change(name(), { target: { value: "ALPHA renamed" } });
    await switchTo("Second engagement"); // sends it
    expect(patches.map((p) => [p.id, p.body.name])).toEqual([["ENG-1", "ALPHA renamed"]]);
    await go("Engagement setup");
    expect(lostNotices()).toHaveLength(0);
    changed = { reporting_period_end: "2025-06-30", updated_at: "2026-10-02T00:00:00Z" };
    if (backFirst) await switchTo("First engagement");
    await act(async () => held.splice(0).forEach((h) => h.release(true)));
    await settle();
    expect(lostNotices().map((a) => a.textContent)).toEqual([`${LOST}Dismiss`]); // at once, naming nothing
    if (!backFirst) expect(text()).not.toContain("ALPHA");
    how = () => "ok";
    if (!backFirst) await switchTo("First engagement");
    await go("Engagement setup");
    await settle();
    // The server's copy, and no Retry that would send the old page.
    expect(name()).toHaveValue("First engagement");
    expect(screen.queryAllByRole("button", { name: "Retry" })).toHaveLength(0);
    fireEvent.change(name(), { target: { value: "ALPHA again" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await settle();
    expect(patches.slice(1).map((p) => [p.id, p.body.name, p.body.reporting_period_end])).toEqual([["ENG-1", "ALPHA again", "2025-06-30"]]);
    fireEvent.click(within(lostNotices()[0]).getByRole("button", { name: "Dismiss" }));
    expect(lostNotices()).toHaveLength(0);
  });

  it("a Setup save of the first that is stored once the first is open again shows there, and is not put back by the next one", async () => {
    await open("setup");
    const name = () => screen.getByLabelText("Engagement name") as HTMLInputElement;
    how = (_id, _rest, method) => (method === "PATCH" ? "hold" : "ok");
    fireEvent.change(name(), { target: { value: "ALPHA renamed" } });
    await switchTo("Second engagement");
    await switchTo("First engagement");
    await go("Engagement setup");
    changed = { name: "ALPHA renamed", updated_at: "2026-10-02T00:00:00Z" };
    await act(async () => held.splice(0).forEach((h) => h.release()));
    await settle();
    expect(name()).toHaveValue("ALPHA renamed");
    expect(lostNotices()).toHaveLength(0);
  });

  it("an examination of the first that could not be saved gives way to a colleague's, and says so", async () => {
    await open("verification");
    how = (_id, _rest, method) => (method === "PUT" ? "fail" : "ok");
    fireEvent.click(screen.getByRole("button", { name: "Examine mobile" }));
    await settle();
    await switchTo("Second engagement");
    await settle();
    expect(saves).toHaveLength(1);
    expect(text()).not.toContain(LOST);
    how = () => "ok";
    theirItems = [item("examination", "vr:s1-mobile", { dataPointId: "vr:s1-mobile", examinationState: "finding_raised", nextActionWith: "verifier" })];
    await switchTo("First engagement");
    await settle();
    await go("Verification");
    expect(text()).toContain("vr:s1-mobile finding_raised");
    expect(lostNotices()).toHaveLength(1);
    expect(saves).toHaveLength(1);
  });

  it("an examination of the first whose save fails once the second is open is said there at once, and saved in the first later", async () => {
    await open("verification");
    how = (_id, _rest, method) => (method === "PUT" ? "hold" : "ok");
    fireEvent.click(screen.getByRole("button", { name: "Examine mobile" }));
    await settle();
    await switchTo("Second engagement");
    await act(async () => held.splice(0).forEach((h) => h.release(true)));
    await settle();
    expect(lostNotices().map((a) => a.textContent)).toEqual([`${LOST}Dismiss`]);
    how = () => "ok";
    await switchTo("First engagement");
    await settle();
    expect(saves.map((s) => s.id)).toEqual(["ENG-1", "ENG-1"]);
    await go("Verification");
    expect(text()).toContain("vr:s1-mobile examined_no_exceptions");
  });
});
