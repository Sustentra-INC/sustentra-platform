// @vitest-environment jsdom
import { cleanup, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const server = vi.hoisted(() => ({ trace: null as unknown, history: [] as unknown[], decisions: undefined as unknown, posts: [] as { path: string; body: unknown }[] }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn(async (path: string, options?: { method?: string; body?: unknown }) => {
    if (options?.method === "POST") server.posts.push({ path, body: options.body });
    return path.endsWith("/trace") ? { line_key: "k", trace: server.trace, decisions: server.decisions } : path.endsWith("/history") ? { line_key: "k", history: server.history } : { items: [] };
  }),
}));

import type { LineTrace } from "../api/calcTrace";
import type { CalculationLine } from "../api/recalculation";
import { CalculationPanels } from "../components/CalculationPanels";
import { acceptedRows } from "../components/AcceptedValuesTable";
import type { LineSchedule } from "../api/evidenceTree";
import { StationaryFallback } from "../components/calc-trace/StationaryFallback";
import { CompanyValueControls } from "../components/calc-trace/CompanyWorkbook";
import { TraceActionsProvider } from "../components/calc-trace/TraceActions";
import { TraceSection } from "../components/calc-trace/TraceSection";
import { recordMarks, totalPlaces } from "../document-panel/highlights";
import { RecordNotes } from "../document-panel/notes";
import { RecordCard } from "../document-panel/RecordCard";
import type { DocumentRecord, PrintedFigure, PrintedTotal, RecordAnswer, RecordFields } from "../document-panel/recordClient";
import { emptyRequired, toForm, toRecord, type RecordForm } from "../document-panel/recordForm";
import { standardUnit, suggestedUnit } from "../document-panel/unitWords";
import type { DocumentRecordState } from "../document-panel/useDocumentRecord";
import type { ReviewValue } from "../types/review";
import { useVerificationStore } from "../verification/verificationStore";
import real from "./fixtures/stationaryPanelTraces.json";

/** PRO-161: the record and the calculation panel show what the document prints; what is saved and worked stays as stored. */

const UNITS: RecordFields["units"] = {
  quantity: [{ unit: "MMBtu", names: ["mmbtu", "mmbtus", "mm btu"] }, { unit: "therms", names: ["therm", "therms", "thm"] }, { unit: "CCF", names: ["ccf", "hcf"] }, { unit: "kWh", names: ["kwh", "kilowatt hours"] }, { unit: "Mcf", names: ["mcf"] }, { unit: "MMcf", names: ["mmcf"] }],
  heat_content: { energy: [{ unit: "MMBtu", names: ["mmbtu"] }, { unit: "therms", names: ["therm", "therms", "thm"] }], per: [{ unit: "scf", names: ["scf", "cf"] }, { unit: "CCF", names: ["ccf"] }] },
};
const FIELDS: RecordFields = { category: "stationary", quantity_label: "Fuel quantity", quantity_second_label: "Fuel quantity (second)", level2: true, reference_labels: [], add_a_value: [], units: UNITS };
const pair = (number: number | null, unit: string | null) => ({ number, unit, number_location: null, unit_location: null });
const RECORD: DocumentRecord = {
  fuel: "Natural gas", date_kind: "period", period_start: "2025-01-01", period_end: "2025-12-31", date: null, fuel_location: null, period_location: null, date_location: null,
  quantity: pair(4306.7, "MMBtu"), quantity_second: null, description: null, reference: [],
  other_values: [{ id: "other-heat_content", type: "heat_content", label: "Heat content (HHV)", value: null, location: null, ...pair(0.001037, "MMBtu/scf") }],
};
const PRINTED: PrintedFigure[] = [
  { field: "quantity", number: 4306.7, unit: "MMBtu", printed_number: "43,067", printed_unit: "therms" },
  { field: "heat_content", number: 0.001037, unit: "MMBtu/scf", printed_number: "1.0370", printed_unit: "therms/CCF" },
];
const month = (n: number): ReviewValue =>
  ({ id: `q${n}`, documentId: "d1", methodologyFieldId: "activity_quantity", recordIndex: n, value: String(n), unit: "MMBtu", page: 1, record: [], reviewState: "to_review", anchor: { kind: "cell", sheet: "Gas", row: n + 2, column: 2 } }) as unknown as ReviewValue;
const TOTAL: PrintedTotal = { field: "quantity", number: "43,067", sum: "43,067", unit: "therms", matches: true, place: { page_number: null, sheet_name: "Gas", cell_or_range: "C9", bounding_box: null, parser_block_ids: null } };

afterEach(cleanup);

describe("the record", () => {
  it("shows a total of months and a heat content as printed, and sends back what is stored", () => {
    const form = toForm(RECORD, [], false, PRINTED);
    expect([form.quantity.number, form.quantity.unit, form.others[0].number, form.others[0].unit]).toEqual(["43,067", "therms", "1.0370", "therms/CCF"]);
    expect(toRecord(form, FIELDS, [], PRINTED)).toEqual(RECORD);
  });

  it("never sends a number of therms as MMBtu", () => {
    const form = toForm(RECORD, [], false, PRINTED);
    const typed: RecordForm = { ...form, quantity: { ...form.quantity, number: "43,070" } };
    expect(toRecord(typed, FIELDS, [], PRINTED).quantity).toMatchObject({ number: "43,070", unit: "therms" });
    // also when the server's pairs are not there any more
    expect(toRecord(form, FIELDS, []).quantity).toMatchObject({ number: "43,067", unit: "therms" });
  });

  it("leaves the unit empty where the bill gives none, and it can be accepted as it is stored", () => {
    const form = toForm(RECORD, [], false, [PRINTED[0], { ...PRINTED[1], printed_unit: null }]);
    expect([form.others[0].number, form.others[0].unit]).toEqual(["1.0370", ""]);
    const given = [PRINTED[0], { ...PRINTED[1], printed_unit: null }];
    expect(emptyRequired({ ...form, level2: "Natural gas" }, FIELDS, given)).toEqual([]);
    expect(toRecord(form, FIELDS, [], given)).toEqual(RECORD);
    // another number typed there is not the one that is stored: it needs its unit, as any does
    const typed = { ...form, others: [{ ...form.others[0], number: "1.05" }] };
    expect(emptyRequired(typed, FIELDS, given)).toEqual(["other_values.other-heat_content.unit"]);
    // and "MMBtu" alone is taken as typed
    expect(emptyRequired({ ...form, others: [{ ...form.others[0], unit: "MMBtu" }] }, FIELDS, given)).toEqual([]);
  });
});

describe("the total the table prints", () => {
  const marks = (total: PrintedTotal | null, record = RECORD) =>
    recordMarks(toForm(record, [], false, PRINTED), FIELDS, [month(1), month(2)], false, totalPlaces(total ? [total] : [], "xlsx")).filter((m) => m.field === "quantity");

  it("is highlighted instead of the months", () => {
    expect(marks(TOTAL).map((m) => [m.label, m.anchor])).toEqual([["Fuel quantity: 43,067 therms", { kind: "cell", sheet: "Gas", row: 9, column: 2 }]]);
  });

  it("is not where it is not the sum, where there is none, or where the reviewer placed the number", () => {
    expect(marks({ ...TOTAL, matches: false })).toHaveLength(2);
    expect(marks(null)).toHaveLength(2);
    const placed = { ...RECORD, quantity: { ...RECORD.quantity, number_location: { kind: "cell" as const, sheet: "Gas", cell: "C3" } } };
    expect(marks(TOTAL, placed)[0].anchor).toEqual({ kind: "cell", sheet: "Gas", row: 3, column: 2 });
  });

  it("leaves only the period's first start and last end marked among the rows' dates", () => {
    const date = (field: string, value: string, row: number) =>
      ({ ...month(row), id: `${field}${row}`, methodologyFieldId: field, value, unit: null, anchor: { kind: "cell", sheet: "Gas", row, column: field.endsWith("start") ? 0 : 1 } }) as unknown as ReviewValue;
    // Latest month first, as some tables are laid out: the ends of the period go by date, not by row.
    const dates = [
      date("service_period_start", "2025-03-01", 3), date("service_period_start", "2025-01-01", 5), date("service_period_start", "2025-02-01", 4),
      date("service_period_end", "2025-03-31", 3), date("service_period_end", "2025-01-31", 5), date("service_period_end", "2025-02-28", 4),
    ];
    const periods = (total: PrintedTotal | null, read = dates) =>
      recordMarks(toForm(RECORD, [], false, PRINTED), FIELDS, [month(1), ...read], false, totalPlaces(total ? [total] : [], "xlsx"))
        .filter((m) => m.field === "period").map((m) => (m.anchor?.kind === "cell" ? [m.anchor.row, m.anchor.column] : null));
    expect(periods(TOTAL)).toEqual([[5, 0], [3, 1]]);
    expect(periods(null)).toHaveLength(6);
    expect(periods({ ...TOTAL, matches: false })).toHaveLength(6);
    // A date that cannot be read: there is no telling which are the ends, so all stay.
    expect(periods(TOTAL, [...dates, date("service_period_end", "month end", 6)])).toHaveLength(7);
  });

  it("is highlighted for each quantity that has one", () => {
    const record = { ...RECORD, quantity_second: pair(45510, "ccf") };
    const second = [7, 8].map((n) => ({ ...month(n), methodologyFieldId: "alternate_quantity" }) as ReviewValue);
    const ccf: PrintedTotal = { ...TOTAL, field: "quantity_second", number: "45,510", sum: "45,510", unit: "CCF", place: { ...TOTAL.place, cell_or_range: "B9" } };
    const drawn = recordMarks(toForm(record, [], false, PRINTED), FIELDS, [month(1), month(2), ...second], false, totalPlaces([TOTAL, ccf], "xlsx"));
    expect(drawn.filter((m) => m.field.startsWith("quantity")).map((m) => [m.field, m.anchor])).toEqual([
      ["quantity", { kind: "cell", sheet: "Gas", row: 9, column: 2 }],
      ["quantity_second", { kind: "cell", sheet: "Gas", row: 9, column: 1 }],
    ]);
  });

  it("is a box on a page", () => {
    const place = { page_number: 2, sheet_name: null, cell_or_range: null, bounding_box: { x: 0.5, y: 0.6, width: 0.1, height: 0.02 }, parser_block_ids: ["b"] };
    expect(totalPlaces([{ ...TOTAL, place }], "pdf")[0].span).toEqual({ page: 2, x: 0.5, y: 0.6, w: 0.1, h: 0.02 });
  });
});

function Card({ total, onForm }: { total?: PrintedTotal; onForm: (f: RecordForm) => void }) {
  const [form, setForm] = useState(() => toForm(RECORD, [], false, PRINTED));
  onForm(form);
  const state = {
    form, answer: { fields: FIELDS, quantity_gap: null, printed_totals: total ? [total] : [] } as unknown as RecordAnswer, accepted: null, missing: new Set(), invalid: new Map(), notice: null, save: "idle",
    change: (update: (f: RecordForm) => RecordForm) => setForm(update),
  } as unknown as DocumentRecordState;
  return <RecordCard state={state} selected={null} onSelect={() => undefined} />;
}

describe("on the record card", () => {
  let form: RecordForm;
  const show = (total?: PrintedTotal) => render(<Card total={total} onForm={(f) => { form = f; }} />);
  const unit = (name = "Fuel quantity unit") => screen.getByRole("textbox", { name });

  it("offers the standard spelling as a unit is typed, and takes it on a click", async () => {
    const user = userEvent.setup();
    show();
    expect(screen.queryByRole("button", { name: /^Use / })).toBeNull();
    await user.clear(unit());
    await user.type(unit(), "MMB");
    await user.click(screen.getByRole("button", { name: "Use MMBtu" }));
    expect(form.quantity.unit).toBe("MMBtu");
    expect(screen.queryByRole("button", { name: /^Use / })).toBeNull();
  });

  it("corrects the spelling when the cursor leaves, and leaves what it does not know or nobody typed", async () => {
    const user = userEvent.setup();
    show();
    for (const [typed, kept] of [["m.m. btu", "MMBtu"], ["thm", "therms"], ["ccf", "CCF"], ["bananas", "bananas"], ["ther", "ther"], ["LT", "LT"], ["ton", "ton"]]) {
      await user.clear(unit());
      await user.type(unit(), typed);
      await user.tab();
      expect(form.quantity.unit, typed).toBe(kept);
    }
    const heat = unit("Heat content (HHV) unit");
    await user.click(heat);
    await user.tab();
    expect(form.others[0].unit).toBe("therms/CCF");
    await user.clear(heat);
    await user.type(heat, "mmbtu");
    expect(screen.queryByRole("button", { name: /^Use / })).toBeNull(); // not a heat content's unit
    await user.type(heat, " per scf");
    await user.tab();
    expect(form.others[0].unit).toBe("MMBtu/scf");
  });
});

describe("under a value the read converted", () => {
  it("says nothing of the conversion", () => {
    const heat = { id: "h", documentId: "d1", methodologyFieldId: "heat_content", value: "0.001037", unit: "MMBtu/scf", record: [], reviewState: "to_review", asPrinted: { value: "1.0370", unit: "therms/CCF", converted: true } } as unknown as ReviewValue;
    const form = toForm(RECORD, [heat], false, PRINTED);
    const state = { form, answer: { fields: FIELDS, quantity_gap: null, record: RECORD } as unknown as RecordAnswer, accepted: null, missing: new Set(), invalid: new Map(), notice: null, save: "idle", change: () => undefined } as unknown as DocumentRecordState;
    render(<RecordNotes form={form} fields={FIELDS} readings={[heat]} accepted={false}><RecordCard state={state} selected={null} onSelect={() => undefined} /></RecordNotes>);
    expect(document.body.textContent).not.toMatch(/used in the calculation|0\.001037/);
  });
});

describe("the line's header on Verification", () => {
  it.each([["therms", ["therms", "therms"]], ["MMBtu", ["therms", "Dth"]], ["MMBtu", ["therms", null]]])("says %s where Step 1 does, for records printed in %s", (unit, printed) => {
    const line = structuredClone(real.lines.credit) as unknown as CalculationLine;
    line.step1.rows = line.step1.rows.slice(0, 2);
    line.step1.rows.forEach((r, i) => { if (printed[i]) r.printed = { quantity: (r.quantity ?? 0) * 10, unit: printed[i] as string }; });
    const store = renderHook(() => useVerificationStore()).result.current;
    render(<CalculationPanels only={["stationary"]} engagementId="E1" lines={[line]} comparisons={[]} gwpSet="IPCC AR5" gwpSetName="IPCC AR5" settings={{}} onSave={async () => null} store={store} />);
    expect(screen.getByRole("button", { name: `${line.label} · ${unit}` })).toBeTruthy();
  });
});

describe("the accepted values", () => {
  it("are listed as the document prints them", () => {
    const row = { period_date: null, activity_quantity: [{ number: 4306.7, unit: "MMBtu", printed: { number: "43,067", unit: "therms" } }, { number: 45510, unit: "ccf" }],
      other_values: [{ label: "Heat content (HHV)", number: 0.001037, unit: "MMBtu/scf", value: null, printed: { number: "1.0370", unit: null } }], description: null, source: { document_id: "d1", file_name: "a.xlsx", candidate_id: null }, accepted_by: null };
    const [found] = acceptedRows({ columns: [], accepted_values: { columns: [], rows: [row] } } as unknown as LineSchedule, []);
    expect([...found.quantities, ...found.others].map((v) => v.text)).toEqual(["43,067 therms", "45,510 ccf", "Heat content (HHV): 1.0370"]);
  });
});

describe("the units", () => {
  it("offers only what one unit can be", () => {
    expect(suggestedUnit(UNITS, "quantity", "m")).toBeNull();
    expect(suggestedUnit(UNITS, "quantity", "mm")).toBeNull(); // MMBtu or MMcf
    expect(suggestedUnit(UNITS, "quantity", "KWH")).toBe("kWh");
    expect(suggestedUnit(UNITS, "quantity", "kWh")).toBeNull();
    expect(standardUnit(undefined, "quantity", "kwh")).toBeNull();
    expect(standardUnit(UNITS, "heat_content", "THM/ccf")).toBe("therms/CCF");
  });
});

describe("the calculation panel", () => {
  /** 650,000 therms, worked as 65,000 MMBtu: what the server serves once the read has converted it. */
  function converted(): LineTrace {
    const t = structuredClone(real.traces.added) as unknown as LineTrace;
    const rows = t.inputs["activity.total"].rows!;
    t.as_printed = { "activity.total": { unit: "therms", unit_id: "therm", total: 450000, factor: 0.1, rows: { [rows[0].id]: 400000, [rows[1].id]: 50000 } } };
    return t;
  }
  const grid = (name: string) => within(screen.getByRole("table", { name })).getAllByRole("row").map((r) => Array.from(r.children).map((c) => c.textContent ?? ""));
  beforeEach(() => {
    server.posts = [];
    server.history = [];
    server.decisions = undefined;
  });
  async function open(trace: LineTrace) {
    server.trace = trace;
    const store = renderHook(() => useVerificationStore()).result.current;
    render(<TraceSection engagementId="E1" lineKey="k" version="1" fallback={<p>Summary</p>} stationary={{ name: "Natural gas", gwpSet: "IPCC AR5", accept: { key: "k", store } }} />);
    await waitFor(() => expect(document.querySelector("[data-trace-state]")).toBeTruthy());
  }

  it("has the therms in Step 1 and their conversion in Step 2, and the same figures after it", async () => {
    await open(converted());
    const [, jan, feb, total] = grid("Step 1 · Activity data");
    expect([jan[3], feb[3]]).toEqual(["400,000.00 therms", "50,000.00 therms"]);
    expect(total[3]).toContain("450,000.00 therms (−10,000.00)");
    const step2 = grid("Step 2 · Conversion")[2];
    expect(step2[1]).toContain("450,000");
    expect(step2[1]).toContain("therms");
    expect(step2[3]).toContain("therms → mmBtu · × 0.1");
    expect(step2[5]).toContain("45,000.00 MMBtu");
  });

  // PRO-162: the value itself is clicked. What is on screen is what opens and what is sent: never therms opened in MMBtu.
  const step = (name: string) => within(screen.getByRole("table", { name }));
  async function save(user: ReturnType<typeof userEvent.setup>, typed?: string) {
    const value = screen.getByRole("textbox", { name: /^Value:/ }) as HTMLInputElement;
    const opened = [value.value, value.parentElement?.querySelector(".s1-muted")?.textContent];
    if (typed) {
      await user.clear(value);
      await user.type(value, typed);
    }
    await user.type(screen.getByRole("textbox", { name: /^Reason:/ }), "Read again");
    await user.click(screen.getByRole("button", { name: "Save" }));
    return opened;
  }

  /** A Step 1 number keeps its menu: the click on it opens its document. */
  async function edit(user: ReturnType<typeof userEvent.setup>, index: number) {
    await user.click(step("Step 1 · Activity data").getAllByRole("button", { name: /^Actions for/ })[index]);
    await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  }

  it.each([[0, 400000], [1, 50000], [2, 450000]])("opens and saves number %i of Step 1 in therms", async (index, number) => {
    const user = userEvent.setup();
    await open(converted());
    await edit(user, index);
    expect(await save(user)).toEqual([String(number), "therms"]);
    expect(server.posts.map((p) => p.body)).toEqual([expect.objectContaining({ action: "edit", value: number, unit: "therm" })]);
  });

  it("sends the therms typed on a record, and a subtracted one as its size", async () => {
    const user = userEvent.setup();
    const trace = converted();
    trace.inputs["activity.total"].rows![1].operator = "−";
    await open(trace);
    await edit(user, 0);
    await save(user, "43,067");
    await waitFor(() => expect(screen.queryByRole("textbox", { name: /^Value:/ })).toBeNull());
    await edit(user, 1);
    expect((await save(user))[0]).toBe("50000");
    expect(server.posts.map((p) => p.body)).toEqual([expect.objectContaining({ value: 43067, unit: "therm" }), expect.objectContaining({ value: -50000, unit: "therm" })]);
  });

  it("opens Step 2's conversion as the factor it shows, from therms, before and after one is typed", async () => {
    const user = userEvent.setup();
    await open(converted());
    const step2 = screen.getByRole("region", { name: "Step 2 · Conversion" });
    await user.click(within(step2).getByRole("button", { name: "Actions for Unit conversion" }));
    await user.click(screen.getByRole("menuitem", { name: "Edit" }));
    expect(await save(user)).toEqual(["0.1", "MMBtu/therm"]);
    expect(server.posts[0].body).toMatchObject({ value: 0.1, unit: "MMBtu/therm" });
    cleanup();
    const typed = converted();
    typed.as_printed!["activity.total"].factor = 0.105;
    typed.inputs.unit_conversion.recomputed = { ...typed.inputs.unit_conversion.recomputed!, value: 1.05, decision: { status: "edited", by: "Mia Ember", at: "2026-12-29T10:00:00Z", reason: "Supplier" } } as never;
    await open(typed);
    await user.click(screen.getByText("therms → mmBtu · × 0.105"));
    expect(await save(user)).toEqual(["0.105", "MMBtu/therm"]);
  });

  it("opens every other number, the heat content too, as the number and unit it is worked in", async () => {
    const user = userEvent.setup();
    const trace = structuredClone(real.traces.eq2) as unknown as LineTrace;
    await open(trace);
    const heat = trace.inputs.hhv.recomputed!;
    const button = screen.getAllByRole("button").find((b) => Math.abs(Number.parseFloat(b.textContent!.replace(/,/g, "")) - Number(heat.value)) < 0.005)!;
    const shown = button.textContent!;
    await user.click(button);
    const [value, unit] = await save(user);
    expect([Number(value), unit]).toEqual([heat.value, heat.unit!.replace("_", " ")]);
    expect(Number.parseFloat(shown.replace(/,/g, ""))).toBeCloseTo(Number(value), 2);
    expect(server.posts[0].body).toMatchObject({ value: heat.value, unit: heat.unit });
  });

  it("opens the company's own value in the company's own unit", async () => {
    const user = userEvent.setup();
    const trace = converted();
    trace.company_values = [{ id: "activity", label: "Activity data", value: 460000, unit: "therm", status: "accepted" } as never];
    server.trace = trace;
    render(<TraceActionsProvider value={{ engagementId: "E1", lineKey: "k", canAct: true, busy: false, act: async (request: () => Promise<unknown>) => (await request(), null) } as never}><CompanyValueControls value={trace.company_values[0]} /></TraceActionsProvider>);
    await user.click(screen.getByRole("button", { name: "Edit" }));
    expect((screen.getByLabelText("Value: Activity data") as HTMLInputElement).value).toBe("460000");
    expect((screen.getByLabelText("Unit: Activity data") as HTMLInputElement).value).toBe("therm");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(server.posts[0].body).toMatchObject({ value: 460000, unit: "therm" });
  });

  it("edits the factor it shows: 0.1 in the unit it is shown in", async () => {
    const user = userEvent.setup();
    const step2 = () => within(screen.getByRole("table", { name: "Step 2 · Conversion" }));
    const edit = async () => {
      await user.click(step2().getAllByRole("button", { name: "Actions for Unit conversion" })[0]);
      await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
      return screen.getByRole("textbox", { name: /^Value:/ }) as HTMLInputElement;
    };
    await open(converted());
    expect((await edit()).value).toBe("0.1");
    await user.type(screen.getByRole("textbox", { name: /^Reason:/ }), "As shown");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(server.posts.at(-1)!.body).toMatchObject({ action: "edit", value: 0.1, unit: "MMBtu/therm" });
    cleanup();

    // and once a reviewer has typed another: shown, and opened, as typed
    const typed = converted();
    typed.as_printed!["activity.total"].factor = 0.12;
    const side = typed.inputs.unit_conversion.recomputed!;
    typed.inputs.unit_conversion.recomputed = { ...side, value: 1.2, status: "edited", decision: { status: "edited", value: 1.2, unit: side.unit, by: "Mia Ember", at: "2026-01-02T00:00:00Z" } } as typeof side;
    await open(typed);
    expect(grid("Step 2 · Conversion")[2][3]).toContain("therms → mmBtu · × 0.12");
    await user.click(step2().getByRole("button", { name: "therms → mmBtu · × 0.12" })); // PRO-162: a typed factor is opened by clicking it
    expect((screen.getByRole("textbox", { name: /^Value:/ }) as HTMLInputElement).value).toBe("0.12");
  });

  it("says what was decided in the units the panel shows", async () => {
    const trace = converted();
    const entry = (id: string, value: number, unit: string, seq: number) => ({ at: "2026-01-02T00:00:00Z", by: "Mia Ember", target: "input", id, side: "recomputed", seq, action: "edit", old_status: null, old_value: null, old_unit: null, new_status: "edited", new_value: value, new_unit: unit, reason: null });
    server.history = [entry("unit_conversion", 1.2, "MMBtu/MMBtu", 2), entry("activity.total", 45010, "MMBtu", 1)];
    await open(trace);
    await userEvent.setup().click(screen.getByRole("button", { name: "History" }));
    const lines = within(await screen.findByRole("list", { name: "History" })).getAllByRole("listitem").map((li) => li.textContent);
    expect(lines[0]).toContain("0.12 MMBtu/therm");
    expect(lines[1]).toContain("450100 therms");
  });

  it("says why an edit was not applied in the units the panel shows", async () => {
    const trace = converted();
    const at = (value: number, unit: string) => ({ value, unit, source: null, grid_region: null });
    server.decisions = { applied: [], not_applied: [
      { target: "input", id: "activity.total", side: "recomputed", reason: "stale", automatic_then: at(44000, "MMBtu"), automatic_now: at(45000, "MMBtu") },
    ] };
    await open(trace);
    expect(screen.getAllByText("Your edit was made when the automatic value was 440000 therms; it's now 450000 therms, so it wasn't applied.").length).toBeGreaterThan(0);
  });

  it("is the same on the summary while the working loads", () => {
    const line = structuredClone(real.lines.credit) as unknown as CalculationLine;
    line.step1.rows.forEach((r) => { r.printed = { quantity: (r.quantity ?? 0) * 10, unit: "therms" }; });
    const store = renderHook(() => useVerificationStore()).result.current;
    render(<StationaryFallback line={line} extras={{ name: "Natural gas", gwpSet: null, accept: { key: "k", store } }} />);
    const [, jan, feb, total] = grid("Step 1 · Activity data");
    expect([jan[3], feb[2], feb[3], total[3]]).toEqual(["400,000.00 therms", "−", "50,000.00 therms", "350,000.00 therms"]);
    expect(grid("Step 2 · Conversion")[2][3]).toBe("therms → mmBtu · × 0.1");
  });
});
