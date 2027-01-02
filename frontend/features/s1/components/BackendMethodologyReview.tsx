"use client";

import type { MethodologyLogEntry } from "../utils/engagementActivity";
import { ProvenanceLabel, type ProvenanceAction } from "./ProvenanceLabel";
import { formatStampTime, signerInitials } from "../document-panel/stamp";
import { createContext, Fragment, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { ChevronDown, ChevronRight } from "lucide-react";

import { userFacingApiError } from "../api/s1Backend";
import {
  acceptBox,
  boundaryListWaits,
  boxAccepted,
  methodologyBoxViews,
  SECTION_OF,
  undoAcceptBox,
  addRow,
  getBoxHistory,
  skippedOfError,
  editField,
  getMethodologyReview,
  acceptFacilityShares,
  type AcceptedFacilities,
  type FacilityShares,
  autoReadActive,
  rejectField,
  revealField,
  removeRow,
  pageOf,
  revertField,
  resolveField,
  openIssue,
  isEntityRow,
  ISSUE_WORD,
  explanationOf,
  sourceLocation,
  type SourceAt,
  type BoxHistoryEntry,
  type BoxSkipped,
  type MethodologyBox,
  type AiStatus,
  type CatalogField,
  type MethodologyRecord,
  type MethodologySuggestion,
  type MethodologyReviewData,
  type MethodologyValue,
} from "../api/methodologyReview";
import type { EngagementConfig } from "../types";
import type { Ask } from "../types/requests";
import type { MaybePromise } from "../requests/maybePromise";
import { andThen } from "../requests/maybePromise";
import type { AskDraft } from "../requests/requestsStore";
import { dropReasonWords, itemLabel, valueText } from "../utils/methodologyText";
import { IconRetry } from "./icons";
import { AddToRequestsModal, type AddToRequestsTarget } from "./AddToRequestsModal";
import { AiExplainPopover } from "./AiExplainPopover";
import { SHOW_METHODOLOGY_BIOGENIC } from "../constants/features";
import { Dropdown, type DropdownOption } from "./Dropdown";
import { NoteButton } from "./Notes";
import { FacilitiesEditor, shownFacilities } from "./FacilitiesEditor";
import { SaveStatus, type SetupSaveInfo } from "./SetupSaveStatus";
import { SignOffContext, SignOffControl } from "./SignOff";
import { useTyped } from "../document-panel/leave";
import type { OpenedPlace } from "../utils/sourceAnchor";
import { fullName, Initials } from "./Initials";

/**
 * Methodology review in backend mode: what the client's reports state about the inventory
 * boundary and methods, as Claude's suggestions with their quotes, and the reviewer's
 * decision on each. Fields, groups and allowed values all come from the API's catalog.
 * Claude only suggests; nothing counts until a reviewer accepts or edits it.
 */

const STATUS_WORD: Record<string, string> = { pending: "Pending", accepted: "Accepted", edited: "Edited", rejected: "Rejected" };

const ACTION_WORD: Record<string, string> = {
  accept: "Accepted",
  edit: "Edited",
  reject: "Rejected",
  revert: "Reverted",
  add_row: "Row added",
  remove_row: "Row removed",
};

/** The page is two cards. The API's groups under Methods; every other group sits in Inventory Boundary. */
/** What each section's first column is called, and which sections hold Yes / No answers (their value column reads "Included"). */
const BOX_ITEM: Record<string, string> = { gases: "Gas", scope1: "Category", scope2_location: "Category", scope2_market: "Category", biogenic: "Type" };
const INCLUDED_BOXES = ["scope1", "scope2_location", "scope2_market", "biogenic"];
/** Who proposed a value: the AI, or Sustentra's own reading rules (``origin: "rules"``), never a model name. */
/** The login the server records on a value the client stated in its own report. */
export const CLIENT_STATED_LOGIN = "company";

/** "report p. 5" when the record's source names a page. */
function reportPage(record: MethodologyRecord): string | undefined {
  const page = record.suggestion ? pageOf(record.suggestion.source_reference) : null;
  return typeof page === "number" ? `report p. ${page}` : undefined;
}

export function suggestedBy(origin: string | undefined): string {
  if (origin === "setup") return "Engagement setup";
  if (origin === "evidence") return "supporting documents";
  return origin === "rules" ? "Sustentra's rules" : "Sustentra's AI";
}

/** A value made from what the engagement already knows (Setup, or the supporting documents), not read by the AI or the rules. */
const isKnownOrigin = (origin: string | undefined) => origin === "setup" || origin === "evidence";

/** What a GWP row reads when the document gives no horizon: none is assumed. */
export const GWP_NO_HORIZON = "Not stated";
const isObjectValue = (v: MethodologyValue | undefined): v is { [key: string]: MethodologyValue } => v !== null && typeof v === "object" && !Array.isArray(v);
/** Where each row group's "Add" button lives: the header of the block that holds those rows. */
const ADD_ROW_TEXT: Record<string, string> = { "factor:scope1": "Add source", "factor:scope2": "Add source" };
/** In the boundary box the facility list comes before this row (the server's order: period, approach, boundary sentence, then the exclusion). */
const BOUNDARY_TAIL_START = "exclusion:boundary";
/** The one-sentence stand-in the server keeps where the facility list now sits. */
const BOUNDARY_SENTENCE = "boundary:entities";
/** The smallest year the Base year box takes (the server's 422 says the same). */
const YEAR_MIN = 1990;

/** Button words for the row groups the API lists (it gives codes only); any other code gets a general label. */
const ADD_ROW_LABEL: Record<string, string> = {
  "factor:scope1": "Add Scope 1 factor row",
  "factor:scope2": "Add Scope 2 factor row",
};

/** Options that stand alone (the server's STANDALONE_OPTIONS): the explicit answer when nothing is named. */
const STANDALONE = ["None", "Not stated"];
const isStandalone = (option: string) => STANDALONE.includes(option);
/** Scopes covered is chosen from a drop-down (PRO-85); the other multiselects are tick boxes. */
const SCOPES_FIELD = "scopes:covered";

/** "Mark for client follow-up": what a row needs from the page that mounts it (the same request store as Add to requests). */
export interface FollowUpSupport {
  engagement: EngagementConfig;
  asks: Ask[];
  onSaveAsk: (draft: AskDraft) => MaybePromise<unknown>;
  onOpenRequests?: () => void;
  /** The server records the signed-in user as the person who raised it. */
  serverRecordsActor?: boolean;
}

/** The row's open follow-up request (not yet sent, or sent): one per row. A resolved or withdrawn one is closed. */
export function openFollowUp(asks: Ask[], fieldId: string): Ask | undefined {
  return asks.find((a) => a.source.origin === "methodology_row" && a.source.fieldKey === fieldId && (a.state === "not_yet_sent" || a.state === "requested"));
}

/** "Nov 20, 2026" in the reader's locale, or the stamp as it came when it is not a date. */
function requestedOn(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

/** One folding rule for option names, like the server's: case-folded, single spaces. */
const foldOption = (text: string) => text.toLowerCase().replaceAll("\u00df", "ss").split(/\s+/).filter(Boolean).join(" ");

/** What an empty row reads, by the server's display state. Never "Not set". */
export function emptyWords(status: string): string {
  // An empty value shows nothing: "Not detected", "Not decided yet" and "Not checked yet" are gone.
  return status === "rejected" ? "Rejected, no value" : "";
}

export function statusWord(status: string | undefined | null): string {
  if (!status) return "Pending";
  return STATUS_WORD[status] ?? "Status unknown";
}

const AUTO_READ_POLL_MS = 3000;

/** "a.pdf", "a.pdf and b.xlsx", "a.pdf, b.xlsx and 2 more": the files a read names. */
function fileList(names: string[]): string {
  if (names.length === 0) return "the client's summary documents";
  if (names.length <= 2) return names.join(" and ");
  return `${names.slice(0, 2).join(", ")} and ${names.length - 2} more`;
}

/** Null when Claude can be asked; otherwise the server's sentence for why not. */
export { dropReasonWords, itemLabel, valueText };

const usd = (value: number): string => `$${value.toFixed(2)}`;

/** "Sustentra's AI $3.18 · Scans $1.30 (20 pages) · Limit $50.00", or null when the server sent no spend. */
export function spendWords(ai: AiStatus): string | null {
  const { month_spend_usd: spent, scan_spend_usd: scans, scan_pages: pages, cap_usd: cap } = ai;
  if (typeof spent !== "number" || !Number.isFinite(spent)) return null;
  const parts = [`Sustentra's AI ${usd(spent)}`];
  if (typeof scans === "number" && Number.isFinite(scans)) {
    const n = typeof pages === "number" && Number.isFinite(pages) ? pages : 0;
    parts.push(`Scans ${usd(scans)} (${n} ${n === 1 ? "page" : "pages"})`);
  }
  if (typeof cap === "number" && Number.isFinite(cap)) parts.push(`Limit ${usd(cap)}`);
  return parts.join(" · ");
}

export function aiStatusWords(ai: AiStatus): string | null {
  if (ai.enabled && ai.reason_code === null) return null;
  return ai.reason ?? "AI suggestions are not available";
}

function when(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

/** The change-log lines for the activity drawer, from every field's history. */
/** What a recorded history action means as a person's act. Reverts and row changes carry no label. */
const HISTORY_ACTION: Record<string, ProvenanceAction> = { accept: "accepted", edit: "corrected", reject: "rejected" };

export function methodologyActivityFrom(data: MethodologyReviewData): MethodologyLogEntry[] {
  const label = new Map(data.catalog.map((f) => [f.fieldId, f.label]));
  return data.fields.flatMap((record) => {
    const name = label.get(record.fieldId) ?? record.fieldId;
    const entries: MethodologyLogEntry[] = record.history.map((h) => ({
      at: h.at,
      who: h.by?.name ?? "Reviewer",
      what: HISTORY_ACTION[h.action] ? `on methodology: ${name}` : `${ACTION_WORD[h.action] ?? h.action.replaceAll("_", " ")} on methodology: ${name}`,
      ...(HISTORY_ACTION[h.action] ? { source: "human" as const, action: HISTORY_ACTION[h.action] } : {}),
    }));
    if (record.suggestion) {
      const who = isKnownOrigin(record.suggestion.origin) ? "Sustentra" : suggestedBy(record.suggestion.origin);
      // The suggestion's origin says who read it: the AI, or the rules. An origin we do not know carries no label.
      const origin = record.suggestion.origin;
      entries.push({
        at: record.suggestion.suggested_at,
        who,
        what: origin === "ai" || origin === "rules" ? `suggested on methodology: ${name}` : isKnownOrigin(origin) ? `suggested from ${who} on methodology: ${name}` : `Suggested by ${who} on methodology: ${name}`,
        ...(origin === "ai" ? { source: "ai" as const } : origin === "rules" || isKnownOrigin(origin) ? { source: "system" as const } : {}),
      });
    }
    return entries;
  });
}

// The server's limits on what a reviewer can type (docs/api_contract.md).
const TEXT_MAX = 2000;
const LIST_MAX_ITEMS = 20;
const LIST_ITEM_MAX = 100;
const ENTRY_MAX = 10;
const OPTION_MAX = 60;
const OPTION_WORDING_MAX = 200;
const ENTRY_SOURCE_MAX = 60;
const ENTRY_METHOD_MAX = 300;

/** A weblink is drawn as a link only when it is an http or https address (the server refuses any other). */
const SAFE_LINK = /^https?:\/\//i;
/** The one option whose own words are typed beside it (sheet D24: "Other (Text)"). */
const OTHER_OPTION = "Other";

/** A link field's value: the text, then its link (opens in a new tab); a multiselect's options a line each; anything else is the plain text it was. */
export function linkedValue(def: CatalogField, value: MethodologyValue | undefined, plain: string): ReactNode {
  if (def.kind === "multiselect" && Array.isArray(value) && value.length) {
    // One chosen option per line, each with the company's wording where it was saved.
    return value.map((option, index) => (
      <span key={index} className="s1-mb-line">
        {valueText([option] as MethodologyValue)}
      </span>
    ));
  }
  if (!def.link || value === null || value === undefined || typeof value !== "object" || Array.isArray(value)) return plain;
  const url = typeof value.url === "string" ? value.url : "";
  if (!url || !SAFE_LINK.test(url)) return plain;
  const text = typeof value.text === "string" ? value.text : "";
  return (
    <>
      {text ? `${text} ` : ""}
      <a href={url} target="_blank" rel="noopener noreferrer">
        {url}
      </a>
    </>
  );
}

/** The label an allowed value shows as, where the catalog gives one. */
const optionLabel = (def: CatalogField, key: string | null, value: string) =>
  (key ? def.parts?.find((p) => p.key === key)?.allowed_labels?.[value] ?? def.allowedLabels?.[key]?.[value] : undefined) ?? value;

/** Editor for one field: an enum select, a text field, or one editor per part, as the catalog's parts say. */
function ValueEditor({
  def,
  start,
  onSave,
  onCancel,
  busy,
  maxYear,
  error,
  onTyped,
  inUse,
}: {
  def: CatalogField;
  start: MethodologyValue;
  /** A factor row's sources in use, as the calculation reads its words: shown as selected while the row stores none. */
  inUse?: { id: string; name: string }[];
  onSave: (value: MethodologyValue) => void;
  onCancel: () => void;
  busy: boolean;
  /** A `year` field takes a year from 1990 to this one (the year the reporting period ends). */
  maxYear: number;
  /** The server's sentence when it refused the last save (a 422): the editor stays open under it. */
  error?: string | null;
  /** Told whether the editor holds something not saved. */
  onTyped?: (id: string, typed: boolean) => void;
}) {
  const current = start !== null && typeof start === "object" && !Array.isArray(start) ? start : {};
  // A part flagged show_if_present (operational control as quoted) is shown, and kept, only when the value has it.
  const parts = def.parts ? def.parts.filter((p) => !p.show_if_present || (current[p.key] !== undefined && current[p.key] !== null)) : null;
  const [draft, setDraft] = useState<Record<string, string>>(() =>
    Object.fromEntries((parts ?? []).map((p) => [p.key, valueText(current[p.key] as MethodologyValue)]))
  );
  const linked = def.link === true;
  // A link field's value is {text, url}; one saved as plain words reads as the text with no link.
  const [single, setSingle] = useState(linked ? (typeof start === "string" ? start : valueText(current.text as MethodologyValue)) : valueText(start));
  const [url, setUrl] = useState(typeof current.url === "string" ? current.url : "");

  const [problem, setProblem] = useState<string | null>(null);
  // Shown only: what is saved stays what is stored until the reviewer picks, and retyped words drop it.
  const [sourcePicked, setSourcePicked] = useState(false);
  const readAs = inUse ?? [];
  const readAsValue = readAs.map((s) => s.id).join(" ");
  const shownPick = (key: string) =>
    key === "source_id" && !draft[key] && !sourcePicked && readAs.length && (draft.database ?? "") === valueText(current.database as MethodologyValue)
      ? readAsValue
      : draft[key] ?? "";
  const range = def.kind === "date_range";
  const yearKind = def.kind === "year";
  const listed = def.kind === "entry_list";
  const multi = def.kind === "multiselect" && Array.isArray(def.allowed);
  const listedOptions = multi ? (def.allowed as string[]) : [];
  const [picks, setPicks] = useState<{ option: string; wording: string }[]>(() =>
    Array.isArray(start)
      ? start.map((e) => {
          const o = e !== null && typeof e === "object" && !Array.isArray(e) ? e : {};
          return { option: valueText(o.option as MethodologyValue), wording: valueText(o.wording as MethodologyValue) };
        })
      : []
  );
  const [ownOption, setOwnOption] = useState("");
  // Wording saved with an option comes back if the option is unticked and ticked again: only "Other" has a box to retype it in.
  const savedWording = (option: string) => {
    const hit = Array.isArray(start) ? start.find((e) => e !== null && typeof e === "object" && !Array.isArray(e) && e.option === option) : undefined;
    return hit !== null && typeof hit === "object" && !Array.isArray(hit) ? valueText(hit.wording as MethodologyValue) : "";
  };
  const toggle = (option: string) =>
    setPicks((all) => {
      if (all.some((p) => p.option === option)) return all.filter((p) => p.option !== option);
      // "None" and "Not stated" stand alone: choosing one clears the others, and choosing another clears it.
      const pick = { option, wording: savedWording(option) };
      return isStandalone(option) ? [pick] : [...all.filter((p) => !isStandalone(p.option)), pick];
    });
  const addOwn = () => {
    const text = ownOption.trim();
    const folded = foldOption(text);
    if (!folded) return;
    setProblem(null);
    const alone = STANDALONE.find((o) => foldOption(o) === folded);
    if (alone) return setProblem(`${alone} can't be added as an option of your own.`);
    const listed = listedOptions.find((o) => foldOption(o) === folded);
    if (listed) {
      // an own option that is a listed one selects the listed one
      if (!picks.some((p) => p.option === listed)) toggle(listed);
    } else if (!picks.some((p) => foldOption(p.option) === folded)) {
      setPicks((all) => [...all.filter((p) => !isStandalone(p.option)), { option: text, wording: "" }]);
    }
    setOwnOption("");
  };
  const [entries, setEntries] = useState<{ source_type: string; method: string }[]>(() =>
    Array.isArray(start)
      ? start.map((e) => {
          const o = e !== null && typeof e === "object" && !Array.isArray(e) ? e : {};
          return { source_type: valueText(o.source_type as MethodologyValue), method: valueText(o.method as MethodologyValue) };
        })
      : []
  );
  const [dates, setDates] = useState({ start: typeof current.start === "string" ? current.start : "", end: typeof current.end === "string" ? current.end : "" });

  const held = JSON.stringify([draft, single, url, picks, ownOption, entries, dates]);
  const [opened] = useState(held);
  useTyped(def.fieldId, held !== opened, onTyped);

  function save() {
    setProblem(null);
    if (multi) {
      if (picks.length === 0) {
        const alone = STANDALONE.find((o) => listedOptions.includes(o));
        return setProblem(
          alone ? `Choose at least one option, or ${alone} if ${alone === "None" ? "there are none" : "the document does not say"}.` : "Choose at least one option, or reject this row if the company has none."
        );
      }
      return onSave(picks.map((p) => ({ option: p.option, wording: p.wording.trim() })));
    }
    if (listed) {
      const kept = entries.map((e) => ({ source_type: e.source_type.trim(), method: e.method.trim() })).filter((e) => e.source_type || e.method);
      if (kept.some((e) => !e.source_type || !e.method)) return setProblem("Give every entry a source type and a method, or remove it.");
      return onSave(kept);
    }
    if (range) {
      if (!dates.start || !dates.end) return setProblem("Enter both a start date and an end date.");
      return onSave({ start: dates.start, end: dates.end });
    }
    if (yearKind) {
      // The server checks the range and answers a refusal with its own sentence, shown under the field.
      const typed = single.trim();
      return onSave(typed !== "" && Number.isFinite(Number(typed)) ? Number(typed) : typed);
    }
    if (linked) return onSave({ text: single, url: url.trim() });
    if (!parts) return onSave(single);
    const out: Record<string, MethodologyValue> = {};
    for (const p of parts) {
      const text = draft[p.key] ?? "";
      if (p.kind === "list") {
        const names = text.split(",").map((s) => s.trim()).filter(Boolean);
        if (names.length > LIST_MAX_ITEMS || names.some((n) => n.length > LIST_ITEM_MAX)) {
          return setProblem(`${p.label}: at most ${LIST_MAX_ITEMS} names of ${LIST_ITEM_MAX} characters each.`);
        }
        out[p.key] = names;
      }
      else if (p.kind === "percent") {
        const t = text.trim();
        if (t !== "" && !Number.isFinite(Number(t))) return setProblem(`${p.label}: enter a number from 0 to 100.`);
        out[p.key] = t === "" ? null : Number(t);
      }
      else if (p.kind === "enum" && p.optional && text === "") out[p.key] = null; // optional: the document does not say
      else out[p.key] = text;
    }
    onSave(out);
  }

  // ``shownOnly``: a choice that only says what is in use (a retired source, or two): it is never offered.
  const control = (label: string, value: string, set: (v: string) => void, options: string[] | undefined, key: string | null, optional = false, shownOnly?: DropdownOption) =>
    options ? (
      <Dropdown
        ariaLabel={label}
        value={value}
        onChange={set}
        options={[{ value: "", label: optional ? "Not stated" : "Choose" }, ...options.map((o) => ({ value: o, label: optionLabel(def, key, o) })), ...(shownOnly ? [shownOnly] : [])]}
      />
    ) : (
      <input className="s1-input" aria-label={label} maxLength={TEXT_MAX} value={value} onChange={(e) => set(e.target.value)} />
    );

  return (
    <div className="s1-mb-edit">
      {multi && def.fieldId === SCOPES_FIELD ? (
        <Dropdown
          ariaLabel={`Value: ${def.label}`}
          value=""
          values={picks.map((p) => p.option)}
          onChange={toggle}
          placeholder="Choose"
          // A value saved before the list changed stays in the menu, so unticking it can be undone.
          options={[...new Set([...listedOptions, ...(Array.isArray(start) ? start.map((e) => (e !== null && typeof e === "object" && !Array.isArray(e) ? valueText(e.option as MethodologyValue) : "")) : []), ...picks.map((p) => p.option)])]
            .filter(Boolean)
            .map((o) => ({ value: o, label: o }))}
        />
      ) : multi ? (
        <div className="s1-mb-list-edit">
          {[...listedOptions, ...picks.map((p) => p.option).filter((o) => !listedOptions.includes(o))].map((option) => {
            const pick = picks.find((p) => p.option === option);
            return (
              <span key={option} className="s1-mr-actions">
                <label className="s1-mb-part">
                  <span className="s1-mr-value">
                    <input className="s1-checkbox" type="checkbox" aria-label={`${option}: ${def.label}`} checked={Boolean(pick)} onChange={() => toggle(option)} /> {option}
                  </span>
                </label>
                {pick && option === OTHER_OPTION ? (
                  <input
                    className="s1-input"
                    aria-label={`Company's wording for ${option}: ${def.label}`}
                    maxLength={OPTION_WORDING_MAX}
                    value={pick.wording}
                    onChange={(e) => setPicks((all) => all.map((x) => (x.option === option ? { ...x, wording: e.target.value } : x)))}
                  />
                ) : null}
              </span>
            );
          })}
          {def.free ? (
            <span className="s1-mr-actions">
              <input className="s1-input" aria-label={`Add another option: ${def.label}`} maxLength={OPTION_MAX} value={ownOption} onChange={(e) => setOwnOption(e.target.value)} />
              <button type="button" className="s1-button s1-button--compact" onClick={addOwn}>
                Add option
              </button>
            </span>
          ) : null}
        </div>
      ) : listed ? (
        <div className="s1-mb-list-edit">
          {entries.map((entry, index) => (
            <span key={index} className="s1-mr-actions">
              <input
                className="s1-input"
                aria-label={`Source type ${index + 1}: ${def.label}`}
                maxLength={ENTRY_SOURCE_MAX}
                value={entry.source_type}
                onChange={(e) => setEntries((all) => all.map((x, i) => (i === index ? { ...x, source_type: e.target.value } : x)))}
              />
              <input
                className="s1-input"
                aria-label={`Method ${index + 1}: ${def.label}`}
                maxLength={ENTRY_METHOD_MAX}
                value={entry.method}
                onChange={(e) => setEntries((all) => all.map((x, i) => (i === index ? { ...x, method: e.target.value } : x)))}
              />
              <button type="button" className="s1-linklike" aria-label={`Remove entry ${index + 1}: ${def.label}`} onClick={() => setEntries((all) => all.filter((_, i) => i !== index))}>
                Remove
              </button>
            </span>
          ))}
          {entries.length < ENTRY_MAX ? (
            <button type="button" className="s1-button s1-button--compact" onClick={() => setEntries((all) => [...all, { source_type: "", method: "" }])}>
              Add entry
            </button>
          ) : null}
        </div>
      ) : range ? (
        <>
          <label className="s1-mb-part">
            <span className="s1-mr-muted">Start date</span>
            <input className="s1-input" type="date" aria-label={`Start date: ${def.label}`} value={dates.start} onChange={(e) => setDates((d) => ({ ...d, start: e.target.value }))} />
          </label>
          <label className="s1-mb-part">
            <span className="s1-mr-muted">End date</span>
            <input className="s1-input" type="date" aria-label={`End date: ${def.label}`} value={dates.end} onChange={(e) => setDates((d) => ({ ...d, end: e.target.value }))} />
          </label>
        </>
      ) : yearKind ? (
        <input className="s1-input" type="number" min={YEAR_MIN} max={maxYear} step={1} aria-label={`Value: ${def.label}`} value={single} onChange={(e) => setSingle(e.target.value)} />
      ) : parts
        ? parts.map((p) => {
            const offered = p.allowed ?? (def.allowed && !Array.isArray(def.allowed) ? def.allowed[p.key] : undefined);
            // A row holding a retired factor source lists it too, so it reads as chosen; other rows are not offered it.
            const held = p.key === "source_id" ? valueText(current[p.key] as MethodologyValue) : "";
            const options = offered && held && !offered.includes(held) ? [...offered, held] : offered;
            return (
              <label key={p.key} className="s1-mb-part">
                <span className="s1-mr-muted">{p.label}</span>
                {control(`${def.label}: ${p.label}`, shownPick(p.key), (v) => { if (p.key === "source_id") setSourcePicked(true); setDraft((d) => ({ ...d, [p.key]: v })); }, options, p.key, Boolean(p.optional),
                  p.key === "source_id" && shownPick(p.key) === readAsValue && readAsValue && !options?.includes(readAsValue) ? { value: readAsValue, label: readAs.map((s) => s.name).join(", "), disabled: true } : undefined)}
              </label>
            );
          })
        : linked
          ? (
            <>
              {control(`Value: ${def.label}`, single, setSingle, undefined, null)}
              <input className="s1-input" type="url" aria-label={`Link: ${def.label}`} maxLength={2000} value={url} onChange={(e) => setUrl(e.target.value)} />
            </>
          )
          : control(`Value: ${def.label}`, single, setSingle, Array.isArray(def.allowed) ? def.allowed : undefined, null)}
      <span className="s1-mr-actions">
        {problem || error ? <span className="s1-mb-notice" role="alert">{problem ?? error}</span> : null}
        <button type="button" className="s1-button s1-button--compact s1-button--pri" disabled={busy} onClick={save}>
          Save
        </button>
        <button type="button" className="s1-button s1-button--compact" onClick={onCancel}>
          Cancel
        </button>
      </span>
    </div>
  );
}

/** The short source label: "p. 4" for a page; a sheet and cell as they are; "" when the location is unknown. */
export function sourceShort(ref: MethodologySuggestion["source_reference"] | undefined): string {
  const place = sourceLocation(ref);
  const page = /^page\s+(\d+)$/i.exec(place);
  return page ? `p. ${page[1]}` : place;
}

/** What Accept can take: an edit waiting for Accept, or a pending suggestion that is not a period saved before it became two dates. */
export function acceptable(def: CatalogField, record: MethodologyRecord): boolean {
  if (record.decision?.status === "edited") return true;
  const pendingStatus = (record.decision?.status ?? "pending") === "pending";
  const oldText = def.kind === "date_range" && typeof record.suggestion?.value === "string";
  return Boolean(record.suggestion) && pendingStatus && !oldText;
}

const oneLine = (text: string) => text.replace(/\s+/g, " ").trim();

/** The small "p. N" link that opens the document where the quote is. */
function SourceLink({ fileName, reference, documentId, at, onOpen }: { fileName: string; reference: MethodologySuggestion["source_reference"] | undefined; documentId: string; at: SourceAt; onOpen: (documentId: string, at?: SourceAt) => void }) {
  const place = sourceLocation(reference);
  return (
    <button type="button" className="s1-linklike s1-mb-source" aria-label={place ? `${fileName}, ${place}` : fileName} title={place ? `${fileName}, ${place}` : fileName} onClick={() => onOpen(documentId, at)}>
      {sourceShort(reference) || fileName}
    </button>
  );
}

/** A quote in a muted style on one line (the full text on hover), with Show more when it is cut; `trail` follows it on the same line. */
function Quote({ text, truncated, trail }: { text: string; truncated?: boolean; trail?: ReactNode }) {
  const ref = useRef<HTMLQuoteElement>(null);
  const [open, setOpen] = useState(false);
  const [clipped, setClipped] = useState(false);
  useLayoutEffect(() => {
    const el = ref.current;
    if (el && !open) setClipped(el.scrollHeight > el.clientHeight + 1 || el.scrollWidth > el.clientWidth + 1);
  }, [text, open]);
  return (
    <span className={`s1-mb-quote-wrap${open ? " is-open" : ""}`}>
      <q ref={ref} className={`s1-mb-quote${open ? "" : " is-clamped"}`} title={text}>
        {text}
      </q>
      {truncated ? <span className="s1-mr-muted">(quote shortened)</span> : null}
      {trail}
      {clipped || open ? <ExpandButton open={open} onClick={() => setOpen(!open)} /> : null}
    </span>
  );
}

/** A small icon button that opens or closes a cut-off text. */
function ExpandButton({ open, onClick }: { open: boolean; onClick: () => void }) {
  return (
    <button type="button" className="s1-mb-expand" aria-expanded={open} aria-label={open ? "Show less" : "Show more"} title={open ? "Show less" : "Show more"} onClick={onClick}>
      <ChevronDown aria-hidden />
    </button>
  );
}

/** Long text cut to three lines, with the expand button after it. */
function ClampText({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [open, setOpen] = useState(false);
  const [clipped, setClipped] = useState(false);
  useLayoutEffect(() => {
    const el = ref.current;
    if (el && !open) setClipped(el.scrollHeight > el.clientHeight + 1);
  }, [children, open]);
  return (
    <span className="s1-mb-clamp">
      <span ref={ref} className={`s1-mr-value s1-mb-clamp__text${open ? "" : " is-clamped"}`}>
        {children}
      </span>
      {clipped || open ? <ExpandButton open={open} onClick={() => setOpen(!open)} /> : null}
    </span>
  );
}

/**
 * Where the value was found, for the Source button: the document and its cited page or cell. The suggestion's own location comes
 * first, then the first entry of a list suggestion that has one. Null when the suggestion names no location (no button then).
 */
export function sourceTarget(suggestion: MethodologySuggestion, fieldId: string): { documentId: string; fileName: string; place: string; at: SourceAt } | null {
  const candidates = [
    { documentId: suggestion.document_id, fileName: suggestion.file_name, ref: suggestion.source_reference, entry: null as number | null },
    ...(suggestion.evidence ?? []).map((e, index) => ({ documentId: e.document_id, fileName: e.file_name, ref: e.source_reference, entry: index as number | null })),
  ];
  const hit = candidates.find((c) => c.documentId && sourceLocation(c.ref) !== "");
  return hit ? { documentId: hit.documentId, fileName: hit.fileName, place: sourceLocation(hit.ref), at: { fieldId, entry: hit.entry, page: pageOf(hit.ref) } } : null;
}

/**
 * Who accepted a box, and when (PRO-172): the latest Accept among its lines, or the facility list's where that is later.
 * A line says it in `decision.accepted`; its `by` and `at` are never read for this (a Revert moves them). Null wherever
 * the latest Accept is not certain: no person kept for it, or a line with none that was changed after it.
 */
export function boxAcceptance(records: (MethodologyRecord | undefined)[], shares?: FacilityShares): { by: { name: string; login: string }; at: string } | null {
  const time = (at?: string) => Date.parse(at ?? "") || 0;
  let latest: { by?: { name: string; login: string }; at: string } | undefined;
  /** The latest change to an accepted line that keeps no Accept: it was accepted some time up to then. */
  let unsure = 0;
  for (const record of records) {
    if (!record || isEntityRow(record.fieldId)) continue; // PRO-4: no screen draws one
    const decision = record.decision;
    if (decision?.status !== "accepted") continue;
    const kept = decision.accepted;
    if (!kept?.by?.name || !time(kept.at)) unsure = Math.max(unsure, time(decision.at) || Infinity);
    else if (!latest || time(kept.at) > time(latest.at)) latest = kept;
  }
  const list = shares?.state === "accepted" ? shares : undefined;
  if (list?.acceptedAt && time(list.acceptedAt) > time(latest?.at)) latest = { by: list.acceptedBy, at: list.acceptedAt };
  return latest?.by && unsure <= time(latest.at) ? { by: latest.by, at: latest.at } : null;
}

/**
 * Who made a line's standing decision, and when, as the screen says it. An accepted line says its Accept: a Revert moves
 * the decision's `by` and `at` to whoever reverted, so where no Accept was kept and a Revert came last, nobody is named.
 */
export function decidedOn(record: MethodologyRecord): { by?: { name: string; login: string }; at?: string } {
  const decision = record.decision;
  if (!decision) return {};
  if (decision.status === "accepted") {
    if (decision.accepted) return decision.accepted;
    const moves = record.history.filter((e) => ["accept", "edit", "reject", "revert"].includes(e.action));
    if (moves[moves.length - 1]?.action === "revert") return {};
  }
  return { by: decision.by, at: decision.at };
}

/** Engagement setup's team, for the initials beside a decision. */
export const SignerTeamContext = createContext<NonNullable<EngagementConfig["engagementTeam"]>>([]);

/** Who decided, as initials: Setup's for that member, else worked from their name (a removed member too). */
function useSignedBy() {
  const team = useContext(SignerTeamContext);
  return (by: { name: string; login: string }) => {
    const known = team.some((m) => m.login === by.login || m.email === by.login);
    return signerInitials(known ? by.login : by.name, undefined, team) || "a reviewer";
  };
}

/**
 * The entries of a box's "Source" list: the line, then its document and page. Two lines that would read the same (one
 * document, one page) also name what each read, and are numbered if that is the same too.
 */
export function sourceOptions(
  sources: { def: CatalogField; fileName: string; place: string }[],
  records: Map<string, MethodologyRecord>
): { value: string; label: string }[] {
  const named = sources.map((x) => ({ def: x.def, line: itemLabel(x.def), where: `${x.fileName}, ${x.place}` }));
  const text = (x: (typeof named)[number]) => `${x.line} · ${x.where}`;
  const repeated = (all: string[], one: string) => all.indexOf(one) !== all.lastIndexOf(one);
  const plain = named.map(text);
  const full = named.map((x, i) => {
    if (!repeated(plain, plain[i])) return plain[i];
    const value = records.get(x.def.fieldId)?.suggestion?.value;
    const read = value === undefined ? "" : valueText(value);
    return read ? `${x.line} · ${read} · ${x.where}` : plain[i];
  });
  return full.map((label, i) => ({
    value: named[i].def.fieldId,
    label: repeated(full, label) ? `${label} (${full.slice(0, i + 1).filter((l) => l === label).length})` : label,
  }));
}

export function FieldRow({
  engagementId,
  groupLabel,
  def,
  record,
  busy,
  entitiesNamed,
  followUp,
  onAct,
  onOpenDocument,
  selected,
  onSelect,
  quoteNote,
  layout = "list",
  maxYear = new Date().getFullYear(),
  skipReason,
  onTyped,
  hint,
}: {
  /** A fixed line under a table row's value. */
  hint?: string | null;
  /** How the row is drawn: a list item (the document page's side panel), or a table body, or a factor or GWP table. */
  layout?: "list" | "table" | "factor" | "gwp";
  /** The year a `year` field can go up to: the year the reporting period ends. */
  maxYear?: number;
  /** The server's sentence for why the last whole-box Accept left this row alone. */
  skipReason?: string;
  /** Told whether this row's editor or its reason holds something not saved. */
  onTyped?: (id: string, typed: boolean) => void;
  /** PRO-121: facilities the company lists as out of scope that the boundary exclusions item does not name yet. */
  /** On a document's own page: this row is the one whose quote is highlighted, and a click on the row selects it. */
  selected?: boolean;
  onSelect?: () => void;
  /** A line under a quote (entry null: the suggestion's own), such as "Quote not located on this page". */
  quoteNote?: (entry: number | null) => string | null;
  engagementId: string;
  /** The card it sits in: internal notes name a field "<group> › <field>" (the field alone when not given). */
  groupLabel?: string;
  def: CatalogField;
  record: MethodologyRecord;
  busy: boolean;
  /** True when at least one entity row has a name: then a boundary sentence is not "the only" thing the report gives. */
  entitiesNamed: boolean;
  followUp?: FollowUpSupport;
  /** Runs one change. A string comes back when the server refused it (`quiet`: the page shows no notice of its own; the editor shows it). */
  onAct: (run: () => Promise<unknown>, options?: { quiet?: boolean }) => Promise<string | null> | void;
  onOpenDocument: (documentId: string, at?: SourceAt) => void;
}) {
  const [mode, setMode] = useState<"view" | "edit" | "reject">("view");
  const [reason, setReason] = useState("");
  const [editError, setEditError] = useState<string | null>(null);
  const signedBy = useSignedBy();
  useTyped(`${def.fieldId}:reason`, mode === "reject" && Boolean(reason.trim()), onTyped);
  const { suggestion, decision } = record;
  const status = decision?.status ?? "pending";
  const pendingStatus = status === "pending";
  // An edit is shown (the reviewer needs to see what they typed) but it is not in force until Accept: `waiting` marks it.
  const waiting = status === "edited";
  const decided = status === "accepted" || waiting;
  const current = decided ? (Array.isArray(decision?.value) && decision.value.length === 0 ? "No entries" : valueText(decision?.value)) : "";
  // A period saved before it became two dates is kept as the text it was; the reviewer re-enters it as dates.
  const oldText = def.kind === "date_range" && typeof decision?.value === "string" && decision.value ? decision.value : null;
  const suggestionIsOldText = def.kind === "date_range" && typeof suggestion?.value === "string";
  const asked = followUp ? openFollowUp(followUp.asks, def.fieldId) : undefined;
  const finish = (run: () => Promise<unknown>) => {
    setMode("view");
    setReason("");
    onAct(run);
  };
  const saveEdit = async (value: MethodologyValue) => {
    setEditError(null);
    const refused = await onAct(() => editField(engagementId, def.fieldId, value), { quiet: true });
    if (typeof refused === "string") setEditError(refused);
    else {
      setMode("view");
      setReason("");
    }
  };
  const said = decidedOn(record);
  const decidedTip = decision && status !== "pending" ? `${statusWord(status)} by ${said.by ? (fullName(said.by.name) ?? signedBy(said.by)) : "a reviewer"}${said.at ? ` · ${when(said.at)}` : ""}` : undefined;
  const where = suggestion ? sourceTarget(suggestion, def.fieldId) : null;
  // A person's edit shows as a small marker in the row's corner, not as a badge or a "Corrected by" line.
  // It stays after the edit is accepted (the server keeps `decision.edited`).
  const wasEdited = waiting || (status === "accepted" && decision?.edited === true);
  const editedTitle = waiting ? (decidedTip ?? "Edited") : `Edited · ${decidedTip}`;
  // On the Methodology page the mark is the word "Edited" in small, light text in the line's actions, with who and when on hover;
  // the document page's side panel keeps its small corner marker.
  const editedMark = wasEdited && layout === "list" ? <span className="s1-mb-edited" role="img" aria-label="Edited" title={editedTitle} /> : null;
  const editedLabel = wasEdited && layout !== "list" ? <span className="s1-mb-editedlabel" title={editedTitle}>Edited</span> : null;
  // A line with an open issue (an emission factor or GWP row) shows a red box and a Resolve button.
  const issue = layout !== "list" ? openIssue(record) : null;
  const skipNote = skipReason ? <span className="s1-mr-muted s1-mb-skip">{skipReason}</span> : null;
  const chip = status === "accepted" ? "accepted" : status === "edited" ? "corrected" : status === "rejected" ? "rejected" : null;
  // With a suggestion showing, "Not decided yet" would only repeat it.
  const showEmpty = !(suggestion && pendingStatus);

  // Parts of the documents disagree: the reviewer sees it beside the value, in the summary document's list layout only.
  const conflictNote =
    suggestion && !suggestion.evidence?.length && suggestion.conflicting && suggestion.conflict_note ? (
      <span className="s1-mr-muted" data-testid="mr-conflict">
        The documents disagree: {suggestion.conflict_note}. Check both before you accept.
      </span>
    ) : null;
  // Entries the read found but could not keep: said beside the value in the summary document's list layout only.
  const omittedNote = suggestion?.entries_omitted ? (
    <span className="s1-mr-muted">
      {suggestion.entries_omitted} more {suggestion.entries_omitted === 1 ? "entry was" : "entries were"} found but not shown: their quotes were too long to keep.
    </span>
  ) : null;
  const sourceLines = suggestion && !isKnownOrigin(suggestion.origin) ? (
    suggestion.evidence?.length ? (
      <div className="s1-mb-sources">
        {suggestion.evidence.map((item, index) => (
          <div key={index} className="s1-mb-srcline">
            <span className="s1-mr-muted s1-mb-srclabel">{item.label}</span>
            <Quote
              text={item.quote}
              truncated={item.quote_truncated}
              trail={
                <span className="s1-mb-trail">
                  <span aria-hidden> · </span>
                  <SourceLink fileName={item.file_name} reference={item.source_reference} documentId={item.document_id} at={{ fieldId: def.fieldId, entry: index, page: pageOf(item.source_reference) }} onOpen={onOpenDocument} />
                </span>
              }
            />
            {quoteNote?.(index) ? <span className="s1-mb-notlocated">{quoteNote(index)}</span> : null}
          </div>
        ))}
        {layout === "list" ? omittedNote : null}
      </div>
    ) : layout === "list" && oneLine(suggestion.quote) === oneLine(valueText(suggestion.value)) ? (
      // The quote is the value just shown: the sentence is said once, and its page link stays.
      <div className="s1-mb-srcline">
        <span className="s1-mb-trail">
          <SourceLink fileName={suggestion.file_name} reference={suggestion.source_reference} documentId={suggestion.document_id} at={{ fieldId: def.fieldId, entry: null, page: pageOf(suggestion.source_reference) }} onOpen={onOpenDocument} />
        </span>
        {quoteNote?.(null) ? <span className="s1-mb-notlocated">{quoteNote(null)}</span> : null}
        {conflictNote}
      </div>
    ) : (
      <div className="s1-mb-srcline">
        <Quote
          text={suggestion.quote}
          truncated={suggestion.quote_truncated}
          trail={
            <span className="s1-mb-trail">
              <span aria-hidden> · </span>
              <SourceLink fileName={suggestion.file_name} reference={suggestion.source_reference} documentId={suggestion.document_id} at={{ fieldId: def.fieldId, entry: null, page: pageOf(suggestion.source_reference) }} onOpen={onOpenDocument} />
            </span>
          }
        />
        {quoteNote?.(null) ? <span className="s1-mb-notlocated">{quoteNote(null)}</span> : null}
        {layout === "list" ? conflictNote : null}
      </div>
    )
  ) : null;
  // Only a value Sustentra's AI suggested carries the AI marker; a value the rules read does not.
  // A value made from Setup or the supporting documents says where it came from, and for documents which ones.
  const knownDocs = suggestion?.documents ?? [];
  const knownMore = (suggestion?.documents_total ?? knownDocs.length) - Math.min(knownDocs.length, 3);
  const knownMarker =
    suggestion && isKnownOrigin(suggestion.origin) ? (
      <span className="s1-mb-known">
        <ProvenanceLabel source="system" from={suggestion.origin === "setup" ? "From Engagement setup" : "From supporting documents"} />
        {suggestion.origin === "evidence" && knownDocs.length ? (
          <span className="s1-mr-muted s1-mb-trail">
            {" · "}
            {knownDocs.slice(0, 3).map((d, index) => (
              <Fragment key={d.document_id}>
                {index ? ", " : ""}
                <SourceLink fileName={d.file_name} reference={null} documentId={d.document_id} at={{ fieldId: def.fieldId, entry: null, page: null }} onOpen={onOpenDocument} />
              </Fragment>
            ))}
            {knownMore > 0 ? ` and ${knownMore} more` : ""}
          </span>
        ) : null}
      </span>
    ) : null;
  // A value the reviewer typed, waiting for Accept, carries no "AI" mark: it is the reviewer's edit.
  // On the Methodology page a line carries no AI mark and no "From ..." line: only its value and its actions.
  const marker = layout !== "list" || waiting ? null : suggestion && suggestion.origin === "ai" ? (
    <AiExplainPopover
      label={<span className="s1-mb-aimark" title={`Suggested by ${suggestedBy(suggestion.origin)}`} aria-label={`Suggested by ${suggestedBy(suggestion.origin)}`}>AI</span>}
      className="s1-mb-aibtn"
      explanation={explanationOf(record)!}
      onOpenDocument={(documentId, at) => onOpenDocument(documentId, { fieldId: def.fieldId, entry: at.entry, page: at.page })}
    />
  ) : (
    knownMarker
  );
  // The document page's side panel keeps its status chip and who-decided line; an edit shows as the corner marker instead.
  const waitingChip = <span className="s1-mr-chip s1-mr-chip--corrected" title={decidedTip}>Waiting for Accept</span>;
  const statusChip = waiting ? waitingChip : chip ? <span className={`s1-mr-chip s1-mr-chip--${chip}`}>{statusWord(status)}</span> : !pendingStatus ? <span className="s1-chip">{statusWord(status)}</span> : null;
  // On the Methodology page the state is a compact chip in the line's actions, with who decided and when in its tooltip.
  const lineState = waiting ? waitingChip : status === "accepted" || status === "rejected" ? <span className={`s1-mr-chip s1-mr-chip--${chip}`} title={decidedTip}>{statusWord(status)}</span> : null;
  // A value the client stated in its report was not decided by a person here: it reads "Stated by client".
  const statedByClient = decision?.by?.login === CLIENT_STATED_LOGIN && status !== "pending";
  const decidedBy =
    decision && status !== "pending" ? (
      statedByClient ? (
        <ProvenanceLabel source="human" action="stated" detail={reportPage(record)} />
      ) : (
        <ProvenanceLabel
          source="human"
          action={status === "edited" ? "corrected" : status === "rejected" ? "rejected" : "accepted"}
          by={said.by ? signedBy(said.by) : undefined}
          byName={said.by?.name}
          at={said.at}
        />
      )
    ) : suggestion ? (
      // The suggestion's origin says who read it. One we do not know carries no label.
      suggestion.origin === "ai" ? (
        <ProvenanceLabel source="ai" />
      ) : suggestion.origin === "rules" ? (
        <ProvenanceLabel source="system" read />
      ) : null
    ) : null;
  const lineActions =
    mode === "view" ? (
      <span className="s1-mr-actions s1-mb-actions">
        {editedLabel}
        {issue ? (
          <button type="button" className="s1-button s1-button--compact" disabled={busy} aria-label={`Resolve: ${def.label}`} title={issue.message} aria-describedby={layout !== "list" ? `${def.fieldId}-issue` : undefined} onClick={() => finish(() => resolveField(engagementId, def.fieldId))}>
            Resolve
          </button>
        ) : null}
        {record.userAdded ? (
          <button type="button" className="s1-button s1-button--compact" disabled={busy} aria-label={`Remove row: ${def.label}`} onClick={() => finish(() => removeRow(engagementId, def.fieldId))}>
            Remove row
          </button>
        ) : null}
        {/* Notes are per box (the box's Note button). A line shows its note icon only when notes were already filed on it, so they stay reachable. */}
        <span className="s1-mb-notes">
          <NoteButton target={{ type: "methodology_field", key: def.fieldId }} name={groupLabel ? `${groupLabel} › ${def.label}` : def.label} onlyWithNotes />
        </span>
        {/* Last, so the icons line up down the table (PRO-82). Revert shows on every line; it has nothing to return to until the line is decided or edited. */}
        <button type="button" className="s1-button s1-button--icon" disabled={busy || pendingStatus} aria-label={`Revert: ${def.label}`} title="Revert" onClick={() => finish(() => revertField(engagementId, def.fieldId))}>
          <IconRetry size={16} aria-hidden />
        </button>
      </span>
    ) : null;
  const issueCell = (
    <td className="s1-mb-valuecell">
      {issue ? (
        <span className="s1-mb-issue" role="alert">
          <span className="s1-mb-issue__word">{ISSUE_WORD[issue.code] ?? "Issue"}</span>
        </span>
      ) : null}
      {issue ? (
        <span id={`${def.fieldId}-issue`} className="s1-sr-only">
          {issue.message}
        </span>
      ) : null}
    </td>
  );
  const actions =
    layout !== "list" ? lineActions : mode === "view" ? (
      <span className="s1-mr-actions s1-mb-actions">
        {layout !== "list" ? lineState : null}
        {where && layout !== "list" ? (
          <button
            type="button"
            className="s1-button s1-button--compact"
            aria-label={`Source: ${def.label}`}
            title={`${where.fileName}, ${where.place}`}
            onClick={() => onOpenDocument(where.documentId, where.at)}
          >
            Source
          </button>
        ) : null}
        <button type="button" className="s1-button s1-button--compact" disabled={busy} aria-label={`Edit: ${def.label}`} onClick={() => setMode("edit")}>
          Edit
        </button>
        {pendingStatus && suggestion ? (
          <button type="button" className="s1-button s1-button--compact" disabled={busy} aria-label={`Reject: ${def.label}`} onClick={() => setMode("reject")}>
            Reject
          </button>
        ) : null}
        {!pendingStatus ? (
          <button
            type="button"
            className="s1-button s1-button--icon"
            disabled={busy}
            aria-label={`Revert: ${def.label}`}
            title="Revert"
            onClick={() => finish(() => revertField(engagementId, def.fieldId))}
          >
            <IconRetry size={16} aria-hidden />
          </button>
        ) : null}
        {record.userAdded ? (
          <button type="button" className="s1-button s1-button--compact" disabled={busy} aria-label={`Remove row: ${def.label}`} onClick={() => finish(() => removeRow(engagementId, def.fieldId))}>
            Remove row
          </button>
        ) : null}
        {asked ? (
          <>
            <span className="s1-chip s1-mb-chip">Requested · {requestedOn(asked.raisedAt)}</span>
            {followUp?.onOpenRequests ? (
              <button type="button" className="s1-linklike" aria-label={`View in requests: ${def.label}`} onClick={followUp.onOpenRequests}>
                View in requests
              </button>
            ) : null}
          </>
        ) : null}
        <span className="s1-mb-notes">
          <NoteButton target={{ type: "methodology_field", key: def.fieldId }} name={groupLabel ? `${groupLabel} › ${def.label}` : def.label} />
        </span>
      </span>
    ) : null;
  const editor = (
    <>
      {mode === "edit" ? (
        <div className="s1-mb-wide">
          <ValueEditor
            def={def}
            start={(oldText || suggestionIsOldText ? {} : decided ? decision?.value : suggestion?.value) ?? {}}
            inUse={record.databaseSources}
            busy={busy}
            maxYear={maxYear}
            error={editError}
            onTyped={onTyped}
            onCancel={() => {
              setMode("view");
              setEditError(null);
            }}
            onSave={(value) => void saveEdit(value)}
          />
        </div>
      ) : mode === "reject" ? (
        <div className="s1-mb-edit s1-mb-wide">
          <input
            className="s1-input"
            aria-label={`Reason: ${def.label}`}
            maxLength={500}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="Why is this wrong?"
          />
          <span className="s1-mr-actions">
            <button
              type="button"
              className="s1-button s1-button--compact s1-button--pri"
              disabled={busy || !reason.trim()}
              onClick={() => finish(() => rejectField(engagementId, def.fieldId, reason.trim()))}
            >
              Reject
            </button>
            <button type="button" className="s1-button s1-button--compact" onClick={() => setMode("view")}>
              Cancel
            </button>
          </span>
        </div>
      ) : null}
    </>
  );

  // A row with a fixed list of answers is chosen from inline (C-M1: selection only, no free text).
  // "Not detected" stays a stored value (older records) but is not offered, and a stored one shows as empty.
  const choices = def.kind === "enum" && Array.isArray(def.allowed) && !oldText && !suggestionIsOldText ? def.allowed.filter((o) => o !== "Not detected") : null;
  const rawChosen = current || (suggestion && typeof suggestion.value === "string" ? suggestion.value : "");
  const chosen = rawChosen === "Not detected" ? "" : rawChosen;
  // An empty answer shows nothing; the gas lines read "Not mentioned", which is one of their own answers.
  const blankLabel = def.group === "gases" ? "Not mentioned" : layout !== "list" && def.required !== false ? "Not detected" : "";
  const pick = (value: string) => {
    if (!value || value === current) return;
    // The suggestion's own value waits for the box's Accept; any other choice is an Edit.
    if (pendingStatus && suggestion && suggestion.value === value) return;
    finish(() => editField(engagementId, def.fieldId, value));
  };
  const selectNode = choices ? (
    <span className="s1-mb-select">
      <Dropdown
        ariaLabel={`Choose: ${def.label}`}
        disabled={busy}
        value={chosen}
        onChange={pick}
        // Nothing chosen yet: the blank label is the first, selected option (picking it changes nothing).
        placeholder=""
        options={[...(chosen || !blankLabel ? [] : [{ value: "", label: blankLabel }]), ...choices.filter((o) => chosen || o !== blankLabel).map((o) => ({ value: o, label: o }))]}
      />
    </span>
  ) : null;
  // An edit shows its value (with the waiting chip); only Accept makes it count.
  const shown = decided ? decision?.value : suggestion?.value;
  const parts = isObjectValue(shown) ? shown : {};
  const str = (v: MethodologyValue | undefined) => (typeof v === "string" ? v : "");
  // A must-appear row with nothing on it reads "Not detected"; an optional one is hidden by the server until it has a value.
  const emptyText = status === "rejected" ? emptyWords(status) : def.group === "gases" ? "Not mentioned" : def.required === false ? "" : "Not detected";
  // In place: the value itself opens its editor (no Edit button on the line).
  const editable = (node: ReactNode, part?: string) => (
    <button type="button" className="s1-linklike s1-mb-valuebtn" disabled={busy} aria-label={part ? `Edit ${part}: ${def.label}` : `Edit: ${def.label}`} onClick={() => setMode("edit")}>
      {node}
    </button>
  );
  const bodyProps = { className: "s1-mb-tbody", "data-issue": issue ? issue.code : undefined, "data-status": status, "data-field-id": def.fieldId, "data-selected": selected || undefined, onClick: onSelect };
  const editRow = (cols: number) => (mode !== "view" ? <tr className="s1-mr-editrow"><td colSpan={cols}>{editor}</td></tr> : null);

  if (layout === "factor") {
    // The listed source's full name when the company's words name one, else the company's own words.
    const database = record.databaseName || str(parts.database);
    return (
      <tbody {...bodyProps}>
        <tr>
          <th scope="row" className="s1-mb-item">
            <span className="s1-sr-only">{def.label}</span>
            {editable(database ? database : <span className="s1-mr-none">{record.userAdded ? "New source" : emptyText}</span>)}
            {skipNote}
          </th>
          <td className="s1-mb-valuecell">
            {/* Two columns (the sheet): the short reason, then the row's actions in the same cell. */}
            <div className="s1-mb-issuerow">
              <span>
                {issue ? (
                  <span className="s1-mb-issue" role="alert">
                    <span className="s1-mb-issue__word">{ISSUE_WORD[issue.code] ?? "Issue"}</span>
                  </span>
                ) : null}
              </span>
              {actions}
              {issue ? (
                <span id={`${def.fieldId}-issue`} className="s1-sr-only">
                  {issue.message}
                </span>
              ) : null}
            </div>
          </td>
        </tr>
        {editRow(2)}
      </tbody>
    );
  }

  if (layout === "gwp") {
    const set = str(parts.set);
    const horizon = str(parts.horizon);
    const hasSet = Boolean(set);
    return (
      <tbody {...bodyProps}>
        <tr>
          <th scope="row" className="s1-mb-item">
            <span className="s1-sr-only">{def.label}</span>
            {editable(hasSet ? def.allowedLabels?.set?.[set] ?? set : <span className="s1-mr-none">{oldText ? `Recorded as: ${oldText}` : emptyText || "Choose"}</span>)}
            {skipNote}
          </th>
          <td className="s1-mb-valuecell">{editable(hasSet ? (horizon || GWP_NO_HORIZON) : <span className="s1-mr-none">Time horizon</span>, "time horizon")}</td>
          {issueCell}
          <td className="s1-mb-actionscell">
            {editedMark}
            {actions}
          </td>
        </tr>
        {editRow(4)}
      </tbody>
    );
  }

  if (layout === "table") {
    const valueCell = selectNode ?? (oldText ? <span>Recorded as: {oldText}</span> : current ? linkedValue(def, decision?.value, current) : suggestion ? linkedValue(def, suggestion.value, valueText(suggestion.value)) : <span className="s1-mr-none">{emptyText}</span>);
    return (
      <tbody {...bodyProps}>
        <tr>
          <th scope="row" className="s1-mb-item">
            {itemLabel(def)}
          </th>
          <td className="s1-mb-valuecell">
            {selectNode ? valueCell : editable(def.kind === "multiselect" ? <span className="s1-mr-value">{valueCell}</span> : <ClampText>{valueCell}</ClampText>)}
            {hint ? <div className="s1-mr-muted">{hint}</div> : null}
            {skipNote}
          </td>
          <td className="s1-mb-actionscell">
            {editedMark}
            {actions}
          </td>
        </tr>
        {editRow(3)}
      </tbody>
    );
  }

  return (
    <li className="s1-mb-row" data-status={status} data-field-id={def.fieldId} data-selected={selected || undefined} onClick={onSelect}>
      {editedMark}
      <div className="s1-mb-body">
        <div className="s1-mb-main">
          <span className="s1-mr-label">{def.label}</span>
          {oldText || current || showEmpty ? (
            <span className="s1-mr-value">{oldText ? <span>Recorded as: {oldText}</span> : current ? linkedValue(def, decision?.value, current) : <span className="s1-mr-none">{emptyWords(status)}</span>}</span>
          ) : null}
          {def.value_note && !entitiesNamed && current && !isKnownOrigin(suggestion?.origin) ? <span className="s1-mr-muted">{def.value_note}</span> : null}
          {statusChip}
          {decidedBy}
          {status === "rejected" && decision?.reason ? <span className="s1-mr-muted">Reason: {decision.reason}</span> : null}
        </div>
        {suggestion ? (
          <div className="s1-mb-suggest">
            <div className="s1-mb-suggest__head">
              <span className="s1-mr-value">{linkedValue(def, suggestion.value, valueText(suggestion.value))}</span>
              {marker}
              {def.value_note && !entitiesNamed && !isKnownOrigin(suggestion.origin) ? <span className="s1-mr-muted">{def.value_note}</span> : null}
            </div>
            {sourceLines}
          </div>
        ) : null}
      </div>
      {actions}
      {editor}
    </li>
  );
}

/** A box's edit log: what changed, from and to, who and when, newest first (the server sorts). */
function BoxHistory({ engagementId, box, refreshKey }: { engagementId: string; box: MethodologyBox; refreshKey: unknown }) {
  const signedBy = useSignedBy();
  const [items, setItems] = useState<BoxHistoryEntry[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    getBoxHistory(engagementId, box.box)
      .then((entries) => {
        if (!live) return;
        setItems(entries);
        setProblem(null);
      })
      .catch((error: unknown) => {
        if (live) setProblem(userFacingApiError(error));
      });
    return () => {
      live = false;
    };
  }, [engagementId, box.box, refreshKey]);
  if (problem) return <p className="s1-mb-notice" role="alert">{problem}</p>;
  if (!items) return <p className="s1-mr-muted s1-mb-history__state" role="status">Loading.</p>;
  if (items.length === 0) return <p className="s1-mr-muted s1-mb-history__state">No history yet.</p>;
  return (
    <div className="s1-mr-scroll s1-mb-history" role="region" aria-label={`History: ${box.label}`}>
      <table className="s1-mr-table">
        <thead>
          <tr>
            <th scope="col">Item</th>
            <th scope="col">Change</th>
            <th scope="col">By</th>
            <th scope="col">When</th>
          </tr>
        </thead>
        <tbody>
          {items.map((entry, index) => (
            <tr key={index}>
              <td>{entry.label}</td>
              <td>{entry.scope === "field" ? `${entry.fromText ?? ""} → ${entry.toText ?? ""}` : entry.text}</td>
              <td>{entry.by ? <Initials name={entry.by.name}>{signedBy(entry.by)}</Initials> : ""}</td>
              <td>{when(entry.at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function BackendMethodologyReview({
  engagementId,
  onOpenDocument,
  onError,
  onActivity,
  followUp,
  facilities,
}: {
  engagementId: string;
  onOpenDocument: (documentId: string, at?: SourceAt, place?: OpenedPlace) => void;
  onError?: (error: unknown) => boolean;
  onActivity?: (entries: { at: string; who: string; what: string }[]) => void;
  /** The facility list, edited here (the "Facilities in the organizational boundary" box): the engagement and how it changes. */
  facilities?: {
    engagement: EngagementConfig;
    onChange: (next: EngagementConfig) => void;
    gridRegions?: { code: string; name: string }[];
    lookupZip?: (zip: string) => Promise<string[]>;
    readOnly?: boolean;
    /** Waits for the page's saves to finish; false when the facilities on the page are not what the server has. */
    settle?: () => Promise<boolean>;
    /** The list the server put in place on Accept: the page's copy, and any save still waiting, take it. */
    onAccepted?: (done: AcceptedFacilities) => void;
    /** The Accept was refused: the page reads the engagement again (someone else may have accepted the list). */
    onRefused?: () => void;
    /** Whether the facility edits are saved, and why not: the same line Engagement setup showed. */
    save?: SetupSaveInfo;
  };
  /** Present on pages that can raise client requests: adds "Mark for client follow-up" to every row. */
  followUp?: FollowUpSupport;
}) {
  // The sign-offs on this page: read again after a decision that can make one stale.
  const signOffs = useContext(SignOffContext);
  const [requestForBox, setRequestForBox] = useState<MethodologyBox | null>(null);
  const [data, setData] = useState<MethodologyReviewData | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // What the last whole-box Accept said, by box: the server's sentence when nothing could be accepted, and why each row was left.
  const [boxResults, setBoxResults] = useState<Record<string, { message: string | null; skipped: BoxSkipped[] }>>({});
  const [historyOf, setHistoryOf] = useState<string | null>(null);
  const [folded, setFolded] = useState<Set<string>>(new Set());
  // Sustentra's AI reading the summary documents by itself after an upload (the backend's marker, polled while it lasts).
  const autoActive = autoReadActive(data?.autoRead);

  /** `background`: a timed re-read, not something the reviewer did, so it does not keep the sign-in alive. */
  const load = useCallback(async (background?: boolean) => {
    try {
      const next = await (background ? getMethodologyReview(engagementId, { background }) : getMethodologyReview(engagementId));
      setData(next);
      setLoadError(null);
      onActivity?.(methodologyActivityFrom(next));
    } catch (error) {
      if (onError?.(error)) return;
      setLoadError(userFacingApiError(error));
    }
  }, [engagementId, onError, onActivity]);

  const onErrorRef = useRef(onError);
  const onActivityRef = useRef(onActivity);
  useEffect(() => {
    onErrorRef.current = onError;
    onActivityRef.current = onActivity;
  });

  // PRO-20: a saved facility edit (a share typed, a facility added) changes the share column's labels and its Accept: read
  // the page again once the save lands.
  const loadRef = useRef(load);
  useEffect(() => {
    loadRef.current = load;
  });
  const facilitiesSavedAt = facilities?.save?.state === "saved" ? facilities.save.savedAt?.getTime() : undefined;
  useEffect(() => {
    if (facilitiesSavedAt) void loadRef.current();
  }, [facilitiesSavedAt]);

  useEffect(() => {
    if (!engagementId) return; // nothing to ask for until the engagement is known
    let live = true;
    getMethodologyReview(engagementId)
      .then((next) => {
        if (!live) return;
        setData(next);
          setLoadError(null);
        onActivityRef.current?.(methodologyActivityFrom(next));
      })
      .catch((error: unknown) => {
        if (!live || onErrorRef.current?.(error)) return;
        setLoadError(userFacingApiError(error));
      });
    return () => {
      live = false;
    };
  }, [engagementId]);

  async function act(run: () => Promise<unknown>, options?: { quiet?: boolean }): Promise<string | null> {
    setBusy(true);
    setNotice(null);
    setBoxResults({});
    try {
      await run();
      await load();
      return null;
    } catch (error) {
      if (onError?.(error)) return null;
      const message = userFacingApiError(error);
      if (!options?.quiet) setNotice(message);
      await load();
      return message;
    } finally {
      setBusy(false);
      // Any decision (accept, edit, reject, revert, a row added or removed) can make the page sign-off stale.
      signOffs?.refresh();
    }
  }

  // The Organizational boundary box holds the facility list, so any change of the list (a row added, changed or removed)
  // clears the box's accept, and the box's Accept covers the list too.
  const listed = (facilities && shownFacilities(facilities.engagement, data?.facilityList)) || [];
  // The page as read when the list was changed here: until it is read again, the box is not accepted (the save starts later).
  const [changedOn, setChangedOn] = useState<typeof data>(null);
  const listWaits =
    (data !== null && changedOn === data) ||
    boundaryListWaits(data, listed) ||
    (listed.length > 0 && !!data?.facilityShares && (facilities?.save?.state === "saving" || facilities?.save?.state === "error"));

  // A line that was accepted or rejected before is not news when the box is accepted again (28 Dec): only why a line
  // that still waits was left is said under it.
  const stillWaiting = (skipped: BoxSkipped[]) => skipped.filter((s) => s.code !== "already_decided");

  /** Accept every pending field of one box, and every edited field waiting for Accept. A refusal (nothing to accept, someone else saving) shows its sentence in the box. */
  async function acceptWholeBox(box: MethodologyBox) {
    setBusy(true);
    setNotice(null);
    setBoxResults({});
    const withList = box.box === "boundary" && (listed.length > 0 || listWaits) ? facilities : undefined;
    try {
      // What is accepted is what this page shows and the server has.
      if (withList && !((await withList.settle?.()) ?? true)) throw new Error("Your facility changes aren't saved, so the list was not accepted.");
      const answer = await acceptBox(engagementId, box.box, withList ? { signature: data?.facilityList?.signature ?? "", facilities: listed } : undefined);
      if (answer.facilities) withList?.onAccepted?.(answer.facilities);
      if (answer.listRefused) withList?.onRefused?.(); // the list shown is not the server's
      await load();
      setBoxResults({ [box.box]: { message: answer.listRefused ?? null, skipped: stillWaiting(answer.skipped) } });
    } catch (error) {
      if (withList) withList.onRefused?.();
      if (!onError?.(error)) {
        setBoxResults({ [box.box]: { message: userFacingApiError(error), skipped: stillWaiting(skippedOfError(error)) } });
        await load();
      }
    } finally {
      setBusy(false);
      signOffs?.refresh();
    }
  }

  /** "Undo accept" on a whole box. */
  async function undoWholeBox(box: MethodologyBox) {
    setBusy(true);
    setNotice(null);
    setBoxResults({});
    try {
      await undoAcceptBox(engagementId, box.box, box.version ?? "");
      if (box.box === "boundary") facilities?.onRefused?.(); // reads the engagement again: the Undo can give the list back
      await load();
    } catch (error) {
      if (!onError?.(error)) {
        setBoxResults({ [box.box]: { message: userFacingApiError(error), skipped: [] } });
        await load();
      }
    } finally {
      setBusy(false);
      signOffs?.refresh();
    }
  }

  const signedBy = useSignedBy();

  useEffect(() => {
    if (!autoActive) return;
    const timer = setInterval(() => void load(true), AUTO_READ_POLL_MS);
    return () => clearInterval(timer);
  }, [autoActive, load]);

  const records = useMemo(() => new Map((data?.fields ?? []).map((r) => [r.fieldId, r])), [data]);
  const boxViews = useMemo(() => methodologyBoxViews(data, SHOW_METHODOLOGY_BIOGENIC), [data]);

  // Optional rows with nothing on them stay off the page until "Add an item" brings one on.
  const hiddenOptional = (data?.catalog ?? []).filter((d) => records.get(d.fieldId)?.shown === false);

  if (!engagementId) {
    return (
      <section className="s1-content">
        <div className="s1-ws-empty">
          <p>Pick or create an engagement in Engagement setup to see its methodology review.</p>
        </div>
      </section>
    );
  }
  if (!data) {
    return (
      <section className="s1-content">
        <p role={loadError ? "alert" : "status"}>{loadError ?? "Loading the methodology review."}</p>
      </section>
    );
  }

  // A read that stopped before the end of a document says so, with its reason: from the finished read's marker
  // (the button's read and the automatic one), or a read answered at once.
  const readInPart = (!autoActive && data.autoRead?.state === "done" ? data.autoRead.not_read ?? [] : []).filter((d) => d.note);
  // A year field goes up to the year the reporting period ends.
  const periodEnd = (() => {
    // The engagement's reporting period, as the backend checks it; the current year when it has none.
    const year = Number(String(followUp?.engagement.reportingPeriod?.end ?? "").slice(0, 4));
    return Number.isInteger(year) && year >= 1990 ? year : new Date().getFullYear();
  })();

  const rowFor = (def: CatalogField, layout: "table" | "factor" | "gwp", skipped: Map<string, string>) => (
    <FieldRow
      layout={layout}
      key={def.fieldId}
      engagementId={engagementId}
      groupLabel={data?.groups.find((g) => g.group === def.group)?.label}
      def={def}
      record={records.get(def.fieldId)!}
      busy={busy}
      entitiesNamed={false}
      followUp={followUp}
      maxYear={periodEnd}
      skipReason={skipped.get(def.fieldId)}
      hint={facilities && def.fieldId === "consolidation_approach" ? "↓ Sets the share of each facility below" : null}
      onAct={act}
      onOpenDocument={onOpenDocument}
    />
  );
  const addButton = (rowGroup: string) =>
    data.rowGroups.includes(rowGroup) ? (
      <button type="button" className="s1-button s1-button--compact" disabled={busy} aria-label={ADD_ROW_LABEL[rowGroup] ?? "Add row"} onClick={() => void act(() => addRow(engagementId, rowGroup))}>
        + {ADD_ROW_TEXT[rowGroup] ?? "Add row"}
      </button>
    ) : null;
  const tableOf = (heads: string[], rows: ReactNode, cols: string[]) => (
    <div className="s1-mr-scroll">
      <table className="s1-mr-table s1-mb-table">
        <colgroup>
          {cols.map((c, i) => (
            <col key={i} className={c} />
          ))}
        </colgroup>
        <thead>
          <tr>
            {heads.map((h) => (
              <th key={h} scope="col">
                {h === "Actions" ? <span className="s1-sr-only">Actions</span> : h}
              </th>
            ))}
          </tr>
        </thead>
        {rows}
      </table>
    </div>
  );
  const genericTable = (box: string, defs: CatalogField[], skipped: Map<string, string>) =>
    defs.length
      ? tableOf(
          [BOX_ITEM[box] ?? "Item", INCLUDED_BOXES.includes(box) ? "Included" : "Value", "Actions"],
          defs.map((d) => rowFor(d, "table", skipped)),
          ["s1-mb-col-item", "s1-mb-col-value", "s1-mb-col-actions"]
        )
      : null;
  const block = (title: string, add: ReactNode, body: ReactNode) => (
    <div className="s1-mb-block">
      <div className="s1-mb-subhead">
        <span className="s1-mr-label">{title}</span>
        {add}
      </div>
      {body}
    </div>
  );
  /** One box's body: its rows as tables, with the factor sources and GWP sets as tables of their own. */
  function renderBody(box: string, defs: CatalogField[], skipped: Map<string, string>): ReactNode {
    const kind = (k: string) => defs.filter((d) => d.kind === k);
    const plain = defs.filter((d) => !["entity", "factor", "gwp"].includes(d.kind));
    if (box === "boundary") {
      // The sheet's order: period, approach, the facility list, then the rest. The old entity rows (PRO-4: stored and still
      // read by the server, never drawn) and the one-sentence stand-in for the facility list are replaced by that list.
      const split = plain.findIndex((d) => d.fieldId === BOUNDARY_TAIL_START);
      const head = (split < 0 ? plain : plain.slice(0, split)).filter((d) => d.fieldId !== BOUNDARY_SENTENCE);
      const tail = split < 0 ? [] : plain.slice(split);
      return (
        <>
          {genericTable(box, head, skipped)}
          {facilities
            ? block(
                "Facilities in the organizational boundary",
                <SaveStatus info={facilities.save} section="facilities" />,
                <FacilitiesEditor
                  engagement={facilities.engagement}
                  onChange={(next) => {
                    if (JSON.stringify(shownFacilities(next, data?.facilityList)) !== JSON.stringify(listed)) setChangedOn(data);
                    facilities.onChange(next);
                  }}
                  gridRegions={facilities.gridRegions}
                  lookupZip={facilities.lookupZip}
                  readOnly={facilities.readOnly}
                  shares={data?.facilityShares}
                  list={data?.facilityList}
                  busy={busy}
                  onOpenDocument={onOpenDocument}
                  onAccept={(shown) =>
                    void act(async () => {
                      const settled = (await facilities.settle?.()) ?? true;
                      // What is accepted is what this page shows and the server has.
                      if (!settled) throw new Error("Your facility changes aren't saved, so the list was not accepted.");
                      const done = await acceptFacilityShares(engagementId, shown).catch((error: unknown) => {
                        facilities.onRefused?.();
                        throw error;
                      });
                      facilities.onAccepted?.(done);
                    })
                  }
                />
              )
            : null}
          {genericTable(box, tail, skipped)}
        </>
      );
    }
    if (box === "factors_scope1" || box === "factors_scope2") {
      const rowGroup = box === "factors_scope1" ? "factor:scope1" : "factor:scope2";
      const rows = kind("factor");
      const add = addButton(rowGroup);
      // Must appear (sheet row 19): an empty list still shows, as "Not detected" with its Add button.
      return (
        <>
          {add ? <div className="s1-mb-subhead s1-mb-subhead--end">{add}</div> : null}
          {rows.length ? (
            tableOf(["Database", "Issue"], rows.map((d) => rowFor(d, "factor", skipped)), ["s1-mb-col-database", "s1-mb-col-issue"])
          ) : (
            <p className="s1-mr-none s1-mb-emptylist">Not detected</p>
          )}
          {genericTable(box, plain, skipped)}
        </>
      );
    }
    if (box === "gwp") {
      return (
        <>
          {tableOf(["Assessment report", "Time horizon", "Issue", "Actions"], kind("gwp").map((d) => rowFor(d, "gwp", skipped)), ["s1-mb-col-fname", "s1-mb-col-horizon", "s1-mb-col-issue", "s1-mb-col-actions-sm"])}
          {genericTable(box, plain, skipped)}
        </>
      );
    }
    return genericTable(box, defs, skipped);
  }

  return (
    <section className="s1-content s1-mb">
      <header className="s1-mb-top">
        <h2 className="s1-mr-card__title">Methodology review</h2>
        <span className="s1-mr-actions">
          <SignOffControl target={{ type: "page", key: "methodology_review" }} name="Methodology review" />
        </span>
      </header>

      {autoActive && data.autoRead ? (
        <p className="s1-mb-result" role="status">
          {data.autoRead.state === "reading"
            ? `Sustentra's AI is reading ${fileList(data.autoRead.file_names)}…`
            : `Sustentra's AI will read ${fileList(data.autoRead.file_names)} shortly…`}
        </p>
      ) : null}
      {!autoActive && data.autoRead?.state === "failed" ? (
        <p className="s1-mb-notice" role="alert">
          {data.autoRead.reason ?? "Sustentra's AI could not read the documents."}
        </p>
      ) : null}
      {readInPart.length ? (
        <p className="s1-mr-muted" role="status" data-testid="mr-read-in-part">
          {readInPart.map((d) => `${d.file_name}: ${d.note}`).join(" ")}
        </p>
      ) : null}

      {notice ? (
        <p className="s1-mb-notice" role="alert">
          {notice}
        </p>
      ) : null}

      {hiddenOptional.length ? (
        <Dropdown
          ariaLabel="Add an item"
          disabled={busy}
          value=""
          placeholder="Add an item"
          onChange={(fieldId) => {
            if (fieldId) void act(() => revealField(engagementId, fieldId));
          }}
          options={hiddenOptional.map((d) => ({ value: d.fieldId, label: d.label }))}
        />
      ) : null}

      {boxViews.map(({ box, defs }, index) => {
        const section = SECTION_OF[box.box];
        const newSection = section && section !== SECTION_OF[boxViews[index - 1]?.box.box ?? ""];
        const result = boxResults[box.box];
        const skipped = new Map((result?.skipped ?? []).map((x) => [x.fieldId, x.reason]));
        const asked = followUp ? openFollowUp(followUp.asks, box.requestKey) : undefined;
        const historyOpen = historyOf === box.box;
        // Accept is unavailable while any line of the box still has an issue (red box).
        const issueLines = defs.filter((d) => openIssue(records.get(d.fieldId)));
        const issueNote = issueLines.length ? `Resolve the issue on ${issueLines.map((d) => itemLabel(d)).join(", ")} first.` : undefined;
        // PRO-45: an accepted box says so; an edit (or anything else waiting) brings Accept back.
        const accepted = boxAccepted(defs.map((d) => records.get(d.fieldId))) && !(box.box === "boundary" && listWaits);
        // Source: where the system found the values in this box (one button, or a choice when several lines were found in different places).
        const sources = defs.filter((d) => d.kind !== "entity").flatMap((d) => {
          const r = records.get(d.fieldId);
          const t = r?.suggestion ? sourceTarget(r.suggestion, d.fieldId) : null;
          return t ? [{ def: d, ...t }] : [];
        });
        const open = !folded.has(box.box);
        // PRO-172: who accepted the box and when.
        const stamp = accepted ? boxAcceptance(defs.map((d) => records.get(d.fieldId)), box.box === "boundary" ? data.facilityShares : undefined) : null;
        return (
          <Fragment key={box.box}>
          {newSection ? <h2 className="s1-mb-section">{section}</h2> : null}
          <section className={`s1-mr-card s1-mb-box${open ? " is-open" : ""}${accepted ? " is-accepted" : ""}`} data-box={box.box} aria-labelledby={`s1-mb-box-${box.box}`}>
            <div className="s1-mr-card__head s1-mb-boxhead">
              <h2 id={`s1-mb-box-${box.box}`} className="s1-mr-card__title">
                <button
                  type="button"
                  className="s1-mb-boxtoggle"
                  aria-expanded={open}
                  onClick={() =>
                    setFolded((f) => {
                      const next = new Set(f);
                      if (next.has(box.box)) next.delete(box.box);
                      else next.add(box.box);
                      return next;
                    })
                  }
                >
                  <ChevronRight className="s1-mr-chev" aria-hidden />
                  {box.label}
                </button>
              </h2>
              {/* PRO-171: the box's actions sit at its top, beside its title. */}
              <span className="s1-mr-actions s1-mb-boxactions">
                {stamp ? (
                  <span className="s1-dp-stamp">
                    Accepted by <Initials name={stamp.by.name}>{signedBy(stamp.by)}</Initials> · {formatStampTime(stamp.at)}
                  </span>
                ) : null}
                {sources.length === 1 ? (
                  <button type="button" className="s1-button s1-button--compact" aria-label={`Source: ${box.label}`} title={`${sources[0].fileName}, ${sources[0].place}`} onClick={() => onOpenDocument(sources[0].documentId, sources[0].at)}>
                    Source
                  </button>
                ) : sources.length > 1 ? (
                  <Dropdown
                    ariaLabel={`Source: ${box.label}`}
                    value=""
                    placeholder="Source"
                    onChange={(fieldId) => {
                      const hit = sources.find((x) => x.def.fieldId === fieldId);
                      if (hit) onOpenDocument(hit.documentId, hit.at);
                    }}
                    options={sourceOptions(sources, records)}
                  />
                ) : null}
                {followUp ? (
                  asked ? (
                    <>
                      <span className="s1-chip s1-mb-chip">Requested · {requestedOn(asked.raisedAt)}</span>
                      {followUp.onOpenRequests ? (
                        <button type="button" className="s1-linklike" aria-label={`View in requests: ${box.label}`} onClick={followUp.onOpenRequests}>
                          View in requests
                        </button>
                      ) : null}
                    </>
                  ) : (
                    <button type="button" className="s1-button s1-button--compact" disabled={busy} aria-label={`Add to request: ${box.label}`} onClick={() => setRequestForBox(box)}>
                      Add to request
                    </button>
                  )
                ) : null}
                <NoteButton target={{ type: "methodology_section", key: box.notesKey }} name={box.label} />
                <button type="button" className="s1-button s1-button--compact" aria-expanded={historyOpen} aria-label={`History: ${box.label}`} onClick={() => setHistoryOf(historyOpen ? null : box.box)}>
                  History
                </button>
                <button type="button" className="s1-button s1-button--compact" disabled={busy || (!accepted && issueLines.length > 0)} title={accepted ? undefined : issueNote} aria-label={`${accepted ? "Undo accept" : "Accept"}: ${box.label}`} onClick={() => void (accepted ? undoWholeBox(box) : acceptWholeBox(box))}>
                  {accepted ? "Undo accept" : "Accept"}
                </button>
              </span>
            </div>
            {result?.message ? (
              <p className="s1-mb-notice s1-mb-boxnotice" role="alert">
                {result.message}
              </p>
            ) : null}
            {historyOpen ? <BoxHistory engagementId={engagementId} box={box} refreshKey={data} /> : null}
            {open ? (
              <div className="s1-mr-card__body">
                {renderBody(box.box, defs, skipped)}
              </div>
            ) : null}
          </section>
          </Fragment>
        );
      })}

      {data.unplacedNotes.length ? (
        <section className="s1-mr-card" aria-labelledby="s1-mb-unplaced">
          <div className="s1-mr-card__head">
            <h2 id="s1-mb-unplaced" className="s1-mr-card__title">
              Notes on sections no longer shown
            </h2>
          </div>
          <ul className="s1-mb-unplaced__list">
            {data.unplacedNotes.map((n) => {
              const name = n.label ?? data.groups.find((g) => g.group === n.notesKey)?.label ?? n.notesKey;
              return (
                <li key={n.notesKey} className="s1-mb-unplaced__row">
                  <span className="s1-mr-label">{name}</span>
                  <span className="s1-mr-muted">
                    {n.notesCount} {n.notesCount === 1 ? "note" : "notes"}
                    {n.latestNoteAt ? ` · ${when(n.latestNoteAt)}` : ""}
                  </span>
                  <NoteButton target={{ type: n.targetType ?? "methodology_section", key: n.notesKey }} name={name} />
                </li>
              );
            })}
          </ul>
        </section>
      ) : null}

      {followUp && requestForBox ? (
        <AddToRequestsModal
          target={boxRequestTarget(requestForBox, followUp.engagement)}
          engagement={followUp.engagement}
          serverRecordsActor={followUp.serverRecordsActor}
          onCancel={() => setRequestForBox(null)}
          onAdd={(draft) =>
            andThen(followUp.onSaveAsk(draft), () => {
              setRequestForBox(null);
            })
          }
        />
      ) : null}
    </section>
  );
}

/** The Add to requests window's target for a whole box: `box:<id>` as the field key, and the box's label (the two Scope 2 boxes share one Requests node, so the label tells them apart). */
export function boxRequestTarget(box: MethodologyBox, engagement: EngagementConfig): AddToRequestsTarget {
  const year = engagement.reportingPeriod.start.slice(0, 4);
  return {
    origin: "methodology_row",
    fieldKey: box.requestKey,
    itemLabel: box.label,
    facilityName: null,
    period: year ? `FY ${year}` : null,
    headerLine: `Methodology review · ${box.label}`,
    defaultType: "clarify",
    prefill: `${box.label}: please tell us what applies.`,
  };
}

/** The Add to requests window's target for a Methodology row: the row's label and what it holds now. */
export function followUpTarget(def: CatalogField, record: MethodologyRecord | undefined, engagement: EngagementConfig): AddToRequestsTarget {
  // An edit waiting for Accept holds nothing yet, and the suggestion is not what the reviewer chose either.
  const edited = record?.decision?.status === "edited";
  const decided = record?.decision?.status === "accepted" ? record.decision.value : null;
  const now = edited ? "" : valueText((decided ?? record?.suggestion?.value) as MethodologyValue);
  const year = engagement.reportingPeriod.start.slice(0, 4);
  return {
    origin: "methodology_row",
    fieldKey: def.fieldId,
    itemLabel: def.label,
    facilityName: null,
    period: year ? `FY ${year}` : null,
    headerLine: `Methodology review · ${def.label}`,
    defaultType: "clarify",
    prefill: now ? `${def.label}: please confirm. We have "${now.slice(0, 300)}".` : `${def.label}: please tell us what applies.`,
  };
}
