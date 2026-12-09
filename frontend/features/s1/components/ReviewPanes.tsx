"use client";

import { useState } from "react";

import { IconChevronLeft, IconChevronRight } from "./icons";

/** Which side panes of the document review are folded to their edge. */
export interface ReviewPanes {
  list: boolean;
  panel: boolean;
}

const storageKey = (user: string) => `s1.review.panes.${user}`;

function read(user: string): ReviewPanes {
  try {
    const saved = JSON.parse(window.localStorage.getItem(storageKey(user)) ?? "null") as Partial<ReviewPanes> | null;
    return { list: saved?.list === true, panel: saved?.panel === true };
  } catch {
    return { list: false, panel: false }; // storage blocked or unreadable: both panes open
  }
}

/**
 * The document review's left list and right panel, each folded to its edge with one click and brought back with one
 * click. The choice is kept per signed-in person in this browser.
 */
export function useReviewPanes(user: string | null | undefined) {
  const who = user || "anonymous";
  const [panes, setPanes] = useState<ReviewPanes>(() => read(who));
  const toggle = (pane: keyof ReviewPanes) => {
    const next = { ...panes, [pane]: !panes[pane] };
    setPanes(next);
    try {
      window.localStorage.setItem(storageKey(who), JSON.stringify(next));
    } catch {
      /* not remembered */
    }
    // The button that was clicked is hidden now: focus goes to the one that undoes it.
    window.requestAnimationFrame(() =>
      document.querySelector<HTMLElement>(`[data-pane-toggle="${pane}"][aria-expanded="${panes[pane]}"]`)?.focus()
    );
  };
  return { panes, toggle };
}

/** The button that folds a side pane to its edge, and the one at the edge that brings it back. */
export function PaneToggle({ side, folded, onToggle }: { side: "list" | "panel"; folded: boolean; onToggle: () => void }) {
  const name = side === "list" ? "document list" : "review panel";
  const label = `${folded ? "Show" : "Hide"} ${name}`;
  // The arrow points the way the pane moves: the list folds left, the panel folds right; showing reverses it.
  const left = side === "list" ? !folded : folded;
  return (
    <button className="s1-xr-pane-toggle" type="button" aria-label={label} aria-expanded={!folded} data-pane-toggle={side} title={label} onClick={onToggle}>
      {left ? <IconChevronLeft size={16} /> : <IconChevronRight size={16} />}
    </button>
  );
}
