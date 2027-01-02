/**
 * Where the record's values are on the document: the place the reviewer gave a value, else where the read found it.
 * Record items have a solid fill, reference information a dashed underline (sheet, row 7). Pure.
 */
import type { PageMark, ReviewSpan, ReviewValue } from "../types/review";
import type { EvidenceFormat } from "../types/evidence";
import { anchorOf, columnIndex } from "../utils/sourceAnchor";
import type { PrintedTotal, RecordFields, RecordLocation } from "./recordClient";
import { HAS_UNIT, partLabel, readDate, type FormPair, type RecordForm } from "./recordForm";

/** A highlight of the record: `field` is the part it belongs to ("quantity", "other:<id>", "ref:<id>"). */
export interface RecordMark extends PageMark {
  field: string;
  kind: "record" | "reference";
  /** The mark is the total the table prints, not a value read. */
  total?: true;
}

const FIELD_OF_OTHER: Record<string, string> = { heat_content: "heat_content", distance: "distance", vehicle_type: "vehicle_type", model_year: "model_year" };

export function placeOf(location: RecordLocation, text: string): Pick<PageMark, "span" | "anchor" | "rawText"> {
  if (location.kind === "page") {
    const { x, y, width, height } = location.region;
    return { span: { page: location.page, x, y, w: width, h: height }, anchor: null, rawText: null };
  }
  if (location.kind === "line") return { span: null, anchor: { kind: "line", line: location.line }, rawText: text };
  const cell = /^\$?([A-Za-z]{1,3})\$?(\d+)$/.exec(location.cell);
  if (!cell) return { span: null, anchor: null, rawText: null };
  const [column, row] = [columnIndex(cell[1]), Number(cell[2])];
  return { span: null, anchor: location.sheet ? { kind: "cell", sheet: location.sheet, row, column } : { kind: "row", row, column }, rawText: null };
}

const norm = (text: string) => text.toLowerCase().replace(/[\s,]+/g, " ").trim();

/** The readings by the field they were read for, worked out once for each list of them. */
interface ReadingIndex {
  byField: Map<string, ReviewValue[]>;
  /** How many records of the document each field was read on. */
  records: Map<string, number>;
}
const indexes = new WeakMap<ReviewValue[], ReadingIndex>();
export function indexOf(readings: ReviewValue[]): ReadingIndex {
  const known = indexes.get(readings);
  if (known) return known;
  const byField = new Map<string, ReviewValue[]>();
  for (const v of readings) {
    const list = byField.get(v.methodologyFieldId ?? "");
    if (list) list.push(v);
    else byField.set(v.methodologyFieldId ?? "", [v]);
  }
  const index = { byField, records: new Map([...byField].map(([field, list]) => [field, new Set(list.map((v) => v.recordIndex ?? null)).size])) };
  indexes.set(readings, index);
  return index;
}

/** Of the values read for a reference field, the ones a pair of the record is about: those that read what it holds; once
 *  it is edited, those of its own place in the list ("ref-meter_number-r2" is the second different one). */
function readOfReference(id: string, value: string, read: ReviewValue[]): ReviewValue[] {
  const values = byValue(read);
  return values.get(norm(value)) ?? [...values.values()][Number(/-r(\d+)$/.exec(id)?.[1] ?? 1) - 1] ?? [];
}

/** The readings of one field by what they read, in the order read; worked out once for each list of them. */
const valueIndexes = new WeakMap<ReviewValue[], Map<string, ReviewValue[]>>();
function byValue(read: ReviewValue[]): Map<string, ReviewValue[]> {
  const known = valueIndexes.get(read);
  if (known) return known;
  const values = new Map<string, ReviewValue[]>();
  for (const v of read) {
    const text = norm(v.value);
    const list = values.get(text);
    if (list) list.push(v);
    else values.set(text, [v]);
  }
  valueIndexes.set(read, values);
  return values;
}

/** What a reading is on the page, in its own words: a total is read in many places, and each says what is printed there. */
function printed(v: ReviewValue): string {
  const raw = v.rawText ?? v.value;
  // The printed number of a converted value is not in the unit it was converted to.
  const converted = Boolean(v.unit) && Number(raw.replace(/,/g, "")) !== Number(v.value);
  const { value, unit } = (v.asPrinted?.unitGuessed ? null : v.asPrinted) ?? { value: converted ? v.value : raw, unit: v.unit };
  return [value, unit].filter(Boolean).join(" ");
}

/** The cell of each total the table prints that is what a quantity's figures add up to, where it can be shown. */
export const totalPlaces = (totals: PrintedTotal[] | undefined, format: string): TotalPlace[] => (totals ?? []).flatMap((t) => totalPlace(t, format) ?? []);

function totalPlace(total: PrintedTotal, format: string): TotalPlace | null {
  if (!total.matches) return null;
  const { page_number: page, bounding_box: box } = total.place;
  const span = page && box ? { page, x: box.x, y: box.y, w: box.width, h: box.height } : null;
  const anchor = span ? null : anchorOf(format as EvidenceFormat, total.place);
  return span || anchor ? { field: total.field, text: [total.number, total.unit].filter(Boolean).join(" "), span, anchor, rawText: total.number } : null;
}
type TotalPlace = Pick<PageMark, "span" | "anchor" | "rawText"> & { field: PrintedTotal["field"]; text: string };
const placeKey = (v: Pick<ReviewValue, "span" | "anchor">) => JSON.stringify(v.span ?? v.anchor ?? null);

/** The places of a period's dates other than its first start and last end: none when a date cannot be read. */
function innerDates(starts: ReviewValue[], ends: ReviewValue[]): Set<string> | undefined {
  const outer = (read: ReviewValue[], sign: 1 | -1): string[] | null => {
    const dated = read.filter((v) => !v.missing && (v.span || v.anchor)).map((v) => ({ v, iso: readDate(v.value) }));
    if (dated.some((d) => !d.iso)) return null;
    const best = dated.reduce<string>((found, d) => (!found || d.iso!.localeCompare(found) * sign < 0 ? d.iso! : found), "");
    return dated.filter((d) => d.iso === best).map((d) => placeKey(d.v));
  };
  // A table of one date per row reads them all as starts (or all as ends): the period ends at the other extreme of those.
  const either = (read: ReviewValue[], other: ReviewValue[]) => (read.some((v) => !v.missing && (v.span || v.anchor)) ? read : other);
  const [first, last] = [outer(either(starts, ends), 1), outer(either(ends, starts), -1)];
  if (!first || !last) return undefined;
  const kept = new Set([...first, ...last]);
  return new Set([...starts, ...ends].map(placeKey).filter((key) => !kept.has(key)));
}

/** The same, worked out once for each list of readings: it is wanted at every keystroke. */
const innerIndexes = new WeakMap<ReviewValue[], Set<string> | undefined>();
function innerDatesOf(readings: ReviewValue[]): Set<string> | undefined {
  if (!innerIndexes.has(readings)) {
    const { byField } = indexOf(readings);
    innerIndexes.set(readings, innerDates(byField.get("service_period_start") ?? [], byField.get("service_period_end") ?? []));
  }
  return innerIndexes.get(readings);
}

/** Draws a record's highlights. It keeps what it drew: typing in one field redraws only that field's, and the list stays
 *  the same list while nothing on the document changes, however many rows the document has. */
export function markDrawer(): (form: RecordForm, fields: RecordFields, readings: ReviewValue[], accepted: boolean, totals?: TotalPlace[]) => RecordMark[] {
  let parts = new Map<string, { of: unknown[]; marks: RecordMark[] }>();
  let last: RecordMark[] = [];
  return (form, fields, readings, accepted, totals = []) => {
    const reviewState = accepted ? "accepted" : "to_review";
    const { byField } = indexOf(readings);
    const now: typeof parts = new Map();
    const keep = (key: string, of: unknown[], draw: () => RecordMark[]) => {
      const was = parts.get(key);
      now.set(key, was && was.of.length === of.length && was.of.every((x, i) => Object.is(x, of[i])) ? was : { of, marks: draw() });
    };
    const add = (field: string, part: string, text: string, location: RecordLocation | null, from: string[], kind: RecordMark["kind"], not?: ReadonlySet<string>) => {
      const id = `${field}|${part}`;
      const name = partLabel(field, form, fields);
      const common = { field, kind, reviewState } as const;
      if (location) {
        keep(id, [name, text, location, reviewState], () => [{ ...common, label: `${name}: ${text}`, id, ...placeOf(location, text) }]);
        return;
      }
      const all = from.length === 1 ? byField.get(from[0]) ?? [] : from.flatMap((f) => byField.get(f) ?? []);
      const mine = kind === "reference" && all.length > 1 ? readOfReference(field, text, all) : all;
      const read = mine.length === 1 ? text : null;
      // One reading: it says what the record holds. Several: each says its own, so typing changes none of them.
      const about = field === "fuel" && read === null ? "" : name;
      const which = kind === "reference" ? mine.map((v) => v.id).join("|") : "";
      keep(id, [about, read, readings, which, reviewState, Boolean(not)], () =>
        // The read's own highlight. A total is read in several places: each is shown.
        mine
          .filter((v) => !v.missing && (v.span || v.anchor) && !not?.has(placeKey(v)))
          .map((v, i) => ({
            ...common,
            label: [about, read ?? printed(v)].filter(Boolean).join(": "),
            id: `${id}|${i}`,
            span: v.span ?? null,
            anchor: v.anchor ?? null,
            rawText: v.rawText ?? null,
          }))
      );
    };
    const pair = (field: string, p: FormPair, numberFrom: string[], unitFrom: string[]) => {
      const text = [p.number, p.unit].filter(Boolean).join(" ");
      // The table prints the total: its cell is where the number is, not each of the figures it adds up.
      const printed = p.numberLocation ? undefined : totals.find((t) => t.field === field);
      if (printed) {
        const name = partLabel(field, form, fields);
        keep(`${field}|number`, [name, printed, reviewState], () => [
          { field, kind: "record", total: true, reviewState, label: `${name}: ${printed.text}`, id: `${field}|number`, span: printed.span, anchor: printed.anchor, rawText: printed.rawText },
        ]);
      } else add(field, "number", text, p.numberLocation, numberFrom, "record");
      add(field, "unit", text, p.unitLocation, unitFrom, "record", printed ? new Set(numberFrom.flatMap((f) => byField.get(f) ?? []).map(placeKey)) : undefined);
    };
    if (fields.level2) add("fuel", "value", form.level2, form.level2Location, ["fuel_type"], "record");
    // A marked printed total stands for every row of its table, so of their dates only the ends of the period are marked.
    const totalled = (["quantity", "quantity_second"] as const).some((field) => {
      const box = field === "quantity" ? form.quantity : form.second;
      return Boolean(box && !box.numberLocation && totals.some((t) => t.field === field));
    });
    if (form.dateKind === "period") add("period", "value", `${form.start} – ${form.end}`, form.periodLocation, ["service_period_start", "service_period_end"], "record",
      totalled ? innerDatesOf(readings) : undefined);
    // A bill or ticket with one printed date has no transaction date: its date was read as the period's (PRO-176).
    else add("period", "value", form.date, form.dateLocation, [byField.has("transaction_date") ? "transaction_date" : "service_period_start"], "record");
    // The read's unit field is its first quantity's, whichever box holds that one.
    if (form.secondInMain) pair("quantity", form.quantity, ["alternate_quantity"], []);
    else pair("quantity", form.quantity, ["activity_quantity"], ["activity_unit"]);
    if (form.second && form.secondInMain) pair("quantity_second", form.second, ["activity_quantity"], ["activity_unit"]);
    else if (form.second) pair("quantity_second", form.second, ["alternate_quantity"], []);
    for (const o of form.others) {
      const from = FIELD_OF_OTHER[o.type] ? [FIELD_OF_OTHER[o.type]] : [];
      if (HAS_UNIT.has(o.type)) pair(`other:${o.id}`, o, from, []);
      else add(`other:${o.id}`, "value", o.value, o.location, from, "record");
    }
    for (const r of form.references) {
      // "ref-meter_number", and "ref-meter_number-r2" for a further one the read found.
      const from = /^ref-(.+?)(?:-r\d+)?$/.exec(r.id)?.[1];
      add(`ref:${r.id}`, "value", r.value, r.location, from ? [from] : [], "reference");
    }
    const same = now.size === parts.size && [...now].every(([key, part]) => parts.get(key) === part);
    parts = now;
    if (!same) last = [...now.values()].flatMap((part) => part.marks);
    return last;
  };
}

/** The highlights of a record, drawn once. */
export const recordMarks = (form: RecordForm, fields: RecordFields, readings: ReviewValue[], accepted: boolean, totals?: TotalPlace[]): RecordMark[] => markDrawer()(form, fields, readings, accepted, totals);

/** The first page a field is on, for the page view to open at. */
export function firstSpan(marks: RecordMark[], field: string | null): ReviewSpan | null {
  return marks.find((m) => m.field === field && m.span)?.span ?? null;
}

/** The field a link into the document names: a value the read made (its card id), or a part of the record. */
export function fieldOfValue(valueId: string | undefined, form: RecordForm, fields: RecordFields, readings: ReviewValue[]): string | null {
  if (!valueId) return null;
  if (valueId.startsWith("record:")) {
    const name = valueId.slice("record:".length);
    if (["fuel", "period", "quantity", "quantity_second", "description"].includes(name)) return name;
    const others = form.others.filter((o) => partLabel(`other:${o.id}`, form, fields) === name);
    if (others.length) return `other:${others[0].id}`;
    // "record:Other#2": the second of two with one label.
    const [, label, nth] = /^(.*)#(\d+)$/.exec(name) ?? [];
    const one = label === undefined ? undefined : form.others.filter((o) => partLabel(`other:${o.id}`, form, fields) === label)[Number(nth) - 1];
    return one ? `other:${one.id}` : null;
  }
  const value = readings.find((v) => v.id === valueId);
  return value ? fieldOfReading(value, form, fields, readings) : null;
}

/** The part of the record that holds a value the read made, or null when the record has no box for it. */
export function fieldOfReading(value: ReviewValue, form: RecordForm, fields: RecordFields, readings: ReviewValue[]): string | null {
  const field = value.methodologyFieldId ?? "";
  if (field === "fuel_type") return fields.level2 ? "fuel" : null;
  if (["service_period_start", "service_period_end", "transaction_date"].includes(field)) return "period";
  if (["activity_quantity", "activity_unit", "alternate_quantity"].includes(field)) {
    const main = (field === "alternate_quantity") === Boolean(form.secondInMain);
    return main ? "quantity" : form.second ? "quantity_second" : null;
  }
  const other = form.others.find((o) => FIELD_OF_OTHER[o.type] === field);
  if (other) return `other:${other.id}`;
  // "ref-meter_number", and "ref-meter_number-r2" for a further one the read found: the one that holds this value.
  const own = form.references.filter((r) => r.id === `ref-${field}` || r.id.startsWith(`ref-${field}-r`));
  const ref = own.find((r) => norm(r.value) === norm(value.value))
    ?? (own.length > 1 ? own.find((r) => readOfReference(r.id, r.value, indexOf(readings).byField.get(field) ?? []).includes(value)) : undefined) ?? own[0];
  return ref ? `ref:${ref.id}` : null;
}
