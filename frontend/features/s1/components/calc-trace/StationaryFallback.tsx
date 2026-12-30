"use client";

import type { CalcGas, CalcLineGas, CalcLineStep1Row, CalculationLine } from "../../api/recalculation";
import { alignedDisplay, differenceText, formatNumber, periodText, shareText } from "./format";
import { WorkbookReader, WorkbookReadResult } from "./CompanyWorkbook";
import { formatInputQuantity } from "../../utils/verificationTable";
import { CalculationMethod, DASH, EQUATION_NAME, EquationTable, GAS_ORDER, MASS_CONVERSION, Missing, NOT_AVAILABLE, NotCounted, RESULT_HEADS, ReportedTotal, Section, StationaryFoot, conversionText, massUnit, recordSize, totalDifference, totalHead, totalNameOf, type Col, type StationaryExtras } from "./StationaryTrace";

/**
 * Claire's stationary layout filled from the line's summary numbers (`calculation_lines`), for while the step-by-step
 * trace loads or when it cannot: the same sections, the same Accept and Notes, so the old layout never shows. Every
 * figure is the backend's; the equations and the choices need the trace and appear once it is there. A line whose
 * records add up to 0 or less has no results, steps or method: its records show, everything after them is empty.
 */

const GAS_LABEL: Record<CalcGas, string> = { CO2: "CO₂", CH4: "CH₄", N2O: "N₂O" };
/** A value the summary has not (a factor or a GWP waiting for Methodology review) is empty, never 0. */
const qty = (value: number | null | undefined) => (value === null || value === undefined ? DASH : formatInputQuantity(value));
const known = (value: number | null | undefined): value is number => value !== null && value !== undefined;
/** Quantities, masses and mtCO₂e are written as the working writes them, so nothing changes its look when it opens. */
const FIXED = { dp: 2 };
const fixed = (value: number | null | undefined, unit: string) => (known(value) ? `${formatNumber(value, FIXED)} ${unit}` : DASH);
const co2e = (value: number | null | undefined) => fixed(value, "mtCO₂e");
/** A mass, with the decimals of the other side's. */
const mass = (value: number | null | undefined, other?: number | null) => (known(value) ? `${formatNumber(value, alignedDisplay({ sig: 6 }, value, other))} mt` : DASH);
/** "53.06 kg CO2 per MMBtu", as the summary has it, is "53.06 kg/MMBtu". */
const factorUnit = (unit: string) => unit.replace(/^(\S+) \S+ per /, "$1/").replace(/_/g, " ");
const stepTwo = (s: { from_unit: string; to_unit: string; factor: number } | undefined) => (s && conversionText({ value: s.factor, unit: `${s.to_unit}/${s.from_unit}` })) || DASH;
/** Step 3's conversion: from the factor's mass unit ("kg/MMBtu") to mt. */
const stepThree = (x: CalcLineGas) => MASS_CONVERSION.find((m) => m.value === massUnit(factorUnit(x.ef.unit).split("/")[0]))?.label ?? `× ${qty(x.unit_conversion)}`;
const factor = (x: CalcLineGas) => (known(x.ef.value) ? `${qty(x.ef.value)} ${factorUnit(x.ef.unit)}` : DASH);
/** "Eq. 1", as the summary has it, in the sheet's words. */
const equationName = (text: string) => EQUATION_NAME[text.replace(/^Eq\. (\d).*$/, "eq_$1")] ?? text;
/** "650,000 therms", or empty where the units do not add up to one total. */
const amount = (q: { quantity: number | null; unit: string | null } | undefined) => (q && q.quantity !== null ? fixed(q.quantity, q.unit ?? "") : DASH);

export function StationaryFallback({ line, extras, onOpenDocument }: { line: CalculationLine; extras: StationaryExtras; onOpenDocument?: (documentId: string, valueId?: string) => void }) {
  const company = line.company;
  // A line that mixes units or fuels has a conversion each, and no one total to add its records up to.
  const runs = line.step2?.runs ?? [];
  const summed = runs.length ? { quantity: null, unit: null } : line.step1.total;
  // With a part that could not be calculated, the served total leaves that part out: it is not the records' total.
  const total = line.failed_runs?.length ? { quantity: null, unit: null } : summed;
  // Nothing was calculated: Step 2 has no figure, not a 0 converted by 1.
  const nothing = Boolean(line.failed_runs?.length) && !line.step3?.gases.length;
  const noFactor = extras.noFactor ?? [];
  const mine = (gas: CalcGas): CalcLineGas | undefined => line.step3?.gases.find((g) => g.gas === gas);
  const theirs = (gas: CalcGas): CalcLineGas | undefined => company?.step3.gases.find((g) => g.gas === gas);
  const val = (x: CalcLineGas | undefined, pick: (x: CalcLineGas) => string) => (x ? pick(x) : DASH);
  // With nothing calculated each gas keeps its row, empty.
  const worked = line.results ? GAS_ORDER.filter((g) => mine(g)) : GAS_ORDER;
  const gases = worked.length ? worked : GAS_ORDER;
  const share = shareText(line.consolidated_share_pct);
  // A share a reviewer typed on the line is Sustentra's side only; the company's own comes with the trace.
  const companyShare = company && line.consolidated_share_source?.kind !== "entered" ? share : DASH;
  // What a reviewer decided on a record: its operator (the row keeps the record's own sign) and its value.
  const applied = line.decisions?.applied ?? [];
  const decided = (r: CalcLineStep1Row, side: "operator" | "recomputed") => applied.find((e) => e.id.replace(/^activity\.total#[^/]*/, "activity.total") === `activity.total/${r.document_id}/${r.candidate_id}` && e.side === side && e.status !== "rejected")?.value;
  // The records as their documents print them, as the working shows them; not once a reviewer changed one on the line.
  const units = new Set(line.step1.rows.map((r) => r.printed?.unit));
  const [printedUnit] = units;
  const asPrinted = !runs.length && !line.failed_runs?.length && units.size === 1 && printedUnit && line.step2?.factor === 1 && !applied.some((e) => /^(activity|unit_conversion)/.test(e.id))
    ? { unit: printedUnit, total: line.step1.rows.reduce((sum, r) => sum + r.printed!.quantity, 0) }
    : null;
  const printedStep = asPrinted && known(summed.quantity) && asPrinted.total ? conversionText({ value: Number((summed.quantity / asPrinted.total).toPrecision(6)), unit: `${summed.unit}/${asPrinted.unit}` }) : undefined;
  const record = (r: CalcLineStep1Row) => {
    const value = decided(r, "recomputed");
    const counted = typeof value === "number" ? value : r.counted_quantity;
    const switched = decided(r, "operator");
    const operator: "+" | "−" | undefined = switched === "+" || switched === "−" ? switched : typeof value === "number" ? (value < 0 ? "−" : "+") : r.operator;
    if (asPrinted) return { operator, size: fixed(Number(recordSize(r.printed!.quantity, operator)), asPrinted.unit) };
    return { operator, size: r.quantity === null && typeof value !== "number" ? DASH : fixed(Number(recordSize(counted, operator)), (typeof value === "number" ? (summed.unit ?? r.unit) : r.unit)) };
  };

  const perGas = (gas: CalcGas, g: CalcLineGas | undefined): Col[] => {
    const c = theirs(gas);
    const sub = GAS_LABEL[gas];
    // The worked part of a line is not compared with the company's whole figure.
    const difference = g && !line.failed_runs?.length ? differenceText(g.difference_to_company_t, g.co2e_t, FIXED) : null;
    const cols: Col[] = [
      { key: "activity", head: "Activity data (unit converted)", company: val(c, (x) => `${qty(x.activity.value)} ${x.activity.unit}`), recomputed: val(g, (x) => `${qty(x.activity.value)} ${x.activity.unit}`), op: "×" },
      { key: "ef", head: "Emission factor", company: val(c, factor), recomputed: val(g, factor), op: "×" },
      { key: "conv", head: "Unit conversion", company: val(c, stepThree), recomputed: val(g, stepThree), op: "=" },
      { key: "mass", head: "Mass (mt)", company: val(c, (x) => mass(x.mass_t, g?.mass_t)), recomputed: val(g, (x) => mass(x.mass_t, c?.mass_t)), op: "×", result: true },
      { key: "gwp", head: "GWP", company: val(c, (x) => qty(x.gwp.value)), recomputed: val(g, (x) => qty(x.gwp.value)), op: "=" },
      {
        key: "co2e",
        head: `${sub} (mtCO₂e)`,
        company: val(c, (x) => co2e(x.co2e_t)),
        recomputed: g ? (
          <>
            {co2e(g.co2e_t)}
            {difference ? <span className="s1-cp-diff"> ({difference})</span> : null}
          </>
        ) : (
          DASH
        ),
        result: true,
      },
    ];
    // Biogenic CO₂ stops at its mass, as in the working: it has no GWP and counts 0.
    return g?.biogenic ? cols.slice(0, 4).map((col) => (col.key === "mass" ? { ...col, op: undefined } : col)) : cols;
  };
  const difference = differenceText(totalDifference(extras.reported, line.results?.total_co2e_t), line.results?.total_co2e_t, FIXED);
  const perResult = (gas: CalcGas): Col[] => [
    { key: "mass", head: RESULT_HEADS.mass, company: mass(company?.results.mass_t[gas], line.results?.mass_t[gas]), recomputed: mass(line.results?.mass_t[gas], company?.results.mass_t[gas]) },
    { key: "co2e", head: RESULT_HEADS.co2e, company: co2e(company?.results.gas_co2e_t[gas]), recomputed: co2e(line.results?.gas_co2e_t[gas]), op: "×" },
    { key: "share", head: RESULT_HEADS.share, company: companyShare, recomputed: share, op: "=" },
    // The summary has no share-adjusted figure per gas for the company: it comes with the trace.
    { key: "mass_share", head: RESULT_HEADS.massShare, company: DASH, recomputed: mass(line.results?.share_adjusted?.mass_t[gas]), op: "gap", result: true },
    { key: "co2e_share", head: RESULT_HEADS.co2eShare, company: DASH, recomputed: co2e(line.results?.share_adjusted?.co2e_t[gas]), result: true },
  ];

  return (
    <div className="s1-sp-detail" data-trace-state="summary">
      {extras.notCounted ? <NotCounted /> : null}
      {noFactor.map((f) => (
        <p key={f.message} className="s1-cp-note" role="status">
          Not available: {f.message}
        </p>
      ))}
      <CalculationMethod />

      <Section
        title="Step 1 · Activity data"
        aside={
          <>
            {extras.companyFigures?.button}
            <WorkbookReader />
          </>
        }
      >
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
              {line.step1.rows.map((r, i) => {
                const { operator, size } = record(r);
                const period = (r.date_missing ? null : periodText(r.period_start, r.period_end)) ?? DASH;
                return (
                  <tr key={`${r.document_id}:${i}`}>
                    <td className="s1-sp-period">
                      {extras.openRecords || onOpenDocument ? (
                        <button
                          className="s1-linklike"
                          type="button"
                          aria-label={`${period} · ${r.file_name ?? r.document_id}`}
                          onClick={() => (extras.openRecords ? extras.openRecords() : onOpenDocument?.(r.document_id, r.candidate_id ?? undefined))}
                        >
                          {period}
                        </button>
                      ) : (
                        period
                      )}
                    </td>
                    <td>
                      <Missing />
                    </td>
                    <td className="s1-sp-plus s1-sp-shade">{operator}</td>
                    <td className="s1-sp-shade">{size}</td>
                  </tr>
                );
              })}
              <tr className="s1-sp-t1__total">
                <td>Total</td>
                {/* A line that is not counted, or that mixes units, is served without the company activity it has: never "not reported". */}
                <td>{company ? fixed(company.activity.quantity, company.activity.unit) : extras.notCounted || extras.companySource ? DASH : <Missing />}</td>
                <td className="s1-sp-plus s1-sp-shade">=</td>
                <td className="s1-sp-shade is-result">
                  {asPrinted ? fixed(asPrinted.total, asPrinted.unit) : amount(total)}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <WorkbookReadResult />
        {extras.companyFigures?.form}
      </Section>

      <Section title="Step 2 · Conversion">
        {(nothing ? [undefined] : runs.length ? runs : [line.step2]).map((own, i) => (
          <EquationTable
            key={i}
            name="Step 2 · Conversion"
            cols={[
              { key: "a", head: "Activity data", company: company ? `${qty(company.activity.quantity)} ${company.activity.unit}` : DASH, recomputed: asPrinted ? `${qty(asPrinted.total)} ${asPrinted.unit}` : own && "activity" in own ? `${qty(own.activity.quantity)} ${own.activity.unit}` : known(summed.quantity) && !nothing ? `${qty(summed.quantity)} ${summed.unit}` : DASH, op: "×" },
              { key: "f", head: "Unit conversion", company: stepTwo(company?.step2), recomputed: printedStep ?? stepTwo(own), op: "=" },
              { key: "c", head: "Activity data (unit converted)", company: company ? fixed(company.step2.result.quantity, company.step2.result.unit) : DASH, recomputed: amount(own?.result), result: true },
            ]}
          />
        ))}
      </Section>

      <Section
        title="Step 3 · Emissions by gas"
        aside={
          <>
            <span className="s1-sp-pick">
              <span className="s1-sp-pick__label">Emission factor source</span> {line.step3?.gases[0]?.ef.source ?? DASH}
            </span>
            <span className="s1-sp-pick">
              <span className="s1-sp-pick__label">GWP set</span> {line.gwp_set ? `IPCC ${line.gwp_set.id}` : (extras.gwpSet ?? DASH)}
            </span>
          </>
        }
      >
        {gases.map((gas) => (
          <div key={gas} className="s1-sp-gas">
            <div className="s1-sp-gas__head">
              <strong>{GAS_LABEL[gas]}</strong>
              {line.method?.equations[gas] ? (
                <>
                  <span className="s1-sp-pick__label">Equation</span> {equationName(line.method.equations[gas])}
                </>
              ) : null}
            </div>
            {(runs.length ? (line.step3?.gases.filter((g) => g.gas === gas) ?? []) : [mine(gas)]).map((g, i) => (
              <EquationTable key={i} cols={perGas(gas, g)} name={`Step 3 · ${GAS_LABEL[gas]}`} />
            ))}
          </div>
        ))}
      </Section>

      <Section title="Results">
        {gases.map((gas) => (
          <div key={gas} className="s1-sp-gas">
            <div className="s1-sp-gas__head">
              <strong>{GAS_LABEL[gas]}</strong>
            </div>
            <EquationTable cols={perResult(gas)} name={`Results · ${GAS_LABEL[gas]}`} even />
          </div>
        ))}
        <div className="s1-sp-gas">
          <div className="s1-sp-gas__head">
            <strong>
              {totalNameOf(line)}
            </strong>
          </div>
          <EquationTable
            even
            name="Total"
            cols={[
              ...gases.map((gas, i): Col => ({ key: gas, head: totalHead(gas), company: DASH, recomputed: co2e(line.results?.share_adjusted?.co2e_t[gas]), op: i < gases.length - 1 ? "+" : "=" })),
              { key: "total", head: RESULT_HEADS.total, company: <ReportedTotal reported={extras.reported} />, recomputed: noFactor.length && !known(line.results?.total_co2e_t) ? NOT_AVAILABLE : (
                <>
                  {co2e(line.results?.total_co2e_t)}
                  {difference ? <span className="s1-cp-diff"> ({difference})</span> : null}
                </>
              ), result: true },
            ]}
          />
        </div>
      </Section>

      <StationaryFoot extras={extras} lineKey={line.key} />
    </div>
  );
}
