"use client";

import { SquareDashed, TextAlignJustify, CalendarRange, Undo2 } from "lucide-react";
import { useState, type Dispatch, type ReactNode, type SetStateAction } from "react";

import { BOX_SOURCES } from "../fixtures/methodology/methodologyReview";
import type { EngagementConfig } from "../types";
import {
  BOUNDARY_APPROACHES,
  GAS_STATUSES,
  GASES,
  GWP_HORIZONS,
  GWP_REPORTS,
  SCOPES,
  SOURCE_RECORD_OPTIONS,
  type BoundaryApproach,
  type FactorRow,
  type FactorScope,
  type GasStatus,
  type MValue,
  type MethodologyState,
} from "../types/methodology";
import type { AskDraft } from "../requests/requestsStore";
import {
  BOXES,
  acceptBox,
  addFacility,
  addFactor,
  allowedShares,
  boxHasIssue,
  boxStatus,
  boxVisible,
  canRevert,
  canRevertFacility,
  correctedFrom,
  currentApproach,
  editFactor,
  editGwp,
  lineVisible,
  markRequested,
  resolveFactor,
  resolveGwp,
  revertApproach,
  revertFacility,
  revertFactor,
  revertGwp,
  revertValue,
  setApproach,
  setFacilityName,
  setShare,
  setValue,
  type BoxDef,
  type Section,
} from "../utils/methodologyReview";
import { AddToRequestsModal } from "./AddToRequestsModal";
import { NoteButton } from "./Notes";

/**
 * Methodology review, built to Claire's sheet (13 Dec 2026): Inventory Boundary, Methods, then
 * Base year and recalculation. Every box has Source, Add to request, Note, History and Accept;
 * every line has Revert; every field is edited in place. Nothing is shown that the sheet does not name.
 */

type Update = Dispatch<SetStateAction<MethodologyState>>;
type Who = () => { by: string; at: string };

const SECTIONS: { id: Section; title: string; icon: ReactNode; tone: string }[] = [
  { id: "boundary", title: "Inventory Boundary", icon: <SquareDashed aria-hidden />, tone: "boundary" },
  { id: "methods", title: "Methods", icon: <TextAlignJustify aria-hidden />, tone: "methods" },
  { id: "base", title: "Base year and recalculation", icon: <CalendarRange aria-hidden />, tone: "boundary" },
];

const str = (v: MValue | undefined): string => (typeof v === "string" ? v : "");
const parts = (v: MValue | undefined): Record<string, string | string[]> => (v && typeof v === "object" && !Array.isArray(v) ? v : {});

export function MethodologyReview({
  state,
  onChange,
  verifier,
  onOpenDocument,
  engagement,
  onSaveAsk,
}: {
  state: MethodologyState;
  onChange: Update;
  /** The signed-in verifier, named on each change. */
  verifier: string;
  /** Opens the document a box was read from. */
  onOpenDocument?: (documentId: string) => void;
  engagement?: EngagementConfig;
  /** Saves an Add to request as a request not yet sent. */
  onSaveAsk?: (draft: AskDraft) => unknown;
}) {
  const who: Who = () => ({ by: verifier, at: new Date().toISOString() });
  const [requesting, setRequesting] = useState<BoxDef | null>(null);

  return (
    <section className="s1-content s1-mr">
      <header className="s1-ws-header">
        <div className="s1-ws-header__id">
          <h1>Methodology review</h1>
        </div>
      </header>

      {SECTIONS.map((section) => (
        <section key={section.id} className="s1-mr-card" aria-labelledby={`s1-mr-${section.id}`}>
          <div className="s1-mr-card__head">
            <span className={`s1-mr-card__icon s1-mr-card__icon--${section.tone}`}>{section.icon}</span>
            <h2 id={`s1-mr-${section.id}`} className="s1-mr-card__title">
              {section.title}
            </h2>
          </div>
          <div className="s1-mr-card__body">
            {BOXES.filter((b) => b.section === section.id && boxVisible(state, b.id)).map((box) => (
              <BoxFrame key={box.id} box={box} state={state} onChange={onChange} who={who} onOpenDocument={onOpenDocument} onRequest={() => setRequesting(box)}>
                <BoxBody box={box} state={state} onChange={onChange} who={who} />
              </BoxFrame>
            ))}
          </div>
        </section>
      ))}

      {requesting && engagement && onSaveAsk ? (
        <AddToRequestsModal
          target={{
            origin: "data_point",
            fieldKey: `methodology:${requesting.id}`,
            itemLabel: requesting.title,
            facilityName: null,
            period: null,
            headerLine: `Methodology review · ${requesting.title}`,
            defaultType: "clarify",
            prefill: "",
          }}
          engagement={engagement}
          onCancel={() => setRequesting(null)}
          onAdd={async (draft) => {
            await onSaveAsk(draft);
            onChange((s) => markRequested(s, requesting.id, who()));
            setRequesting(null);
          }}
        />
      ) : null}
    </section>
  );
}

/* ================================ the box ================================ */

function BoxFrame({
  box,
  state,
  onChange,
  who,
  onOpenDocument,
  onRequest,
  children,
}: {
  box: BoxDef;
  state: MethodologyState;
  onChange: Update;
  who: Who;
  onOpenDocument?: (documentId: string) => void;
  onRequest: () => void;
  children: ReactNode;
}) {
  const [history, setHistory] = useState(false);
  const status = boxStatus(state, box.id);
  const issue = boxHasIssue(state, box.id);
  const source = BOX_SOURCES[box.id];
  const entries = state.log.filter((e) => e.box === box.id);
  return (
    <div className="s1-mr-box s1-mr-mbox" aria-label={box.title} role="group">
      {box.id === "base" ? null : <div className="s1-mr-box__title">{box.title}</div>}
      <div className="s1-mr-mbox__body">{children}</div>
      <div className="s1-mr-mbox__foot">
        <div className="s1-mr-actions">
          <button className="s1-mr-btn" type="button" disabled={!source || !onOpenDocument} onClick={() => source && onOpenDocument?.(source.documentId)}>
            Source
          </button>
          <button className="s1-mr-btn" type="button" onClick={onRequest} aria-pressed={status.requested}>
            Add to request
          </button>
          <NoteButton target={{ screen: "methodology", key: `box:${box.id}` }} name={box.title} label="Note" />
          <button className="s1-mr-btn" type="button" aria-expanded={history} onClick={() => setHistory(!history)}>
            History
          </button>
          <button
            className={`s1-mr-btn s1-mr-btn--pri${status.accepted ? " is-done" : ""}`}
            type="button"
            disabled={issue}
            aria-pressed={status.accepted}
            onClick={() => !status.accepted && onChange((s) => acceptBox(s, box.id, who()))}
          >
            {status.accepted ? "Accepted" : "Accept"}
          </button>
        </div>
        {history ? (
          <ul className="s1-mr-history" aria-label={`History of ${box.title}`}>
            {entries.map((e, i) => (
              <li key={i}>
                {e.who} · {formatWhen(e.at)} · {e.what}
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </div>
  );
}

function RevertButton({ label, disabled, onClick }: { label: string; disabled: boolean; onClick: () => void }) {
  return (
    <button className="s1-mr-icon" type="button" aria-label={`Revert ${label}`} title="Revert" disabled={disabled} onClick={onClick}>
      <Undo2 aria-hidden />
    </button>
  );
}

/* ================================ lines ================================ */

/** A free-text line, edited in place; the change is kept when the field is left. */
function TextLine({ id, label, state, onChange, who, rows = 3, single = false, showLabel = true }: { id: string; label: string; state: MethodologyState; onChange: Update; who: Who; rows?: number; single?: boolean; showLabel?: boolean }) {
  const value = str(state.values[id]);
  const [draft, setDraft] = useState<string | null>(null);
  const commit = () => {
    if (draft !== null && draft !== value) onChange((s) => setValue(s, id, draft, who(), label));
    setDraft(null);
  };
  const shown = draft ?? value;
  return (
    <Line label={label} showLabel={showLabel} revert={<RevertButton label={label} disabled={!canRevert(state, id)} onClick={() => onChange((s) => revertValue(s, id, who(), label))} />}>
      {single ? (
        <input className="s1-mr-input" aria-label={label} placeholder="Not detected" value={shown} onChange={(e) => setDraft(e.target.value)} onBlur={commit} />
      ) : (
        <textarea className="s1-mr-input" aria-label={label} placeholder="Not detected" rows={rows} value={shown} onChange={(e) => setDraft(e.target.value)} onBlur={commit} />
      )}
    </Line>
  );
}

function Line({ label, revert, children, showLabel = true }: { label: string; revert: ReactNode; children: ReactNode; showLabel?: boolean }) {
  return (
    <div className="s1-mr-line">
      {showLabel ? <div className="s1-mr-line__label">{label}</div> : null}
      <div className="s1-mr-line__value">{children}</div>
      <div className="s1-mr-line__revert">{revert}</div>
    </div>
  );
}

function ChoiceLine({ id, label, options, state, onChange, who }: { id: string; label: string; options: readonly string[]; state: MethodologyState; onChange: Update; who: Who }) {
  return (
    <Line label={label} revert={<RevertButton label={label} disabled={!canRevert(state, id)} onClick={() => onChange((s) => revertValue(s, id, who(), label))} />}>
      <select className="s1-select s1-mr-select" aria-label={label} value={str(state.values[id])} onChange={(e) => onChange((s) => setValue(s, id, e.target.value, who(), label))}>
        {options.map((o) => (
          <option key={o} value={o}>
            {o}
          </option>
        ))}
      </select>
    </Line>
  );
}

function BoxBody({ box, state, onChange, who }: { box: BoxDef; state: MethodologyState; onChange: Update; who: Who }) {
  const common = { state, onChange, who };
  switch (box.id) {
    case "period":
      return <PeriodLine {...common} />;
    case "approach": {
      const approach = currentApproach(state);
      return (
        <Line
          label="Organizational boundary approach"
          showLabel={false}
          revert={<RevertButton label="organizational boundary approach" disabled={!canRevert(state, "approach")} onClick={() => onChange((s) => revertApproach(s, who()))} />}
        >
          <select
            className="s1-select s1-mr-select s1-mr-select--wide"
            aria-label="Organizational boundary approach"
            value={approach}
            onChange={(e) => onChange((s) => setApproach(s, e.target.value as BoundaryApproach, who()))}
          >
            {BOUNDARY_APPROACHES.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
        </Line>
      );
    }
    case "facilities":
      return <FacilityTable {...common} />;
    case "excluded":
      return <TextLine id="excluded" label={box.title} showLabel={false} {...common} />;
    case "acquisitions":
    case "leased":
      return <TextLine id={box.id} label={box.title} showLabel={false} {...common} />;
    case "gases":
      return (
        <>
          {GASES.map((gas) => (
            <ChoiceLine key={gas} id={`gas:${gas}`} label={gas} options={GAS_STATUSES satisfies readonly GasStatus[]} {...common} />
          ))}
        </>
      );
    case "scopes":
      return <ScopesLine {...common} />;
    case "scope1":
      return <YesNoLines prefix="s1" names={["Stationary Combustion", "Mobile Combustion", "Process Emissions", "Fugitive Emissions"]} {...common} />;
    case "location":
      return <YesNoLines prefix="loc" names={PURCHASED} {...common} />;
    case "market":
      return <YesNoLines prefix="mkt" names={PURCHASED} {...common} />;
    case "instruments":
      return <TextLine id="instruments" label={box.title} showLabel={false} {...common} />;
    case "biogenic":
      return <YesNoLines prefix="bio" names={["Direct Biogenic", "Indirect Biogenic"]} {...common} />;
    case "exclusions":
      return (
        <>
          <TextLine id="excl:inventory" label="Facilities, operations and/or emissions sources excluded from this inventory" {...common} />
          <TextLine id="excl:materiality" label="Sources excluded based on the materiality threshold" {...common} />
        </>
      );
    case "ef1":
      return <FactorList scope="scope1" {...common} />;
    case "ef2":
      return <FactorList scope="scope2" {...common} />;
    case "gwp":
      return <GwpList {...common} />;
    case "calc":
      return <CalculationLines {...common} />;
    case "base":
      return (
        <>
          <TextLine id="base:year" label="Base year" single {...common} />
          <TextLine id="base:policy" label="Recalculation policy" {...common} />
          {lineVisible(state, "base:restatement") ? <TextLine id="base:restatement" label="Restatement disclosed, with reason" {...common} /> : null}
        </>
      );
    default:
      return null;
  }
}

const PURCHASED = ["Purchased Electricity", "Purchased Heating", "Purchased Steam", "Purchased Cooling"];

function YesNoLines({ prefix, names, state, onChange, who }: { prefix: string; names: string[]; state: MethodologyState; onChange: Update; who: Who }) {
  return (
    <>
      {names.map((name) => (
        <ChoiceLine key={name} id={`${prefix}:${name}`} label={name} options={["Yes", "No"]} state={state} onChange={onChange} who={who} />
      ))}
    </>
  );
}

function PeriodLine({ state, onChange, who }: { state: MethodologyState; onChange: Update; who: Who }) {
  const p = parts(state.values.period);
  const set = (key: "start" | "end", value: string) => onChange((s) => setValue(s, "period", { ...parts(s.values.period), [key]: value } as MValue, who(), "the reporting period"));
  return (
    <Line label="Reporting period" showLabel={false} revert={<RevertButton label="reporting period" disabled={!canRevert(state, "period")} onClick={() => onChange((s) => revertValue(s, "period", who(), "the reporting period"))} />}>
      <div className="s1-mr-inline">
        <label className="s1-mr-part">
          <span className="s1-mr-label">Start date</span>
          <input className="s1-mr-input s1-mr-input--date" type="date" value={str(p.start)} onChange={(e) => set("start", e.target.value)} />
        </label>
        <label className="s1-mr-part">
          <span className="s1-mr-label">End date</span>
          <input className="s1-mr-input s1-mr-input--date" type="date" value={str(p.end)} onChange={(e) => set("end", e.target.value)} />
        </label>
      </div>
    </Line>
  );
}

function ScopesLine({ state, onChange, who }: { state: MethodologyState; onChange: Update; who: Who }) {
  const selected = Array.isArray(state.values.scopes) ? state.values.scopes : [];
  const toggle = (scope: string) => {
    const next = selected.includes(scope) ? selected.filter((s) => s !== scope) : SCOPES.filter((s) => s === scope || selected.includes(s));
    onChange((s) => setValue(s, "scopes", next, who(), "the scopes covered"));
  };
  return (
    <Line label="Scopes covered" showLabel={false} revert={<RevertButton label="scopes covered" disabled={!canRevert(state, "scopes")} onClick={() => onChange((s) => revertValue(s, "scopes", who(), "the scopes covered"))} />}>
      <div className="s1-mr-checks">
        {SCOPES.map((scope) => (
          <label key={scope} className="s1-mr-check">
            <input type="checkbox" checked={selected.includes(scope)} onChange={() => toggle(scope)} />
            {scope}
          </label>
        ))}
      </div>
    </Line>
  );
}

function CalculationLines({ state, onChange, who }: { state: MethodologyState; onChange: Update; who: Who }) {
  const common = { state, onChange, who };
  const process = parts(state.values["calc:process"]);
  const sources = parts(state.values["calc:sources"]);
  const selected = Array.isArray(sources.selected) ? sources.selected : [];
  const setProcess = (key: "text" | "link", value: string) =>
    onChange((s) => setValue(s, "calc:process", { text: str(parts(s.values["calc:process"]).text), link: str(parts(s.values["calc:process"]).link), [key]: value }, who(), "the process-specific calculations"));
  const setSources = (next: { selected: string[]; other: string }) => onChange((s) => setValue(s, "calc:sources", next, who(), "the source records"));
  return (
    <>
      <TextLine id="calc:approach" label="Calculation approach" rows={4} {...common} />
      <Line label="Process-specific calculations, including tools or models used" revert={<RevertButton label="process-specific calculations" disabled={!canRevert(state, "calc:process")} onClick={() => onChange((s) => revertValue(s, "calc:process", who(), "the process-specific calculations"))} />}>
        <div className="s1-mr-stack">
          <BlurInput multiline rows={3} label="Process-specific calculations" placeholder="Not detected" value={str(process.text)} onCommit={(v) => setProcess("text", v)} />
          <label className="s1-mr-part">
            <span className="s1-mr-label">Weblink</span>
            <BlurInput label="Process-specific calculations weblink" value={str(process.link)} onCommit={(v) => setProcess("link", v)} />
          </label>
        </div>
      </Line>
      {lineVisible(state, "calc:estimation") ? <TextLine id="calc:estimation" label="Estimation method for missing data" {...common} /> : null}
      {lineVisible(state, "calc:sources") ? (
        <Line label="Source records" revert={<RevertButton label="source records" disabled={!canRevert(state, "calc:sources")} onClick={() => onChange((s) => revertValue(s, "calc:sources", who(), "the source records"))} />}>
          <div className="s1-mr-stack">
            <div className="s1-mr-checks">
              {SOURCE_RECORD_OPTIONS.map((option) => (
                <label key={option} className="s1-mr-check">
                  <input
                    type="checkbox"
                    checked={selected.includes(option)}
                    onChange={() =>
                      setSources({
                        selected: selected.includes(option) ? selected.filter((o) => o !== option) : SOURCE_RECORD_OPTIONS.filter((o) => o === option || selected.includes(o)),
                        other: str(sources.other),
                      })
                    }
                  />
                  {option}
                </label>
              ))}
            </div>
            {selected.includes("Other") ? (
              <BlurInput label="Other source records" value={str(sources.other)} onCommit={(v) => setSources({ selected, other: v })} />
            ) : null}
          </div>
        </Line>
      ) : null}
    </>
  );
}

/* ============================ facilities in the boundary ============================ */

function FacilityTable({ state, onChange, who }: { state: MethodologyState; onChange: Update; who: Who }) {
  const approach = currentApproach(state);
  const accepted = boxStatus(state, "facilities").accepted;
  return (
    <div className="s1-mr-scroll">
      <table className="s1-mr-table s1-mr-facilities">
        <thead>
          <tr>
            <th>Facility</th>
            <th className="s1-mr-col-share">Share ({approach})</th>
            <th aria-hidden />
            <th aria-hidden />
          </tr>
        </thead>
        <tbody>
          {state.facilities.map((row) => {
            const allowed = allowedShares(row, approach);
            const share = row.shares[approach];
            const corrected = accepted ? correctedFrom(row, approach) : null;
            return (
              <tr key={row.id}>
                <td>
                  <FacilityName value={row.name} onCommit={(name) => onChange((s) => setFacilityName(s, row.id, name, who()))} />
                </td>
                <td>
                  <span className="s1-mr-pct">
                    {allowed ? (
                      <select
                        className="s1-select s1-mr-select s1-mr-select--share"
                        aria-label={`Share (${approach}) for ${row.name || "new facility"}`}
                        value={share}
                        onChange={(e) => onChange((s) => setShare(s, row.id, Number(e.target.value), who()))}
                      >
                        {allowed.map((n) => (
                          <option key={n} value={n}>
                            {n}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <BlurInput
                        number
                        className="s1-mr-input--pct"
                        label={`Share (${approach}) for ${row.name || "new facility"}`}
                        value={String(share)}
                        onCommit={(v) => v !== "" && onChange((s) => setShare(s, row.id, Number(v), who()))}
                      />
                    )}
                    %
                  </span>
                </td>
                <td>
                  {row.changedFrom !== null && !accepted ? <span className="s1-mr-chip s1-mr-chip--corrected">Changed from {row.changedFrom}%</span> : null}
                  {corrected !== null ? <span className="s1-mr-chip s1-mr-chip--corrected">Corrected from {corrected}%</span> : null}
                </td>
                <td>
                  <RevertButton
                    label={`facility ${row.name || "new facility"}`}
                    disabled={!canRevertFacility(row)}
                    onClick={() => onChange((s) => revertFacility(s, row.id, who()))}
                  />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="s1-mr-box__foot">
        <button className="s1-mr-btn" type="button" onClick={() => onChange((s) => addFacility(s, who()))}>
          + Add facility
        </button>
      </div>
    </div>
  );
}

/** An input that keeps its text while typing and hands it over when the field is left, so one edit is one history entry. */
function BlurInput({
  value,
  onCommit,
  label,
  placeholder,
  multiline = false,
  rows = 3,
  number = false,
  className = "",
}: {
  value: string;
  onCommit: (value: string) => void;
  label: string;
  placeholder?: string;
  multiline?: boolean;
  rows?: number;
  number?: boolean;
  className?: string;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const done = () => {
    if (draft !== null && draft !== value) onCommit(draft);
    setDraft(null);
  };
  const shared = { className: `s1-mr-input ${className}`.trim(), "aria-label": label, placeholder, value: draft ?? value, onBlur: done };
  return multiline ? (
    <textarea {...shared} rows={rows} onChange={(e) => setDraft(e.target.value)} />
  ) : (
    <input {...shared} type={number ? "number" : "text"} {...(number ? { min: 0, max: 100 } : {})} onChange={(e) => setDraft(e.target.value)} />
  );
}

function FacilityName({ value, onCommit }: { value: string; onCommit: (name: string) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <input
      className="s1-mr-input"
      aria-label="Facility"
      value={draft ?? value}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={() => {
        if (draft !== null && draft !== value) onCommit(draft);
        setDraft(null);
      }}
    />
  );
}

/* ============================ emission factors and GWP ============================ */

function FactorList({ scope, state, onChange, who }: { scope: FactorScope; state: MethodologyState; onChange: Update; who: Who }) {
  return (
    <div className="s1-mr-scroll">
      <table className="s1-mr-table s1-mr-factors s1-mr-ef">
        <thead>
          <tr>
            <th>Database</th>
            <th className="s1-mr-col-flag">Issue</th>
            <th aria-hidden />
          </tr>
        </thead>
        <tbody>
          {state.factors[scope].map((row) => (
            <FactorLine key={row.id} row={row} scope={scope} state={state} onChange={onChange} who={who} />
          ))}
        </tbody>
      </table>
      <div className="s1-mr-box__foot">
        <button className="s1-mr-btn" type="button" onClick={() => onChange((s) => addFactor(s, scope, who()))}>
          + Add source
        </button>
      </div>
    </div>
  );
}

function FactorLine({ row, scope, onChange, who }: { row: FactorRow; scope: FactorScope; state: MethodologyState; onChange: Update; who: Who }) {
  const [draft, setDraft] = useState<{ database: string; year: string } | null>(null);
  const shown = draft ?? row;
  const commit = () => {
    if (draft && (draft.database !== row.database || draft.year !== row.year)) onChange((s) => editFactor(s, scope, row.id, draft, who()));
    setDraft(null);
  };
  return (
    <tr className={row.issue ? "is-flagged" : undefined}>
      <td>
        <div className="s1-mr-dbline">
          <input className="s1-mr-input" aria-label="Database" value={shown.database} onChange={(e) => setDraft({ database: e.target.value, year: shown.year })} onBlur={commit} />
          <input className="s1-mr-input s1-mr-input--year" aria-label="Year" value={shown.year} onChange={(e) => setDraft({ database: shown.database, year: e.target.value })} onBlur={commit} />
        </div>
      </td>
      <td>{row.issue ? <span className="s1-mr-flag">{row.issue}</span> : null}</td>
      <td>
        <div className="s1-mr-actions">
          {row.issue ? (
            <button className="s1-mr-btn" type="button" onClick={() => onChange((s) => resolveFactor(s, scope, row.id, who()))}>
              Resolve
            </button>
          ) : null}
          <RevertButton label={`${row.database || "source"} ${row.year}`.trim()} disabled={row.prev.length === 0} onClick={() => onChange((s) => revertFactor(s, scope, row.id, who()))} />
        </div>
      </td>
    </tr>
  );
}

function GwpList({ state, onChange, who }: { state: MethodologyState; onChange: Update; who: Who }) {
  return (
    <div className="s1-mr-scroll">
      <table className="s1-mr-table s1-mr-factors s1-mr-gwp">
        <thead>
          <tr>
            <th>Assessment report</th>
            <th>Time horizon</th>
            <th className="s1-mr-col-flag">Issue</th>
            <th aria-hidden />
          </tr>
        </thead>
        <tbody>
          {state.gwp.map((row) => (
            <tr key={row.id} className={row.issue ? "is-flagged" : undefined}>
              <td>
                <select className="s1-select s1-mr-select s1-mr-select--fill" aria-label="Assessment report" value={row.report} onChange={(e) => onChange((s) => editGwp(s, row.id, { report: e.target.value }, who()))}>
                  {GWP_REPORTS.map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </select>
              </td>
              <td>
                <select className="s1-select s1-mr-select s1-mr-select--fill" aria-label="Time horizon" value={row.horizon} onChange={(e) => onChange((s) => editGwp(s, row.id, { horizon: e.target.value }, who()))}>
                  {GWP_HORIZONS.map((h) => (
                    <option key={h} value={h}>
                      {h}
                    </option>
                  ))}
                </select>
              </td>
              <td>{row.issue ? <span className="s1-mr-flag">{row.issue}</span> : null}</td>
              <td>
                <div className="s1-mr-actions">
                  {row.issue ? (
                    <button className="s1-mr-btn" type="button" onClick={() => onChange((s) => resolveGwp(s, row.id, who()))}>
                      Resolve
                    </button>
                  ) : null}
                  <RevertButton label="GWP source" disabled={row.prev.length === 0} onClick={() => onChange((s) => revertGwp(s, row.id, who()))} />
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function formatWhen(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? iso
    : date.toLocaleString("en-US", { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" });
}
