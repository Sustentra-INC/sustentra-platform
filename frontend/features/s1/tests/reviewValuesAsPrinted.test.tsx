/* @vitest-environment jsdom */
import { describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";

import { encodeReviewCandidateToken, type BackendExtractionCandidateLike } from "../adapters/fieldAdapter";
import { reviewValuesFromFields } from "../adapters/reviewValueAdapter";
import { EvidenceRequests } from "../components/EvidenceRequests";
import { ExtractionReview, twoQuantities } from "../components/ExtractionReview";
import { asPrinted, toForm, toRecord } from "../document-panel/recordForm";
import { engagementConfig } from "../fixtures/engagementConfig";
import { coverageRules } from "../fixtures/verification/coverageRules";
import { useRequestsStore } from "../requests/requestsStore";
import type { DocumentRecord, RecordFields } from "../document-panel/recordClient";
import type { EvidenceItem, ExtractedField } from "../types";
import type { ReviewValue } from "../types/review";
import { formatDocumentPeriod, formatPrintedDate, periodAsData, readablePeriod } from "../utils/formatPeriod";
import { demoTreeApi } from "./demoRequestTree";

/**
 * Staging's cards read the way the demo's do, as the document prints them: "182,400 kWh",
 * "01 Feb 2025", a group headed "Feb 2025". The value Accept and Correct record stays the one
 * the extraction normalised (182.4 MWh, 2025-02-01).
 */
describe("a document's dates as a person reads them", () => {
  it("heads a whole month, quarter or year by its name, and other spans by their days", () => {
    expect(formatDocumentPeriod("2025-02-01", "2025-02-28")).toBe("Feb 2025");
    expect(formatDocumentPeriod("2025-01-01", "2025-03-31")).toBe("Q1 2025");
    expect(formatDocumentPeriod("2025-01-01", "2025-12-31")).toBe("FY2025");
    expect(formatDocumentPeriod("2025-01-15", "2025-02-14")).toBe("15 Jan – 14 Feb 2025");
    expect(formatDocumentPeriod("2024-12-15", "2025-01-14")).toBe("15 Dec 2024 – 14 Jan 2025");
    expect(formatDocumentPeriod("2024-03-05", "2024-03-05")).toBe("05 Mar 2024");
    expect(formatDocumentPeriod("Feb 2025", "Mar 2025")).toBe("Feb 2025 – Mar 2025");
  });

  it("shows a period kept as data the way a person reads it, and anything else as it is", () => {
    expect(readablePeriod("2025-02-01 to 2025-02-28")).toBe("Feb 2025");
    expect(readablePeriod("2024-03-02 to 2024-03-05")).toBe("02 Mar – 05 Mar 2024");
    expect(readablePeriod("2025-03-14")).toBe("14 Mar 2025");
    expect(readablePeriod("2025-02-01 to ?")).toBe("01 Feb 2025 – end not read");
    expect(readablePeriod("? to 2025-02-28")).toBe("start not read – 28 Feb 2025");
    // A missing end is worded, never a "?".
    expect(readablePeriod("2025-02-01 to end not read")).toBe("01 Feb 2025 – end not read");
    expect(readablePeriod("start not read to 2025-02-28")).toBe("start not read – 28 Feb 2025");
    expect(periodAsData("2025-02-01", undefined)).toBe("2025-02-01 to end not read");
    expect(periodAsData(null, "2025-02-28")).toBe("start not read to 2025-02-28");
    expect(periodAsData(null, null)).toBe("");
    expect(readablePeriod(periodAsData(null, undefined))).toBe("");
    expect(periodAsData("2025-02-01", undefined)).not.toContain("?");
    // The demo's periods, and anything not a date, are left as they are.
    for (const as of ["Aug 2025", "FY2025", "unknown", "Several service periods", "Period not extracted"]) expect(readablePeriod(as)).toBe(as);
  });

  it("prints a date the way a bill does, and leaves anything else as read", () => {
    expect(formatPrintedDate("2025-02-01")).toBe("01 Feb 2025");
    expect(formatPrintedDate("2025-02-30")).toBe("2025-02-30");
    expect(formatPrintedDate("ACC-2231-77")).toBe("ACC-2231-77");
  });
});

const EV = "EV-1";
function candidate(
  name: string,
  raw: string | number | null,
  normalized: string | number | null,
  extra: Partial<BackendExtractionCandidateLike> = {},
  record = ""
): BackendExtractionCandidateLike {
  return {
    candidate_id: `candidate::${EV}::DOC-1::${name}${record}`, evidence_id: EV, document_id: "DOC-1", field_name: name,
    display_label: name, raw_value: raw, normalized_value: normalized, unit: null, ...extra,
  };
}
function field(c: BackendExtractionCandidateLike, extra: Partial<ExtractedField> = {}): ExtractedField {
  const value = c.normalized_value === null ? null : String(c.normalized_value);
  return {
    documentId: "DOC-1", canonicalTypeId: "CT-S2-ELEC", fieldKey: `candidate:${c.candidate_id}`,
    reviewToken: encodeReviewCandidateToken(c), fieldLabel: c.display_label, value, unit: c.unit,
    valueProperties: [], fieldState: value === null ? "missing_requestable" : "populated", snippet: null,
    snippetContext: null, location: null, reviewStatus: "unreviewed", correctedValue: null, valueOrigin: "extracted",
    ...extra,
  };
}
const DOC = { documentId: "DOC-1", filename: "kent_electric_feb_2025.pdf", format: "pdf", uploadedAt: "2026-10-20T09:00:00Z",
  detectedType: "Electricity bill" } as unknown as EvidenceItem;

const bill = () =>
  reviewValuesFromFields(
    [
      field(candidate("activity_quantity", "182,400", 182.4, { unit: "MWh", validation_flags: ["unit_converted"] }), { printedUnit: "kWh" }),
      field(candidate("activity_unit", "kWh", "MWh", { validation_flags: ["unit_converted"] })),
      field(candidate("service_period_start", "02/01/2025", "2025-02-01")),
      field(candidate("service_period_end", "02/28/2025", "2025-02-28")),
      field(candidate("account_number", "1234567", "1234567")),
    ],
    [DOC]
  );

describe("backend values as printed", () => {
  it("shows a converted quantity as read, with what the calculation uses kept as the value", () => {
    const [quantity, unit, start, , account] = bill();
    expect(quantity).toMatchObject({ value: "182.4", unit: "MWh", asPrinted: { value: "182,400", unit: "kWh", converted: true } });
    expect(unit).toMatchObject({ value: "MWh", asPrinted: { value: "kWh", unit: "", converted: true } });
    expect(start).toMatchObject({ value: "2025-02-01", asPrinted: { value: "01 Feb 2025", unit: "" } });
    // An account number is text, never a number to group.
    expect(account.asPrinted).toBeUndefined();
    // The period stays data (a request raised from the card saves it); the screens show it readably.
    expect(new Set(bill().map((v) => v.period))).toEqual(new Set(["2025-02-01 to 2025-02-28"]));
    expect(readablePeriod(quantity.period)).toBe("Feb 2025");
  });

  it("groups the thousands of a quantity read as it is, and leaves a correction as typed", () => {
    const [litres, corrected, small] = reviewValuesFromFields(
      [
        field(candidate("activity_quantity", "1250.5", 1250.5, { unit: "gal" }, "::r1")),
        field(candidate("activity_quantity", "2400", 2400, { unit: "gal" }, "::r2"), { reviewStatus: "corrected", correctedValue: "2500" }),
        field(candidate("activity_quantity", "980", 980, { unit: "gal" }, "::r3")),
      ],
      [DOC]
    );
    expect(litres.asPrinted).toEqual({ value: "1,250.5", unit: "gal" });
    expect(corrected).toMatchObject({ value: "2500", asPrinted: undefined });
    expect(small.asPrinted).toBeUndefined();
  });

  it("shows a bill's second quantity in the unit it is counted in, never in the first one's unit", () => {
    const values = reviewValuesFromFields(
      [
        field(candidate("activity_quantity", "1,000", 1000, { unit: "ccf" })),
        field(candidate("activity_unit", "ccf", "ccf")),
        field(candidate("alternate_quantity", "1,037", 103.7, { unit: "MMBtu", validation_flags: ["unit_converted"] })),
        field(candidate("quantity_basis", "alternate", "alternate", { validation_flags: ["two_quantities"] })),
      ],
      [DOC]
    );
    const [first, , second, basis] = values;
    // The Quantity to count buttons.
    expect(twoQuantities(values, basis)).toEqual({ primary: "1,000 ccf", alternate: "103.7 MMBtu" });
    // Accepted values and Data point review.
    expect(asPrinted("activity_quantity", "1000", "ccf", values)).toEqual({ number: "1,000", unit: "ccf" });
    expect(asPrinted("alternate_quantity", "103.7", "MMBtu", values)).toEqual({ number: "103.7", unit: "MMBtu" });
    expect([first.asPrinted?.unit, second.asPrinted]).toEqual(["ccf", undefined]);

    // The boxes: unedited, each goes back as it was read; edited, in the unit the box shows; and an edit undone is the read again.
    const pair = { number_location: null, unit_location: null };
    const record: DocumentRecord = {
      fuel: "Natural gas", date_kind: "period", period_start: "2025-01-01", period_end: "2025-01-31", date: null, fuel_location: null, period_location: null, date_location: null,
      quantity: { number: 1000, unit: "ccf", ...pair }, quantity_second: { number: 103.7, unit: "MMBtu", ...pair }, other_values: [], description: null, reference: [],
    };
    const fields: RecordFields = { category: "stationary", quantity_label: "Fuel quantity", quantity_second_label: "Second", level2: true, reference_labels: [], add_a_value: [] };
    const form = toForm(record, values);
    expect([form.quantity, form.second].map((p) => `${p?.number} ${p?.unit}`)).toEqual(["1,000 ccf", "103.7 MMBtu"]);
    expect(toRecord(form, fields, values)).toEqual(record);
    const edited = toRecord({ ...form, second: { ...form.second!, number: "104" } }, fields, values);
    expect(edited.quantity_second).toMatchObject({ number: "104", unit: "MMBtu" });
    expect(toRecord({ ...form, quantity: { ...form.quantity, number: "1,040" } }, fields, values).quantity).toMatchObject({ number: "1,040", unit: "ccf" });
    const redone = toForm({ ...record, quantity_second: { number: 104, unit: "MMBtu", ...pair } }, values);
    expect(`${redone.second?.number} ${redone.second?.unit}`).toBe("104 MMBtu");
  });

  it("takes each record's own printed unit on a log of several", () => {
    const values = reviewValuesFromFields(
      [
        field(candidate("activity_quantity", "41,200", 41.2, { unit: "MWh", validation_flags: ["unit_converted"] }, "::r1")),
        field(candidate("activity_unit", "kWh", "MWh", { validation_flags: ["unit_converted"] }, "::r1")),
        field(candidate("activity_quantity", "3", 3000, { unit: "MWh", validation_flags: ["unit_converted"] }, "::r2")),
        field(candidate("activity_unit", "GWh", "MWh", { validation_flags: ["unit_converted"] }, "::r2")),
      ],
      [DOC]
    );
    expect(values.filter((v) => v.unit === "MWh").map((v) => v.asPrinted)).toEqual([
      { value: "41,200", unit: "kWh", converted: true, unitGuessed: true },
      { value: "3", unit: "GWh", converted: true, unitGuessed: true },
    ]);
  });

  it("says which end of a period was not read", () => {
    const [only] = reviewValuesFromFields([field(candidate("service_period_start", "02/01/2025", "2025-02-01"))], [DOC]);
    expect(only.period).toBe("2025-02-01 to end not read");
    expect(readablePeriod(only.period)).toBe("01 Feb 2025 – end not read");
  });
});

describe("a backend card as printed", () => {
  function renderBill(onPersistAccept = vi.fn(() => Promise.resolve()), onSaveAsk = vi.fn(), read: () => ReviewValue[] = bill, onPersistCorrect = vi.fn(() => Promise.resolve())) {
    function Harness() {
      const [values, setValues] = useState<ReviewValue[]>(read);
      return (
        <ExtractionReview
          engagement={engagementConfig}
          values={values}
          onValuesChange={setValues}
          initialDocumentId="DOC-1"
          initialValueId={values[0].id}
          onSaveAsk={onSaveAsk}
          onPersistAccept={onPersistAccept}
          onPersistCorrect={onPersistCorrect}
        />
      );
    }
    const { container } = render(<Harness />);
    const card = () => container.querySelector<HTMLElement>(".s1-xr-card.is-sel")!;
    return { container, card, onPersistAccept, onPersistCorrect };
  }

  it("reads 182,400 kWh under a Feb 2025 header, and accepts the value recorded", () => {
    const { container, card, onPersistAccept } = renderBill();
    expect(container.querySelector(".s1-xr-doc")?.textContent).toContain("Feb 2025");
    expect(card().querySelector(".s1-xr-card__value")?.textContent).toBe("182,400kWh");
    fireEvent.click(within(card()).getByRole("button", { name: "Accept" }));
    expect(onPersistAccept).toHaveBeenCalledWith(expect.objectContaining({ value: "182.4", unit: "MWh" }));
  });

  const gas = (name: string, raw: string, stored: number, unit: string, printedUnit?: string) => () =>
    reviewValuesFromFields([
      field(candidate(name, raw, stored, { unit, ...(printedUnit ? { validation_flags: ["unit_converted"] } : {}) }), printedUnit ? { printedUnit } : {}),
    ], [DOC]);

  it.each([
    ["a quantity", bill, "182,400", "kWh", "182400", "182,500"],
    ["a second quantity", gas("alternate_quantity", "9,781", 978.1, "MMBtu", "therms"), "9,781", "therms", "9781", "9,800"],
    ["a heat content", gas("heat_content", "1.0370", 0.001037, "MMBtu/scf", "therms/CCF"), "1.0370", "therms/CCF", "1.037", "1.05"],
  ])("opens the correction of %s in the unit it is printed in, and saves it in that unit", (_, read, value, unit, same, typed) => {
    const { container, card, onPersistCorrect } = renderBill(undefined, undefined, read);
    expect(card().querySelector(".s1-xr-card__value")?.textContent).toBe(`${value}${unit}`);
    fireEvent.click(within(card()).getByRole("button", { name: "Correct" }));
    expect(screen.getByLabelText("Value")).toHaveValue(value);
    expect(screen.getByLabelText("Unit")).toHaveValue(unit);
    // Unchanged, or the same number written another way, there is nothing to save: the stored figure stays.
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Typo in the read" } });
    expect(screen.getByRole("button", { name: "Save correction" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: same } });
    expect(screen.getByRole("button", { name: "Save correction" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: typed } });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    expect(onPersistCorrect).toHaveBeenCalledWith(expect.anything(), { value: typed, unit }, "Typo in the read");
    const corrected = container.querySelector<HTMLElement>(".s1-xr-card--corrected")!;
    expect(corrected.querySelector(".s1-xr-card__value")?.textContent).toBe(`${typed}${unit}was ${value} ${unit}`);
  });

  it("opens the correction of a value stored as it is printed, or with no printed unit, as before", () => {
    const { card } = renderBill(undefined, undefined, gas("heat_content", "0.001037", 0.001037, "MMBtu/scf"));
    fireEvent.click(within(card()).getByRole("button", { name: "Correct" }));
    expect(screen.getByLabelText("Value")).toHaveValue("0.001037");
    expect(screen.getByLabelText("Unit")).toHaveValue("MMBtu/scf");
  });

  // A bill in thousands of kWh: the read keeps "kWh" as the unit's word, and the server sends no printed unit
  // because 1,250 kWh is not 1,250 MWh.
  const thousands = (extra: Partial<ExtractedField> = {}) => () =>
    reviewValuesFromFields(
      [
        field(candidate("activity_quantity", "1,250", 1250, { unit: "MWh", validation_flags: ["unit_converted"] }), extra),
        field(candidate("activity_unit", "kWh", "MWh", { validation_flags: ["unit_converted"] })),
      ],
      [DOC]
    );

  it("opens a figure the server gave no printed unit for as stored, and says what is used", () => {
    const { card, onPersistCorrect } = renderBill(undefined, undefined, thousands());
    expect(card().querySelector(".s1-xr-card__value")?.textContent).toBe("1,250kWh= 1250 MWh, used in the calculation");
    fireEvent.click(within(card()).getByRole("button", { name: "Correct" }));
    expect(screen.getByLabelText("Value")).toHaveValue("1250");
    expect(screen.getByLabelText("Unit")).toHaveValue("MWh");
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "1300" } });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Typo in the read" } });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    expect(onPersistCorrect).toHaveBeenCalledWith(expect.anything(), { value: "1300", unit: "MWh" }, "Typo in the read");
  });

  it("quotes such a figure, and offers it on the record's boxes, as stored", () => {
    const onSaveAsk = vi.fn();
    const { card } = renderBill(undefined, onSaveAsk, thousands());
    fireEvent.click(within(card()).getByRole("button", { name: "Request" }));
    expect(screen.getByRole("textbox")).toHaveValue('Please confirm. We have "1250 MWh".');
    expect(asPrinted("activity_quantity", "1250", "MWh", thousands()())).toEqual({ number: "1,250", unit: "MWh" });
  });

  it("opens ton-hours in the screen's word, and sends the read's name back", () => {
    const read = () => reviewValuesFromFields([field(candidate("activity_quantity", "900", 900, { unit: "ton_hour" }))], [DOC]);
    const { card, onPersistCorrect } = renderBill(undefined, undefined, read);
    fireEvent.click(within(card()).getByRole("button", { name: "Correct" }));
    expect(screen.getByLabelText("Unit")).toHaveValue("ton-hours");
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Typo in the read" } });
    expect(screen.getByRole("button", { name: "Save correction" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "950" } });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    expect(onPersistCorrect).toHaveBeenCalledWith(expect.anything(), { value: "950", unit: "ton_hour" }, "Typo in the read");
  });

  it("asks the client in words that quote the bill, and saves the request's period as data", () => {
    const onSaveAsk = vi.fn();
    const { card } = renderBill(undefined, onSaveAsk);
    fireEvent.click(within(card()).getByRole("button", { name: "Request" }));
    // A plain sentence that quotes the value as printed: the file, facility and period are the request's own facts (R1).
    expect(screen.getByRole("textbox")).toHaveValue('Please confirm. We have "182,400 kWh".');
    expect(document.querySelector(".s1-req-add__facts")?.textContent).toContain("Feb 2025");
    fireEvent.click(screen.getByRole("button", { name: "Add to requests" }));
    // The request's own period is the ISO range it always was.
    expect(onSaveAsk).toHaveBeenCalledWith(expect.objectContaining({ period: "2025-02-01 to 2025-02-28", fieldKey: bill()[0].id }));
  });
});

describe("a request raised from a backend card, on Coverage & requests", () => {
  it("shows the saved ISO period as a person reads it", () => {
    function Requests() {
      const store = useRequestsStore([]);
      return (
        <>
          <button
            type="button"
            onClick={() =>
              store.saveAsk({
                origin: "review_value", documentId: "DOC-1", fieldKey: "candidate:x", itemLabel: "Electricity consumed · kent_electric_feb_2025.pdf",
                facilityName: "Kent Cannery", period: "2025-02-01 to 2025-02-28", type: "clarify",
                whatIsNeeded: "kent_electric_feb_2025.pdf · 182,400 kWh · Feb 2025: please confirm the reading", raisedByName: "Thanishque", raisedByLogin: "t",
              })
            }
          >
            raise
          </button>
          <span data-testid="saved">{store.asks[0]?.source.period}</span>
          <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks: store.asks })).api}
            engagement={engagementConfig}
            asks={store.asks}
            coverage={{ rules: coverageRules }}
            onSaveAsk={vi.fn()}
            onSend={vi.fn(() => 1)}
            onResolve={vi.fn()}
            onWithdraw={vi.fn()}
            onEdit={vi.fn()}
            onReopen={vi.fn()}
            onOpenSource={vi.fn()}
          />
        </>
      );
    }
    render(<Requests />);
    fireEvent.click(screen.getByRole("button", { name: "raise" }));
    expect(screen.getByTestId("saved").textContent).toBe("2025-02-01 to 2025-02-28");
    const row = screen.getByRole("button", { name: "Electricity consumed · kent_electric_feb_2025.pdf" }).closest("tr") as HTMLElement;
    expect(row.textContent).not.toContain("2025-02-01");
    // The client's message names the period as a person reads it.
    fireEvent.click(screen.getByRole("button", { name: /^Send 1 not yet sent/ }));
    const message = (screen.getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement).value;
    expect(message).toContain("(Feb 2025)");
    expect(message).not.toContain("2025-02-01");
  });
});
