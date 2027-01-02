import { useSyncExternalStore } from "react";

import { changedField, NUMBER_FIELDS, putFindingsField, type FieldId, type FindingsField } from "../../api/findingsPage";
import { noAnswer } from "../../api/signoffs";

/**
 * What is typed and not yet saved on Findings and conclusions. It is held here, outside the page, so that leaving the
 * page (or a save that fails) never drops it: the page shows it again. While anything is held, closing or reloading the
 * tab asks first.
 */

export interface Draft {
  value: string;
  /** The version the typing started from: the server refuses the save when someone else saved since. */
  base: number;
  saving: boolean;
  /** Why the last save failed. */
  problem: unknown;
  /** What someone else saved meanwhile. */
  theirs: FindingsField | null;
  /** Sent over `base` with no answer back: any of them may have reached the server. */
  unanswered?: string[];
  /** Nothing was typed: the text is what the page showed when someone else changed it. Closing loses nothing. */
  untyped?: boolean;
}

export interface FieldHeld {
  saved?: FindingsField;
  draft?: Draft;
}

type Refused = (error: unknown) => void;

let held = new Map<string, FieldHeld>();
const listeners = new Set<() => void>();
const running = new Map<string, Promise<void>>();

const keyOf = (scope: string, field: FieldId) => `${scope}|${field}`;

function warn(event: BeforeUnloadEvent) {
  event.preventDefault();
  event.returnValue = "";
}

function put(key: string, next: FieldHeld) {
  const { saved, draft } = next;
  // A conflict shows and settles on the latest of theirs: they may save again while it is open.
  if (saved && draft?.theirs && saved.version > draft.theirs.version) next = { saved, draft: { ...draft, theirs: saved } };
  held = new Map(held).set(key, next);
  if (typeof window !== "undefined") {
    if (unsavedFindings()) window.addEventListener("beforeunload", warn);
    else window.removeEventListener("beforeunload", warn);
  }
  listeners.forEach((listener) => listener());
}

/** Anything typed that the server does not have, in this engagement (`scope`) or any. */
export function unsavedFindings(scope?: string): boolean {
  return [...held].some(([key, field]) => field.draft && !field.draft.untyped && (scope === undefined || key.startsWith(`${scope}|`)));
}

export function dropDrafts(scope: string): void {
  for (const [key, field] of held) if (key.startsWith(`${scope}|`) && field.draft) put(key, { saved: field.saved });
}

/** Tests only. */
export function resetDrafts(): void {
  held = new Map();
  running.clear();
  if (typeof window !== "undefined") window.removeEventListener("beforeunload", warn);
}

/** What the server has, as just read: an older read never replaces a newer save. */
export function loaded(scope: string, fields: FindingsField[]): void {
  for (const field of fields) {
    const key = keyOf(scope, field.field);
    const now = held.get(key) ?? {};
    if (now.saved && now.saved.version > field.version) continue;
    put(key, { ...now, saved: field });
  }
}

export function type(scope: string, field: FieldId, value: string): void {
  const key = keyOf(scope, field);
  const now = held.get(key) ?? {};
  // Typed back to what is saved: nothing is waiting, unless an unanswered save may have changed what is saved.
  if (value === (now.saved?.value ?? "") && !now.draft?.saving && !now.draft?.theirs && !now.draft?.unanswered?.length) return put(key, { saved: now.saved });
  const base = now.draft?.base ?? now.saved?.version ?? 0;
  put(key, { ...now, draft: { value, base, saving: Boolean(now.draft?.saving), problem: null, theirs: now.draft?.theirs ?? null, unanswered: now.draft?.unanswered } });
}

/** A text as the server keeps it: a number without separators, its minus a hyphen. */
function asStored(field: FieldId, value: string): string {
  return (NUMBER_FIELDS as readonly FieldId[]).includes(field) ? value.trim().replaceAll("\u2212", "-").replaceAll(",", "") : value;
}

/** Sends what is typed. Resolves once it is saved or has failed; a field someone else changed waits for the person. */
export function save(scope: string, engagementId: string, field: FieldId, onRefused: Refused, onSaved: () => void): Promise<void> {
  const key = keyOf(scope, field);
  const already = running.get(key);
  if (already) return already.then(() => (held.get(key)?.draft?.problem ? undefined : save(scope, engagementId, field, onRefused, onSaved)));
  const draft = held.get(key)?.draft;
  if (!draft || draft.theirs) return Promise.resolve();
  const sent = draft.value;
  put(key, { ...held.get(key), draft: { ...draft, saving: true, problem: null } });
  let again = false;
  const done = putFindingsField(engagementId, field, sent, draft.base)
    .then(
      (saved) => {
        const now = held.get(key)?.draft;
        // Typed again while it was on its way: that stays, now on top of what was just saved.
        const later = now && now.value !== sent ? { ...now, base: saved.version, saving: false, unanswered: [] } : undefined;
        put(key, { saved, draft: later });
        onSaved();
      },
      (error: unknown) => {
        const now = held.get(key)?.draft ?? draft;
        const theirs = changedField(error);
        // The one change since the typing started is a text sent from here: our own save, whose answer was lost.
        if (theirs && theirs.version === draft.base + 1 && draft.unanswered?.some((sent) => asStored(field, sent) === theirs.value)) {
          again = true;
          put(key, { saved: theirs, draft: { ...now, base: theirs.version, saving: false, problem: null, theirs: null, unanswered: [] } });
          return;
        }
        const unanswered = noAnswer(error) ? [...(now.unanswered ?? []), sent] : now.unanswered;
        put(key, { ...held.get(key), draft: { ...now, saving: false, problem: theirs ? null : error, theirs, unanswered } });
        if (!theirs) onRefused(error);
      }
    )
    .finally(() => running.delete(key))
    .then(() => (again ? save(scope, engagementId, field, onRefused, onSaved) : undefined));
  running.set(key, done);
  return done;
}

/** The typed fields' versions as the page shows them: what an Accept or Review says it saw. */
export function shownVersions(scope: string): Record<string, number> {
  return Object.fromEntries(
    [...held].filter(([key, field]) => key.startsWith(`${scope}|`) && field.saved).map(([key, field]) => [key.slice(scope.length + 1), field.saved!.version])
  );
}

/** Someone else saved these since the page showed them: both texts are shown, as when two people type. */
export function changedSinceShown(scope: string, ids: FieldId[], fields: FindingsField[]): void {
  for (const theirs of fields.filter((f) => ids.includes(f.field))) {
    const key = keyOf(scope, theirs.field);
    const now = held.get(key) ?? {};
    // An older read never replaces a newer save.
    if (now.saved && now.saved.version > theirs.version) continue;
    if (now.draft) {
      // Typed since: saving it finds the change by itself. A conflict already open takes their latest.
      if (now.draft.theirs) put(key, { ...now, saved: theirs });
      continue;
    }
    const draft = { value: now.saved?.value ?? "", base: now.saved?.version ?? 0, saving: false, problem: null, theirs, untyped: true };
    put(key, { saved: theirs, draft });
  }
}

/** The person's answer where both changed: their own text goes over the other's, or the other's is kept. */
export function settleConflict(scope: string, field: FieldId, keep: "mine" | "theirs"): void {
  const key = keyOf(scope, field);
  const now = held.get(key);
  const theirs = now?.draft?.theirs;
  if (!now?.draft || !theirs) return;
  put(key, keep === "theirs" ? { saved: theirs } : { saved: theirs, draft: { ...now.draft, base: theirs.version, theirs: null, problem: null, unanswered: [], untyped: false } });
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};
const NOTHING: FieldHeld = {};

export function useField(scope: string, field: FieldId): FieldHeld {
  return useSyncExternalStore(
    subscribe,
    () => held.get(keyOf(scope, field)) ?? NOTHING,
    () => NOTHING
  );
}

/** The fields of one engagement with something unsaved, for leaving the page. */
export function waitingFields(scope: string): FieldId[] {
  return [...held].filter(([key, field]) => key.startsWith(`${scope}|`) && field.draft).map(([key]) => key.slice(scope.length + 1) as FieldId);
}
