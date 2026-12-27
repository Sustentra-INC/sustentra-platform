"use client";

import { Fragment, useContext, useRef, useState, type ReactNode } from "react";

import { decideInput, type CompanyValue, type LineDecisions, type LineTrace, type TraceBlock, type TraceChoice, type TraceColumn, type TraceInput, type TraceInputRow, type TraceOperand, type TraceOperation, type TraceOperator } from "../../api/calcTrace";
import { NoteButton } from "../Notes";
import { signoffKey } from "../../api/signoffs";
import { isExamined } from "../../types/verification";
import type { VerificationStore } from "../../verification/verificationStore";
import { SignOffContext, SignOffControl } from "../SignOff";
import { ChoicePills } from "./ChoicePills";
import { COMPANY_SOURCE_TEXT, CompanyValueControls, useWorkbookReader, WorkbookReader, WorkbookReadResult } from "./CompanyWorkbook";
import { InputActions } from "./InputActions";
import { LineHistory } from "./LineHistory";
import { NotAppliedNote, NotAppliedProvider } from "./NotApplied";
import { ReasonRow, useTraceActions } from "./TraceActions";
import { TraceSourceNote } from "./TraceSourceNote";
import { OperandValue } from "./TracePanel";
import { differenceText, operandText } from "./format";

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
const GAS_LABEL: Record<string, string> = { CO2: "CO₂", CH4: "CH₄", N2O: "N₂O" };
/** The order of the gases in Step 3, Results and the Total (Claire's spec, PRO-108). */
export const GAS_ORDER = ["CO2", "CH4", "N2O"] as const;
const METHOD_EQUATION = "Emissions (mtCO₂e) = Σ per gas [ Fuel × emission factor × GWP ], equation chosen per gas";

/** The method as the backend names it: its chosen route, with the edition of the factors it cites. */
function methodLabel(trace: LineTrace): string {
  const method = (trace.choices ?? []).find((c) => c.id === "method");
  const option = method?.options.find((o) => o.id === method.chosen);
  if (!option) return DASH;
  const cite = option.citation;
  const source = cite?.citation ?? cite?.dataset;
  return source ? `${option.label} · ${source}` : option.label;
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

/** The Notes button of a block, when the backend gives the box a thread. */
function BlockNotes({ block, name }: { block: TraceBlock | undefined; name: string }) {
  if (!block?.notes_key) return null;
  return <NoteButton target={{ type: "calc_box", key: block.notes_key }} name={name} />;
}

/* ------------------------------------------ a block as columns ------------------------------------------ */

const HEADS: Record<string, string> = {
  activity: "Activity data (unit converted)",
  ef: "Emission factor",
  hhv: "Heat content (HHV)",
  cc: "Carbon content (CC)",
  conversion: "Unit conversion",
  mass: "Mass (mt)",
  gwp: "GWP",
};

interface Ctx {
  inputs: Inputs;
  onOpenDocument?: OpenDocument;
}

/**
 * A block's working as columns: each term, then its result. The Company cell is "—" where the company gave no
 * working. `heads` replaces the trace's column labels by key.
 */
function blockCols(block: TraceBlock, ctx: Ctx, heads: Record<string, string> = HEADS): Col[] {
  const shape = block.recomputed ?? block.company;
  if (!shape) return [];
  const columns = new Map(block.columns.map((c) => [c.key, c]));
  const companyHasValue = hasValue(block.company);
  const head = (key: string) => heads[key] ?? columns.get(key)?.label ?? key;
  const cell = (side: Side, op: TraceOperation | undefined, operand: TraceOperand | undefined, isResult: boolean): ReactNode => {
    if (!op || !operand) return side === "company" ? DASH : <em className="s1-muted">Awaiting review</em>;
    return (
      <OperandValue
        operand={operand}
        column={columns.get(operand.column)}
        side={side}
        inputs={ctx.inputs}
        withDifference={side === "recomputed" && companyHasValue}
        isResult={isResult}
        allDifferences
        onOpenDocument={ctx.onOpenDocument}
      />
    );
  };
  const single = isSingle(shape);
  const out: Col[] = [];
  if (!single) {
    shape.terms.forEach((t, i) => {
      const next = shape.terms[i + 1];
      out.push({
        key: `${block.id}:${t.operand.column}:${i}`,
        head: head(t.operand.column),
        company: cell("company", block.company, block.company?.terms[i]?.operand, false),
        recomputed: cell("recomputed", block.recomputed, block.recomputed?.terms[i]?.operand, false),
        op: next ? (next.op ?? "×") : "=",
        heat: t.operand.column === "hhv",
      });
    });
  }
  out.push({
    key: `${block.id}:${shape.result.column}`,
    head: head(shape.result.column),
    company: cell("company", block.company, block.company?.result, true),
    recomputed: cell("recomputed", block.recomputed, block.recomputed?.result, true),
    result: true,
  });
  return out;
}

/* ------------------------------------------ Step 1 ------------------------------------------ */

const confirmed = (v: CompanyValue | undefined): v is CompanyValue & { value: number } =>
  Boolean(v) && (v?.status === "accepted" || v?.status === "edited") && isNumber(v?.value);

/** The value a record counts at: its size, the sign being its operator's (a credit of −5,000 reads − and 5,000). */
export const recordSize = (value: number | string, operator: TraceOperator | undefined) => (operator && typeof value === "number" ? Math.abs(value) : value);

/** Subtracting this record would take the line to 0 or less: the backend then returns no working to switch it back in. */
function emptiesLine(row: TraceInputRow, total: unknown): boolean {
  const value = row.recomputed?.value;
  return row.operator === "+" && isNumber(value) && isNumber(total) && total - 2 * Math.abs(value) <= Math.abs(value) * 1e-9;
}

/** A Step 1 record: its Period / Date, its + or − (a button that switches it where the reviewer can act), and its two values. */
function RecordRow({ input, row, total, company, children }: { input: TraceInput; row: TraceInputRow; /** Step 1's recomputed total. */ total: unknown; company: ReactNode; /** The recomputed cell. */ children: ReactNode }) {
  const actions = useTraceActions();
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const { operator } = row;
  const other: TraceOperator = operator === "+" ? "−" : "+";
  const label = `Operator of ${[row.period, row.label].filter(Boolean).join(" · ")}`;
  const blocked = emptiesLine(row, total) ? "Can't be changed: the accepted records would add up to 0 or less" : undefined;
  const close = () => {
    setOpen(false);
    button.current?.focus();
  };
  return (
    <>
      <tr>
        <td className="s1-sp-period">{row.period ?? DASH}</td>
        <td className="s1-sp-plus">
          {operator && actions && input.decidable === true && !blocked ? (
            <button ref={button} className="s1-button s1-button--icon s1-sp-add" type="button" aria-label={`${label}: ${operator}`} aria-expanded={open} onClick={() => setOpen(!open)}>
              {operator}
            </button>
          ) : operator ? (
            <span title={actions ? blocked : undefined}>{operator}</span>
          ) : null}
        </td>
        <td>{company}</td>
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

function Step1({ block, ctx, trace, companyFigures, companySource }: { trace: LineTrace; block: TraceBlock; ctx: Ctx; companyFigures?: StationaryExtras["companyFigures"]; companySource?: StationaryExtras["companySource"] }) {
  const reader = useWorkbookReader();
  const shape = block.recomputed ?? block.company;
  const input = shape?.result.input_id ? ctx.inputs[shape.result.input_id] : undefined;
  const rows: TraceInputRow[] = input?.rows ?? [];
  const column = block.columns.find((c) => c.key === shape?.result.column);
  const values = trace.company_values ?? [];
  const valueOf = (id: string) => values.find((v) => v.id === id);
  const total = valueOf("activity.total");
  const companyTotal = confirmed(total)
    ? operandText({ column: column?.key ?? "", value: total.value, unit: total.unit ?? undefined }, column)
    : hasValue(block.company)
      ? operandText(block.company!.result, column)
      : null;
  const recomputedTotal = block.recomputed ? (
    <OperandValue operand={block.recomputed.result} column={column} side="recomputed" inputs={{}} withDifference={hasValue(block.company) || confirmed(total)} isResult allDifferences onOpenDocument={ctx.onOpenDocument} />
  ) : (
    <em className="s1-muted">Awaiting review</em>
  );

  return (
    <Section
      title="Step 1 · Activity data"
      aside={
        <>
          {companyFigures?.button}
          <WorkbookReader reader={reader} />
          <BlockNotes block={block} name="Step 1" />
        </>
      }
    >
      <div className="s1-vw-scroll">
        <table className="s1-sp-t1" aria-label="Step 1 · Activity data">
          <thead>
            <tr>
              <th>Period / Date</th>
              <th>
                <span className="s1-cp-sr">Operator</span>
              </th>
              <th>Company values</th>
              <th>Recomputed (accepted values)</th>
            </tr>
          </thead>
          <tbody>
            {input && rows.map((r, i) => {
              const own = valueOf(`activity.record.${i + 1}`);
              const co = confirmed(own)
                ? operandText({ column: column?.key ?? "", value: own.value, unit: own.unit ?? undefined }, column)
                : r.company && r.company.value !== null && r.company.value !== undefined
                  ? operandText({ column: column?.key ?? "", value: r.company.value, unit: r.company.unit }, column)
                  : null;
              const rc = r.recomputed && r.recomputed.value !== null && r.recomputed.value !== undefined && r.recomputed.status !== "awaiting_review" && r.recomputed.status !== "suggested"
                ? operandText({ column: column?.key ?? "", value: recordSize(r.recomputed.value, r.operator), unit: r.recomputed.unit }, column)
                : null;
              const diff = confirmed(own) ? own.comparison?.difference : r.difference;
              const shown = diff === undefined || diff === null ? null : differenceText(diff, r.recomputed?.value, column?.display);
              return (
                <RecordRow
                  key={r.id}
                  input={input}
                  row={r}
                  total={block.recomputed?.result.value}
                  company={
                    <>
                      {co ? (confirmed(own) && own.source ? <TraceSourceNote label={co} side="company" source={own.source} onOpenDocument={ctx.onOpenDocument} /> : co) : <Missing />}
                      {own ? <CompanyValueControls value={own} /> : null}
                    </>
                  }
                >
                  {rc === null ? (
                    <em className="s1-muted">Awaiting review</em>
                  ) : (
                    <InputActions input={input} row={r} onOpenDocument={ctx.onOpenDocument}>
                      <TraceSourceNote label={rc} source={r.recomputed?.source} onOpenDocument={ctx.onOpenDocument} />
                    </InputActions>
                  )}
                  {shown ? <span className="s1-cp-diff"> ({shown})</span> : null}
                </RecordRow>
              );
            })}
            <tr className="s1-sp-t1__total">
              <td>Total</td>
              <td className="s1-sp-plus">=</td>
              <td>
                {companyTotal ? (confirmed(total) && total.source ? <TraceSourceNote label={companyTotal} side="company" source={total.source} onOpenDocument={ctx.onOpenDocument} /> : companyTotal) : <Missing />}
                {total ? <CompanyValueControls value={total} /> : null}
                {companySource ? <span className="s1-muted"> {COMPANY_SOURCE_TEXT[companySource]}</span> : null}
              </td>
              <td className="s1-sp-shade is-result">
                {input?.recomputed && block.recomputed ? <InputActions input={input} onOpenDocument={ctx.onOpenDocument}>{recomputedTotal}</InputActions> : recomputedTotal}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <WorkbookReadResult reader={reader} />
      {companyFigures?.form}
    </Section>
  );
}

/* ------------------------------------------ Step 2 ------------------------------------------ */

function Step2({ trace, block, ctx }: { trace: LineTrace; block: TraceBlock; ctx: Ctx }) {
  const cols = blockCols(block, ctx, { activity: "Activity data", factor: "Unit conversion", converted: "Activity data (unit converted)" });
  const choice = block.choice_id ? (trace.choices ?? []).find((c) => c.id === block.choice_id) : undefined;
  // The unit conversion the reviewer picks sits on the recomputed side, where Claire's design puts the select.
  const withSelect = choice && choice.options.length > 1 ? cols.map((c) => (c.key.includes(":factor:") ? { ...c, recomputed: <ChoicePills choice={choice} compact as="select" onOpenDocument={ctx.onOpenDocument} /> } : c)) : cols;
  return (
    <Section title="Step 2 · Conversion" aside={<BlockNotes block={block} name="Step 2" />}>
      <EquationTable cols={withSelect} name="Step 2 · Conversion" />
    </Section>
  );
}

/* ------------------------------------------ Step 3 ------------------------------------------ */

/** "eq_1" reads "Eq1": the short names Claire's design lists as Options. */
const shortEq = (option: TraceChoice["options"][number]) => option.id.replace(/^eq_(\d)$/, "Eq$1");

/** A gas's emissions and CO₂e on one row: the emission working to its mass, then × GWP = CO₂e. */
function gasCols(gas: string, emissions: TraceBlock, gwp: TraceBlock | undefined, ctx: Ctx): Col[] {
  const first = blockCols(emissions, ctx);
  const second = gwp ? blockCols(gwp, ctx, { gwp: "GWP" }) : [];
  const mass = first[first.length - 1];
  const gwpCol = second.find((c) => c.key.includes(":gwp:"));
  const co2e = second[second.length - 1];
  if (!mass) return first;
  const out = [...first.slice(0, -1), { ...mass, op: gwpCol ? "×" : undefined }];
  if (gwpCol) out.push({ ...gwpCol, op: "=" });
  if (co2e && co2e !== gwpCol) out.push({ ...co2e, head: `${GAS_LABEL[gas] ?? gas} (mtCO₂e)` });
  return out;
}

function Step3({ trace, blocks, gwpSet, efSource, ctx }: { trace: LineTrace; blocks: TraceBlock[]; gwpSet: string; efSource: string | null; ctx: Ctx }) {
  const emissions = (gas: string) => blocks.find((b) => b.id === `emissions.${gas}`);
  const gwpOf = (gas: string) => blocks.find((b) => b.id === `gwp.${gas}`);
  const gases = GAS_ORDER.filter((g) => emissions(g));
  const efChoice = (trace.choices ?? []).find((c) => c.id === "ef_source");
  const hhvChoice = (trace.choices ?? []).find((c) => c.id === "hhv_source");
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
          {hhvChoice ? (
            <span className="s1-sp-pick">
              <span className="s1-sp-pick__label">Heat content source</span>
              <ChoicePills choice={hhvChoice} compact as="select" onOpenDocument={ctx.onOpenDocument} />
            </span>
          ) : null}
          <span className="s1-sp-pick">
            <span className="s1-sp-pick__label">GWP set</span> {gwpSet}
          </span>
        </>
      }
    >
      {gases.map((gas) => {
        const block = emissions(gas)!;
        const choice = block.choice_id ? (trace.choices ?? []).find((c) => c.id === block.choice_id) : undefined;
        const available = choice?.options.filter((o) => o.available) ?? [];
        return (
          <div key={gas} className="s1-sp-gas">
            <div className="s1-sp-gas__head">
              <strong>{GAS_LABEL[gas] ?? gas}</strong>
              {choice ? (
                <>
                  <span className="s1-sp-pick__label">Equation</span>
                  <ChoicePills choice={choice} compact as="select" onOpenDocument={ctx.onOpenDocument} />
                  <span className="s1-sp-gas__opts">Options: {available.map(shortEq).join(", ")}</span>
                </>
              ) : null}
              <BlockNotes block={block} name={`Step 3 · ${GAS_LABEL[gas] ?? gas}`} />
            </div>
            <EquationTable cols={gasCols(gas, block, gwpOf(gas), ctx)} name={`Step 3 · ${GAS_LABEL[gas] ?? gas}`} />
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

function Results({ blocks, ctx }: { blocks: TraceBlock[]; ctx: Ctx }) {
  const find = (id: string) => blocks.find((b) => b.id === id);
  const total = find("results.total");
  const gasTotal = find("results.gas_total");
  const sum = find("results.sum");
  const gases = GAS_ORDER.filter((g) => find(`emissions.${g}`) || find(`results.gas.${g}.mass`));

  // A figure the line does not have is empty on either side, never 0. A difference goes on an output only.
  const cells = (figure: (side: Side) => Figure, output = false): Pick<Col, Side> => {
    const [company, recomputed] = [figure("company"), figure("recomputed")];
    const cell = (side: Side, f: Figure) =>
      f.operand && isKnown(f) ? (
        <OperandValue operand={f.operand} column={f.column} side={side} inputs={ctx.inputs} withDifference={output && isKnown(company)} isResult={output} onOpenDocument={ctx.onOpenDocument} />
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
    // The backend gives a biogenic CO₂ a company figure of 0 on a line the company reported nothing for: that is no figure.
    const reported = blocks.some((b) => b.id.split("#")[0] === `emissions.${gas}` && b.company);
    const shown = (figure: (side: Side) => Figure) => (side: Side) => (side === "company" && !reported ? {} : figure(side));
    const either = (first: Figure, second: Figure) => (isKnown(first) ? first : second);
    return [
      { key: "mass", head: RESULT_HEADS.mass, ...cells(shown((side) => either(figureOf(mass, side, termOf("mass")), figureOf(find(`emissions.${gas}`), side, resultOf)))) },
      { key: "co2e", head: RESULT_HEADS.co2e, ...cells(shown((side) => either(figureOf(co2e, side, termOf("co2e")), figureOf(find(`gwp.${gas}`), side, resultOf)))), op: "×" },
      { key: "share", head: RESULT_HEADS.share, ...cells(shown((side) => either(figureOf(mass, side, termOf("share")), side === "recomputed" ? share : {}))), op: "=" },
      { key: "mass_share", head: RESULT_HEADS.massShare, ...cells(shown((side) => figureOf(mass, side, resultOf)), true), op: "gap", result: true },
      { key: "co2e_share", head: RESULT_HEADS.co2eShare, ...cells(shown((side) => figureOf(co2e, side, resultOf)), true), result: true },
    ];
  };

  const ofGas = (gas: string) => (op: TraceOperation) => op.terms.find((t) => t.operand.step_ref === `results.gas.${gas}.co2e`)?.operand;
  const totalCols: Col[] = [
    ...gases.map((gas, i) => ({ key: gas, head: totalHead(gas), ...cells((side) => figureOf(gasTotal, side, ofGas(gas))), op: i < gases.length - 1 ? "+" : "=" })),
    // Without the per-gas total (a line the backend could not add it to), the line's own total.
    { key: "total", head: RESULT_HEADS.total, ...cells((side) => figureOf(gasTotal?.recomputed || gasTotal?.company ? gasTotal : total, side, resultOf), true), result: true },
  ];
  const totalName = gasTotal?.display_name ?? total?.display_name ?? total?.label;

  return (
    <Section
      title="Results"
      aside={
        <>
          {/* "Gases added" is not in the spec: its box is gone, the notes people left on it stay reachable. */}
          {sum?.notes_key ? <NoteButton target={{ type: "calc_box", key: sum.notes_key }} name="Results · gases added" onlyWithNotes /> : null}
          <BlockNotes block={total} name="Results" />
        </>
      }
    >
      {gases.map((gas) => {
        const biogenic = find(`results.gas.${gas}.biogenic`);
        return (
          <div key={gas} className="s1-sp-gas">
            <div className="s1-sp-gas__head">
              <strong>{GAS_LABEL[gas] ?? gas}</strong>
              <BlockNotes block={find(`gwp.${gas}`)} name={`Results · ${GAS_LABEL[gas] ?? gas}`} />
            </div>
            <EquationTable cols={perGas(gas)} name={`Results · ${GAS_LABEL[gas] ?? gas}`} even />
            {biogenic ? <EquationTable cols={blockCols(biogenic, ctx, { share: RESULT_HEADS.share })} name={biogenic.display_name ?? biogenic.label} /> : null}
          </div>
        );
      })}
      {totalName ? (
        <div className="s1-sp-gas">
          <div className="s1-sp-gas__head">
            <strong>{totalName}</strong>
          </div>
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
}

/** What a stationary panel gets from the page besides the trace: its Accept, the company-figures entry, Register finding. */
export interface StationaryExtras {
  /** "Kent Cannery · Natural gas": what the sign-off and notes name. */
  name: string;
  /** The backend's GWP wording (Methodology review's choice), shown as given. */
  gwpSet: string;
  accept: AcceptProps;
  /** "Edit company figures" until the "+" works: a small button in the Step 1 header, and its form under the table. */
  companyFigures?: { button: ReactNode; form: ReactNode };
  /** The line's `company_source`: where its company figures came from; null or absent when it shows none. */
  companySource?: "workbook" | "typed" | null;
  registerFinding?: () => void;
}

/**
 * Accept: records the examination (the line, and the Results box's fuel row once all its lines are) and signs the line
 * off. Once accepted it shows who and when, and Undo takes the examination back; a signed line keeps its sign-off pill.
 */
function AcceptButton({ accept, target, name }: { accept: AcceptProps; target: { type: "calc_line"; key: string }; name: string }) {
  const sign = useContext(SignOffContext);
  const [problem, setProblem] = useState<string | null>(null);
  const examined = isExamined(accept.store.examinations[accept.key]);
  const signed = Boolean(sign?.states.get(signoffKey(target))?.signed);
  const others = accept.rollup?.siblings.filter((k) => k !== accept.key) ?? [];
  async function run() {
    setProblem(null);
    accept.store.recordExamination(accept.key);
    if (accept.rollup && others.every((k) => isExamined(accept.store.examinations[k]))) accept.store.recordExamination(accept.rollup.key);
    if (sign && !sign.readOnly && !signed) {
      try {
        sign.onState(await sign.post(target, "sign"));
      } catch {
        setProblem("The examination is recorded, but the sign-off was not saved. Try Accept again.");
      }
    }
  }
  return (
    <>
      {signed ? <SignOffControl target={target} name={name} /> : null}
      {examined && signed ? null : (
        <button className="s1-button s1-button--pri" type="button" aria-label={`Accept ${name}`} onClick={() => void run()}>
          Accept
        </button>
      )}
      {examined ? (
        <button
          className="s1-linklike"
          type="button"
          onClick={() => {
            accept.store.clearExamination(accept.key);
            if (accept.rollup) accept.store.clearExamination(accept.rollup.key);
          }}
        >
          Undo examination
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

/** Accept, Notes, then Register finding: the foot of a stationary panel (the trace's and the summary's). */
export function StationaryFoot({ extras, lineKey }: { extras: StationaryExtras; lineKey: string }) {
  return (
    <div className="s1-sp-foot">
      <AcceptButton accept={extras.accept} target={{ type: "calc_line", key: lineKey }} name={extras.name} />
      <NoteButton target={{ type: "calc_line", key: lineKey }} name={extras.name} />
      {extras.registerFinding ? (
        <button className="s1-button" type="button" onClick={extras.registerFinding}>
          Register finding
        </button>
      ) : null}
    </div>
  );
}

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
  const { gwpSet } = extras;
  const ctx: Ctx = { inputs: trace.inputs ?? {}, onOpenDocument };
  const blocks = (trace.steps ?? []).flatMap((s) => s.blocks ?? []);
  const step1 = blocks.find((b) => b.id === "activity");
  const step2 = blocks.find((b) => b.id === "conversion");
  const efSource = Object.values(trace.inputs ?? {}).find((i) => i.id.startsWith("ef."))?.recomputed?.source;
  const efLabel = efSource ? (efSource.citation ?? efSource.dataset) || null : null;
  // A not-applied decision is said on its input or choice; one whose target is gone is said on the line.
  const notApplied = decisions?.not_applied ?? [];
  const choices = trace.choices ?? [];
  const here = (e: { target: string; id: string }) => (e.target === "choice" ? choices.some((c) => c.id === e.id) : Boolean(trace.inputs?.[e.id.split("/")[0]]));
  const onLine = notApplied.filter((e) => !here(e) || e.side === "company");

  return (
    <NotAppliedProvider entries={notApplied}>
      <div className="s1-sp-detail" data-trace-state={trace.state}>
        <NotAppliedNote entries={onLine} />
        {(trace.blocking ?? []).map((b) => (
          <p key={b.input_id} className="s1-cp-note" role="status">
            Awaiting review: {b.message}
          </p>
        ))}
        {trace.state === "partial" ? (
          <p className="s1-cp-note" role="status">
            Part of this line could not be calculated; what could be is shown.
          </p>
        ) : null}

        <Section title="Calculation method">
          <span className="s1-sp-pill">{methodLabel(trace)}</span>
          <p className="s1-sp-eqline">
            <span className="s1-sp-pick__label">Equation</span> <span className="s1-sp-code">{METHOD_EQUATION}</span>
          </p>
        </Section>

        {step1 ? <Step1 trace={trace} block={step1} ctx={ctx} companyFigures={extras.companyFigures} companySource={extras.companySource} /> : null}
        {step2 ? <Step2 trace={trace} block={step2} ctx={ctx} /> : null}
        <Step3 trace={trace} blocks={blocks} gwpSet={gwpSet} efSource={efLabel} ctx={ctx} />
        <Results blocks={blocks} ctx={ctx} />

        {engagementId ? <LineHistory engagementId={engagementId} lineKey={lineKey} version={trace} /> : null}
        <StationaryFoot extras={extras} lineKey={lineKey} />
      </div>
    </NotAppliedProvider>
  );
}
