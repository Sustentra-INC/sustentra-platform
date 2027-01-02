/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mock = vi.hoisted(() => ({ data: null as unknown, fail: {} as Record<string, unknown> }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string, options?: { method?: string }) => {
    const key = `${options?.method ?? "GET"} ${path}`;
    if (key in mock.fail) return Promise.reject(mock.fail[key]);
    if (path.endsWith("/prefill")) return Promise.resolve(mock.fail.prefillResult);
    return Promise.resolve(options?.method ? {} : mock.data);
  }),
}));

import { api, ApiError } from "../../../lib/api";
import type { EngagementConfig } from "../types";
import type { Ask } from "../types/requests";
import type { AskDraft } from "../requests/requestsStore";
import { menuItems, rowAction } from "./methodologyMenu";
import { BackendMethodologyReview, dropReasonWords, followUpTarget, spendWords, statusWord } from "../components/BackendMethodologyReview";
import { currentValue, waitingForReview } from "../components/MethodologySummary";
import type { MethodologyRecord, MethodologyReviewData } from "../api/methodologyReview";
import { choose, optionsOf, shownIn, valueOf } from "./dropdown";
import { valueText } from "../utils/methodologyText";

const BASE = "/engagements/e1/methodology-review";
const by = { name: "M. Osei", login: "mosei" };

/** The API's GET answer (docs/api_contract.md), field ids and all. */
function fixture(ai: Record<string, unknown> = {}): Record<string, unknown> {
  const def = { group_label: "x", user_added: false };
  return {
    ai: { enabled: true, reason_code: null, reason: null, ...ai },
    groups: [
      { group: "boundary", label: "Organizational boundary" },
      { group: "gwp", label: "GWP factors source" },
      { group: "factors_scope1", label: "Scope 1 emission factors source" },
    ],
    row_groups: ["entities", "factor:scope1", "factor:scope2"],
    catalog: [
      { ...def, field_id: "consolidation_approach", group: "boundary", label: "Consolidation approach", kind: "enum", allowed: ["Equity Share", "Financial Control", "Operational Control"] },
      { ...def, field_id: "reporting_period", group: "boundary", label: "Reporting period", kind: "date_range" },
      { ...def, field_id: "exclusion:boundary", group: "boundary", label: "Excluded from boundary", kind: "text" },
      {
        ...def,
        field_id: "gwp",
        group: "gwp",
        label: "GWP",
        kind: "gwp",
        allowed: { set: ["AR4", "AR5", "AR6"], horizon: ["100-year", "20-year"] },
        allowed_labels: { set: { AR5: "AR5 (IPCC Fifth Assessment)" } },
        parts: [
          { key: "set", label: "Set", kind: "enum" },
          { key: "horizon", label: "Horizon", kind: "enum" },
        ],
      },
      {
        ...def,
        field_id: "entity:abc123",
        group: "boundary",
        label: "Entity row",
        kind: "entity",
        user_added: true,
        parts: [
          { key: "name", label: "Name", kind: "text" },
          { key: "facilities", label: "Facilities", kind: "list" },
          { key: "equity_share_pct", label: "Equity share", kind: "percent" },
        ],
      },
      { ...def, field_id: "factor:scope1:r1", group: "factors_scope1", label: "Scope 1 factor row 1", kind: "factor", user_added: true },
      { ...def, field_id: "weird", group: "boundary", label: "Brand new field", kind: "hologram" },
    ],
    fields: [
      {
        field_id: "consolidation_approach",
        user_added: false,
        suggestion: { value: "Operational Control", quote: "We use the operational control approach.", document_id: "d1", file_name: "GHG report.pdf", source_reference: "page 4", origin: "ai", model: "m", request_id: "r", suggested_at: "2026-11-01T10:00:00Z" },
        decision: null,
        history: [],
      },
      {
        field_id: "reporting_period",
        user_added: false,
        suggestion: null,
        decision: { status: "edited", edited: true, value: { start: "2025-01-01", end: "2025-12-31" }, by, at: "2026-11-02T10:00:00Z" },
        history: [{ at: "2026-11-02T10:00:00Z", by, action: "edit" }],
      },
      { field_id: "exclusion:boundary", user_added: false, suggestion: null, decision: null, history: [] },
      { field_id: "gwp", user_added: false, suggestion: null, decision: { status: "rejected", value: null, reason: "Wrong set", by, at: "2026-11-02T10:00:00Z" }, history: [] },
      { field_id: "entity:abc123", user_added: true, suggestion: null, decision: null, history: [{ at: "2026-11-03T10:00:00Z", by, action: "add_row" }] },
      { field_id: "factor:scope1:r1", user_added: true, suggestion: null, decision: null, history: [{ at: "2026-11-03T10:00:00Z", by, action: "add_row" }] },
      { field_id: "weird", user_added: false, suggestion: null, decision: { status: "frobnicated", value: "x", by, at: "2026-11-02T10:00:00Z" }, history: [] },
    ],
  };
}

const calls = () => vi.mocked(api).mock.calls.filter(([, o]) => o && (o as { method?: string }).method);
const row = (label: string) => screen.getAllByText(label).map((e) => e.closest("li, tbody")).find(Boolean) as HTMLElement;

async function open(onOpenDocument = vi.fn(), data: unknown = fixture()) {
  mock.data = data;
  const onActivity = vi.fn();
  render(<BackendMethodologyReview engagementId="e1" onOpenDocument={onOpenDocument} onActivity={onActivity} />);
  await screen.findByText("Consolidation approach");
  return { onOpenDocument, onActivity };
}

beforeEach(() => {
  vi.mocked(api).mockClear();
  mock.fail = {};
});

describe("Methodology review on real data", () => {

  it("words activity actions and adds Claude's suggestion", async () => {
    const { onActivity } = await open();
    const whats = (onActivity.mock.calls[0][0] as { what: string }[]).map((e) => e.what);
    expect(whats).toContain("on methodology: Reporting period");
    expect(whats).toContain("suggested on methodology: Consolidation approach");
  });

  it("builds a multi-part editor from the catalog's parts, with display names for allowed values", async () => {
    await open();
    rowAction(row("GWP"), "Edit", "GWP");
    const set = screen.getByLabelText("GWP: Set");
    expect(optionsOf(set).map((o) => o.label)).toEqual(["Choose", "AR4", "AR5 (IPCC Fifth Assessment)", "AR6"]);
    choose(set, "AR6");
    choose(screen.getByLabelText("GWP: Horizon"), "100-year");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls()).toContainEqual([`${BASE}/gwp/edit`, expect.objectContaining({ body: { value: { set: "AR6", horizon: "100-year" } } })]));
  });

  it("adds a row for each row group the API lists, and removes only rows the reviewer added", async () => {
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Add Scope 1 factor row" }));
    await waitFor(() => expect(calls()).toContainEqual([`${BASE}/rows`, expect.objectContaining({ body: { group: "factor:scope1" } })]));
    expect(menuItems(row("Consolidation approach"), "Consolidation approach")).not.toContain("Remove row");
    rowAction(row("Scope 1 factor row 1"), "Remove row", "Scope 1 factor row 1");
    await waitFor(() => expect(calls()).toContainEqual([`${BASE}/factor%3Ascope1%3Ar1`, expect.objectContaining({ method: "DELETE" })]));
  });

  it("limits what can be typed as the server does: text length", async () => {
    await open();
    rowAction(row("Excluded from boundary"), "Edit", "Excluded from boundary");
    expect((screen.getByLabelText("Value: Excluded from boundary") as HTMLInputElement).maxLength).toBe(2000);
  });

  it("shows the sentence when adding a row is refused", async () => {
    await open();
    mock.fail[`POST ${BASE}/rows`] = new ApiError(409, "This engagement already has 200 rows.", null, null);
    fireEvent.click(screen.getByRole("button", { name: "Add Scope 1 factor row" }));
    expect((await screen.findByRole("alert")).textContent).toBe("This engagement already has 200 rows.");
  });




  it("words every drop code M2 sends", () => {
    const words: Record<string, string> = {
      empty_value: "No value given",
      unknown_line: "Cited a line that isn't in the document",
      quote_not_on_document: "Quote not found in the document, or shorter than 8 characters",
      ambiguous_quote: "Quote appears in more than one place",
      value_not_in_quote: "Value isn't in the quoted text",
      unknown_document: "Cited a document that wasn't read",
      invalid_value: "Value isn't one of the allowed options",
      unknown_field: "Not a methodology field",
    };
    for (const [code, text] of Object.entries(words)) expect(dropReasonWords(code)).toBe(text);
  });







  it("words the spend from whatever numbers the server sent", () => {
    expect(spendWords({ enabled: true, reason_code: null, reason: null })).toBeNull();
    expect(spendWords({ enabled: true, reason_code: null, reason: null, month_spend_usd: 0, cap_usd: 25 })).toBe("Sustentra's AI $0.00 · Limit $25.00");
    expect(spendWords({ enabled: true, reason_code: null, reason: null, month_spend_usd: 1, scan_spend_usd: 0.07, scan_pages: 1 })).toBe("Sustentra's AI $1.00 · Scans $0.07 (1 page)");
    expect(spendWords({ enabled: true, reason_code: null, reason: null, month_spend_usd: Number.NaN, scan_spend_usd: 1 })).toBeNull();
  });


  it("copes with a status or field kind it does not know", async () => {
    await open();
    expect(statusWord("frobnicated")).toBe("Status unknown");
    const weird = row("Brand new field");
    // The row still offers Edit and Revert; the server decides what is allowed.
    expect(menuItems(weird, "Brand new field")).toEqual(["Edit", "Revert"]);
  });
  describe("the Source button", () => {
    const withRef = (source_reference: unknown, file_name = "GHG report.pdf") => {
      const d = fixture() as { fields: { suggestion: Record<string, unknown> | null }[] };
      d.fields[0].suggestion = { ...d.fields[0].suggestion!, source_reference, file_name };
      return d;
    };
    const button = () => within(row("Consolidation approach")).queryByRole("button", { name: "Source: Consolidation approach" });



    it("is not shown when the reference is null, empty or has nothing usable", async () => {
      for (const ref of [null, {}, { page_number: "4" }, { page_number: 0 }]) {
        cleanup();
        await open(vi.fn(), withRef(ref));
        expect(button()).toBeNull();
        expect(document.body.textContent).not.toContain("[object Object]");
      }
    });


  });
  describe("row states", () => {
    type Wire = { fields: Record<string, unknown>[]; catalog: Record<string, unknown>[] };
    const OPTIONAL = "optional:acquisitions";
    const LABEL = "Acquisitions und Ver\u00e4u\u00dferungen \u2013 \u4e70\u5356";
    const withStates = (states: Record<string, string>, optional?: { shown: boolean; state: string; suggestion?: boolean }) => {
      const d = fixture() as unknown as Wire;
      d.fields = d.fields.map((f) => ({ ...f, display_state: states[f.field_id as string] ?? "has_value", shown: true }));
      if (optional) {
        d.catalog.push({ group_label: "x", user_added: false, field_id: OPTIONAL, group: "boundary", label: LABEL, kind: "text", required: false });
        d.fields.push({
          field_id: OPTIONAL,
          user_added: false,
          display_state: optional.state,
          shown: optional.shown,
          suggestion: optional.suggestion
            ? { value: "Sold the Kent plant", quote: "We sold the Kent plant in March.", document_id: "d1", file_name: "GHG report.pdf", source_reference: null, origin: "ai", model: "m", request_id: "r", suggested_at: "2026-11-01T10:00:00Z" }
            : null,
          decision: null,
          history: [],
        });
      }
      return d;
    };

    it("shows nothing for an empty row before Claude has run, and never Not set", async () => {
      const d = withStates({ reporting_period: "not_checked" });
      (d.fields[1] as { decision: unknown }).decision = null; // the fixture's reporting period is decided
      await open(vi.fn(), d);
      expect(within(row("Reporting period")).queryByText("Not checked yet")).toBeNull();
      expect(document.body.textContent).not.toContain("Not set");
    });






    it("copes with a server that sends no state at all", async () => {
      await open();
      expect(screen.getByText("Consolidation approach")).toBeTruthy();
    });
  });
  describe("reporting period as two dates", () => {
    const edit = () => rowAction(row("Reporting period"), "Edit", "Reporting period");
    const withPeriod = (decision: unknown) => {
      const d = fixture() as unknown as { fields: Record<string, unknown>[] };
      (d.fields[1] as { decision: unknown }).decision = decision;
      return d;
    };

    it("edits with two date inputs and sends both as dates", async () => {
      await open(vi.fn(), withPeriod(null));
      edit();
      expect((screen.getByLabelText("Start date: Reporting period") as HTMLInputElement).type).toBe("date");
      fireEvent.change(screen.getByLabelText("Start date: Reporting period"), { target: { value: "2025-01-01" } });
      fireEvent.change(screen.getByLabelText("End date: Reporting period"), { target: { value: "2025-12-31" } });
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      await waitFor(() =>
        expect(calls()).toContainEqual([`${BASE}/reporting_period/edit`, expect.objectContaining({ body: { value: { start: "2025-01-01", end: "2025-12-31" } } })])
      );
    });

    it("asks for both dates before it sends anything", async () => {
      await open(vi.fn(), withPeriod(null));
      edit();
      fireEvent.change(screen.getByLabelText("Start date: Reporting period"), { target: { value: "2025-01-01" } });
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      expect((await screen.findByRole("alert")).textContent).toContain("Enter both a start date and an end date.");
      expect(calls().some(([path]) => String(path).endsWith("/reporting_period/edit"))).toBe(false);
    });

    it("keeps an old text value, shows it as recorded, and starts the editor empty", async () => {
      await open(vi.fn(), withPeriod({ status: "edited", value: "Fiscal 2025 \u2013 Z\u00fcrich \u6392\u653e", by, at: "2026-11-02T10:00:00Z" }));
      const period = row("Reporting period");
      expect(within(period).getByText("Recorded as: Fiscal 2025 \u2013 Z\u00fcrich \u6392\u653e")).toBeTruthy();
      edit();
      expect((screen.getByLabelText("Start date: Reporting period") as HTMLInputElement).value).toBe("");
      expect(document.body.textContent).not.toContain("[object Object]");
    });

    it("shows the server's sentence when the dates are refused", async () => {
      await open(vi.fn(), withPeriod(null));
      mock.fail[`POST ${BASE}/reporting_period/edit`] = new ApiError(422, "'Reporting period': the end date can't be before the start date.", null, null);
      edit();
      fireEvent.change(screen.getByLabelText("Start date: Reporting period"), { target: { value: "2025-12-31" } });
      fireEvent.change(screen.getByLabelText("End date: Reporting period"), { target: { value: "2025-01-01" } });
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      expect((await screen.findByRole("alert")).textContent).toContain("can't be before the start date");
    });
  });
});

describe("an option's wording beside its label", () => {
  const read = (option: string, wording: string) => valueText([{ option, wording }]);

  it("is left off only when it differs by case, spaces, hyphens, brackets or one full stop", () => {
    for (const same of ["scope 2 Location Based", "Scope 2 (location-based)", " Scope2 location-based. "]) {
      expect(read("Scope 2 location-based", same)).toBe("Scope 2 location-based");
    }
    for (const said of ["Scope 1?", "Scope 1*", "Scope 1..", "Scope 1, partly"]) expect(read("Scope 1", said)).toBe(`Scope 1 (${said})`);
    expect(read("5% estimated", "<5% estimated")).toBe("5% estimated (<5% estimated)");
  });
});

describe("the Scopes covered row", () => {
  const SCOPES = "Scopes covered";
  const withScopes = (record: Record<string, unknown> = {}, displayState = "not_detected") => {
    const d = fixture() as { catalog: Record<string, unknown>[]; fields: Record<string, unknown>[] };
    d.catalog.push({
      group_label: "x",
      user_added: false,
      field_id: "scopes:covered",
      group: "boundary",
      label: SCOPES,
      kind: "multiselect",
      allowed: ["Scope 1", "Scope 2", "Scope 3", "Not stated"],
      required: true,
    });
    d.fields.push({ field_id: "scopes:covered", user_added: false, display_state: displayState, shown: true, suggestion: null, decision: null, history: [], ...record });
    return d;
  };
  const suggestion = {
    value: [
      { option: "Scope 1", wording: "Scope 1" },
      { option: "Scope 3", wording: "category 6, business air travel" },
    ],
    quote: "Scope 1 and Scope 2 emissions of Café Québec",
    document_id: "d1",
    file_name: "Plan.pdf",
    source_reference: { page_number: 3 },
    evidence: [
      { label: "Scope 1", quote: "Scope 1 emissions of Café Québec", document_id: "d1", file_name: "Plan.pdf", source_reference: { page_number: 3 } },
      { label: "Scope 3", quote: "Scope 3 is reported only for category 6", document_id: "d1", file_name: "Plan.pdf", source_reference: { page_number: 4 } },
    ],
    origin: "ai",
    model: "m",
    request_id: "r",
    suggested_at: "2026-11-01T10:00:00Z",
  };



  const field = () => screen.getByRole("combobox", { name: `Value: ${SCOPES}` });
  const option = (name: string) => screen.getByRole("option", { name });
  const chosen = () => screen.getAllByRole("option").filter((o) => o.getAttribute("aria-selected") === "true").map((o) => o.textContent);

  it("Not stated stands alone: choosing it clears the scopes and choosing a scope clears it; it can't be a free option", async () => {
    await open(vi.fn(), withScopes());
    rowAction(row(SCOPES), "Edit", `${SCOPES}`);
    fireEvent.click(field());
    fireEvent.click(option("Scope 1"));
    fireEvent.click(option("Scope 2"));
    expect(chosen()).toEqual(["Scope 1", "Scope 2"]); // the menu stays open
    fireEvent.click(option("Not stated"));
    expect(chosen()).toEqual(["Not stated"]);
    fireEvent.click(option("Scope 3"));
    expect(chosen()).toEqual(["Scope 3"]);
    expect(screen.queryByLabelText(`Add another option: ${SCOPES}`)).toBeNull(); // no free additions on this field
  });

  it("is worked from the keyboard: arrows move, Space and Enter toggle, Escape closes on the field", async () => {
    await open(vi.fn(), withScopes());
    rowAction(row(SCOPES), "Edit", `${SCOPES}`);
    fireEvent.keyDown(field(), { key: "ArrowDown" });
    fireEvent.keyDown(field(), { key: " " });
    fireEvent.keyDown(field(), { key: "ArrowDown" });
    expect(field().getAttribute("aria-activedescendant")).toBe(option("Scope 2").id);
    fireEvent.keyDown(field(), { key: "Enter" });
    expect(chosen()).toEqual(["Scope 1", "Scope 2"]);
    expect(screen.getByRole("listbox").getAttribute("aria-multiselectable")).toBe("true");
    fireEvent.keyDown(field(), { key: "Escape" });
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(document.activeElement).toBe(field());
    expect(field().textContent).toBe("Scope 1, Scope 2");
  });

  it("is not closed by the click Firefox sends after Space", async () => {
    await open(vi.fn(), withScopes());
    rowAction(row(SCOPES), "Edit", `${SCOPES}`);
    const space = () => {
      fireEvent.keyDown(field(), { key: " " });
      fireEvent.keyUp(field(), { key: " " });
      fireEvent.click(field());
    };
    space(); // opens
    fireEvent.keyDown(field(), { key: "ArrowDown" });
    space(); // ticks
    expect(chosen()).toEqual(["Scope 1"]);
    await new Promise((r) => setTimeout(r, 0));
    fireEvent.click(field()); // a click of its own still closes
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("keeps an old saved value in the menu and saves it unchanged, without repeating a wording that is the label", async () => {
    await open(vi.fn(), withScopes({ suggestion }, "suggested"));
    const r = row(SCOPES);
    expect(r.textContent).not.toContain("Scope 1 (Scope 1)");
    expect(r.textContent).toContain("Scope 3 (category 6, business air travel)");
    rowAction(r, "Edit", `${SCOPES}`);
    expect(field().textContent).toBe("Scope 1, Scope 3");
    fireEvent.click(field());
    fireEvent.click(option("Scope 3"));
    fireEvent.click(option("Scope 3"));
    fireEvent.click(within(r).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls()).toContainEqual([`${BASE}/scopes%3Acovered/edit`, expect.objectContaining({ body: { value: suggestion.value } })])
    );
  });

  it("refuses to save nothing, naming Not stated, and saves the chosen scopes", async () => {
    await open(vi.fn(), withScopes());
    const r = row(SCOPES);
    rowAction(r, "Edit", `${SCOPES}`);
    fireEvent.click(within(r).getByRole("button", { name: "Save" }));
    expect(within(r).getByRole("alert").textContent).toBe("Choose at least one option, or Not stated if the document does not say.");
    expect(calls()).toHaveLength(0);
    fireEvent.click(field());
    fireEvent.click(option("Scope 2"));
    fireEvent.click(within(r).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls()).toContainEqual([`${BASE}/scopes%3Acovered/edit`, expect.objectContaining({ body: { value: [{ option: "Scope 2", wording: "" }] } })])
    );
  });
});

describe("a GWP set with no stated horizon and a use note", () => {
  const gwpFixture = () => {
    const d = fixture() as { catalog: Record<string, unknown>[]; fields: Record<string, unknown>[] };
    const def = d.catalog.find((c) => c.field_id === "gwp")!;
    def.allowed = { set: ["AR4", "AR5", "AR6"], horizon: ["100-year", "20-year", "500-year", "Not stated"] };
    def.parts = [
      { key: "set", label: "Set", kind: "enum" },
      { key: "horizon", label: "Horizon", kind: "enum" },
      { key: "applies_to", label: "Applies to", kind: "text" },
    ];
    const record = d.fields.find((f) => f.field_id === "gwp")!;
    record.decision = null;
    record.suggestion = {
      value: { set: "AR5", horizon: "Not stated", applies_to: "embed AR5 values" },
      quote: "Supplier factors (CEDA, DESNZ) embed AR5 values",
      document_id: "d1",
      file_name: "Plan.pdf",
      source_reference: { page_number: 5 },
      origin: "ai",
      model: "m",
      request_id: "r",
      suggested_at: "2026-11-01T10:00:00Z",
    };
    return d;
  };

  it("shows the set and a missing horizon as 'Not stated', with no 'Applies to' note", async () => {
    await open(vi.fn(), gwpFixture());
    const gwp = row("GWP");
    expect(within(gwp).getByText("AR5 (IPCC Fifth Assessment)")).toBeTruthy();
    expect(within(gwp).getByText("Not stated")).toBeTruthy();
    expect(gwp.textContent).not.toMatch(/100-year|assumed/);
    expect(gwp.textContent).not.toContain("embed AR5 values");
  });

  it("offers Not stated as a horizon and sends the use note with the edit", async () => {
    await open(vi.fn(), gwpFixture());
    rowAction(row("GWP"), "Edit", "GWP");
    const horizon = screen.getByLabelText("GWP: Horizon");
    expect(optionsOf(horizon).map((o) => o.label)).toEqual(["Choose", "100-year", "20-year", "500-year", "Not stated"]);
    expect(valueOf(horizon)).toBe("Not stated");
    fireEvent.change(screen.getByLabelText("GWP: Applies to"), { target: { value: "Zürich 排放 factors" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls()).toContainEqual([`${BASE}/gwp/edit`, expect.objectContaining({ body: { value: { set: "AR5", horizon: "Not stated", applies_to: "Zürich 排放 factors" } } })])
    );
  });
});

describe("the emission factor sources offered on a factor row", () => {
  it("shows each source by its name, never by its id, and sends the id", async () => {
    const d = fixture() as { catalog: Record<string, unknown>[] };
    const def = d.catalog.find((c) => c.field_id === "factor:scope1:r1")!;
    def.parts = [
      { key: "database", label: "Database", kind: "text" },
      {
        key: "source_id", label: "Emission factor source used", kind: "enum", optional: true,
        allowed: ["epa_ghg_hub_2025", "egrid_2023"],
        allowed_labels: { epa_ghg_hub_2025: "2025 GHG Emission Factors Hub", egrid_2023: "eGRID2023" },
      },
    ];
    await open(vi.fn(), d);
    rowAction(row("Scope 1 factor row 1"), "Edit", "Scope 1 factor row 1");
    const source = screen.getByLabelText("Scope 1 factor row 1: Emission factor source used");
    expect(optionsOf(source).map((o) => o.label)).toEqual(["Not stated", "2025 GHG Emission Factors Hub", "eGRID2023"]);
    expect(optionsOf(source).map((o) => o.value)).toEqual(["", "epa_ghg_hub_2025", "egrid_2023"]);
  });
});

describe("the source in use, on a row that stores none (28 Dec)", () => {
  async function editor(value: Record<string, unknown>, ...inUse: (string | null)[]) {
    const d = fixture() as { catalog: Record<string, unknown>[]; fields: Record<string, unknown>[] };
    d.catalog.find((c) => c.field_id === "factor:scope1:r1")!.parts = [
      { key: "database", label: "Database", kind: "text" },
      { key: "source_id", label: "Emission factor source used", kind: "enum", optional: true, allowed: ["epa_ghg_hub_2025", "egrid_2023"], allowed_labels: { epa_ghg_hub_2025: "2025 GHG Emission Factors Hub", egrid_2023: "eGRID2023" } },
    ];
    const record = d.fields.find((f) => f.field_id === "factor:scope1:r1")!;
    record.decision = { status: "edited", value, by: { name: "M", login: "m" }, at: "2026-12-28T10:00:00Z" };
    const names: Record<string, string> = { epa_ghg_hub_2025: "2025 GHG Emission Factors Hub", egrid_2023: "eGRID2023", epa_ghg_hub_2024: "EPA GHG Emission Factors Hub 2024" };
    record.database_sources = inUse.filter((id): id is string => !!id).map((id) => ({ id, name: names[id] }));
    await open(vi.fn(), d);
    rowAction(row("Scope 1 factor row 1"), "Edit", "Scope 1 factor row 1");
    return screen.getByLabelText("Scope 1 factor row 1: Emission factor source used");
  }
  const saved = async () => {
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls().some(([path]) => path.endsWith("r1/edit"))).toBe(true));
    return (calls().find(([path]) => path.endsWith("r1/edit"))![1] as { body: { value: Record<string, unknown> } }).body.value;
  };

  it("shows it as selected and saving stores no source the reviewer did not pick", async () => {
    const source = await editor({ database: "EPA GHG Emission Factors Hub 2025" }, "epa_ghg_hub_2025");
    expect(valueOf(source)).toBe("epa_ghg_hub_2025");
    expect((await saved()).source_id ?? null).toBeNull();
  });

  it("drops it once the database words are retyped", async () => {
    const source = await editor({ database: "EPA eGRID" }, "egrid_2023");
    expect(valueOf(source)).toBe("egrid_2023");
    fireEvent.change(screen.getByLabelText("Scope 1 factor row 1: Database"), { target: { value: "Company factors" } });
    expect(valueOf(source)).toBe("");
  });

  it("leaves words that name no listed source as Not stated", async () => {
    expect(valueOf(await editor({ database: "Company factors" }, null))).toBe("");
  });

  it("names a retired source the words are read as, and does not offer it", async () => {
    const source = await editor({ database: "EPA GHG Emission Factors Hub 2024" }, "epa_ghg_hub_2024");
    expect(source.textContent).toBe("EPA GHG Emission Factors Hub 2024");
    expect((await saved()).source_id ?? null).toBeNull();
  });

  it("names both sources when the words are read as two", async () => {
    const source = await editor({ database: "Hub 2025 and eGRID2023" }, "epa_ghg_hub_2025", "egrid_2023");
    expect(source.textContent).toBe("2025 GHG Emission Factors Hub, eGRID2023");
    expect((await saved()).source_id ?? null).toBeNull();
  });
});

describe("a factor row holding a retired source", () => {
  const part = {
    key: "source_id", label: "Emission factor source used", kind: "enum", optional: true,
    allowed: ["epa_ghg_hub_2025"],
    allowed_labels: { epa_ghg_hub_2025: "2025 GHG Emission Factors Hub", epa_ghg_hub_2024: "EPA GHG Emission Factors Hub 2024" },
  };
  const openRow = async (held: string | null) => {
    const d = fixture() as { catalog: Record<string, unknown>[]; fields: Record<string, unknown>[] };
    d.catalog.find((c) => c.field_id === "factor:scope1:r1")!.parts = [{ key: "database", label: "Database", kind: "text" }, part];
    if (held) {
      const record = d.fields.find((f) => f.field_id === "factor:scope1:r1");
      const decision = { status: "accepted", value: { database: "Hub", source_id: held }, by: { name: "A" }, at: "2026-11-01T10:00:00Z" };
      if (record) record.decision = decision;
      else d.fields.push({ field_id: "factor:scope1:r1", user_added: true, display_state: "accepted", shown: true, suggestion: null, decision, history: [] });
    }
    await open(vi.fn(), d);
    rowAction(row("Scope 1 factor row 1"), "Edit", "Scope 1 factor row 1");
    return screen.getByLabelText("Scope 1 factor row 1: Emission factor source used");
  };

  it("shows that source's name as the current choice", async () => {
    const source = await openRow("epa_ghg_hub_2024");
    expect(source.textContent).toBe("EPA GHG Emission Factors Hub 2024");
    expect(optionsOf(source).map((o) => o.value)).toEqual(["", "epa_ghg_hub_2025", "epa_ghg_hub_2024"]);
  });

  it("does not offer it on a row that does not hold it", async () => {
    const source = await openRow(null);
    expect(optionsOf(source).map((o) => o.value)).toEqual(["", "epa_ghg_hub_2025"]);
  });
});

describe("a reporting period with an implied start", () => {
  const impliedFixture = (value: unknown, quote = "for the year ended December 31, 2024") => {
    const d = fixture() as { fields: Record<string, unknown>[] };
    const record = d.fields.find((f) => f.field_id === "reporting_period")!;
    record.decision = null;
    record.history = [];
    record.suggestion = {
      value,
      quote,
      document_id: "d1",
      file_name: "Assertion.pdf",
      source_reference: { page_number: 1 },
      origin: "ai",
      model: "m",
      request_id: "r",
      suggested_at: "2026-11-01T10:00:00Z",
    };
    return d;
  };

  it("says the start is implied and shows the derived calendar or fiscal choice", async () => {
    await open(vi.fn(), impliedFixture({ start: "2024-01-01", end: "2024-12-31", start_implied: true, basis: "Calendar year" }));
    const period = row("Reporting period");
    expect(within(period).getByText("2024-01-01 implied to 2024-12-31, calendar year")).toBeTruthy();
    cleanup();
    await open(vi.fn(), impliedFixture({ start: "2024-07-01", end: "2025-06-30", start_implied: true, basis: "Fiscal year" }, "fiscal year ended June 30, 2025"));
    expect(within(row("Reporting period")).getByText("2024-07-01 implied to 2025-06-30, fiscal year")).toBeTruthy();
  });

  it("shows a stated start without the word implied, and a period with no derived choice as the two dates", async () => {
    await open(vi.fn(), impliedFixture({ start: "2025-01-01", end: "2025-06-30", basis: "Not stated" }));
    expect(within(row("Reporting period")).getByText("2025-01-01 to 2025-06-30, not stated")).toBeTruthy();
    cleanup();
    await open(vi.fn(), impliedFixture({ start: "2025-01-01", end: "2025-12-31" }));
    expect(within(row("Reporting period")).getByText("2025-01-01 to 2025-12-31")).toBeTruthy();
  });

  it("flags both dates when the year came from the document's title", async () => {
    const d = impliedFixture({ start: "2023-01-01", end: "2023-12-31", start_implied: true, end_implied: true, implied_from: "calendar year, year from title", basis: "Calendar year" }, "calendar reporting year basis") as { fields: { field_id: string; suggestion: Record<string, unknown> }[] };
    const sug = d.fields.find((f) => f.field_id === "reporting_period")!.suggestion;
    sug.evidence = [
      { label: "Calendar year", quote: "calendar reporting year basis", document_id: "d1", file_name: "Statement.pdf", source_reference: { page_number: 1 } },
      { label: "Year from the title", quote: "2023 Statement of GHG Emissions", document_id: "d1", file_name: "Statement.pdf", source_reference: { page_number: 1 } },
    ];
    await open(vi.fn(), d);
    const period = row("Reporting period");
    expect(
      within(period).getByText("2023-01-01 implied (calendar year, year from title) to 2023-12-31 implied (calendar year, year from title), calendar year")
    ).toBeTruthy();
  });

  it("edits as two dates only, so a typed start is never sent as implied", async () => {
    await open(vi.fn(), impliedFixture({ start: "2024-01-01", end: "2024-12-31", start_implied: true, basis: "Calendar year" }));
    const period = row("Reporting period");
    rowAction(period, "Edit", "Reporting period");
    fireEvent.change(within(period).getByLabelText("Start date: Reporting period"), { target: { value: "2024-02-01" } });
    fireEvent.click(within(period).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls()).toContainEqual([`${BASE}/reporting_period/edit`, expect.objectContaining({ body: { value: { start: "2024-02-01", end: "2024-12-31" } } })])
    );
  });
});

describe("entities and the boundary sentence", () => {
  const SENTENCE = "The boundary covers company-owned or leased buildings (offices, data centres, ATMs), vehicles and aircraft.";
  const evidenceFor = (value: unknown, quote: string) => ({
    value,
    quote,
    document_id: "d1",
    file_name: "Assertion.pdf",
    source_reference: { page_number: 2 },
    origin: "ai",
    model: "m",
    request_id: "r",
    suggested_at: "2026-11-01T10:00:00Z",
  });
  const entityParts = [
    { key: "name", label: "Entity name", kind: "text" },
    { key: "facilities", label: "Facilities", kind: "list" },
    { key: "equity_share_pct", label: "Equity share (%, if stated)", kind: "percent" },
    { key: "financial_control", label: "Financial control (%, if stated)", kind: "percent" },
    { key: "included", label: "Included", kind: "enum", allowed: ["Yes", "No"], optional: true },
    { key: "control_quoted", label: "Operational control (as quoted)", kind: "enum", allowed: ["Yes", "No"], optional: true, show_if_present: true },
  ];
  const withBoundary = (sentence: string | null, entity: unknown = null) => {
    const d = fixture() as { catalog: Record<string, unknown>[]; fields: Record<string, unknown>[] };
    d.catalog.push({ group_label: "x", user_added: false, field_id: "boundary:entities", group: "boundary", label: "Entities and facilities in the boundary", kind: "text", required: true, value_note: "Boundary sentence only" });
    d.fields.push({
      field_id: "boundary:entities",
      user_added: false,
      display_state: sentence ? "has_value" : "not_detected",
      shown: true,
      suggestion: sentence ? evidenceFor(sentence, sentence) : null,
      decision: null,
      history: [],
    });
    const def = d.catalog.find((c) => c.field_id === "entity:abc123")!;
    def.parts = entityParts;
    if (entity) d.fields.find((f) => f.field_id === "entity:abc123")!.suggestion = evidenceFor(entity, "Café Québec Holdings Inc. is inside the boundary");
    return d;
  };



  it("does not call it 'the only' thing the report gives once an entity is named", async () => {
    const entity = { name: "Café Québec Holdings Inc.", facilities: [], equity_share_pct: null, financial_control: null, included: "Yes" };
    await open(vi.fn(), withBoundary(SENTENCE, entity));
    expect(within(row("Entities and facilities in the boundary")).queryByText("Boundary sentence only")).toBeNull();
  });


  it("says in words why an exclusion sentence was not kept as an entity or the boundary sentence", () => {
    expect(dropReasonWords("not_an_inclusion")).toMatch(/left out/);
    expect(dropReasonWords("not_a_boundary_sentence")).toMatch(/boundary covers/);
  });

});


describe("Add to request on a box", () => {
  const engagement = { reportingPeriod: { start: "2025-01-01", end: "2025-12-31" }, signedInLogin: "ada@acme.test", signedInName: "Ada Admin", engagementTeam: [] } as unknown as EngagementConfig;
  const ask = (over: Partial<Ask> & { fieldKey?: string; origin?: Ask["source"]["origin"] } = {}): Ask => ({
    id: "ASK-METH-box:boundary",
    type: "clarify",
    whatIsNeeded: "x",
    source: { origin: over.origin ?? "methodology_row", fieldKey: over.fieldKey ?? "box:boundary", itemLabel: "Organizational boundary", facilityName: null, period: "FY 2025" },
    raisedByName: "Ada Admin",
    raisedByLogin: "ada@acme.test",
    raisedAt: "2026-11-20T15:04:05.000Z",
    state: over.state ?? "not_yet_sent",
    requestNumber: null,
    lineNumber: null,
    history: [],
  });
  const mount = async (asks: Ask[], onSaveAsk = vi.fn(() => Promise.resolve({})), data: unknown = fixture()) => {
    mock.data = data;
    const onOpenRequests = vi.fn();
    render(<BackendMethodologyReview engagementId="e1" onOpenDocument={vi.fn()} followUp={{ engagement, asks, onSaveAsk, onOpenRequests, serverRecordsActor: true }} />);
    await screen.findByText("Consolidation approach");
    return { onSaveAsk, onOpenRequests };
  };
  const head = (label: string) => screen.getByRole("button", { name: `Add to request: ${label}` }).closest(".s1-mb-boxactions") as HTMLElement;

  it("opens the Add to requests window for the box and raises a methodology request on its request key", async () => {
    const { onSaveAsk } = await mount([]);
    fireEvent.click(screen.getByRole("button", { name: "Add to request: Organizational boundary" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog.getAttribute("aria-label")).toBe("Add to requests");
    expect(within(dialog).getByText("Organizational boundary")).toBeTruthy(); // the About box
    expect(within(dialog).getByRole<HTMLTextAreaElement>("textbox", { name: "What is needed" }).value).toBe("Organizational boundary: ");
    fireEvent.click(within(dialog).getByRole("button", { name: /^Add to requests$/ }));
    await waitFor(() => expect(onSaveAsk).toHaveBeenCalledTimes(1));
    const draft = (onSaveAsk.mock.calls[0] as unknown as [AskDraft])[0];
    expect(draft).toMatchObject({ origin: "methodology_row", fieldKey: "box:boundary", itemLabel: "Organizational boundary", type: "clarify", period: "FY 2025" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });



  it("shows a 'Requested · <date>' chip instead of the button once the box has an open request, and links to the requests", async () => {
    const { onSaveAsk, onOpenRequests } = await mount([ask()]);
    expect(screen.queryByRole("button", { name: "Add to request: Organizational boundary" })).toBeNull(); // so it cannot be raised twice
    const chip = screen.getAllByText("Requested · Nov 20, 2026")[0];
    expect(chip).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "View in requests: Organizational boundary" }));
    expect(onOpenRequests).toHaveBeenCalledTimes(1);
    expect(onSaveAsk).not.toHaveBeenCalled();
    cleanup();
    await mount([ask({ state: "requested" })]);
    expect(screen.getAllByText(/^Requested · /).length).toBeGreaterThan(0);
  });

  it("offers the action again when the earlier request is closed, and ignores other boxes' and other pages' requests", async () => {
    await mount([ask({ state: "resolved" })]);
    expect(screen.getByRole("button", { name: "Add to request: Organizational boundary" })).toBeTruthy();
    cleanup();
    await mount([ask({ state: "withdrawn" }), ask({ fieldKey: "box:gwp" }), ask({ origin: "data_point" })]);
    expect(screen.getByRole("button", { name: "Add to request: Organizational boundary" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add to request: GWP factors source" })).toBeNull(); // that box's own request
    expect(head("Scope 1 emission factors source")).toBeTruthy();
  });

  it("keeps the window open with the server's sentence when the request fails, and sends one request per click", async () => {
    const onSaveAsk = vi.fn(() => Promise.reject(new Error("The request could not be saved. Try again.")));
    await mount([], onSaveAsk);
    fireEvent.click(screen.getByRole("button", { name: "Add to request: Organizational boundary" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: /^Add to requests$/ }));
    await waitFor(() => expect(within(screen.getByRole("dialog")).getByText(/could not be saved/)).toBeTruthy());
    expect(onSaveAsk).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/Requested ·/)).toBeNull();
  });

  it("reads a hostile or non-ASCII box label and value as plain text", async () => {
    const d = fixture() as { boxes?: { box: string; label: string }[]; groups: { group: string; label: string }[]; catalog: Record<string, unknown>[]; fields: Record<string, unknown>[] };
    const hostile = `Zürich 排放 <img src=x onerror=alert(1)> "quoted" & more`;
    d.groups.find((g) => g.group === "boundary")!.label = hostile;
    const r = d.fields.find((f) => f.field_id === "exclusion:boundary")!;
    r.decision = { status: "edited", value: "Käserei <b>bold</b> 燃料", by, at: "2026-11-02T10:00:00Z" };
    const { onSaveAsk } = await mount([], vi.fn(() => Promise.resolve({})), d);
    expect(screen.getByText("Käserei <b>bold</b> 燃料")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: `Add to request: ${hostile}` }));
    expect(document.querySelector("img")).toBeNull(); // nothing was parsed as markup
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /^Add to requests$/ }));
    await waitFor(() => expect(onSaveAsk).toHaveBeenCalled());
    const draft = (onSaveAsk.mock.calls[0] as unknown as [AskDraft])[0];
    expect(draft.itemLabel).toBe(hostile);
  });

  it("shows no action where the page cannot raise requests", async () => {
    await open();
    expect(screen.queryByRole("button", { name: /^Add to request/ })).toBeNull();
  });
});


describe("the boxes", () => {
  it("sets each group in a box of its own and folds a box from its title", async () => {
    await open();
    expect(screen.getByRole("heading", { name: "Inventory Boundary" }).closest(".s1-mr-card")).toBeNull(); // plain heading, no card
    expect(screen.getByRole("heading", { name: "Methods" }).closest(".s1-mr-card")).toBeNull();
    const toggle = screen.getByRole("button", { name: "Organizational boundary" });
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText("Reporting period")).toBeNull();
  });
});

describe("the summary of the read and the tables", () => {
  const sug = (value: unknown) => ({ value, quote: "A quote that is long enough.", document_id: "d1", file_name: "GHG report.pdf", source_reference: { page_number: 4 }, origin: "ai", model: "claude-x", request_id: "r", suggested_at: "2026-11-01T10:00:00Z" });
  const def = { group_label: "x", user_added: false };
  const rec = (id: string, extra: Record<string, unknown>) => ({ field_id: id, user_added: false, suggestion: null, decision: null, history: [], ...extra });
  function summaryFixture() {
    return {
      ai: { enabled: true, reason_code: null, reason: null },
      groups: [
        { group: "boundary", label: "Organizational boundary" },
        { group: "gases", label: "Gases covered" },
        { group: "scope1", label: "Scope 1 emission categories" },
        { group: "gwp", label: "GWP factors source" },
      ],
      row_groups: [],
      catalog: [
        { ...def, field_id: "consolidation_approach", group: "boundary", label: "Consolidation approach", kind: "enum", allowed: ["Operational Control"] },
        { ...def, field_id: "reporting_period", group: "boundary", label: "Reporting period", kind: "date_range" },
        { ...def, field_id: "gas:co2", group: "gases", label: "Gas: CO2", kind: "enum", allowed: ["Included"] },
        { ...def, field_id: "gas:n2o", group: "gases", label: "Gas: N2O", kind: "enum", allowed: ["Included"] },
        { ...def, field_id: "category:scope1:stationary", group: "scope1", label: "Scope 1 Stationary Combustion", kind: "enum", allowed: ["Yes", "No"] },
        { ...def, field_id: "category:scope1:mobile", group: "scope1", label: "Scope 1 Mobile Combustion", kind: "enum", allowed: ["Yes", "No"] },
        { ...def, field_id: "gwp", group: "gwp", label: "GWP factors source", kind: "gwp", allowed: { set: ["AR5"], horizon: ["100-year"] } },
      ],
      fields: [
        rec("consolidation_approach", { suggestion: sug("Operational Control") }),
        rec("reporting_period", { display_state: "not_detected" }),
        rec("gas:co2", { suggestion: sug("Included") }),
        rec("gas:n2o", { display_state: "not_detected" }),
        rec("category:scope1:stationary", { suggestion: sug("Yes") }),
        rec("category:scope1:mobile", { display_state: "not_detected" }),
        rec("gwp", { suggestion: sug({ set: "AR5", horizon: null }) }),
      ],
    };
  }
  beforeEach(() => window.localStorage.clear());





  it("draws each section as a table: left-aligned header row, one body per field, gases by chemical name", async () => {
    await open(vi.fn(), summaryFixture());
    const gases = screen.getByRole("heading", { name: "Gases covered" }).closest("section") as HTMLElement;
    const table = within(gases).getByRole("table");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Gas", "Value", "Actions"]);
    expect(within(table).getByRole("rowheader", { name: "CO₂" })).toBeTruthy();
    expect(within(table).getByRole("rowheader", { name: "N₂O" })).toBeTruthy();
    const scope1 = screen.getByRole("heading", { name: "Scope 1 emission categories" }).closest("section") as HTMLElement;
    expect(within(within(scope1).getByRole("table")).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Category", "Included", "Actions"]);
  });
});

describe("the matrix, entity and factor tables and the Add buttons in their headers", () => {
  const sug = (value: unknown) => ({ value, quote: "A quote that is long enough.", document_id: "d1", file_name: "GHG report.pdf", source_reference: { page_number: 4 }, origin: "ai", model: "m", request_id: "r", suggested_at: "2026-11-01T10:00:00Z" });
  const d0 = { group_label: "x", user_added: false };
  const rec = (id: string, extra: Record<string, unknown> = {}) => ({ field_id: id, user_added: false, suggestion: null, decision: null, history: [], ...extra });
  const full = () => ({
    ai: { enabled: true, reason_code: null, reason: null },
    groups: [
      { group: "boundary", label: "Organizational boundary" },
      { group: "scope2", label: "Scope 2 emission categories" },
      { group: "exclusions", label: "Exclusions" },
      { group: "factors", label: "Emission factors source" },
      { group: "gwp", label: "GWP factors source" },
    ],
    row_groups: ["entities", "factor:scope1", "factor:scope2", "gwp"],
    boxes: ["boundary", "scope2_location", "scope2_market", "exclusions", "factors_scope1", "factors_scope2", "gwp"].map((id) => ({
      box: id,
      label: { boundary: "Organizational boundary", scope2_location: "Scope 2 location-based", scope2_market: "Scope 2 market-based", exclusions: "Exclusions", factors_scope1: "Scope 1 emission factors source", factors_scope2: "Scope 2 emission factors source", gwp: "GWP factors source" }[id],
      field_ids: id === "boundary" ? ["reporting_period", "consolidation_approach", "exclusion:boundary", "boundary:acquisitions"] : [],
      row_groups: [],
      shown: true,
      notes_key: id,
      request_key: `box:${id}`,
    })),
    catalog: [
      { ...d0, field_id: "reporting_period", group: "boundary", label: "Reporting period", kind: "date_range" },
      { ...d0, field_id: "consolidation_approach", group: "boundary", label: "Consolidation approach", kind: "enum", allowed: ["Operational Control"] },
      { ...d0, field_id: "boundary:acquisitions", group: "boundary", label: "Acquisitions and divestitures", kind: "text" },
      { ...d0, field_id: "exclusion:boundary", group: "exclusions", box: "boundary", label: "Regions or specific facilities excluded from organizational boundary", kind: "text" },
      { ...d0, field_id: "exclusion:inventory", group: "exclusions", label: "Excluded from this inventory", kind: "text" },
      ...["electricity", "heating", "steam", "cooling"].flatMap((k) => [
        { ...d0, field_id: `category:location:${k}`, group: "scope2", box: "scope2_location", label: `Location-based Purchased ${k[0].toUpperCase()}${k.slice(1)}`, kind: "enum", allowed: ["Yes", "No"] },
        { ...d0, field_id: `category:market:${k}`, group: "scope2", box: "scope2_market", label: `Market-based Purchased ${k[0].toUpperCase()}${k.slice(1)}`, kind: "enum", allowed: ["Yes", "No"] },
      ]),
      { ...d0, field_id: "scope2:instruments", group: "scope2", box: "scope2_market", label: "Scope 2 instrument types (market-based)", kind: "multiselect", allowed: ["PPA or VPPA"] },
      { ...d0, field_id: "entity:e1", group: "boundary", label: "Entity", kind: "entity", user_added: true },
      { ...d0, field_id: "entity:e2", group: "boundary", label: "Entity", kind: "entity", user_added: true },
      { ...d0, field_id: "factor:scope1:f1", group: "factors", box: "factors_scope1", label: "Scope 1 emission factor source", kind: "factor", user_added: true },
      { ...d0, field_id: "gwp", group: "gwp", label: "GWP factors source", kind: "gwp", allowed: { set: ["AR5"], horizon: ["100-year"] }, allowed_labels: { set: { AR5: "IPCC Fifth Assessment Report (AR5)" } } },
    ],
    fields: [
      rec("reporting_period"),
      rec("consolidation_approach"),
      rec("boundary:acquisitions"),
      rec("exclusion:boundary"),
      rec("exclusion:inventory"),
      ...["electricity", "heating", "steam", "cooling"].flatMap((k) => [
        rec(`category:location:${k}`, k === "electricity" ? { suggestion: sug("Yes") } : {}),
        rec(`category:market:${k}`),
      ]),
      rec("scope2:instruments"),
      rec("entity:e1", { suggestion: sug({ name: "Cascade Provisions Co.", facilities: ["Kent", "Tualatin"], equity_share_pct: 100, included: "Yes" }) }),
      rec("entity:e2"),
      rec("factor:scope1:f1", { suggestion: sug({ database: "EPA GHG Emission Factors Hub" }) }),
      rec("gwp", { suggestion: sug({ set: "AR5", horizon: null }) }),
    ],
  });

  it("puts the boundary exclusion with the boundary, before the other exclusions", async () => {
    await open(vi.fn(), full());
    const boundary = screen.getByRole("heading", { name: "Organizational boundary" }).closest("section") as HTMLElement;
    expect(within(boundary).getByText("Regions or specific facilities excluded from organizational boundary")).toBeTruthy();
    const text = boundary.textContent ?? "";
    expect(within(boundary).queryByText("Entities")).toBeNull();
    expect(text.indexOf("Regions or specific facilities excluded from organizational boundary")).toBeLessThan(text.indexOf("Acquisitions and divestitures"));
    const exclusions = screen.getByRole("heading", { name: "Exclusions" }).closest("section") as HTMLElement;
    expect(within(exclusions).queryByText("Regions or specific facilities excluded from organizational boundary")).toBeNull();
    expect(within(exclusions).getByText("Excluded from this inventory")).toBeTruthy();
  });



  it("draws emission factor sources as Database | Issue, Scope 1 and Scope 2 apart, each with its Add button; no Identified by or Flag", async () => {
    await open(vi.fn(), full());
    const factors = screen.getByRole("heading", { name: "Scope 1 emission factors source" }).closest("section") as HTMLElement;
    expect(screen.getByRole("heading", { name: "Scope 2 emission factors source" })).toBeTruthy();
    const heads = within(factors).getAllByRole("columnheader").map((h) => h.textContent);
    expect(heads).toEqual(["Database", "Issue"]);
    expect(heads).not.toContain("Identified by");
    expect(heads).not.toContain("Flag");
    expect(heads).not.toContain("Edition");
    expect(within(factors).getByText("EPA GHG Emission Factors Hub")).toBeTruthy();
    expect(within(factors).getAllByRole("button", { name: /^Add (Scope [12] factor row)$/ })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Add Scope 2 factor row" })).toHaveLength(1);
  });

  it("shows the GWP set and a missing horizon as Not stated, assuming none", async () => {
    await open(vi.fn(), full());
    const gwp = screen.getByRole("heading", { name: "GWP factors source" }).closest("section") as HTMLElement;
    expect(within(gwp).getAllByRole("columnheader").map((h) => h.textContent).slice(0, 4)).toEqual(["Assessment report", "Time horizon", "Issue", "Actions"]);
    expect(within(gwp).getByText("IPCC Fifth Assessment Report (AR5)")).toBeTruthy();
    expect(within(gwp).getByText("Not stated")).toBeTruthy();
    expect(gwp.textContent).not.toContain("assumed");
  });
});

describe("the Status column is gone", () => {
  it("has no Status column or chip: an edited line carries the word Edited as plain text, not a chip (PRO-36)", async () => {
    await open();
    const boundary = screen.getByRole("heading", { name: "Organizational boundary" }).closest("section") as HTMLElement;
    expect(within(boundary).getAllByRole("columnheader").map((h) => h.textContent)).not.toContain("Status");
    expect(within(row("Reporting period")).queryByRole("img", { name: "Edited" })).toBeNull();
    const edited = within(row("Reporting period")).getByText("Edited");
    expect(edited.closest("[class*=chip]")).toBeNull();
    expect(edited.getAttribute("title")).toMatch(/^Edited/); // who and when are on hover only
  });

  it("gives the long-text expand control an accessible name", async () => {
    await open();
    for (const b of document.querySelectorAll(".s1-mb-expand")) expect(b.getAttribute("aria-label")).toMatch(/Show (more|less)/);
  });
});

describe("inline selects: the answer is chosen in the row, no free text", () => {
  const sug = (value: unknown) => ({ value, quote: "A quote that is long enough.", document_id: "d1", file_name: "GHG report.pdf", source_reference: { page_number: 4 }, origin: "ai", model: "m", request_id: "r", suggested_at: "2026-11-01T10:00:00Z" });
  const d0 = { group_label: "x", user_added: false };
  const rec = (id: string, extra: Record<string, unknown> = {}) => ({ field_id: id, user_added: false, suggestion: null, decision: null, history: [], ...extra });
  const data = () => ({
    ai: { enabled: true, reason_code: null, reason: null },
    groups: [
      { group: "boundary", label: "Organizational boundary" },
      { group: "gases", label: "Gases covered" },
      { group: "scope1", label: "Scope 1 emission categories" },
    ],
    row_groups: ["entities"],
    catalog: [
      { ...d0, field_id: "consolidation_approach", group: "boundary", label: "Consolidation approach", kind: "enum", allowed: ["Equity Share", "Financial Control", "Operational Control"] },
      { ...d0, field_id: "entity:e1", group: "boundary", label: "Entity", kind: "entity", user_added: true },
      { ...d0, field_id: "gas:co2", group: "gases", label: "Gas: CO2", kind: "enum", allowed: ["Included", "Declared absent", "Not mentioned"] },
      { ...d0, field_id: "gas:n2o", group: "gases", label: "Gas: N2O", kind: "enum", allowed: ["Included", "Declared absent", "Not mentioned"] },
      { ...d0, field_id: "category:scope1:mobile", group: "scope1", label: "Scope 1 Mobile Combustion", kind: "enum", allowed: ["Yes", "No", "Not detected"] },
    ],
    fields: [
      rec("consolidation_approach", { suggestion: sug("Operational Control") }),
      rec("entity:e1", { suggestion: sug({ name: "Cascade Provisions Co.", facilities: ["Kent"], equity_share_pct: 100, financial_control: null, included: "Yes" }) }),
      rec("gas:co2", { suggestion: sug("Included") }),
      rec("gas:n2o", { display_state: "not_detected" }),
      rec("category:scope1:mobile", { display_state: "not_detected" }),
    ],
  });
  const select = (label: string) => screen.getByRole("button", { name: `Choose: ${label}` });



  it("reads a gas nobody mentions as Not mentioned, and chooses Included / Declared absent / Not mentioned", async () => {
    await open(vi.fn(), data());
    const n2o = select("Gas: N2O");
    expect(shownIn(n2o)).toBe("Not mentioned");
    expect(optionsOf(n2o).map((o) => o.label)).toEqual(["Not mentioned", "Included", "Declared absent"]);
    choose(n2o, "Declared absent");
    await waitFor(() => expect(calls()).toContainEqual([`${BASE}/gas%3An2o/edit`, expect.objectContaining({ body: { value: "Declared absent" } })]));
    expect(valueOf(select("Gas: CO2"))).toBe("Included"); // the suggestion, awaiting Accept
  });


});

describe("an edit waits for Accept", () => {
  type Dec = Record<string, unknown> | null;
  const withDecision = (fieldId: string, decision: Dec) => {
    const d = fixture() as { fields: { field_id: string; decision: Dec }[] };
    d.fields.find((f) => f.field_id === fieldId)!.decision = decision;
    return d;
  };
  const edited = { status: "edited", edited: true, value: "Equity Share", by, at: "2026-11-02T10:00:00Z" };
  const reaccepted = { ...edited, status: "accepted" };




  it("an accepted value that was never edited has no marker", async () => {
    await open(vi.fn(), withDecision("consolidation_approach", { status: "accepted", value: "Equity Share", by, at: "2026-11-02T10:00:00Z" }));
    expect(within(row("Consolidation approach")).queryByRole("img", { name: "Edited" })).toBeNull();
  });



  const record = (decision: Dec): MethodologyRecord =>
    ({ fieldId: "consolidation_approach", userAdded: false, suggestion: { value: "Operational Control", quote: "q", document_id: "d1", file_name: "f.pdf", source_reference: null, origin: "ai" }, decision, history: [] }) as unknown as MethodologyRecord;

  it("the summary and Add to requests hold nothing for an edit that is waiting, not the suggestion", () => {
    expect(currentValue(record(edited))).toBeUndefined();
    expect(currentValue(record(reaccepted))).toBe("Equity Share");
    const def = { fieldId: "consolidation_approach", label: "Consolidation approach" } as Parameters<typeof followUpTarget>[0];
    const eng = { reportingPeriod: { start: "2025-01-01" } } as unknown as EngagementConfig;
    expect(followUpTarget(def, record(edited), eng).prefill).toBe("Consolidation approach: please tell us what applies.");
    expect(followUpTarget(def, record(reaccepted), eng).prefill).toContain('"Equity Share"');
  });

  it("waitingForReview counts an edit with no suggestion, and not an accepted edit", () => {
    const data = { fields: [record(null), { ...record(edited), suggestion: null }, record(reaccepted)] } as unknown as MethodologyReviewData;
    expect(waitingForReview(data)).toBe(2);
  });
});
