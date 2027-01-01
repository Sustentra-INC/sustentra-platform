import { describe, expect, it } from "vitest";

import { withDateKind, type RecordForm } from "../document-panel/recordForm";

const form = (over: Partial<RecordForm>) =>
  ({ dateKind: "period", start: "", end: "", date: "", periodLocation: null, dateLocation: null, ...over }) as RecordForm;
const AT = { kind: "line", line: 4 } as RecordForm["periodLocation"];

describe("switching between Period and Date", () => {
  it("carries a one-day period to the date and back", () => {
    const date = withDateKind(form({ start: "03/07/25", end: "03/07/25", periodLocation: AT }), "date");
    expect([date.date, date.dateLocation]).toEqual(["03/07/25", AT]);
    const period = withDateKind(form({ dateKind: "date", date: "03/09/25", dateLocation: AT }), "period");
    expect([period.start, period.end, period.periodLocation]).toEqual(["03/09/25", "03/09/25", AT]);
  });

  it("leaves a longer period's dates as they are", () => {
    const longer = form({ start: "03/01/25", end: "03/31/25" });
    expect(withDateKind(longer, "date").date).toBe("");
    const back = withDateKind({ ...longer, dateKind: "date", date: "03/07/25" }, "period");
    expect([back.start, back.end]).toEqual(["03/01/25", "03/31/25"]);
  });
});
