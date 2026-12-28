"use client";

import { createContext, useContext, useEffect, useRef, useState } from "react";

import { formatStampTime } from "../document-panel/stamp";
import { currentOf, signoffCode, signoffKey, signoffMessage, type SignoffState, type SignoffTarget } from "../api/signoffs";
import { formatSavedAt } from "../utils/formatSavedAt";
import { IconCheck, IconClose } from "./icons";
import { StateIndicator } from "./StateIndicator";

/**
 * The reviewer sign-off on Methodology review and the Verification scope boxes (W-10), on the server
 * (comments-and-signoff.md): "Review", then "Reviewed by MO · Nov 28, 9:30 PM" with a way to cancel it. A sign-off
 * that went stale keeps its pill and says "Needs review again"; "Sign again" cancels it and signs anew. The app gives
 * the states (GET …/signoffs) and the route through SignOffContext; without it (a screen on its own, a test) nothing
 * shows.
 */

export interface SignOffContextValue {
  /** Every target's state, by "<type>|<key>". */
  states: ReadonlyMap<string, SignoffState>;
  /** Writes are off: a provider admin (403), or an archived engagement. */
  readOnly: "staff" | "archived" | null;
  /** role "preparer": a summary document's Accept, whose answer is not a sign-off state (don't pass it to onState). */
  post: (target: SignoffTarget, action: "sign" | "cancel", role?: "preparer") => Promise<SignoffState>;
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
function staleText(state: SignoffState): string {
  const parts = state.stale_parts?.length ? state.stale_parts.join(", ") : null;
  const reason = state.stale_reason && state.stale_reason !== parts ? state.stale_reason : null;
  return `Changed since it was signed off: ${[reason, parts].filter(Boolean).join(" · ") || "something it depends on"}.`;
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
}: {
  target: SignoffTarget;
  name: string;
  /** A tight header (the Verification boxes): the pill drops the time, and below 64rem the date too; the tooltip has it all. */
  compact?: boolean;
  /** False while what would be signed still has values to review: an existing sign-off still shows. */
  canSign?: boolean;
  /** The pill and "Needs review again" alone: the Accept and Undo accept beside it act for it (a calculation line's foot). */
  statusOnly?: boolean;
}) {
  // A calculation line is accepted, like a record: its sign-off says so. A page, box or category keeps "Reviewed".
  const line = target.type === "calc_line";
  const ctx = useContext(SignOffContext);
  const [confirming, setConfirming] = useState<"cancel" | "again" | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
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
  const signed = Boolean(state?.signed && state.by);

  /** What every refusal does: say it, and follow the code (current state, re-read, read-only, back to the list). */
  const refused = (error: unknown) => {
    const code = signoffCode(error);
    if (code === "already_signed") {
      const current = currentOf(error);
      if (current) ctx.onState(current);
      setProblem("Someone signed this off first.");
      return;
    }
    if (code === "not_signed") {
      ctx.refresh();
      setProblem("This sign-off was already cancelled.");
      return;
    }
    followSignoffRefusal(ctx, error);
    setProblem(signoffMessage(error));
  };
  const run = async (steps: ("sign" | "cancel")[], focus: string) => {
    setBusy(true);
    setProblem(null);
    setConfirming(null);
    try {
      // Sign again is a cancel, then a sign: each answer is shown as it comes, so a sign that fails after the cancel
      // leaves the pill unsigned (never a signed one the server doesn't have).
      for (const step of steps) ctx.onState(await ctx.post(target, step));
      focusNext.current = focus;
    } catch (error) {
      refused(error);
    } finally {
      setBusy(false);
    }
  };
  const note = problem ? (
    <span className="s1-muted" role="alert">
      {problem}
    </span>
  ) : null;

  if (!signed || !state?.by) {
    if (!canSign) return null;
    if (ctx.readOnly === "archived") {
      return (
        <span ref={box} className="s1-signoff">
          <span className="s1-muted">Archived: sign-offs can&rsquo;t change.</span>
        </span>
      );
    }
    if (ctx.readOnly) return null;
    return (
      <span ref={box} className="s1-signoff">
        <button
          type="button"
          className="s1-button s1-signoff__review"
          title="Sign off as reviewer"
          aria-label={`Review ${name}: sign off as reviewer`}
          disabled={busy}
          onClick={() => void run(["sign"], ".s1-state")}
        >
          <IconCheck size={16} aria-hidden />
          Review
        </button>
        {note}
      </span>
    );
  }

  const by = state.by;
  const who = by.initials || by.name;
  const at = state.at ?? "";
  const when = line ? formatStampTime(at) : formatSavedAt(at);
  const day = new Date(at).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  const stale = state.stale;
  const said = line ? "Accepted by" : "Reviewed by";
  const explain = `${line ? "Accepted by" : "Signed off as reviewer by"} ${by.name} · ${when}${stale ? `. ${staleText(state)}` : ""}`;
  const canWrite = !ctx.readOnly && !statusOnly;
  const undo = line ? "Undo accept" : "Cancel sign-off";
  return (
    <span ref={box} className="s1-signoff">
      {/* While confirming, the question takes the pill's place, so the header keeps its size. */}
      {confirming ? null : (
        <StateIndicator
          dimension="review"
          value="accepted"
          label={
            compact ? (
              <>
                {said} {who}
                <span className="s1-signoff__date"> · {day}</span>
              </>
            ) : (
              `${said} ${who} · ${when}`
            )
          }
          explain={explain}
        />
      )}
      {stale && !confirming ? (
        <span className="s1-state s1-state--open" title={staleText(state)}>
          Needs review again
        </span>
      ) : null}
      {confirming ? (
        <span
          className="s1-signoff__confirm"
          role="group"
          aria-label={confirming === "cancel" ? (line ? `Undo accept on ${name}?` : `Cancel this sign-off on ${name}?`) : `Sign ${name} off again?`}
        >
          {/* A tight header shows the two buttons only; the group's label asks the question. */}
          {compact ? null : <span>{confirming === "cancel" ? (line ? "Undo accept?" : "Cancel this sign-off?") : "Sign this off again?"}</span>}
          <button
            type="button"
            className={`s1-button${compact ? " s1-button--compact" : ""}`}
            disabled={busy}
            onClick={() => void (confirming === "cancel" ? run(["cancel"], ".s1-signoff__review") : run(["cancel", "sign"], ".s1-state"))}
          >
            {confirming === "cancel" ? undo : "Sign again"}
          </button>
          <button
            type="button"
            className={`s1-button${compact ? " s1-button--compact" : ""}`}
            autoFocus
            onClick={() => {
              focusNext.current = confirming === "cancel" ? ".s1-signoff__cancel" : ".s1-signoff__again";
              setConfirming(null);
            }}
          >
            Keep
          </button>
        </span>
      ) : canWrite ? (
        <>
          {stale && canSign ? (
            <button
              type="button"
              className={`s1-button s1-signoff__again${compact ? " s1-button--compact" : ""}`}
              aria-label={line ? `Accept ${name}` : `Sign ${name} off again`}
              disabled={busy}
              onClick={() => (line ? void run(["cancel", "sign"], ".s1-state") : setConfirming("again"))}
            >
              {line ? "Accept" : "Sign again"}
            </button>
          ) : null}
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
        </>
      ) : null}
      {note}
    </span>
  );
}
