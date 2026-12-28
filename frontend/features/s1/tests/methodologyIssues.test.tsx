/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mock = vi.hoisted(() => ({ data: null as unknown, answers: {} as Record<string, unknown> }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string, options?: { method?: string }) => {
    const key = `${options?.method ?? "GET"} ${path}`;
    if (key in mock.answers) return Promise.resolve(mock.answers[key]);
    return Promise.resolve(options?.method ? {} : mock.data);
  }),
}));

import { api } from "../../../lib/api";
import { BackendMethodologyReview } from "../components/BackendMethodologyReview";
import { NotesContext, type NotesApi } from "../components/Notes";

/**
 * Claire's sheet, rows 19 and 20 and the whole-screen features: the Emission factors source and GWP source lists with an
 * Issue column (red box with the short reason), Resolve on a line with an issue, Accept blocked while an issue is open. The
 * Biogenic box is off (SHOW_METHODOLOGY_BIOGENIC) and a line shows its note icon only when it already has notes.
 */

const BASE = "/engagements/e1/methodology-review";
const by = { name: "M. Osei", login: "mosei" };
const def = { group_label: "x", user_added: false, required: true };
const box = (id: string, label: string, field_ids: string[], row_groups: string[] = []) => ({ box: id, label, field_ids, row_groups, shown: true, notes_key: id, request_key: `box:${id}` });
const issue = (code: string, message: string, resolved = false) => ({ code, message, resolved, resolved_by: resolved ? by : null, resolved_at: resolved ? "2026-12-10T10:00:00Z" : null });
const accepted = (value: unknown) => ({ status: "accepted", value, by, at: "2026-11-02T10:00:00Z" });

function fixture(over: { s1?: unknown; gwp?: unknown; waiting?: boolean } = {}) {
  // `waiting`: the factor rows were edited and wait for Accept (an accepted box has no Accept to press, PRO-45).
  const factor = (value: unknown) => (over.waiting ? { ...accepted(value), status: "edited", edited: true } : accepted(value));
  return {
    ai: { enabled: true, reason_code: null, reason: null },
    groups: [
      { group: "factors", label: "Emission factors source" },
      { group: "gwp", label: "GWP factors source" },
      { group: "biogenic", label: "Biogenic emissions" },
    ],
    row_groups: ["factor:scope1", "factor:scope2", "gwp"],
    boxes: [
      box("factors_scope1", "Scope 1 emission factors source", [], ["factor:scope1"]),
      box("factors_scope2", "Scope 2 emission factors source", [], ["factor:scope2"]),
      box("gwp", "GWP source", ["gwp"], ["gwp"]),
      box("biogenic", "Biogenic emissions", ["category:biogenic:direct"]),
    ],
    unplaced_notes: [],
    catalog: [
      { ...def, field_id: "factor:scope1:a", group: "factors", box: "factors_scope1", label: "Scope 1 emission factor source", kind: "factor", user_added: false, parts: [{ key: "database", label: "Database", kind: "text" }] },
      { ...def, field_id: "factor:scope2:a", group: "factors", box: "factors_scope2", label: "Scope 2 emission factor source", kind: "factor", parts: [{ key: "database", label: "Database", kind: "text" }] },
      { ...def, field_id: "gwp", group: "gwp", box: "gwp", label: "GWP set", kind: "gwp", allowed: { set: ["AR4", "AR5", "AR6"], horizon: ["20-year", "100-year", "500-year"] } },
      { ...def, field_id: "category:biogenic:direct", group: "biogenic", box: "biogenic", label: "Direct biogenic", kind: "enum", allowed: ["Yes", "No", "Not detected"] },
    ],
    fields: [
      { field_id: "factor:scope1:a", suggestion: null, decision: factor({ database: "2024 GHG Emission Factors Hub" }), history: [], issue: over.s1 ?? null },
      { field_id: "factor:scope2:a", suggestion: null, decision: factor({ database: "eGRID2023" }), history: [], issue: null },
      { field_id: "gwp", suggestion: null, decision: accepted({ set: "AR5", horizon: "20-year" }), history: [], issue: over.gwp ?? null },
      { field_id: "category:biogenic:direct", suggestion: null, decision: null, history: [] },
    ],
  };
}

const S1_LABEL = "Scope 1 emission factors source";
const S2_LABEL = "Scope 2 emission factors source";
const MISMATCH = issue("mismatch", "The company's statement names '2024 GHG Emission Factors Hub', but emission factors in its workbook don't match it: Natural Gas CO2 56.1 kg/MMBtu (database 53.06).");
const NOT_100 = issue("not_100_year", "The GWP set uses a 20-year time horizon.");
const card = (label: string) => screen.getByRole("region", { name: label }) as HTMLElement;
const posts = () => vi.mocked(api).mock.calls.filter(([, o]) => (o as { method?: string } | undefined)?.method === "POST").map(([p]) => p);

const notesApi: NotesApi = { list: vi.fn(() => Promise.resolve({ items: [] })), add: vi.fn(), edit: vi.fn(), remove: vi.fn(), versions: vi.fn() };
const withNotes = (el: React.ReactElement, counts = new Map<string, number>()) => (
  <NotesContext.Provider value={{ api: notesApi, counts, me: { userId: "u1", isAdmin: true }, onChanged: vi.fn() }}>{el}</NotesContext.Provider>
);

async function open(data: unknown, ui: (el: React.ReactElement) => React.ReactElement = (el) => el) {
  mock.data = data;
  render(ui(<BackendMethodologyReview engagementId="e1" onOpenDocument={vi.fn()} />));
  await screen.findByRole("region", { name: "Scope 1 emission factors source" });
}

beforeEach(() => {
  vi.mocked(api).mockClear();
  mock.answers = {};
});
afterEach(cleanup);

describe("Emission factors source (sheet row 19)", () => {
  it("is a Scope 1 box and a Scope 2 box, each a Database and Issue list with its own + Add source, no Year or Edition", async () => {
    await open(fixture());
    const one = card("Scope 1 emission factors source");
    const two = card("Scope 2 emission factors source");
    expect(within(one).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Database", "Issue"]);
    expect(within(two).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Database", "Issue"]);
    expect(within(one).getByText("2024 GHG Emission Factors Hub")).toBeInTheDocument();
    expect(within(one).queryByText("eGRID2023")).toBeNull();
    expect(within(two).getByText("eGRID2023")).toBeInTheDocument();
    expect(within(one).getAllByRole("button", { name: "Add Scope 1 factor row" })).toHaveLength(1);
    expect(within(two).getAllByRole("button", { name: "Add Scope 2 factor row" })).toHaveLength(1);
    expect(within(one).queryByText(/Year|Edition/)).toBeNull();
  });

  it("shows the catalog's full name when the server maps the company's words to a listed database", async () => {
    const data = fixture() as { fields: Record<string, unknown>[] };
    data.fields[0] = { ...data.fields[0], database_name: "2025 GHG Emission Factors Hub" };
    await open(data);
    expect(within(card(S1_LABEL)).getByText("2025 GHG Emission Factors Hub")).toBeInTheDocument();
    expect(within(card(S1_LABEL)).queryByText("2024 GHG Emission Factors Hub")).toBeNull();
    expect(within(card(S2_LABEL)).getByText("eGRID2023")).toBeInTheDocument();
  });

  it("shows only the short reason Mismatch in a red box, and Resolve clears it through the resolve route", async () => {
    await open(fixture({ s1: MISMATCH }));
    const factors = card("Scope 1 emission factors source");
    const alert = within(factors).getByRole("alert");
    expect(within(card("Scope 2 emission factors source")).queryByRole("alert")).toBeNull();
    expect(alert).toHaveTextContent(/^Mismatch$/);
    expect(within(factors).getByRole("button", { name: "Resolve: Scope 1 emission factor source" })).toHaveAttribute("title", MISMATCH.message);
    expect(within(factors).getByRole("button", { name: "Resolve: Scope 1 emission factor source" })).toHaveAccessibleDescription(MISMATCH.message);
    mock.data = fixture({ s1: { ...MISMATCH, resolved: true } });
    fireEvent.click(within(factors).getByRole("button", { name: "Resolve: Scope 1 emission factor source" }));
    await waitFor(() => expect(posts()).toContain(`${BASE}/${encodeURIComponent("factor:scope1:a")}/resolve`));
    await waitFor(() => expect(within(card("Scope 1 emission factors source")).queryByRole("alert")).toBeNull());
    expect(within(card("Scope 1 emission factors source")).queryByRole("button", { name: /^Resolve:/ })).toBeNull();
  });

  it("blocks the box's Accept while a line has an open issue, and allows it once resolved", async () => {
    await open(fixture({ s1: MISMATCH, waiting: true }));
    const accept = within(card("Scope 1 emission factors source")).getByRole("button", { name: "Accept: Scope 1 emission factors source" });
    expect(accept).toBeDisabled();
    expect(within(card("Scope 2 emission factors source")).getByRole("button", { name: "Accept: Scope 2 emission factors source" })).toBeEnabled();
    expect(accept.getAttribute("title")).toMatch(/Resolve the issue on .*first/);
    cleanup();
    await open(fixture({ s1: { ...MISMATCH, resolved: true }, waiting: true }));
    expect(within(card("Scope 1 emission factors source")).getByRole("button", { name: "Accept: Scope 1 emission factors source" })).toBeEnabled();
  });

  it("keeps the box footer: Add to request, Note, History and Accept", async () => {
    await open(fixture({ waiting: true }), withNotes);
    for (const label of [S1_LABEL, S2_LABEL]) {
      const f = card(label);
      for (const name of [`History: ${label}`, `Accept: ${label}`, `Add a note on ${label}`]) expect(within(f).getByRole("button", { name })).toBeInTheDocument();
    }
  });
});

describe("Emission factors source with no rows", () => {
  it("still draws the box: Scope 1 and Scope 2 each say Not detected and have + Add source", async () => {
    const data = fixture() as { fields: { field_id: string }[]; catalog: { field_id: string }[] };
    data.fields = data.fields.filter((f) => !f.field_id.startsWith("factor:"));
    data.catalog = data.catalog.filter((d) => !d.field_id.startsWith("factor:"));
    await open(data);
    for (const [label, add] of [[S1_LABEL, "Add Scope 1 factor row"], [S2_LABEL, "Add Scope 2 factor row"]]) {
      const factors = card(label);
      expect(within(factors).getAllByText("Not detected")).toHaveLength(1);
      expect(within(factors).getByRole("button", { name: add })).toBeInTheDocument();
      expect(within(factors).getByRole("button", { name: `Accept: ${label}` })).toBeInTheDocument();
    }
  });
});

describe("GWP source (sheet row 20)", () => {
  it("has Assessment report, Time horizon and Issue, with the Not 100-year red box and Resolve", async () => {
    await open(fixture({ gwp: NOT_100 }));
    const gwp = card("GWP source");
    expect(within(gwp).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Assessment report", "Time horizon", "Issue", "Actions"]);
    expect(within(gwp).getByRole("alert")).toHaveTextContent("Not 100-year");
    expect(within(gwp).getByRole("button", { name: "Accept: GWP source" })).toBeDisabled();
    fireEvent.click(within(gwp).getByRole("button", { name: "Resolve: GWP set" }));
    await waitFor(() => expect(posts()).toContain(`${BASE}/gwp/resolve`));
  });

  it("has no add button, while each emission factors list keeps its own (PRO-27)", async () => {
    await open(fixture());
    expect(within(card("GWP source")).queryByRole("button", { name: /^Add (?!a note)/ })).toBeNull();
    expect(within(card(S1_LABEL)).getByRole("button", { name: "Add Scope 1 factor row" })).toHaveTextContent("+ Add source");
    expect(within(card(S2_LABEL)).getByRole("button", { name: "Add Scope 2 factor row" })).toHaveTextContent("+ Add source");
  });
});

describe("Biogenic box and per-line notes", () => {
  it("hides the Biogenic emissions box while SHOW_METHODOLOGY_BIOGENIC is false", async () => {
    await open(fixture());
    expect(screen.queryByRole("region", { name: "Biogenic emissions" })).toBeNull();
  });

  it("shows a line's note icon only when it already has notes; a box always has its Note button", async () => {
    await open(fixture(), (el) => withNotes(el, new Map([["methodology_field|gwp", 2]])));
    expect(screen.getByRole("button", { name: /2 notes on .*GWP set/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Add a note on .*Scope 1 emission factor source/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Add a note on .*GWP set/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Add a note on Scope 1 emission factors source" })).toBeInTheDocument();
  });
});
