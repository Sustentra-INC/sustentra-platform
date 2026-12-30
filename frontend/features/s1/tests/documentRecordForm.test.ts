import { describe, expect, it, vi } from "vitest";

const schedules = vi.hoisted(() => ({ byLine: {} as Record<string, { document_id: string; record_index: number }[]> }));
vi.mock("../api/evidenceTree", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/evidenceTree")>()),
  getLineSchedule: vi.fn(async (_engagement: string, line: string) => ({ rows: schedules.byLine[line] ?? [] })),
}));

import { SUPPORTING_UNASSIGNED } from "../api/evidenceTree";
import { fieldOfValue, markDrawer, recordMarks } from "../document-panel/highlights";
import { recordNumbers, recordsByLine, recordsLabel } from "../document-panel/lines";
import { wordsIn } from "../document-panel/PageTextLayer";
import { menuPlace, toolbarItems } from "../document-panel/SelectionToolbar";
import { pageWords, wordsOf } from "../document-panel/pdfText";
import type { DocumentRecord, RecordFields } from "../document-panel/recordClient";
import { asPrinted, creditsOf, datesIn, emptyPair, emptyRequired, invalidFields, isNumberText, mergeForms, readDate, toForm, toRecord, type RecordForm } from "../document-panel/recordForm";
import { addable, applySelection, pairPartOf, type DocumentSelection } from "../document-panel/selection";
import { formatStampTime, signerInitials, stampInitials } from "../document-panel/stamp";
import type { ReviewValue } from "../types/review";

/** The document panel's own rules (PRO-100 to PRO-103), without a screen. */

const FIELDS: RecordFields = {
  category: "stationary", quantity_label: "Fuel quantity", quantity_second_label: "Fuel quantity, second", level2: true, reference_labels: [],
  add_a_value: [
    { type: "quantity_second", label: "Fuel quantity, second", has_unit: true },
    { type: "heat_content", label: "Heat content (HHV)", has_unit: true },
    { type: "other_value", label: "Other value", has_unit: false },
  ],
};
const RECORD: DocumentRecord = {
  fuel: "Natural gas", date_kind: "period", period_start: "2025-01-03", period_end: "2025-02-01", date: null, fuel_location: null, period_location: null, date_location: null,
  quantity: { number: 128.4, unit: "MMBtu", number_location: null, unit_location: null }, quantity_second: null, other_values: [], description: null,
  reference: [{ id: "ref-account_number", label: "Account number", value: "88-1", location: null }],
};
const reading = (over: Partial<ReviewValue>) => ({ id: "v", documentId: "d1", value: "", unit: "", page: 1, record: [], reviewState: "to_review", ...over }) as ReviewValue;
/** 1,284 therms on the page, kept as 128.4 MMBtu. */
const QUANTITY = reading({
  id: "candidate:q", methodologyFieldId: "activity_quantity", value: "128.4", unit: "MMBtu", rawText: "1,284", span: { page: 1, x: 0.1, y: 0.1, w: 0.1, h: 0.02 },
  asPrinted: { value: "1,284", unit: "therm", converted: true } as ReviewValue["asPrinted"],
});
const form = (over: Partial<RecordForm> = {}): RecordForm => ({ ...toForm(RECORD, [QUANTITY]), ...over });
const picked = (text: string): DocumentSelection => ({ text, location: { kind: "line", line: 4 }, rect: () => null });

describe("a record in the boxes", () => {
  it("shows a quantity as the document prints it, and sends back exactly what was read when it is not changed", () => {
    const f = form();
    expect([f.quantity.number, f.quantity.unit]).toEqual(["1,284", "therm"]);
    expect(toRecord(f, FIELDS, [QUANTITY])).toEqual(RECORD);
  });

  it("sends a typed quantity as typed", () => {
    const f = form({ quantity: { ...emptyPair(), number: " 5,130 ", unit: "ccf" } });
    expect(toRecord(f, FIELDS, [QUANTITY]).quantity).toMatchObject({ number: "5,130", unit: "ccf" });
  });

  it("keeps an empty box empty: never 0", () => {
    const f = toForm({ ...RECORD, quantity: { ...RECORD.quantity, number: null, unit: null } }, []);
    expect(f.quantity.number).toBe("");
    expect(toRecord(f, FIELDS, []).quantity).toMatchObject({ number: null, unit: null });
  });

  it("leaves a figure the read has nothing like as it is given", () => {
    expect(asPrinted("activity_quantity", "2131", "ccf", [QUANTITY])).toEqual({ number: "2,131", unit: "ccf" });
    expect(asPrinted("activity_quantity", "128.4", "MMBtu", [QUANTITY])).toEqual({ number: "1,284", unit: "therm" });
  });

  it("sends no Level 2 for Scope 2", () => {
    expect(toRecord(form(), { ...FIELDS, level2: false }, []).fuel).toBeNull();
  });
});

describe("numbers and dates", () => {
  it("shows a number the document does not print with thousands commas, and never a year or an id", () => {
    expect(asPrinted("activity_quantity", "1975", "therm", []).number).toBe("1,975");
    expect(asPrinted("activity_quantity", "1234567.5", "therm", []).number).toBe("1,234,567.5");
    expect(asPrinted("activity_quantity", "975", "therm", []).number).toBe("975");
    expect(asPrinted("model_year", "2019", "", []).number).toBe("2019");
    expect(asPrinted("account_number", "55211234", "", []).number).toBe("55211234");
  });

  it("takes digits with a point and thousands commas, and nothing else", () => {
    for (const ok of ["5130", "5,130", "1,284.5", "0"]) expect(isNumberText(ok), ok).toBe(true);
    for (const bad of ["", "5,13", "abc", "1.2.3", "-4", "5 130", "1e5"]) expect(isNumberText(bad), bad).toBe(false);
  });

  it("reads the ways documents write dates, and refuses days that do not exist", () => {
    expect(datesIn("Service Period: 01/03/2024 - 02/01/2024")).toEqual(["2024-01-03", "2024-02-01"]);
    expect(datesIn("Jan 3, 2024 to 1 February 2024")).toEqual(["2024-01-03", "2024-02-01"]);
    expect(readDate("4/1/2025")).toBe("2025-04-01");
    expect(readDate("02/30/25")).toBeNull();
    expect(readDate("01/03/24 and more")).toBeNull();
  });
});

describe("what Accept needs (sheet, Required to accept)", () => {
  it("names every empty required field", () => {
    const f = form({ level2: "", start: "", quantity: emptyPair() });
    expect(emptyRequired(f, FIELDS)).toEqual(["fuel", "period_start", "quantity.number", "quantity.unit"]);
  });

  it("takes a distance in place of a fuel quantity, and both when both are there", () => {
    const distance = { ...emptyPair(), id: "v-1", type: "distance" as const, label: "Distance", value: "", location: null, number: "812", unit: "mi" };
    expect(emptyRequired(form({ quantity: emptyPair(), others: [distance] }), FIELDS)).toEqual([]);
    expect(emptyRequired(form({ others: [distance] }), FIELDS)).toEqual([]);
    expect(emptyRequired(form({ quantity: emptyPair(), others: [{ ...distance, unit: "" }] }), FIELDS)).toContain("quantity.number");
  });

  it("does not ask for Level 2 on Scope 2, and needs an added value filled", () => {
    const other = { ...emptyPair(), id: "v-2", type: "other_value" as const, label: "", value: "", location: null };
    expect(emptyRequired(form({ level2: "", others: [other] }), { ...FIELDS, level2: false })).toEqual(["other_values.v-2.label", "other_values.v-2.value"]);
  });

  it("says what a field takes when it holds something that cannot be saved", () => {
    const year = { ...emptyPair(), id: "v-3", type: "model_year" as const, label: "Model year", value: "19", location: null };
    const bad = invalidFields(form({ start: "31/31/25", quantity: { ...emptyPair(), number: "lots", unit: "ccf" }, others: [year] }));
    expect([...bad.keys()]).toEqual(["period_start", "other_values.v-3.value", "quantity.number"]);
    expect(invalidFields(form({ others: [{ ...year, value: "2019" }] })).size).toBe(0);
  });
});

describe("two people on one record", () => {
  const before = form();
  it("puts changes to different fields together", () => {
    const { form: merged, conflicts } = mergeForms(before, { ...before, level2: "Propane" }, before, { ...before, description: "theirs" });
    expect(conflicts).toEqual([]);
    expect([merged.level2, merged.description]).toEqual(["Propane", "theirs"]);
  });

  it("asks when both changed the same field, and keeps what the reviewer typed", () => {
    const { form: merged, conflicts } = mergeForms(before, { ...before, level2: "Propane" }, before, { ...before, level2: "Diesel" });
    expect(conflicts).toEqual(["fuel"]);
    expect(merged.level2).toBe("Propane");
  });

  it("takes a reference deleted there out, and keeps one added here", () => {
    const mine = { ...before, references: [...before.references, { id: "r-1", label: "Meter", value: "7", location: null }] };
    const { form: merged } = mergeForms(before, mine, before, { ...before, references: [] });
    expect(merged.references.map((r) => r.id)).toEqual(["r-1"]);
  });
});

describe("text selected on the document", () => {
  it("fills a pair's number or its unit from words that hold both", () => {
    expect(pairPartOf("5,130 therms", "number")).toBe("5,130");
    expect(pairPartOf("5,130  therms", "unit")).toBe("therms");
    expect(pairPartOf("see note", "number")).toBe("see note");
  });

  it("replaces only the part picked, and links the place", () => {
    const { form: f, field } = applySelection(form(), { do: "replace", field: "quantity", part: "unit" }, picked("5,130 Ccf"));
    expect(field).toBe("quantity");
    expect(f.quantity).toEqual({ number: "1,284", unit: "Ccf", numberLocation: null, unitLocation: { kind: "line", line: 4 } });
  });

  it("two dates fill the period, one date makes it a date", () => {
    expect(applySelection(form(), { do: "replace", field: "period" }, picked("03/01/2025 to 03/31/2025")).form).toMatchObject({ dateKind: "period", start: "03/01/25", end: "03/31/25" });
    expect(applySelection(form(), { do: "replace", field: "period" }, picked("March 5, 2025")).form).toMatchObject({ dateKind: "date", date: "03/05/25" });
  });

  it("a box on a scan links the place and leaves the value for the reviewer to type", () => {
    const f = applySelection(form(), { do: "replace", field: "quantity", part: "number" }, picked("")).form;
    expect(f.quantity).toMatchObject({ number: "1,284", numberLocation: { kind: "line", line: 4 } });
  });

  it("adds a value and a reference, with an id of their own", () => {
    const added = applySelection(form(), { do: "add", type: "heat_content", label: "Heat content (HHV)", part: "number" }, picked("1,036 Btu/scf"));
    expect(added.form.others[0]).toMatchObject({ type: "heat_content", number: "1,036", unit: "" });
    expect(added.field).toBe(`other:${added.form.others[0].id}`);
    const pair = applySelection(form(), { do: "new_reference" }, picked("LG-55"));
    expect(pair.form.references.at(-1)).toMatchObject({ label: "", value: "LG-55" });
  });

  it("offers a value that can be there once only until it is", () => {
    const { form: f } = applySelection(form(), { do: "add", type: "heat_content", label: "Heat content (HHV)", part: "number" }, picked("1,036"));
    expect(addable(FIELDS.add_a_value, f).map((o) => o.type)).toEqual(["quantity_second", "other_value"]);
    expect(addable(FIELDS.add_a_value, { ...f, second: emptyPair() }).map((o) => o.type)).toEqual(["other_value"]);
  });
});

describe("the selection menu", () => {
  it("a value added from selected text has its label at once; one of the reviewer's own waits for theirs", () => {
    const items = toolbarItems(form(), FIELDS).add;
    const add = (key: string) => applySelection(form(), items.find((i) => i.key === key)!.target, picked("1,036")).form.others[0];
    expect(add("add:heat_content").label).toBe("Heat content (HHV)");
    expect(add("add:other_value").label).toBe("");
  });

  it("offers a pair that has no label yet, by its value or in words", () => {
    const refs = [{ id: "r1", label: "", value: "LG-55", location: null }, { id: "r2", label: "", value: "", location: null }];
    const items = toolbarItems(form({ references: refs }), FIELDS).references;
    expect(items.map((i) => i.label)).toEqual(["LG-55", "Pair with no label"]);
    expect(applySelection(form({ references: refs }), items[1].target, picked("M-9")).form.references[1]).toMatchObject({ label: "", value: "M-9" });
  });

  it("stays on the screen: it flips, and scrolls when it is taller than the room", () => {
    const screen = { width: 1280, height: 800 };
    const at = (left: number, top: number) => ({ left, right: left + 100, top, bottom: top + 30 });
    expect(menuPlace(at(200, 100), { width: 300, height: 400 }, screen, false)).toMatchObject({ left: 200, top: 130 });
    expect(menuPlace(at(1150, 100), { width: 300, height: 400 }, screen, false).left).toBe(972);
    expect(menuPlace(at(200, 700), { width: 300, height: 400 }, screen, false).top).toBe(300);
    const long = menuPlace(at(200, 300), { width: 300, height: 2000 }, screen, false);
    expect([long.top, long.top + long.maxHeight]).toEqual([330, 792]);
    expect(menuPlace(at(1100, 700), { width: 120, height: 80 }, screen, true)).toMatchObject({ left: 980, top: 700 });
    expect(menuPlace(at(200, 760), { width: 120, height: 80 }, screen, true)).toMatchObject({ left: 300, top: 712 });
  });
});

describe("highlights", () => {
  const meter = (n: number, value: string) => reading({ id: `candidate:m${n}`, methodologyFieldId: "meter_number", value, span: { page: 1, x: 0.1 * n, y: 0.5, w: 0.05, h: 0.02 } });
  it("a second meter number being edited keeps its own highlight, not the first one's", () => {
    const f = form({ references: [{ id: "ref-meter_number", label: "Meter number", value: "M-1", location: null }, { id: "ref-meter_number-r2", label: "Meter number", value: "M-2", location: null }] });
    const place = (g: RecordForm) => recordMarks(g, FIELDS, [meter(1, "M-1"), meter(2, "M-2")], false).filter((m) => m.field === "ref:ref-meter_number-r2").map((m) => m.span?.x);
    expect(place(f)).toEqual([0.2]);
    expect(place({ ...f, references: [f.references[0], { ...f.references[1], value: "M-29" }] })).toEqual([0.2]);
  });

  it("never says a printed number in the unit it was converted to, where a second quantity is read twice", () => {
    const second = (n: number) => reading({ id: `candidate:s${n}`, methodologyFieldId: "alternate_quantity", value: "103.7", unit: "MMBtu", rawText: "1,037", span: { page: n, x: 0.1, y: 0.1, w: 0.1, h: 0.02 } });
    const f = form({ second: { ...emptyPair(), number: "207.4", unit: "MMBtu" } });
    const labels = recordMarks(f, FIELDS, [second(1), second(2)], false).filter((m) => m.field === "quantity_second").map((m) => m.label);
    expect(labels).toHaveLength(2);
    for (const label of labels) expect(label).toMatch(/: 103\.7 MMBtu$/);
  });

  it("typing redraws only the field typed in, and nothing when each highlight says its own words", () => {
    const rows = Array.from({ length: 1000 }, (_, n) => reading({ id: `candidate:q${n}`, recordIndex: n + 1, methodologyFieldId: "activity_quantity", value: String(n), unit: "therm", span: { page: 1, x: 0.1, y: 0.1, w: 0.1, h: 0.02 } }));
    const draw = markDrawer();
    const first = draw(form(), FIELDS, rows, false);
    expect(first).toHaveLength(1000);
    expect(draw(form({ quantity: { ...form().quantity, number: "9" } }), FIELDS, rows, false)).toBe(first);
    expect(draw(form(), FIELDS, rows, true)[0].reviewState).toBe("accepted");
  });

  it("two other values of one name have a link each", () => {
    const other = (id: string) => ({ ...applySelection(form(), { do: "add", type: "other_value", label: "Other value" }, picked("x")).form.others[0], id, label: "Site load" });
    const f = form({ others: [other("a"), other("b")] });
    expect(["record:Site load", "record:Site load#2"].map((at) => fieldOfValue(at, f, FIELDS, []))).toEqual(["other:a", "other:b"]);
  });

  it("record items are solid and reference information dashed, green once accepted", () => {
    const account = reading({ id: "candidate:a", methodologyFieldId: "account_number", value: "88-1", span: { page: 1, x: 0.5, y: 0.5, w: 0.1, h: 0.02 } });
    const marks = recordMarks(form(), FIELDS, [QUANTITY, account], false);
    expect(marks.map((m) => [m.field, m.kind, m.reviewState])).toEqual([["quantity", "record", "to_review"], ["ref:ref-account_number", "reference", "to_review"]]);
    expect(recordMarks(form(), FIELDS, [QUANTITY], true)[0].reviewState).toBe("accepted");
  });

  it("goes to the place the reviewer gave a value, not where it was read", () => {
    const moved = form({ quantity: { ...form().quantity, numberLocation: { kind: "cell", sheet: "Gas", cell: "C7" } } });
    expect(recordMarks(moved, FIELDS, [QUANTITY], false)[0]).toMatchObject({ span: null, anchor: { kind: "cell", sheet: "Gas", row: 7, column: 2 } });
  });

  it("finds the field a link names", () => {
    expect(fieldOfValue("candidate:q", form(), FIELDS, [QUANTITY])).toBe("quantity");
    expect(fieldOfValue("record:period", form(), FIELDS, [])).toBe("period");
    expect(fieldOfValue("candidate:gone", form(), FIELDS, [QUANTITY])).toBeNull();
    expect(fieldOfValue(undefined, form(), FIELDS, [QUANTITY])).toBeNull();
  });
});

describe("the stamp (PRO-76)", () => {
  it("shows initials, and never an email", () => {
    expect(stampInitials("Casey Quinn")).toBe("CQ");
    expect(stampInitials("Zoë van der Ångström")).toBe("ZÅ");
    expect(stampInitials("casey.quinn@example.com")).toBe("CQ");
    expect(stampInitials("casey@example.com")).toBe("C");
    // No letter before the @: nothing to make initials from, and the email is not shown.
    expect(signerInitials("123@acme.com")).toBe("a reviewer");
    expect(signerInitials("123@acme.com", undefined, [{ name: "", login: "123@acme.com" }])).toBe("a reviewer");
    expect(stampInitials("")).toBe("");
  });

  it("reads MM/DD/YY and the time, and nothing for a time that is none", () => {
    expect(formatStampTime("2025-03-02T14:41:00")).toMatch(/^03\/02\/25, 2:41\sPM$/);
    expect(formatStampTime("soon")).toBe("");
  });
});

describe("a document on several lines", () => {
  const at = (recordIndex: number, over: Partial<ReviewValue> = {}) => reading({ recordIndex, methodologyFieldId: "fuel_type", value: "natural_gas", ...over });
  it("numbers its records and says when they are never added up", () => {
    expect(recordNumbers([at(3), at(1), at(1), reading({})])).toEqual([1, 3]);
  });

  it("names records as their cards are numbered", () => {
    expect([[2], [2, 3, 4], [1, 2, 4], [1, 3, 5, 7, 9]].map(recordsLabel)).toEqual(["Record 2", "Records 2 to 4", "Records 1, 2 and 4", "Other records"]);
  });

  it("gives each line its own records, and the rest to where they wait", async () => {
    schedules.byLine = { a: [{ document_id: "d1", record_index: 1 }, { document_id: "d2", record_index: 2 }], b: [{ document_id: "d1", record_index: 3 }] };
    const lines = [{ key: "a", label: "A" }, { key: "b", label: "B" }, { key: SUPPORTING_UNASSIGNED, label: "Unassigned" }];
    expect([...(await recordsByLine("e1", "d1", lines, [1, 2, 3]))]).toEqual([["a", [1]], ["b", [3]], [SUPPORTING_UNASSIGNED, [2]]]);
  });
});

describe("a credit", () => {
  const credit = [reading({ methodologyFieldId: "activity_quantity", value: "-1284" })];
  const typed = (number: string) => form({ quantity: { ...form().quantity, number } });
  it("a minus sign is a number only where the document's own figure is negative", () => {
    const record = toRecord(form(), FIELDS, []);
    expect(invalidFields(typed("-1,284"), creditsOf(record, credit)).size).toBe(0);
    expect([...invalidFields(typed("-1,284"), creditsOf(record, [])).keys()]).toEqual(["quantity.number"]);
    expect([...creditsOf({ ...record, quantity: { ...record.quantity, number: -5 } }, [])]).toEqual(["quantity"]);
  });
});

const getDocument = vi.hoisted(() => vi.fn(() => ({ promise: Promise.reject(new Error("no file")) })));
vi.mock("pdfjs-dist", () => ({ GlobalWorkerOptions: {}, getDocument }));

describe("the words of a PDF page", () => {
  it("no code in the file can run", async () => {
    expect(await pageWords("d1", 1)).toEqual([]);
    expect(getDocument).toHaveBeenCalledWith(expect.objectContaining({ isEvalSupported: false, withCredentials: true }));
  });

  const viewport = { width: 600, height: 800, transform: [1, 0, 0, -1, 0, 800] };
  it("sit on the picture as shares of the page; blank and sideways runs are left out", () => {
    const words = wordsOf([
      { str: "1,284", width: 60, transform: [10, 0, 0, 10, 300, 400] },
      { str: "  ", width: 5, transform: [10, 0, 0, 10, 0, 0] },
      { str: "side", width: 20, transform: [0, 10, -10, 0, 50, 50] },
    ], viewport);
    expect(words).toEqual([{ text: "1,284", x: 0.5, y: 0.49, width: 0.1, size: 0.0125 }]);
  });

  it("a drawn box takes the words in it, in reading order", () => {
    const word = (text: string, x: number, y: number) => ({ text, x, y, width: 0.1, size: 0.02 });
    const words = [word("therms", 0.3, 0.1), word("1,284", 0.1, 0.101), word("below", 0.1, 0.3)];
    expect(wordsIn(words, { x: 0.05, y: 0.05, width: 0.5, height: 0.1 })).toBe("1,284 therms");
    expect(wordsIn(words, { x: 0.8, y: 0.8, width: 0.1, height: 0.1 })).toBe("");
  });
});
