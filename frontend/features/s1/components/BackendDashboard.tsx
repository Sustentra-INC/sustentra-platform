"use client";

import { useMemo } from "react";

import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import { SHOW_METHODOLOGY_BIOGENIC } from "../constants/features";
import { useDashboardReads, type DashboardRead } from "../hooks/useDashboardReads";
import type { EngagementConfig, EvidenceItem } from "../types";
import { listedDocumentIds, methodologyStatus, requestCounts, summaryCounts, supportingCounts, verificationLines } from "../utils/dashboardCounts";
import { RESULT_BOXES } from "../utils/verificationTable";
import { DashboardScreen, type CardState, type DashboardSections, type DashboardTarget } from "./DashboardScreen";
import { isBlocked } from "./EvidenceWorkspace";
import { shownFacilities } from "./FacilitiesEditor";

/**
 * The dashboard from the server's reads (there is no dashboard route). Every read loads in parallel and on its own; a
 * section whose read is loading or failed says so in its own place, and never a 0. The demo backend answers the same
 * reads, so the demo draws the same way.
 */
export function BackendDashboard({
  engagement,
  evidence,
  refreshKey,
  onOpen,
  onError,
}: {
  engagement: EngagementConfig;
  /** The documents as Supporting documents has them: its "Blocked" count is Blocking intake's. */
  evidence: EvidenceItem[];
  /** Changes after the user's own actions (a review, a placement, a Setup save, an upload, a request sent): the reads
   *  run again. Nothing is read on a timer except processing-runs while reads are in flight. */
  refreshKey: string;
  onOpen?: (target: DashboardTarget) => void;
  onError: (error: unknown) => boolean;
}) {
  const { reads, loaded, failed, retry } = useDashboardReads(engagement.engagementId, refreshKey, onError);

  const sections = useMemo(() => {
    /** What a section draws when every read it counts from has answered; else loading, or failed with Try again. */
    const from = <T,>(needs: DashboardRead[], make: () => T): T | CardState => {
      const broken = needs.filter((r) => failed.has(r));
      if (broken.length) return { state: "failed", onRetry: () => broken.forEach(retry) };
      return needs.every((r) => loaded.has(r)) ? make() : { state: "loading" };
    };
    const out: DashboardSections = {
      requests: from(["requests"], () => requestCounts(reads.requests!)),
      summary: from(["tree", "signoffs"], () => summaryCounts(reads.tree!, reads.signoffs!)),
      supporting: from(["tree"], () => supportingCounts(reads.tree!)),
      methodology: from(["methodology", "signoffs"], () =>
        methodologyStatus(reads.methodology!, shownFacilities(engagement, reads.methodology!.facilityList), reads.signoffs!, SHOW_METHODOLOGY_BIOGENIC)
      ),
      verification: from(["recalculation", "signoffs"], () => {
        const { boxTotals } = liveResultsFromRecalculation(reads.recalculation!);
        return RESULT_BOXES.map(({ key, title }) => ({
          key,
          title,
          reported: boxTotals[key]?.reported ?? null,
          recomputed: boxTotals[key]?.recomputed ?? null,
          ...verificationLines(reads.recalculation!, key, reads.signoffs!),
        }));
      }),
      blocked: from(["tree"], () => {
        const listed = listedDocumentIds(reads.tree!);
        return evidence.filter((item) => item.disposition === "active" && listed.has(item.documentId) && isBlocked(item)).length;
      }),
    };
    return out;
  }, [reads, loaded, failed, retry, engagement, evidence]);

  return <DashboardScreen engagement={engagement} sections={sections} onOpen={onOpen} />;
}
