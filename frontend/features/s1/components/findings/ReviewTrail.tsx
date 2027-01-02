"use client";

import { useContext, useState } from "react";

import { FINDINGS_PAGE_KEY, type TrailPage, type TrailPageId, type TrailPerson } from "../../api/findingsPage";
import { noAnswer, signoffCode, signoffMessage, type ShownPage } from "../../api/signoffs";
import { formatStampTime } from "../../document-panel/stamp";
import { formatSavedAt } from "../../utils/formatSavedAt";
import { followSignoffRefusal, SignOffContext, SignOffControl } from "../SignOff";

const PAGES: [TrailPageId, string][] = [
  ["supporting_documents", "Supporting documents"],
  ["methodology_review", "Methodology review"],
  ["verification", "Verification"],
  ["findings_and_conclusions", "Findings and conclusions"],
];
const target = { type: "page" as const, key: FINDINGS_PAGE_KEY };

function People({ people, when }: { people: TrailPerson[]; when: (iso: string) => string }) {
  if (!people.length) return <span className="s1-muted">—</span>;
  return (
    <ul className="s1-fc-people">
      {people.map((p) => (
        <li key={p.user_id ?? p.name}>
          <span>
            {p.name} · {when(p.at)}
          </span>
          {p.stale ? (
            <span className="s1-state s1-state--open" title={p.stale_reason ? `Changed since it was signed off: ${p.stale_reason}.` : undefined}>
              Needs review again
            </span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

/** What a sign-off of this page needs of it: what is typed saved first, and then what the page shows. */
export interface Signing {
  /** Null when something typed could not be saved: nothing is signed. */
  before: () => Promise<ShownPage | null>;
  onRefusal: (error: unknown) => void;
}

/** This page's Accept: one stands at a time, as a summary document's does. */
function Accept({ accepted, canWrite, signing, onChanged }: { accepted: TrailPerson | undefined; canWrite: boolean; signing: Signing; onChanged: () => void }) {
  const ctx = useContext(SignOffContext);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  // The problem is an Accept that may have been saved all the same: its answer was lost.
  const [unsure, setUnsure] = useState(false);
  // Read again, the page is accepted: it was saved.
  if (unsure && accepted && !accepted.stale) {
    setUnsure(false);
    setProblem(null);
  }
  if (!ctx || !canWrite || ctx.readOnly) return null;
  const act = async (action: "sign" | "cancel") => {
    setBusy(true);
    setProblem(null);
    setUnsure(false);
    try {
      // What is typed and not saved yet is sent first: an Accept covers the page as it is saved.
      const shown = action === "sign" ? await signing.before() : undefined;
      if (shown === null) return;
      await (shown ? ctx.post(target, action, "preparer", shown) : ctx.post(target, action, "preparer"));
    } catch (error) {
      signing.onRefusal(error);
      if (!["already_signed", "not_signed"].includes(signoffCode(error) ?? "")) {
        followSignoffRefusal(ctx, error);
        setProblem(signoffMessage(error));
        setUnsure(action === "sign" && noAnswer(error));
      }
    } finally {
      setBusy(false);
    }
    ctx.refresh();
    onChanged();
  };
  return (
    <span className="s1-fc-actions">
      {!accepted || accepted.stale ? (
        <button type="button" className="s1-button s1-button--compact" aria-label="Accept Findings and conclusions" disabled={busy} onClick={() => void act("sign")}>
          Accept
        </button>
      ) : null}
      {accepted ? (
        <button type="button" className="s1-button s1-button--compact" aria-label="Undo accept on Findings and conclusions" disabled={busy} onClick={() => void act("cancel")}>
          Undo accept
        </button>
      ) : null}
      {problem ? (
        <span className="s1-muted" role="alert">
          {problem}
        </span>
      ) : null}
    </span>
  );
}

export function ReviewTrail({ pages, canWrite, signing, onChanged }: { pages: TrailPage[]; canWrite: boolean; signing: Signing; onChanged: () => void }) {
  return (
    <div className="s1-vw-scroll">
      <table className="s1-vw-table s1-fc-table s1-fc-trail" aria-label="Review trail">
        <thead>
          <tr>
            <th aria-label="Page" />
            <th>Accepted by</th>
            <th>Reviewed by</th>
          </tr>
        </thead>
        <tbody>
          {PAGES.map(([id, name]) => {
            const page = pages.find((p) => p.page === id);
            const own = id === "findings_and_conclusions";
            return (
              <tr key={id}>
                <th scope="row" className="s1-vp-name">
                  {name}
                </th>
                {/* A page with no Accept among its sign-offs has an empty cell: "—" would say nobody accepted. */}
                <td>
                  {page?.accepted ? <People people={page.accepted} when={formatStampTime} /> : null}
                  {own && page ? <Accept accepted={page.accepted?.[0]} canWrite={canWrite} signing={signing} onChanged={onChanged} /> : null}
                </td>
                <td>{own ? <SignOffControl target={target} name={name} prepare={signing.before} onRefusal={signing.onRefusal} /> : page ? <People people={page.reviewed} when={formatSavedAt} /> : null}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
