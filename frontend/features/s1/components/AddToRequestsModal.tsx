"use client";

import { useState } from "react";

import type { EngagementConfig } from "../types";
import type { AskOrigin, RequestType } from "../types/requests";
import { AnchoredPopover } from "./AnchoredPopover";
import { problemText, settle, type MaybePromise } from "../requests/maybePromise";
import type { AskDraft } from "../requests/requestsStore";

/**
 * The Add to requests window: a small window at the button that opened it, with
 * the screen behind it left as it is. The caller says what it is about and the
 * text it starts with; the type and the rest the server keeps are filled in
 * without being shown.
 */
export interface AddToRequestsTarget {
  origin: AskOrigin;
  documentId?: string | null;
  fieldKey?: string | null;
  itemLabel: string;
  facilityName: string | null;
  period: string | null;
  /** The scope of the value it is about, in words. */
  scope?: string;
  arrival?: string | null;
  sourcePage?: number | null;
  lineKey?: string | null;
  /** The Requests-tree node to file it under; its default node when left out. */
  category?: string;
  /** What the About box says; the item's own name when left out. */
  about?: string;
  /** The stamped header line under the title (differs per screen). */
  headerLine: string;
  defaultType: RequestType;
  /** Seed text for "what is needed"; the verifier writes the reason after it. */
  prefill: string;
}

// The button last pressed, by pointer or keyboard: where the window opens. Noted as it happens, because a click does
// not move focus to a button in every browser.
let pressed: HTMLElement | null = null;
if (typeof document !== "undefined") {
  document.addEventListener("click", (e) => {
    pressed = (e.target as Element | null)?.closest?.("button") ?? pressed;
  }, true);
}

export function AddToRequestsModal({
  target,
  anchor,
  engagement,
  onCancel,
  onAdd,
  serverRecordsActor = false,
}: {
  target: AddToRequestsTarget;
  /** The button that opened it: the window sits there and focus goes back to it. */
  anchor?: HTMLElement | null;
  engagement: EngagementConfig;
  onCancel: () => void;
  /** May answer after the server has: the window waits, and keeps its text if the save fails. */
  onAdd: (draft: AskDraft) => MaybePromise<unknown>;
  /** The server records the signed-in user as the person who raised it, so no one is picked here. */
  serverRecordsActor?: boolean;
}) {
  const [at] = useState<HTMLElement>(() => anchor ?? (pressed?.isConnected ? pressed : document.body));
  const [whatIsNeeded, setWhatIsNeeded] = useState(target.prefill);
  const team = engagement.engagementTeam ?? [];
  // The signed-in person by default; the Setup team list only adds choices.
  const me = engagement.signedInLogin
    ? { name: engagement.signedInName ?? engagement.signedInLogin, login: engagement.signedInLogin }
    : null;
  const signed = team.find((m) => m.login === engagement.signedInLogin) ?? me ?? team[0] ?? { name: "You", login: "you" };
  const [raisedBy, setRaisedBy] = useState(signed.login);
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  // While the save is on its way the window cannot be closed: an answer that came back to a
  // closed window would have nowhere to go, and a window opened in its place could be submitted twice.
  const close = () => {
    if (!pending) onCancel();
  };

  const add = () => {
    if (pending) return;
    const chosen = serverRecordsActor ? signed : ((team.length ? team : [signed]).find((m) => m.login === raisedBy) ?? signed);
    const draft: AskDraft = {
      origin: target.origin,
      documentId: target.documentId ?? null,
      fieldKey: target.fieldKey ?? null,
      itemLabel: target.itemLabel,
      facilityName: target.facilityName,
      period: target.period,
      arrival: target.arrival ?? null,
      sourcePage: target.sourcePage ?? null,
      lineKey: target.lineKey ?? null,
      category: target.category ?? null,
      type: target.defaultType,
      whatIsNeeded: whatIsNeeded.trim(),
      raisedByName: chosen.name,
      raisedByLogin: chosen.login,
    };
    setPending(true);
    setProblem(null);
    settle(
      () => onAdd(draft),
      () => setPending(false),
      (e) => {
        setPending(false);
        setProblem(problemText(e));
      }
    );
  };

  return (
    <AnchoredPopover anchor={at} label="Add to requests" onClose={close} className="s1-atr" focusSelector="textarea">
      <form
        className="s1-req-add__form"
        onSubmit={(e) => {
          e.preventDefault();
          add();
        }}
      >
        <div className="s1-filepop__head">
          <span className="s1-filepop__title">Add to requests</span>
          <span className="s1-muted">Saves a draft in Requests. Nothing is sent to the client yet</span>
        </div>
        <div className="s1-req-add__field">
          <span className="s1-field-label">About</span>
          <p className="s1-filepop__info">{target.about ?? target.itemLabel}</p>
        </div>

        <label className="s1-req-add__field">
          <span className="s1-field-label">What is needed</span>
          <textarea
            className="s1-textarea s1-req-add__need"
            required
            rows={3}
            value={whatIsNeeded}
            // The text starts after what it is about, ready to be finished.
            onFocus={(e) => e.currentTarget.setSelectionRange(e.currentTarget.value.length, e.currentTarget.value.length)}
            onChange={(e) => setWhatIsNeeded(e.target.value)}
          />
        </label>

        {serverRecordsActor ? null : (
          <label className="s1-req-add__field">
            <span className="s1-field-label">Raised by</span>
            <select className="s1-input" value={raisedBy} onChange={(e) => setRaisedBy(e.target.value)}>
              {(team.length ? team : [signed]).map((m) => (
                <option key={m.login} value={m.login}>
                  {m.name}
                </option>
              ))}
            </select>
          </label>
        )}

        {problem ? (
          <p className="s1-system-banner" role="alert">
            {problem}
          </p>
        ) : null}

        <div className="s1-modal__actions">
          <button className="s1-button" type="button" disabled={pending} onClick={close}>
            Cancel
          </button>
          <button className="s1-button s1-button--pri" type="submit" disabled={!whatIsNeeded.trim() || pending}>
            Add to requests
          </button>
        </div>
      </form>
    </AnchoredPopover>
  );
}
