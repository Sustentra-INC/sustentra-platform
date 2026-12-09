"use client";

import { useState, type ReactNode } from "react";

/** The documents a data quality finding names (the server's `document_refs`). */
export interface FindingDocument {
  document_id: string;
  file_name: string;
}

/** How many findings show before the rest fold behind "Show all N". */
export const FINDINGS_SHOWN = 5;
/** How many document links a line shows; the rest are a "+N" with their names on hover. */
const DOCS_SHOWN = 2;

/**
 * One data quality finding on one line: its short label, the documents it names as compact
 * links (cut with an ellipsis, the whole name on hover), then the action. The server's full
 * sentence is kept behind "Details", never dropped. Without a `title` (an older backend) the
 * sentence is shown as it always was.
 */
export function FindingLine({
  title,
  message,
  documents,
  onOpenDocument,
  action,
  lead,
}: {
  title: string | undefined;
  message: string;
  documents: FindingDocument[] | undefined;
  onOpenDocument?: (documentId: string) => void;
  /** The one action of the row (a button or link). */
  action?: ReactNode;
  /** Marks the row before its label (a severity chip). */
  lead?: ReactNode;
}) {
  const [shown, setShown] = useState(false);
  if (!title) {
    return (
      <div className="s1-fl s1-fl--plain">
        {lead}
        <span className="s1-fl__message">{message}</span>
        {action ? <span className="s1-fl__actions">{action}</span> : null}
      </div>
    );
  }
  return (
    <div className="s1-fl">
      <div className="s1-fl__line">
        {lead}
        <span className="s1-fl__title">{title}</span>
        <span className="s1-fl__docs">
          {(documents ?? []).slice(0, DOCS_SHOWN).map((d) =>
            onOpenDocument ? (
              <button key={d.document_id} className="s1-linklike s1-fl__doc" type="button" title={d.file_name} onClick={() => onOpenDocument(d.document_id)}>
                {d.file_name}
              </button>
            ) : (
              <span key={d.document_id} className="s1-fl__doc" title={d.file_name}>
                {d.file_name}
              </span>
            )
          )}
          {(documents?.length ?? 0) > DOCS_SHOWN ? (
            <span className="s1-muted" title={documents!.slice(DOCS_SHOWN).map((d) => d.file_name).join(", ")}>
              +{documents!.length - DOCS_SHOWN}
            </span>
          ) : null}
        </span>
        <span className="s1-fl__actions">
          <button className="s1-linklike s1-linklike--quiet" type="button" aria-expanded={shown} onClick={() => setShown((v) => !v)}>
            Details
          </button>
          {action ??
            (onOpenDocument && documents?.length ? (
              <button className="s1-linklike" type="button" onClick={() => onOpenDocument(documents[0].document_id)}>
                Review
              </button>
            ) : null)}
        </span>
      </div>
      {shown ? <p className="s1-fl__message">{message}</p> : null}
    </div>
  );
}

/** A list of rows that shows the first few and folds the rest behind "Show all N". */
export function FoldedList<T>({
  items,
  className,
  render,
}: {
  items: T[];
  className?: string;
  render: (item: T, index: number) => ReactNode;
}) {
  const [all, setAll] = useState(false);
  const visible = all ? items : items.slice(0, FINDINGS_SHOWN);
  return (
    <>
      <ul className={className}>{visible.map(render)}</ul>
      {items.length > FINDINGS_SHOWN ? (
        <button className="s1-linklike s1-fl__more" type="button" aria-expanded={all} onClick={() => setAll((v) => !v)}>
          {all ? "Show fewer" : `Show all ${items.length}`}
        </button>
      ) : null}
    </>
  );
}
