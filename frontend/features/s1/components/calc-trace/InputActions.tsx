"use client";

import { ProvenanceLabel } from "../ProvenanceLabel";
import { useContext, useRef, useState, type ReactNode } from "react";

import { decideInput, type InputDecisionBody, type TraceInput, type TraceInputRow, type TraceSide } from "../../api/calcTrace";
import { ActionMenu, type ActionMenuEntry } from "../ActionMenu";
import { NotAppliedNote, useNotApplied } from "./NotApplied";
import { PartlySaved, ReasonRow, SuggestionChip, useTraceActions } from "./TraceActions";
import { EditModeContext, ValueEditContext } from "./panelEditing";
import { prettyUnit } from "./format";

/**
 * The decision state and the actions of a recomputed input's cell: a quiet check when accepted, an "Edited"
 * mark with who edited it, the automatic value struck through when rejected, and a "⋯" menu with the moves
 * the server allows from that state (Accept a suggestion, Edit, Reject, Revert). Edit keeps the unit fixed
 * and asks for a reason, as Methodology review's Reject does. The stationary panel has no Reject, and from its Step 2 on
 * the value itself opens the field (`EditModeContext`).
 */

type Mode = "edit" | "reject" | "accept" | null;

const PLAIN = /^-?(\d+(\.\d+)?|\.\d+)$/;
const GROUPED = /^-?\d{1,3}(,\d{3})+(\.\d+)?$/;

/** A number as typed: a plain number or valid thousands grouping. "1,5" is ambiguous (a decimal comma?) and refused. */
export function parseEntered(text: string): { value: number } | { error: string } {
  const t = text.trim();
  if (!t) return { error: "" };
  if (PLAIN.test(t)) return { value: Number(t) };
  if (GROUPED.test(t)) return { value: Number(t.replace(/,/g, "")) };
  return { error: t.includes(",") ? "Use a point for decimals" : "Enter a number" };
}

/** Numeric when any side holds a number or the trace gives a unit: an input with no value yet stays a number. */
function isNumeric(sides: (TraceSide | undefined)[]): boolean {
  return sides.some((s) => typeof s?.value === "number" || Boolean(s?.unit));
}
const unitOf = (sides: (TraceSide | undefined)[]): string | undefined => sides.find((s) => s?.unit)?.unit || undefined;

export function InputActions({
  input,
  row,
  children,
  onOpenDocument,
  forSide = "recomputed",
  repeated = false,
  afterEdit,
  editInMenu = false,
  printed,
}: {
  /** The value as the document prints it, when the line is worked in another unit: what is shown is what is edited. */
  printed?: { value: number; unit: string; unitId: string };
  input: TraceInput;
  /** "company": the company's own value (only its grid region), entered by a reviewer. It is never an operand, so no Accept, Reject or decidable check. */
  forSide?: "company" | "recomputed";
  /** One record of a summed input: decided on its own, and decidable exactly when its input is. */
  row?: TraceInputRow;
  /** The same input is drawn more than once (the share, once per gas): its mark and its note are said on the first only. */
  repeated?: boolean;
  /** Runs once the value is saved, as part of the same save (an equation that waited for it). `failed`: what is said when only this part was not saved. */
  afterEdit?: { run: (reason: string) => Promise<unknown>; failed: string };
  /** The value is not a number to click (Step 2's dropdown): Edit stays in the menu, so a factor can be typed. */
  editInMenu?: boolean;
  /** The cell's value, drawn by the panel. */
  children: ReactNode;
  onOpenDocument?: (documentId: string, valueId?: string) => void;
}) {
  const actions = useTraceActions();
  const editMode = useContext(EditModeContext);
  const trigger = useRef<HTMLButtonElement>(null);
  const form = useRef<HTMLFormElement>(null);
  const [mode, setMode] = useState<Mode>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [value, setValue] = useState("");
  const company = forSide === "company";
  const side = company ? input.company : row ? row.recomputed : input.recomputed;
  const targetId = row ? `${input.id}/${row.id}` : input.id;
  const label = company ? `${input.label} (company)` : row ? `${input.label} · ${row.label}` : input.label;
  const sides = [side, row?.company, input.recomputed, input.company];
  const notApplied = useNotApplied("input", targetId);
  const decision = side?.decision && side.decision.status !== "pending" ? side.decision : null;
  const status = decision?.status ?? null;
  const rawUnit = printed?.unitId ?? unitOf(sides);
  // A GWP has no unit on the panel (Claire's sheet, E22: N/A); the request still carries it.
  const unit = rawUnit && !input.id.startsWith("gwp.") ? prettyUnit(printed?.unit ?? rawUnit) : "";
  const numeric = isNumeric(sides);

  // A typed factor or GWP that is not in use (another source or set is picked): the value shown is not the reviewer's, and
  // the note names the one typed.
  const unused = notApplied.some((e) => e.entered);
  const mark = decision && !repeated && !unused ? (
    <span className="s1-cp-mark s1-cp-mark--word" tabIndex={0}>
      <ProvenanceLabel
        compact
        source="human"
        action={status === "edited" ? "edited" : status === "rejected" ? "rejected" : "accepted"}
        by={decision.by}
        at={decision.at}
        detail={decision.reason || undefined}
      />
    </span>
  ) : null;

  // Only the trace's own word decides whether a reviewer can act: `decidable` is true. Otherwise the value says why not.
  const decidable = input.decidable === true;
  const cell = (
    <span className="s1-cp-decided" title={!decidable && input.why_not ? `Can't be changed: ${input.why_not}` : undefined}>
      <span className={status === "rejected" ? "is-rejected" : undefined}>{children}</span>
      {mark}
    </span>
  );
  const note = repeated ? null : <NotAppliedNote entries={notApplied} />;
  if (!actions || !side || (!company && !decidable)) return <>{cell}{note}</>;

  const post = (body: InputDecisionBody, entered?: string, then?: () => Promise<unknown>) =>
    actions.act(
      async () => {
        await decideInput(actions.engagementId, actions.lineKey, targetId, forSide, body);
        try {
          await then?.();
        } catch (error) {
          throw new PartlySaved(`${label} was saved. ${afterEdit?.failed ?? ""}`.trim(), error);
        }
      },
      { inline: true, entered },
    );
  const close = () => {
    setMode(null);
    setValue("");
    trigger.current?.focus(); // the keyboard goes back to the value it opened from
  };
  const direct = async (body: InputDecisionBody) => {
    // Revert has no field to show a refusal in: the panel's notice says it.
    await actions.act(() => decideInput(actions.engagementId, actions.lineKey, targetId, forSide, body));
  };
  const suggestion = side.suggestion && !decision ? side.suggestion : null;
  // A Step 1 record is shown as its operator and its size, so its size is what is typed: a "−" record stays subtracted.
  const operator = company ? undefined : row?.operator;
  const current = printed?.value ?? side.value;
  const opened = operator && typeof current === "number" ? Math.abs(current) : current;
  const byClick = editMode === "click" && !company;
  const startEdit = () => {
    if (actions.busy || mode === "edit") return;
    setValue(opened === null || opened === undefined ? "" : String(opened));
    setMode("edit");
  };
  const entries: ActionMenuEntry[] = [
    ...(suggestion ? [{ label: "Accept suggestion", disabled: actions.busy, action: () => setMode("accept") }] : []),
    ...(byClick && !editInMenu ? [] : [{ label: "Edit", disabled: actions.busy, action: startEdit }]),
    ...(!decision && !company && editMode === "menu" ? [{ label: "Reject", disabled: actions.busy, action: () => setMode("reject") }] : []),
    ...(decision ? [{ label: "Revert", disabled: actions.busy, action: () => void direct({ action: "revert" }) }] : []),
  ];

  const entered = numeric ? parseEntered(value) : null;
  const parsed = entered && "value" in entered ? entered.value : NaN;
  const signed = operator === "−" ? -Math.abs(parsed) : parsed;
  // On the stationary panel only one record can be negative; every other value is 0 (a share) or more.
  const negative = numeric && parsed < 0 && editMode !== "menu" && !row && !company;
  const valueOk = numeric ? Number.isFinite(parsed) && !negative : value.trim() !== "";
  // The heat content's box is too narrow to read its hint inside the reason field: it wraps on its own line instead.
  const hint = !company && input.id.split("#")[0] === "hhv" ? input.source_hint : null;
  const valueError = entered && "error" in entered ? entered.error : negative ? "Enter a number that is not negative" : "";

  return (
    <>
      <span className="s1-cp-actioncell">
        {byClick ? <ValueEditContext.Provider value={{ label, editing: mode === "edit", open: startEdit, form, attach: (button) => { trigger.current = button; } }}>{cell}</ValueEditContext.Provider> : cell}
        {entries.length ? <ActionMenu label={`Actions for ${label}`} entries={entries} isOpen={menuOpen} onOpenChange={setMenuOpen} /> : null}
      </span>
      {note}
      {mode === "edit" ? (
        <ReasonRow
          label={`Reason: ${label}`}
          placeholder={company ? "Where does the company state this?" : hint ? "Its source" : input.source_hint ? `Its source (${input.source_hint})` : input.kind === "reviewer_entered" ? "Its source (document, page or record)" : "Why is this value changed?"}
          submitLabel="Save"
          validate={() => valueOk}
          form={form}
          onCancel={close}
          onSubmit={async (reason) => {
            const message = await post({ action: "edit", value: numeric ? signed : value.trim(), ...(rawUnit ? { unit: rawUnit } : {}), reason }, value.trim(), afterEdit && (() => afterEdit.run(reason)));
            if (!message) close();
            return message;
          }}
        >
          <span className="s1-cp-valuefield">
            <input
              className="s1-input"
              aria-label={`Value: ${label}`}
              inputMode={numeric ? "decimal" : undefined}
              value={value}
              onChange={(e) => setValue(e.target.value)}
              autoFocus
            />
            {unit ? <span className="s1-muted">{unit}</span> : null}
            {valueError ? (
              <span className="s1-cp-reason__error" role="alert">
                {valueError}
              </span>
            ) : null}
          </span>
          {hint ? <span className="s1-cp-sourcehint s1-muted">{hint}</span> : null}
        </ReasonRow>
      ) : null}
      {mode === "reject" ? (
        <ReasonRow
          label={`Reason: ${label}`}
          placeholder="Why is this wrong?"
          submitLabel="Reject"
          onCancel={close}
          onSubmit={async (reason) => {
            const message = await post({ action: "reject", reason });
            if (!message) close();
            return message;
          }}
        />
      ) : null}
      {mode === "accept" && suggestion ? (
        <span className="s1-cp-reason">
          <SuggestionChip suggestion={suggestion} onOpenDocument={onOpenDocument} />
          <span>
            {String(suggestion.value)}
            {suggestion.unit ? ` ${prettyUnit(suggestion.unit)}` : ""}
          </span>
          <span className="s1-mr-actions">
            <button
              type="button"
              className="s1-button s1-button--compact s1-button--pri"
              disabled={actions.busy}
              onClick={async () => {
                const message = await post({ action: "accept" });
                if (!message) close();
              }}
            >
              Accept
            </button>
            <button type="button" className="s1-button s1-button--compact" onClick={close}>
              Cancel
            </button>
          </span>
        </span>
      ) : null}
    </>
  );
}
