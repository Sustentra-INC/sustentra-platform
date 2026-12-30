"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import type { DashboardReads } from "../api/dashboard";
import { getEvidenceTree } from "../api/evidenceTree";
import { getMethodologyReview } from "../api/methodologyReview";
import { isActiveRun, listProcessingRuns } from "../api/processingRuns";
import { getRecalculation } from "../api/recalculation";
import { getRequestTree } from "../api/requestTree";
import { getSignoffs } from "../api/signoffs";

/** The dashboard's reads, each one the read its target page makes, loaded on its own: one failing never blanks the page. */
export type DashboardRead = "runs" | "tree" | "methodology" | "recalculation" | "signoffs" | "requests";

const READS: Record<DashboardRead, (id: string) => Promise<DashboardReads[keyof DashboardReads]>> = {
  runs: (id) => listProcessingRuns(id),
  tree: (id) => getEvidenceTree(id),
  methodology: (id) => getMethodologyReview(id),
  recalculation: (id) => getRecalculation(id),
  signoffs: (id) => getSignoffs(id).then((answer) => answer.items),
  // One tree answer: its tabCounts carry the three sub-tabs' counts.
  requests: (id) =>
    getRequestTree(id, "documents").then((tree) => {
      if (!tree.tabCounts) throw new Error("The requests tree answered without tabCounts.");
      return tree;
    }),
};

const ALL = Object.keys(READS) as DashboardRead[];

/** While reads are in flight, processing-runs is polled (and only it); the others are read again after the user's
 *  own actions, never on a timer. */
const POLL_MS = 2500;

export interface DashboardReadState {
  reads: DashboardReads;
  /** Reads that answered (successfully) at least once for this engagement. */
  loaded: ReadonlySet<DashboardRead>;
  /** Reads that failed: their cards show their own small error with Try again. */
  failed: ReadonlySet<DashboardRead>;
  retry: (read: DashboardRead) => void;
}

/**
 * Loads every dashboard read in parallel when the dashboard opens and again whenever `refreshKey` changes (the user
 * acted somewhere). `onError` sees every failure first: true means it was handled (the session ended).
 */
export function useDashboardReads(engagementId: string, refreshKey: string, onError: (error: unknown) => boolean): DashboardReadState {
  const [state, setState] = useState<{ id: string; reads: DashboardReads; loaded: Set<DashboardRead>; failed: Set<DashboardRead> }>({
    id: engagementId,
    reads: {},
    loaded: new Set(),
    failed: new Set(),
  });
  const onErrorRef = useRef(onError);
  useEffect(() => {
    onErrorRef.current = onError;
  });
  // The answers that belong to the newest load of each read (an older one that lands late is dropped).
  const generation = useRef<Partial<Record<DashboardRead, number>>>({});

  const load = useCallback(
    (read: DashboardRead) => {
      if (!engagementId) return;
      const mine = (generation.current[read] = (generation.current[read] ?? 0) + 1);
      READS[read](engagementId)
        .then((answer) => {
          if (generation.current[read] !== mine) return;
          setState((cur) => {
            const base = cur.id === engagementId ? cur : { id: engagementId, reads: {}, loaded: new Set<DashboardRead>(), failed: new Set<DashboardRead>() };
            const failed = new Set(base.failed);
            failed.delete(read);
            return { id: engagementId, reads: { ...base.reads, [read]: answer }, loaded: new Set(base.loaded).add(read), failed };
          });
        })
        .catch((error: unknown) => {
          if (generation.current[read] !== mine) return;
          if (onErrorRef.current(error)) return;
          setState((cur) => {
            const base = cur.id === engagementId ? cur : { id: engagementId, reads: {}, loaded: new Set<DashboardRead>(), failed: new Set<DashboardRead>() };
            const reads = { ...base.reads };
            delete reads[read];
            return { ...base, reads, failed: new Set(base.failed).add(read) };
          });
        });
    },
    [engagementId]
  );

  useEffect(() => {
    for (const read of ALL) load(read);
  }, [load, refreshKey]);

  // Poll processing-runs only while a read is in flight; when the last one finishes, read the tree once more (its
  // documents and values changed).
  const runs = state.id === engagementId ? state.reads.runs : undefined;
  const active = Boolean(runs?.some(isActiveRun));
  const wasActive = useRef(false);
  useEffect(() => {
    if (!active) {
      if (wasActive.current) {
        wasActive.current = false;
        load("tree");
      }
      return;
    }
    wasActive.current = true;
    const timer = setTimeout(() => load("runs"), POLL_MS);
    return () => clearTimeout(timer);
  }, [active, runs, load]);

  // Try again: the card says Loading until the new answer is in.
  const retry = useCallback(
    (read: DashboardRead) => {
      setState((cur) => {
        const failed = new Set(cur.failed);
        const loaded = new Set(cur.loaded);
        failed.delete(read);
        loaded.delete(read);
        return { ...cur, failed, loaded };
      });
      load(read);
    },
    [load]
  );

  const mine = state.id === engagementId ? state : { reads: {}, loaded: new Set<DashboardRead>(), failed: new Set<DashboardRead>() };
  return { reads: mine.reads, loaded: mine.loaded, failed: mine.failed, retry };
}
