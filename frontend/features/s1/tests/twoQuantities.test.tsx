/* @vitest-environment jsdom */
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";

import { ExtractionReview, twoQuantities } from "../components/ExtractionReview";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { ReviewValue } from "../types/review";
import { warningFlags, warningWords } from "../utils/valueWarnings";

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});
afterEach(cleanup);

const value = (field: string, whatItIs: string, v: string, unit: string, extra: Partial<ReviewValue> = {}): ReviewValue => ({
  id: `cand-${field}`,
  documentId: "DOC-GAS",
  filename: "gas_bill.pdf",
  documentType: "Stationary fuel bill",
  facilityId: null,
  notYetKnown: true,
  period: "2025-01-01 to 2025-01-31",
  whatItIs,
  scope: "scope1",
  value: v,
  unit,
  methodologyFieldId: field,
  reviewState: "to_review",
  record: [],
  sourceKind: "pdf",
  page: 1,
  pageCount: 1,
  recordIndex: null,
  reviewToken: `token-${field}`,
  ...extra,
});

const VALUES = [
  value("activity_quantity", "Activity quantity", "1000", "ccf"),
  value("alternate_quantity", "Alternate quantity", "103.7", "MMBtu"),
  value("quantity_basis", "Quantity basis", "primary", "", { warnings: ["two_quantities"] }),
];

describe("a bill that prints two quantities (E7)", () => {
  it("finds both quantities of the record for the card that chooses between them", () => {
    expect(twoQuantities(VALUES, VALUES[2])).toEqual({ primary: "1000 ccf", alternate: "103.7 MMBtu" });
    expect(twoQuantities(VALUES, VALUES[0])).toBeUndefined();
    expect(twoQuantities(VALUES.slice(2), VALUES[2])).toBeUndefined();
    // Another record's quantities are not this record's.
    expect(twoQuantities([...VALUES.slice(0, 2).map((v) => ({ ...v, recordIndex: 2 })), VALUES[2]], VALUES[2])).toBeUndefined();
  });

  it("says the flag in the given words, and it is a warning that holds the value back", () => {
    expect(warningFlags(["two_quantities"])).toEqual(["two_quantities"]);
    expect(warningWords(["two_quantities"])).toEqual(["This bill prints two quantities: choose the one to count"]);
  });

  it("shows both with a switch, and a switch is an edit of quantity_basis", async () => {
    const onPersistCorrect = vi.fn().mockResolvedValue(undefined);
    function Page() {
      const [values, setValues] = useState(VALUES);
      return (
        <ExtractionReview
          engagement={engagementConfig}
          values={values}
          onValuesChange={setValues}
          initialDocumentId="DOC-GAS"
          onSaveAsk={vi.fn()}
          onBack={vi.fn()}
          onPersistCorrect={onPersistCorrect}
        />
      );
    }
    render(<Page />);
    const group = screen.getByRole("group", { name: "Quantity to count" });
    expect(screen.getByText("This bill prints two quantities: choose the one to count")).toBeInTheDocument();
    expect(within(group).getByRole("button", { name: "1000 ccf" })).toHaveAttribute("aria-pressed", "true");
    expect(within(group).getByRole("button", { name: "103.7 MMBtu" })).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(within(group).getByRole("button", { name: "103.7 MMBtu" }));
    await waitFor(() => expect(onPersistCorrect).toHaveBeenCalledTimes(1));
    expect(onPersistCorrect.mock.calls[0][0].methodologyFieldId).toBe("quantity_basis");
    expect(onPersistCorrect.mock.calls[0][1]).toEqual({ value: "alternate", unit: "" });
    expect(within(screen.getByRole("group", { name: "Quantity to count" })).getByRole("button", { name: "103.7 MMBtu" })).toHaveAttribute("aria-pressed", "true");
  });
});
