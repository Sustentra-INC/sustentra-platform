import type { Tone, WhoBadge } from "../constants/statusWords";

/** A status mark: one shape per colour, so it reads without colour. With a `label` it stands alone and is named (the
 *  `title` shows on hover); without one its word is written beside it and the mark is hidden from screen readers. */
export function StatusMark({ tone, label, title = label }: { tone: Tone; label?: string; title?: string }) {
  const named = label ? ({ role: "img", "aria-label": label, title } as const) : ({ "aria-hidden": true } as const);
  return (
    <span className="s1-mark" {...named}>
      <span className={`s1-mark__shape s1-mark__shape--${tone}`} />
    </span>
  );
}

/** Who did it: a person's initials, or the Sustentra mark with no circle. The word is written beside it. */
export function WhoMark({ badge }: { badge: WhoBadge }) {
  if (badge.kind === "sustentra") {
    return (
      // eslint-disable-next-line @next/next/no-img-element
      <img className="s1-whomark__logo" src="/sustentra-mark.png" alt="" />
    );
  }
  return <span className={`s1-team-avatar s1-team-avatar--sm s1-whomark--${badge.kind}`}>{badge.initials}</span>;
}
