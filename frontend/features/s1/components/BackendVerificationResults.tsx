"use client";

import { isLockedLine, type CalculationLine } from "../api/recalculation";
import { NOT_IN_SCOPE_FOR_ENGAGEMENT } from "../utils/lockedCategories";
import { IconLock } from "./icons";
import { Children, isValidElement, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { SignOffContext } from "./SignOff";

import { formatSignedTonnes, lineRecomputed, lineReported } from "../utils/verificationTable";
import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import {
  documentsBasis,
  efSourceLabels,
  getRecalculation,
  gwpLabel,
  gwpSetName,
  getRecalculationReference,
  resolveQualityFinding,
  pluralCount,
  UNCOUNTED_REASON,
  uncountedHint,
  uncountedGroups,
  uncountedMessage,
  type QualityCheck,
  type Recalculation,
  type RecalculationReference,
} from "../api/recalculation";
import { userFacingApiError } from "../api/s1Backend";
import type { EngagementConfig, RecalculationSettings } from "../types";
import type { Finding } from "../types/verification";
import type { VerificationStore } from "../verification/verificationStore";
import { andThen, useStillOpen, type MaybePromise } from "../requests/maybePromise";
import type { AskDraft } from "../requests/requestsStore";
import { AddToRequestsModal, type AddToRequestsTarget } from "./AddToRequestsModal";
import { CalculationPanels, panelIds } from "./CalculationPanels";
import { lineTarget, reportingYear } from "./SupportingSchedule";
import { useToast } from "./Toast";
import { openFlagChecks, QualityChecksPanel, QualityFlagLines } from "./QualityChecksPanel";
import { SHOW_RECALCULATION_INPUTS_BOX } from "../constants/features";
import { neededInputRows, openInputCounts, rowsBlockedByInput } from "./NeededInputs";
import { RecalculationInputs } from "./RecalculationInputs";
import { VerificationResults } from "./VerificationResults";
import type { RowExtra } from "./VerificationWorkspace";

/** The Results row and crumb a finding raised on a calculation line belongs to (the line's own category). */
function findingPlace(line: CalculationLine): { rowId: string; crumb: string } {
  switch (line.counts_toward) {
    case "stationary":
      return { rowId: "s1-stationary", crumb: "Scope 1 · Stationary combustion" };
    case "mobile":
      return { rowId: "s1-mobile", crumb: "Scope 1 · Mobile combustion" };
    case "fugitive":
      return { rowId: "s1-fugitive", crumb: "Scope 1 · Fugitive emissions" };
    case "steam":
      return { rowId: "s2l-steam", crumb: "Scope 2, location-based" };
    default:
      return { rowId: `s2l-${line.level2.trim().toLowerCase()}`, crumb: "Scope 2, location-based" };
  }
}

/** The Results row a data quality finding's category belongs to. */
function rowOfCategory(category: string): string | null {
  if (category.startsWith("stationary")) return "s1-stationary";
  if (category.startsWith("mobile")) return "s1-mobile";
  if (category.startsWith("fugitive")) return "s1-fugitive";
  if (category.startsWith("process")) return "s1-process";
  if (category.startsWith("agricultural")) return "s1-agricultural";
  const energy = /^purchased_(electricity|steam|heating|cooling)/.exec(category);
  return energy ? `s2l-${energy[1]}` : null;
}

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

/** What the numbers rest on, for the page's ⓘ. */
export function resultsBasis(result: Recalculation): string {
  const open = result.needs_input.length + result.awaiting_review.length;
  return (
    `Recalculated from ${documentsBasis(result)}${efSourceLabels(result).length ? ` on the ${efSourceLabels(result).join(", ")}` : ""}. GWP set: ${gwpLabel(result)}. ` +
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
  onSaveAsk,
  serverRecordsActor = false,
  revision = 0,
}: {
  /** Saves a request; with it, a stationary line's panel offers Add to request. */
  onSaveAsk?: (draft: AskDraft) => MaybePromise<unknown>;
  serverRecordsActor?: boolean;
  /** Goes up when a document open over this page saved something: the figures and the open line's working are read again. */
  revision?: number;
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
  const [asking, setAsking] = useState<AddToRequestsTarget | null>(null);
  const askingOpen = useStillOpen(asking);
  const { show: flash, toast } = useToast();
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
  }, [engagementId, attempt, decided, revision]);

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
  // The compact lines by their rows: the inputs with no other screen, and the open duplicate and overlap flags.
  // `save` reads a ref only when a field is saved, never while rendering.
  const needed = SHOW_RECALCULATION_INPUTS_BOX
    ? {}
    : // eslint-disable-next-line react-hooks/refs
      neededInputRows({ result, reference, settings: engagement.recalculation ?? {}, lines: live.lines, save: (next) => save(next, { quiet: true }), readOnly: !canDecide });
  const flagRows: Record<string, QualityCheck[]> = {};
  for (const check of result.quality_checks ?? []) {
    const row = rowOfCategory(check.category);
    if (row) (flagRows[row] ??= []).push(check);
  }
  // Each row's lines sit behind one chip: "N inputs needed" counts only what is still open (unanswered asks, missing
  // reported totals, open duplicate flags). With nothing open the chip reads "Inputs", so settled lines stay reachable.
  const openInputs = SHOW_RECALCULATION_INPUTS_BOX ? {} : openInputCounts(result, reference, engagement.recalculation ?? {}, live.lines);
  const blocked = rowsBlockedByInput(result);
  const rowExtras: Record<string, RowExtra> = {};
  if (!SHOW_RECALCULATION_INPUTS_BOX) {
    for (const row of new Set([...Object.keys(needed), ...Object.keys(flagRows)])) {
      const group = needed[row];
      const inputLines = isValidElement<{ children?: ReactNode }>(group) ? Children.count(group.props.children) : 0;
      const open = openFlagChecks(flagRows[row] ?? []);
      if (!inputLines && !(flagRows[row] ?? []).length) continue;
      const count = (openInputs[row] ?? 0) + open.length;
      rowExtras[row] = {
        count,
        blocking: blocked.has(row),
        node: (
          <>
            {group}
            <QualityFlagLines
              checks={flagRows[row] ?? []}
              onOpenDocument={onOpenDocument ? (documentId) => onOpenDocument(documentId) : undefined}
              onResolve={canDecide ? (findingId, resolution, reason) => resolveQualityFinding(engagementId, findingId, resolution, reason).then(() => setDecided((n) => n + 1)) : undefined}
            />
          </>
        ),
      };
    }
  }
  const calculationProps = {
    revision,
    engagementId: result.engagement_id,
    lines: openLines,
    unplaced: result.calculation_unplaced,
    inputs: result.calculation_line_inputs,
    comparisons: result.comparisons,
    gwpSet: gwpLabel(result),
    gwpSetName: gwpSetName(result),
    settings: engagement.recalculation ?? {},
    onSave: (next: RecalculationSettings) => save(next, { quiet: true }),
    store,
    onOpenDocument,
    onOpenEvidence,
    // A decision on a line's working: fetch the recalculation again (the result stays on screen while it loads).
    // A line decision can also make the Verification sign-offs stale: they are read again.
    onDecided: () => {
      setDecided((n) => n + 1);
      signOffs?.refresh();
    },
    canDecide,
    onAddToRequest:
      onSaveAsk && canDecide
        ? (line: CalculationLine) =>
            setAsking(lineTarget({ key: line.key, label: line.label, level2_label: line.level2, facility_id: line.facility_id }, reportingYear(engagement.reportingPeriod), engagement))
        : undefined,
  };

  return (
    <>
      {asking && onSaveAsk ? (
        <AddToRequestsModal
          target={asking}
          engagement={engagement}
          serverRecordsActor={serverRecordsActor}
          onCancel={() => setAsking(null)}
          onAdd={(draft) => {
            const mine = asking;
            return andThen(onSaveAsk(draft), () => {
              if (!askingOpen(mine)) return;
              setAsking(null);
              flash("Added to requests · not yet sent");
            });
          }}
        />
      ) : null}
      {toast}
      <VerificationSaveProblem problem={saveProblem} />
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
      basis={resultsBasis(result)}
      onOpenDocument={onOpenDocument}
      liveMateriality={result.tolerance_pct / 100}
      registerFindings
      onSaveFinding={onSaveFinding}
      lineDetail={(line, tools) => {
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
            onRegisterFinding={only === "stationary" && tools.registerFinding ? () => tools.registerFinding?.() : undefined}
          />
        );
      }}
      panels={(tools) =>
        openLines.length || lockedLines.length ? (
          <>
            {openLines.length ? (
              <CalculationPanels
                {...calculationProps}
                focusLineKey={focusLineKey}
                onRegisterFinding={(l) => {
                  const where = findingPlace(l);
                  tools.registerFinding({
                    dataPointId: `vr:${where.rowId}`,
                    label: `${where.crumb} · ${l.level2}`,
                    delta: l.difference_t === null ? null : `${formatSignedTonnes(l.difference_t)} tCO₂e`,
                  });
                }}
              />
            ) : null}
            <LockedLines lines={lockedLines} />
          </>
        ) : null
      }
      rowExtras={rowExtras}
      inputs={
        SHOW_RECALCULATION_INPUTS_BOX ? (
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
              onOpenDocument={onOpenDocument ? (documentId) => onOpenDocument(documentId) : undefined}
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
            onOpenDocument={onOpenDocument ? (documentId) => onOpenDocument(documentId) : undefined}
          />
        </>
        ) : undefined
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
