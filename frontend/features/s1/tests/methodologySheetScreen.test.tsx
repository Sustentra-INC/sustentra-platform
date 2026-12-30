/* @vitest-environment jsdom */
/** Methodology review against the 24 Dec sheet: rows, labels and the row buttons (PRO-4/21/83, 82, 85, 86, S4, S5, M3). */
import "@testing-library/jest-dom/vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mock = vi.hoisted(() => ({ data: null as unknown }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((_path: string, options?: { method?: string }) => Promise.resolve(options?.method ? {} : mock.data)),
}));

import { api } from "../../../lib/api";
import type { MethodologyReviewData } from "../api/methodologyReview";
import { BackendMethodologyReview } from "../components/BackendMethodologyReview";
import { waitingForReview } from "../components/MethodologySummary";
import { factsReadByDocument } from "../utils/methodologyFacts";

const by = { name: "M. Osei", login: "mosei" };
const at = "2026-11-02T10:00:00Z";
const def = { group_label: "x", user_added: false, required: true };
const box = (id: string, label: string, field_ids: string[], row_groups: string[] = []) => ({
  box: id, label, field_ids, row_groups, shown: true, notes_key: id, request_key: `box:${id}`,
});
const SOURCES = ["Utility invoices", "Meter readings", "Other"];
const accepted = (value: unknown) => ({ status: "accepted", value, by, at });
const suggestion = (value: unknown) => ({ value, quote: "The report says so.", document_id: "d9", file_name: "Entities.pdf", source_reference: { page_number: 2 }, origin: "ai", model: "m", request_id: "r", suggested_at: at });

const entityDef = { ...def, field_id: "entity:aaaa1111", group: "boundary", box: "boundary", label: "Entity", kind: "entity", user_added: true, parts: [] };
const blankEntity = { name: "", facilities: [], equity_share_pct: null, financial_control: null, included: null };

function fixture(): Record<string, unknown> {
  return {
    ai: { enabled: true, reason_code: null, reason: null },
    groups: [{ group: "boundary", label: "Organizational boundary" }],
    row_groups: ["entities", "gwp"],
    boxes: [
      box("boundary", "Organizational boundary", ["consolidation_approach"], ["entities"]),
      box("scope2_location", "Scope 2 location-based", ["category:location:electricity"]),
      box("scope2_market", "Scope 2 market-based", ["category:market:electricity", "scope2:instruments"]),
      box("gwp", "GWP source", ["gwp"], ["gwp"]),
      box("calculation", "Calculation methodology", ["calculation:source_records"]),
    ],
    unplaced_notes: [],
    catalog: [
      { ...def, field_id: "consolidation_approach", group: "boundary", box: "boundary", label: "Organizational boundary approach", kind: "enum", allowed: ["Equity Share"] },
      entityDef,
      { ...def, field_id: "category:location:electricity", group: "scope2", box: "scope2_location", label: "Location-based Purchased Electricity", kind: "enum", allowed: ["Yes", "No"] },
      { ...def, field_id: "category:market:electricity", group: "scope2", box: "scope2_market", label: "Market-based Purchased Electricity", kind: "enum", allowed: ["Yes", "No"] },
      { ...def, field_id: "scope2:instruments", group: "scope2", box: "scope2_market", label: "Scope 2 instrument types (market-based)", kind: "text" },
      { ...def, field_id: "gwp", group: "gwp", box: "gwp", label: "GWP source", kind: "gwp", allowed: { set: ["AR5"], horizon: ["100-year", "20-year"] } },
      { ...def, field_id: "calculation:source_records", group: "calculation", box: "calculation", label: "Source records", kind: "multiselect", free: true, allowed: SOURCES },
    ],
    fields: [
      { field_id: "consolidation_approach", suggestion: null, decision: accepted("Equity Share"), history: [] },
      { field_id: "entity:aaaa1111", user_added: true, suggestion: suggestion({ ...blankEntity, name: "Larkspur Ltd", equity_share_pct: 40 }), decision: null, history: [] },
      { field_id: "category:location:electricity", suggestion: null, decision: accepted("Yes"), history: [] },
      { field_id: "category:market:electricity", suggestion: null, decision: accepted("No"), history: [] },
      { field_id: "scope2:instruments", suggestion: null, decision: null, history: [] },
      {
        field_id: "gwp",
        suggestion: null,
        decision: { status: "edited", value: { set: "AR5", horizon: "20-year" }, by, at },
        history: [],
        issue: { code: "not_100_year", message: "The time horizon is 20-year. Sustentra calculates with 100-year GWP values only.", resolved: false, resolved_by: null, resolved_at: null },
      },
      {
        field_id: "calculation:source_records",
        suggestion: null,
        decision: { status: "edited", value: [{ option: "Utility invoices", wording: "monthly PDF bills" }, { option: "Meter readings", wording: "" }, { option: "Other", wording: "Delivery slips" }], by, at },
        history: [],
      },
    ],
  };
}

const card = (label: string) => screen.getByRole("region", { name: label }) as HTMLElement;
const row = (cardLabel: string, text: string) => within(card(cardLabel)).getByText(text).closest("tbody") as HTMLElement;

async function open(data: unknown = fixture()) {
  mock.data = data;
  render(<BackendMethodologyReview engagementId="e1" onOpenDocument={vi.fn()} />);
  await screen.findByRole("region", { name: "Organizational boundary" });
}

beforeEach(() => vi.mocked(api).mockClear());
afterEach(cleanup);

describe("Organizational boundary box without the entity table (PRO-4, PRO-21, PRO-83)", () => {
  it("draws no Entities table, no Add entity and no entity row, and offers no entity as a source", async () => {
    await open();
    const boundary = card("Organizational boundary");
    expect(within(boundary).queryByText("Entities")).toBeNull();
    expect(within(boundary).queryByRole("button", { name: "Add entity" })).toBeNull();
    expect(screen.queryByDisplayValue("Larkspur Ltd")).toBeNull();
    expect(within(boundary).queryByRole("button", { name: "Source: Organizational boundary" })).toBeNull();
    // the stored row's suggestion is still pending: nobody can see it, so it does not hold the box open
    expect(within(boundary).getByRole("button", { name: "Undo accept: Organizational boundary" })).toBeEnabled();
  });

  it("counts no entity row as waiting, for the header or a document's facts", () => {
    const data = { fields: [{ fieldId: "entity:aaaa1111", suggestion: suggestion({ name: "Larkspur Ltd" }), decision: null }] } as unknown as MethodologyReviewData;
    expect(waitingForReview(data)).toBe(0);
    expect(factsReadByDocument(data).size).toBe(0);
  });
});

describe("Chosen options (PRO-85)", () => {
  it("shows one chosen option per line, with wording saved earlier", async () => {
    await open();
    const value = row("Calculation methodology", "Source records").querySelector(".s1-mb-valuecell") as HTMLElement;
    expect(Array.from(value.querySelectorAll(".s1-mb-line")).map((n) => n.textContent)).toEqual([
      "Utility invoices (monthly PDF bills)",
      "Meter readings",
      "Other (Delivery slips)",
    ]);
  });

  it("opens a wording box for Other only, and keeps saved wording through a save and a re-tick", async () => {
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Edit: Source records" }));
    expect(screen.getAllByRole("textbox", { name: /Company's wording/ }).map((n) => n.getAttribute("aria-label"))).toEqual([
      "Company's wording for Other: Source records",
    ]);
    const invoices = screen.getByRole("checkbox", { name: "Utility invoices: Source records" });
    fireEvent.click(invoices);
    fireEvent.click(invoices);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(vi.mocked(api).mock.calls.some(([, o]) => (o as { method?: string })?.method)).toBe(true));
    const call = vi.mocked(api).mock.calls.find(([, o]) => (o as { method?: string })?.method)!;
    expect(JSON.stringify(call[1])).toContain("monthly PDF bills");
  });
});

describe("Row buttons (PRO-82)", () => {
  it("ends every row's buttons with Revert", async () => {
    await open();
    const groups = Array.from(document.querySelectorAll(".s1-mb-table .s1-mb-actions"));
    expect(groups.length).toBeGreaterThan(4);
    for (const g of groups) expect(g.lastElementChild?.getAttribute("aria-label")).toMatch(/^Revert: /);
  });
});

describe("Sheet labels (S4, S5)", () => {
  it("names the GWP column Assessment report", async () => {
    await open();
    expect(within(card("GWP source")).getAllByRole("columnheader")[0].textContent).toBe("Assessment report");
  });

  it("reads Purchased Electricity inside each Scope 2 box", async () => {
    await open();
    for (const name of ["Scope 2 location-based", "Scope 2 market-based"]) {
      expect(within(card(name)).getByRole("rowheader", { name: "Purchased Electricity" })).toBeTruthy();
    }
    expect(within(card("Scope 2 market-based")).getByRole("rowheader", { name: "Scope 2 instrument types (market-based)" })).toBeTruthy();
  });
});

describe("GWP Issue cell (M3)", () => {
  it("shows only the few words", async () => {
    await open();
    const gwp = card("GWP source");
    const cell = gwp.querySelector(".s1-mb-issue") as HTMLElement;
    expect(cell.textContent).toBe("Not 100-year");
    expect(within(gwp).getByRole("button", { name: "Resolve: GWP source" }).getAttribute("aria-describedby")).toBe("gwp-issue");
    expect(gwp.querySelector("#gwp-issue")?.className).toBe("s1-sr-only");
  });
});

describe("Title sizes (PRO-86)", () => {
  const css = readFileSync(resolve(__dirname, "../styles/s1-workpaper.css"), "utf8");
  it("uses the section and card title tokens", () => {
    expect(css).toMatch(/^\.s1-mb-section \{[^}]*font-size: var\(--text-lg\)/m);
    expect(css).toMatch(/^\.s1-mb \.s1-mr-card__head \.s1-mr-card__title \{ font-size: var\(--text-title\); \}/m);
  });
});
