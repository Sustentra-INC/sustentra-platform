"use client";

import { Clock, FileText } from "lucide-react";
import { cloneElement, isValidElement, useLayoutEffect, useRef, useState, type ReactElement, type ReactNode, useEffect } from "react";

import type { AcceptedValuesRow, LineSchedule, ScheduleRow } from "../api/evidenceTree";
import { formatStampTime, stampInitials } from "../document-panel/stamp";
import { asPrinted, readDate } from "../document-panel/recordForm";
import { useWindowedRows } from "../hooks/useWindowedRows";
import type { ReviewValue } from "../types/review";
import { resolveFieldKey } from "../utils/resolveFieldKey";
import { DateMissingDot, RecordQualityFlags } from "./QualityChecksPanel";
import { fullName } from "./Initials";

/**
 * The accepted values of a calculation line: one row per accepted record, in the columns of Claire's "Data Point Review"
 * sheet (rows 8 to 15). A document accepted value by value (no record, or accepted before records) has a row too, in the
 * same columns, so an accepted value is always on the page.
 */

interface AcceptedValue {
  text: string;
  /** What the link opens the document at. */
  at: string | undefined;
}

export interface AcceptedRow {
  key: string;
  documentId: string;
  fileName: string;
  period: string;
  /** Null: nothing says where the date was read. */
  periodAt: string | null;
  /** YYYY-MM-DD, to sort by. */
  sortBy: string | null;
  quantities: AcceptedValue[];
  others: AcceptedValue[];
  description: string;
  sourceAt: string | undefined;
  acceptedBy: { name: string; initials?: string; at: string | null } | null;
  notes: string[];
  dateMissing: boolean;
  quality?: ScheduleRow["quality"];
}

const idOf = (candidateId: string | null | undefined) => (candidateId ? resolveFieldKey({ candidateId, backendFieldId: "" }) : undefined);
const isEmpty = (value: unknown) => value === null || value === undefined || value === "";

/** `shown`: the schedule's rows a reviewer accepted, with the notes each carries; `readings`: how the documents print their quantities. */
export function acceptedRows(schedule: LineSchedule, shown: { row: ScheduleRow; notes: string[] }[], readings: ReviewValue[] = []): AcceptedRow[] {
  const readingsOf = new Map<string, ReviewValue[]>();
  for (const v of readings) readingsOf.set(v.documentId, [...(readingsOf.get(v.documentId) ?? []), v]);
  const pairText = (documentId: string, field: string, number: number | string | null | undefined, unit: string | null | undefined, printed?: { number: string; unit: string | null }) => {
    if (isEmpty(number)) return "";
    if (printed) return [printed.number, printed.unit].filter(Boolean).join(" ");
    const pair = asPrinted(field, String(number), unit ?? "", readingsOf.get(documentId) ?? []);
    return [pair.number, pair.unit].filter(Boolean).join(" ");
  };
  const records = schedule.accepted_values?.rows ?? [];
  const quantityOf = (r: ScheduleRow) => r.activity_quantity.candidate_id ?? r.candidate_id;
  const isRecordOf = (record: AcceptedValuesRow, r: ScheduleRow) => record.source.document_id === r.document_id && record.source.candidate_id === quantityOf(r);

  const ofRecords = records.map((given, i): AcceptedRow => {
    const record = byDistance(given);
    const { document_id: documentId, file_name: fileName } = record.source;
    const same = shown.find(({ row }) => isRecordOf(record, row));
    return {
      key: `record:${documentId}:${i}`,
      documentId,
      fileName,
      period: record.period_date ?? "",
      periodAt: "record:period",
      sortBy: readDate((record.period_date ?? "").split(" – ")[0]),
      quantities: record.activity_quantity
        .map((q, n) => ({
          text: pairText(documentId, record !== given ? "distance" : n ? "alternate_quantity" : "activity_quantity", q.number, q.unit, q.printed),
          at: record !== given ? `record:${DISTANCE}` : n ? "record:quantity_second" : "record:quantity",
        }))
        .filter((q) => q.text),
      others: record.other_values.map((o, i) => ({
        text: `${o.label}: ${isEmpty(o.value) ? pairText(documentId, HAS_PRINTED[o.label] ?? "", o.number, o.unit, o.printed) : o.value}`,
        // Two can have one label: the second is "#2".
        at: `record:${o.label}${record.other_values.slice(0, i).some((x) => x.label === o.label) ? `#${record.other_values.slice(0, i + 1).filter((x) => x.label === o.label).length}` : ""}`,
      })),
      description: record.description ?? "",
      sourceAt: "record:quantity",
      acceptedBy: record.accepted_by,
      notes: same?.notes ?? [],
      dateMissing: Boolean(same?.row.date_missing),
      quality: same?.row.quality,
    };
  });

  const labelOf = new Map(schedule.columns.map((c) => [c.key, c.label]));
  const oneByOne = shown
    .filter(({ row }) => !records.some((record) => isRecordOf(record, row)))
    .map(({ row, notes }): AcceptedRow => ({
      key: row.record_key,
      documentId: row.document_id,
      fileName: row.file_name,
      period: periodText(row.date),
      periodAt: null,
      sortBy: row.date.start ?? row.date.end,
      quantities: [{ text: pairText(row.document_id, "activity_quantity", row.activity_quantity.value, row.activity_quantity.unit), at: idOf(quantityOf(row)) }].filter((q) => q.text),
      others: schedule.columns.flatMap(({ key }) => {
        const cell = row.cells[key];
        if (!cell || isEmpty(cell.value)) return [];
        return [{ text: `${labelOf.get(key)}: ${pairText(row.document_id, key, cell.value, cell.unit)}`, at: idOf(cell.candidate_id ?? row.candidate_id) }];
      }),
      description: "",
      sourceAt: idOf(row.candidate_id),
      acceptedBy: row.saved_by,
      notes,
      dateMissing: Boolean(row.date_missing),
      quality: row.quality,
    }));

  // Earliest first; no date last, then by file name (the server's order, with both kinds of row in it).
  return [...ofRecords, ...oneByOne].sort((a, b) => {
    if (a.sortBy !== b.sortBy) return a.sortBy === null ? 1 : b.sortBy === null ? -1 : a.sortBy < b.sortBy ? -1 : 1;
    return a.fileName.localeCompare(b.fileName);
  });
}

const DISTANCE = "Distance";

/** A mobile record that has only a distance: that is its activity quantity (sheet, "Document review", Mobile Combustion). */
function byDistance(record: AcceptedValuesRow): AcceptedValuesRow {
  const distance = record.activity_quantity.some((q) => !isEmpty(q.number)) ? undefined : record.other_values.find((o) => o.label === DISTANCE && !isEmpty(o.number));
  return distance
    ? { ...record, activity_quantity: [{ number: distance.number, unit: distance.unit }], other_values: record.other_values.filter((o) => o !== distance) }
    : record;
}

/** Whether every accepted record of the line has a distance and no fuel quantity. */
export const onlyDistances = (schedule: Pick<LineSchedule, "accepted_values">): boolean => {
  const rows = schedule.accepted_values?.rows ?? [];
  return rows.length > 0 && rows.every((r) => byDistance(r) !== r);
};

/** The other values a document can print another way than the calculation uses them. */
const HAS_PRINTED: Record<string, string> = { "Heat content (HHV)": "heat_content", Distance: "distance" };

/** MM/DD/YY, or MM/DD/YY – MM/DD/YY, from ISO dates, without a timezone shift. */
function periodText(d: ScheduleRow["date"]): string {
  const day = (iso: string) => {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
    return m ? `${m[2]}/${m[3]}/${m[1].slice(2)}` : iso;
  };
  const from = d.start ?? d.end;
  if (!from) return "";
  return d.start && d.end && d.end !== d.start ? `${day(d.start)} – ${day(d.end)}` : day(from);
}

export function AcceptedValuesTable({ rows, onOpenDocument, onDocumentOrder }: {
  rows: AcceptedRow[];
  onOpenDocument: (documentId: string, valueId?: string) => void;
  /** PRO-181: told of the documents in the order of the rows. */
  onDocumentOrder?: (documents: { documentId: string }[]) => void;
}) {
  const order = JSON.stringify([...new Set(rows.map((r) => r.documentId))]);
  useEffect(() => {
    onDocumentOrder?.((JSON.parse(order) as string[]).map((documentId) => ({ documentId })));
  }, [order, onDocumentOrder]);
  const others = rows.some((r) => r.others.length);
  const description = rows.some((r) => r.description);
  const values = (r: AcceptedRow, column: string, list: AcceptedValue[]) =>
    list.map((v, i) => (
      <span key={i} className={`s1-sch-values__line${v.text.length > 48 ? " s1-sch-values__line--long" : ""}`}>
        <ValueLink row={r} column={column} value={v} onOpenDocument={onOpenDocument} />
      </span>
    ));
  return (
    <div className="s1-sch-values">
      <table className="s1-table" aria-labelledby="s1-sch-vals-title">
        <thead>
          <tr>
            <th className="s1-sch-values__period">Period / Date</th>
            <th>Activity quantity</th>
            {others ? <th>Other values</th> : null}
            {description ? <th>Description</th> : null}
            <th className="s1-sch-values__icon">Source</th>
            <th className="s1-sch-values__icon">Accepted by</th>
          </tr>
        </thead>
        <WindowedBody
          rows={rows}
          columns={4 + (others ? 1 : 0) + (description ? 1 : 0)}
          render={(r) => (
            <tr key={r.key}>
              <td className="s1-sch-values__period">
                {r.period ? (
                  <span className="s1-sch-values__line">
                    {r.periodAt ? <ValueLink row={r} column="Period / Date" value={{ text: r.period, at: r.periodAt }} onOpenDocument={onOpenDocument} /> : r.period}
                  </span>
                ) : null}
                {r.notes.map((note) => (
                  <span key={note} className="s1-sch-row__flag">
                    {note}
                  </span>
                ))}
                <DateMissingDot missing={r.dateMissing} />
                <RecordQualityFlags flags={r.quality} onOpenDocument={onOpenDocument} />
              </td>
              <td>{values(r, "Activity quantity", r.quantities)}</td>
              {others ? <td>{values(r, "Other values", r.others)}</td> : null}
              {description ? (
                <td className="s1-sch-values__text">
                  {r.description ? <ValueLink row={r} column="Description" value={{ text: r.description, at: "record:description" }} onOpenDocument={onOpenDocument} /> : null}
                </td>
              ) : null}
              <td className="s1-sch-values__icon">
                <button className="s1-sch-values__btn" type="button" aria-label={`Open ${r.fileName}`} title={r.fileName} onClick={() => onOpenDocument(r.documentId, r.sourceAt)}>
                  <FileText size={16} aria-hidden />
                </button>
              </td>
              <td className="s1-sch-values__icon">{r.acceptedBy ? <AcceptedBy {...r.acceptedBy} /> : null}</td>
            </tr>
          )}
        />
      </table>
    </div>
  );
}

/** A value that opens its document at the place it was read. */
function ValueLink({ row, column, value, onOpenDocument }: { row: AcceptedRow; column: string; value: AcceptedValue; onOpenDocument: (documentId: string, valueId?: string) => void }) {
  return (
    <button className="s1-linklike" type="button" aria-label={`${column} ${value.text}: open ${row.fileName}`} onClick={() => onOpenDocument(row.documentId, value.at)}>
      {value.text}
    </button>
  );
}

/** The sign-off, behind a clock: on hover, and to the keyboard. It is drawn over the page, so the table does not cut it. */
function AcceptedBy({ name, initials, at }: { name: string; initials?: string; at: string | null }) {
  const [place, setPlace] = useState<{ right: number; top: number } | null>(null);
  const time = at ? formatStampTime(at) : "";
  // This text is itself the hover, so it names the person in full where the name is known.
  const text = `Accepted by ${fullName(name) ?? (initials || stampInitials(name))}${time ? ` · ${time}` : ""}`;
  const show = (el: HTMLElement) => {
    const box = el.getBoundingClientRect();
    setPlace({ right: document.documentElement.clientWidth - box.right, top: box.bottom });
  };
  return (
    <span
      className="s1-sch-values__btn"
      role="img"
      aria-label={text}
      tabIndex={0}
      onMouseEnter={(e) => show(e.currentTarget)}
      onMouseLeave={() => setPlace(null)}
      onFocus={(e) => show(e.currentTarget)}
      onBlur={() => setPlace(null)}
    >
      <Clock size={16} aria-hidden />
      {place ? (
        <span className="s1-sch-values__tip" style={place} aria-hidden>
          {text}
        </span>
      ) : null}
    </span>
  );
}

/** The table body: every row when there are 100 or fewer, else a window of the rows near the screen (an empty row
 *  stands in for the rest). A windowed table keeps the column widths its first rows gave it (as shares of the table),
 *  so they do not shift as the window moves; below 100 rows the table lays itself out as it always did. */
function WindowedBody({ rows, columns, render }: { rows: AcceptedRow[]; columns: number; render: (row: AcceptedRow) => ReactNode }) {
  const { host, ...win } = useWindowedRows(rows.length);
  const body = useRef<HTMLTableSectionElement | null>(null);
  const frozen = useRef(false);
  const hostRef = (el: HTMLTableSectionElement | null) => {
    body.current = el;
    host(el);
  };
  useLayoutEffect(() => {
    const table = body.current?.closest("table");
    if (!win.enabled || frozen.current || !table) return;
    const heads = [...table.querySelectorAll<HTMLElement>("thead th")];
    const whole = table.getBoundingClientRect().width;
    if (!heads.length || whole <= 0) return;
    heads.forEach((th) => (th.style.width = `${(th.getBoundingClientRect().width / whole) * 100}%`));
    table.style.tableLayout = "fixed";
    frozen.current = true;
  });
  const spacer = (key: string, height: number) => (
    <tr aria-hidden key={`spacer-${key}`}>
      <td colSpan={columns} style={{ height, padding: 0, border: 0 }} />
    </tr>
  );
  return (
    <tbody ref={hostRef} onKeyDown={win.onKeyDown}>
      {win.enabled
        ? win.parts.map((p) =>
            p.type === "spacer" ? (
              spacer(p.key, p.height)
            ) : (
              <WindowRow key={rows[p.index].key} props={win.rowProps(p.index)}>
                {render(rows[p.index])}
              </WindowRow>
            ),
          )
        : rows.map((r) => <WindowRow key={r.key} props={{}}>{render(r)}</WindowRow>)}
    </tbody>
  );
}

/** The caller's `<tr>` given the window's marker, so the row can be measured and found. */
function WindowRow({ children, props }: { children: ReactNode; props: { "data-win-index"?: number } }) {
  return isValidElement(children) ? cloneElement(children as ReactElement<Record<string, unknown>>, props) : children;
}
