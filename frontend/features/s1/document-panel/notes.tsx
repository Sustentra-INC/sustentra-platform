"use client";

import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { acceptAllCode, candidateIdOf, NEEDS_A_LOOK, type AcceptAllPreview } from "../api/acceptAll";
import { AiTypeNote } from "../components/AiTypeNote";
import { AiValueNote, EstimatedReadNote } from "../components/AiValueNote";
import { BLOCKED, leftFor } from "../components/ExtractionReview";
import { FoldedList } from "../components/FindingLine";
import { RereadNote } from "../components/RereadNote";
import { REJECT } from "../constants/copy";
import type { EvidenceItem } from "../types";
import type { ReviewValue } from "../types/review";
import { TWO_QUANTITIES, warningWords } from "../utils/valueWarnings";
import { fieldOfReading, indexOf } from "./highlights";
import type { RecordFields } from "./recordClient";
import { partText, readDate, sameNumber, showDate, toNumber, type RecordForm } from "./recordForm";
import { standardUnit, type UnitKind } from "./unitWords";

/**
 * What the read says about a value, under the field that holds it: the notes and warnings of the value's own card, in the
 * same words (components/AiValueNote, RereadNote, utils/valueWarnings). Each shows only while it is true of what the box
 * holds. One about a value the record has no box for is at the top of the Record box, with the value it is about.
 */

/** Said by a note of its own, so not again in the warning words. */
const HAS_A_NOTE: ReadonlySet<string> = new Set(["estimated_read", "ai_disagrees", "two_quantities", "extracted_value_changed_since_review"]);

const DATES = ["service_period_start", "service_period_end", "transaction_date"];
const plain = (text: string) => text.toLowerCase().replace(/[\s,_]+/g, " ").trim();
const shown = (v: ReviewValue) => v.asPrinted ?? { value: v.value, unit: v.unit };
const textOf = (v: ReviewValue) => {
  if (DATES.includes(v.methodologyFieldId ?? "")) return showDate(v.value) || v.value;
  const { value, unit } = shown(v);
  return [value, unit].filter(Boolean).join(" ");
};

/** What the record's box for this value holds now; null: there is no such box. */
function boxText(v: ReviewValue, field: string | null, form: RecordForm): string | null {
  switch (v.methodologyFieldId) {
    case "service_period_start":
      return form.dateKind === "period" ? form.start : form.date;
    case "service_period_end":
      return form.dateKind === "period" ? form.end : form.date;
    case "transaction_date":
      return form.dateKind === "date" ? form.date : null;
    case "activity_unit":
      return (form.secondInMain ? form.second : form.quantity)?.unit ?? null;
    case "activity_quantity":
      return (form.secondInMain ? form.second : form.quantity)?.number ?? null;
    case "alternate_quantity":
      return (form.secondInMain ? form.quantity : form.second)?.number ?? null;
    default:
      return field === null ? null : partText(field, form);
  }
}

function sameText(v: ReviewValue, value: string, box: string): boolean {
  if (DATES.includes(v.methodologyFieldId ?? "")) return (readDate(value) ?? value) === (readDate(box) ?? box);
  const [a, b] = [plain(value), plain(box)];
  // "1,284" and "1284", "1,036 Btu/scf" and "1036".
  return a === b || a.replace(/ /g, "") === b.replace(/ /g, "") || b.startsWith(`${a} `) || a.startsWith(`${b} `);
}

/** The values that can be stored in another unit than they are printed in, and the two halves of a quantity. */
const PRINTED_FIELDS: ReadonlySet<string> = new Set(["activity_quantity", "alternate_quantity", "activity_unit", "heat_content"]);

/** "therm" and "therms" are one unit. */
function sameUnit(a: string, b: string, units: RecordFields["units"], kind: UnitKind): boolean {
  const [x, y] = [a, b].map((unit) => plain(standardUnit(units, kind, unit) ?? unit).replace(/s$/, ""));
  return x === y;
}

/** What "was" says of an edited value: what the document prints, not the figure that is stored for it. null: nothing, the
 *  edit is that same value. undefined: no value was read, the reviewer entered it. */
function wasOf(v: ReviewValue, units: RecordFields["units"], readings: ReviewValue[]): string | null | undefined {
  const stored = v.originalValue;
  if (!stored) return undefined;
  const field = v.methodologyFieldId ?? "";
  if (!PRINTED_FIELDS.has(field)) return showDate(stored) || stored;
  // A heat content printed with no unit has no printed pair: its number is still the one the read kept.
  const printed = v.originalAs?.converted || field !== "heat_content" || !v.rawText || sameNumber(toNumber(v.rawText), toNumber(stored))
    ? v.originalAs ?? { value: stored, unit: "" }
    : { value: v.rawText, unit: "" };
  if (field === "activity_unit") {
    if (sameUnit(v.value, printed.value, units, "quantity")) return null;
    // The stored unit is the same quantity only with the stored number: 2,468 therms put as 2,468 MMBtu is a change.
    const restated = readings.some((q) => q.methodologyFieldId === "activity_quantity" && q.recordIndex === v.recordIndex &&
      q.reviewState === "corrected" && Boolean(q.originalValue) && sameNumber(toNumber(q.value), toNumber(q.originalValue ?? "")));
    return restated && sameUnit(v.value, stored, units, "quantity") ? null : printed.value;
  }
  const kind = field === "heat_content" ? "heat_content" : "quantity";
  const same = [printed, { value: stored, unit: v.readUnit ?? "" }].some(
    (read) => sameNumber(toNumber(v.value), toNumber(read.value)) &&
      (!v.unit || (read.unit ? sameUnit(v.unit, read.unit, units, kind) : kind === "quantity"))
  );
  if (same) return null;
  // Where only the unit was changed, the unit is what it was. Said of the number: Accept saves a unit that equals the
  // stored one as accepted, not edited, so the unit itself has no "was".
  return printed.unit && sameNumber(toNumber(v.value), toNumber(printed.value)) ? printed.unit : printed.value;
}

/** The printed unit of an accepted unit whose quantity was retyped in the stored one: Accept saves a unit that equals
 *  the stored one as accepted, so its quantity tells it changed. null: nothing to say. */
function unitWas(v: ReviewValue, units: RecordFields["units"], readings: ReviewValue[]): string | null {
  if (v.methodologyFieldId !== "activity_unit" || v.reviewState !== "accepted") return null;
  const q = readings.find((x) => x.methodologyFieldId === "activity_quantity" && x.recordIndex === v.recordIndex &&
    x.documentId === v.documentId && x.reviewState === "corrected" && Boolean(x.originalValue));
  const printed = q?.originalAs?.unit;
  if (!q || !printed || sameNumber(toNumber(q.value), toNumber(q.originalValue ?? ""))) return null;
  return sameUnit(q.unit, v.value, units, "quantity") && !sameUnit(q.unit, printed, units, "quantity") ? printed : null;
}

const onSeveral = (v: ReviewValue, readings: ReviewValue[]) => (indexOf(readings).records.get(v.methodologyFieldId ?? "") ?? 0) > 1;

/** Whether a reading can have a note at all: most of a long list has none. */
const hasNote = (v: ReviewValue) =>
  Boolean(v.missing || v.warnings?.length || v.ai || v.estimatedRead || v.rereadChanged || v.valueChangedSinceReview) ||
  v.reviewState === "corrected" || v.reviewState === "rejected";

/** Whether the box still holds what was read. Several records are added up (or listed), so their boxes hold no one read. */
function holds(v: ReviewValue, field: string | null, form: RecordForm, readings: ReviewValue[]): boolean {
  const box = boxText(v, field, form);
  if (box === null || field === "fuel") return true;
  return onSeveral(v, readings) || sameText(v, shown(v).value, box) || sameText(v, v.value, box) || Boolean(v.rawText && sameText(v, v.rawText, box));
}

interface Note {
  key: string;
  /** Drawn only when shown: a document of 1,000 records has as many notes, and five are on the screen. */
  node: () => ReactNode;
  /** The part of a field of two values it is about; none when it is said of both. */
  of?: string;
}

/** The second value of its field, or one of its two dates: the field's label does not say which is meant. */
const ONE_OF_TWO = ["service_period_start", "service_period_end"];

/** One reading's notes, or null. `key` is the same for two that say the same, so it is said once. `said`: what is already
 *  under the box (a warning's words, or a whole line), for the unit of a quantity: the two share a box and no label tells
 *  them apart, so the unit adds only what the quantity has not said. What this reading says is added to it. */
function noteOf(v: ReviewValue, field: string | null, form: RecordForm, readings: ReviewValue[], accepted: boolean, said: Set<string>, units: RecordFields["units"]): Note | null {
  const before = v.methodologyFieldId === "activity_unit" && field !== null ? new Set(said) : new Set<string>();
  /** Whether it is new under the box. */
  const unsaid = (what: string) => {
    said.add(what);
    return !before.has(what);
  };
  // The reviewer took it out of the record: what was said of it is about nothing on the screen.
  if (v.outsideRecord === "taken_out") return null;
  if (field === null && !v.outsideRecord && v.reviewState !== "rejected") return null;
  // A value that was not found has no note.
  if (v.missing) return null;
  // A value with no box is never decided itself: the document's Accept ends its warning, as it does the others'.
  const waiting = v.reviewState === "to_review" && !(accepted && v.outsideRecord);
  const box = boxText(v, field, form);
  const held = holds(v, field, form, readings);
  const parts: [string, () => ReactNode][] = [];
  {
    const words = waiting && held ? warningWords((v.warnings ?? []).filter((f) => !HAS_A_NOTE.has(f) && f !== "type_unconfirmed")).filter(unsaid) : [];
    const was = v.reviewState === "corrected" ? wasOf(v, units, readings) : unitWas(v, units, readings);
    if (was !== null)
      parts.push([`was ${was ?? ""}`, () => <div key="was" className={`s1-xr-was${was ? "" : " s1-xr-was--keyed"}`}>{was ? `was ${was}` : "entered by the reviewer"}</div>]);
    if (v.reviewState === "rejected") parts.push(["rejected", () => <div key="rejected">{REJECT.notUsed}</div>]);
    if (v.estimatedRead && held && unsaid("estimated")) parts.push(["estimated", () => <EstimatedReadNote key="estimated" value={v} />]);
    if (v.rereadChanged || v.valueChangedSinceReview) parts.push([`reread ${v.rereadChanged} ${waiting}`, () => <RereadNote key="reread" value={v} />]);
    // The AI's own reading is no news once the box holds it; two readings that differ stay in question until decided.
    const ai = v.ai && {
      ...(v.ai.suggested && held && unsaid("suggested") ? { suggested: true } : {}),
      ...(v.ai.conflict ? { conflict: true } : {}),
      ...(v.ai.disagrees && !(box !== null && sameText(v, v.ai.disagrees.value, box)) ? { disagrees: v.ai.disagrees } : {}),
    };
    if (ai && ((waiting && (ai.suggested || ai.conflict)) || ai.disagrees)) {
      parts.push([JSON.stringify([ai, v.snippet, v.page]), () => <AiValueNote key="ai" value={{ ...v, ai }} />]);
      // The other of two readings is in no box: what it reads.
      if (ai.conflict && !held) parts.push([textOf(v), () => <div key="other">{`${textOf(v)}${v.snippet ? ` · “${v.snippet}”` : ""}${v.page ? ` · page ${v.page}` : ""}`}</div>]);
    }
    if (words.length) parts.push([words.join(), () => <div key="words" className="s1-dp-note__words">{words.join(", ")}</div>]);
  }
  if (!parts.length) return null;
  // One with no box is named.
  const name = field === null ? [v.whatItIs, textOf(v)].filter(Boolean).join(": ") : null;
  return { key: [name !== null && `${v.whatItIs} ${textOf(v)}`, ...parts.map(([key]) => key)].join("|"),
    node: () => [name === null ? null : <div key="name">{name}</div>, ...parts.map(([, node]) => node())],
    ...(field !== null && ONE_OF_TWO.includes(v.methodologyFieldId ?? "") ? { of: v.whatItIs } : {}) };
}

const Notes = createContext<(field: string) => ReactNode>(() => null);

/** The notes under one field of the record. */
export function FieldNotes({ field }: { field: string }) {
  return useContext(Notes)(field);
}

const TOP = "top";
/** Other data read from the document that the record has no box for, shown under Reference information. */
const REFERENCE = "reference";
const UNDER_REFERENCE: ReadonlySet<string> = new Set(["statement_date"]);

function NoteList({ notes }: { notes: Note[] }) {
  if (!notes.length) return null;
  return (
    <div className="s1-dp-notes s1-muted">
      <FoldedList items={notes} render={(n) => <li key={n.key}>
        {n.of ? <div>{n.of}</div> : null}
        {n.node()}
      </li>} />
    </div>
  );
}

/** What the app gives the notes that is not on the readings. */
export interface NoteSources {
  /** The document's type as read, for what Sustentra's AI said about it. */
  typeItem?: Pick<EvidenceItem, "aiType" | "detectedType" | "typeConfirmed">;
  /** What the server holds back on this document, and why (the accept-all preview). */
  check?: () => Promise<AcceptAllPreview>;
  /** A bill with two quantities: the one that counts. Absent: it can only be looked at. */
  onChooseQuantity?: ChooseQuantity;
}

/** What the boxes hold of the read's first quantity and of its second, for the choice of which one counts. */
function quantityTexts(form: RecordForm): Record<"primary" | "alternate", string> {
  const [main, other] = [partText("quantity", form), partText("quantity_second", form)];
  return form.secondInMain ? { primary: other, alternate: main } : { primary: main, alternate: other };
}

export function RecordNotes({
  form,
  fields,
  readings,
  accepted,
  typeItem,
  check,
  onChooseQuantity,
  children,
}: {
  form: RecordForm;
  fields: RecordFields;
  readings: ReviewValue[];
  accepted: boolean;
  children: ReactNode;
} & NoteSources) {
  const byField = useMemo(() => {
    const out = new Map<string, Map<string, Note>>();
    const said = new Map<string, Set<string>>();
    // A quantity's unit last: it says only what the quantity has not.
    const unitLast = [...readings].sort((a, b) => Number(a.methodologyFieldId === "activity_unit") - Number(b.methodologyFieldId === "activity_unit"));
    for (const v of unitLast) {
      if (v.withdrawn || v.methodologyFieldId === "quantity_basis" || !(hasNote(v) || unitWas(v, fields.units, readings))) continue;
      const field = fieldOfReading(v, form, fields, readings);
      const under = field ?? (v.outsideRecord && UNDER_REFERENCE.has(v.methodologyFieldId ?? "") ? REFERENCE : TOP);
      const heard = said.get(under) ?? new Set<string>();
      said.set(under, heard);
      const note = noteOf(v, field, form, readings, accepted, heard, fields.units);
      if (!note) continue;
      const list = out.get(under) ?? new Map<string, Note>();
      out.set(under, list);
      const same = list.get(note.key);
      if (!same) list.set(note.key, note);
      else if (same.of !== note.of) same.of = undefined;
    }
    return out;
  }, [readings, form, fields, accepted]);
  const basis = readings.find((v) => v.methodologyFieldId === "quantity_basis" && !v.withdrawn);
  const held = useHeldBack(readings, accepted, check);

  const of = (field: string): ReactNode => {
    const list = <NoteList notes={[...(byField.get(field)?.values() ?? [])]} />;
    if (field === TOP)
      return (
        <>
          {typeItem ? <AiTypeNote item={typeItem} /> : null}
          {held ? <div className="s1-dp-notes s1-muted">{held}</div> : null}
          {list}
        </>
      );
    if (field !== "quantity_second" || !basis) return list;
    return (
      <>
        {list}
        <QuantityToCount basis={basis} counting={form.secondInMain ? "alternate" : "primary"} texts={quantityTexts(form)} open={!accepted} onChoose={onChooseQuantity} />
      </>
    );
  };
  return <Notes.Provider value={of}>{children}</Notes.Provider>;
}

/** The other data with no box of its own, at the end of the Reference information box. */
export function ReferenceNotes() {
  return <FieldNotes field={REFERENCE} />;
}

/** What is said of the whole document or of a value with no box, at the top of the Record box. */
export function TopNotes() {
  return <FieldNotes field={TOP} />;
}

/** `isOpen`: whether the buttons it was chosen with are still on the screen, to say there that it failed. */
export type ChooseQuantity = (value: ReviewValue, basis: "primary" | "alternate", isOpen: () => boolean) => Promise<void>;

/** E7: a bill that prints one usage in two quantities, and which of them counts. */
function QuantityToCount({ basis, counting, texts, open, onChoose }: {
  basis: ReviewValue;
  /** The one that counts: the main box's. The read's own default can differ (the line's company unit decides then). */
  counting: "primary" | "alternate";
  texts: Record<"primary" | "alternate", string>;
  open: boolean;
  onChoose?: ChooseQuantity;
}) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const shown = useRef(false);
  useEffect(() => {
    shown.current = true;
    return () => {
      shown.current = false;
    };
  }, []);
  const choose = async (next: "primary" | "alternate") => {
    if (!onChoose) return;
    setBusy(true);
    setProblem(null);
    try {
      await onChoose(basis, next, () => shown.current);
    } catch (error) {
      setProblem(`Not saved: ${error instanceof Error ? error.message : "Try again."}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="s1-dp-notes s1-muted">
      {open && basis.reviewState === "to_review" && basis.warnings?.includes("two_quantities") ? <div>{TWO_QUANTITIES}</div> : null}
      <div className="s1-ws-factabs" role="group" aria-label="Quantity to count">
        {(["primary", "alternate"] as const).map((one) => (
          <button key={one} type="button" className={`s1-ws-factab${counting === one ? " is-on" : ""}`} aria-pressed={counting === one}
            disabled={busy || !onChoose || counting === one} onClick={() => void choose(one)}>
            {texts[one]}
          </button>
        ))}
      </div>
      {problem ? (
        <p className="s1-field-error" role="alert">
          {problem}
        </p>
      ) : null}
    </div>
  );
}

/** Why the server holds values of this document back, where no field's own note says it: "Left for you: 6 from a read that
 *  stopped partway.", or that the document or engagement takes no Accept. */
function useHeldBack(readings: ReviewValue[], accepted: boolean, check?: () => Promise<AcceptAllPreview>): string | null {
  const [text, setText] = useState<string | null>(null);
  const asked = useMemo(() => readings.map((v) => `${v.id} ${v.value} ${v.reviewState}`).join("|"), [readings]);
  useEffect(() => {
    if (!check || accepted) return;
    let live = true;
    const values = new Map(readings.map((v) => [candidateIdOf(v), v]));
    check()
      .then((preview) => {
        const left = preview.skipped.filter(({ field, reason }) => {
          const v = values.get(field);
          if (!v || !NEEDS_A_LOOK.has(reason) || ["ai_reading", "ai_disagrees", "empty"].includes(reason)) return false;
          return reason !== "flagged" || !v.warnings?.length;
        });
        if (live) setText(left.length ? leftFor(left.map((s) => s.reason), []) : null);
      })
      .catch((error: unknown) => {
        const code = acceptAllCode(error);
        // Still being read: the panel says that itself.
        if (live) setText(code && code !== "document_processing" ? BLOCKED[code] ?? null : null);
      });
    return () => {
      live = false;
    };
    // Asked for when the values change; `check` is a new function on every render of the app.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [asked, accepted]);
  return accepted ? null : text;
}
