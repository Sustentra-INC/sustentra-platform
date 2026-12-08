"use client";

import { isLockedLine, type CalculationLine } from "../api/recalculation";
import { NOT_IN_SCOPE_FOR_ENGAGEMENT } from "../utils/lockedCategories";
import { IconLock } from "./icons";
import { useContext, useEffect, useMemo, useRef, useState } from "react";
import { SignOffContext } from "./SignOff";

import { lineRecomputed, lineReported } from "../utils/verificationTable";
import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import {
  documentsBasis,
  getRecalculation,
  gwpLabel,
  getRecalculationReference,
  resolveQualityFinding,
  pluralCount,
  UNCOUNTED_REASON,
  uncountedHint,
  uncountedGroups,
  uncountedMessage,
  type Recalculation,
  type RecalculationReference,
} from "../api/recalculation";
import { userFacingApiError } from "../api/s1Backend";
import type { EngagementConfig, RecalculationSettings } from "../types";
import type { Finding } from "../types/verification";
import type { TeamMember } from "../types/engagement";
import type { VerificationStore } from "../verification/verificationStore";
import { CalculationPanels, panelIds } from "./CalculationPanels";
import { QualityChecksPanel } from "./QualityChecksPanel";
import { RecalculationInputs } from "./RecalculationInputs";
import { VerificationResults } from "./VerificationResults";

/** The Results rows whose drawer shows the per-line calculation panel (row id to panel id). */
const DRAWER_PANELS: Record<string, string> = {
  "s1-stationary": "stationary",
  "s1-mobile": "mobile",
  "s2l-electricity": "purchased_energy:electricity",
};

/**
 * Verification results in backend mode: the demo's boxes and calculation panel, filled from
 * the engagement's recalculation (reviewed evidence only) by the live results adapter. Its
 * inputs and data quality checks fold above the boxes.
 */

/** Who can be recorded as examiner: the engagement team, or the signed-in person while Setup has none. */
export function examinerOptions(engagement: EngagementConfig): TeamMember[] {
  if (engagement.engagementTeam?.length) return engagement.engagementTeam;
  const login = engagement.signedInLogin;
  return login ? [{ name: engagement.signedInName ?? login, login }] : [];
}

/** What the numbers rest on, for the page's ⓘ. */
export function resultsBasis(result: Recalculation): string {
  const open = result.needs_input.length + result.awaiting_review.length;
  return (
    `Recalculated from ${documentsBasis(result)} on the EPA GHG Emission Factors Hub 2025. GWP set: ${gwpLabel(result)}. ` +
    `A difference is material above ±${result.tolerance_pct}% of the reported total.` +
    (open ? ` ${open} ${open === 1 ? "item still needs" : "items still need"} an input or a review.` : "")
  );
}
export function BackendVerificationResults({
  engagement,
  store,
  onSaveInputs,
  onSaveFinding,
  onError,
  onOpenDocument,
  focusLineKey,
  onOpenEvidence,
  onOpenEvidenceTree,
  canDecide = true,
  saveProblem = null,
}: {
  /** The last save that failed (an examination or a finding), shown at the top of the page. */
  saveProblem?: { title: string; message: string } | null;
  /** False for a role that cannot write (provider_admin): decision states show, no action does. */
  canDecide?: boolean;
  engagement: EngagementConfig;
  store: VerificationStore;
  /** Saves settings.recalculation on the engagement; rejects with the API error. */
  onSaveInputs: (next: RecalculationSettings) => Promise<void>;
  /** Saves a just-registered finding; resolves once the server has it, rejects (error already shown) when not. */
  onSaveFinding?: (finding: Finding) => Promise<void>;
  /** True when the error was handled (e.g. the session ended). */
  onError: (error: unknown) => boolean;
  /** Opens a reviewed record's document (Extraction review) from the Source pane. */
  onOpenDocument?: (documentId: string, valueId?: string) => void;
  /** Opens the calculation panel holding this line key, with the line expanded (Evidence links here). */
  focusLineKey?: string;
  /** Shows "Open in Evidence" on each line; called with the line key. */
  onOpenEvidence?: (lineKey: string) => void;
  /** Opens the Evidence tree (the notice about values not on a calculation line links here). */
  onOpenEvidenceTree?: () => void;
}) {
  // The sign-offs on this page: read again after a decision that can make one stale.
  const signOffs = useContext(SignOffContext);
  const engagementId = engagement.engagementId;
  const [result, setResult] = useState<Recalculation | null>(null);
  const [reference, setReference] = useState<RecalculationReference | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  // Bumped to fetch again (after a save, or "Try again"); also resets the inputs panel.
  const [attempt, setAttempt] = useState(0);
  // Bumped after a reviewer decision: fetches again without remounting the inputs panel, so unsaved edits there survive.
  const [decided, setDecided] = useState(0);
  // The parent passes a fresh callback every render; keep the latest without refetching.
  const onErrorRef = useRef(onError);
  useEffect(() => {
    onErrorRef.current = onError;
  });
  const live = useMemo(() => (result ? liveResultsFromRecalculation(result) : null), [result]);

  useEffect(() => {
    if (!engagementId) return;
    let live = true;
    Promise.all([getRecalculation(engagementId), getRecalculationReference()])
      .then(([next, ref]) => {
        if (!live) return;
        setResult(next);
        setReference(ref);
        setLoadError(null);
      })
      .catch((error: unknown) => {
        if (!live || onErrorRef.current(error)) return;
        setLoadError(userFacingApiError(error));
      });
    return () => {
      live = false;
    };
  }, [engagementId, attempt, decided]);

  /** Saves and refetches. Resolves to the error message, or null when saved (or the session ended). */
  async function save(next: RecalculationSettings, { quiet = false }: { quiet?: boolean } = {}): Promise<string | null> {
    setSaving(true);
    setSaveError(null);
    try {
      await onSaveInputs(next);
      setAttempt((n) => n + 1);
      return null;
    } catch (error) {
      if (onErrorRef.current(error)) return null;
      const message = `Not saved. ${userFacingApiError(error)}`;
      if (!quiet) setSaveError(message);
      return message;
    } finally {
      setSaving(false);
    }
  }

  if (!engagementId) {
    return (
      <section className="s1-content s1-vr">
        <div className="s1-ws-empty">
          <p>Pick or create an engagement in Engagement setup to see its verification results.</p>
        </div>
      </section>
    );
  }
  if (loadError) {
    return (
      <section className="s1-content s1-vr">
        <div className="s1-ws-empty">
          <p>Could not load the recalculation. {loadError}</p>
          <button
            className="s1-button"
            type="button"
            onClick={() => {
              setLoadError(null);
              setAttempt((n) => n + 1);
            }}
          >
            Try again
          </button>
        </div>
      </section>
    );
  }
  // A result for the previously picked engagement is never shown for this one.
  if (!result || !reference || !live || result.engagement_id !== engagementId) {
    return (
      <section className="s1-content s1-vr">
        <p className="s1-muted s1-vr-status">Recalculating from reviewed evidence…</p>
      </section>
    );
  }

  // A line whose category is not in scope for this engagement is a stub (no results): listed, never opened.
  const openLines = (result.calculation_lines ?? []).filter((l) => !isLockedLine(l));
  const lockedLines = (result.calculation_lines ?? []).filter(isLockedLine);
  const calculationProps = {
    engagementId: result.engagement_id,
    lines: openLines,
    unplaced: result.calculation_unplaced,
    inputs: result.calculation_line_inputs,
    comparisons: result.comparisons,
    gwpSet: gwpLabel(result),
    settings: engagement.recalculation ?? {},
    onSave: (next: RecalculationSettings) => save(next, { quiet: true }),
    store,
    team: examinerOptions(engagement),
    signedInLogin: engagement.signedInLogin,
    onOpenDocument,
    onOpenEvidence,
    // A decision on a line's working: fetch the recalculation again (the result stays on screen while it loads).
    // A line decision can also make the Verification sign-offs stale: they are read again.
    onDecided: () => {
      setDecided((n) => n + 1);
      signOffs?.refresh();
    },
    canDecide,
  };

  return (
    <>
      <VerificationSaveProblem problem={saveProblem} />
      <p className="s1-muted" data-testid="results-gwp-set">
        GWP set: {gwpLabel(result)}
      </p>
      {(result.gwp_info ?? []).map((line) => (
        <p key={line} className="s1-muted">
          {line}
        </p>
      ))}
      {result.gwp_blocked ? (
        <p className="s1-vw-red" role="alert">
          {result.gwp_blocked}
        </p>
      ) : null}
    <VerificationResults
      store={store}
      lines={live.lines}
      boxTotals={live.boxTotals}
      gasRows={live.gasRows}
      team={examinerOptions(engagement)}
      signedInLogin={engagement.signedInLogin}
      basis={resultsBasis(result)}
      onOpenDocument={onOpenDocument}
      registerFindings
      onSaveFinding={onSaveFinding}
      liveMateriality={result.tolerance_pct / 100}
      lineDetail={(line) => {
        const only = DRAWER_PANELS[line.id];
        // No line (and no unplaced record) in this panel: the drawer keeps its facility table.
        if (!only || !panelIds(openLines, result.calculation_unplaced).includes(only)) return null;
        const reported = lineReported(line);
        const recomputed = lineRecomputed(line);
        return (
          <CalculationPanels
            only={only}
            totals={{ reported, recomputed, difference: reported === null || recomputed === null ? null : recomputed - reported }}
            {...calculationProps}
          />
        );
      }}
      panels={
        openLines.length || lockedLines.length ? (
          <>
            {openLines.length ? <CalculationPanels {...calculationProps} focusLineKey={focusLineKey} /> : null}
            <LockedLines lines={lockedLines} />
          </>
        ) : null
      }
      inputs={
        <>
          {uncountedMessage(result.uncounted_values) ? (
            <div className="s1-vr-status s1-vr-uncounted" role="status">
              <p>
                {uncountedMessage(result.uncounted_values)}
                {onOpenEvidenceTree ? (
                  <>
                    {" "}
                    <button className="s1-linklike" type="button" onClick={onOpenEvidenceTree}>
                      Open Supporting documents
                    </button>
                  </>
                ) : null}
              </p>
              <details>
                <summary>Why, and which documents</summary>
                <ul>
                  {uncountedGroups(result.uncounted_values).map((g) => (
                    <li key={g.reason}>
                      {pluralCount(g.records, "record", "records")}: {UNCOUNTED_REASON[g.reason]}. {uncountedHint(g.reason, g.records)}
                      <ul>
                        {g.documents.map((d) => (
                          <li key={d.document_id}>
                            {d.file_name} ({pluralCount(d.accepted_records, "record", "records")})
                          </li>
                        ))}
                      </ul>
                    </li>
                  ))}
                </ul>
              </details>
            </div>
          ) : null}
          {/* Folded, its count in the header: the boxes lead the page, as in the demo. */}
          {result.quality_checks ? (
            <QualityChecksPanel
              checks={result.quality_checks}
              initiallyOpen={false}
              // Resolving a pair changes what counts: the recalculation is read again.
              onResolve={
                canDecide
                  ? (findingId, resolution, reason) =>
                      resolveQualityFinding(engagementId, findingId, resolution, reason).then(() => setDecided((n) => n + 1))
                  : undefined
              }
            />
          ) : null}
          <RecalculationInputs
            key={`${engagementId}:${attempt}`}
            result={result}
            reference={reference}
            settings={engagement.recalculation ?? {}}
            saving={saving}
            error={saveError}
            onSave={(next) => void save(next)}
          />
        </>
      }
    />
    </>
  );
}

/** Calculation lines whose category is not in scope for this engagement: named, with no figures, nothing to open. */
function LockedLines({ lines }: { lines: CalculationLine[] }) {
  if (!lines.length) return null;
  return (
    <ul className="s1-vr-locked" aria-label="Calculation lines not in scope">
      {lines.map((line) => (
        <li key={line.key}>
          <IconLock size={16} aria-hidden />
          <span>{[line.level2, line.label].filter(Boolean).join(" · ") || line.key}</span>
          <span className="s1-muted">{NOT_IN_SCOPE_FOR_ENGAGEMENT}</span>
        </li>
      ))}
    </ul>
  );
}

/** The last examination or finding save that failed, said where the work was done (the banner Supporting documents shows). */
export function VerificationSaveProblem({ problem }: { problem: { title: string; message: string } | null }) {
  if (!problem) return null;
  return (
    <div className="s1-system-banner" role="alert">
      <strong>{problem.title}</strong>
      <span>{problem.message}</span>
    </div>
  );
}
