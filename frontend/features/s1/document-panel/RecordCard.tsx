"use client";

import { Redo2, Undo2 } from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { Dropdown } from "../components/Dropdown";
import { formatStampTime, stampInitials } from "./stamp";
import { emptyPair, HAS_OWN_LABEL, HAS_UNIT, LIMITS, newId, readDate, showDate, type FormOther, type FormPair, type RecordForm, withDateKind } from "./recordForm";
import type { AddValueOption, RecordAnswer, RecordFields } from "./recordClient";
import { addable } from "./selection";
import { standardUnit, suggestedUnit, type UnitKind } from "./unitWords";
import { FieldNotes, ReferenceNotes, TopNotes } from "./notes";
import type { DocumentRecordState, RecordNotice } from "./useDocumentRecord";
import { Initials } from "../components/Initials";

/**
 * The right side of the panel: the Record and Reference information boxes with one Accept (Claire's "document review"
 * sheet, rows 11 to 29). Every label is the sheet's.
 */
export function RecordCard({
  state,
  selected,
  onSelect,
  onAddToRequest,
  readOnly = false,
  focus,
}: {
  state: DocumentRecordState;
  /** The field whose highlight is circled on the document. */
  selected: string | null;
  onSelect: (field: string) => void;
  onAddToRequest?: () => void;
  /** The person can look but not change (staff, a document set aside). */
  readOnly?: boolean;
  /** Puts the cursor in this field: one just filled or picked on the document. A new object asks again. */
  focus?: { field: string } | null;
}) {
  const card = useRef<HTMLElement>(null);
  const { form, answer, change } = state;

  // A field added or deleted moves the cursor on the next draw, when the new boxes are there.
  const next = useRef<string | null>(null);
  const focusNext = (selector: string) => {
    next.current = selector;
  };
  useEffect(() => {
    if (!next.current) return;
    card.current?.querySelector<HTMLElement>(next.current)?.focus();
    next.current = null;
  });
  useEffect(() => {
    if (!focus) return;
    const at = card.current?.querySelector<HTMLElement>(`[data-field="${CSS.escape(focus.field)}"]`);
    at?.scrollIntoView?.({ block: "nearest" });
    // The first empty box, so a new pair's label is typed next; else the first one.
    const boxes = Array.from(at?.querySelectorAll<HTMLInputElement>("input, textarea") ?? []);
    (boxes.find((b) => !b.value) ?? boxes[0])?.focus({ preventScroll: true });
  }, [focus]);

  // A document that has only a distance shows only that (sheet, Mobile Combustion: "show whichever the document has"); its
  // quantity is then one of the values to add.
  const distanceOnly = Boolean(form && !form.quantity.number.trim() && !form.quantity.unit.trim() && form.others.some((o) => o.type === "distance"));
  const [quantityOpen, setQuantityOpen] = useState(!distanceOnly);
  if (!quantityOpen && !distanceOnly) setQuantityOpen(true);

  if (!form || !answer) return null;
  const { fields } = answer;
  const { accepted } = state;

  async function accept() {
    await state.accept();
    window.requestAnimationFrame(() => card.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus());
  }

  function onKeyDown(e: KeyboardEvent) {
    if (!(e.metaKey || e.ctrlKey) || e.altKey || readOnly) return;
    const key = e.key.toLowerCase();
    if (key !== "z" && key !== "y") return;
    e.preventDefault();
    if (key === "y" || e.shiftKey) state.redo();
    else state.undo();
  }

  return (
    <aside ref={card} className={`s1-dp-card${accepted ? " is-accepted" : ""}`} aria-label="Record review" onKeyDown={onKeyDown}>
      <div className="s1-dp-card__top">
        <div className="s1-dp-card__actions">
          <button className="s1-button s1-button--icon" type="button" aria-label="Undo" title="Undo" disabled={!state.canUndo || readOnly} onClick={state.undo}>
            <Undo2 size={16} aria-hidden />
          </button>
          <button className="s1-button s1-button--icon" type="button" aria-label="Redo" title="Redo" disabled={!state.canRedo || readOnly} onClick={state.redo}>
            <Redo2 size={16} aria-hidden />
          </button>
          <span className="s1-dp-card__gap" />
          {onAddToRequest ? (
            <button className="s1-button" type="button" onClick={onAddToRequest}>
              Add to request
            </button>
          ) : null}
          {accepted || state.canUndoAccept ? (
            <button className="s1-button" type="button" disabled={state.acting || readOnly} onClick={() => void state.undoAccept()}>
              Undo accept
            </button>
          ) : null}
          {accepted ? null : (
            <button className="s1-button s1-button--pri" type="button" disabled={state.acting || readOnly} onClick={() => void accept()}>
              Accept
            </button>
          )}
        </div>
        <div aria-live="polite">
          {accepted ? (
            <p className="s1-dp-stamp">
              Accepted by <Initials name={accepted.by}>{accepted.initials || stampInitials(accepted.by)}</Initials> · {formatStampTime(accepted.at)}
            </p>
          ) : null}
        </div>
        <Notice state={state} />
      </div>

      <section className="s1-dp-box s1-dp-box--record" aria-label="Record">
        <h3>Record</h3>
        <TopNotes />
        {fields.level2 ? (
          <div data-field="fuel" className={`s1-dp-field${selected === "fuel" ? " is-sel" : ""}`}>
            <Box id="fuel" label="Level 2" value={form.level2} state={state} readOnly={readOnly} maxLength={LIMITS.text}
              onFocus={() => onSelect("fuel")} onChange={(level2) => change((f) => ({ ...f, level2 }), "fuel")} />
            <FieldNotes field="fuel" />
          </div>
        ) : null}
        <PeriodField state={state} form={form} selected={selected === "period"} readOnly={readOnly} onSelect={() => onSelect("period")} />
        {quantityOpen ? (
          <PairField name="quantity" label={fields.quantity_label} pair={form.quantity} state={state} readOnly={readOnly} selected={selected === "quantity"}
            note={answer.quantity_gap && !form.quantity.number.trim() ? QUANTITY_GAP[answer.quantity_gap] : undefined}
            onSelect={() => onSelect("quantity")} onChange={(patch, key) => change((f) => ({ ...f, quantity: { ...f.quantity, ...patch } }), key)} />
        ) : null}
        {form.second ? (
          <PairField name="quantity_second" label={fields.quantity_second_label} pair={form.second} state={state} readOnly={readOnly} selected={selected === "quantity_second"}
            onSelect={() => onSelect("quantity_second")}
            onChange={(patch, key) => change((f) => (f.second ? { ...f, second: { ...f.second, ...patch } } : f), key)}
            onDelete={() => {
              focusNext(ADD_A_VALUE);
              change((f) => ({ ...f, second: null }));
            }} />
        ) : null}
        {form.others.map((o) => (
          <OtherField key={o.id} other={o} state={state} readOnly={readOnly} selected={selected === `other:${o.id}`} onSelect={() => onSelect(`other:${o.id}`)}
            onDelete={() => {
              focusNext(ADD_A_VALUE);
              change((f) => ({ ...f, others: f.others.filter((x) => x.id !== o.id) }));
            }} />
        ))}
        {readOnly ? null : <AddAValue fields={fields} form={form} withQuantity={!quantityOpen} onAdd={(option) => {
          if (option === "quantity") {
            focusNext('[data-field="quantity"] input');
            setQuantityOpen(true);
            return;
          }
          const id = newId("v");
          focusNext(option.type === "quantity_second" ? '[data-field="quantity_second"] input' : `[data-field="other:${id}"] input`);
          change((f) =>
            option.type === "quantity_second"
              ? { ...f, second: emptyPair() }
              : { ...f, others: [...f.others, { ...emptyPair(), id, type: option.type, label: HAS_OWN_LABEL.has(option.type) ? "" : option.label, value: "", location: null }] }
          );
        }} />}
        {form.description === null ? (
          readOnly ? null : (
            <button className="s1-dp-add" type="button" data-add="description" onClick={() => {
              focusNext('[data-field="description"] textarea');
              change((f) => ({ ...f, description: "" }));
            }}>
              + Add a description to this document
            </button>
          )
        ) : (
          <Field name="description" label="Description (optional)" selected={false} deleteLabel="Delete description" onDelete={readOnly ? undefined : () => {
            focusNext('[data-add="description"]');
            change((f) => ({ ...f, description: null }));
          }}>
            {(labelId) => (
              <textarea className="s1-textarea s1-dp-textarea" rows={3} aria-labelledby={labelId} readOnly={readOnly} maxLength={LIMITS.description} value={form.description ?? ""}
                onChange={(e) => {
                  const description = e.target.value;
                  change((f) => ({ ...f, description }), "description");
                }} />
            )}
          </Field>
        )}
      </section>

      <section className="s1-dp-box" aria-label="Reference information">
        <h3>Reference information</h3>
        {form.references.map((r) => {
          const own = !r.id.startsWith("ref-");
          const key = `reference.${r.id}`;
          const set = (patch: Partial<typeof r>, step: string) => change((f) => ({ ...f, references: f.references.map((x) => (x.id === r.id ? { ...x, ...patch } : x)) }), step);
          return (
            <div key={r.id} data-field={`ref:${r.id}`} className={`s1-dp-field${selected === `ref:${r.id}` ? " is-sel" : ""}`}>
              <div className="s1-dp-field__head">
                {own ? (
                  <Box id={`${key}.label`} label="Reference label" placeholder="Label" value={r.label} state={state} readOnly={readOnly} maxLength={LIMITS.text}
                    onFocus={() => onSelect(`ref:${r.id}`)} onChange={(label) => set({ label }, `${key}.label`)} />
                ) : (
                  <span className="s1-dp-label">{r.label}</span>
                )}
              </div>
              <Box id={`${key}.value`} label={r.label || "Reference value"} placeholder="Value" value={r.value} state={state} readOnly={readOnly} maxLength={LIMITS.text}
                onFocus={() => onSelect(`ref:${r.id}`)} onChange={(value) => set({ value }, `${key}.value`)} />
              <FieldNotes field={`ref:${r.id}`} />
              {readOnly ? null : (
                <Delete label={`Delete ${r.label || "this reference"}`} onClick={() => {
                  focusNext('[data-add="reference"]');
                  change((f) => ({ ...f, references: f.references.filter((x) => x.id !== r.id) }));
                }} />
              )}
            </div>
          );
        })}
        <ReferenceNotes />
        {readOnly ? null : (
          <button className="s1-dp-add s1-dp-add--plain" type="button" data-add="reference" onClick={() => {
            const id = newId("r");
            focusNext(`[data-field="ref:${id}"] input`);
            change((f) => ({ ...f, references: [...f.references, { id, label: "", value: "", location: null }] }));
          }}>
            + Add reference information
          </button>
        )}
      </section>
    </aside>
  );
}

/** Why the total of a document's records is empty. */
const QUANTITY_GAP: Record<NonNullable<RecordAnswer["quantity_gap"]>, string> = {
  units_differ: "Not added up: the records have different units.",
  unit_missing: "Not added up: a record has no unit.",
  number_missing: "Not added up: a record has no quantity.",
};

const ADD_A_VALUE = "[data-add='value'] button";

/* ------------------------------------- what went wrong, or changed ------------------------------------- */

function noticeText(notice: RecordNotice): ReactNode {
  const now = notice.changes.map((c) => (c.now ? `${c.label} is now ${c.now}` : `${c.label} was removed`)).join("; ");
  if (notice.kind === "changed") return now ? `The document changed: ${now}.` : "The document changed. Check the record, then accept it again.";
  const by = notice.acceptedBy;
  if (!by) return `The record changed before your changes were saved: ${now}.`;
  return (
    <>
      The record changed before your changes were saved: accepted by <Initials name={by.by}>{by.initials || stampInitials(by.by)}</Initials> · {formatStampTime(by.at)}
      {now ? `; ${now}` : ""}.
    </>
  );
}

function Notice({ state }: { state: DocumentRecordState }) {
  const { notice } = state;
  return (
    <>
      {notice ? (
        <div className="s1-dp-notice" role="alert">
          <p>{noticeText(notice)}</p>
          <div className="s1-dp-notice__actions">
            {notice.kind === "conflict" ? (
              <>
                <button className="s1-button s1-button--compact" type="button" onClick={state.keepMine}>
                  Keep my changes
                </button>
                <button className="s1-button s1-button--compact" type="button" onClick={state.takeTheirs}>
                  Use the changed record
                </button>
              </>
            ) : (
              <button className="s1-linklike" type="button" onClick={state.dismissNotice}>
                Dismiss
              </button>
            )}
          </div>
        </div>
      ) : null}
      {state.save === "failed" && state.invalidText ? (
        <p className="s1-field-error" role="alert">
          Not saved. {state.invalidText}
        </p>
      ) : null}
      {state.save === "failed" && state.saveProblem ? (
        <p className="s1-field-error" role="alert">
          Not saved: {state.saveProblem}{" "}
          <button className="s1-linklike" type="button" onClick={() => void state.flush()}>
            Retry
          </button>
        </p>
      ) : null}
      {state.actProblem ? (
        <p className="s1-field-error" role="alert">
          {state.actProblem}
        </p>
      ) : null}
    </>
  );
}

/* ------------------------------------- the fields ------------------------------------- */

function Delete({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button className="s1-dp-del" type="button" aria-label={label} onClick={onClick}>
      <span aria-hidden>×</span>
    </button>
  );
}

/** One text box. Empty and required shows red once Accept was refused; what cannot be saved says what it takes. */
export function Box({
  id,
  label,
  value,
  state,
  readOnly,
  onChange,
  onFocus,
  onBlur,
  placeholder,
  maxLength,
  className = "",
}: {
  /** The field's name in the record ("quantity.number"). */
  id: string;
  label: string;
  value: string;
  state: DocumentRecordState;
  readOnly: boolean;
  onChange: (value: string) => void;
  onFocus?: () => void;
  onBlur?: () => void;
  placeholder?: string;
  maxLength?: number;
  className?: string;
}) {
  const errorId = useId();
  const missing = state.missing.has(id);
  const invalid = state.invalid.get(id);
  // Leaving the window blurs a box that stays the active one; its focus on the way back is not the reviewer asking.
  const windowLeft = useRef(false);
  // The press that gives the box the cursor asks once, not again as a click.
  const asked = useRef(false);
  return (
    <span className={`s1-dp-boxwrap ${className}`}>
      <input
        className={`s1-input s1-dp-input${missing || invalid ? " is-wrong" : ""}`}
        aria-label={label}
        aria-invalid={missing || invalid ? true : undefined}
        aria-describedby={missing || invalid ? errorId : undefined}
        autoComplete="off"
        value={value}
        readOnly={readOnly}
        placeholder={placeholder}
        maxLength={maxLength}
        onMouseDown={() => {
          asked.current = false;
        }}
        onFocus={() => {
          if (!windowLeft.current) {
            onFocus?.();
            asked.current = true;
          }
          windowLeft.current = false;
        }}
        onClick={() => {
          if (!asked.current) onFocus?.();
          asked.current = false;
        }}
        onBlur={(e) => {
          windowLeft.current = document.activeElement === e.currentTarget;
          asked.current = false;
          onBlur?.();
        }}
        onChange={(e) => onChange(e.target.value)}
      />
      {invalid ? (
        <span id={errorId} className="s1-field-error" role="alert">
          {invalid}
        </span>
      ) : missing ? (
        <span id={errorId} className="s1-sr-only">
          Required
        </span>
      ) : null}
    </span>
  );
}

function Field({ name, label, labelBox, selected, children, onDelete, deleteLabel, tools }: {
  name: string;
  label: string;
  /** The label is typed by the reviewer: its box takes the label's place. */
  labelBox?: ReactNode;
  selected: boolean;
  children: (labelId: string) => ReactNode;
  onDelete?: () => void;
  deleteLabel?: string;
  tools?: ReactNode;
}) {
  const labelId = useId();
  return (
    <div data-field={name} className={`s1-dp-field${selected ? " is-sel" : ""}`} role="group" aria-labelledby={labelBox ? undefined : labelId}>
      <div className="s1-dp-field__head">
        {labelBox ?? (
          <span id={labelId} className="s1-dp-label">
            {label}
          </span>
        )}
        {tools}
      </div>
      {children(labelId)}
      <FieldNotes field={name} />
      {onDelete ? <Delete label={deleteLabel ?? `Delete ${label}`} onClick={onDelete} /> : null}
    </div>
  );
}

/** Number and unit, side by side. A unit typed another way ("mmbtu") is offered in its standard spelling, and reads so once
 *  the cursor leaves it, as a date does. One nobody typed stays as the document has it. */
function PairBoxes({ name, label, pair, state, readOnly, unitKind, onSelect, onChange }: {
  /** Absent: the unit is free text ("Other (value + unit)"). */
  unitKind?: UnitKind;
  name: string;
  label: string;
  pair: FormPair;
  state: DocumentRecordState;
  readOnly: boolean;
  onSelect: () => void;
  onChange: (patch: Partial<FormPair>, key: string) => void;
}) {
  const [typing, setTyping] = useState(false);
  const units = state.answer?.fields.units;
  const offered = typing && unitKind ? suggestedUnit(units, unitKind, pair.unit) : null;
  const put = (unit: string | null) => {
    setTyping(false);
    if (unit && unit !== pair.unit) onChange({ unit }, `${name}.unit`);
  };
  return (
    <div className="s1-dp-pair">
      <Box id={`${name}.number`} label={label} value={pair.number} state={state} readOnly={readOnly} onFocus={onSelect} className="s1-dp-boxwrap--number"
        onChange={(number) => onChange({ number }, `${name}.number`)} />
      <Box id={`${name}.unit`} label={`${label} unit`} value={pair.unit} state={state} readOnly={readOnly} maxLength={LIMITS.unit} onFocus={onSelect} className="s1-dp-boxwrap--unit"
        onBlur={() => typing && put(unitKind ? standardUnit(units, unitKind, pair.unit) : null)}
        onChange={(unit) => {
          setTyping(true);
          onChange({ unit }, `${name}.unit`);
        }} />
      {offered ? (
        // The press keeps the cursor in the box, so leaving it does not take the button away first.
        <button className="s1-linklike s1-dp-pair__offer" type="button" aria-label={`Use ${offered}`} onMouseDown={(e) => e.preventDefault()} onClick={() => put(offered)}>
          {offered}
        </button>
      ) : null}
    </div>
  );
}

function PairField({ name, label, pair, selected, onDelete, note, ...rest }: {
  name: string;
  label: string;
  pair: FormPair;
  state: DocumentRecordState;
  readOnly: boolean;
  selected: boolean;
  onSelect: () => void;
  onChange: (patch: Partial<FormPair>, key: string) => void;
  onDelete?: () => void;
  /** Said under the boxes. */
  note?: string;
}) {
  return (
    <Field name={name} label={label} selected={selected} onDelete={rest.readOnly ? undefined : onDelete}>
      {() => (
        <>
          <PairBoxes name={name} label={label} pair={pair} unitKind="quantity" {...rest} />
          {note ? <div className="s1-dp-notes s1-muted">{note}</div> : null}
        </>
      )}
    </Field>
  );
}

function OtherField({ other: o, state, readOnly, selected, onSelect, onDelete }: {
  other: FormOther;
  state: DocumentRecordState;
  readOnly: boolean;
  selected: boolean;
  onSelect: () => void;
  onDelete: () => void;
}) {
  const name = `other_values.${o.id}`;
  const set = (patch: Partial<FormOther>, key: string) => state.change((f) => ({ ...f, others: f.others.map((x) => (x.id === o.id ? { ...x, ...patch } : x)) }), key);
  const label = o.label || "Value";
  return (
    <Field name={`other:${o.id}`} label={o.label} selected={selected} deleteLabel={`Delete ${o.label || "this value"}`} onDelete={readOnly ? undefined : onDelete}
      labelBox={HAS_OWN_LABEL.has(o.type) ? (
        <Box id={`${name}.label`} label="Value name" placeholder="Label" value={o.label} state={state} readOnly={readOnly} maxLength={LIMITS.text} onFocus={onSelect}
          onChange={(text) => set({ label: text }, `${name}.label`)} />
      ) : undefined}>
      {() =>
        HAS_UNIT.has(o.type) ? (
          <PairBoxes name={name} label={label} pair={o} unitKind={o.type === "heat_content" ? "heat_content" : undefined} state={state} readOnly={readOnly} onSelect={onSelect} onChange={set} />
        ) : (
          <Box id={`${name}.value`} label={label} value={o.value} state={state} readOnly={readOnly} maxLength={LIMITS.text} onFocus={onSelect}
            onChange={(value) => set({ value }, `${name}.value`)} />
        )
      }
    </Field>
  );
}

function PeriodField({ state, form, selected, readOnly, onSelect }: { state: DocumentRecordState; form: RecordForm; selected: boolean; readOnly: boolean; onSelect: () => void }) {
  const period = form.dateKind === "period";
  /** A date typed another way ("4/1/2025") reads MM/DD/YY once the cursor leaves it. */
  const tidy = (key: "start" | "end" | "date") => {
    const iso = readDate(form[key]);
    const text = showDate(iso);
    if (iso && text !== form[key]) state.change((f) => ({ ...f, [key]: text }), `date.${key}`);
  };
  const box = (key: "start" | "end" | "date", id: string, label: string) => (
    <Box id={id} label={label} placeholder="MM/DD/YY" value={form[key]} state={state} readOnly={readOnly} onFocus={onSelect} onBlur={() => tidy(key)}
      onChange={(text) => state.change((f) => ({ ...f, [key]: text }), `date.${key}`)} />
  );
  return (
    <Field name="period" label={period ? "Period" : "Date"} selected={selected}
      tools={readOnly ? null : (
        <span className="s1-dp-seg" role="group" aria-label="Period or date">
          {(["period", "date"] as const).map((kind) => (
            <button key={kind} className="s1-dp-seg__opt" type="button" aria-pressed={form.dateKind === kind} onClick={() => form.dateKind !== kind && state.change((f) => withDateKind(f, kind))}>
              {kind === "period" ? "Period" : "Date"}
            </button>
          ))}
        </span>
      )}>
      {() =>
        period ? (
          <div className="s1-dp-dates">
            {box("start", "period_start", "Start date")}
            <span className="s1-dp-dates__to">to</span>
            {box("end", "period_end", "End date")}
          </div>
        ) : (
          box("date", "date", "Date")
        )
      }
    </Field>
  );
}

function AddAValue({ fields, form, withQuantity, onAdd }: {
  fields: RecordFields;
  form: RecordForm;
  /** The document's own quantity is not on the screen, so it can be added. */
  withQuantity: boolean;
  onAdd: (option: AddValueOption | "quantity") => void;
}) {
  const labelId = useId();
  const options = addable(fields.add_a_value, form);
  return (
    <div className="s1-dp-field" data-add="value">
      <span id={labelId} className="s1-dp-label">
        Add a value
      </span>
      <Dropdown labelId={labelId} value="" placeholder="+ Choose a value to add" options={[...(withQuantity ? [{ value: "quantity", label: fields.quantity_label }] : []), ...options.map((o) => ({ value: o.type as string, label: o.label }))]}
        onChange={(type) => {
          if (type === "quantity") onAdd(type);
          const option = options.find((o) => o.type === type);
          if (option) onAdd(option);
        }} />
    </div>
  );
}
