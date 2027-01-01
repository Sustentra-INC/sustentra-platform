/* @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

/** The switch as each test sets it; the real value is checked on its own. */
const flags = vi.hoisted(() => ({ newGlossary: false }));
vi.mock("../constants/features", async (importActual) => {
  const actual = await importActual<typeof import("../constants/features")>();
  return {
    ...actual,
    get SHOW_NEW_GLOSSARY() {
      return flags.newGlossary;
    },
  };
});

import { ReferenceGlossaryPage } from "../components/ReferenceGlossaryPage";
import { S1WorkpaperApp } from "../pages/S1WorkpaperApp";

const page = (standard = "ISO 14064-3") => render(<ReferenceGlossaryPage standard={standard} />);
const text = () => document.querySelector(".s1-gl")!.textContent ?? "";
const search = (value: string) => fireEvent.change(screen.getByRole("searchbox", { name: "Search" }), { target: { value } });
const words = () => [...document.querySelectorAll(".s1-gl__word")].map((el) => el.textContent);
const card = (name: string) => screen.getByRole("region", { name });

/** The sheet's content cells (rows B5 to B13), typed out here so the page is checked against the sheet and not against
 *  its own constants. "SAI" on the sheet is "Sustentra's AI" on screen. */
const SHEET = [
  "Glossary",
  "“Prints as” is the export wording under ISO 14064-3",
  "Five colours. Each means the same thing on every page.",
  "Blocked", "Work cannot go on",
  "Pending", "A person must decide",
  "Active", "With the client or the system",
  "Done", "Finished",
  "Idle", "Not in play",
  "Document", "Value", "Comparison", "Inquiry", "Request", "Sign-off",
  "Shows on", "Upload, Supporting documents", "Supporting documents, Methodology review, Verification", "Verification, Findings", "Requests",
  "One colour, one status. The mark shows alone. The word appears on hover.",
  "Shape too. Each colour has its own shape, so it reads without colour.",
  "Edits. An edit is an action. Hover shows who, the old value and the new one.",
  "No mark. Nothing has happened yet.",
  "Reading", "In line or being read now.",
  "Read in full.",
  "A person must look. Hover shows why, such as pages not read.",
  "Could not be read. Fix or replace it.",
  "Withdrawn", "Taken out of the file.",
  "Missing", "Looked for and not found.",
  "Prepared. A person has not decided.",
  "Requested", "Asked from the client.",
  "Accepted", "A person confirmed it. Hover shows any edit.",
  "Rejected", "A person set it aside.",
  "Agrees", "Our figure matches the client’s.",
  "Differs", "Different, below materiality.",
  "Material", "Different, above materiality.",
  "Incomplete", "Evidence is still open. No comparison yet.",
  "Excluded", "Not in scope.",
  "Draft", "On the list, not sent yet. Suggested by Sustentra's AI or added by you.",
  "Sent", "Asked once. What is still missing at the due date becomes a draft request.",
  "Your turn. Sustentra's AI could not read the dates on a file.",
  "Every document asked for is in.",
  "Written, not sent yet.",
  "With the client.",
  "Your turn. The client replied, or a follow-up is due.",
  "Closed", "Ended with a conclusion and a note.",
  "Unsigned", "Not signed yet.",
  "Signed", "A named person confirmed the work.",
  "Changed after sign-off. Sign again.",
  "No issue", "Nothing is wrong.", "Prints as: Clarification resolved",
  "Corrected misstatement", "A figure was wrong. The client fixed it.", "Prints as: Misstatement, corrected",
  "Immaterial misstatement", "A figure is wrong and stays. Too small to matter.", "Prints as: Misstatement, not corrected, not material",
  "Material misstatement", "A figure is wrong and stays. Goes to Findings.", "Prints as: Material misstatement, not corrected",
  "Corrected nonconformity", "A rule was not met. The client fixed it.", "Prints as: Nonconformity, corrected",
  "Open nonconformity", "A rule is still not met. Goes to Findings.", "Prints as: Nonconformity, not corrected",
  "No evidence", "The client did not provide it. Goes to Findings.", "Prints as: Evidence not obtained",
  "The request was dropped.",
  "Initials", "A named person on your team, such as JD.",
  "Client", "The company being audited. Shows as the person’s initials in blue.", "Prints as: Responsible party",
  "Sustentra's AI", "Everything Sustentra does by itself: AI reading and drafting, plus fixed checks and calculations. A person decides.", "Prints as: AI, or Automated check",
  "Edited", "A person changed the value. An action, so it has no colour.",
  "After sign-off", "Edited once the work was signed off. Needs a reason.",
  "A question or document you ask the client for.", "Prints as: Request for clarification",
  "Evidence", "A document or record that backs a figure.",
  "Materiality", "The size at which an error would change a reader’s decision.",
  "A named person confirms the work, with a date.",
  "Engagement lead", "The person who runs the audit and approves the plan.", "Prints as: Team leader",
  "Independent reviewer", "Checks the work before the opinion. Not on the team.", "Prints as: Independent reviewer",
];

describe("the Glossary of the design sheet", () => {
  it("shows every word of the sheet, and says Sustentra's AI for SAI", () => {
    page();
    const shown = text().replace(/\s+/g, " ");
    expect(SHEET.filter((s) => !shown.includes(s))).toEqual([]);
    expect(shown).not.toMatch(/\bSAI\b/);
    expect(screen.getByRole("searchbox", { name: "Search" }).getAttribute("placeholder")).toBe("Search");
  });

  it("names the engagement's standard in the line under the title", () => {
    page("AA1000AS");
    expect(screen.getByText("“Prints as” is the export wording under AA1000AS")).toBeTruthy();
  });

  it("puts each status word in the column of its colour, with an empty cell where a thing has none", () => {
    page();
    const grid = screen.getByRole("table", { name: "Status grid" });
    const rows = within(grid).getAllByRole("row").slice(1).map((tr) => [...tr.children].map((c) => c.textContent));
    expect(rows).toEqual([
      ["Document", "Blocked", "Pending", "Reading", "Done", "Withdrawn", "Upload, Supporting documents"],
      ["Value", "Missing", "Pending", "Requested", "Accepted", "Rejected", "Supporting documents, Methodology review, Verification"],
      ["Comparison", "Material", "Differs", "Incomplete", "Agrees", "Excluded", "Verification, Findings"],
      ["Inquiry", "", "Pending", "Sent", "Done", "Draft", "Requests"],
      ["Request", "", "Pending", "Sent", "Closed", "Draft", "Requests"],
      ["Sign-off", "", "Pending", "", "Signed", "Unsigned", "Supporting documents, Methodology review, Verification"],
    ]);
  });

  it("gives each colour of the key its own shape, named for a screen reader", () => {
    page();
    const key = card("Colour key");
    const marks = within(key).getAllByRole("img");
    expect(marks.map((m) => [m.getAttribute("aria-label"), m.getAttribute("title")])).toEqual([
      ["red square", "Blocked"], ["amber diamond", "Pending"], ["indigo ring", "Active"], ["green circle", "Done"], ["grey dash", "Idle"],
    ]);
    expect(new Set(marks.map((m) => m.firstElementChild!.className)).size).toBe(5);
  });

  it("searches the word, ignoring case", () => {
    page();
    search("  WITHDRAWN ");
    expect(words()).toEqual(["Withdrawn", "Withdrawn"]);
    expect(screen.queryByRole("region", { name: "Word list: audit words" })).toBeNull();
    expect(within(screen.getByRole("table")).getByText("Document")).toBeTruthy();
    expect(within(screen.getByRole("table")).queryByText("Value")).toBeNull();
  });

  it("searches the meaning, with either apostrophe", () => {
    page();
    search("matches the client's");
    expect(words()).toEqual(["Agrees"]);
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("matches double spaces, a non-breaking hyphen and either single quote", () => {
    page();
    search("below   materiality");
    expect(words()).toEqual(["Differs"]);
    search("sign\u2011off");
    expect(words()).toContain("Sign-off");
    search("client\u2018s");
    expect(words()).toEqual(["Agrees"]);
  });

  it("finds a thing's word list by its name, and never finds SAI", () => {
    page();
    search("inquiry");
    const list = card("Word list: statuses");
    expect(within(list).getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual(["Inquiry"]);
    expect(within(list).getAllByRole("listitem")).toHaveLength(4);
    search("SAI");
    expect(screen.getByRole("status").textContent).toBe("No word matches. Try a shorter search.");
  });

  it("lets the keyboard reach the grid, to scroll it", () => {
    page();
    const scroller = screen.getByRole("group", { name: "Status grid" });
    expect(scroller.tabIndex).toBe(0);
    expect(scroller.contains(screen.getByRole("table"))).toBe(true);
  });

  it("searches the export wording", () => {
    page();
    search("responsible PARTY");
    expect(words()).toEqual(["Client"]);
    search("evidence not obtained");
    expect(words()).toEqual(["No evidence"]);
  });

  it("says so when no word matches, and comes back when the search is cleared", () => {
    page();
    expect(screen.getByRole("status").textContent).toBe("");
    search("zzz");
    expect(screen.getByRole("status").textContent).toBe("No word matches. Try a shorter search.");
    expect(screen.queryAllByRole("region")).toEqual([]);
    search("");
    expect(screen.getByRole("status").textContent).toBe("");
    expect(screen.getAllByRole("region")).toHaveLength(6);
  });
});

const ENGAGEMENT_ROW = {
  id: "ENG-1", org_id: "ORG-1", name: "FY2025 inventory", client_name: "Acme", reporting_period_start: "2025-01-01", reporting_period_end: "2025-12-31",
  status: "active", settings: {}, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
};
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
  const path = String(input).replace(/^\/api\/v1/, "");
  if (path === "/auth/me") return json(200, { email: "m@example.com", role: "org_member" });
  if (path === "/engagements/ENG-1") return json(200, ENGAGEMENT_ROW);
  if (path === "/engagements") return json(200, { items: [ENGAGEMENT_ROW] });
  if (path === "/engagements/ENG-1/documents") return json(200, { items: [] });
  if (path.startsWith("/engagements/ENG-1/evidence-tree")) return json(200, { blocks: { summary: [], unassigned: [], supporting: { scopes: [], unassigned: [] } }, facilities: [], lines: [], set_aside: [] });
  if (path === "/engagements/ENG-1/workpaper-items") return json(200, { items: [] });
  if (path === "/engagements/ENG-1/documents/review-state") return json(200, { engagement_id: "ENG-1", items: [] });
  return json(404, { detail: "Not found." });
});

async function openGlossary() {
  window.history.replaceState(null, "", "/?view=glossary&e=ENG-1");
  render(<S1WorkpaperApp user={{ email: "m@example.com", firstName: "Mary", role: "org_member", orgSlug: "acme", orgId: "ORG-1" }} />);
  await screen.findByRole("heading", { level: 1, name: "Glossary" }, { timeout: 10_000 });
}

describe("the Glossary switch", () => {
  beforeAll(() => {
    Element.prototype.scrollTo = () => {}; // jsdom has no layout
  });
  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    window.localStorage.clear();
  });
  afterEach(() => {
    flags.newGlossary = false;
    cleanup();
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it("is off", async () => {
    const actual = await vi.importActual<typeof import("../constants/features")>("../constants/features");
    expect(actual.SHOW_NEW_GLOSSARY).toBe(false);
  });

  it("off: shows today's page", async () => {
    await openGlossary();
    expect(screen.getByRole("tablist", { name: "Glossary section" })).toBeTruthy();
    expect(screen.queryByRole("searchbox", { name: "Search" })).toBeNull();
    expect(screen.queryByText("Colour key")).toBeNull();
  });

  it("on: the new page replaces it at the same address, under the same menu item", async () => {
    flags.newGlossary = true;
    await openGlossary();
    expect(screen.queryByRole("tablist", { name: "Glossary section" })).toBeNull();
    expect(screen.getByRole("heading", { level: 1, name: "Glossary" })).toBeTruthy();
    expect(screen.getByText("“Prints as” is the export wording under ISO 14064-3")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Glossary" }).getAttribute("aria-current")).toBe("page");
    expect(window.location.search).toContain("view=glossary");
  });
});
