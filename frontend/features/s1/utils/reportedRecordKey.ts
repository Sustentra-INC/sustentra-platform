/** The key under settings.recalculation.reported_records for one Step 1 record of a calculation line. */
export function reportedRecordKey(lineKey: string, start: string | null, end: string | null): string {
  return `${lineKey}|${start ?? ""}|${end ?? ""}`;
}
