"use client";

import { ArrowDownRight, ArrowUpRight, Check, ChevronRight, X } from "lucide-react";
import { Fragment, useState, type ReactNode } from "react";

import type { CalcGas, CalcLineGas, CalcLineStatus, CalculationLine, RecalcComparison } from "../api/recalculation";
import type { RecalculationSettings } from "../types";
import type { TeamMember } from "../types/engagement";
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

/** The word that goes with a status, so colour is never the only signal. */
const STATUS_WORD: Record<CalcLineStatus, string> = {
  above: "above tolerance",
  within: "within tolerance",
  not_reported: "not reported",
};

function comparisonStatus(c: RecalcComparison | undefined): CalcLineStatus | null {
  if (!c) return null;
  if (c.status === "exceeds_tolerance") return "above";
  if (c.status === "within_tolerance") return "within";
  if (c.status === "not_reported") return "not_reported";
  return null;
}

function percentText(value: number): string {
  const text = `${Math.abs(value).toFixed(1)}%`;
  return value === 0 ? text : `${value > 0 ? "+" : "−"}${text}`;
}

/** A difference with its status word: red above tolerance, amber within, always with the word. */
function DiffChip({
  value,
  status,
  pct,
  incomplete,
}: {
  value: number | null;
  status: CalcLineStatus | null;
  pct?: number | null;
  incomplete?: boolean;
}) {
  const open = incomplete ? " · inputs incomplete" : "";
  if (value === null) {
    return (
      <span className="s1-muted">
        {status ? STATUS_WORD[status] : "Not compared"}
        {open}
      </span>
    );
  }
  const Arrow = value > 0 ? ArrowUpRight : ArrowDownRight;
  const word = `${status ? ` · ${STATUS_WORD[status]}` : ""}${open}`;
  const quiet = !differs(value);
  return (
    <span className={`s1-vw-delta${quiet ? " s1-vw-delta--zero" : status === "above" ? "" : " s1-vw-delta--below"}`}>
      {quiet ? null : <Arrow className="s1-vw-ico" aria-hidden />}
      {quiet ? "0" : formatSignedGasTonnes(value)}
      {pct !== null && pct !== undefined && !quiet ? ` (${percentText(pct)})` : ""}
      {word}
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
  tone?: "heat";
}

function EquationTable({ cols, hasCompany }: { cols: Col[]; hasCompany: boolean }) {
  const cell = (c: Col, node: ReactNode, side: "co" | "re", i: number) => (
    <Fragment key={`${side}${i}`}>
      <td className={`s1-sp-v${c.result ? " is-result" : ""}${c.tone ? ` is-${c.tone}` : ""}`}>{node}</td>
      <td className="s1-sp-op">{c.op ?? ""}</td>
    </Fragment>
  );
  return (
    <div className="s1-vw-scroll">
      <table className="s1-sp-eq">
        <thead>
          <tr>
            <th />
            {cols.map((c, i) => (
              <Fragment key={i}>
                <th className={`s1-sp-h${c.result ? " is-result" : ""}${c.tone ? ` is-${c.tone}` : ""}`}>{c.head}</th>
                <th className="s1-sp-op" />
              </Fragment>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr>
            <td className="s1-sp-side">Company</td>
            {cols.map((c, i) => cell(c, hasCompany ? c.company : <Missing />, "co", i))}
          </tr>
          <tr className="s1-sp-re">
            <td className="s1-sp-side">Recomputed</td>
            {cols.map((c, i) => cell(c, c.recomputed, "re", i))}
          </tr>
        </tbody>
      </table>
    </div>
  );
}

function ConversionSelect({ label, factor }: { label: string; factor: number }) {
  return (
    <select className="s1-sp-select" aria-label={label} defaultValue="current">
      <option value="current">{factorText(factor)}</option>
    </select>
  );
}

function Pick({ label, value, options, onChange }: { label: string; value: string; options: { value: string; label: string }[]; onChange?: (v: string) => void }) {
  return (
    <label className="s1-sp-pick">
      <span className="s1-sp-pick__label">{label}</span>
      <select className="s1-sp-select" value={value} disabled={!onChange} onChange={(e) => onChange?.(e.target.value)}>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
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

function Step3({
  line,
  gwpSet,
  gwpBusy,
  gwpError,
  onGwp,
}: {
  line: CalculationLine;
  gwpSet: string;
  gwpBusy: boolean;
  gwpError: string | null;
  onGwp: (value: string) => void;
}) {
  const [equation, setEquation] = useState<Record<CalcGas, string>>({ CH4: "Eq1", N2O: "Eq1", CO2: "Eq1" });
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
        const c = theirs(gas);
        const eq = equation[gas];
        const sub = GAS_LABEL[gas];
        const val = (x: CalcLineGas | undefined, pick: (x: CalcLineGas) => string) => (x ? pick(x) : DASH);
        const activity: Col = {
          head: "Activity data (unit converted)",
          company: val(c, (x) => `${qty(x.activity.value)} ${x.activity.unit}`),
          recomputed: val(g, (x) => `${qty(x.activity.value)} ${x.activity.unit}`),
          op: "×",
        };
        const unit: Col = {
          head: "Unit conversion",
          company: val(c, (x) => factorText(x.unit_conversion)),
          recomputed: g ? <ConversionSelect label={`Unit conversion, ${sub}`} factor={g.unit_conversion} /> : DASH,
          op: "=",
        };
        const tail: Col[] = [
          { head: "Mass (mt)", company: val(c, (x) => formatGasTonnes(x.mass_t)), recomputed: val(g, (x) => formatGasTonnes(x.mass_t)), op: "×", result: true },
          { head: "GWP", company: val(c, (x) => qty(x.gwp.value)), recomputed: val(g, (x) => qty(x.gwp.value)), op: "=" },
          { head: `${sub} (mtCO₂e)`, company: val(c, (x) => formatGasTonnes(x.co2e_t)), recomputed: val(g, (x) => formatGasTonnes(x.co2e_t)), result: true },
        ];
        // Only Eq1 is calculated by the system; Eq2 and Eq3 show their columns with no values.
        const cols: Col[] =
          eq === "Eq2"
            ? [
                { ...activity },
                { head: "Heat content (HHV)", company: DASH, recomputed: DASH, op: "×", tone: "heat" },
                { head: "Emission factor", company: DASH, recomputed: DASH, op: "×" },
                { ...unit, head: "Unit conversion", company: DASH, recomputed: unit.recomputed },
                { ...tail[0], company: DASH, recomputed: DASH },
                { ...tail[1], company: DASH, recomputed: DASH },
                { ...tail[2], company: DASH, recomputed: DASH },
              ]
            : eq === "Eq3"
              ? [
                  { ...activity },
                  { head: "Carbon content (CC)", company: DASH, recomputed: DASH, op: "×" },
                  { head: "44/12", company: <strong>44/12</strong>, recomputed: <strong>44/12</strong>, op: "×" },
                  { ...unit, company: DASH },
                  { ...tail[0], company: DASH, recomputed: DASH },
                  { ...tail[1], company: DASH, recomputed: DASH },
                  { ...tail[2], company: DASH, recomputed: DASH },
                ]
              : [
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
                value={eq}
                options={EQUATION_OPTIONS[gas].map((v) => ({ value: v, label: EQUATIONS[v] }))}
                onChange={(v) => setEquation((cur) => ({ ...cur, [gas]: v }))}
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
  const mixed = line.step1.rows.some((r) => r.unit !== total.unit);

  async function changeGwp(value: string) {
    setGwpBusy(true);
    setGwpError(null);
    setGwpError(await onSave({ ...settings, gwp_set: value }));
    setGwpBusy(false);
  }
  function accept() {
    if (accepted) return store.clearExamination(key);
    const who = team.find((m) => m.login === signedInLogin) ?? team[0];
    store.recordExamination(key, { name: who?.name ?? "Reviewer", login: who?.login });
  }

  const adjusted = (n: number | undefined) => (n === undefined ? DASH : formatGasTonnes(n * share));
  const results = (gas: CalcGas): Col[] => [
    {
      head: "Mass (mt)",
      company: company ? formatGasTonnes(company.results.mass_t[gas]) : DASH,
      recomputed: formatGasTonnes(line.results.mass_t[gas]),
    },
    {
      head: "mtCO₂e",
      company: company ? formatGasTonnes(company.results.gas_co2e_t[gas]) : DASH,
      recomputed: formatGasTonnes(line.results.gas_co2e_t[gas]),
      op: "×",
    },
    { head: "Consolidated share", company: `${line.consolidated_share_pct}%`, recomputed: `${line.consolidated_share_pct}%`, op: "=" },
    {
      head: "Mass (mt) (share-adjusted)",
      company: adjusted(company?.results.mass_t[gas]),
      recomputed: adjusted(line.results.mass_t[gas]),
      result: true,
    },
    {
      head: "mtCO₂e (share-adjusted)",
      company: adjusted(company?.results.gas_co2e_t[gas]),
      recomputed: adjusted(line.results.gas_co2e_t[gas]),
      result: true,
    },
  ];
  const totals: Col[] = [
    ...GAS_ORDER.map((gas, i) => ({
      head: `${GAS_LABEL[gas]} (mtCO₂e) (share-adjusted)`,
      company: adjusted(company?.results.gas_co2e_t[gas]),
      recomputed: adjusted(line.results.gas_co2e_t[gas]),
      op: i < 2 ? "+" : "=",
    })),
    {
      head: "Total (mtCO₂e)",
      company: company ? formatGasTonnes(company.results.total_co2e_t) : DASH,
      recomputed: formatGasTonnes(line.results.total_co2e_t),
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
                {mixed ? <th>In {total.unit}</th> : null}
              </tr>
            </thead>
            <tbody>
              {line.step1.rows.map((r, i) => (
                <tr key={`${r.document_id}:${i}`}>
                  <td>{period(r.period_start, r.period_end)}</td>
                  <td className="s1-sp-plus">
                    <button className="s1-sp-add" type="button" aria-label={`Add company value for ${period(r.period_start, r.period_end)}`}>
                      +
                    </button>
                  </td>
                  <td>
                    <Missing />
                  </td>
                  <td className="s1-sp-shade">{r.quantity === null ? DASH : `${qty(r.counted_quantity)} ${r.unit}`}</td>
                  {mixed ? <td className="s1-sp-shade">{r.counted_in_base === null ? DASH : `${qty(r.counted_in_base)} ${total.unit}`}</td> : null}
                </tr>
              ))}
              <tr className="s1-sp-t1__total">
                <td>Total</td>
                <td className="s1-sp-op">=</td>
                <td>{company ? `${qty(company.activity.quantity)} ${company.activity.unit}` : <Missing />}</td>
                <td className="s1-sp-shade is-result" colSpan={mixed ? 2 : 1}>
                  {qty(total.quantity)} {total.unit}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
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
            },
            {
              head: "Unit conversion",
              company: company ? factorText(company.step2.factor) : DASH,
              recomputed: <ConversionSelect label="Unit conversion" factor={step2.factor} />,
              op: "=",
            },
            {
              head: "Activity data (unit converted)",
              company: company ? `${qty(company.step2.result.quantity)} ${company.step2.result.unit}` : DASH,
              recomputed: `${qty(step2.result.quantity)} ${step2.result.unit}`,
              result: true,
            },
          ]}
        />
      </Section>

      <Step3 line={line} gwpSet={gwpSet} gwpBusy={gwpBusy} gwpError={gwpError} onGwp={(v) => void changeGwp(v)} />

      <Section title="Results" aside={<Notes line={line} part="results" name="Results" />}>
        {GAS_ORDER.map((gas) => (
          <div key={gas} className="s1-sp-gas">
            <div className="s1-sp-gas__head">
              <strong>{GAS_LABEL[gas]}</strong>
            </div>
            <EquationTable cols={results(gas)} hasCompany={Boolean(company)} />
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
        <button className={`s1-button s1-sp-accept${accepted ? " is-done" : ""}`} type="button" aria-pressed={accepted} onClick={accept}>
          {accepted ? <Check className="s1-vw-ico" aria-hidden /> : null}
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
}) {
  const own = lines.filter((l) => l.counts_toward === STATIONARY.category);
  const focused = own.find((l) => l.key === focusLineKey);
  const [open, setOpen] = useState(true);
  const [openLine, setOpenLine] = useState<string | null>(focused?.key ?? null);
  // A new focus key opens the panel and that line: adjusted while rendering, not in an effect.
  const [seenFocus, setSeenFocus] = useState(focusLineKey);
  if (focusLineKey !== seenFocus) {
    setSeenFocus(focusLineKey);
    if (focused) {
      setOpen(true);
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
        <DiffChip value={difference} status={status} incomplete={head?.inputs_incomplete} />
      </span>
    </span>
  );

  return (
    <section className="s1-cp" aria-label="Calculation by line">
      <div className={`s1-vw-box s1-cp-cat s1-sp${open ? " is-open" : ""}`}>
        {open ? (
          <header className="s1-sp-head">
            <div>
              <h3 className="s1-sp-title">{STATIONARY.title}</h3>
              {figures}
            </div>
            <button className="s1-button s1-button--icon" type="button" aria-label={`Close ${STATIONARY.title}`} onClick={() => setOpen(false)}>
              <X className="s1-vw-ico" aria-hidden />
            </button>
          </header>
        ) : (
          <button className="s1-sp-head s1-sp-head--closed" type="button" aria-expanded={false} onClick={() => setOpen(true)}>
            <ChevronRight className="s1-vw-ico" aria-hidden />
            <span className="s1-sp-title">{STATIONARY.title}</span>
            {figures}
          </button>
        )}
        {open ? (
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
                          <DiffChip value={line.difference_t} status={line.status} pct={line.difference_pct_of_base} incomplete={line.inputs_incomplete} />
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
        ) : null}
      </div>
    </section>
  );
}
