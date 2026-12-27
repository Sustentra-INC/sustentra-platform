/**
 * Where the record's values are on the document: the place the reviewer gave a value, else where the read found it.
 * Record items have a solid fill, reference information a dashed underline (sheet, row 7). Pure.
 */
import type { PageMark, ReviewSpan, ReviewValue } from "../types/review";
import { columnIndex } from "../utils/sourceAnchor";
import type { RecordFields, RecordLocation } from "./recordClient";
import { HAS_UNIT, partLabel, type FormPair, type RecordForm } from "./recordForm";

/** A highlight of the record: `field` is the part it belongs to ("quantity", "other:<id>", "ref:<id>"). */
export interface RecordMark extends PageMark {
  field: string;
  kind: "record" | "reference";
}

const FIELD_OF_OTHER: Record<string, string> = { heat_content: "heat_content", distance: "distance", vehicle_type: "vehicle_type", model_year: "model_year" };

function placeOf(location: RecordLocation, text: string): Pick<PageMark, "span" | "anchor" | "rawText"> {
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

export function recordMarks(form: RecordForm, fields: RecordFields, readings: ReviewValue[], accepted: boolean): RecordMark[] {
  const reviewState = accepted ? "accepted" : "to_review";
  const out: RecordMark[] = [];
  const add = (field: string, part: string, text: string, location: RecordLocation | null, from: string[], kind: RecordMark["kind"], only?: (v: ReviewValue) => boolean) => {
    const label = `${partLabel(field, form, fields)}: ${text}`;
    const common = { field, kind, label, reviewState } as const;
    if (location) {
      out.push({ ...common, id: `${field}|${part}`, ...placeOf(location, text) });
      return;
    }
    // The read's own highlight. A total is read in several places: each is shown.
    const read = readings.filter((v) => from.includes(v.methodologyFieldId ?? "") && !v.missing && (v.span || v.anchor));
    const mine = only ? read.filter(only) : read;
    (mine.length ? mine : read).forEach((v, i) => out.push({ ...common, id: `${field}|${part}|${i}`, span: v.span ?? null, anchor: v.anchor ?? null, rawText: v.rawText ?? null }));
  };
  const pair = (field: string, p: FormPair, numberFrom: string[], unitFrom: string[]) => {
    const text = [p.number, p.unit].filter(Boolean).join(" ");
    add(field, "number", text, p.numberLocation, numberFrom, "record");
    add(field, "unit", text, p.unitLocation, unitFrom, "record");
  };
  if (fields.level2) add("fuel", "value", form.level2, form.level2Location, ["fuel_type"], "record");
  if (form.dateKind === "period") add("period", "value", `${form.start} – ${form.end}`, form.periodLocation, ["service_period_start", "service_period_end"], "record");
  else add("period", "value", form.date, form.dateLocation, ["transaction_date"], "record");
  pair("quantity", form.quantity, ["activity_quantity"], ["activity_unit"]);
  if (form.second) pair("quantity_second", form.second, ["alternate_quantity"], []);
  for (const o of form.others) {
    const from = FIELD_OF_OTHER[o.type] ? [FIELD_OF_OTHER[o.type]] : [];
    if (HAS_UNIT.has(o.type)) pair(`other:${o.id}`, o, from, []);
    else add(`other:${o.id}`, "value", o.value, o.location, from, "record");
  }
  for (const r of form.references) {
    // "ref-meter_number", and "ref-meter_number-r2" for a further one the read found.
    const from = /^ref-(.+?)(?:-r\d+)?$/.exec(r.id)?.[1];
    add(`ref:${r.id}`, "value", r.value, r.location, from ? [from] : [], "reference", (v) => norm(v.value) === norm(r.value));
  }
  return out;
}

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
    const other = form.others.find((o) => partLabel(`other:${o.id}`, form, fields) === name);
    return other ? `other:${other.id}` : null;
  }
  const value = readings.find((v) => v.id === valueId);
  return value ? fieldOfReading(value, form, fields) : null;
}

/** The part of the record that holds a value the read made, or null when the record has no box for it. */
export function fieldOfReading(value: ReviewValue, form: RecordForm, fields: RecordFields): string | null {
  const field = value.methodologyFieldId ?? "";
  if (field === "fuel_type") return fields.level2 ? "fuel" : null;
  if (["service_period_start", "service_period_end", "transaction_date"].includes(field)) return "period";
  if (field === "activity_quantity" || field === "activity_unit") return "quantity";
  if (field === "alternate_quantity") return form.second ? "quantity_second" : null;
  const other = form.others.find((o) => FIELD_OF_OTHER[o.type] === field);
  if (other) return `other:${other.id}`;
  // "ref-meter_number", and "ref-meter_number-r2" for a further one the read found: the one that holds this value.
  const own = form.references.filter((r) => r.id === `ref-${field}` || r.id.startsWith(`ref-${field}-r`));
  const ref = own.find((r) => norm(r.value) === norm(value.value)) ?? own[0];
  return ref ? `ref:${ref.id}` : null;
}
