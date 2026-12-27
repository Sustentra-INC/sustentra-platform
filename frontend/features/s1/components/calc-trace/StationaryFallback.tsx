"use client";

import type { CalcGas, CalcLineGas, CalculationLine } from "../../api/recalculation";
import { periodText } from "./format";
import { formatGasTonnes, formatInputQuantity } from "../../utils/verificationTable";
import { CalculationMethod, DASH, EQUATION_NAME, EquationTable, GAS_ORDER, MASS_CONVERSION, Missing, RESULT_HEADS, Section, StationaryFoot, conversionText, massUnit, recordSize, totalHead, type Col, type StationaryExtras } from "./StationaryTrace";

/**
 * Claire's stationary layout filled from the line's summary numbers (`calculation_lines`), for while the step-by-step
 * trace loads or when it cannot: the same sections, the same Accept and Notes, so the old layout never shows. Every
 * figure is the backend's; the equations and the choices need the trace and appear once it is there. A line whose
 * records add up to 0 or less has no results, steps or method: its records show, everything after them is empty.
 */

const GAS_LABEL: Record<CalcGas, string> = { CO2: "CO₂", CH4: "CH₄", N2O: "N₂O" };
const qty = formatInputQuantity;
const stepTwo = (s: { from_unit: string; to_unit: string; factor: number } | undefined) => (s && conversionText({ value: s.factor, unit: `${s.to_unit}/${s.from_unit}` })) || DASH;
/** Step 3's conversion: from the factor's mass unit ("kg/MMBtu") to mt. */
const stepThree = (x: CalcLineGas) => MASS_CONVERSION.find((m) => m.value === massUnit(x.ef.unit.split("/")[0]))?.label ?? `× ${qty(x.unit_conversion)}`;
/** "Eq. 1", as the summary has it, in the sheet's words. */
const equationName = (text: string) => EQUATION_NAME[text.replace(/^Eq\. (\d).*$/, "eq_$1")] ?? text;
/** "650,000 therms", or empty where the units do not add up to one total. */
const amount = (q: { quantity: number | null; unit: string | null } | undefined) => (q && q.quantity !== null ? `${qty(q.quantity)} ${q.unit}` : DASH);

export function StationaryFallback({ line, extras, onOpenDocument }: { line: CalculationLine; extras: StationaryExtras; onOpenDocument?: (documentId: string, valueId?: string) => void }) {
  const company = line.company;
  const total = line.step1.total;
  const mine = (gas: CalcGas): CalcLineGas | undefined => line.step3?.gases.find((g) => g.gas === gas);
  const theirs = (gas: CalcGas): CalcLineGas | undefined => company?.step3.gases.find((g) => g.gas === gas);
  const val = (x: CalcLineGas | undefined, pick: (x: CalcLineGas) => string) => (x ? pick(x) : DASH);
  const gases = line.results ? GAS_ORDER.filter((g) => mine(g)) : GAS_ORDER;
  const share = `${line.consolidated_share_pct}%`;

  const perGas = (gas: CalcGas): Col[] => {
    const g = mine(gas);
    const c = theirs(gas);
    const sub = GAS_LABEL[gas];
    return [
      { key: "activity", head: "Activity data (unit converted)", company: val(c, (x) => `${qty(x.activity.value)} ${x.activity.unit}`), recomputed: val(g, (x) => `${qty(x.activity.value)} ${x.activity.unit}`), op: "×" },
      { key: "ef", head: "Emission factor", company: val(c, (x) => `${qty(x.ef.value)} ${x.ef.unit}`), recomputed: val(g, (x) => `${qty(x.ef.value)} ${x.ef.unit}`), op: "×" },
      { key: "conv", head: "Unit conversion", company: val(c, stepThree), recomputed: val(g, stepThree), op: "=" },
      { key: "mass", head: "Mass (mt)", company: val(c, (x) => formatGasTonnes(x.mass_t)), recomputed: val(g, (x) => formatGasTonnes(x.mass_t)), op: "×", result: true },
      { key: "gwp", head: "GWP", company: val(c, (x) => qty(x.gwp.value)), recomputed: val(g, (x) => qty(x.gwp.value)), op: "=" },
      {
        key: "co2e",
        head: `${sub} (mtCO₂e)`,
        company: val(c, (x) => formatGasTonnes(x.co2e_t)),
        recomputed: g ? (
          <>
            {formatGasTonnes(g.co2e_t)}
            {typeof g.difference_to_company_t === "number" && g.difference_to_company_t !== 0 ? <span className="s1-cp-diff"> ({g.difference_to_company_t > 0 ? "+" : "−"}{formatGasTonnes(Math.abs(g.difference_to_company_t))})</span> : null}
          </>
        ) : (
          DASH
        ),
        result: true,
      },
    ];
  };
  const perResult = (gas: CalcGas): Col[] => [
    { key: "mass", head: RESULT_HEADS.mass, company: formatGasTonnes(company?.results.mass_t[gas]), recomputed: formatGasTonnes(line.results?.mass_t[gas]) },
    { key: "co2e", head: RESULT_HEADS.co2e, company: formatGasTonnes(company?.results.gas_co2e_t[gas]), recomputed: formatGasTonnes(line.results?.gas_co2e_t[gas]), op: "×" },
    { key: "share", head: RESULT_HEADS.share, company: company ? share : DASH, recomputed: share, op: "=" },
    // The summary has no share-adjusted figure per gas for the company: it comes with the trace.
    { key: "mass_share", head: RESULT_HEADS.massShare, company: DASH, recomputed: formatGasTonnes(line.results?.share_adjusted?.mass_t[gas]), op: "gap", result: true },
    { key: "co2e_share", head: RESULT_HEADS.co2eShare, company: DASH, recomputed: formatGasTonnes(line.results?.share_adjusted?.co2e_t[gas]), result: true },
  ];

  return (
    <div className="s1-sp-detail" data-trace-state="summary">
      <CalculationMethod />

      <Section title="Step 1 · Activity data" aside={extras.companyFigures?.button}>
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
                    <td className="s1-sp-plus s1-sp-shade">{r.operator}</td>
                    <td className="s1-sp-shade">{r.quantity === null ? DASH : `${qty(Number(recordSize(r.counted_quantity, r.operator)))} ${r.unit}`}</td>
                  </tr>
                );
              })}
              <tr className="s1-sp-t1__total">
                <td>Total</td>
                <td>{company ? `${qty(company.activity.quantity)} ${company.activity.unit}` : <Missing />}</td>
                <td className="s1-sp-plus s1-sp-shade">=</td>
                <td className="s1-sp-shade is-result">
                  {amount(total)}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        {extras.companyFigures?.form}
      </Section>

      <Section title="Step 2 · Conversion">
        <EquationTable
          name="Step 2 · Conversion"
          cols={[
            { key: "a", head: "Activity data", company: company ? `${qty(company.activity.quantity)} ${company.activity.unit}` : DASH, recomputed: amount(total), op: "×" },
            { key: "f", head: "Unit conversion", company: stepTwo(company?.step2), recomputed: stepTwo(line.step2), op: "=" },
            { key: "c", head: "Activity data (unit converted)", company: company ? `${qty(company.step2.result.quantity)} ${company.step2.result.unit}` : DASH, recomputed: amount(line.step2?.result), result: true },
          ]}
        />
      </Section>

      <Section
        title="Step 3 · Emissions by gas"
        aside={
          <>
            <span className="s1-sp-pick">
              <span className="s1-sp-pick__label">Emission factor source</span> {line.step3?.gases[0]?.ef.source ?? DASH}
            </span>
            <span className="s1-sp-pick">
              <span className="s1-sp-pick__label">GWP set</span> {extras.gwpSet}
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
            <EquationTable cols={perGas(gas)} name={`Step 3 · ${GAS_LABEL[gas]}`} />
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
              Total mtCO₂e of {line.label} / {line.level2} / Scope 1
            </strong>
          </div>
          <EquationTable
            even
            name="Total"
            cols={[
              ...gases.map((gas, i): Col => ({ key: gas, head: totalHead(gas), company: DASH, recomputed: formatGasTonnes(line.results?.share_adjusted?.co2e_t[gas]), op: i < gases.length - 1 ? "+" : "=" })),
              { key: "total", head: RESULT_HEADS.total, company: formatGasTonnes(company?.results.total_co2e_t), recomputed: formatGasTonnes(line.results?.total_co2e_t), result: true },
            ]}
          />
        </div>
      </Section>

      <StationaryFoot extras={extras} lineKey={line.key} />
    </div>
  );
}
