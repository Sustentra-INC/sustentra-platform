"use client";

import { METHODOLOGY_HOVER } from "./methodologyDependency";
import { ChevronRight } from "lucide-react";
import type { ReactNode } from "react";

import type {
  DecisionEntry,
  LineDecisions,
  LineTrace,
  TraceBlock,
  TraceColumn,
  TraceInput,
  TraceInputRow,
  TraceOperand,
  TraceOperation,
  TraceStep,
} from "../../api/calcTrace";
import { differenceText, operandText, prettyUnit } from "./format";
import { ChoicePills } from "./ChoicePills";
export { ChoicePills };
import { NoteButton } from "../Notes";
import { InputActions } from "./InputActions";
import { NotAppliedNote, NotAppliedProvider } from "./NotApplied";
import { SuggestionChip } from "./TraceActions";
import { EmptyValue, TraceSourceNote } from "./TraceSourceNote";

/**
 * The step-by-step calculation of one line, drawn from its trace (api/calcTrace.ts): method pills,
 * Steps 1 to 4 and Results, each block a Company row and a Recomputed row of `a × b × c = result`.
 * It draws what the trace says and calculates nothing: every number, difference and source is the
 * backend's. Reviewer actions (choose, accept, edit, reject, revert) appear when a TraceActionsProvider wraps it; without one it is read-only.
 */

type Side = "company" | "recomputed";
type OpenDocument = (documentId: string, valueId?: string) => void;
type Inputs = Record<string, TraceInput>;

const TAG_TEXT = { detected_from_evidence: "Detected from the evidence", not_used_for_this_line: "Not used for this line" } as const;

const SIDE_NAME: Record<Side, string> = { company: "Company", recomputed: "Recomputed" };

/** The line's `reported_total_co2e_t` and `difference_t`, the two its row shows. */
export interface ReportedFigures {
  total: number | null;
  difference: number | null;
}

/* ------------------------------------------ operands ------------------------------------------ */

/** A value on a side that is still awaiting a reviewer is never shown as a number. */
function isPending(operand: TraceOperand, inputs: Inputs, side: Side): boolean {
  if (side !== "recomputed" || !operand.input_id) return false;
  const status = inputs[operand.input_id]?.recomputed?.status;
  return status === "awaiting_review" || status === "suggested";
}

export function OperandValue({
  operand,
  column,
  side,
  inputs,
  withDifference,
  isResult = false,
  onOpenDocument,
  text: worded,
  empty: blank,
  repeated,
  printed,
}: {
  operand: TraceOperand;
  /** As `InputActions`. */
  printed?: { value: number; unit: string; unitId: string };
  /** The value in the panel's own words ("therms → mmBtu · × 0.1"), instead of its number and unit. */
  text?: string;
  /** The same input is drawn again (the share, once per gas): its "Edited" mark and its note are on the first only. */
  repeated?: boolean;
  /** What a value the line does not have reads, instead of "not reported" / "Awaiting review". */
  empty?: ReactNode;
  /** A boxed result cell: the only operand (with the Step 1 total) that carries a numeric difference, as on the boards. */
  isResult?: boolean;
  column?: TraceColumn;
  side: Side;
  inputs: Inputs;
  /** False when the company side has no value: nothing to differ from. */
  withDifference: boolean;
  onOpenDocument?: OpenDocument;
}) {
  const text = isPending(operand, inputs, side) ? null : (worded ?? operandText(operand, column));
  const input = operand.input_id ? inputs[operand.input_id] : undefined;
  // The company's grid region is the one company-side value a reviewer enters here (it is never an operand).
  const companyRegion = side === "company" && input?.id === "grid_region" && input.company ? input : null;
  if (text === null) {
    const empty = blank ?? <em className="s1-muted">{side === "company" ? "not reported" : "Awaiting review"}</em>;
    if (companyRegion) return <InputActions input={companyRegion} forSide="company" onOpenDocument={onOpenDocument}>{empty}</InputActions>;
    // A value a reviewer must enter (a blend component's GWP the reference data lacks) is entered where it is awaited.
    if (side === "recomputed" && input?.recomputed && input.decidable === true && operand.value === null) return <InputActions input={input} onOpenDocument={onOpenDocument}><EmptyValue>{empty}</EmptyValue></InputActions>;
    return empty;
  }
  const diff =
    side === "recomputed" && withDifference
      ? operand.differs === true && typeof operand.value === "string"
        ? "differs"
        : isResult
          ? differenceText(operand.difference, operand.value, column?.display)
          : null
      : null;
  const source = side === "company" && operand.source ? operand.source : input?.[side]?.source;
  const noted = input || source ? <TraceSourceNote label={text} source={source} side={side} onOpenDocument={onOpenDocument} /> : text;
  // A recomputed value that follows a Methodology decision (`depends_on`) is drawn in the Methodology purple.
  // A company number converted to the recomputed unit says how the company wrote it, on hover ("33,599.33 therm").
  const wrote = side === "company" ? input?.company?.comparison?.converted_from : undefined;
  const written = wrote ? <span title={`${wrote.value.toLocaleString("en-US", { maximumFractionDigits: 10 })} ${wrote.unit}`}>{noted}</span> : noted;
  const value = side === "recomputed" && input?.depends_on?.length ? <span className="s1-meth-dep" title={METHODOLOGY_HOVER}>{noted}</span> : written;
  // A company-side suggestion is shown as the AI's, never as reviewed. A recomputed side's is not drawn here.
  const chip = side === "company" && input?.company?.suggestion ? <SuggestionChip suggestion={input.company.suggestion} onOpenDocument={onOpenDocument} /> : null;
  return (
    <>
      {side === "recomputed" && input?.recomputed ? (
        <InputActions input={input} onOpenDocument={onOpenDocument} repeated={repeated} printed={printed}>{value}</InputActions>
      ) : companyRegion ? (
        <InputActions input={companyRegion} forSide="company" onOpenDocument={onOpenDocument}>{value}</InputActions>
      ) : (
        value
      )}
      {diff ? <span className="s1-cp-diff"> ({diff})</span> : null}
      {chip}
    </>
  );
}

/* ------------------------------------------ one block ------------------------------------------ */

/** How many decimals a quantity actually has, 0 to 2. */
function decimalsPresent(v: unknown): number {
  if (typeof v !== "number" || !Number.isFinite(v)) return 0;
  const hundredths = Math.round(Math.abs(v) * 100);
  if (hundredths % 100 === 0) return 0;
  return hundredths % 10 === 0 ? 1 : 2;
}

const isSingle = (op: TraceOperation) => op.terms.length === 1 && op.terms[0].operand.column === op.result.column;
const hasValue = (op: TraceOperation | undefined) => Boolean(op) && op?.result.value !== null && op?.result.value !== undefined;

function OperationTable({ block, name, inputs, reported, onOpenDocument }: { block: TraceBlock; name: string; inputs: Inputs; /** On the panel's last line: the company's side of it is the total the company reported. */ reported?: ReportedFigures; onOpenDocument?: OpenDocument }) {
  const columns = new Map(block.columns.map((c) => [c.key, c]));
  const shape = block.recomputed ?? block.company;
  // Nothing worked on either side: a panel's last line still says what the company reported.
  if (!shape) return reported ? <ReportedLine block={block} name={name} total={reported.total} /> : <p className="s1-muted">Not calculated.</p>;
  const single = isSingle(shape);
  const resultColumn = columns.get(shape.result.column);
  const label = (key: string) => columns.get(key)?.label ?? key;
  const resultUnit = resultColumn?.is_result && resultColumn.unit ? ` (${resultColumn.display_unit ?? prettyUnit(resultColumn.unit)})` : "";
  const span = single ? 1 : shape.terms.length * 2 + 1;
  // No company number, or no company operation at all: the recomputed row shows no difference.
  const companyHasValue = hasValue(block.company);

  const total = reported?.total ?? null;
  // The company's working stands beside its reported total only where it adds up to it.
  const addsUp = total !== null && typeof block.company?.result.value === "number" && Math.abs(block.company.result.value - total) < 0.005;

  const row = (side: Side, op: TraceOperation | undefined) => {
    const className = side === "company" ? "s1-cp-co" : "s1-cp-rec";
    if (reported && side === "company" && !addsUp) {
      return (
        <tr key={side} className={className}>
          <td>{SIDE_NAME[side]}</td>
          {single
            ? null
            : shape.terms.flatMap((t, i) => [
                i > 0 ? (
                  <td key={`op${i}`} className="s1-cp-op">
                    {t.op ?? ""}
                  </td>
                ) : null,
                <td key={`v${i}`} className="s1-vw-num">
                  —
                </td>,
              ])}
          {single ? null : <td className="s1-cp-op">=</td>}
          <td className="s1-vw-num s1-cp-out">
            {total === null ? <span className="s1-muted">Not entered</span> : operandText({ column: shape.result.column, value: total, unit: shape.result.unit }, resultColumn)}
          </td>
        </tr>
      );
    }
    if (!op) {
      return (
        <tr key={side} className={className}>
          <td>{SIDE_NAME[side]}</td>
          <td colSpan={span}>
            <em className="s1-muted">{side === "company" ? "not reported" : "Awaiting review"}</em>
          </td>
        </tr>
      );
    }
    const withDifference = side === "recomputed" && companyHasValue;
    const cell = (operand: TraceOperand, isResult = false) => (
      <OperandValue operand={operand} column={columns.get(operand.column)} side={side} inputs={inputs} withDifference={withDifference} isResult={isResult} onOpenDocument={onOpenDocument} />
    );
    const own = isSingle(op);
    return (
      <tr key={side} className={className}>
        <td>{SIDE_NAME[side]}</td>
        {own
          ? null
          : op.terms.flatMap((t, i) => [
              i > 0 ? (
                <td key={`op${i}`} className="s1-cp-op">
                  {t.op ?? ""}
                </td>
              ) : null,
              <td key={`v${i}`} className="s1-vw-num">
                {cell(t.operand)}
              </td>,
            ])}
        {own ? null : <td className="s1-cp-op">=</td>}
        <td className="s1-vw-num s1-cp-out">{reported && side === "recomputed" ? fromReported(op.result) : cell(op.result, true)}</td>
      </tr>
    );
  };

  /** The recomputed total, with its difference from the reported one where the line's row has a difference. */
  function fromReported(result: TraceOperand) {
    const differs = reported?.difference !== null && total !== null && typeof result.value === "number";
    const operand = { ...result, difference: differs ? (result.value as number) - total : undefined, differs: undefined };
    return <OperandValue operand={operand} column={columns.get(result.column)} side="recomputed" inputs={inputs} withDifference={differs} isResult onOpenDocument={onOpenDocument} />;
  }

  return (
    <div className="s1-vw-scroll">
      <table className={`s1-vw-steps s1-cp-grid s1-cp-ops${shape.terms.length > 4 ? " s1-cp-ops--long" : ""}`} aria-label={name}>
        <thead>
          <tr>
            <th />
            {single
              ? null
              : shape.terms.flatMap((t, i) => [
                  i > 0 ? <th key={`o${i}`} /> : null,
                  <th key={`h${i}`} className="s1-vw-num">
                    {label(t.operand.column)}
                  </th>,
                ])}
            {single ? null : <th />}
            <th className="s1-vw-num s1-cp-out-head">
              {label(shape.result.column)}
              {resultUnit ? <span className="s1-cp-unit">{resultUnit}</span> : null}
            </th>
          </tr>
        </thead>
        <tbody>
          {row("company", block.company)}
          {row("recomputed", block.recomputed)}
        </tbody>
      </table>
    </div>
  );
}

/** The block drawn where a trace stops before its last line. */
const LINE_TOTAL: TraceBlock = { id: "results.total", label: "Line total", columns: [{ key: "total", label: "Total", unit: "t CO2e", is_result: true, display: { dp: 2 } }] };

/** A last line with no working: the reported total beside a recomputed side that is not calculated. */
function ReportedLine({ block, name, total }: { block: TraceBlock; name: string; total: number | null }) {
  const column = block.columns.find((c) => c.is_result);
  return (
    <div className="s1-vw-scroll">
      <table className="s1-vw-steps s1-cp-grid s1-cp-ops" aria-label={name}>
        <thead>
          <tr>
            <th />
            <th className="s1-vw-num s1-cp-out-head">
              {column?.label ?? "Total"}
              {column?.unit ? <span className="s1-cp-unit"> ({column.display_unit ?? prettyUnit(column.unit)})</span> : null}
            </th>
          </tr>
        </thead>
        <tbody>
          <tr className="s1-cp-co">
            <td>{SIDE_NAME.company}</td>
            <td className="s1-vw-num s1-cp-out">
              {total === null ? <span className="s1-muted">Not entered</span> : operandText({ column: column?.key ?? "total", value: total, unit: column?.unit }, column)}
            </td>
          </tr>
          <tr className="s1-cp-rec">
            <td>{SIDE_NAME.recomputed}</td>
            <td className="s1-vw-num s1-cp-out">
              <em className="s1-muted">Not calculated.</em>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  );
}

/** A summed input (months, deliveries, meters): its parts, then the total with both sides. */
function RowsTable({ block, input, name, onOpenDocument }: { block: TraceBlock; input: TraceInput; name: string; onOpenDocument?: OpenDocument }) {
  const base = block.columns.find((c) => c.key === block.recomputed?.result.column);
  // Quantities are shown as they are: the most decimals any of this block's values has, at most two.
  const values = [
    ...(input.rows ?? []).flatMap((r) => [r.company?.value, r.recomputed?.value]),
    block.company?.result.value,
    block.recomputed?.result.value,
    block.recomputed?.result.difference,
  ];
  const column = base ? { ...base, display: { dp: Math.max(0, ...values.map(decimalsPresent)) } } : base;
  const cellText = (side: Side, r: TraceInputRow) => {
    const s = r[side];
    if (!s || s.value === null || s.value === undefined) return null;
    if (side === "recomputed" && (s.status === "awaiting_review" || s.status === "suggested")) return null;
    return operandText({ column: column?.key ?? "", value: s.value, unit: s.unit }, column);
  };
  const total = (side: Side, op: TraceOperation | undefined) => {
    if (!op) return <em className="s1-muted">{side === "company" ? "not reported" : "Awaiting review"}</em>;
    const value = <OperandValue operand={op.result} column={column} side={side} inputs={{}} withDifference={side === "recomputed" && hasValue(block.company)} isResult onOpenDocument={onOpenDocument} />;
    // The summed total is the line's main decision: it can be accepted or entered outright.
    return side === "recomputed" && input.recomputed ? <InputActions input={input} onOpenDocument={onOpenDocument}>{value}</InputActions> : value;
  };
  return (
    <div className="s1-vw-scroll">
      <table className="s1-vw-steps s1-cp-grid" aria-label={name}>
        <thead>
          <tr>
            <th>Record</th>
            <th className="s1-vw-num">Company values</th>
            <th className="s1-vw-num s1-cp-rec">Recomputed (accepted values)</th>
          </tr>
        </thead>
        <tbody>
          {(input.rows ?? []).map((r) => {
            const co = cellText("company", r);
            const rc = cellText("recomputed", r);
            return (
              <tr key={r.id}>
                <td className="s1-cp-wrap">{r.label}</td>
                <td className="s1-vw-num">{co ?? <em className="s1-muted">not reported</em>}</td>
                <td className="s1-vw-num s1-cp-rec">
                  {rc === null ? (
                    <em className="s1-muted">Awaiting review</em>
                  ) : (
                    <InputActions input={input} row={r} onOpenDocument={onOpenDocument}>
                      <TraceSourceNote label={rc} source={r.recomputed?.source} onOpenDocument={onOpenDocument} />
                    </InputActions>
                  )}
                </td>
              </tr>
            );
          })}
          <tr className="s1-vw-steps__total">
            <td>{block.display_name ?? block.label}</td>
            <td className="s1-vw-num">{total("company", block.company)}</td>
            <td className="s1-vw-num s1-cp-rec">{total("recomputed", block.recomputed)}</td>
          </tr>
        </tbody>
      </table>
    </div>
  );
}

/** The inputs a block's recomputed working reads. */
function readIds(block: TraceBlock): string[] {
  return [...(block.recomputed?.terms ?? []).map((t) => t.operand), block.recomputed?.result].flatMap((o) => (o?.input_id ? [o.input_id] : []));
}

/** The first block, in step order, that reads an input. */
function firstReader(trace: LineTrace, inputId: string): string | undefined {
  return (trace.steps ?? []).flatMap((s) => s.blocks ?? []).find((b) => readIds(b).includes(inputId))?.id;
}

function BlockView({ block, step, trace, reported, onOpenDocument }: { block: TraceBlock; step: TraceStep; trace: LineTrace; reported?: ReportedFigures; onOpenDocument?: OpenDocument }) {
  const name = `${step.title} · ${block.display_name ?? block.label}`;
  const inputs = trace.inputs ?? {};
  // A block whose result is a summed input (twelve monthly bills, any number of parts) is drawn as that
  // input's rows and a total, never as a row of terms: the company gives one figure for the whole.
  const sumId = (block.recomputed ?? block.company)?.result.input_id;
  const summed = sumId ? inputs[sumId] : undefined;
  const choice = block.choice_id ? (trace.choices ?? []).find((c) => c.id === block.choice_id) : undefined;
  const unused = block.tag === "not_used_for_this_line";
  // Defaults no reviewer has confirmed: those of the inputs the block's working reads first in the trace (the input
  // is the single source; its tag shows once, where the input enters), then one the block declares for a default that
  // has no input.
  const assumed = [...new Set([
    ...readIds(block).filter((id) => firstReader(trace, id) === block.id).map((id) => inputs[id]?.assumption),
    block.assumption,
  ].filter((a): a is string => Boolean(a)))];
  return (
    <div className={`s1-cp-block${unused ? " is-unused" : ""}`}>
      {step.blocks.length > 1 || block.tag || assumed.length || choice || block.notes_key ? (
        <div className="s1-cp-block__head">
          <h6>{block.display_name ?? block.label}</h6>
          {block.tag && TAG_TEXT[block.tag] ? <span className="s1-cp-tag">{TAG_TEXT[block.tag]}</span> : null}
          {assumed.map((a) => (
            <span key={a} className="s1-cp-tag s1-cp-tag--assumed">
              {a}
            </span>
          ))}
          {block.warning ? (
            <span className="s1-cp-tag s1-cp-tag--warn" role="status">
              Check: {block.warning}
            </span>
          ) : null}
          {choice ? <ChoicePills choice={choice} compact onOpenDocument={onOpenDocument} /> : null}
          {block.notes_key ? <NoteButton target={{ type: "calc_box", key: block.notes_key }} name={name} /> : null}
        </div>
      ) : null}
      {summed?.rows?.length ? (
        <RowsTable block={block} input={summed} name={name} onOpenDocument={onOpenDocument} />
      ) : (
        <OperationTable block={block} name={name} inputs={inputs} reported={block.id === "results.total" ? reported : undefined} onOpenDocument={onOpenDocument} />
      )}
    </div>
  );
}

function StepView({ step, trace, reported, onOpenDocument }: { step: TraceStep; trace: LineTrace; reported?: ReportedFigures; onOpenDocument?: OpenDocument }) {
  return (
    <details className="s1-cp-step s1-cp-tstep" open>
      <summary className="s1-cp-step__head">
        <ChevronRight className="s1-vw-ico s1-cp-tstep__chev" aria-hidden />
        <h5>{step.title}</h5>
        {step.note ? <span className="s1-muted">{step.note}</span> : null}
      </summary>
      <div className="s1-cp-tstep__body">
        {/* Biogenic CO₂ has no row of its own (Claire: "don't do anything yet"); the trace still carries it. */}
        {(step.blocks ?? []).filter((b) => !b.id.endsWith(".biogenic")).map((b) => (
          <BlockView key={b.id} block={b} step={step} trace={trace} reported={reported} onOpenDocument={onOpenDocument} />
        ))}
      </div>
    </details>
  );
}

/* ------------------------------------------ the panel ------------------------------------------ */

export function TracePanel({ trace, decisions, reported, onOpenDocument }: { trace: LineTrace; decisions?: LineDecisions; reported?: ReportedFigures; onOpenDocument?: OpenDocument }) {
  const choices = trace.choices ?? [];
  const placed = new Set((trace.steps ?? []).flatMap((s) => (s.blocks ?? []).map((b) => b.choice_id)));
  const method = choices.find((c) => c.id === "method");
  const route = method?.options.find((o) => o.id === method.chosen);
  // A choice only a method not in use needs (the screening's equipment type) is shown once that method is.
  const inUse = new Set(route?.required_inputs ?? []);
  const idle = new Set((method?.options ?? []).filter((o) => o.id !== method?.chosen).flatMap((o) => o.required_inputs ?? []).filter((id) => !inUse.has(id)));
  // A choice with one option has nothing to pick: the route line already says it.
  const loose = choices.filter((c) => !placed.has(c.id) && c.options.length > 1 && !idle.has(c.id));
  // A not-applied decision is said on its input or choice; one whose target is gone is said on the line.
  const notApplied = decisions?.not_applied ?? [];
  const here = (e: DecisionEntry) => (e.target === "choice" ? choices.some((c) => c.id === e.id) : Boolean(trace.inputs?.[e.id.split("/")[0]]));
  const onLine = notApplied.filter((e) => !here(e) || e.side === "company");
  // What counts when a decision is not worked as it stands: the method's (a blocked screening) leads the line; the
  // rest ("held: …") are listed with what they are on.
  const withUses = (decisions?.applied ?? []).filter((e) => e.uses);
  const methodUse = withUses.find((e) => e.target === "choice" && e.id === "method" && !e.uses!.startsWith("held"));
  const nameOf = (e: DecisionEntry) => (e.target === "choice" ? choices.find((c) => c.id === e.id)?.label : trace.inputs?.[e.id.split("/")[0]]?.label) ?? e.id;
  return (
    <NotAppliedProvider entries={notApplied}>
    <div className="s1-cp-trace" data-trace-state={trace.state}>
      {methodUse ? (
        <p className="s1-cp-note" role="status">
          {methodUse.uses}
        </p>
      ) : null}
      <NotAppliedNote entries={onLine} />
      {route ? (
        <p className="s1-cp-route">
          <span className="s1-muted">Route: </span>
          {route.label}
        </p>
      ) : null}
      {loose.length ? (
        <div className="s1-cp-pillrow">
          {loose.map((c) => (
            <ChoicePills key={c.id} choice={c} as={c.id === "ef_source" ? "select" : "pills"} onOpenDocument={onOpenDocument} />
          ))}
        </div>
      ) : null}
      {(trace.blocking ?? []).map((b) => (
        <p key={b.input_id} className="s1-cp-note" role="status">
          Awaiting review: {b.message}
        </p>
      ))}
      {withUses
        .filter((e) => e !== methodUse)
        .map((e) => (
          <p key={`${e.target}|${e.id}`} className="s1-cp-note" role="status">
            {nameOf(e)}: {e.uses}
          </p>
        ))}
      {trace.state === "partial" ? (
        <p className="s1-cp-note" role="status">
          Part of this line could not be calculated; what could be is shown.
        </p>
      ) : null}
      {(trace.flags ?? []).includes("company_total_is_reported_figure") ? (
        <p className="s1-cp-note" role="status">
          The company&apos;s total is the figure entered for this line, not the sum of its gases.
        </p>
      ) : null}
      {(trace.flags ?? []).includes("negative_refrigerant_emissions") ? (
        <p className="s1-cp-note" role="status">
          Negative balance: check the service records. The negative value is kept.
        </p>
      ) : null}
      {trace.method_mismatch ? (
        <p className="s1-cp-note" role="status">
          The company used another method, so only the outputs are compared.
        </p>
      ) : null}
      {(trace.steps ?? []).map((s) => (
        <StepView key={s.id} step={s} trace={trace} reported={reported} onOpenDocument={onOpenDocument} />
      ))}
      {/* A trace that stops before its results still ends on the reported total. A line held for its source choice has
          its summary figures under the panel instead. */}
      {reported && reported.total !== null && !(trace.steps ?? []).some((s) => (s.blocks ?? []).some((b) => b.id === "results.total"))
        && !(!trace.steps?.length && choices.some((c) => c.id === "ef_source")) ? (
        <ReportedLine block={LINE_TOTAL} name="Results · Line total" total={reported.total} />
      ) : null}
    </div>
    </NotAppliedProvider>
  );
}
