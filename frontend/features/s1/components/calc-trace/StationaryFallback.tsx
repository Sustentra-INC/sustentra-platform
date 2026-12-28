"use client";

import type { CalcGas, CalcLineGas, CalculationLine } from "../../api/recalculation";
import { formatGasTonnes, formatInputQuantity, formatShare } from "../../utils/verificationTable";
import { DASH, EquationTable, Missing, Section, StationaryFoot, type Col, type StationaryExtras } from "./StationaryTrace";

/**
 * Claire's stationary layout filled from the line's summary numbers (`calculation_lines`), for while the step-by-step
 * trace loads or when it cannot: the same sections, the same Accept and Notes, so the old layout never shows. Every
 * figure is the backend's; the equations and the choices need the trace and appear once it is there.
 */

const GAS_LABEL: Record<CalcGas, string> = { CO2: "CO₂", CH4: "CH₄", N2O: "N₂O" };
const GAS_ORDER: CalcGas[] = ["CH4", "N2O", "CO2"];
const METHOD_EQUATION = "Emissions (mtCO₂e) = Σ per gas [ Fuel × emission factor × GWP ], equation chosen per gas";
const qty = formatInputQuantity;
const factorText = (v: number) => (v === 1 ? "×1" : `×${qty(v)}`);
const period = (start: string | null, end: string | null) => (!start || !end ? (start ?? end ?? "No service period") : start === end ? start : `${start} to ${end}`);

export function StationaryFallback({ line, extras, onOpenDocument }: { line: CalculationLine; extras: StationaryExtras; onOpenDocument?: (documentId: string, valueId?: string) => void }) {
  const company = line.company;
  const total = line.step1.total;
  const mine = (gas: CalcGas): CalcLineGas | undefined => line.step3.gases.find((g) => g.gas === gas);
  const theirs = (gas: CalcGas): CalcLineGas | undefined => company?.step3.gases.find((g) => g.gas === gas);
  const val = (x: CalcLineGas | undefined, pick: (x: CalcLineGas) => string) => (x ? pick(x) : DASH);
  const gases = GAS_ORDER.filter((g) => mine(g));

  const perGas = (gas: CalcGas): Col[] => {
    const g = mine(gas);
    const c = theirs(gas);
    const sub = GAS_LABEL[gas];
    return [
      { key: "activity", head: "Activity data (unit converted)", company: val(c, (x) => `${qty(x.activity.value)} ${x.activity.unit}`), recomputed: val(g, (x) => `${qty(x.activity.value)} ${x.activity.unit}`), op: "×" },
      { key: "ef", head: "Emission factor", company: val(c, (x) => `${qty(x.ef.value)} ${x.ef.unit}`), recomputed: val(g, (x) => `${qty(x.ef.value)} ${x.ef.unit}`), op: "×" },
      { key: "conv", head: "Unit conversion", company: val(c, (x) => factorText(x.unit_conversion)), recomputed: val(g, (x) => factorText(x.unit_conversion)), op: "=" },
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
    { key: "mass", head: "Mass (mt)", company: company ? formatGasTonnes(company.results.mass_t[gas]) : DASH, recomputed: formatGasTonnes(line.results.mass_t[gas]), op: "gap" },
    { key: "co2e", head: "mtCO₂e", company: company ? formatGasTonnes(company.results.gas_co2e_t[gas]) : DASH, recomputed: formatGasTonnes(line.results.gas_co2e_t[gas]) },
  ];

  return (
    <div className="s1-sp-detail" data-trace-state="summary">
      <Section title="Calculation method">
        <span className="s1-sp-pill">{line.method.route}</span>
        <p className="s1-sp-eqline">
          <span className="s1-sp-pick__label">Equation</span> <span className="s1-sp-code">{METHOD_EQUATION}</span>
        </p>
      </Section>

      <Section title="Step 1 · Activity data" aside={extras.companyFigures?.button}>
        <div className="s1-vw-scroll">
          <table className="s1-sp-t1" aria-label="Step 1 · Activity data">
            <thead>
              <tr>
                <th>Record</th>
                <th aria-hidden />
                <th>Company values</th>
                <th>Recomputed (accepted values)</th>
              </tr>
            </thead>
            <tbody>
              {line.step1.rows.map((r, i) => (
                <tr key={`${r.document_id}:${i}`}>
                  <td className="s1-cp-wrap">
                    {onOpenDocument ? (
                      <button className="s1-linklike" type="button" onClick={() => onOpenDocument(r.document_id, r.candidate_id ?? undefined)}>
                        {period(r.period_start, r.period_end)}
                      </button>
                    ) : (
                      period(r.period_start, r.period_end)
                    )}
                  </td>
                  <td className="s1-sp-plus">
                    <button className="s1-button s1-button--icon s1-sp-add" type="button" disabled aria-label={`Add company value for ${period(r.period_start, r.period_end)}`}>
                      +
                    </button>
                  </td>
                  <td>
                    <Missing />
                  </td>
                  <td className="s1-sp-shade">{r.quantity === null ? DASH : `${qty(r.counted_quantity)} ${r.unit}`}</td>
                </tr>
              ))}
              <tr className="s1-sp-t1__total">
                <td>Total</td>
                <td className="s1-sp-plus">=</td>
                <td>{company ? `${qty(company.activity.quantity)} ${company.activity.unit}` : <Missing />}</td>
                <td className="s1-sp-shade is-result">
                  {qty(total.quantity)} {total.unit}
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
            { key: "a", head: "Activity data", company: company ? `${qty(company.activity.quantity)} ${company.activity.unit}` : DASH, recomputed: `${qty(total.quantity)} ${total.unit}`, op: "×" },
            { key: "f", head: "Unit conversion", company: company ? factorText(company.step2.factor) : DASH, recomputed: factorText(line.step2.factor), op: "=" },
            { key: "c", head: "Activity data (unit converted)", company: company ? `${qty(company.step2.result.quantity)} ${company.step2.result.unit}` : DASH, recomputed: `${qty(line.step2.result.quantity)} ${line.step2.result.unit}`, result: true },
          ]}
        />
      </Section>

      <Section
        title="Step 3 · Emissions by gas"
        aside={
          <>
            <span className="s1-sp-pick">
              <span className="s1-sp-pick__label">Emission factor source</span> {line.step3.gases[0]?.ef.source ?? DASH}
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
              {line.method.equations[gas] ? (
                <>
                  <span className="s1-sp-pick__label">Equation</span> {line.method.equations[gas]}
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
            <EquationTable cols={perResult(gas)} name={`Results · ${GAS_LABEL[gas]}`} />
          </div>
        ))}
        <div className="s1-sp-gas">
          <div className="s1-sp-gas__head">
            <strong>
              Total mtCO₂e of {line.label} / {line.level2} / Scope 1
            </strong>
          </div>
          <EquationTable
            name="Total"
            cols={[
              { key: "sum", head: "Gases added (mtCO₂e)", company: company ? formatGasTonnes(company.results.sum_co2e_t) : DASH, recomputed: formatGasTonnes(line.results.sum_co2e_t), op: "×" },
              { key: "share", head: "Consolidated share", company: formatShare(line.consolidated_share_pct), recomputed: formatShare(line.consolidated_share_pct), op: "=" },
              { key: "total", head: "Total (mtCO₂e)", company: company ? formatGasTonnes(company.results.total_co2e_t) : DASH, recomputed: formatGasTonnes(line.results.total_co2e_t), result: true },
            ]}
          />
        </div>
      </Section>

      <StationaryFoot extras={extras} lineKey={line.key} />
    </div>
  );
}
