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
  /** Its items have been asked for: from here the answer can be older than a save. */
  asked: boolean;
  /** The items brought back on opening: entered on an earlier visit, so a colleague may have changed them since. */
  back: Set<string>;
}

/** A copy of one item the server may hold now: the last one seen there, then each one this tab sent since. */
interface Copy {
  json: string;
  /** This tab's own save, once the server answered that it has it: what was sent. */
  stored?: string;
}

/** How long opening an engagement waits for this tab's own saves to it: an answer older than one of them could not be
 *  told from a colleague's change. */
const OWN_SAVES_MS = 5000;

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
 * - what the server does not have yet when an engagement is left is kept under that engagement: back on the screen, and
 *   saved, when it is opened again;
 * - what is kept never replaces a colleague's change: it is saved only if the server still has the copy last seen here,
 *   or one this tab sent. Otherwise the server's stands and `onDropped` says so.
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
  onDropped,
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
  /** Called with the failure and the engagement it is of; the item is retried on its next change. */
  onError: (error: unknown, engagementId: string) => void;
  /** Called when something entered on an earlier visit was not saved, because a colleague changed the item since. */
  onDropped?: () => void;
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
  // Per engagement and item, the copies the server may hold: kept for as long as the tab is open.
  const copies = useRef(new Map<string, Map<string, Copy[]>>());
  const [readyFor, setReadyFor] = useState<string | null>(null);
  const onErrorRef = useRef(onError);
  const onSavedRef = useRef(onSaved);
  const onDroppedRef = useRef(onDropped);
  // The items on the screen, for a load to read when it lands and for an engagement being left.
  const current = useRef({ findings, examinations, documents });
  useEffect(() => {
    onErrorRef.current = onError;
    onSavedRef.current = onSaved;
    onDroppedRef.current = onDropped;
  });

  const copiesOf = useCallback((engagement: string) => {
    const known = copies.current.get(engagement) ?? new Map<string, Copy[]>();
    copies.current.set(engagement, known);
    return known;
  }, []);
  /** The server answered that it has this copy. The older ones are gone, unless a load on its way can still show one. */
  const nowHolds = useCallback((engagement: string, key: string, copy: Copy, sent?: Copy) => {
    const known = copiesOf(engagement);
    const before = known.get(key) ?? [];
    const here = visit.current;
    const older = here?.engagementId === engagement && here.asked && !here.landed;
    const at = sent ? before.indexOf(sent) : before.length - 1;
    known.set(key, [...(older ? before.slice(0, at + 1) : []), copy, ...before.slice(at + 1)]);
  }, [copiesOf]);

  /** One item's PUT, to the engagement it was entered in, after any save of the same item still on its way: they land in
   *  the order they were entered. A failure goes to onError and the item is tried again on its next change, or when its
   *  engagement is opened again. Rejects on failure. */
  const send = useCallback((engagement: string, [kind, id, payload]: Item): Promise<void> => {
    const key = `${kind}|${id}`;
    const place = `${engagement}|${key}`;
    const sent = signature(kind, payload);
    const isOpen = () => visit.current?.engagementId === engagement;
    const saved = isOpen() ? visit.current!.saved : null;
    saved?.set(key, sent);
    const copy: Copy = { json: sent };
    const known = copiesOf(engagement);
    known.set(key, [...(known.get(key) ?? []), copy]);
    const put = () => saveWorkpaperItem(engagement, kind, id, payload);
    const before = inflight.current.get(place);
    // A save that hangs for longer than the wait can still land after the newer one: accepted, as waiting for good would lose the newer.
    const request = (before ? atMost(before, OWN_SAVES_MS).then(put) : put()).then(
      (item) => {
        nowHolds(engagement, key, { json: item?.payload ? signature(kind, item.payload) : sent, stored: sent }, copy);
        const waiting = unsaved.current.get(engagement);
        const held = waiting?.get(key);
        if (held && signature(kind, held[2]) === sent) waiting!.delete(key);
        // Who and when are this engagement's: another one can have an item under the same id.
        if (item?.payload && isOpen()) onSavedRef.current?.(kind, id, item.payload);
      },
      (error: unknown) => {
        if (saved?.get(key) === sent) saved.delete(key); // not saved: try again on the next change
        onErrorRef.current(error, engagement);
        throw error;
      }
    );
    const tracked = request.catch(() => undefined).finally(() => {
      if (inflight.current.get(place) === tracked) inflight.current.delete(place);
    });
    inflight.current.set(place, tracked);
    return request;
  }, [copiesOf, nowHolds]);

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
        // Not sent again from here: a colleague may have changed the item since, and only opening this engagement
        // again tells.
        kept.set(key, item);
      }
      if (kept.size) unsaved.current.set(left.engagementId, kept);
    }
    const back = [...(unsaved.current.get(engagementId)?.values() ?? [])];
    visit.current = {
      engagementId,
      landed: false,
      atOpening: new WeakSet(onScreen.map(([, , , held]) => held)),
      saved: new Map(),
      asked: false,
      back: new Set(back.map(([kind, id]) => `${kind}|${id}`)),
    };
    unsaved.current.delete(engagementId);
    for (const [, , , held] of back) ofOthers.current.delete(held);
    if (!left?.engagementId && !back.length) return;
    const of = (kind: WorkpaperKind) => back.filter((item) => item[0] === kind);
    replaceAsks([]);
    replaceVerification(Object.fromEntries(of("examination").map(([, id, , held]) => [id, held as Examination])), of("finding").map(([, , , held]) => held as Finding));
    replaceDocuments(Object.fromEntries(of("document").map(([, id, , held]) => [id, held as DocumentDecision])));
  }, [enabled, engagementId, replaceAsks, replaceVerification, replaceDocuments]);

  // After the switch above, which reads what was on the screen before it.
  useLayoutEffect(() => {
    current.current = { findings, examinations, documents };
  });

  useEffect(() => {
    if (!enabled || !engagementId) return;
    let live = true;
    const here = visit.current;
    const load = () => {
      if (here) here.asked = true;
      return loadWorkpaper(engagementId);
    };
    const own = [...inflight.current].filter(([place]) => place.startsWith(`${engagementId}|`)).map(([, save]) => save);
    const ownSaves = () => Promise.race([Promise.all(own), new Promise((resolve) => setTimeout(resolve, OWN_SAVES_MS))]);
    (own.length ? ownSaves().then(() => (live ? load() : null)) : load())
      .then((loaded) => {
        if (!live || !here || !loaded) return;
        const snapshot = new Map<string, string>();
        for (const [kind, id, payload] of entries(loaded.findings, loaded.examinations, loaded.documents)) {
          snapshot.set(`${kind}|${id}`, signature(kind, payload));
        }
        // What was entered on an earlier visit stands only over a copy this tab knows, or over nothing.
        const known = copiesOf(engagementId);
        let dropped = false;
        const entered = ([kind, id, payload, held]: Item) => {
          if (here.atOpening.has(held) || ofOthers.current.has(held)) return false;
          const key = `${kind}|${id}`;
          if (!here.back.has(key)) return true;
          const there = snapshot.get(key);
          const mine = signature(kind, payload);
          if (there === undefined) return true;
          if (there === mine) return false; // the same: the server's, with its names and times
          const ours = known.get(key) ?? [];
          if (ours.some((copy) => copy.json === there)) return true;
          // Saved, and changed by a colleague after that: nothing was lost.
          if (!ours.some((copy) => copy.stored === mine)) dropped = true;
          return false;
        };
        const now = current.current;
        const mine = entries(now.findings, now.examinations, now.documents).filter(entered);
        for (const key of new Set([...known.keys(), ...snapshot.keys()])) {
          const there = snapshot.get(key);
          const sent = inflight.current.has(`${engagementId}|${key}`) ? (known.get(key) ?? []) : [];
          known.set(key, [...(there === undefined ? [] : [{ json: there }]), ...sent]);
        }
        here.saved = snapshot;
        here.landed = true;
        here.back = new Set();
        // Edits made while the load was on its way are kept over what the load brought, and are saved
        // by the change check below once this engagement is ready: a late load never drops them.
        const of = (kind: WorkpaperKind) => mine.filter((item) => item[0] === kind);
        const findingsEntered = of("finding").map(([, , , held]) => held as Finding);
        const enteredIds = new Set(findingsEntered.map((f) => f.id));
        replaceAsks(loaded.asks);
        replaceVerification(
          { ...loaded.examinations, ...Object.fromEntries(of("examination").map(([, id, , held]) => [id, held as Examination])) },
          [...loaded.findings.filter((f) => !enteredIds.has(f.id)), ...findingsEntered]
        );
        replaceDocuments({
          ...loaded.documents,
          ...Object.fromEntries(of("document").map(([, id, , held]) => [id, withServersOwn(held as DocumentDecision, loaded.documents[id])])),
        });
        if (dropped) onDroppedRef.current?.();
        setReadyFor(engagementId);
      })
      .catch((error: unknown) => {
        if (live) onErrorRef.current(error, engagementId);
      });
    return () => {
      live = false;
      setReadyFor(null); // opened again, it waits for its own items again
    };
  }, [enabled, engagementId, copiesOf, replaceAsks, replaceVerification, replaceDocuments]);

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
    const json = signature(kind, payload);
    nowHolds(engagementId, `${kind}|${id}`, { json });
    if (visit.current?.engagementId === engagementId) visit.current.saved.set(`${kind}|${id}`, json);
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

/** Resolves when `save` has finished, or after `ms` if it has not. */
function atMost(save: Promise<void>, ms: number): Promise<void> {
  let timer: ReturnType<typeof setTimeout>;
  const limit = new Promise<void>((resolve) => (timer = setTimeout(resolve, ms)));
  return Promise.race([save, limit]).finally(() => clearTimeout(timer));
}

/** What the server keeps on a document whatever a save sends: its place, where it came from and its record. */
const SERVERS_OWN = ["placements", "folderId", "rereadPending", "origin", "partialAccepted", "placedOn", "documentRecord"];

/** An item as a save would send it, the same for the same content: what the server sets (who and when) or keeps itself
 *  is not part of it, so taking those from an answer is not a change to save. The database gives an item's fields back
 *  in another order, so they are sorted. */
function signature(kind: WorkpaperKind, payload: object): string {
  const sent = { ...(withoutServerStamps(kind, payload) as Record<string, unknown>) };
  if (kind === "document") for (const field of SERVERS_OWN) delete sent[field];
  return JSON.stringify(sent, (_key, value: unknown) =>
    value && typeof value === "object" && !Array.isArray(value)
      ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
      : value
  );
}

/** A decision entered before the load, with what the server keeps on that document as the load brought it. */
function withServersOwn(mine: DocumentDecision, loaded: DocumentDecision | undefined): DocumentDecision {
  if (!loaded) return mine;
  const next = { ...mine } as Record<string, unknown>;
  const theirs = loaded as unknown as Record<string, unknown>;
  for (const field of SERVERS_OWN) {
    delete next[field];
    if (field in theirs) next[field] = theirs[field];
  }
  return next as unknown as DocumentDecision;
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
