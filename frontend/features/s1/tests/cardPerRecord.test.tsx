/* @vitest-environment jsdom */
/** PRO-138 follow-up: one card is one printed value. Values of different records share a card only when they are read
 *  from the same spot; a highlight that was corrected over offers no Remove; a hand-added value's history does not say
 *  the system read it. Fictional data. */
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";

import { reviewValuesFromFields } from "../adapters/reviewValueAdapter";
import { cardProvenance, ExtractionReview } from "../components/ExtractionReview";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EvidenceItem } from "../types";
import type { ExtractedField } from "../types/extraction";
import type { ReviewValue } from "../types/review";
import { withRecordPeriods } from "../utils/recordPeriods";
import { valueCards } from "../utils/valueCards";

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});
afterEach(cleanup);

const value = (extra: Partial<ReviewValue>): ReviewValue => ({
  id: "a",
  documentId: "DOC-1",
  filename: "bill.pdf",
  documentType: "Natural gas bill",
  facilityId: null,
  notYetKnown: true,
  period: "Q3 2025",
  whatItIs: "Activity quantity",
  scope: "scope1",
  value: "8000",
  unit: "MMBtu",
  reviewState: "corrected",
  originalValue: null,
  record: [
    { kind: "machine", actor: "Extraction", at: "2026-12-01T09:00:00Z", action: "did not find this on the document" },
    { kind: "human", actor: "M. Osei", at: "2026-12-02T10:00:00Z", action: "added by hand" },
  ],
  sourceKind: "pdf",
  page: 1,
  pageCount: 1,
  span: null,
  ...extra,
});
const spot = { page: 1, x: 0.2, y: 0.3, w: 0.1, h: 0.02 };
const ids = (values: ReviewValue[]) => valueCards(values).map((c) => c.map((v) => v.id));

describe("one card per printed value", () => {
  it("keeps two records added by hand with no place apart", () => {
    expect(ids([value({ id: "aug", recordIndex: 2 }), value({ id: "sep", recordIndex: 3 })])).toEqual([["aug"], ["sep"]]);
  });

  it("keeps two records read from different cells or lines apart", () => {
    const cell = (ref: string) => ({ kind: "cell" as const, sheet: "Fuel", cell: ref });
    expect(ids([value({ id: "aug", recordIndex: 1, anchor: cell("B2") as never }), value({ id: "sep", recordIndex: 2, anchor: cell("B3") as never })]))
      .toEqual([["aug"], ["sep"]]);
  });

  it("keeps one printed value read for several records on one card", () => {
    expect(ids([value({ id: "one", recordIndex: 1, span: spot }), value({ id: "two", recordIndex: 2, span: spot })])).toEqual([["one", "two"]]);
    const anchor = { kind: "line" as const, line: 4 };
    expect(ids([value({ id: "one", recordIndex: 1, anchor }), value({ id: "two", recordIndex: 2, anchor })])).toEqual([["one", "two"]]);
  });

  it("keeps the two values of one record on one card", () => {
    expect(ids([value({ id: "loc", recordIndex: 1 }), value({ id: "mkt", recordIndex: 1 })])).toEqual([["loc", "mkt"]]);
  });
});

function Page({ initial, correct, remove }: { initial: ReviewValue[]; correct?: () => Promise<void>; remove?: () => Promise<void> }) {
  const [values, setValues] = useState(initial);
  return (
    <ExtractionReview engagement={engagementConfig} values={values} onValuesChange={setValues} initialDocumentId="DOC-1" onSaveAsk={vi.fn()}
      onPersistCorrect={correct} onPersistRemoveAdded={remove} />
  );
}
const correctTo = (next: string) => {
  fireEvent.click(screen.getByRole("button", { name: "Correct" }));
  fireEvent.change(screen.getByLabelText(/value/i, { selector: "input" }), { target: { value: next } });
  const reason = screen.queryByLabelText(/reason/i);
  if (reason) fireEvent.change(reason, { target: { value: "checked" } });
  fireEvent.click(screen.getByRole("button", { name: /^Save/ }));
};

describe("Remove after a Correct", () => {
  it("is gone at once on a highlighted value the document also has", async () => {
    const correct = vi.fn().mockResolvedValue(undefined);
    render(<Page initial={[value({ originalValue: "100", addedDecisionId: "rd-1" })]} correct={correct} remove={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Remove" })).toBeInTheDocument();
    correctTo("90");
    await waitFor(() => expect(correct).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
  });

  it("comes back when the correction was not saved", async () => {
    const correct = vi.fn().mockRejectedValue(new Error("no"));
    render(<Page initial={[value({ originalValue: "100", addedDecisionId: "rd-1" })]} correct={correct} remove={vi.fn()} />);
    correctTo("90");
    expect(await screen.findByRole("button", { name: "Remove" })).toBeInTheDocument();
  });

  it("stays on a value added by hand, which it takes back whole", async () => {
    const correct = vi.fn().mockResolvedValue(undefined);
    render(<Page initial={[value({ addedByHand: true, addedDecisionId: "rd-1" })]} correct={correct} remove={vi.fn()} />);
    correctTo("90");
    await waitFor(() => expect(correct).toHaveBeenCalled());
    expect(screen.getByRole("button", { name: "Remove" })).toBeInTheDocument();
  });
});

describe("the first history line of a hand-added value", () => {
  const lines = () => Array.from(document.querySelectorAll(".s1-xr-rec--machine")).map((el) => el.textContent);

  it("says the reviewer entered it, with no page or time it does not have", () => {
    render(<Page initial={[value({ addedByHand: true })]} />);
    expect(lines()).toEqual(["Entered by the reviewer · Natural gas bill"]);
  });

  it("names the page it was placed on", () => {
    render(<Page initial={[value({ addedByHand: true, span: { ...spot, page: 3 }, page: 3 })]} />);
    expect(lines()).toEqual(["Entered by the reviewer · Natural gas bill, page 3"]);
  });

  it("is unchanged for a value the system read", () => {
    render(<Page initial={[value({ originalValue: "100" })]} />);
    expect(lines()[0]).toMatch(/^System read · Natural gas bill, page 1/);
  });
});

const field = (record: number, name: string, extra: Partial<ExtractedField> = {}): ExtractedField =>
  ({
    fieldKey: `${record}-${name}-${Math.random()}`, documentId: "DOC-1", fieldLabel: name, canonicalTypeId: "CT-S1-FUELQTY",
    value: null, unit: null, reviewStatus: "unreviewed", valueProperties: [], recordIndex: record,
    reviewToken: `tok:${name}`, location: { kind: "page", page: 1 }, ...extra,
  }) as unknown as ExtractedField;
vi.mock("../adapters/fieldAdapter", async (original) => ({
  ...(await original<object>()),
  decodeReviewCandidateToken: (token: string) => ({ field_name: token.slice(4) }),
}));
const DOC = { documentId: "DOC-1", filename: "bill.pdf", format: "pdf", detectedType: "Natural gas bill" } as unknown as EvidenceItem;
const keyed = (v: string) => ({ correctedValue: v, reviewStatus: "keyed_by_reviewer" as const });
const month = (record: number, start: string, end: string) => [
  field(record, "activity_quantity", keyed("8000")), field(record, "service_period_start", keyed(start)), field(record, "service_period_end", keyed(end)),
];
const periodsOf = (fields: ExtractedField[]) =>
  reviewValuesFromFields(fields, [DOC]).filter((v) => v.methodologyFieldId === "activity_quantity").map((v) => v.recordPeriod);

describe("each record's own period", () => {
  const two = [...month(1, "2025-08-01", "2025-08-31"), ...month(2, "2025-09-01", "2025-09-30")];

  it("is kept beside the document's when there are several records", () => {
    expect(periodsOf(two)).toEqual(["2025-08-01 to 2025-08-31", "2025-09-01 to 2025-09-30"]);
  });

  it("is not set for a document of one record", () => {
    expect(periodsOf(month(1, "2025-08-01", "2025-08-31"))).toEqual([undefined]);
  });

  it("takes the reviewer's date over the read one, whichever comes first", () => {
    const read = field(1, "service_period_start", { value: "2025-07-01" });
    expect(periodsOf([read, ...two])[0]).toBe("2025-08-01 to 2025-08-31");
  });

  it("leaves out a date the reviewer rejected or took out of the record", () => {
    const fields = [
      field(1, "activity_quantity", { value: "5" }),
      field(1, "service_period_start", { value: "2025-07-01", reviewStatus: "rejected" }),
      field(1, "service_period_end", { value: "2025-07-31", outsideRecord: "taken_out" }),
      field(1, "transaction_date", keyed("2025-07-15")),
      ...month(2, "2025-09-01", "2025-09-30"),
    ];
    expect(periodsOf(fields)[0]).toBe("2025-07-15");
    expect(periodsOf(fields.filter((f) => f.fieldLabel !== "transaction_date"))[0]).toBeUndefined();
  });

  it("takes a date the reviewer entered over a period only read", () => {
    const fields = [field(1, "activity_quantity", { value: "5" }), field(1, "service_period_start", { value: "2025-07-01" }),
      field(1, "transaction_date", keyed("2025-07-15")), ...month(2, "2025-09-01", "2025-09-30")];
    expect(periodsOf(fields)[0]).toBe("2025-07-15");
  });

  const cardPeriods = () => Array.from(document.querySelectorAll(".s1-xr-period")).map((el) => el.textContent);

  it("shows on the card, and the document's where the card has none of its own", () => {
    render(<Page initial={[value({ id: "aug", recordIndex: 2, period: "Q3 2025", recordPeriod: "2025-08-01 to 2025-08-31" }),
      value({ id: "sep", recordIndex: 3, period: "Q3 2025" })]} />);
    expect(cardPeriods()).toEqual(["Aug 2025", "Q3 2025"]);
  });

  it("is the document's on one card read for records of different periods", () => {
    render(<Page initial={[value({ id: "one", recordIndex: 1, span: spot, recordPeriod: "2025-08-01 to 2025-08-31" }),
      value({ id: "two", recordIndex: 2, span: spot, recordPeriod: "2025-09-01 to 2025-09-30" })]} />);
    expect(cardPeriods()).toEqual(["Q3 2025"]);
  });
});

describe("a keyed value says highlighted only when it was", () => {
  const label = (extra: Partial<ReviewValue>) => {
    const { container } = render(<div>{cardProvenance(value(extra), null)}</div>);
    const text = container.textContent;
    cleanup();
    return text;
  };

  it("says no page for a value with no place", () => {
    expect(label({})).toMatch(/^Keyed by M\. Osei/);
    expect(label({})).not.toContain("highlighted");
  });

  it("names the page it was highlighted on", () => {
    expect(label({ span: spot })).toContain("highlighted on page 1");
    expect(label({ anchor: { kind: "line", line: 2 } })).toContain("highlighted on page 1");
  });
});

describe("a read record beside records added by hand", () => {
  const read = (name: string, v: string) => field(null as unknown as number, name, { value: v });
  const added = (record: number, start: string, end: string) => month(record, start, end).map((f) => ({ ...f, addedByHand: true }));
  const single = [read("activity_quantity", "100"), read("service_period_start", "2024-05-01"), read("service_period_end", "2024-05-31")];

  it("has its own period, as each added record does", () => {
    expect(periodsOf([...single, ...added(2, "2024-09-01", "2024-09-28")])).toEqual([
      "2024-05-01 to 2024-05-31", "2024-09-01 to 2024-09-28",
    ]);
  });

  it("gives no record period to the document-wide values beside the read's numbered records", () => {
    const loose = field(null as unknown as number, "supplier_name", { value: "Fictional Gas" });
    const out = reviewValuesFromFields([loose, ...month(1, "2024-05-01", "2024-05-31"), ...month(2, "2024-06-01", "2024-06-30")], [DOC]);
    expect(out.find((v) => v.methodologyFieldId === "supplier_name")?.recordPeriod).toBeUndefined();
  });
});

describe("a record period with one end rejected", () => {
  const rejected = { reviewStatus: "rejected" as const };
  const other = month(2, "2025-09-01", "2025-09-30");
  const one = (start: Partial<ExtractedField>, end: Partial<ExtractedField>) =>
    periodsOf([field(1, "activity_quantity", { value: "5" }), field(1, "service_period_start", { value: "2025-07-01", ...start }),
      field(1, "service_period_end", { value: "2025-07-31", ...end }), ...other])[0];

  it("is just the date that is left, not one that wasn't read", () => {
    expect(one({}, rejected)).toBe("2025-07-01");
    expect(one(rejected, {})).toBe("2025-07-31");
    expect(one({}, { outsideRecord: "taken_out" })).toBe("2025-07-01");
  });

  it("still says an end was not read when it was not", () => {
    expect(one({}, { value: null })).toBe("2025-07-01 to end not read");
  });
});

describe("a date corrected in the session", () => {
  const date = (id: string, name: string, v: string, record: number) =>
    value({ id, recordIndex: record, methodologyFieldId: name, whatItIs: name, value: v, originalValue: v, reviewState: "corrected" });

  function Live({ initial }: { initial: ReviewValue[] }) {
    const [values, setValues] = useState(initial);
    return <ExtractionReview engagement={engagementConfig} values={withRecordPeriods(values)} onValuesChange={setValues} initialDocumentId="DOC-1" onSaveAsk={vi.fn()} />;
  }

  it("changes that record's period on its cards at once", async () => {
    render(<Live initial={[date("s1", "service_period_start", "2025-08-01", 1), date("e1", "service_period_end", "2025-08-31", 1),
      date("s2", "service_period_start", "2025-09-01", 2), date("e2", "service_period_end", "2025-09-30", 2)]} />);
    const periods = () => Array.from(document.querySelectorAll(".s1-xr-period")).map((el) => el.textContent);
    expect(periods()).toEqual(["Aug 2025", "Aug 2025", "Sep 2025", "Sep 2025"]);
    fireEvent.click(document.querySelector<HTMLElement>('[data-value-id="s1"]')!);
    correctTo("2025-08-15");
    await waitFor(() => expect(periods()[0]).toBe("15 Aug – 31 Aug 2025"));
    expect(periods().slice(2)).toEqual(["Sep 2025", "Sep 2025"]);
  });
});

describe("more than 60 cards", () => {
  const many = (extra: Partial<ReviewValue>) =>
    Array.from({ length: 65 }, (_, i) => value({ id: `v${i}`, value: String(i + 1), recordIndex: i + 1, reviewState: "accepted", ...extra }));
  const cards = () => document.querySelectorAll(".s1-xr-card").length;

  it("lists every decided value under its state's filter", () => {
    render(<Page initial={many({})} />);
    expect(cards()).toBe(60);
    fireEvent.click(screen.getByRole("button", { name: /Accepted/, pressed: false }));
    expect(cards()).toBe(65);
    expect(document.querySelector(".s1-xr-more")).toBeNull();
  });

  it("points to highlighted figures only when the document has some", () => {
    render(<Page initial={many({})} />);
    expect(document.querySelector(".s1-xr-more")?.textContent).toBe("Showing 60 of 65.");
    cleanup();
    render(<Page initial={many({ span: spot }).map((v, i) => ({ ...v, span: { ...spot, y: i / 100 } }))} />);
    expect(document.querySelector(".s1-xr-more")?.textContent).toContain("Pick any highlighted figure");
  });
});
