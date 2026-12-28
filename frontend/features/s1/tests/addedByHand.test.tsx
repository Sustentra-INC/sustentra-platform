/* @vitest-environment jsdom */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ApiError } from "../../../lib/api";
import { addedValueMessage, deleteAddedValue, postAddedValue } from "../api/addedValues";
import { fieldsFromExtraction, handAddedFields, type BackendReviewDecision } from "../api/s1Backend";
import { reviewValuesFromFields } from "../adapters/reviewValueAdapter";
import { BackendPageView } from "../components/BackendPageView";
import { ExtractionReview } from "../components/ExtractionReview";
import { engagementConfig } from "../fixtures/engagementConfig";
import { manufacturerValues } from "../fixtures/extraction/manufacturerValues";
import type { EvidenceItem } from "../types";

vi.mock("../../../lib/api", async (importOriginal) => {
  const real = await importOriginal<typeof import("../../../lib/api")>();
  return { ...real, api: vi.fn().mockResolvedValue({ pages: 1 }) };
});

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});
afterEach(cleanup);

const DOC = { documentId: "DOC-1", filename: "bill.pdf", format: "pdf", uploadedAt: "2026-12-01T00:00:00Z", detectedType: "Natural gas bill" } as unknown as EvidenceItem;
const candidate = (field: string, value: string | null) => ({
  candidate_id: `cand-${field}`,
  document_id: "DOC-1",
  field_name: field,
  display_label: field,
  normalized_value: value,
  unit: null,
  record_index: 1,
});
const decision = (extra: Partial<BackendReviewDecision>): BackendReviewDecision => ({
  candidate_id: "cand-activity_quantity",
  field_name: "activity_quantity",
  decision: "edited",
  reviewed_value: "9011.3",
  live: true,
  ...extra,
});

describe("values added by hand come from the live decisions", () => {
  it("draws a value the reviewer placed where they put it, and lets it be taken back", () => {
    const fields = fieldsFromExtraction(
      { items: [candidate("activity_quantity", "100")] as never, created_at: "x" },
      [
        decision({
          review_decision_id: "rd-1",
          reviewer_entered: true,
          reviewed_location: { kind: "page", page_number: 2, bounding_box: { x: 0.12, y: 0.41, width: 0.18, height: 0.02 } },
        }),
      ],
      "CT-X"
    );
    const [card] = reviewValuesFromFields(fields, [DOC]);
    expect(card.span).toEqual({ page: 2, x: 0.12, y: 0.41, w: 0.18, h: 0.02 });
    expect(card.addedDecisionId).toBe("rd-1");
    expect(card.record.at(-1)).toMatchObject({ action: "added by hand" });
  });

  it("ignores a decision that was taken back, and a marker that retracts one", () => {
    const fields = fieldsFromExtraction(
      { items: [candidate("activity_quantity", "100")] as never, created_at: "x" },
      [
        decision({ review_decision_id: "rd-1", reviewer_entered: true, live: false }),
        decision({ review_decision_id: "rd-2", decision: "retracted", reviewed_value: null, live: false }),
      ],
      "CT-X"
    );
    expect(fields[0].reviewStatus).toBe("unreviewed");
    expect(fields[0].addedDecisionId).toBeUndefined();
  });

  it("builds a card for a record the read missed from its live decision, and none from a retracted or replaced one", () => {
    const base = { reviewer_entered: true, added_by_reviewer: true, reviewed_unit: "MMBtu", added_record: "added-abc", record_index_now: 3, candidate_snapshot: candidate("activity_quantity", null) };
    const built = handAddedFields(
      [
        decision({ ...base, review_decision_id: "rd-live", reviewed_value: 80 }),
        decision({ ...base, review_decision_id: "rd-old", live: false }),
        decision({ ...base, review_decision_id: "rd-gone", decision: "retracted", reviewed_value: null }),
      ],
      "CT-X"
    );
    expect(built).toHaveLength(1);
    expect(built[0]).toMatchObject({ addedByHand: true, addedRecord: "added-abc", addedDecisionId: "rd-live", recordIndex: 3, correctedValue: "80", correctedUnit: "MMBtu" });
    const [card] = reviewValuesFromFields(built, [DOC]);
    expect(card).toMatchObject({ value: "80", unit: "MMBtu", reviewState: "corrected", addedByHand: true, recordIndex: 3 });
  });

  it("marks a hand-added cell or line where the reviewer put it", () => {
    const [cell, line] = reviewValuesFromFields(
      handAddedFields(
        [
          decision({ review_decision_id: "a", reviewer_entered: true, added_by_reviewer: true, candidate_snapshot: candidate("q", null), reviewed_location: { kind: "cell", sheet_name: "Jan", cell_or_range: "B12" } }),
          decision({ review_decision_id: "b", reviewer_entered: true, added_by_reviewer: true, candidate_snapshot: candidate("q", null), reviewed_location: { kind: "line", line: 7 } }),
        ],
        "CT-X"
      ),
      [{ ...DOC, format: "xlsx" } as EvidenceItem]
    );
    expect(cell.anchor).toEqual({ kind: "cell", sheet: "Jan", row: 12, column: 1 });
    expect(line.anchor).toEqual({ kind: "line", line: 7 });
  });
});

describe("the added-values client", () => {
  const fetchMock = vi.fn();
  beforeEach(() => {
    fetchMock.mockReset();
  });

  it("names a refusal by its code", () => {
    expect(addedValueMessage(new ApiError(422, "reason_required", { detail: "reason_required" }, null))).toBe("This replaces a value, so it needs a reason.");
    expect(addedValueMessage(new ApiError(409, "Engagement is archived.", { detail: "Engagement is archived." }, null))).toBe("This engagement is archived, so its values can't change.");
    expect(addedValueMessage(new Error("offline"))).toContain("Check your connection");
  });

  it("posts the body as given, and takes one back by its decision id", async () => {
    const { api } = await import("../../../lib/api");
    await postAddedValue("DOC/1", { field_name: "activity_quantity", record_index: "new", value: "80", location: null });
    expect(api).toHaveBeenLastCalledWith("/documents/DOC%2F1/added-values", {
      method: "POST",
      body: { field_name: "activity_quantity", record_index: "new", value: "80", location: null },
      signal: undefined,
    });
    await deleteAddedValue("DOC/1", "review::1");
    expect(api).toHaveBeenLastCalledWith("/documents/DOC%2F1/added-values/review%3A%3A1", { method: "DELETE", signal: undefined });
  });
});

describe("Add a value", () => {
  it("is offered without the demo gate, and saves live with the field, the record and no place", async () => {
    const onPersistAdd = vi.fn().mockResolvedValue(undefined);
    const first = manufacturerValues.find((v) => v.methodologyFieldId) ?? manufacturerValues[0];
    const values = manufacturerValues.map((v) => ({ ...v, methodologyFieldId: v.methodologyFieldId ?? "activity_quantity" }));
    render(
      <ExtractionReview
        engagement={engagementConfig}
        values={values}
        onValuesChange={vi.fn()}
        initialDocumentId={first.documentId}
        onSaveAsk={vi.fn()}
        onPersistAdd={onPersistAdd}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Add a value" }));
    fireEvent.click(screen.getByRole("button", { name: "Record" }));
    fireEvent.click(screen.getByRole("option", { name: "A new record" }));
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "80" } });
    fireEvent.click(screen.getByRole("button", { name: "Add value" }));
    await waitFor(() => expect(onPersistAdd).toHaveBeenCalledTimes(1));
    expect(onPersistAdd.mock.calls[0][1]).toMatchObject({ value: "80", newRecord: true, place: null });
    expect(onPersistAdd.mock.calls[0][1].fieldName).toBeTruthy();
  });

  it("says why when the server refuses, and stays open", async () => {
    const onPersistAdd = vi.fn().mockRejectedValue(new Error("This replaces a value, so it needs a reason."));
    const values = manufacturerValues.map((v) => ({ ...v, methodologyFieldId: v.methodologyFieldId ?? "activity_quantity" }));
    render(
      <ExtractionReview engagement={engagementConfig} values={values} onValuesChange={vi.fn()} initialDocumentId={values[0].documentId} onSaveAsk={vi.fn()} onPersistAdd={onPersistAdd} />
    );
    fireEvent.click(screen.getByRole("button", { name: "Add a value" }));
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "80" } });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "r" } });
    fireEvent.click(screen.getByRole("button", { name: "Add value" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("This replaces a value, so it needs a reason.");
  });
});

describe("the reason for a value that replaces one", () => {
  const render1 = (onPersistAdd: NonNullable<React.ComponentProps<typeof ExtractionReview>["onPersistAdd"]>, missing = false) => {
    const values = manufacturerValues.map((v) => ({ ...v, methodologyFieldId: "activity_quantity", missing, value: missing ? "" : v.value, recordIndex: null }));
    render(<ExtractionReview engagement={engagementConfig} values={values} onValuesChange={vi.fn()} initialDocumentId={values[0].documentId} onSaveAsk={vi.fn()} onPersistAdd={onPersistAdd} />);
    fireEvent.click(screen.getByRole("button", { name: "Add a value" }));
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "80" } });
  };

  it("is required when the field already has a value, and is sent as note", async () => {
    const onPersistAdd = vi.fn().mockResolvedValue(undefined);
    render1(onPersistAdd);
    expect(screen.getByRole("button", { name: "Add value" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "  The bill says so  " } });
    fireEvent.click(screen.getByRole("button", { name: "Add value" }));
    await waitFor(() => expect(onPersistAdd).toHaveBeenCalledTimes(1));
    expect(onPersistAdd.mock.calls[0][1].note).toBe("The bill says so");
  });

  it("is optional for a value the reading missed, and no empty note is sent", async () => {
    const onPersistAdd = vi.fn().mockResolvedValue(undefined);
    render1(onPersistAdd, true);
    fireEvent.click(screen.getByRole("button", { name: "Add value" }));
    await waitFor(() => expect(onPersistAdd).toHaveBeenCalledTimes(1));
    expect(onPersistAdd.mock.calls[0][1]).not.toHaveProperty("note");
  });

  it("shows the server's refusal of the reason under the form", async () => {
    const onPersistAdd = vi.fn().mockRejectedValue(new Error("The reason can't hold control characters. Retype it."));
    render1(onPersistAdd);
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "ok" } });
    fireEvent.click(screen.getByRole("button", { name: "Add value" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("control characters");
  });

  it("names note_invalid", () => {
    expect(addedValueMessage(new ApiError(422, "note_invalid", { detail: "note_invalid" }, null))).toContain("reason");
  });
});

describe("the highlighter on a page", () => {
  it("saves the box drawn as fractions of the page image", async () => {
    const onAddValue = vi.fn().mockResolvedValue(undefined);
    render(<BackendPageView documentId="DOC" span={null} marks={[]} highlighting onAddValue={onAddValue} fields={[{ fieldName: "activity_quantity", label: "Activity quantity" }]} />);
    const layer = await screen.findByTestId("highlight-layer");
    const sheet = layer.parentElement as HTMLElement;
    sheet.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 2000, right: 1000, bottom: 2000, x: 0, y: 0, toJSON: () => ({}) });
    fireEvent.pointerDown(layer, { clientX: 100, clientY: 400, pointerId: 1 });
    fireEvent.pointerMove(layer, { clientX: 300, clientY: 440, pointerId: 1 });
    fireEvent.pointerUp(layer, { clientX: 300, clientY: 440, pointerId: 1 });
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "9011.3" } });
    fireEvent.click(screen.getByRole("button", { name: "Add value" }));
    await waitFor(() => expect(onAddValue).toHaveBeenCalledTimes(1));
    const entry = onAddValue.mock.calls[0][0];
    expect(entry.fieldName).toBe("activity_quantity");
    expect(entry.place.kind).toBe("page");
    expect(entry.place.page).toBe(1);
    expect(entry.place.region.x).toBeCloseTo(0.1);
    expect(entry.place.region.y).toBeCloseTo(0.2);
    expect(entry.place.region.width).toBeCloseTo(0.2);
    expect(entry.place.region.height).toBeCloseTo(0.02);
  });

  it("offers no box to draw when highlight mode is off", () => {
    render(<BackendPageView documentId="DOC" span={null} marks={[]} onAddValue={vi.fn()} fields={[{ fieldName: "a", label: "A" }]} />);
    expect(screen.queryByTestId("highlight-layer")).toBeNull();
  });
});

describe("a hand-added value after a decision on it (PRO-138 follow-up)", () => {
  const snapshot = { ...candidate("activity_quantity", null), candidate_id: "added-1", normalized_value: "80", unit: "MMBtu" };
  const marked = { candidate_id: "added-1", reviewer_entered: true, added_by_reviewer: true, candidate_snapshot: snapshot };
  const first = decision({ ...marked, review_decision_id: "rd-add", reviewed_value: "80", reviewed_unit: "MMBtu", live: false });
  const after = (extra: Partial<BackendReviewDecision>) =>
    reviewValuesFromFields(handAddedFields([first, decision({ ...marked, review_decision_id: "rd-later", ...extra })], "CT-X"), [DOC]);

  it("keeps its card when accepted, with the value that counts and Remove's decision", () => {
    const [card] = after({ decision: "accepted", reviewed_value: "80", reviewed_unit: "MMBtu" });
    expect(card).toMatchObject({ value: "80", unit: "MMBtu", reviewState: "accepted", addedByHand: true, addedDecisionId: "rd-add", missing: false });
    expect(card.record.map((r) => r.action)).toEqual(["did not find this on the document", "accepted"]);
  });

  it("keeps its card when rejected, with the value Accept would bring back", () => {
    const [card] = after({ decision: "rejected", reviewed_value: null, reviewer_note: "misread" });
    expect(card).toMatchObject({ value: "80", unit: "MMBtu", reviewState: "rejected", addedByHand: true });
    expect(card.record.at(-1)).toMatchObject({ action: "rejected, not used in the calculation", reason: "misread" });
  });

  it("keeps its card, to review, when more evidence is asked for", () => {
    expect(after({ decision: "needs_more_evidence", reviewed_value: null })[0]).toMatchObject({ value: "80", reviewState: "to_review" });
  });

  it("draws nothing once removed", () => {
    expect(after({ decision: "accepted", reviewed_value: "80", live: false })).toEqual([]);
  });

  it("is on the page after a reload, to correct or remove", () => {
    const remove = vi.fn().mockResolvedValue(undefined);
    const values = after({ reviewed_value: "90", reviewed_unit: "MMBtu" });
    render(<ExtractionReview engagement={engagementConfig} values={values} onValuesChange={vi.fn()} initialDocumentId="DOC-1" onSaveAsk={vi.fn()} onPersistRemoveAdded={remove} />);
    expect(screen.getByRole("button", { name: "Correct" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(remove.mock.calls[0][0]).toMatchObject({ addedDecisionId: "rd-later", value: "90" });
  });
});
