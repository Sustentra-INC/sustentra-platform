"use client";

import { DateMissingDot, RecordQualityFlags } from "./QualityChecksPanel";
import {
  ArrowDownRight,
  ArrowUpRight,
  Check,
  ClipboardCheck,
  ExternalLink,
  Pencil,
} from "lucide-react";
import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { portalRoot } from "./portalRoot";

import type {
  CalcGas,
  CalcLineGas,
  CalcLineInputs,
  CalcLineResults,
  CalcLineStatus,
  CalcLineStep2,
  CalcUnplaced,
  CalcUnplacedReason,
  CalculationLine,
  RecalcComparison,
} from "../api/recalculation";
import { reportedSourceWords } from "../api/recalculation";
import type { RecalculationSettings } from "../types";
import { isExamined } from "../types/verification";
import { differs, examinationKey, formatGasTonnes, formatInputQuantity, formatPercent, formatSignedGasTonnes } from "../utils/verificationTable";
import type { VerificationStore } from "../verification/verificationStore";
import { NotAppliedNote } from "./calc-trace/NotApplied";
import { shareText } from "./calc-trace/format";
import { StationaryFallback } from "./calc-trace/StationaryFallback";
import { NOT_AVAILABLE, totalNameOf, type StationaryExtras } from "./calc-trace/StationaryTrace";
import { TraceSection } from "./calc-trace/TraceSection";
import { InfoTip } from "./InfoTip";
import { Dropdown } from "./Dropdown";
import { NoteButton } from "./Notes";
import { ProvenanceLabel } from "./ProvenanceLabel";
import { rowClick } from "../utils/rowClick";
import { SignOffControl } from "./SignOff";
import { RecordExamination } from "./VerificationWorkspace";

/**
 * Per-line calculation panels in Verification results (backend mode). A Results row opens
 * its category's lines in the right-hand panel; a line opens to its steps, one at a time. Every number and every status is the backend's (`calculation_lines`, `comparisons`):
 * this file only formats and lays them out.
 */

interface PanelDef {
  id: string;
  title: string;
  /** The `comparisons` key whose figures head the panel. */
  comparisonKey: string;
  category: string;
  /** For purchased energy, the energy type the panel holds (the line's key: its name can be changed). */
  energy?: string;
  /** What the panel's notes are kept under. */
  noteKey: string;
  /** What the second column of the lines table holds. */
  anchor: string;
  firstColumn: string;
}

const FIXED_PANELS: PanelDef[] = [
  { id: "stationary", noteKey: "stationary", title: "Scope 1 › Stationary combustion", comparisonKey: "stationary_combustion_total", category: "stationary", anchor: "Facility", firstColumn: "Fuel" },
  { id: "mobile", noteKey: "mobile", title: "Scope 1 › Mobile combustion", comparisonKey: "mobile_combustion_total", category: "mobile", anchor: "Facility", firstColumn: "Fuel" },
  { id: "fugitive", noteKey: "fugitive", title: "Scope 1 › Fugitive › Refrigerants", comparisonKey: "fugitive_total", category: "fugitive", anchor: "Facility", firstColumn: "Refrigerant" },
];

/** Purchased steam has its own calculation (backend calc_trace/steam.py): after the other Scope 2 energy panels. */
const STEAM_PANEL: PanelDef = { id: "steam", noteKey: "steam", title: "Scope 2 › Purchased steam", comparisonKey: "purchased_steam_total", category: "steam", anchor: "Facility", firstColumn: "Energy" };

const energyOf = (line: { level2: string; level2_key?: string }) => (line.level2_key || line.level2).trim().toLowerCase();

/** One Scope 2 panel per energy type present, named from the line's level 2. */
function energyPanel(word: string, level2: string): PanelDef {
  const name = level2.trim().toLowerCase();
  return {
    id: `purchased_energy:${word}`,
    noteKey: `purchased_energy:${name}`,
    title: `Scope 2 › Purchased ${name}`,
    comparisonKey: "purchased_electricity_total", // whatever the energy type, these lines count there
    category: "purchased_energy",
    energy: word,
    anchor: "Facility",
    firstColumn: "Energy",
  };
}

const GAS_LABEL: Record<CalcGas, string> = { CO2: "CO₂", CH4: "CH₄", N2O: "N₂O" };
const GASES: CalcGas[] = ["CO2", "CH4", "N2O"];

/** The units the backend converts, by dimension: a company's activity unit is picked from its line's. */
const UNIT_GROUPS: string[][] = [
  ["therm", "MMBtu", "Dth", "ccf", "Mcf", "scf"],
  ["gal", "L", "bbl"],
  ["kWh", "MWh"],
  ["kg", "lb", "short_ton", "metric_ton"],
];

/** The unit Step 1 is shown in: the one the documents print, where every record is printed in it, else the line's own. */
function unitOfLine(line: CalculationLine): string | null {
  const [unit, ...more] = new Set(line.step1.rows.map((r) => r.printed?.unit ?? line.step1.total.unit));
  return unit && !more.length ? unit : line.step1.total.unit;
}

export function unitsFor(unit: string): string[] {
  const lower = unit.toLowerCase();
  const group = UNIT_GROUPS.find((g) => g.some((u) => u.toLowerCase() === lower));
  return group ?? [unit];
}

/** Plain sentences for the flags the backend raises; a code not listed here is not shown. */
const FLAG_TEXT: Record<string, string> = {
  fuel_chosen_by_reviewer: "The EPA fuel is the one the reviewer chose.",
  fuel_auto_matched: "The EPA fuel was matched from the extracted fuel code, with no choice made.",
  diesel_matched_to_distillate_fuel_oil_no_2: "Diesel was matched to Distillate Fuel Oil No. 2.",
  no_reporting_period: "The engagement has no reporting period, so records count in full.",
  no_service_period: "A record has no service period, so it counts in full.",
  service_period_reversed: "A record's service period ends before it starts, so it counts in full.",
  unit_converted: "The quantity was converted to the factor's unit (Step 2).",
  biogenic_co2_reported_separately: "Biomass fuel: its CO₂ is biogenic and is reported separately, not in this line's CO₂e.",
  ch4_n2o_need_vehicle_groups: "CH₄ and N₂O are not calculated.",
  ch4_n2o_need_vehicle_data: "CH₄ and N₂O are not calculated for some records.",
  mixed_units_or_fuels: "This line mixes units or fuels: Step 2 shows the first, Step 3 lists every run.",
  company_ch4_n2o_use_vehicle_group: "On the company side, CH₄ and N₂O still come from the vehicle group.",
  no_evidence: "The company gave figures for this line, but no reviewed record is on it.",
  calculation_failed: "A calculation for this line failed. It shows what could be calculated.",
  negative_refrigerant_emissions: "Negative balance: check the service records. The negative value is kept.",
  refrigerant_gwp_needed: "This refrigerant has no GWP yet, so the line counts nothing until one is entered.",
  mixed_refrigerants: "This line mixes refrigerants: move each refrigerant's records to its own line. The category still counts each one.",
  steam_enthalpy_needed: "Steam is billed by weight and its net enthalpy is not known yet, so that steam counts nothing until it is entered.",
  chp_allocation_as_stated_by_supplier: "CHP allocation method: as stated by the supplier.",
};

/** Why a record sits on no calculation line, in plain words. */
const UNPLACED_TEXT: Record<CalcUnplacedReason, string> = {
  unknown_line: "Filed on a line that no longer exists.",
  moved_to_another_place: "A reviewer filed it somewhere else.",
  fuel_shared_by_vehicle_groups: "Place it on a calculation line in Supporting documents.",
  no_vehicle_group: "Place it on a calculation line in Supporting documents.",
  no_facility_match: "No facility in Methodology review matches it.",
  identifier_on_two_facilities: "Its account or meter number points at more than one facility in Methodology review, so it is not placed.",
  row_names_other_facility: "The whole document was placed on one facility, but this row names another.",
  no_calculation_line: "It has no calculation line.",
};

const qty = formatInputQuantity;

/** The id the Results box gives a fuel row (adapters/recalculationResultsAdapter `slug`). */
function fuelSlug(text: string): string {
  return text.normalize("NFKD").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60) || "item";
}

function factorText(value: number): string {
  return value === 1 ? "×1" : `×${qty(value)}`;
}

function period(start: string | null, end: string | null): string {
  if (!start || !end) return start ?? end ?? "No service period";
  return start === end ? start : `${start} to ${end}`;
}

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

/** A difference as the figure only: its arrow and colour carry the direction and the backend's verdict. */
function DiffChip({
  value,
  status,
  pct,
}: {
  value: number | null;
  status: CalcLineStatus | null;
  pct?: number | null;
  incomplete?: boolean;
}) {
  if (value === null) return <span className="s1-muted">—</span>;
  const Arrow = value > 0 ? ArrowUpRight : ArrowDownRight;
  const quiet = !differs(value);
  return (
    <span className="s1-cp-diffcell">
      <span className={`s1-vw-delta${quiet ? " s1-vw-delta--zero" : status === "above" ? "" : " s1-vw-delta--below"}`}>
        {quiet ? null : <Arrow className="s1-vw-ico" aria-hidden />}
        {quiet ? "0" : formatSignedGasTonnes(value)}
        {pct !== null && pct !== undefined && !quiet ? ` (${percentText(pct)})` : ""}
      </span>
    </span>
  );
}

/** Where a figure comes from, as the backend states it. Only what the response carries is named. */
type SourceRef =
  | { kind: "document"; file: string; documentId: string; candidateId?: string }
  | { kind: "reference"; entry: string }
  | { kind: "entered"; by: string }
  | { kind: "company" };

/** The kind of reference a citation names, read from its own words. */
function referenceKind(entry: string): string {
  if (/^GWP \(Global/i.test(entry)) return "GWP (Global-Warming-Potential) Values (August 2024)";
  if (/\bHub\b/i.test(entry)) return "2025 GHG Emission Factors Hub";
  if (/egrid/i.test(entry)) return "eGRID2023";
  if (/ipcc|\bAR[4-6]\b/i.test(entry)) return "IPCC assessment report";
  return "Reference entry";
}

/**
 * A dotted-underlined input that opens its source beside it: a document (file and page), a reference
 * entry, or the company's own figures. The popover ends with "Open in Supporting documents →" when Evidence can be
 * opened. Closes on Escape or a click elsewhere.
 */
function SourceNote({
  label,
  source,
  onOpen,
}: {
  label: string;
  source: SourceRef;
  /** Opens the source in Evidence; the link is left out when this is absent. */
  onOpen?: () => void;
}) {
  const [at, setAt] = useState<{ top: number; left: number } | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!at) return;
    const close = () => setAt(null);
    const onDown = (e: PointerEvent) => {
      const target = e.target as Node;
      if (!button.current?.contains(target) && !pop.current?.contains(target)) close();
    };
    const onKey = (e: globalThis.KeyboardEvent) => e.key === "Escape" && close();
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    window.addEventListener("scroll", close, true);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", close, true);
    };
  }, [at]);

  function toggle() {
    if (at) return setAt(null);
    const rect = button.current?.getBoundingClientRect();
    setAt({ top: rect ? rect.bottom + window.scrollY : 0, left: rect ? rect.left + window.scrollX : 0 });
  }

  return (
    <>
      <button ref={button} className="s1-cp-src" type="button" aria-expanded={Boolean(at)} onClick={toggle}>
        {label}
      </button>
      {at
        ? createPortal(
            <div ref={pop} className="s1-cp-pop" role="dialog" aria-label={`Source of ${label}`} style={{ top: at.top, left: at.left }}>
              {source.kind === "document" ? (
                <>
                  <p className="s1-cp-pop__kind">Document</p>
                  <p>{source.file}</p>
                  <p className="s1-muted">Page: Not available</p>
                </>
              ) : source.kind === "reference" ? (
                <>
                  <p className="s1-cp-pop__kind">{referenceKind(source.entry)}</p>
                  <p>Citation: {source.entry}</p>
                </>
              ) : source.kind === "entered" ? (
                <>
                  <p className="s1-cp-pop__kind">Entered input</p>
                  <p>Entered by {source.by}</p>
                </>
              ) : (
                <>
                  <p className="s1-cp-pop__kind">Company-reported</p>
                  <p className="s1-muted">Source: Not available</p>
                </>
              )}
              {onOpen ? (
                <button
                  className="s1-linklike s1-cp-pop__open"
                  type="button"
                  onClick={() => {
                    setAt(null);
                    button.current?.focus(); // where the keyboard goes back to when the document closes
                    onOpen();
                  }}
                >
                  Open in Supporting documents →
                </button>
              ) : null}
            </div>,
            portalRoot()
          )
        : null}
    </>
  );
}

/** The parts of a stationary line the accepted source has no factor for, while the line has no total for it. */
const noFactorOf = (line: CalculationLine) =>
  line.counts_toward === "stationary" && (line.results?.total_co2e_t ?? null) === null ? (line.failed_runs ?? []).filter((f) => f.no_factor) : [];

/** Step 1's records of the parts that could not be calculated, each with how many of the working's own first records come before it. */
function leftOutOf(line: CalculationLine): StationaryExtras["leftOut"] {
  if (!line.failed_runs?.length) return [];
  const worked = (line.step1.runs ?? []).filter((r) => r.calculated).map((r) => r.run);
  const left: NonNullable<StationaryExtras["leftOut"]> = [];
  let before = 0;
  for (const row of line.step1.rows) {
    if (row.run === worked[0]) before += 1;
    else if (!worked.some((run) => run === row.run)) left.push({ row, before });
  }
  return left;
}

/** "(+344.9)": the backend's own difference, shown beside the recomputed figure. Nothing when it gives none. */
function Paren({ value }: { value: number | null | undefined }) {
  if (value === null || value === undefined || !differs(value)) return null;
  return <span className="s1-cp-paren"> ({formatSignedGasTonnes(value)})</span>;
}

/** One titled block of a line's calculation. */
function StepBlock({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <section className="s1-cp-step" aria-label={title}>
      <header className="s1-cp-step__head">
        <h5>{title}</h5>
        {note ? <span className="s1-muted">{note}</span> : null}
      </header>
      {children}
    </section>
  );
}

/** The company side of a block that has none: said once, in words. */
function NoCompany({ cols, text = "not reported" }: { cols: number; text?: string }) {
  return (
    <tr className="s1-cp-co">
      <td>Company</td>
      <td colSpan={cols}>
        <em className="s1-muted">{text}</em>
      </td>
    </tr>
  );
}

function MethodBlock({ line }: { line: CalculationLine }) {
  const equations = GASES.filter((g) => line.method.equations[g]);
  const references = [...new Set(line.step3.gases.map((g) => g.ef.source))];
  const gwpSources = [...new Set(line.step3.gases.map((g) => g.gwp.source))];
  return (
    <StepBlock title="Calculation method">
      <ul className="s1-cp-eqs">
        {equations.map((g) => (
          <li key={g}>
            {GAS_LABEL[g]} <span className="s1-muted">·</span> {line.method.equations[g]}
          </li>
        ))}
      </ul>
      {references.length ? (
        <p className="s1-cp-ref">
          <span className="s1-muted">Reference </span>
          {references.map((r, i) => (
            <Fragment key={r}>
              {i ? ", " : null}
              <SourceNote label={r} source={{ kind: "reference", entry: r }} />
            </Fragment>
          ))}
        </p>
      ) : null}
      {gwpSources.length ? (
        <p className="s1-cp-ref">
          <span className="s1-muted">GWP </span>
          {gwpSources.join(", ")}
        </p>
      ) : null}
    </StepBlock>
  );
}

function Step1Block({
  line,
  onOpenDocument,
}: {
  line: CalculationLine;
  onOpenDocument?: (documentId: string, valueId?: string) => void;
}) {
  const total = line.step1.total;
  // Months counted in another unit than the total show their amount in the total's unit too.
  const mixed = total.unit !== null && line.step1.rows.some((r) => r.unit !== total.unit);
  return (
    <StepBlock title="Step 1 · Activity data">
      <div className="s1-vw-scroll">
        <table className="s1-vw-steps s1-cp-grid">
          <thead>
            <tr>
              <th>Record</th>
              <th className="s1-vw-num">Company values</th>
              <th className="s1-vw-num s1-cp-rec">Recomputed (accepted values)</th>
              {mixed ? <th className="s1-vw-num">In {total.unit}</th> : null}
            </tr>
          </thead>
          <tbody>
            {line.step1.rows.map((r, index) => {
              const name = r.file_name ?? r.document_id;
              return (
                <tr key={`${r.document_id}:${index}`}>
                  <td>
                    <SourceNote
                      label={period(r.period_start, r.period_end)}
                      source={{ kind: "document", file: name, documentId: r.document_id, candidateId: r.candidate_id ?? undefined }}
                      onOpen={onOpenDocument ? () => onOpenDocument(r.document_id, r.candidate_id ?? undefined) : undefined}
                    />
                    <DateMissingDot missing={r.date_missing} />
                    <RecordQualityFlags flags={r.quality} onOpenDocument={onOpenDocument} />
                  </td>
                  <td className="s1-vw-num">{NOT_AVAILABLE}</td>
                  <td className="s1-vw-num s1-cp-rec">
                    {r.quantity === null ? (
                      <span className="s1-muted">No quantity</span>
                    ) : (
                      <>
                        {qty(r.counted_quantity)} {r.unit}
                      </>
                    )}
                  </td>
                  {mixed ? (
                    <td className="s1-vw-num">
                      {r.counted_in_base === null ? <span className="s1-muted">Not convertible</span> : `${qty(r.counted_in_base)} ${total.unit}`}
                    </td>
                  ) : null}
                </tr>
              );
            })}
            <tr className="s1-vw-steps__total">
              <td colSpan={1}>Total</td>
              <td className="s1-vw-num">
                {line.company ? (
                  <SourceNote label={`${qty(line.company.activity.quantity)} ${line.company.activity.unit}`} source={{ kind: "company" }} />
                ) : (
                  <em className="s1-muted">not reported</em>
                )}
              </td>
              <td className="s1-vw-num s1-cp-rec">
                {total.quantity === null ? "—" : `${qty(total.quantity)} ${total.unit}`}
              </td>
              {mixed ? <td /> : null}
            </tr>
          </tbody>
        </table>
      </div>
    </StepBlock>
  );
}

function Step2Block({ line }: { line: CalculationLine }) {
  const row = (side: "Company" | "Recomputed", activity: { quantity: number; unit: string }, s: CalcLineStep2) => (
    <tr key={side} className={side === "Recomputed" ? "s1-cp-rec" : "s1-cp-co"}>
      <td>{side}</td>
      <td className="s1-vw-num">
        {qty(activity.quantity)} {activity.unit}
      </td>
      <td className="s1-cp-op">×</td>
      <td className="s1-vw-num">
        {s.from_unit} → {s.to_unit}{" "}
        {s.factor === 1 ? "×1" : <SourceNote label={factorText(s.factor)} source={{ kind: "reference", entry: s.source ?? "Unit conversion table." }} />}
      </td>
      <td className="s1-cp-op">=</td>
      <td className="s1-vw-num s1-cp-out">
        {qty(s.result.quantity)} {s.result.unit}
      </td>
    </tr>
  );
  const distance = line.step2.distance;
  const implied = line.step2.implied_fuel_economy;
  return (
    <StepBlock title="Step 2 · Unit conversion">
      <div className="s1-vw-scroll">
        <table className="s1-vw-steps s1-cp-grid">
          <thead>
            <tr>
              <th />
              <th className="s1-vw-num">Activity data</th>
              <th />
              <th className="s1-vw-num">Unit conversion</th>
              <th />
              <th className="s1-vw-num">Converted quantity</th>
            </tr>
          </thead>
          <tbody>
            {line.company ? row("Company", line.company.activity, line.company.step2) : <NoCompany cols={5} />}
            {row("Recomputed", line.step1.total, line.step2)}
            {distance ? (
              <tr>
                <td>Distance (input)</td>
                <td className="s1-vw-num" colSpan={3}>
                  {qty(distance.quantity)} {distance.unit}{" "}
                  <SourceNote label="Entered" source={{ kind: "entered", by: distance.source }} />
                </td>
                <td />
                <td />
              </tr>
            ) : null}
            {implied ? (
              <tr>
                <td>Implied fuel economy (reasonableness check)</td>
                <td className="s1-vw-num" colSpan={3}>
                  {qty(implied.value)} {implied.unit}
                </td>
                <td />
                <td />
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
    </StepBlock>
  );
}

function Step3Block({
  line,
  gwpLabel,
}: {
  line: CalculationLine;
  gwpLabel: string;
}) {
  const equations = line.method.equations;
  const company = line.company?.step3.gases;
  const row = (g: CalcLineGas, side: "Company" | "Recomputed") => (
    <tr key={side} className={side === "Recomputed" ? "s1-cp-rec" : "s1-cp-co"}>
      <td>{side}</td>
      <td className="s1-vw-num">
        {qty(g.activity.value)} {g.activity.unit}
      </td>
      <td className="s1-cp-op">×</td>
      <td className="s1-vw-num">
        <SourceNote label={`${qty(g.ef.value)} ${g.ef.unit}`} source={{ kind: "reference", entry: g.ef.source }} />
      </td>
      <td className="s1-cp-op">×</td>
      <td className="s1-vw-num">{factorText(g.unit_conversion)}</td>
      <td className="s1-cp-op">=</td>
      <td className="s1-vw-num s1-cp-out">
        {formatGasTonnes(g.mass_t)}
        {g.biogenic ? <span className="s1-muted"> biogenic CO₂ (reported separately)</span> : null}
      </td>
      <td className="s1-cp-op">×</td>
      <td className="s1-vw-num">
        <SourceNote label={qty(g.gwp.value)} source={{ kind: "reference", entry: g.gwp.source }} />
      </td>
      <td className="s1-cp-op">=</td>
      <td className="s1-vw-num s1-cp-out">
        {formatGasTonnes(g.co2e_t)}
        {side === "Recomputed" ? <Paren value={g.difference_to_company_t} /> : null}
      </td>
    </tr>
  );
  return (
    <StepBlock title="Step 3 · Emissions by gas">
      <div className="s1-cp-gwp">
        <span>GWP</span>
        <strong>{gwpLabel}</strong>
        <InfoTip label="GWP set">
          One set applies to the whole engagement: the one chosen in Methodology review. Change it there and Results recalculates every line.
        </InfoTip>
      </div>
      {line.step3.gases.map((g, index) => {
        // Pair by occurrence: the nth run of a gas on our side with the nth on theirs. A different count can't be paired.
        const ours = line.step3.gases.filter((x) => x.gas === g.gas);
        const same = company?.filter((c) => c.gas === g.gas) ?? [];
        const nth = ours.indexOf(g);
        const theirs = same.length === ours.length ? same[nth] : undefined;
        const unpaired = Boolean(company) && same.length !== ours.length;
        return (
          <div className="s1-vw-scroll" key={`${g.gas}:${index}`}>
            <table className="s1-vw-steps s1-cp-grid" aria-label={`${GAS_LABEL[g.gas]} emissions`}>
              <thead>
                <tr>
                  <th>
                    {GAS_LABEL[g.gas]}
                    {equations[g.gas] ? <span className="s1-muted"> · {equations[g.gas]}</span> : null}
                  </th>
                  <th className="s1-vw-num">Activity</th>
                  <th />
                  <th className="s1-vw-num">Emission factor</th>
                  <th />
                  <th className="s1-vw-num">Unit conversion</th>
                  <th />
                  <th className="s1-vw-num">Mass (t)</th>
                  <th />
                  <th className="s1-vw-num">GWP</th>
                  <th />
                  <th className="s1-vw-num">{GAS_LABEL[g.gas]} <span className="s1-cp-unit">(t CO₂e)</span></th>
                </tr>
              </thead>
              <tbody>
                {theirs ? row(theirs, "Company") : unpaired ? <NoCompany cols={11} text="Not available" /> : <NoCompany cols={11} />}
                {row(g, "Recomputed")}
              </tbody>
            </table>
          </div>
        );
      })}
    </StepBlock>
  );
}

/** The company's side of a panel's last line: the total it reported, as the line's row has it; never one worked out
 *  from its activity. */
const reportedText = (line: CalculationLine) =>
  line.reported_total_co2e_t === null ? <span className="s1-muted">Not entered</span> : formatGasTonnes(line.reported_total_co2e_t);

/** What the recomputed total differs by from the reported one; none where the line's row has none. */
const fromReported = (line: CalculationLine) =>
  (line.difference_t ?? null) !== null && line.reported_total_co2e_t !== null && line.results.total_co2e_t !== null
    ? line.results.total_co2e_t - line.reported_total_co2e_t
    : null;

function ResultsBlock({ line }: { line: CalculationLine }) {
  const company = line.company?.results;
  const row = (label: string, pick: (r: CalcLineResults) => number | null) => (
    <tr key={label}>
      <td>{label}</td>
      <td className="s1-vw-num">{company ? formatGasTonnes(pick(company)) : <em className="s1-muted">not reported</em>}</td>
      <td className="s1-vw-num s1-cp-rec">{formatGasTonnes(pick(line.results))}</td>
    </tr>
  );
  return (
    <StepBlock title="Results">
      <div className="s1-vw-scroll">
        <table className="s1-vw-steps s1-cp-grid">
          <thead>
            <tr>
              <th>Mass and CO₂e</th>
              <th className="s1-vw-num">Company-reported</th>
              <th className="s1-vw-num s1-cp-rec">Recomputed</th>
            </tr>
          </thead>
          <tbody>
            {GASES.map((gas) => row(`${GAS_LABEL[gas]} mass (t)`, (r) => r.mass_t[gas]))}
            {GASES.map((gas) => row(`${GAS_LABEL[gas]} as CO₂e (t)`, (r) => r.gas_co2e_t[gas]))}
            {row("CO₂e, sum of gases (t)", (r) => r.sum_co2e_t)}
            <tr>
              <td>× Consolidated share</td>
              <td className="s1-vw-num s1-cp-rec" colSpan={2}>
                {shareText(line.consolidated_share_pct)}
              </td>
            </tr>
            <tr className="s1-vw-steps__total">
              <td>Total CO₂e (t)</td>
              <td className="s1-vw-num">{reportedText(line)}</td>
              <td className="s1-vw-num s1-cp-rec">
                {formatGasTonnes(line.results.total_co2e_t)}
                <Paren value={fromReported(line)} />
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </StepBlock>
  );
}

/** A fugitive line's summary while its trace loads: the refrigerant emitted, in metric tons, and its CO₂e. */
function FugitiveResultsBlock({ line }: { line: CalculationLine }) {
  const smb = line.smb;
  if (!smb) return null;
  if (smb.mixed) {
    return (
      <p className="s1-cp-note" role="status">
        This line mixes refrigerants ({(smb.gases ?? []).join(", ")}): move each refrigerant&apos;s records to its own line. It has no total of its own until then.
      </p>
    );
  }
  const company = line.company;
  const gwp = smb.gwp ?? smb.decided_gwp ?? null;
  return (
    <StepBlock title="Results" note={gwp ? `Emitted × ${smb.gas} GWP × consolidated share` : `Awaiting ${smb.awaiting ?? "a GWP"}: nothing counts yet`}>
      <div className="s1-vw-scroll">
        <table className="s1-vw-steps s1-cp-grid">
          <thead>
            <tr>
              <th>Refrigerant</th>
              <th className="s1-vw-num">Company-reported</th>
              <th className="s1-vw-num s1-cp-rec">Recomputed</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Emitted ({smb.unit})</td>
              <td className="s1-vw-num">{company ? `${qty(company.activity.quantity)} ${company.activity.unit}` : <em className="s1-muted">not reported</em>}</td>
              <td className="s1-vw-num s1-cp-rec">{qty(smb.emitted)}</td>
            </tr>
            <tr className="s1-vw-steps__total">
              <td>Total CO₂e (t)</td>
              <td className="s1-vw-num">{reportedText(line)}</td>
              <td className="s1-vw-num s1-cp-rec">
                {gwp ? formatGasTonnes(line.results.total_co2e_t) : <em className="s1-muted">Awaiting review</em>}
                <Paren value={fromReported(line)} />
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </StepBlock>
  );
}

/** An unplaced item's flag sentences. A fuel shared by vehicle groups has no gas flag of its own. */
function unplacedFlags(u: CalcUnplaced): string[] {
  return u.flags
    .filter((f) => !(f === "ch4_n2o_need_vehicle_groups" && u.reason === "fuel_shared_by_vehicle_groups"))
    .map((f) => FLAG_TEXT[f])
    .filter(Boolean);
}

/** Plain warnings for company figures and shares that match nothing in this engagement. */
function warnings(inputs: CalcLineInputs | undefined): string[] {
  if (!inputs) return [];
  const what: Record<string, string> = { reported_lines: "company total", reported_activity: "company activity" };
  return [
    ...inputs.unknown_line_keys.map((u) => `A ${what[u.setting] ?? "company figure"} is entered for "${u.key}", which matches no calculation line, so it is not used.`),
    ...inputs.unknown_facility_ids.map((id) => `A consolidated share is set for facility "${id}", which is not in Methodology review, so it is not used.`),
  ];
}

/** "Edit company figures": the company's total and annual activity for one line. Stays open until the save resolves. */
function CompanyForm({
  line,
  inputs,
  settings,
  onSave,
  onCancel,
}: {
  line: CalculationLine;
  inputs?: CalcLineInputs;
  settings: RecalculationSettings;
  /** Resolves to an error message, or null when saved. */
  onSave: (next: RecalculationSettings) => Promise<string | null>;
  onCancel: () => void;
}) {
  const current = settings.reported_activity?.[line.key];
  const lineUnit = line.step1.total.unit ?? line.step1.rows[0]?.unit ?? "";
  const [total, setTotal] = useState(settings.reported_lines?.[line.key]?.toString() ?? "");
  const [activity, setActivity] = useState(current?.quantity.toString() ?? "");
  const [unit, setUnit] = useState(current?.unit ?? lineUnit);
  const [errors, setErrors] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const units = unitsFor(lineUnit);
  const options = units.includes(unit) ? units : [unit, ...units];

  const number = (text: string) => (text.trim() === "" ? null : Number(text.replace(/,/g, "")));
  async function submit() {
    const found: string[] = [];
    const t = number(total);
    const a = number(activity);
    if (t !== null && (!Number.isFinite(t) || t < 0)) found.push("Enter the company's total as a number, 0 or more, in tonnes CO₂e.");
    if (a !== null && (!Number.isFinite(a) || a < 0)) found.push("Enter the company's activity as a number, 0 or more.");
    setErrors(found);
    if (found.length) return;
    const lines = { ...(settings.reported_lines ?? {}) };
    const acts = { ...(settings.reported_activity ?? {}) };
    if (t === null) delete lines[line.key];
    else lines[line.key] = t;
    if (a === null) delete acts[line.key];
    else acts[line.key] = { quantity: a, unit };
    setSaving(true);
    const failure = await onSave({ ...settings, reported_lines: lines, reported_activity: acts });
    setSaving(false);
    if (failure) setErrors([failure]);
  }

  return (
    <div className="s1-vw-box-form" role="group" aria-label={`Company figures · ${line.label}`}>
      <div className="s1-vw-label">Company figures · {line.label}</div>
      <div className="s1-cp-fields">
        <label className="s1-vw-field">
          <span>Company total ({line.counts_toward === "stationary" ? "mtCO₂e" : "t CO₂e"})</span>
          <input className="s1-input" inputMode="decimal" value={total} onChange={(e) => setTotal(e.target.value)} />
        </label>
        <label className="s1-vw-field">
          <span>Company annual activity</span>
          <input className="s1-input" inputMode="decimal" value={activity} onChange={(e) => setActivity(e.target.value)} />
        </label>
        <label className="s1-vw-field">
          <span>Activity unit</span>
          <Dropdown ariaLabel="Activity unit" value={unit} onChange={setUnit} options={options.map((u) => ({ value: u, label: u }))} />
        </label>
      </div>
      {warnings(inputs).map((message) => (
        <p key={message} className="s1-muted" role="note">
          {message}
        </p>
      ))}
      {errors.map((message) => (
        <p key={message} className="s1-vw-red" role="alert">
          {message}
        </p>
      ))}
      <div className="s1-vw-form-actions">
        <button className="s1-button" type="button" onClick={onCancel}>
          Cancel
        </button>
        <button className="s1-button s1-button--pri" type="button" disabled={saving} onClick={() => void submit()}>
          {saving ? "Saving…" : "Save company figures"}
        </button>
      </div>
      <p className="s1-muted s1-vw-help">The activity runs through the same steps and factors as the evidence, so the two sides compare like for like.</p>
    </div>
  );
}

function LineDetail({
  line,
  siblings,
  settings,
  gwpSet,
  gwpSetName,
  onSave,
  store,
  onOpenDocument,
  onOpenEvidence,
  onRegisterFinding,
  onAddToRequest,
  inputs,
  engagementId,
  onDecided,
  canDecide,
  revision,
}: {
  engagementId?: string;
  revision?: number;
  canDecide?: boolean;
  /** A reviewer decision was saved: fetch the recalculation again so the totals move. */
  onDecided?: () => void;
  line: CalculationLine;
  /** The panel's other lines (a stationary Accept marks the Results fuel row once every line of the fuel is accepted). */
  siblings: CalculationLine[];
  inputs?: CalcLineInputs;
  settings: RecalculationSettings;
  /** The backend's GWP wording (Methodology review's choice), shown as given. */
  gwpSet: string;
  gwpSetName: string | null;
  onSave: (next: RecalculationSettings) => Promise<string | null>;
  store: VerificationStore;
  onOpenDocument?: (documentId: string, valueId?: string) => void;
  onOpenEvidence?: (lineKey: string) => void;
  onRegisterFinding?: (line: CalculationLine) => void;
  onAddToRequest?: (line: CalculationLine) => void;
}) {
  const [box, setBox] = useState<"examination" | "company" | null>(null);
  const stationary = line.counts_toward === "stationary";
  const readOnly = canDecide === false;
  const key = examinationKey("calc", line.key);
  const examination = store.examinations[key];
  const examined = isExamined(examination);
  const title = stationary ? `${line.level2} · ${line.label}` : `${line.label} · ${line.level2}`;
  const companyForm =
    box === "company" ? (
      <CompanyForm
        line={line}
        inputs={inputs}
        settings={settings}
        onCancel={() => setBox(null)}
        onSave={async (next) => {
          const failure = await onSave(next);
          if (!failure) setBox(null);
          return failure;
        }}
      />
    ) : null;
  // Stationary: Accept examines this line alone; the Results box's fuel row follows once every line of the fuel is accepted.
  const extras: StationaryExtras = {
    name: title,
    totalName: totalNameOf(line),
    gwpSet: gwpSetName,
    notCounted: line.status === "negative_activity_total",
    noFactor: noFactorOf(line),
    leftOut: leftOutOf(line),
    accept: {
      key,
      rollup: { key: examinationKey("s1-stationary", fuelSlug(line.level2)), siblings: siblings.filter((l) => l.level2 === line.level2 && l.category !== "biogenic").map((l) => examinationKey("calc", l.key)) },
      store,
      readOnly,
    },
    // Edit company figures stays until the "+" can enter a company value per record.
    companyFigures: readOnly
      ? undefined
      : {
          button: (
            <button className="s1-button s1-button--compact" type="button" aria-expanded={box === "company"} onClick={() => setBox(box === "company" ? null : "company")}>
              Edit company figures
            </button>
          ),
          form: companyForm,
        },
    reported: { total: line.reported_total_co2e_t, difference: line.difference_t ?? null },
    companySource: line.company_source,
    registerFinding: onRegisterFinding ? () => onRegisterFinding(line) : undefined,
    addToRequest: onAddToRequest ? () => onAddToRequest(line) : undefined,
    openRecords: onOpenEvidence ? () => onOpenEvidence(line.key) : undefined,
  };

  return (
    <div className="s1-cp-detail">
      <h4 className={stationary ? "s1-sp-line-title" : "s1-cp-line-title"}>{title}</h4>
      <TraceSection
        engagementId={engagementId}
        lineKey={line.key}
        revision={revision}
        version={`${line.results?.total_co2e_t}|${line.reported_total_co2e_t}|${line.step1.total.quantity}|${line.gwp_set?.id ?? gwpSet}`}
        onOpenDocument={onOpenDocument}
        onDecided={onDecided}
        canDecide={canDecide}
        stationary={stationary ? extras : undefined}
        reported={extras.reported}
        fallback={
          stationary ? (
            <StationaryFallback line={line} extras={extras} onOpenDocument={onOpenDocument} />
          ) : line.smb ? (
            <>
              <NotAppliedNote entries={line.decisions?.not_applied ?? []} />
              <Step1Block line={line} onOpenDocument={onOpenDocument} />
              {line.results ? <FugitiveResultsBlock line={line} /> : null}
            </>
          ) : (
            <>
              <NotAppliedNote entries={line.decisions?.not_applied ?? []} />
              {/* A line whose records add up to 0 or less has its records and nothing after them. */}
              {line.method && line.step3 ? <MethodBlock line={line} /> : null}
              <Step1Block line={line} onOpenDocument={onOpenDocument} />
              {line.step2 ? <Step2Block line={line} /> : null}
              {line.method && line.step3 ? <Step3Block line={line} gwpLabel={gwpSet} /> : null}
              {line.results ? <ResultsBlock line={line} /> : null}
            </>
          )
        }
      />
      {stationary ? null : (
        <div className="s1-vw-actions">
          {examined ? (
            <>
              <span className="s1-vw-examined-by">
                <ProvenanceLabel source="human" action="examined" by={examination?.examinedBy} at={examination?.examinedAt} />
              </span>
              {readOnly ? null : (
                <button className="s1-button s1-vw-action" type="button" onClick={() => store.clearExamination(key)}>
                  Undo
                </button>
              )}
            </>
          ) : readOnly ? null : (
            <button className="s1-button s1-vw-action" type="button" aria-expanded={box === "examination"} onClick={() => setBox(box === "examination" ? null : "examination")}>
              <ClipboardCheck className="s1-vw-ico" aria-hidden />
              Record examination
            </button>
          )}
          {readOnly ? null : (
            <button className="s1-button s1-vw-action" type="button" aria-expanded={box === "company"} onClick={() => setBox(box === "company" ? null : "company")}>
              <Pencil className="s1-vw-ico" aria-hidden />
              Edit company figures
            </button>
          )}
          {onOpenEvidence ? (
            <button className="s1-button s1-vw-action" type="button" onClick={() => onOpenEvidence(line.key)}>
              <ExternalLink className="s1-vw-ico" aria-hidden />
              Open in Supporting documents
            </button>
          ) : null}
          {onRegisterFinding ? (
            <button className="s1-button s1-vw-action" type="button" onClick={() => onRegisterFinding(line)}>
              Register finding
            </button>
          ) : null}
        </div>
      )}
      {!stationary && box === "examination" ? (
        <RecordExamination
          title={title}
          examination={examined ? examination : undefined}
          onCancel={() => setBox(null)}
          onSave={() => {
            store.recordExamination(key);
            setBox(null);
          }}
          onClear={() => {
            store.clearExamination(key);
            setBox(null);
          }}
        />
      ) : null}
      {stationary ? null : companyForm}
    </div>
  );
}

/** The panels the lines (and unplaced records) fill, in display order. */
function panelsOf(lines: CalculationLine[], unplaced: CalcUnplaced[]): PanelDef[] {
  const all = [...lines, ...unplaced];
  const energy = new Map<string, string>();
  for (const l of all) if (l.counts_toward === "purchased_energy" && !energy.has(energyOf(l))) energy.set(energyOf(l), l.level2);
  return [...FIXED_PANELS, ...[...energy].map(([word, name]) => energyPanel(word, name)), STEAM_PANEL].filter((p) => all.some((l) => belongs(l, p)));
}

/** Their ids. */
export function panelIds(lines: CalculationLine[], unplaced: CalcUnplaced[] = []): string[] {
  return panelsOf(lines, unplaced).map((p) => p.id);
}

/** What stands in the header beside its totals: the panel's notes button (with several panels, each has its own), and where the reported total was read. */
export function panelHeader(ids: string[], lines: CalculationLine[], unplaced: CalcUnplaced[], comparisons: RecalcComparison[]): { tools: ReactNode; reportedFrom: string | null } | null {
  const panels = panelsOf(lines, unplaced).filter((p) => ids.includes(p.id));
  if (!panels.length) return null;
  const source = comparisons.find((c) => panels.some((p) => p.comparisonKey === c.key))?.reported_source;
  return {
    tools: panels.length === 1 ? <NoteButton target={{ type: "verification_block", key: panels[0].noteKey }} name={panels[0].title} /> : null,
    reportedFrom: source?.document
      ? reportedSourceWords(source.document) +
        (source.excluded ? ` \u00b7 ${source.excluded}` : source.used === "manual" && source.differs ? " (the figure entered differs)" : "")
      : null,
  };
}

/** A sign-off pill that has to break before its date is only as wide as its longer line: CSS leaves it the cell's width. */
function fitSignOffPills(box: HTMLDivElement | null) {
  if (!box?.firstElementChild || typeof ResizeObserver === "undefined") return;
  const fit = () => {
    for (const label of box.querySelectorAll<HTMLElement>(".s1-cp-signoff .s1-signoff__label")) {
      label.style.width = "";
      const [who, date] = Array.from(label.children) as HTMLElement[];
      if (who && date && date.offsetTop > who.offsetTop) label.style.width = `${Math.max(who.offsetWidth, date.offsetWidth)}px`;
    }
  };
  const resized = new ResizeObserver(fit);
  resized.observe(box.firstElementChild);
  const changed = new MutationObserver(fit);
  changed.observe(box, { childList: true, subtree: true, characterData: true });
  fit();
  return () => {
    resized.disconnect();
    changed.disconnect();
  };
}

export function CalculationPanels({
  lines,
  comparisons,
  gwpSet,
  gwpSetName = null,
  settings,
  onSave,
  store,
  onOpenDocument,
  focusLineKey,
  onOpenEvidence,
  unplaced = [],
  inputs,
  engagementId,
  only,
  totals,
  onDecided,
  canDecide,
  onRegisterFinding,
  onAddToRequest,
  revision,
}: {
  /** Goes up when a document open over the page saved something: an open line's working is fetched again. */
  revision?: number;
  /** Opens the Add to requests window about a stationary line (PRO-109). */
  onAddToRequest?: (line: CalculationLine) => void;
  /** Register a finding on a line (Verification's finding dialog). */
  onRegisterFinding?: (line: CalculationLine) => void;
  /** False for a read-only role: the trace shows decisions but offers no action. */
  canDecide?: boolean;
  /** Fetches each opened line's step-by-step trace; without it the summary panel is shown. */
  engagementId?: string;
  /** Called after a reviewer decision on a line's working is saved, so the recalculation is fetched again. */
  onDecided?: () => void;
  /** The panels to draw, open: "stationary", "mobile", "fugitive", "steam", or one "purchased_energy:<type>" per energy type on the row. */
  only: string[];
  /** The Total row's figures, so the drawer's Total is the row's own (the scope table's). */
  totals?: { reported: number | null; recomputed: number | null; difference: number | null };
  lines: CalculationLine[];
  /** Records on no line, per panel as "Not on a calculation line". */
  unplaced?: CalcUnplaced[];
  /** Company figures and shares that match nothing, shown as warnings by the company form. */
  inputs?: CalcLineInputs;
  /** The recalculation's comparisons: each panel's Reported, Recomputed, Difference and status. */
  comparisons: RecalcComparison[];
  gwpSet: string;
  /** The set alone as Claire's sheet writes it ("IPCC AR6"), for the stationary panel; null while none is accepted. */
  gwpSetName?: string | null;
  settings: RecalculationSettings;
  /** Saves settings.recalculation through the existing save path (which refetches); resolves to an error message or null. */
  onSave: (next: RecalculationSettings) => Promise<string | null>;
  store: VerificationStore;
  onOpenDocument?: (documentId: string, valueId?: string) => void;
  /** Opens on this line. */
  focusLineKey?: string;
  /** Shows "Open in Evidence" on each line when given. */
  onOpenEvidence?: (lineKey: string) => void;
}) {
  const panels = panelsOf(lines, unplaced);
  const [unplacedOpen, setUnplacedOpen] = useState<string | null>(null);
  const focused = lines.find((l) => l.key === focusLineKey);
  // The drawer opens its first line that differs (or the first), as the reviewer's next click anyway.
  const [openLine, setOpenLine] = useState<string | null>(() => {
    if (focused) return focused.key;
    const own = lines.filter((l) => panels.some((p) => only.includes(p.id) && belongs(l, p)) && l.category !== "biogenic");
    return (own.find((l) => l.status === "above") ?? own[0])?.key ?? null;
  });
  const focusRef = useRef<HTMLTableRowElement | null>(null);

  // A new focus key (Evidence's link) opens its line: adjusted while rendering, not in an effect.
  const [seenFocus, setSeenFocus] = useState(focusLineKey);
  if (focusLineKey !== seenFocus) {
    setSeenFocus(focusLineKey);
    if (focused) setOpenLine(focused.key);
  }
  useEffect(() => {
    if (openLine && openLine === focusLineKey) focusRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [openLine, focusLineKey]);

  const shown = panels.filter((p) => only.includes(p.id));
  if (!shown.length) return null;
  const head = comparisons.find((c) => shown.some((p) => p.comparisonKey === c.key));

  return (
    <section className="s1-cp" aria-label={`${shown.map((p) => p.title).join(", ")} by line`}>
      {shown.map((panel) => {
        // Biogenic lines sit in the panel they count toward, after the others, under their own heading.
        const own = lines.filter((l) => belongs(l, panel));
        const panelLines = [...own.filter((l) => l.category !== "biogenic"), ...own.filter((l) => l.category === "biogenic")];
        const panelUnplaced = unplaced.filter((u) => belongs(u, panel));
        const status = comparisonStatus(head);
        const reported = totals ? totals.reported : (head?.reported ?? null);
        const recomputed = totals ? totals.recomputed : (head?.recalculated ?? null);
        const difference = totals ? totals.difference : (head?.difference ?? null);
        // Stationary combustion follows Claire's design: Fuel, Facility · unit, Reported, Recomputed, Difference.
        const claire = panel.id === "stationary";
        const cols = claire ? 5 : 8;
        return (
          <div key={panel.id} className="s1-cp-cat">
            {shown.length > 1 ? (
              <div className="s1-cp-cat__head">
                <h3>{panel.title}</h3>
                <NoteButton target={{ type: "verification_block", key: panel.noteKey }} name={panel.title} />
              </div>
            ) : null}
            <div ref={fitSignOffPills} className={`s1-vw-scroll s1-cp-scroll${panelLines.some((l) => l.key === openLine) ? " is-expanded" : ""}`}>
              <table className={`s1-vw-table s1-cp-lines${claire ? "" : " s1-cp-lines--signoff"}`}>
                <thead>
                  <tr>
                    <th>{panel.firstColumn}</th>
                    <th>{panel.anchor} · unit</th>
                    {claire ? null : <th className="s1-vw-num">Consolidated share</th>}
                    <th className="s1-vw-num">Reported <span className="s1-cp-unit">({claire ? "mtCO₂e" : "t CO₂e"})</span></th>
                    <th className="s1-vw-num">Recomputed <span className="s1-cp-unit">({claire ? "mtCO₂e" : "t CO₂e"})</span></th>
                    <th className="s1-vw-num">Difference</th>
                    {claire ? null : <th>Examined</th>}
                    {claire ? null : <th className="s1-cp-notes-col" aria-label="Notes" />}
                  </tr>
                </thead>
                <tbody>
                  {panelLines.map((line, index) => {
                    const firstBiogenic = line.category === "biogenic" && panelLines.findIndex((l) => l.category === "biogenic") === index;
                    const isOpen = openLine === line.key;
                    const examined = isExamined(store.examinations[examinationKey("calc", line.key)]);
                    return (
                      <Fragment key={line.key}>
                        {firstBiogenic && !claire ? (
                          <tr className="s1-vw-group">
                            <td colSpan={cols}>Biogenic CO₂, reported separately</td>
                          </tr>
                        ) : null}
                        <tr className={`s1-vw-row${isOpen ? " is-selected" : ""}`} ref={line.key === focusLineKey ? focusRef : undefined} onClick={rowClick(() => setOpenLine(isOpen ? null : line.key))}>
                          <td>{line.level2}</td>
                          <td>
                            <button className="s1-vw-rowbtn" type="button" aria-expanded={isOpen} onClick={() => setOpenLine(isOpen ? null : line.key)}>
                              {unitOfLine(line) ? `${line.label} · ${unitOfLine(line)}` : line.label}
                            </button>
                          </td>
                          {claire ? null : <td className="s1-vw-num">{shareText(line.consolidated_share_pct)}</td>}
                          <td className="s1-vw-num">
                            {line.reported_total_co2e_t === null ? <span className="s1-muted">Not entered</span> : formatGasTonnes(line.reported_total_co2e_t)}
                          </td>
                          <td className="s1-vw-num">
                            {line.smb?.mixed ? <span className="s1-muted">Mixed refrigerants</span> : noFactorOf(line).length ? NOT_AVAILABLE : formatGasTonnes(line.results?.total_co2e_t)}
                          </td>
                          <td className="s1-vw-num">
                            <DiffChip value={line.difference_t ?? null} status={line.status} pct={line.difference_pct_of_base} incomplete={line.inputs_incomplete} />
                          </td>
                          {claire ? null : (
                            <>
                          <td className={`s1-vw-examined${examined ? " is-done" : ""}`}>
                            {examined ? (
                              <>
                                <Check className="s1-vw-ico" aria-hidden />
                                Examined
                              </>
                            ) : (
                              "Not examined"
                            )}
                          </td>
                          <td className="s1-cp-notes-col">
                            <div className="s1-cp-signoff">
                              <SignOffControl target={{ type: "calc_line", key: line.key }} name={`${line.level2} · ${line.label}`} compact />
                              <NoteButton target={{ type: "calc_line", key: line.key }} name={`${line.level2} · ${line.label}`} />
                            </div>
                          </td>
                            </>
                          )}
                        </tr>
                        {isOpen ? (
                          <tr className="s1-cp-expanded">
                            <td colSpan={cols}>
                              <LineDetail
                                line={line}
                                settings={settings}
                                gwpSet={gwpSet}
                                gwpSetName={gwpSetName}
                                onSave={onSave}
                                store={store}
                                onOpenDocument={onOpenDocument}
                                onOpenEvidence={onOpenEvidence}
                                onRegisterFinding={onRegisterFinding}
                                onAddToRequest={onAddToRequest}
                                siblings={panelLines}
                                inputs={inputs}
                                engagementId={engagementId}
                                onDecided={onDecided}
                                canDecide={canDecide}
                                revision={revision}
                              />
                            </td>
                          </tr>
                        ) : null}
                      </Fragment>
                    );
                  })}
                  {panelUnplaced.length && !claire ? (
                    <>
                      <tr className="s1-vw-group s1-vw-group--opens" onClick={rowClick(() => setUnplacedOpen(unplacedOpen === panel.id ? null : panel.id))}>
                        <td colSpan={8}>
                          <button
                            className="s1-vw-rowbtn"
                            type="button"
                            aria-expanded={unplacedOpen === panel.id}
                            onClick={() => setUnplacedOpen(unplacedOpen === panel.id ? null : panel.id)}
                          >
                            Not on a calculation line · {panelUnplaced.length}
                          </button>
                        </td>
                      </tr>
                      {unplacedOpen === panel.id
                        ? panelUnplaced.map((u, i) => (
                            <tr key={`${u.reason}:${u.level2}:${u.label}:${i}`}>
                              <td>{u.level2}</td>
                              <td>
                                {u.label} <span className="s1-muted">· {[UNPLACED_TEXT[u.reason], ...unplacedFlags(u)].join(" ")}</span>
                              </td>
                              <td />
                              <td />
                              <td className="s1-vw-num">
                                {formatGasTonnes(u.results.total_co2e_t)}
                                {u.results.biogenic_co2_t ? (
                                  <span className="s1-muted"> + {formatGasTonnes(u.results.biogenic_co2_t)} t biogenic CO₂, reported separately</span>
                                ) : null}
                              </td>
                              <td />
                              <td />
                              <td />
                            </tr>
                          ))
                        : null}
                    </>
                  ) : null}
                  {/* The row's own total, once, under the last of its panels. */}
                  {claire || panel !== shown[shown.length - 1] ? null : (
                  <tr className="s1-vw-total">
                    <td colSpan={3}>Total</td>
                    <td className="s1-vw-num">{reported === null ? "" : formatGasTonnes(reported)}</td>
                    <td className="s1-vw-num">{recomputed === null ? "" : formatGasTonnes(recomputed)}</td>
                    <td className="s1-vw-num">
                      <DiffChip value={difference} status={status} incomplete={head?.inputs_incomplete} />
                    </td>
                    <td />
                    <td />
                  </tr>
                  )}
                  {!claire && panelLines.some((l) => l.consolidated_share_pct !== null && l.consolidated_share_pct < 100) ? (
                    <tr>
                      <td colSpan={8} className="s1-muted">
                        Totals shown after consolidated share; the category total reconciles before share.
                      </td>
                    </tr>
                  ) : null}
                </tbody>
              </table>
            </div>
          </div>
        );
      })}
    </section>
  );
}

function belongs(line: { counts_toward: string; level2: string; level2_key?: string }, panel: PanelDef): boolean {
  return line.counts_toward === panel.category && (panel.energy === undefined || energyOf(line) === panel.energy);
}
