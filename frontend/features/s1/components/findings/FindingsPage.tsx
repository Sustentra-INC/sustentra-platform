"use client";

import { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";

import { liveResultsFromRecalculation, rowOfLine } from "../../adapters/recalculationResultsAdapter";
import { getEvidenceTree, type EvidenceTree } from "../../api/evidenceTree";
import { getFindingsFields, getReviewBasis, getReviewTrail, type FieldId, type TrailPage } from "../../api/findingsPage";
import { getRecalculation, type Recalculation } from "../../api/recalculation";
import { userFacingApiError } from "../../api/s1Backend";
import { noAnswer, signoffCode, type ShownPage, type SignoffState } from "../../api/signoffs";
import { shownDataScope } from "../../constants/dataScope";
import { UnsavedDialog, type LeaveGuard } from "../../document-panel/leave";
import type { EngagementConfig } from "../../types";
import type { Finding } from "../../types/verification";
import { detailRows } from "../../utils/findingsPage";
import { formatReportingPeriod } from "../../utils/formatPeriod";
import { pageFigures } from "../../utils/pageFigures";
import { acceptedBy } from "../../utils/verificationPage";
import { buildResultBoxes } from "../../utils/verificationTable";
import { ASSURANCE_STANDARD_OPTIONS, DEFAULT_MATERIALITY, METHODOLOGY_OPTIONS } from "../SetupScreen";
import { followSignoffRefusal, SignOffContext } from "../SignOff";
import { ApiError } from "../../../../lib/api";
import { Boundary, Box } from "./Box";
import { changedSinceShown, dropDrafts, loaded, save, shownVersions, unsavedFindings, waitingFields } from "./drafts";
import { FieldInput, FieldsContext, type FieldsContextValue } from "./FieldInput";
import { ReviewTrail } from "./ReviewTrail";
import { DetailTable, SummaryTable } from "./VerificationSummary";

/**
 * Findings and conclusions as the design sheet has it (PRO-198, behind SHOW_NEW_FINDINGS): the engagement, what was
 * found on Verification, what the verifier writes, and who accepted and reviewed each page.
 */

type Read<T> = {
  key: string;
  data?: T;
  error?: string;
  /** The last read failed: `data` is from the one before. */
  old?: boolean;
};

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
        setState((now) => (now.key === key && now.data !== undefined ? { ...now, old: true } : { key, error: userFacingApiError(error) }));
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
  /** Reads it again with what is there still on the screen. */
  const reread = useCallback(() => setAttempt((n) => n + 1), []);
  return { ...current, retry, reread };
}

/** The server's reason where it is words; its code alone (figure_unavailable) is not for the screen. */
function reasonOf(error: unknown): string {
  const text = userFacingApiError(error);
  return /^[a-z]+(_[a-z]+)+$/.test(text) ? "" : text;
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

/** The two tables, worked out from one read of the figures. What is on the screen is kept for a sign-off to name. */
function Results({
  data,
  states,
  findings,
  onShown,
}: {
  data: { result: Recalculation; tree: EvidenceTree | null; basis: string };
  states: ReadonlyMap<string, SignoffState> | undefined;
  findings: Finding[];
  onShown: (shown: { basis: string; accepted: string[] } | null) => void;
}) {
  const drawn = useMemo(() => {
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
  useEffect(() => {
    onShown({ basis: data.basis, accepted: drawn.calcLines.filter((l) => acceptedBy(states, l.key)).map((l) => l.key) });
    return () => onShown(null);
  });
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
}

/** Shows the person the first of these fields: its box opened, the field focused and scrolled into view. */
function goToField(page: HTMLElement | null, ids: FieldId[]) {
  const input = [...(page?.querySelectorAll<HTMLElement>(".s1-fc-field textarea, .s1-fc-field input") ?? [])].find((el) => ids.some((id) => el.id === `s1-fc-${id}`));
  if (!input) return;
  const body = input.closest<HTMLElement>(".s1-mr-card__body");
  if (body?.hidden) flushSync(() => body.parentElement?.querySelector<HTMLButtonElement>(".s1-mb-boxtoggle")?.click());
  input.focus();
  input.scrollIntoView?.({ block: "center" });
}

export function FindingsPage({
  engagement,
  findings,
  userId,
  canWrite,
  onError,
  onGuard,
  onChangedElsewhere,
  findingsUnread = false,
  findingsProblem = null,
  onReadFindings,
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
  /** A sign-off was refused because something changed: Engagement setup and the findings are read again. */
  onChangedElsewhere?: () => void;
  /** `findings` is not what is registered: still being read, or the read failed. */
  findingsUnread?: boolean;
  /** Why they could not be read, and another try. */
  findingsProblem?: unknown;
  onReadFindings?: () => void;
}) {
  const engagementId = engagement.engagementId;
  const scope = `${userId ?? ""}|${engagementId}`;
  const signOffs = useContext(SignOffContext);
  const [saves, setSaves] = useState(0);
  const page = useRef<HTMLElement>(null);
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

  const figuresRead = useRead<{ result: Recalculation; tree: EvidenceTree | null; basis: string; problem: string | null }>(
    engagementId,
    async () => {
      // Why the basis or the tree could not be read: the figures still show, and the page says so beside them.
      let problem: string | null = null;
      const missing = (error: unknown) => {
        if (!onError(error)) problem ??= reasonOf(error);
      };
      // Read before the figures, so a change between the two is refused at signing. Without it nothing can be signed.
      const basis = await getReviewBasis(engagementId).then(
        (r) => r.basis,
        (error: unknown) => {
          missing(error);
          return "";
        }
      );
      // The tree is read on its own, as on Verification: without it the page still shows, with what it has.
      const tree = getEvidenceTree(engagementId).catch((error: unknown) => {
        missing(error);
        return null;
      });
      const [result, rows] = await Promise.all([getRecalculation(engagementId), tree]);
      if (result.engagement_id !== engagementId) throw new Error("");
      // Without the tree the totals show dashes: an empty basis is refused, and the page is read again.
      return { result, tree: rows, basis: rows ? basis : "", problem };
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

  /** Sends what is waiting; true when no field is left unsaved or changed by someone else. */
  const flush = async () => {
    await Promise.all(waitingFields(scope).map((field) => save(scope, engagementId, field, onRefused, onSaved)));
    return !waitingFields(scope).length;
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
  const onScreen = useRef<{ basis: string; accepted: string[] } | null>(null);
  const onShown = useCallback((shown: { basis: string; accepted: string[] } | null) => {
    onScreen.current = shown;
  }, []);

  const verification = () => {
    if (figuresRead.error !== undefined) return <Failed lead="Could not load the results." error={figuresRead.error} retry={figuresRead.retry} />;
    if (!data) return <p className="s1-muted">Assembling the results…</p>;
    return (
      <>
        {data.problem !== null ? <Failed lead="Could not load." error={data.problem} retry={figuresRead.reread} /> : null}
        <Boundary of={data} onRetry={figuresRead.reread}>
          <Results data={data} states={states} findings={findings} onShown={onShown} />
        </Boundary>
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

  // Nothing is signed beside a part that could not be read: the typed fields, who accepted which line, the review
  // trail, the findings. (The figures' own reads are in their basis.)
  const allRead = fieldsRead.data !== undefined && states !== undefined && !trailRead.old && !findingsUnread;

  /** What the page shows, as a sign-off names it. With no figures drawn or a part unread, the empty basis is refused. */
  const shownNow = (): ShownPage => {
    const [name, engagementName, , regulation, methodology, standard, dataScope, level] = overview.map(([, value]) => value ?? "");
    return {
      basis: (allRead && onScreen.current?.basis) || "",
      accepted: onScreen.current?.accepted ?? [],
      fields: shownVersions(scope),
      overview: {
        company_name: name!,
        engagement_name: engagementName!,
        period_start: start ?? "",
        period_end: end ?? "",
        regulation: regulation!,
        methodology: methodology!,
        assurance_standard: standard!,
        data_scope: dataScope!,
        assurance_level: level!,
        materiality,
      },
      findings: findings.map((f) => ({ data_point_id: f.dataPointId ?? "", label: f.dataPointLabel ?? "", sentence: f.sentence ?? "", status: f.status ?? "" })),
    };
  };

  /** The page changed under the person: it is read again, and what someone else typed is shown beside theirs. */
  const readAgain = async (error: unknown) => {
    // No answer: what was saved shows once the sign-offs are read again.
    if (noAnswer(error)) signOffs?.refresh();
    if (signoffCode(error) !== "page_changed") return;
    figuresRead.reread();
    setSaves((n) => n + 1);
    signOffs?.refresh();
    onChangedElsewhere?.();
    // The typed fields were never on the screen: they are shown as they are, not as somebody's change.
    if (fieldsRead.data === undefined) return fieldsRead.reread();
    const ids = ((error as ApiError).body as { fields?: FieldId[] }).fields ?? [];
    if (!ids.length) return;
    try {
      changedSinceShown(scope, ids, (await getFindingsFields(engagementId)).items);
    } catch (failed) {
      onError(failed);
      return;
    }
    goToField(page.current, ids);
  };
  const signing = {
    before: async () => {
      if (await flush()) return shownNow();
      goToField(page.current, waitingFields(scope));
      return null;
    },
    onRefusal: (error: unknown) => void readAgain(error),
  };

  return (
    <FieldsContext.Provider value={fields}>
      <section ref={page} className="s1-content s1-mb s1-fc">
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
              {findingsProblem && onReadFindings ? <Failed lead="Could not load." error={reasonOf(findingsProblem)} retry={onReadFindings} /> : null}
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
              <ReviewTrail pages={trailRead.data} canWrite={canWrite} signing={signing} onChanged={() => setSaves((n) => n + 1)} />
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
