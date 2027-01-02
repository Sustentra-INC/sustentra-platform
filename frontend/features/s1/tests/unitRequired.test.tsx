/* @vitest-environment jsdom */
// PRO-138: a value sent with no unit counts in the read's unit, so the three forms that save a value start the Unit box
// with the field's unit and don't save without one. The read keeps a bill's 1,037 therms as 103.7 MMBtu.
import { useState } from "react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { mapBackendCandidateToExtractedField, type BackendExtractionCandidateLike } from "../adapters/fieldAdapter";
import { reviewValuesFromFields } from "../adapters/reviewValueAdapter";
import { fieldsFromExtraction, handAddedFields, type BackendReviewDecision } from "../api/s1Backend";
import { BackendPageView } from "../components/BackendPageView";
import { addableFields, ExtractionReview } from "../components/ExtractionReview";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EvidenceItem } from "../types";
import type { ReviewValue } from "../types/review";

vi.mock("../../../lib/api", async (importOriginal) => {
  const real = await importOriginal<typeof import("../../../lib/api")>();
  return { ...real, api: vi.fn().mockResolvedValue({ pages: 1 }) };
});

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});
afterEach(cleanup);

const DOC = { documentId: "DOC-1", filename: "bill.pdf", format: "pdf", uploadedAt: "2026-12-01T00:00:00Z", detectedType: "Natural gas bill" } as unknown as EvidenceItem;

const candidate = (name: string, value: string | null, unit: string | null = null): BackendExtractionCandidateLike => ({
  candidate_id: name,
  evidence_id: "EV-1",
  document_id: "DOC-1",
  field_name: name,
  display_label: name,
  normalized_value: value,
  unit,
  validation_flags: value === null ? ["field_not_found"] : [],
  source_reference: { text_snippet: name, page_number: 1 },
});

const QUANTITY = candidate("activity_quantity", "103.7", "MMBtu");
const BILL = [QUANTITY, candidate("fuel_type", "natural_gas"), candidate("refrigerant_added", "12", "lb"), candidate("alternate_quantity", null)];
const edited = (unit: string | null): BackendReviewDecision =>
  ({ candidate_id: "activity_quantity", decision: "edited", reviewed_value: 1047, reviewed_unit: unit }) as unknown as BackendReviewDecision;

const leftover = { candidate_id: "fuel_type", decision: "edited", reviewed_value: "natural_gas", reviewed_unit: "therms" } as unknown as BackendReviewDecision;

const values = (reviews: BackendReviewDecision[] = [], items = BILL) =>
  reviewValuesFromFields(
    reviews.length
      ? fieldsFromExtraction({ items } as unknown as Parameters<typeof fieldsFromExtraction>[0], reviews, "CT-S1-FUELQTY")
      : items.map((c) => mapBackendCandidateToExtractedField(c, "CT-S1-FUELQTY")),
    [DOC]
  );

const unitBox = () => screen.getByLabelText("Unit");
const type = (label: string, text: string) => fireEvent.change(screen.getByLabelText(label), { target: { value: text } });
const pick = (label: string) => {
  fireEvent.click(screen.getByRole("button", { name: "What it is" }));
  fireEvent.click(screen.getByRole("option", { name: label }));
};

describe("the unit of a field a value can be added as", () => {
  it("is the corrected one, else the read's, empty when the read found none, and null for a field with no unit", () => {
    const units = (list: ReviewValue[]) => Object.fromEntries(addableFields(list, "DOC-1").map((f) => [f.fieldName, f.unit]));
    expect(units(values())).toEqual({ activity_quantity: "MMBtu", fuel_type: null, refrigerant_added: "lb", alternate_quantity: "" });
    expect(units(values([edited("therms")])).activity_quantity).toBe("therms");
  });
});

/** The three forms: each opens, then answers what it would send. */
const FORMS = {
  "Add value": (list: ReviewValue[]) => {
    const sent = vi.fn().mockResolvedValue(undefined);
    render(<ExtractionReview engagement={engagementConfig} values={list} onValuesChange={vi.fn()} initialDocumentId="DOC-1" onSaveAsk={vi.fn()} onPersistAdd={sent} />);
    fireEvent.click(screen.getByRole("button", { name: "Add a value" }));
    return { sent: () => sent.mock.calls[0]?.[1], submit: () => screen.getByRole("button", { name: "Add value" }) };
  },
  highlighting: async (list: ReviewValue[]) => {
    const sent = vi.fn().mockResolvedValue(undefined);
    render(<BackendPageView documentId="DOC-1" span={null} marks={[]} highlighting onAddValue={sent} fields={addableFields(list, "DOC-1")} />);
    const layer = await screen.findByTestId("highlight-layer");
    (layer.parentElement as HTMLElement).getBoundingClientRect = () => ({ left: 0, top: 0, width: 1000, height: 2000 }) as DOMRect;
    fireEvent.pointerDown(layer, { clientX: 100, clientY: 400, pointerId: 1 });
    fireEvent.pointerUp(layer, { clientX: 300, clientY: 440, pointerId: 1 });
    return { sent: () => sent.mock.calls[0]?.[0], submit: () => screen.getByRole("button", { name: "Add value" }) };
  },
};

describe.each(Object.entries(FORMS))("the Unit box of %s", (_name, open) => {
  const send = async (form: Awaited<ReturnType<(typeof FORMS)["highlighting"]>>) => {
    type("Reason", "the bill says so");
    fireEvent.click(form.submit());
    await waitFor(() => expect(form.sent()).toBeDefined());
    return form.sent();
  };

  it("starts with the chosen field's unit and follows the field", async () => {
    const form = await open(values([edited("therms")]));
    expect(unitBox()).toHaveValue("therms");
    pick("refrigerant_added");
    expect(unitBox()).toHaveValue("lb");
    pick("fuel_type");
    expect(unitBox()).toHaveValue("");
    pick("activity_quantity");
    type("Value", "1048");
    expect(await send(form)).toMatchObject({ fieldName: "activity_quantity", value: "1048", unit: "therms" });
  });

  it("keeps a unit the reviewer typed when another field is picked", async () => {
    const form = await open(values());
    type("Unit", "therms");
    pick("refrigerant_added");
    type("Value", "12");
    expect(await send(form)).toMatchObject({ unit: "therms" });
  });

  it("does not save an empty unit on a field that has one, and follows the field again once emptied", async () => {
    const form = await open(values());
    type("Value", "1048");
    type("Reason", "the bill says so");
    type("Unit", " ");
    expect(form.submit()).toBeDisabled();
    fireEvent.submit(form.submit().closest("form")!);
    expect(form.sent()).toBeUndefined();
    pick("refrigerant_added");
    expect(unitBox()).toHaveValue("lb");
    pick("alternate_quantity"); // the read did not find it: it has a unit, none known yet
    expect(unitBox()).toHaveValue("");
    expect(form.submit()).toBeDisabled();
  });

  it("drops a typed unit when the field picked has none", async () => {
    const form = await open(values());
    type("Unit", "therms");
    pick("fuel_type");
    expect(unitBox()).toHaveValue("");
    pick("activity_quantity");
    expect(unitBox()).toHaveValue("MMBtu");
  });

  it("does not carry a stored unit on a field that has none", async () => {
    const form = await open(values([leftover], [candidate("fuel_type", "natural_gas")]));
    expect(unitBox()).toHaveValue("");
    type("Value", "diesel");
    expect(await send(form)).toMatchObject({ unit: "" });
  });

  it("asks for no unit on a field that has none", async () => {
    const form = await open(values());
    pick("fuel_type");
    type("Value", "diesel");
    const entry = await send(form);
    expect(entry).toMatchObject({ fieldName: "fuel_type", unit: "" });
  });
});

/** The screen keeping what is corrected on it, with no server. */
function Page({ start }: { start: ReviewValue[] }) {
  const [list, setList] = useState(start);
  return <ExtractionReview engagement={engagementConfig} values={list} onValuesChange={setList} initialDocumentId="DOC-1" onSaveAsk={vi.fn()} />;
}

describe("the Unit box of Correct", () => {
  function open(list: ReviewValue[]) {
    const sent = vi.fn().mockResolvedValue(undefined);
    render(<ExtractionReview engagement={engagementConfig} values={list} onValuesChange={vi.fn()} initialDocumentId="DOC-1" onSaveAsk={vi.fn()} onPersistCorrect={sent} />);
    fireEvent.click(screen.getAllByRole("button", { name: /^(Correct|Enter value)$/ })[0]);
    return sent;
  }
  const save = () => screen.getByRole("button", { name: "Save correction" });
  const only = (c: BackendExtractionCandidateLike, reviews: BackendReviewDecision[] = []) => values(reviews, [c]);

  it.each([
    ["a first correction", [], "MMBtu"],
    ["a second one", [edited("therms")], "therms"],
  ])("sends the unit on screen with %s of the number alone", (_when, reviews, unit) => {
    const sent = open(only(QUANTITY, reviews));
    expect(unitBox()).toHaveValue(unit);
    type("Value", "1048");
    type("Reason", "the bill says so");
    fireEvent.click(save());
    expect(sent.mock.calls[0][1]).toEqual({ value: "1048", unit });
  });

  it("does not save with the unit cleared", () => {
    const sent = open(only(QUANTITY, [edited("therms")]));
    type("Value", "1048");
    type("Reason", "the bill says so");
    type("Unit", "");
    expect(unitBox()).toBeRequired();
    expect(save()).toBeDisabled();
    fireEvent.submit(save().closest("form")!);
    expect(sent).not.toHaveBeenCalled();
  });

  it("asks for the unit of a quantity the read did not find", () => {
    const sent = open(only(candidate("activity_quantity", null)));
    type("Value", "1048");
    expect(save()).toBeDisabled();
    type("Unit", "therms");
    fireEvent.click(save());
    expect(sent.mock.calls[0][1]).toEqual({ value: "1048", unit: "therms" });
  });

  it("asks for no unit on a field that has none", () => {
    const sent = open(only(candidate("fuel_type", "natural_gas")));
    type("Value", "diesel");
    type("Reason", "the bill says so");
    expect(unitBox()).not.toBeRequired();
    fireEvent.click(save());
    expect(sent.mock.calls[0][1]).toEqual({ value: "diesel", unit: "" });
  });

  it("lets a stored unit on a field that has none be cleared", () => {
    const sent = open(values([leftover], [candidate("fuel_type", "natural_gas")]));
    expect(unitBox()).toHaveValue("therms");
    type("Unit", "");
    type("Reason", "no unit on a fuel");
    expect(unitBox()).not.toBeRequired();
    fireEvent.click(save());
    expect(sent.mock.calls[0][1]).toEqual({ value: "natural_gas", unit: "" });
  });

  it("can take back a unit typed on a field that has none, right after saving it", () => {
    render(<Page start={only(candidate("fuel_type", "natural_gas"))} />);
    const correct = (unit: string) => {
      fireEvent.click(screen.getByRole("button", { name: "Correct" }));
      type("Unit", unit);
      type("Reason", "typed by mistake");
    };
    correct("therms");
    fireEvent.click(save());
    correct("");
    expect(unitBox()).not.toBeRequired();
    expect(save()).toBeEnabled();
  });
});

describe("a value added by hand on a field that has no unit", () => {
  const added = (unit: string | null) =>
    handAddedFields(
      [{ candidate_id: "added-1", decision: "edited", reviewed_value: "Kent", reviewed_unit: unit, live: true, reviewer_entered: true, added_by_reviewer: true,
         candidate_snapshot: { ...candidate("facility_name", null, "therms"), candidate_id: "added-1" } } as unknown as BackendReviewDecision],
      "CT-S1-FUELQTY"
    );

  it("does not get the unit back from how it was first added", () => {
    expect(reviewValuesFromFields(added(null), [DOC])[0]).toMatchObject({ value: "Kent", unit: "" });
    expect(reviewValuesFromFields(added("therms"), [DOC])[0]).toMatchObject({ unit: "therms", readUnit: "" });
  });
});

describe("what a corrected card says the value was", () => {
  const card = (items: BackendExtractionCandidateLike[], reviews: BackendReviewDecision[]) =>
    render(<ExtractionReview engagement={engagementConfig} values={values(reviews, items)} onValuesChange={vi.fn()} initialDocumentId="DOC-1" onSaveAsk={vi.fn()} />);

  it("is the read's value in the read's unit", () => {
    card([QUANTITY], [edited("therms")]);
    expect(screen.getByText("was 103.7 MMBtu")).toBeInTheDocument();
  });

  it("is the value as printed where the untouched card shows it as printed", () => {
    const printed = [
      { ...QUANTITY, normalized_value: 103.7, raw_value: "1,037", validation_flags: ["unit_converted"], printed_unit: "therms" },
      { ...candidate("activity_unit", "MMBtu"), raw_value: "therms" },
    ] as unknown as BackendExtractionCandidateLike[];
    card(printed, [edited("therms")]);
    expect(screen.getByText("was 1,037 therms")).toBeInTheDocument();
  });

  it("is the same once corrected on the page", () => {
    render(<Page start={values([], [QUANTITY])} />);
    fireEvent.click(screen.getByRole("button", { name: "Correct" }));
    type("Value", "1048");
    type("Unit", "therms");
    type("Reason", "the bill says so");
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    expect(screen.getByText("was 103.7 MMBtu")).toBeInTheDocument();
  });
});
