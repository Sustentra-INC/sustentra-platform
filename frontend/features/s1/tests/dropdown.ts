import { fireEvent } from "@testing-library/react";

/**
 * The shared Dropdown in tests (it replaced the native selects in S-12b): its field is a button that opens a listbox.
 * These read and choose by the option's value, as a test did with a select's `value`.
 */

const options = () => [...document.querySelectorAll<HTMLElement>('[role="listbox"] [role="option"]')];

/** The chosen value ("" when nothing is chosen). */
export const valueOf = (field: HTMLElement): string => field.getAttribute("data-value") ?? "";

/** The words the field shows: the chosen option's label, or the placeholder. */
export const shownIn = (field: HTMLElement): string => (field.querySelector(".s1-dd__label")?.textContent ?? "").trim();

/** Opens the field and returns its options (value and label), then closes it again. */
export function optionsOf(field: HTMLElement): { value: string; label: string; disabled: boolean }[] {
  fireEvent.click(field);
  const list = options().map((o) => ({ value: o.getAttribute("data-value") ?? "", label: (o.querySelector(".s1-dd__opt-primary")?.textContent ?? "").trim(), disabled: o.getAttribute("aria-disabled") === "true" }));
  fireEvent.click(field);
  return list;
}

/** Chooses the option with this value (as picking it in the open list does). */
export function choose(field: HTMLElement, value: string): void {
  fireEvent.click(field);
  const option = options().find((o) => o.getAttribute("data-value") === value);
  if (!option) throw new Error(`No option "${value}" in: ${options().map((o) => o.getAttribute("data-value")).join(", ")}`);
  fireEvent.click(option);
}
