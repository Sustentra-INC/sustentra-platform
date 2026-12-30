"use client";

import type { ReactNode } from "react";

import type { EngagementConfig } from "../types";
import type { ResultBoxKey } from "../types/verificationResults";
import {
  METHODOLOGY_SECTIONS,
  shareLabel,
  type MethodologySection,
  type RequestCounts,
  type SectionStatus,
  type SummaryCounts,
  type SupportingCounts,
  type VerificationLines,
} from "../utils/dashboardCounts";
import { formatReportingPeriod } from "../utils/formatPeriod";
import { formatTonnes } from "../utils/verificationTable";

/**
 * Dashboard: the key figures of each step of the work (Claire's sheet, "Dashboard", written by Sky). Each section
 * opens the page its figures come from.
 */

/** A section whose reads have not answered yet, or failed: it says so in its own place, and the rest draw. */
export type CardState = { state: "loading" } | { state: "failed"; onRetry: () => void };

export interface VerificationBoxFigures extends VerificationLines {
  key: ResultBoxKey;
  title: string;
  /** Null: the client's total is not entered. */
  reported: number | null;
  /** Null: nothing is recalculated. */
  recomputed: number | null;
}

export interface DashboardSections {
  requests: RequestCounts | CardState;
  summary: SummaryCounts | CardState;
  supporting: SupportingCounts | CardState;
  methodology: Record<MethodologySection, SectionStatus> | CardState;
  verification: VerificationBoxFigures[] | CardState;
  /** Documents that can't be read. */
  blocked: number | CardState;
}

export type DashboardTarget =
  | { to: "setup" | "requests" | "summary" | "supporting" | "methodology" | "blocked" }
  | { to: "verification"; box: ResultBoxKey };

const isCardState = (value: unknown): value is CardState => typeof value === "object" && value !== null && "state" in value;

const documents = (n: number) => `${n} ${n === 1 ? "document" : "documents"}`;

/** The sheet calls the second section "Method". */
const SECTION_LABEL: Record<MethodologySection, string> = {
  "Inventory Boundary": "Inventory Boundary",
  Methods: "Method",
  "Base year and recalculation": "Base year and recalculation",
};

export function DashboardScreen({
  engagement,
  sections,
  onOpen,
}: {
  engagement: EngagementConfig;
  sections: DashboardSections;
  onOpen?: (target: DashboardTarget) => void;
}) {
  const open = (target: DashboardTarget) => () => onOpen?.(target);
  const { start, end } = engagement.reportingPeriod;
  const information: [string, string | undefined][] = [
    ["Engagement name", engagement.engagementName],
    ["Reporting period", start || end ? formatReportingPeriod(start, end) : undefined],
    ["Regulation", engagement.regulation],
    ["Data scope", engagement.dataScope],
    ["Assurance level", engagement.assuranceLevel],
  ];

  return (
    <section className="s1-content s1-dash">
      <header className="s1-dash__head">
        <h1 className="s1-dash__title">{engagement.clientName || "New engagement"}</h1>
      </header>

      <button type="button" className="s1-dash__card s1-dash__info" aria-label="Engagement information" onClick={open({ to: "setup" })}>
        {information.map(([label, value]) => (
          <Figure key={label} label={label} value={value || "—"} />
        ))}
      </button>

      {/* With no engagement there is nothing to count. */}
      {engagement.engagementId ? (
        <>
          <Section title="Requests">
            <Card name="Requests" value={sections.requests} onClick={open({ to: "requests" })}>
              {(counts) => (
                <>
                  <span className="s1-dash__row s1-dash__row--cols">
                    <span />
                    <span>Awaiting client</span>
                    <span>Awaiting review</span>
                    <span>Closed</span>
                  </span>
                  {(
                    [
                      ["Total requests", counts.total],
                      ["Supporting documents", counts.documents],
                      ["Methodology review", counts.methodology],
                      ["Verification", counts.verification],
                    ] as const
                  ).map(([label, row]) => (
                    <span key={label} className="s1-dash__row">
                      <span>{label}</span>
                      <span>{row.awaiting_client}</span>
                      <span>{row.awaiting_review}</span>
                      <span>{row.closed}</span>
                    </span>
                  ))}
                </>
              )}
            </Card>
          </Section>

          <Section title="Supporting documents">
            <div className="s1-dash__pair">
              <Card name="Summary documents and workbook" titled value={sections.summary} onClick={open({ to: "summary" })}>
                {(counts) => (
                  <>
                    <Figure label="% Reviewed" value={shareLabel(counts.reviewed, counts.total)} large />
                    <span className="s1-dash__figures">
                      <Figure label="Total" value={documents(counts.total)} />
                      <Figure label="Accepted" value={documents(counts.accepted)} />
                      <Figure label="Reviewed" value={documents(counts.reviewed)} />
                    </span>
                    <span className="s1-dash__figures s1-dash__aside">
                      <Figure label="Unassigned" value={documents(counts.unassigned)} />
                      <Figure label="Excluded" value={documents(counts.excluded)} />
                    </span>
                  </>
                )}
              </Card>
              <Card name="Supporting evidence" titled value={sections.supporting} onClick={open({ to: "supporting" })}>
                {(counts) => (
                  <>
                    <span className="s1-dash__row s1-dash__row--cols">
                      <span />
                      <span>Total</span>
                      <span>Accepted</span>
                      <span>% Accepted</span>
                    </span>
                    {(
                      [
                        ["Scope 1", counts.scopes.s1],
                        ["Scope 2", counts.scopes.s2],
                        ["Biogenic CO₂", counts.scopes.biogenic],
                      ] as const
                    ).map(([label, scope]) => (
                      <span key={label} className="s1-dash__row">
                        <span>{label}</span>
                        <span>{documents(scope.total)}</span>
                        <span>{documents(scope.accepted)}</span>
                        <span>{shareLabel(scope.accepted, scope.total)}</span>
                      </span>
                    ))}
                    <span className="s1-dash__figures s1-dash__aside">
                      <Figure label="Unassigned" value={documents(counts.unassigned)} />
                      <Figure label="Excluded" value={documents(counts.excluded)} />
                    </span>
                  </>
                )}
              </Card>
            </div>
          </Section>

          <Section title="Methodology review">
            <Card name="Methodology review" value={sections.methodology} onClick={open({ to: "methodology" })}>
              {(status) => (
                <span className="s1-dash__figures">
                  {METHODOLOGY_SECTIONS.map((section) => (
                    <Figure key={section} label={SECTION_LABEL[section]} value={status[section]} />
                  ))}
                </span>
              )}
            </Card>
          </Section>

          <Section title="Verification">
            {isCardState(sections.verification) ? (
              <Status name="Verification" card={sections.verification} />
            ) : (
              <div className="s1-dash__boxes">
                {sections.verification.map((box) => (
                  <button key={box.key} type="button" className="s1-dash__card" aria-label={box.title} onClick={open({ to: "verification", box: box.key })}>
                    <span className="s1-dash__card-title">{box.title}</span>
                    <Line label="Reported" value={box.reported === null ? "Not entered" : formatTonnes(box.reported)} />
                    <Line label="Recomputed" value={box.recomputed === null ? "Not available" : formatTonnes(box.recomputed)} />
                    <Line label="Calculation lines" value={box.lines === null ? "—" : String(box.lines)} />
                    <Line label="% Accepted" value={box.lines === null ? "—" : shareLabel(box.accepted, box.lines)} />
                    <Line label="Review status" value={box.reviewed ? "Reviewed" : "Pending"} />
                  </button>
                ))}
              </div>
            )}
          </Section>

          <Section title="Blocking intake">
            <Card name="Blocking intake" value={sections.blocked} onClick={open({ to: "blocked" })}>
              {(n) => <span>{`${n} ${n === 1 ? "document" : "documents"} can't be read`}</span>}
            </Card>
          </Section>
        </>
      ) : null}
    </section>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="s1-dash__section" aria-label={title}>
      <h2 className="s1-dash__h">{title}</h2>
      {children}
    </section>
  );
}

/** One section, or half of one, as a button to its page; while its reads are out it says so instead. */
function Card<T>({ name, titled = false, value, onClick, children }: { name: string; titled?: boolean; value: T | CardState; onClick: () => void; children: (value: T) => ReactNode }) {
  if (isCardState(value)) return <Status name={name} titled={titled} card={value} />;
  return (
    <button type="button" className="s1-dash__card" aria-label={name} onClick={onClick}>
      {titled ? <span className="s1-dash__card-title">{name}</span> : null}
      {children(value)}
    </button>
  );
}

function Status({ name, titled = false, card }: { name: string; titled?: boolean; card: CardState }) {
  return (
    <div className="s1-dash__card" role="group" aria-label={name} aria-busy={card.state === "loading"}>
      {titled ? <span className="s1-dash__card-title">{name}</span> : null}
      {card.state === "loading" ? (
        <span className="s1-muted">Loading</span>
      ) : (
        <span className="s1-dash__problem" role="alert">
          <span className="s1-muted">Couldn&rsquo;t load this card.</span>
          <button type="button" className="s1-button s1-button--compact" onClick={card.onRetry}>
            Try again
          </button>
        </span>
      )}
    </div>
  );
}

/** A label over its value. */
function Figure({ label, value, large = false }: { label: string; value: string; large?: boolean }) {
  return (
    <span className="s1-dash__figure">
      <span className="s1-dash__label">{label}</span>
      <span className={large ? "s1-dash__value s1-dash__value--large" : "s1-dash__value"}>{value}</span>
    </span>
  );
}

/** A label and its value on one line. */
function Line({ label, value }: { label: string; value: string }) {
  return (
    <span className="s1-dash__line">
      <span className="s1-dash__label">{label}</span>
      <span className="s1-dash__value">{value}</span>
    </span>
  );
}
