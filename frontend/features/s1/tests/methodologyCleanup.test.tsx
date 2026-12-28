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

import { api } from "../../../lib/api";
import { BackendMethodologyReview } from "../components/BackendMethodologyReview";
import type { EngagementConfig } from "../types";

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

const facilityEngagement = {
  ...engagement,
  engagementId: "e1",
  facilities: [{ facilityId: "f1", name: "Boise Depot", address: "72 Ridgeview Ln, Boise, ID", gridRegion: "NWPP", accountNumbers: ["GGE-61-0047712"], meterNumbers: ["GM-55102"] }],
} as unknown as EngagementConfig;

describe("Methodology review after the staging cleanup", () => {
  it("has no AI read button, summary, count, filter, Add an item or per-line Accept, Edit, Source or status chips", async () => {
    await open();
    expect(screen.queryByRole("button", { name: /Read the client's reports/ })).toBeNull();
    expect(screen.queryByText(/waiting for review/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Needs review" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add an item" })).toBeNull();
    expect(screen.queryByText("Nothing found yet.")).toBeNull();
    const line = within(card("Organizational boundary")).getByText("Consolidation approach").closest("tbody") as HTMLElement;
    expect(within(line).queryByRole("button", { name: /^Accept/ })).toBeNull();
    expect(within(line).queryByRole("button", { name: /^Source/ })).toBeNull();
    expect(within(line).queryByRole("button", { name: /^Edit/ })).toBeNull();
    expect(within(line).queryByText("AI")).toBeNull();
  });

  it("puts Source, Add to request, Note, History and Accept under the lines of a box, in that order (Note shows once the notes service is there)", async () => {
    await open(fixture(), { followUp: { engagement, asks: [], onSaveAsk: vi.fn() } });
    const boundary = card("Organizational boundary");
    const foot = boundary.querySelector(".s1-mb-boxfoot") as HTMLElement;
    expect(foot).toBeTruthy();
    expect(Array.from(foot.querySelectorAll("button")).map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual([
      "Source: Organizational boundary",
      "Add to request: Organizational boundary",
      "History: Organizational boundary",
      "Accept: Organizational boundary",
    ]);
    expect(boundary.querySelector(".s1-mb-boxhead")?.querySelectorAll("button").length).toBe(1);
  });

  it("shows Not detected on a must-appear line with nothing on it, and Revert on every line", async () => {
    await open();
    const policy = within(card("Base year and recalculation")).getByText("Recalculation policy").closest("tbody") as HTMLElement;
    expect(policy.textContent).toContain("Not detected");
    expect(within(policy).getByRole("button", { name: "Revert: Recalculation policy" })).toBeDisabled();
    const gas = within(card("Gases covered")).getByText("CO₂").closest("tbody") as HTMLElement;
    expect(within(gas).getByRole("button", { name: "Revert: Gas: CO2" })).toBeEnabled();
  });

  it("edits a line in place: a dropdown choice is an edit sent to the edit route", async () => {
    await open();
    fireEvent.click(within(card("Gases covered")).getByRole("button", { name: "Choose: Gas: CO2" }));
    fireEvent.click(await screen.findByRole("option", { name: "Declared absent" }));
    await waitFor(() => expect(calls().some(([path]) => String(path) === `${BASE}/gas%3Aco2/edit`)).toBe(true));
  });

  it("opens a text line's editor from its value", async () => {
    await open();
    fireEvent.click(within(card("Base year and recalculation")).getByRole("button", { name: "Edit: Recalculation policy" }));
    expect(screen.getByRole("textbox", { name: "Value: Recalculation policy" })).toBeTruthy();
  });

  const withDecision = (fieldId: string, decision: Record<string, unknown> | null) => {
    const d = fixture() as { fields: { field_id: string; decision: unknown }[] };
    d.fields.find((f) => f.field_id === fieldId)!.decision = decision;
    return d;
  };
  const editedYear = { status: "edited", edited: true, value: 2019, by, at: "2026-11-02T10:00:00Z" };
  const line = (box: string, label: string) => within(card(box)).getByText(label).closest("tbody") as HTMLElement;

  it("shows an edited value as waiting for Accept, with the edited marker", async () => {
    await open(withDecision("base_year:year", editedYear));
    const r = line("Base year and recalculation", "Base year");
    expect(within(r).getByText("Edited").getAttribute("title")).toMatch(/^Edited by M\. Osei/); // not "Accepted by": it is not in force yet
    expect(within(r).getByRole("button", { name: "Revert: Base year" })).toBeEnabled();
  });

  it("Accept on an edited value calls the box's accept endpoint, and the reloaded value shows Accepted with the edited marker kept", async () => {
    mock.answers[`POST ${BASE}/boxes/base_year/accept`] = { box: "base_year", label: "Base year and recalculation", accepted: ["base_year:year"], skipped: [], fields: [] };
    await open(withDecision("base_year:year", editedYear));
    mock.data = withDecision("base_year:year", { ...editedYear, status: "accepted" });
    fireEvent.click(within(card("Base year and recalculation")).getByRole("button", { name: "Accept: Base year and recalculation" }));
    await waitFor(() => expect(calls()).toContainEqual([`${BASE}/boxes/base_year/accept`, expect.objectContaining({ method: "POST" })]));
    await waitFor(() => expect(within(line("Base year and recalculation", "Base year")).getByText("Edited").getAttribute("title")).toMatch(/^Edited · Accepted by M\. Osei/));
  });

  it("decides a line by box Accept, an in-place edit and Revert, with no per-line Accept, Edit or Reject buttons", async () => {
    await open();
    const r = line("Gases covered", "CO₂");
    expect(within(r).queryByRole("button", { name: /^Accept: / })).toBeNull();
    expect(within(r).queryByRole("button", { name: /^Reject: / })).toBeNull();
    expect(within(card("Base year and recalculation")).getByRole("button", { name: "Accept: Base year and recalculation" })).toBeEnabled(); // box Accept
    fireEvent.click(within(card("Gases covered")).getByRole("button", { name: "Choose: Gas: CO2" })); // in-place edit
    fireEvent.click(await screen.findByRole("option", { name: "Declared absent" }));
    await waitFor(() => expect(calls()).toContainEqual([`${BASE}/gas%3Aco2/edit`, expect.objectContaining({ method: "POST" })]));
    fireEvent.click(within(r).getByRole("button", { name: "Revert: Gas: CO2" })); // Revert
    await waitFor(() => expect(calls().some(([path]) => String(path) === `${BASE}/gas%3Aco2/revert`)).toBe(true));
  });

  it("keeps the facility list in the boundary box, its name and grid region editable and the rest kept but not shown, with its save state", async () => {
    const onChange = vi.fn();
    const save = { state: "error", savedAt: null, problems: { facilities: "the server refused the address." }, message: null, onSaveNow: vi.fn(), canRetry: false } as never;
    await open(fixture(), { facilities: { engagement: facilityEngagement, onChange, gridRegions: [{ code: "NWPP", name: "WECC Northwest" }], save } });
    const boundary = card("Organizational boundary");
    expect(within(boundary).getByText("Facilities in the organizational boundary")).toBeTruthy();
    expect(within(boundary).getByText("Not saved: the server refused the address.")).toBeTruthy();
    fireEvent.change(within(boundary).getByRole("textbox", { name: "Facility name" }), { target: { value: "Boise Plant" } });
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ facilities: [{ ...facilityEngagement.facilities[0], name: "Boise Plant" }] }));
    expect(within(boundary).getByRole("button", { name: /Grid region/ }).textContent).toBe("NWPP · WECC Northwest");
    expect(within(boundary).queryByRole("textbox", { name: "Street address" })).toBeNull();
    expect(within(boundary).queryByLabelText("Add account number")).toBeNull();
    expect(within(boundary).queryByLabelText("Add meter number")).toBeNull();
  });

  it("keeps the Entities table, with the facilities of each entity edited in the row", async () => {
    const data = fixture();
    data.boxes = (data.boxes as { box: string; field_ids: string[]; row_groups?: string[] }[]).map((b) => (b.box === "boundary" ? { ...b, field_ids: [...b.field_ids, "entity:1"], row_groups: ["entities"] } : b));
    (data as { row_groups: string[] }).row_groups = ["entities"];
    (data.catalog as unknown[]).push({ ...def, field_id: "entity:1", group: "boundary", box: "boundary", label: "Entity row", kind: "entity", userAdded: true, user_added: true, allowed: { operational_control: [] }, parts: [{ key: "name", label: "Name", kind: "text" }, { key: "facilities", label: "Facilities", kind: "list" }] });
    (data.fields as unknown[]).push({ field_id: "entity:1", user_added: true, suggestion: null, decision: { status: "accepted", value: { name: "Acme Cold", facilities: ["Boise Depot"], equity_share_pct: 51, included: "Yes" }, by, at: "2026-11-02T10:00:00Z" }, history: [] });
    await open(data);
    const boundary = card("Organizational boundary");
    expect(within(boundary).getByRole("columnheader", { name: "Equity %" })).toBeTruthy();
    expect(within(boundary).queryByRole("columnheader", { name: /Review/ })).toBeNull();
    const facilities = within(boundary).getByRole("textbox", { name: "Facilities: Entity row" }) as HTMLInputElement;
    expect(facilities.value).toBe("Boise Depot");
    fireEvent.change(facilities, { target: { value: "Boise Depot, Fresno DC" } });
    fireEvent.blur(facilities);
    await waitFor(() => expect(calls().some(([path]) => String(path) === `${BASE}/entity%3A1/edit`)).toBe(true));
    const sent = calls().find(([path]) => String(path) === `${BASE}/entity%3A1/edit`)![1] as { body: { value: { facilities: string[] } } };
    expect(sent.body.value.facilities).toEqual(["Boise Depot", "Fresno DC"]);
  });
});
