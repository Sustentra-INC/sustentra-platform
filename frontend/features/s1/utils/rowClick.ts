import type { MouseEvent } from "react";

/** What a click on a row leaves alone: its own controls. */
const OWN_CONTROLS =
  "a, button, input, select, textarea, label, summary, [role='button'], [role='menu'], [role='listbox'], [role='dialog']";

/** Menus, lists and popovers that float over the page and close on a click outside them. */
const FLOATING = ".s1-menu__panel, .s1-dd__panel, .s1-explain__panel, .s1-cp-pop, .s1-drp__panel";

// Seen as the pointer goes down: by the click, the layer it dismisses is already gone.
let floating: Element[] = [];
if (typeof document !== "undefined") {
  document.addEventListener("pointerdown", () => void (floating = [...document.querySelectorAll(FLOATING)]), true);
}

/**
 * A click anywhere on a row opens it (PRO-163). Not one that dismisses an open menu or popover, not one on a control inside it, not one that only bubbled up through
 * React from a window drawn elsewhere (a menu, a popover), not the end of selecting text in the row, and not the second
 * click of a double click (it would close what the first opened). The row's own button stays the keyboard's way in.
 */
export function rowClick(open: () => void) {
  return (event: MouseEvent<HTMLElement>) => {
    const row = event.currentTarget;
    const at = event.target as Element;
    const dismissing = floating.some((layer) => !layer.contains(row));
    floating = [];
    if (dismissing) return;
    if (event.detail > 1 || !row.contains(at) || at.closest(OWN_CONTROLS)) return;
    const selected = window.getSelection();
    if (selected && !selected.isCollapsed && selected.toString() && row.contains(selected.anchorNode)) return;
    open();
  };
}
