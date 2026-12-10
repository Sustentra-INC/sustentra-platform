/* @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../lib/api")>();
  // Imported when called, not while the mock is built: the demo backend itself imports lib/api.
  return { ...actual, api: vi.fn(async (path: string, options?: never) => (await import("../demo-backend")).demoApi(path, options)) };
});

import { demoApi } from "../demo-backend";
import { resetDemoMethodology } from "../demo-backend/methodology";
import { rowAction } from "./methodologyMenu";
import { BackendMethodologyReview } from "../components/BackendMethodologyReview";
import { manufacturerEvidence } from "../fixtures/evidence/manufacturerEvidence";
import type { MethodologyRecord } from "../api/methodologyReview";
import { choose, optionsOf, shownIn } from "./dropdown";

const BASE = "/engagements/ENG-CASCADE-2025/methodology-review";
const row = (label: string) => screen.getAllByText(label).map((e) => e.closest("li, tbody")).find(Boolean) as HTMLElement;

type Wire = { fields: (MethodologyRecord & { field_id: string })[]; ai: { enabled: boolean } };
const get = () => demoApi<Wire>(BASE);

async function open(onOpenDocument = vi.fn()) {
  render(<BackendMethodologyReview engagementId="ENG-CASCADE-2025" onOpenDocument={onOpenDocument} />);
  await screen.findByText("Consolidation approach", {}, { timeout: 3000 });
  return onOpenDocument;
}

async function prefillViaUi() {
  fireEvent.click(screen.getByRole("button", { name: "Read the client's reports with Sustentra's AI" }));
  fireEvent.click(screen.getByRole("button", { name: "Read the reports" }));
  await waitFor(() => expect(within(row("Consolidation approach")).getByRole("button", { name: "Suggested by Sustentra's AI" })).toBeTruthy(), { timeout: 3000 });
}

beforeEach(() => resetDemoMethodology());
afterEach(cleanup);

describe("the demo backend's methodology review", () => {
  it("loads with Sustentra's AI available and company statements already in", async () => {
    await open();
    expect(within(row("Reporting period")).queryByRole("button", { name: /^Accept:/ })).toBeNull(); // already accepted
    expect(within(row("Consolidation approach")).queryByText("Pending")).toBeNull();
    expect((await get()).ai.enabled).toBe(true);
    expect((await get()).fields.every((f) => !f.suggestion)).toBe(true);
  });

  it("prefill adds Claude suggestions with quotes and real documents, never pre-accepted, and twice adds no rows", async () => {
    const onOpenDocument = await open();
    await prefillViaUi();
    const ids = new Set(manufacturerEvidence.map((d) => d.documentId));
    const suggested = (await get()).fields.filter((f) => f.suggestion);
    expect(suggested.length).toBeGreaterThan(10);
    for (const f of suggested) {
      const s = f.suggestion!;
      expect(s.quote.length).toBeGreaterThanOrEqual(8);
      expect(ids.has(s.document_id)).toBe(true);
      expect(s.source_reference).toBeTruthy();
      expect(s.origin).toBe("ai");
      expect(f.decision?.status ?? "pending").toBe("pending");
      if (typeof s.value === "string" && ["Operational Control", "Equity Share", "Financial Control"].includes(s.value)) {
        expect(s.quote.toLowerCase()).toContain(s.value.toLowerCase());
      }
    }
    // Disagrees with the company's stated eGRID2023.
    expect(suggested.some((f) => JSON.stringify(f.suggestion!.value).includes("eGRID2021"))).toBe(true);

    fireEvent.click(within(row("Consolidation approach")).getByRole("button", { name: "Source: Consolidation approach" }));
    expect(onOpenDocument).toHaveBeenCalled();

    const before = (await get()).fields.length;
    await demoApi(`${BASE}/prefill`, { method: "POST", body: {} });
    expect((await get()).fields.length).toBe(before);
  });

  it("an accept sticks, with who and when, and revert restores pending with the suggestion", async () => {
    await open();
    await prefillViaUi();
    fireEvent.click(within(row("Consolidation approach")).getByRole("button", { name: "Accept: Consolidation approach" }));
    await waitFor(() => expect(within(row("Consolidation approach")).queryByRole("button", { name: /^Accept:/ })).toBeNull(), { timeout: 3000 });

    const record = (await get()).fields.find((f) => f.field_id === "consolidation_approach")!;
    expect(record.decision).toMatchObject({ status: "accepted", value: "Operational Control", by: { name: "M. Osei" } });
    expect(record.decision!.at).toMatch(/^2026-11-12T/);

    await demoApi(`${BASE}/consolidation_approach/revert`, { method: "POST", body: {} });
    const reverted = (await get()).fields.find((f) => f.field_id === "consolidation_approach")!;
    expect(reverted.decision?.status).toBe("pending");
    expect(reverted.suggestion).not.toBeNull();
    expect(reverted.history.map((h) => h.action)).toEqual(["accept", "revert"]);
  });
  it("rows Claude has not looked at show nothing, before and after a prefill that found nothing for them", async () => {
    await open();
    const biogenic = () => within(row("Indirect Biogenic")).getByRole("button", { name: /^Choose: / });
    expect(shownIn(biogenic())).toBe("");
    expect(document.body.textContent).not.toContain("Not set");
    expect((await get()).fields.filter((f) => !(f as unknown as { shown: boolean }).shown).map((f) => (f as unknown as { field_id: string }).field_id).sort()).toEqual(["boundary:acquisitions", "boundary:leased_space", "calculation:estimation", "calculation:source_records", "scope2:instruments"]);
    await prefillViaUi();
    expect(shownIn(biogenic())).toBe(""); // still undecided
    expect(within(row("Consolidation approach")).getByRole("button", { name: "Suggested by Sustentra's AI" })).toBeTruthy();
  });

  it("a prefill after a reviewer's decision leaves the decision, and the row never reads Not detected", async () => {
    await open();
    await demoApi(`${BASE}/calculation:process/edit`, { method: "POST", body: { value: "Gas meter x 1.02 \u2013 Z\u00fcrich \u6392\u653e" } });
    cleanup();
    await open();
    await prefillViaUi();
    expect(within(row("Process-specific calculations")).getByText("Gas meter x 1.02 \u2013 Z\u00fcrich \u6392\u653e")).toBeTruthy();
    expect(within(row("Process-specific calculations")).queryByText("Not detected")).toBeNull();
  });

  it("refuses to reveal a row that is always shown, and an unknown one", async () => {
    await expect(demoApi(`${BASE}/reporting_period/reveal`, { method: "POST", body: {} })).rejects.toMatchObject({ status: 422 });
    await expect(demoApi(`${BASE}/nope/reveal`, { method: "POST", body: {} })).rejects.toMatchObject({ status: 404 });
  });
  it("an empty row has no Accept; after an Edit with a value it has a value", async () => {
    await open();
    expect(within(row("Indirect Biogenic")).queryByRole("button", { name: /^Accept:/ })).toBeNull();
    await demoApi(`${BASE}/category:biogenic:indirect/edit`, { method: "POST", body: { value: "No" } });
    const listed = (await get()).fields.find((f) => (f as unknown as { field_id: string }).field_id === "category:biogenic:indirect");
    expect((listed as unknown as { display_state: string }).display_state).toBe("has_value");
    cleanup();
    await open();
    expect(within(row("Indirect Biogenic")).queryByText("Not checked yet")).toBeNull();
  });
  it("the reporting period is two real dates with the end not before the start", async () => {
    const edit = (value: unknown) => demoApi(`${BASE}/reporting_period/edit`, { method: "POST", body: { value } });
    await expect(edit({ start: "2025-12-31", end: "2025-01-01" })).rejects.toMatchObject({ status: 422 });
    await expect(edit({ start: "2025-13-45", end: "2025-12-31" })).rejects.toMatchObject({ status: 422 });
    await expect(edit({ start: "2025-01-01" })).rejects.toMatchObject({ status: 422 });
    await expect(edit("January 1 to December 31, 2025")).rejects.toMatchObject({ status: 422 });
    await edit({ start: "2024-02-29", end: "2024-12-31" });
    await open();
    expect(within(row("Reporting period")).getByText("2024-02-29 to 2024-12-31")).toBeTruthy();
  });
  describe("acquisitions and leased space (only if the company has a value)", () => {
    const addItem = (label: string) =>
      choose(screen.getByRole("button", { name: "Add an item" }), label === "Acquisitions and divestitures" ? "boundary:acquisitions" : "boundary:leased_space");

    it("are hidden on a fresh engagement and offered under Add an item", async () => {
      await open();
      expect(screen.queryByText("Acquisitions and divestitures", { selector: "span" })).toBeNull();
      const add = screen.getByRole("button", { name: "Add an item" });
      expect(optionsOf(add).map((o) => o.label)).toEqual(expect.arrayContaining(["Acquisitions and divestitures", "Treatment of leased space"]));
    });

    it("Add an item shows the row, it stays after a reload, and it stays empty once a run found nothing", async () => {
      await open();
      addItem("Acquisitions and divestitures");
      await waitFor(() => expect(row("Acquisitions and divestitures")).toBeTruthy());
      cleanup();
      await open(); // a reload
      expect(row("Acquisitions and divestitures")).toBeTruthy();
      await prefillViaUi();
      expect(within(row("Acquisitions and divestitures")).queryByText("Not detected")).toBeNull();
    });

    it("a prefill that found a quote shows the leased-space row with Claude's suggestion; the silent one stays hidden", async () => {
      await open();
      await prefillViaUi();
      expect(within(row("Treatment of leased space")).getByRole("button", { name: "Suggested by Sustentra's AI" })).toBeTruthy();
      expect(screen.queryByText("Acquisitions and divestitures", { selector: "span" })).toBeNull();
      expect(optionsOf(screen.getByRole("button", { name: "Add an item" })).map((o) => o.label)).not.toContain("Treatment of leased space");
    });

    it("saves an edit with non-ASCII text and refuses one over 2,000 characters", async () => {
      await open();
      const edit = (value: unknown) => demoApi(`${BASE}/boundary:acquisitions/edit`, { method: "POST", body: { value } });
      await expect(edit("x".repeat(2001))).rejects.toMatchObject({ status: 422 });
      await edit("Acquired M\u00fcller K\u00e4serei \u2013 Z\u00fcrich (\u745e\u58eb) in March 2025.");
      cleanup();
      await open();
      expect(within(row("Acquisitions and divestitures")).getByText("Acquired M\u00fcller K\u00e4serei \u2013 Z\u00fcrich (\u745e\u58eb) in March 2025.")).toBeTruthy();
    });
  });
  describe("GWP sets: the 500-year horizon and one row per extra set", () => {
    type WireField = { field_id: string; suggestion: { value: unknown } | null; decision: { value: unknown } | null; user_added: boolean };
    const gwpRows = async () => ((await get()).fields as unknown as WireField[]).filter((f) => f.field_id.startsWith("gwp:"));

    it("a prefill keeps the decided GWP field and adds the report's other set as its own row, once", async () => {
      await open();
      await prefillViaUi();
      const fixed = screen.getAllByText("GWP factors source").map((e) => e.closest("li, tbody")).find(Boolean) as HTMLElement; // the heading has the same words
      expect(within(fixed).queryByRole("button", { name: /^Accept:/ })).toBeNull();
      expect(within(row("GWP set")).getByRole("button", { name: "Suggested by Sustentra's AI" })).toBeTruthy();
      expect((await gwpRows()).map((r) => r.suggestion?.value)).toEqual([{ set: "AR6", horizon: "500-year" }]);
      fireEvent.click(screen.getByRole("button", { name: "Read the client's reports with Sustentra's AI" }));
      fireEvent.click(screen.getByRole("button", { name: "Read the reports" }));
      await waitFor(() => expect(screen.getByRole("region", { name: "Summary of the read" }).textContent).toMatch(/What it found/));
      expect(await gwpRows()).toHaveLength(1); // a second run adds no second copy
    });

    it("Add GWP set adds a blank row that takes the 500-year horizon and refuses an unknown one", async () => {
      await open();
      fireEvent.click(screen.getByRole("button", { name: "Add GWP set" }));
      await waitFor(() => expect(screen.getAllByText("GWP set")[0]).toBeTruthy());
      const [added] = await gwpRows();
      expect(added.user_added).toBe(true);
      const edit = (value: unknown) => demoApi(`${BASE}/${encodeURIComponent(added.field_id)}/edit`, { method: "POST", body: { value } });
      await expect(edit({ set: "AR6", horizon: "50-year" })).rejects.toMatchObject({ status: 422 });
      await edit({ set: "AR6", horizon: "500-year" });
      expect((await gwpRows())[0].decision?.value).toEqual({ set: "AR6", horizon: "500-year" });
      await demoApi(`${BASE}/gwp/edit`, { method: "POST", body: { value: { set: "AR5", horizon: "500-year" } } });
    });
  });

  describe("estimation method for missing data (a list, only if the company has a value)", () => {
    const LABEL = "Estimation method for missing data";
    const EST = "calculation:estimation";
    const edit = (value: unknown) => demoApi(`${BASE}/${EST}/edit`, { method: "POST", body: { value } });

    it("is hidden on a fresh engagement and offered under Add an item", async () => {
      await open();
      expect(screen.queryByText(LABEL, { selector: "span" })).toBeNull();
      expect(optionsOf(screen.getByRole("button", { name: "Add an item" })).map((o) => o.label)).toContain(LABEL);
    });

    it("a prefill shows the entries with a Source button", async () => {
      const onOpenDocument = await open();
      await prefillViaUi();
      const entries = row(LABEL);
      expect(within(entries).getByText("Utility invoices: Average of the adjacent months; Fuel cards: Prior-year consumption")).toBeTruthy();
      fireEvent.click(within(entries).getByRole("button", { name: `Source: ${LABEL}` }));
      expect(onOpenDocument).toHaveBeenCalled();
    });

    it("adds, edits and removes entries in the editor, with non-ASCII text, and can empty the list", async () => {
      await open();
      choose(screen.getByRole("button", { name: "Add an item" }), EST);
      await waitFor(() => expect(row(LABEL)).toBeTruthy());
      rowAction(row(LABEL), "Edit", `${LABEL}`);
      fireEvent.click(screen.getByRole("button", { name: "Add entry" }));
      fireEvent.change(screen.getByLabelText(`Source type 1: ${LABEL}`), { target: { value: "Br\u00e4ndstoff \u71c3\u6599" } });
      fireEvent.change(screen.getByLabelText(`Method 1: ${LABEL}`), { target: { value: "Vorjahr \u00d7 1,02" } });
      fireEvent.click(screen.getByRole("button", { name: "Add entry" }));
      fireEvent.change(screen.getByLabelText(`Source type 2: ${LABEL}`), { target: { value: "Meter readings" } });
      fireEvent.click(screen.getByRole("button", { name: "Save" })); // the second entry has no method
      expect((await screen.findByRole("alert")).textContent).toContain("Give every entry a source type and a method");
      fireEvent.click(screen.getByRole("button", { name: `Remove entry 2: ${LABEL}` }));
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      await waitFor(() => expect(within(row(LABEL)).getByText("Br\u00e4ndstoff \u71c3\u6599: Vorjahr \u00d7 1,02")).toBeTruthy());
      rowAction(row(LABEL), "Edit", `${LABEL}`);
      fireEvent.click(screen.getByRole("button", { name: `Remove entry 1: ${LABEL}` }));
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      await waitFor(() => expect(within(row(LABEL)).getByText("No entries")).toBeTruthy());
    });

    it("folds case like the server: Stra\u00dfe and STRASSE are one source type", async () => {
      await open();
      await expect(edit([{ source_type: "Stra\u00dfe", method: "a" }, { source_type: "  STRASSE ", method: "b" }])).rejects.toMatchObject({ status: 422 });
    });

    it("refuses a repeated source type, a blank part and an eleventh entry", async () => {
      await open();
      await expect(edit([{ source_type: "Fuel", method: "a" }, { source_type: " fuel ", method: "b" }])).rejects.toMatchObject({ status: 422 });
      await expect(edit([{ source_type: "Fuel", method: "" }])).rejects.toMatchObject({ status: 422 });
      await expect(edit(Array.from({ length: 11 }, (_, i) => ({ source_type: `S${i}`, method: "a" })))).rejects.toMatchObject({ status: 422 });
      await expect(edit("average")).rejects.toMatchObject({ status: 422 });
    });
  });
  describe("multi-select rows: Scope 2 instrument types and source records", () => {
    const INSTR = "Scope 2 instrument types (market-based)";
    const RECORDS = "Source records";
    const edit = (id: string, value: unknown) => demoApi(`${BASE}/${encodeURIComponent(id)}/edit`, { method: "POST", body: { value } });
    const accept = (id: string) => demoApi(`${BASE}/${encodeURIComponent(id)}/accept`, { method: "POST", body: {} });

    it("instrument types stay hidden until a market-based category is Yes; source records until a value", async () => {
      await open();
      expect(screen.queryByText(INSTR, { selector: "span" })).toBeNull();
      expect(screen.queryByText(RECORDS, { selector: "span" })).toBeNull();
      await edit("category:market:steam", "No");
      cleanup();
      await open();
      expect(screen.queryByText(INSTR, { selector: "span" })).toBeNull(); // a No is not a market-based number
      await edit("category:market:steam", "Yes");
      cleanup();
      await open();
      expect(screen.queryByText(INSTR, { selector: "span" })).toBeNull(); // an edit waits for Accept, so it is not a Yes in force yet
      await accept("category:market:steam");
      cleanup();
      await open();
      expect(row(INSTR)).toBeTruthy();
      expect(screen.queryByText(RECORDS, { selector: "span" })).toBeNull();
    });

    it("a prefill shows both rows with a quote and a link for each option", async () => {
      await open();
      await prefillViaUi();
      expect(within(row(INSTR)).getByText("PPA or VPPA (the Tualatin Plant PPA); Residual mix")).toBeTruthy();
      expect(within(row(RECORDS)).getByText("Utility invoices; Fuel cards (fuel card statements)")).toBeTruthy();
      expect(within(row(RECORDS)).getByRole("button", { name: `Source: ${RECORDS}` })).toBeTruthy();
    });

    it("selects and deselects options with the company's wording, None stands alone, and free additions work", async () => {
      await open();
      choose(screen.getByRole("button", { name: "Add an item" }), "calculation:source_records");
      await waitFor(() => expect(row(RECORDS)).toBeTruthy());
      rowAction(row(RECORDS), "Edit", `${RECORDS}`);
      fireEvent.click(screen.getByRole("checkbox", { name: `Meter readings: ${RECORDS}` }));
      fireEvent.change(screen.getByLabelText(`Company's wording for Meter readings: ${RECORDS}`), { target: { value: "Z\u00e4hlerst\u00e4nde \u8868\u8bfb\u6570" } });
      fireEvent.change(screen.getByLabelText(`Add another option: ${RECORDS}`), { target: { value: "Lieferscheine \u7eb8\u8d28" } });
      fireEvent.click(screen.getByRole("button", { name: "Add option" }));
      expect(screen.getByRole("checkbox", { name: `Lieferscheine \u7eb8\u8d28: ${RECORDS}` })).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      await waitFor(() => expect(within(row(RECORDS)).getByText("Meter readings (Z\u00e4hlerst\u00e4nde \u8868\u8bfb\u6570); Lieferscheine \u7eb8\u8d28")).toBeTruthy());
      rowAction(row(RECORDS), "Edit", `${RECORDS}`);
      fireEvent.click(screen.getByRole("checkbox", { name: `Meter readings: ${RECORDS}` })); // deselect
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      await waitFor(() => expect(within(row(RECORDS)).getByText("Lieferscheine \u7eb8\u8d28")).toBeTruthy());
    });

    it("None clears the other instrument types and choosing another clears None", async () => {
      await open();
      await edit("category:market:electricity", "Yes");
      await accept("category:market:electricity");
      cleanup();
      await open();
      rowAction(row(INSTR), "Edit", `${INSTR}`);
      fireEvent.click(screen.getByRole("checkbox", { name: `PPA or VPPA: ${INSTR}` }));
      fireEvent.click(screen.getByRole("checkbox", { name: `None: ${INSTR}` }));
      expect((screen.getByRole("checkbox", { name: `PPA or VPPA: ${INSTR}` }) as HTMLInputElement).checked).toBe(false);
      fireEvent.click(screen.getByRole("checkbox", { name: `Residual mix: ${INSTR}` }));
      expect((screen.getByRole("checkbox", { name: `None: ${INSTR}` }) as HTMLInputElement).checked).toBe(false);
      expect(screen.queryByLabelText(`Add another option: ${INSTR}`)).toBeNull(); // no free additions here
    });

    it("refuses an empty selection, and None as a free option in any case", async () => {
      await open();
      await expect(edit("calculation:source_records", [])).rejects.toMatchObject({ status: 422 });
      await expect(edit("scope2:instruments", [])).rejects.toMatchObject({ status: 422 });
      for (const none of ["none", "NONE", "  None "]) {
        await expect(edit("calculation:source_records", [{ option: none, wording: "" }])).rejects.toMatchObject({ status: 422 });
      }
      await edit("scope2:instruments", [{ option: "None", wording: "" }]); // the explicit empty answer
    });

    it("the editor refuses to save nothing, refuses a free None, and a free option that is a listed one selects it", async () => {
      await open();
      choose(screen.getByRole("button", { name: "Add an item" }), "calculation:source_records");
      await waitFor(() => expect(row(RECORDS)).toBeTruthy());
      rowAction(row(RECORDS), "Edit", `${RECORDS}`);
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      expect((await screen.findByRole("alert")).textContent).toContain("Choose at least one option, or reject this row");
      fireEvent.change(screen.getByLabelText(`Add another option: ${RECORDS}`), { target: { value: " NONE " } });
      fireEvent.click(screen.getByRole("button", { name: "Add option" }));
      expect((await screen.findByRole("alert")).textContent).toContain("None can't be added");
      fireEvent.change(screen.getByLabelText(`Add another option: ${RECORDS}`), { target: { value: "  METER   readings " } });
      fireEvent.click(screen.getByRole("button", { name: "Add option" }));
      expect((screen.getByRole("checkbox", { name: `Meter readings: ${RECORDS}` }) as HTMLInputElement).checked).toBe(true);
      expect(screen.getAllByRole("checkbox", { name: /meter readings/i })).toHaveLength(1); // no second box for the same option
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      await waitFor(() => expect(within(row(RECORDS)).getByText("Meter readings")).toBeTruthy());
    });

    it("refuses an option outside the list, a repeat, None with others, and an eleventh free option", async () => {
      await open();
      await expect(edit("scope2:instruments", [{ option: "Carbon offsets", wording: "" }])).rejects.toMatchObject({ status: 422 });
      await expect(edit("scope2:instruments", [{ option: "PPA or VPPA", wording: "" }, { option: " ppa or vppa", wording: "" }])).rejects.toMatchObject({ status: 422 });
      await expect(edit("scope2:instruments", [{ option: "None", wording: "" }, { option: "PPA or VPPA", wording: "" }])).rejects.toMatchObject({ status: 422 });
      await expect(edit("calculation:source_records", Array.from({ length: 11 }, (_, i) => ({ option: `Other ${i}`, wording: "" })))).rejects.toMatchObject({ status: 422 });
      await edit("calculation:source_records", [{ option: "utility invoices", wording: "" }]);
    });
  });

  describe("gases covered (one row per gas, only if the company has a value)", () => {
    const GAS_LABELS = ["Gas: CO2", "Gas: CH4", "Gas: N2O", "Gas: HFCs", "Gas: PFCs", "Gas: SF6", "Gas: NF3"];

    it("are all shown on a fresh engagement, never hidden, and read Not mentioned", async () => {
      await open();
      for (const name of ["CO₂", "CH₄", "N₂O", "HFCs", "PFCs", "SF₆", "NF₃"]) expect(within(row(name)).getByText("Not mentioned")).toBeTruthy();
      const add = screen.queryByRole("button", { name: "Add an item" });
      const offered = add ? optionsOf(add).map((o) => o.label) : [];
      for (const label of GAS_LABELS) expect(offered).not.toContain(label);
    });

    it("a gas row has its own three choices, and a reviewer can save Not mentioned", async () => {
      await open();
      rowAction(row("PFCs"), "Edit", "Gas: PFCs");
      const choices = optionsOf(screen.getByLabelText("Value: Gas: PFCs")).map((o) => o.label);
      expect(choices).toEqual(["Choose", "Included", "Declared absent", "Not mentioned"]);
      choose(screen.getByLabelText("Value: Gas: PFCs"), "Not mentioned");
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      await waitFor(() => expect(within(row("PFCs")).getByText("Not mentioned")).toBeTruthy());
    });

    it("a prefill suggests only the gases it found (all seven stay), and the category values are refused for a gas", async () => {
      await open();
      await prefillViaUi();
      expect(within(row("CO₂")).getByRole("button", { name: "Suggested by Sustentra's AI" })).toBeTruthy();
      expect(within(row("NF₃")).getByRole("button", { name: "Suggested by Sustentra's AI" })).toBeTruthy();
      expect(within(row("CH₄")).queryByRole("button", { name: "Suggested by Sustentra's AI" })).toBeNull();
      expect(within(row("CH₄")).getByText("Not mentioned")).toBeTruthy();
      const edit = (id: string, value: unknown) => demoApi(`${BASE}/${id}/edit`, { method: "POST", body: { value } });
      await expect(edit("gas:co2", "Yes")).rejects.toMatchObject({ status: 422 });
      await expect(edit("gas:co2", "Not detected")).rejects.toMatchObject({ status: 422 });
      await expect(edit("category:scope1:mobile", "Included")).rejects.toMatchObject({ status: 422 });
    });
  });
});

describe("the demo backend: an edit waits for Accept (MVP-436)", () => {
  const FIELD = "consolidation_approach";
  const edit = (value: unknown, id = FIELD) => demoApi<MethodologyRecord>(`${BASE}/${id}/edit`, { method: "POST", body: { value } });
  const accept = (id = FIELD) => demoApi<MethodologyRecord>(`${BASE}/${id}/accept`, { method: "POST", body: {} });

  it("an edit has status edited and edited: true; Accept keeps the edited value and the flag", async () => {
    const waiting = await edit("Equity Share");
    expect(waiting.decision).toMatchObject({ status: "edited", value: "Equity Share", edited: true });
    const done = await accept();
    expect(done.decision).toMatchObject({ status: "accepted", value: "Equity Share", edited: true });
    await expect(accept()).rejects.toMatchObject({ status: 409 });
  });

  it("a statement taken as it is carries no edited flag", async () => {
    const wire = await demoApi<Wire>(BASE);
    const withValue = wire.fields.find((f) => f.field_id === "reporting_period")!;
    expect(withValue.decision?.status).toBe("accepted");
    expect(withValue.decision?.edited).toBeUndefined();
  });

  it("Accept on a box takes the edited fields in it", async () => {
    await edit("Equity Share");
    const answer = await demoApi<{ accepted: string[] }>(`${BASE}/boxes/boundary/accept`, { method: "POST", body: {} });
    expect(answer.accepted).toContain(FIELD);
    const after = (await get()).fields.find((f) => f.field_id === FIELD)!;
    expect(after.decision).toMatchObject({ status: "accepted", value: "Equity Share", edited: true });
  });

  it("an edited Yes does not make a market-based category count until it is accepted", async () => {
    const id = "category:market:electricity";
    await edit("Yes", id);
    const shown = async () => (await get()).fields.find((f) => f.field_id === "scope2:instruments") as { shown?: boolean } | undefined;
    expect((await shown())?.shown).toBe(false);
    await accept(id);
    expect((await shown())?.shown).toBe(true);
  });

  it("all seven gas rows are always shown", async () => {
    const wire = await demoApi<Wire>(BASE);
    const gases = wire.fields.filter((f) => f.field_id.startsWith("gas:"));
    expect(gases).toHaveLength(7);
    expect(gases.every((f) => (f as { shown?: boolean }).shown === true)).toBe(true);
  });

  it("Revert after a re-accept brings back the waiting edit; Revert again goes to pending", async () => {
    await edit("Equity Share");
    await accept();
    const back = await demoApi<MethodologyRecord>(`${BASE}/${FIELD}/revert`, { method: "POST", body: {} });
    expect(back.decision).toMatchObject({ status: "edited", value: "Equity Share", edited: true });
    const pending = await demoApi<MethodologyRecord>(`${BASE}/${FIELD}/revert`, { method: "POST", body: {} });
    expect(pending.decision?.status).toBe("pending");
  });
});
