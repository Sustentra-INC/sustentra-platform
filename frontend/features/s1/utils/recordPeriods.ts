import type { ReviewValue } from "../types/review";
import { periodAsData } from "./formatPeriod";

const DATE_FIELDS = ["service_period_start", "service_period_end", "transaction_date", "service_date"];
const nameOf = (v: ReviewValue) => v.methodologyFieldId ?? "";
const recordOf = (v: ReviewValue) => `${v.documentId}|${v.recordIndex ?? ""}`;
/** The reviewer's date before an accepted one, an accepted one before one only read. */
const rank = (v: ReviewValue) => (v.reviewState === "corrected" ? 2 : v.reviewState === "accepted" ? 1 : 0);

/** A record's period from its dates as they stand; "" when no date is left. */
function periodOf(own: ReviewValue[]): string {
  const dates = own.filter((v) => DATE_FIELDS.includes(nameOf(v)) && v.value !== "" && v.value !== "not found");
  // A date the reviewer rejected or took out of the record is gone.
  const gone = (v: ReviewValue) => v.reviewState === "rejected" || v.outsideRecord === "taken_out";
  const left = dates.filter((v) => !gone(v)).sort((a, b) => rank(b) - rank(a));
  const find = (...names: string[]) => left.find((v) => names.includes(nameOf(v)));
  const start = find("service_period_start");
  const end = find("service_period_end");
  const date = find("transaction_date", "service_date");
  const entered = (v: ReviewValue | undefined) => v !== undefined && rank(v) === 2;
  if ((!start && !end) || (entered(date) && !entered(start) && !entered(end))) return date?.value ?? "";
  // An end the reviewer took away was read: only the other date is shown, not that it wasn't.
  const takenAway = (name: string) => dates.some((v) => nameOf(v) === name && gone(v));
  if (!end && takenAway("service_period_end")) return start!.value;
  if (!start && takenAway("service_period_start")) return end!.value;
  return periodAsData(start?.value, end?.value);
}

/**
 * The values with each record's own period (`recordPeriod`), where a document has several records: none for a record
 * with no date left. Worked out from the values as they are now, so a decision made in the session shows at once.
 */
export function withRecordPeriods(values: ReviewValue[]): ReviewValue[] {
  const records = new Map<string, ReviewValue[]>();
  for (const v of values) records.set(recordOf(v), [...(records.get(recordOf(v)) ?? []), v]);
  // Values with no record number are a record of their own (the read's single one) unless the read numbered its
  // records, when they belong to the whole document, unless one of them is a quantity. As the server counts records.
  const numberedByRead = new Set(values.filter((v) => v.recordIndex != null && !v.addedByHand).map((v) => v.documentId));
  records.forEach((own, key) => {
    const [first] = own;
    if (first.recordIndex == null && numberedByRead.has(first.documentId) && !own.some((v) => nameOf(v) === "activity_quantity")) records.delete(key);
  });
  const perDocument = new Map<string, number>();
  records.forEach(([first]) => perDocument.set(first.documentId, (perDocument.get(first.documentId) ?? 0) + 1));
  const periods = new Map<string, string>();
  records.forEach((own, key) => {
    if ((perDocument.get(own[0].documentId) ?? 0) > 1) periods.set(key, periodOf(own));
  });
  return values.map((v) => {
    const period = periods.get(recordOf(v)) || undefined;
    if (period === v.recordPeriod) return v;
    const next: ReviewValue = { ...v, recordPeriod: period };
    if (!period) delete next.recordPeriod;
    return next;
  });
}
