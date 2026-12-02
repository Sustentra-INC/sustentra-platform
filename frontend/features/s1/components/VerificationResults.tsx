"use client";

import { InfoTip } from "./InfoTip";
import { Fragment, useEffect, useState, type ReactNode } from "react";

import type { TeamMember } from "../types/engagement";
import type { GasResultRow, ResultBoxKey, ResultBoxTotal, ResultLine } from "../types/verificationResults";
import type { VerificationStore } from "../verification/verificationStore";
import { VerificationWorkspace, type FindingTarget } from "./VerificationWorkspace";

/**
 * Verification results (screen 6): the live results' boxes, cards and calculation panels (VerificationWorkspace), with
 * Register finding on a card's line. Examination state and next action are the verifier's, kept in the verification store.
 */

export function VerificationResults({
  store,
  inputs,
  lines,
  team = [],
  signedInLogin,
  boxTotals,
  gasRows,
  basis,
  onOpenDocument,
  registerFindings = false,
  liveMateriality,
  panels,
  lineDetail,
}: {
  store: VerificationStore;
  /** Shown above the results table, e.g. the recalculation inputs. */
  inputs?: ReactNode;
  /** The client's inventory lines, by facility: Results shows reported vs recomputed in three panes. */
  lines?: ResultLine[];
  team?: TeamMember[];
  signedInLogin?: string;
  /** Live results: each box's own totals (see VerificationWorkspace). */
  boxTotals?: Partial<Record<ResultBoxKey, ResultBoxTotal>>;
  /** Live results: the per-gas data points. */
  gasRows?: GasResultRow[];
  /** Live results: what the numbers rest on (documents, GWP basis, materiality), behind the ⓘ. */
  basis?: string;
  /** Live results: open a reviewed record's document from the Source pane. */
  onOpenDocument?: (documentId: string) => void;
  /**
   * Live results: each calculation card offers Register finding for its line (findings feed
   * Output and the Excel export). The demo's cards do not, for now (product, 2026-10-15).
   */
  registerFindings?: boolean;
  /** Live results: the materiality tolerance as a fraction (0.05), for the % material colours. */
  liveMateriality?: number;
  /** Live results: the per-line calculation panels, under the boxes. */
  panels?: ReactNode;
  /** Live results: what a row's drawer shows in place of its facility table, or null to keep the table. */
  lineDetail?: (line: ResultLine) => ReactNode | null;
}) {
  const [tab, setTab] = useState<"results" | "findings">("results");
  const [findingFor, setFindingFor] = useState<FindingTarget | null>(null);

  return (
    <section className="s1-content s1-vr">
      <header className="s1-ws-header">
        <div className="s1-ws-header__id">
          <h1>Verification</h1>
          <InfoTip label="Verification">
            {lines
              ? "What the client reported against what the evidence recomputes, down to the input that explains each difference."
              : "Every data point: reported, recomputed, and your position on each."}
            {basis ? ` ${basis}` : null}
          </InfoTip>
        </div>
        {/* The three-pane page has no Results / Findings switch for now (product, 2026-10-15). */}
        {lines ? null : (
          <div className="s1-ws-factabs s1-ws-factabs--seg" role="group" aria-label="Show">
            <button className={`s1-ws-factab${tab === "results" ? " is-on" : ""}`} type="button" aria-pressed={tab === "results"} onClick={() => setTab("results")}>
              Results
            </button>
            <button className={`s1-ws-factab${tab === "findings" ? " is-on" : ""}`} type="button" aria-pressed={tab === "findings"} onClick={() => setTab("findings")}>
              <span className="s1-ws-factab__n">{store.findings.length}</span> Findings
            </button>
          </div>
        )}
      </header>

      {tab === "results" ? (
        <>
          {inputs}
          {lines ? (
            <VerificationWorkspace
              lines={lines}
              store={store}
              team={team}
              signedInLogin={signedInLogin}
              boxTotals={boxTotals}
              gasRows={gasRows}
              onOpenDocument={onOpenDocument}
              onRegisterFinding={registerFindings ? setFindingFor : undefined}
              materiality={liveMateriality}
              detail={lineDetail}
            />
          ) : null}
          {panels}
        </>
      ) : (
        <FindingsTab store={store} />
      )}

      {findingFor ? (
        <RegisterFindingModal
          target={findingFor}
          onCancel={() => setFindingFor(null)}
          onRegister={(sentence, cause, magnitude) => {
            store.registerFinding({
              dataPointId: findingFor.dataPointId,
              dataPointLabel: findingFor.label,
              sentence,
              cause,
              magnitude,
              status: "Open",
              withClientSince: null,
            });
            setFindingFor(null);
          }}
        />
      ) : null}
    </section>
  );
}

function FindingsTab({ store }: { store: VerificationStore }) {
  if (store.findings.length === 0) {
    return (
      <div className="s1-ws-empty">
        <p>No findings yet. Register one from the Results tab.</p>
      </div>
    );
  }
  // Grouped by cause; within a cause, insertion order (magnitude is free text,
  // so a strict magnitude-descending sort is deferred — see note).
  const byCause = new Map<string, typeof store.findings>();
  store.findings.forEach((f) => byCause.set(f.cause, [...(byCause.get(f.cause) ?? []), f]));

  return (
    <>
      <p className="s1-muted s1-vr-note">
        Finding, magnitude and &ldquo;with the client since&rdquo; are the verifier&rsquo;s words or request-linked — not
        machine output. Magnitude-descending order is deferred (magnitude is free text for now).
      </p>
      <div className="s1-table-wrap">
        <table className="s1-table">
          <thead>
            <tr>
              <th>Data point</th>
              <th>Finding</th>
              <th>Cause</th>
              <th>Magnitude</th>
              <th>Status</th>
              <th>Registered</th>
              <th>With the client since</th>
            </tr>
          </thead>
          <tbody>
            {Array.from(byCause.entries()).map(([cause, findings]) => (
              <Fragment key={cause}>
                <tr className="s1-ws-group">
                  <td colSpan={7}>{cause}</td>
                </tr>
                {findings.map((f) => (
                  <tr key={f.id}>
                    <td>{f.dataPointLabel}</td>
                    <td>{f.sentence}</td>
                    <td>{f.cause}</td>
                    <td className="s1-num">{f.magnitude}</td>
                    <td>
                      <span className="s1-state s1-state--open">{f.status}</span>
                    </td>
                    <td>
                      {f.registeredBy ?? <span className="s1-muted">Not recorded</span>}
                      {f.registeredAt ? <div className="s1-num s1-muted">{formatWhen(f.registeredAt)}</div> : null}
                    </td>
                    <td className="s1-muted">{f.withClientSince ?? "Request-linked"}</td>
                  </tr>
                ))}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function RegisterFindingModal({
  target,
  onCancel,
  onRegister,
}: {
  /** The data point (a legacy row, or a line of the boxes) the finding is about. */
  target: FindingTarget;
  onCancel: () => void;
  onRegister: (sentence: string, cause: string, magnitude: string) => void;
}) {
  const [sentence, setSentence] = useState("");
  const [cause, setCause] = useState("");
  const [magnitude, setMagnitude] = useState(target.delta ?? "");
  // Escape cancels the dialog, and only the dialog: it stops here, on the document, so the
  // calculation panel's window listener never sees it. (A DOM check there is not enough: in a
  // real browser React commits this close in the microtask between the two listeners.)
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.stopPropagation();
      onCancel();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onCancel]);
  return (
    <div className="s1-modal-scrim" role="presentation" onClick={onCancel}>
      <div className="s1-modal" role="dialog" aria-modal="true" aria-label="Register finding" onClick={(e) => e.stopPropagation()}>
        <div className="s1-modal__head">
          <strong>Register finding</strong>
          <div className="s1-muted">{target.label}</div>
        </div>
        <label className="s1-modal__field">
          <span>Finding — in one sentence</span>
          <textarea className="s1-textarea" rows={2} value={sentence} onChange={(e) => setSentence(e.target.value)} placeholder="What is wrong, in plain words" />
        </label>
        <label className="s1-modal__field">
          <span>Cause</span>
          <input className="s1-input" value={cause} onChange={(e) => setCause(e.target.value)} placeholder="e.g. Emission factor mismatch" />
        </label>
        <label className="s1-modal__field">
          <span>Magnitude</span>
          <input className="s1-input" value={magnitude} onChange={(e) => setMagnitude(e.target.value)} placeholder="e.g. +10.7% / 165 tCO₂e" />
        </label>
        <div className="s1-modal__actions">
          <button
            className="s1-button"
            type="button"
            disabled={!sentence.trim() || !cause.trim()}
            onClick={() => onRegister(sentence.trim(), cause.trim(), magnitude.trim() || "n/a")}
          >
            Register finding
          </button>
          <button className="s1-button" type="button" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}

function formatWhen(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? iso
    : d.toLocaleString(undefined, { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" });
}
