"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { getEngagementDocuments, getExaminations, type DashboardReads } from "../api/dashboard";
import { getEvidenceTree } from "../api/evidenceTree";
import { isActiveRun, listProcessingRuns } from "../api/processingRuns";
import { getRecalculation } from "../api/recalculation";
import { getRequestTree } from "../api/requestTree";

/** The dashboard's reads (screens.md §5), each loaded on its own: one failing never blanks the page. */
export type DashboardRead = "documents" | "runs" | "tree" | "recalculation" | "examinations" | "requests";

const READS: Record<DashboardRead, (id: string) => Promise<DashboardReads[keyof DashboardReads]>> = {
  documents: (id) => getEngagementDocuments(id),
  runs: (id) => listProcessingRuns(id),
  tree: (id) => getEvidenceTree(id),
  recalculation: (id) => getRecalculation(id),
  examinations: (id) => getExaminations(id),
  // One tree read: its tabCounts carry all three sub-tabs, summed by the figures (a server without them: that tab only).
  requests: (id) => getRequestTree(id, "documents").then((tree) => (tree.tabCounts ? Object.values(tree.tabCounts) : [tree])),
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

  // Poll processing-runs only while a read is in flight; when the last one finishes, read the documents and the tree
  // once more (their statuses and values changed).
  const runs = state.id === engagementId ? state.reads.runs : undefined;
  const active = Boolean(runs?.some(isActiveRun));
  const wasActive = useRef(false);
  useEffect(() => {
    if (!active) {
      if (wasActive.current) {
        wasActive.current = false;
        load("documents");
        load("tree");
      }
      return;
    }
    wasActive.current = true;
    const timer = setTimeout(() => load("runs"), POLL_MS);
    return () => clearTimeout(timer);
  }, [active, runs, load]);

  const mine = state.id === engagementId ? state : { reads: {}, loaded: new Set<DashboardRead>(), failed: new Set<DashboardRead>() };
  return { reads: mine.reads, loaded: mine.loaded, failed: mine.failed, retry: load };
}
