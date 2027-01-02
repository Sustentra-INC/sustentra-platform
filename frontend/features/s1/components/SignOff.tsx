"use client";

import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";

import { formatStampTime } from "../document-panel/stamp";
import { currentOf, signaturesOf, signoffCode, noAnswer, signoffKey, signoffMessage, type ShownPage, type Signature, type SignoffState, type SignoffTarget } from "../api/signoffs";
import { formatSavedAt } from "../utils/formatSavedAt";
import { IconCheck, IconClose } from "./icons";
import { StateIndicator } from "./StateIndicator";

/**
 * The reviewer sign-off on Methodology review and the Verification scope boxes (W-10), on the server
 * (comments-and-signoff.md): "Review", then "Reviewed by MO · Nov 28, 9:30 PM" with a way to cancel it. A sign-off
 * that went stale keeps its pill and says "Needs review again"; "Sign again" cancels it and signs anew. Several
 * reviewers can sign one thing (PRO-79): each is listed under Review in signing order, and cancels only their own. A
 * calculation line is accepted once. The app gives
 * the states (GET …/signoffs) and the route through SignOffContext; without it (a screen on its own, a test) nothing
 * shows.
 */

export interface SignOffContextValue {
  /** Every target's state, by "<type>|<key>". */
  states: ReadonlyMap<string, SignoffState>;
  /** Writes are off: a provider admin (403), or an archived engagement. */
  readOnly: "staff" | "archived" | null;
  /** The states are not known: not read yet for this engagement, or the last read failed. */
  unread?: boolean;
  /** role "preparer": a summary document's Accept, whose answer is not a sign-off state (don't pass it to onState). */
  post: (target: SignoffTarget, action: "sign" | "cancel", role?: "preparer", shown?: ShownPage) => Promise<SignoffState>;
  /** One target's new state (an answer, or `current` from 409 already_signed). */
  onState: (state: SignoffState) => void;
  /** Read every state again (409 not_signed). */
  refresh: () => void;
  /** 409 engagement_archived. */
  onArchived: () => void;
  /** 404 engagement_not_found: back to the engagement list. */
  onEngagementGone: () => void;
  /** 403: the person can read but not sign. */
  onForbidden: () => void;
}

export const SignOffContext = createContext<SignOffContextValue | null>(null);

/** Why a sign-off needs review again: the server's reason, and its parts when it lists them. */
function staleText(state: Pick<Signature, "stale_parts" | "stale_reason">): string {
  // A summary document's (PRO-62) has two things that can change.
  if (state.stale_parts?.includes("reading")) return "The document was read again.";
  if (state.stale_parts?.includes("accept")) return "Its Accept no longer stands.";
  return `Changed since it was signed off: ${state.stale_reason || state.stale_parts?.join(", ") || "something it depends on"}.`;
}

/** A calculation line's Accept in words: "Accepted by <name> · <when>". */
export function acceptedText(signature: Pick<Signature, "name" | "initials" | "at">): string {
  const who = signature.initials || signature.name;
  return `Accepted by ${signature.name.includes("@") ? who : signature.name} · ${formatStampTime(signature.at)}`;
}

/** What a refused write changes beyond its message: the archive banner, the engagement list, read-only. */
export function followSignoffRefusal(ctx: { onArchived: () => void; onEngagementGone: () => void; onForbidden: () => void }, error: unknown): void {
  const code = signoffCode(error);
  if (code === "engagement_archived") ctx.onArchived();
  else if (code === "engagement_not_found") ctx.onEngagementGone();
  else if ((error as { status?: number } | null)?.status === 403) ctx.onForbidden();
}

export function SignOffControl({
  target,
  name,
  compact = false,
  canSign = true,
  statusOnly = false,
  lead,
  prepare,
  onRefusal,
}: {
  target: SignoffTarget;
  name: string;
  /** A tight header (the Verification boxes): the pill drops the time, and below 64rem the date too; the tooltip has it all. */
  compact?: boolean;
  /** False while what would be signed still has values to review: an existing sign-off still shows. */
  canSign?: boolean;
  /** The pill and "Needs review again" alone: the Accept and Undo accept beside it act for it (a calculation line's foot). */
  statusOnly?: boolean;
  /** A summary document's Accept (PRO-163): it and Review then stand side by side all the time. Review is off until
   *  `canSign`, and off for someone whose own review is current; their stale one is signed again by the same button. */
  lead?: ReactNode;
  /** Findings and conclusions: run before a sign. Null stops it; what it returns says what the page showed. */
  prepare?: () => Promise<ShownPage | null>;
  onRefusal?: (error: unknown) => void;
}) {
  // A calculation line is accepted, like a record: its sign-off says so. A page, box or category keeps "Reviewed".
  const line = target.type === "calc_line";
  const paired = lead !== undefined;
  const ctx = useContext(SignOffContext);
  const [confirming, setConfirming] = useState<"cancel" | "again" | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  // The problem is a sign-off that may have been saved all the same: its answer was lost.
  const [unsure, setUnsure] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  // Where focus goes once the control has changed: the pill after signing, Review after a cancel.
  const focusNext = useRef<string | null>(null);
  useEffect(() => {
    if (!focusNext.current) return;
    box.current?.querySelector<HTMLElement>(focusNext.current)?.focus();
    focusNext.current = null;
  });
  if (!ctx) return null;
  const state = ctx.states.get(signoffKey(target)) ?? null;
  const signatures = signaturesOf(state);
  const mine = signatures.find((s) => s.mine) ?? null;
  // Read again, it is signed: it was saved.
  if (unsure && signatures.some((s) => !s.stale && (s.mine || line))) {
    setUnsure(false);
    setProblem(null);
  }

  /** What every refusal does: say it, and follow the code (current state, re-read, read-only, back to the list). */
  const refused = (error: unknown, action: "sign" | "cancel") => {
    const code = signoffCode(error);
    if (code === "already_signed") {
      const current = currentOf(error);
      if (current) ctx.onState(current);
      setProblem(line ? "Someone signed this off first." : "You already signed this off.");
      return;
    }
    if (code === "not_signed") {
      ctx.refresh();
      setProblem("This sign-off was already cancelled.");
      return;
    }
    followSignoffRefusal(ctx, error);
    setProblem(signoffMessage(error));
    setUnsure(action === "sign" && noAnswer(error));
  };
  const run = async (action: "sign" | "cancel", focus: string) => {
    setBusy(true);
    setProblem(null);
    setUnsure(false);
    setConfirming(null);
    try {
      const shown = action === "sign" && prepare ? await prepare() : undefined;
      if (shown === null) return;
      // Sign again is one "sign": the server replaces a stale signature in one step, or keeps it.
      ctx.onState(await (shown ? ctx.post(target, action, undefined, shown) : ctx.post(target, action)));
      focusNext.current = focus;
    } catch (error) {
      refused(error, action);
      onRefusal?.(error);
    } finally {
      setBusy(false);
    }
  };
  const note = problem ? (
    <span className="s1-muted" role="alert">
      {problem}
    </span>
  ) : null;

  if (!signatures.length && !(paired && !ctx.readOnly)) {
    if (!canSign) return null;
    if (ctx.readOnly === "archived") {
      return (
        <span ref={box} className="s1-signoff">
          <span className="s1-muted">Archived: sign-offs can&rsquo;t change.</span>
        </span>
      );
    }
    if (ctx.readOnly) return null;
  }

  const canWrite = !ctx.readOnly && !statusOnly;
  const offered = paired ? canWrite : (line ? !signatures.length : !mine) && canSign && canWrite;
  const review =
    offered ? (
      <button
        type="button"
        className={`s1-button s1-signoff__review${paired ? " s1-button--compact" : ""}`}
        title="Sign off as reviewer"
        aria-label={`Review ${name}: sign off as reviewer`}
        disabled={busy || !canSign || Boolean(mine && !mine.stale)}
        onClick={() => void run("sign", ".s1-state")}
      >
        <IconCheck size={16} aria-hidden />
        Review
      </button>
    ) : null;
  const said = line ? "Accepted by" : "Reviewed by";
  const undo = line ? "Undo accept" : "Cancel sign-off";

  // Several reviews, none current: said once under them rather than on each.
  const allStale = paired && signatures.length > 1 && signatures.every((s) => s.stale);

  /** One reviewer's sign-off; only the caller's own can be changed. */
  const row = (signature: Signature, index: number) => {
    const who = signature.initials || signature.name;
    const when = line ? formatStampTime(signature.at) : formatSavedAt(signature.at);
    const stale = signature.stale;
    const by = line ? acceptedText(signature) : `Signed off as reviewer by ${signature.name.includes("@") ? who : signature.name} · ${when}`;
    const explain = `${by}${stale ? `. ${staleText(signature)}` : ""}`;
    const asking = signature.mine ? confirming : null;
    return (
      <span key={signature.user_id ?? `${signature.name}|${index}`} className="s1-signoff__row">
        {/* While confirming, the question takes the pill's place, so the header keeps its size. */}
        {asking ? null : (
          <StateIndicator
            dimension="review"
            value="accepted"
            label={
              compact && line ? (
                // A calculation line's: parts its table can wrap between; the words are one line of text.
                <span className="s1-signoff__label">
                  <span className="s1-signoff__who">
                    {said} {who}
                  </span>
                  <span className="s1-signoff__date">
                    <span className="s1-signoff__sep"> · </span>
                    {when}
                  </span>
                </span>
              ) : compact ? (
                <>
                  {said} {who}
                  <span className="s1-signoff__date"> · {when}</span>
                </>
              ) : (
                `${said} ${who} · ${when}`
              )
            }
            explain={explain}
          />
        )}
        {stale && !asking && !allStale ? (
          <span className="s1-state s1-state--open" title={staleText(signature)}>
            Needs review again
          </span>
        ) : null}
        {asking ? (
          <span
            className="s1-signoff__confirm"
            role="group"
            aria-label={asking === "cancel" ? (line ? `Undo accept on ${name}?` : `Cancel this sign-off on ${name}?`) : `Sign ${name} off again?`}
          >
            {/* A tight header shows the two buttons only; the group's label asks the question. */}
            {compact ? null : <span>{asking === "cancel" ? (line ? "Undo accept?" : "Cancel this sign-off?") : "Sign this off again?"}</span>}
            <button
              type="button"
              className={`s1-button${compact ? " s1-button--compact" : ""}`}
              disabled={busy}
              onClick={() => void (asking === "cancel" ? run("cancel", ".s1-signoff__review") : run("sign", ".s1-state"))}
            >
              {asking === "cancel" ? undo : "Sign again"}
            </button>
            <button
              type="button"
              className={`s1-button${compact ? " s1-button--compact" : ""}`}
              autoFocus
              onClick={() => {
                focusNext.current = asking === "cancel" ? ".s1-signoff__cancel" : ".s1-signoff__again";
                setConfirming(null);
              }}
            >
              Keep
            </button>
          </span>
        ) : canWrite && (signature.mine || (line && stale)) ? (
          <>
            {stale && canSign && !paired ? (
              <button
                type="button"
                className={`s1-button s1-signoff__again${compact ? " s1-button--compact" : ""}`}
                aria-label={line ? `Accept ${name}` : `Sign ${name} off again`}
                disabled={busy}
                onClick={() => (line ? void run("sign", ".s1-state") : setConfirming("again"))}
              >
                {line ? "Accept" : "Sign again"}
              </button>
            ) : null}
            {signature.mine ? (
              <button
                type="button"
                className="s1-button s1-button--icon s1-signoff__cancel"
                title={undo}
                aria-label={`${undo} on ${name}`}
                disabled={busy}
                onClick={() => setConfirming("cancel")}
              >
                <IconClose size={16} aria-hidden />
              </button>
            ) : null}
          </>
        ) : null}
      </span>
    );
  };

  return (
    <span ref={box} className={`s1-signoff${signatures.length ? " s1-signoff--signed" : ""}${signatures.length + (review && !paired ? 1 : 0) > (paired ? 0 : 1) ? " s1-signoff--many" : ""}`}>
      {paired ? (
        <span className="s1-signoff__pair">
          {lead}
          {review}
        </span>
      ) : (
        review
      )}
      {signatures.map(row)}
      {allStale ? (
        <span className="s1-state s1-state--open" title={staleText(signatures[signatures.length - 1])}>
          Needs review again
        </span>
      ) : null}
      {note}
    </span>
  );
}
