"use client";

import { ProvenanceLabel } from "./ProvenanceLabel";
import { Highlighter, Plus } from "lucide-react";
import { IconChevronDown, IconInfo } from "./icons";
import { apiPath } from "../../../lib/api";
import { Fragment, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from "react";

import { REJECTED_ACTION, withRequestsFromAsks } from "../adapters/reviewValueAdapter";
import type { EngagementConfig, EvidenceItem } from "../types";
import { AiFacilityNote } from "./AiFacilityNote";
import { AiTypeNote } from "./AiTypeNote";
import { AiValueNote, EstimatedReadNote } from "./AiValueNote";
import { RereadNote } from "./RereadNote";
import { ACCEPT_ALL, AI_VALUE, REJECT } from "../constants/copy";
import { acceptAllCode, aiDisagreesText, candidateIdOf, NEEDS_A_LOOK, type AcceptAllPreview, type AcceptAllResult } from "../api/acceptAll";
import { TWO_QUANTITIES, warningWords } from "../utils/valueWarnings";
import type { PageMark, ReviewSpan, ReviewValue, ScopePlacement, ValueRecordEntry, ValueReviewState } from "../types/review";
import type { Ask } from "../types/requests";
import { andThen, useStillOpen, type MaybePromise } from "../requests/maybePromise";
import type { AskDraft } from "../requests/requestsStore";
import { AddToRequestsModal, type AddToRequestsTarget } from "./AddToRequestsModal";
import { readablePeriod } from "../utils/formatPeriod";
import { valueCards } from "../utils/valueCards";
import { Dialog } from "./Dialog";
import { Dropdown } from "./Dropdown";
import type { AddedValueLocation } from "../api/addedValues";
import type { MethodologyFacts } from "./SummaryDocumentReview";
import { PaneToggle, useReviewPanes } from "./ReviewPanes";
import { useToast } from "./Toast";

/**
 * Extraction Review (screen 3), built to the 09/16 revision. Three panes:
 * navigator (facility -> type, entity-level workbook sections, not-yet-known) ·
 * values as cards · source at the page with the selected value highlighted.
 *
 * Correct: per the revision, the button is rendered and the record shape is
 * wired (corrected values keep the machine original visible), but the inline
 * edit surface is deferred pending verifier feedback — see onCorrect.
 */

interface ExtractionReviewProps {
  engagement: EngagementConfig;
  values: ReviewValue[];
  /** Lifts review state (accept/correct/request) to app state so a verifier's
   *  judgment survives navigation. Same pattern as the requests/findings stores. */
  onValuesChange: (updater: (cur: ReviewValue[]) => ReviewValue[]) => void;
  initialDocumentId?: string | null;
  /** The opened document's file name, said when no value was read from it. */
  initialDocumentName?: string;
  /** The opened document's evidence row: its header says when Claude suggested the type. */
  typeItem?: EvidenceItem;
  /** The document sits in Block 1 (Summary documents and workbook): reference only, so no values to review.
   *  Decided by placement; without it the detected type decides, as it did before. */
  inSummaryBlock?: boolean;
  /** The reviewer takes Claude's facility suggestion for this document (their own decision, audited). */
  onPlaceOnFacility?: (documentId: string, facilityId: string) => Promise<void>;
  /** Open with this value selected (a link from the assistant). */
  initialValueId?: string;
  /** Facility->type (or entity/not-yet-known) node the clicked row maps to, so
   *  a row whose exact document has no extracted value still deep-links to the
   *  right node rather than the first one. */
  initialNodeKey?: string;
  /** Saves an ask; returns it so the value's record can point at it. It may answer after the
   *  server has: the value turns "requested" only once the save has gone through. */
  onSaveAsk: (draft: AskDraft) => MaybePromise<Ask | void>;
  /** The server records who raised a request: the Add to requests window does not ask, and the
   *  value's record names the person the server named. */
  serverRecordsActor?: boolean;
  /** The engagement's asks: a card added to requests says whether its request was sent. */
  asks?: Ask[];
  onBack: () => void;
  /** Where the back link goes ("evidence", "schedule", "dashboard", ...). */
  backLabel?: string;
  /** A company summary document: the Methodology facts read from it, as a second tab beside its reported figures, with
   *  their highlights on the same page. */
  facts?: MethodologyFacts;
  /** Opened from a Methodology source link: the facts tab is the one shown. */
  factsDeepLinked?: boolean;
  /** Render the real source page for a document (else a facsimile is drawn).
   *  `onPickBox` lets a clicked highlight on the page select its value card (by its id
   *  when the page knows it); `marks` are every value of the document that has a position.
   *  `pick` serves files drawn as content (workbook, CSV, Word): the selected value, and a
   *  click on a spot holding several values (`ids`) selects the next of them. */
  renderPage?: (
    documentId: string,
    span: ReviewSpan | null,
    onPickBox?: (box: { x: number; y: number; w: number; h: number }, id?: string) => void,
    marks?: PageMark[],
    pick?: SourcePick
  ) => ReactNode | null;
  /** Who the record names for a human action. */
  reviewerName?: string;
  /** Records an accept on the backend; on failure the card goes back to "to review". */
  onPersistAccept?: (value: ReviewValue) => Promise<void>;
  /** "Accept all N" on its own endpoints (supporting-documents.md): the preview's count, then one POST with that
   *  count. Live and demo answer the same routes. Without it a document offers no Accept all. */
  acceptAll?: {
    preview: (documentId: string) => Promise<AcceptAllPreview>;
    accept: (documentId: string, expectedCount: number) => Promise<AcceptAllResult>;
  };
  /** Accept all saved on a document: the app refreshes the Supporting documents tree. */
  onAcceptedAll?: (documentId: string) => void;
  /** Records a rejection and its reason on the backend; on failure the card goes back to how it was. */
  onPersistReject?: (value: ReviewValue, reason: string) => Promise<void>;
  /** Records a correction on the backend; on failure the card goes back to how it was. */
  onPersistCorrect?: (value: ReviewValue, next: { value: string; unit: string }, reason?: string) => Promise<void>;
  /** Saves a value the reviewer added (B-1): `place` is where on the file (a page region, a cell, a line) or null when typed.
   *  Without it (the demo) the value is kept in the session only. On success the app loads the values again. */
  onPersistAdd?: (base: ReviewValue, entry: AddedEntry) => Promise<void>;
  /** Takes back a value added by hand (DELETE …/added-values). */
  onPersistRemoveAdded?: (value: ReviewValue) => Promise<void>;
  /** The document's page lets the reviewer draw a box on it to add a value (an uploaded page image). */
  highlightable?: (documentId: string) => boolean;
  /** A value was added or filled in by the reviewer: the rest of the workspace follows. */
  onValueAdded?: (value: ReviewValue, filled: boolean) => void;
  /** The document is drawn whole by the app (the demo's documents): the
   *  key above the cards offers the switch to highlight a figure on it. The key itself shows
   *  for any document the source pane draws (renderPage), in both data modes. */
  drawnWhole?: (documentId: string) => boolean;
  /** Opens Methodology review, where a summary document's facts are read. */
  onOpenMethodology?: () => void;
}

/** A value the reviewer adds: typed, or highlighted on the document. Live it carries the field and where it is (B-1). */
export interface AddedEntry {
  whatItIs: string;
  value: string;
  unit: string;
  page: number;
  scope?: ReviewValue["scope"];
  docAnchor?: string;
  /** Live: the document type's field (`field_name`). */
  fieldName?: string;
  /** Live: a record the read missed, not a field of the selected record. */
  newRecord?: boolean;
  /** Live: where on the file, or null for a typed value. */
  place?: AddedValueLocation | null;
  /** Live: the reason, sent as `note`; required when the value replaces one the field already has. */
  note?: string;
}

/** Company-prepared summary documents (Block 1): their facts are read in Methodology review, not value-extracted. */
const SUMMARY_DOCUMENT_TYPES = new Set([
  "Inventory workbook",
  "Organizational boundary statement",
  "Inventory methodology statement",
  "Facility list",
  "Emission factor source list",
  "Prior-year inventory or report",
]);

export function isSummaryDocument(item?: EvidenceItem): boolean {
  return Boolean(item?.detectedType && SUMMARY_DOCUMENT_TYPES.has(item.detectedType));
}

const SCOPE_LABEL: Record<ScopePlacement, string> = {
  general: "General",
  scope1: "Scope 1",
  scope2_location: "Scope 2 · location-based",
  scope2_market: "Scope 2 · market-based",
  scope2_both: "Scope 2 · location- and market-based",
  not_placed: "Not placed",
};

/** The longest reason the API takes (backend api/reviews.py MAX_NOTE). */
export const MAX_REJECT_REASON = 500;
/** The longest reason the server takes with a correction (E8). */
export const MAX_CORRECTION_REASON = 1000;

/** The server's 422 on a correction's reason: `reason_required` in the words the contract gives, any other detail as sent. */
export function correctionReasonError(detail: string): string {
  return detail === "reason_required" ? "Say why the value is corrected" : detail;
}
const REVIEW_CAP = 60; // stressor render cap; the count still shows the true total
const NO_ASKS: Ask[] = [];

export function ExtractionReview({
  engagement,
  values,
  onValuesChange,
  initialDocumentId,
  initialDocumentName,
  typeItem,
  inSummaryBlock,
  onPlaceOnFacility,
  initialValueId,
  initialNodeKey,
  onSaveAsk,
  serverRecordsActor = false,
  asks = NO_ASKS,
  onBack,
  backLabel = "evidence",
  renderPage,
  reviewerName = "M. Osei",
  onPersistAccept,
  acceptAll: acceptAllApi,
  onAcceptedAll,
  onPersistReject,
  onPersistCorrect,
  onPersistAdd,
  onPersistRemoveAdded,
  highlightable,
  onValueAdded,
  drawnWhole,
  onOpenMethodology,
  facts,
  factsDeepLinked = false,
}: ExtractionReviewProps) {
  // Review data lives in app state (via onValuesChange); selection below is
  // local, ephemeral UI. So accepts/corrections/requests survive navigation.
  // A card's latest request decides whether it is requested (resolved or withdrawn: back to review).
  // A document in Block 1 is reference only: whatever values it holds are not offered for review.
  const items = useMemo(
    () => withRequestsFromAsks(inSummaryBlock && initialDocumentId ? values.filter((v) => v.documentId !== initialDocumentId) : values, asks),
    [values, asks, inSummaryBlock, initialDocumentId]
  );

  const initial = useMemo(
    () => resolveInitial(items, initialDocumentId, initialNodeKey, initialValueId),
    [items, initialDocumentId, initialNodeKey, initialValueId]
  );

  // A document with no values: say so, rather than open another document's value.
  const docHasValues = (list: ReviewValue[]) => !initialDocumentId || list.some((v) => v.documentId === initialDocumentId);
  const unreadDocument = !docHasValues(items) ? (initialDocumentName ?? "this document") : null;
  const [nodeKey, setNodeKey] = useState<string>(initial.nodeKey);
  const [selectedId, setSelectedId] = useState<string | null>(docHasValues(items) ? initial.valueId : null);
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set(initial.rootKey ? [initial.rootKey] : []));
  // A reload or a link opens this page before the workspace has loaded: the values arrive after
  // mount. Pick the document, value and navigator node once they do, as the in-app path does.
  const [seeded, setSeeded] = useState(items.length > 0);
  if (!seeded && items.length > 0) {
    setSeeded(true);
    setNodeKey(initial.nodeKey);
    setSelectedId(docHasValues(items) ? initial.valueId : null);
    setExpanded(new Set(initial.rootKey ? [initial.rootKey] : []));
  }
  const [filter, setFilter] = useState<ValueReviewState | null>(null);
  const { panes, toggle: togglePane } = useReviewPanes(engagement.signedInLogin);
  // A long document: show the values of one page at a time.
  const [pageFilter, setPageFilter] = useState<number | null>(null);
  const [adding, setAdding] = useState(false);
  // A summary document with both: its reported figures to review come first; otherwise (or from a Methodology
  // source link) the Methodology facts. The default follows the values as they load; a tab the reviewer picked stays.
  const [picked, setTab] = useState<"values" | "facts" | null>(null);
  const defaultTab =
    facts && (factsDeepLinked || !items.some((v) => v.documentId === initialDocumentId && v.reviewState === "to_review" && !v.withdrawn && !v.missing))
      ? "facts"
      : "values";
  const tab = facts ? (picked ?? defaultTab) : "values";
  // Highlight mode, for one document: it ends when another document is selected.
  const [highlightDoc, setHighlightDoc] = useState<string | null>(null);
  // A pick on the document asks the values pane to bring the picked card into view.
  const [scrollTo, setScrollTo] = useState<{ id: string; tick: number } | null>(null);
  const valuesPane = useRef<HTMLDivElement>(null);
  const [modalTarget, setModalTarget] = useState<AddToRequestsTarget | null>(null);
  // "Accept all" (W-11, S-02): each document's preview from the server, the document waiting for its confirm (with a
  // note when the document changed since), and the document whose POST is in flight.
  const [previews, setPreviews] = useState<Record<string, PreviewState>>({});
  const [confirmAll, setConfirmAll] = useState<string | null>(null);
  const [changedNote, setChangedNote] = useState<string | null>(null);
  const [running, setRunning] = useState<string | null>(null);
  // Where focus goes when the confirm closes: back to the button on Cancel, the values panel once accepted.
  const acceptAllReturn = useRef<HTMLElement | null>(null);
  // The values a request is for: every data point of the reading.
  const [requestIds, setRequestIds] = useState<string[]>([]);
  const modalTargetOpen = useStillOpen(modalTarget);
  // The shared toast: safe to hand to the page drawn during render (renderPage).
  const { show: flash, toast } = useToast();

  const tree = useMemo(() => buildTree(items, engagement), [items, engagement]);
  const askById = useMemo(() => new Map(asks.map((a) => [a.id, a])), [asks]);
  const nodeValues = useMemo(() => valuesForNode(items, nodeKey), [items, nodeKey]);
  const filtered = nodeValues.filter(
    (v) => (!filter || v.reviewState === filter) && (pageFilter === null || v.page === pageFilter)
  );
  const selected = items.find((v) => v.id === selectedId) ?? null;
  const canHighlight = Boolean(selected && (drawnWhole?.(selected.documentId) || highlightable?.(selected.documentId)) && !selected.withdrawn);
  const highlighting = canHighlight && highlightDoc === selected?.documentId;

  // Counted by value, as the Evidence tree and Accept all count them: cards only group how the values are listed.
  const counts = useMemo(() => {
    const c = { to_review: 0, accepted: 0, corrected: 0, requested: 0, rejected: 0 };
    nodeValues.forEach((v) => (c[v.reviewState] += 1));
    return c;
  }, [nodeValues]);

  const flatNodeOrder = useMemo(() => flattenSelectableNodes(tree), [tree]);

  function selectNode(key: string) {
    setNodeKey(key);
    setFilter(null);
    setPageFilter(null);
    const first = valuesForNode(items, key);
    const firstToReview = first.find((v) => v.reviewState === "to_review") ?? first[0];
    setSelectedId(firstToReview?.id ?? null);
  }

  function selectValue(v: ReviewValue) {
    setSelectedId(v.id);
  }

  /** A highlight on the document was clicked: select the value it belongs to. Several values
   *  can share one line ("Total kWh Used: 700,000 kWh" holds the amount and its unit), so a
   *  second click on the same box moves to the next of them. */
  function selectByBox(box: { x: number; y: number; w: number; h: number }, id?: string) {
    const fact = id ? facts?.marks.find((m) => m.id === id) : undefined;
    if (fact && facts) {
      facts.pick(fact);
      setTab("facts");
      return;
    }
    const sameBox = items.filter(
      (v) => v.span && Math.abs(v.span.x - box.x) < 0.003 && Math.abs(v.span.y - box.y) < 0.003
    );
    const byId = id ? items.find((v) => v.id === id) : undefined;
    const here = sameBox.findIndex((v) => v.id === selectedId);
    const match = here >= 0 && sameBox.length > 1 ? sameBox[(here + 1) % sameBox.length] : byId ?? sameBox[0];
    if (match) focusValue(match);
  }

  /** A spot in a workbook, CSV or Word file was clicked: `ids` are the values read there.
   *  The first is selected, or the next one when one of them already is. */
  function selectAmong(ids: string[]) {
    const here = selectedId ? ids.indexOf(selectedId) : -1;
    const nextId = here >= 0 ? ids[(here + 1) % ids.length] : ids[0];
    const match = items.find((v) => v.id === nextId);
    if (match) focusValue(match);
  }

  function focusValue(match: ReviewValue) {
    setTab("values");
    const nk = nodeKeyForValue(match);
    if (nk !== nodeKey) {
      setNodeKey(nk);
      setFilter(null);
      setExpanded((s) => new Set(s).add(rootKeyOf(match)));
    }
    if (pageFilter !== null && match.page !== pageFilter) setPageFilter(null);
    setSelectedId(match.id);
    setScrollTo((cur) => ({ id: match.id, tick: (cur?.tick ?? 0) + 1 }));
  }

  // Scroll the picked card to the middle of the values pane, and flash it.
  useEffect(() => {
    if (!scrollTo) return;
    const frame = window.requestAnimationFrame(() => {
      const pane = valuesPane.current;
      const card = pane?.querySelector<HTMLElement>(`[data-value-id="${CSS.escape(scrollTo.id)}"]`);
      if (!pane || !card) return;
      const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      const box = card.getBoundingClientRect();
      const view = pane.getBoundingClientRect();
      pane.scrollTo({ top: pane.scrollTop + (box.top - view.top) - view.height / 2 + box.height / 2, behavior: reduce ? "auto" : "smooth" });
      card.classList.remove("is-flash");
      void card.offsetWidth; // restart the flash
      card.classList.add("is-flash");
    });
    return () => window.cancelAnimationFrame(frame);
  }, [scrollTo]);

  // Values whose decision is still being saved: a second decision on them waits, so the server hears
  // them in the order they were made. The ref answers at once (two clicks in one tick); the state redraws.
  const savingRef = useRef(new Set<string>());
  const [saving, setSaving] = useState<ReadonlySet<string>>(() => new Set());
  const isSaving = (vs: ReviewValue[]) => vs.some((x) => savingRef.current.has(x.id));
  // The decisions still being saved, so Accept all (its preview and its POST) waits until the queue is empty: it
  // never overrides a Reject or Correct still on its way.
  const inFlight = useRef(new Set<Promise<unknown>>());
  function holdWhileSaving(ids: string[], saves: Promise<unknown>) {
    ids.forEach((id) => savingRef.current.add(id));
    setSaving(new Set(savingRef.current));
    const done = saves.finally(() => {
      ids.forEach((id) => savingRef.current.delete(id));
      setSaving(new Set(savingRef.current));
      inFlight.current.delete(done);
    });
    inFlight.current.add(done);
  }
  async function whenSaved() {
    while (inFlight.current.size) await Promise.allSettled([...inFlight.current]);
  }

  /** A value as Accept leaves it: one Accept and "Accept all" record exactly the same. */
  function accepted(x: ReviewValue, at: string, batch?: ValueRecordEntry["batch"]): ReviewValue {
    return {
      ...x,
      reviewState: "accepted",
      record: [
        ...x.record,
        {
          kind: "human",
          code: "accepted",
          actor: reviewerName,
          at,
          action: "accepted as read",
          // Carry the S1->S2 handoff id: Accept is what mints the
          // MethodologyValue keyed on this methodology field.
          reason: x.methodologyFieldId ? `mints methodology value ${x.methodologyFieldId}` : undefined,
          ...(batch ? { batch } : {}),
        },
      ],
    };
  }

  /** Accept one reading: every data point it feeds. */
  function accept(vs: ReviewValue[]) {
    if (isSaving(vs)) return;
    const now = new Date().toISOString();
    const ids = new Set(vs.map((v) => v.id));
    onValuesChange((cur) => cur.map((x) => (ids.has(x.id) ? accepted(x, now) : x)));
    flash("Accepted · number, unit, field, facility and period confirmed");
    advanceFrom(ids);
    if (!onPersistAccept) {
      void loadPreview(vs[0].documentId);
      return;
    }
    holdWhileSaving(
      vs.map((v) => v.id),
      Promise.all(
        vs.map((v) =>
          onPersistAccept(v).catch((error: unknown) => {
            onValuesChange((cur) => cur.map((x) => (x.id === v.id ? v : x)));
            flash(`Not saved, back to ${v.reviewState === "rejected" ? "rejected" : "review"}. ${error instanceof Error ? error.message : ""}`.trim());
          })
        )
      )
    );
    void loadPreview(vs[0].documentId);
  }

  /** Reject one reading with the reviewer's reason: every data point it feeds. */
  function reject(vs: ReviewValue[], reason: string) {
    const text = reason.trim().slice(0, MAX_REJECT_REASON);
    if (!text || isSaving(vs) || vs.some((x) => x.missing || x.withdrawn)) return;
    const now = new Date().toISOString();
    const ids = new Set(vs.map((v) => v.id));
    onValuesChange((cur) =>
      cur.map((x) =>
        ids.has(x.id)
          ? { ...x, reviewState: "rejected", record: [...x.record, { kind: "human", code: "rejected", actor: reviewerName, at: now, action: REJECTED_ACTION, reason: text }] }
          : x
      )
    );
    flash("Rejected · not used in the calculation");
    advanceFrom(ids);
    if (!onPersistReject) {
      void loadPreview(vs[0].documentId);
      return;
    }
    holdWhileSaving(
      vs.map((v) => v.id),
      Promise.all(
        vs.map((v) =>
          onPersistReject(v, text).catch((error: unknown) => {
            onValuesChange((cur) => cur.map((x) => (x.id === v.id ? v : x)));
            flash(`${REJECT.failed} ${error instanceof Error ? error.message : ""}`.trim());
          })
        )
      )
    );
    void loadPreview(vs[0].documentId);
  }

  /** Correct one reading: every data point it feeds. */
  function correct(vs: ReviewValue[], next: { value: string; unit: string }, reason?: string): Promise<string | null> {
    if (isSaving(vs)) return Promise.resolve(null);
    const note = reason?.trim().slice(0, MAX_CORRECTION_REASON) || undefined;
    const v = vs[0];
    const now = new Date().toISOString();
    const was = `${v.value}${v.unit ? ` ${v.unit}` : ""}`;
    const ids = new Set(vs.map((x) => x.id));
    onValuesChange((cur) =>
      cur.map((x) =>
        ids.has(x.id)
          ? {
              ...x,
              reviewState: "corrected",
              // The machine's original stays visible beside the change.
              originalValue: x.originalValue ?? x.value,
              value: next.value,
              unit: next.unit,
              asPrinted: undefined,
              record: [
                ...x.record,
                {
                  kind: "human",
                  code: v.value ? "corrected" : "keyed",
                  actor: reviewerName,
                  at: now,
                  action: v.value ? `corrected from ${was}` : "entered a value the extractor did not find",
                  ...(note ? { reason: note } : {}),
                },
              ],
            }
          : x
      )
    );
    flash(`${v.value ? "Corrected to" : "Entered"} ${next.value}${next.unit ? ` ${next.unit}` : ""}`);
    if (v.reviewState === "to_review") advanceFrom(ids);
    if (!onPersistCorrect) {
      void loadPreview(v.documentId);
      return Promise.resolve(null);
    }
    // The server's refusal of the reason (422 reason_required / note_invalid) is handed back to the card, which shows it under the box.
    let refusal: string | null = null;
    const saves = Promise.all(
      vs.map((one) =>
        onPersistCorrect(one, next, note).catch((error: unknown) => {
          onValuesChange((cur) => cur.map((x) => (x.id === one.id ? one : x)));
          const detail = error instanceof Error ? error.message : "";
          // Only the reason's own 422s go under the Reason box; any other failure is a toast, never a raw code.
          if (detail === "reason_required" || detail === "note_invalid") refusal ??= detail;
          const sentence = /^[a-z][a-z0-9_]*$/.test(detail) ? "" : detail;
          flash(`Correction not saved, back as it was. ${sentence}`.trim());
        })
      )
    );
    holdWhileSaving(
      vs.map((x) => x.id),
      saves
    );
    void loadPreview(v.documentId);
    return saves.then(() => refusal);
  }

  /** Takes back a value added by hand; the app loads the values again, so the card goes (or the earlier value returns). */
  function removeAdded(v: ReviewValue) {
    if (!onPersistRemoveAdded || isSaving([v])) return;
    holdWhileSaving(
      [v.id],
      onPersistRemoveAdded(v).then(
        () => flash("Added value removed"),
        (error: unknown) => flash(error instanceof Error ? error.message : "The value wasn't removed.")
      )
    );
  }

  /** Asks the server what Accept all would take on a document, once every decision still saving has been saved. */
  async function loadPreview(documentId: string): Promise<AcceptAllPreview | null> {
    if (!acceptAllApi) return null;
    await whenSaved();
    try {
      const preview = await acceptAllApi.preview(documentId);
      setPreviews((cur) => ({ ...cur, [documentId]: { kind: "ready", preview } }));
      return preview;
    } catch (error) {
      const code = acceptAllCode(error);
      setPreviews((cur) => ({ ...cur, [documentId]: code && code in BLOCKED ? { kind: "blocked", code } : { kind: "failed" } }));
      return null;
    }
  }

  // Each document shown asks for its preview when it opens (once; a decision on it asks again).
  const shownDocuments = [...new Set(nodeValues.map((v) => v.documentId))].join("\n");
  const previewAsked = useRef(new Set<string>());
  useEffect(() => {
    if (!acceptAllApi) return;
    for (const documentId of shownDocuments ? shownDocuments.split("\n") : []) {
      if (previewAsked.current.has(documentId)) continue;
      previewAsked.current.add(documentId);
      void loadPreview(documentId);
    }
    // Asks once per document shown; loadPreview and previews change on every answer.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shownDocuments]);

  /** The values a preview's candidate ids name, on one document. */
  function valuesNamed(documentId: string, fields: string[]): ReviewValue[] {
    const named = new Set(fields);
    return items.filter((x) => x.documentId === documentId && named.has(candidateIdOf(x)));
  }

  /**
   * A preview as the list shows it: the cards the preview's fields and its held values are on, for the list and the
   * focus. The numbers are the server's, in values (the Evidence tree's unit): "Accept all (N)" is would_accept and
   * "M values need a look first" is the values it leaves, each with a reason, so they add up with the document's counts.
   */
  function previewCards(documentId: string, preview: AcceptAllPreview) {
    const take = valueCards(valuesNamed(documentId, preview.fields));
    const lookSkips = preview.skipped.filter((x) => NEEDS_A_LOOK.has(x.reason));
    const look = valueCards(valuesNamed(documentId, lookSkips.map((x) => x.field)));
    return {
      take,
      count: preview.would_accept,
      look,
      lookCount: lookSkips.length,
      /** Each held value's reason, for the reasons line. */
      lookReasons: lookSkips.map((x) => x.reason),
      /** Per held value, the sentence naming what the other reader read (null where the readers do not disagree). */
      lookAiReads: lookSkips.map((x) => (x.reason === "ai_disagrees" ? aiDisagreesText(x) : null)),
    };
  }

  /**
   * Accept all on one document: one POST with the preview's count, once every decision still saving is saved. The
   * server accepts each value exactly as a single Accept, and the page records the same on the values it names.
   * `count_changed`: the preview again, and the confirm again with the new number. `busy_try_again`: once more after
   * a short pause, then "Try again".
   */
  async function runAcceptAll(documentId: string, expected: number, retried = false): Promise<void> {
    if (!acceptAllApi) return;
    setRunning(documentId);
    setPreviews((cur) => {
      const was = cur[documentId];
      return was?.kind === "ready" ? { ...cur, [documentId]: { ...was, busy: false } } : cur;
    });
    try {
      await whenSaved();
      const result = await acceptAllApi.accept(documentId, expected);
      const taken = valuesNamed(documentId, result.accepted_fields).filter((x) => x.reviewState === "to_review" && !x.withdrawn);
      if (taken.length) {
        const batchId = newBatchId();
        const now = new Date().toISOString();
        const card = new Map(valueCards(taken).flatMap((c) => c.map((x) => [x.id, c[0].id] as const)));
        onValuesChange((cur) => cur.map((x) => (card.has(x.id) ? accepted(x, now, { id: batchId, card: card.get(x.id)! }) : x)));
      }
      flash(`Accepted ${valuesWord(result.accepted)} from this document`);
      onAcceptedAll?.(documentId);
      await loadPreview(documentId);
    } catch (error) {
      const code = acceptAllCode(error);
      if (code === "count_changed") {
        const preview = await loadPreview(documentId);
        if (preview && preview.would_accept > 0) {
          setChangedNote(ACCEPT_ALL.changed(valuesWord(previewCards(documentId, preview).count)));
          setConfirmAll(documentId);
        }
      } else if (code === "busy_try_again" && !retried) {
        await new Promise((resolve) => window.setTimeout(resolve, BUSY_PAUSE_MS));
        return runAcceptAll(documentId, expected, true);
      } else if (code === "busy_try_again") {
        setPreviews((cur) => {
          const was = cur[documentId];
          return was?.kind === "ready" ? { ...cur, [documentId]: { ...was, busy: true } } : cur;
        });
      } else if (code && code in BLOCKED) {
        setPreviews((cur) => ({ ...cur, [documentId]: { kind: "blocked", code } }));
      } else {
        flash(`Not accepted. ${error instanceof Error ? error.message : ""}`.trim());
      }
    } finally {
      setRunning((cur) => (cur === documentId ? null : cur));
    }
  }

  function advanceFrom(done: Set<string>) {
    // next to-review in the current node, else first to-review in the next node
    const here = valuesForNode(items, nodeKey).filter((x) => !done.has(x.id));
    const next = here.find((x) => x.reviewState === "to_review");
    if (next) {
      setSelectedId(next.id);
      return;
    }
    const idx = flatNodeOrder.indexOf(nodeKey);
    for (let i = idx + 1; i < flatNodeOrder.length; i += 1) {
      const nk = flatNodeOrder[i];
      const first = valuesForNode(items, nk).find((x) => x.reviewState === "to_review");
      if (first) {
        setNodeKey(nk);
        setSelectedId(first.id);
        setExpanded((s) => new Set(s).add(rootKeyFromNode(nk)));
        return;
      }
    }
  }

  // Correct: per the revision, the control is present and the record shape is
  // wired (corrected values keep the machine original visible), but the inline
  // editor is deferred — the button renders disabled with a reason.
  // TODO(product): build the inline editor (number · unit · field · facility ·
  // period, with "not a value" last) once verifier feedback lands.

  function openAddToRequests(vs: ReviewValue[]) {
    const v = vs[0];
    const facilityName = v.facilityId ? engagement.facilities.find((f) => f.facilityId === v.facilityId)?.name ?? null : null;
    const scope = scopeLabels(vs).join(" + ");
    setRequestIds(vs.map((x) => x.id));
    const facLabel = facilityName ?? (v.entityLevel ? "entity-level" : "not yet known");
    setModalTarget({
      origin: "review_value",
      documentId: v.documentId,
      fieldKey: v.id,
      // The value WITH its document name (spec) — this shows on Evidence requests.
      itemLabel: `${v.whatItIs} · ${v.filename}`,
      facilityName,
      period: v.period,
      sourcePage: v.page,
      headerLine: `${v.filename} · page ${v.page} · ${v.whatItIs} · ${scope} · ${facLabel} · ${readablePeriod(v.period)}`,
      defaultType: v.requestPreselect ?? "clarify",
      // pre-fill order: document, value, scope, facility, period, then a colon
      // The words go to the client: the value as the bill prints it, the period as a person reads it.
      // The request's own period (above) is saved as data.
      prefill: `${v.filename} · ${shown(v).value} ${shown(v).unit} · ${scope} · ${facLabel} · ${readablePeriod(v.period)}: `,
    });
  }

  /** A value the reading missed, keyed by the reviewer: reviewed on entry, with no machine
   *  reading behind it, and recorded as added by hand. Highlighted on the page, it keeps
   *  where (``docAnchor``); named like a value the reading could not find, it fills that in. */
  function addValue(base: ReviewValue, entry: AddedEntry): Promise<void> | void {
    // Live, the server keeps it and the app loads the values again; a failure goes back to the form that asked.
    if (onPersistAdd) {
      return onPersistAdd(base, entry).then(() => {
        setAdding(false);
        flash(`Added: ${entry.whatItIs}`);
      });
    }
    const now = new Date().toISOString();
    const where = entry.docAnchor ? `highlighted on page ${entry.page}` : `keyed from page ${entry.page}`;
    const gap = items.find(
      (x) => x.documentId === base.documentId && (x.missing || x.value === "not found") && x.whatItIs.toLowerCase() === entry.whatItIs.toLowerCase()
    );
    let result: ReviewValue;
    if (gap) {
      result = {
        ...gap,
        value: entry.value,
        unit: entry.unit,
        page: entry.page,
        missing: false,
        docAnchor: entry.docAnchor,
        asPrinted: undefined,
        reviewState: "corrected",
        originalValue: "not found",
        record: [...gap.record, { kind: "human", code: "keyed", actor: reviewerName, at: now, action: "filled in a value the reading missed", reason: where }],
      };
      onValuesChange((cur) => cur.map((x) => (x.id === gap.id ? result : x)));
    } else {
      result = {
        ...base,
        id: `keyed-${base.documentId}-${now}`,
        whatItIs: entry.whatItIs,
        value: entry.value,
        unit: entry.unit,
        page: entry.page,
        scope: entry.scope ?? base.scope,
        span: null,
        anchor: null,
        snippet: null,
        rawText: null,
        missing: false,
        docAnchor: entry.docAnchor,
        methodologyFieldId: undefined,
        reviewToken: undefined,
        asPrinted: undefined,
        reviewState: "corrected",
        originalValue: null,
        record: [{ kind: "human", code: "keyed", actor: reviewerName, at: now, action: "added a value the reading missed", reason: where }],
      };
      onValuesChange((cur) => {
        const at = cur.findIndex((x) => x.id === base.id);
        return at < 0 ? [...cur, result] : [...cur.slice(0, at + 1), result, ...cur.slice(at + 1)];
      });
    }
    setAdding(false);
    setSelectedId(result.id);
    setScrollTo((cur) => ({ id: result.id, tick: (cur?.tick ?? 0) + 1 }));
    onValueAdded?.(result, Boolean(gap));
    flash(
      entry.docAnchor
        ? `${gap ? "Filled in" : "Added"}: ${entry.whatItIs}. Kept as a correction to the reading.`
        : `Added: ${entry.whatItIs}`
    );
  }

  function submitAsk(draft: AskDraft) {
    const mine = modalTarget;
    return andThen(onSaveAsk(draft), (ask) => {
      if (modalTarget?.fieldKey) {
        const now = new Date().toISOString();
        const ids = new Set(requestIds.length ? requestIds : [modalTarget.fieldKey]);
        // Nothing is sent yet: the record says the value was added to requests, and points at
        // the ask so the card can say "requested from client" once the request goes out. When the
        // server saved the ask, the record names the person and the time it recorded.
        const recorded = serverRecordsActor && ask ? { actor: ask.raisedByName, at: ask.raisedAt } : { actor: reviewerName, at: now };
        const entry: ValueRecordEntry = { kind: "human", code: "queued", ...recorded, action: "added to requests", ...(ask ? { askId: ask.id } : {}) };
        onValuesChange((cur) =>
          cur.map((x) =>
            ids.has(x.id)
              ? {
                  ...x,
                  reviewState: "requested",
                  record: [...x.record, entry],
                }
              : x
          )
        );
      }
      // The values above are this ask's. A window opened since is not this one: leave it, and
      // say nothing of it.
      if (!modalTargetOpen(mine)) return;
      setModalTarget(null);
      flash("Added to requests · not yet sent");
    });
  }

  // The cards as listed, so arrow keys can move through them.
  const groups = groupValues(filtered).map((group) => {
    const cards = valueCards(group.values);
    const capped = cards.slice(0, REVIEW_CAP);
    // A value picked on the document beyond the cap still gets its card.
    const picked = cards.find((vs) => vs.some((x) => x.id === selectedId));
    if (picked && !capped.includes(picked)) capped.push(picked);
    return { ...group, cards, capped, hidden: Math.max(cards.length - capped.length, 0) };
  });
  const listed = groups.flatMap((g) => g.capped);

  // Opening the page on a document (in the app, or from a link or a reload) brings the selected
  // card into view once. Without this, the card could sit below other documents' cards, out of sight.
  const scrolledFor = useRef<string | null>(null);
  useEffect(() => {
    const opening = `${initialDocumentId ?? ""}|${initialValueId ?? ""}`;
    if (!selectedId || scrolledFor.current === opening) return;
    scrolledFor.current = opening;
    const id = typeof CSS !== "undefined" && typeof CSS.escape === "function" ? CSS.escape(selectedId) : selectedId;
    const frame = window.requestAnimationFrame(() => {
      valuesPane.current?.querySelector<HTMLElement>(`[data-value-id="${id}"]`)?.scrollIntoView?.({ block: "center" });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [selectedId, initialDocumentId, initialValueId]);

  // The selected value's document, drawn with its values marked (the demo's drawing, or the
  // uploaded file's pages or content). Whenever it is drawn, the key above the cards says what
  // its marks mean and how many values were read.
  const onFacts = tab === "facts";
  const realPage =
    selected && renderPage
      ? renderPage(selected.documentId, onFacts && facts ? facts.span : selected.span ?? null, selectByBox, [...pageMarks(items, selected.documentId), ...(facts?.marks ?? [])], {
          selectedId: selected.id,
          ...(onFacts && facts
            ? { openPage: facts.page, selectedMarkIds: facts.selectedMarkIds, pageNote: facts.pageNote, viewerKey: facts.viewerKey }
            : {}),
          onPickAmong: selectAmong,
          onAddValue: !selected.withdrawn ? (entry) => addValue(selected, entry) : undefined,
          fields: addableFields(items, selected.documentId, selected.recordIndex ?? null),
          highlighting,
          onHighlightingChange: (on) => setHighlightDoc(on ? selected.documentId : null),
        })
      : null;
  const keyed = Boolean(selected && realPage);

  /** ↑ and ↓ move through the cards; the document follows. */
  function onListKey(e: KeyboardEvent<HTMLDivElement>) {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    if ((e.target as HTMLElement).closest("input, textarea, select")) return;
    e.preventDefault();
    const at = listed.findIndex((vs) => vs.some((x) => x.id === selectedId));
    const next = listed[Math.max(0, Math.min(listed.length - 1, at + (e.key === "ArrowDown" ? 1 : -1)))];
    if (!next) return;
    setSelectedId(next[0].id);
    window.requestAnimationFrame(() => {
      const card = valuesPane.current?.querySelector<HTMLElement>(`[data-value-id="${CSS.escape(next[0].id)}"]`);
      card?.scrollIntoView?.({ block: "nearest" });
      card?.focus({ preventScroll: true });
    });
  }

  // A document with no values (a summary document is not value-extracted) is still a document:
  // draw it whole, with a note on why there is nothing to review.
  if (initialDocumentId && !docHasValues(items)) {
    const stillReading =
      typeItem !== undefined &&
      (typeItem.reading !== undefined || ["not_ingested", "ingested"].includes(typeItem.processingState));
    const viewer = stillReading || !renderPage ? null : renderPage(initialDocumentId, null, undefined, [], undefined);
    const summary = inSummaryBlock ?? isSummaryDocument(typeItem);
    if (stillReading || viewer || summary || items.length === 0) {
      return (
        <section className="s1-content s1-xr">
          <button className="s1-linklike s1-backlink" type="button" onClick={onBack}>
            ‹ Back to {backLabel}
          </button>
          {unreadDocument ? <h2>{unreadDocument}</h2> : null}
          {stillReading ? (
            <p className="s1-xr-unread" role="status">
              This document is still being read. It will open here when it is ready.
            </p>
          ) : summary ? (
            <p className="s1-xr-unread" role="status">
              Company-prepared summary document. Its facts are read in Methodology review, not here.{" "}
              {onOpenMethodology ? (
                <button className="s1-button s1-button--compact" type="button" onClick={onOpenMethodology}>
                  Open Methodology review
                </button>
              ) : null}
            </p>
          ) : (
            <p className="s1-xr-unread" role="status">
              No values were read from this document. You can set its document type or move it from {backLabel}.
            </p>
          )}
          {stillReading ? <div className="s1-ws-empty" aria-busy="true">Loading document…</div> : viewer}
        </section>
      );
    }
  }

  if (items.length === 0) {
    return (
      <section className="s1-content s1-xr">
        <button className="s1-linklike s1-backlink" type="button" onClick={onBack}>
          ‹ Back to {backLabel}
        </button>
        <div className="s1-ws-empty">No values to review yet.</div>
      </section>
    );
  }

  return (
    <section className="s1-content s1-xr">
      <div className={`s1-xr-grid${panes.list ? " s1-xr-grid--list-folded" : ""}${panes.panel ? " s1-xr-grid--panel-folded" : ""}`}>
        {/* Navigator */}
        <aside className="s1-xr-nav" aria-label="Navigator">
          <div className="s1-xr-pane-bar">
            <button className="s1-linklike s1-backlink s1-xr-back" type="button" onClick={onBack}>
              ‹ Back to {backLabel}
            </button>
            <PaneToggle side="list" folded={false} onToggle={() => togglePane("list")} />
          </div>
          {tree.map((root) => (
            <div key={root.key} className="s1-xr-navgroup">
              <button
                className={`s1-xr-node s1-xr-node--root${root.toReview === 0 ? " is-dim" : ""}${nodeKey === root.key ? " is-on" : ""}`}
                type="button"
                onClick={() => {
                  setExpanded((s) => {
                    const next = new Set(s);
                    if (next.has(root.key)) next.delete(root.key);
                    else next.add(root.key);
                    return next;
                  });
                  selectNode(root.key);
                }}
              >
                <span className="s1-xr-caret">{expanded.has(root.key) ? "▾" : "▸"}</span>
                <span className="s1-xr-node__label">{root.label}</span>
                <span className="s1-xr-node__count">{root.toReview === 0 ? "✓" : root.toReview}</span>
              </button>
              {expanded.has(root.key)
                ? root.children.map((child) => (
                    <button
                      key={child.key}
                      className={`s1-xr-node s1-xr-node--child${child.toReview === 0 ? " is-dim" : ""}${nodeKey === child.key ? " is-on" : ""}`}
                      type="button"
                      onClick={() => selectNode(child.key)}
                    >
                      <span className="s1-xr-node__label">{child.label}</span>
                      <span className="s1-xr-node__count">{child.toReview === 0 ? "✓" : child.toReview}</span>
                    </button>
                  ))
                : null}
            </div>
          ))}
        </aside>
        {panes.list ? (
          <div className="s1-xr-edge s1-xr-edge--list">
            <PaneToggle side="list" folded onToggle={() => togglePane("list")} />
            <button className="s1-linklike s1-xr-edge__back" type="button" aria-label={`Back to ${backLabel}`} onClick={onBack}>
              ‹
            </button>
          </div>
        ) : null}

        {/* Values */}
        <div className="s1-xr-values" ref={valuesPane} tabIndex={-1} onKeyDown={onListKey}>
          {facts && tab === "facts" ? (
            <div className="s1-xr-pane-bar s1-xr-pane-bar--end">
              <PaneToggle side="panel" folded={false} onToggle={() => togglePane("panel")} />
            </div>
          ) : null}
          {facts ? (
            <div className="s1-xr-tabs s1-ws-factabs s1-ws-factabs--seg" role="tablist" aria-label="What was read from this document">
              {(["values", "facts"] as const).map((key) => (
                <button
                  key={key}
                  type="button"
                  role="tab"
                  id={`s1-xr-tab-${key}`}
                  aria-selected={tab === key}
                  className={`s1-ws-factab${tab === key ? " is-on" : ""}`}
                  onClick={() => setTab(key)}
                >
                  {key === "values" ? "Reported figures" : "Methodology facts"}
                  {key === "facts" && facts.count ? <span className="s1-ws-factab__n">{facts.count}</span> : null}
                </button>
              ))}
            </div>
          ) : null}
          {facts && tab === "facts" ? (
            <div className="s1-xr-facts" role="tabpanel" aria-labelledby="s1-xr-tab-facts">
              {facts.panel}
            </div>
          ) : (
            <>
          <div className="s1-xr-vhead">
            <div className="s1-xr-vhead__top">
              <div className="s1-xr-vhead__title">
                <span className="s1-xr-vhead__context">Reviewing</span>
                <h2>{nodeHeaderLabel(nodeKey, engagement)}</h2>
              </div>
              <div className="s1-xr-vhead__tools">
                {selected ?? nodeValues[0] ? (
                  <button className="s1-button s1-button--pri s1-button--compact" type="button" aria-expanded={adding} onClick={() => setAdding((v) => !v)}>
                    <Plus aria-hidden /> Add a value
                  </button>
                ) : null}
                <PaneToggle side="panel" folded={false} onToggle={() => togglePane("panel")} />
              </div>
            </div>
            {typeItem ? <AiTypeNote item={typeItem} /> : null}
            {typeItem?.facilitySuggestion && onPlaceOnFacility ? (
              <FacilitySuggestion
                item={typeItem}
                facilities={engagement.facilities.filter((f) => f.name.trim())}
                onPlace={(facilityId) => onPlaceOnFacility(typeItem.documentId, facilityId)}
              />
            ) : null}
            <div className="s1-xr-filters" role="group" aria-label="Show cards by review state">
              {(["to_review", "accepted", "corrected", "requested", "rejected"] as ValueReviewState[]).map((k) => (
                <button
                  key={k}
                  className={`s1-xr-filter s1-xr-filter--${k}${filter === k ? " is-on" : ""}`}
                  type="button"
                  aria-pressed={filter === k}
                  data-empty={counts[k] === 0}
                  onClick={() => setFilter((cur) => (cur === k ? null : k))}
                >
                  <span className="s1-xr-filter__n">{counts[k]}</span>
                  <span className={`s1-xr-filter__label s1-dd-key s1-dd-key--${k}`}>{filterLabel(k)}</span>
                </button>
              ))}
            </div>
            {selected && keyed ? (
              <DocumentKey
                values={items.filter((x) => x.documentId === selected.documentId && !x.withdrawn)}
                highlight={
                  canHighlight
                    ? { on: highlighting, toggle: () => setHighlightDoc(highlighting ? null : selected.documentId) }
                    : undefined
                }
              />
            ) : null}
          </div>

          {unreadDocument && !selectedId ? (
            <p className="s1-xr-unread" role="status">
              No values were read from <strong>{unreadDocument}</strong>. The cards below are the other documents here.
            </p>
          ) : null}

          {adding && (selected ?? nodeValues[0]) ? (
            <AddValueForm
              fields={onPersistAdd ? addableFields(items, (selected ?? nodeValues[0]).documentId, (selected ?? nodeValues[0]).recordIndex ?? null) : undefined}
              base={(selected ?? nodeValues[0]) as ReviewValue}
              suggestions={[...new Set(items.filter((x) => x.documentType === (selected ?? nodeValues[0])?.documentType).map((x) => x.whatItIs))]}
              onCancel={() => setAdding(false)}
              onAdd={(entry) => addValue((selected ?? nodeValues[0]) as ReviewValue, entry)}
            />
          ) : null}

          {filtered.length === 0 ? (
            <div className="s1-ws-empty">
              No values match {pageFilter !== null ? `page ${pageFilter}` : filterLabel(filter ?? "to_review")}.
            </div>
          ) : (
            groups.map(({ cards, capped, hidden, ...group }) => {
              return (
                <div key={group.key} className="s1-xr-group">
                  <div className="s1-xr-doc">
                    <span className="s1-xr-doc__fn">{group.filename}</span>
                    <span className="s1-muted">{readablePeriod(group.period)}</span>
                    {group.values.length > REVIEW_CAP ? (
                      <span className="s1-muted"> · {group.values.length} values from one file</span>
                    ) : null}
                    {(() => {
                      const docId = group.values[0]?.documentId;
                      if (!docId) return null;
                      // The counts come from the server's preview (supporting-documents.md, accept-all).
                      const state = previews[docId];
                      if (!state) return null;
                      if (state.kind === "blocked") {
                        return (
                          <span className="s1-xr-acceptall">
                            {state.code === "document_processing" ? (
                              <button className="s1-button s1-button--compact" type="button" disabled>
                                Accept all
                              </button>
                            ) : null}
                            <span className="s1-muted s1-xr-skipnote">{BLOCKED[state.code]}</span>
                          </span>
                        );
                      }
                      if (state.kind === "failed") {
                        return (
                          <span className="s1-xr-acceptall">
                            <span className="s1-muted s1-xr-skipnote">{ACCEPT_ALL.failed}</span>
                            <button className="s1-linklike" type="button" onClick={() => void loadPreview(docId)}>
                              Try again
                            </button>
                          </span>
                        );
                      }
                      const { preview } = state;
                      const { count, look, lookCount, lookReasons, lookAiReads } = previewCards(docId, preview);
                      if (!count && !lookCount) return null;
                      return (
                        <span className="s1-xr-acceptall">
                          {count ? (
                            <button
                              className="s1-button s1-button--compact"
                              type="button"
                              disabled={running !== null}
                              onClick={(e) => {
                                acceptAllReturn.current = e.currentTarget;
                                setChangedNote(null);
                                setConfirmAll(docId);
                              }}
                            >
                              {`Accept all (${count})`}
                            </button>
                          ) : null}
                          {lookCount ? (
                            <button
                              className="s1-linklike s1-xr-acceptall__look"
                              type="button"
                              onClick={() => (look[0] ? focusValue(look[0][0]) : undefined)}
                            >
                              {lookCount} {lookCount === 1 ? "value needs" : "values need"} a look first
                            </button>
                          ) : null}
                          {lookCount ? <span className="s1-muted s1-xr-skipnote">{leftFor(lookReasons, look.flat(), lookAiReads)}</span> : null}
                          {state.busy ? (
                            <span className="s1-muted s1-xr-skipnote">
                              {ACCEPT_ALL.busy}{" "}
                              <button className="s1-linklike" type="button" onClick={() => void runAcceptAll(docId, preview.would_accept)}>
                                Try again
                              </button>
                            </span>
                          ) : null}
                        </span>
                      );
                    })()}
                  </div>
                  {(() => {
                    const docId = group.values[0]?.documentId;
                    const pages = [...new Set(nodeValues.filter((x) => x.documentId === docId).map((x) => x.page))].sort((a, b) => a - b);
                    if (pages.length < 2) return null;
                    return (
                      <div className="s1-xr-pages" role="group" aria-label="Values by page">
                        <button
                          className={`s1-ws-factab${pageFilter === null ? " is-on" : ""}`}
                          type="button"
                          aria-pressed={pageFilter === null}
                          onClick={() => setPageFilter(null)}
                        >
                          All pages
                        </button>
                        {pages.map((n) => (
                          <button
                            key={n}
                            className={`s1-ws-factab${pageFilter === n ? " is-on" : ""}`}
                            type="button"
                            aria-pressed={pageFilter === n}
                            onClick={() => {
                              setPageFilter(n);
                              const first = nodeValues.find((x) => x.documentId === docId && x.page === n);
                              if (first) setSelectedId(first.id);
                            }}
                          >
                            p.{n} <span>{nodeValues.filter((x) => x.documentId === docId && x.page === n).length}</span>
                          </button>
                        ))}
                      </div>
                    );
                  })()}
                  {capped.map((vs) => (
                    <ValueCard
                      key={vs[0].id}
                      vs={vs}
                      request={linkedAsk(vs, asks)}
                      askById={askById}
                      selected={vs.some((x) => x.id === selectedId)}
                      onSelect={() => {
                        if (!vs.some((x) => x.id === selectedId)) selectValue(vs[0]);
                      }}
                      onAccept={() => accept(vs)}
                      onCorrect={(next, reason) => correct(vs, next, reason)}
                      onRemoveAdded={onPersistRemoveAdded && vs[0].addedDecisionId ? () => removeAdded(vs[0]) : undefined}
                      quantities={twoQuantities(items, vs[0])}
                      onReject={(reason) => reject(vs, reason)}
                      busy={vs.some((x) => saving.has(x.id))}
                      onAddToRequests={() => openAddToRequests(vs)}
                    />
                  ))}
                  {hidden > 0 ? (
                    <div className="s1-xr-more">
                      Showing {capped.length} of {cards.length}. Pick any highlighted figure on the document to open its value.
                    </div>
                  ) : null}
                </div>
              );
            })
          )}
            </>
          )}
        </div>

        {panes.panel ? (
          <div className="s1-xr-edge s1-xr-edge--panel">
            <PaneToggle side="panel" folded onToggle={() => togglePane("panel")} />
          </div>
        ) : null}

        {/* Source */}
        <aside className="s1-xr-source" aria-label="Source">
          <SourcePane value={selected} realPage={realPage} />
        </aside>
      </div>

      {(() => {
        const state = confirmAll ? previews[confirmAll] : undefined;
        if (!confirmAll || state?.kind !== "ready") return null;
        const { preview } = state;
        const cards = previewCards(confirmAll, preview);
        return (
          <AcceptAllDialog
            fileName={items.find((x) => x.documentId === confirmAll)?.filename ?? "this document"}
            count={cards.count}
            listed={cards.take}
            needLook={cards.lookCount}
            changed={changedNote}
            returnFocusTo={acceptAllReturn}
            onCancel={() => {
              setConfirmAll(null);
              setChangedNote(null);
            }}
            onConfirm={() => {
              acceptAllReturn.current = valuesPane.current;
              const documentId = confirmAll;
              setConfirmAll(null);
              setChangedNote(null);
              void runAcceptAll(documentId, preview.would_accept);
            }}
          />
        );
      })()}

      {modalTarget ? (
        <AddToRequestsModal
          target={modalTarget}
          engagement={engagement}
          onCancel={() => setModalTarget(null)}
          onAdd={submitAsk}
          serverRecordsActor={serverRecordsActor}
        />
      ) : null}

      {toast}
    </section>
  );
}

/* ============================ add a missed value ============================ */

function AddValueForm({
  base,
  suggestions,
  fields,
  onCancel,
  onAdd,
}: {
  base: ReviewValue;
  suggestions: string[];
  /** Live: the fields of the document's type to choose from, in place of a free name and a page. */
  fields?: { fieldName: string; label: string; hasValue?: boolean }[];
  onCancel: () => void;
  onAdd: (entry: AddedEntry) => Promise<void> | void;
}) {
  const [whatItIs, setWhatItIs] = useState("");
  const [fieldName, setFieldName] = useState(fields?.[0]?.fieldName ?? "");
  const [newRecord, setNewRecord] = useState(false);
  const [value, setValue] = useState("");
  const [note, setNote] = useState("");
  const [unit, setUnit] = useState(base.unit);
  const [page, setPage] = useState(base.page);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  // A highlight that replaces a value the field already has needs a reason (the server refuses without one).
  const replaces = Boolean(fields && !newRecord && fields.find((f) => f.fieldName === fieldName)?.hasValue);
  const ready = fields
    ? fieldName && value.trim() && (!replaces || note.trim())
    : whatItIs.trim() && value.trim() && page >= 1 && page <= base.pageCount;
  const submit = () => {
    if (!ready || busy) return;
    const label = fields ? fields.find((f) => f.fieldName === fieldName)?.label ?? fieldName : whatItIs.trim();
    const entry: AddedEntry = fields
      ? { whatItIs: label, value: value.trim(), unit: unit.trim(), page, fieldName, newRecord, place: null, ...(note.trim() ? { note: note.trim() } : {}) }
      : { whatItIs: label, value: value.trim(), unit: unit.trim(), page };
    setProblem(null);
    // The demo answers at once; live, the form waits for the server and says why when it refuses.
    const answer = onAdd(entry);
    if (!answer) return;
    setBusy(true);
    answer
      .catch((error: unknown) => setProblem(error instanceof Error ? error.message : "The value wasn't saved."))
      .finally(() => setBusy(false));
  };
  return (
    <form
      className="s1-xr-addform"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <div className="s1-xr-addform__title">
        A value the reading missed on <strong>{base.filename}</strong>
      </div>
      {fields ? (
        <>
          <div className="s1-xr-addform__what">
            <span id="addvalue-what">What it is</span>
            <Dropdown value={fieldName} onChange={setFieldName} options={fields.map((f) => ({ value: f.fieldName, label: f.label }))} labelId="addvalue-what" />
          </div>
          <div>
            <span id="addvalue-record">Record</span>
            <Dropdown
              value={newRecord ? "new" : "this"}
              onChange={(v) => setNewRecord(v === "new")}
              options={[
                { value: "this", label: "This record" },
                { value: "new", label: "A new record" },
              ]}
              labelId="addvalue-record"
            />
          </div>
        </>
      ) : (
        <label className="s1-xr-addform__what">
          <span>What it is</span>
          <div className="s1-xr-addform__what-wrap">
            <input className="s1-input" list="s1-xr-addform-suggestions" value={whatItIs} autoFocus onChange={(e) => setWhatItIs(e.target.value)} placeholder="e.g. Peak demand" />
            <IconChevronDown size={16} aria-hidden />
          </div>
          <datalist id="s1-xr-addform-suggestions">
            {suggestions.map((s) => (
              <option key={s} value={s} />
            ))}
          </datalist>
        </label>
      )}
      <label>
        <span>Value</span>
        <input className="s1-input" value={value} inputMode="decimal" onChange={(e) => setValue(e.target.value)} />
      </label>
      <label>
        <span>Unit</span>
        <input className="s1-input" value={unit} onChange={(e) => setUnit(e.target.value)} />
      </label>
      {fields ? (
        <label>
          <span>Reason{replaces ? "" : " (optional)"}</span>
          <input className="s1-input" value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} />
        </label>
      ) : null}
      {fields ? null : (
        <label>
          <span>Page</span>
          <input className="s1-input" type="number" min={1} max={base.pageCount} value={page} onChange={(e) => setPage(Number(e.target.value))} />
        </label>
      )}
      {problem ? (
        <p className="s1-field-error" role="alert">
          {problem}
        </p>
      ) : null}
      <div className="s1-xr-addform__actions">
        <span className="s1-xr-addform__note">
          <IconInfo size={14} aria-hidden />
          Recorded as keyed by you; it counts as reviewed.
        </span>
        <button className="s1-linklike" type="button" onClick={onCancel}>
          Cancel
        </button>
        <button className="s1-button s1-button--pri s1-button--compact" type="submit" disabled={!ready || busy}>
          Add value
        </button>
      </div>
    </form>
  );
}

/** The fields of a document's type a value can be added as: those the document's values already name, once each. */
export function addableFields(items: ReviewValue[], documentId: string, recordIndex: number | null = null): { fieldName: string; label: string; hasValue: boolean }[] {
  const seen = new Map<string, string>();
  for (const v of items) if (v.documentId === documentId && v.methodologyFieldId && !seen.has(v.methodologyFieldId)) seen.set(v.methodologyFieldId, v.whatItIs);
  // `hasValue`: the selected record already holds a value for it (not a "not found" card), so adding one replaces it.
  const has = (field: string) =>
    items.some((v) => v.documentId === documentId && v.methodologyFieldId === field && (v.recordIndex ?? null) === recordIndex && !v.missing && v.value !== "" && v.value !== "not found");
  return [...seen].map(([fieldName, label]) => ({ fieldName, label, hasValue: has(fieldName) }));
}

/* ============================ the document's key ============================ */

/** Pinned above the cards: how many values were read (and not found), and the switch to highlight a figure the
 *  reading missed. The colours on the document are the swatches on the state counts above it. */
function DocumentKey({ values, highlight }: { values: ReviewValue[]; highlight?: { on: boolean; toggle: () => void } }) {
  const missing = values.filter((v) => v.missing || v.value === "not found").length;
  const read = valueCards(values.filter((v) => !(v.missing || v.value === "not found"))).length;
  return (
    <div className="s1-xr-key" role="group" aria-label="Highlights on the document">
      <div className="s1-xr-key__top">
        <span className="s1-xr-key__count">
          <strong>{read}</strong> {read === 1 ? "value" : "values"} read
          {missing ? (
            <>
              {" · "}
              <span className="s1-dd-key s1-dd-key--missing">
                <strong className="s1-dd-legend__miss">{missing} not found</strong>
              </span>
            </>
          ) : null}
        </span>
        {highlight ? (
          <button
            className={`s1-dd-pick s1-xr-key__pick${highlight.on ? " is-on" : ""}`}
            type="button"
            aria-pressed={highlight.on}
            onClick={highlight.toggle}
          >
            <Highlighter aria-hidden /> {highlight.on ? "Done extracting" : "Extract"}
          </button>
        ) : null}
      </div>
    </div>
  );
}

/* =============================== value card =============================== */

function ValueCard({
  vs,
  request,
  askById,
  selected,
  onSelect,
  onAccept,
  onCorrect,
  onRemoveAdded,
  quantities,
  onReject,
  busy,
  onAddToRequests,
}: {
  /** One reading: the values it feeds (two when location- and market-based share it). */
  vs: ReviewValue[];
  /** The ask the reading was added to, if any (the latest one). */
  request: Ask | null;
  askById: Map<string, Ask>;
  selected: boolean;
  onSelect: () => void;
  onAccept: () => void;
  /** Resolves to the server's refusal of the reason, or null when saved (or not saved to a server). */
  onCorrect: (next: { value: string; unit: string }, reason: string) => Promise<string | null>;
  /** A value added by hand: takes it back. */
  onRemoveAdded?: () => void;
  /** E7: the bill's two quantities, when this card is the choice between them (`quantity_basis`). */
  quantities?: { primary: string; alternate: string };
  /** Rejects the reading with the reason the reviewer gave. */
  onReject: (reason: string) => void;
  /** A decision on this reading is still being saved: no other decision until it is. */
  busy: boolean;
  onAddToRequests: () => void;
}) {
  const v = vs[0];
  const done = v.reviewState !== "to_review";
  const stateLabel = valueStateLabel(v.reviewState, request);
  const [editing, setEditing] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const rejectButton = useRef<HTMLButtonElement>(null);
  const refocusReject = useRef(false);
  // Closing the reason box (Escape, Cancel) puts focus back on the button that opened it.
  useEffect(() => {
    if (rejecting || !refocusReject.current) return;
    refocusReject.current = false;
    rejectButton.current?.focus();
  }, [rejecting]);
  const closeReject = () => {
    refocusReject.current = true;
    setRejecting(false);
  };
  const [draftValue, setDraftValue] = useState(v.value);
  const [draftUnit, setDraftUnit] = useState(v.unit);
  const [draftReason, setDraftReason] = useState("");
  const [reasonError, setReasonError] = useState<string | null>(null);
  // A value the reading missed keeps the reason optional; replacing one that is there needs it.
  const hasValue = !v.missing && v.value !== "" && v.value !== "not found";
  const startRejecting = () => {
    setEditing(false);
    setReason("");
    setRejecting(true);
  };
  const startEditing = () => {
    setRejecting(false);
    setDraftValue(v.value);
    setDraftUnit(v.unit);
    setDraftReason("");
    setReasonError(null);
    setEditing(true);
  };
  const changed = draftValue.trim() !== v.value || draftUnit.trim() !== v.unit;
  return (
    <article
      data-value-id={v.id}
      className={`s1-xr-card${selected ? " is-sel" : ""} s1-xr-card--${v.reviewState}${v.withdrawn ? " s1-xr-card--withdrawn" : ""}`}
      onClick={onSelect}
      tabIndex={0}
      aria-current={selected}
      onKeyDown={(e) => {
        if (e.key === "Enter" && e.target === e.currentTarget) onSelect();
      }}
    >
      <div className="s1-xr-card__top">
        <span className="s1-xr-what">{v.whatItIs}</span>
        <span className="s1-xr-period">{readablePeriod(v.period)}</span>
        {done ? <span className={`s1-xr-badge s1-xr-badge--${v.reviewState}`}>{stateLabel}</span> : null}
      </div>
      <div className="s1-xr-card__value">
        {v.missing && v.reviewState === "to_review" ? (
          <span className="s1-xr-missing">Not found on the document</span>
        ) : (
          <>
            <span className="s1-xr-val">{shown(v).value}</span>
            {shown(v).unit ? <span className="s1-xr-unit">{shown(v).unit}</span> : null}
            {v.asPrinted?.converted ? (
              <span className="s1-xr-conv">
                = {v.value}
                {v.unit ? ` ${v.unit}` : ""}, used in the calculation
              </span>
            ) : null}
          </>
        )}
        {v.reviewState === "corrected" ? (
          <span className={`s1-xr-was${v.originalValue ? "" : " s1-xr-was--keyed"}`}>
            {v.originalValue ? `was ${v.originalValue}` : "entered by the reviewer"}
          </span>
        ) : null}
      </div>
      {quantities ? (
        <div className="s1-xr-qty" onClick={(e) => e.stopPropagation()}>
          {v.warnings?.includes("two_quantities") ? <span className="s1-muted">{TWO_QUANTITIES}</span> : null}
          <div className="s1-ws-factabs" role="group" aria-label="Quantity to count">
            {(["primary", "alternate"] as const).map((basis) => (
              <button
                key={basis}
                type="button"
                className={`s1-ws-factab${v.value === basis ? " is-on" : ""}`}
                aria-pressed={v.value === basis}
                disabled={busy || v.withdrawn || v.value === basis}
                onClick={() => void onCorrect({ value: basis, unit: v.unit }, "")}
              >
                {quantities[basis]}
              </button>
            ))}
          </div>
        </div>
      ) : null}
      <div className="s1-xr-prov">{cardProvenance(v, request)}</div>
      {v.reviewState === "rejected" ? <div className="s1-muted s1-xr-reread">{REJECT.notUsed}</div> : null}
      <EstimatedReadNote value={v} />
      <AiValueNote value={v} />
      <RereadNote value={v} />
      <div className="s1-xr-card__scopes">
        {scopeChips(vs).map((chip) => (
          <span key={chip.label} className={`s1-xr-scope s1-xr-scope--${chip.scope}`}>
            {chip.label}
          </span>
        ))}
      </div>

      {/* The selected card opens: where it came from, its record, and what to do. */}
      {selected || editing || rejecting ? (
        <div className="s1-xr-card__more">
          <div className="s1-xr-record">
            {v.record.map((r, i) => (
              <div key={i} className={`s1-xr-rec s1-xr-rec--${r.kind}`}>
                {r.kind === "machine" ? (
                  <span className="s1-xr-rec__mk" aria-hidden />
                ) : (
                  <span className="s1-xr-rec__who" title={r.actor}>
                    {initials(r.actor)}
                  </span>
                )}
                <span className="s1-xr-rec__act">
                  {r.kind === "machine" ? `${v.ai?.suggested ? AI_VALUE.readBy : "System read"} · ${v.documentType}, page ${v.page}` : `${r.actor} · ${recordAction(r, askById)}`}
                </span>
                {r.reason ? <span className="s1-muted"> · {r.reason}</span> : null}
                <span className="s1-muted s1-xr-rec__at">{formatTime(r.at)}</span>
              </div>
            ))}
          </div>

        <div className="s1-xr-actions" onClick={(e) => e.stopPropagation()}>
          {v.withdrawn ? (
            <span className="s1-reason">{v.withdrawnReason ?? "Document withdrawn; actions disabled."}</span>
          ) : editing ? (
            <form
              className="s1-xr-edit"
              onSubmit={(e) => {
                e.preventDefault();
                if (!draftValue.trim() || !changed || (hasValue && !draftReason.trim())) return;
                setReasonError(null);
                void onCorrect({ value: draftValue.trim(), unit: draftUnit.trim() }, draftReason).then((refusal) => {
                  if (!refusal) return;
                  setReasonError(correctionReasonError(refusal));
                  setEditing(true);
                });
                setEditing(false);
              }}
            >
              <label className="s1-xr-edit__field">
                <span>Value</span>
                <input className="s1-input" autoFocus value={draftValue} onChange={(e) => setDraftValue(e.target.value)} />
              </label>
              <label className="s1-xr-edit__field s1-xr-edit__field--unit">
                <span>Unit</span>
                <input className="s1-input" value={draftUnit} onChange={(e) => setDraftUnit(e.target.value)} />
              </label>
              <label className="s1-xr-edit__field s1-xr-edit__field--reason">
                <span>Reason</span>
                <input
                  className="s1-input"
                  value={draftReason}
                  maxLength={MAX_CORRECTION_REASON}
                  required={hasValue}
                  aria-invalid={reasonError ? true : undefined}
                  onChange={(e) => {
                    setDraftReason(e.target.value.slice(0, MAX_CORRECTION_REASON));
                    setReasonError(null);
                  }}
                />
                {reasonError ? (
                  <span className="s1-field-error" role="alert">
                    {reasonError}
                  </span>
                ) : null}
              </label>
              <div className="s1-xr-edit__actions">
                <button className="s1-button s1-button--pri" type="submit" disabled={!draftValue.trim() || !changed || (hasValue && !draftReason.trim())}>
                  Save correction
                </button>
                <button className="s1-button" type="button" onClick={() => setEditing(false)}>
                  Cancel
                </button>
              </div>
            </form>
          ) : rejecting ? (
            <form
              className="s1-xr-edit"
              onKeyDown={(e) => {
                if (e.key !== "Escape") return;
                e.stopPropagation();
                closeReject();
              }}
              onSubmit={(e) => {
                e.preventDefault();
                const text = reason.trim();
                if (!text || busy) return;
                onReject(text);
                setRejecting(false);
              }}
            >
              <label className="s1-xr-edit__field s1-xr-edit__field--reason">
                <span>{REJECT.prompt}</span>
                <input className="s1-input" autoFocus value={reason} maxLength={MAX_REJECT_REASON} onChange={(e) => setReason(e.target.value.slice(0, MAX_REJECT_REASON))} />
              </label>
              <div className="s1-xr-edit__actions">
                <button className="s1-button s1-button--pri" type="submit" disabled={!reason.trim() || busy}>
                  {REJECT.confirm}
                </button>
                <button className="s1-button" type="button" onClick={closeReject}>
                  Cancel
                </button>
              </div>
            </form>
          ) : v.reviewState === "rejected" ? (
            // Put back: a rejected value is accepted or corrected like one still to review.
            <>
              <span className="s1-muted">{stateLabel}</span>
              <button className="s1-button s1-button--pri" type="button" disabled={busy} onClick={onAccept}>
                Accept
              </button>
              <button className="s1-button" type="button" disabled={busy} onClick={startEditing}>
                Correct
              </button>
            </>
          ) : done ? (
            <>
              <span className="s1-muted">{stateLabel}</span>
              <button className="s1-linklike s1-xr-recorrect" type="button" disabled={busy} onClick={startEditing}>
                Correct
              </button>
              {onRemoveAdded ? (
                <button className="s1-linklike" type="button" disabled={busy} onClick={onRemoveAdded}>
                  Remove
                </button>
              ) : null}
            </>
          ) : v.missing ? (
            <>
              <button className="s1-button s1-button--pri" type="button" onClick={startEditing}>
                Enter value
              </button>
              <button className="s1-button" type="button" onClick={onAddToRequests}>
                Request
              </button>
            </>
          ) : (
            <>
              <button className="s1-button s1-button--pri" type="button" disabled={busy} onClick={onAccept}>
                Accept
              </button>
              <button className="s1-button" type="button" disabled={busy} onClick={startEditing}>
                Correct
              </button>
              <button className="s1-button" type="button" disabled={busy} onClick={onAddToRequests}>
                Request
              </button>
              <button ref={rejectButton} className="s1-button" type="button" disabled={busy} onClick={startRejecting}>
                {REJECT.button}
              </button>
            </>
          )}
          </div>
        </div>
      ) : null}
    </article>
  );
}

/* =============================== source pane =============================== */

/** A value as its card shows it: as the document prints it, when the backend says how. */
function shown(v: ReviewValue): { value: string; unit: string } {
  return v.asPrinted ?? { value: v.value, unit: v.unit };
}

/** E7: for the card that chooses between a bill's two quantities (`quantity_basis`), the two as the record prints them. */
export function twoQuantities(items: ReviewValue[], value: ReviewValue): { primary: string; alternate: string } | undefined {
  if (value.methodologyFieldId !== "quantity_basis") return undefined;
  const sibling = (field: string) =>
    items.find((x) => x.documentId === value.documentId && (x.recordIndex ?? null) === (value.recordIndex ?? null) && x.methodologyFieldId === field);
  const first = sibling("activity_quantity");
  const second = sibling("alternate_quantity");
  if (!first || !second) return undefined;
  const text = (v: ReviewValue) => `${shown(v).value}${shown(v).unit ? ` ${shown(v).unit}` : ""}`;
  return { primary: text(first), alternate: text(second) };
}

/** Every value of a document that has a position on a page, to draw as clickable boxes. */
function pageMarks(items: ReviewValue[], documentId: string): PageMark[] {
  return items
    .filter((v) => v.documentId === documentId && (v.span || v.anchor) && !v.missing && !v.withdrawn)
    .map((v) => ({ id: v.id, span: v.span ?? null, anchor: v.anchor ?? null, rawText: v.rawText ?? null,
      label: `${v.whatItIs}: ${shown(v).value}${shown(v).unit ? ` ${shown(v).unit}` : ""}`, reviewState: v.reviewState }));
}

/** What a content view (workbook, CSV, Word) needs to select values from the file. */
/** One Accept all run's id, written on each value it accepts. */
const newBatchId = () => `accept-all-${Date.now().toString(36)}`;

/** A document's Accept all as the server last answered: its preview, or why it isn't offered. */
type PreviewState =
  | { kind: "ready"; preview: AcceptAllPreview; busy?: boolean }
  | { kind: "blocked"; code: string }
  | { kind: "failed" };

/** Refusals that mean Accept all isn't offered on the document, with the line that says why. */
const BLOCKED: Record<string, string> = {
  document_processing: ACCEPT_ALL.processing,
  document_set_aside: ACCEPT_ALL.document_set_aside,
  reference_document: ACCEPT_ALL.reference_document,
  engagement_archived: ACCEPT_ALL.engagement_archived,
};

/** How long Accept all waits before its one retry after `busy_try_again`. */
const BUSY_PAUSE_MS = 800;

const valuesWord = (n: number) => `${n} ${n === 1 ? "value" : "values"}`;

/** "Left for you: 2 with a warning (unit unclear), 1 suggested by Sustentra's AI.": the preview's reasons, with the
 *  reading's own warning words beside "with a warning". */
function leftFor(reasons: string[], values: ReviewValue[], aiReads: (string | null)[] = []): string {
  const counts = new Map<string, number>();
  const aiParts: string[] = [];
  reasons.forEach((reason, i) => {
    // A value the two readers read differently is named one by one, with what the other reader read.
    if (reason === "ai_disagrees") aiParts.push(aiReads[i] ?? ACCEPT_ALL.aiDisagrees(null));
    else counts.set(reason, (counts.get(reason) ?? 0) + 1);
  });
  const words = warningWords(values.flatMap((v) => v.warnings ?? []));
  const parts = [...counts].map(([reason, n]) => {
    const said = `${n} ${ACCEPT_ALL.reasons[reason] ?? reason}`;
    return reason === "flagged" && words.length ? `${said} (${words.join(", ")})` : said;
  });
  return ACCEPT_ALL.left([...parts, ...aiParts]);
}

/** "Accept N values?": what Accept all takes and what it leaves, from the server's preview. */
function AcceptAllDialog({
  fileName,
  count,
  listed: cards,
  needLook,
  changed,
  returnFocusTo,
  onCancel,
  onConfirm,
}: {
  fileName: string;
  /** The value cards Accept all takes (the preview's fields, as the list shows them). */
  count: number;
  /** The values the preview's fields name, as cards. */
  listed: ReviewValue[][];
  needLook: number;
  /** "The document changed. N values now." after a count_changed. */
  changed?: string | null;
  returnFocusTo: RefObject<HTMLElement | null>;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const values = valuesWord(count);
  // The service period reads start first, whatever order the server's preview names the two in.
  const ordered = [...cards];
  const endAt = ordered.findIndex((card) => card[0].methodologyFieldId === "service_period_end");
  const startAt = ordered.findIndex((card) => card[0].methodologyFieldId === "service_period_start");
  if (endAt >= 0 && startAt > endAt) ordered.splice(endAt, 0, ...ordered.splice(startAt, 1));
  const listed = ordered.slice(0, 3);
  const more = count - listed.reduce((n, card) => n + card.length, 0);
  return (
    <Dialog title={`Accept ${values}?`} onClose={onCancel} returnFocusTo={returnFocusTo}>
      {changed ? <p className="s1-modal__note" role="status">{changed}</p> : null}
      <p className="s1-modal__note">
        This accepts every remaining value in {fileName} as read and signs them off as preparer.
        {needLook ? ` Values that need a look first (${needLook}) are left for you.` : ""}
      </p>
      <ul className="s1-xr-acceptall__list">
        {listed.map((card) => (
          <li key={card[0].id}>
            <span>{card[0].whatItIs}</span>
            <span className="s1-num">
              {shown(card[0]).value}
              {shown(card[0]).unit ? ` ${shown(card[0]).unit}` : ""}
            </span>
          </li>
        ))}
        {more > 0 ? <li className="s1-muted">and {more} more</li> : null}
      </ul>
      <div className="s1-modal__actions">
        <button className="s1-button s1-button--pri" type="button" onClick={onConfirm}>
          Accept {values}
        </button>
        <button className="s1-button" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </Dialog>
  );
}

export interface SourcePick {
  selectedId: string;
  /** The Methodology facts tab is shown: where its selected quote is (a page, its boxes, or a note that it was not found). */
  openPage?: number | null;
  selectedMarkIds?: string[];
  pageNote?: string | null;
  viewerKey?: string;
  onPickAmong: (ids: string[]) => void;
  /** Add (or fill in) a value from a figure the reviewer highlighted on the page. Live it answers when the server has it. */
  onAddValue?: (entry: AddedEntry) => Promise<void> | void;
  /** Live: the fields of the document's type a highlighted figure can be saved as. */
  fields?: { fieldName: string; label: string }[];
  /** Highlight mode, switched from the values pane. */
  highlighting?: boolean;
  onHighlightingChange?: (on: boolean) => void;
}

function SourcePane({
  value,
  realPage,
}: {
  value: ReviewValue | null;
  /** The value's document as renderPage drew it; null falls back to the snippet. */
  realPage: ReactNode | null;
}) {
  // Page state tracked here (hook must run every render); resets when the
  // selected value changes, guarded so it fires once per change.
  const [pageState, setPageState] = useState<{ id: string; page: number }>({
    id: value?.id ?? "",
    page: value?.page ?? 1,
  });
  if (value && pageState.id !== value.id) {
    setPageState({ id: value.id, page: value.page });
  }
  if (!value) {
    return (
      <div className="s1-xr-src-empty">
        <p className="s1-muted">Select a value to open its source.</p>
      </div>
    );
  }
  const page = pageState.id === value.id ? pageState.page : value.page;
  const setPage = (nextPage: number) => setPageState({ id: value.id, page: nextPage });
  return (
    <div className="s1-xr-src">
      <div className="s1-xr-src-head">
        <div className="s1-xr-src-info">
          <div className="s1-xr-src-fn">{value.filename}</div>
          {realPage && value.reviewToken ? null : (
            <div className="s1-muted">{realPage ? "Click a highlighted figure to review it." : "Highlight unavailable for this value."}</div>
          )}
        </div>
        {value.sourceKind !== "text" && !realPage && !value.span ? (
          <div className="s1-xr-pager">
            <button className="s1-button s1-button--compact" type="button" onClick={() => setPage(Math.max(1, page - 1))} aria-label="Previous page">
              ‹
            </button>
            <span className="s1-num s1-muted">page {page} of {value.pageCount}</span>
            <button
              className="s1-button s1-button--compact"
              type="button"
              onClick={() => setPage(Math.min(value.pageCount, page + 1))}
              aria-label="Next page"
            >
              ›
            </button>
          </div>
        ) : null}
      </div>
      <div className="s1-xr-src-body">
        {realPage ? (
          <div className="s1-xr-page s1-xr-realpage">{realPage}</div>
        ) : value.sourceKind === "spreadsheet" && !value.reviewToken ? (
          // The demo's drawn sheet. An uploaded file's value never shows invented rows.
          <SheetView value={value} />
        ) : value.sourceKind === "text" ? (
          <div className="s1-xr-passage">{value.snippet}</div>
        ) : value.span ? (
          // No page to draw for this file (an unusual format, or its document is not in the list): say so.
          <div className="s1-xr-fallback">
            {value.reviewToken ? (
              <>
                This file has no page view. <a href={apiPath(`/documents/${encodeURIComponent(value.documentId)}/download`)}>Download it</a>{" "}
                to check the value.
              </>
            ) : (
              "This file has no page view."
            )}
            <div className="s1-xr-snip">{value.snippet ?? value.value}</div>
          </div>
        ) : (
          <div className="s1-xr-fallback">
            <strong>The extractor gave no span.</strong> The source is open at the page; the highlight could not be placed.
            <div className="s1-xr-snip">{value.snippet ?? value.value}</div>
          </div>
        )}
      </div>
    </div>
  );
}

function SheetView({ value }: { value: ReviewValue }) {
  // Show the sheet with column letters, row numbers, a header row of titles and
  // surrounding rows, so the figure reads in context (not a bare number).
  const cols = ["A", "B", "C", "D", "E"];
  const titles = ["Date", "Trip / item", value.whatItIs || "Value", "Rate", "Amount"];
  const sample = [
    ["01 Feb", "Trip 001", "128", "$0.67", "$85.76"],
    ["03 Feb", "Trip 002", "54", "$0.67", "$36.18"],
    ["08 Feb", "Trip 003", "212", "$0.67", "$142.04"],
    ["12 Feb", "Trip 004", "77", "$0.67", "$51.59"],
    ["15 Feb", "Trip 005", "96", "$0.67", "$64.32"],
  ];
  const targetCol = value.cell?.[0] ?? "C";
  const rawRow = value.cell ? Number(value.cell.slice(1)) : 6;
  const lastRow = 1 + sample.length; // header row 1 + data rows 2..
  const targetRow = Math.min(rawRow, lastRow);

  return (
    <div>
      <div className="s1-muted s1-xr-sheet__head">
        {value.filename}{value.sheet ? ` · sheet ‘${value.sheet}’` : ""} · cell {value.cell ?? "—"} outlined
      </div>
      <div className="s1-xr-sheet__scroll">
        <table className="s1-xr-sheet__table">
          <thead>
            <tr>
              <th className="s1-xr-sheet__corner" />
              {cols.map((c) => (
                <th key={c} className="s1-xr-sheet__colhead">{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr>
              <th className="s1-xr-sheet__rowhead">1</th>
              {titles.map((t, i) => (
                <td key={i} className="s1-xr-sheet__title">{t}</td>
              ))}
            </tr>
            {sample.map((row, ri) => {
              const rnum = ri + 2;
              return (
                <tr key={rnum}>
                  <th className="s1-xr-sheet__rowhead">{rnum}</th>
                  {row.map((cell, ci) => {
                    const isTarget = cols[ci] === targetCol && rnum === targetRow;
                    return (
                      <td key={ci} className={isTarget ? "is-target" : ""}>
                        {isTarget ? `${value.value} ${value.unit}` : cell}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {value.cell && rawRow > lastRow ? (
        <div className="s1-muted s1-xr-sheet__note">Row {value.cell.slice(1)} shown near the header for context.</div>
      ) : null}
    </div>
  );
}

/* =============================== tree helpers =============================== */

interface TreeNode {
  key: string;
  label: string;
  toReview: number;
  children: Array<{ key: string; label: string; toReview: number }>;
}

function buildTree(items: ReviewValue[], engagement: EngagementConfig): TreeNode[] {
  const nodes: TreeNode[] = [];
  const toReview = (vs: ReviewValue[]) => vs.filter((v) => v.reviewState === "to_review").length;

  // Entity-level first (spec: node at the top).
  const entity = items.filter((v) => v.entityLevel);
  if (entity.length) {
    const children: TreeNode["children"] = [];
    const sections: Array<["general" | "scope1" | "scope2", string]> = [
      ["general", "General"],
      ["scope1", "Scope 1"],
      ["scope2", "Scope 2"],
    ];
    sections.forEach(([s, label]) => {
      const vs = entity.filter((v) => v.section === s);
      if (vs.length) children.push({ key: `E|S:${s}`, label, toReview: toReview(vs) });
    });
    const typed = entity.filter((v) => !v.section);
    distinct(typed.map((v) => v.documentType)).forEach((t) => {
      const vs = typed.filter((v) => v.documentType === t);
      children.push({ key: `E|T:${t}`, label: t, toReview: toReview(vs) });
    });
    nodes.push({ key: "E", label: "Entity-level", toReview: toReview(entity), children });
  }

  // Facilities in Setup order.
  engagement.facilities.forEach((f) => {
    const vs = items.filter((v) => v.facilityId === f.facilityId && !v.entityLevel && !v.notYetKnown);
    if (!vs.length) return;
    const children = distinct(vs.map((v) => v.documentType)).map((t) => {
      const tv = vs.filter((v) => v.documentType === t);
      return { key: `F:${f.facilityId}|T:${t}`, label: t, toReview: toReview(tv) };
    });
    nodes.push({ key: `F:${f.facilityId}`, label: f.name, toReview: toReview(vs), children });
  });

  // Not yet known last.
  const nyk = items.filter((v) => v.notYetKnown);
  if (nyk.length) {
    const children = distinct(nyk.map((v) => v.documentType)).map((t) => {
      const tv = nyk.filter((v) => v.documentType === t);
      return { key: `N|T:${t}`, label: t, toReview: toReview(tv) };
    });
    nodes.push({ key: "N", label: "Not yet known", toReview: toReview(nyk), children });
  }

  return nodes;
}

function flattenSelectableNodes(tree: TreeNode[]): string[] {
  const out: string[] = [];
  tree.forEach((root) => {
    out.push(root.key);
    root.children.forEach((c) => out.push(c.key));
  });
  return out;
}

function valuesForNode(items: ReviewValue[], key: string): ReviewValue[] {
  if (!key) return [];
  if (key === "E") return items.filter((v) => v.entityLevel);
  if (key === "N") return items.filter((v) => v.notYetKnown);
  if (key.startsWith("E|S:")) {
    const s = key.slice(4);
    return items.filter((v) => v.entityLevel && v.section === s);
  }
  if (key.startsWith("E|T:")) {
    const t = key.slice(4);
    return items.filter((v) => v.entityLevel && !v.section && v.documentType === t);
  }
  if (key.startsWith("N|T:")) {
    const t = key.slice(4);
    return items.filter((v) => v.notYetKnown && v.documentType === t);
  }
  if (key.includes("|T:")) {
    const [fac, typePart] = key.split("|T:");
    const fid = fac.slice(2);
    return items.filter((v) => v.facilityId === fid && !v.entityLevel && !v.notYetKnown && v.documentType === typePart);
  }
  if (key.startsWith("F:")) {
    const fid = key.slice(2);
    return items.filter((v) => v.facilityId === fid && !v.entityLevel && !v.notYetKnown);
  }
  return [];
}

function nodeKeyForValue(v: ReviewValue): string {
  if (v.entityLevel) return v.section ? `E|S:${v.section}` : `E|T:${v.documentType}`;
  if (v.notYetKnown) return `N|T:${v.documentType}`;
  return `F:${v.facilityId}|T:${v.documentType}`;
}

function rootKeyOf(v: ReviewValue): string {
  if (v.entityLevel) return "E";
  if (v.notYetKnown) return "N";
  return `F:${v.facilityId}`;
}

/**
 * Resolve the initial selection. Prefer the exact document's value; otherwise
 * the node the clicked row maps to; otherwise that node's root; otherwise the
 * first value. So every Workspace row deep-links to the right place.
 */
function resolveInitial(
  items: ReviewValue[],
  docId: string | null | undefined,
  nodeKeyHint: string | undefined,
  valueId?: string
): { nodeKey: string; valueId: string | null; rootKey: string | null } {
  if (!items.length) return { nodeKey: "", valueId: null, rootKey: null };
  const byValue = valueId ? items.find((v) => v.id === valueId) : undefined;
  if (byValue) return { nodeKey: nodeKeyForValue(byValue), valueId: byValue.id, rootKey: rootKeyOf(byValue) };
  const byDoc = docId ? items.find((v) => v.documentId === docId) : undefined;
  if (byDoc) return { nodeKey: nodeKeyForValue(byDoc), valueId: byDoc.id, rootKey: rootKeyOf(byDoc) };
  if (nodeKeyHint) {
    const atHint = valuesForNode(items, nodeKeyHint);
    if (atHint.length) {
      const f = atHint.find((v) => v.reviewState === "to_review") ?? atHint[0];
      return { nodeKey: nodeKeyHint, valueId: f.id, rootKey: rootKeyFromNode(nodeKeyHint) };
    }
    const root = rootKeyFromNode(nodeKeyHint);
    const atRoot = valuesForNode(items, root);
    if (atRoot.length) {
      const f = atRoot.find((v) => v.reviewState === "to_review") ?? atRoot[0];
      return { nodeKey: root, valueId: f.id, rootKey: root };
    }
  }
  const first = items[0];
  return { nodeKey: nodeKeyForValue(first), valueId: first.id, rootKey: rootKeyOf(first) };
}

function rootKeyFromNode(key: string): string {
  if (key.startsWith("E")) return "E";
  if (key.startsWith("N")) return "N";
  return key.split("|")[0];
}

function nodeHeaderLabel(key: string, engagement: EngagementConfig): string {
  if (key === "E" || key.startsWith("E|")) return "Entity-level";
  if (key === "N" || key.startsWith("N|")) return "Not yet known";
  const fid = key.slice(2).split("|")[0];
  return engagement.facilities.find((f) => f.facilityId === fid)?.name ?? "Facility";
}


/** The scopes a reading feeds, as chips: location- and market-based share one, whether they
 *  come as two values (the demo) or one value placed in both (a backend quantity). */
function scopeChips(vs: ReviewValue[]): { scope: ScopePlacement; label: string }[] {
  const scopes = distinct(
    vs.flatMap((v) => (v.scope === "scope2_both" ? ["scope2_location", "scope2_market"] : [v.scope]))
  ) as ScopePlacement[];
  if (scopes.includes("scope2_location") && scopes.includes("scope2_market")) {
    return [
      { scope: "scope2_location", label: "Scope 2 · location- and market-based" },
      ...scopes.filter((s) => s !== "scope2_location" && s !== "scope2_market").map((scope) => ({ scope, label: SCOPE_LABEL[scope] })),
    ];
  }
  return scopes.map((scope) => ({ scope, label: SCOPE_LABEL[scope] }));
}

function scopeLabels(vs: ReviewValue[]): string[] {
  return scopeChips(vs).map((chip) => chip.label);
}

function groupValues(values: ReviewValue[]): Array<{ key: string; filename: string; period: string; values: ReviewValue[] }> {
  const map = new Map<string, ReviewValue[]>();
  values.forEach((v) => {
    const key = `${v.filename}__${v.period}`;
    map.set(key, [...(map.get(key) ?? []), v]);
  });
  return Array.from(map.entries()).map(([key, vs]) => ({ key, filename: vs[0].filename, period: vs[0].period, values: vs }));
}

function distinct(xs: string[]): string[] {
  return Array.from(new Set(xs));
}

function reviewStateLabel(s: ValueReviewState): string {
  switch (s) {
    case "to_review":
      return "To review";
    case "accepted":
      return "Accepted";
    case "corrected":
      return "Corrected";
    case "rejected":
      return "Rejected";
    case "requested":
      return "Requested";
  }
}

/** The filter bar and the document's key. The last bucket holds every value added to
 *  requests, sent or not, so it says "Requests", not "Requested". */
function filterLabel(s: ValueReviewState): string {
  return s === "requested" ? "Requests" : reviewStateLabel(s);
}

/** The ask a reading was added to: the latest one raised from its card. A follow-up keeps
 *  the field it came from, so it counts as the reading's latest request. */
function linkedAsk(vs: ReviewValue[], asks: Ask[]): Ask | null {
  const ids = new Set(vs.map((v) => v.id));
  let latest: Ask | null = null;
  for (const a of asks) {
    if (a.source.origin !== "review_value" || !a.source.fieldKey || !ids.has(a.source.fieldKey)) continue;
    if (!latest || a.raisedAt >= latest.raisedAt) latest = a;
  }
  return latest;
}

/** The client was asked once the ask went out in a request, whatever happened to it since. */
function wasSent(ask: Ask): boolean {
  return ask.requestNumber != null || ask.history.some((e) => e.kind === "sent");
}

/** The one provenance label of a value card: who read it until a person decides, then who and when. */
export function cardProvenance(v: ReviewValue, ask: Ask | null) {
  const human = [...v.record].reverse().find((r) => r.kind === "human");
  if (v.reviewState === "to_review") {
    if (v.missing) return null;
    // Only a value the AI really read says so; a rule's reading says that.
    return v.ai?.suggested ? <ProvenanceLabel source="ai" /> : <ProvenanceLabel source="system" read />;
  }
  const by = human?.actor;
  const at = human?.at;
  if (v.reviewState === "corrected") {
    return v.originalValue ? (
      <ProvenanceLabel source="human" action="corrected" by={by} at={at} detail={`was ${v.originalValue}`} />
    ) : (
      <ProvenanceLabel source="human" action="keyed" by={by} at={at} detail={`highlighted on page ${v.page}`} />
    );
  }
  if (v.reviewState === "rejected") return <ProvenanceLabel source="human" action="rejected" by={by} at={at} />;
  if (v.reviewState === "requested") return <ProvenanceLabel source="human" action={ask && !wasSent(ask) ? "queued" : "requested"} by={ask?.raisedByName ?? by} at={ask?.raisedAt ?? at} />;
  return <ProvenanceLabel source="human" action="accepted" by={by} at={at} />;
}

/** A card's state chip. A value added to requests says where its request stands: the
 *  client is only "Requested" once the request was sent. */
function valueStateLabel(state: ValueReviewState, ask: Ask | null): string {
  if (state !== "requested" || !ask) return reviewStateLabel(state);
  if (ask.state === "not_yet_sent") return "Request not sent";
  if (ask.state === "requested") return "Requested";
  if (ask.state === "resolved") return "Request closed";
  return "Request withdrawn";
}

/** A record line. The entry that added a value to requests reads "requested from client"
 *  only once its request was sent. */
function recordAction(r: ValueRecordEntry, askById: Map<string, Ask>): string {
  const ask = r.askId ? askById.get(r.askId) : undefined;
  if (!ask) return r.action;
  return wasSent(ask) ? "requested from client" : "added to requests";
}

function formatTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const sameDay = d.toDateString() === new Date().toDateString();
  return sameDay
    ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

/** "Thanishque Harshaa" -> "TH"; "claire@acme.com" -> "C". */
function initials(name: string): string {
  const base = name.includes("@") ? name.split("@")[0] : name;
  const parts = base.split(/[\s._-]+/).filter(Boolean);
  return (parts.length > 1 ? parts[0][0] + parts[1][0] : (parts[0] ?? "").slice(0, 2)).toUpperCase();
}


/** Claude's facility suggestion on the review screen, with the one-click "Place on <facility>" (and its failure, in words). */
function FacilitySuggestion({
  item,
  facilities,
  onPlace,
}: {
  item: EvidenceItem;
  facilities: EngagementConfig["facilities"];
  onPlace: (facilityId: string) => Promise<void>;
}) {
  const suggestion = item.facilitySuggestion;
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const facility = facilities.find((f) => f.facilityId === suggestion?.facilityId);
  if (!suggestion || !facility) return null;
  return (
    <>
      <AiFacilityNote
        facilityName={facility.name}
        quote={suggestion.quote}
        where={suggestion.where}
        readInPart={suggestion.readInPart}
        candidates={suggestion.candidates}
        disabled={busy}
        onPlace={() => {
          setBusy(true);
          setProblem(null);
          onPlace(facility.facilityId)
            .catch((error: unknown) => setProblem(error instanceof Error ? error.message : "Try again in a moment."))
            .finally(() => setBusy(false));
        }}
      />
      {problem ? <div role="alert">Couldn&apos;t place the document. {problem}</div> : null}
    </>
  );
}
