"use client";

import { ChevronRight, Send, StickyNote, Upload, UserPlus } from "lucide-react";
import { IconActivity, IconBuilding, IconCheckCircle, IconCopy, IconDocument, IconLayoutSplit, IconNote, IconSend, IconTag, IconTrash } from "./icons";
import { Fragment, useCallback, useEffect, useMemo, useState } from "react";

import { createAuditIntent, type AuditIntentAction, type SessionAuditEntry } from "../utils/auditIntent";
import type {
  Ask,
  ContainerState,
  EngagementConfig,
  EvidenceItem,
  FacilityOption,
  NoteEntry,
  RequestType,
} from "../types";
import type { QualityCheck } from "../api/recalculation";
import { qualityIssueLines } from "./QualityChecksPanel";
import { useAssignTask } from "../../tasks/AssignTaskContext";
import { ActionMenu, type ActionMenuEntry } from "./ActionMenu";
import { AddToRequestsModal, type AddToRequestsTarget } from "./AddToRequestsModal";
import { ConfirmDialog } from "./ConfirmDialog";
import { AiTypeNote } from "./AiTypeNote";
import { EvidenceTabs, EvidenceTree, type EvidenceTreeProps, type TreeDocDetails } from "./EvidenceTree";
import type { EvidenceTab } from "../api/evidenceTree";
import { formatPeriod } from "../utils/formatPeriod";
import { UPLOAD_PICKER_ACCEPT } from "../constants/uploads";
import { pickFromDrop, pickFromFileList, type UploadPick } from "../utils/uploadSources";
import { andThen, NOT_SAVED_TITLE, problemText, settle, useStillOpen, type MaybePromise } from "../requests/maybePromise";
import type { AskDraft } from "../requests/requestsStore";
import type { ArrivalsResponse } from "../api/arrivals";
import { waitingFromRequest, type RequestRows, type TreeDocRow } from "../api/evidenceTree";
import { ArrivalAction, ArrivalBanner, ArrivalMeta, SupersededMeta, valuesText } from "./RequestArrivals";
import { Dropdown } from "./Dropdown";
import { useToast } from "./Toast";

/**
 * Evidence Workspace (screen 2), built to the 09/16 revision. One table, one
 * row per file, grouped by document type. Columns: Document · Facility ·
 * Document type · Processing state · Issue · Add to requests · Notes · menu.
 *
 * Note on two spec contradictions handled here (flagged to the team):
 *  - The revision lists both a "Needs you" column and an "Issue" column. We
 *    implement Issue (the more specific, revision version) and keep the fuller
 *    page-3 Menu. The "needs you" idea survives only as a header count-filter.
 *  - Processing state's spec labels (uploading · extracting · partially
 *    extracted · withdrawn) are a display mapping over the existing enum; we did
 *    not migrate the core ProcessingState enum (it feeds the backend seam).
 */

/**
 * Client-prepared inventory documents. These are what the client assembled for
 * their own inventory — not primary source evidence — so they are grouped first
 * and their category header band is coloured differently, letting the verifier
 * tell the two families apart at a glance.
 */
const CLIENT_PREPARED_TYPES: readonly string[] = [
  "Inventory workbook",
  "Organizational boundary statement",
  "Emission factor source list",
  "Facility list",
  "Prior-year inventory or report",
];
const CLIENT_PREPARED_SET = new Set(CLIENT_PREPARED_TYPES);
/** On the bird's-eye view the client-prepared documents share one bar. */
const CLIENT_PREPARED_GROUP = "Client-prepared documents";

/** Canonical type vocabulary (grouping order). "Type unresolved" sits first,
 *  then the client-prepared inventory documents, then the source evidence. */
const TYPE_ORDER: string[] = [
  "Type unresolved",
  ...CLIENT_PREPARED_TYPES,
  "Electricity bill",
  "Natural gas bill",
  "Other fuel invoice",
  "Fleet fuel statement",
  "Refrigerant service log or refrigerant purchase invoice",
  "Meter reading or meter photo",
  "Energy management system export",
  "Renewable energy certificate or retirement statement",
  "Power purchase agreement or supplier contract",
  "Supplier-specific factor documentation",
  // Not in the canonical vocabulary yet — real classes from customer calls.
  // TODO(reconcile): fold these into the canonical vocabulary before it's final.
  "Mileage or expense report",
  "Supplier roster",
];

const SET_TYPE_OPTIONS = TYPE_ORDER.filter((type) => type !== "Type unresolved");

/** A problem the Evidence banner shows: a plain title saying what didn't work, then the details. */
export interface WorkspaceProblem {
  title: string;
  message: string;
}

interface EvidenceWorkspaceProps {
  /** The page opens with this count's filter on (the Dashboard's Blocking intake). */
  initialHeaderFilter?: "blocked" | null;
  onInitialFilterUsed?: () => void;
  engagement: EngagementConfig;
  evidence: EvidenceItem[];
  asks: Ask[];
  /** Either may answer after the server has: the window waits, and says so if the change fails. */
  onSaveAsk: (draft: AskDraft) => MaybePromise<unknown>;
  onResolveAsk?: (askId: string) => MaybePromise<void>;
  /** The server records who raised a request: the Add to requests window does not ask. */
  serverRecordsActor?: boolean;
  /** Lifts manual edits (set type/facility, note, withdraw, mark relationship)
   *  to app state so they survive navigation. Same pattern as the other stores. */
  onEvidenceChange: (updater: (cur: EvidenceItem[]) => EvidenceItem[]) => void;
  onOpenExtraction: (documentId: string, lineKey?: string) => void;
  onOpenRequests?: () => void;
  onOpenMethodology?: () => void;
  onUploadFiles?: (pick: UploadPick) => void;
  /** Opens the upload pop-up. */
  onOpenUpload?: () => void;
  isUploading?: boolean;
  writesEnabled?: boolean;
  /** Types the reviewer can set (backend mode: the types the backend can read). */
  typeOptions?: string[];
  /** Data quality checks (duplicates, overlaps, cross-year bills) shown in the Issue column. */
  qualityChecks?: QualityCheck[];
  /** What didn't work (the title) and the details, e.g. one line per file that wasn't uploaded. */
  backendError?: WorkspaceProblem | null;
  demoState?: ContainerState;
  auditIntents?: SessionAuditEntry[];
  onAuditIntent?: (intent: SessionAuditEntry) => void;
  /** Documents saved or replaced from Requests (W-08): the server's arrivals, for the banner. */
  arrivals?: ArrivalsResponse | null;
  /** The tree's rows (fromRequest, valuesToAccept) and superseded rows. */
  requestRows?: RequestRows | null;
  /** Each document's fuel names, from the tree (Add to requests says what a document is about). */
  fuels?: Map<string, string[]>;
  /** Hides the banner for this user (POST …/evidence/arrivals/dismiss). */
  onDismissArrivals?: () => MaybePromise<void>;
  /** Changes when the server's counts may have changed (an accept, a save from Requests): the tree is read again. */
  refreshKey?: string;
  /** The calculation-line tree. The app always gives it; without it a plain table lists the documents. */
  tree?: Pick<
    EvidenceTreeProps,
    "openIds" | "onOpenIdsChange" | "onOpenSchedule" | "onMovePlacement" | "onPlaceOnFacility" | "onCreateLine" | "onRenameLine" | "onDeleteLine" | "onRenameFuel" | "onDeleteFuel" | "onCreateFolder" | "onRenameFolder" | "onDeleteFolder" | "onSetDocumentFolder" | "onFacilityList" | "onDocumentOrder" | "rereads" | "onRetryReread" | "onError" | "facilityId" | "onFacilityChange" | "tab" | "onTabChange"
  >;
}

type FacilityFilter = string | "multiple" | "none" | "unknown" | null;
type HeaderFilter = "needs" | "arrived" | "blocked" | null;

export function EvidenceWorkspace({
  engagement,
  evidence,
  asks,
  onSaveAsk,
  onResolveAsk,
  serverRecordsActor = false,
  onEvidenceChange,
  onOpenExtraction,
  onOpenRequests,
  onOpenMethodology,
  onUploadFiles,
  onOpenUpload,
  isUploading = false,
  writesEnabled = true,
  typeOptions = SET_TYPE_OPTIONS,
  qualityChecks,
  backendError,
  demoState,
  auditIntents = [],
  onAuditIntent,
  arrivals = null,
  requestRows = null,
  fuels,
  onDismissArrivals,
  refreshKey = "",
  tree,
  initialHeaderFilter = null,
  onInitialFilterUsed,
}: EvidenceWorkspaceProps) {
  // Evidence data lives in app state (via onEvidenceChange); filters/menus below
  // are local, ephemeral UI. So manual edits survive navigation.
  const items = evidence;
  const [facilityFilter, setFacilityFilter] = useState<FacilityFilter>(null);
  const [headerFilter, setHeaderFilter] = useState<HeaderFilter>(initialHeaderFilter);
  // The Dashboard's filter applies once: coming back later shows the page unfiltered.
  useEffect(() => {
    if (initialHeaderFilter) onInitialFilterUsed?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const [ownTab, setOwnTab] = useState<EvidenceTab>("supporting");
  const blockTab = tree?.tab ?? ownTab;
  const setBlockTab = tree?.onTabChange ?? setOwnTab;
  const showTree = Boolean(tree);
  // The tree's row that opened the note, the relationship and each history: a document on two lines shows each once,
  // and opening one leaves the others, and what is typed in them, where they are.
  const [noteRow, setNoteRow] = useState<string | null>(null);
  const [relateRow, setRelateRow] = useState<string | null>(null);
  const [historyRows, setHistoryRows] = useState<Record<string, string>>({});
  // The documents the tree on screen lists (excluded ones are not among them; a facility's tree has its own only).
  const [treeIds, setTreeIds] = useState<ReadonlySet<string> | null>(null);
  // "Multiple facilities", "No facility" and "Not yet known" sit in the facility choice, on Supporting evidence only.
  const stateFilter = blockTab === "supporting" && (facilityFilter === "multiple" || facilityFilter === "none" || facilityFilter === "unknown");
  // Bird's-eye by default: every type starts folded to its summary bar.
  const [openTypes, setOpenTypes] = useState<Set<string>>(new Set());
  const toggleType = (t: string) =>
    setOpenTypes((s) => {
      const n = new Set(s);
      if (n.has(t)) n.delete(t);
      else n.add(t);
      return n;
    });
  const [dragging, setDragging] = useState(false);
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [expandedIds, setExpandedIds] = useState<string[]>([]);
  const [editing, setEditing] = useState<{ id: string; field: "type" | "facility" } | null>(null);
  const [noteFor, setNoteFor] = useState<string | null>(null);
  // "Mark duplicate of…" / "Mark supersedes…": the document being related, and to which file.
  const [relateFor, setRelateFor] = useState<{ documentId: string; kind: "duplicate" | "supersedes" } | null>(null);
  const [relateTarget, setRelateTarget] = useState("");
  const [noteDraft, setNoteDraft] = useState("");
  // The facilities Methodology review shows, once the tree has read them: its accepted list, or the one waiting.
  const [offered, setOffered] = useState<FacilityOption[] | null>(null);
  const facilityChoices = (offered ?? engagement.facilities).filter((f) => f.name.trim());
  const tellOffered = tree?.onFacilityList;
  const onFacilityList = useCallback(
    (list: FacilityOption[]) => {
      setOffered(list);
      tellOffered?.(list);
    },
    [tellOffered]
  );
  const [modalDoc, setModalDoc] = useState<EvidenceItem | null>(null);
  // The document whose Withdraw is waiting for the reviewer's yes (the app's own window, not the browser's).
  const [withdrawing, setWithdrawing] = useState<string | null>(null);
  // A change to a request that did not go through (resolving the request a file answers).
  const [actionProblem, setActionProblem] = useState<string | null>(null);
  const modalDocOpen = useStillOpen(modalDoc);
  const { show: flash, toast } = useToast();

  // A document a from-request document replaced shows under it, and no longer counts.
  // Everything about documents from requests is the server's: the tree's rows and superseded rows, the arrivals.
  const replaced = useMemo(() => new Set((requestRows?.superseded ?? []).map((r) => r.document_id)), [requestRows]);
  const supersededUnder = useMemo(() => {
    const map = new Map<string, TreeDocRow[]>();
    for (const old of requestRows?.superseded ?? []) if (old.supersededBy) map.set(old.supersededBy.document_id, [...(map.get(old.supersededBy.document_id) ?? []), old]);
    return map;
  }, [requestRows]);
  const waitingRow = (documentId: string) => {
    const row = requestRows?.rows.get(documentId);
    return waitingFromRequest(row) ? row : null;
  };
  const [dismissing, setDismissing] = useState(false);
  const replacedFile = (documentId: string) => requestRows?.superseded.find((r) => r.supersededBy?.document_id === documentId)?.file_name ?? null;
  const active = useMemo(() => items.filter((i) => i.disposition === "active" && !replaced.has(i.documentId)), [items, replaced]);

  // --- counts (withdrawn rows are out of every count) ---
  const facilityCounts = useMemo(() => {
    const map = new Map<string, number>();
    for (const f of engagement.facilities) map.set(f.facilityId, 0);
    let multiple = 0;
    let none = 0;
    let unknown = 0;
    for (const item of active) {
      if (item.facilityState === "resolved" && item.facilityId) {
        map.set(item.facilityId, (map.get(item.facilityId) ?? 0) + 1);
      } else if (item.facilityState === "multiple") {
        multiple += 1;
        // A multi-facility file also counts under each facility it covers.
        for (const fid of item.facilityIds ?? []) {
          if (map.has(fid)) map.set(fid, (map.get(fid) ?? 0) + 1);
        }
      } else if (item.facilityState === "not_facility_scoped") none += 1;
      else unknown += 1;
    }
    return { map, multiple, none, unknown };
  }, [active, engagement.facilities]);

  // In the tree a count is of what its filter shows: the tree's documents, under the facility state chosen.
  const countable = useMemo(() => {
    if (!showTree) return active;
    return active.filter((i) => (!treeIds || treeIds.has(i.documentId)) && (!stateFilter || hasFacilityState(i, facilityFilter)));
  }, [active, showTree, treeIds, stateFilter, facilityFilter]);
  const headerCounts = useMemo(
    () => ({
      needs: countable.filter(needsYou).length,
      arrived: countable.filter((i) => i.arrivedSinceLastVisit).length,
      blocked: countable.filter(isBlocked).length,
    }),
    [countable]
  );

  const filtered = useMemo(() => {
    return items.filter((item) => {
      if (replaced.has(item.documentId)) return false;
      if (facilityFilter) {
        if (facilityFilter === "multiple" && item.facilityState !== "multiple") return false;
        if (facilityFilter === "none" && item.facilityState !== "not_facility_scoped") return false;
        if (facilityFilter === "unknown" && item.facilityState !== "unresolved") return false;
        if (facilityFilter !== "multiple" && facilityFilter !== "none" && facilityFilter !== "unknown") {
          // A file belongs to a facility if it resolves to it OR covers it
          // (a multi-facility file appears under every facility it covers).
          const covers = item.facilityId === facilityFilter || (item.facilityIds ?? []).includes(facilityFilter);
          if (!covers) return false;
        }
      }
      if (headerFilter === "needs" && !needsYou(item)) return false;
      if (headerFilter === "arrived" && !item.arrivedSinceLastVisit) return false;
      if (headerFilter === "blocked" && !isBlocked(item)) return false;
      return true;
    });
  }, [items, facilityFilter, headerFilter, replaced]);

  const groups = useMemo(() => groupByType(filtered), [filtered]);
  // The table view's own order, for the panel's previous and next document (the tree reports its own).
  const onDocumentOrder = tree?.onDocumentOrder;
  const tableOrder = showTree ? null : JSON.stringify(groups.flatMap((g) => g.items.map((i) => ({ documentId: i.documentId }))));
  useEffect(() => {
    if (tableOrder !== null) onDocumentOrder?.(JSON.parse(tableOrder));
  }, [tableOrder, onDocumentOrder]);
  // The documents the page's counts and the facility states pick out: the tree then shows only those.
  const only = useMemo(() => {
    if (!headerFilter && !stateFilter) return null;
    const picked = countable.filter(
      (i) =>
        (headerFilter !== "needs" || needsYou(i)) &&
        (headerFilter !== "arrived" || i.arrivedSinceLastVisit) &&
        (headerFilter !== "blocked" || isBlocked(i))
    );
    return new Set(picked.map((i) => i.documentId));
  }, [countable, headerFilter, stateFilter]);
  const hasFilter = facilityFilter !== null || headerFilter !== null;
  const treeReloadKey = useMemo(
    () => `${items.map((i) => `${i.documentId}:${i.processingState}:${i.disposition}`).join("|")}#${refreshKey}`,
    [items, refreshKey]
  );
  const activeCount = active.length;

  // --- writes (all real, recorded via audit intents) ---
  function record(action: AuditIntentAction, documentId: string, oldValue: string | null, newValue: string | null) {
    onAuditIntent?.(createAuditIntent({ action, documentId, oldValue, newValue }));
  }

  function setType(documentId: string, nextType: string) {
    const prev = items.find((i) => i.documentId === documentId)?.detectedType ?? null;
    onEvidenceChange((cur) =>
      cur.map((i) =>
        i.documentId === documentId
          ? { ...i, detectedType: nextType, typeReviewBand: null, typeReviewReason: null, typeConfirmed: true }
          : i
      )
    );
    setEditing(null);
    record("set_type", documentId, prev, nextType);
    flash(prev === nextType ? `Type confirmed: ${nextType}` : `Type set to ${nextType}`);
  }

  function setFacility(documentId: string, facilityId: string) {
    const facility = facilityChoices.find((f) => f.facilityId === facilityId);
    if (!facility) return;
    onEvidenceChange((cur) =>
      cur.map((i) =>
        i.documentId === documentId
          ? { ...i, facilityState: "resolved", facilityId: facility.facilityId, facilityName: facility.name }
          : i
      )
    );
    setEditing(null);
    record("set_facility", documentId, null, facility.name);
    flash(`Facility set to ${facility.name}`);
  }

  function addNote(documentId: string) {
    const text = noteDraft.trim();
    if (!text) return;
    const now = new Date();
    const entry: NoteEntry = {
      id: `n-${documentId}-${now.getTime()}`,
      author: raisedByDefault(engagement).name,
      at: now.toISOString(),
      text,
    };
    onEvidenceChange((cur) =>
      cur.map((i) =>
        i.documentId === documentId ? { ...i, note: text, notes: [...(i.notes ?? []), entry] } : i
      )
    );
    setNoteFor(null);
    setNoteDraft("");
    record("add_note", documentId, null, text);
    flash("Note added");
  }

  function markRelationship(documentId: string, kind: "duplicate" | "supersedes") {
    setRelateFor({ documentId, kind });
    setRelateTarget("");
  }

  function saveRelationship() {
    if (!relateFor) return;
    const { documentId, kind } = relateFor;
    const target = items.find((i) => i.documentId === relateTarget);
    if (!target) return;
    setRelateFor(null);
    onEvidenceChange((cur) =>
      cur.map((i) =>
        i.documentId === documentId
          ? { ...i, relationships: [...i.relationships, { kind, otherDocumentId: target.documentId }] }
          : i
      )
    );
    record(kind === "duplicate" ? "mark_duplicate" : "mark_supersedes", documentId, null, target.filename);
    flash(`Marked ${kind === "duplicate" ? "duplicate of" : "supersedes"} ${target.filename}`);
  }

  function answersRequest(documentId: string) {
    const ask = latestAsk(asks, documentId);
    if (!ask || ask.state !== "requested") {
      flash("No open request on this file to resolve");
      return;
    }
    setActionProblem(null);
    settle(
      () => onResolveAsk?.(ask.id),
      () => {
        record("answers_request", documentId, `request ${ask.requestNumber}`, "resolved");
        flash("Status changed.");
      },
      (error) => setActionProblem(problemText(error))
    );
  }

  function withdraw(documentId: string) {
    if (items.some((i) => i.documentId === documentId)) setWithdrawing(documentId);
  }

  function confirmWithdraw(documentId: string) {
    setWithdrawing(null);
    const item = items.find((i) => i.documentId === documentId);
    if (!item) return;
    onEvidenceChange((cur) => cur.map((i) => (i.documentId === documentId ? { ...i, disposition: "withdrawn" } : i)));
    record("withdraw_document", documentId, "active", "withdrawn");
    flash(`Withdrew ${item.filename}`);
  }

  function reinstate(documentId: string) {
    onEvidenceChange((cur) => cur.map((i) => (i.documentId === documentId ? { ...i, disposition: "active" } : i)));
    record("reinstate_document", documentId, "withdrawn", "active");
  }

  function submitAsk(draft: AskDraft) {
    const mine = modalDoc;
    return andThen(onSaveAsk(draft), () => {
      // A window opened since is not this one: leave it, and say nothing of it.
      if (!modalDocOpen(mine)) return;
      setModalDoc(null);
      flash("Added to requests");
    });
  }

  const openRequests = () => (onOpenRequests ? onOpenRequests() : flash("Requests is built next."));

  const startNote = (documentId: string) => {
    setNoteFor(documentId);
    setNoteDraft("");
  };
  const toggleHistory = (documentId: string) =>
    setExpandedIds((cur) => (cur.includes(documentId) ? cur.filter((id) => id !== documentId) : [...cur, documentId]));

  const noteEditor = (item: EvidenceItem) => (
    <NoteEditor
      filename={item.filename}
      draft={noteDraft}
      onDraft={setNoteDraft}
      onSave={() => addNote(item.documentId)}
      onCancel={() => setNoteFor(null)}
    />
  );
  const relateEditor = (item: EvidenceItem, kind: "duplicate" | "supersedes") => (
    <div className="s1-relate" role="group" aria-label={`Relate ${item.filename}`}>
      <label>
        <span>
          Mark {item.filename} as {kind === "duplicate" ? "a duplicate of" : "superseding"}
        </span>
        <Dropdown
          ariaLabel={`Mark ${item.filename} as ${kind === "duplicate" ? "a duplicate of" : "superseding"}`}
          value={relateTarget}
          onChange={setRelateTarget}
          options={[
            { value: "", label: "Choose a file" },
            ...items.filter((i) => i.documentId !== item.documentId && i.disposition === "active").map((i) => ({ value: i.documentId, label: i.filename })),
          ]}
        />
      </label>
      <button className="s1-button s1-button--pri" type="button" disabled={!relateTarget} onClick={saveRelationship}>
        Mark
      </button>
      <button className="s1-linklike" type="button" onClick={() => setRelateFor(null)}>
        Cancel
      </button>
    </div>
  );
  const historyOf = (item: EvidenceItem) => <RowRecord item={item} intents={auditIntents.filter((a) => a.documentId === item.documentId)} />;

  const openHistory = (documentId: string, rowId: string) => {
    setHistoryRows((cur) => ({ ...cur, [documentId]: rowId }));
    setExpandedIds((cur) => (cur.includes(documentId) ? cur : [...cur, documentId]));
  };

  /** What the removed By document type view had on a document's row, for the tree's row. */
  const docDetails: TreeDocDetails = {
    chosenFacility: (documentId) => {
      const item = items.find((i) => i.documentId === documentId);
      return item?.facilitySource === "reviewer" ? (item.facilityName ?? null) : null;
    },
    meta: (documentId, rowId, { arrived, excluded, placed }) => {
      const item = items.find((i) => i.documentId === documentId);
      if (!item) return null;
      return (
        <DocumentMeta
          item={item}
          items={items}
          asks={asks}
          engagement={engagement}
          writesEnabled={writesEnabled}
          typeOptions={typeOptions}
          qualityChecks={qualityChecks}
          editing={editing?.id === documentId ? editing.field : null}
          arrived={arrived}
          excluded={excluded}
          placed={placed}
          facilityChoices={facilityChoices}
          onSetType={setType}
          onSetFacility={setFacility}
          onToggleHistory={() => (historyRows[documentId] === rowId ? toggleHistory(documentId) : openHistory(documentId, rowId))}
          onOpenRequests={openRequests}
        />
      );
    },
    menu: (documentId, rowId) => {
      const item = items.find((i) => i.documentId === documentId);
      if (!item) return [];
      const at = (setRow: (rowId: string) => void, act: () => void) => () => {
        setRow(rowId);
        act();
      };
      return documentEntries(item, {
        writesEnabled,
        onSetType: () => setEditing({ id: documentId, field: "type" }),
        onSetFacility: () => setEditing({ id: documentId, field: "facility" }),
        onAddNote: at(setNoteRow, () => startNote(documentId)),
        onMarkDuplicate: at(setRelateRow, () => markRelationship(documentId, "duplicate")),
        onMarkSupersedes: at(setRelateRow, () => markRelationship(documentId, "supersedes")),
        onAnswersRequest: () => answersRequest(documentId),
        onWithdraw: () => withdraw(documentId),
        onReinstate: () => reinstate(documentId),
        onHistory: () => openHistory(documentId, rowId),
      });
    },
    panel: (documentId, rowId) => {
      const item = items.find((i) => i.documentId === documentId);
      if (!item) return null;
      const note = noteFor === documentId && noteRow === rowId;
      const relate = relateFor?.documentId === documentId && relateRow === rowId ? relateFor.kind : null;
      const history = expandedIds.includes(documentId) && historyRows[documentId] === rowId;
      if (!note && !relate && !history) return null;
      return (
        <div className="s1-et-docpanel">
          {note ? noteEditor(item) : null}
          {relate ? relateEditor(item, relate) : null}
          {history ? historyOf(item) : null}
        </div>
      );
    },
    superseded: (documentId) => {
      const old = items.find((i) => i.documentId === documentId);
      return old ? (
        <>
          <span>{old.detectedType ?? "Type unresolved"}</span>
          <FacilityCell item={old} />
        </>
      ) : null;
    },
  };

  const showEmpty = activeCount === 0;
  const showFilteredEmpty = !showEmpty && filtered.length === 0;

  return (
    <section
      className="s1-content s1-ws"
      onDragOver={(e) => {
        if (!onUploadFiles || !Array.from(e.dataTransfer.types).includes("Files")) return;
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(e) => {
        if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
        setDragging(false);
      }}
      onDrop={(e) => {
        if (!onUploadFiles || !e.dataTransfer.files.length) return;
        e.preventDefault();
        setDragging(false);
        void pickFromDrop(e.dataTransfer).then(onUploadFiles);
      }}
    >
      {dragging ? (
        <div className="s1-ws-dropveil" aria-hidden>
          <span>Drop to upload</span>
        </div>
      ) : null}
      <WorkspaceHeader
        total={activeCount}
        counts={headerCounts}
        activeFilter={headerFilter}
        onFilter={(f) => setHeaderFilter((cur) => (cur === f ? null : f))}
        onUpload={onOpenUpload}
      />

      <ArrivalBanner
        arrivals={arrivals?.arrivals ?? []}
        count={arrivals?.count ?? 0}
        replacedFile={replacedFile}
        dismissing={dismissing}
        onReview={onOpenExtraction}
        onDismiss={() => {
          if (!onDismissArrivals) return;
          setDismissing(true);
          settle(
            onDismissArrivals,
            () => setDismissing(false),
            (error) => {
              setDismissing(false);
              flash(problemText(error));
            }
          );
        }}
      />

      {backendError ? (
        <div className="s1-system-banner" role="status">
          <strong>{backendError.title}</strong>
          <span>{backendError.message}</span>
        </div>
      ) : null}

      {actionProblem ? (
        <div className="s1-system-banner" role="alert">
          <strong>{NOT_SAVED_TITLE}</strong>
          <span>{actionProblem}</span>
        </div>
      ) : null}

      {tree ? <EvidenceTabs tab={blockTab} onTabChange={setBlockTab} /> : null}

      {showEmpty ? (
        <>
          <FirstDayEmpty onUploadFiles={onUploadFiles} isUploading={isUploading} />
        </>
      ) : (
        <>
          {showTree ? null : (
            <FacilityFilterStrip
              engagement={engagement}
              total={activeCount}
              counts={facilityCounts}
              active={facilityFilter}
              onSelect={(f) => setFacilityFilter((cur) => (cur === f ? null : f))}
            />
          )}

          {tree && showTree ? (
            <EvidenceTree
              docDetails={docDetails}
              onFacilityList={onFacilityList}
              onDocumentOrder={tree.onDocumentOrder}
              only={only}
              onlyLabel={only ? describeFilter(stateFilter ? facilityFilter : null, headerFilter, engagement) : undefined}
              onShownDocuments={setTreeIds}
              onClearOnly={() => {
                setFacilityFilter(null);
                setHeaderFilter(null);
              }}
              facilityStates={[
                { value: "multiple", label: "Multiple facilities" },
                { value: "none", label: "No facility" },
                { value: "unknown", label: "Not yet known" },
              ]}
              facilityState={facilityFilter}
              onFacilityState={(value) => setFacilityFilter(value as FacilityFilter)}
              openIds={tree.openIds}
              onOpenIdsChange={tree.onOpenIdsChange}
              onOpenSchedule={tree.onOpenSchedule}
              onMovePlacement={tree.onMovePlacement}
              onPlaceOnFacility={tree.onPlaceOnFacility}
              onCreateLine={tree.onCreateLine}
              onRenameLine={tree.onRenameLine}
              onDeleteLine={tree.onDeleteLine}
              onRenameFuel={tree.onRenameFuel}
              onDeleteFuel={tree.onDeleteFuel}
              rereads={tree.rereads}
              onRetryReread={tree.onRetryReread}
              onCreateFolder={tree.onCreateFolder}
              onRenameFolder={tree.onRenameFolder}
              onDeleteFolder={tree.onDeleteFolder}
              onSetDocumentFolder={tree.onSetDocumentFolder}
              onError={tree.onError}
              facilityId={tree.facilityId}
              onFacilityChange={tree.onFacilityChange}
              tab={blockTab}
              onTabChange={setBlockTab}
              engagement={engagement}
              reloadKey={treeReloadKey}
              onOpenExtraction={onOpenExtraction}
              openedArrivals={arrivals?.opened_document_ids}
              onAddToRequest={(documentId) => {
                const item = items.find((i) => i.documentId === documentId);
                if (item) setModalDoc(item);
                else flash("That document isn't in the list yet. Reload the page and try again.");
              }}
              hasRequest={(documentId) => latestAsk(asks, documentId) !== null}
              onOpenRequests={openRequests}
              onOpenMethodology={onOpenMethodology}
              writesEnabled={writesEnabled}
            />
          ) : showFilteredEmpty ? (
            <div className="s1-ws-empty" role="status">
              <p>No files match {describeFilter(facilityFilter, headerFilter, engagement)}.</p>
              <button
                className="s1-button"
                type="button"
                onClick={() => {
                  setFacilityFilter(null);
                  setHeaderFilter(null);
                }}
              >
                Clear filter
              </button>
            </div>
          ) : (
            <div className="s1-ws-groups">
              {groups.map((group) => {
                // A filter shows its matches; otherwise a type opens on click.
                const open = hasFilter || openTypes.has(group.type);
                const prepared = group.type === CLIENT_PREPARED_GROUP;
                const mix = statusMix(group.items);
                const counted = mix.filter((part) => part.role !== "na").reduce((sum, part) => sum + part.n, 0);
                const done = mix.find((part) => part.role === "resolved")?.n ?? 0;
                // Never round up to 100% while anything is still open.
                const pctDone = counted === 0 ? 0 : done === counted ? 100 : Math.floor((done / counted) * 100);
                const unresolved = group.type === "Type unresolved";
                return (
                  <section key={group.type} className={`s1-ws-gr${open ? " is-open" : ""}${unresolved ? " s1-ws-gr--warn" : ""}`}>
                    <div className="s1-ws-gr__head">
                      <button
                        className="s1-ws-gr__toggle"
                        type="button"
                        aria-expanded={open}
                        aria-label={`${open ? "Collapse" : "Expand"} ${group.type}`}
                        onClick={() => toggleType(group.type)}
                      >
                        <ChevronRight className="s1-ws-gr__caret" aria-hidden />
                      </button>
                      <span className="s1-ws-gr__type">
                        {group.type}
                        {prepared ? <span className="s1-ws-gr__tag">Inventory, not source evidence</span> : null}
                      </span>
                      <span className="s1-ws-gr__n">
                        {group.items.length} {group.items.length === 1 ? "document" : "documents"}
                      </span>
                      <span className="s1-ws-gr__bar" aria-hidden>
                        {mix.map((part) => (
                          <span key={part.role} className={`s1-ws-gr__seg s1-ws-gr__seg--${part.role}`} style={{ flexGrow: part.n }} />
                        ))}
                      </span>
                      <span className="s1-ws-gr__pct" title={`${done} of ${counted} extracted`}>
                        {pctDone}%
                      </span>
                      <span className="s1-ws-gr__mix">
                        {mix.map((part) => (
                          <span key={part.role} className={`s1-ws-gr__chip s1-ws-gr__chip--${part.role}`}>
                            {part.n} {part.label}
                          </span>
                        ))}
                      </span>
                    </div>
                    {open ? (
                      <div className="s1-table-wrap s1-ws-gr__body">
                        <table className="s1-table s1-ws-table">
                          <colgroup>
                            <col className="s1-ws-col-doc" />
                            <col className="s1-ws-col-fac" />
                            <col className="s1-ws-col-type" />
                            <col className="s1-ws-col-status" />
                            <col className="s1-ws-col-menu" />
                          </colgroup>
                          <thead>
                            <tr>
                              <th>Document</th>
                              <th>Facility</th>
                              <th>Type</th>
                              <th>Status</th>
                              <th aria-label="Actions"></th>
                            </tr>
                          </thead>
                          <tbody>
                            {group.items.map((item) => (
                              <Fragment key={item.documentId}>
                                <WorkspaceRow
                                  item={item}
                                  arrival={waitingRow(item.documentId)}
                                  arrivalOpened={arrivals?.opened_document_ids?.includes(item.documentId)}
                                  items={items}
                                  asks={asks}
                                  engagement={engagement}
                                  facilityChoices={facilityChoices}
                                  writesEnabled={writesEnabled}
                                  typeOptions={typeOptions}
                                  qualityChecks={qualityChecks}
                                  editing={editing?.id === item.documentId ? editing.field : null}
                                  menuOpen={openMenuId === item.documentId}
                                  onOpenExtraction={onOpenExtraction}
                                  onOpenRequests={openRequests}
                                  onStartEdit={(field) => setEditing({ id: item.documentId, field })}
                                  onSetType={setType}
                                  onSetFacility={setFacility}
                                  onStartNote={() => startNote(item.documentId)}
                                  onMenu={(open) => setOpenMenuId(open ? item.documentId : null)}
                                  onToggleExpand={() => toggleHistory(item.documentId)}
                                  onAddToRequests={() => setModalDoc(item)}
                                  onMarkDuplicate={() => markRelationship(item.documentId, "duplicate")}
                                  onMarkSupersedes={() => markRelationship(item.documentId, "supersedes")}
                                  onAnswersRequest={() => answersRequest(item.documentId)}
                                  onWithdraw={() => withdraw(item.documentId)}
                                  onReinstate={() => reinstate(item.documentId)}
                                />
                                {(supersededUnder.get(item.documentId) ?? []).map((old) => (
                                  <SupersededRow
                                    key={old.document_id}
                                    row={old}
                                    old={items.find((i) => i.documentId === old.document_id)}
                                    onOpenExtraction={onOpenExtraction}
                                  />
                                ))}
                                {noteFor === item.documentId ? (
                                  <tr className="s1-history-row">
                                    <td colSpan={5}>{noteEditor(item)}
                                    </td>
                                  </tr>
                                ) : null}
                                {relateFor?.documentId === item.documentId ? (
                                  <tr className="s1-history-row">
                                    <td colSpan={5}>{relateEditor(item, relateFor.kind)}
                                    </td>
                                  </tr>
                                ) : null}
                                {expandedIds.includes(item.documentId) ? (
                                  <tr className="s1-history-row">
                                    <td colSpan={5}>{historyOf(item)}</td>
                                  </tr>
                                ) : null}
                              </Fragment>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    ) : null}
                  </section>
                );
              })}
            </div>
          )}
        </>
      )}

      {modalDoc ? (
        <AddToRequestsModal
          target={workspaceTarget(modalDoc, engagement.reportingPeriod.start, fuels?.get(modalDoc.documentId))}
          engagement={engagement}
          onCancel={() => setModalDoc(null)}
          onAdd={submitAsk}
          serverRecordsActor={serverRecordsActor}
        />
      ) : null}

      {withdrawing ? (
        <ConfirmDialog
          title="Withdraw this document?"
          message={`${items.find((i) => i.documentId === withdrawing)?.filename ?? "This document"} stays in the list, greyed, and the action is logged. You can reinstate it.`}
          confirmLabel="Withdraw"
          onConfirm={() => confirmWithdraw(withdrawing)}
          onCancel={() => setWithdrawing(null)}
        />
      ) : null}

      {toast}
    </section>
  );
}

/* =============================== header =============================== */

function WorkspaceHeader({
  total,
  counts,
  activeFilter,
  onFilter,
  onUpload,
}: {
  total: number;
  counts: { needs: number; arrived: number; blocked: number };
  activeFilter: HeaderFilter;
  onFilter: (f: HeaderFilter) => void;
  onUpload?: () => void;
}) {
  return (
    <header className="s1-ws-header s1-ws-top">
      <div className="s1-ws-header__id">
        <h1>Supporting documents</h1>
        <span className="s1-ws-top__total">
          {total} {total === 1 ? "document" : "documents"}
        </span>
      </div>
      <div className="s1-ws-top__right">
        <div className="s1-ws-header__counts" role="group" aria-label="Show only">
          <CountFilter label="To review" tone="open" n={counts.needs} on={activeFilter === "needs"} onClick={() => onFilter("needs")} />
          <CountFilter label="New since last visit" tone="neutral" n={counts.arrived} on={activeFilter === "arrived"} onClick={() => onFilter("arrived")} />
          <CountFilter label="Blocked" tone="blocking" n={counts.blocked} on={activeFilter === "blocked"} onClick={() => onFilter("blocked")} />
        </div>
        {onUpload ? (
          <button className="s1-button s1-button--pri s1-ws-top__upload" type="button" onClick={onUpload}>
            <Upload aria-hidden /> Upload
          </button>
        ) : null}
      </div>
    </header>
  );
}

function CountFilter({
  label,
  n,
  on,
  tone = "neutral",
  onClick,
}: {
  label: string;
  n: number;
  on: boolean;
  tone?: "open" | "blocking" | "neutral";
  onClick: () => void;
}) {
  const figure = (
    <>
      <span className="s1-ws-count__dot" aria-hidden="true" />
      <span className="s1-ws-count__n">{n}</span>
      <span className="s1-ws-count__label">{label}</span>
    </>
  );
  return (
    <button
      className={`s1-ws-count s1-ws-count--${tone}${on ? " is-on" : ""}`}
      type="button"
      aria-pressed={on}
      onClick={onClick}
    >
      {figure}
    </button>
  );
}

function FacilityFilterStrip({
  engagement,
  total,
  counts,
  active,
  onSelect,
}: {
  engagement: EngagementConfig;
  total: number;
  counts: { map: Map<string, number>; multiple: number; none: number; unknown: number };
  active: FacilityFilter;
  onSelect: (f: FacilityFilter) => void;
}) {
  return (
    <div className="s1-ws-factabs" role="group" aria-label="Filter by facility">
      <FacilityTab label="All facilities" n={total} on={active === null} onClick={() => onSelect(null)} />
      {engagement.facilities.filter((f) => f.name.trim()).map((f) => (
        <FacilityTab
          key={f.facilityId}
          label={f.name}
          n={counts.map.get(f.facilityId) ?? 0}
          on={active === f.facilityId}
          onClick={() => onSelect(f.facilityId)}
        />
      ))}
      <FacilityTab label="Multiple facilities" n={counts.multiple} on={active === "multiple"} onClick={() => onSelect("multiple")} />
      <FacilityTab label="No facility" n={counts.none} on={active === "none"} onClick={() => onSelect("none")} />
      <FacilityTab label="Not yet known" n={counts.unknown} on={active === "unknown"} onClick={() => onSelect("unknown")} />
    </div>
  );
}

function FacilityTab({ label, n, on, onClick }: { label: string; n: number; on: boolean; onClick: () => void }) {
  return (
    <button className={`s1-ws-factab${on ? " is-on" : ""}`} type="button" aria-pressed={on} onClick={onClick}>
      {label} <span className="s1-ws-factab__n">{n}</span>
    </button>
  );
}

/* =============================== row =============================== */

/** A request's state as a status pill's tone. */
const ASK_ROLE: Record<string, string> = { not_yet_sent: "open", requested: "active", resolved: "resolved", withdrawn: "na" };

function WorkspaceRow(props: {
  item: EvidenceItem;
  /** A from-request document with values waiting (W-08): its tree row (fromRequest, valuesToAccept). */
  arrival?: (TreeDocRow & { fromRequest: NonNullable<TreeDocRow["fromRequest"]> }) | null;
  arrivalOpened?: boolean;
  items: EvidenceItem[];
  asks: Ask[];
  engagement: EngagementConfig;
  facilityChoices: FacilityOption[];
  writesEnabled: boolean;
  typeOptions: string[];
  qualityChecks?: QualityCheck[];
  editing: "type" | "facility" | null;
  menuOpen: boolean;
  onOpenExtraction: (id: string) => void;
  onOpenRequests: () => void;
  onStartEdit: (field: "type" | "facility") => void;
  onSetType: (id: string, type: string) => void;
  onSetFacility: (id: string, facilityId: string) => void;
  onStartNote: () => void;
  onMenu: (open: boolean) => void;
  onToggleExpand: () => void;
  onAddToRequests: () => void;
  onMarkDuplicate: () => void;
  onMarkSupersedes: () => void;
  onAnswersRequest: () => void;
  onWithdraw: () => void;
  onReinstate: () => void;
}) {
  const { item, items, asks, engagement } = props;
  const assign = useAssignTask();
  const withdrawn = item.disposition === "withdrawn";
  const proc = processingDisplay(item);
  const isOutsidePeriod = periodOutsideYear(item, engagement);
  const addOutsidePeriodPill = isOutsidePeriod && proc.role === "resolved";
  const issues = [
    ...issueLines(item, items, engagement).filter((line) => line !== proc.sub && (addOutsidePeriodPill ? line !== "Period outside reporting year" : true)),
    ...(withdrawn
      ? []
      : qualityIssueLines(props.qualityChecks, item.documentId, (id) => items.find((d) => d.documentId === id)?.filename ?? id)),
  ];
  const ask = latestAsk(asks, item.documentId);
  const notes = item.notes ?? [];
  const period = item.periodStart && item.periodEnd ? formatPeriod(item.periodStart, item.periodEnd) : null;
  const ext = fileExt(item.filename);

  return (
    <tr className={withdrawn ? "s1-row-withdrawn" : props.arrival ? "s1-ws-row--new" : ""}>
      {/* Document: file type tag, name (opens its extraction), period, and markers for notes and requests */}
      <td>
        <div className="s1-ws-doc-cell">
          <span className={`s1-ws-doc-tag s1-ws-doc-tag--${ext}`} aria-hidden>{ext.toUpperCase()}</span>
          <div className="s1-ws-doc-info">
            <button className="s1-doc-link s1-ws-doc-name" type="button" onClick={() => props.onOpenExtraction(item.documentId)}>
              {item.filename}
            </button>
            <div className="s1-ws-docmeta">
              {props.arrival ? <ArrivalMeta from={props.arrival.fromRequest} opened={props.arrivalOpened} /> : null}
              {period ? <span>{period}</span> : null}
              {notes.length ? (
                <button className="s1-chip s1-ws-marker" type="button" onClick={props.onToggleExpand} title={notes[notes.length - 1].text}>
                  <StickyNote aria-hidden /> {notes.length} {notes.length === 1 ? "note" : "notes"}
                </button>
              ) : null}
              {ask ? (
                <button className={`s1-state s1-state--${ASK_ROLE[ask.state] ?? "na"} s1-ws-marker`} type="button" onClick={props.onOpenRequests}>
                  <Send aria-hidden /> {askLabel(ask)}
                </button>
              ) : null}
            </div>
          </div>
        </div>
      </td>

      {/* Facility: the picker sits inline while it is not known */}
      <td>
        {props.writesEnabled && (props.editing === "facility" || (item.facilityState === "unresolved" && props.facilityChoices.length)) ? (
          <Dropdown
            ariaLabel="Set facility"
            value={item.facilityId ?? ""}
            placeholder="Choose facility"
            onChange={(next) => props.onSetFacility(item.documentId, next)}
            options={props.facilityChoices.map((f) => ({ value: f.facilityId, label: f.name }))}
          />
        ) : (
          <FacilityCell item={item} />
        )}
      </td>

      {/* Type: the picker sits inline while it is not confirmed */}
      <td>
        {props.writesEnabled &&
        (props.editing === "type" ||
          item.detectedType == null ||
          (!item.typeConfirmed && (item.typeReviewBand === "needs_review" || item.typeReviewBand === "cannot_determine"))) ? (
          <div className="s1-ws-setcell">
            <Dropdown
              ariaLabel="Set document type"
              value={item.detectedType ?? ""}
              placeholder="Choose type"
              onChange={(next) => props.onSetType(item.documentId, next)}
              options={props.typeOptions.map((t) => ({ value: t, label: t }))}
            />
            {item.detectedType != null && !item.typeConfirmed ? (
              <button
                className="s1-linklike s1-ws-confirm"
                type="button"
                onClick={() => props.onSetType(item.documentId, item.detectedType as string)}
              >
                Confirm this type
              </button>
            ) : null}
          </div>
        ) : (
          <span>{item.detectedType ?? "Type unresolved"}</span>
        )}
        <AiTypeNote item={item} />
      </td>

      {/* Status: processing state, plus amber "Outside period" pill when extracted but dated outside year */}
      <td>
        {props.arrival ? (
          <ArrivalAction waiting={props.arrival.valuesToAccept ?? 0} onReview={() => props.onOpenExtraction(item.documentId)} />
        ) : (
          <>
            <span className={`s1-state s1-state--${proc.role}`}>{proc.label}</span>
            {addOutsidePeriodPill ? <span className="s1-state s1-state--open">Outside period</span> : null}
            {(proc.sub || issues.length) ? (
              <div className="s1-ws-issues">
                {[proc.sub, ...issues].filter(Boolean).map((line) => (
                  <div key={line as string}>{line}</div>
                ))}
              </div>
            ) : null}
          </>
        )}
      </td>

      <td>
        <div className="s1-ws-actions">
        {withdrawn ? null : (
          <button
            className="s1-button s1-button--icon"
            type="button"
            aria-label={`Add to request for ${item.filename}`}
            title="Add to request"
            disabled={!props.writesEnabled}
            onClick={props.onAddToRequests}
          >
            <IconSend size={18} aria-hidden />
          </button>
        )}
        <RowMenu
          item={item}
          hasAsk={Boolean(ask)}
          isOpen={props.menuOpen}
          onOpenChange={props.onMenu}
          onAssign={
            assign
              ? () =>
                  assign({
                    kind: "Document",
                    label: item.filename,
                    target: { kind: "document", item_id: item.documentId },
                    title: `Review ${item.filename}`,
                  })
              : undefined
          }
          onOpenRequests={props.onOpenRequests}
          onSetType={() => props.onStartEdit("type")}
          onSetFacility={() => props.onStartEdit("facility")}
          onAddNote={props.onStartNote}
          onMarkDuplicate={props.onMarkDuplicate}
          onMarkSupersedes={props.onMarkSupersedes}
          onAnswersRequest={props.onAnswersRequest}
          onWithdraw={props.onWithdraw}
          onReinstate={props.onReinstate}
          onHistory={props.onToggleExpand}
        />
        </div>
      </td>
    </tr>
  );
}

/** The document a from-request document replaced, right under it: struck through, kept on record, read-only. */
function SupersededRow({ row, old, onOpenExtraction }: { row: TreeDocRow; old: EvidenceItem | undefined; onOpenExtraction: (id: string) => void }) {
  const ext = fileExt(row.file_name);
  return (
    <tr className="s1-ws-row--superseded">
      <td>
        <div className="s1-ws-doc-cell">
          <span className={`s1-ws-doc-tag s1-ws-doc-tag--${ext}`} aria-hidden>{ext.toUpperCase()}</span>
          <div className="s1-ws-doc-info">
            <button className="s1-doc-link s1-ws-doc-name s1-arrival__old" type="button" onClick={() => onOpenExtraction(row.document_id)}>
              {row.file_name}
            </button>
            <div className="s1-ws-docmeta">
              <SupersededMeta />
            </div>
          </div>
        </div>
      </td>
      <td>{old ? <FacilityCell item={old} /> : null}</td>
      <td>{old?.detectedType ?? null}</td>
      <td className="s1-arrival__by">{valuesText(row.values)}</td>
      <td />
    </tr>
  );
}

function askLabel(ask: Ask): string {
  if (ask.state === "not_yet_sent") return "In requests, not sent";
  if (ask.state === "requested") return `Requested · #${ask.requestNumber}`;
  if (ask.state === "resolved") return "Request closed";
  return "Request withdrawn";
}

/** The type group's mix, one bucket per document, most urgent first. */
function statusMix(items: EvidenceItem[]): Array<{ role: string; label: string; n: number }> {
  const buckets = [
    { role: "blocking", label: "blocked", n: 0 },
    { role: "open", label: "to review", n: 0 },
    { role: "active", label: "extracting", n: 0 },
    { role: "resolved", label: "extracted", n: 0 },
    { role: "na", label: "withdrawn", n: 0 },
  ];
  const bump = (role: string) => {
    const bucket = buckets.find((b) => b.role === role);
    if (bucket) bucket.n += 1;
  };
  for (const item of items) {
    if (item.disposition === "withdrawn") bump("na");
    else if (isBlocked(item)) bump("blocking");
    else if (needsYou(item)) bump("open");
    else if (item.processingState === "extracted") bump("resolved");
    else bump("active");
  }
  return buckets.filter((b) => b.n > 0);
}

function FacilityCell({ item }: { item: EvidenceItem }) {
  if (item.facilityState === "resolved") {
    return (
      <span title={item.facilitySource === "reviewer" ? "Chosen by the reviewer" : "Matched by name or address"}>
        {item.facilityName}
      </span>
    );
  }
  if (item.facilityState === "multiple") return <span>{item.facilityCount ?? 2} facilities</span>;
  if (item.facilityState === "not_facility_scoped") return <span title="Entity-level document">No facility</span>;
  return <span className="s1-muted">Not yet known</span>;
}

function NoteEditor({
  filename,
  draft,
  onDraft,
  onSave,
  onCancel,
}: {
  filename: string;
  draft: string;
  onDraft: (v: string) => void;
  onSave: () => void;
  onCancel: () => void;
}) {
  return (
    <div className="s1-ws-noteedit">
      <input
        className="s1-input"
        value={draft}
        autoFocus
        aria-label={`Note on ${filename}`}
        placeholder={`Note on ${filename}`}
        onChange={(e) => onDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") onSave();
          if (e.key === "Escape") onCancel();
        }}
      />
      <button className="s1-button s1-button--pri s1-button--compact" type="button" disabled={!draft.trim()} onClick={onSave}>
        Save note
      </button>
      <button className="s1-linklike" type="button" onClick={onCancel}>
        Cancel
      </button>
    </div>
  );
}

function RowMenu({
  item,
  hasAsk,
  isOpen,
  onOpenChange,
  onAssign,
  onOpenRequests,
  onSetType,
  onSetFacility,
  onAddNote,
  onMarkDuplicate,
  onMarkSupersedes,
  onAnswersRequest,
  onWithdraw,
  onReinstate,
  onHistory,
}: {
  item: EvidenceItem;
  hasAsk: boolean;
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  /** Absent where assigning is not available (the demo site). */
  onAssign?: () => void;
  onOpenRequests: () => void;
  onSetType: () => void;
  onSetFacility: () => void;
  onAddNote: () => void;
  onMarkDuplicate: () => void;
  onMarkSupersedes: () => void;
  onAnswersRequest: () => void;
  onWithdraw: () => void;
  onReinstate: () => void;
  onHistory: () => void;
}) {
  const first: ActionMenuEntry[] =
    item.disposition === "withdrawn"
      ? []
      : [
          ...(hasAsk ? [{ label: "View in requests", action: onOpenRequests, icon: <IconSend size={16} /> }] : []),
          ...(onAssign ? [{ label: "Assign to…", action: onAssign, icon: <UserPlus size={16} /> }] : []),
        ];
  const own = documentEntries(item, {
    writesEnabled: true,
    onSetType,
    onSetFacility,
    onAddNote,
    onMarkDuplicate,
    onMarkSupersedes,
    onAnswersRequest,
    onWithdraw,
    onReinstate,
    onHistory,
  });
  const entries = [...first, ...own.map((entry, at) => (at === 0 && first.length ? { ...entry, separator: true } : entry))];

  return <ActionMenu label={`Actions for ${item.filename}`} entries={entries} isOpen={isOpen} onOpenChange={onOpenChange} />;
}

/** The actions on a document that change or show its record; the tree's "…" menu and the table's both list them. */
function documentEntries(
  item: EvidenceItem,
  on: {
    writesEnabled: boolean;
    onSetType: () => void;
    onSetFacility: () => void;
    onAddNote: () => void;
    onMarkDuplicate: () => void;
    onMarkSupersedes: () => void;
    onAnswersRequest: () => void;
    onWithdraw: () => void;
    onReinstate: () => void;
    onHistory: () => void;
  },
): ActionMenuEntry[] {
  const disabled = !on.writesEnabled;
  return item.disposition === "withdrawn"
    ? [
        { label: "History", action: on.onHistory, icon: <IconActivity size={16} /> },
        { label: "Reinstate document", action: on.onReinstate, disabled },
      ]
    : [
        { label: "Set type", action: on.onSetType, icon: <IconTag size={16} />, disabled },
        { label: "Set facility", action: on.onSetFacility, icon: <IconBuilding size={16} />, disabled },
        { label: "Add note", action: on.onAddNote, icon: <IconNote size={16} />, disabled },
        { label: "Mark duplicate of…", action: on.onMarkDuplicate, icon: <IconCopy size={16} />, separator: true, disabled },
        { label: "Mark supersedes…", action: on.onMarkSupersedes, icon: <IconLayoutSplit size={16} />, disabled },
        { label: "Answers request", action: on.onAnswersRequest, icon: <IconCheckCircle size={16} />, disabled },
        { label: "History", action: on.onHistory, icon: <IconActivity size={16} />, separator: true },
        { label: "Withdraw", action: on.onWithdraw, icon: <IconTrash size={16} />, danger: true, separator: true, disabled },
      ];
}

/** A tree row's facility, type, status, issues, notes and request: what the table's columns showed. A file read with
 *  nothing wrong says nothing about its status: the row's accepted count does. */
function DocumentMeta({
  item,
  items,
  asks,
  engagement,
  writesEnabled,
  typeOptions,
  qualityChecks,
  editing,
  arrived,
  excluded,
  placed,
  facilityChoices,
  onSetType,
  onSetFacility,
  onToggleHistory,
  onOpenRequests,
}: {
  item: EvidenceItem;
  items: EvidenceItem[];
  asks: Ask[];
  engagement: EngagementConfig;
  writesEnabled: boolean;
  typeOptions: string[];
  qualityChecks?: QualityCheck[];
  editing: "type" | "facility" | null;
  /** The row already offers the values that arrived from a request: no status beside it. */
  arrived: boolean;
  /** Under Excluded documents: the row says why, so no status or issues. */
  excluded: boolean;
  /** The tree's row is already on a facility. */
  placed?: boolean;
  facilityChoices: FacilityOption[];
  onSetType: (id: string, type: string) => void;
  onSetFacility: (id: string, facilityId: string) => void;
  onToggleHistory: () => void;
  onOpenRequests: () => void;
}) {
  const withdrawn = item.disposition === "withdrawn";
  const proc = processingDisplay(item);
  const outside = periodOutsideYear(item, engagement) && proc.role === "resolved";
  const issues = [
    ...issueLines(item, items, engagement).filter((line) => line !== proc.sub && !(outside && line === "Period outside reporting year")),
    ...(withdrawn ? [] : qualityIssueLines(qualityChecks, item.documentId, (id) => items.find((d) => d.documentId === id)?.filename ?? id)),
  ];
  const ask = latestAsk(asks, item.documentId);
  const notes = item.notes ?? [];
  // A choice that is only the reviewer's stays changeable until the server places the document.
  const pickFacility =
    writesEnabled &&
    (editing === "facility" ||
      (!excluded && !placed && (item.facilityState === "unresolved" || item.facilitySource === "reviewer") && facilityChoices.length > 0));
  const pickType =
    writesEnabled &&
    (editing === "type" ||
      (!excluded &&
        (item.detectedType == null ||
          (!item.typeConfirmed && (item.typeReviewBand === "needs_review" || item.typeReviewBand === "cannot_determine")))));
  return (
    <>
      {pickType ? (
        <span className="s1-ws-setcell">
          <Dropdown
            ariaLabel="Set document type"
            value={item.detectedType ?? ""}
            placeholder="Choose type"
            onChange={(next) => onSetType(item.documentId, next)}
            options={typeOptions.map((t) => ({ value: t, label: t }))}
          />
          {item.detectedType != null && !item.typeConfirmed ? (
            <button className="s1-linklike s1-ws-confirm" type="button" onClick={() => onSetType(item.documentId, item.detectedType as string)}>
              Confirm this type
            </button>
          ) : null}
        </span>
      ) : (
        <span>{item.detectedType ?? "Type unresolved"}</span>
      )}
      <AiTypeNote item={item} />
      {pickFacility ? (
        <Dropdown
          ariaLabel="Set facility"
          value={item.facilityId ?? ""}
          placeholder="Choose facility"
          onChange={(next) => onSetFacility(item.documentId, next)}
          options={facilityChoices.map((f) => ({ value: f.facilityId, label: f.name }))}
        />
      ) : excluded || (!placed && item.facilityState !== "resolved") ? (
        <FacilityCell item={item} />
      ) : null}
      {excluded || arrived ? null : (
        <>
          {proc.role === "resolved" ? null : <span className={`s1-state s1-state--${proc.role}`}>{proc.label}</span>}
          {outside ? <span className="s1-state s1-state--open">Outside period</span> : null}
          {proc.sub || issues.length ? (
            <span className="s1-ws-issues">
              {[proc.sub, ...issues].filter(Boolean).map((line) => (
                <span key={line as string}>{line}</span>
              ))}
            </span>
          ) : null}
        </>
      )}
      {notes.length ? (
        <button className="s1-chip s1-ws-marker" type="button" onClick={onToggleHistory} title={notes[notes.length - 1].text}>
          <StickyNote aria-hidden /> {notes.length} {notes.length === 1 ? "note" : "notes"}
        </button>
      ) : null}
      {ask ? (
        <button className={`s1-state s1-state--${ASK_ROLE[ask.state] ?? "na"} s1-ws-marker`} type="button" onClick={onOpenRequests}>
          <Send aria-hidden /> {askLabel(ask)}
        </button>
      ) : null}
    </>
  );
}

/* ======================= Add to requests target ======================= */

export function workspaceTarget(item: EvidenceItem, periodStart: string, fuels: string[] = []): AddToRequestsTarget {
  const facility = facilityLabel(item);
  const period = periodLabel(item);
  const arrival = item.answeredRequestNumber != null ? `Answered request ${item.answeredRequestNumber}` : "Uploaded";
  return {
    origin: "workspace_document",
    documentId: item.documentId,
    itemLabel: item.filename,
    facilityName: item.facilityName,
    period,
    arrival,
    headerLine: `${item.filename} · ${facility} · ${arrival} · ${formatDate(item.uploadedAt)}`,
    defaultType: preselectType(item, periodStart),
    // About: the document, with its fuel, and its facility when it has one.
    about: [item.filename, fuels.join(", "), item.facilityName].filter(Boolean).join(" · "),
    prefill: `${item.filename}: `,
  };
}

/* =============================== states =============================== */

function FirstDayEmpty({ onUploadFiles, isUploading }: { onUploadFiles?: (pick: UploadPick) => void; isUploading: boolean }) {
  const [drag, setDrag] = useState(false);
  return (
    <div
      className={`s1-band s1-upload s1-ws-firstday ${drag ? "s1-upload--drag" : ""} ${isUploading ? "s1-upload--busy" : ""}`}
      onDragOver={(e) => {
        e.preventDefault();
        setDrag(true);
      }}
      onDragLeave={() => setDrag(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDrag(false);
        if (e.dataTransfer.files.length && onUploadFiles) void pickFromDrop(e.dataTransfer).then(onUploadFiles);
      }}
    >
      <div>
        <h3>No documents yet</h3>
        <div className="s1-muted">Drop the client&rsquo;s package here to start.</div>
      </div>
      <label className="s1-button">
        {isUploading ? "Uploading" : "Choose files"}
        <input
          className="s1-file-input"
          type="file"
          multiple
          accept={UPLOAD_PICKER_ACCEPT}
          onChange={(e) => {
            if (e.target.files?.length && onUploadFiles) onUploadFiles(pickFromFileList(e.target.files));
          }}
        />
      </label>
    </div>
  );
}

function RowRecord({ item, intents }: { item: EvidenceItem; intents: SessionAuditEntry[] }) {
  const notes = item.notes ?? [];
  return (
    <div className="s1-ws-record">
      {notes.length > 0 ? (
        <div className="s1-ws-record__notes">
          <strong>Notes</strong>
          {notes.map((n) => (
            <div key={n.id}>
              <span className="s1-num s1-muted">
                {n.author} · {formatDate(n.at)}
              </span>{" "}
              {n.text}
            </div>
          ))}
        </div>
      ) : null}
      <div className="s1-ws-record__log">
        <strong>History</strong>
        <div>
          <span className="s1-num s1-muted">
            {item.uploadedBy.name} · {formatDate(item.uploadedAt)}
          </span>{" "}
          {item.answeredRequestNumber != null ? `uploaded it, answering request ${item.answeredRequestNumber}` : "uploaded it"}
        </div>
        {intents.length === 0 ? null : (
          [...intents].reverse().map((a) => (
            <div key={a.entryId}>
              <span className="s1-num s1-muted">
                {a.actor.name} · {new Date(a.timestamp).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
              </span>{" "}
              {a.action.replaceAll("_", " ")}
            </div>
          ))
        )}
      </div>
    </div>
  );
}

/* =============================== helpers =============================== */

function groupByType(items: EvidenceItem[]): Array<{ type: string; items: EvidenceItem[] }> {
  const map = new Map<string, EvidenceItem[]>();
  for (const item of items) {
    const detected = item.detectedType ?? "Type unresolved";
    const type = CLIENT_PREPARED_SET.has(detected) ? CLIENT_PREPARED_GROUP : detected;
    map.set(type, [...(map.get(type) ?? []), item]);
  }
  const order = (t: string) => {
    if (t === CLIENT_PREPARED_GROUP) return 0.5; // after "Type unresolved"
    const i = TYPE_ORDER.indexOf(t);
    return i === -1 ? TYPE_ORDER.length : i;
  };
  return Array.from(map.entries())
    .map(([type, group]) => ({ type, items: sortDocs(group) }))
    .sort((a, b) => order(a.type) - order(b.type));
}

function sortDocs(items: EvidenceItem[]): EvidenceItem[] {
  return [...items].sort((a, b) => (a.periodStart ?? "").localeCompare(b.periodStart ?? ""));
}

function fileExt(name: string): string {
  const parts = name.split(".");
  if (parts.length < 2) return "file";
  const ext = parts.pop()!.toLowerCase();
  if (ext === "jpeg") return "jpg";
  if (ext === "doc") return "docx";
  if (ext === "xls") return "xlsx";
  return ext;
}

/** Blocked, and not being read again: a row that is being read says so, and its earlier failure
 *  is not shown or counted until the read ends. */
export function isBlocked(item: EvidenceItem): boolean {
  return item.processingState === "blocked" && !item.reading;
}

function needsYou(item: EvidenceItem): boolean {
  if (item.disposition !== "active") return false;
  if (item.reading) return false;
  if (item.processingState === "blocked") return true;
  if (item.detectedType == null || item.typeReviewBand === "cannot_determine" || item.typeReviewBand === "needs_review")
    return true;
  if (item.facilityState === "unresolved") return true;
  if (item.heldReason) return true;
  if (item.relationships.length > 0) return true;
  if (item.processingState === "extracted" && item.fieldsExpectedDisplay != null && item.fieldsExtracted < item.fieldsExpectedDisplay)
    return true;
  return false;
}

function processingDisplay(item: EvidenceItem): { role: string; label: string; sub: string | null } {
  if (item.disposition === "withdrawn") return { role: "na", label: "Withdrawn", sub: null };
  if (item.reading)
    return { role: "active", label: "Reading…", sub: item.reading === "queued" ? "Waiting to be read" : null };
  if (item.processingState === "blocked") return { role: "blocking", label: "Blocked", sub: item.haltReason };
  if (item.processingState === "extracted" && item.heldReason)
    return { role: "open", label: "Held for a person", sub: item.heldReason };
  if (item.processingState === "extracted" && item.unreadPages)
    return { role: "open", label: "Partly read", sub: `Pages ${item.unreadPages} could not be read` };
  if (
    item.processingState === "extracted" &&
    item.fieldsExpectedDisplay != null &&
    item.fieldsExtracted < item.fieldsExpectedDisplay
  ) {
    const missing = item.missingFields && item.missingFields.length > 0 ? item.missingFields.join(", ") : null;
    return {
      role: "open",
      label: "Partially extracted",
      sub: missing ? `Not found: ${missing}` : `${item.fieldsExtracted} of ${item.fieldsExpectedDisplay} fields`,
    };
  }
  if (item.processingState === "extracted") return { role: "resolved", label: "Extracted", sub: null };
  if (item.processingState === "typed" || item.processingState === "ingested")
    return { role: "active", label: "Extracting", sub: null };
  return { role: "active", label: "Uploading", sub: null };
}

function issueLines(item: EvidenceItem, all: EvidenceItem[], engagement: EngagementConfig): string[] {
  if (item.disposition === "withdrawn") return [];
  const lines: string[] = [];
  if (isBlocked(item) && item.haltReason) lines.push(item.haltReason);
  if (item.processingState === "extracted" && item.heldReason) lines.push(item.heldReason);
  if (
    item.processingState === "extracted" &&
    item.fieldsExpectedDisplay != null &&
    item.fieldsExtracted < item.fieldsExpectedDisplay &&
    item.missingFields &&
    item.missingFields.length > 0
  ) {
    lines.push(`Not found: ${item.missingFields.join(", ")}`);
  }
  for (const rel of item.relationships) {
    const other = all.find((d) => d.documentId === rel.otherDocumentId);
    const name = other?.filename ?? rel.otherDocumentId;
    if (rel.kind === "duplicate") lines.push(`Duplicate of ${name}`);
    else if (rel.kind === "conflicting_value") lines.push(`Conflicts with ${name}`);
    else if (rel.kind === "supersedes") lines.push(`Supersedes ${name}`);
    else if (rel.kind === "superseded_by") lines.push(`Superseded by ${name}`);
  }
  if (periodOutsideYear(item, engagement)) lines.push("Period outside reporting year");
  return lines;
}

function periodOutsideYear(item: EvidenceItem, engagement: EngagementConfig): boolean {
  if (item.periodState !== "resolved" || !item.periodStart || !item.periodEnd) return false;
  // A date the engagement has not set yet bounds nothing.
  const { start, end } = engagement.reportingPeriod;
  return Boolean((start && item.periodEnd < start) || (end && item.periodStart > end));
}

function latestAsk(asks: Ask[], documentId: string): Ask | null {
  const forDoc = asks.filter((a) => a.source.documentId === documentId);
  return forDoc.length ? forDoc[forDoc.length - 1] : null;
}

/** The request type offered first. A document dated before the engagement's reporting period starts is one to replace. */
export function preselectType(item: EvidenceItem, periodStart: string): RequestType {
  if (
    item.processingState === "blocked" ||
    (item.processingState === "extracted" &&
      item.fieldsExpectedDisplay != null &&
      item.fieldsExtracted < item.fieldsExpectedDisplay) ||
    (item.periodStart != null && Boolean(periodStart) && item.periodStart < periodStart)
  ) {
    return "replace_document";
  }
  // On a clean extracted row nothing is missing; the verifier is asking about
  // something she doubts.
  return "clarify";
}

function facilityLabel(item: EvidenceItem): string {
  if (item.facilityState === "resolved") return item.facilityName ?? "facility";
  if (item.facilityState === "multiple") return "multiple facilities";
  if (item.facilityState === "not_facility_scoped") return "entity-level";
  return "not yet known";
}

function periodLabel(item: EvidenceItem): string {
  if (item.periodStart && item.periodEnd) return formatPeriod(item.periodStart, item.periodEnd);
  if (item.periodState === "spans_multiple") return "spans multiple periods";
  return "period not yet known";
}

function raisedByDefault(engagement: EngagementConfig) {
  const team = engagement.engagementTeam ?? [];
  const signed = team.find((m) => m.login === engagement.signedInLogin);
  return signed ?? team[0] ?? { name: "You", login: "you" };
}

function hasFacilityState(item: EvidenceItem, state: FacilityFilter): boolean {
  if (state === "multiple") return item.facilityState === "multiple";
  if (state === "none") return item.facilityState === "not_facility_scoped";
  return item.facilityState === "unresolved";
}

function describeFilter(facility: FacilityFilter, header: HeaderFilter, engagement: EngagementConfig): string {
  const parts: string[] = [];
  if (facility) {
    if (facility === "multiple") parts.push("Multiple facilities");
    else if (facility === "none") parts.push("No facility");
    else if (facility === "unknown") parts.push("Not yet known");
    else parts.push(engagement.facilities.find((f) => f.facilityId === facility)?.name ?? "facility");
  }
  if (header === "needs") parts.push("To review");
  if (header === "arrived") parts.push("Arrived since last visit");
  if (header === "blocked") parts.push("Blocked");
  return parts.join(" + ") || "this filter";
}

function formatDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}
