"use client";

import { useContext, useState } from "react";

import { signoffCode, signoffMessage } from "../api/signoffs";
import type { TreeDocRow } from "../api/evidenceTree";
import { formatStampTime, stampInitials } from "../document-panel/stamp";
import { followSignoffRefusal, SignOffContext, SignOffControl } from "./SignOff";
import { Initials } from "./Initials";

/** PRO-62: a summary document's Accept (the preparer checked it; no value is accepted) and, once accepted, the reviewer
 *  sign-off. */
export function SummaryAccept({ doc, canWrite, onChanged }: { doc: TreeDocRow; canWrite: boolean; onChanged: () => void }) {
  const ctx = useContext(SignOffContext);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  if (!ctx) return null;
  const accepted = doc.accepted_by_preparer;
  const target = { type: "summary_document" as const, key: doc.document_id };
  const writable = canWrite && !ctx.readOnly;
  const act = async (action: "sign" | "cancel") => {
    setBusy(true);
    setProblem(null);
    try {
      await ctx.post(target, action, "preparer");
    } catch (error) {
      // Someone else did the same first: the row and the sign-off are read again, and show it.
      if (!["already_signed", "not_signed"].includes(signoffCode(error) ?? "")) {
        followSignoffRefusal(ctx, error);
        setProblem(signoffMessage(error));
      }
    }
    setBusy(false);
    ctx.refresh(); // a sign-off goes stale with its Accept
    onChanged();
  };
  return (
    <span className="s1-et-doc__accept">
      {accepted ? (
        <span className="s1-dp-stamp">
          Accepted by <Initials name={accepted.by}>{accepted.initials || stampInitials(accepted.by)}</Initials> · {formatStampTime(accepted.at)}
        </span>
      ) : null}
      <SignOffControl
        target={target}
        name={doc.file_name}
        canSign={Boolean(accepted)}
        compact
        lead={
          writable ? (
            <button
              type="button"
              className={`s1-button s1-button--compact${accepted ? "" : " s1-button--pri"}`}
              aria-label={`${accepted ? "Undo accept on" : "Accept"} ${doc.file_name}`}
              disabled={busy}
              onClick={() => void act(accepted ? "cancel" : "sign")}
            >
              {accepted ? "Undo accept" : "Accept"}
            </button>
          ) : null
        }
      />
      {problem ? (
        <span className="s1-muted" role="alert">
          {problem}
        </span>
      ) : null}
    </span>
  );
}
