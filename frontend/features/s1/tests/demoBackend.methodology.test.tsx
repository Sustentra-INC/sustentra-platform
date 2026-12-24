/* @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../lib/api")>();
  // Imported when called, not while the mock is built: the demo backend itself imports lib/api.
  return { ...actual, api: vi.fn(async (path: string, options?: never) => (await import("../demo-backend")).demoApi(path, options)) };
});

// The Biogenic box is off on Methodology review (SHOW_METHODOLOGY_BIOGENIC, Claire's "delay"); this file uses one of its rows.
vi.mock("../constants/features", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../constants/features")>()),
  SHOW_METHODOLOGY_BIOGENIC: true,
}));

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


    it("an added GWP row takes the 500-year horizon and refuses an unknown one", async () => {
      await demoApi(`${BASE}/rows`, { method: "POST", body: { group: "gwp" } });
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
    const acceptMarketBox = () => demoApi(`${BASE}/boxes/scope2_market/accept`, { method: "POST", body: {} });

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
      await acceptMarketBox();
      cleanup();
      await open();
      expect(row(INSTR)).toBeTruthy();
      expect(screen.queryByText(RECORDS, { selector: "span" })).toBeNull();
    });



    it("None clears the other instrument types and choosing another clears None", async () => {
      await open();
      await edit("category:market:electricity", "Yes");
      await acceptMarketBox();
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


  });
});

describe("the demo backend: an edit waits for Accept (MVP-436)", () => {
  const FIELD = "consolidation_approach";
  const edit = (value: unknown, id = FIELD) => demoApi<MethodologyRecord>(`${BASE}/${id}/edit`, { method: "POST", body: { value } });
  /** The line after its box's Accept, the only Accept there is. */
  const accept = async (box = "boundary", id = FIELD) => {
    await demoApi(`${BASE}/boxes/${box}/accept`, { method: "POST", body: {} });
    return (await get()).fields.find((f) => f.field_id === id) as unknown as MethodologyRecord;
  };

  it("an edit has status edited and edited: true; the box Accept keeps the edited value and the flag", async () => {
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
    await accept("scope2_market", id);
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

describe("the demo backend's Mismatch and Not 100-year issues", () => {
  it("has no single-line Accept, and an accepted line with an open issue still blocks its box", async () => {
    await expect(demoApi(`${BASE}/gwp/accept`, { method: "POST", body: {} })).rejects.toBeTruthy();
    await demoApi(`${BASE}/gwp/edit`, { method: "POST", body: { value: { set: "AR5", horizon: "100-year" } } });
    await demoApi(`${BASE}/boxes/gwp/accept`, { method: "POST", body: {} });
    await demoApi(`${BASE}/gwp/edit`, { method: "POST", body: { value: { set: "AR5", horizon: "20-year" } } });
    await expect(demoApi(`${BASE}/boxes/gwp/accept`, { method: "POST", body: {} })).rejects.toMatchObject({ status: 409, body: { detail: { code: "box_has_open_issues" } } });
  });

  it("raises Mismatch on a Scope 1 row naming another year, blocks Accept until Resolve, and reopens when the row changes", async () => {
    const added = await demoApi<{ field_id: string }>(`${BASE}/rows`, { method: "POST", body: { group: "factor:scope1" } });
    const id = encodeURIComponent(added.field_id);
    await demoApi(`${BASE}/${id}/edit`, { method: "POST", body: { value: { database: "2024 GHG Emission Factors Hub" } } });
    const issue = (await get()).fields.find((f) => f.field_id === added.field_id) as unknown as { issue: { code: string; resolved: boolean } };
    expect(issue.issue).toMatchObject({ code: "mismatch", resolved: false });
    await expect(demoApi(`${BASE}/boxes/factors_scope1/accept`, { method: "POST", body: {} })).rejects.toMatchObject({ status: 409, body: { detail: { code: "box_has_open_issues" } } });
    const resolved = await demoApi<{ issue: { resolved: boolean } }>(`${BASE}/${id}/resolve`, { method: "POST", body: {} });
    expect(resolved.issue.resolved).toBe(true);
    await expect(demoApi(`${BASE}/${id}/resolve`, { method: "POST", body: {} })).rejects.toMatchObject({ status: 409 });
    const again = await demoApi<{ issue: { resolved: boolean } }>(`${BASE}/${id}/edit`, { method: "POST", body: { value: { database: "2023 GHG Emission Factors Hub" } } });
    expect(again.issue.resolved).toBe(false);
  });
});
