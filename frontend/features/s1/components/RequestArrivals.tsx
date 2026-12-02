"use client";

import type { Arrival } from "../api/arrivals";
import type { TreeFromRequest } from "../api/evidenceTree";
import { formatSavedAt } from "../utils/formatSavedAt";

/**
 * Supporting documents after a reply file is saved or replaced on Requests (W-08, Claire's
 * artboard 6): the banner under the header, and the parts of a from-request document's row and of
 * the document it replaced. Shared by both views (By scope and By document type). Everything comes
 * from the server: the arrivals route for the banner, the tree's rows for the rest.
 */

/** "2 documents arrived from requests…", one line per document with Review, and Dismiss. A document still being
 *  read says so and has no Review until its read is done. */
export function ArrivalBanner({
  arrivals,
  count,
  replacedFile,
  dismissing = false,
  onReview,
  onDismiss,
}: {
  arrivals: Arrival[];
  /** The server's count. */
  count: number;
  /** The file a replacement took the place of, from the tree's superseded row (null when the tree doesn't show it). */
  replacedFile: (documentId: string) => string | null;
  dismissing?: boolean;
  onReview: (documentId: string) => void;
  onDismiss: () => void;
}) {
  if (!arrivals.length || count < 1) return null;
  const n = count;
  return (
    <section className="s1-arrivals" aria-label="Documents from requests">
      <span aria-hidden className="s1-newdot" />
      <div className="s1-arrivals__body">
        <p className="s1-arrivals__title">
          {n} {n === 1 ? "document" : "documents"} arrived from requests. {n === 1 ? "Its" : "Their"} values are waiting for you to accept.
        </p>
        <ul className="s1-arrivals__list">
          {arrivals.map((a) => {
            const old = a.action === "replaced" ? replacedFile(a.document_id) : null;
            const path = shortPath(a.folder_path);
            return (
              <li key={a.document_id}>
                <span className="s1-arrivals__file">{a.file_name}</span>
                {a.reading ? (
                  <> is being read</>
                ) : (
                  <>
                    {a.action === "replaced" ? (
                      <>
                        {" "}replaced {old ? <span className="s1-arrivals__file">{old}</span> : "a document"} in {path}
                      </>
                    ) : (
                      <> saved to {path}</>
                    )}
                    {" · "}
                    <button className="s1-linklike" type="button" onClick={() => onReview(a.document_id)}>
                      Review
                    </button>
                  </>
                )}
              </li>
            );
          })}
        </ul>
      </div>
      <button className="s1-button s1-arrivals__dismiss" type="button" disabled={dismissing} onClick={onDismiss}>
        Dismiss
      </button>
    </section>
  );
}

/** As artboard 6 names a folder: its last two steps ("Electricity › Modesto Bottling"). */
const shortPath = (path: string[]) => (path.length ? path.slice(-2).join(" › ") : "Supporting documents");

/** The red dot after a folder name above a from-request document that still has values waiting. */
export function NewDot() {
  return (
    <span className="s1-newdot" role="img" aria-label="Has a document from a request with values waiting" />
  );
}

/** "● New from request" and "Saved by … · date, time" for a from-request document still waiting. */
export function ArrivalMeta({ from }: { from: TreeFromRequest }) {
  return (
    <>
      <span className="s1-state s1-state--blocking">New from request</span>
      <span className="s1-arrival__by">
        Saved by {from.by} · {formatSavedAt(from.at)}
      </span>
    </>
  );
}

/** "N values to accept" and the row's primary action. */
export function ArrivalAction({ waiting, onReview }: { waiting: number; onReview: () => void }) {
  return (
    <span className="s1-arrival__act">
      <span className="s1-arrival__waiting">
        {waiting} {waiting === 1 ? "value" : "values"} to accept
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
