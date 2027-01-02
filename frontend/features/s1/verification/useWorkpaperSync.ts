"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { loadWorkpaper, saveWorkpaperItem, withoutServerStamps, type WorkpaperKind } from "../api/workpaper";
import type { DocumentDecision } from "../types";
import type { Ask } from "../types/requests";
import type { Examination, Finding } from "../types/verification";

/** One item as it was entered: `held` is the object on the screen, `payload` what its save sends. */
type Item = [kind: WorkpaperKind, id: string, payload: object, held: object];

/** One opening of an engagement. */
interface Visit {
  engagementId: string;
  /** Its saved work has loaded: what is on the screen can be told from what the server has. */
  landed: boolean;
  /** What the screen still held when it opened: none of it was entered here. */
  atOpening: WeakSet<object>;
  /** What the server holds, per "kind|id", as JSON: an item is saved only when it differs. */
  saved: Map<string, string>;
}

/**
 * Keeps the verifier's findings, examination states and document decisions in the backend:
 * loads them (and the engagement's requests) when an engagement opens, then saves exactly the
 * items that changed. Requests are loaded here but never saved here: the server's request
 * actions are the only way they change.
 *
 * Work belongs to the engagement it was entered in, whatever is open when it is sent:
 * - opening another engagement takes everything of the one left off the screen at once, whether the new one's own
 *   work loads, is slow or fails;
 * - nothing is saved for an engagement until its own items have loaded. What is entered meanwhile is kept, and saved
 *   once they land;
 * - what the server does not have yet when an engagement is left is kept under that engagement: sent there again, and
 *   back on the screen, and saved, when it is opened again.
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
  markSaved: (kind: WorkpaperKind, id: string, payload: object) => void;
  whenSaved: (kind: WorkpaperKind, id: string) => Promise<void>;
  save: (kind: WorkpaperKind, id: string, payload: object) => Promise<void>;
} {
  // The engagement open now, and what was entered in others that their server copy lacks.
  const visit = useRef<Visit | null>(null);
  const unsaved = useRef(new Map<string, Map<string, Item>>());
  // Everything that was on the screen of an engagement since left: never saved for the one open now.
  const ofOthers = useRef(new WeakSet<object>());
  // Saves on their way, per engagement and item: a caller that saves an item itself waits for its own item's first.
  const inflight = useRef<Map<string, Promise<void>>>(new Map());
  const [readyFor, setReadyFor] = useState<string | null>(null);
  const onErrorRef = useRef(onError);
  const onSavedRef = useRef(onSaved);
  // The items on the screen, for a load to read when it lands and for an engagement being left.
  const current = useRef({ findings, examinations, documents });
  useEffect(() => {
    onErrorRef.current = onError;
    onSavedRef.current = onSaved;
  });

  /** One item's PUT, to the engagement it was entered in. A failure goes to onError and the item is tried again on its
   *  next change, or when its engagement is opened again. Rejects on failure. */
  const send = useCallback((engagement: string, [kind, id, payload]: Item): Promise<void> => {
    const key = `${kind}|${id}`;
    const sent = signature(kind, payload);
    const isOpen = () => visit.current?.engagementId === engagement;
    const saved = isOpen() ? visit.current!.saved : null;
    saved?.set(key, sent);
    const request = saveWorkpaperItem(engagement, kind, id, payload).then(
      (item) => {
        const waiting = unsaved.current.get(engagement);
        const held = waiting?.get(key);
        if (held && signature(kind, held[2]) === sent) waiting!.delete(key);
        // Who and when are this engagement's: another one can have an item under the same id.
        if (item?.payload && isOpen()) onSavedRef.current?.(kind, id, item.payload);
      },
      (error: unknown) => {
        saved?.delete(key); // not saved: try again on the next change
        onErrorRef.current(error);
        throw error;
      }
    );
    const place = `${engagement}|${key}`;
    const tracked = request.catch(() => undefined).finally(() => {
      if (inflight.current.get(place) === tracked) inflight.current.delete(place);
    });
    inflight.current.set(place, tracked);
    return request;
  }, []);

  // Another engagement opens: before anything of it is painted, the one left is off the screen and what it had not
  // saved is kept under its own id.
  useLayoutEffect(() => {
    const left = visit.current;
    if (!enabled || left?.engagementId === engagementId) return;
    const onScreen = entries(current.current.findings, current.current.examinations, current.current.documents);
    if (left?.engagementId) {
      const kept = new Map<string, Item>();
      for (const item of onScreen) {
        const [kind, id, payload, held] = item;
        const key = `${kind}|${id}`;
        ofOthers.current.add(held);
        if (!left.landed && left.atOpening.has(held)) continue;
        const onItsWay = inflight.current.has(`${left.engagementId}|${key}`);
        if (left.saved.get(key) === signature(kind, payload) && !onItsWay) continue;
        kept.set(key, item);
        if (left.landed && !onItsWay) void send(left.engagementId, item).catch(() => undefined);
      }
      if (kept.size) unsaved.current.set(left.engagementId, kept);
    }
    visit.current = { engagementId, landed: false, atOpening: new WeakSet(onScreen.map(([, , , held]) => held)), saved: new Map() };
    const back = [...(unsaved.current.get(engagementId)?.values() ?? [])];
    unsaved.current.delete(engagementId);
    for (const [, , , held] of back) ofOthers.current.delete(held);
    if (!left?.engagementId && !back.length) return;
    const of = (kind: WorkpaperKind) => back.filter((item) => item[0] === kind);
    replaceAsks([]);
    replaceVerification(Object.fromEntries(of("examination").map(([, id, , held]) => [id, held as Examination])), of("finding").map(([, , , held]) => held as Finding));
    replaceDocuments(Object.fromEntries(of("document").map(([, id, , held]) => [id, held as DocumentDecision])));
  }, [enabled, engagementId, send, replaceAsks, replaceVerification, replaceDocuments]);

  // After the switch above, which reads what was on the screen before it.
  useLayoutEffect(() => {
    current.current = { findings, examinations, documents };
  });

  useEffect(() => {
    if (!enabled || !engagementId) return;
    let live = true;
    const here = visit.current;
    loadWorkpaper(engagementId)
      .then((loaded) => {
        if (!live || !here) return;
        const snapshot = new Map<string, string>();
        for (const [kind, id, payload] of entries(loaded.findings, loaded.examinations, loaded.documents)) {
          snapshot.set(`${kind}|${id}`, signature(kind, payload));
        }
        here.saved = snapshot;
        here.landed = true;
        // Edits made while the load was on its way are kept over what the load brought, and are saved
        // by the change check below once this engagement is ready: a late load never drops them.
        const now = current.current;
        const entered = (held: object) => !here.atOpening.has(held) && !ofOthers.current.has(held);
        const findingsEntered = now.findings.filter(entered);
        const examinationsEntered = Object.entries(now.examinations).filter(([, e]) => entered(e));
        const documentsEntered = Object.values(now.documents).filter(entered);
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
        if (live) onErrorRef.current(error);
      });
    return () => {
      live = false;
      setReadyFor(null); // opened again, it waits for its own items again
    };
  }, [enabled, engagementId, replaceAsks, replaceVerification, replaceDocuments]);

  useEffect(() => {
    if (!enabled || !engagementId || readyFor !== engagementId) return;
    for (const item of entries(findings, examinations, documents)) {
      const [kind, id, payload, held] = item;
      if (ofOthers.current.has(held) || visit.current?.saved.get(`${kind}|${id}`) === signature(kind, payload)) continue;
      void send(engagementId, item).catch(() => undefined);
    }
  }, [enabled, engagementId, readyFor, findings, examinations, documents, send]);

  /** Tells the hook a caller already saved this item, so the next change check does not save it again. */
  const markSaved = (kind: WorkpaperKind, id: string, payload: object) => {
    if (visit.current?.engagementId === engagementId) visit.current.saved.set(`${kind}|${id}`, signature(kind, payload));
  };

  /** Resolves once any save of this item that is on its way has finished. */
  const whenSaved = (kind: WorkpaperKind, id: string): Promise<void> => inflight.current.get(`${engagementId}|${kind}|${id}`) ?? Promise.resolve();

  /**
   * Saves one item now, for a caller that says so only once the server has it (a finding's "Finding registered.").
   * The change check then skips it. Rejects on failure, after onError has shown it.
   */
  const save = (kind: WorkpaperKind, id: string, payload: object): Promise<void> => send(engagementId, [kind, id, payload, payload]);

  return { loaded: !enabled || readyFor === engagementId, markSaved, whenSaved, save };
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
): Item[] {
  return [
    ...findings.map((finding): Item => ["finding", finding.id, finding, finding]),
    ...Object.entries(examinations).map(
      ([dataPointId, examination]): Item => [
        "examination",
        dataPointId,
        { dataPointId, ...examination },
        examination,
      ]
    ),
    ...Object.values(documents).map((decision): Item => [
      "document",
      decision.documentId,
      decision,
      decision,
    ]),
  ];
}
