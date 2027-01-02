"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import type { ReviewValue } from "../types/review";
import { ACCEPT_AGAIN, CHANGED_ACCEPT_AGAIN, OPEN_TO_CHECK, noAnswerCame, type AfterLeaving } from "./afterLeaving";
import { keepingCaret } from "./caret";
import {
  acceptRecord, getRecord, hasNoRecord, isNotRead, isOutOfDate, missingFields, putRecord, recordMessage, undoAcceptRecord, undoValueAccepts,
  type RecordAnswer,
} from "./recordClient";
import { changedParts, creditsOf, emptyRequired, invalidFields, invalidWords, mergeForms, partLabel, partText, readingsOfRecord, sameForm, toForm, toRecord, turnedLike, withoutBox, type RecordForm } from "./recordForm";

/**
 * One document's record while it is open: the boxes, undo and redo, saving, and Accept.
 *
 * Nothing typed is dropped without the reviewer choosing it:
 * - edits save by themselves shortly after typing stops, one save at a time, and stay in the boxes until one succeeds;
 * - the record is read again before each save and Accept, so a colleague's change is never written over unseen: what only
 *   one side changed is put together, and where both changed the same field (or the record was accepted meanwhile) the
 *   reviewer chooses;
 * - edits still unsaved when the panel goes away (Back in the browser) are saved then, and kept for the next time the
 *   document opens if that fails.
 */

const SAVE_AFTER_MS = 700;
const HISTORY = 100;

export interface RecordChange {
  /** The part of the record that changed. */
  key: string;
  label: string;
  /** What the record holds now. */
  now: string;
}

export type RecordNotice =
  /** The document's values changed; the record shows them now. */
  | { kind: "changed"; changes: RecordChange[] }
  /** The reviewer's unsaved edits meet a change of someone else's: they choose. */
  | { kind: "conflict"; changes: RecordChange[]; acceptedBy: { by: string; initials?: string; at: string } | null };

interface Model {
  status: "loading" | "ready" | "no_record" | "not_read" | "failed";
  message: string | null;
  answer: RecordAnswer | null;
  /** The answer's record, as the boxes show it. */
  base: RecordForm | null;
  form: RecordForm | null;
  past: RecordForm[];
  future: RecordForm[];
  /** The field the last edit was in: typing on in it is one step of Undo. */
  lastEdit: string | null;
  showMissing: boolean;
  /** The empty fields the server named when it refused, until the next edit. */
  refused: string[];
  notice: RecordNotice | null;
  /** The record as it is on the server while the reviewer chooses (notice "conflict"). */
  waiting: RecordAnswer | null;
  save: "idle" | "saving" | "failed";
  saveProblem: string | null;
  acting: boolean;
  actProblem: string | null;
}

const emptyField = (names: string[]) => (names.length ? `A required field is empty: ${names.join(", ")}.` : "A required field is empty.");
const UNREADABLE_UNIT = "The calculation can't read this unit. Correct the unit first.";
/** Whether a field the server refused is a unit box that holds text: not empty, but a unit nobody can read. */
const unreadUnit = (form: RecordForm, key: string) =>
  Boolean((key === "quantity.unit" ? form.quantity.unit : key === "quantity_second.unit" ? form.second?.unit
    : form.others.find((o) => key === `other_values.${o.id}.unit`)?.unit)?.trim());

const START: Model = {
  status: "loading", message: null, answer: null, base: null, form: null, past: [], future: [], lastEdit: null, showMissing: false, refused: [],
  notice: null, waiting: null, save: "idle", saveProblem: null, acting: false, actProblem: null,
};

/** Edits a failed save left behind when the panel closed, by document: put back when it opens again. */
const kept = new Map<string, { answer: RecordAnswer; form: RecordForm }>();
export const clearKeptEdits = () => kept.clear();

/** Every form held (the boxes, what was saved, the Undo and Redo steps) in the answer's order of the two quantities. The
 *  server can swap them on any answer (what counts changed), and a figure must stay with the quantity it was typed on. */
function inTheAnswersOrder(model: Model): Model {
  if (!model.answer) return model;
  const order = { secondInMain: model.answer.second_in_main };
  const turn = (form: RecordForm) => turnedLike(form, order);
  return {
    ...model,
    // the box last typed in can hold the other quantity now: the next keystroke is its own Undo step
    ...(model.form && Boolean(model.form.secondInMain) !== Boolean(order.secondInMain) ? { lastEdit: null } : {}),
    base: model.base && turn(model.base),
    form: model.form && turn(model.form),
    past: model.past.map(turn),
    future: model.future.map(turn),
  };
}

/** What a colleague changed, with what they changed before that the reviewer has not dismissed: the latest of each field. */
const together = (earlier: RecordNotice | null, changes: RecordChange[]): RecordChange[] =>
  earlier?.kind === "changed" ? [...earlier.changes.filter((c) => !changes.some((n) => n.key === c.key)), ...changes] : changes;

/** The order of the keys is the database's, and differs between a save's answer and a read. */
const inOrder = (_key: string, value: unknown) =>
  value && typeof value === "object" && !Array.isArray(value) ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => (a < b ? -1 : 1))) : value;
const sameAnswer = (a: RecordAnswer, b: RecordAnswer) =>
  a.version === b.version && JSON.stringify([a.record, a.accepted, a.other_records, a.quantity_gap], inOrder) === JSON.stringify([b.record, b.accepted, b.other_records, b.quantity_gap], inOrder);

const isDirty = ({ form, base }: Model) => Boolean(form && base && !sameForm(form, base));

/** Undo steps made on the old figures would bring them back, so a change from outside clears them. */
const NO_HISTORY = { past: [], future: [], lastEdit: null } satisfies Partial<Model>;

function changesOf(before: RecordForm, after: RecordForm, answer: RecordAnswer, only?: string[]): RecordChange[] {
  return (only ?? changedParts(before, after)).map((key) => ({
    key,
    // Level 2 has no name on the screen but what it held: "Natural gas is now Propane".
    label: partLabel(key, key !== "fuel" && partText(key, after) ? after : before, answer.fields),
    now: partText(key, after),
  }));
}

export interface DocumentRecordState {
  status: Model["status"];
  message: string | null;
  answer: RecordAnswer | null;
  form: RecordForm | null;
  accepted: { by: string; initials?: string; at: string } | null;
  canUndoAccept: boolean;
  canUndo: boolean;
  canRedo: boolean;
  dirty: boolean;
  save: Model["save"];
  saveProblem: string | null;
  acting: boolean;
  actProblem: string | null;
  notice: RecordNotice | null;
  /** Required fields that are empty, once an Accept was refused for them. */
  missing: ReadonlySet<string>;
  invalid: ReadonlyMap<string, string>;
  /** The field that keeps the record from being saved, by name, with what it takes. */
  invalidText: string | null;
  /** Changes the record. `key`: the field being typed in, so typing on is one step of Undo. */
  change: (update: (form: RecordForm) => RecordForm, key?: string) => void;
  undo: () => void;
  redo: () => void;
  /** Saves what is unsaved; false when it could not be. */
  flush: () => Promise<boolean>;
  accept: () => Promise<void>;
  undoAccept: () => Promise<void>;
  keepMine: () => void;
  takeTheirs: () => void;
  dismissNotice: () => void;
  /** Forgets the unsaved edits (the reviewer closes without saving). */
  discard: () => void;
  reload: () => void;
}

export function useDocumentRecord({
  engagementId,
  documentId,
  readings,
  revision,
  onChanged,
  onLeft,
  onSending,
  onError,
}: {
  engagementId: string;
  documentId: string;
  /** The values read from the document, for how it prints its quantities. */
  readings: ReviewValue[];
  /** Changes when the document is read again: the record is asked for again. */
  revision: string;
  /** The record was saved, or its Accept was made or taken back, on the server. */
  onChanged?: (what: "saved" | "accepted") => void;
  /** The panel is gone, and something it sent (its last edits, an Accept or its Undo) did not end well. Edits that could
   *  not be saved are kept for when the document opens again. */
  onLeft?: (what: AfterLeaving, why?: string) => void;
  /** An Accept, an Undo accept or the last save of a panel that is going away, until it is answered. */
  onSending?: (call: Promise<unknown>) => void;
  /** Gives the app a chance to handle an ended session; true when it did. */
  onError?: (error: unknown) => boolean;
}): DocumentRecordState {
  const [m, setM] = useState<Model>(START);
  // The same model, for the calls on their way: they read what is in the boxes now, not when they started.
  const model = useRef<Model>(START);
  const live = useRef(true);
  // The session ended: its page says the edits are lost, and nothing of them is kept.
  const ended = useRef(false);
  const outside = useRef({ readings, onChanged, onLeft, onSending, onError });
  useEffect(() => {
    outside.current = { readings, onChanged, onLeft, onSending, onError };
  });
  // A save got no answer: until the record is read again, nobody knows whether the server has it.
  const unsure = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // One call at a time: a save never overtakes the one before it, and Accept waits for both.
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  // The next save by itself, for a save that ends with more typed meanwhile.
  const next = useRef<() => void>(() => undefined);
  const keptKey = `${engagementId}|${documentId}`;

  const set = useCallback((next: Partial<Model>) => {
    const form = model.current.form;
    model.current = inTheAnswersOrder({ ...model.current, ...next });
    const turned = Boolean(form && model.current.form) && Boolean(form?.secondInMain) !== Boolean(model.current.form?.secondInMain);
    if (!live.current) return;
    if (turned) keepingCaret(() => setM(model.current));
    else setM(model.current);
  }, []);
  const formOf = useCallback((answer: RecordAnswer) => toForm(answer.record, readingsOfRecord(outside.current.readings, answer), answer.second_in_main, answer.printed), []);
  const invalidIn = useCallback(
    (form: RecordForm, answer: RecordAnswer) => invalidFields(form, creditsOf(answer.record, readingsOfRecord(outside.current.readings, answer))),
    []
  );
  const inTurn = useCallback(<T,>(run: () => Promise<T>): Promise<T> => {
    const mine = queue.current.then(run, run);
    queue.current = mine.catch(() => undefined);
    return mine;
  }, []);

  /** The record is accepted, with the figures in `saw`. */
  const acceptedAsSeen = useCallback(
    (saw: RecordForm, now: RecordAnswer): boolean => {
      if (!now.accepted) return false;
      const read = readingsOfRecord(outside.current.readings, now);
      saw = turnedLike(saw, { secondInMain: now.second_in_main });
      // Both written the server's way: "1,300" typed is the 1300 it keeps.
      return sameForm(toForm(toRecord(saw, now.fields, read, now.printed), read, now.second_in_main, now.printed), toForm(now.record, read, now.second_in_main, now.printed));
    },
    []
  );

  /** The record as the server has it now, laid under the reviewer's edits. False when they have to choose. */
  const takeIn = useCallback(
    (fresh: RecordAnswer): boolean => {
      const { answer, base, form } = model.current;
      const theirs = formOf(fresh);
      if (!answer || !base || !form) {
        set({ answer: fresh, base: theirs, form: theirs });
        return true;
      }
      const before = formOf(answer);
      const changes = changesOf(before, theirs, fresh);
      const merged = mergeForms(base, form, before, theirs);
      const acceptedMeanwhile = fresh.accepted && fresh.accepted.at !== answer.accepted?.at ? fresh.accepted : null;
      if (isDirty(model.current) && (merged.conflicts.length || acceptedMeanwhile)) {
        set({ waiting: fresh, notice: { kind: "conflict", changes: changesOf(before, theirs, fresh, merged.conflicts), acceptedBy: acceptedMeanwhile } });
        return false;
      }
      set({
        answer: fresh,
        base: mergeForms(base, base, before, theirs).form,
        form: merged.form,
        waiting: null,
        // Nothing that shows moved this time: what was said before still stands until it is dismissed.
        ...(changes.length ? { notice: { kind: "changed", changes: together(model.current.notice, changes) } } : model.current.notice?.kind === "conflict" ? { notice: null } : {}),
        ...(changes.length ? NO_HISTORY : {}),
      });
      return true;
    },
    [formOf, set]
  );

  /** `whole`: goes on until what is typed meanwhile is saved too (Accept, closing). A save by itself leaves that to the next one. */
  const saveNow = useCallback(async (whole: boolean): Promise<boolean> => {
    // Rounds in which the record changed on the server; the reviewer's own typing never uses them up.
    for (let round = 0; round < 5; ) {
      const { form, answer, waiting } = model.current;
      if (!form || !answer || !isDirty(model.current)) {
        set({ save: "idle", saveProblem: null });
        return true;
      }
      // The reviewer is choosing, or a field holds something that cannot be saved: it stays in the boxes.
      if (waiting || invalidIn(form, answer).size) {
        set({ save: "failed", saveProblem: null });
        return false;
      }
      set({ save: "saving", saveProblem: null });
      try {
        const fresh = await getRecord(engagementId, documentId);
        unsure.current = false;
        if (!sameAnswer(fresh, answer)) {
          takeIn(fresh);
          round += 1;
          continue;
        }
        const saved = await putRecord(engagementId, documentId, toRecord(form, answer.fields, readingsOfRecord(outside.current.readings, answer), answer.printed), answer.version);
        set({ answer: saved, base: form });
        // An edit of an accepted record un-accepted it: the document's counts move.
        outside.current.onChanged?.(answer.accepted ? "accepted" : "saved");
        if (!whole && isDirty(model.current)) {
          set({ save: "idle" });
          next.current();
          return false;
        }
      } catch (error) {
        if (isOutOfDate(error)) {
          round += 1; // changed between the two calls: read it again
          continue;
        }
        if (outside.current.onError?.(error)) {
          ended.current = true;
          return false;
        }
        if (noAnswerCame(error)) unsure.current = true;
        set({ save: "failed", saveProblem: recordMessage(error) });
        return false;
      }
    }
    set({ save: "failed", saveProblem: "Try again." });
    return false;
  }, [documentId, engagementId, invalidIn, set, takeIn]);

  const flush = useCallback((): Promise<boolean> => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    return inTurn(() => saveNow(true));
  }, [inTurn, saveNow]);

  const later = useCallback(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      timer.current = null;
      void inTurn(() => saveNow(false));
    }, SAVE_AFTER_MS);
  }, [inTurn, saveNow]);
  useEffect(() => {
    next.current = later;
  }, [later]);

  const load = useCallback(
    () =>
      inTurn(async () => {
        try {
          const fresh = await getRecord(engagementId, documentId);
          const left = kept.get(keptKey);
          if (left && !model.current.form) {
            kept.delete(keptKey);
            // As it was left, then the record as it is now under it.
            set({ answer: left.answer, base: formOf(left.answer), form: left.form });
          }
          if (!model.current.answer || !sameAnswer(fresh, model.current.answer)) takeIn(fresh);
          set({ status: "ready", message: null });
          if (isDirty(model.current) && !model.current.waiting) later();
        } catch (error) {
          if (outside.current.onError?.(error)) return;
          if (hasNoRecord(error)) set({ status: "no_record", message: null });
          // A record already open stays as it is when reading it again fails: the next save says so.
          else if (model.current.form) set({ status: "ready" });
          else if (isNotRead(error)) set({ status: "not_read", message: null });
          else set({ status: "failed", message: recordMessage(error) });
        }
      }),
    [documentId, engagementId, formOf, inTurn, keptKey, later, set, takeIn]
  );

  // Asked for when the document opens and when it is read again; the reviewer's edits stay on top.
  useEffect(() => {
    void load();
  }, [load, revision]);

  // Back in this window: a colleague may have saved or accepted meanwhile.
  useEffect(() => {
    const back = () => {
      if (document.visibilityState === "visible" && model.current.status === "ready" && !model.current.waiting) void load();
    };
    document.addEventListener("visibilitychange", back);
    return () => document.removeEventListener("visibilitychange", back);
  }, [load]);

  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (isDirty(model.current)) e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);

  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
      if (timer.current) clearTimeout(timer.current);
      if (!isDirty(model.current)) return;
      const last = flush().then((ok) => {
        const { answer, form, saveProblem, waiting } = model.current;
        // Saved, or on the screen again (React's development double run): nothing is left behind.
        if (ok || live.current || ended.current || !answer || !form) return;
        if (waiting && acceptedAsSeen(form, waiting)) return; // a colleague accepted the very same figures
        kept.set(keptKey, { answer, form });
        if (unsure.current) outside.current.onLeft?.("unsure");
        else outside.current.onLeft?.("notSaved", saveProblem ?? OPEN_TO_CHECK);
      });
      outside.current.onSending?.(last);
    };
  }, [acceptedAsSeen, flush, keptKey]);

  const change = useCallback(
    (update: (form: RecordForm) => RecordForm, key?: string) => {
      const { form, past, lastEdit } = model.current;
      if (!form) return;
      const next = update(form);
      if (next === form) return;
      const typingOn = key !== undefined && key === lastEdit;
      set({ form: next, past: typingOn ? past : [...past, form].slice(-HISTORY), future: [], lastEdit: key ?? null, refused: [], actProblem: null });
      later();
    },
    [later, set]
  );

  const step = useCallback(
    (back: boolean) => {
      const { form, past, future } = model.current;
      const target = back ? past[past.length - 1] : future[future.length - 1];
      if (!form || !target) return;
      set(
        back
          ? { form: target, past: past.slice(0, -1), future: [...future, form], lastEdit: null }
          : { form: target, future: future.slice(0, -1), past: [...past, form], lastEdit: null }
      );
      later();
    },
    [later, set]
  );

  /** Says that the Accept or its Undo was not made, when no panel is left to show it. */
  const refuse = useCallback((what: AfterLeaving, why?: string) => {
    if (!live.current) outside.current.onLeft?.(what, why);
  }, []);
  /** The same of an Accept. `saw`: the figures it was pressed on; `now`: the record as it is now. One that a colleague
   *  accepted meanwhile is accepted: nothing to say, unless it holds other figures. */
  const notAccepted = useCallback(
    (saw: RecordForm, now: RecordAnswer | null, why: string) => {
      if (!now?.accepted) refuse("notAccepted", why);
      else if (!acceptedAsSeen(saw, now)) refuse("changed");
    },
    [acceptedAsSeen, refuse]
  );

  const acceptNow = useCallback(async () => {
    const { form, answer, acting } = model.current;
    if (!form || !answer || acting) return;
    if (emptyRequired(form, answer.fields, answer.printed).length) {
      set({ showMissing: true });
      return;
    }
    // What was said before the click has been seen.
    const seen = model.current.notice;
    set({ acting: true, actProblem: null });
    // Never accept the quantities in boxes the reviewer has not seen them in: they show first.
    const turnedSince = () => Boolean(model.current.form?.secondInMain) !== Boolean(form.secondInMain);
    const showTurned = (now: RecordAnswer | null) => {
      if (model.current.notice === seen) set({ notice: { kind: "changed", changes: [] } });
      notAccepted(form, now, CHANGED_ACCEPT_AGAIN);
    };
    try {
      if (!(await flush())) {
        if (!ended.current) notAccepted(form, model.current.waiting, ACCEPT_AGAIN);
        return;
      }
      // Saving took in a change of someone else's: it shows first, and Accept is the reviewer's to press again.
      if (model.current.notice && model.current.notice !== seen) return notAccepted(form, model.current.answer, CHANGED_ACCEPT_AGAIN);
      if (turnedSince()) return showTurned(model.current.answer);
      await inTurn(async () => {
        const before = model.current.answer!;
        const fresh = await getRecord(engagementId, documentId);
        // Never accept figures the reviewer has not seen: they show first, and Accept is theirs to press again.
        if (!sameAnswer(fresh, before)) {
          takeIn(fresh);
          if ((model.current.notice && model.current.notice !== seen) || fresh.accepted) return notAccepted(form, fresh, CHANGED_ACCEPT_AGAIN);
          if (turnedSince()) return showTurned(fresh);
        }
        const done = await acceptRecord(engagementId, documentId, fresh.version);
        set({ answer: done, showMissing: false, notice: null });
        outside.current.onChanged?.("accepted");
      });
    } catch (error) {
      if (outside.current.onError?.(error)) return;
      const refused = missingFields(error);
      if (refused) {
        const empty = refused.filter((key) => !unreadUnit(form, key));
        const unseen = withoutBox(empty, form, answer.fields);
        const why = empty.length === refused.length ? null
          : [...(empty.length ? [emptyField(unseen)] : []), UNREADABLE_UNIT].join(" ");
        set({ showMissing: true, refused, actProblem: why ?? (unseen.length || !refused.length ? emptyField(unseen) : null) });
        refuse("notAccepted", why ?? emptyField([]));
      }
      else if (isOutOfDate(error)) {
        const fresh = await getRecord(engagementId, documentId).catch(() => null);
        if (fresh) takeIn(fresh);
        // Nothing the boxes show moved, yet the document did: say so all the same.
        if (!model.current.notice) set({ notice: { kind: "changed", changes: [] } });
        notAccepted(form, fresh, CHANGED_ACCEPT_AGAIN);
      } else {
        set({ actProblem: recordMessage(error) });
        if (noAnswerCame(error)) refuse("unsure");
        else refuse("notAccepted", recordMessage(error));
      }
    } finally {
      set({ acting: false });
    }
  }, [documentId, engagementId, flush, inTurn, notAccepted, refuse, set, takeIn]);

  const undoNow = useCallback(async () => {
    if (model.current.acting) return;
    set({ acting: true, actProblem: null });
    try {
      await inTurn(async () => {
        const { accepted_by_values: byValues, version } = model.current.answer!;
        takeIn(await (byValues ? undoValueAccepts : undoAcceptRecord)(engagementId, documentId, version));
        outside.current.onChanged?.("accepted");
      });
    } catch (error) {
      if (outside.current.onError?.(error)) return;
      // A newer Accept than the one on the screen: it shows first, and Undo is the reviewer's to press again.
      if (isOutOfDate(error)) {
        const fresh = await getRecord(engagementId, documentId).catch(() => null);
        if (fresh) takeIn(fresh);
        if (!model.current.notice) set({ notice: { kind: "changed", changes: [] } });
        refuse("notSaved", recordMessage(error));
        return;
      }
      set({ actProblem: recordMessage(error) });
      if (noAnswerCame(error)) refuse("unsure");
      else refuse("notSaved", recordMessage(error));
    } finally {
      set({ acting: false });
    }
  }, [documentId, engagementId, inTurn, refuse, set, takeIn]);

  const sent = useCallback((call: Promise<void>) => {
    outside.current.onSending?.(call);
    return call;
  }, []);
  const accept = useCallback(() => sent(acceptNow()), [acceptNow, sent]);
  const undoAccept = useCallback(() => sent(undoNow()), [sent, undoNow]);

  const choose = useCallback(
    (mine: boolean) => {
      const { answer, waiting, base, form, notice } = model.current;
      if (!answer || !waiting || !base || !form) return;
      const [before, theirs] = [formOf(answer), formOf(waiting)];
      const newBase = mergeForms(base, base, before, theirs).form;
      // What else changed there, beside the fields they chose between: it is on the record now, so it is said.
      const asked = notice?.kind === "conflict" ? notice.changes.map((c) => c.key) : [];
      const rest = changesOf(before, theirs, waiting).filter((c) => !asked.includes(c.key));
      set({
        answer: waiting,
        base: newBase,
        waiting: null,
        notice: rest.length ? { kind: "changed", changes: rest } : null,
        // The version not chosen stays one Undo away when it is the reviewer's own.
        ...(mine ? { form: mergeForms(base, form, before, theirs).form, ...NO_HISTORY } : { form: newBase, past: [form], future: [], lastEdit: null }),
      });
      void flush();
    },
    [flush, formOf, set]
  );

  const dirty = isDirty(m);
  const invalid = m.form && m.answer ? invalidFields(m.form, creditsOf(m.answer.record, readingsOfRecord(readings, m.answer))) : new Map<string, string>();
  return {
    status: m.status,
    message: m.message,
    answer: m.answer,
    form: m.form,
    // An edit un-accepts the record at once, before its save.
    accepted: dirty ? null : m.answer?.accepted ?? null,
    canUndoAccept: Boolean(m.answer?.can_undo_accept) && !dirty,
    canUndo: m.past.length > 0,
    canRedo: m.future.length > 0,
    dirty,
    save: m.save,
    saveProblem: m.saveProblem,
    acting: m.acting,
    actProblem: m.actProblem,
    notice: m.notice,
    missing: new Set(m.showMissing && m.form && m.answer ? [...emptyRequired(m.form, m.answer.fields, m.answer.printed), ...m.refused] : []),
    invalid,
    invalidText: m.form && m.answer ? invalidWords(invalid, m.form, m.answer.fields) : null,
    change,
    undo: useCallback(() => step(true), [step]),
    redo: useCallback(() => step(false), [step]),
    flush,
    accept,
    undoAccept,
    keepMine: useCallback(() => choose(true), [choose]),
    takeTheirs: useCallback(() => choose(false), [choose]),
    dismissNotice: useCallback(() => set({ notice: null }), [set]),
    discard: useCallback(() => {
      if (timer.current) clearTimeout(timer.current);
      set({ form: model.current.base, waiting: null, notice: null, ...NO_HISTORY });
    }, [set]),
    reload: useCallback(() => {
      set({ status: "loading", message: null });
      void load();
    }, [load, set]),
  };
}
