"use client";

import { NOT_IN_SCOPE_FOR_ENGAGEMENT } from "../utils/lockedCategories";
import { ChevronRight, PanelsTopLeft, Plus } from "lucide-react";
import { IconBuilding, IconDocument, IconExpandAll, IconCollapseAll, IconLock, IconPlus, IconSend, IconTag, IconTrash } from "./icons";

import { Dropdown } from "./Dropdown";
import { useWindowedRows } from "../hooks/useWindowedRows";
import { Fragment, useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";

import {
  requestRowsOf,
  BLOCK_SUMMARY,
  BLOCK_UNASSIGNED,
  SUPPORTING_UNASSIGNED,
  getEvidenceTree,
  isGeneralKey,
  lineTitle,
  treeLineTitle,
  type CalculationFamily,
  type CalculationLine,
  type EvidenceLineSetting,
  dismissLineSuggestion,
  suggestEvidenceLines,
  type EvidenceTab,
  type EvidenceTree as EvidenceTreeData,
  type Placement,
  type RereadChoice,
  type TreeCategory,
  type TreeCounts,
  type TreeDocRow,
  type TreeFolder,
  type TreeLevel2,
  type TreeLineNode,
  type TreeScope,
  waitingFromRequest,
} from "../api/evidenceTree";
import { ApiError } from "../../../lib/api";
import { getMethodologyReview, type FacilityList } from "../api/methodologyReview";
import { factsReadByDocument } from "../utils/methodologyFacts";
import { userFacingApiError } from "../api/s1Backend";
import type { EngagementConfig, FacilityOption } from "../types";
import { addedByText, createdByText, formatPeriod } from "../utils/formatPeriod";
import { rowClick } from "../utils/rowClick";
import { useAssignTask } from "../../tasks/AssignTaskContext";
import { ActionMenu, type ActionMenuEntry } from "./ActionMenu";
import { shownFacilities } from "./FacilitiesEditor";
import { treeOrder, type ListedDocument } from "../document-panel/order";
import { SummaryAccept } from "./SummaryAccept";
import { SignOffControl } from "./SignOff";
import { AiFacilityNote } from "./AiFacilityNote";
import { ContainerStateSurface } from "./ContainerStateSurface";
import { Dialog } from "./Dialog";
import { ArrivalAction, ArrivalMeta, NewDot, SupersededMeta, valuesText as arrivalValuesText } from "./RequestArrivals";

/**
 * The Evidence page in backend mode: one tree, Scope > Category > fuel > calculation line, with the
 * summary documents and the unassigned ones above it. Every count comes from the backend (a facility
 * filter asks the backend for the filtered, recounted tree). A row folds open to what is under it;
 * what is open is kept by the app, so it survives a visit to a document or a schedule.
 */

/** A re-read the reviewer's move asked for, by document id: reading now, or failed (the document stays where it was moved). */
export interface RereadState {
  typeId: string;
  typeName: string;
  status: "reading" | "failed";
  message?: string;
}

/** What the page knows about a document beyond the tree: shown and acted on from its row. */
export interface TreeDocDetails {
  /** `rowId` names the row: a document can be on several. */
  meta: (documentId: string, rowId: string, row: { arrived: boolean; excluded: boolean; placed?: boolean }) => ReactNode;
  /** The facility the reviewer chose for a document, by name; null when they chose none. */
  chosenFacility: (documentId: string) => string | null;
  /** The "…" entries for the document's type, facility, notes, relationships, history and withdrawal. */
  menu: (documentId: string, rowId: string) => ActionMenuEntry[];
  /** What the row opened: the note field, the relationship question or the history. */
  panel: (documentId: string, rowId: string) => ReactNode;
  /** The type and facility of a replaced document. */
  superseded: (documentId: string) => ReactNode;
}

export interface EvidenceTreeProps {
  engagement: EngagementConfig;
  /** The facilities Methodology review shows, accepted or still waiting for its Accept; told when they are read. */
  onFacilityList?: (facilities: FacilityOption[]) => void;
  /** PRO-181: told of the document rows in the order they are drawn, for the panel's previous and next document. */
  onDocumentOrder?: (documents: ListedDocument[]) => void;
  /** Changes when the evidence changes (a read finished, a file arrived): the tree loads again. */
  reloadKey: string;
  /** The facility the tree is filtered to, or null for all. Kept by the app. */
  facilityId: string | null;
  onFacilityChange: (facilityId: string | null) => void;
  /** The selected tab, kept by the app like the open rows so it survives a visit to a document or a schedule.
   *  The facility filter belongs to the Supporting evidence tab only. Without it the tree keeps its own. */
  tab?: EvidenceTab;
  onTabChange?: (tab: EvidenceTab) => void;
  docDetails?: TreeDocDetails;
  /** Only these documents show, on both tabs' blocks (the page's counts, the facility states); null: all. */
  only?: ReadonlySet<string> | null;
  /** What `only` is filtering by, for when nothing matches. */
  onlyLabel?: string;
  /** Told the documents the tree on screen lists, so the page's counts are of what their filter would show. */
  onShownDocuments?: (ids: ReadonlySet<string>) => void;
  onClearOnly?: () => void;
  /** Choices of the facility filter that are not one facility. */
  facilityStates?: { value: string; label: string }[];
  facilityState?: string | null;
  onFacilityState?: (value: string | null) => void;
  /** Ids of the open rows, or null to start from the default (scopes open). */
  openIds: string[] | null;
  onOpenIdsChange: (ids: string[]) => void;
  onOpenExtraction: (documentId: string, lineKey?: string) => void;
  /** Opens the Add to requests window for a document. */
  onAddToRequest: (documentId: string) => void;
  /** Whether a document is already in a request; its menu then offers "View in requests". */
  hasRequest?: (documentId: string) => boolean;
  onOpenRequests?: () => void;
  onOpenSchedule: (lineKey: string) => void;
  /** Opens Methodology review, where the facts read from a summary document are and where it can be read. */
  onOpenMethodology?: () => void;
  /** Saves one move of one placement; rejects with the reason when it did not save. */
  onMovePlacement: (documentId: string, move: Placement, reread?: RereadChoice) => Promise<void>;
  /** The reviewer takes Claude's facility suggestion: places the document on that Setup facility (their own decision,
   *  audited on the server); rejects with the reason when it did not save. */
  onPlaceOnFacility?: (documentId: string, facilityId: string) => Promise<void>;
  /** The three line actions run on the server, each with its own audit event; they reject with the reason. */
  onCreateLine: (entry: EvidenceLineSetting) => Promise<void>;
  onRenameLine: (line: CalculationLine, label: string) => Promise<void>;
  /** Resolves with how many documents moved to Unassigned supporting evidence. */
  onDeleteLine: (line: CalculationLine) => Promise<number>;
  /** Fuel (Level 2) actions, each run by the server with its own audit event; they reject with the reason. A rename keeps
   *  the fuel's id, so its documents, lines and decisions stay attached. Without them (an older server) a fuel has no menu. */
  onRenameFuel?: (category: string, level2: string, name: string) => Promise<void>;
  /** Deletes a fuel the reviewers made, with its lines. Resolves with how many documents moved to Unassigned supporting evidence. */
  onDeleteFuel?: (category: string, level2: string) => Promise<number>;
  /** Re-reads that moves asked for, by document id. */
  rereads?: Record<string, RereadState>;
  /** Asks again for a re-read that failed (or whose wait was lost): the type to read it as comes from the row. */
  onRetryReread?: (documentId: string, typeId: string, typeName: string) => void;
  /** Block 1 folders (one level). Each runs on the server with its own audit event and rejects with the reason.
   *  Without them (an older server), Block 1 stays a flat list. */
  onCreateFolder?: (name: string) => Promise<void>;
  onRenameFolder?: (folder: TreeFolder, name: string) => Promise<void>;
  /** Resolves with how many documents went to the top of Block 1. */
  onDeleteFolder?: (folder: TreeFolder) => Promise<number>;
  /** Puts a Block 1 document in a folder, or out of it (null). */
  onSetDocumentFolder?: (documentId: string, folderId: string | null) => Promise<void>;
  /** Gives the app a chance to handle an ended session; true when it did. */
  onError?: (error: unknown) => boolean;
  writesEnabled: boolean;
}

type Dialog =
  | { kind: "move"; doc: TreeDocRow; from: string; section: string }
  | { kind: "newLine"; scope: string; category: string; level2: TreeLevel2 }
  | { kind: "newFuel"; scope: string; scopeLabel: string; category: TreeCategory }
  | { kind: "rename"; line: CalculationLine }
  | { kind: "renameFuel"; category: TreeCategory; level2: TreeLevel2 }
  /** `documents` is how many documents are under the fuel in the whole tree; null when that is not known. */
  | { kind: "deleteFuel"; category: TreeCategory; level2: TreeLevel2; documents: number | null }
  | { kind: "newFolder" }
  | { kind: "renameFolder"; folder: TreeFolder }
  | { kind: "deleteFolder"; folder: TreeFolder }
  | { kind: "folderOf"; doc: TreeDocRow }
  /** `documents` is how many documents are on the line in the whole tree; null when that is not known. */
  | { kind: "delete"; line: CalculationLine; documents: number | null };

type OnError = ((error: unknown) => boolean) | undefined;

/** The hint on an Unassigned folder whose documents feed no calculation line. */
export const GENERAL_NO_CALCULATION = "Doesn't feed the calculation";
const isLineKey = (key: string) => !key.startsWith("block:") && !key.startsWith("supporting:") && !isGeneralKey(key);
const UNKNOWN_LINE_LABEL = "Unassigned supporting evidence (its line was deleted)";

const TABS: { id: EvidenceTab; label: string }[] = [
  { id: "summary", label: "Summary documents and workbook" },
  { id: "supporting", label: "Supporting evidence" },
];

/** The Evidence page's two top-level tabs, in the page's underline tab style. Arrow keys move between them (the tab
 *  follows focus); Home and End jump to the ends. */
export function EvidenceTabs({ tab, onTabChange }: { tab: EvidenceTab; onTabChange: (tab: EvidenceTab) => void }) {
  function onKey(e: ReactKeyboardEvent<HTMLDivElement>) {
    const at = TABS.findIndex((t) => t.id === tab);
    const to =
      e.key === "ArrowRight" || e.key === "ArrowDown" ? (at + 1) % TABS.length
      : e.key === "ArrowLeft" || e.key === "ArrowUp" ? (at - 1 + TABS.length) % TABS.length
      : e.key === "Home" ? 0
      : e.key === "End" ? TABS.length - 1
      : -1;
    if (to < 0) return;
    e.preventDefault();
    onTabChange(TABS[to].id);
    window.requestAnimationFrame(() => document.getElementById(`s1-et-tab-${TABS[to].id}`)?.focus());
  }
  return (
    <div className="s1-ws-factabs s1-ws-factabs--page" role="tablist" aria-label="Evidence" onKeyDown={onKey}>
      {TABS.map((t) => (
        <button
          key={t.id}
          type="button"
          role="tab"
          id={`s1-et-tab-${t.id}`}
          aria-selected={tab === t.id}
          aria-controls={`s1-et-panel-${t.id}`}
          tabIndex={tab === t.id ? 0 : -1}
          className={`s1-ws-factab${tab === t.id ? " is-on" : ""}`}
          onClick={() => onTabChange(t.id)}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function EvidenceTree(props: EvidenceTreeProps) {
  const { engagement, reloadKey, openIds, onOpenIdsChange, onError } = props;
  const engagementId = engagement.engagementId;
  const [ownTab, setOwnTab] = useState<EvidenceTab>("supporting");
  const tab = props.tab ?? ownTab;
  const setTab = props.onTabChange ?? setOwnTab;
  // The facility filter applies to Supporting evidence only: Block 1 is never filtered.
  const facilityId = tab === "supporting" ? props.facilityId : null;
  const assign = useAssignTask();
  const [tree, setTree] = useState<EvidenceTreeData | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [dialog, setDialog] = useState<Dialog | null>(null);
  // The tree whose "suggest the lines again?" question was already answered or closed here.
  const [asked, setAsked] = useState<EvidenceTreeData | null>(null);
  const [menuId, setMenuId] = useState<string | null>(null);
  const [placing, setPlacing] = useState<string | null>(null);
  const [placeProblem, setPlaceProblem] = useState<{ documentId: string; message: string } | null>(null);
  // A filter opens every row once, so the matches show; the reviewer can still close any of them.
  const openAllOnLoad = useRef(false);
  // Facts Methodology review has read, by document. null: not known (loading, or the server did not answer).
  const [facts, setFacts] = useState<Map<string, number> | null>(null);
  const [read, setRead] = useState<{ engagementId: string; list?: FacilityList }>();

  useEffect(() => {
    let live = true;
    getMethodologyReview(engagementId)
      .then((data) => {
        if (!live) return;
        setFacts(factsReadByDocument(data));
        setRead({ engagementId, list: data.facilityList });
      })
      .catch(() => live && setFacts(null));
    return () => {
      live = false;
    };
  }, [engagementId, reloadKey, reload]);

  const { engagement: setup, onFacilityList } = props;
  const offered = shownFacilities(setup, read?.engagementId === engagementId ? read.list : undefined);
  // Told by what it holds: the engagement is a new object on most renders.
  const offeredKey = JSON.stringify(offered);
  useEffect(() => {
    onFacilityList?.(offered);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [offeredKey, onFacilityList]);

  // The whole tree (Block 1 and the "All facilities" view) and the tree of the one facility filtered to are each
  // kept until the evidence changes, so switching tabs with a filter set asks the server for nothing it already has
  // and shows no stale view. The facility stays in the app's state; only the Supporting evidence tab applies it.
  const cache = useRef<{ stamp: string; all?: EvidenceTreeData; facility?: { id: string; tree: EvidenceTreeData } }>({ stamp: "" });
  const shownFor = useRef<string | null>(null);
  useEffect(() => {
    const stamp = `${engagementId}|${reloadKey}|${reload}`;
    if (cache.current.stamp !== stamp) cache.current = { stamp };
    const have = facilityId === null ? cache.current.all : cache.current.facility?.id === facilityId ? cache.current.facility.tree : undefined;
    if (have) {
      shownFor.current = facilityId;
      setTree(have);
      setProblem(null);
      return;
    }
    // Nothing kept for this view: do not leave the other view (filtered or not) showing while it loads.
    if ((shownFor.current === null) !== (facilityId === null)) setTree(null);
    let live = true;
    getEvidenceTree(engagementId, facilityId)
      .then((next) => {
        if (!live) return;
        if (cache.current.stamp === stamp) {
          if (facilityId === null) cache.current.all = next;
          else cache.current.facility = { id: facilityId, tree: next };
        }
        shownFor.current = facilityId;
        setTree(next);
        setProblem(null);
        if (openAllOnLoad.current) {
          openAllOnLoad.current = false;
          onOpenIdsChange(collectIds(next));
        }
      })
      .catch((error: unknown) => {
        if (!live || onError?.(error)) return;
        setProblem(userFacingApiError(error));
      });
    return () => {
      live = false;
    };
    // The callbacks change every render of the app; the tree loads when these change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [engagementId, facilityId, reloadKey, reload]);

  const onlyKey = props.only ? [...props.only].sort().join("|") : null;
  // The folds as they were before a filter (the counts', or a facility) opened them; they go back when it is cleared.
  const narrowed = props.only != null || facilityId !== null;
  const folds = useRef<{ ids: string[] | null; byCount: boolean } | null>(null);
  useEffect(() => {
    if (narrowed) folds.current ??= { ids: openIds, byCount: facilityId === null };
    else if (folds.current) {
      onOpenIdsChange(folds.current.ids ?? (tree ? [...defaultOpen(tree)] : []));
      folds.current = null;
    }
    // Only when a filter starts or ends: `openIds` is read as it is then.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [narrowed]);
  // Leaving the page ends a count's filter (a facility's stays chosen).
  const leave = useRef<() => void>(() => undefined);
  useEffect(() => {
    leave.current = () => {
      if (props.only != null && folds.current?.byCount && folds.current.ids) onOpenIdsChange(folds.current.ids);
    };
  });
  useEffect(() => () => leave.current(), []);
  const { onShownDocuments } = props;
  useEffect(() => {
    if (tree) onShownDocuments?.(new Set(requestRowsOf(tree).rows.keys()));
  }, [tree, onShownDocuments]);
  useEffect(() => {
    if (onlyKey !== null && tree) onOpenIdsChange(collectIds(tree));
    // The callbacks change every render of the app; the rows open when the filter changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [onlyKey, tree === null]);

  const { onDocumentOrder } = props;
  const orderKey = JSON.stringify(tree ? treeOrder(tree, tab, props.only ?? null) : []);
  useEffect(() => {
    onDocumentOrder?.(JSON.parse(orderKey) as ListedDocument[]);
  }, [orderKey, onDocumentOrder]);

  const lineMap = useMemo(() => new Map((tree?.lines ?? []).map((l) => [l.key, l])), [tree]);
  const filtered = facilityId !== null;
  // The labels the server already sends, for the full "Also in" path.
  if (problem) {
    return (
        <div className="s1-system-banner" role="alert">
          <strong>Couldn&apos;t load the evidence tree</strong>
          <span>{problem} </span>
          <button className="s1-button" type="button" onClick={() => setReload((n) => n + 1)}>
            Try again
          </button>
        </div>
    );
  }
  if (!tree) return <ContainerStateSurface state="loading" />;

  const only = props.only ?? null;
  const open = new Set(openIds ?? defaultOpen(tree));
  const setOpen = (ids: Iterable<string>) => onOpenIdsChange([...ids]);
  const toggle = (id: string) => {
    const next = new Set(open);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setOpen(next);
  };
  const isOpen = (id: string) => open.has(id);
  /** With a facility filter, a row the server counted no documents for is left out. */
  const noneFor = (counts: TreeCounts | undefined) => filtered && counts !== undefined && counts.documents === 0;
  const shown = (docs: TreeDocRow[]) => (only ? docs.filter((d) => only.has(d.document_id)) : docs);
  /** With a filter by documents, a row holding none of them is left out. */
  const noMatch = (...groups: TreeDocRow[][]) => only !== null && !groups.some((docs) => docs.some((d) => only.has(d.document_id)));

  const { summary, unassigned, supporting } = tree.blocks;
  const visibleScopes = supporting.scopes.filter((s) => !noneFor(s.counts));
  // BE-8: what the client uploaded through the portal, in the server's own folder. It shows while it holds files.
  const uploads = supporting.client_uploads?.documents.length ? supporting.client_uploads : null;
  const uploaded = uploads?.documents ?? [];
  const nothingShown = !only && filtered && unassigned.length + supporting.unassigned.length + uploaded.length + visibleScopes.length === 0;
  const lineDocs = (scopes: TreeScope[]) =>
    scopes.flatMap((s) => s.categories.flatMap((c) => [...c.level2s.flatMap((l) => l.lines.flatMap((n) => n.documents)), ...(c.general?.documents ?? [])]));
  const noneMatch = noMatch(summary, unassigned, supporting.unassigned, uploaded, lineDocs(visibleScopes));
  const facilityName = filtered ? tree.facilities.find((f) => f.facility_id === facilityId)?.name : undefined;
  function changeFacility(next: string | null) {
    const state = props.facilityStates?.find((s) => s.value === next)?.value ?? null;
    props.onFacilityState?.(state);
    const facility = state ? null : next;
    openAllOnLoad.current = facility !== null;
    props.onFacilityChange(facility);
  }

  /** The red dot: values still waiting on documents from requests under a node, as the server rolls them up. */
  const dotOf = (pending: number | undefined) => (pending ?? 0) > 0;

  function placeLabel(key: string): string {
    if (isGeneralKey(key)) {
      const category = tree?.blocks.supporting.scopes.flatMap((s) => s.categories).find((c) => c.general?.key === key);
      return category?.general ? `${category.label} › ${category.general.label}` : key;
    }
    if (key === BLOCK_SUMMARY) return "Summary documents and workbook";
    if (key === BLOCK_UNASSIGNED) return "Unassigned documents";
    if (key === SUPPORTING_UNASSIGNED) return "Unassigned supporting evidence";
    if (key === tree?.blocks.supporting.client_uploads?.key) return tree.blocks.supporting.client_uploads.label;
    const line = lineMap.get(key);
    return line ? treeLineTitle(line) : UNKNOWN_LINE_LABEL;
  }

  /** The folders of Block 1; empty on an older server. */
  const folderList = tree.blocks.summary_folders ?? [];
  const foldersOn = tree.blocks.summary_folders !== undefined && Boolean(props.onCreateFolder);

  /** A summary document feeds no line, so it is read for Methodology review: how many facts that read found in it. */
  function docValues(doc: TreeDocRow, section: string): ReactNode {
    if (doc.values) return `${doc.accepted} of ${doc.values} accepted`;
    if (section !== BLOCK_SUMMARY || facts === null) return "No values yet";
    const n = facts.get(doc.document_id) ?? 0;
    const open = props.onOpenMethodology;
    if (n > 0) {
      return (
        <>
          {n} {n === 1 ? "fact" : "facts"} read
          {open ? (
            <>
              {" · "}
              <button className="s1-linklike" type="button" onClick={open} aria-label={`Open Methodology review for ${doc.file_name}`}>
                Open
              </button>
            </>
          ) : null}
        </>
      );
    }
    return "Not read yet";
  }

  function docMenu(id: string, documentId: string, fileName: string, moves: ActionMenuEntry[]) {
    const own = props.docDetails?.menu(documentId, id) ?? [];
    return (
      <ActionMenu
        label={`Actions for ${fileName}`}
        isOpen={menuId === id}
        onOpenChange={(o) => setMenuId(o ? id : null)}
        entries={[
          // Nobody raises a second request by accident: a document already in one says so here.
          ...(props.hasRequest?.(documentId)
            ? [{ label: "View in requests", action: () => props.onOpenRequests?.(), icon: <IconSend size={16} /> }]
            : []),
          ...(assign
            ? [{
                label: "Assign to…",
                action: () =>
                  assign({
                    kind: "Document",
                    label: fileName,
                    target: { kind: "document", item_id: documentId },
                    title: `Review ${fileName}`,
                  }),
              }]
            : []),
          ...moves,
          ...own.map((entry, at) => (at === 0 ? { ...entry, separator: true } : entry)),
        ]}
      />
    );
  }

  function docName(documentId: string, fileName: string, onOpen: () => void, className = "") {
    return (
      <button className={`s1-doc-link s1-et-doc__name${className}`} type="button" title={fileName} onClick={onOpen}>
        {fileName}
      </button>
    );
  }

  function addToRequestButton(documentId: string, fileName: string) {
    return (
      <button
        className="s1-button s1-button--icon"
        type="button"
        aria-label={`Add to request for ${fileName}`}
        title="Add to request"
        disabled={!props.writesEnabled}
        onClick={() => props.onAddToRequest(documentId)}
      >
        <IconSend size={18} aria-hidden />
      </button>
    );
  }

  function docRow(doc: TreeDocRow, section: string) {
    const id = `${section}|${doc.document_id}`;
    const from = doc.placement_from ?? section;
    // The document opens for the calculation line its row sits on.
    const open = () => props.onOpenExtraction(doc.document_id, lineMap.has(from) ? from : undefined);
    const period = doc.period_start && doc.period_end ? formatPeriod(doc.period_start, doc.period_end) : null;
    // Where the server has not placed the document, the reviewer's own choice replaces the names its rows print.
    const facility = doc.facility_id ? doc.facility_name : (props.docDetails?.chosenFacility(doc.document_id) ?? doc.facility_name);
    // This session's own state wins; else what the server kept (so a reload still shows it, and the way to try again).
    const local = props.rereads?.[doc.document_id];
    const kept = doc.reread;
    const rereadStatus: RereadState | null =
      local ?? (kept ? { typeId: kept.canonical_type_id, typeName: kept.type_name, status: kept.status === "failed" ? "failed" : "reading", message: kept.error ?? undefined } : null);
    const menu = docMenu(id, doc.document_id, doc.file_name, [
      { label: "Move to…", disabled: !props.writesEnabled, action: () => setDialog({ kind: "move", doc, from, section }) },
      ...(section === BLOCK_SUMMARY && folderList.length > 0 && props.onSetDocumentFolder
        ? [{ label: "Move to folder…", disabled: !props.writesEnabled, action: () => setDialog({ kind: "folderOf", doc }) }]
        : []),
    ]);

    // A from-request document whose values still wait (the row's own fields: fromRequest, valuesToAccept).
    const arrival = waitingFromRequest(doc) ? doc : null;
    const panel = props.docDetails?.panel(doc.document_id, id);
    // PRO-62: a summary document is accepted and signed off on its row (an older server sends no Accept).
    const signable = section === BLOCK_SUMMARY && doc.accepted_by_preparer !== undefined;
    const row = (
      <div key={id} className={`s1-et-doc${section === BLOCK_SUMMARY ? " s1-et-doc--summary" : " s1-et-doc--tagged"}${arrival ? " s1-et-doc--new" : ""}${signable ? " s1-et-doc--checked" : ""}`} onClick={rowClick(open)}>
        {/* The demo's file-type tag: a look only, hidden from assistive tech (the name says the type). */}
        {section === BLOCK_SUMMARY ? null : (
          <span aria-hidden className={`s1-et-doc-tag s1-batch__tag--${fileExt(doc.file_name)}`}>{fileExt(doc.file_name).toUpperCase()}</span>
        )}
        <span className="s1-et-doc__main">
        {docName(doc.document_id, doc.file_name, open)}
        <span className="s1-et-doc__meta">
          {arrival ? <ArrivalMeta from={arrival.fromRequest} /> : null}
          {/* Under a facility's own line the facility is already named by the line. */}
          {facility && !(lineMap.get(section)?.facility_id && lineMap.get(section)?.facility_id === doc.facility_id) ? (
            <span className="s1-chip">{facility}</span>
          ) : null}
          {doc.facility_suggestion ? (
            <AiFacilityNote
              facilityName={doc.facility_suggestion.facility_name}
              quote={doc.facility_suggestion.quote}
              where={doc.facility_suggestion.where}
              explanation={doc.facility_suggestion.explanation}
              onOpenDocument={open}
              disabled={!props.writesEnabled || !props.onPlaceOnFacility || placing === doc.document_id}
              onPlace={() => void placeOnFacility(doc.document_id, doc.facility_suggestion!.facility_id)}
            />
          ) : null}
          {placeProblem?.documentId === doc.document_id ? (
            <span role="alert">
              Couldn&apos;t place the document. {placeProblem.message}
            </span>
          ) : null}
          {section === BLOCK_UNASSIGNED ? (
            <span className="s1-et-uncard__pill">
              <span aria-hidden className="s1-et-uncard__dot" />
              {processingText(doc.processing_status)}
            </span>
          ) : null}
          {rereadStatus ? (
            rereadStatus.status === "failed" ? (
              <span role="alert">
                Couldn&apos;t re-read as {rereadStatus.typeName}.{rereadStatus.message ? ` ${rereadStatus.message}` : ""}{" "}
                {props.onRetryReread ? (
                  <button className="s1-linklike" type="button" onClick={() => props.onRetryReread!(doc.document_id, rereadStatus.typeId, rereadStatus.typeName)}>
                    Try again
                  </button>
                ) : null}
              </span>
            ) : (
              <span role="status">
                Re-reading as {rereadStatus.typeName}…
                {/* After a reload nothing in this session is waiting for the read: it can be asked for again. */}
                {!local && props.onRetryReread ? (
                  <>
                    {" "}
                    <button className="s1-linklike" type="button" onClick={() => props.onRetryReread!(doc.document_id, rereadStatus.typeId, rereadStatus.typeName)}>
                      Try again
                    </button>
                  </>
                ) : null}
              </span>
            )
          ) : null}
          {doc.flags.includes("unknown_line") ? <span>Its line was deleted</span> : null}
          {signable && period ? <span>{period}</span> : null}
          {props.docDetails?.meta(doc.document_id, id, { arrived: Boolean(arrival), excluded: false, placed: Boolean(doc.facility_id) })}
        </span>
        </span>
        {signable ? (
          <SummaryAccept doc={doc} canWrite={props.writesEnabled} onChanged={() => setReload((n) => n + 1)} />
        ) : (
          <span className="s1-et-doc__date">{period}</span>
        )}
        {arrival ? (
          <ArrivalAction waiting={arrival.valuesToAccept ?? 0} onReview={() => props.onOpenExtraction(doc.document_id)} />
        ) : (
          <span className="s1-et-doc__vals">{docValues(doc, section)}</span>
        )}
        <span className="s1-et-actions">
          {addToRequestButton(doc.document_id, doc.file_name)}
          {menu}
        </span>
      </div>
    );
    return panel ? (
      <Fragment key={id}>
        {row}
        {panel}
      </Fragment>
    ) : (
      row
    );
  }

  /** The document a from-request document replaced, right under it: struck through, read-only, out of the counts
   *  (the tree's superseded row). */
  function supersededRow(row: TreeDocRow, section: string) {
    // The same grid and indent as the document row above it (docRow), so it lines up with its neighbours.
    const summary = section === BLOCK_SUMMARY;
    const open = () => props.onOpenExtraction(row.document_id);
    return (
      <div key={`${section}|superseded|${row.document_id}`} className={`s1-et-doc s1-et-doc--superseded${summary ? " s1-et-doc--summary" : " s1-et-doc--tagged"}`} onClick={rowClick(open)}>
        {summary ? null : (
          <span aria-hidden className={`s1-et-doc-tag s1-batch__tag--${fileExt(row.file_name)}`}>{fileExt(row.file_name).toUpperCase()}</span>
        )}
        <span className="s1-et-doc__main">
          {docName(row.document_id, row.file_name, open, " s1-arrival__old")}
          <span className="s1-et-doc__meta">
            <SupersededMeta />
            {props.docDetails?.superseded(row.document_id)}
          </span>
        </span>
        <span className="s1-et-doc__date" />
        <span className="s1-et-doc__vals">{arrivalValuesText(row.values)}</span>
        <span />
      </div>
    );
  }

  function docList(docs: TreeDocRow[], section: string, superseded: TreeDocRow[] = []) {
    // A group of more than 100 documents draws only the rows near the screen.
    // A document that replaced another from Requests keeps the one it replaced right under it (the tree's
    // superseded rows, each naming the document that replaced it).
    const under = new Map<string, TreeDocRow[]>();
    for (const old of superseded) if (old.supersededBy) under.set(old.supersededBy.document_id, [...(under.get(old.supersededBy.document_id) ?? []), old]);
    return (
      <WindowedDocs
        docs={shown(docs)}
        renderRow={(d) => {
          const olds = under.get(d.document_id);
          return olds?.length ? (
            <Fragment key={`${section}|${d.document_id}|pair`}>
              {docRow(d, section)}
              {olds.map((old) => supersededRow(old, section))}
            </Fragment>
          ) : (
            docRow(d, section)
          );
        }}
      />
    );
  }

  function reviewButton(line: CalculationLine) {
    return (
      <button
        key={line.key}
        className="s1-button s1-button--icon"
        type="button"
        aria-label={`Open data point review for ${treeLineTitle(line)}`}
        title="Open data point review"
        onClick={() => props.onOpenSchedule(line.key)}
      >
        <PanelsTopLeft aria-hidden />
      </button>
    );
  }

  function lineNode(node: TreeLineNode, locked = false) {
    const { line } = node;
    const id = `line:${line.key}`;
    if (noneFor(node.counts) || noMatch(node.documents)) return null;
    return (
      <Fold
        key={line.key}
        id={id}
        depth={4}
        open={isOpen(id)}
        onToggle={toggle}
        title={line.label}
        dot={dotOf(node.pendingFromRequests)}
        tag={line.created_by_user ? addedByText(line.created_by_name, line.created_at) : undefined}
        // Under a locked category the category's own row says it: no count, bar or % here.
        counts={locked ? undefined : node.counts}
        signOff={locked ? null : <SignOffControl target={{ type: "evidence_line", key: line.key }} name={lineTitle(line)} canSign={canSignLine(node)} compact />}
        actions={
          <>
            {/* A category not in scope has no calculation to review. */}
            {locked ? null : reviewButton(line)}
            {line.created_by_user && props.writesEnabled ? (
              <ActionMenu
                label={`Actions for ${lineTitle(line)}`}
                isOpen={menuId === id}
                onOpenChange={(o) => setMenuId(o ? id : null)}
                entries={[
                  { label: "Rename", action: () => setDialog({ kind: "rename", line }) },
                  { label: "Delete", action: () => void openDelete(line, node.counts.documents), danger: true, icon: <IconTrash size={16} />, separator: true },
                ]}
              />
            ) : null}
          </>
        }
      >
        {node.documents.length ? docList(node.documents, line.key, node.supersededDocuments) : <p className="s1-et-none">No documents on this line yet.</p>}
      </Fold>
    );
  }

  /** Under a facility filter the counts are that facility's only, so a line isn't signed from that view. */
  const canSignLine = (node: TreeLineNode) => !filtered && node.counts.values > 0 && node.counts.to_review === 0 && !node.needsEvidence;

  function level2Node(scope: string, category: TreeCategory, l2: TreeLevel2) {
    const id = `l2:${category.category}:${l2.level2}`;
    if (noneFor(l2.counts) || noMatch(...l2.lines.map((n) => n.documents))) return null;
    const manage = props.writesEnabled && !filtered && props.onRenameFuel && props.onDeleteFuel;
    // A company-wide (contractual instrument) line has no Level 3: its documents sit right under the instrument type,
    // which also carries its data point review button. The line itself (its key, its calculation) is unchanged. The
    // rule is the server's (anchor_kind "company"): a contractual line on a facility keeps its own row, and so does
    // the "Company-wide" line of any other category.
    const flat = (n: (typeof l2.lines)[number]) => category.category === "contractual" && n.line.anchor_kind === "company";
    const companyWide = l2.lines.filter(flat);
    const rows = l2.lines.filter((n) => !flat(n));
    const companyDocs = companyWide.filter((n) => n.documents.length);
    return (
      <Fold
        key={id}
        id={id}
        depth={3}
        open={isOpen(id)}
        onToggle={toggle}
        title={l2.label}
        dot={dotOf(l2.pendingFromRequests)}
        tag={l2.created_by_user ? createdByText(l2.created_by_name, l2.created_at) : undefined}
        counts={category.locked ? undefined : l2.counts}
        // A company-wide line has no row of its own, so its sign-off sits here (PRO-77).
        signOff={category.locked || !companyWide.length ? undefined : companyWide.map((n) => <SignOffControl key={n.line.key} target={{ type: "evidence_line", key: n.line.key }} name={l2.label} canSign={canSignLine(n)} compact />)}
        actions={
          <>
          {category.locked ? null : companyWide.map((n) => reviewButton(n.line))}
          {manage ? (
            <ActionMenu
              label={`Actions for ${l2.label}`}
              isOpen={menuId === id}
              onOpenChange={(o) => setMenuId(o ? id : null)}
              entries={[
                { label: "Rename", action: () => setDialog({ kind: "renameFuel", category, level2: l2 }) },
                {
                  label: "Delete",
                  action: () => openDeleteFuel(category, l2),
                  unavailable: l2.created_by_user ? undefined : "Created by the system; can't be deleted.",
                },
              ]}
            />
          ) : null}
          </>
        }
      >
        {companyDocs.map((n) => <Fragment key={n.line.key}>{docList(n.documents, n.line.key, n.supersededDocuments)}</Fragment>)}
        {companyWide.length && !companyDocs.length && !rows.length ? <p className="s1-et-none">No documents in this folder yet.</p> : null}
        {rows.map((n) => lineNode(n, category.locked))}
        {props.writesEnabled && !filtered && category.category !== "contractual" ? (
          <button className="s1-linklike s1-et-add" type="button" onClick={() => setDialog({ kind: "newLine", scope, category: category.category, level2: l2 })}>
            <Plus aria-hidden /> New calculation line in {l2.label}
          </button>
        ) : null}
      </Fold>
    );
  }

  function categoryNode(scope: TreeScope, category: TreeCategory) {
    const id = `cat:${scope.scope}:${category.category}`;
    if (noneFor(category.counts) || noMatch(...category.level2s.flatMap((l) => l.lines.map((n) => n.documents)), category.general?.documents ?? [])) return null;
    return (
      <Fold
        key={id}
        id={id}
        depth={2}
        open={isOpen(id)}
        onToggle={toggle}
        title={category.label}
        dot={dotOf(category.pendingFromRequests)}
        counts={category.counts}
        locked={category.locked}
      >
        {category.level2s.map((l2) => level2Node(scope.scope, category, l2))}
        {generalNode(scope, category)}
        {props.writesEnabled && !filtered && !category.locked ? (
          <button className="s1-linklike s1-et-add" type="button" onClick={() => setDialog({ kind: "newFuel", scope: scope.scope, scopeLabel: scope.label, category })}>
            <Plus aria-hidden /> New {level2Words(category.category)[0]}
          </button>
        ) : null}
      </Fold>
    );
  }

  /** Block 1: the documents at its top (in no folder) first, so none reads as part of a folder, then the folders (one level). */
  function summaryBody() {
    const loose = shown(summary.filter((d) => !d.folder_id));
    const shownFolders = [...folderList]
      .filter((f) => (!filtered && !only) || shown(summary).some((d) => d.folder_id === f.folder_id))
      .sort((a, b) => a.name.localeCompare(b.name));
    if (!summary.length && !shownFolders.length) return <p className="s1-et-none">No summary documents yet.</p>;
    return (
      <>
        {loose.length ? docList(loose, BLOCK_SUMMARY, tree?.blocks.summary_superseded) : null}
        {shownFolders.map((folder) => {
          const id = `folder:${folder.folder_id}`;
          const inside = summary.filter((d) => d.folder_id === folder.folder_id);
          return (
            <Fold
              key={id}
              id={id}
              depth={1}
              open={isOpen(id)}
              onToggle={toggle}
              title={folder.name}
              counts={{ documents: inside.length, values: 0, accepted: 0, to_review: 0, issues: 0, pct_accepted: 0 }}
              countOnly
              actions={
                props.writesEnabled && !filtered && props.onRenameFolder && props.onDeleteFolder ? (
                  <ActionMenu
                    label={`Actions for folder ${folder.name}`}
                    isOpen={menuId === id}
                    onOpenChange={(o) => setMenuId(o ? id : null)}
                    entries={[
                      { label: "Rename", action: () => setDialog({ kind: "renameFolder", folder }) },
                      { label: "Delete", action: () => setDialog({ kind: "deleteFolder", folder }) },
                    ]}
                  />
                ) : null
              }
            >
              {inside.length ? docList(inside, BLOCK_SUMMARY, tree?.blocks.summary_superseded) : <p className="s1-et-none">This folder is empty.</p>}
            </Fold>
          );
        })}
      </>
    );
  }

  /** The category's Unassigned folder, as the tree sends it: its label, counts, documents and key (the placement `to`).
   *  It shows only while it holds documents (it stays a place to move to). A folder that feeds no calculation says so
   *  on its row. */
  function generalNode(scope: TreeScope, category: TreeCategory) {
    const general = category.general;
    if (!general) return null;
    const id = `general:${scope.scope}:${category.category}`;
    const docs = general.documents;
    if (!docs.length || noMatch(docs)) return null;
    return (
      <Fold
        key={id}
        id={id}
        depth={3}
        open={isOpen(id)}
        onToggle={toggle}
        title={general.label}
        subtitle={general.feedsCalculation ? undefined : GENERAL_NO_CALCULATION}
        dot={dotOf(general.pendingFromRequests)}
        counts={category.locked ? undefined : general.counts}
      >
        {docList(docs, general.key, general.supersededDocuments)}
      </Fold>
    );
  }

  const done = () => {
    setDialog(null);
    setReload((n) => n + 1);
  };

  /** "Place on <facility>": the reviewer's own decision. The tree loads again, so the row moves to its facility. */
  async function placeOnFacility(documentId: string, facilityId: string) {
    if (!props.onPlaceOnFacility) return;
    setPlacing(documentId);
    setPlaceProblem(null);
    try {
      await guard(() => props.onPlaceOnFacility!(documentId, facilityId));
      setReload((n) => n + 1);
    } catch (e) {
      if (props.onError?.(e)) return;
      setPlaceProblem({ documentId, message: userFacingApiError(e) });
    } finally {
      setPlacing(null);
    }
  }

  /** Runs one server action. When the server says the page was out of date (409: moved or changed by someone
   *  else; 404: the line is already gone), the tree loads again and the server's sentence is shown. */
  async function guard<T>(task: () => Promise<T>): Promise<T> {
    try {
      return await task();
    } catch (e) {
      if (e instanceof ApiError && (e.status === 409 || e.status === 404)) setReload((n) => n + 1);
      throw e;
    }
  }

  /** The delete window names how many documents move. With a facility filter on, the tree counts only that
   *  facility's documents, so the count is read from the whole tree. */
  function openDeleteFuel(category: TreeCategory, level2: TreeLevel2) {
    // The menu is offered without a facility filter, so the count on show is the count in the whole tree.
    setDialog({ kind: "deleteFuel", category, level2, documents: level2.counts.documents });
  }

  async function openDelete(line: CalculationLine, shown: number) {
    if (facilityId === null) {
      setDialog({ kind: "delete", line, documents: shown });
      return;
    }
    let documents: number | null = null;
    try {
      documents = lineDocuments(await getEvidenceTree(engagementId), line.key);
    } catch {
      // The window still opens, and says the line's documents move without a number.
    }
    setDialog({ kind: "delete", line, documents });
  }

  return (
    <div className="s1-et">
      <div className="s1-et-bar">
        {tab === "supporting" ? (
          <div className="s1-et-facility s1-et-facility--pill">
            <span id="et-facility-label" className="s1-sr-only">Facility</span>
            <IconBuilding size={16} aria-hidden />
            <Dropdown
              value={props.facilityState && props.facilityStates?.some((s) => s.value === props.facilityState) ? props.facilityState : (facilityId ?? "")}
              onChange={(v) => changeFacility(v || null)}
              options={[
                { value: "", label: "All facilities" },
                ...tree.facilities.map((f) => ({ value: f.facility_id, label: f.name })),
                ...(props.facilityStates ?? []),
              ]}
              labelId="et-facility-label"
            />
          </div>
        ) : null}
        <span className="s1-et-bar__fold">
          <button className="s1-et-fold-btn" type="button" aria-label="Expand all" onClick={() => setOpen(collectIds(tree))}>
            <IconExpandAll size={16} aria-hidden />
          </button>
          <button className="s1-et-fold-btn" type="button" aria-label="Collapse all" onClick={() => setOpen([])}>
            <IconCollapseAll size={16} aria-hidden />
          </button>
        </span>
      </div>

      <div className={`s1-et s1-et-panel--${tab}`} role="tabpanel" id={`s1-et-panel-${tab}`} aria-labelledby={`s1-et-tab-${tab}`}>
      {nothingShown ? (
        <div className="s1-ws-empty" role="status">
          <p>No documents belong to this facility.</p>
          <button className="s1-button" type="button" onClick={() => changeFacility(null)}>
            Show all facilities
          </button>
        </div>
      ) : null}

      {noneMatch ? (
        <div className="s1-ws-empty" role="status">
          <p>No files match {[facilityName, props.onlyLabel].filter(Boolean).join(" + ")}.</p>
          <button
            className="s1-button"
            type="button"
            onClick={() => {
              props.onClearOnly?.();
              if (filtered) changeFacility(null);
            }}
          >
            Clear filter
          </button>
        </div>
      ) : null}

      {(only ? !noMatch(summary) : tab === "summary") ? (
        <Fold
          id="b:summary"
          depth={0}
          open={isOpen("b:summary")}
          onToggle={toggle}
          title="Summary documents and workbook"
          dot={dotOf(tree.blocks.summary_pendingFromRequests)}
          tag="Company-level methodology and calculation documents"
          counts={tree.blocks.summary_counts}
          countOnly
          className="s1-et-node--sumrow"
          icon={<IconDocument size={20} />}
        >
          {summaryBody()}
          {foldersOn && props.writesEnabled && !filtered ? (
            <button className="s1-linklike s1-et-add" type="button" onClick={() => setDialog({ kind: "newFolder" })}>
              <Plus aria-hidden /> New folder
            </button>
          ) : null}
        </Fold>
      ) : null}

      {(only ? !noMatch(supporting.unassigned, uploaded, lineDocs(visibleScopes)) : tab === "supporting") ? (
        <>
        <section className="s1-et-supp" aria-labelledby="et-supp-title">
          {/* The demo's card frame (title, legend, column headers) around the same rows. W-08's dots stay on the scopes. */}
          <div className="s1-et-supp__head">
            <h2 id="et-supp-title" className="s1-et-supp__title">Supporting evidence</h2>
            <div className="s1-et-supp__legend" aria-hidden>
              <span className="s1-et-supp__leg-item s1-et-supp__leg-item--accepted">Accepted</span>
              <span className="s1-et-supp__leg-item s1-et-supp__leg-item--review">To review</span>
              <span className="s1-et-supp__leg-item s1-et-supp__leg-item--blocked">Blocked</span>
            </div>
          </div>
          <div className="s1-et-supp__cols" aria-hidden>
            <span>Data point</span>
            <span>Documents</span>
            <span />
            <span className="s1-et-supp__col-pct">Accepted</span>
            <span />
          </div>
          {tree.facilities.length === 0 ? (
            <p className="s1-et-none s1-et-nofac">
              Upload the company&apos;s facility list, then accept it on Methodology review.{" "}
              {props.onOpenMethodology ? (
                <button className="s1-linklike" type="button" onClick={props.onOpenMethodology}>
                  Open Methodology review
                </button>
              ) : null}
            </p>
          ) : null}
          {visibleScopes.filter((scope) => !noMatch(lineDocs([scope]))).map((scope) => {
            const id = `scope:${scope.scope}`;
            return (
              <Fold key={id} id={id} depth={1} open={isOpen(id)} onToggle={toggle} title={scope.label} dot={dotOf(scope.pendingFromRequests)} counts={scope.counts}>
                {scope.categories.map((c) => categoryNode(scope, c))}
              </Fold>
            );
          })}
          {(!filtered || supporting.unassigned.length) && !noMatch(supporting.unassigned) ? (
            <Fold
              id="b:supporting-unassigned"
              depth={1}
              open={isOpen("b:supporting-unassigned")}
              onToggle={toggle}
              title="Unassigned supporting evidence"
              subtitle="Not yet on a calculation line"
              dot={dotOf(supporting.unassigned_pendingFromRequests)}
              counts={supporting.unassigned_counts}
            >
              {supporting.unassigned.length ? docList(supporting.unassigned, SUPPORTING_UNASSIGNED, supporting.unassigned_superseded) : <p className="s1-et-none">Nothing here.</p>}
            </Fold>
          ) : null}
          {uploads && !noMatch(uploaded) ? (
            <Fold
              id="b:client-uploads"
              depth={1}
              open={isOpen("b:client-uploads")}
              onToggle={toggle}
              title={uploads.label}
              dot={dotOf(uploads.pendingFromRequests)}
              counts={uploads.counts}
            >
              {docList(uploaded, uploads.key, uploads.supersededDocuments)}
            </Fold>
          ) : null}
        </section>
        </>
      ) : null}

      {/* Block 2 shows on both tabs: what the system could not identify has no known type. */}
      {(!filtered || unassigned.length) && !noMatch(unassigned) ? (
        <Fold
          id="b:unassigned"
          depth={0}
          open={isOpen("b:unassigned")}
          onToggle={toggle}
          title="Unassigned documents"
          subtitle="System could not identify these"
          dot={dotOf(tree.blocks.unassigned_pendingFromRequests)}
          counts={tree.blocks.unassigned_counts}
          countOnly
          className="s1-et-node--uncard"
          icon={<IconTag size={17} />}
        >
          {unassigned.length ? docList(unassigned, BLOCK_UNASSIGNED, tree.blocks.unassigned_superseded) : <p className="s1-et-none">Nothing here.</p>}
        </Fold>
      ) : null}

      {/* Excluded documents are of either kind, so it shows on both tabs, last. */}
      {only ? null : <Fold id="b:set-aside" depth={0} open={isOpen("b:set-aside")} onToggle={toggle} title="Excluded documents" subtitle="Withdrawn, duplicate or replaced: not used in any line">
        {tree.set_aside.length ? (
          <div className="s1-et-docs">
            {tree.set_aside.map((d) => {
              const id = `aside|${d.document_id}`;
              const fileName = d.file_name ?? d.document_id;
              const panel = props.docDetails?.panel(d.document_id, id);
              return (
                <Fragment key={d.document_id}>
                  <div className="s1-et-doc s1-et-doc--aside" onClick={rowClick(() => props.onOpenExtraction(d.document_id))}>
                    <span className="s1-et-doc__main">
                      {docName(d.document_id, fileName, () => props.onOpenExtraction(d.document_id))}
                      <span className="s1-et-doc__meta">
                        <span>
                          {d.reason_text && d.duplicate_of?.file_name && d.reason_text.endsWith(d.duplicate_of.file_name) ? (
                            <>
                              {d.reason_text.slice(0, d.reason_text.length - d.duplicate_of.file_name.length)}
                              <button className="s1-doc-link" type="button" onClick={() => props.onOpenExtraction(d.duplicate_of!.document_id)}>
                                {d.duplicate_of.file_name}
                              </button>
                            </>
                          ) : (
                            (d.reason_text ?? d.reason)
                          )}
                        </span>
                        {props.docDetails?.meta(d.document_id, id, { arrived: false, excluded: true })}
                      </span>
                    </span>
                    <span className="s1-et-actions">
                      {d.reason === "withdrawn" ? null : addToRequestButton(d.document_id, fileName)}
                      {props.docDetails ? docMenu(id, d.document_id, fileName, []) : null}
                    </span>
                  </div>
                  {panel}
                </Fragment>
              );
            })}
          </div>
        ) : (
          <p className="s1-et-none">None yet</p>
        )}
      </Fold>}
      </div>

      {dialog?.kind === "move" ? (
        <MoveDialog
          tree={tree}
          doc={dialog.doc}
          from={dialog.from}
          section={dialog.section}
          lineMap={lineMap}
          placeLabel={placeLabel}
          onError={onError}
          onCancel={() => setDialog(null)}
          onMove={async (to, reread) => {
            // The server refuses a move from a place the document is no longer in (409), saving nothing.
            await guard(() =>
              reread
                ? props.onMovePlacement(dialog.doc.document_id, { from: dialog.from, to }, reread)
                : props.onMovePlacement(dialog.doc.document_id, { from: dialog.from, to })
            );
            done();
          }}
        />
      ) : null}

      {dialog === null && props.writesEnabled && tree.line_suggestion?.state === "ask" && asked !== tree ? (
        <SuggestAgainDialog engagementId={engagementId} onError={onError} onDone={() => { setAsked(tree); setReload((n) => n + 1); }} onClose={() => setAsked(tree)} />
      ) : null}

      {dialog?.kind === "newLine" || dialog?.kind === "newFuel" ? (
        <NewLineDialog
          dialog={dialog}
          tree={tree}
          engagement={engagement}
          onOpenMethodology={props.onOpenMethodology}
          onError={onError}
          onCancel={() => setDialog(null)}
          onCreate={async (entry) => {
            await guard(() => props.onCreateLine(entry));
            done();
          }}
        />
      ) : null}

      {dialog?.kind === "rename" ? (
        <TextDialog
          title="Rename calculation line"
          label="Line name"
          initial={dialog.line.label}
          action="Rename"
          onError={onError}
          onCancel={() => setDialog(null)}
          onSubmit={async (name) => {
            await guard(() => props.onRenameLine(dialog.line, name));
            done();
          }}
        />
      ) : null}

      {dialog?.kind === "renameFuel" ? (
        <TextDialog
          title={`Rename ${level2Words(dialog.category.category)[0]}`}
          label={`${capital(level2Words(dialog.category.category)[0])} name`}
          initial={dialog.level2.label}
          action="Rename"
          maxLength={80}
          check={(name) =>
            dialog.category.level2s.some((l) => l.level2 !== dialog.level2.level2 && l.label.trim().toLowerCase() === name.toLowerCase())
              ? `${name} already exists in ${dialog.category.label}.`
              : null
          }
          onError={onError}
          onCancel={() => setDialog(null)}
          onSubmit={async (name) => {
            await guard(() => props.onRenameFuel!(dialog.category.category, dialog.level2.level2, name));
            done();
          }}
        />
      ) : null}

      {dialog?.kind === "deleteFuel" ? (
        <ConfirmDialog
          title={`Delete ${dialog.level2.label}?`}
          body={
            dialog.documents === 0
              ? "It has no documents. Its calculation lines are deleted with it."
              : dialog.documents === 1
                ? "Its 1 document moves to Unassigned supporting evidence. Its value stops counting until you place it again."
                : dialog.documents === null
                  ? "Its documents move to Unassigned supporting evidence. Their values stop counting until you place them again."
                  : `Its ${dialog.documents} documents move to Unassigned supporting evidence. Their values stop counting until you place them again.`
          }
          action={`Delete ${level2Words(dialog.category.category)[0]}`}
          onError={onError}
          onCancel={() => setDialog(null)}
          onConfirm={async () => {
            await guard(() => props.onDeleteFuel!(dialog.category.category, dialog.level2.level2));
            done();
          }}
        />
      ) : null}

      {dialog?.kind === "newFolder" ? (
        <TextDialog
          title="New folder"
          label="Folder name"
          initial=""
          action="Create folder"
          onError={onError}
          onCancel={() => setDialog(null)}
          onSubmit={async (name) => {
            await guard(() => props.onCreateFolder!(name));
            done();
          }}
        />
      ) : null}

      {dialog?.kind === "renameFolder" ? (
        <TextDialog
          title="Rename folder"
          label="Folder name"
          initial={dialog.folder.name}
          action="Rename"
          onError={onError}
          onCancel={() => setDialog(null)}
          onSubmit={async (name) => {
            await guard(() => props.onRenameFolder!(dialog.folder, name));
            done();
          }}
        />
      ) : null}

      {dialog?.kind === "deleteFolder" ? (
        <ConfirmDialog
          title={`Delete folder ${dialog.folder.name}?`}
          body={
            dialog.folder.documents === 0
              ? "The folder is empty."
              : dialog.folder.documents === 1
                ? "Its 1 document is not deleted. It moves to the top of Summary documents and workbook."
                : `Its ${dialog.folder.documents} documents are not deleted. They move to the top of Summary documents and workbook.`
          }
          action="Delete folder"
          onError={onError}
          onCancel={() => setDialog(null)}
          onConfirm={async () => {
            await guard(() => props.onDeleteFolder!(dialog.folder));
            done();
          }}
        />
      ) : null}

      {dialog?.kind === "folderOf" ? (
        <FolderMoveDialog
          doc={dialog.doc}
          folders={folderList}
          onError={onError}
          onCancel={() => setDialog(null)}
          onMove={async (folderId) => {
            await guard(() => props.onSetDocumentFolder!(dialog.doc.document_id, folderId));
            done();
          }}
        />
      ) : null}

      {dialog?.kind === "delete" ? (
        <ConfirmDialog
          title={`Delete ${lineTitle(dialog.line)}?`}
          body={
            dialog.documents === null
              ? "Its documents move to Unassigned supporting evidence. You can move them to another line from there."
              : dialog.documents === 1
              ? "Its 1 document moves to Unassigned supporting evidence. You can move it to another line from there."
              : dialog.documents > 1
                ? `Its ${dialog.documents} documents move to Unassigned supporting evidence. You can move them to another line from there.`
                : "No documents are on this line."
          }
          action="Delete line"
          onError={onError}
          onCancel={() => setDialog(null)}
          onConfirm={async () => {
            await guard(() => props.onDeleteLine(dialog.line));
            done();
          }}
        />
      ) : null}
    </div>
  );
}

/* =============================== helpers =============================== */

/** "97% accepted", not "97.1%": whole percents read faster in a tree. Never rounds up to 100. */
function wholePercent(pct: number): number {
  return pct >= 100 ? 100 : Math.floor(pct);
}

function defaultOpen(tree: EvidenceTreeData): string[] {
  const ids = ["b:summary", "b:supporting", ...tree.blocks.supporting.scopes.map((s) => `scope:${s.scope}`)];
  if (tree.blocks.unassigned.length) ids.push("b:unassigned");
  // As in Claire's design, the first category with documents opens down to its calculation
  // lines, so the reviewer sees the lines and their supporting-schedule buttons on arrival.
  for (const scope of tree.blocks.supporting.scopes) {
    const category = scope.categories.find((c) => (c.counts?.documents ?? 1) > 0);
    if (!category) continue;
    ids.push(`cat:${scope.scope}:${category.category}`);
    const level2 = category.level2s.find((l) => (l.counts?.documents ?? 1) > 0);
    if (level2) ids.push(`l2:${category.category}:${level2.level2}`);
    break;
  }
  return ids;
}

function collectIds(tree: EvidenceTreeData): string[] {
  const ids = ["b:summary", "b:unassigned", "b:supporting", "b:supporting-unassigned", "b:client-uploads", "b:set-aside"];
  for (const folder of tree.blocks.summary_folders ?? []) ids.push(`folder:${folder.folder_id}`);
  for (const scope of tree.blocks.supporting.scopes) {
    ids.push(`scope:${scope.scope}`);
    for (const category of scope.categories) {
      ids.push(`cat:${scope.scope}:${category.category}`, `general:${scope.scope}:${category.category}`);
      for (const l2 of category.level2s) {
        ids.push(`l2:${category.category}:${l2.level2}`);
        for (const l of l2.lines) ids.push(`line:${l.line.key}`);
      }
    }
  }
  return ids;
}

/** How many documents are on a line in this tree (0 when the line is not in it). */
function lineDocuments(tree: EvidenceTreeData, lineKey: string): number {
  for (const scope of tree.blocks.supporting.scopes) {
    for (const category of scope.categories) {
      for (const l2 of category.level2s) {
        const node = l2.lines.find((n) => n.line.key === lineKey);
        if (node) return node.counts.documents;
      }
    }
  }
  return 0;
}

/** What a category's Level 2 is called (Claire's sheet: "fuel, substance, process, energy type or instrument type"),
 *  with her example of one. */
const LEVEL2_WORDS: Record<string, [word: string, example: string]> = {
  fugitive: ["substance", "R-404A"],
  process: ["process", "Lime production"],
  purchased_energy: ["energy type", "Steam"],
  contractual: ["instrument type", "REC"],
};
const level2Words = (category: string) => LEVEL2_WORDS[category] ?? (["fuel", "Fuel oil"] as const);
const capital = (text: string) => text[0].toUpperCase() + text.slice(1);

const FAMILY_WORDS: Record<CalculationFamily, string> = { stationary: "stationary fuel", mobile: "mobile fuel", electricity: "electricity", fugitive: "refrigerants", steam: "steam" };

/** The short file-type tag of a file name: "pdf", "xlsx", "jpg"; "file" without an extension. */
function fileExt(name: string): string {
  const parts = name.split(".");
  if (parts.length < 2) return "file";
  const ext = parts.pop()!.toLowerCase();
  if (ext === "jpeg") return "jpg";
  if (ext === "doc") return "docx";
  if (ext === "xls") return "xlsx";
  return ext;
}

/** "3 values move" / "1 value moves". */
function valuesText(n: number): string {
  return n === 1 ? "1 value moves" : `${n} values move`;
}

function processingText(status: string): string {
  const s = status.toLowerCase();
  if (s === "failed" || s === "blocked") return "Could not be read";
  if (s === "queued" || s === "processing" || s === "pending") return "Still reading";
  if (s === "unsupported") return "Not a supported file type";
  return "Needs a document type";
}

/* ============================ long lists ============================ */

/** The documents of one group: all of them when there are 100 or fewer, else a window of the rows near the screen
 *  (an empty spacer stands in for the rest). Row order, keys and the row markup are unchanged. */
function WindowedDocs({ docs, renderRow }: { docs: TreeDocRow[]; renderRow: (doc: TreeDocRow) => ReactNode }) {
  const { host, ...win } = useWindowedRows(docs.length);
  return (
    <div className="s1-et-docs" ref={host as (el: HTMLDivElement | null) => void} onKeyDown={win.onKeyDown}>
      {win.enabled
        ? win.parts.map((p) =>
            p.type === "spacer" ? (
              <div key={`spacer-${p.key}`} aria-hidden style={{ height: p.height }} />
            ) : (
              <div key={docs[p.index].document_id} {...win.rowProps(p.index)}>
                {renderRow(docs[p.index])}
              </div>
            ),
          )
        : docs.map((d) => renderRow(d))}
    </div>
  );
}

/* =============================== fold row =============================== */

function Fold({
  id,
  depth,
  open,
  onToggle,
  title,
  subtitle,
  tag,
  dot,
  counts,
  countOnly,
  locked,
  actions,
  signOff,
  className,
  icon,
  children,
}: {
  id: string;
  depth: number;
  open: boolean;
  onToggle: (id: string) => void;
  title: string;
  subtitle?: string;
  tag?: string;
  /** A from-request document under it still has values waiting (W-08). */
  dot?: boolean;
  counts?: TreeCounts;
  /** Document count only: no bar, no percent (these documents have no values to accept). */
  countOnly?: boolean;
  /** Not in scope for this engagement (a locked category): says so in place of the counts, never a 0 or a bar. */
  locked?: boolean;
  actions?: ReactNode;
  /** A calculation line's reviewer sign-off, beside its title. */
  signOff?: ReactNode;
  /** A look only (the demo's card frames): the fold works the same. */
  className?: string;
  /** A decorative icon tile before the title (aria-hidden). */
  icon?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <section className={`s1-et-node s1-et-node--d${depth}${open ? " is-open" : ""}${className ? ` ${className}` : ""}`}>
      <div className={`s1-et-head${countOnly && counts && !locked ? " s1-et-head--count" : ""}`} onClick={rowClick(() => onToggle(id))}>
        <div className="s1-et-lead">
          <button className="s1-et-toggle" type="button" aria-expanded={open} onClick={() => onToggle(id)}>
            <ChevronRight className="s1-et-caret" aria-hidden />
            {icon ? <span className="s1-et-icon" aria-hidden>{icon}</span> : null}
            <span className="s1-et-title">
              {title}
              {dot ? <NewDot /> : null}
              {tag ? <span className="s1-chip">{tag}</span> : null}
              {subtitle ? <span className="s1-et-sub">{subtitle}</span> : null}
            </span>
          </button>
          {signOff}
        </div>
        {locked ? (
          <span className="s1-et-locked">
            <IconLock size={16} aria-hidden />
            {NOT_IN_SCOPE_FOR_ENGAGEMENT}
          </span>
        ) : counts ? (
          <>
            <span className="s1-et-n">
              {counts.documents} {counts.documents === 1 ? "document" : "documents"}
            </span>
            {countOnly ? null : <span className="s1-ws-gr__bar s1-et-bar-track" aria-hidden>
              {/* A zero count draws nothing: a segment keeps a minimum width, so it would show as a stub. */}
              {counts.accepted > 0 ? <span className="s1-ws-gr__seg s1-ws-gr__seg--resolved" style={{ flexGrow: counts.accepted }} /> : null}
              {counts.to_review > 0 ? <span className="s1-ws-gr__seg s1-ws-gr__seg--open" style={{ flexGrow: counts.to_review }} /> : null}
              {counts.issues > 0 ? <span className="s1-ws-gr__seg s1-ws-gr__seg--blocking" style={{ flexGrow: counts.issues }} /> : null}
            </span>}
            {countOnly ? null : (
              <span
                className="s1-ws-gr__pct"
                data-pct={counts.pct_accepted}
                title={`${counts.accepted} of ${counts.values} values accepted${counts.issues ? `, ${counts.issues} with issues` : ""}`}
              >
                {wholePercent(counts.pct_accepted)}% accepted
              </span>
            )}
          </>
        ) : (
          <span className="s1-et-fill" />
        )}
        <span className="s1-et-actions">{actions}</span>
      </div>
      {open ? <div className="s1-et-body">{children}</div> : null}
    </section>
  );
}

/* =============================== dialogs =============================== */

function useSubmit(onError: OnError) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function run(task: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await task();
    } catch (e) {
      setBusy(false);
      // An ended session signs the reviewer out; anything else is told in the window.
      if (onError?.(e)) return;
      setError(userFacingApiError(e));
    }
  }
  return { busy, error, run };
}

function MoveDialog({
  tree,
  doc,
  from,
  section,
  lineMap,
  placeLabel,
  onError,
  onCancel,
  onMove,
}: {
  tree: EvidenceTreeData;
  doc: TreeDocRow;
  from: string;
  /** Where the row sits now (a block, or its line). */
  section: string;
  lineMap: Map<string, CalculationLine>;
  placeLabel: (key: string) => string;
  onError: OnError;
  onCancel: () => void;
  onMove: (to: string, reread?: RereadChoice) => Promise<void>;
}) {
  const [to, setTo] = useState("");
  const [confirming, setConfirming] = useState(false);
  const { busy, error, run } = useSubmit(onError);
  const here = new Set([from, section]);
  const groups = useMemo(() => {
    const scopeLabel = new Map(tree.blocks.supporting.scopes.map((s) => [s.scope, s.label]));
    const categoryLabel = new Map(tree.blocks.supporting.scopes.flatMap((s) => s.categories.map((c) => [c.category, c.label] as const)));
    const byGroup = new Map<string, CalculationLine[]>();
    for (const line of tree.lines) {
      if (line.key === from || line.key === section) continue;
      const name = `${scopeLabel.get(line.scope) ?? line.scope} › ${categoryLabel.get(line.category) ?? line.category}`;
      byGroup.set(name, [...(byGroup.get(name) ?? []), line]);
    }
    return [...byGroup.entries()];
  }, [tree, from, section]);
  // Every category's Unassigned folder, by the key the tree gives it.
  const generals = tree.blocks.supporting.scopes.flatMap((s) =>
    s.categories.flatMap((c) => (c.general && !here.has(c.general.key) ? [{ key: c.general.key, label: `${s.label} › ${c.label} › ${c.general.label}` }] : []))
  );
  const blocks = [
    { key: BLOCK_SUMMARY, label: "Summary documents and workbook" },
    { key: BLOCK_UNASSIGNED, label: "Unassigned documents" },
    { key: SUPPORTING_UNASSIGNED, label: "Unassigned supporting evidence" },
  ].filter((b) => !here.has(b.key));
  // Only a line that still exists has a calculation to change.
  const affected = [from, to].filter((k) => isLineKey(k) && lineMap.has(k)).map(placeLabel);
  const needsConfirm = affected.length > 0;
  const toLine = lineMap.get(to);
  const fromSummary = from === BLOCK_SUMMARY || section === BLOCK_SUMMARY;
  // What changes: the values this placement holds, and the lines whose calculations read them.
  let consequence: string | null = null;
  const rereadAs = toLine?.read_as && doc.detected_type !== toLine.read_as ? toLine.read_as : null;
  if (needsConfirm && !fromSummary && !rereadAs) {
    const n = doc.values;
    const fromName = lineMap.has(from) ? placeLabel(from) : null;
    const toName = toLine ? placeLabel(to) : null;
    if (n === 0) consequence = "This document has no values yet, so no calculation changes.";
    else if (fromName && toName) consequence = `${valuesText(n)} from ${fromName} to ${toName}. Both lines' calculations change.`;
    else if (toName) consequence = `${valuesText(n)} to ${toName}. Its calculation changes.`;
    else if (fromName) consequence = `${valuesText(n)} out of ${fromName}. Its calculation changes.`;
  }
  // A re-read takes the document off every other line it is on, so the reviewer chooses.
  const alsoOn = rereadAs ? doc.also_in.filter((k) => k !== to && k !== from && lineMap.has(k)).map(placeLabel) : [];
  const choosing = confirming && alsoOn.length > 0;
  // Moves that are allowed but whose values will not count where they land. A line that holds a document type
  // reads the document again as that type, so its values are new, and start unreviewed.
  let warning: string | null = null;
  if (rereadAs) {
    warning = `The document will be read again as ${rereadAs}. The values it gives start unreviewed, and the earlier reading stays in the record.`;
  } else if (toLine && fromSummary) {
    warning = "Summary documents are reference only. Moving it onto this line makes any values it holds count in this line's calculation.";
  } else if (to === BLOCK_SUMMARY && !fromSummary) {
    warning = "Summary documents are reference only. Moving it there stops its values counting in any calculation.";
  } else if (toLine && doc.value_family && toLine.family !== doc.value_family) {
    const why = toLine.family ? `it calculates ${FAMILY_WORDS[toLine.family]}` : "no calculation reads this kind of line";
    warning = `These values won't count on this line, because ${why}. They will show as not placed.`;
  }

  return (
    <Dialog title="Move to…" onClose={onCancel} closeDisabled={busy}>
      <p className="s1-modal__note">
        Moves {doc.file_name} from {placeLabel(from)}. Only this placement moves; the document stays where else it is used.
      </p>
      <label className="s1-modal__field">
        <span>Move to</span>
        <Dropdown
          ariaLabel="Move to"
          value={to}
          disabled={confirming || busy}
          onChange={setTo}
          options={[
            { value: "", label: "Choose where it goes" },
            ...blocks.map((b) => ({ value: b.key, label: b.label, group: "Blocks" })),
            ...generals.map((g) => ({ value: g.key, label: g.label, group: "Unassigned folders" })),
            ...groups.flatMap(([name, lines]) => lines.map((l) => ({ value: l.key, label: treeLineTitle(l), group: name }))),
          ]}
        />
      </label>
      {warning ? (
        <p className="s1-modal__note" role="status">
          {warning}
        </p>
      ) : null}
      {choosing ? (
        <p className="s1-modal__note" role="alert">
          {doc.file_name} is also on {alsoOn.join(" and ")}. Re-reading it as {rereadAs} takes it off those lines.
        </p>
      ) : confirming ? (
        <p className="s1-modal__note" role="alert">
          {consequence ?? `This changes the calculation for ${affected.join(" and ")}.`}
        </p>
      ) : null}
      {error ? (
        <p className="s1-modal__note" role="alert">
          Not moved. {error}
        </p>
      ) : null}
      <div className="s1-modal__actions">
        {choosing ? (
          <>
            {/* The safe choice has the focus: it moves only this placement and leaves the document as it is. */}
            <button className="s1-button s1-button--pri" type="button" autoFocus disabled={busy} onClick={() => void run(() => onMove(to, "move_only"))}>
              Move without re-reading
            </button>
            <button className="s1-button" type="button" disabled={busy} onClick={() => void run(() => onMove(to, "reread"))}>
              Re-read and move
            </button>
          </>
        ) : (
        <button
          className="s1-button s1-button--pri"
          type="button"
          disabled={!to || busy}
          onClick={() => {
            if (needsConfirm && !confirming) setConfirming(true);
            else void run(() => onMove(to));
          }}
        >
          {confirming ? "Confirm move" : "Move"}
        </button>
        )}
        <button className="s1-button" type="button" onClick={confirming ? () => setConfirming(false) : onCancel}>
          {confirming ? "Back" : "Cancel"}
        </button>
      </div>
    </Dialog>
  );
}

function FolderMoveDialog({
  doc,
  folders,
  onError,
  onCancel,
  onMove,
}: {
  doc: TreeDocRow;
  folders: TreeFolder[];
  onError: OnError;
  onCancel: () => void;
  onMove: (folderId: string | null) => Promise<void>;
}) {
  const current = doc.folder_id ?? "";
  const [to, setTo] = useState(current);
  const { busy, error, run } = useSubmit(onError);
  return (
    <Dialog title="Move to folder…" onClose={onCancel} closeDisabled={busy}>
      <label className="s1-modal__field">
        <span>Move {doc.file_name} to</span>
        <Dropdown
          ariaLabel="Folder"
          value={to}
          disabled={busy}
          onChange={setTo}
          options={[
            { value: "", label: "Summary documents and workbook" },
            ...[...folders].sort((a, b) => a.name.localeCompare(b.name)).map((f) => ({ value: f.folder_id, label: f.name })),
          ]}
        />
      </label>
      {error ? (
        <p className="s1-modal__note" role="alert">
          Not moved. {error}
        </p>
      ) : null}
      <div className="s1-modal__actions">
        <button className="s1-button s1-button--pri" type="button" disabled={busy || to === current} onClick={() => void run(() => onMove(to || null))}>
          Move
        </button>
        <button className="s1-button" type="button" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </Dialog>
  );
}

function SuggestAgainDialog({ engagementId, onError, onDone, onClose }: { engagementId: string; onError: OnError; onDone: () => void; onClose: () => void }) {
  const { busy, error, run } = useSubmit(onError);
  const answer = (send: (id: string) => Promise<unknown>) =>
    void run(async () => {
      await send(engagementId);
      onDone();
    });
  return (
    <Dialog title="Suggest calculation lines" onClose={onClose} closeDisabled={busy}>
      <p className="s1-modal__note">New summary documents were added. Do you want Sustentra&apos;s AI to suggest the calculation lines again?</p>
      {error ? (
        <p className="s1-modal__note" role="alert">
          Not saved. {error}
        </p>
      ) : null}
      <div className="s1-modal__actions">
        <button className="s1-button s1-button--pri" type="button" disabled={busy} onClick={() => answer(suggestEvidenceLines)}>
          Yes
        </button>
        <button className="s1-button" type="button" disabled={busy} onClick={() => answer(dismissLineSuggestion)}>
          Not now
        </button>
      </div>
    </Dialog>
  );
}

function NewLineDialog({
  dialog,
  tree,
  engagement,
  onOpenMethodology,
  onError,
  onCancel,
  onCreate,
}: {
  dialog: Extract<Dialog, { kind: "newLine" | "newFuel" }>;
  tree: EvidenceTreeData;
  engagement: EngagementConfig;
  onOpenMethodology?: () => void;
  onError: OnError;
  onCancel: () => void;
  onCreate: (entry: EvidenceLineSetting, isFuel: boolean) => Promise<void>;
}) {
  const isFuel = dialog.kind === "newFuel";
  const category = isFuel ? dialog.category.category : dialog.category;
  const { busy, error, run } = useSubmit(onError);
  const [fuel, setFuel] = useState("");
  const [anchor, setAnchor] = useState("");
  const [name, setName] = useState("");
  const company = category === "contractual";
  // The server's `split_by_documents`: these can also be Company-wide or carry a name the reviewer types. Biogenic,
  // steam, heat and cooling stay per facility.
  const anyLine = !company && category !== "biogenic" && (category !== "purchased_energy" || (!isFuel && dialog.level2.level2 === "electricity"));
  const companyAnchor = { id: tree.anchors_for_contractual ?? "company", label: "Company-wide", kind: "company" as const };
  const facilities = engagement.facilities.filter((f) => f.name.trim()).map((f) => ({ id: f.facilityId, label: f.name, kind: "facility" as const }));
  const anchors = company
    ? [companyAnchor]
    : anyLine
      ? [companyAnchor, ...facilities, { id: "custom", label: "Type a name", kind: "custom" as const }]
      : facilities;
  const chosen = company ? anchors[0] : anchors.find((a) => a.id === anchor);
  const typed = chosen?.kind === "custom";
  const level2Label = isFuel ? fuel.trim() : dialog.level2.label;
  const ready = Boolean(chosen && level2Label && (!typed || name.trim()));
  // A line this fuel already has at that anchor (a new fuel is checked by the server).
  const exists =
    ready && !isFuel && !typed && tree.lines.some((l) => l.category === category && l.level2 === dialog.level2.level2 && l.anchor_id === chosen!.id);
  const [word, example] = level2Words(category);
  const title = isFuel ? `New ${word}` : `New calculation line in ${dialog.level2.label}`;

  const dialogIcon = isFuel ? <IconPlus size={18} /> : undefined;
  const dialogContext = isFuel ? `${dialog.scopeLabel} · ${dialog.category.label}` : undefined;

  if (anchors.length === 0) {
    return (
      <Dialog title={title} icon={dialogIcon} context={dialogContext} onClose={onCancel} closeDisabled={busy}>
        <p className="s1-modal__note">
          Accept the company&apos;s facility list in Methodology review first, then add the line.
        </p>
        <div className="s1-modal__actions">
          {onOpenMethodology ? (
            <button className="s1-button s1-button--pri" type="button" onClick={onOpenMethodology}>
              Open Methodology review
            </button>
          ) : null}
          <button className="s1-button" type="button" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </Dialog>
    );
  }

  return (
    <Dialog title={title} icon={dialogIcon} context={dialogContext} onClose={onCancel} closeDisabled={busy}>
      {isFuel ? (
        <label className="s1-modal__field">
          <span>{`${capital(word)} name`}</span>
          <input className="s1-input" value={fuel} placeholder={`e.g. ${example}`} onChange={(e) => setFuel(e.target.value)} />
        </label>
      ) : null}
      {company ? null : (
        <label className="s1-modal__field">
          <span>{anyLine ? "Calculation line" : "Facility"}</span>
          <Dropdown
            ariaLabel={anyLine ? "Calculation line" : "Facility"}
            value={anchor}
            onChange={setAnchor}
            options={[{ value: "", label: "Choose one" }, ...anchors.map((a) => ({ value: a.id, label: a.label }))]}
          />
        </label>
      )}
      {/* A Company-wide line is always called that, so there is no name to give it. */}
      {company || chosen?.kind === "company" ? null : (
        <label className="s1-modal__field">
          <span>Line name {typed ? null : <span className="s1-optional">Optional</span>}</span>
          <input className="s1-input" value={name} placeholder={typed ? "" : (chosen?.label ?? "")} onChange={(e) => setName(e.target.value)} />
        </label>
      )}
      {exists ? (
        <p className="s1-modal__note" role="alert">
          That line already exists.{chosen?.kind === "company" ? null : " Pick another facility."}
        </p>
      ) : null}
      {error ? (
        <p className="s1-modal__note" role="alert">
          Not saved. {error}
        </p>
      ) : null}
      <div className="s1-modal__actions">
        <button
          className="s1-button s1-button--pri"
          type="button"
          disabled={!ready || exists || busy}
          onClick={() =>
            void run(() =>
              onCreate(
                {
                  scope: dialog.scope,
                  category,
                  level2_label: level2Label,
                  anchor_kind: chosen!.kind,
                  anchor_id: typed ? "" : chosen!.id,
                  label: chosen!.kind === "company" ? chosen!.label : name.trim() || chosen!.label,
                },
                isFuel
              )
            )
          }
        >
          {isFuel ? `Add ${word}` : "Add line"}
        </button>
        <button className="s1-button" type="button" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </Dialog>
  );
}

function TextDialog({
  title,
  label,
  initial,
  action,
  maxLength = 120,
  check,
  onError,
  onCancel,
  onSubmit,
}: {
  title: string;
  label: string;
  initial: string;
  action: string;
  /** The longest name the field takes (120 unless the thing named has a shorter limit). */
  maxLength?: number;
  /** A sentence for a name that can't be used (shown at once, the action waits); null when it is fine. */
  check?: (name: string) => string | null;
  onError: OnError;
  onCancel: () => void;
  onSubmit: (value: string) => Promise<void>;
}) {
  const [value, setValue] = useState(initial);
  const { busy, error, run } = useSubmit(onError);
  const text = value.trim();
  const problem = text && text !== initial ? (check?.(text) ?? null) : null;
  return (
    <Dialog title={title} onClose={onCancel} closeDisabled={busy}>
      <label className="s1-modal__field">
        <span>{label}</span>
        <input
          className="s1-input"
          value={value}
          maxLength={maxLength}
          aria-invalid={problem ? true : undefined}
          onChange={(e) => setValue(e.target.value)}
        />
      </label>
      {problem ? (
        <p className="s1-modal__note" role="alert">
          {problem}
        </p>
      ) : null}
      {error ? (
        <p className="s1-modal__note" role="alert">
          Not saved. {error}
        </p>
      ) : null}
      <div className="s1-modal__actions">
        <button className="s1-button s1-button--pri" type="button" disabled={!text || text === initial || Boolean(problem) || busy} onClick={() => void run(() => onSubmit(text))}>
          {action}
        </button>
        <button className="s1-button" type="button" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </Dialog>
  );
}

function ConfirmDialog({
  title,
  body,
  action,
  onError,
  onCancel,
  onConfirm,
}: {
  title: string;
  body: string;
  action: string;
  onError: OnError;
  onCancel: () => void;
  onConfirm: () => Promise<void>;
}) {
  const { busy, error, run } = useSubmit(onError);
  return (
    <Dialog title={title} onClose={onCancel} closeDisabled={busy}>
      <p className="s1-modal__note">{body}</p>
      {error ? (
        <p className="s1-modal__note" role="alert">
          Not deleted. {error}
        </p>
      ) : null}
      <div className="s1-modal__actions">
        <button className="s1-button s1-button--pri" type="button" disabled={busy} onClick={() => void run(onConfirm)}>
          {action}
        </button>
        <button className="s1-button" type="button" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </Dialog>
  );
}
