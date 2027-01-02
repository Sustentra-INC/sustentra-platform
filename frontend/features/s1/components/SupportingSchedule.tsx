"use client";

import { NoteButton } from "./Notes";
import { Fragment, useEffect, useState } from "react";

import { getLineSchedule, type LineSchedule, type ScheduleHistoryEntry, type ScheduleRow } from "../api/evidenceTree";
import type { ReviewValue } from "../types/review";
import { avatarTone, initials } from "../utils/personAvatar";
import { ApiError } from "../../../lib/api";
import { userFacingApiError } from "../api/s1Backend";
import type { EngagementConfig } from "../types";
import { andThen, useStillOpen, type MaybePromise } from "../requests/maybePromise";
import type { AskDraft } from "../requests/requestsStore";
import { AddToRequestsModal, type AddToRequestsTarget } from "./AddToRequestsModal";
import { useToast } from "./Toast";
import { AcceptedValuesTable, acceptedRows, onlyDistances } from "./AcceptedValuesTable";
import { ContainerStateSurface } from "./ContainerStateSurface";
import { IconArrowRight, IconChevronDown, IconAiSparkle } from "./icons";
import { fullName } from "./Initials";

/**
 * One calculation line's data point review: the accepted values (read only) and the line's history. Everything is
 * computed by the backend; this only lays it out. Sections stack in a fixed order: header, accepted values, line history (folded).
 */

export interface SupportingScheduleProps {
  engagementId: string;
  /** With onSaveAsk, the header offers Add to request for the line. */
  engagement?: EngagementConfig;
  onSaveAsk?: (draft: AskDraft) => MaybePromise<unknown>;
  serverRecordsActor?: boolean;
  lineKey: string;
  onBack: () => void;
  /** Where the back link goes ("evidence", "dashboard", ...); defaults to evidence. */
  backLabel?: string;
  /** The "Evidence" crumb always opens Evidence (default: the back link's action). */
  onOpenEvidence?: () => void;
  /** The line isn't in this engagement (the API answered 404). */
  onMissing?: () => void;
  /** The documents' readings, for how each prints its quantities ("1,284 therm" for 128.4 MMBtu). */
  readings?: ReviewValue[];
  /** Changes when a document's values were accepted or edited: the page is asked for again. */
  revision?: number;
  /** Opens a document in the document view, at one value when given. */
  onOpenDocument: (documentId: string, valueId?: string) => void;
  onDocumentOrder?: (documents: { documentId: string }[]) => void;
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

export function SupportingSchedule({ engagementId, engagement, onSaveAsk, serverRecordsActor = false, lineKey, onBack, backLabel = "supporting documents", onOpenEvidence, onMissing, readings, revision, onOpenDocument, onDocumentOrder, onOpenCalculationLine, onError }: SupportingScheduleProps) {
  const [asking, setAsking] = useState<AddToRequestsTarget | null>(null);
  const askingOpen = useStillOpen(asking);
  const { show: flash, toast } = useToast();
  const [schedule, setSchedule] = useState<LineSchedule | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let live = true;
    getLineSchedule(engagementId, lineKey)
      .then((next) => {
        if (!live) return;
        // The API and web deploy together: a response without the v2 fields is a failed load, not an empty schedule.
        if (!Array.isArray(next.rows) || !Array.isArray(next.columns)) {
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
  }, [engagementId, lineKey, attempt, revision]);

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
  // Accepted values only (Claire, C-S1): unreviewed and rejected values do not appear. Documents with values
  // still waiting are noted below, so nothing disappears silently.
  const allRows = schedule.rows;
  // An accepted value whose record still waits on another field is listed too, marked as not counted yet,
  // so an accepted month never reads as missing.
  const shown = allRows.filter((r) => isShown(r) || isWaitingOnOtherFields(r));
  const rows = acceptedRows(schedule, shown.map((row) => ({ row, notes: [rowFlag(row), ...fuelTypeNotes(row)].filter((n): n is string => Boolean(n)) })), readings);
  const waitingDocuments = countWaitingDocuments(allRows);
  // The backend sends Level 2 names without a counter, so the label is shown as it is ("Distillate Fuel Oil No. 2").
  const fuelName = line.level2_label;
  const quantityNote = activityQuantityNote(schedule);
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
          <h1>{scheduleName(line)}</h1>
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
          {engagement && onSaveAsk ? (
            <button
              className="s1-button"
              type="button"
              onClick={() => setAsking(lineTarget(line, year, engagement))}
            >
              Add to request
            </button>
          ) : null}
          {/* Internal notes on this calculation line: the same thread as its row on Verification. */}
          <NoteButton target={{ type: "calc_line", key: line.key }} name={scheduleName(line)} />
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

      {waitingDocuments > 0 ? (
        <p className="s1-sch-waiting" role="status">
          {plural(waitingDocuments, "document", "documents")} on this line {waitingDocuments === 1 ? "has" : "have"} values not yet reviewed.{" "}
          <button className="s1-linklike" type="button" onClick={onOpenEvidence ?? onBack}>
            Review in Supporting documents
          </button>
        </p>
      ) : null}

      <section className="s1-sch-vals" aria-label="Accepted values">
        <div className="s1-sch-vals__head">
          <h2 id="s1-sch-vals-title">{`Accepted values: ${fuelName}`}</h2>
          {quantityNote ? <p className="s1-sch-vals__note">{quantityNote}</p> : null}
        </div>
        {rows.length ? (
          <AcceptedValuesTable rows={rows} onOpenDocument={onOpenDocument} onDocumentOrder={onDocumentOrder} />
        ) : (
          <p className="s1-sch-vals__empty">No accepted values on this line yet.</p>
        )}
      </section>

      <LineHistory history={schedule.history} total={schedule.history_total} />

      {asking && engagement && onSaveAsk ? (
        <AddToRequestsModal
          target={asking}
          engagement={engagement}
          serverRecordsActor={serverRecordsActor}
          onCancel={() => setAsking(null)}
          onAdd={(draft) => {
            const mine = asking;
            return andThen(onSaveAsk(draft), () => {
              if (!askingOpen(mine)) return;
              setAsking(null);
              flash("Added to requests");
            });
          }}
        />
      ) : null}
      {toast}
    </section>
  );
}

/* =============================== helpers =============================== */

/** "<Line> · <Level 2>", unless the server's label already names the fuel. */
type NamedLine = Pick<LineSchedule["line"], "key" | "label" | "level2_label" | "facility_id">;
const scheduleName = (line: Pick<NamedLine, "label" | "level2_label">) =>
  line.label.toLowerCase().includes(line.level2_label.toLowerCase()) ? line.label : `${line.label} · ${line.level2_label}`;

/** The line, as the Add to requests window's target (also from the line's calculation panel). */
export function lineTarget(line: NamedLine, year: string | null, engagement: EngagementConfig, category?: string): AddToRequestsTarget {
  const name = scheduleName(line);
  const facility = engagement.facilities.find((f) => f.facilityId === line.facility_id)?.name ?? null;
  const period = year ? `FY ${year}` : null;
  return {
    origin: "calculation_line",
    lineKey: line.key,
    category,
    itemLabel: name,
    facilityName: facility,
    period,
    headerLine: name,
    defaultType: "clarify",
    // As every Add to requests window: what it is about, then a colon. The request line shows nothing else under it.
    prefill: `${name}: `,
  };
}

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

export function reportingYear(period: LineSchedule["reporting_period"]): string | null {
  const a = period.start?.slice(0, 4);
  const b = period.end?.slice(0, 4);
  if (!a) return null;
  return b && b !== a ? `${a} to ${b}` : a;
}

/** The line's activity quantity by the sheet's names ("Document review", rows 43 to 46); the server's own words for the categories it leaves out. */
export function activityQuantityNote(schedule: Pick<LineSchedule, "line" | "activity_quantity_note" | "accepted_values">): string | null {
  const { line, activity_quantity_note } = schedule;
  const name =
    line.category === "stationary" || line.category === "mobile"
      ? line.category === "mobile" && onlyDistances(schedule) ? "Distance" : "Fuel quantity"
      : line.category === "purchased_energy" && /electric/i.test(line.level2_label)
        ? "Electricity quantity"
        : line.category === "contractual"
          ? "Certificates retired"
          : null;
  return name ? `Activity quantity: ${name}` : activity_quantity_note ?? null;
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

/** What a shown row needs said: the value moved since the review, or the record is not counted; null for a row that counts. */
export function rowFlag(r: ScheduleRow): string | null {
  if (r.value_changed_since_review) return `${r.decision === "edited" ? "Edited" : "Accepted"} · Value changed since review`;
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
                      <span className={`s1-team-avatar s1-team-avatar--sm s1-team-avatar--${h.actor_name ? avatarTone(h.actor_name) : 3}`} aria-hidden title={fullName(h.actor_name)}>
                        {h.actor_name ? h.actor_initials || initials(h.actor_name) : null}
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
