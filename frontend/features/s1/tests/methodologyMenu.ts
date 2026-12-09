import { fireEvent, within } from "@testing-library/react";

/**
 * Picks one of a Methodology row's actions: its own button (Edit, Reject, Revert, Remove row). The row has no "⋯" menu.
 */
export function rowAction(scope: HTMLElement, action: string, label: string) {
  fireEvent.click(within(scope).getByRole("button", { name: `${action}: ${label}` }));
}

/** The actions a row offers as buttons, in order (Accept, Edit, Reject, Revert, Remove row). */
export function menuItems(scope: HTMLElement, label: string): string[] {
  return ["Accept", "Edit", "Reject", "Revert", "Remove row"].filter((a) => within(scope).queryByRole("button", { name: `${a}: ${label}` }));
}
