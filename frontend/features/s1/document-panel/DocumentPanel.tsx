"use client";

import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";

import { ContainerStateSurface } from "../components/ContainerStateSurface";
import { Dialog, openerOf } from "../components/Dialog";
import { IconClose } from "../components/icons";
import type { ReviewValue } from "../types/review";
import type { SourceFile } from "./DocumentSource";
import { isMixed, recordNumbers, recordsByLine, recordsLabel, type DocumentLine } from "./lines";
import type { NoteSources } from "./notes";
import { recordMessage } from "./recordClient";
import { RecordReview } from "./RecordReview";
import { useDocumentRecord } from "./useDocumentRecord";

/** Asked before the document goes away: false keeps it open (its edits could not be saved and the reviewer stays). */
export type LeaveGuard = () => Promise<boolean>;

/**
 * The document view: a panel from the right over about two thirds of the screen, with the tree still in view and in use
 * on the left (Claire's "document review" sheet, rows 3 to 8). It is not modal. Another document opens in this same panel.
 */
export function DocumentPanel({ title, documentId, onClose, children }: { title: string; documentId: string; onClose: () => void; children: ReactNode }) {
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
    heading.current?.focus({ preventScroll: true });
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
      close.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <section ref={panel} className="s1-dp" role="dialog" aria-modal="false" aria-labelledby={titleId}>
      <header className="s1-dp-head">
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
  onLost,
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
  /** Today's review of the values one by one; `line`: only this calculation line's records. */
  fieldReview: (line: { label?: string; records: number[] } | null) => ReactNode;
  /** What the notes on the record need besides the readings. */
  notes?: NoteSources;
  onAddToRequest?: () => void;
  onGuard: (guard: LeaveGuard | null) => void;
  onChanged?: (what: "saved" | "accepted") => void;
  onLost?: (message: string) => void;
  onError?: (error: unknown) => boolean;
}) {
  const records = useMemo(() => recordNumbers(readings), [readings]);
  const several = lines.length > 1 && records.length > 1;
  // The record then is the first record's own values; the others are reviewed one by one.
  const firstOnly = useMemo(() => several || (records.length > 1 && isMixed(readings)), [several, records, readings]);
  const [first] = records;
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

  const record = (
    <RecordBody
      key={file.documentId}
      {...{ engagementId, file, revision, valueId, readOnly, notes, onAddToRequest, onChanged, onLost, onError }}
      readings={firstOnly ? readings.filter((v) => v.recordIndex == null || v.recordIndex === first) : readings}
      onGuard={setGuard}
      onRecordless={onRecordless}
    />
  );
  if (!firstOnly || !(hasRecord || several)) return hasRecord ? record : fieldReview(null);

  const mine = several ? known?.byLine?.get(line!.key) ?? [] : records;
  const others = mine.filter((n) => n !== first);
  const both = hasRecord && mine.includes(first) && others.length > 0;
  const showRest = !hasRecord || !mine.includes(first) || (both && (pick.rest ?? (at != null && at !== first)));
  /** Shows something else of the document, once what is typed is saved. */
  const choose = async (next: { line?: string; rest?: boolean }) => {
    if (await (guard.current?.() ?? Promise.resolve(true))) setPicked({ valueId, ...next });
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
            {[false, true].map((rest) => (
              <button
                key={String(rest)}
                type="button"
                className={`s1-ws-factab${rest === showRest ? " is-on" : ""}`}
                aria-pressed={rest === showRest}
                onClick={() => (rest === showRest ? undefined : void choose({ line: pick.line, rest }))}
              >
                {recordsLabel(rest ? others : [first])}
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
        fieldReview(null)
      ) : showRest ? (
        fieldReview({ label: line?.label, records: hasRecord ? others : mine })
      ) : (
        record
      )}
    </>
  );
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
  onLost,
  onError,
  onRecordless,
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
  onLost?: (message: string) => void;
  onError?: (error: unknown) => boolean;
  onRecordless: () => void;
}) {
  const state = useDocumentRecord({ engagementId, documentId: file.documentId, readings, revision, onChanged, onLost, onError });
  const { dirty, flush, discard } = state;
  // The reviewer is leaving with edits that could not be saved: they decide.
  const [leaving, setLeaving] = useState<{ answer: (go: boolean) => void } | null>(null);
  useEffect(() => {
    onGuard(async () => {
      if (!dirty || (await flush())) return true;
      return new Promise<boolean>((resolve) => setLeaving({ answer: resolve }));
    });
    return () => onGuard(null);
  }, [dirty, flush, onGuard]);
  const settle = (go: boolean) => {
    leaving?.answer(go);
    setLeaving(null);
  };

  const none = state.status === "no_record" || state.status === "not_read";
  useEffect(() => {
    if (none) onRecordless();
  }, [none, onRecordless]);

  if (none) return null;
  return (
    <>
      <RecordReview file={file} state={state} readings={readings} valueId={valueId} readOnly={readOnly} notes={notes} onAddToRequest={onAddToRequest} />
      {leaving ? (
        <Dialog title="Your changes aren't saved" onClose={() => settle(false)}>
          <p className="s1-modal__note">{state.saveProblem ?? state.invalid.values().next().value ?? "The record changed before your changes were saved."}</p>
          <div className="s1-modal__actions">
            <button className="s1-button" type="button" onClick={() => settle(false)}>
              Go back
            </button>
            <button
              className="s1-button"
              type="button"
              onClick={() => {
                discard();
                settle(true);
              }}
            >
              Close without saving
            </button>
          </div>
        </Dialog>
      ) : null}
    </>
  );
}
