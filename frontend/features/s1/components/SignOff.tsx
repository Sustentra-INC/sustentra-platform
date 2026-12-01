"use client";

import { createContext, useContext, useEffect, useRef, useState } from "react";

import { formatSavedAt } from "../utils/formatSavedAt";
import { cancel, sign, signOffOf, type Signer, type SignOffs, type SignOffTarget } from "../signoff/signoffs";
import { IconCheck, IconClose } from "./icons";
import { StateIndicator } from "./StateIndicator";

/**
 * The reviewer sign-off on Methodology review and the Verification scope boxes (W-10): "Review",
 * then "Reviewed by MO · Nov 28, 9:30 PM" with a way to cancel it. The app gives the sign-offs
 * through SignOffContext; without it (a screen shown on its own, in a test) nothing shows.
 */

export interface SignOffContextValue {
  signOffs: SignOffs;
  /** The signed-in person: anyone on the team signs or cancels. */
  me: Signer;
  onChange: (update: (all: SignOffs) => SignOffs) => void;
}

export const SignOffContext = createContext<SignOffContextValue | null>(null);

export function SignOffControl({
  target,
  name,
  compact = false,
}: {
  target: SignOffTarget;
  name: string;
  /** A tight header (the Verification boxes): the pill drops the time, and below 64rem the date too; the tooltip has it all. */
  compact?: boolean;
}) {
  const ctx = useContext(SignOffContext);
  const [confirming, setConfirming] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  // Where focus goes once the control has changed: the pill after signing, Review after a cancel.
  const focusNext = useRef<string | null>(null);
  const current = ctx ? signOffOf(ctx.signOffs, target).current : null;
  useEffect(() => {
    if (!focusNext.current) return;
    box.current?.querySelector<HTMLElement>(focusNext.current)?.focus();
    focusNext.current = null;
  });
  if (!ctx) return null;
  const { me, onChange } = ctx;

  if (!current) {
    return (
      <span ref={box} className="s1-signoff">
        <button
          type="button"
          className="s1-button s1-signoff__review"
          title="Sign off as reviewer"
          aria-label={`Review ${name}: sign off as reviewer`}
          onClick={() => {
            focusNext.current = ".s1-state";
            onChange((all) => sign(all, target, me));
          }}
        >
          <IconCheck size={16} aria-hidden />
          Review
        </button>
      </span>
    );
  }

  const when = formatSavedAt(current.at);
  const day = new Date(current.at).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return (
    <span ref={box} className="s1-signoff">
      {/* While confirming, the question takes the pill's place, so the header keeps its size. */}
      {confirming ? null : (
        <StateIndicator dimension="review" value="accepted" label={
            compact ? (
              <>
                Reviewed by {current.initials}
                <span className="s1-signoff__date"> · {day}</span>
              </>
            ) : (
              `Reviewed by ${current.initials} · ${when}`
            )
          } explain={`Signed off as reviewer by ${current.name} · ${when}`} />
      )}
      {confirming ? (
        <span className="s1-signoff__confirm" role="group" aria-label={`Cancel this sign-off on ${name}?`}>
          {/* A tight header shows the two buttons only; the group's label asks the question. */}
          {compact ? null : <span>Cancel this sign-off?</span>}
          <button
            type="button"
            className={`s1-button${compact ? " s1-button--compact" : ""}`}
            onClick={() => {
              focusNext.current = ".s1-signoff__review";
              setConfirming(false);
              onChange((all) => cancel(all, target, me));
            }}
          >
            Cancel sign-off
          </button>
          <button
            type="button"
            className={`s1-button${compact ? " s1-button--compact" : ""}`}
            autoFocus
            onClick={() => {
              focusNext.current = ".s1-signoff__cancel";
              setConfirming(false);
            }}
          >
            Keep
          </button>
        </span>
      ) : (
        <button
          type="button"
          className="s1-button s1-button--icon s1-signoff__cancel"
          title="Cancel sign-off"
          aria-label={`Cancel sign-off on ${name}`}
          onClick={() => setConfirming(true)}
        >
          <IconClose size={16} aria-hidden />
        </button>
      )}
    </span>
  );
}
