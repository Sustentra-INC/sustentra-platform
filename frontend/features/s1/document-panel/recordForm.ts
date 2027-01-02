/**
 * The record as the boxes hold it: every field is the text in it, so nothing typed is lost or changed on the way. Pure:
 * the state is `useDocumentRecord.ts`, the calls are `recordClient.ts`.
 */
import type { ReviewValue } from "../types/review";
import type { DocumentRecord, OtherValueType, PrintedFigure, RecordAnswer, RecordFields, RecordLocation, RecordPair } from "./recordClient";

export interface FormPair {
  number: string;
  unit: string;
  numberLocation: RecordLocation | null;
  unitLocation: RecordLocation | null;
}

export interface FormOther extends FormPair {
  id: string;
  type: OtherValueType;
  label: string;
  value: string;
  location: RecordLocation | null;
}

export interface FormReference {
  id: string;
  label: string;
  value: string;
  location: RecordLocation | null;
}

export interface RecordForm {
  level2: string;
  level2Location: RecordLocation | null;
  dateKind: "period" | "date";
  start: string;
  end: string;
  periodLocation: RecordLocation | null;
  date: string;
  dateLocation: RecordLocation | null;
  quantity: FormPair;
  second: FormPair | null;
  /** The answer's `second_in_main`. */
  secondInMain?: boolean;
  others: FormOther[];
  /** null: no description (the button that adds one shows). */
  description: string | null;
  references: FormReference[];
}

export const HAS_UNIT: ReadonlySet<OtherValueType> = new Set(["heat_content", "carbon_content", "distance", "other_value_unit"]);
export const HAS_OWN_LABEL: ReadonlySet<OtherValueType> = new Set(["other_value", "other_value_unit"]);
export const emptyPair = (): FormPair => ({ number: "", unit: "", numberLocation: null, unitLocation: null });

/** An id for a value or pair the reviewer adds; the server keeps the one it is sent. */
export function newId(prefix: "v" | "r"): string {
  const bytes = crypto.getRandomValues(new Uint8Array(6));
  return `${prefix}-${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}

/* ------------------------------------- numbers and dates ------------------------------------- */

/** As the server reads a number: digits, a decimal point, thousands commas in groups of three. */
const PLAIN_NUMBER = /^(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$/;
/** `credit`: the document's own figure is negative, so a minus sign is one too. */
export const isNumberText = (text: string, credit = false) => PLAIN_NUMBER.test(credit ? text.trim().replace(/^-/, "") : text.trim());
export const toNumber = (text: string) => (isNumberText(text, true) ? Number(text.trim().replace(/,/g, "")) : NaN);
export const sameNumber = (a: number, b: number) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(a), Math.abs(b));
const sameWord = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];

function isoOf(year: number, month: number, day: number): string | null {
  const y = year < 100 ? 2000 + year : year;
  const d = new Date(Date.UTC(y, month - 1, day));
  if (d.getUTCFullYear() !== y || d.getUTCMonth() !== month - 1 || d.getUTCDate() !== day) return null;
  return `${String(y).padStart(4, "0")}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

const DATES = [
  { re: /\b(\d{4})-(\d{1,2})-(\d{1,2})\b/g, read: (m: RegExpMatchArray) => isoOf(+m[1], +m[2], +m[3]) },
  // The app's dates are month first; a first number over 12 can only be the day.
  { re: /\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})\b/g, read: (m: RegExpMatchArray) => (+m[1] > 12 ? isoOf(+m[3], +m[2], +m[1]) : isoOf(+m[3], +m[1], +m[2])) },
  { re: /\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b/g, read: (m: RegExpMatchArray) => named(m[1], +m[2], +m[3]) },
  { re: /\b(\d{1,2})(?:st|nd|rd|th)?[\s-]+([A-Za-z]{3,9})\.?,?[\s-]+(\d{4})\b/g, read: (m: RegExpMatchArray) => named(m[2], +m[1], +m[3]) },
];

function named(month: string, day: number, year: number): string | null {
  const at = MONTHS.indexOf(month.slice(0, 3).toLowerCase());
  return at < 0 ? null : isoOf(year, at + 1, day);
}

function findDates(text: string): { at: number; end: number; iso: string }[] {
  const found: { at: number; end: number; iso: string }[] = [];
  for (const { re, read } of DATES) {
    for (const m of text.matchAll(re)) {
      const iso = read(m);
      const at = m.index ?? 0;
      if (iso && !found.some((f) => at < f.end && at + m[0].length > f.at)) found.push({ at, end: at + m[0].length, iso });
    }
  }
  return found.sort((a, b) => a.at - b.at);
}

/** Every date a text holds, in the order it holds them, as YYYY-MM-DD. */
export const datesIn = (text: string): string[] => findDates(text).map((f) => f.iso);

/** "2025-04-01" -> "04/01/25". */
export function showDate(iso: string | null): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? "");
  return m ? `${m[2]}/${m[3]}/${m[1].slice(2)}` : "";
}

/** The one date a field holds, or null when it holds none or more than a date. */
export function readDate(text: string): string | null {
  const [found, more] = findDates(text);
  return found && !more && !(text.slice(0, found.at) + text.slice(found.end)).trim() ? found.iso : null;
}

/* ------------------------------------- as the document prints it ------------------------------------- */

/** A quantity the read made, beside how the document prints it: "1,284" therm for 128.4 MMBtu. */
interface PrintedPair {
  slot: string;
  value: number;
  unit: string;
  number: string;
  printedUnit: string;
}

const SLOT_OF_FIELD: Record<string, string> = {
  activity_quantity: "quantity",
  alternate_quantity: "second",
  heat_content: "heat_content",
  distance: "distance",
};

/** The two quantities of a bill change places with what counts, so a box of one can print as either read. */
const family = (slot: string) => (slot === "second" ? "quantity" : slot);

/** The readings of the records the document's record holds. */
export function readingsOfRecord(readings: ReviewValue[], answer: Pick<RecordAnswer, "other_records"> | null): ReviewValue[] {
  const others = new Set(answer?.other_records ?? []);
  return others.size ? readings.filter((v) => v.recordIndex == null || !others.has(v.recordIndex)) : readings;
}

/** The values that may be a negative number, as the server allows one: those that are on the record now, or as they were
 *  read (a credit). Named "quantity", "second", or an other value's type. */
export function creditsOf(record: DocumentRecord, readings: ReviewValue[]): Set<string> {
  const negative = (value: unknown) => toNumber(String(value ?? "")) < 0;
  const out = new Set<string>();
  if (negative(record.quantity.number)) out.add("quantity");
  if (negative(record.quantity_second?.number)) out.add("second");
  for (const o of record.other_values) if (negative(o.number)) out.add(o.type);
  for (const v of readings) {
    const slot = SLOT_OF_FIELD[v.methodologyFieldId ?? ""];
    if (slot && !v.missing && negative(v.value)) (family(slot) === "quantity" ? ["quantity", "second"] : [slot]).forEach((s) => out.add(s));
  }
  return out;
}

/** `given`: the server's own pairs (`RecordAnswer.printed`), a total of several records among them. They go first. */
function printedPairs(readings: ReviewValue[], given: PrintedFigure[] = []): PrintedPair[] {
  const ofRecord = given.map((p) => ({ slot: p.field, value: p.number, unit: p.unit, number: p.printed_number, printedUnit: p.printed_unit ?? "" }));
  return [...ofRecord, ...readings.flatMap((v) => {
    const slot = SLOT_OF_FIELD[v.methodologyFieldId ?? ""];
    const value = toNumber(v.value);
    if (!slot || v.missing || !Number.isFinite(value)) return [];
    const raw = (v.rawText ?? "").trim();
    // One printed in a way a box cannot take back ("(1,284)") shows as it is used.
    if (v.asPrinted?.converted && !v.asPrinted.unitGuessed && Number.isFinite(toNumber(v.asPrinted.value))) return [{ slot, value, unit: v.unit, number: v.asPrinted.value, printedUnit: v.asPrinted.unit }];
    const as = v.asPrinted && !v.asPrinted.converted ? v.asPrinted : null;
    const number = sameNumber(toNumber(raw), value) ? raw : as && Number.isFinite(toNumber(as.value)) ? as.value : grouped(v.value);
    return [{ slot, value, unit: v.unit, number, printedUnit: as?.unit ?? v.unit }];
  })];
}

/** "1975" -> "1,975": a number the document does not print is shown with the thousands commas a reviewer types. */
function grouped(number: string): string {
  const [, minus, whole, rest] = /^(-?)(\d{4,})(\.\d+)?$/.exec(number) ?? [];
  return whole ? `${minus}${whole.replace(/\B(?=(\d{3})+$)/g, ",")}${rest ?? ""}` : number;
}

function showPair(slot: string, pair: RecordPair, printed: PrintedPair[]): FormPair {
  const number = pair.number === null ? "" : String(pair.number);
  const unit = pair.unit ?? "";
  const as = printed.find((p) => family(p.slot) === family(slot) && sameNumber(p.value, toNumber(number)) && sameWord(p.unit, unit));
  return { number: as?.number ?? (slot || unit ? grouped(number) : number), unit: as?.printedUnit ?? unit, numberLocation: pair.number_location, unitLocation: pair.unit_location };
}

/** A quantity as its document prints it ("1,284" therm for 128.4 MMBtu); as given when the read has none like it. `field`: the read's name for it. */
export function asPrinted(field: string, number: string, unit: string, readings: ReviewValue[]): { number: string; unit: string } {
  const shown = showPair(SLOT_OF_FIELD[field] ?? "", { number, unit, number_location: null, unit_location: null }, printedPairs(readings));
  return { number: shown.number, unit: shown.unit };
}

function sendPair(slot: string, pair: FormPair, printed: PrintedPair[]): RecordPair {
  const as = printed.find((p) => family(p.slot) === family(slot) && p.number === pair.number.trim() && p.printedUnit === pair.unit.trim());
  return {
    number: as ? as.value : pair.number.trim() || null,
    unit: as ? as.unit || null : pair.unit.trim() || null,
    number_location: pair.numberLocation,
    unit_location: pair.unitLocation,
  };
}

/* ------------------------------------- record <-> form ------------------------------------- */

const pairSlot = (type: OtherValueType) => (type === "other_value_unit" ? "" : type);

/** `readings` and `given` (the answer's `printed`): how the document prints the values. */
export function toForm(record: DocumentRecord, readings: ReviewValue[], secondInMain?: boolean, given?: PrintedFigure[]): RecordForm {
  const printed = printedPairs(readings, given);
  return {
    level2: record.fuel ?? "",
    level2Location: record.fuel_location,
    dateKind: record.date_kind,
    start: showDate(record.period_start),
    end: showDate(record.period_end),
    periodLocation: record.period_location,
    date: showDate(record.date),
    dateLocation: record.date_location,
    quantity: showPair("quantity", record.quantity, printed),
    second: record.quantity_second ? showPair("second", record.quantity_second, printed) : null,
    ...(secondInMain ? { secondInMain: true } : {}),
    others: record.other_values.map((o) => ({
      ...(HAS_UNIT.has(o.type) ? showPair(pairSlot(o.type), o, printed) : emptyPair()),
      id: o.id,
      type: o.type,
      label: o.label ?? "",
      value: o.value ?? "",
      location: o.location,
    })),
    description: record.description,
    references: record.reference.map((r) => ({ id: r.id, label: r.label ?? "", value: r.value ?? "", location: r.location })),
  };
}

export function toRecord(form: RecordForm, fields: RecordFields, readings: ReviewValue[], given?: PrintedFigure[]): DocumentRecord {
  const printed = printedPairs(readings, given);
  const period = form.dateKind === "period";
  return {
    fuel: fields.level2 ? form.level2.trim() || null : null,
    date_kind: form.dateKind,
    period_start: period ? readDate(form.start) : null,
    period_end: period ? readDate(form.end) : null,
    date: period ? null : readDate(form.date),
    fuel_location: fields.level2 ? form.level2Location : null,
    period_location: period ? form.periodLocation : null,
    date_location: period ? null : form.dateLocation,
    quantity: sendPair("quantity", form.quantity, printed),
    quantity_second: form.second ? sendPair("second", form.second, printed) : null,
    ...(form.secondInMain ? { second_in_main: true } : {}),
    other_values: form.others.map((o) => {
      const pair = HAS_UNIT.has(o.type);
      return {
        id: o.id,
        type: o.type,
        label: o.label.trim() || null,
        ...(pair ? sendPair(pairSlot(o.type), o, printed) : { number: null, unit: null, number_location: null, unit_location: null }),
        value: pair ? null : o.value.trim() || null,
        location: pair ? null : o.location,
      };
    }),
    description: form.description?.trim() || null,
    reference: form.references.map((r) => ({ id: r.id, label: r.label.trim() || null, value: r.value.trim() || null, location: r.location })),
  };
}

/** The record switched between Period and Date (PRO-176): a day that is both ends of a period carries over, and back. */
export function withDateKind(form: RecordForm, dateKind: RecordForm["dateKind"]): RecordForm {
  const day = (text: string) => readDate(text) ?? text.trim();
  const oneDay = day(form.start) === day(form.end);
  if (dateKind === "date") {
    return oneDay && day(form.start)
      ? { ...form, dateKind, date: form.start, dateLocation: form.periodLocation ?? form.dateLocation }
      : { ...form, dateKind };
  }
  return oneDay && day(form.date)
    ? { ...form, dateKind, start: form.date, end: form.date, periodLocation: form.dateLocation ?? form.periodLocation }
    : { ...form, dateKind };
}

/* ------------------------------------- what stops an Accept or a save ------------------------------------- */

const blank = (text: string) => !text.trim();

/** The required fields that are empty, named as the server names them (sheet, Required to accept). `given`: the answer's
 *  `printed`; a heat content the document prints with no unit has the one it is stored with, so its box can stay empty. */
export function emptyRequired(form: RecordForm, fields: RecordFields, given?: PrintedFigure[]): string[] {
  const out: string[] = [];
  if (fields.level2 && blank(form.level2)) out.push("fuel");
  if (form.dateKind === "period") {
    if (blank(form.start)) out.push("period_start");
    if (blank(form.end)) out.push("period_end");
  } else if (blank(form.date)) out.push("date");
  const distance = form.others.some((o) => o.type === "distance" && !blank(o.number) && !blank(o.unit));
  // Mobile: a fuel quantity or a distance, whichever the document has.
  if (!(distance && blank(form.quantity.number))) {
    if (blank(form.quantity.number)) out.push("quantity.number");
    if (blank(form.quantity.unit)) out.push("quantity.unit");
  }
  if (form.second) {
    if (blank(form.second.number)) out.push("quantity_second.number");
    if (blank(form.second.unit)) out.push("quantity_second.unit");
  }
  for (const o of form.others) {
    const key = `other_values.${o.id}`;
    if (HAS_OWN_LABEL.has(o.type) && blank(o.label)) out.push(`${key}.label`);
    if (HAS_UNIT.has(o.type)) {
      if (blank(o.number)) out.push(`${key}.number`);
      if (blank(o.unit) && !sendPair(pairSlot(o.type), o, given ? printedPairs([], given) : []).unit) out.push(`${key}.unit`);
    } else if (blank(o.value)) out.push(`${key}.value`);
  }
  return out;
}

export const LIMITS = { text: 200, unit: 40, description: 2000 } as const;

/** The fields holding something the server cannot keep, with what they take. Such a record is not saved until it is
 *  put right, so what was typed stays on the screen. `credits`: the values that may be negative (`creditsOf`). */
export function invalidFields(form: RecordForm, credits: ReadonlySet<string> = new Set()): Map<string, string> {
  const out = new Map<string, string>();
  const date = (key: string, text: string) => !blank(text) && !readDate(text) && out.set(key, "Enter the date as MM/DD/YY");
  const number = (key: string, text: string, credit: boolean) => !blank(text) && !isNumberText(text, credit) && out.set(key, "Enter a number, such as 5,130");
  const long = (key: string, text: string, limit: number) => text.trim().length > limit && out.set(key, `Up to ${limit} characters`);
  if (form.dateKind === "period") {
    date("period_start", form.start);
    date("period_end", form.end);
  } else date("date", form.date);
  long("fuel", form.level2, LIMITS.text);
  const pairs: [string, FormPair, string][] = [["quantity", form.quantity, "quantity"]];
  if (form.second) pairs.push(["quantity_second", form.second, "second"]);
  for (const o of form.others) {
    const key = `other_values.${o.id}`;
    long(`${key}.label`, o.label, LIMITS.text);
    if (HAS_UNIT.has(o.type)) pairs.push([key, o, o.type]);
    else if (o.type === "model_year" && !blank(o.value) && !/^[1-9]\d{3}$/.test(o.value.trim())) out.set(`${key}.value`, "Enter a 4-digit year");
    else long(`${key}.value`, o.value, LIMITS.text);
  }
  for (const [key, pair, slot] of pairs) {
    number(`${key}.number`, pair.number, credits.has(slot));
    long(`${key}.unit`, pair.unit, LIMITS.unit);
  }
  for (const r of form.references) {
    long(`reference.${r.id}.label`, r.label, LIMITS.text);
    long(`reference.${r.id}.value`, r.value, LIMITS.text);
  }
  if (form.description !== null) long("description", form.description, LIMITS.description);
  return out;
}

/** The first field that keeps the record from being saved, by the name on the screen: "Fuel quantity: Enter a number, such
 *  as 5,130". */
export function invalidWords(invalid: ReadonlyMap<string, string>, form: RecordForm, fields: RecordFields): string | null {
  const [first] = invalid;
  if (!first) return null;
  const [key, takes] = first;
  const [, kind, id] = /^(other_values|reference)\.(.+)\.[a-z]+$/.exec(key) ?? [];
  const label = { period_start: "Start date", period_end: "End date", date: "Date" }[key]
    ?? partLabel(kind ? `${kind === "reference" ? "ref" : "other"}:${id}` : key.split(".")[0], form, fields);
  return `${label}: ${takes}.`;
}

/* ------------------------------------- two people, one record ------------------------------------- */

/** The record cut into the parts that change as one: a field with its highlight, a pair, a reference. */
function parts(form: RecordForm): Map<string, unknown> {
  const out = new Map<string, unknown>([
    ["fuel", { level2: form.level2, level2Location: form.level2Location }],
    ["period", form.dateKind === "period"
      ? { dateKind: form.dateKind, start: form.start, end: form.end, periodLocation: form.periodLocation }
      : { dateKind: form.dateKind, date: form.date, dateLocation: form.dateLocation }],
    ["quantity", form.quantity],
    ["quantity_second", form.second],
    ["description", form.description?.trim() || null],
  ]);
  for (const o of form.others) out.set(`other:${o.id}`, o);
  for (const r of form.references) out.set(`ref:${r.id}`, r);
  return out;
}

const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

/** The parts that differ, in the order the boxes show them. */
export function changedParts(a: RecordForm, b: RecordForm): string[] {
  const [x, y] = [parts(a), parts(b)];
  return [...new Set([...x.keys(), ...y.keys()])].filter((k) => !same(x.get(k), y.get(k)));
}

export const sameForm = (a: RecordForm, b: RecordForm) => changedParts(a, b).length === 0;

/** The form with its two quantity boxes in the order of `other`'s (`secondInMain`): each figure stays with its quantity. */
export function turnedLike(form: RecordForm, other: Pick<RecordForm, "secondInMain">): RecordForm {
  if (Boolean(form.secondInMain) === Boolean(other.secondInMain)) return form;
  const { secondInMain: _, ...rest } = form;
  const first = form.quantity;
  return { ...rest, quantity: form.second ?? emptyPair(), second: first.number || first.unit ? first : null, ...(other.secondInMain ? { secondInMain: true } : {}) };
}

/**
 * What happened on the server since (`before` to `theirs`) put under the reviewer's edits (`base` to `mine`). A part only
 * the server changed is taken from there; every other part stays as it is in the boxes. One both changed, and differently,
 * is in `conflicts`, and `form` holds the reviewer's.
 */
export function mergeForms(base: RecordForm, mine: RecordForm, before: RecordForm, theirs: RecordForm): { form: RecordForm; conflicts: string[] } {
  // What counts changed, so the two quantities changed places: an edit stays with the quantity it was made on.
  [base, mine, before] = [base, mine, before].map((form) => turnedLike(form, theirs));
  const edited = new Set(changedParts(base, mine));
  const moved = new Set(changedParts(before, theirs));
  const conflicts = changedParts(mine, theirs).filter((k) => edited.has(k) && moved.has(k));
  const take = (key: string) => moved.has(key) && !edited.has(key);
  const list = <T extends { id: string }>(kind: string, a: T[], b: T[]): T[] => {
    const byId = new Map(a.map((x) => [x.id, x]));
    return [
      ...b.flatMap((x) => (take(`${kind}:${x.id}`) ? [x] : byId.has(x.id) ? [byId.get(x.id)!] : [])),
      ...a.filter((x) => !b.some((y) => y.id === x.id) && !take(`${kind}:${x.id}`)),
    ];
  };
  const dates = take("period") ? theirs : mine;
  return {
    form: {
      level2: take("fuel") ? theirs.level2 : mine.level2,
      level2Location: take("fuel") ? theirs.level2Location : mine.level2Location,
      dateKind: dates.dateKind,
      start: dates.start,
      end: dates.end,
      periodLocation: dates.periodLocation,
      date: dates.date,
      dateLocation: dates.dateLocation,
      quantity: take("quantity") ? theirs.quantity : mine.quantity,
      second: take("quantity_second") ? theirs.second : mine.second,
      ...(theirs.secondInMain ? { secondInMain: true } : {}),
      others: list("other", mine.others, theirs.others),
      description: take("description") ? theirs.description : mine.description,
      references: list("ref", mine.references, theirs.references),
    },
    conflicts,
  };
}

/** What a part is called on the screen. The Level 2 field has no label, so it goes by what it holds. */
export function partLabel(key: string, form: RecordForm, fields: RecordFields): string {
  if (key === "fuel") return form.level2 || "Level 2";
  if (key === "period") return form.dateKind === "period" ? "Period" : "Date";
  if (key === "quantity") return fields.quantity_label;
  if (key === "quantity_second") return fields.quantity_second_label;
  if (key === "description") return "Description";
  if (key.startsWith("other:")) return form.others.find((o) => `other:${o.id}` === key)?.label || "Other";
  return form.references.find((r) => `ref:${r.id}` === key)?.label || "Reference information";
}

const pairText = (p: FormPair | null) => (p ? [p.number, p.unit].filter(Boolean).join(" ") : "");

/** The fields a refused Accept names that have no box on the screen, by name: nothing there could turn red. */
export function withoutBox(missing: string[], form: RecordForm, fields: RecordFields): string[] {
  const noQuantity = blank(form.quantity.number) && blank(form.quantity.unit) && form.others.some((o) => o.type === "distance");
  const out = missing.flatMap((key) => {
    if (key === "fuel") return fields.level2 ? [] : ["Level 2"];
    if (key.startsWith("period_")) return form.dateKind === "period" ? [] : ["Period"];
    if (key === "date") return form.dateKind === "date" ? [] : ["Date"];
    if (key.startsWith("quantity_second.")) return form.second ? [] : [fields.quantity_second_label ?? "Second quantity"];
    if (key.startsWith("quantity.")) return noQuantity ? [fields.quantity_label] : [];
    const id = /^other_values\.(.+)\.[a-z]+$/.exec(key)?.[1];
    return id && form.others.some((o) => o.id === id) ? [] : ["Other"];
  });
  return [...new Set(out)];
}

/** What a part holds, in words. */
export function partText(key: string, form: RecordForm): string {
  if (key === "fuel") return form.level2;
  if (key === "period") return form.dateKind === "period" ? [form.start, form.end].filter(Boolean).join(" – ") : form.date;
  if (key === "quantity") return pairText(form.quantity);
  if (key === "quantity_second") return pairText(form.second);
  if (key === "description") return form.description ?? "";
  if (key.startsWith("other:")) {
    const o = form.others.find((x) => `other:${x.id}` === key);
    return o ? (HAS_UNIT.has(o.type) ? pairText(o) : o.value) : "";
  }
  return form.references.find((r) => `ref:${r.id}` === key)?.value ?? "";
}
