import type { ReactNode } from "react";

import type { StateDimension } from "../types";
import { STATE_ROLE_BY_PAIR, type StateRole } from "../constants/stateIndicators";
import { showHoverText } from "../utils/placeHoverText";

interface StateIndicatorProps {
  dimension: StateDimension;
  value: string;
  /** Text, or text with parts a tight layout can hide (the reviewer sign-off's date). */
  label: ReactNode;
  explain?: string;
}

export function StateIndicator({ dimension, value, label, explain }: StateIndicatorProps) {
  const role = STATE_ROLE_BY_PAIR[dimension]?.[value] ?? "unmapped";
  const displayLabel = role === "unmapped" ? <>unmapped: {label}</> : label;

  return (
    <span
      className={`s1-state s1-state--${role satisfies StateRole | "unmapped"} ${explain ? "s1-state--explained" : ""}`}
      tabIndex={explain ? 0 : undefined}
      onMouseEnter={explain ? (e) => showHoverText(e.currentTarget) : undefined}
      onFocus={explain ? (e) => showHoverText(e.currentTarget) : undefined}
    >
      {displayLabel}
      {explain ? <span className="s1-tooltip" role="tooltip">{explain}</span> : null}
    </span>
  );
}
