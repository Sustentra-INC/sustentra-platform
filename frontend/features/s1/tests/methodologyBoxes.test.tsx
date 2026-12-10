/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mock = vi.hoisted(() => ({ data: null as unknown, answers: {} as Record<string, unknown>, fail: {} as Record<string, unknown> }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string, options?: { method?: string }) => {
    const key = `${options?.method ?? "GET"} ${path}`;
    if (key in mock.fail) return Promise.reject(mock.fail[key]);
    if (key in mock.answers) return Promise.resolve(mock.answers[key]);
    return Promise.resolve(options?.method ? {} : mock.data);
  }),
}));

import { api, ApiError } from "../../../lib/api";
import { ACTIVITY_TABS } from "../api/activity";
import { BackendMethodologyReview } from "../components/BackendMethodologyReview";
import { NotesContext, type NotesApi } from "../components/Notes";
import type { EngagementConfig } from "../types";
import type { AskDraft } from "../requests/requestsStore";

const BASE = "/engagements/e1/methodology-review";
const by = { name: "M. Osei", login: "mosei" };
const def = { group_label: "x", user_added: false, required: true };

const SCOPES = ["Scope 1", "Scope 2 location-based", "Scope 2 market-based"];
const box = (id: string, label: string, field_ids: string[], extra: Record<string, unknown> = {}) => ({
  box: id,
  label,
  field_ids,
  row_groups: [],
  shown: true,
  notes_key: id,
  request_key: `box:${id}`,
  ...extra,
});

function fixture(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    ai: { enabled: true, reason_code: null, reason: null },
    groups: [
      { group: "boundary", label: "Organizational boundary" },
      { group: "gases", label: "Gases covered" },
      { group: "scope1", label: "Scope 1 emission categories" },
      { group: "scope2", label: "Scope 2 emission categories" },
      { group: "calculation", label: "Calculation methodology" },
      { group: "base_year", label: "Base year and recalculation" },
    ],
    row_groups: [],
    boxes: [
      box("boundary", "Organizational boundary", ["reporting_period", "consolidation_approach", "scopes:covered"]),
      box("gases", "Gases covered", ["gas:co2", "gas:ch4"]),
      box("scope1", "Scope 1 emission categories", ["category:scope1:stationary"], { shown: false }),
      box("scope2_location", "Scope 2 location-based", ["category:location:electricity"], { notes_key: "scope2_location", request_key: "box:scope2_location" }),
      box("calculation", "Calculation methodology", ["calculation:source_records"]),
      box("base_year", "Base year and recalculation", ["base_year:year", "base_year:policy"]),
    ],
    unplaced_notes: [],
    catalog: [
      { ...def, field_id: "reporting_period", group: "boundary", box: "boundary", label: "Reporting period", kind: "date_range" },
      { ...def, field_id: "consolidation_approach", group: "boundary", box: "boundary", label: "Consolidation approach", kind: "enum", allowed: ["Equity Share", "Financial Control", "Operational Control"] },
      { ...def, field_id: "scopes:covered", group: "boundary", box: "boundary", label: "Scopes covered", kind: "multiselect", allowed: SCOPES },
      { ...def, field_id: "gas:co2", group: "gases", box: "gases", label: "Gas: CO2", kind: "enum", allowed: ["Included", "Declared absent", "Not mentioned"] },
      { ...def, field_id: "gas:ch4", group: "gases", box: "gases", label: "Gas: CH4", kind: "enum", allowed: ["Included", "Declared absent", "Not mentioned"] },
      { ...def, field_id: "category:scope1:stationary", group: "scope1", box: "scope1", label: "Scope 1 Stationary Combustion", kind: "enum", allowed: ["Yes", "No", "Not detected"] },
      { ...def, field_id: "category:location:electricity", group: "scope2", box: "scope2_location", label: "Location-based Purchased Electricity", kind: "enum", allowed: ["Yes", "No", "Not detected"] },
      {
        ...def,
        field_id: "calculation:source_records",
        group: "calculation",
        box: "calculation",
        label: "Source records",
        kind: "multiselect",
        free: true,
        required: false,
        allowed: ["Utility invoices", "Meter readings", "Other"],
      },
      { ...def, field_id: "base_year:year", group: "base_year", box: "base_year", label: "Base year", kind: "year" },
      { ...def, field_id: "base_year:policy", group: "base_year", box: "base_year", label: "Recalculation policy", kind: "text" },
    ],
    fields: [
      {
        field_id: "reporting_period",
        suggestion: null,
        decision: { status: "accepted", value: { start: "2025-01-01", end: "2025-12-31" }, by, at: "2026-11-02T10:00:00Z" },
        history: [],
      },
      {
        field_id: "consolidation_approach",
        suggestion: { value: "Operational Control", quote: "We use the operational control approach.", document_id: "d1", file_name: "GHG report.pdf", source_reference: { page_number: 4 }, origin: "ai", model: "m", request_id: "r", suggested_at: "2026-11-01T10:00:00Z" },
        decision: null,
        history: [],
      },
      {
        field_id: "scopes:covered",
        suggestion: { value: [{ option: "Scope 1", wording: "" }], quote: "Scope 1 is covered.", document_id: "d1", file_name: "GHG report.pdf", source_reference: null, origin: "ai", model: "m", request_id: "r", suggested_at: "2026-11-01T10:00:00Z" },
        decision: null,
        history: [],
      },
      { field_id: "gas:co2", shown: true, suggestion: null, decision: { status: "accepted", value: "Included", by, at: "2026-11-02T10:00:00Z" }, history: [] },
      { field_id: "gas:ch4", shown: true, suggestion: null, decision: null, history: [] },
      { field_id: "category:scope1:stationary", suggestion: null, decision: null, history: [] },
      { field_id: "category:location:electricity", suggestion: null, decision: null, history: [] },
      { field_id: "calculation:source_records", shown: true, suggestion: null, decision: { status: "edited", value: [{ option: "Utility invoices", wording: "" }], by, at: "2026-11-02T10:00:00Z" }, history: [] },
      { field_id: "base_year:year", suggestion: null, decision: { status: "edited", value: 2019, by, at: "2026-11-02T10:00:00Z" }, history: [] },
      { field_id: "base_year:policy", suggestion: null, decision: null, history: [] },
    ],
    ...over,
  };
}

const calls = () => vi.mocked(api).mock.calls.filter(([, o]) => o && (o as { method?: string }).method);
const card = (label: string) => screen.getByRole("region", { name: label }) as HTMLElement;
const rowOf = (scope: HTMLElement, label: string) => within(scope).getAllByText(label).map((e) => e.closest("tbody, li"))[0] as HTMLElement;

const engagement = { reportingPeriod: { start: "2025-01-01", end: "2025-12-31" }, signedInLogin: "ada@acme.test", signedInName: "Ada Admin", engagementTeam: [] } as unknown as EngagementConfig;

async function open(data: unknown = fixture(), props: Partial<Parameters<typeof BackendMethodologyReview>[0]> = {}) {
  mock.data = data;
  const onOpenDocument = vi.fn();
  render(<BackendMethodologyReview engagementId="e1" onOpenDocument={onOpenDocument} {...props} />);
  await screen.findByRole("heading", { name: "Methodology review" });
  await screen.findByRole("region", { name: "Organizational boundary" });
  return { onOpenDocument };
}

beforeEach(() => {
  vi.mocked(api).mockClear();
  mock.answers = {};
  mock.fail = {};
});
afterEach(cleanup);

describe("the page, box by box", () => {
  it("draws the boxes in the server's order and leaves out a box the server hides", async () => {
    await open();
    const titles = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(titles.filter((t) => t !== "Methodology review")).toEqual([
      "Inventory Boundary",
      "Organizational boundary",
      "Gases covered",
      "Scope 2 location-based",
      "Methods",
      "Calculation methodology",
      "Base year and recalculation",
      "Base year and recalculation",
    ]);
    expect(screen.queryByText("Scope 1 emission categories")).toBeNull();
  });

  it("shows all seven gas rows, even when the documents say nothing about gases", async () => {
    const gases = ["co2", "ch4", "n2o", "hfcs", "pfcs", "sf6", "nf3"];
    const data = fixture();
    data.boxes = (data.boxes as { box: string }[]).map((b) => (b.box === "gases" ? box("gases", "Gases covered", gases.map((g) => `gas:${g}`)) : b));
    data.catalog = [
      ...(data.catalog as { field_id: string }[]).filter((d) => !d.field_id.startsWith("gas:")),
      ...gases.map((g) => ({ ...def, field_id: `gas:${g}`, group: "gases", box: "gases", label: `Gas: ${g.toUpperCase()}`, kind: "enum", allowed: ["Included", "Declared absent", "Not mentioned"] })),
    ];
    data.fields = [
      ...(data.fields as { field_id: string }[]).filter((f) => !f.field_id.startsWith("gas:")),
      ...gases.map((g) => ({ field_id: `gas:${g}`, shown: true, suggestion: null, decision: null, history: [] })),
    ];
    await open(data);
    const rows = card("Gases covered").querySelectorAll("[data-field-id]");
    expect(Array.from(rows).map((r) => r.getAttribute("data-field-id"))).toEqual(gases.map((g) => `gas:${g}`));
  });

  it("shows the boxes on a server that sends no boxes, one per group", async () => {
    const data = fixture({ boxes: [] });
    for (const d of data.catalog as { box?: string }[]) delete d.box;
    await open(data);
    expect(screen.getByRole("region", { name: "Scope 2 emission categories" })).toBeTruthy();
  });

  it("lists notes on sections no longer shown", async () => {
    await open(fixture({ unplaced_notes: [{ notes_key: "scope2", notes_count: 2, latest_note_at: "2026-12-08T10:00:00+00:00" }] }));
    const list = screen.getByRole("region", { name: "Notes on sections no longer shown" });
    expect(within(list).getByText("Scope 2 emission categories")).toBeTruthy();
    expect(within(list).getByText(/2 notes/)).toBeTruthy();
  });

  it("folds a box from its title", async () => {
    await open();
    const boundary = card("Organizational boundary");
    expect(within(boundary).getByText("Reporting period")).toBeTruthy();
    fireEvent.click(within(boundary).getByRole("button", { name: "Organizational boundary" }));
    expect(within(boundary).queryByText("Reporting period")).toBeNull();
  });
});

describe("the fields", () => {
  it("offers the three scope options and no others", async () => {
    await open();
    fireEvent.click(within(card("Organizational boundary")).getByRole("button", { name: "Edit: Scopes covered" }));
    for (const s of SCOPES) expect(screen.getByLabelText(`${s}: Scopes covered`)).toBeTruthy();
    expect(screen.queryByLabelText("Scope 3: Scopes covered")).toBeNull();
  });

  it("edits the base year in a number input from 1990 to the year the period ends, and sends a number", async () => {
    await open(fixture(), { followUp: { engagement, asks: [], onSaveAsk: vi.fn(), serverRecordsActor: true } });
    fireEvent.click(within(card("Base year and recalculation")).getByRole("button", { name: "Edit: Base year" }));
    const input = screen.getByLabelText("Value: Base year") as HTMLInputElement;
    expect(input.type).toBe("number");
    expect(input.min).toBe("1990");
    expect(input.max).toBe("2025");
    fireEvent.change(input, { target: { value: "2018" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls()).toContainEqual([`${BASE}/base_year%3Ayear/edit`, expect.objectContaining({ body: { value: 2018 } })]));
  });

  it("keeps the editor open under the server's sentence when Other has no text", async () => {
    mock.fail[`POST ${BASE}/calculation%3Asource_records/edit`] = new ApiError(422, "Say what 'Other' is: the company's own words are required.", { detail: "Say what 'Other' is: the company's own words are required." }, null);
    await open();
    fireEvent.click(within(card("Calculation methodology")).getByRole("button", { name: "Edit: Source records" }));
    fireEvent.click(screen.getByLabelText("Other: Source records"));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const alert = await screen.findByText("Say what 'Other' is: the company's own words are required.");
    expect(alert.closest(".s1-mb-edit")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Save" })).toBeTruthy();
  });
});

describe("a box's header", () => {
  const notes = (): NotesApi => ({
    list: vi.fn(() => Promise.resolve({ items: [] })),
    add: vi.fn(),
    edit: vi.fn(),
    remove: vi.fn(),
    versions: vi.fn(),
  });
  const withNotes = (api: NotesApi, ui: React.ReactElement) => (
    <NotesContext.Provider value={{ api, counts: new Map(), me: { userId: "u1", isAdmin: true }, onChanged: vi.fn() }}>{ui}</NotesContext.Provider>
  );
  const followUp = (onSaveAsk = vi.fn(() => Promise.resolve({}))) => ({ engagement, asks: [], onSaveAsk, serverRecordsActor: true });

  it("has Add to request, Note, History and Accept, in that order", async () => {
    mock.data = fixture();
    render(withNotes(notes(), <BackendMethodologyReview engagementId="e1" onOpenDocument={vi.fn()} followUp={followUp()} />));
    const boundary = await screen.findByRole("region", { name: "Organizational boundary" });
    const head = boundary.querySelector(".s1-mb-boxactions") as HTMLElement;
    expect(within(head).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
      "Add to request: Organizational boundary",
      "Add a note on Organizational boundary",
      "History: Organizational boundary",
      "Accept: Organizational boundary",
    ]);
  });

  it("opens a note on the box under its notes key", async () => {
    mock.data = fixture();
    const api2 = notes();
    render(withNotes(api2, <BackendMethodologyReview engagementId="e1" onOpenDocument={vi.fn()} />));
    const head = (await screen.findByRole("region", { name: "Scope 2 location-based" })).querySelector(".s1-mb-boxactions") as HTMLElement;
    fireEvent.click(within(head).getByRole("button", { name: "Add a note on Scope 2 location-based" }));
    await waitFor(() => expect(api2.list).toHaveBeenCalledWith({ type: "methodology_section", key: "scope2_location" }));
  });

  it("adds the box to the requests with its request key and the box label", async () => {
    const onSaveAsk = vi.fn(() => Promise.resolve({}));
    await open(fixture(), { followUp: followUp(onSaveAsk) });
    fireEvent.click(within(card("Scope 2 location-based")).getByRole("button", { name: "Add to request: Scope 2 location-based" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: /^Add to requests$/ }));
    await waitFor(() => expect(onSaveAsk).toHaveBeenCalledTimes(1));
    const draft = (onSaveAsk.mock.calls[0] as unknown as [AskDraft])[0];
    expect(draft).toMatchObject({ origin: "methodology_row", fieldKey: "box:scope2_location", itemLabel: "Scope 2 location-based" });
  });

  it("accepts a box and shows why each skipped row was left", async () => {
    mock.answers[`POST ${BASE}/boxes/boundary/accept`] = {
      box: "boundary",
      label: "Organizational boundary",
      accepted: ["consolidation_approach"],
      skipped: [{ field_id: "reporting_period", label: "Reporting period", code: "already_decided", reason: "Reporting period is already accepted." }],
      fields: [],
    };
    await open();
    fireEvent.click(within(card("Organizational boundary")).getByRole("button", { name: "Accept: Organizational boundary" }));
    await waitFor(() => expect(calls()).toContainEqual([`${BASE}/boxes/boundary/accept`, expect.objectContaining({ method: "POST" })]));
    const period = await waitFor(() => {
      const r = rowOf(card("Organizational boundary"), "Reporting period");
      expect(within(r).getByText("Reporting period is already accepted.")).toBeTruthy();
      return r;
    });
    expect(period).toBeTruthy();
  });

  it("shows the server's message when nothing in the box could be accepted", async () => {
    const message = "Nothing in 'Organizational boundary' is waiting to be accepted.";
    mock.fail[`POST ${BASE}/boxes/boundary/accept`] = new ApiError(409, message, { detail: { code: "nothing_to_accept", message, box: "boundary", skipped: [] } }, null);
    await open();
    fireEvent.click(within(card("Organizational boundary")).getByRole("button", { name: "Accept: Organizational boundary" }));
    expect(await within(card("Organizational boundary")).findByRole("alert")).toHaveTextContent(message);
  });

  it("shows the busy message and keeps the page", async () => {
    const message = "Someone else is saving this section. Try again.";
    mock.fail[`POST ${BASE}/boxes/gases/accept`] = new ApiError(409, message, { detail: { code: "busy_try_again", message } }, null);
    await open();
    fireEvent.click(within(card("Gases covered")).getByRole("button", { name: "Accept: Gases covered" }));
    expect(await within(card("Gases covered")).findByRole("alert")).toHaveTextContent(message);
  });

  it("lists the box's history, newest first: item, from to, who and when", async () => {
    mock.answers[`GET ${BASE}/boxes/boundary/history`] = {
      box: "boundary",
      label: "Organizational boundary",
      items: [
        { scope: "field", at: "2026-12-08T11:00:00Z", by, label: "Consolidation approach", from_text: "Equity Share", to_text: "Operational Control", text: "Edited" },
        { scope: "field", at: "2026-12-08T10:00:00Z", by: { name: "A. Admin", login: "a" }, label: "Reporting period", from_text: "nothing", to_text: "2025-01-01 to 2025-12-31", text: "Accepted" },
      ],
    };
    await open();
    fireEvent.click(within(card("Organizational boundary")).getByRole("button", { name: "History: Organizational boundary" }));
    const table = await screen.findByRole("region", { name: "History: Organizational boundary" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText("Consolidation approach")).toBeTruthy();
    expect(within(rows[0]).getByText("Equity Share → Operational Control")).toBeTruthy();
    expect(within(rows[0]).getByText("M. Osei")).toBeTruthy();
    expect(within(rows[1]).getByText("Reporting period")).toBeTruthy();
    expect(within(rows[1]).getByText("A. Admin")).toBeTruthy();
  });
});

describe("the Source button on a line", () => {
  it("opens the document at the cited page, and is not shown where no location is known", async () => {
    const { onOpenDocument } = await open();
    const boundary = card("Organizational boundary");
    fireEvent.click(within(boundary).getByRole("button", { name: "Source: Consolidation approach" }));
    expect(onOpenDocument).toHaveBeenCalledWith("d1", { fieldId: "consolidation_approach", entry: null, page: 4 });
    // Scopes covered has a suggestion but its source names no page or cell.
    expect(within(boundary).queryByRole("button", { name: "Source: Scopes covered" })).toBeNull();
    // A line with no suggestion has none either.
    expect(within(boundary).queryByRole("button", { name: "Source: Reporting period" })).toBeNull();
  });
});

describe("what Claire's sheet took away", () => {
  it("has no line menu, no Add value, no Edited badge, no Corrected by line and no Source or Status column", async () => {
    await open();
    expect(screen.queryByRole("button", { name: /^More actions/ })).toBeNull();
    expect(screen.queryByRole("menuitem")).toBeNull();
    expect(screen.queryByText(/Mark for client follow-up|Assign to/)).toBeNull();
    expect(screen.queryByRole("button", { name: /^Add value/ })).toBeNull();
    expect(screen.queryByText("Edited")).toBeNull();
    expect(screen.queryByText(/Corrected by/)).toBeNull();
    expect(screen.queryByRole("columnheader", { name: "Source" })).toBeNull();
    expect(screen.queryByRole("columnheader", { name: "Status" })).toBeNull();
  });

  it("keeps Edit, Reject and Revert on the line, Revert as an icon, and marks an edited field in its corner", async () => {
    await open();
    const calc = card("Calculation methodology");
    const r = rowOf(calc, "Source records");
    expect(within(r).getByRole("button", { name: "Edit: Source records" })).toBeTruthy();
    expect(within(r).getByRole("button", { name: "Revert: Source records" })).toBeTruthy();
    expect(within(r).getByRole("img", { name: "Edited" })).toBeTruthy();
    const approach = rowOf(card("Organizational boundary"), "Consolidation approach");
    expect(within(approach).getByRole("button", { name: "Reject: Consolidation approach" })).toBeTruthy();
    expect(within(approach).queryByRole("img", { name: "Edited" })).toBeNull();
  });

  it("offers Edit on a line with no value", async () => {
    await open();
    expect(within(card("Base year and recalculation")).getByRole("button", { name: "Edit: Recalculation policy" })).toBeTruthy();
  });
});

describe("each line's state", () => {
  it("shows an Accepted chip with who decided in its tooltip, and none on a pending line", async () => {
    await open();
    const period = rowOf(card("Organizational boundary"), "Reporting period");
    const chip = within(period).getByText("Accepted");
    expect(chip.getAttribute("title")).toMatch(/^Accepted by M\. Osei · /);
    expect(within(rowOf(card("Organizational boundary"), "Consolidation approach")).queryByText("Accepted")).toBeNull();
  });

  it("marks only the AI's suggestions with the AI marker", async () => {
    const data = fixture();
    (data.fields as { field_id: string; suggestion: Record<string, unknown> | null }[]).find((f) => f.field_id === "consolidation_approach")!.suggestion!.origin = "rules";
    await open(data);
    expect(screen.queryByRole("button", { name: /^Suggested by Sustentra's AI/ })).toBeTruthy(); // scopes:covered is still the AI's
    expect(within(rowOf(card("Organizational boundary"), "Consolidation approach")).queryByRole("button", { name: /^Suggested by/ })).toBeNull();
  });

  it("takes the year maximum from the engagement's reporting period, else the current year", async () => {
    await open();
    fireEvent.click(within(card("Base year and recalculation")).getByRole("button", { name: "Edit: Base year" }));
    expect((screen.getByLabelText("Value: Base year") as HTMLInputElement).max).toBe(String(new Date().getFullYear()));
  });
});

describe("the Activity filter", () => {
  it("includes the box-accepted event in the Methodology chip", () => {
    const methodology = ACTIVITY_TABS.find((t) => t.key === "methodology");
    expect(methodology?.types).toContain("methodology_box_accepted");
  });
});
