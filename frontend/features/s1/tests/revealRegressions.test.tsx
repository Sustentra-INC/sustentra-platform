/* @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const content = vi.hoisted(() => ({ body: {} as unknown }));
vi.mock("../../../lib/api", () => ({ api: vi.fn(() => Promise.resolve(content.body)), apiPath: (path: string) => path }));

import { DocumentContentView } from "../components/DocumentContentView";
import type { DocumentRecord, RecordFields } from "../document-panel/recordClient";
import { toForm } from "../document-panel/recordForm";
import { RecordCard } from "../document-panel/RecordCard";
import { RecordReview } from "../document-panel/RecordReview";
import type { DocumentRecordState } from "../document-panel/useDocumentRecord";
import type { ReviewValue } from "../types/review";

/** Bringing the quantity's cell into view leaves what already worked alone. */

const FIELDS: RecordFields = { category: "stationary", quantity_label: "Fuel quantity", quantity_second_label: "Fuel quantity (second)", level2: false, reference_labels: [], add_a_value: [] };
const RECORD: DocumentRecord = {
  fuel: "Natural gas", date_kind: "period", period_start: "2025-01-01", period_end: "2025-12-31", date: null, fuel_location: null, period_location: null, date_location: null,
  quantity: { number: 500, unit: "therms", number_location: null, unit_location: null }, quantity_second: null, description: null, reference: [], other_values: [],
};
const state = {
  form: toForm(RECORD, [], false), answer: { fields: FIELDS, quantity_gap: null, printed_totals: [] }, accepted: null, missing: new Set(), invalid: new Map(), notice: null, save: "idle", change: () => undefined,
} as unknown as DocumentRecordState;

const scrolled = vi.fn();
beforeEach(() => {
  Element.prototype.scrollIntoView = function () { scrolled(this); };
});
afterEach(() => {
  cleanup();
  scrolled.mockReset();
});

it("still scrolls to a CSV row marked as a whole, which has no cell to single out", async () => {
  content.body = { kind: "sheets", truncated: false, sheets: [{ name: null, columns: 2, rows: [{ number: 1, cells: ["500", "500"] }] }] };
  const marks = [{ id: "q", label: "Fuel quantity", reviewState: "to_review" as const, span: null, rawText: "500", anchor: { kind: "row" as const, row: 1 } }];
  const view = (selectedId: string | null) => <DocumentContentView documentId="D" marks={marks} selectedId={selectedId} goTo={selectedId ? {} : null} reveal={selectedId ? ["q"] : undefined} />;
  const shown = render(view(null));
  await waitFor(() => expect(document.querySelector("table")).toBeTruthy());
  shown.rerender(view("q"));
  expect(scrolled).toHaveBeenCalledWith(screen.getByRole("button", { name: /Fuel quantity/ }));
});

it("does not ask again for the value when the window returns to the box that had focus", () => {
  const asked = vi.fn();
  render(<RecordCard state={state} selected={null} onSelect={asked} />);
  const box = screen.getByRole("textbox", { name: "Fuel quantity" });
  box.focus();
  expect(asked).toHaveBeenCalledTimes(1);
  // Leaving the window blurs the box while it stays the active element; coming back focuses it again.
  fireEvent.blur(box);
  fireEvent.focus(box);
  expect(asked).toHaveBeenCalledTimes(1);
  fireEvent.click(box);
  expect(asked).toHaveBeenCalledTimes(2);
  // A real move away and back is a new request.
  screen.getByRole("textbox", { name: "Fuel quantity unit" }).focus();
  box.focus();
  expect(asked).toHaveBeenCalledTimes(4);
});

it("does not re-centre a text file each time the box is clicked", async () => {
  content.body = { kind: "lines", truncated: false, lines: ["Used 500 therms"] };
  const reading = { id: "r", documentId: "D", methodologyFieldId: "activity_quantity", recordIndex: 1, value: "500", unit: "therms", page: 1, record: [], reviewState: "to_review", rawText: "500", anchor: { kind: "line", line: 1 } } as unknown as ReviewValue;
  render(<RecordReview file={{ documentId: "D", filename: "gas.txt", format: "other" }} state={state} readings={[reading]} />);
  await waitFor(() => expect(document.querySelector("[data-line]")).toBeTruthy());
  const box = screen.getByRole("textbox", { name: "Fuel quantity" });
  box.focus();
  await waitFor(() => expect(scrolled).toHaveBeenCalledTimes(1));
  fireEvent.click(box);
  fireEvent.click(box);
  expect(scrolled).toHaveBeenCalledTimes(1);
});
