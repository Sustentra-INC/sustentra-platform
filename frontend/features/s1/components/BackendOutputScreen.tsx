"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { apiPath } from "../../../lib/api";
import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import { serverValueTotals, type ValueTotals } from "../api/dashboard";
import { getEvidenceTree } from "../api/evidenceTree";
import {
  describeLeftOut,
  coverageFromRecalculation,
  documentsBasis,
  getRecalculation,
  efSourceLabels,
  efSourceRows,
  gwpLabel,
  type Recalculation,
} from "../api/recalculation";
import { userFacingApiError } from "../api/s1Backend";
import type { EngagementConfig, EvidenceItem, ReviewValue } from "../types";
import type { Ask } from "../types/requests";
import type { Finding } from "../types/verification";
import { dashboardFigures } from "../utils/engagementActivity";
import { liveStatementFigures } from "../utils/outputStatement";
import { OutputScreen, type LiveOutput } from "./OutputScreen";

/**
 * Output, demo and live: the statement (OutputScreen) on the engagement's results, from the
 * same live results as Verification results, with the whole workpaper as
 * an Excel download. Every figure is the recalculation's; nothing is illustrative. It is a
 * draft working paper, not an assurance opinion, and says so.
 */
export function BackendOutputScreen({
  engagement,
  evidence,
  values,
  asks,
  findings,
  onError,
}: {
  engagement: EngagementConfig;
  evidence: EvidenceItem[];
  values: ReviewValue[];
  asks: Ask[];
  findings: Finding[];
  onError: (error: unknown) => boolean;
}) {
  const [result, setResult] = useState<Recalculation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const onErrorRef = useRef(onError);
  useEffect(() => {
    onErrorRef.current = onError;
  });
  useEffect(() => {
    if (!engagement.engagementId) return;
    let live = true;
    getRecalculation(engagement.engagementId)
      .then((next) => {
        if (live) setResult(next);
      })
      .catch((caught: unknown) => {
        if (live && !onErrorRef.current(caught)) setError(userFacingApiError(caught));
      });
    return () => {
      live = false;
    };
  }, [engagement.engagementId]);

  const valueTotals = useValueTotals(engagement.engagementId, values);

  const current = result && result.engagement_id === engagement.engagementId ? result : null;
  const output = useMemo(
    () => (current ? liveOutputFrom(current, values, findings) : null),
    [current, values, findings]
  );

  if (!engagement.engagementId) {
    return (
      <section className="s1-content s1-output">
        <div className="s1-ws-empty">
          <p>Pick or create an engagement in Engagement setup to see its output.</p>
        </div>
      </section>
    );
  }
  if (error) {
    return (
      <section className="s1-content s1-output">
        <div className="s1-ws-empty">
          <p>Could not load the results. {error}</p>
        </div>
      </section>
    );
  }
  if (!current || !output) {
    return (
      <section className="s1-content s1-output">
        <p className="s1-muted">Assembling the results…</p>
      </section>
    );
  }

  return (
    <OutputScreen
      engagement={engagement}
      figures={dashboardFigures({ evidence, values, asks, findings, coverage: coverageFromRecalculation(current) })}
      live={{ ...output.live, onError, valueTotals }}
    />
  );
}

/** The engagement's value counts from the Evidence tree. null while unread or unreadable; undefined when the tree
 *  carries none (the demo), and the page counts its own values. */
function useValueTotals(engagementId: string, values: ReviewValue[]): ValueTotals | null | undefined {
  const [answer, setAnswer] = useState<{ id: string; totals: ValueTotals | undefined } | null>(null);
  useEffect(() => {
    if (!engagementId) return;
    let live = true;
    getEvidenceTree(engagementId)
      .then((tree) => {
        if (live) setAnswer({ id: engagementId, totals: serverValueTotals(tree) ?? undefined });
      })
      .catch(() => {
        // The line is left out; the statement itself reports a failed load.
      });
    return () => {
      live = false;
    };
  }, [engagementId, values]);
  return answer?.id === engagementId ? answer.totals : null;
}

/** The live statement and the lines it is built from (the same as Verification results). */
export function liveOutputFrom(
  result: Recalculation,
  values: ReviewValue[],
  findings: Finding[]
): { lines: ReturnType<typeof liveResultsFromRecalculation>["lines"]; live: LiveOutput } {
  const results = liveResultsFromRecalculation(result);
  const corrected = values.filter((v) => v.reviewState === "corrected").length;
  const leftOut = result.excluded ?? [];
  const reviewed = documentsBasis(result);
  return {
    lines: results.lines,
    live: {
      statement: liveStatementFigures(results.lines, results.boxTotals, results.inventory, result.tolerance_pct),
      // The demo site has no server to build the workbook; it serves one the backend built
      // from the demo engagement's figures (public/demo).
      exportHref:
        process.env.NEXT_PUBLIC_S1_DATA_MODE === "fixture"
          ? "/demo/cascade-provisions-2025-workpaper.xlsx"
          : apiPath(`/engagements/${encodeURIComponent(result.engagement_id)}/export`),
      // The demo's fixed file is not a kept download: no list there.
      savedCopiesFor: process.env.NEXT_PUBLIC_S1_DATA_MODE === "fixture" ? undefined : result.engagement_id,
      boundaryApproach: result.consolidation_approach ?? null,
      gwpBasis: gwpLabel(result),
      efSources: efSourceLabels(result),
      efSourceRows: efSourceRows(result),
      blocked: result.gwp_blocked ?? null,
      findings,
      basisLines: [
        `${reviewed[0].toUpperCase()}${reviewed.slice(1)}`,
        ...(corrected ? [`${corrected} ${corrected === 1 ? "value" : "values"} corrected or entered by the reviewer`] : []),
        ...(leftOut.length
          ? [`${leftOut.length} ${leftOut.length === 1 ? "document or record" : "documents or records"} left out (${describeLeftOut(leftOut)})`]
          : []),
        ...(result.not_recalculated.length ? [`Not calculated yet: ${result.not_recalculated.join(", ")}`] : []),
      ],
    },
  };
}
