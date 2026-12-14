"use client";

import { ArrowDownRight, ArrowUpRight, ChevronRight, X } from "lucide-react";
import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";

import type { CalcGas, CalcLineGas, CalcLineStatus, CalculationLine, RecalcComparison } from "../api/recalculation";
import type { RecalculationSettings } from "../types";
import type { TeamMember } from "../types/engagement";
import { reportedRecordKey } from "../utils/reportedRecordKey";
import { differs, examinationKey, formatGasTonnes, formatInputQuantity, formatSignedGasTonnes } from "../utils/verificationTable";
import type { VerificationStore } from "../verification/verificationStore";
import { NoteButton } from "./Notes";

/**
 * The calculation panel in Verification results (backend mode), laid out as Claire's design
 * (13 Dec 2026). Only stationary combustion has the template for now, so it is the only panel;
 * no other category opens one. Every number and status is the backend's (`calculation_lines`,
 * `comparisons`): this file only formats and lays them out.
 */

const STATIONARY = {
  title: "Scope 1 › Stationary combustion",
  comparisonKey: "stationary_combustion_total",
  category: "stationary",
} as const;

const GAS_LABEL: Record<CalcGas, string> = { CO2: "CO₂", CH4: "CH₄", N2O: "N₂O" };
/** The order Claire's design lists the gases in. */
const GAS_ORDER: CalcGas[] = ["CH4", "N2O", "CO2"];
const GWP_SETS = [
  { value: "AR4", label: "IPCC AR4" },
  { value: "AR5", label: "IPCC AR5" },
  { value: "AR6", label: "IPCC AR6" },
];
const EF_SOURCES = ["EPA GHG Emission Factors Hub 2025"];
const EQUATIONS: Record<string, string> = { Eq1: "Eq1 · Fuel × EF", Eq2: "Eq2 · Fuel × HHV × EF", Eq3: "Eq3 · Fuel × CC × 44/12" };
const EQUATION_OPTIONS: Record<CalcGas, string[]> = { CH4: ["Eq1", "Eq2"], N2O: ["Eq1", "Eq2"], CO2: ["Eq1", "Eq2", "Eq3"] };
const METHOD = "EPA stationary combustion guidance (2023)";
const METHOD_EQUATION = "Emissions (mtCO₂e) = Σ per gas [ Fuel × emission factor × GWP ], equation chosen per gas";

const qty = formatInputQuantity;

function factorText(value: number): string {
  return value === 1 ? "×1" : `×${qty(value)}`;
}

function period(start: string | null, end: string | null): string {
  if (!start || !end) return start ?? end ?? "No service period";
  return start === end ? start : `${start} to ${end}`;
}

/** How the fuel's activity data is recorded: gas arrives on metered bills, the rest by delivery. */
function dataSource(fuel: string): string {
  return /natural gas/i.test(fuel) ? "Metered bills" : "Deliveries";
}

function comparisonStatus(c: RecalcComparison | undefined): CalcLineStatus | null {
  if (!c) return null;
  if (c.status === "exceeds_tolerance") return "above";
  if (c.status === "within_tolerance") return "within";
  if (c.status === "not_reported") return "not_reported";
  return null;
}

/** A difference as the design shows it: the figure only. The arrow and colour carry the direction and the backend's verdict. */
function DiffChip({ value, status }: { value: number | null; status: CalcLineStatus | null }) {
  if (value === null) return <span>{DASH}</span>;
  const Arrow = value > 0 ? ArrowUpRight : ArrowDownRight;
  const quiet = !differs(value);
  return (
    <span className={`s1-vw-delta${quiet ? " s1-vw-delta--zero" : status === "above" ? "" : " s1-vw-delta--below"}`}>
      {quiet ? null : <Arrow className="s1-vw-ico" aria-hidden />}
      {quiet ? "0" : formatSignedGasTonnes(value)}
    </span>
  );
}

const DASH = "—";
const Missing = () => <span className="s1-sp-missing">not reported</span>;

function Section({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="s1-sp-sec">
      <header className="s1-sp-sec__head">
        <h4 className="s1-sp-sec__title">{title}</h4>
        <span className="s1-sp-sec__aside">{aside}</span>
      </header>
      <div className="s1-sp-sec__body">{children}</div>
    </section>
  );
}

/** Company and Recomputed rows of one equation: value columns with the operator that follows each. */
interface Col {
  head: string;
  company: ReactNode;
  recomputed: ReactNode;
  /** The operator after this column. */
  op?: string;
  /** A boxed result column. */
  result?: boolean;
  /** The two figures, when both sides are numbers: a difference shows after the Recomputed one. */
  nums?: { company: number | null | undefined; recomputed: number; format: (n: number) => string };
}

/** The Recomputed figure minus the Company figure, in the red state colour, when the two differ: " (−577.3)". */
function Diff({ company, recomputed, format }: { company: number | null | undefined; recomputed: number; format: (n: number) => string }) {
  if (company === null || company === undefined) return null;
  const d = recomputed - company;
  if (Math.abs(d) <= 1e-9 * Math.max(Math.abs(company), Math.abs(recomputed))) return null;
  const text = format(Math.abs(d));
  if (Number(text.replace(/[,−]/g, "")) === 0) return null;
  return <span className="s1-vw-red"> ({d < 0 ? "−" : "+"}{text})</span>;
}

function EquationTable({ cols, hasCompany, wide = false }: { cols: Col[]; hasCompany: boolean; wide?: boolean }) {
  const row = (side: "co" | "re") =>
    cols.map((c, i) => (
      <Fragment key={`${side}${i}`}>
        <td className={`s1-sp-v${c.result ? " is-result" : ""}`}>
          {side === "co" && !hasCompany ? DASH : side === "co" ? c.company : c.recomputed}
          {side === "re" && hasCompany && c.nums ? <Diff {...c.nums} /> : null}
        </td>
        {c.op === "gap" ? <td className="s1-sp-gap" /> : c.op ? <td className="s1-sp-op">{c.op}</td> : null}
      </Fragment>
    ));
  return (
    <div className="s1-vw-scroll">
      <table className={`s1-sp-eq${wide ? " s1-sp-eq--wide" : ""}`}>
        <thead>
          <tr>
            <th className="s1-sp-sidecol" />
            {cols.map((c, i) => (
              <Fragment key={i}>
                <th className={`s1-sp-h${c.result ? " is-result" : ""}`}>{c.head}</th>
                {c.op === "gap" ? <th className="s1-sp-gap" /> : c.op ? <th className="s1-sp-op" /> : null}
              </Fragment>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr>
            <td className="s1-sp-side">Company</td>
            {row("co")}
          </tr>
          <tr className="s1-sp-re">
            <td className="s1-sp-side">Recomputed</td>
            {row("re")}
          </tr>
        </tbody>
      </table>
    </div>
  );
}

const CONVERSION_LADDER = [0.000001, 0.00001, 0.0001, 0.001, 0.01, 0.1, 1, 10, 100, 1000];

/** The recomputed side's unit conversion: the backend's factor, or another power of ten the reviewer picks. */
function ConversionSelect({ label, factor, value, onChange }: { label: string; factor: number; value: number; onChange: (v: number) => void }) {
  const same = (a: number, b: number) => Math.abs(a - b) <= 1e-12 * Math.max(Math.abs(a), Math.abs(b));
  const options = (CONVERSION_LADDER.some((f) => same(f, factor)) ? CONVERSION_LADDER : [...CONVERSION_LADDER, factor].sort((a, b) => a - b)).map((f) => ({
    f: same(f, factor) ? factor : f,
  }));
  return (
    <select className="s1-sp-select" aria-label={label} value={String(value)} onChange={(e) => onChange(Number(e.target.value))}>
      {options.map(({ f }) => (
        <option key={f} value={String(f)}>
          {factorText(f)}
        </option>
      ))}
    </select>
  );
}

function Pick({ label, value, options, onChange }: { label: string; value: string; options: { value: string; label: string; disabled?: boolean }[]; onChange?: (v: string) => void }) {
  return (
    <label className="s1-sp-pick">
      <span className="s1-sp-pick__label">{label}</span>
      <select className="s1-sp-select" value={value} disabled={!onChange} onChange={(e) => onChange?.(e.target.value)}>
        {options.map((o) => (
          <option key={o.value} value={o.value} disabled={o.disabled}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  );
}

function Notes({ line, part, name }: { line: CalculationLine; part: string; name: string }) {
  return <NoteButton target={{ screen: "verification", key: `line:${line.key}:${part}` }} name={`${line.level2} · ${line.label} · ${name}`} label="Notes" />;
}

/** One gas of the recomputed side after the reviewer's unit conversions: the backend's figures scaled by them. */
interface RecomputedGas {
  activity: number;
  mass: number;
  co2e: number;
}

function Step3({
  line,
  gwpSet,
  gwpBusy,
  gwpError,
  onGwp,
  recomputedGas,
  factors,
  onFactor,
}: {
  line: CalculationLine;
  gwpSet: string;
  gwpBusy: boolean;
  gwpError: string | null;
  onGwp: (value: string) => void;
  /** The recomputed side of each gas, with the reviewer's unit conversion applied. */
  recomputedGas: (gas: CalcGas) => RecomputedGas | undefined;
  factors: Partial<Record<CalcGas, number>>;
  onFactor: (gas: CalcGas, value: number) => void;
}) {
  const theirs = (gas: CalcGas): CalcLineGas | undefined => line.company?.step3.gases.find((g) => g.gas === gas);
  const mine = (gas: CalcGas): CalcLineGas | undefined => line.step3.gases.find((g) => g.gas === gas);
  return (
    <Section
      title="Step 3 · Emissions by gas"
      aside={
        <>
          <Pick label="Emission factor source" value={EF_SOURCES[0]} options={EF_SOURCES.map((v) => ({ value: v, label: v }))} />
          <Pick label="GWP set" value={gwpSet} options={GWP_SETS} onChange={gwpBusy ? undefined : onGwp} />
          <Notes line={line} part="step3" name="Step 3" />
        </>
      }
    >
      {gwpError ? (
        <p className="s1-vw-red" role="alert">
          {gwpError}
        </p>
      ) : null}
      {GAS_ORDER.map((gas) => {
        const g = mine(gas);
        const r = recomputedGas(gas);
        const c = theirs(gas);
        const sub = GAS_LABEL[gas];
        const val = (x: CalcLineGas | undefined, pick: (x: CalcLineGas) => string) => (x ? pick(x) : DASH);
        const activity: Col = {
          head: "Activity data (unit converted)",
          company: val(c, (x) => `${qty(x.activity.value)} ${x.activity.unit}`),
          recomputed: r && g ? `${qty(r.activity)} ${g.activity.unit}` : DASH,
          op: "×",
          nums: r ? { company: c?.activity.value, recomputed: r.activity, format: qty } : undefined,
        };
        const unit: Col = {
          head: "Unit conversion",
          company: val(c, (x) => factorText(x.unit_conversion)),
          recomputed: g ? <ConversionSelect label={`Unit conversion, ${sub}`} factor={g.unit_conversion} value={factors[gas] ?? g.unit_conversion} onChange={(v) => onFactor(gas, v)} /> : DASH,
          op: "=",
        };
        const tail: Col[] = [
          {
            head: "Mass (mt)",
            company: val(c, (x) => formatGasTonnes(x.mass_t)),
            recomputed: r ? formatGasTonnes(r.mass) : DASH,
            op: "×",
            result: true,
            nums: r ? { company: c?.mass_t, recomputed: r.mass, format: formatGasTonnes } : undefined,
          },
          { head: "GWP", company: val(c, (x) => qty(x.gwp.value)), recomputed: val(g, (x) => qty(x.gwp.value)), op: "=" },
          {
            head: `${sub} (mtCO₂e)`,
            company: val(c, (x) => formatGasTonnes(x.co2e_t)),
            recomputed: r ? formatGasTonnes(r.co2e) : DASH,
            result: true,
            nums: r ? { company: c?.co2e_t, recomputed: r.co2e, format: formatGasTonnes } : undefined,
          },
        ];
        const cols: Col[] = [
          activity,
          {
            head: "Emission factor",
            company: val(c, (x) => `${qty(x.ef.value)} ${x.ef.unit}`),
            recomputed: val(g, (x) => `${qty(x.ef.value)} ${x.ef.unit}`),
            op: "×",
          },
          unit,
          ...tail,
        ];
        return (
          <div key={gas} className="s1-sp-gas">
            <div className="s1-sp-gas__head">
              <strong>{sub}</strong>
              <Pick
                label="Equation"
                value="Eq1"
                // The demo has no heat or carbon content data: only Eq1 can be calculated.
                options={EQUATION_OPTIONS[gas].map((v) => ({ value: v, label: EQUATIONS[v], disabled: v !== "Eq1" }))}
                onChange={() => {}}
              />
              <span className="s1-sp-gas__opts">Options: {EQUATION_OPTIONS[gas].join(", ")}</span>
            </div>
            <EquationTable cols={cols} hasCompany={Boolean(line.company)} />
          </div>
        );
      })}
    </Section>
  );
}

function LineDetail({
  line,
  gwpSet,
  settings,
  onSave,
  store,
  team,
  signedInLogin,
}: {
  line: CalculationLine;
  gwpSet: string;
  settings: RecalculationSettings;
  onSave: (next: RecalculationSettings) => Promise<string | null>;
  store: VerificationStore;
  team: TeamMember[];
  signedInLogin?: string;
}) {
  const [gwpBusy, setGwpBusy] = useState(false);
  const [gwpError, setGwpError] = useState<string | null>(null);
  const key = examinationKey("calc", line.key);
  const accepted = Boolean(store.examinations[key]?.examinedBy);
  const company = line.company;
  const share = line.consolidated_share_pct / 100;
  const total = line.step1.total;
  const step2 = line.step2;
  // The recomputed unit conversions the reviewer changed (Step 2, and each gas in Step 3).
  const [conv2, setConv2] = useState<number | null>(null);
  const [convGas, setConvGas] = useState<Partial<Record<CalcGas, number>>>({});
  const k2 = conv2 === null ? 1 : conv2 / step2.factor;
  const recomputedGas = (gas: CalcGas): RecomputedGas | undefined => {
    const g = line.step3.gases.find((x) => x.gas === gas);
    if (!g) return undefined;
    const mass = g.mass_t * k2 * ((convGas[gas] ?? g.unit_conversion) / g.unit_conversion);
    return { activity: g.activity.value * k2, mass, co2e: g.biogenic ? 0 : mass * g.gwp.value };
  };
  const reMass = (gas: CalcGas) => recomputedGas(gas)?.mass ?? line.results.mass_t[gas];
  const reCo2e = (gas: CalcGas) => recomputedGas(gas)?.co2e ?? line.results.gas_co2e_t[gas];
  const reTotal = GAS_ORDER.reduce((sum, gas) => sum + reCo2e(gas), 0) * share;
  const step2Result = step2.result.quantity * k2;

  // Step 1: the company's value for one record, added with the "+".
  const entered = settings.reported_records ?? {};
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [addBusy, setAddBusy] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);
  const allEntered = line.step1.rows.length > 0 && line.step1.rows.every((r) => entered[reportedRecordKey(line.key, r.period_start, r.period_end)] !== undefined);

  async function changeGwp(value: string) {
    setGwpBusy(true);
    setGwpError(null);
    setGwpError(await onSave({ ...settings, gwp_set: value }));
    setGwpBusy(false);
  }
  async function saveRecord(key: string) {
    const value = Number(draft);
    if (draft.trim() === "" || !Number.isFinite(value) || value < 0) {
      setAddError("Enter the company's value as a number, zero or more.");
      return;
    }
    setAddBusy(true);
    setAddError(null);
    const error = await onSave({ ...settings, reported_records: { ...entered, [key]: value } });
    setAddBusy(false);
    setAddError(error);
    if (!error) setEditing(null);
  }
  function accept() {
    if (accepted) return store.clearExamination(key);
    const who = team.find((m) => m.login === signedInLogin) ?? team[0];
    store.recordExamination(key, { name: who?.name ?? "Reviewer", login: who?.login });
  }

  const adjusted = (n: number | undefined) => (n === undefined ? DASH : formatGasTonnes(n * share));
  const adjNums = (co: number | undefined, re: number): Col["nums"] => ({ company: co === undefined ? undefined : co * share, recomputed: re * share, format: formatGasTonnes });
  const results = (gas: CalcGas): Col[] => [
    {
      head: "Mass (mt)",
      company: company ? formatGasTonnes(company.results.mass_t[gas]) : DASH,
      recomputed: formatGasTonnes(reMass(gas)),
      nums: { company: company?.results.mass_t[gas], recomputed: reMass(gas), format: formatGasTonnes },
    },
    {
      head: "mtCO₂e",
      company: company ? formatGasTonnes(company.results.gas_co2e_t[gas]) : DASH,
      recomputed: formatGasTonnes(reCo2e(gas)),
      nums: { company: company?.results.gas_co2e_t[gas], recomputed: reCo2e(gas), format: formatGasTonnes },
      op: "×",
    },
    { head: "Consolidated share", company: `${line.consolidated_share_pct}%`, recomputed: `${line.consolidated_share_pct}%`, op: "=" },
    {
      head: "Mass (mt) (share-adjusted)",
      company: adjusted(company?.results.mass_t[gas]),
      recomputed: adjusted(reMass(gas)),
      nums: adjNums(company?.results.mass_t[gas], reMass(gas)),
      // A blank operator cell keeps the two boxed columns apart.
      op: "gap",
      result: true,
    },
    {
      head: "mtCO₂e (share-adjusted)",
      company: adjusted(company?.results.gas_co2e_t[gas]),
      recomputed: adjusted(reCo2e(gas)),
      nums: adjNums(company?.results.gas_co2e_t[gas], reCo2e(gas)),
      result: true,
    },
  ];
  const totals: Col[] = [
    ...GAS_ORDER.map((gas, i) => ({
      head: `${GAS_LABEL[gas]} (mtCO₂e) (share-adjusted)`,
      company: adjusted(company?.results.gas_co2e_t[gas]),
      recomputed: adjusted(reCo2e(gas)),
      nums: adjNums(company?.results.gas_co2e_t[gas], reCo2e(gas)),
      op: i < 2 ? "+" : "=",
    })),
    {
      head: "Total (mtCO₂e)",
      company: company ? formatGasTonnes(company.results.total_co2e_t) : DASH,
      recomputed: formatGasTonnes(reTotal),
      nums: { company: company?.results.total_co2e_t, recomputed: reTotal, format: formatGasTonnes },
      result: true,
    },
  ];

  return (
    <div className="s1-sp-detail">
      <h3 className="s1-sp-line-title">
        {line.level2} · {line.label}
      </h3>

      <Section title="Calculation method" aside={<Notes line={line} part="method" name="Calculation method" />}>
        <span className="s1-sp-pill">{METHOD}</span>
        <p className="s1-sp-eqline">
          <span className="s1-sp-pick__label">Equation</span> <code className="s1-sp-code">{METHOD_EQUATION}</code>
        </p>
      </Section>

      <Section title="Step 1 · Activity data" aside={<Notes line={line} part="step1" name="Step 1" />}>
        <div className="s1-vw-scroll">
          <table className="s1-sp-t1">
            <thead>
              <tr>
                <th>Record</th>
                <th aria-hidden />
                <th>Company values</th>
                <th>Recomputed (accepted values)</th>
              </tr>
            </thead>
            <tbody>
              {line.step1.rows.map((r, i) => {
                const label = period(r.period_start, r.period_end);
                const key = reportedRecordKey(line.key, r.period_start, r.period_end);
                const value = entered[key];
                return (
                  <tr key={`${r.document_id}:${i}`}>
                    <td>{label}</td>
                    <td className="s1-sp-plus">
                      <button
                        className="s1-sp-add"
                        type="button"
                        aria-label={`Add company value for ${label}`}
                        onClick={() => {
                          setEditing(key);
                          setDraft(value === undefined ? "" : String(value));
                          setAddError(null);
                        }}
                      >
                        +
                      </button>
                    </td>
                    <td>
                      {editing === key ? (
                        <span className="s1-sp-addrow">
                          <input
                            className="s1-mr-input s1-sp-addin"
                            type="number"
                            min={0}
                            step="any"
                            autoFocus
                            aria-label={`Company value for ${label}`}
                            value={draft}
                            onChange={(e) => setDraft(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Enter") void saveRecord(key);
                              if (e.key === "Escape") setEditing(null);
                            }}
                          />
                          <span>{r.unit}</span>
                          <button className="s1-button" type="button" disabled={addBusy} onClick={() => void saveRecord(key)}>
                            Save
                          </button>
                          <button className="s1-mr-link" type="button" onClick={() => setEditing(null)}>
                            Cancel
                          </button>
                        </span>
                      ) : value !== undefined ? (
                        `${qty(value)} ${r.unit}`
                      ) : (
                        <Missing />
                      )}
                    </td>
                    <td className="s1-sp-shade">
                      {r.quantity === null ? DASH : `${qty(r.counted_quantity)} ${r.unit}`}
                      {r.quantity !== null && value !== undefined ? <Diff company={value} recomputed={r.counted_quantity} format={qty} /> : null}
                    </td>
                  </tr>
                );
              })}
              <tr className="s1-sp-t1__total">
                <td>Total</td>
                <td className="s1-sp-plus">=</td>
                <td>{company ? `${qty(company.activity.quantity)} ${company.activity.unit}` : <Missing />}</td>
                <td className="s1-sp-shade is-result">
                  {qty(total.quantity)} {total.unit}
                  {allEntered && company ? <Diff company={company.activity.quantity} recomputed={total.quantity} format={qty} /> : null}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        {addError ? (
          <p className="s1-vw-red" role="alert">
            {addError}
          </p>
        ) : null}
      </Section>

      <Section title="Step 2 · Conversion" aside={<Notes line={line} part="step2" name="Step 2" />}>
        <EquationTable
          hasCompany={Boolean(company)}
          cols={[
            {
              head: "Activity data",
              company: company ? `${qty(company.activity.quantity)} ${company.activity.unit}` : DASH,
              recomputed: `${qty(total.quantity)} ${total.unit}`,
              op: "×",
              nums: { company: company?.activity.quantity, recomputed: total.quantity, format: qty },
            },
            {
              head: "Unit conversion",
              company: company ? factorText(company.step2.factor) : DASH,
              recomputed: <ConversionSelect label="Unit conversion" factor={step2.factor} value={conv2 ?? step2.factor} onChange={setConv2} />,
              op: "=",
            },
            {
              head: "Activity data (unit converted)",
              company: company ? `${qty(company.step2.result.quantity)} ${company.step2.result.unit}` : DASH,
              recomputed: `${qty(step2Result)} ${step2.result.unit}`,
              nums: { company: company?.step2.result.quantity, recomputed: step2Result, format: qty },
              result: true,
            },
          ]}
        />
      </Section>

      <Step3 line={line} gwpSet={gwpSet} gwpBusy={gwpBusy} gwpError={gwpError} onGwp={(v) => void changeGwp(v)}
        recomputedGas={recomputedGas}
        factors={convGas}
        onFactor={(gas, v) => setConvGas((cur) => ({ ...cur, [gas]: v }))}
      />

      <Section title="Results" aside={<Notes line={line} part="results" name="Results" />}>
        {GAS_ORDER.map((gas) => (
          <div key={gas} className="s1-sp-gas">
            <div className="s1-sp-gas__head">
              <strong>{GAS_LABEL[gas]}</strong>
            </div>
            <EquationTable cols={results(gas)} hasCompany={Boolean(company)} wide />
          </div>
        ))}
        <div className="s1-sp-gas">
          <div className="s1-sp-gas__head">
            <strong>
              Total mtCO₂e of {line.label} / {line.level2} / Scope 1
            </strong>
          </div>
          <EquationTable cols={totals} hasCompany={Boolean(company)} />
        </div>
      </Section>

      <div className="s1-sp-foot">
        <button className={`s1-mr-btn s1-sp-accept${accepted ? " is-done" : ""}`} type="button" aria-pressed={accepted} onClick={accept}>
          Accept
        </button>
        <Notes line={line} part="line" name="Line" />
      </div>
    </div>
  );
}

export function CalculationPanels({
  lines,
  comparisons,
  gwpSet,
  settings,
  onSave,
  store,
  team,
  signedInLogin,
  focusLineKey,
  onClose,
}: {
  lines: CalculationLine[];
  /** The recalculation's comparisons: the panel's Reported, Recomputed, Difference and status. */
  comparisons: RecalcComparison[];
  gwpSet: string;
  settings: RecalculationSettings;
  /** Saves settings.recalculation through the existing save path (which refetches); resolves to an error message or null. */
  onSave: (next: RecalculationSettings) => Promise<string | null>;
  store: VerificationStore;
  team: TeamMember[];
  signedInLogin?: string;
  /** Opens the line with this key. */
  focusLineKey?: string;
  /** The ✕ in the header: the caller stops showing the panel. */
  onClose: () => void;
}) {
  const root = useRef<HTMLElement | null>(null);
  // The row click that opened the panel brings it into view.
  useEffect(() => {
    root.current?.scrollIntoView?.({ block: "start", behavior: "smooth" });
  }, []);
  const own = lines.filter((l) => l.counts_toward === STATIONARY.category);
  const focused = own.find((l) => l.key === focusLineKey);
  const [openLine, setOpenLine] = useState<string | null>(focused?.key ?? null);
  // A new focus key opens the panel and that line: adjusted while rendering, not in an effect.
  const [seenFocus, setSeenFocus] = useState(focusLineKey);
  if (focusLineKey !== seenFocus) {
    setSeenFocus(focusLineKey);
    if (focused) {
      setOpenLine(focused.key);
    }
  }
  if (!own.length) return null;

  const head = comparisons.find((c) => c.key === STATIONARY.comparisonKey);
  const status = comparisonStatus(head);
  const reported = head?.reported ?? null;
  const recomputed = head?.recalculated ?? null;
  const difference = head?.difference ?? null;
  const figures = (
    <span className="s1-sp-figs">
      <span>
        <span className="s1-muted">Reported </span>
        {reported === null ? DASH : formatGasTonnes(reported)}
      </span>
      <span>
        <span className="s1-muted">Recomputed </span>
        {recomputed === null ? DASH : formatGasTonnes(recomputed)}
      </span>
      <span>
        <span className="s1-muted">Difference </span>
        <DiffChip value={difference} status={status} />
      </span>
    </span>
  );

  return (
    <section ref={root} className="s1-cp" aria-label="Calculation by line">
      <div className="s1-vw-box s1-cp-cat s1-sp is-open">
        <header className="s1-sp-head">
          <span className="s1-sp-dot" aria-hidden />
          <div className="s1-sp-head__text">
            <h3 className="s1-sp-title">{STATIONARY.title}</h3>
            {figures}
          </div>
          <button className="s1-button s1-button--icon" type="button" aria-label={`Close ${STATIONARY.title}`} onClick={onClose}>
            <X className="s1-vw-ico" aria-hidden />
          </button>
        </header>
        <div className="s1-vw-scroll">
            <table className="s1-vw-table s1-sp-lines">
              <thead>
                <tr>
                  <th>Fuel</th>
                  <th>Facility · unit</th>
                  <th className="s1-vw-num">Reported (mtCO₂e)</th>
                  <th className="s1-vw-num">Recomputed (mtCO₂e)</th>
                  <th className="s1-vw-num">Difference</th>
                </tr>
              </thead>
              <tbody>
                {own.map((line) => {
                  const isOpen = openLine === line.key;
                  return (
                    <Fragment key={line.key}>
                      <tr className={`s1-vw-row${isOpen ? " is-selected" : ""}`}>
                        <td>{line.level2}</td>
                        <td>
                          <button className="s1-vw-rowbtn" type="button" aria-expanded={isOpen} onClick={() => setOpenLine(isOpen ? null : line.key)}>
                            <ChevronRight className="s1-vw-ico s1-sp-chev" aria-hidden /> {line.label}
                          </button>{" "}
                          <span className="s1-sp-tag">{dataSource(line.level2)}</span>
                        </td>
                        <td className="s1-vw-num">{line.reported_total_co2e_t === null ? DASH : formatGasTonnes(line.reported_total_co2e_t)}</td>
                        <td className="s1-vw-num">{formatGasTonnes(line.results.total_co2e_t)}</td>
                        <td className="s1-vw-num">
                          <DiffChip value={line.difference_t} status={line.status} />
                        </td>
                      </tr>
                      {isOpen ? (
                        <tr className="s1-cp-expanded">
                          <td colSpan={5}>
                            <LineDetail line={line} gwpSet={gwpSet} settings={settings} onSave={onSave} store={store} team={team} signedInLogin={signedInLogin} />
                          </td>
                        </tr>
                      ) : null}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
        </div>
      </div>
    </section>
  );
}
