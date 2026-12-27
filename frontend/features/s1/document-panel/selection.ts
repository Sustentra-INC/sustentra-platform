/** Text (or a box) the reviewer selected on the document, and what picking an item in the toolbar does with it. Pure. */
import type { AddValueOption, RecordLocation } from "./recordClient";
import { datesIn, emptyPair, HAS_OWN_LABEL, HAS_UNIT, newId, showDate, type RecordForm } from "./recordForm";

export interface DocumentSelection {
  /** The selected words; empty for a box drawn where the page has no text (a scan). */
  text: string;
  location: RecordLocation;
  /** Where the selection is on the screen now, for the toolbar. */
  rect: () => { left: number; top: number; bottom: number } | null;
}

export type PairPart = "number" | "unit";

/** What the toolbar's items name. */
export type SelectionTarget =
  | { do: "replace"; field: string; part?: PairPart }
  | { do: "add"; type: AddValueOption["type"]; label: string; part?: PairPart }
  | { do: "new_reference" };

const clean = (text: string) => text.replace(/\s+/g, " ").trim();
const LEADING_NUMBER = /^((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*([^\d\s].*)?$/;

/** The number (or the unit) of a selection such as "5,130 therms"; any other text comes as it is, for the reviewer to see. */
export function pairPartOf(text: string, part: PairPart): string {
  const words = clean(text);
  const m = LEADING_NUMBER.exec(words);
  if (!m) return words;
  if (part === "number") return m[1];
  return m[2] ? m[2].trim() : words;
}

/** The record with the selection put in, and the part it went to (to circle and focus). */
export function applySelection(form: RecordForm, target: SelectionTarget, selection: DocumentSelection): { form: RecordForm; field: string } {
  const text = clean(selection.text);
  const { location } = selection;
  // A box with no text under it links the place; what the field holds stays for the reviewer to type.
  const put = (was: string, next: string) => (text ? next : was);
  const fill = <T extends { number: string; unit: string }>(pair: T, part: PairPart): T =>
    part === "number"
      ? { ...pair, number: put(pair.number, pairPartOf(text, "number")), numberLocation: location }
      : { ...pair, unit: put(pair.unit, pairPartOf(text, "unit")), unitLocation: location };

  if (target.do === "new_reference") {
    const id = newId("r");
    return { form: { ...form, references: [...form.references, { id, label: "", value: text, location }] }, field: `ref:${id}` };
  }
  if (target.do === "add") {
    if (target.type === "quantity_second") return { form: { ...form, second: fill(form.second ?? emptyPair(), target.part ?? "number") }, field: "quantity_second" };
    const id = newId("v");
    const blank = { ...emptyPair(), id, type: target.type, label: HAS_OWN_LABEL.has(target.type) ? "" : target.label, value: "", location: null };
    const item = HAS_UNIT.has(target.type) ? fill(blank, target.part ?? "number") : { ...blank, value: text, location };
    return { form: { ...form, others: [...form.others, item] }, field: `other:${id}` };
  }
  const { field, part } = target;
  if (field === "fuel") return { form: { ...form, level2: put(form.level2, text), level2Location: location }, field };
  if (field === "period") {
    const dates = datesIn(text);
    if (dates.length >= 2) return { form: { ...form, dateKind: "period", start: showDate(dates[0]), end: showDate(dates[1]), periodLocation: location }, field };
    if (!text) return { form: form.dateKind === "period" ? { ...form, periodLocation: location } : { ...form, dateLocation: location }, field };
    return { form: { ...form, dateKind: "date", date: dates.length ? showDate(dates[0]) : text, dateLocation: location }, field };
  }
  if (field === "quantity") return { form: { ...form, quantity: fill(form.quantity, part ?? "number") }, field };
  if (field === "quantity_second") return { form: { ...form, second: fill(form.second ?? emptyPair(), part ?? "number") }, field };
  if (field.startsWith("ref:")) {
    return { form: { ...form, references: form.references.map((r) => (`ref:${r.id}` === field ? { ...r, value: put(r.value, text), location } : r)) }, field };
  }
  return {
    form: {
      ...form,
      others: form.others.map((o) => (`other:${o.id}` !== field ? o : HAS_UNIT.has(o.type) ? fill(o, part ?? "number") : { ...o, value: put(o.value, text), location })),
    },
    field,
  };
}

/** The options "Add a value" and the toolbar's Add offer now: one that can be on the record once goes when it is. */
export function addable(options: AddValueOption[], form: RecordForm): AddValueOption[] {
  return options.filter((o) => {
    if (o.type === "quantity_second") return form.second === null;
    return HAS_OWN_LABEL.has(o.type) || !form.others.some((x) => x.type === o.type);
  });
}

