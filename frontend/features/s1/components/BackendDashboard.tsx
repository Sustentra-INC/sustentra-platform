"use client";

import { useMemo } from "react";

import { dashboardFiguresFromReads } from "../api/dashboard";
import { useDashboardReads, type DashboardRead } from "../hooks/useDashboardReads";
import type { EngagementConfig } from "../types";
import { DashboardScreen, type CardState, type QueueProblem } from "./DashboardScreen";
import type { NavKey } from "./S1Chrome";

/**
 * The dashboard from the server's reads (screens.md §5, dashboard.md): there is no dashboard route. Every read loads in
 * parallel and on its own; a card whose read is loading or failed says so in its own place and the rest draw. The demo
 * backend answers the same reads, so the demo draws the same way.
 */
export function BackendDashboard({
  engagement,
  refreshKey,
  onNavigate,
  onOpenReview,
  onError,
}: {
  engagement: EngagementConfig;
  /** Changes after the user's own actions (a review, a placement, a Setup save, an upload, a request sent): the reads
   *  run again. Nothing is read on a timer except processing-runs while reads are in flight. */
  refreshKey: string;
  onNavigate?: (key: NavKey) => void;
  onOpenReview?: () => void;
  onError: (error: unknown) => boolean;
}) {
  const { reads, loaded, failed, retry } = useDashboardReads(engagement.engagementId, refreshKey, onError);
  const figures = useMemo(() => dashboardFiguresFromReads(reads, engagement), [reads, engagement]);

  /** A card is ready when every read it draws from has answered; else loading, or failed with Try again. */
  const card = (needs: DashboardRead[]): CardState | undefined => {
    const broken = needs.filter((r) => failed.has(r));
    if (broken.length) return { state: "failed", onRetry: () => broken.forEach(retry) };
    return needs.every((r) => loaded.has(r)) ? undefined : { state: "loading" };
  };
  const cards = engagement.engagementId
    ? { intake: card(["documents", "runs"]), review: card(["tree"]), assessment: card(["recalculation", "examinations"]) }
    : {};

  // What the queue counts on, and what it says when that read failed.
  const QUEUE: [DashboardRead, string][] = [
    ["tree", "Couldn't check documents and values waiting for you."],
    ["requests", "Couldn't count the requests."],
    ["recalculation", "Couldn't check the results."],
  ];
  const queueProblems: QueueProblem[] = QUEUE.filter(([read]) => failed.has(read)).map(([read, text]) => ({ key: read, text, onRetry: () => retry(read) }));

  const boundaryApproach = reads.recalculation
    ? reads.recalculation.consolidation_approach || "Not set"
    : failed.has("recalculation")
      ? "Couldn't load"
      : "—";

  return (
    <DashboardScreen
      engagement={engagement}
      boundaryApproach={boundaryApproach}
      figures={figures}
      onNavigate={onNavigate}
      onOpenReview={onOpenReview}
      cards={cards}
      queueProblems={queueProblems}
    />
  );
}
