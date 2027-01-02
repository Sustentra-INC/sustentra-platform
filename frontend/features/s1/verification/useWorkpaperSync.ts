"use client";

import { useEffect, useRef, useState } from "react";

import { loadWorkpaper, saveWorkpaperItem, withoutServerStamps, type WorkpaperKind } from "../api/workpaper";
import type { DocumentDecision } from "../types";
import type { Ask } from "../types/requests";
import type { Examination, Finding } from "../types/verification";

/**
 * Keeps the verifier's findings, examination states and document decisions in the backend:
 * loads them (and the engagement's requests) when an engagement opens, then saves exactly the
 * items that changed. Requests are loaded here but never saved here: the server's request
 * actions are the only way they change. Nothing is saved for an engagement until its own items
 * have loaded, so one engagement's work can never be written into another. What a person enters
 * while the load is on its way is kept and saved once it lands.
 */
export function useWorkpaperSync({
  enabled,
  engagementId,
  findings,
  examinations,
  documents,
  replaceAsks,
  replaceVerification,
  replaceDocuments,
  onSaved,
  onError,
}: {
  enabled: boolean;
  engagementId: string;
  findings: Finding[];
  examinations: Record<string, Examination>;
  documents: Record<string, DocumentDecision>;
  replaceAsks: (asks: Ask[]) => void;
  replaceVerification: (examinations: Record<string, Examination>, findings: Finding[]) => void;
  replaceDocuments: (documents: Record<string, DocumentDecision>) => void;
  /** Called with what the server stored after a save, for the actor and time it set (R-1). */
  onSaved?: (kind: WorkpaperKind, id: string, stored: Record<string, unknown>) => void;
  /** Called with the failure; the item is retried on its next change. */
  onError: (error: unknown) => void;
}): {
  loaded: boolean;
  /** Why this engagement's load failed; null while it is on its way or once it has landed. */
  loadProblem: unknown;
  markSaved: (kind: WorkpaperKind, id: string, payload: object) => void;
  whenSaved: (kind: WorkpaperKind, id: string) => Promise<void>;
  save: (kind: WorkpaperKind, id: string, payload: object) => Promise<void>;
  reloadFindings: () => void;
} {
  // What the backend holds, per "kind|id", as JSON: an item is saved only when it differs.
  const saved = useRef<Map<string, string>>(new Map());
  // Saves on their way, per item: a caller that saves an item itself waits for its own item's first.
  const inflight = useRef<Map<string, Promise<void>>>(new Map());
  const [readyFor, setReadyFor] = useState<string | null>(null);
  const [loadProblem, setLoadProblem] = useState<unknown>(null);
  // A failed load is tried again (reloadFindings): which try this is, what the screen held when the first began, and
  // what was saved on its own since. The next try can answer with a later change to that, which then wins; the one on
  // its way may have been read before the save, so it is not counted there.
  const [attempt, setAttempt] = useState(0);
  const first = useRef<{ engagementId: string; attempt: number; before: Map<string, string>; savedSince: Map<string, string> } | null>(null);
  const onErrorRef = useRef(onError);
  const onSavedRef = useRef(onSaved);
  // The items as they are now, for the load to read when it lands.
  const current = useRef({ findings, examinations, documents });
  useEffect(() => {
    onErrorRef.current = onError;
    onSavedRef.current = onSaved;
    current.current = { findings, examinations, documents };
  });

  useEffect(() => {
    if (!enabled || !engagementId) return;
    let live = true;
    // What the screen held when this engagement's load began (another engagement's items, or nothing).
    // Anything that differs from it when the load lands was entered meanwhile, for this engagement.
    // Another try keeps the first one's: what was entered since then is still not the server's.
    const again = first.current?.engagementId === engagementId && first.current.attempt !== attempt;
    const before = new Map<string, string>(again ? [...first.current!.before, ...first.current!.savedSince] : []);
    if (!again) {
      for (const [kind, id, payload] of entries(current.current.findings, current.current.examinations, current.current.documents)) {
        before.set(`${kind}|${id}`, signature(kind, payload));
      }
    }
    first.current = { engagementId, attempt, before, savedSince: new Map() };
    loadWorkpaper(engagementId)
      .then((loaded) => {
        if (!live) return;
        const snapshot = new Map<string, string>();
        for (const [kind, id, payload] of entries(loaded.findings, loaded.examinations, loaded.documents)) {
          snapshot.set(`${kind}|${id}`, signature(kind, payload));
        }
        saved.current = snapshot;
        // Edits made while the load was on its way are kept over what the load brought, and are saved
        // by the change check below once this engagement is ready: a late load never drops them.
        const now = current.current;
        const entered = (kind: WorkpaperKind, id: string, payload: object) => before.get(`${kind}|${id}`) !== signature(kind, payload);
        const findingsEntered = now.findings.filter((f) => entered("finding", f.id, f));
        const examinationsEntered = Object.entries(now.examinations).filter(([id, e]) => entered("examination", id, { dataPointId: id, ...e }));
        const documentsEntered = Object.values(now.documents).filter((d) => entered("document", d.documentId, d));
        const enteredIds = new Set(findingsEntered.map((f) => f.id));
        replaceAsks(loaded.asks);
        replaceVerification(
          { ...loaded.examinations, ...Object.fromEntries(examinationsEntered) },
          [...loaded.findings.filter((f) => !enteredIds.has(f.id)), ...findingsEntered]
        );
        replaceDocuments({ ...loaded.documents, ...Object.fromEntries(documentsEntered.map((d) => [d.documentId, d])) });
        setReadyFor(engagementId);
      })
      .catch((error: unknown) => {
        if (!live) return;
        setLoadProblem(error);
        onErrorRef.current(error);
      });
    return () => {
      live = false;
      setLoadProblem(null);
    };
  }, [enabled, engagementId, attempt, replaceAsks, replaceVerification, replaceDocuments]);

  /** One item's PUT: a failure goes to onError and the item is tried again on its next change. Rejects on failure. */
  const put = (kind: WorkpaperKind, id: string, payload: object): Promise<void> => {
    const key = `${kind}|${id}`;
    saved.current.set(key, signature(kind, payload));
    const request = saveWorkpaperItem(engagementId, kind, id, payload).then(
      (item) => {
        if (first.current?.engagementId === engagementId) first.current.savedSince.set(key, signature(kind, payload));
        if (item?.payload) onSavedRef.current?.(kind, id, item.payload);
      },
      (error: unknown) => {
        saved.current.delete(key); // not saved: try again on the next change
        onErrorRef.current(error);
        throw error;
      }
    );
    const tracked = request.catch(() => undefined).finally(() => {
      if (inflight.current.get(key) === tracked) inflight.current.delete(key);
    });
    inflight.current.set(key, tracked);
    return request;
  };

  useEffect(() => {
    if (!enabled || !engagementId || readyFor !== engagementId) return;
    for (const [kind, id, payload] of entries(findings, examinations, documents)) {
      if (saved.current.get(`${kind}|${id}`) === signature(kind, payload)) continue;
      void put(kind, id, payload).catch(() => undefined);
    }
    // put reads only refs and engagementId.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, engagementId, readyFor, findings, examinations, documents]);

  /** Tells the hook a caller already saved this item, so the next change check does not save it again. */
  const markSaved = (kind: WorkpaperKind, id: string, payload: object) => {
    saved.current.set(`${kind}|${id}`, signature(kind, payload));
  };

  /** Resolves once any save of this item that is on its way has finished. */
  const whenSaved = (kind: WorkpaperKind, id: string): Promise<void> => inflight.current.get(`${kind}|${id}`) ?? Promise.resolve();

  /**
   * Saves one item now, for a caller that says so only once the server has it (a finding's "Finding registered.").
   * The change check then skips it. Rejects on failure, after onError has shown it.
   */
  const save = (kind: WorkpaperKind, id: string, payload: object): Promise<void> => put(kind, id, payload);

  /** Reads the findings again (someone else registered or changed one). One with an edit the server does not have
   *  stays as it is on the screen. Where the engagement's first load has not landed, that is what is tried again. */
  const reloadFindings = () => {
    if (!enabled) return;
    if (readyFor !== engagementId) return setAttempt((n) => n + 1);
    loadWorkpaper(engagementId).then(
      ({ findings: stored }) => {
        if (first.current?.engagementId !== engagementId) return; // another engagement is open now
        setLoadProblem(null);
        const now = current.current;
        const mine = now.findings.filter((f) => saved.current.get(`finding|${f.id}`) !== signature("finding", f));
        const kept = new Set(mine.map((f) => f.id));
        const theirs = stored.filter((f) => !kept.has(f.id));
        theirs.forEach((f) => markSaved("finding", f.id, f));
        replaceVerification(now.examinations, [...theirs, ...mine]);
      },
      (error: unknown) => onErrorRef.current(error)
    );
  };

  return { loaded: !enabled || readyFor === engagementId, loadProblem, markSaved, whenSaved, save, reloadFindings };
}

/** An item as a save would send it: what the server sets (who and when) is not part of it, so taking those from an answer
 *  is not a change to save. */
function signature(kind: WorkpaperKind, payload: object): string {
  return JSON.stringify(withoutServerStamps(kind, payload));
}

function entries(
  findings: Finding[],
  examinations: Record<string, Examination>,
  documents: Record<string, DocumentDecision>
): [WorkpaperKind, string, object][] {
  return [
    ...findings.map((finding): [WorkpaperKind, string, object] => ["finding", finding.id, finding]),
    ...Object.entries(examinations).map(
      ([dataPointId, examination]): [WorkpaperKind, string, object] => [
        "examination",
        dataPointId,
        { dataPointId, ...examination },
      ]
    ),
    ...Object.values(documents).map((decision): [WorkpaperKind, string, object] => [
      "document",
      decision.documentId,
      decision,
    ]),
  ];
}
