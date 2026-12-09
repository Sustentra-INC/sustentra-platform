"use client";

import { NoteButton } from "./Notes";
import { DateMissingDot, RecordQualityFlags } from "./QualityChecksPanel";
import { cloneElement, Fragment, isValidElement, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactElement, type ReactNode } from "react";

import { useWindowedRows } from "../hooks/useWindowedRows";

import { getLineSchedule, type CoverageStatus, type IdentifierGroup, type LineSchedule, type ScheduleCell, type ScheduleHistoryEntry, type ScheduleRow, type ValueSource } from "../api/evidenceTree";
import { resolveFieldKey } from "../utils/resolveFieldKey";
import { avatarTone, initials } from "../utils/personAvatar";
import { ApiError } from "../../../lib/api";
import { userFacingApiError } from "../api/s1Backend";
import { AI_VALUE } from "../constants/copy";
import { useAssignTask } from "../../tasks/AssignTaskContext";
import { ContainerStateSurface } from "./ContainerStateSurface";
import { IconArrowRight, IconChevronDown, IconChevronRight, IconAiSparkle, IconDocument } from "./icons";

/**
 * One calculation line's data point review: what covers each month of the year, which
 * identifiers the documents agree on, the extracted values (read only) and the line's history. Everything is
 * computed by the backend; this only lays it out. Sections stack in a fixed order: header, coverage,
 * source identifiers, accepted values, line history (folded).
 */

export interface SupportingScheduleProps {
  engagementId: string;
  lineKey: string;
  onBack: () => void;
  /** Where the back link goes ("evidence", "dashboard", ...); defaults to evidence. */
  backLabel?: string;
  /** The "Evidence" crumb always opens Evidence (default: the back link's action). */
  onOpenEvidence?: () => void;
  /** The line isn't in this engagement (the API answered 404). */
  onMissing?: () => void;
  /** Opens a document in the extraction review, at one value when given. */
  onOpenDocument: (documentId: string, valueId?: string) => void;
  /** Goes to the line's calculation. Today that is Verification results; it will focus the line. */
  onOpenCalculationLine: (lineKey: string) => void;
  /** Gives the app a chance to handle an ended session; true when it did. */
  onError?: (error: unknown) => boolean;
}

const SCOPE_LABELS: Record<string, string> = { s1: "Scope 1", s2: "Scope 2", biogenic: "Biogenic" };
const CATEGORY_LABELS: Record<string, string> = {
  stationary: "Stationary combustion",
  mobile: "Mobile combustion",
  fugitive: "Fugitive emissions",
  process: "Process emissions",
  purchased_energy: "Purchased energy",
  contractual: "Contractual instruments",
  biogenic: "Biogenic CO₂",
};

type DisplayStatus = CoverageStatus | "rejected";
const STATUS_TEXT: Record<DisplayStatus, string> = {
  rejected: "Rejected",
  counted: "Counted",
  counted_in_part: "Counted in part",
  not_reviewed: "Not reviewed",
  no_document: "No document",
};
/** Count pill per state: shared state chip variant and the words after the number. */
const STATUS_COUNT: Record<DisplayStatus, { chip: string; text: string }> = {
  counted: { chip: "active", text: "counted" },
  counted_in_part: { chip: "partial", text: "in part" },
  not_reviewed: { chip: "open", text: "not reviewed" },
  rejected: { chip: "na", text: "rejected" },
  no_document: { chip: "blocking", text: "no document" },
};
const STATUS_ORDER: DisplayStatus[] = ["counted", "counted_in_part", "not_reviewed", "rejected", "no_document"];

export function SupportingSchedule({ engagementId, lineKey, onBack, backLabel = "supporting documents", onOpenEvidence, onMissing, onOpenDocument, onOpenCalculationLine, onError }: SupportingScheduleProps) {
  const assign = useAssignTask();
  const [schedule, setSchedule] = useState<LineSchedule | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let live = true;
    getLineSchedule(engagementId, lineKey)
      .then((next) => {
        if (!live) return;
        // The API and web deploy together: a response without the v2 fields is a failed load, not an empty schedule.
        if (!Array.isArray(next.rows) || !Array.isArray(next.columns) || !Array.isArray(next.identifier_groups)) {
          setProblem("The data point review came back incomplete. Try again in a moment.");
          return;
        }
        setSchedule(next);
        setProblem(null);
      })
      .catch((error: unknown) => {
        if (!live || onError?.(error)) return;
        if (error instanceof ApiError && error.status === 404 && onMissing) {
          onMissing();
          return;
        }
        setProblem(userFacingApiError(error));
      });
    return () => {
      live = false;
    };
    // onError changes every render of the app; the schedule loads when the line changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [engagementId, lineKey, attempt]);

  if (problem) {
    return (
      <section className="s1-content s1-sch">
        <button className="s1-linklike s1-backlink" type="button" onClick={onBack}>
          ‹ Back to {backLabel}
        </button>
        <div className="s1-system-banner" role="alert">
          <strong>Couldn&apos;t load this data point review</strong>
          <span>{problem} </span>
          <button className="s1-button" type="button" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </button>
        </div>
      </section>
    );
  }
  if (!schedule) {
    return (
      <section className="s1-content s1-sch">
        <ContainerStateSurface state="loading" label="Loading the data point review" />
      </section>
    );
  }

  const { line } = schedule;
  const year = reportingYear(schedule.reporting_period);
  const { columns, identifier_groups: groups } = schedule;
  // Accepted values only (Claire, C-S1): unreviewed and rejected values do not appear. Documents with values
  // still waiting are counted in the coverage strip, so nothing disappears silently.
  const allRows = schedule.rows;
  // An accepted value whose record still waits on another field is listed too, marked as not counted yet,
  // so an accepted month never reads as missing.
  const rows = allRows.filter((r) => isShown(r) || isWaitingOnOtherFields(r));
  const waitingDocuments = countWaitingDocuments(allRows);
  // Numbers are right-aligned; text (vehicle type, on/off road) and dates are left-aligned.
  const isNumeric = (key: string) =>
    key !== "date" && rows.every((r) => {
      const v = key === "activity_quantity" ? r.activity_quantity.value : r.cells[key]?.value;
      return v === null || v === undefined || typeof v === "number";
    });
  // The date header follows the documents: one label when they all agree, else the column's own.
  const dateLabels = new Set(rows.map((r) => r.date.label).filter(Boolean));
  const headerLabel = (c: { key: string; label: string }) => (c.key === "date" && dateLabels.size === 1 ? [...dateLabels][0] : c.label);
  const fileNames = new Map<string, string>([...schedule.values, ...allRows].map((v) => [v.document_id, v.file_name]));
  const showDays = columns.some((c) => c.key === "date") && rows.some((r) => formatDays(r.date));
  const crumbs = [SCOPE_LABELS[line.scope] ?? line.scope, CATEGORY_LABELS[line.category] ?? line.category, line.level2_label, line.label];

  return (
    <section className="s1-content s1-sch">
      {/* The back link sits first, left-aligned, like on the other screens. */}
      <button className="s1-linklike s1-backlink" type="button" onClick={onBack}>
        ‹ Back to {backLabel}
      </button>
      <header className="s1-sch-head">
        <div className="s1-sch-head__id">
          <nav className="s1-sch-crumbs" aria-label="Breadcrumb">
            <button className="s1-linklike s1-sch-crumbs__root" type="button" onClick={onOpenEvidence ?? onBack}>
              Supporting documents
            </button>
            {crumbs.map((c, i) => (
              <Fragment key={`${i}:${c}`}>
                <span aria-hidden>/</span>
                <span className={i === crumbs.length - 1 ? "s1-sch-crumbs__here" : undefined}>{c}</span>
              </Fragment>
            ))}
          </nav>
          {/* "<Line> · <Level 2>", unless the server's label already names the fuel. */}
          <h1>{line.label.toLowerCase().includes(line.level2_label.toLowerCase()) ? line.label : `${line.label} · ${line.level2_label}`}</h1>
          <p className="s1-sch-meta">
            <span className="s1-sch-meta__kind">Data point review</span>
            {year ? <span>Reporting year {year}</span> : null}
          </p>
        </div>
        <div className="s1-sch-head__actions">
          {/* Always present. A line with no calculation yet shows it disabled, with the reason beside it. */}
          <button
            className="s1-button s1-button--pri s1-sch-head__open"
            type="button"
            disabled={schedule.calculated === false}
            aria-describedby={schedule.calculated === false ? "s1-sch-notcalc" : undefined}
            onClick={() => onOpenCalculationLine(line.key)}
          >
            Open calculation line
            <IconArrowRight size={15} aria-hidden />
          </button>
          {assign ? (
            <button
              className="s1-button"
              type="button"
              onClick={() => {
                const name = line.label.toLowerCase().includes(line.level2_label.toLowerCase()) ? line.label : `${line.label} · ${line.level2_label}`;
                assign({ kind: "Data point line", label: name, target: { kind: "line", item_id: line.key }, title: `Review ${name}` });
              }}
            >
              Assign to…
            </button>
          ) : null}
          {/* Internal notes on this calculation line: the same thread as its row on Verification. */}
          <NoteButton target={{ type: "calc_line", key: line.key }} name={line.label.toLowerCase().includes(line.level2_label.toLowerCase()) ? line.label : `${line.label} · ${line.level2_label}`} />
          {schedule.calculated === false ? (
            <p id="s1-sch-notcalc" className="s1-muted s1-sch-notcalc">
              {schedule.calculation_blocked
                ? `Not calculated: ${schedule.calculation_blocked}`
                : allRows.some(isWaiting)
                ? "Not calculated yet: values on this line are waiting for review."
                : "No calculation for this line yet."}
            </p>
          ) : null}
        </div>
      </header>

      <CoverageChart
        coverage={schedule.coverage}
        rows={allRows}
        fileNames={fileNames}
        onOpenDocument={onOpenDocument}
        notice={
          waitingDocuments > 0 ? (
            <p className="s1-sch-waiting" role="status">
              {plural(waitingDocuments, "document", "documents")} on this line {waitingDocuments === 1 ? "has" : "have"} values not yet reviewed.{" "}
              <button className="s1-linklike" type="button" onClick={onOpenEvidence ?? onBack}>
                Review in Supporting documents
              </button>
            </p>
          ) : null
        }
      />

      <section className="s1-sch-ids" aria-label="Source identifiers">
        <h2 id="s1-sch-ids-title">Source identifiers</h2>
        {groups.length ? (
          <ul>
            {groups.map((g) => (
              <IdentifierItem key={g.label} group={g} onOpenDocument={onOpenDocument} />
            ))}
          </ul>
        ) : (
          <p className="s1-muted">No identifiers were read from these documents.</p>
        )}
      </section>

      <section className="s1-sch-vals" aria-label="Accepted values">
        <div className="s1-sch-vals__head">
          <h2 id="s1-sch-vals-title">Accepted values</h2>
          {schedule.activity_quantity_note ? <p className="s1-sch-vals__note">{schedule.activity_quantity_note}</p> : null}
        </div>
        {rows.length ? (
          <div className="s1-sch-values">
            <table className="s1-table">
              <thead>
                <tr>
                  {columns.map((c) => (
                    <Fragment key={c.key}>
                      <th className={c.key === "date" ? "s1-sch-values__period" : isNumeric(c.key) ? "s1-num" : ""}>{headerLabel(c)}</th>
                      {c.key === "date" && showDays ? <th className="s1-sch-values__days">Days</th> : null}
                    </Fragment>
                  ))}
                  <th>Saved by</th>
                  <th className="s1-sch-values__doc">Document</th>
                </tr>
              </thead>
              <WindowedBody rows={rows} columns={columns.length + 2 + (showDays ? 1 : 0)} render={(r) => {
                const flag = rowFlag(r);
                return (
                  <tr key={r.record_key}>
                    {columns.map((c) => (
                      <Fragment key={c.key}>
                        {c.key === "date" ? (
                          <td className="s1-sch-values__period">
                            <span>{formatPeriod(r.date)}</span>
                            {flag ? <span className="s1-sch-row__flag">{flag}</span> : null}
                            {fuelTypeNotes(r).map((note) => (
                              <span key={note} className="s1-sch-row__flag">
                                {note}
                              </span>
                            ))}
                            <DateMissingDot missing={r.date_missing} />
                            <RecordQualityFlags flags={r.quality} onOpenDocument={onOpenDocument} />
                          </td>
                        ) : (
                          <td className={isNumeric(c.key) ? "s1-num" : ""}>
                            <ValueLink column={headerLabel(c)} row={r} text={cellText(c.key, r)} source={sourceOf(c.key, r)} onOpenDocument={onOpenDocument}>
                              <CellValue cell={c.key === "activity_quantity" ? r.activity_quantity : r.cells[c.key]} />
                            </ValueLink>
                          </td>
                        )}
                        {c.key === "date" && showDays ? <td className="s1-sch-values__days">{formatDays(r.date)}</td> : null}
                      </Fragment>
                    ))}
                    <td>{r.saved_by ? <SavedBy row={r} saved={r.saved_by} /> : null}</td>
                    <td className="s1-sch-values__doc">
                      <button
                        className="s1-doc-link s1-sch-doclink"
                        type="button"
                        aria-label={`Open ${r.file_name}${r.page ? `, page ${r.page}` : ""} at this value`}
                        title={r.file_name}
                        onClick={() => onOpenDocument(r.document_id, r.candidate_id ? resolveFieldKey({ candidateId: r.candidate_id, backendFieldId: "" }) : undefined)}
                      >
                        <IconDocument size={14} aria-hidden />
                        <span>{r.file_name}</span>
                      </button>
                    </td>
                  </tr>
                );
              }} />
            </table>
          </div>
        ) : (
          <p className="s1-sch-vals__empty">No accepted values on this line yet.</p>
        )}
      </section>

      <LineHistory history={schedule.history} total={schedule.history_total} />
    </section>
  );
}

/* =============================== helpers =============================== */

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
const ACTION_WORDS: Record<Exclude<ScheduleHistoryEntry["action"], "extracted">, string> = {
  accepted: "accepted",
  corrected: "corrected",
  added: "added",
  rejected: "rejected",
  asked_for_more_evidence: "asked for more evidence on",
};

/** The history sentence: who, what, the value, and where it came from. The server sends the parts. */
export function historySentence(h: ScheduleHistoryEntry): string {
  if (h.action === "extracted") {
    return `System extracted ${plural(h.count ?? 0, "value", "values")} from ${plural(h.documents ?? 0, "document", "documents")} placed in this line`;
  }
  const who = h.actor_name || "A reviewer";
  const verb = ACTION_WORDS[h.action] ?? h.action;
  if ((h.count ?? 1) > 1) return `${who} ${verb} ${h.count} values`;
  const value = h.value ? `${h.value}${h.unit ? ` ${h.unit}` : ""}` : "";
  const what = [h.field, value].filter(Boolean).join(" ");
  const from = h.file_name ? ` from ${h.file_name}${h.page ? `, page ${h.page}` : ""}` : "";
  const sentence = `${who} ${verb}${what ? ` ${what}` : " a value"}${from}`;
  return h.superseded_by_reread ? `${sentence} (no longer applies: the document was re-read)` : sentence;
}

function reportingYear(period: LineSchedule["reporting_period"]): string | null {
  const a = period.start?.slice(0, 4);
  const b = period.end?.slice(0, 4);
  if (!a) return null;
  return b && b !== a ? `${a} to ${b}` : a;
}

function monthName(month: string): string {
  const d = new Date(`${month}-01T00:00:00`);
  return Number.isNaN(d.getTime()) ? month : d.toLocaleDateString(undefined, { month: "short", year: "numeric" });
}

/** MM/DD/YY from an ISO date or timestamp, without a timezone shift. */
function formatDate(iso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  return m ? `${m[2]}/${m[3]}/${m[1].slice(2)}` : iso;
}

function shortMonth(month: string): string {
  const d = new Date(`${month}-01T00:00:00`);
  return Number.isNaN(d.getTime()) ? month : d.toLocaleDateString(undefined, { month: "short" });
}

/** "start – end", or one date when the record has no span. */
function formatPeriod(d: ScheduleRow["date"]): string {
  const from = d.start ?? d.end;
  if (!from) return "";
  return d.end && d.start && d.end !== d.start ? `${formatDate(d.start)} – ${formatDate(d.end)}` : formatDate(from);
}

/** "N days" from the server, only for a record with a span. */
function formatDays(d: ScheduleRow["date"]): string {
  const spans = Boolean(d.start && d.end && d.start !== d.end);
  return d.days && spans ? `${d.days} ${d.days === 1 ? "day" : "days"}` : "";
}

/** A cell's value as the server sent it (the page never rounds or regroups a number), with its unit after. */
function CellValue({ cell }: { cell: ScheduleCell | undefined }) {
  if (!cell || cell.value === null || cell.value === undefined || cell.value === "") return null;
  return (
    <>
      <span className="s1-sch-values__qty">{String(cell.value)}</span>
      {cell.unit ? (
        <>
          {" "}
          <span className="s1-sch-values__unit">{cell.unit}</span>
        </>
      ) : null}
    </>
  );
}

/** Who reviewed the value, labelled the way the design standard says (Accepted by / Corrected by) · date. */
function SavedBy({ row, saved }: { row: ScheduleRow; saved: NonNullable<ScheduleRow["saved_by"]> }) {
  return (
    <span className="s1-sch-who">
      <span className={`s1-team-avatar s1-team-avatar--sm s1-team-avatar--${avatarTone(saved.name)}`} aria-hidden>
        {initials(saved.name)}
      </span>
      <span>
        {row.decision === "edited" ? "Corrected" : "Accepted"} by {saved.name}
        {saved.at ? <span className="s1-sch-who__at"> · {formatLocal(saved.at, false)}</span> : null}
      </span>
    </span>
  );
}

function formatValue(c: ScheduleCell): string {
  if (c.value === null || c.value === undefined || c.value === "") return "";
  // Shown as the server sent it: the page never rounds or regroups a number.
  const v = String(c.value);
  return c.unit ? `${v} ${c.unit}` : v;
}

function cellText(key: string, r: ScheduleRow): string {
  const cell: ScheduleCell | undefined = key === "activity_quantity" ? r.activity_quantity : r.cells[key];
  return cell ? formatValue(cell) : "";
}

type CoverageMonth = LineSchedule["coverage"][number];

/** The records read from this month's documents (by date when the record has one). */
function monthRows(m: CoverageMonth, rows: ScheduleRow[]): ScheduleRow[] {
  return rows.filter((r) => {
    if (!m.document_ids.includes(r.document_id)) return false;
    const a = r.date.start?.slice(0, 7);
    const b = r.date.end?.slice(0, 7) ?? a;
    return !a || (a <= m.month && (b ?? a) >= m.month);
  });
}

/** A month whose only values were rejected reads "Rejected", not "Not reviewed". */
function displayStatus(m: CoverageMonth, rows: ScheduleRow[]): DisplayStatus {
  if (m.status !== "not_reviewed") return m.status;
  // Every document of the month must have rows in it, and all of them rejected; otherwise the server's status stands.
  const here = monthRows(m, rows);
  const allRejected = m.document_ids.length > 0 && m.document_ids.every((id) => {
    const mine = here.filter((r) => r.document_id === id);
    return mine.length > 0 && mine.every((r) => r.decision === "rejected");
  });
  return allRejected ? "rejected" : m.status;
}

/** Fields a reviewer rejected on some record of the month, that no record of the month still waits on. Checked per record, not pooled. */
function decidedFields(m: CoverageMonth, rows: ScheduleRow[]): Set<string> {
  const here = monthRows(m, rows);
  const stillWaiting = new Set(here.flatMap((r) => r.waiting_on ?? []));
  return new Set(here.flatMap((r) => r.rejected_fields ?? []).filter((f) => !stillWaiting.has(f)));
}

/** A value the reviewer accepted or corrected. An older server sends no decision; then `accepted` decides. */
export function isAccepted(r: ScheduleRow): boolean {
  return r.decision ? r.decision === "accepted" || r.decision === "edited" : r.accepted;
}

/** The reviewer accepted this record's values but rejected a sibling field, so the record is not counted. Every field is decided. */
function isAcceptedWithRejectedSibling(r: ScheduleRow): boolean {
  return r.decision === "awaiting_other_fields" && !!r.rejected_fields?.length && !r.waiting_on?.length;
}

/** The reviewer accepted this record's value, and the record still waits on another field (the server's `waiting_on`), so it is not counted yet. */
export function isWaitingOnOtherFields(r: ScheduleRow): boolean {
  return r.decision === "awaiting_other_fields" && !!r.waiting_on?.length;
}

/** Shown on the page: accepted or corrected values, and accepted values whose record is not counted because a sibling was rejected. */
export function isShown(r: ScheduleRow): boolean {
  return isAccepted(r) || isAcceptedWithRejectedSibling(r);
}

/** A row still has an undecided field: unreviewed, asked for more evidence, or with other fields to decide. Fully decided rows do not wait. */
export function isWaiting(r: ScheduleRow): boolean {
  if (isShown(r) || r.decision === "rejected") return false;
  return r.decision === "not_reviewed" || r.decision === "needs_more_evidence" || !!r.waiting_on?.length || !r.decision;
}

/** Documents that have at least one value still waiting for review. */
export function countWaitingDocuments(rows: ScheduleRow[]): number {
  return new Set(rows.filter(isWaiting).map((r) => r.document_id)).size;
}

/** The word on a shown row: "Edited" for a corrected value, "Not counted" when a sibling field was rejected; null for plain accepted rows. */
export function rowFlag(r: ScheduleRow): string | null {
  if (r.value_changed_since_review) return `${r.decision === "edited" ? "Edited" : "Accepted"} · Value changed since review`;
  if (r.decision === "edited") return "Edited";
  if (isAcceptedWithRejectedSibling(r)) return `Not counted — ${r.rejected_fields?.join(", ")} rejected`;
  if (isWaitingOnOtherFields(r)) return `Not counted yet — waiting on ${r.waiting_on?.join(", ")}`;
  return null;
}

/** B-11: where a record's fuel type came from, in the changelog's words. Nothing for a record whose fuel is its own. */
export function fuelTypeNotes(r: Pick<ScheduleRow, "fuel_type_source" | "fuel_type_flags">): string[] {
  const notes: string[] = [];
  const source = r.fuel_type_source;
  if (source?.source === "line") {
    const placed = [source.placed_by ? `placed by ${source.placed_by}` : null, source.placed_at ? formatLocal(source.placed_at, false) : null].filter(Boolean);
    notes.push(`Fuel type taken from the line${placed.length ? ` (${placed.join(", ")})` : ""}`);
  }
  if (r.fuel_type_flags?.includes("fuel_type_differs_from_line")) notes.push("Fuel type differs from the line: check which is right");
  return notes;
}

function formatDateTime(iso: string): string {
  return formatLocal(iso, true);
}

/** One formatter for every timestamp on the page (Saved by, line history): the reader's local day, so the two never disagree. */
function formatLocal(iso: string, withTime: boolean): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const two = (n: number) => String(n).padStart(2, "0");
  const day = `${two(d.getMonth() + 1)}/${two(d.getDate())}/${two(d.getFullYear() % 100)}`;
  return withTime ? `${day}, ${two(d.getHours())}:${two(d.getMinutes())}` : day;
}

/** Where one cell's value was read; the quantity falls back to the row's own candidate and page. */
function sourceOf(key: string, r: ScheduleRow): ValueSource {
  if (key === "activity_quantity") {
    const q = r.activity_quantity;
    return { candidate_id: q.candidate_id ?? r.candidate_id, page: q.page ?? r.page, sheet: q.sheet, cell: q.cell };
  }
  return r.cells[key] ?? {};
}

/** A value that opens its own source: the review opens at that value, or at the document when nothing says where. */
function ValueLink({ column, row, text, source, onOpenDocument, children }: { column: string; row: ScheduleRow; text: string; source: ValueSource; onOpenDocument: (documentId: string, valueId?: string) => void; children?: ReactNode }) {
  if (!text) return null;
  const where = source.sheet ? `sheet ${source.sheet}${source.cell ? `, cell ${source.cell}` : ""}` : source.page ? `page ${source.page}` : null;
  const label = `Open ${row.file_name}, ${where ?? "page 1, no page was recorded"} at ${column} ${text}`;
  return (
    <>
      <button
        className="s1-linklike"
        type="button"
        aria-label={label}
        title={where ?? "No page was recorded for this value; the document opens at page 1."}
        onClick={() => onOpenDocument(row.document_id, source.candidate_id ? resolveFieldKey({ candidateId: source.candidate_id, backendFieldId: "" }) : undefined)}
      >
        {children ?? text}
      </button>
      {where ? null : <span className="s1-muted s1-sch-nopage"> (no page recorded, opens at page 1)</span>}
    </>
  );
}

/** A month's counted quantity, a computed share of its bills: whole units once it is in the hundreds. */
function formatQuantity(n: number): string {
  return n.toLocaleString(undefined, { maximumFractionDigits: Math.abs(n) >= 100 ? 0 : 3 });
}

/** Bar height as a share of the tallest bar: a month with no figure gets a stand-in height, a month with no document a full one. */
function barShare(m: CoverageMonth, max: number): number {
  if (m.status === "no_document") return 1;
  if (m.quantity === null || max <= 0) return 0.4;
  return m.quantity / max;
}

/** The figure over a bar: the counted quantity, "None" when the month has no document, else nothing
 *  (a month waiting for review has no counted figure; its colour and the counts above say so). */
function barValue(m: CoverageMonth): string {
  if (m.quantity !== null) return formatQuantity(m.quantity);
  return m.status === "no_document" ? "None" : "";
}

/** Coverage as one bar per month, coloured and patterned by state; a month with one document opens it. */
function CoverageChart({
  coverage,
  rows,
  fileNames,
  onOpenDocument,
  notice,
}: {
  coverage: CoverageMonth[];
  /** Every record on the line: a month whose only values were rejected reads Rejected, and decided fields stop waiting. */
  rows: ScheduleRow[];
  fileNames: Map<string, string>;
  onOpenDocument: (documentId: string) => void;
  /** The documents still waiting for review, under the head. */
  notice?: ReactNode;
}) {
  const statusOf = (m: CoverageMonth) => displayStatus(m, rows);
  const waitingOf = (m: CoverageMonth) => (m.waiting_on ?? []).filter((f) => !decidedFields(m, rows).has(f));
  const max = Math.max(0, ...coverage.map((m) => m.quantity ?? 0));
  const units = [...new Set(coverage.map((m) => m.unit).filter((u): u is string => Boolean(u)))];
  const years = new Set(coverage.map((m) => m.month.slice(0, 4)));
  const label = (m: CoverageMonth) => (years.size > 1 ? monthName(m.month) : shortMonth(m.month));
  const first = coverage[0];
  const last = coverage[coverage.length - 1];
  const range = !first
    ? ""
    : years.size > 1
      ? `${monthName(first.month)} to ${monthName(last.month)}`
      : first === last
        ? monthName(first.month)
        : `${shortMonth(first.month)} to ${shortMonth(last.month)} ${first.month.slice(0, 4)}`;
  const counts = STATUS_ORDER.map((s) => ({ s, n: coverage.filter((m) => statusOf(m) === s).length })).filter((c) => c.n > 0);
  const notes = coverage.filter((m) => m.document_ids.length > 1 || waitingOf(m).length || m.flags?.includes("unconverted"));
  const summary = coverage
    .map((m) => `${monthName(m.month)}: ${STATUS_TEXT[statusOf(m)]}${m.quantity !== null ? `, ${formatQuantity(m.quantity)}${m.unit ? ` ${m.unit}` : ""}` : ""}`)
    .join("; ");

  return (
    <section className="s1-sch-cov" aria-label="Coverage by month">
      <div className="s1-sch-cov__head">
        <h2 id="s1-sch-cov-title">
          Coverage{" "}
          {coverage.length ? <span className="s1-sch-cov__period">Monthly</span> : null}
        </h2>
        {counts.length ? (
          <ul className="s1-sch-cov__counts" aria-label="Coverage counts">
            {counts.map(({ s, n }) => (
              <li key={s} className={`s1-state s1-state--${STATUS_COUNT[s].chip}`}>
                {n} {STATUS_COUNT[s].text}
              </li>
            ))}
          </ul>
        ) : null}
      </div>
      <p className="s1-muted s1-sch-cov__basis">Counts accepted values only.</p>
      {notice}
      {coverage.length ? (
        <>
          <div className="s1-sch-cov__axis">
            <span>{units.join(" / ")}</span>
            <span>{range}</span>
          </div>
          <div
            className={`s1-sch-chart${coverage.length < 6 ? " s1-sch-chart--few" : ""}`}
            role="group"
            aria-label={`Coverage by month, ${range}. ${summary}.`}
            style={{ "--cols": coverage.length } as CSSProperties}
          >
            {coverage.map((m) => {
              const status = statusOf(m);
              const body = (
                <>
                  <span className="s1-sch-bar__plot">
                    {barValue(m) ? <span className="s1-sch-bar__val">{barValue(m)}</span> : null}
                    <span className="s1-sch-bar__fill" style={{ "--bar": barShare(m, max) } as CSSProperties} />
                  </span>
                  <span className="s1-sch-bar__label">{label(m)}</span>
                </>
              );
              const cls = `s1-sch-bar s1-sch-bar--${status}`;
              return m.document_ids.length === 1 ? (
                <button
                  key={m.month}
                  className={cls}
                  type="button"
                  aria-label={`${monthName(m.month)}: ${STATUS_TEXT[status]}. Open the document`}
                  onClick={() => onOpenDocument(m.document_ids[0])}
                >
                  {body}
                </button>
              ) : (
                <div key={m.month} className={cls}>
                  {body}
                </div>
              );
            })}
          </div>
          {notes.length ? (
            <ul className="s1-sch-cov__notes">
              {notes.map((m) => (
                <li key={m.month}>
                  <span className="s1-sch-cov__note-month">{monthName(m.month)}</span>
                  {m.flags?.includes("unconverted") ? <span>units differ</span> : null}
                  {waitingOf(m).length ? <span>Waiting on: {waitingOf(m).join(", ")}</span> : null}
                  {m.document_ids.length > 1
                    ? m.document_ids.map((id, i) => (
                        <button
                          key={id}
                          className="s1-linklike"
                          type="button"
                          aria-label={`${monthName(m.month)}: open ${fileNames.get(id) ?? `document ${i + 1}`}`}
                          onClick={() => onOpenDocument(id)}
                        >
                          {fileNames.get(id) ?? `Document ${i + 1}`}
                        </button>
                      ))
                    : null}
                </li>
              ))}
            </ul>
          ) : null}
        </>
      ) : (
        <p className="s1-muted">No months to show yet.</p>
      )}
    </section>
  );
}

/** The line's history, folded by default; each event says who did it, then what, then when. The system's own
 *  events (extraction) get the AI sparkle. */
function LineHistory({ history, total }: { history: LineSchedule["history"]; total?: number | null }) {
  const count = total ?? history.length;
  return (
    <section className="s1-sch-hist" aria-label="Line history">
      <details className="s1-sch-history">
        <summary>
          <IconChevronDown size={16} aria-hidden className="s1-sch-hist__chevron" />
          <h2 id="s1-sch-hist-title">Line history</h2>
          <span className="s1-sch-hist__count">{count}</span>
        </summary>
        {history.length ? (
          <>
            {(total ?? 0) > history.length ? <p className="s1-muted">Showing the latest {history.length}</p> : null}
            <ol>
              {history.map((h, i) => {
                const sentence = historySentence(h);
                const system = h.action === "extracted";
                const actor = system ? "System" : sentence.startsWith(`${h.actor_name || "A reviewer"} `) ? h.actor_name || "A reviewer" : null;
                const rest = actor ? sentence.slice(actor.length) : sentence;
                return (
                  <li key={`${h.at ?? "none"}:${i}`}>
                    {system ? (
                      <span className="s1-team-avatar s1-team-avatar--sm s1-team-avatar--3" aria-hidden>
                        <IconAiSparkle size={14} />
                      </span>
                    ) : (
                      <span className={`s1-team-avatar s1-team-avatar--sm s1-team-avatar--${h.actor_name ? avatarTone(h.actor_name) : 3}`} aria-hidden>
                        {h.actor_name ? initials(h.actor_name) : null}
                      </span>
                    )}
                    <span className="s1-sch-hist__text">
                      {actor ? <strong>{actor}</strong> : null}
                      {rest}
                    </span>
                    {h.at ? <span className="s1-sch-hist__at">{formatDateTime(h.at)}</span> : null}
                  </li>
                );
              })}
            </ol>
          </>
        ) : (
          <p className="s1-sch-hist__empty">Nothing has happened on this line yet.</p>
        )}
      </details>
    </section>
  );
}

/** One identifier: "n of N documents"; opens to group the documents by value, with a Not found group. */
function IdentifierItem({ group, onOpenDocument }: { group: IdentifierGroup; onOpenDocument: (documentId: string) => void }) {
  const [open, setOpen] = useState(false);
  const all = group.documents_with === group.documents_total;
  const summary = group.values.length > 1 ? `${group.values.length} values` : (group.values[0]?.value.trim() || "Not found");
  const count = (n: number) => `${n} ${n === 1 ? "document" : "documents"}`;
  const docLink = (d: { document_id: string; file_name: string; read_by_claude?: boolean }) => (
    <span key={d.document_id}>
      <button className="s1-linklike" type="button" aria-label={`Open ${d.file_name}`} onClick={() => onOpenDocument(d.document_id)}>
        {d.file_name}
      </button>
      {d.read_by_claude ? <span className="s1-muted"> · {AI_VALUE.readBy}</span> : null}
    </span>
  );
  return (
    <li className={all ? "" : "is-partial"}>
      <button className="s1-sch-ids__toggle" type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="s1-sch-ids__top">
          <span className="s1-sch-ids__label">
            {open ? <IconChevronDown size={14} aria-hidden /> : <IconChevronRight size={14} aria-hidden />}
            {group.label}
          </span>
          <span className="s1-sch-ids__n">
            {group.documents_with} of {group.documents_total} {group.documents_total === 1 ? "document" : "documents"}
          </span>
        </span>
        <span className="s1-sch-ids__value" title={summary}>
          {summary}
        </span>
        <span className="s1-sch-ids__bar" aria-hidden>
          <span style={{ "--share": group.documents_total ? group.documents_with / group.documents_total : 0 } as CSSProperties} />
        </span>
      </button>
      {group.matched_by?.length ? <p className="s1-muted s1-sch-ids__how">Matched by: {group.matched_by.join("; ")}</p> : null}
      {open ? (
        <ul className="s1-sch-ids__groups">
          {group.values.map((v) => (
            <li key={v.value}>
              <span className="s1-sch-ids__gname">
                {v.value.trim() ? v.value : "Not found"} · {count(v.documents.length)}
              </span>
              <span className="s1-sch-ids__docs">{v.documents.map(docLink)}</span>
            </li>
          ))}
          {group.not_found.length ? (
            <li>
              <span className="s1-sch-ids__gname">Not found · {count(group.not_found.length)}</span>
              <span className="s1-sch-ids__docs">{group.not_found.map(docLink)}</span>
            </li>
          ) : null}
        </ul>
      ) : null}
    </li>
  );
}

/** The table body: every row when there are 100 or fewer, else a window of the rows near the screen (an empty row
 *  stands in for the rest). A windowed table keeps the column widths its first rows gave it (as shares of the table),
 *  so they do not shift as the window moves; below 100 rows the table lays itself out as it always did. */
function WindowedBody({ rows, columns, render }: { rows: ScheduleRow[]; columns: number; render: (row: ScheduleRow) => ReactNode }) {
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
              <WindowRow key={rows[p.index].record_key} props={win.rowProps(p.index)}>
                {render(rows[p.index])}
              </WindowRow>
            ),
          )
        : rows.map((r) => <WindowRow key={r.record_key} props={{}}>{render(r)}</WindowRow>)}
    </tbody>
  );
}

/** The caller's `<tr>` given the window's marker, so the row can be measured and found. */
function WindowRow({ children, props }: { children: ReactNode; props: { "data-win-index"?: number } }) {
  return isValidElement(children) ? cloneElement(children as ReactElement<Record<string, unknown>>, props) : children;
}
