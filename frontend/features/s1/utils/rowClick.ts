import type { MouseEvent } from "react";

/** What a click on a row leaves alone: its own controls and the areas that hold them. */
const OWN_CONTROLS =
  "a, button, input, select, textarea, label, summary, [role='button'], [role='menu'], [role='listbox'], [role='dialog'], .s1-signoff, .s1-et-doc__accept, .s1-et-actions, .s1-cp-notes-col";

/**
 * A click anywhere on a row opens it (PRO-163). Not one on a control inside it, not one that only bubbled up through
 * React from a window drawn elsewhere (a menu, a popover), not the end of selecting text in the row, and not the second
 * click of a double click (it would close what the first opened). The row's own button stays the keyboard's way in.
 */
export function rowClick(open: () => void) {
  return (event: MouseEvent<HTMLElement>) => {
    const row = event.currentTarget;
    const at = event.target as Element;
    if (event.detail > 1 || !row.contains(at) || at.closest(OWN_CONTROLS)) return;
    const selected = window.getSelection();
    if (selected && !selected.isCollapsed && selected.toString() && row.contains(selected.anchorNode)) return;
    open();
  };
}
