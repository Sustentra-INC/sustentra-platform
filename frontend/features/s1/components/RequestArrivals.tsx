"use client";

import type { RequestArrival } from "../requests/arrivals";
import { formatSavedAt } from "../requests/arrivals";

/**
 * Supporting documents after a reply file is saved or replaced on Requests (W-08, Claire's
 * artboard 6): the banner under the header, and the parts of a from-request document's row and of
 * the document it replaced. Shared by both views (By scope and By document type).
 */

/** "2 documents arrived from requests…", one line per document with Review, and Dismiss. */
export function ArrivalBanner({
  arrivals,
  onReview,
  onDismiss,
}: {
  arrivals: RequestArrival[];
  onReview: (documentId: string) => void;
  onDismiss: () => void;
}) {
  if (!arrivals.length) return null;
  const n = arrivals.length;
  return (
    <section className="s1-arrivals" aria-label="Documents from requests">
      <span aria-hidden className="s1-newdot" />
      <div className="s1-arrivals__body">
        <p className="s1-arrivals__title">
          {n} {n === 1 ? "document" : "documents"} arrived from requests. {n === 1 ? "Its" : "Their"} values are waiting for you to accept.
        </p>
        <ul className="s1-arrivals__list">
          {arrivals.map((a) => (
            <li key={a.documentId}>
              <span className="s1-arrivals__file">{a.fileName}</span>
              {a.kind === "replaced" && a.oldFile ? (
                <>
                  {" "}replaced <span className="s1-arrivals__file">{a.oldFile}</span> in {shortPath(a.path)}
                </>
              ) : (
                <> saved to {shortPath(a.path)}</>
              )}
              {" · "}
              <button className="s1-linklike" type="button" onClick={() => onReview(a.documentId)}>
                Review
              </button>
            </li>
          ))}
        </ul>
      </div>
      <button className="s1-button s1-arrivals__dismiss" type="button" onClick={onDismiss}>
        Dismiss
      </button>
    </section>
  );
}

/** As artboard 6 names a folder: its last two steps ("Electricity › Modesto Bottling"). */
const shortPath = (path: string) => path.split(" › ").slice(-2).join(" › ");

/** The red dot after a folder name above a from-request document that still has values waiting. */
export function NewDot() {
  return (
    <span className="s1-newdot" role="img" aria-label="Has a document from a request with values waiting" />
  );
}

/** "● New from request" and "Saved by … · date, time" for a from-request document still waiting. */
export function ArrivalMeta({ arrival }: { arrival: RequestArrival }) {
  return (
    <>
      <span className="s1-state s1-state--blocking">New from request</span>
      <span className="s1-arrival__by">
        Saved by {arrival.by} · {formatSavedAt(arrival.at)}
      </span>
    </>
  );
}

/** "N values to accept" and the row's primary action. */
export function ArrivalAction({ arrival, onReview }: { arrival: RequestArrival; onReview: () => void }) {
  return (
    <span className="s1-arrival__act">
      <span className="s1-arrival__waiting">
        {arrival.waiting} {arrival.waiting === 1 ? "value" : "values"} to accept
      </span>
      <button className="s1-button s1-button--pri s1-arrival__review" type="button" onClick={onReview}>
        Review values
      </button>
    </span>
  );
}

/** The document a from-request document replaced: kept on record, struck through, read-only. */
export function SupersededMeta() {
  return (
    <>
      <span className="s1-state s1-state--na">Superseded</span>
      <span className="s1-arrival__by">kept on record</span>
    </>
  );
}

export const valuesText = (n: number) => `${n} ${n === 1 ? "value" : "values"}`;
