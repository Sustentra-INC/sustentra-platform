"use client";

import { Fragment } from "react";

import type { Finding } from "../../types/verification";
import { NOT_IN_SCOPE_FOR_ENGAGEMENT } from "../../utils/lockedCategories";
import type { pageFigures } from "../../utils/pageFigures";
import type { DetailRow } from "../../utils/findingsPage";
import { DEFAULT_PREFS, type Figures } from "../../utils/verificationPage";
import { CountedAsZeroNote } from "../CountedAsZeroNote";
import { ExcludesLockedNote } from "../ExcludesLockedNote";
import { EMPTY, FigureCells } from "../VerificationPage";
import { FieldInput } from "./FieldInput";

/** The two tables of Summary of verification: the sheet's names over the Verification page's figures and marks. */

function Head({ first, children }: { first: string; children: React.ReactNode }) {
  const unit = <span className="s1-vw-unit"> (mtCO₂e)</span>;
  return (
    <thead>
      <tr>
        <th aria-label={first} />
        <th className="s1-vw-num">Reported{unit}</th>
        <th className="s1-vw-num">Recalculated{unit}</th>
        <th className="s1-vw-num">Misstatement{unit}</th>
        <th className="s1-vw-num">Misstatement %</th>
        {children}
      </tr>
    </thead>
  );
}

/** Misstatement is Recalculated − Reported, its % over Reported, red beyond materiality: Verification's own cells. */
function Cells({ figures, tolerancePct, reportedNote, trailing }: { figures: Figures; tolerancePct: number; reportedNote?: string; trailing: React.ReactNode }) {
  return <FigureCells figures={figures} total={figures} prefs={DEFAULT_PREFS} tolerancePct={tolerancePct} reportedNote={reportedNote} trailing={trailing} />;
}

const BASES = [
  ["scope2_location", "Total emissions, location-based", "corrected_location", "uncorrected_location", "location-based"],
  ["scope2_market", "Total emissions, market-based", "corrected_market", "uncorrected_market", "market-based"],
] as const;

export function SummaryTable({ figures, tolerancePct }: { figures: ReturnType<typeof pageFigures>; tolerancePct: number }) {
  const bases = BASES.map(([box]) => figures.inventory(box));
  const names = (pick: (live: NonNullable<(typeof bases)[number]["live"]>) => string[] | undefined) => [
    ...new Set([...(figures.s1Live ? (pick(figures.s1Live) ?? []) : []), ...bases.flatMap((b) => (b.live ? (pick(b.live) ?? []) : []))]),
  ];
  const excluded = names((live) => live.excludesLocked);
  const zero = names((live) => live.countedAsZero);
  return (
    <>
      <div className="s1-vw-scroll">
        <table className="s1-vw-table s1-vp-table s1-fc-table" aria-label="Summary table">
          <Head first="Total emissions">
            <th className="s1-vw-num">
              Corrected misstatement<span className="s1-vw-unit"> (mtCO₂e)</span>
            </th>
            <th className="s1-vw-num">
              Uncorrected misstatement<span className="s1-vw-unit"> (mtCO₂e)</span>
            </th>
          </Head>
          <tbody>
            {BASES.map(([box, label, corrected, uncorrected, basis]) => (
              <tr key={box}>
                <th scope="row" className="s1-vp-name">
                  {label}
                </th>
                <Cells
                  figures={figures.inventory(box).total}
                  tolerancePct={tolerancePct}
                  trailing={
                    <>
                      <td className="s1-vw-num s1-fc-entry">
                        <FieldInput field={corrected} label={`Corrected misstatement, ${basis}`} showLabel={false} />
                      </td>
                      <td className="s1-vw-num s1-fc-entry">
                        <FieldInput field={uncorrected} label={`Uncorrected misstatement, ${basis}`} showLabel={false} />
                      </td>
                    </>
                  }
                />
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {/* What the totals leave out or count as zero, said as Verification says it. */}
      {excluded.length || figures.s1Notes.length || zero.length ? (
        <div className="s1-vw-box__lines">
          <ExcludesLockedNote names={excluded} />
          {figures.s1Notes.map((text) => (
            <span key={text}>{text}</span>
          ))}
          {zero.length ? <CountedAsZeroNote labels={zero} /> : null}
        </div>
      ) : null}
    </>
  );
}

function FindingList({ findings }: { findings: Finding[] }) {
  if (!findings.length) return null;
  return (
    <ul className="s1-fc-findings">
      {findings.map((f) => (
        <li key={f.id}>
          <span className="s1-state s1-state--open">{f.status}</span> {f.sentence}
        </li>
      ))}
    </ul>
  );
}

const empty = <span className="s1-muted">{EMPTY}</span>;

export function DetailTable({ rows, others, tolerancePct }: { rows: DetailRow[]; others: Finding[]; tolerancePct: number }) {
  const level = { total: 1, group: 2, line: 3 } as const;
  return (
    <>
      <div className="s1-vw-scroll">
        <table className="s1-vw-table s1-vp-table s1-fc-table" aria-label="Detail table">
          <Head first="Category">
            <th>Findings</th>
          </Head>
          <tbody>
            {rows.map((row) => {
              const findings = (
                <td className="s1-fc-findingcell">
                  <FindingList findings={row.findings} />
                </td>
              );
              return (
                <tr key={row.key} className={row.level === "total" ? "s1-vw-total" : row.level === "group" ? "s1-fc-group" : undefined}>
                  <th scope="row" className={`s1-vp-name s1-vp-name--${level[row.level]}`}>
                    {row.name}
                  </th>
                  {row.unknown ? (
                    <Fragment>
                      <td className="s1-vw-num">{empty}</td>
                      <td className="s1-vw-num">{empty}</td>
                      <td className="s1-vw-num">{empty}</td>
                      <td className="s1-vw-num">{empty}</td>
                      {findings}
                    </Fragment>
                  ) : row.locked ? (
                    <>
                      <td colSpan={4} className="s1-muted">
                        {NOT_IN_SCOPE_FOR_ENGAGEMENT}
                      </td>
                      {findings}
                    </>
                  ) : (
                    <Cells figures={row.figures} tolerancePct={tolerancePct} reportedNote={row.reportedNote} trailing={findings} />
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {others.length ? (
        <>
          <h4 className="s1-out-subhead">Findings registered by the verifier</h4>
          <ul className="s1-fc-findings">
            {others.map((f) => (
              <li key={f.id}>
                <span className="s1-state s1-state--open">{f.status}</span> {f.dataPointLabel}: {f.sentence}
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </>
  );
}
