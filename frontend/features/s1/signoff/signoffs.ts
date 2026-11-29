/**
 * Reviewer sign-off (W-10, Claire's spec): anyone on the team signs a page or a box as reviewer,
 * and anyone can cancel it and sign again. Accept already counts as the preparer's sign-off. Every
 * sign and cancel is kept in the target's history (the track record). A sign-off locks, changes or
 * recalculates nothing, and is not part of any export.
 * TODO(backend): store reviewer sign-offs with their history, see W-12. Live mode keeps them in page state.
 */

/** "methodology:page", "verification:box:scope1" | "…:scope2_location" | "…:scope2_market". */
export type SignOffTarget = string;

export interface Signer {
  initials: string;
  name: string;
}

export interface SignOff {
  current: (Signer & { at: string }) | null;
  history: { action: "signed" | "cancelled"; initials: string; name: string; at: string }[];
}

export type SignOffs = Record<SignOffTarget, SignOff>;

const EMPTY: SignOff = { current: null, history: [] };

export const signOffOf = (all: SignOffs, target: SignOffTarget): SignOff => all[target] ?? EMPTY;

export function sign(all: SignOffs, target: SignOffTarget, by: Signer, at = new Date().toISOString()): SignOffs {
  const was = signOffOf(all, target);
  return { ...all, [target]: { current: { ...by, at }, history: [...was.history, { action: "signed", ...by, at }] } };
}

/** Anyone on the team can cancel; the history says who did. */
export function cancel(all: SignOffs, target: SignOffTarget, by: Signer, at = new Date().toISOString()): SignOffs {
  const was = signOffOf(all, target);
  if (!was.current) return all;
  return { ...all, [target]: { current: null, history: [...was.history, { action: "cancelled", ...by, at }] } };
}
