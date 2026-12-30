"use client";

import { CountedAsZeroNote } from "./CountedAsZeroNote";
import { ExcludesLockedNote } from "./ExcludesLockedNote";
import { ProvenanceLabel } from "./ProvenanceLabel";
import { useState } from "react";

import { SHOW_COVERAGE } from "../constants/features";
import type { EngagementConfig } from "../types";
import { SavedCopies } from "./SavedCopies";
import { useFileDownload } from "./useFileDownload";
import type { Finding } from "../types/verification";
import type { ResultState } from "../types/verificationResults";
import type { DashboardFigures } from "../utils/engagementActivity";
import { formatReportingPeriod } from "../utils/formatPeriod";
import { type InventoryTotal, type LiveStatementFigures, type LiveStatementRow, type StatementOutcome } from "../utils/outputStatement";
import { formatPercent, formatSignedTonnes, formatTonnes } from "../utils/verificationTable";

/** What the statement needs beyond the engagement and its counts (BackendOutputScreen builds it, demo and live). */
export interface LiveOutput {
  statement: LiveStatementFigures;
  /** The whole workpaper as an Excel workbook (the one real export). */
  exportHref: string;
  /** Set when downloads are kept (the real backend): the engagement whose saved copies are listed under the button.
   *  Absent on the demo site, which serves a fixed file and keeps nothing. */
  savedCopiesFor?: string;
  /** The screen's handler for an ended session (true when it dealt with it). */
  onError?: (error: unknown) => boolean;
  /** Accepted on Methodology review; null or absent while none is. */
  boundaryApproach?: string | null;
  /** The engagement's value counts (the server's, as on the Dashboard); null while unknown: no line is shown. */
  valueTotals?: { accepted: number; toReview: number } | null;
  /** The GWP set as Results names it, e.g. "AR5 · 100-year (Methodology review)". */
  gwpBasis: string;
  /** The emission factor sources the figures were calculated on, as the server names them; empty when it names none. */
  efSources: string[];
  /** One line per scope (`ef_sources_used`); without it the sources are listed together. */
  efSourceRows?: { label: string; value: string }[];
  /** Set when Methodology review chose a GWP set that cannot be calculated: the notice replaces the download. */
  blocked?: string | null;
  /** The findings the verifier registered. */
  findings: Finding[];
  /** More lines for Basis of evidence: fully reviewed documents, records left out, what is not calculated. */
  basisLines: string[];
}

const NOT_SET = "Not set";

/**
 * Output (screen 7), Findings and conclusions: the statement on the engagement's results, in demo and live alike. Only
 * what exists is shown: the one real export, a draft band (no opinion is issued here), recalculated rather than
 * verified figures, a reported value only where one is entered, and states where a total is still open.
 */
export function OutputScreen({
  engagement,
  figures,
  live,
}: {
  engagement?: EngagementConfig;
  figures?: DashboardFigures;
  live: LiveOutput;
}) {
  const { statement } = live;
  const [savedRefresh, setSavedRefresh] = useState(0);
  // Fetched in the page, not a plain link, so a refusal shows its own words instead of a failed or JSON file.
  const download = useFileDownload(live.onError, () => setSavedRefresh((n) => n + 1));
  const client = engagement?.clientName || engagement?.engagementName || "Engagement";
  const period = engagement ? formatReportingPeriod(engagement.reportingPeriod.start, engagement.reportingPeriod.end) : NOT_SET;
  const team = engagement?.engagementTeam?.map((m) => m.name).filter(Boolean).join(", ");
  const threshold = formatPercent(statement.materiality);
  const { location, market } = statement;
  const reportedSub = (total: InventoryTotal) =>
    [total.reported === null ? "Reported total not entered" : `Reported ${formatTonnes(total.reported)}`, total.partial ? "partial: at least this" : ""]
      .filter(Boolean)
      .join(" · ");

  return (
    <section className="s1-content s1-output">
      <header className="s1-ws-header">
        <div className="s1-ws-header__id">
          <h1>Findings and conclusions</h1>
          <span className="s1-muted">The assurance deliverable this engagement produces, from the reviewed evidence.</span>
        </div>
        <div className="s1-out-actions">
          <span className="s1-state s1-state--open s1-out-status">Draft · not issued</span>
          {live.blocked ? (
            <button className="s1-button s1-button--pri" type="button" disabled aria-describedby="s1-out-blocked">
              <CsvIcon /> Download workpaper (Excel)
            </button>
          ) : (
            live.savedCopiesFor ? (
              <button
                className="s1-button s1-button--pri"
                type="button"
                disabled={download.busy}
                aria-busy={download.busyId === "live"}
                onClick={() => void download.start("live", live.exportHref, "workpaper.xlsx")}
              >
                <CsvIcon /> {download.busyId === "live" ? "Preparing…" : "Download workpaper (Excel)"}
              </button>
            ) : (
              <a className="s1-button s1-button--pri" href={live.exportHref} download>
                <CsvIcon /> Download workpaper (Excel)
              </a>
            )
          )}
        </div>
      </header>
      {live.blocked ? (
        <p id="s1-out-blocked" className="s1-vw-red" role="alert">
          {live.blocked} The workpaper cannot be produced until this is fixed there.
        </p>
      ) : null}

      {download.message ? (
        <p className="s1-vw-red" role="alert">
          {download.message}
        </p>
      ) : null}

      {live.savedCopiesFor ? (
        <SavedCopies
          engagementId={live.savedCopiesFor}
          refreshKey={savedRefresh}
          busyId={download.busyId}
          onDownload={(id, url) => void download.start(id, url, "workpaper.xlsx")}
        />
      ) : null}

      <article className="s1-out-doc">
        <div className="s1-out-doc__band">
          <div className="s1-out-brand">Sustentra</div>
          <div className="s1-out-eyebrow">Draft working paper · not an assurance opinion</div>
        </div>

        <div className="s1-out-titleblock">
          <h2>{client}</h2>
          <p className="s1-muted">Greenhouse gas emissions statement · Scope 1 and Scope 2 · recalculated from reviewed evidence</p>
        </div>

        <dl className="s1-out-meta">
          <MetaItem label="Reporting period" value={period} />
          <MetaItem label="Regulation" value={engagement?.regulation || NOT_SET} />
          <MetaItem label="Assurance level" value={engagement?.assuranceLevel || NOT_SET} />
          <MetaItem label="Organizational boundary approach" value={live.boundaryApproach || NOT_SET} />
          <MetaItem label="Methodology" value={engagement?.methodology || "GHG Protocol Corporate Standard"} />
          {live.efSourceRows?.length ? (
            live.efSourceRows.map((row) => <MetaItem key={row.label} label={row.label} value={row.value} />)
          ) : (
            <MetaItem label="Emission factors" value={live.efSources.join(", ") || NOT_SET} />
          )}
          <MetaItem label="GWP basis" value={live.gwpBasis} />
          {team ? <MetaItem label="Engagement team" value={team} /> : null}
        </dl>

        <section className="s1-out-section">
          <h3>Conclusion</h3>
          {statement.materialBoxes.length || statement.openBoxes.length ? <CheckedBySystem /> : null}
          {statement.materialBoxes.length ? (
            <p className="s1-out-draftnote" role="note">
              Draft:{" "}
              {statement.materialBoxes
                .map((b) =>
                  b.pctMaterial === null
                    ? `${b.title} is reported as 0 while the evidence gives ${formatTonnes(b.difference)} tCO2e`
                    : `${b.title} differs from the evidence by ${formatPercent(b.pctMaterial, true)} of its reported total`
                )
                .join("; ")}
              , above the {threshold} materiality threshold.
            </p>
          ) : null}
          {statement.openBoxes.length ? (
            <p className="s1-out-draftnote" role="note">
              Not compared yet: {statement.openBoxes.map((b) => `${b.title} (${b.state.label.toLowerCase()})`).join("; ")}.
            </p>
          ) : null}
          <p className="s1-out-lead s1-out-placeholder">
            The verifier writes the conclusion when the report is issued. Until then this is a draft working paper, not an
            assurance opinion.
          </p>
        </section>

        <section className="s1-out-section">
          <h3>Recalculated emissions</h3>
          <CheckedBySystem />
          <div className="s1-out-tiles">
            <BigTile
              label="Total (location-based)"
              value={location.recomputed === null ? "Not available" : formatTonnes(location.recomputed)}
              unit="tCO2e"
              tone="accent"
              sub={reportedSub(location)}
              countedAsZero={location.countedAsZero}
            />
            <BigTile
              label="Total (market-based)"
              value={market.recomputed === null ? "Not available" : formatTonnes(market.recomputed)}
              unit="tCO2e"
              sub={reportedSub(market)}
              countedAsZero={market.countedAsZero}
            />
            <BigTile
              label="Uncorrected misstatement"
              value={statement.misstatement === null ? "Not compared yet" : formatSignedTonnes(statement.misstatement)}
              unit={statement.misstatement === null ? "" : "tCO2e"}
              sub={
                statement.misstatementReason ??
                (statement.misstatementPct === null ? undefined : `${formatPercent(statement.misstatementPct, true)} of the reported total`)
              }
            />
            <BigTile
              label="Materiality threshold"
              value={threshold.replace("%", "")}
              unit="%"
              sub={
                statement.materialityTonnes === null
                  ? undefined
                  : `${formatTonnes(statement.materialityTonnes)} tCO2e${
                      statement.materialityBase === "recalculated" ? " of the recalculated total" : ""
                    }`
              }
            />
          </div>

          <div className="s1-table-wrap s1-out-tablewrap">
            <table className="s1-table s1-out-table">
              <thead>
                <tr>
                  <th>Emissions category</th>
                  <th>Basis</th>
                  <th className="s1-out-num">Reported</th>
                  <th className="s1-out-num">Recalculated</th>
                  <th>Outcome</th>
                </tr>
              </thead>
              <tbody>
                {statement.rows.map((row) => (
                  <LiveScopeRow key={`${row.label}|${row.basis}`} row={row} />
                ))}
              </tbody>
              <tfoot>
                <tr className="s1-out-total">
                  <td colSpan={2}>Total location-based Scope 1 + Scope 2</td>
                  <td className="s1-out-num">{location.reported === null ? "Not entered" : formatTonnes(location.reported)}</td>
                  <td className="s1-out-num">{location.recomputed === null ? "Not available" : formatTonnes(location.recomputed)}</td>
                  <td>
                    {location.partial ? <span className="s1-state s1-state--open">Partial</span> : null}
                    <ExcludesLockedNote names={location.excludesLocked} />
                    <CountedAsZeroNote labels={location.countedAsZero} />
                  </td>
                </tr>
              </tfoot>
            </table>
          </div>
          <p className="s1-muted s1-out-foot">
            Figures in tCO2e, as on Verification: recalculated from reviewed evidence
            {live.efSources.length ? ` on the ${live.efSources.join(", ")}` : ""}. Reported figures are the client&rsquo;s totals, entered on Verification or accepted from its summary documents. Biogenic CO₂ is reported
            outside the scopes.
          </p>
        </section>

        <section className="s1-out-section s1-out-split">
          <div>
            <h3>Differences found</h3>
            {statement.differences.length ? (
              <>
                <CheckedBySystem />
                <ul className="s1-out-list">
                  {statement.differences.slice(0, 5).map((d) => (
                    <li key={d.label}>
                      <LiveOutcome outcome={d.outcome} state={d.state} />
                      <span className="s1-out-list__text">
                        {d.label}, {formatSignedTonnes(d.difference)} tCO2e
                        {/* The % the outcome is judged on: a line's of its box, a total's of itself. */}
                        {d.pct === null ? "" : ` (${formatPercent(d.pct, true)}${d.pctOf ? ` of ${d.pctOf}` : ""})`}
                        {d.zero === "self"
                          ? ": reported as 0"
                          : d.zero === "scope"
                            ? `: the ${d.pctOf} total is reported as 0`
                            : d.outcome === "material"
                              ? `: above the ${threshold} materiality threshold`
                              : `: below the ${threshold} materiality threshold`}
                      </span>
                    </li>
                  ))}
                </ul>
              </>
            ) : (
              <p className="s1-muted">No difference between a reported figure and the evidence yet.</p>
            )}
            {live.findings.length ? (
              <>
                <h4 className="s1-out-subhead">Findings registered by the verifier</h4>
                <ul className="s1-out-list">
                  {live.findings.map((f) => (
                    <li key={f.id}>
                      <span className="s1-state s1-state--open">{f.status}</span> {f.dataPointLabel}: {f.sentence}
                      {f.registeredBy ? <span className="s1-muted"> · {f.registeredBy}</span> : null}
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
          </div>
          <div>
            <h3>Basis of evidence</h3>
            <ul className="s1-out-list">
              {figures ? (
                <>
                  <li>
                    <strong>{figures.documents}</strong> source documents
                  </li>
                  {live.valueTotals === null ? null : (
                    <li>
                      <strong>{live.valueTotals?.accepted ?? figures.valuesReviewed}</strong> of{" "}
                      {live.valueTotals ? live.valueTotals.accepted + live.valueTotals.toReview : figures.valuesReviewed + figures.valuesToReview}{" "}
                      values reviewed
                    </li>
                  )}
                  {SHOW_COVERAGE && figures.coverage ? (
                    <li>
                      <strong>{figures.coverage.present}</strong> of {figures.coverage.inScope} in-scope
                      data points with their inputs present
                    </li>
                  ) : null}
                  <li>
                    <strong>{figures.requestsResolved}</strong> of {figures.requestsRaised} requests to the client resolved
                  </li>
                </>
              ) : null}
              {live.basisLines.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </div>
        </section>

        <section className="s1-out-signoff">
          <div>
            {/* The system drafts this page; no one has signed it, whoever is viewing it. */}
            <div className="s1-out-signoff__name">Not signed</div>
            <div className="s1-muted">
              Draft working paper for the verifier. The assurance opinion is issued by the verifier, not by this tool.
            </div>
          </div>
          <div className="s1-out-signoff__date">
            <div className="s1-label">Date of report</div>
            <div>Not issued</div>
          </div>
        </section>
      </article>
    </section>
  );
}

/** The outcome where the value compares, then any state (None at the client, Partial, Not in scope). */
function LiveOutcome({ outcome, state }: { outcome: StatementOutcome | null; state: ResultState | null }) {
  return (
    <span className="s1-out-outcome">
      {outcome ? <span className={`s1-state s1-state--${OUTCOME[outcome].state}`}>{OUTCOME[outcome].label}</span> : null}
      {state ? <span className={`s1-state s1-state--${state.tone}`}>{state.label}</span> : null}
    </span>
  );
}

/** Design standard §7: what the system worked out is labelled as the system's. */
function CheckedBySystem() {
  return (
    <ProvenanceLabel source="system" />
  );
}

function LiveScopeRow({ row }: { row: LiveStatementRow }) {
  return (
    <tr className={row.total ? "s1-out-subtotal" : undefined}>
      <td>{row.label}</td>
      <td className="s1-muted">{row.basis}</td>
      <td className="s1-out-num">{row.reported === null ? <span className="s1-muted">{row.reportedNote}</span> : formatTonnes(row.reported)}</td>
      <td className="s1-out-num">{row.verified === null ? <span className="s1-muted">Not available</span> : formatTonnes(row.verified)}</td>
      <td>
        <LiveOutcome outcome={row.outcome} state={row.state} />
        <CountedAsZeroNote labels={row.countedAsZero} />
      </td>
    </tr>
  );
}

function MetaItem({ label, value }: { label: string; value: string }) {
  return (
    <div className="s1-out-meta__item">
      <dt className="s1-label">{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

function BigTile({ label, value, unit, sub, tone, countedAsZero }: { label: string; value: string; unit: string; sub?: string; tone?: "accent"; countedAsZero?: string[] }) {
  return (
    <div className={`s1-out-tile${tone === "accent" ? " s1-out-tile--accent" : ""}`}>
      <div className="s1-out-tile__label">{label}</div>
      <div className="s1-out-tile__value">
        {value} <span className="s1-out-tile__unit">{unit}</span>
      </div>
      {sub ? <div className="s1-out-tile__sub">{sub}</div> : null}
      {countedAsZero ? (
        <div className="s1-out-tile__sub">
          <CountedAsZeroNote labels={countedAsZero} />
        </div>
      ) : null}
    </div>
  );
}

const OUTCOME: Record<"agrees" | "differs" | "material", { label: string; state: string }> = {
  agrees: { label: "Agrees", state: "resolved" },
  differs: { label: "Differs", state: "open" },
  material: { label: "Above materiality", state: "blocking" },
};

const SVG = { fill: "none", stroke: "currentColor", strokeWidth: 1.7, strokeLinecap: "round" as const, strokeLinejoin: "round" as const };

function CsvIcon() {
  return (
    <svg viewBox="0 0 24 24" {...SVG} aria-hidden="true">
      <rect x="4" y="4" width="16" height="16" rx="2" />
      <path d="M4 10h16M10 4v16" />
    </svg>
  );
}
