import { flushSync } from "react-dom";

/** The record card's two quantity boxes, by `data-field`. */
const BOXES = ["quantity", "quantity_second"];

/**
 * Draws with `show`, which exchanges the two quantities' boxes: a cursor in one of them goes to the same part (number or
 * unit) of the box that holds its quantity now, with the same selection. Drawn at once, so no key lands in between.
 */
export function keepingCaret(show: () => void): void {
  const at = document.activeElement;
  const field = at instanceof HTMLInputElement ? at.closest<HTMLElement>("[data-field]") : null;
  const from = BOXES.indexOf(field?.dataset.field ?? "");
  const card = field?.closest(".s1-dp-card");
  if (!(at instanceof HTMLInputElement) || !card || from < 0) return show();
  const part = at.closest(".s1-dp-boxwrap--unit") ? "unit" : "number";
  const { selectionStart, selectionEnd, selectionDirection } = at;
  flushSync(show);
  const to = card.querySelector<HTMLInputElement>(`[data-field="${BOXES[1 - from]}"] .s1-dp-boxwrap--${part} input`);
  // no box holds it now: better no cursor than one on the other quantity
  if (!to) return at.blur();
  to.focus({ preventScroll: true });
  to.setSelectionRange(selectionStart, selectionEnd, selectionDirection ?? undefined);
}
