import { fireEvent, within } from "@testing-library/react";

const open = (button: HTMLElement) => {
  if (button.getAttribute("aria-expanded") !== "true") fireEvent.click(button);
};

/** Unfolds a Scope 1 category's rows and gives its calculation lines' buttons, in the order drawn. */
export function scope1Lines(boxes: HTMLElement, category: string): HTMLElement[] {
  const table = within(boxes).getByRole("button", { name: "Scope 1" }).closest<HTMLElement>(".s1-vp-box")!;
  open(within(table).getByRole("button", { name: category }));
  table.querySelectorAll<HTMLElement>(".s1-vp-fold--2 .s1-vp-foldbtn").forEach(open);
  const rows = [...table.querySelectorAll<HTMLElement>("tbody > tr")];
  const from = rows.findIndex((r) => r.classList.contains("s1-vp-fold--1") && r.textContent!.includes(category));
  const to = rows.findIndex((r, i) => i > from && !r.classList.contains("s1-vp-line") && !r.classList.contains("s1-vp-fold--2") && !r.classList.contains("s1-vw-inputs-row"));
  return rows.slice(from + 1, to).flatMap((r) => [...r.querySelectorAll<HTMLElement>(".s1-vw-rowbtn")]);
}

/** Opens the calculation panel from a category's first line (or the line named). */
export function openScope1(boxes: HTMLElement, category: string, line?: string | RegExp): HTMLElement {
  const lines = scope1Lines(boxes, category);
  const button = line === undefined ? lines[0]! : lines.find((b) => (typeof line === "string" ? b.textContent === line : line.test(b.textContent!)))!;
  fireEvent.click(button);
  return button;
}

/** Scope 2's location-based box starts folded: opens it. */
export function openScope2(boxes: HTMLElement) {
  open(within(boxes).getAllByRole("button", { name: /^Scope 2.*location-based/i }).find((b) => b.hasAttribute("aria-controls"))!);
}
