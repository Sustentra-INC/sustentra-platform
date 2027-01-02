"use client";

import { Fragment, useContext, useEffect, useRef, useState, type ReactNode } from "react";

import { decideChoice, decideInput, type CompanyValue, type LineDecisions, type LineTrace, type PrintedActivity, type TraceBlock, type TraceChoice, type TraceColumn, type TraceInput, type TraceInputRow, type TraceOperand, type TraceOperation, type TraceOperator } from "../../api/calcTrace";
import type { CalcLineFailedRun, CalcLineStep1Row, CalculationLine } from "../../api/recalculation";
import { NoteButton } from "../Notes";
import { currentOf, signaturesOf, signoffCode, signoffKey, signoffMessage } from "../../api/signoffs";
import { isExamined } from "../../types/verification";
import type { VerificationStore } from "../../verification/verificationStore";
import { SignOffContext, SignOffControl, followSignoffRefusal } from "../SignOff";
import { ChoicePills, type Template } from "./ChoicePills";
import { COMPANY_SOURCE_TEXT, CompanyValueControls, WorkbookReader, WorkbookReadResult } from "./CompanyWorkbook";
import { InputActions } from "./InputActions";
import { LineHistory } from "./LineHistory";
import { NotAppliedNote, NotAppliedProvider } from "./NotApplied";
import { Dropdown } from "../Dropdown";
import { ReasonRow, useTraceActions } from "./TraceActions";
import { EditModeContext, SourceBoxContext } from "./panelEditing";
import { EmptyValue, TraceSourceNote } from "./TraceSourceNote";
import { OperandValue } from "./TracePanel";
import { alignedDisplay, figureAsShown, formatNumber, operandText, periodText, prettyUnit } from "./format";

/**
 * Claire's stationary calculation panel (spec of 24 Dec 2026), drawn from a stationary line's trace: Calculation
 * method, Step 1 (period, operator, company values, recomputed), Step 2, Step 3 per gas, Results per gas, the line's
 * Total, then Accept and Notes. Every number, difference and source is the backend's (`LineTrace`); nothing is
 * calculated here.
 */

type OpenDocument = (documentId: string, valueId?: string) => void;
type Inputs = Record<string, TraceInput>;
type Side = "company" | "recomputed";

export const DASH = "—";
/** A figure the accepted source has no factor for: never 0, never a formula with the blank filled in. */
export const NOT_AVAILABLE = <span className="s1-muted">Not available</span>;
const GAS_LABEL: Record<string, string> = { CO2: "CO₂", CH4: "CH₄", N2O: "N₂O" };
/** The order of the gases in Step 3, Results and the Total (Claire's spec, PRO-108). */
export const GAS_ORDER = ["CO2", "CH4", "N2O"] as const;

/** The Calculation method box, the same on every stationary line: "Fixed value (for now)" (Claire's sheet, row 5). */
export function CalculationMethod({ aside }: { aside?: ReactNode }) {
  return (
    <Section title="Calculation method" aside={aside}>
      <span className="s1-sp-pill">EPA stationary combustion guidance (2023)</span>
      <p className="s1-sp-eqline">
        <span className="s1-sp-pick__label">Equation:</span> <span className="s1-sp-code">Emissions (mtCO₂e) = Σ per gas [ Fuel × emission factor × GWP ], equation chosen per gas</span>
      </p>
    </Section>
  );
}

/** The equations as the sheet names them (row 12). Eq3 is an option for CO₂ only. */
export const EQUATION_NAME: Record<string, string> = { eq_1: "Eq1 · Fuel × EF", eq_2: "Eq2 · Fuel × HHV × EF", eq_3: "Eq3 · Fuel × CC × 44/12" };
const equationChoice = (choice: TraceChoice, gas: string): TraceChoice => ({
  ...choice,
  options: choice.options.filter((o) => gas === "CO2" || o.id !== "eq_3" || o.id === choice.chosen).map((o) => ({ ...o, label: EQUATION_NAME[o.id] ?? o.label })),
});

/** Step 3's unit conversions (row 20): from the emission factor's mass unit to mt. */
export const MASS_CONVERSION = [
  { value: "kg", label: "kg → mt · × 0.001" },
  { value: "g", label: "g → mt · × 0.000001" },
  { value: "short_ton", label: "short tons → mt · × 0.907185" },
] as const;
type MassUnit = (typeof MASS_CONVERSION)[number]["value"];
const MASS_NAME: Record<MassUnit, string> = { kg: "kg", g: "g", short_ton: "short tons" };
export const massUnit = (unit: string | undefined): MassUnit | null => MASS_CONVERSION.find((m) => m.value === unit)?.value ?? null;

/** Step 2's units as the sheet writes them (row 10). */
const UNIT_NAME: Record<string, string> = { therm: "therms", Dth: "dekatherms", MMBtu: "mmBtu", ccf: "CCF", lb: "pounds", metric_ton: "metric tons", short_ton: "short tons" };

/** Step 2's factor in the sheet's words: "therms → mmBtu · × 0.1"; its unit is written "to/from". */
export function conversionText(operand: Pick<TraceOperand, "value" | "unit"> | undefined): string | undefined {
  if (!operand || !isNumber(operand.value) || !operand.unit) return undefined;
  const [to, from] = operand.unit.split("/");
  const factor = `× ${formatNumber(operand.value, { sig: 6 })}`;
  if (!from) return undefined;
  if ((UNIT_NAME[to] ?? to) === (UNIT_NAME[from] ?? from)) return operand.value === 1 ? `No conversion · ${factor}` : factor;
  return `${UNIT_NAME[from] ?? prettyUnit(from)} → ${UNIT_NAME[to] ?? prettyUnit(to)} · ${factor}`;
}

const isNumber = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const isSingle = (op: TraceOperation) => op.terms.length === 1 && op.terms[0].operand.column === op.result.column;
const hasValue = (op: TraceOperation | undefined) => Boolean(op) && op?.result.value !== null && op?.result.value !== undefined;
export const Missing = () => <em className="s1-sp-missing">not reported</em>;

/* ------------------------------------------ the equation grid ------------------------------------------ */

/** One column of an equation: its Company and Recomputed cells, and the operator that follows it. */
export interface Col {
  key: string;
  head: ReactNode;
  company: ReactNode;
  recomputed: ReactNode;
  /** The operator after this column; "gap" leaves a blank cell between two boxed results. */
  op?: string;
  /** A boxed result column. */
  result?: boolean;
  /** The Eq. 2 heat content, marked in amber. */
  heat?: boolean;
}

export function EquationTable({ cols, name, even = false }: { cols: Col[]; name: string; /** Equal columns, so the same table drawn once per gas lines up. */ even?: boolean }) {
  const cells = (side: Side) =>
    cols.map((c, i) => (
      <Fragment key={`${side}${i}`}>
        <td className={`s1-sp-v${c.result ? " is-result" : ""}${c.heat ? " is-heat" : ""}`}>{side === "company" ? c.company : c.recomputed}</td>
        {c.op === "gap" ? <td className="s1-sp-gap" /> : c.op ? <td className="s1-sp-op">{c.op}</td> : null}
      </Fragment>
    ));
  return (
    <div className="s1-vw-scroll">
      <table className={`s1-sp-eq${even ? " s1-sp-eq--even" : ""}`} aria-label={name}>
        <thead>
          <tr>
            <th className="s1-sp-sidecol" />
            {cols.map((c, i) => (
              <Fragment key={`${c.key}${i}`}>
                <th className={`s1-sp-h${c.result ? " is-result" : ""}${c.heat ? " is-heat" : ""}`}>{c.head}</th>
                {c.op === "gap" ? <th className="s1-sp-gap" /> : c.op ? <th className="s1-sp-op" /> : null}
              </Fragment>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr>
            <td className="s1-sp-side">Company</td>
            {cells("company")}
          </tr>
          <tr className="s1-sp-re">
            <td className="s1-sp-side">Recomputed</td>
            {cells("recomputed")}
          </tr>
        </tbody>
      </table>
    </div>
  );
}

/** Why a line whose records add up to 0 or less is in no total: the sentence the workpaper export has for it. */
export function NotCounted() {
  return (
    <p className="s1-cp-note" role="status">
      Not counted: the accepted records add up to 0 or less.
    </p>
  );
}

export function Section({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="s1-sp-sec" aria-label={title}>
      <header className="s1-sp-sec__head">
        <h4 className="s1-sp-sec__title">{title}</h4>
        <span className="s1-sp-sec__aside">{aside}</span>
      </header>
      <div className="s1-sp-sec__body">{children}</div>
    </section>
  );
}

/** The Notes icon of a box (one per box, at its top right), when the backend gives the box a thread. */
function BoxNotes({ box, name, onlyWithNotes }: { box: { notes_key?: string | null } | undefined; name: string; /** A part of a box: shown only while it holds notes, so none is lost. */ onlyWithNotes?: boolean }) {
  if (!box?.notes_key) return null;
  return <NoteButton target={{ type: "calc_box", key: box.notes_key }} name={name} onlyWithNotes={onlyWithNotes} />;
}

/* ------------------------------------------ a block as columns ------------------------------------------ */

const CARBON_RATIO = "44/12";
const HEADS: Record<string, string> = {
  activity: "Activity data (unit converted)",
  ef: "Emission factor",
  hhv: "Heat content (HHV)",
  cc: "Carbon content (CC)",
  co2_per_c: CARBON_RATIO,
  conversion: "Unit conversion",
  mass: "Mass (mt)",
  gwp: "GWP",
};

interface Ctx {
  inputs: Inputs;
  onOpenDocument?: OpenDocument;
  /** Opens the data point review of this line: the source of Step 1's recomputed records. */
  onOpenRecords?: () => void;
  /** Part of the line could not be calculated: the worked part is not compared with the company's whole figure. */
  partial?: boolean;
  /** The accepted source has no factor for (part of) the line. */
  noFactor?: boolean;
}

/** A column as its two cells are written: with the same decimals, where both hold a number in the same unit. */
function alignedColumn(column: TraceColumn | undefined, a: TraceOperand | undefined, b: TraceOperand | undefined): TraceColumn | undefined {
  if (!column || !a || !b || a.unit !== b.unit) return column;
  return { ...column, display: alignedDisplay(column.display, a.value, b.value) };
}

/** A GWP is a plain number (row 22: no unit). */
const shownOperand = (operand: TraceOperand): TraceOperand => (operand.column === "gwp" ? { ...operand, unit: undefined } : operand);

/** Step 3's Unit conversion: the option the factor's own mass unit needs. Another one would give a wrong mass, so it can't be picked. */
function MassConversion({ from, name }: { from: MassUnit; name: string }) {
  const actions = useTraceActions();
  return (
    <Dropdown
      ariaLabel={name}
      value={from}
      disabled={!actions}
      onChange={() => undefined}
      options={MASS_CONVERSION.map((m) => ({ ...m, disabled: m.value !== from, description: m.value === from ? undefined : `The emission factor starts from ${MASS_NAME[from]}` }))}
    />
  );
}

/** A working's terms as the sheet writes them, and the mass unit its Unit conversion starts from (null: shown as the trace has it). */
function termsOf(op: TraceOperation | undefined): { terms: TraceOperation["terms"]; from: MassUnit | null } {
  const terms = op?.terms ?? [];
  const unit = terms.find((t) => t.operand.column === "conversion")?.operand.unit;
  const from = massUnit(unit?.startsWith("t/") ? unit.slice(2) : unit?.endsWith("/t") ? unit.slice(0, -2) : undefined);
  // Eq3 works through kg and percent on the server; the sheet has one Unit conversion, short tons to mt.
  const viaKg = terms.some((t) => t.operand.column === "fuel_to_kg" && t.operand.unit === "kg/short_ton") && from === "kg";
  if (!viaKg) return { terms, from };
  return { terms: terms.filter((t) => t.operand.column !== "fuel_to_kg" && t.operand.column !== "percent"), from: "short_ton" };
}

/**
 * A block's working as columns: each term, then its result. A side the line has no working for is empty ("—"), except
 * for the values it does have (`known`, by column), so a line waiting for a source keeps its columns. `heads` replaces the
 * trace's column labels by key. A difference goes on the result only (the sheet's "on outputs only").
 */
function blockCols(block: TraceBlock, ctx: Ctx, heads: Record<string, string> = HEADS, known: Record<string, ReactNode> = {}): Col[] {
  const columns = new Map(block.columns.map((c) => [c.key, c]));
  const companyHasValue = hasValue(block.company);
  const head = (key: string) => heads[key] ?? columns.get(key)?.label ?? key;
  const sides = { company: termsOf(block.company), recomputed: termsOf(block.recomputed) };
  const other = (side: Side, key: string, isResult: boolean) => {
    const opposite = side === "company" ? "recomputed" : "company";
    return isResult ? block[opposite]?.result : sides[opposite].terms.find((t) => t.operand.column === key)?.operand;
  };
  const cell = (side: Side, key: string, operand: TraceOperand | undefined, isResult: boolean): ReactNode => {
    if (key === "co2_per_c") return CARBON_RATIO; // the equation's own constant, the same in both rows
    if (!operand) return side === "recomputed" ? (known[key] ?? DASH) : DASH;
    const { from } = sides[side];
    if (key === "conversion" && from) return side === "recomputed" ? <MassConversion from={from} name={`Unit conversion · ${block.label}`} /> : MASS_CONVERSION.find((m) => m.value === from)?.label;
    return (
      <OperandValue
        operand={shownOperand(operand)}
        text={key === "factor" ? conversionText(operand) : undefined}
        column={alignedColumn(columns.get(operand.column), operand, other(side, key, isResult))}
        side={side}
        inputs={ctx.inputs}
        withDifference={side === "recomputed" && companyHasValue && !ctx.partial}
        isResult={isResult}
        empty={DASH}
        onOpenDocument={ctx.onOpenDocument}
      />
    );
  };
  // The columns are the recomputed working's; the company's, where it has a term more (it used a heat content).
  const theirs = sides.company.terms.length > sides.recomputed.terms.length;
  const op = theirs ? block.company : (block.recomputed ?? block.company);
  const shape = op ? termsOf(op) : null;
  const termOf = (side: Side, key: string) => sides[side].terms.find((t) => t.operand.column === key)?.operand;
  const terms = op ? shape!.terms.map((t) => ({ key: t.operand.column, op: t.operand.column === "conversion" && shape!.from ? "×" : (t.op ?? "×") })) : block.columns.filter((c) => !c.is_result).map((c) => ({ key: c.key, op: "×" }));
  const result = op?.result.column ?? block.columns.find((c) => c.is_result)?.key;
  const out: Col[] = [];
  if (!op || !isSingle(op)) {
    terms.forEach((t, i) => {
      out.push({
        key: `${block.id}:${t.key}:${i}`,
        head: head(t.key),
        company: cell("company", t.key, termOf("company", t.key), false),
        recomputed: cell("recomputed", t.key, termOf("recomputed", t.key), false),
        op: terms[i + 1]?.op ?? "=",
        heat: t.key === "hhv",
      });
    });
  }
  if (result)
    out.push({
      key: `${block.id}:${result}`,
      head: head(result),
      company: cell("company", result, block.company?.result, true),
      recomputed: cell("recomputed", result, block.recomputed?.result, true),
      result: true,
    });
  return out;
}

/* ------------------------------------------ Step 1 ------------------------------------------ */

/** What the workbook says for a Step 1 record: the reviewer's value where one decided it, else the one read. */
function statedOf(v: CompanyValue | undefined): Pick<TraceOperand, "value" | "unit" | "source"> | null {
  const held = v?.status === "accepted" || v?.status === "edited" ? v : v?.status === "suggested" ? v.suggestion : undefined;
  return held && isNumber(held.value) ? { value: held.value, unit: held.unit ?? undefined, source: held.source } : null;
}

/** The value a record counts at: its size, the sign being its operator's (a credit of −5,000 reads − and 5,000). */
export const recordSize = (value: number | string, operator: TraceOperator | undefined) => (operator && typeof value === "number" ? Math.abs(value) : value);

/** A Step 1 record: its Period / Date, its two values, and beside the recomputed one its + or − (a button where the reviewer can act). */
function RecordRow({ input, row, company, children }: { input: TraceInput; row: TraceInputRow; company: ReactNode; /** The recomputed cell. */ children: ReactNode }) {
  const actions = useTraceActions();
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const { operator } = row;
  const other: TraceOperator = operator === "+" ? "−" : "+";
  const label = `Operator of ${[row.period, row.label].filter(Boolean).join(" · ")}`;
  const close = () => {
    setOpen(false);
    button.current?.focus();
  };
  return (
    <>
      <tr>
        <td className="s1-sp-period">{row.period ?? DASH}</td>
        <td>{company}</td>
        <td className="s1-sp-plus s1-sp-shade">
          {operator && actions && input.decidable === true ? (
            <button ref={button} className="s1-button s1-button--icon s1-sp-add" type="button" aria-label={`${label}: ${operator}`} aria-expanded={open} onClick={() => setOpen(!open)}>
              {operator}
            </button>
          ) : (
            operator
          )}
        </td>
        <td className="s1-sp-shade">{children}</td>
      </tr>
      {open && actions ? (
        <tr>
          <td colSpan={4}>
            <ReasonRow
              label={`Reason: ${label}`}
              placeholder="Why is this value changed?"
              submitLabel={`Use ${other}`}
              onCancel={close}
              onSubmit={async (reason) => {
                const message = await actions.act(
                  () => decideInput(actions.engagementId, actions.lineKey, `${input.id}/${row.id}`, "operator", { action: "edit", value: other, reason }),
                  { inline: true, entered: other },
                );
                if (!message) close();
                return message;
              }}
            />
          </td>
        </tr>
      ) : null}
    </>
  );
}

function Step1({ blocks, ctx, trace, companyFigures, companySource, leftOut }: { trace: LineTrace; /** One block, or one per unit or fuel on a line that mixes them. */ blocks: TraceBlock[]; ctx: Ctx; companyFigures?: StationaryExtras["companyFigures"]; companySource?: StationaryExtras["companySource"]; leftOut?: StationaryExtras["leftOut"] }) {
  return (
    <Section
      title="Step 1 · Activity data"
      aside={
        <>
          {companyFigures?.button}
          <WorkbookReader />
          {blocks.slice(1).map((b) => (
            <BoxNotes key={b.id} box={b} name={`Step 1 · ${b.label}`} onlyWithNotes />
          ))}
          {blocks.length ? <BoxNotes box={blocks[0]} name="Step 1" /> : null}
        </>
      }
    >
      {/* A line of which nothing could be calculated has no working: its records show all the same. */}
      {blocks.length ? null : <Records first ctx={ctx} trace={trace} companySource={companySource} leftOut={leftOut} />}
      {blocks.map((b, i) => (
        <Records key={b.id} block={b} first={i === 0} ctx={ctx} trace={trace} companySource={i === 0 ? companySource : undefined} leftOut={i === 0 ? leftOut : undefined} />
      ))}
      <WorkbookReadResult />
      {companyFigures?.form}
    </Section>
  );
}

/** How a record's quantity is written where the line has no working to say it. */
const QUANTITY: TraceColumn = { key: "activity", label: "Activity data", is_result: false, display: { dp: 2 } };

/** A Step 1 input in the unit its documents print (PRO-161), or undefined where the line is worked in that unit. */
const printedOf = (trace: LineTrace, inputId: string | undefined) => (inputId ? trace.as_printed?.[inputId] : undefined);
const printedText = (as: PrintedActivity, value: number, column: TraceColumn | undefined) => operandText({ column: column?.key ?? "", value, unit: as.unit }, column ?? QUANTITY) ?? DASH;

/** The total in that unit, its difference to the company's too. */
const printedOperand = (as: PrintedActivity, result: TraceOperand): TraceOperand => ({ ...result, value: as.total, unit: as.unit, ...(isNumber(result.difference) && isNumber(result.value) && result.value ? { difference: (result.difference * as.total) / result.value } : {}) });

/** The records of one Step 1 block and their Total. */
function Records({ block, first, ctx, trace, companySource, leftOut = [] }: { trace: LineTrace; /** Absent where nothing of the line could be calculated. */ block?: TraceBlock; /** The company's own figures are the line's: they go with its first block. */ first: boolean; ctx: Ctx; companySource?: StationaryExtras["companySource"]; leftOut?: StationaryExtras["leftOut"] }) {
  const shape = block?.recomputed ?? block?.company;
  const tag = block?.id.includes("#") ? block.id.slice(block.id.indexOf("#")) : "";
  const input = ctx.inputs[`activity.total${tag}`] ?? (first && shape?.result.input_id ? ctx.inputs[shape.result.input_id] : undefined) ?? (first ? ctx.inputs["activity.total"] : undefined);
  const rows: TraceInputRow[] = input?.rows ?? [];
  const as = printedOf(trace, input?.id);
  const column = block?.columns.find((c) => c.key === shape?.result.column);
  const values = trace.company_values ?? [];
  const total = first ? values.find((v) => v.id === "activity.total") : undefined;
  // The workbook's records with no bill for the same period: each on a row of its own, never beside another period's bill.
  const alone = first ? values.filter((v) => v.id.startsWith("activity.record.") && !v.row_id && (statedOf(v) || v.status === "rejected")) : [];
  // The trace's company total: the reviewer's own (accepted, or typed in Setup), else the workbook's.
  const theirs = hasValue(block?.company) ? block!.company!.result : first ? statedOf(total) : null;
  const companyTotal = theirs ? operandText({ column: column?.key ?? "", value: theirs.value, unit: theirs.unit }, column) : null;
  const accepted = total?.status === "accepted" || total?.status === "edited";
  const totalSource = theirs?.source ?? (accepted ? total?.source : undefined);
  // With a record that could not be calculated, the working's total leaves it out: it is not the records' total.
  const recomputedTotal = leftOut.length || (!block && ctx.noFactor) ? (
    DASH
  ) : block?.recomputed ? (
    <OperandValue operand={as ? printedOperand(as, block.recomputed.result) : block.recomputed.result} column={column} side="recomputed" inputs={{}} withDifference={hasValue(block.company)} isResult onOpenDocument={ctx.onOpenDocument} />
  ) : (
    <em className="s1-muted">Awaiting review</em>
  );
  // A recomputed record comes from an accepted value: its source is this line's data point review.
  const openRecord = ctx.onOpenRecords ? () => ctx.onOpenRecords?.() : ctx.onOpenDocument;

  const leftOutAt = (at: (before: number) => boolean) =>
    leftOut.filter((x) => at(x.before)).map(({ row }, i) => (
      <tr key={`${row.document_id}:${row.candidate_id ?? i}`}>
        <td className="s1-sp-period">{(row.date_missing ? null : periodText(row.period_start, row.period_end)) ?? DASH}</td>
        <td>
          <Missing />
        </td>
        <td className="s1-sp-plus s1-sp-shade">{row.operator}</td>
        <td className="s1-sp-shade">
          {row.quantity === null ? (
            DASH
          ) : (
            <TraceSourceNote
              label={operandText({ column: column?.key ?? "", value: recordSize(row.counted_quantity, row.operator), unit: row.unit }, column ?? QUANTITY) ?? DASH}
              source={{ kind: "document", document_id: row.document_id, candidate_id: row.candidate_id ?? undefined, file_name: row.file_name ?? undefined }}
              onOpenDocument={openRecord}
            />
          )}
        </td>
      </tr>
    ));

  return (
      <div className="s1-vw-scroll">
        <table className="s1-sp-t1" aria-label="Step 1 · Activity data">
          <thead>
            <tr>
              <th>Period / Date</th>
              <th>Company values</th>
              <th>
                <span className="s1-cp-sr">Operator</span>
              </th>
              <th>Recomputed (accepted values)</th>
            </tr>
          </thead>
          <tbody>
            {input && rows.map((r, i) => {
              const own = values.find((v) => v.row_id === r.id);
              const said = statedOf(own);
              const co = said
                ? operandText({ column: column?.key ?? "", value: said.value, unit: said.unit }, column)
                : r.company && r.company.value !== null && r.company.value !== undefined
                  ? operandText({ column: column?.key ?? "", value: r.company.value, unit: r.company.unit }, column)
                  : null;
              const rc = r.recomputed && r.recomputed.value !== null && r.recomputed.value !== undefined && r.recomputed.status !== "awaiting_review" && r.recomputed.status !== "suggested"
                ? as
                  ? printedText(as, Number(recordSize(as.rows[r.id], r.operator)), column)
                  : operandText({ column: column?.key ?? "", value: recordSize(r.recomputed.value, r.operator), unit: r.recomputed.unit }, column)
                : null;
              return (
                <Fragment key={r.id}>
                {leftOutAt((before) => before === i)}
                <RecordRow
                  input={input}
                  row={r}
                  company={
                    <>
                      {co ? (said?.source ? <TraceSourceNote label={co} side="company" source={said.source} onOpenDocument={ctx.onOpenDocument} /> : co) : <Missing />}
                      {own ? <div><CompanyValueControls value={own} inCell={Boolean(said)} /></div> : null}
                    </>
                  }
                >
                  {rc === null ? (
                    <em className="s1-muted">Awaiting review</em>
                  ) : (
                    <InputActions input={input} row={r} printed={as && { value: as.rows[r.id], unit: as.unit, unitId: as.unit_id }} onOpenDocument={ctx.onOpenDocument}>
                      <TraceSourceNote label={rc} source={r.recomputed?.source} onOpenDocument={openRecord} />
                    </InputActions>
                  )}
                </RecordRow>
                </Fragment>
              );
            })}
            {leftOutAt((before) => before >= rows.length)}
            {alone.map((v) => {
              const said = statedOf(v);
              const label = said ? operandText({ column: column?.key ?? "", value: said.value, unit: said.unit }, column ?? QUANTITY) : null;
              return (
                <tr key={v.id}>
                  <td className="s1-sp-period">{(v.period?.start ? periodText(v.period.start, v.period.end ?? null) : v.period?.text) || DASH}</td>
                  <td>
                    {label ? <TraceSourceNote label={label} side="company" source={said?.source} onOpenDocument={ctx.onOpenDocument} /> : <Missing />}
                    <div><CompanyValueControls value={v} inCell={Boolean(label)} /></div>
                  </td>
                  <td className="s1-sp-plus s1-sp-shade" />
                  <td className="s1-sp-shade">{DASH}</td>
                </tr>
              );
            })}
            <tr className="s1-sp-t1__total">
              <td>Total</td>
              <td>
                {companyTotal ? (totalSource ? <TraceSourceNote label={companyTotal} side="company" source={totalSource} onOpenDocument={ctx.onOpenDocument} /> : companyTotal) : companySource ? null : <Missing />}
                {total ? <div><CompanyValueControls value={total} inCell={Boolean(theirs?.source)} /></div> : null}
                {companySource ? <span className="s1-muted"> {COMPANY_SOURCE_TEXT[companySource]}</span> : null}
              </td>
              <td className="s1-sp-plus s1-sp-shade">=</td>
              <td className="s1-sp-shade is-result">
                {input?.recomputed && block?.recomputed ? <InputActions input={input} printed={as && { value: as.total, unit: as.unit, unitId: as.unit_id }} onOpenDocument={ctx.onOpenDocument}>{recomputedTotal}</InputActions> : recomputedTotal}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
  );
}

/* ------------------------------------------ Step 2 ------------------------------------------ */

/** The columns of a step nothing of which is known yet: every value empty, save what `known` has for the recomputed row. */
function emptyCols(terms: string[], result: string, heads: Record<string, string> = HEADS, known: Record<string, ReactNode> = {}): Col[] {
  return [...terms, result].map((key, i) => ({
    key,
    head: heads[key] ?? key,
    company: key === "co2_per_c" ? CARBON_RATIO : DASH,
    recomputed: known[key] ?? DASH,
    op: i === terms.length ? undefined : i === terms.length - 1 ? "=" : "×",
    result: i === terms.length,
    heat: key === "hhv",
  }));
}

const STEP2_HEADS = { activity: "Activity data", factor: "Unit conversion", converted: "Activity data (unit converted)" };

/** One conversion, or one per unit or fuel on a line that mixes them. */
function Step2({ trace, blocks, ctx }: { trace: LineTrace; blocks: TraceBlock[]; ctx: Ctx }) {
  const [block, ...others] = blocks;
  // The unit conversion is a dropdown; a factor a reviewer typed instead is shown as typed (its menu reverts it). On a
  // line of several parts each conversion has its own, on its own input.
  const cols = (b: TraceBlock) => {
    const choice = b.choice_id ? (trace.choices ?? []).find((c) => c.id === b.choice_id) : undefined;
    const factor = b.recomputed?.terms.find((t) => t.operand.column === "factor")?.operand.input_id;
    const input = ctx.inputs[factor ?? "unit_conversion"];
    const decision = input?.recomputed?.decision?.status;
    const typed = decision === "edited" || decision === "accepted";
    const as = printedOf(trace, `activity.total${tagOf(b.id)}`);
    // "therms → mmBtu · × 0.1": the line is worked in mmBtu, so the server calls it no conversion.
    const perUnit = as ? `${input?.recomputed?.unit?.split("/")[0] ?? b.recomputed?.result.unit}/${as.unit_id}` : "";
    const words = as && conversionText({ value: as.factor, unit: perUnit });
    const all = blockCols(b, ctx, STEP2_HEADS).map((c) => {
      const key = c.key.includes(":activity:") ? "activity" : c.key.includes(":factor:") ? "factor" : null;
      const operand = b.recomputed?.terms.find((t) => t.operand.column === key)?.operand;
      if (!as || !words || !operand) return c;
      const own = key === "activity"
        ? { text: printedText(as, as.total, b.columns.find((x) => x.key === key)), printed: { value: as.total, unit: as.unit, unitId: as.unit_id } }
        : { text: words, printed: { value: as.factor, unit: perUnit, unitId: perUnit } };
      return { ...c, recomputed: <OperandValue operand={operand} {...own} side="recomputed" inputs={ctx.inputs} withDifference={false} empty={DASH} onOpenDocument={ctx.onOpenDocument} /> };
    });
    if (!choice || typed) return all;
    const options = words ? choice.options.map((o) => (o.id === "none" ? { ...o, label: words } : o)) : choice.options;
    return all.map((c) => {
      if (!c.key.includes(":factor:")) return c;
      const select = <ChoicePills choice={{ ...choice, options }} compact as="select" onOpenDocument={ctx.onOpenDocument} />;
      return { ...c, recomputed: input ? <InputActions input={input} editInMenu printed={as && { value: as.factor, unit: perUnit, unitId: perUnit }} onOpenDocument={ctx.onOpenDocument}>{select}</InputActions> : select };
    });
  };
  return (
    <Section
      title="Step 2 · Conversion"
      aside={
        <>
          {others.map((b) => (
            <BoxNotes key={b.id} box={b} name={`Step 2 · ${b.label}`} onlyWithNotes />
          ))}
          <BoxNotes box={block} name="Step 2" />
        </>
      }
    >
      {blocks.length ? null : <EquationTable cols={emptyCols(["activity", "factor"], "converted", STEP2_HEADS)} name="Step 2 · Conversion" />}
      {blocks.map((b) => (
        <EquationTable key={b.id} cols={cols(b)} name="Step 2 · Conversion" />
      ))}
    </Section>
  );
}

/* ------------------------------------------ Step 3 ------------------------------------------ */

/** The part of a mixed line an id names ("#natural-gas.scf"), or "". */
const tagOf = (id: string) => (id.includes("#") ? id.slice(id.indexOf("#")) : "");

/**
 * The heat content source is asked only where a reviewer has something to choose: a choice saved earlier (so it can be
 * reverted), a line with no heat content to be calculated from, or an Eq2 line on the source's typical value because
 * neither the company nor every bill gives one, while some bills do. Anywhere else it would repeat the value shown.
 */
function asksHeatSource(trace: LineTrace, choice: TraceChoice): boolean {
  const tag = tagOf(choice.id); // a line of several parts asks each on its own
  if ((choice.decision && choice.decision.status !== "pending") || choice.suggestion) return true;
  const usable = choice.options.filter((o) => o.available);
  if (trace.state === "blocked") return usable.length > 0 && !isNumber(trace.inputs?.[`hhv${tag}`]?.recomputed?.value);
  const eq2 = (trace.choices ?? []).some((c) => c.id.startsWith("equation:") && c.id.endsWith(tag) && c.chosen === "eq_2");
  return eq2 && usable.length > 1 && choice.chosen === "default" && !choice.company;
}

/** The value an input of the line holds now, where the working has no cell for it; undefined when it holds none. */
function ownValue(ctx: Ctx, id: string, column: string): ReactNode {
  const input = ctx.inputs[id];
  const side = input?.recomputed;
  if (!input || !side) return undefined;
  // Nothing to show and nothing to enter: the dash still says why (a GWP waits for the GWP set).
  if (side.value === null && input.decidable === false) return <InputActions input={input}>{DASH}</InputActions>;
  return <OperandValue operand={shownOperand({ column, value: side.value ?? null, unit: side.unit, input_id: id })} side="recomputed" inputs={ctx.inputs} withDifference={false} empty={DASH} onOpenDocument={ctx.onOpenDocument} />;
}

/** The terms of Claire's three equation templates, between the activity data and the mass (her "Equations" tab). */
const TEMPLATE_TERMS: Record<string, string[]> = { eq_1: ["activity", "ef", "conversion"], eq_2: ["activity", "hhv", "ef", "conversion"], eq_3: ["activity", "cc", "co2_per_c", "conversion"] };

/** The value an equation waits for. Saving it also puts the gas on that equation, with the same reason. */
function TemplateInput({ choice, option, ctx, onUsed }: { choice: TraceChoice; option: string; ctx: Ctx; onUsed: () => void }) {
  const actions = useTraceActions();
  const column = option === "eq_2" ? "hhv" : "cc";
  const input = ctx.inputs[`${column}${tagOf(choice.id)}`];
  const side = input?.recomputed;
  if (!input || !side) return <>{DASH}</>;
  const text = operandText({ column, value: side.value ?? null, unit: side.unit });
  return (
    <InputActions
      input={input}
      onOpenDocument={ctx.onOpenDocument}
      afterEdit={async (reason) => {
        if (!actions) return;
        await decideChoice(actions.engagementId, actions.lineKey, choice.id, { action: "choose", option_id: option, reason });
        onUsed();
      }}
    >
      {text === null ? <EmptyValue>{DASH}</EmptyValue> : <TraceSourceNote label={text} source={side.source} onOpenDocument={ctx.onOpenDocument} />}
    </InputActions>
  );
}

/** A gas's row as an equation's template: what the line holds is filled in, the results are empty (never another equation's). */
function templateCols(gas: string, option: string, ctx: Ctx, values: { activity?: ReactNode; unit?: string; tag: string; waitsFor?: ReactNode }): Col[] {
  const own = (id: string, column: string) => (values.tag ? undefined : ownValue(ctx, id, column));
  const ef = option === "eq_2" ? `ef2.${gas}` : `ef.${gas}`;
  const from = option === "eq_3" ? massUnit(values.unit) : massUnit(ctx.inputs[ef]?.recomputed?.unit?.split("/")[0]);
  const known: Record<string, ReactNode> = {
    activity: values.activity,
    ef: own(ef, "ef"),
    hhv: values.waitsFor,
    cc: values.waitsFor,
    co2_per_c: CARBON_RATIO,
    conversion: from ? <MassConversion from={from} name={`Unit conversion · ${GAS_LABEL[gas] ?? gas}`} /> : undefined,
  };
  const mass = emptyCols(TEMPLATE_TERMS[option], "mass", HEADS, known);
  mass[mass.length - 1].op = "×";
  return [...mass, ...emptyCols(["gwp"], "co2e", { gwp: "GWP", co2e: `${GAS_LABEL[gas] ?? gas} (mtCO₂e)` }, { gwp: own(`gwp.${gas}`, "gwp") })];
}

/** The equations picked to show their template, by choice: only while the line can't be calculated on them. */
type Templates = Record<string, string>;
const templateOf = (choice: TraceChoice | undefined, templates: Templates) => {
  const option = choice?.options.find((o) => o.id === templates[choice.id]);
  return option && !option.available ? option : undefined;
};

/** The activity a gas is worked on, written as its own working writes it (its template has the same decimals). */
const activityOf = (block: TraceBlock): string | undefined => {
  const operand = block.recomputed?.terms.find((t) => t.operand.column === "activity")?.operand;
  return (operand && operandText(operand, block.columns.find((c) => c.key === "activity"))) || undefined;
};

/** The GWP sets of Claire's sheet (row 14). */
const GWP_SETS = ["IPCC AR6", "IPCC AR5", "IPCC AR4"];
/** The line's GWP set: the one accepted on Methodology review unless another is picked for the line, every gas at once. */
function GwpSet({ value, choice, ctx }: { value: string | null; choice: TraceChoice | undefined; ctx: Ctx }) {
  return choice ? <ChoicePills choice={choice} compact as="select" onOpenDocument={ctx.onOpenDocument} /> : <GwpSetShown value={value} />;
}

/** The set of a line whose working carries no choice of it. */
function GwpSetShown({ value }: { value: string | null }) {
  const actions = useTraceActions();
  const sets = value && !GWP_SETS.includes(value) ? [value, ...GWP_SETS] : GWP_SETS;
  return (
    <Dropdown
      ariaLabel="GWP set"
      value={value ?? ""}
      placeholder={DASH}
      disabled={!actions}
      onChange={() => undefined}
      options={sets.map((set) => ({ value: set, label: set, disabled: set !== value }))}
    />
  );
}

/** A gas's emissions and CO₂e on one row: the emission working to its mass, then × GWP = CO₂e. */
function gasCols(gas: string, emissions: TraceBlock, gwp: TraceBlock | undefined, ctx: Ctx, converted: ReactNode): Col[] {
  // What a line waiting for its source or GWP set does have: its converted activity, and any value entered on it.
  const own = (id: string, column: string) => ownValue(ctx, id, column);
  const mixed = emissions.id.includes("#");
  const ef = `${emissions.columns.some((c) => c.key === "hhv") ? "ef2" : "ef"}.${gas}`;
  const from = massUnit(ctx.inputs[ef]?.recomputed?.unit?.split("/")[0]);
  const known: Record<string, ReactNode> = mixed
    ? { activity: converted }
    : { activity: converted, ef: own(ef, "ef"), hhv: own("hhv", "hhv"), cc: own("cc", "cc"), conversion: from ? <MassConversion from={from} name={`Unit conversion · ${emissions.label}`} /> : undefined };
  const first = blockCols(emissions, ctx, HEADS, known);
  const second = gwp ? blockCols(gwp, ctx, { gwp: "GWP" }, mixed ? {} : { gwp: own(`gwp.${gas}`, "gwp") }) : [];
  const mass = first[first.length - 1];
  const gwpCol = second.find((c) => c.key.includes(":gwp:"));
  const co2e = second[second.length - 1];
  if (!mass) return first;
  const out = [...first.slice(0, -1), { ...mass, op: gwpCol ? "×" : undefined }];
  if (gwpCol) out.push({ ...gwpCol, op: "=" });
  if (co2e && co2e !== gwpCol) out.push({ ...co2e, head: `${GAS_LABEL[gas] ?? gas} (mtCO₂e)` });
  return out;
}

const conversionsOf = (blocks: TraceBlock[]) => blocks.filter((b) => b.id.split("#")[0] === "conversion");

/** The company's heat content the line waits for a reviewer to accept. */
const heatAwaited = (trace: LineTrace) => (trace.choices ?? []).map((c) => c.company_awaits).find(Boolean);

/**
 * The company cell of the line's "Heat content (HHV)": the workbook's value, taken there. Accepting it puts the gases that
 * wait for it on the company's Eq. 2.
 */
function WorkbookHeat({ trace, ctx, empty, children }: { trace: LineTrace; ctx: Ctx; /** The working has no single value for it. */ empty: boolean; /** The cell as the working has it. */ children: ReactNode }) {
  const values = trace.company_values ?? [];
  const awaited = heatAwaited(trace);
  const heat = values.filter((v) => v.id.startsWith("hhv.") && (v.id === awaited || v.status === "accepted" || v.status === "edited" || v.status === "rejected"));
  const note = (v: CompanyValue) => {
    const said = statedOf(v);
    return said ? <TraceSourceNote label={`${said.value}${said.unit ? ` ${said.unit}` : ""}`} side="company" source={said.source} onOpenDocument={ctx.onOpenDocument} /> : null;
  };
  return (
    <>
      {empty && heat.some(statedOf) ? null : children}
      {heat.map((v) => (
        <div key={v.id}>
          {empty ? note(v) : null} <CompanyValueControls value={v} inCell={Boolean(statedOf(v))} />
        </div>
      ))}
    </>
  );
}

function Step3({ trace, blocks, gwpSet, efSource, ctx, templates, onTemplate }: { trace: LineTrace; blocks: TraceBlock[]; gwpSet: string | null; efSource: string | null; ctx: Ctx; templates: Templates; onTemplate: (choiceId: string, optionId: string | null) => void }) {
  // One per gas, or one per unit or fuel of the gas on a line that mixes them.
  const emissions = (gas: string) => blocks.filter((b) => b.id.split("#")[0] === `emissions.${gas}`);
  const gwpOf = (block: TraceBlock) => blocks.find((b) => b.id === block.id.replace(/^emissions\./, "gwp."));
  // With nothing calculated each gas keeps its row, empty.
  const worked = GAS_ORDER.filter((g) => emissions(g).length);
  const gases = worked.length ? worked : GAS_ORDER;
  const unitOf = conversionsOf(blocks).map((b) => b.recomputed?.result.unit);
  const pick = (choice: TraceChoice): Template => ({ shown: templateOf(choice, templates)?.id ?? null, show: (optionId) => onTemplate(choice.id, optionId) });
  const waitingNote = (choice: TraceChoice | undefined) => {
    const option = templateOf(choice, templates);
    return option?.why_unavailable ? (
      <p className="s1-cp-note" role="status">
        {option.why_unavailable}
      </p>
    ) : null;
  };
  // Each unit or fuel of a mixed line has its own conversion, in the order its emissions are in.
  const converted = conversionsOf(blocks).map((b) => {
    const result = b.recomputed?.result;
    return (result && operandText(result, b.columns.find((c) => c.key === result.column))) || undefined;
  });
  const efChoice = (trace.choices ?? []).find((c) => c.id === "ef_source");
  const hhvChoice = (trace.choices ?? []).find((c) => c.id === "hhv_source");
  const tables = new Map(gases.flatMap((gas) => emissions(gas).map((b, i) => [b.id, gasCols(gas, b, gwpOf(b), ctx, converted[i])] as const)));
  // The workbook's heat content is the line's: it is taken once, in the first table that has the column.
  const heatAt = [...tables].find(([, cols]) => cols.some((c) => c.heat))?.[0];
  const statesHeat = (b: TraceBlock) => isNumber(b.company?.terms.find((t) => t.operand.column === "hhv")?.operand.value);
  const colsOf = (b: TraceBlock) =>
    (tables.get(b.id) ?? []).map((c) => (c.heat && b.id === heatAt ? { ...c, company: <WorkbookHeat trace={trace} ctx={ctx} empty={!statesHeat(b)}>{c.company}</WorkbookHeat> } : c));
  // Of a line of several parts, each part's is asked beside its own emissions (the first gas).
  const heatOf = (b: TraceBlock) => (trace.choices ?? []).find((c) => c.id === `hhv_source${tagOf(b.id)}` && tagOf(b.id) && asksHeatSource(trace, c));
  return (
    <Section
      title="Step 3 · Emissions by gas"
      aside={
        <>
          {efChoice ? (
            <span className="s1-sp-pick">
              <span className="s1-sp-pick__label">Emission factor source</span>
              <ChoicePills choice={efChoice} compact as="select" onOpenDocument={ctx.onOpenDocument} />
            </span>
          ) : (
            <span className="s1-sp-pick">
              <span className="s1-sp-pick__label">Emission factor source</span> {efSource ?? DASH}
            </span>
          )}
          {hhvChoice && asksHeatSource(trace, hhvChoice) ? (
            <span className="s1-sp-pick">
              <span className="s1-sp-pick__label">Heat content source</span>
              <ChoicePills choice={hhvChoice} compact as="select" onOpenDocument={ctx.onOpenDocument} />
            </span>
          ) : null}
          <span className="s1-sp-pick">
            <span className="s1-sp-pick__label">GWP set</span> <GwpSet value={gwpSet} choice={(trace.choices ?? []).find((c) => c.id === "gwp_set")} ctx={ctx} />
          </span>
          <BoxNotes box={trace.box_notes?.step3} name="Step 3" />
        </>
      }
    >
      {gases.map((gas) => {
        const runs = emissions(gas);
        const equationOf = (b: TraceBlock) => (b.choice_id ? (trace.choices ?? []).find((c) => c.id === b.choice_id) : undefined);
        const choice = runs.length ? equationOf(runs[0]) : (trace.choices ?? []).find((c) => c.id === `equation:${gas}`);
        return (
          <div key={gas} className="s1-sp-gas">
            <div className="s1-sp-gas__head">
              <strong>{GAS_LABEL[gas] ?? gas}</strong>
              {choice ? (
                <>
                  <span className="s1-sp-pick__label">Equation</span>
                  <ChoicePills choice={equationChoice(choice, gas)} compact as="select" template={pick(choice)} onOpenDocument={ctx.onOpenDocument} />
                </>
              ) : null}
              {runs.map((b) => (
                <BoxNotes key={b.id} box={b} name={`Step 3 · ${GAS_LABEL[gas] ?? gas}`} onlyWithNotes />
              ))}
            </div>
            {waitingNote(choice)}
            {runs.length ? null : <EquationTable cols={templateCols(gas, templateOf(choice, templates)?.id ?? "eq_1", ctx, { tag: "" })} name={`Step 3 · ${GAS_LABEL[gas] ?? gas}`} />}
            {runs.map((b, i) => {
              const equation = equationOf(b);
              const template = templateOf(equation, templates);
              // A part of a mixed line that is worked on its own equation (it needs the heat content) has its own dropdown.
              const own = i > 0 && b.choice_id !== runs[0].choice_id ? equationOf(b) : undefined;
              const heat = gas === gases[0] ? heatOf(b) : undefined;
              return (
              <Fragment key={b.id}>
              {heat ? (
                <div className="s1-sp-gas__head">
                  <span className="s1-sp-pick__label">Heat content source</span>
                  <ChoicePills choice={heat} compact as="select" onOpenDocument={ctx.onOpenDocument} />
                </div>
              ) : null}
              {own ? (
                <div className="s1-sp-gas__head">
                  <span className="s1-sp-pick__label">Equation</span>
                  <ChoicePills choice={equationChoice(own, gas)} compact as="select" template={pick(own)} onOpenDocument={ctx.onOpenDocument} />
                </div>
              ) : null}
              {own ? waitingNote(own) : null}
              <EquationTable cols={equation && template ? templateCols(gas, template.id, ctx, { activity: activityOf(b) ?? converted[i], unit: unitOf[i], tag: tagOf(b.id), waitsFor: <TemplateInput choice={equation} option={template.id} ctx={ctx} onUsed={() => onTemplate(equation.id, null)} /> }) : colsOf(b)} name={`Step 3 · ${GAS_LABEL[gas] ?? gas}`} />
              </Fragment>
              );
            })}
          </div>
        );
      })}
    </Section>
  );
}

/* ------------------------------------------ Results ------------------------------------------ */

/** One figure of a block's working, with the column it is shown by. */
interface Figure {
  operand?: TraceOperand;
  column?: TraceColumn;
}
const figureOf = (block: TraceBlock | undefined, side: Side, pick: (op: TraceOperation) => TraceOperand | undefined): Figure => {
  const op = block?.[side];
  const operand = op && pick(op);
  return { operand, column: block?.columns.find((c) => c.key === operand?.column) };
};
const isKnown = (f: Figure) => f.operand?.value !== null && f.operand?.value !== undefined;
const resultOf = (op: TraceOperation) => op.result;
const termOf = (column: string) => (op: TraceOperation) => op.terms.find((t) => t.operand.column === column)?.operand;

/** The gas heads of the Total: "CO₂ (mtCO₂e) (share-adjusted)". */
export const totalHead = (gas: string) => `${GAS_LABEL[gas] ?? gas} (mtCO₂e) (share-adjusted)`;
export const RESULT_HEADS = { mass: "Mass (mt)", co2e: "mtCO₂e", share: "Consolidated share (%)", massShare: "Mass (mt) (share-adjusted)", co2eShare: "mtCO₂e (share-adjusted)", total: "Total (mtCO₂e)" };

/** The total the company reported for the line, as the line's row has it: never one worked out from its activity. */
export const ReportedTotal = ({ reported }: { reported: StationaryExtras["reported"] }) =>
  isNumber(reported?.total) ? <>{`${formatNumber(reported.total, { dp: 2 })} mtCO₂e`}</> : <span className="s1-muted">Not entered</span>;

/** What the line's total differs by from it. None where the row has none; else from the total shown here, which a decision changes before the row. */
export const totalDifference = (reported: StationaryExtras["reported"], total: unknown): number | null =>
  isNumber(reported?.difference) && isNumber(reported.total) && isNumber(total) ? total - reported.total : null;

function Results({ blocks, ctx, notCounted, noFactor, name, waiting, reported }: { blocks: TraceBlock[]; ctx: Ctx; reported: StationaryExtras["reported"]; notCounted?: boolean; noFactor?: boolean; /** The Total's name where the working has none. */ name?: string; /** The gases shown on an equation they are not calculated on: no result of another equation stands for them. */ waiting: ReadonlySet<string> }) {
  const find = (id: string) => blocks.find((b) => b.id === id);
  const total = find("results.total");
  const gasTotal = find("results.gas_total");
  const sum = find("results.sum");
  // A gas that waits for the line's heat content has its Step 3 boxes and no result yet.
  const waits = (block: TraceBlock | undefined) => Boolean(block?.recomputed) && !hasValue(block?.recomputed);
  const worked = GAS_ORDER.filter((g) => (find(`emissions.${g}`) && !(noFactor && waits(find(`emissions.${g}`)))) || find(`results.gas.${g}.mass`));

  const gases = worked.length ? worked : GAS_ORDER;

  // A figure the line does not have is empty on either side, never 0. A difference goes on an output only.
  const cells = (figure: (side: Side) => Figure, output = false, repeated = false): Pick<Col, Side> => {
    const [company, recomputed] = [figure("company"), figure("recomputed")];
    const cell = (side: Side, f: Figure) =>
      f.operand && isKnown(f) ? (
        <OperandValue operand={f.operand} column={alignedColumn(f.column, company.operand, recomputed.operand)} side={side} inputs={ctx.inputs} withDifference={output && isKnown(company) && !ctx.partial} isResult={output} repeated={repeated} onOpenDocument={ctx.onOpenDocument} />
      ) : (
        DASH
      );
    return { company: cell("company", company), recomputed: cell("recomputed", recomputed) };
  };

  // The share is known before the line has results: it is then read from its input.
  const shareInput = ctx.inputs.share?.recomputed?.value;
  const share: Figure = isNumber(shareInput) ? { operand: { column: "share", value: shareInput / 100, input_id: "share" }, column: { key: "share", label: "Share", is_result: false } } : {};

  const perGas = (gas: string): Col[] => {
    const mass = find(`results.gas.${gas}.mass`);
    const co2e = find(`results.gas.${gas}.co2e`);
    const either = (first: Figure, second: Figure) => (isKnown(first) ? first : second);
    const row: Col[] = [
      { key: "mass", head: RESULT_HEADS.mass, ...cells((side) => either(figureOf(mass, side, termOf("mass")), figureOf(find(`emissions.${gas}`), side, resultOf))) },
      { key: "co2e", head: RESULT_HEADS.co2e, ...cells((side) => either(figureOf(co2e, side, termOf("co2e")), figureOf(find(`gwp.${gas}`), side, resultOf))), op: "×" },
      { key: "share", head: RESULT_HEADS.share, ...cells((side) => either(figureOf(mass, side, termOf("share")), side === "recomputed" ? share : {}), false, gas !== gases[0]), op: "=" },
      { key: "mass_share", head: RESULT_HEADS.massShare, ...cells((side) => figureOf(mass, side, resultOf), true), op: "gap", result: true },
      { key: "co2e_share", head: RESULT_HEADS.co2eShare, ...cells((side) => figureOf(co2e, side, resultOf), true), result: true },
    ];
    return waiting.has(gas) ? row.map((c) => (c.key === "share" ? c : { ...c, recomputed: DASH })) : row;
  };

  const ofGas = (gas: string) => (op: TraceOperation) => op.terms.find((t) => t.operand.step_ref === `results.gas.${gas}.co2e`)?.operand;
  // Without the per-gas total (a line the backend could not add it to), the line's own total.
  const ours = figureOf(gasTotal?.recomputed || gasTotal?.company ? gasTotal : total, "recomputed", resultOf);
  // The gases worked out from the company's activity stand beside its reported total only where they add up to it.
  const theirGases = gases.map((gas) => figureOf(gasTotal, "company", ofGas(gas)).operand?.value);
  const addsUp = isNumber(reported?.total) && theirGases.every(isNumber) && Math.abs(theirGases.reduce((sum, v) => sum + v, 0) - reported.total) < 0.005;
  const totalCols: Col[] = [
    ...gases.map((gas, i) => ({ key: gas, head: totalHead(gas), ...cells((side) => (side === "company" && !addsUp ? {} : figureOf(gasTotal, side, ofGas(gas)))), op: i < gases.length - 1 ? "+" : "=" })),
    {
      key: "total",
      head: RESULT_HEADS.total,
      company: <ReportedTotal reported={reported} />,
      recomputed: ours.operand && isKnown(ours) ? (
        <OperandValue operand={{ ...ours.operand, difference: totalDifference(reported, ours.operand.value) ?? undefined, differs: undefined }} column={ours.column} side="recomputed" inputs={ctx.inputs} withDifference isResult onOpenDocument={ctx.onOpenDocument} />
      ) : (
        DASH
      ),
      result: true,
    },
  ];
  if (noFactor && !isKnown(ours)) totalCols[totalCols.length - 1].recomputed = NOT_AVAILABLE;
  for (const c of totalCols) if (waiting.has(c.key) || (c.key === "total" && waiting.size)) c.recomputed = DASH;
  const totalName = gasTotal?.display_name ?? total?.display_name ?? total?.label ?? name;

  return (
    <Section
      title="Results"
      aside={
        <>
          {/* "Gases added" is not in the spec: its box is gone, the notes people left on it stay reachable. */}
          <BoxNotes box={sum} name="Results · gases added" onlyWithNotes />
          <BoxNotes box={total} name="Results" />
        </>
      }
    >
      {gases.map((gas) => {
        return (
          <div key={gas} className="s1-sp-gas">
            <div className="s1-sp-gas__head">
              <strong>{GAS_LABEL[gas] ?? gas}</strong>
              {blocks
                .filter((b) => b.id.split("#")[0] === `gwp.${gas}`)
                .map((b) => (
                  <BoxNotes key={b.id} box={b} name={`Results · ${GAS_LABEL[gas] ?? gas}`} onlyWithNotes />
                ))}
            </div>
            <EquationTable cols={perGas(gas)} name={`Results · ${GAS_LABEL[gas] ?? gas}`} even />
          </div>
        );
      })}
      {totalName ? (
        <div className="s1-sp-gas">
          <div className="s1-sp-gas__head">
            <strong>{totalName}</strong>
          </div>
          {notCounted ? <NotCounted /> : null}
          <EquationTable cols={totalCols} name={totalName} even />
        </div>
      ) : null}
    </Section>
  );
}

/* ------------------------------------------ the panel ------------------------------------------ */

/**
 * Accept examines the line: `key` is the line's own examination. The Results box counts a fuel row, so `rollup` marks that
 * row examined only once every line of the fuel (`siblings`, with this one) is.
 */
export interface AcceptProps {
  key: string;
  rollup?: { key: string; siblings: string[] };
  store: VerificationStore;
  /** A role that cannot write: no Accept and no Undo. A signed line still says so. */
  readOnly?: boolean;
}

/** What a stationary panel gets from the page besides the trace: its Accept, the company-figures entry, Register finding. */
export interface StationaryExtras {
  /** "Kent Cannery · Natural gas": what the sign-off and notes name. */
  name: string;
  /** The Total's name (`totalNameOf`), for a line with no working to name it. */
  totalName?: string;
  /** The engagement's GWP set as the sheet writes it ("IPCC AR6"); null while none is accepted. */
  gwpSet: string | null;
  /** The line's records add up to 0 or less, so it is in no total: said at the top of the panel. */
  notCounted?: boolean;
  /** The parts of the line the accepted source has no factor for: the line has no total, and the panel says why. */
  noFactor?: CalcLineFailedRun[];
  /** The records of the parts that could not be calculated: the trace has the worked ones only. `before`: how many of the first Step 1 box's records come before it. */
  leftOut?: { row: CalcLineStep1Row; before: number }[];
  accept: AcceptProps;
  /** "Edit company figures" until the "+" works: a small button in the Step 1 header, and its form under the table. */
  companyFigures?: { button: ReactNode; form: ReactNode };
  /** The line's `reported_total_co2e_t` and `difference_t`, the two its row shows. */
  reported?: { total: number | null; difference: number | null };
  /** The line's `company_source`: where its company figures came from; null or absent when it shows none. */
  companySource?: "workbook" | "typed" | null;
  registerFinding?: () => void;
  /** Opens the Add to requests window about this line. */
  addToRequest?: () => void;
  /** Opens the line's data point review. */
  openRecords?: () => void;
}

/**
 * Accept: records the examination (the line, and the Results box's fuel row once all its lines are) and signs the line
 * off. Once accepted it shows who and when, and Undo takes the examination back; a signed line keeps its sign-off pill.
 */
function AcceptButton({ accept, target, name, unsaved }: { accept: AcceptProps; target: { type: "calc_line"; key: string }; name: string; unsaved: boolean }) {
  const sign = useContext(SignOffContext);
  const [problem, setProblem] = useState<string | null>(null);
  const examined = isExamined(accept.store.examinations[accept.key]);
  const signatures = signaturesOf(sign?.states.get(signoffKey(target)));
  const signed = signatures.length > 0;
  // One Accept is enough (PRO-79): someone else's leaves nothing to press, and only one's own can be undone.
  const mine = signatures.find((s) => s.mine) ?? null;
  const theirs = signed && !mine;
  // Signed before something it depends on changed: it is accepted again.
  const stale = signatures.some((s) => s.stale);
  const siblings = accept.rollup?.siblings.filter((k) => k !== accept.key) ?? [];
  const [saving, setSaving] = useState(false);

  /** One sign-off write at a time, so a double-click sends one request. */
  async function save(write: (ctx: NonNullable<typeof sign>) => Promise<void>, failed: (error: unknown) => string) {
    if (!sign) return;
    setSaving(true);
    try {
      await write(sign);
    } catch (error) {
      const current = signoffCode(error) === "already_signed" ? currentOf(error) : null;
      if (current) sign.onState(current);
      else {
        followSignoffRefusal(sign, error);
        setProblem(failed(error));
      }
    } finally {
      setSaving(false);
    }
  }
  /** Cancels the sign-off; false where it was already cancelled, which is what was asked. */
  async function cancel(ctx: NonNullable<typeof sign>) {
    try {
      ctx.onState(await ctx.post(target, "cancel"));
      return true;
    } catch (error) {
      if (signoffCode(error) !== "not_signed") throw error;
      return false;
    }
  }

  async function run() {
    setProblem(null);
    accept.store.recordExamination(accept.key);
    if (accept.rollup && siblings.every((k) => isExamined(accept.store.examinations[k]))) accept.store.recordExamination(accept.rollup.key);
    if (!sign || sign.readOnly || (signed && !stale)) return;
    await save(
      async (ctx) => {
        ctx.onState(await ctx.post(target, "sign")); // a stale signature is replaced in this one step
      },
      (error) => {
        const code = signoffCode(error);
        const refused = code === "engagement_archived" || code === "engagement_not_found" || (error as { status?: number } | null)?.status === 403;
        return refused ? signoffMessage(error) : "The examination is recorded, but the sign-off was not saved. Try Accept again.";
      }
    );
  }
  const canCancel = Boolean(mine) && Boolean(sign && !sign.readOnly);
  async function undo() {
    setProblem(null);
    accept.store.clearExamination(accept.key);
    if (accept.rollup) accept.store.clearExamination(accept.rollup.key);
    if (!canCancel) return;
    await save(async (ctx) => {
      if (!(await cancel(ctx))) ctx.refresh();
    }, signoffMessage);
  }
  return (
    <>
      {signed ? <SignOffControl target={target} name={name} statusOnly /> : null}
      {accept.readOnly || (signed && !stale && (examined || theirs)) ? null : (
        <button className="s1-button s1-button--pri" type="button" aria-label={`Accept ${name}`} disabled={saving || unsaved} onClick={() => void run()}>
          Accept
        </button>
      )}
      {(examined || canCancel) && !theirs && !accept.readOnly ? (
        <button className="s1-linklike" type="button" disabled={saving} onClick={() => void undo()}>
          Undo accept
        </button>
      ) : null}
      {problem ? (
        <span className="s1-muted" role="alert">
          {problem}
        </span>
      ) : null}
    </>
  );
}

/** Accept, Add to request, Notes, then Register finding: the foot of a stationary panel (the trace's and the summary's). */
export function StationaryFoot({ extras, lineKey, unsaved = false }: { extras: StationaryExtras; lineKey: string; /** An equation is shown that the line is not calculated on: what Accept would sign is not on screen. */ unsaved?: boolean }) {
  return (
    <div className="s1-sp-foot">
      <AcceptButton accept={extras.accept} target={{ type: "calc_line", key: lineKey }} name={extras.name} unsaved={unsaved} />
      {extras.addToRequest ? (
        <button className="s1-button" type="button" onClick={extras.addToRequest}>
          Add to request
        </button>
      ) : null}
      <NoteButton target={{ type: "calc_line", key: lineKey }} name={extras.name} />
      {extras.registerFinding ? (
        <button className="s1-button" type="button" onClick={extras.registerFinding}>
          Register finding
        </button>
      ) : null}
    </div>
  );
}

/** "Total mtCO₂e of [facility] / [fuel] / [scope]" (Claire's sheet, row 31). */
export const totalNameOf = (line: CalculationLine) => `Total mtCO₂e of ${line.label} / ${line.level2} / ${line.scope === "biogenic" ? "Biogenic (outside scopes)" : "Scope 1"}`;

export function StationaryTrace({
  trace,
  decisions,
  lineKey,
  extras,
  onOpenDocument,
  engagementId,
}: {
  trace: LineTrace;
  decisions?: LineDecisions;
  lineKey: string;
  extras: StationaryExtras;
  onOpenDocument?: OpenDocument;
  /** Set where the line's history can be read. */
  engagementId?: string;
}) {
  const { gwpSet, noFactor = [] } = extras;
  // The Source box holds a value of this working: a new one empties it, so it never shows where a changed value was from.
  const showSource = useContext(SourceBoxContext);
  useEffect(() => void showSource?.(null), [trace, showSource]);
  const [templates, setTemplates] = useState<Templates>({});
  const ctx: Ctx = { inputs: trace.inputs ?? {}, onOpenDocument, onOpenRecords: extras.openRecords, partial: Boolean(extras.leftOut?.length), noFactor: noFactor.length > 0 };
  const blocks = (trace.steps ?? []).flatMap((s) => s.blocks ?? []);
  const step1 = blocks.filter((b) => b.id.split("#")[0] === "activity");
  const step2 = conversionsOf(blocks);
  const efSource = Object.values(trace.inputs ?? {}).find((i) => i.id.startsWith("ef."))?.recomputed?.source;
  const efLabel = efSource ? (efSource.citation ?? efSource.dataset) || null : null;
  // A not-applied decision is said on its input or choice; one whose target is gone is said on the line.
  const notApplied = (decisions?.not_applied ?? []).map((e) => (e.side === "company" ? e : { ...e, automatic_then: figureAsShown(trace, e.id, e.automatic_then), automatic_now: figureAsShown(trace, e.id, e.automatic_now) }));
  const choices = trace.choices ?? [];
  const here = (e: { target: string; id: string }) => (e.target === "choice" ? choices.some((c) => c.id === e.id) : Boolean(trace.inputs?.[e.id.split("/")[0]]));
  const onLine = notApplied.filter((e) => !here(e) || e.side === "company");

  // The gases shown as the template of an equation they are not calculated on.
  const waiting = new Set(choices.filter((c) => c.id.startsWith("equation:") && templateOf(c, templates)).map((c) => c.id.slice("equation:".length).split("#")[0]));

  return (
    <NotAppliedProvider entries={notApplied}>
      <div className="s1-sp-detail" data-trace-state={trace.state}>
        {extras.notCounted ? <NotCounted /> : null}
        <NotAppliedNote entries={onLine} />
        {(trace.blocking ?? []).map((b) => (
          <p key={b.input_id} className="s1-cp-note" role="status">
            {noFactor.some((f) => f.message === b.message || f.why === b.message) ? "Not available" : "Awaiting review"}: {b.message}
          </p>
        ))}
        {trace.state === "partial" ? (
          <p className="s1-cp-note" role="status">
            Part of this line could not be calculated; what could be is shown.
          </p>
        ) : null}

        <CalculationMethod aside={<BoxNotes box={trace.box_notes?.method} name="Calculation method" />} />

        {/* Every step stays, whatever the line waits for: what it can't give is empty, and why is said above. */}
        <Step1 trace={trace} blocks={step1} ctx={ctx} companyFigures={extras.companyFigures} companySource={extras.companySource} leftOut={extras.leftOut} />
        <EditModeContext.Provider value="click">
        <Step2 trace={trace} blocks={step2} ctx={ctx} />
        <Step3 trace={trace} blocks={blocks} gwpSet={gwpSet} efSource={efLabel} ctx={ctx} templates={templates} onTemplate={(id, option) => setTemplates((now) => ({ ...now, [id]: option ?? "" }))} />
        <Results blocks={blocks} ctx={ctx} notCounted={extras.notCounted} noFactor={noFactor.length > 0} name={extras.totalName} waiting={waiting} reported={extras.reported} />
        </EditModeContext.Provider>

        {engagementId ? <LineHistory engagementId={engagementId} lineKey={lineKey} version={trace} trace={trace} /> : null}
        <StationaryFoot extras={extras} lineKey={lineKey} unsaved={waiting.size > 0} />
      </div>
    </NotAppliedProvider>
  );
}
