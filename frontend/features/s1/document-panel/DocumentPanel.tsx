"use client";

import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";

import { ContainerStateSurface } from "../components/ContainerStateSurface";
import { openerOf } from "../components/Dialog";
import { IconChevronLeft, IconChevronRight, IconClose } from "../components/icons";
import type { ReviewValue } from "../types/review";
import type { SourceFile } from "./DocumentSource";
import { recordNumbers, recordsByLine, recordsLabel, type DocumentLine } from "./lines";
import { UnsavedDialog, type LeaveGuard } from "./leave";
import type { NoteSources } from "./notes";
import { getRecord, recordMessage, type RecordAnswer } from "./recordClient";
import { readingsOfRecord } from "./recordForm";
import { RecordReview } from "./RecordReview";
import { useDocumentRecord } from "./useDocumentRecord";

export type { LeaveGuard } from "./leave";

/**
 * The document view: a panel from the right over about two thirds of the screen, with the tree still in view and in use
 * on the left (Claire's "document review" sheet, rows 3 to 8). It is not modal. Another document opens in this same panel.
 */
export function DocumentPanel({ title, documentId, onClose, walk, children }: {
  title: string;
  documentId: string;
  onClose: () => void;
  /** PRO-181: the documents before and after this one in the list it was opened from; null: this is that end. Without
   *  it (opened from no list) there are no buttons. */
  walk?: { previous: (() => void) | null; next: (() => void) | null };
  children: ReactNode;
}) {
  const panel = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const close = useRef(onClose);
  const titleId = useId();
  useEffect(() => {
    close.current = onClose;
  });

  // Focus moves in with each document, and back to what opened the last one when the panel closes.
  useEffect(() => {
    const { element, menuTrigger, row } = openerOf();
    if (element && element !== document.body && !panel.current?.contains(element)) opener.current = menuTrigger ?? element ?? row;
    // Stepping through documents keeps focus on the button used, unless it has just reached its end.
    if (!document.activeElement?.matches(".s1-dp-walk button:enabled")) heading.current?.focus({ preventScroll: true });
  }, [documentId]);
  useEffect(
    () => () => {
      const back = opener.current;
      setTimeout(() => {
        // Only when nothing else took it (the screen changed, or the panel is on again).
        if (back?.isConnected && (!document.activeElement || document.activeElement === document.body)) back.focus();
      });
    },
    []
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // A menu, a list or a window that is open takes Escape first.
      if (e.key !== "Escape" || e.defaultPrevented || document.querySelector('[role="dialog"][aria-modal="true"], .s1-dd__panel, .s1-menu__panel--float')) return;
      e.preventDefault(); // the panel under this one stays
      close.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <section ref={panel} className="s1-dp" role="dialog" aria-modal="false" aria-labelledby={titleId}>
      <header className="s1-dp-head">
        {walk ? (
          <div className="s1-dp-walk" role="group" aria-label="Documents">
            <button className="s1-button s1-button--icon" type="button" aria-label="Previous document" disabled={!walk.previous} onClick={() => walk.previous?.()}>
              <IconChevronLeft size={16} aria-hidden />
            </button>
            <button className="s1-button s1-button--icon" type="button" aria-label="Next document" disabled={!walk.next} onClick={() => walk.next?.()}>
              <IconChevronRight size={16} aria-hidden />
            </button>
          </div>
        ) : null}
        <h2 id={titleId} ref={heading} tabIndex={-1} title={title}>
          {title}
        </h2>
        <button className="s1-button s1-button--icon" type="button" aria-label="Close document view" onClick={onClose}>
          <IconClose size={16} aria-hidden />
        </button>
      </header>
      {children}
    </section>
  );
}

/**
 * What the panel shows for one document of the Supporting evidence tree: its record, or, for a type that has no record
 * yet, today's review of its values one by one (`fieldReview`).
 *
 * A document on several calculation lines shows one line's values at a time (the sheet's Block 3, "shows only that line's
 * values"): the line it was opened from. Where the document's records are of several lines, fuels or facilities, its record
 * is the first record's own values, so the others are reviewed one by one beside it.
 */
export function DocumentReview({
  engagementId,
  file,
  readings,
  revision,
  valueId,
  readOnly,
  lines,
  openedFrom,
  fieldReview,
  notes,
  onAddToRequest,
  onGuard,
  onChanged,
  onLeft,
  onSending,
  onError,
}: {
  engagementId: string;
  file: SourceFile;
  readings: ReviewValue[];
  revision: string;
  valueId?: string;
  readOnly?: boolean;
  /** The calculation lines the document is on. */
  lines: DocumentLine[];
  /** The line it was opened from. */
  openedFrom?: string;
  /** Today's review of the values one by one; `line`: only this calculation line's records. `onGuard`: its say before it
   *  goes away. */
  fieldReview: (line: { label?: string; records: number[] } | null, onGuard: (guard: LeaveGuard | null) => void) => ReactNode;
  /** What the notes on the record need besides the readings. */
  notes?: NoteSources;
  onAddToRequest?: () => void;
  onGuard: (guard: LeaveGuard | null) => void;
  onChanged?: (what: "saved" | "accepted") => void;
  onLeft?: Parameters<typeof useDocumentRecord>[0]["onLeft"];
  onSending?: Parameters<typeof useDocumentRecord>[0]["onSending"];
  onError?: (error: unknown) => boolean;
}) {
  // What the reviewer picked here, until the document opens at another value.
  const [picked, setPicked] = useState<{ valueId?: string; line?: string; rest?: boolean }>({});
  const pick = picked.valueId === valueId ? picked : {};
  const [held, setHeld] = useState<{ documentId: string; byLine: Map<string, number[]> | null; problem: string | null } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const guard = useRef<LeaveGuard | null>(null);
  const setGuard = useCallback(
    (next: LeaveGuard | null) => {
      guard.current = next;
      onGuard(next);
    },
    [onGuard]
  );

  // The read this type turned out to have no record for: its values are then all reviewed one by one.
  const [recordless, setRecordless] = useState<string | null>(null);
  const hasRecord = recordless !== revision;
  const onRecordless = useCallback(() => setRecordless(revision), [revision]);

  // The document's records its record does not hold, as the server says: they are reviewed one by one beside it.
  // Those in Block 1, of a document split between places, show nowhere here.
  const [rest, setRest] = useState<{ revision: string; others: number[] } | null>(null);
  const onOthers = useCallback(
    ({ other_records: others }: RecordAnswer) =>
      setRest((cur) => (cur?.revision === revision && cur.others.join() === others.join() ? cur : { revision, others })),
    [revision]
  );
  const records = useMemo(() => recordNumbers(readings), [readings]);
  const others = useMemo(() => (hasRecord ? rest?.others ?? [] : records), [hasRecord, rest, records]);
  const asking = hasRecord && records.length > 1 && !rest;
  const several = lines.length > 1 && records.length > 1 && others.length > 0;
  const own = useMemo(() => (hasRecord ? records.filter((n) => !others.includes(n)) : []), [hasRecord, records, others]);

  const known = held?.documentId === file.documentId ? held : null;
  const at = readings.find((v) => v.id === valueId)?.recordIndex;
  const line = several
    ? lines.find((l) => l.key === (pick.line ?? openedFrom)) ?? (at == null ? undefined : lines.find((l) => known?.byLine?.get(l.key)?.includes(at))) ?? lines[0]
    : null;

  useEffect(() => {
    if (!several) return;
    let live = true;
    const { documentId } = file;
    recordsByLine(engagementId, documentId, lines, records)
      .then((byLine) => live && setHeld({ documentId, byLine, problem: null }))
      .catch((error: unknown) => live && !onError?.(error) && setHeld({ documentId, byLine: null, problem: recordMessage(error) }));
    return () => {
      live = false;
    };
    // Asked for when the document, its places or its read change; onError is a new function on every render of the app.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [engagementId, file.documentId, several, lines.map((l) => l.key).join("|"), records.join("|"), revision, attempt]);

  // Read again while the other records are on the screen: which they are is asked for again.
  const stale = hasRecord && rest !== null && rest.revision !== revision;
  useEffect(() => {
    if (!stale) return;
    let live = true;
    getRecord(engagementId, file.documentId)
      .then((answer) => live && onOthers(answer))
      .catch((error: unknown) => void (live && onError?.(error)));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stale, engagementId, file.documentId, onOthers]);

  const record = (
    <RecordBody
      key={file.documentId}
      {...{ engagementId, file, revision, valueId, readOnly, notes, onAddToRequest, onChanged, onLeft, onSending, onError }}
      readings={readings}
      onGuard={setGuard}
      onOthers={onOthers}
      onRecordless={onRecordless}
    />
  );
  // In the same place as below, so the record stays open, with what is typed, when the document turns out to hold more.
  if (hasRecord && (asking || !others.length)) return <>{null}{record}</>;
  if (!hasRecord && !several) return <Values line={null} draw={fieldReview} onGuard={setGuard} />;

  const mine = several ? known?.byLine?.get(line!.key) ?? [] : records;
  const onRecord = mine.filter((n) => own.includes(n));
  const restHere = mine.filter((n) => !own.includes(n));
  const both = hasRecord && onRecord.length > 0 && restHere.length > 0;
  const showRest = !onRecord.length || (both && (pick.rest ?? (at != null && restHere.includes(at))));
  /** Shows something else of the document, once what is typed is saved. */
  const choose = async (next: { line?: string; rest?: boolean }) => {
    if (await (guard.current?.ask() ?? Promise.resolve(true))) setPicked({ valueId, ...next });
  };
  return (
    <>
      {/* Opened from a line, only that line shows. Opened from elsewhere, the lines are named to choose from. */}
      <div className="s1-dp-lines">
        {!line ? null : openedFrom && lines.some((l) => l.key === openedFrom) ? (
          <span className="s1-dp-lines__one">{line.label}</span>
        ) : (
          <div className="s1-dp-lines__pick" role="group" aria-label="Calculation line">
            {lines.map((l) => (
              <button
                key={l.key}
                type="button"
                className={`s1-ws-factab${l.key === line.key ? " is-on" : ""}`}
                aria-pressed={l.key === line.key}
                onClick={() => (l.key === line.key ? undefined : void choose({ line: l.key }))}
              >
                {l.label}
              </button>
            ))}
          </div>
        )}
        {both ? (
          <div className="s1-dp-lines__pick" role="group" aria-label="Records on this document">
            {[false, true].map((one) => (
              <button
                key={String(one)}
                type="button"
                className={`s1-ws-factab${one === showRest ? " is-on" : ""}`}
                aria-pressed={one === showRest}
                onClick={() => (one === showRest ? undefined : void choose({ line: pick.line, rest: one }))}
              >
                {recordsLabel(one ? restHere : onRecord)}
              </button>
            ))}
          </div>
        ) : null}
      </div>
      {several && !known ? (
        <ContainerStateSurface state="loading" label="Loading document" />
      ) : several && known?.problem ? (
        <p className="s1-field-error s1-dp-problem" role="alert">
          Couldn&apos;t open this line&apos;s values. {known.problem}{" "}
          <button className="s1-linklike" type="button" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </button>
        </p>
      ) : !mine.length ? (
        <Values line={null} draw={fieldReview} onGuard={setGuard} />
      ) : showRest ? (
        <Values line={{ label: line?.label, records: restHere }} draw={fieldReview} onGuard={setGuard} />
      ) : (
        record
      )}
    </>
  );
}

/** Today's review of the values one by one, in the panel. */
function Values({ line, draw, onGuard }: {
  line: { label?: string; records: number[] } | null;
  draw: Parameters<typeof DocumentReview>[0]["fieldReview"];
  onGuard: (guard: LeaveGuard | null) => void;
}) {
  return draw(line, onGuard);
}

function RecordBody({
  engagementId,
  file,
  readings,
  revision,
  valueId,
  readOnly,
  notes,
  onAddToRequest,
  onGuard,
  onChanged,
  onLeft,
  onSending,
  onError,
  onRecordless,
  onOthers,
}: {
  engagementId: string;
  file: SourceFile;
  readings: ReviewValue[];
  revision: string;
  valueId?: string;
  readOnly?: boolean;
  notes?: NoteSources;
  onAddToRequest?: () => void;
  onGuard: (guard: LeaveGuard | null) => void;
  onChanged?: (what: "saved" | "accepted") => void;
  onLeft?: Parameters<typeof useDocumentRecord>[0]["onLeft"];
  onSending?: Parameters<typeof useDocumentRecord>[0]["onSending"];
  onError?: (error: unknown) => boolean;
  onRecordless: () => void;
  /** The document's records its record does not hold. */
  onOthers: (answer: RecordAnswer) => void;
}) {
  const state = useDocumentRecord({ engagementId, documentId: file.documentId, readings, revision, onChanged, onLeft, onSending, onError });
  const { dirty, flush, discard } = state;
  const { answer } = state;
  const mine = useMemo(() => readingsOfRecord(readings, answer), [readings, answer]);
  useEffect(() => {
    if (answer) onOthers(answer);
  }, [answer, onOthers]);
  // The reviewer is leaving with edits that could not be saved: they decide.
  const [leaving, setLeaving] = useState<{ answer: (go: boolean) => void } | null>(null);
  useEffect(() => {
    onGuard({
      ask: async () => {
        if (!dirty || (await flush())) return true;
        return new Promise<boolean>((resolve) => setLeaving({ answer: resolve }));
      },
      unsaved: () => dirty,
    });
    return () => onGuard(null);
  }, [dirty, flush, onGuard]);

  const none = state.status === "no_record" || state.status === "not_read";
  useEffect(() => {
    if (none) onRecordless();
  }, [none, onRecordless]);

  if (none) return null;
  return (
    <>
      <RecordReview file={file} state={state} readings={mine} valueId={valueId} readOnly={readOnly} notes={notes} onAddToRequest={onAddToRequest} />
      {leaving ? (
        <UnsavedDialog
          why={state.invalidText ?? state.saveProblem ?? "The record changed before your changes were saved."}
          onAnswer={(leave) => {
            if (leave) discard();
            leaving.answer(leave);
            setLeaving(null);
          }}
        />
      ) : null}
    </>
  );
}
