"use client";

import { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import { liveResultsFromRecalculation, rowOfLine } from "../../adapters/recalculationResultsAdapter";
import { getEvidenceTree, type EvidenceTree } from "../../api/evidenceTree";
import { getFindingsFields, getReviewTrail, type TrailPage } from "../../api/findingsPage";
import { getRecalculation, type Recalculation } from "../../api/recalculation";
import { userFacingApiError } from "../../api/s1Backend";
import { shownDataScope } from "../../constants/dataScope";
import { UnsavedDialog, type LeaveGuard } from "../../document-panel/leave";
import type { EngagementConfig } from "../../types";
import type { Finding } from "../../types/verification";
import { detailRows } from "../../utils/findingsPage";
import { formatReportingPeriod } from "../../utils/formatPeriod";
import { pageFigures } from "../../utils/pageFigures";
import { buildResultBoxes } from "../../utils/verificationTable";
import { ASSURANCE_STANDARD_OPTIONS, DEFAULT_MATERIALITY, METHODOLOGY_OPTIONS } from "../SetupScreen";
import { followSignoffRefusal, SignOffContext } from "../SignOff";
import { Box } from "./Box";
import { dropDrafts, loaded, save, unsavedFindings, waitingFields } from "./drafts";
import { FieldInput, FieldsContext, type FieldsContextValue } from "./FieldInput";
import { ReviewTrail } from "./ReviewTrail";
import { DetailTable, SummaryTable } from "./VerificationSummary";

/**
 * Findings and conclusions as the design sheet has it (PRO-198, behind SHOW_NEW_FINDINGS): the engagement, what was
 * found on Verification, what the verifier writes, and who accepted and reviewed each page.
 */

type Read<T> = { key: string; data?: T; error?: string };

/** One read of the page's own; its failure stays its own. */
function useRead<T>(key: string, read: () => Promise<T>, onError: (error: unknown) => boolean, again: unknown) {
  const [state, setState] = useState<Read<T>>({ key });
  const [attempt, setAttempt] = useState(0);
  const latest = useRef({ read, onError });
  useEffect(() => {
    latest.current = { read, onError };
  });
  useEffect(() => {
    let live = true;
    latest.current
      .read()
      .then((data) => {
        if (live) setState({ key, data });
      })
      .catch((error: unknown) => {
        if (!live || latest.current.onError(error)) return;
        // What was read before stays on the screen; only a first read that fails shows an error.
        setState((now) => (now.key === key && now.data !== undefined ? now : { key, error: userFacingApiError(error) }));
      });
    return () => {
      live = false;
    };
  }, [key, attempt, again]);
  const current: Read<T> = state.key === key ? state : { key };
  const retry = useCallback(() => {
    setState({ key });
    setAttempt((n) => n + 1);
  }, [key]);
  return { ...current, retry };
}

function Failed({ lead, error, retry }: { lead: string; error: string; retry: () => void }) {
  return (
    <p className="s1-vw-red" role="alert">
      {lead} {error}{" "}
      <button className="s1-button s1-button--compact" type="button" onClick={retry}>
        Try again
      </button>
    </p>
  );
}

export function FindingsPage({
  engagement,
  findings,
  userId,
  canWrite,
  onError,
  onGuard,
}: {
  engagement: EngagementConfig;
  /** The findings registered on Verification. */
  findings: Finding[];
  userId: string | null;
  /** False for a role that cannot write (provider_admin) and an archived engagement. */
  canWrite: boolean;
  onError: (error: unknown) => boolean;
  /** The page's say before it is left with something typed and not saved. */
  onGuard?: (guard: LeaveGuard | null) => void;
}) {
  const engagementId = engagement.engagementId;
  const scope = `${userId ?? ""}|${engagementId}`;
  const signOffs = useContext(SignOffContext);
  const [saves, setSaves] = useState(0);
  const onRefused = useCallback(
    (error: unknown) => {
      if (!onError(error) && signOffs) followSignoffRefusal(signOffs, error);
    },
    [onError, signOffs]
  );
  // A save can make the page's Accept and Review outdated: they are read again.
  const onSaved = () => {
    setSaves((n) => n + 1);
    signOffs?.refresh();
  };

  const figuresRead = useRead<{ result: Recalculation; tree: EvidenceTree | null }>(
    engagementId,
    async () => {
      // The tree is read on its own, as on Verification: without it the page still shows, with what it has.
      const tree = getEvidenceTree(engagementId).catch((error: unknown) => {
        onError(error);
        return null;
      });
      const [result, rows] = await Promise.all([getRecalculation(engagementId), tree]);
      if (result.engagement_id !== engagementId) throw new Error("");
      return { result, tree: rows };
    },
    onError,
    null
  );
  const fieldsRead = useRead(
    engagementId,
    async () => {
      const { items } = await getFindingsFields(engagementId);
      loaded(scope, items);
      return items;
    },
    onError,
    null
  );
  const trailRead = useRead<TrailPage[]>(engagementId, async () => (await getReviewTrail(engagementId)).items, onError, `${saves}|${signatureOf(signOffs?.states)}`);

  const fields: FieldsContextValue = {
    scope,
    engagementId,
    readOnly: !canWrite || Boolean(signOffs?.readOnly),
    unread: fieldsRead.data === undefined,
    onRefused,
    onSaved,
  };

  /** Sends what is waiting; true when nothing typed is left unsaved. */
  const flush = async () => {
    await Promise.all(waitingFields(scope).map((field) => save(scope, engagementId, field, onRefused, onSaved)));
    return !unsavedFindings(scope);
  };
  const flushRef = useRef(flush);
  useEffect(() => {
    flushRef.current = flush;
  });
  const [leaving, setLeaving] = useState<((leave: boolean) => void) | null>(null);
  useEffect(() => {
    onGuard?.({
      ask: async () => {
        if (!unsavedFindings(scope) || (await flushRef.current())) return true;
        return new Promise<boolean>((resolve) => setLeaving(() => resolve));
      },
      unsaved: () => unsavedFindings(scope),
    });
    return () => onGuard?.(null);
  }, [onGuard, scope]);

  const states = signOffs?.unread ? undefined : signOffs?.states;
  const data = figuresRead.data;
  const drawn = useMemo(() => {
    if (!data) return null;
    const { result, tree } = data;
    const live = liveResultsFromRecalculation(result);
    const calcLines = result.calculation_lines ?? [];
    return {
      live,
      calcLines,
      tree,
      boxes: buildResultBoxes(live.lines, undefined, live.boxTotals),
      opens: new Set([...calcLines, ...(result.calculation_unplaced ?? [])].map(rowOfLine)),
      tolerancePct: result.tolerance_pct,
      blocked: result.gwp_blocked ?? null,
    };
  }, [data]);

  const verification = () => {
    if (figuresRead.error !== undefined) return <Failed lead="Could not load the results." error={figuresRead.error} retry={figuresRead.retry} />;
    if (!drawn) return <p className="s1-muted">Assembling the results…</p>;
    const figures = pageFigures({
      lines: drawn.live.lines,
      boxes: drawn.boxes,
      tree: drawn.tree,
      calcLines: drawn.calcLines,
      states,
      opens: drawn.opens,
      rowsIncomplete: drawn.tree === null,
    });
    const { rows, others } = detailRows(figures, drawn.live.lines, drawn.calcLines, findings);
    return (
      <>
        {drawn.blocked ? (
          <p className="s1-vw-red" role="alert">
            {drawn.blocked}
          </p>
        ) : null}
        <SummaryTable figures={figures} tolerancePct={drawn.tolerancePct} />
        <DetailTable rows={rows} others={others} tolerancePct={drawn.tolerancePct} />
      </>
    );
  };

  const { start, end } = engagement.reportingPeriod;
  const overview: [string, string | undefined][] = [
    ["Company name", engagement.clientName],
    ["Engagement name", engagement.engagementName],
    ["Reporting period", start || end ? formatReportingPeriod(start, end) : undefined],
    ["Regulation", engagement.regulation],
    ["Methodology", engagement.methodology ?? METHODOLOGY_OPTIONS[0]],
    ["Assurance standard", engagement.assuranceStandard ?? ASSURANCE_STANDARD_OPTIONS[0]],
    ["Data scope", shownDataScope(engagement)],
    ["Assurance level", engagement.assuranceLevel],
  ];
  const materiality = (engagement.materialityThreshold ?? DEFAULT_MATERIALITY).replace("%", "");

  return (
    <FieldsContext.Provider value={fields}>
      <section className="s1-content s1-mb s1-fc">
        <header className="s1-ws-header">
          <div className="s1-ws-header__id">
            <h1>Findings and conclusions</h1>
          </div>
        </header>
        {fieldsRead.error !== undefined ? <Failed lead="Could not load." error={fieldsRead.error} retry={fieldsRead.retry} /> : null}

        <h2 className="s1-mb-section">Engagement summary</h2>
        <Box title="Engagement overview">
          {() => (
            <dl className="s1-out-meta">
              {overview.map(([label, value]) => (
                <div key={label} className="s1-out-meta__item">
                  <dt className="s1-label">{label}</dt>
                  <dd>{value || "—"}</dd>
                </div>
              ))}
            </dl>
          )}
        </Box>
        <Box title="Materiality">
          {() => (
            <>
              <dl className="s1-out-meta">
                <div className="s1-out-meta__item">
                  <dt className="s1-label">Materiality threshold</dt>
                  <dd>±{materiality}%</dd>
                </div>
              </dl>
              <FieldInput field="materiality_notes" label="Notes" />
            </>
          )}
        </Box>
        <Box title="Observations on methodology">
          {() => (
            <>
              <FieldInput field="methodology_summary" label="Summary" />
              <FieldInput field="methodology_inventory_boundary" label="Inventory Boundary" />
              <FieldInput field="methodology_method" label="Method" />
              <FieldInput field="methodology_base_year" label="Base year and recalculation" />
            </>
          )}
        </Box>
        <Box title="Summary of verification">
          {() => (
            <>
              {verification()}
              <FieldInput field="verification_observations" label="Observations" />
            </>
          )}
        </Box>
        <Box title="Significant judgment">{() => <FieldInput field="significant_judgment" label="Significant judgment" showLabel={false} />}</Box>
        <Box title="Limitation of the procedures">{() => <FieldInput field="limitations" label="Limitation of the procedures" showLabel={false} />}</Box>
        <Box title="Subsequent events">{() => <FieldInput field="subsequent_events" label="Subsequent events" showLabel={false} />}</Box>
        <Box title="Conclusions">{() => <FieldInput field="conclusions" label="Conclusions" showLabel={false} />}</Box>
        <Box title="Review trail">
          {() =>
            trailRead.error !== undefined ? (
              <Failed lead="Could not load." error={trailRead.error} retry={trailRead.retry} />
            ) : trailRead.data ? (
              <ReviewTrail pages={trailRead.data} canWrite={canWrite} before={flush} onChanged={() => setSaves((n) => n + 1)} />
            ) : null
          }
        </Box>
      </section>
      {leaving ? (
        <UnsavedDialog
          why="Save what you typed, or close without it."
          onAnswer={(leave) => {
            if (leave) dropDrafts(scope);
            leaving(leave);
            setLeaving(null);
          }}
        />
      ) : null}
    </FieldsContext.Provider>
  );
}

/** What of the sign-offs a change of makes the review trail worth reading again. */
function signatureOf(states: ReadonlyMap<string, { at: string | null; signed: boolean; stale: boolean }> | undefined): string {
  return [...(states ?? [])].map(([key, s]) => `${key}:${s.signed}:${s.stale}:${s.at}`).join(",");
}
