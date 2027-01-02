"use client";

import type { DraftRequest } from "../api/assistantAsk";
import { DocumentContentView, type DocumentContent } from "./DocumentContentView";
import { IconActivity, IconChevronDown, IconChevronRight, IconClose, IconCloudUpload, IconDownload, IconEvidence, IconGrip, IconLock, IconPlus, IconSearch, IconSend, IconSparkle, IconSwitch, IconTrash } from "./icons";
import {
  deleteReply,
  getPlacementSuggestions,
  getReplyFileContent,
  getReplyFilePreview,
  getThread,
  newIdempotencyKey,
  postReply,
  replaceWithReplyFile,
  replyFileDownloadPath,
  replyFileMessage,
  saveReplyFile,
  threadMessage,
  type FiledAnswer,
  type PlacedFile,
  type PlacementSuggestions,
  type Reply,
  type ReplaceChoice,
  type SuggestedFolder,
  type ThreadResponse,
} from "../api/requestThreads";
import { requestRead } from "../api/processingRuns";
import { isCode as isTreeCode, type TreeRequest } from "../api/requestTree";
import {
  createRequestCategory,
  deleteRequestCategory,
  getRequestTree,
  isCode,
  moveRequest,
  renameRequestCategory,
  requestTreeMessage,
  requestTreeView,
  SERVER_STATUS,
  STATUS_FROM_SERVER,
  type DeletedCategory,
  type RequestTreeResponse,
  type RequestTreeView,
} from "../api/requestTree";
import { NOT_IN_SCOPE_FOR_ENGAGEMENT } from "../utils/lockedCategories";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { sendLine, sendWarning as sendWarningOf, type SendOutcome } from "../requests/sendOutcome";
import type { SendMessage, SendOptions } from "../api/requests";
import { andThen, NOT_SAVED_TITLE, problemText, settle, useStillOpen, type MaybePromise } from "../requests/maybePromise";
import {
  askStatus,
  canHoldCategories,
  folderChoices,
  REQUEST_TABS,
  rootKey,
  STATUS_LABEL,
  type AskStatus,
  type GroupNode,
  type RequestTab,
} from "../requests/requestTree";
import type { AskDraft, AttachedFiles } from "../requests/requestsStore";
import { downloadFile } from "../requests/threadFiles";
import {
  attachProblem,
  EMPTY_THREAD,
  fileMeta,
  type FileAction,
  type RequestThread,
  type RequestThreads,
  type ThreadAuthor,
  type ThreadFile,
  type ThreadMessage,
} from "../requests/threads";
import { avatarTone, initials } from "../utils/personAvatar";
import { messageWords, requestWords } from "../requests/requestText";
import { whoActed } from "../requests/whoActed";
import type { EngagementConfig } from "../types";
import type { Ask, AskState, RequestType } from "../types/requests";
import { REQUEST_TYPES } from "../types/requests";
import { readablePeriod } from "../utils/formatPeriod";
import type { CoverageRule } from "../types/verification";
import { AnchoredPopover } from "./AnchoredPopover";
import { ActionMenu, type ActionMenuEntry } from "./ActionMenu";
import { AddToRequestsModal, type AddToRequestsTarget } from "./AddToRequestsModal";
import { SHOW_COVERAGE } from "../constants/features";
import { CoveragePanel, type CoverageState } from "./CoveragePanel";
import { Dialog } from "./Dialog";
import { Dropdown } from "./Dropdown";
import { NoteButton } from "./Notes";
import { useToast } from "./Toast";

/**
 * Requests: every request and reply for the engagement, for the team and the client, in one place
 * (Claire's Requests mockup, artboard 1; W-04). Three sub-tabs group the requests the way their
 * screens are laid out (see requests/requestTree.ts), with folders the team can add.
 * The holds, load-bearing:
 *   1. Nothing sends from the product yet: Send assembles one message to copy or open in
 *      mail; "mark as sent" is a click; no internal id appears in the message.
 *   2. Nothing resolves on its own: closing is a click with an optional link and note; a problem
 *      that comes back is a new ask linked to the old, which stays closed.
 *   3. Row tints never carry meaning alone: the status label is always present.
 * Asks are raised on Supporting documents and Extraction review, or here. Every write routes
 * through the store.
 */

const STATE_ORDER: Record<AskState, number> = { not_yet_sent: 0, requested: 1, resolved: 2, withdrawn: 3 };
const DOCUMENT_TYPES: RequestType[] = ["missing_document", "replace_document"];
/** Shared state pill per status: today's pills for today's states; "to review" is amber. */
const STATUS_CHIP: Record<AskStatus, string> = {
  not_yet_sent: "open",
  awaiting_client: "active",
  awaiting_review: "open",
  closed: "resolved",
  withdrawn: "withdrawn",
};
const FILTERS: AskStatus[] = ["not_yet_sent", "awaiting_client", "awaiting_review", "closed", "withdrawn"];
const FILTER_DOT: Partial<Record<AskStatus, string>> = { awaiting_client: "progress", awaiting_review: "warning" };

/** A reply's file the server saved into a folder or used to replace a document (requests.md, save / replace). */
export interface ReplyFileFiled {
  askId: string;
  file: ThreadFile;
  answer: FiledAnswer;
}


/** How the Requests screen reads and changes the tree: the server's routes in the app (the demo backend answers them
 *  in the demo), the demo backend's routes in a test. */
export interface RequestTreeApi {
  load: (tab: RequestTab) => Promise<RequestTreeResponse>;
  createCategory: (tab: RequestTab, parentKey: string | null, label: string) => Promise<unknown>;
  renameCategory: (key: string, label: string) => Promise<unknown>;
  deleteCategory: (key: string) => Promise<DeletedCategory>;
  move: (askId: string, category: string) => Promise<unknown>;
  /** The demo's backend can answer at once: the screen then draws the tree with the requests, never empty first. */
  loadNow?: (tab: RequestTab) => RequestTreeResponse;
}

/** A scope's node, on Supporting documents ("scope:s1") and on Verification ("verification:scope:s1"). */
const isScopeKey = (key: string) => /^(verification:)?scope:/.test(key);

/** The routes of requests.md for one engagement. */
export function apiRequestTree(engagementId: string): RequestTreeApi {
  return {
    load: (tab) => getRequestTree(engagementId, tab),
    createCategory: (tab, parentKey, label) => createRequestCategory(engagementId, tab, parentKey, label),
    renameCategory: (key, label) => renameRequestCategory(engagementId, key, label),
    deleteCategory: (key) => deleteRequestCategory(engagementId, key),
    move: (askId, category) => moveRequest(engagementId, askId, category),
  };
}

/** How the Requests screen reads and writes a request's thread (requests.md, "Threads and replies"). */
export interface RequestThreadApi {
  load: (askId: string) => Promise<ThreadResponse>;
  reply: (askId: string, body: string, files: File[], idempotencyKey: string, clientResponse?: boolean) => Promise<Reply>;
  deleteReply: (askId: string, replyId: string) => Promise<Reply>;
  /** Where a reply's file is downloaded from (the contract's download route; the demo's own copy). Null: kept in this
   *  browser by its id (the demo). */
  fileUrl: (askId: string, replyId: string, fileId: string) => string | null;
  /** The demo answers at once. */
  loadNow?: (askId: string) => ThreadResponse;
  /** The file inline (PDF, PNG, JPEG); 415 preview_not_available otherwise. */
  preview: (askId: string, replyId: string, fileId: string) => Promise<Blob>;
  /** A CSV, Excel, Word, text or email file's content (B-5); 415 for a PDF or an image. */
  content?: (askId: string, replyId: string, fileId: string) => Promise<DocumentContent>;
  suggestions: (askId: string, replyId: string, fileId: string, background?: boolean) => Promise<PlacementSuggestions>;
  save: (askId: string, replyId: string, fileId: string, folderKey: string, newFolderLabel: string | null) => Promise<FiledAnswer>;
  replace: (askId: string, replyId: string, fileId: string, documentId: string) => Promise<FiledAnswer>;
  /** Ask for the new document's first read when the server didn't queue it (POST /documents/{id}/processing-runs). */
  startRead?: (documentId: string) => Promise<unknown>;
}

/** The thread routes of requests.md for one engagement. */
export function apiRequestThreads(engagementId: string): RequestThreadApi {
  return {
    load: (askId) => getThread(engagementId, askId),
    reply: (askId, body, files, key, clientResponse) => postReply(engagementId, askId, body, files, key, clientResponse),
    deleteReply: (askId, replyId) => deleteReply(engagementId, askId, replyId),
    fileUrl: (askId, replyId, fileId) => replyFileDownloadPath(engagementId, askId, replyId, fileId),
    preview: (askId, replyId, fileId) => getReplyFilePreview(engagementId, askId, replyId, fileId),
    content: (askId, replyId, fileId) => getReplyFileContent(engagementId, askId, replyId, fileId),
    suggestions: (askId, replyId, fileId, background) =>
      background ? getPlacementSuggestions(engagementId, askId, replyId, fileId, { background }) : getPlacementSuggestions(engagementId, askId, replyId, fileId),
    save: (askId, replyId, fileId, folderKey, label) => saveReplyFile(engagementId, askId, replyId, fileId, folderKey, label),
    replace: (askId, replyId, fileId, documentId) => replaceWithReplyFile(engagementId, askId, replyId, fileId, documentId),
    startRead: (documentId) => requestRead(documentId),
  };
}

type ViewProps = Parameters<typeof RequestsView>[0];
type TreeProps =
  | "requestTree"
  | "onOpenTab"
  | "onCreateCategory"
  | "onRenameCategory"
  | "onDeleteCategory"
  | "onMoveRequest"
  | "serverThread"
  | "onOpenThread"
  | "onPostReply"
  | "onDeleteReply"
  | "replyFileUrl"
  | "fileApi";

/**
 * Requests on the server's tree (S-05): reads the open sub-tab first and the other two in the background, reads them
 * again whenever the requests or their threads change, and after every category change or move.
 */
export function EvidenceRequests({
  treeApi,
  threadApi,
  onTreeChanged,
  ...props
}: Omit<ViewProps, TreeProps> & {
  treeApi: RequestTreeApi;
  /** A request's thread, its replies and their files. Without it a thread shows only what the page keeps. */
  threadApi?: RequestThreadApi;
  /** A category, move or reply was saved (the demo saves them with the rest of its state). */
  onTreeChanged?: () => void;
}) {
  // Each opened thread as the server last answered it.
  const [threadsRead, setThreadsRead] = useState<Record<string, ThreadResponse>>({});
  const threadRef = useRef(threadApi);
  useEffect(() => {
    threadRef.current = threadApi;
  });
  const readThread = useCallback(async (askId: string) => {
    const api = threadRef.current;
    if (!api) return;
    const now = api.loadNow?.(askId);
    const thread = now ?? (await api.load(askId));
    setThreadsRead((cur) => ({ ...cur, [askId]: thread }));
  }, []);
  const [fetched, setTrees] = useState<Partial<Record<RequestTab, RequestTreeResponse>>>({});
  // A category change or move saved: the trees are read again.
  const [version, setVersion] = useState(0);
  const [loadProblem, setLoadProblem] = useState<string | null>(null);
  const latest = useRef(0);
  // The routes as given now (a caller may hand a new object each render); the engagement decides when to read again.
  const apiRef = useRef(treeApi);
  useEffect(() => {
    apiRef.current = treeApi;
  });
  const engagementId = props.engagement.engagementId;
  // One sub-tab's tree. `fresh` (on open, and after any change): the other sub-tabs' trees are dropped, so the strip
  // takes their counts from this answer's tabCounts and opening one reads it anew.
  const read = useCallback(
    async (tab: RequestTab, fresh: boolean) => {
      const call = ++latest.current;
      try {
        const tree = await apiRef.current.load(tab);
        if (call !== latest.current) return;
        setTrees((cur) => (fresh ? { [tab]: tree } : { ...cur, [tab]: tree }));
        setLoadProblem(null);
      } catch (error) {
        if (call === latest.current) setLoadProblem(requestTreeMessage(error));
      }
    },
    // A new engagement reads its own trees.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [engagementId]
  );
  // The open sub-tab only (the strip's other counts come with it); again when the requests or their replies change.
  const first = useRef<RequestTab>("documents");
  const now = Boolean(treeApi.loadNow);
  useEffect(() => {
    if (now) return;
    const timer = window.setTimeout(() => void read(first.current, true), 0);
    return () => window.clearTimeout(timer);
  }, [now, read, props.asks, props.threads, version]);
  // Answered at once (the demo): the trees follow the requests and threads as they are on this render.
  const loadNow = treeApi.loadNow;
  const instant = useMemo(
    () => (loadNow ? (Object.fromEntries(REQUEST_TABS.map((t) => [t.tab, loadNow(t.tab)])) as Record<RequestTab, RequestTreeResponse>) : null),
    // Read again whenever the requests, their threads or a category change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [loadNow, props.asks, props.threads, version, engagementId]
  );
  const trees = instant ?? fetched;
  const view = useMemo(() => requestTreeView(trees), [trees]);
  const after = <T,>(run: () => Promise<T>) => async (): Promise<T> => {
    const answer = await run();
    onTreeChanged?.();
    setVersion((v) => v + 1);
    return answer;
  };
  return (
    <>
      {loadProblem ? (
        <div className="s1-system-banner" role="alert">
          <strong>Couldn&rsquo;t load Requests</strong>
          <span>{loadProblem}</span>
        </div>
      ) : null}
      <RequestsView
        {...props}
        requestTree={view}
        treeFailed={loadProblem !== null}
        onOpenTab={(tab) => {
          first.current = tab;
          if (!trees[tab]) void read(tab, false);
        }}
        onCreateCategory={(tab, parentKey, label) => after(() => apiRef.current.createCategory(tab, parentKey, label))()}
        onRenameCategory={(key, label) => after(() => apiRef.current.renameCategory(key, label))()}
        onDeleteCategory={(key) =>
          after(async () => {
            try {
              return await apiRef.current.deleteCategory(key);
            } catch (error) {
              // Already deleted: done.
              if (isCode(error, "category_not_found")) return { deleted: [key], movedRequests: 0, movedTo: "", message: "" };
              throw error;
            }
          })()
        }
        onMoveRequest={(askId, category) => after(() => apiRef.current.move(askId, category))()}
        serverThread={(askId) => threadsRead[askId]}
        onOpenThread={(askId) => void readThread(askId).catch(() => undefined)}
        onPostReply={(askId, body, files, key, clientResponse) =>
          after(async () => {
            const reply = await (clientResponse
              ? threadRef.current!.reply(askId, body, files, key, true)
              : threadRef.current!.reply(askId, body, files, key));
            await readThread(askId);
            return reply;
          })()
        }
        onDeleteReply={(askId, replyId) =>
          after(async () => {
            const tombstone = await threadRef.current!.deleteReply(askId, replyId);
            await readThread(askId);
            return tombstone;
          })()
        }
        replyFileUrl={(askId, replyId, fileId) => threadRef.current?.fileUrl(askId, replyId, fileId) ?? null}
        fileApi={
          threadApi
            ? {
                preview: (askId, replyId, fileId) => threadRef.current!.preview(askId, replyId, fileId),
                content: threadApi.content ? (askId, replyId, fileId) => threadRef.current!.content!(askId, replyId, fileId) : undefined,
                suggestions: (askId, replyId, fileId, background) => threadRef.current!.suggestions(askId, replyId, fileId, background),
                // Save or replace; then the first read if the server didn't queue it; then the thread (the server's
                // system line) and the tree are read again.
                file: (askId, replyId, fileId, choice) =>
                  after(async () => {
                    const api = threadRef.current!;
                    const answer =
                      choice.kind === "save"
                        ? await api.save(askId, replyId, fileId, choice.folderKey, choice.newFolderLabel)
                        : await api.replace(askId, replyId, fileId, choice.documentId);
                    if (!answer.document?.processing_run && !answer.already_saved && api.startRead) await api.startRead(answer.document_id);
                    await readThread(askId);
                    return answer;
                  })(),
                reread: (askId) => void readThread(askId).catch(() => undefined),
              }
            : null
        }
      />
    </>
  );
}

function RequestsView({
  engagement,
  asks,
  coverage,
  onReviewRule,
  requestTree,
  treeFailed = false,
  onOpenTab,
  onCreateCategory,
  onRenameCategory,
  onDeleteCategory,
  onMoveRequest,
  serverThread,
  onOpenThread,
  onPostReply,
  onDeleteReply,
  replyFileUrl,
  myUserId,
  threads: threadsProp,
  onThreadsChange,
  onReplyFileFiled,
  fileApi,
  onSaveAsk,
  requestDraft,
  onRequestDraftOpened,
  onSend,
  onResolve,
  onWithdraw,
  onEdit,
  onReopen,
  onOpenSource,
  serverRecordsActor = false,
}: {
  engagement: EngagementConfig;
  asks: Ask[];
  /** What can and cannot be checked (shown only while SHOW_COVERAGE is on). */
  coverage: CoverageState;
  /** Opens the first value waiting on one check (a card that awaits review offers Review, not Request). */
  onReviewRule?: (rule: CoverageRule) => void;
  /** The three sub-tabs' trees from the server (requests.md): every node, key, placement, status and count. */
  requestTree: RequestTreeView;
  /** The tree could not be read: a sub-tab with no tree lists the requests the page holds, with no folders. */
  treeFailed?: boolean;
  /** A sub-tab was opened: its tree is read if it hasn't been. */
  onOpenTab?: (tab: RequestTab) => void;
  /** User categories (POST, PATCH, DELETE /request-categories) and moves (POST /requests/{id}/category). Each may
   *  answer after the server has; a refusal goes to the banner, and the tree is read again after a change. */
  onCreateCategory: (tab: RequestTab, parentKey: string | null, label: string) => MaybePromise<unknown>;
  onRenameCategory: (key: string, label: string) => MaybePromise<unknown>;
  onDeleteCategory: (key: string) => MaybePromise<{ message: string }>;
  onMoveRequest: (askId: string, category: string) => MaybePromise<unknown>;
  /** A request's thread as the server last answered it (GET .../thread), once opened. */
  serverThread: (askId: string) => ThreadResponse | undefined;
  /** A thread was opened: it is read. */
  onOpenThread: (askId: string) => void;
  /** POST .../replies (multipart) with an Idempotency-Key, then the thread and the tree are read again. */
  onPostReply: (askId: string, body: string, files: File[], idempotencyKey: string, clientResponse?: boolean) => Promise<Reply>;
  /** DELETE .../replies/{id}: my own reply only. */
  onDeleteReply: (askId: string, replyId: string) => Promise<Reply>;
  replyFileUrl: (askId: string, replyId: string, fileId: string) => string | null;
  /** The signed-in person's user id: their own replies can be deleted. */
  myUserId?: string | null;
  /** What the page keeps per request (W-05): the Save to / Replace records. Without
   *  onThreadsChange the page keeps its own. */
  threads?: RequestThreads;
  onThreadsChange?: (next: RequestThreads) => void;
  /** A reply file was saved to Supporting documents or replaced a document there: the app reads them again. */
  onReplyFileFiled?: (filed: ReplyFileFiled) => MaybePromise<void>;
  /** A reply file's preview, placement suggestions, and Save to / Replace (requests.md); null without a thread API. */
  fileApi: {
    preview: (askId: string, replyId: string, fileId: string) => Promise<Blob>;
    content?: (askId: string, replyId: string, fileId: string) => Promise<DocumentContent>;
    suggestions: (askId: string, replyId: string, fileId: string, background?: boolean) => Promise<PlacementSuggestions>;
    file: (
      askId: string,
      replyId: string,
      fileId: string,
      choice: { kind: "save"; folderKey: string; newFolderLabel: string | null } | { kind: "replace"; documentId: string }
    ) => Promise<FiledAnswer>;
    reread: (askId: string) => void;
  } | null;
  /** Raise a request. The changes below may answer at once (the demo) or after the server
   *  has: the screen waits, and says so if one fails. */
  onSaveAsk: (draft: AskDraft, attached?: AttachedFiles) => MaybePromise<unknown>;
  /** A draft request Ask Sustentra made (B-8): it opens as a prefilled New request, to edit and add. */
  requestDraft?: DraftRequest | null;
  onRequestDraftOpened?: () => void;
  onSend: (askIds: string[], lineNumbers: Record<string, number>, message?: SendMessage, options?: SendOptions) => MaybePromise<number | SendOutcome>;
  onResolve: (askId: string, resolution: { link?: string | null; note?: string | null }) => MaybePromise<void>;
  onWithdraw: (askId: string, reason: string) => MaybePromise<void>;
  onEdit: (askId: string, whatIsNeeded: string) => MaybePromise<void>;
  /** Reopens a closed or withdrawn request (POST .../reopen). Team only: the screen is the team's, and the route 404s for a client. */
  onReopen: (askId: string) => MaybePromise<void>;
  onOpenSource: (ask: Ask) => void;
  /** The server records who raised, sent, resolved or withdrew a request: the window does not ask,
   *  and each row says who took its latest step. */
  serverRecordsActor?: boolean;
}) {
  const [ownThreads, setOwnThreads] = useState<RequestThreads>({});
  const threads = threadsProp ?? ownThreads;
  /**
   * A request's thread as shown: the server's replies (team, client, system lines, tombstones), with the Save to /
   * Replace lines the page still keeps itself merged in by time. Notes on a request are never part of it.
   */
  const threadOf = (id: string): RequestThread | undefined => {
    const local = threads[id];
    const read = serverThread(id);
    // Only the page's own lines; anything else kept from before (a demo note in a saved state) is not shown.
    const kept = (local?.messages ?? []).filter((m) => m.system);
    if (!read) return local && { ...local, requestFiles: [], messages: kept };
    const raiser = (team: string | null) => (engagement.engagementTeam ?? []).find((m) => m.name === team);
    const fileOf = (r: Reply) => (f: Reply["files"][number]): ThreadFile => ({ id: f.id, name: f.name, type: f.type, size: f.size, url: replyFileUrl(id, r.id, f.id), replyId: r.id, pageCount: f.pageCount ?? null, ...(f.placed ? { placed: placedAction(f.name, f.placed) } : {}) });
    // DA-2: the files the request was added with are its opening message, shown on the request itself.
    const opening = read.replies.find((r) => r.opening && !r.deleted);
    const fromServer: ThreadMessage[] = read.replies.filter((r) => !r.opening).map((r) => ({
      id: r.id,
      author: {
        name: r.authorName ?? "",
        initials: (r.authorKind === "team" ? raiser(r.authorName)?.initials : null) || initials(r.authorName ?? ""),
        role: r.authorKind === "client" ? "client" : "team",
        ...(r.authorKind === "client" ? { company: engagement.clientContact?.company } : { title: raiser(r.authorName)?.title || "Verifier" }),
      },
      at: r.createdAt,
      text: r.body ?? "",
      files: r.files.map(fileOf(r)),
      ...(r.authorKind === "system" ? { system: true } : {}),
      ...(r.deleted ? { deleted: true } : {}),
      ...(r.clientResponse ? { clientResponse: true } : {}),
      ...(myUserId && r.authorUserId === myUserId && r.authorKind === "team" ? { mine: true } : {}),
    }));
    return {
      ...(local ?? EMPTY_THREAD),
      requestFiles: opening ? opening.files.map(fileOf(opening)) : [],
      messages: [...fromServer, ...kept].sort((a, b) => a.at.localeCompare(b.at)),
    };
  };
  const patchThread = (id: string, patch: (t: RequestThread) => RequestThread) => {
    const next = { ...threads, [id]: patch(threads[id] ?? EMPTY_THREAD) };
    if (onThreadsChange) onThreadsChange(next);
    else setOwnThreads(next);
  };
  const [openThread, setOpenThread] = useState<string | null>(null);
  // W-07: the reply file being previewed, the Save to / Replace popover open on a file, and a file on its way.
  const [preview, setPreview] = useState<{ askId: string; fileId: string } | null>(null);
  const [filePop, setFilePop] = useState<{ askId: string; fileId: string; kind: "save" | "replace"; anchor: HTMLElement } | null>(null);
  const [filePending, setFilePending] = useState<string | null>(null);
  // Why Save to or Replace was refused, said inside the window that asked; another window (or none) doesn't show it.
  const [popProblem, setPopProblem] = useState<{ pop: object; message: string } | null>(null);
  const openPop = useRef(filePop);
  useEffect(() => {
    openPop.current = filePop;
  }, [filePop]);
  // The folder last opened or closed in the tree: New request's default category.
  const [lastFolder, setLastFolder] = useState<string | null>(null);
  const newRequestButton = useRef<HTMLButtonElement>(null);
  // After New request: the request to open, scroll to and give focus to.
  const added = useRef<string | null>(null);
  const revealing = useRef<string | null>(null);
  useEffect(() => {
    const id = revealing.current;
    if (!id) return;
    const title = document.querySelector<HTMLElement>(`[data-thread-for="${CSS.escape(id)}"]`);
    if (!title) return;
    revealing.current = null;
    title.scrollIntoView?.({ block: "center" });
    // Now that the page lists it: its thread (with any opening message) is read.
    onOpenThread(id);
  });

  const [tab, setTab] = useState<RequestTab>("documents");
  const [filter, setFilter] = useState<AskStatus | null>(null);
  /** Folders opened or closed by hand; the rest follow their default. */
  const [openOverride, setOpenOverride] = useState<Record<string, boolean>>({});
  const [expanded, setExpanded] = useState<string[]>([]);
  // The send window, as one opening of it: a new object each time it opens.
  const [sendWindow, setSendWindow] = useState<{ ids: string[]; seen?: string } | null>(null);
  // The server's warning about the last send (contacts it could not reach), shown as sent.
  const [sendWarning, setSendWarning] = useState<string | null>(null);
  const [withdrawFor, setWithdrawFor] = useState<string | null>(null);
  const [resolveFor, setResolveFor] = useState<string | null>(null);
  // Not-yet-sent requests ticked to go out together.
  const [picked, setPicked] = useState<string[]>([]);
  const [editFor, setEditFor] = useState<string | null>(null);
  const [renameFor, setRenameFor] = useState<string | null>(null);
  // One menu open at a time, a request's or a folder's.
  const [menuFor, setMenuFor] = useState<string | null>(null);
  const [newCategory, setNewCategory] = useState<{ tab: RequestTab; parent: string | null } | null>(null);
  const [moveFor, setMoveFor] = useState<Ask | null>(null);
  const [deleteFor, setDeleteFor] = useState<GroupNode | null>(null);
  const [newRequest, setNewRequest] = useState<{ tab: RequestTab; draft?: DraftRequest } | null>(null);
  const [requestRule, setRequestRule] = useState<CoverageRule | null>(null);
  const [dragging, setDragging] = useState<string | null>(null);
  const [dropOn, setDropOn] = useState<string | null>(null);
  // A change that did not go through, and the requests with a change on its way.
  const [problem, setProblem] = useState<string | null>(null);
  const [pendingIds, setPendingIds] = useState<string[]>([]);
  // A close: pending until the server answers, then settled. Either way the request shows Closed
  // at once, before the tree is read again; a settled one only while the request itself is closed.
  const [closing, setClosing] = useState<Record<string, "pending" | "settled">>({});
  // Reopens in one click (S-18b), the same way: Awaiting client at once (a placeholder: the server works out the real
  // status), until the tree read again says otherwise. A refusal puts Closed back and says why in the thread.
  const [reopening, setReopening] = useState<Record<string, "pending" | "settled">>({});
  const [reopenProblem, setReopenProblem] = useState<{ askId: string; text: string } | null>(null);
  // The send window keeps its own, because it covers the page.
  const [sendProblem, setSendProblem] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  const { show: flash, toast } = useToast();
  const showProblem = (error: unknown) => setProblem(problemText(error));
  const showTreeProblem = (error: unknown) => setProblem(requestTreeMessage(error));
  const requestRuleOpen = useStillOpen(requestRule);
  const newRequestOpen = useStillOpen(newRequest);
  const sendWindowOpen = useStillOpen(sendWindow);

  /** Runs a change on one request: it is pending until the server answers, and a failure goes to the banner. */
  function changeRequest<T>(id: string, run: () => MaybePromise<T>, onDone: (value: T) => void, onFail: (error: unknown) => void = showProblem) {
    const release = () => setPendingIds((cur) => cur.filter((x) => x !== id));
    setProblem(null);
    setPendingIds((cur) => [...cur, id]);
    settle(
      run,
      (value) => {
        release();
        onDone(value);
      },
      (error) => {
        release();
        onFail(error);
      }
    );
  }

  /** Close a request, with what answered it and a note from the Close request dialog: Closed at once, "Status
   *  changed." once the server agrees. A refusal puts the status back and says why; already closed (409) counts as
   *  done, and the thread and tree are read again. */
  function closeRequest(ask: Ask, resolution: { link: string | null; note: string | null }) {
    setReopening((cur) => without(cur, ask.id));
    const settled = () => {
      setClosing((cur) => ({ ...cur, [ask.id]: "settled" }));
      flash("Status changed.");
    };
    setClosing((cur) => ({ ...cur, [ask.id]: "pending" }));
    changeRequest(ask.id, () => onResolve(ask.id, resolution), settled, (error) => {
      onOpenThread(ask.id);
      if ((error as { status?: unknown } | null)?.status === 409) {
        settled();
        return;
      }
      setClosing((cur) => without(cur, ask.id));
      showProblem(error);
    });
  }

  /** Reopen a resolved request in one click: Awaiting client at once, "Status changed." once the server agrees, then the
   *  tree and thread are read again and the server's status shows. A refusal puts Closed back and says why where the
   *  button was; "already open" (409) counts as done. */
  function reopenRequest(ask: Ask) {
    const settled = () => {
      setReopening((cur) => ({ ...cur, [ask.id]: "settled" }));
      flash("Status changed.");
    };
    setReopenProblem(null);
    setClosing((cur) => without(cur, ask.id));
    setReopening((cur) => ({ ...cur, [ask.id]: "pending" }));
    changeRequest(
      ask.id,
      () => onReopen(ask.id),
      () => {
        settled();
        onOpenThread(ask.id);
      },
      (error) => {
        setOpenThread(ask.id); // the reason shows under the request, also when Reopen was picked from its menu
        onOpenThread(ask.id);
        if ((error as { status?: unknown } | null)?.status === 409 && ALREADY_OPEN.test(problemText(error))) {
          settled();
          return;
        }
        setReopening((cur) => without(cur, ask.id));
        setReopenProblem({ askId: ask.id, text: problemText(error) });
      }
    );
  }

  // Every node, key and placement is the server's (requests.md): nothing here builds one.
  const { roots, index, placement } = requestTree;

  // Ask Sustentra's draft opens the New request form, filled in; the person edits it and adds it.
  const draftOpened = useRef<DraftRequest | null>(null);
  useEffect(() => {
    if (!requestDraft || draftOpened.current === requestDraft) return;
    draftOpened.current = requestDraft;
    const node = requestDraft.category ? index.get(requestDraft.category) : undefined;
    setNewRequest({ tab: node?.tab ?? tab, draft: requestDraft });
    onRequestDraftOpened?.();
    // Opens once per draft.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [requestDraft]);
  const serverRow = (a: Ask) => requestTree.requests.get(a.id);
  /** A request's pill, from the server's status. */
  const statusOf = (a: Ask): AskStatus => {
    const close = closing[a.id];
    if (close === "pending" || (close === "settled" && a.state === "resolved")) return "closed";
    const row = serverRow(a);
    // Reopened: Sent (a never-sent one: Draft) until the tree, read again, has the request open (then the server's status shows).
    const reopen = reopening[a.id];
    const stale = !row || row.status === "closed" || row.status === "withdrawn";
    if (reopen === "pending" || (reopen === "settled" && a.state !== "resolved" && a.state !== "withdrawn" && stale))
      return a.history.some((h) => h.kind === "sent") ? "awaiting_client" : "not_yet_sent";
    return row ? STATUS_FROM_SERVER[row.status] : askStatus(a);
  };

  const listed = useMemo(() => asks.filter((a) => placement.has(a.id)), [asks, placement]);
  const tabOf = (a: Ask): RequestTab => serverRow(a)?.tab ?? "documents";
  // The tree read failed and this sub-tab has none: the requests the page holds that no tree has placed.
  const heldOnly = treeFailed && !requestTree.loaded.has(tab);
  const inTab = heldOnly ? asks.filter((a) => !placement.has(a.id)) : listed.filter((a) => tabOf(a) === tab);
  const fileOf = (a: Ask) => serverRow(a)?.fileName ?? (a.source.documentId ? a.source.itemLabel : null);
  const visible = filter ? inTab.filter((a) => statusOf(a) === filter) : inTab;
  const narrowed = filter !== null;

  const sortAsks = (list: Ask[]) => [...list].sort((a, b) => STATE_ORDER[a.state] - STATE_ORDER[b.state] || a.raisedAt.localeCompare(b.raisedAt));
  const inFolder = (list: Ask[]) => {
    const m = new Map<string, Ask[]>();
    for (const a of list) {
      const key = placement.get(a.id) ?? "";
      m.set(key, [...(m.get(key) ?? []), a]);
    }
    return m;
  };
  const visibleByFolder = inFolder(visible);
  const allByFolder = inFolder(inTab);
  const subtree = (n: GroupNode, by: Map<string, Ask[]>): Ask[] => [...(by.get(n.key) ?? []), ...n.children.flatMap((c) => subtree(c, by))];

  /** The filter chips' counts: the sub-tab's statusCounts from the server. */
  const tabStatusCount = (s: AskStatus) => requestTree.tabs[tab]?.statusCounts?.[SERVER_STATUS[s]] ?? inTab.filter((a) => statusOf(a) === s).length;
  const allCount = requestTree.tabs[tab]?.statusCounts?.all ?? inTab.length;
  const notYetSent = sortAsks(inTab.filter((a) => a.state === "not_yet_sent"));
  // The ticked ones still waiting to go out, in the page's order.
  const pickedToSend = notYetSent.filter((a) => picked.includes(a.id));

  const isOpen = (n: GroupNode) =>
    openOverride[n.key] ?? (narrowed ? true : n.kind === "user" ? false : subtree(n, allByFolder).length > 0);
  const toggle = (n: GroupNode) => {
    setOpenOverride((cur) => ({ ...cur, [n.key]: !isOpen(n) }));
    setLastFolder(n.key);
  };

  /** Moves a request to a node (POST /requests/{id}/category). Refused: it stays where it was, and the banner says why. */
  function moveAsk(ask: Ask, to: string) {
    if (placement.get(ask.id) === to || index.get(to)?.locked) return;
    changeRequest(
      ask.id,
      () => onMoveRequest(ask.id, to),
      () => {
        setOpenOverride((cur) => ({ ...cur, [to]: true }));
        flash(`Moved to ${index.get(to)?.label ?? "the folder"}`);
      },
      showTreeProblem
    );
  }

  function addCategory(name: string, inTabOf: RequestTab, parent: string | null) {
    setProblem(null);
    settle(
      () => onCreateCategory(inTabOf, parent, name),
      () => {
        if (parent) setOpenOverride((cur) => ({ ...cur, [parent]: true }));
        setTab(inTabOf);
        flash(`Category added: ${name}`);
      },
      showTreeProblem
    );
  }

  function renameCategory(key: string, name: string) {
    setProblem(null);
    settle(() => onRenameCategory(key, name), () => flash(`Renamed to ${name}`), showTreeProblem);
  }

  /** Ids to send; a single request already with the client is sent again. */
  const openSend = (ids: string[]) => {
    setSendProblem(null);
    setSendWarning(null);
    // What the page shows as the request's latest activity now: sending again is refused if the client has replied since.
    const only = ids.length === 1 ? asks.find((a) => a.id === ids[0]) : undefined;
    setSendWindow({ ids, seen: (only && serverRow(only)?.lastActivityAt) || undefined });
  };

  /* ------------------------------------------------------------------ rows */

  function groupRows(n: GroupNode, depth: number): ReactNode[] {
    // The sub-tab's top level: its requests with no group row over them.
    if (n.kind === "root") return sortAsks(visibleByFolder.get(n.key) ?? []).flatMap((ask) => requestRows(ask, depth));
    const shownHere = subtree(n, visibleByFolder).length;
    if (narrowed && shownHere === 0) return [];
    if (n.kind === "heading") {
      return [
        <tr key={n.key} className="s1-reqtree-heading">
          <td />
          <td colSpan={6}>
            <span className="s1-reqtree-label" style={{ "--reqtree-depth": depth } as React.CSSProperties}>
              {n.label}
            </span>
          </td>
        </tr>,
        // Requests filed on the heading itself (a Methodology section) come first.
        ...sortAsks(visibleByFolder.get(n.key) ?? []).flatMap((ask) => requestRows(ask, depth + 1)),
        ...n.children.flatMap((c) => groupRows(c, depth)),
      ];
    }
    const open = isOpen(n);
    // A user category is the only kind that can be renamed or deleted; the built-in folders mirror the other screens.
    const user = n.kind === "user" ? n : null;
    const menu: ActionMenuEntry[] = [
      ...(user ? [{ label: "Rename", action: () => setRenameFor(n.key) }] : []),
      ...(canHoldCategories(n) && !n.locked && (n.kind !== "user" || (n.depth ?? 1) < 2)
        ? [{ label: "Add sub-category", action: () => setNewCategory({ tab: n.tab, parent: n.key }), icon: <IconPlus size={16} /> }]
        : []),
      ...(user ? [{ label: "Delete", action: () => setDeleteFor(user), icon: <IconTrash size={16} />, danger: true, separator: true }] : []),
    ];
    // The level a row ranks at. A scope with a request of its own draws as a folder, and the categories of the
    // Verification tab have nothing under them: both still look like what they are.
    const scope = isScopeKey(n.key);
    const nameLevel = scope ? " s1-reqtree-name--strong s1-reqtree-name--scope"
      : n.kind === "line" ? " s1-reqtree-name--line"
      : (n.kind === "fuel" || n.kind === "general") && !(n.parent && isScopeKey(n.parent)) ? ""
      : " s1-reqtree-name--strong";
    const rows: ReactNode[] = [
      <tr
        key={n.key}
        className={`s1-reqtree-group${scope ? " s1-reqtree-scope" : ""}${dropOn === n.key ? " is-drop" : ""}`}
        onDragOver={(e) => {
          // A category not in scope is not a place to move to.
          if (!dragging || n.locked) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = "move";
          if (dropOn !== n.key) setDropOn(n.key);
        }}
        onDragLeave={() => setDropOn((cur) => (cur === n.key ? null : cur))}
        onDrop={(e) => {
          e.preventDefault();
          const ask = asks.find((a) => a.id === (e.dataTransfer.getData("text/plain") || dragging));
          setDropOn(null);
          setDragging(null);
          if (ask) moveAsk(ask, n.key);
        }}
      >
        <td />
        <td colSpan={5}>
          <span className="s1-reqtree-label" style={{ "--reqtree-depth": depth } as React.CSSProperties}>
            {renameFor === n.key && user ? (
              <RenameField
                initial={user.label}
                label="Category name"
                onCancel={() => setRenameFor(null)}
                onSave={(name) => {
                  if (name !== user.label) renameCategory(user.key, name);
                  setRenameFor(null);
                }}
              />
            ) : (
              <>
                <button className="s1-reqtree-toggle" type="button" aria-expanded={open} onClick={() => toggle(n)}>
                  <IconChevronRight size={14} className="s1-et-caret" aria-hidden />
                  <span className={`s1-reqtree-name${nameLevel}`}>
                    {n.label}
                  </span>
                </button>
                {user ? <span className="s1-chip">Your category</span> : null}
                {n.locked && !(n.parent && index.get(n.parent)?.locked) ? (
                  <span className="s1-muted s1-reqtree-count">
                    <IconLock size={14} aria-hidden /> {NOT_IN_SCOPE_FOR_ENGAGEMENT}
                  </span>
                ) : null}
              </>
            )}
          </span>
        </td>
        <td className="s1-reqtree-actions">
          {menu.length ? (
            <ActionMenu
              panelClassName="s1-req-menu"
              label={`Actions for ${n.label}`}
              entries={menu}
              isOpen={menuFor === n.key}
              onOpenChange={(o) => setMenuFor(o ? n.key : null)}
            />
          ) : null}
        </td>
      </tr>,
    ];
    if (open) {
      for (const ask of sortAsks(visibleByFolder.get(n.key) ?? [])) rows.push(...requestRows(ask, depth + 1));
      for (const c of n.children) rows.push(...groupRows(c, depth + 1));
    }
    return rows;
  }

  function requestRows(ask: Ask, depth: number): ReactNode[] {
    const thread = threadOf(ask.id);
    const status = statusOf(ask);
    const file = fileOf(ask);
    const open = openThread === ask.id;
    const row = serverRow(ask);
    const ended = status === "closed" || status === "withdrawn";
    const toggleThread = () => {
      if (open) {
        setOpenThread(null);
        return;
      }
      setOpenThread(ask.id);
      onOpenThread(ask.id);
    };
    const menu: ActionMenuEntry[] = [
      ...(ask.state === "not_yet_sent"
        ? [
            { label: "Send to client", action: () => openSend([ask.id]), icon: <IconSend size={16} /> },
            { label: "Edit what is needed", action: () => setEditFor(ask.id) },
          ]
        : []),
      // Sending again, to the same contacts or others, updates Sent to.
      ...(ask.state === "requested" && !ended
        ? [{ label: "Send to client", action: () => openSend([ask.id]), icon: <IconSend size={16} /> }]
        : []),
      { label: "Move to…", action: () => setMoveFor(ask) },
      ...(ended && (ask.state === "resolved" || ask.state === "withdrawn")
        ? [{ label: "Reopen", action: () => reopenRequest(ask) }]
        : []),
      ...(ask.state === "not_yet_sent" || ask.state === "requested"
        ? [
            {
              label: "Withdraw",
              action: () => setWithdrawFor(ask.id),
              icon: <IconTrash size={16} />,
              danger: true,
            },
          ]
        : []),
      {
        label: expanded.includes(ask.id) ? "Hide history" : "History",
        action: () => setExpanded((cur) => (cur.includes(ask.id) ? cur.filter((x) => x !== ask.id) : [...cur, ask.id])),
        icon: <IconActivity size={16} />,
        separator: true,
      },
    ];
    // What opens under a request starts where its title does.
    const under = { "--reqtree-depth": depth } as React.CSSProperties;
    // The server's latest activity on the request.
    const last = row?.lastActivityAt ?? ask.raisedAt;
    // Who raised, sent, resolved or withdrew it: said once, with the date, in Last activity.
    // The step's own time is added only when it falls on another day than the date above it.
    const acted = serverRecordsActor ? whoActed(ask) : null;
    const sameDay = (a: string, b: string) => new Date(a).toDateString() === new Date(b).toDateString();
    const label = acted?.label ?? `Raised by ${ask.raisedByName}`;
    const raised = label.startsWith("Raised by");
    let actor = label;
    if (acted?.at && !raised && !sameDay(acted.at, last)) actor += ` · ${formatActedAt(acted.at)}`;
    // The raised date, once: only when it is not the day already shown above.
    if (!sameDay(ask.raisedAt, last)) actor += raised ? ` · ${shortDate(ask.raisedAt)}` : ` · Raised ${shortDate(ask.raisedAt)}`;
    const rows: ReactNode[] = [
      <tr
        key={ask.id}
        className={`s1-req-row s1-req-row--${status === "closed" ? "resolved" : status === "withdrawn" ? "withdrawn" : ask.state === "resolved" || ask.state === "withdrawn" ? "requested" : ask.state}${dragging === ask.id ? " is-dragging" : ""}${open ? " is-open" : ""}`}
        onClick={(e) => {
          // The row opens its thread; its buttons, links, fields and handle do their own thing.
          if ((e.target as HTMLElement).closest("button, a, input, textarea, [draggable], [role='menu']")) return;
          toggleThread();
        }}
        onKeyDown={(e) => {
          if (e.key === "Escape" && open) {
            e.stopPropagation();
            setOpenThread(null);
          }
        }}
      >
        <td className="s1-reqtree-handle">
          <span
            draggable
            title="Drag to move"
            aria-hidden="true"
            onDragStart={(e) => {
              e.dataTransfer.setData("text/plain", ask.id);
              e.dataTransfer.effectAllowed = "move";
              setDragging(ask.id);
            }}
            onDragEnd={() => {
              setDragging(null);
              setDropOn(null);
            }}
          >
            <IconGrip size={16} />
          </span>
        </td>
        <td>
          <div className="s1-reqtree-label" style={{ "--reqtree-depth": depth } as React.CSSProperties}>
            {ask.state === "not_yet_sent" ? (
              <input
                className="s1-checkbox"
                type="checkbox"
                checked={picked.includes(ask.id)}
                aria-label={`Select ${ask.source.itemLabel}`}
                onChange={() => setPicked((cur) => (cur.includes(ask.id) ? cur.filter((x) => x !== ask.id) : [...cur, ask.id]))}
              />
            ) : null}
            <div className="s1-reqtree-request">
              {editFor === ask.id ? (
                <RenameField
                  initial={ask.whatIsNeeded}
                  label="What is needed"
                  wide
                  onCancel={() => setEditFor(null)}
                  onSave={(text) => {
                    setEditFor(null);
                    if (text === ask.whatIsNeeded) return;
                    setProblem(null);
                    settle(() => onEdit(ask.id, text), () => {}, showProblem);
                  }}
                />
              ) : (
                <button
                  className="s1-reqtree-title"
                  type="button"
                  title={ask.whatIsNeeded}
                  aria-expanded={open}
                  data-thread-for={ask.id}
                  onClick={toggleThread}
                >
                  {requestWords(ask.whatIsNeeded, [file, ask.source.itemLabel])}
                </button>
              )}
            </div>
          </div>
        </td>
        <td className="s1-reqtree-c-to">{status === "not_yet_sent" ? null : row?.sentTo?.join(", ")}</td>
        <td>
          {/* Only the chip here: who acted and when is said once, under Last activity. */}
          <StateCell ask={ask} status={status} serverRecordsActor={false} />
        </td>
        <td className="s1-num s1-reqtree-c-dates">
          <DatesCell row={row} status={status} />
        </td>
        <td className="s1-reqtree-c-last">
          <span>{shortDate(last)}</span>
          <span className="s1-req-last__by">{actor}</span>
        </td>
        <td className="s1-reqtree-actions">
          <ActionMenu
            panelClassName="s1-req-menu"
            label={`Actions for ${ask.source.itemLabel}`}
            entries={menu}
            isOpen={menuFor === ask.id}
            onOpenChange={(o) => setMenuFor(o ? ask.id : null)}
          />
        </td>
      </tr>,
    ];
    if (open) {
      rows.push(
        <tr key={`${ask.id}-thread`} className="s1-reqthread-row s1-reqtree-under" style={under}>
          <td colSpan={7}>
            <RequestThreadPanel
              ask={ask}
              sentToNames={row?.sentTo}
              thread={thread}
              status={status}
              engagement={engagement}
              file={file}
              pending={pendingIds.includes(ask.id)}
              onOpenSource={() => onOpenSource(ask)}
              renderFile={(message, f) => fileRowFor(ask, thread, message, f)}
              onCollapse={() => {
                setOpenThread(null);
                requestAnimationFrame(() =>
                  document.querySelector<HTMLButtonElement>(`[data-thread-for="${CSS.escape(ask.id)}"]`)?.focus()
                );
              }}
              onSend={(draft, key, clientResponse) => onPostReply(ask.id, draft.text, draft.files, key, clientResponse).then(() => undefined)}
              onDeleteReply={(replyId) => onDeleteReply(ask.id, replyId).then(() => undefined)}
              onClose={() => setResolveFor(ask.id)}
              onReopen={() => reopenRequest(ask)}
              reopenProblem={reopenProblem?.askId === ask.id ? reopenProblem.text : null}
            />
          </td>
        </tr>
      );
    }
    if (withdrawFor === ask.id) {
      rows.push(
        <tr key={`${ask.id}-withdraw`} className="s1-req-subrow s1-reqtree-under" style={under}>
          <td colSpan={7}>
            <WithdrawBox
              pending={pendingIds.includes(ask.id)}
              onCancel={() => setWithdrawFor(null)}
              onWithdraw={(reason) =>
                changeRequest(
                  ask.id,
                  () => onWithdraw(ask.id, reason),
                  () => {
                    setWithdrawFor((cur) => (cur === ask.id ? null : cur));
                    flash("Withdrawn");
                  }
                )
              }
            />
          </td>
        </tr>
      );
    }
    if (expanded.includes(ask.id)) {
      rows.push(
        <tr key={`${ask.id}-history`} className="s1-history-row s1-reqtree-under" style={under}>
          <td colSpan={7}>
            <AskRecord ask={ask} />
          </td>
        </tr>
      );
    }
    return rows;
  }

  /* ------------------------------------------------------------ reply files (W-07) */


  /** A file in a request's thread, with the message it came on. */
  const findFile = (askId: string, fileId: string) => {
    const ask = asks.find((a) => a.id === askId);
    const thread = threadOf(askId);
    if (!ask) return null;
    const own = (thread?.requestFiles ?? []).find((f) => f.id === fileId);
    if (own) return { ask, thread, file: own, from: ask.raisedByName, at: ask.raisedAt, opening: true };
    for (const m of thread?.messages ?? []) {
      const f = m.files.find((x) => x.id === fileId);
      if (f) return { ask, thread, file: f, from: m.author.name, at: m.at, opening: false };
    }
    return null;
  };

  /**
   * Save to or Replace on the server (requests.md): the file becomes a document; the server adds the thread's line. The
   * row keeps what the answer said (where it went, what it replaced), and the file answers the request when it closes.
   */
  function fileTo(ask: Ask, file: ThreadFile, choice: { kind: "save"; folderKey: string; newFolderLabel: string | null } | { kind: "replace"; documentId: string; fileName: string }) {
    if (!fileApi || !file.replyId) return;
    const me = teamAuthor(engagement);
    setFilePending(file.id);
    setProblem(null);
    setPopProblem(null);
    const from = openPop.current;
    fileApi
      .file(ask.id, file.replyId, file.id, choice.kind === "save" ? choice : { kind: "replace", documentId: choice.documentId })
      .then(async (answer) => {
        setFilePending(null);
        setFilePop(null);
        const path = answer.folder_path.join(" › ");
        const action: FileAction =
          answer.action === "saved"
            ? { kind: "saved", filed: true, documentId: answer.document_id, fileName: file.name, path, at: new Date().toISOString(), by: me.name }
            : {
                kind: "replaced",
                filed: true,
                documentId: answer.document_id,
                fileName: file.name,
                oldFile: choice.kind === "replace" ? choice.fileName : undefined,
                oldDocumentId: answer.replaced_document_id,
                setAside: answer.old_accepted_values_set_aside,
                path,
                at: new Date().toISOString(),
                by: me.name,
              };
        patchThread(ask.id, (t) => ({
          ...t,
          fileActions: { ...(t.fileActions ?? {}), [file.id]: action },
          answer: { fileName: file.name, documentId: answer.document_id },
        }));
        flash(answer.action === "saved" ? `Saved to ${answer.folder_path.at(-1) ?? "Supporting documents"}` : `Replaced ${action.oldFile ?? "the document"}`);
        await onReplyFileFiled?.({ askId: ask.id, file, answer });
      })
      .catch((error: unknown) => {
        setFilePending(null);
        // In the window while it is still open; the page's banner only once it has been closed.
        if (from && openPop.current === from) setPopProblem({ pop: from, message: replyFileMessage(error) });
        else setProblem(replyFileMessage(error));
        // Already placed elsewhere: the thread and the tree say where.
        if (isTreeCode(error, "already_placed")) fileApi.reread(ask.id);
      });
  }

  function fileRowFor(ask: Ask, thread: RequestThread | undefined, message: ThreadMessage, file: ThreadFile): ReactNode {
    // The request's own files (its opening message, DA-2) are the team's: Preview and Download, not Save to or Replace.
    const opening = message.id === requestMessageId(ask.id);
    return (
      <FileRow
        file={file}
        actions={{
          placeable: !opening,
          selected: preview?.fileId === file.id,
          done: thread?.fileActions?.[file.id] ?? file.placed ?? null,
          busy: filePending === file.id,
          canFile: Boolean(fileApi && file.replyId),
          onPreview: () => setPreview({ askId: ask.id, fileId: file.id }),
          onSave: (anchor) => setFilePop({ askId: ask.id, fileId: file.id, kind: "save", anchor }),
          onReplace: (anchor) => setFilePop({ askId: ask.id, fileId: file.id, kind: "replace", anchor }),
        }}
      />
    );
  }

  const popFile = filePop ? findFile(filePop.askId, filePop.fileId) : null;
  const previewFile = preview ? findFile(preview.askId, preview.fileId) : null;

  const rows = heldOnly ? sortAsks(visible).flatMap((a) => requestRows(a, 0)) : roots[tab].flatMap((n) => groupRows(n, 0));
  const tabLabel = (t: RequestTab) => REQUEST_TABS.find((x) => x.tab === t)!.label;
  const isRequested = (rule: CoverageRule) =>
    asks.some((a) => a.source.origin === "data_point" && a.source.fieldKey === rule.ruleId && a.state !== "withdrawn");

  const requestOf = (rule: CoverageRule) => {
    const a = asks.find((x) => x.source.origin === "data_point" && x.source.fieldKey === rule.ruleId && x.state !== "withdrawn");
    return a ? { by: a.raisedByName, at: a.raisedAt } : null;
  };

  return (
    <section className="s1-content s1-req s1-cr">
      <header className="s1-ws-header s1-cr-head">
        <div className="s1-reqtree-titles">
          <h1>Requests</h1>
        </div>
        <div className="s1-reqtree-head-actions">
          <button className="s1-button" type="button" onClick={() => setNewCategory({ tab, parent: null })}>
            <IconPlus size={15} aria-hidden /> New category
          </button>
          <button
            ref={newRequestButton}
            className="s1-button s1-button--pri"
            type="button"
            onClick={() => {
              added.current = null;
              setNewRequest({ tab });
            }}
          >
            <IconPlus size={15} aria-hidden /> New request
          </button>
        </div>
      </header>

      {problem ? (
        <div className="s1-system-banner" role="alert">
          <strong>{NOT_SAVED_TITLE}</strong>
          <span>{problem}</span>
        </div>
      ) : null}

      {sendWarning ? (
        <div className="s1-system-banner" role="status">
          <span>{sendWarning}</span>
        </div>
      ) : null}

      {SHOW_COVERAGE ? <CoveragePanel coverage={coverage} isRequested={isRequested} requestOf={requestOf} onRequest={setRequestRule} onReview={onReviewRule} /> : null}

      <section className="s1-cr-reqs" aria-label="Requests">
        <div className="s1-reqtree-top">
          <div role="tablist" aria-label="Request areas" className="s1-ws-factabs s1-ws-factabs--page">
            {REQUEST_TABS.map((t) => {
              const on = t.tab === tab;
              return (
                <button
                  key={t.tab}
                  type="button"
                  role="tab"
                  aria-selected={on}
                  className={`s1-ws-factab${on ? " is-on" : ""}`}
                  onClick={() => {
                    setTab(t.tab);
                    setMenuFor(null);
                    onOpenTab?.(t.tab);
                  }}
                >
                  {t.label}
                </button>
              );
            })}
          </div>
          <div className="s1-cr-sectionhead">
            <div className="s1-ws-factabs s1-ws-factabs--seg s1-cr-checkfilter" role="group" aria-label="Show requests">
              <button className={`s1-ws-factab${filter === null ? " is-on" : ""}`} type="button" aria-pressed={filter === null} onClick={() => setFilter(null)}>
                All <span className="s1-cr-checkfilter__n">{allCount}</span>
              </button>
              {FILTERS.map((s) => (
                <button
                  key={s}
                  className={`s1-ws-factab${filter === s ? " is-on" : ""}`}
                  type="button"
                  aria-pressed={filter === s}
                  onClick={() => setFilter((cur) => (cur === s ? null : s))}
                >
                  {FILTER_DOT[s] ? <span className={`s1-cr-checkfilter__dot s1-cr-checkfilter__dot--${FILTER_DOT[s]}`} aria-hidden /> : null}
                  {STATUS_LABEL[s]} <span className="s1-cr-checkfilter__n">{tabStatusCount(s)}</span>
                </button>
              ))}
            </div>
            <div className="s1-cr-reqs__tools">
              <button
                className="s1-button s1-button--pri s1-cr-send"
                type="button"
                disabled={notYetSent.length === 0}
                onClick={() => openSend((pickedToSend.length ? pickedToSend : notYetSent).map((a) => a.id))}
              >
                <IconSend size={14} aria-hidden />
                {`Send (${pickedToSend.length || notYetSent.length})`}
              </button>
            </div>
          </div>
        </div>

        <div className="s1-cr-reqs__scroll">
          <table className="s1-table s1-req-table s1-reqtree">
            <thead>
              <tr>
                <th className="s1-reqtree-col--handle">
                  <span className="s1-sr-only">Move</span>
                </th>
                <th>Request</th>
                <th className="s1-reqtree-col--to">Sent to</th>
                <th className="s1-reqtree-col--status">Status</th>
                <th className="s1-reqtree-col--dates">Dates</th>
                <th className="s1-reqtree-col--last s1-reqtree-c-last">
                  <span>Last activity</span>
                </th>
                <th className="s1-reqtree-col--actions">
                  <span className="s1-sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.length ? (
                rows
              ) : (
                <tr>
                  <td />
                  <td colSpan={6} className="s1-muted">
                    No requests match.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        <p className="s1-cr-note">Drag a request by its handle to move it. Use ⋯ on a category to rename, add a sub-category or delete it.</p>
      </section>

      {newCategory ? (
        <NewCategoryDialog
          initial={newCategory}
          roots={roots}
          index={index}
          onCancel={() => setNewCategory(null)}
          onCreate={(name, t, parent) => {
            addCategory(name, t, parent);
            setNewCategory(null);
          }}
        />
      ) : null}

      {moveFor ? (
        <MoveDialog
          ask={moveFor}
          current={placement.get(moveFor.id) ?? ""}
          choices={folderChoices(roots, index).map((c) => ({ value: c.value, label: `${tabLabel(c.tab)} › ${c.label}` }))}
          onCancel={() => setMoveFor(null)}
          onMove={(to) => {
            moveAsk(moveFor, to);
            setMoveFor(null);
          }}
        />
      ) : null}

      {deleteFor ? (
        <Dialog title={`Delete ${deleteFor.label}?`} onClose={() => setDeleteFor(null)}>
          <p className="s1-modal__note">
            {(() => {
              const n = (deleteFor.openCount ?? 0) + (deleteFor.closedCount ?? 0);
              // The top of Methodology review and Verification has no group of its own: the sub-tab is named.
              const root = deleteFor.tab === "documents" ? "Unassigned supporting evidence" : REQUEST_TABS.find((t) => t.tab === deleteFor.tab)!.label;
              return n
                ? `${n === 1 ? "Its request moves" : `Its ${n} requests move`} to ${root}. Its sub-categories are deleted too.`
                : "It has no requests. Its sub-categories are deleted too.";
            })()}
          </p>
          <div className="s1-modal__actions">
            <button
              className="s1-button s1-button--pri"
              type="button"
              onClick={() => {
                const gone = deleteFor;
                setDeleteFor(null);
                setProblem(null);
                settle(
                  () => onDeleteCategory(gone.key),
                  // The server says where its requests went.
                  (answer) => flash(answer.message || `Deleted ${gone.label}`),
                  showTreeProblem
                );
              }}
            >
              Delete category
            </button>
            <button className="s1-button" type="button" onClick={() => setDeleteFor(null)}>
              Cancel
            </button>
          </div>
        </Dialog>
      ) : null}

      {(() => {
        const closingAsk = resolveFor ? asks.find((a) => a.id === resolveFor) : null;
        if (!closingAsk) return null;
        return (
          <CloseRequestDialog
            pending={pendingIds.includes(closingAsk.id)}
            initialLink={threadOf(closingAsk.id)?.answer?.fileName ?? ""}
            onCancel={() => setResolveFor(null)}
            onClose={(link, note) => {
              setResolveFor(null);
              closeRequest(closingAsk, { link, note });
            }}
          />
        );
      })()}

      {newRequest ? (
        <NewRequestDialog
          draft={newRequest.draft}
          initialTab={newRequest.tab}
          categoryFor={(t) => {
            const last = lastFolder ? index.get(lastFolder) : undefined;
            return last && last.tab === t && last.kind !== "heading" && !last.locked ? last.key : rootKey(roots, t);
          }}
          roots={roots}
          index={index}
          engagement={engagement}
          serverRecordsActor={serverRecordsActor}
          returnFocusTo={{
            // After an add, focus goes to the new request's title; otherwise back to "+ New request".
            get current() {
              const id = added.current;
              const title = id ? document.querySelector<HTMLElement>(`[data-thread-for="${CSS.escape(id)}"]`) : null;
              return title ?? newRequestButton.current;
            },
          }}
          onCancel={() => setNewRequest(null)}
          onAdd={(draft, category, attached) => {
            const mine = newRequest;
            setProblem(null);
            added.current = null;
            // Filed under the node picked: its key goes with the request (POST /requests `category`). Picked before the
            // sub-tab's tree arrived: its Uncategorised, or (still unknown) the server's default node.
            const picked = category || rootKey(roots, mine.tab) || null;
            // With files: one multipart create (DA-2); the server keeps them as the request's opening message.
            return andThen(onSaveAsk({ ...draft, category: picked }, attached ?? undefined), (saved) => {
              const id = (saved as Ask | undefined)?.id;
              if (id) {
                // The request carries its category (the node picked); the tree is read again and lists it there.
                // Show it: its sub-tab, every folder above it open, nothing filtered out, its thread open.
                const node = index.get(category);
                const above: Record<string, boolean> = {};
                for (let cur = node; cur; cur = cur.parent ? index.get(cur.parent) : undefined) above[cur.key] = true;
                setTab(node?.tab ?? mine.tab);
                setFilter(null);
                setOpenOverride((cur) => ({ ...cur, ...above }));
                setOpenThread(id);
                added.current = id;
                revealing.current = id;
              }
              if (!newRequestOpen(mine)) return;
              setNewRequest(null);
              flash("Added to requests");
            });
          }}
        />
      ) : null}

      {requestRule ? (
        <AddToRequestsModal
          target={coverageTarget(requestRule, engagement)}
          engagement={engagement}
          onCancel={() => setRequestRule(null)}
          serverRecordsActor={serverRecordsActor}
          onAdd={(draft) => {
            const mine = requestRule;
            setProblem(null);
            return andThen(onSaveAsk(draft), () => {
              // A window opened since is not this one: leave it, and say nothing of it.
              if (!requestRuleOpen(mine)) return;
              setRequestRule(null);
              flash("Added to requests");
            });
          }}
        />
      ) : null}

      {sendWindow ? (
        <SendPanel
          engagement={engagement}
          asks={sendWindow.ids
            .map((id) => asks.find((a) => a.id === id))
            // One request already with the client can be sent again.
            .filter((a): a is Ask => Boolean(a && (a.state === "not_yet_sent" || (a.state === "requested" && sendWindow.ids.length === 1))))}
          problem={sendProblem}
          pending={sending}
          onClose={() => {
            setSendProblem(null);
            setSendWindow(null);
          }}
          onMarkSent={(orderedIds, lineNumbers, message, sentTo) => {
            const mine = sendWindow;
            setSendProblem(null);
            setSending(true);
            const again = orderedIds.length === 1 && asks.find((a) => a.id === orderedIds[0])?.state === "requested";
            const options: SendOptions = {
              ...(sentTo ? { sentTo } : {}), // an empty list says nobody was ticked
              ...(again ? { again, ...(mine.seen ? { seenActivityAt: mine.seen } : {}) } : {}),
            };
            settle(
              () =>
                Object.keys(options).length
                  ? onSend(orderedIds, lineNumbers, message, options)
                  : message
                    ? onSend(orderedIds, lineNumbers, message)
                    : onSend(orderedIds, lineNumbers),
              (sent) => {
                setSending(false);
                if (sendWindowOpen(mine)) setSendWindow(null);
                setSendWarning(sendWarningOf(sent));
                flash(sendLine(sent));
              },
              (error) => {
                setSending(false);
                setSendProblem(problemText(error));
              }
            );
          }}
          onCopied={() => flash("Message copied")}
        />
      ) : null}

      {previewFile ? (
        <PreviewPanel
          file={previewFile.file}
          from={`From ${previewFile.from} · ${longDate(previewFile.at)}`}
          status={(() => {
            const done = previewFile.thread?.fileActions?.[previewFile.file.id] ?? previewFile.file.placed;
            return done ? actionLine(done) : "Not saved to Supporting documents yet";
          })()}
          placeable={!previewFile.opening}
          canFile={Boolean(fileApi && previewFile.file.replyId) && !(previewFile.thread?.fileActions?.[previewFile.file.id] ?? previewFile.file.placed)}
          load={fileApi && previewFile.file.replyId ? () => fileApi.preview(previewFile.ask.id, previewFile.file.replyId!, previewFile.file.id) : null}
          loadContent={fileApi?.content && previewFile.file.replyId ? () => fileApi.content!(previewFile.ask.id, previewFile.file.replyId!, previewFile.file.id) : null}
          busy={filePending === previewFile.file.id}
          onClose={() => {
            const id = previewFile.file.id;
            setPreview(null);
            setFilePop(null);
            requestAnimationFrame(() => document.querySelector<HTMLElement>(`[data-preview-for="${CSS.escape(id)}"]`)?.focus());
          }}
          onSave={(anchor) => setFilePop({ askId: previewFile.ask.id, fileId: previewFile.file.id, kind: "save", anchor })}
          onReplace={(anchor) => setFilePop({ askId: previewFile.ask.id, fileId: previewFile.file.id, kind: "replace", anchor })}
        />
      ) : null}

      {filePop && popFile ? (
        <FilePopover
          key={`${filePop.fileId}-${filePop.kind}`}
          anchor={filePop.anchor}
          label={filePop.kind === "save" ? "Save to Supporting documents" : "Replace an existing document"}
          onClose={() => setFilePop(null)}
        >
          <Suggestions load={fileApi && popFile.file.replyId ? (background) => fileApi.suggestions(popFile.ask.id, popFile.file.replyId!, popFile.file.id, background) : null}>
            {(data, state) =>
              filePop.kind === "save" ? (
                <SaveChoices
                  fileName={popFile.file.name}
                  data={data}
                  pending={state}
                  busy={filePending === popFile.file.id}
                  problem={popProblem?.pop === filePop ? popProblem.message : null}
                  onPicked={() => setPopProblem(null)}
                  onCancel={() => setFilePop(null)}
                  onSave={(folderKey, newFolderLabel) => fileTo(popFile.ask, popFile.file, { kind: "save", folderKey, newFolderLabel })}
                />
              ) : (
                <ReplaceChoices
                  fileName={popFile.file.name}
                  data={data}
                  pending={state}
                  busy={filePending === popFile.file.id}
                  problem={popProblem?.pop === filePop ? popProblem.message : null}
                  onPicked={() => setPopProblem(null)}
                  onCancel={() => setFilePop(null)}
                  onReplace={(doc) => fileTo(popFile.ask, popFile.file, { kind: "replace", documentId: doc.document_id, fileName: doc.file_name })}
                />
              )
            }
          </Suggestions>
        </FilePopover>
      ) : null}

      {toast}
    </section>
  );
}

/** A check that is missing its inputs, as the Add to requests window's target. */
function coverageTarget(rule: CoverageRule, engagement: EngagementConfig): AddToRequestsTarget {
  const points = rule.appliesTo.join(", ");
  const year = engagement.reportingPeriod.start.slice(0, 4);
  return {
    origin: "data_point",
    fieldKey: rule.ruleId,
    itemLabel: points,
    facilityName: null,
    period: year ? `FY ${year}` : null,
    headerLine: `${rule.assertion} · ${rule.reason}`,
    defaultType: "missing_document",
    prefill: rule.reason,
  };
}

/* ============================== folders and moves ============================== */

/** One-line text edit in a row: Enter or Save keeps it, Escape or Cancel puts it back. */
function RenameField({
  initial,
  label,
  wide = false,
  onSave,
  onCancel,
}: {
  initial: string;
  label: string;
  wide?: boolean;
  onSave: (value: string) => void;
  onCancel: () => void;
}) {
  const [value, setValue] = useState(initial);
  const save = () => {
    if (value.trim()) onSave(value.trim());
  };
  return (
    <span className={`s1-reqtree-edit${wide ? " s1-reqtree-edit--wide" : ""}`}>
      <input
        className="s1-input"
        aria-label={label}
        value={value}
        autoFocus
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") save();
          if (e.key === "Escape") {
            e.stopPropagation();
            onCancel();
          }
        }}
      />
      <button className="s1-button s1-button--pri s1-button--compact" type="button" disabled={!value.trim()} onClick={save}>
        Save
      </button>
      <button className="s1-button s1-button--compact" type="button" onClick={onCancel}>
        Cancel
      </button>
    </span>
  );
}

function NewCategoryDialog({
  initial,
  roots,
  index,
  onCancel,
  onCreate,
}: {
  initial: { tab: RequestTab; parent: string | null };
  roots: Record<RequestTab, GroupNode[]>;
  index: Map<string, GroupNode>;
  onCancel: () => void;
  onCreate: (name: string, tab: RequestTab, parent: string | null) => void;
}) {
  const [name, setName] = useState("");
  const [tab, setTab] = useState<RequestTab>(initial.tab);
  const [parent, setParent] = useState<string>(initial.parent ?? "");
  const parents = folderChoices(roots, index, tab).filter((c) => {
    const n = index.get(c.value);
    return n ? canHoldCategories(n) : false;
  });
  const pick = (t: RequestTab) => {
    setTab(t);
    setParent("");
  };
  return (
    <Dialog title="New category" context="A folder of your own for requests." onClose={onCancel} size="md">
      <form
        className="s1-req-add__form"
        onSubmit={(e) => {
          e.preventDefault();
          if (name.trim()) onCreate(name.trim(), tab, parent || null);
        }}
      >
        <label className="s1-modal__field">
          <span>Name</span>
          <input className="s1-input" value={name} autoFocus onChange={(e) => setName(e.target.value)} />
        </label>
        <div className="s1-modal__field">
          <span id="newcat-tab">Sub-tab</span>
          <AreaPicker value={tab} onChange={pick} labelId="newcat-tab" />
        </div>
        <div className="s1-modal__field">
          <span id="newcat-parent">Place under</span>
          <Dropdown
            value={parent}
            onChange={setParent}
            options={[{ value: "", label: "Top level" }, ...parents.map((c) => ({ value: c.value, label: c.label }))]}
            labelId="newcat-parent"
            searchable
          />
        </div>
        <div className="s1-modal__actions">
          <button className="s1-button" type="button" onClick={onCancel}>
            Cancel
          </button>
          <button className="s1-button s1-button--pri" type="submit" disabled={!name.trim()}>
            Create category
          </button>
        </div>
      </form>
    </Dialog>
  );
}

/** The three sub-tabs as a segmented control (arrow keys move the choice). */
function AreaPicker({ value, onChange, labelId }: { value: RequestTab; onChange: (tab: RequestTab) => void; labelId: string }) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  return (
    <div
      className="s1-ws-factabs s1-ws-factabs--seg"
      role="radiogroup"
      aria-labelledby={labelId}
      onKeyDown={(e) => {
        const i = REQUEST_TABS.findIndex((t) => t.tab === value);
        const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
        if (!step) return;
        e.preventDefault();
        const next = (i + step + REQUEST_TABS.length) % REQUEST_TABS.length;
        onChange(REQUEST_TABS[next].tab);
        refs.current[next]?.focus();
      }}
    >
      {REQUEST_TABS.map((t, i) => (
        <button
          key={t.tab}
          ref={(el) => {
            refs.current[i] = el;
          }}
          type="button"
          role="radio"
          aria-checked={t.tab === value}
          tabIndex={t.tab === value ? 0 : -1}
          className={`s1-ws-factab${t.tab === value ? " is-on" : ""}`}
          onClick={() => onChange(t.tab)}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

/** "+ New request" (W-06): today's request fields, plus where the request goes. */
function NewRequestDialog({
  draft: made,
  initialTab,
  categoryFor,
  roots,
  index,
  engagement,
  serverRecordsActor,
  returnFocusTo,
  onCancel,
  onAdd,
}: {
  /** Ask Sustentra's draft: the form opens filled with it. */
  draft?: DraftRequest;
  initialTab: RequestTab;
  /** The default category in an area. */
  categoryFor: (tab: RequestTab) => string;
  roots: Record<RequestTab, GroupNode[]>;
  index: Map<string, GroupNode>;
  engagement: EngagementConfig;
  serverRecordsActor: boolean;
  returnFocusTo: { readonly current: HTMLElement | null };
  onCancel: () => void;
  /** May answer after the server has: the window waits, and keeps what was typed (and the files) if the save fails.
   *  `attached`: the files and this submit's Idempotency-Key; null with no file (the plain create). */
  onAdd: (draft: AskDraft, category: string, attached: AttachedFiles | null) => MaybePromise<unknown>;
}) {
  const [tab, setTab] = useState<RequestTab>(initialTab);
  const [picked, setCategory] = useState(() => (made?.category && index.has(made.category) ? made.category : categoryFor(initialTab)));
  // Nothing picked yet because the sub-tab's tree was still on its way: its Uncategorised, once it is here.
  const category = picked || rootKey(roots, tab);
  const [whatIsNeeded, setWhatIsNeeded] = useState(made?.body ?? "");
  const [type, setType] = useState<RequestType>(made?.type ?? "clarify");
  // Raised by: as on Add to requests, the signed-in person by default; the Setup team adds choices.
  const team = engagement.engagementTeam ?? [];
  const me = engagement.signedInLogin ? { name: engagement.signedInName ?? engagement.signedInLogin, login: engagement.signedInLogin } : null;
  const signed = team.find((m) => m.login === engagement.signedInLogin) ?? me ?? team[0] ?? { name: "You", login: "you" };
  const [raisedBy, setRaisedBy] = useState(signed.login);
  const attach = useAttach();
  // One Idempotency-Key per submit (DA-2), reused when the same request with the same files is tried again.
  const submit = useRef<{ same: string; key: string } | null>(null);
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const close = () => {
    if (!pending) onCancel();
  };
  const add = () => {
    const text = whatIsNeeded.trim();
    if (pending || !text) return;
    const chosen = serverRecordsActor ? signed : ((team.length ? team : [signed]).find((m) => m.login === raisedBy) ?? signed);
    const draft: AskDraft = {
      origin: "requests_tab",
      documentId: null,
      fieldKey: null,
      itemLabel: made?.title || text,
      facilityName: null,
      period: null,
      type,
      whatIsNeeded: text,
      raisedByName: chosen.name,
      raisedByLogin: chosen.login,
      ...(made?.client_contacts.length ? { clientContacts: made.client_contacts } : {}),
    };
    let attached: AttachedFiles | null = null;
    if (attach.files.length) {
      const same = JSON.stringify([draft, category, attach.files.map((f) => [f.name, f.size, f.lastModified])]);
      if (submit.current?.same !== same) submit.current = { same, key: newIdempotencyKey() };
      attached = { files: attach.files, idempotencyKey: submit.current.key };
    }
    setPending(true);
    setProblem(null);
    settle(
      () => onAdd(draft, category, attached),
      () => setPending(false),
      (e) => {
        setPending(false);
        // The server answered and refused (4xx): nothing was stored, so the next click is a new submit with a new key.
        // No answer, or a server error: the next click retries this one with the same key.
        const status = (e as { status?: unknown } | null)?.status;
        if (typeof status === "number" && status < 500) submit.current = null;
        setProblem(problemText(e));
      }
    );
  };
  return (
    <Dialog
      size="md"
      closeOnScrim
      closeDisabled={pending}
      icon={<IconSend size={18} />}
      title="New request"
      context="Adds a request to the category you pick. Nothing is emailed from here."
      returnFocusTo={returnFocusTo}
      onClose={close}
    >
      <form
        className="s1-req-add__form"
        onSubmit={(e) => {
          e.preventDefault();
          add();
        }}
      >
        <div className="s1-modal__field">
          <span id="newreq-area">Area</span>
          <AreaPicker
            value={tab}
            labelId="newreq-area"
            onChange={(t) => {
              setTab(t);
              setCategory(rootKey(roots, t));
            }}
          />
        </div>
        <div className="s1-modal__field">
          <span id="newreq-category">Category</span>
          <Dropdown
            value={category}
            onChange={setCategory}
            options={folderChoices(roots, index, tab).map((c) => ({ value: c.value, label: c.label }))}
            labelId="newreq-category"
            searchable
          />
        </div>
        <label className="s1-req-add__field">
          <span className="s1-field-label">What is needed</span>
          <textarea
            className="s1-textarea s1-req-add__need"
            rows={3}
            placeholder="e.g. Kent Cannery, Sep 2025: service period end date not found"
            value={whatIsNeeded}
            onChange={(e) => setWhatIsNeeded(e.target.value)}
          />
        </label>
        <div className="s1-req-add__row">
          <div className="s1-req-add__field">
            <span id="newreq-type" className="s1-field-label">
              Request type
            </span>
            <Dropdown
              value={type}
              onChange={(v) => setType(v as RequestType)}
              options={REQUEST_TYPES.map((t) => ({ value: t.value, label: t.label }))}
              labelId="newreq-type"
            />
          </div>
          {serverRecordsActor ? null : (
            <div className="s1-req-add__field">
              <span id="newreq-raisedby" className="s1-field-label">
                Raised by
              </span>
              <Dropdown
                value={raisedBy}
                onChange={setRaisedBy}
                options={(team.length ? team : [signed]).map((m) => ({ value: m.login, label: m.name }))}
                labelId="newreq-raisedby"
              />
            </div>
          )}
        </div>
        <div className="s1-req-add__field">
          <span className="s1-field-label">
            Attachment <span className="s1-optional">(optional)</span>
          </span>
          {attach.input}
          {attach.list}
          {attach.error}
          <span>{attach.button}</span>
        </div>
        {problem ? (
          <p className="s1-system-banner" role="alert">
            {problem}
          </p>
        ) : null}
        <div className="s1-modal__actions">
          <button className="s1-button" type="button" disabled={pending} onClick={close}>
            Cancel
          </button>
          <button className="s1-button s1-button--pri" type="submit" disabled={!whatIsNeeded.trim() || pending}>
            Add request
          </button>
        </div>
      </form>
    </Dialog>
  );
}

/** "Move to…": the keyboard alternative to dragging a request by its handle. */
function MoveDialog({
  ask,
  current,
  choices,
  onCancel,
  onMove,
}: {
  ask: Ask;
  current: string;
  choices: { value: string; label: string }[];
  onCancel: () => void;
  onMove: (to: string) => void;
}) {
  const [to, setTo] = useState(current);
  return (
    <Dialog title="Move request" context={ask.whatIsNeeded} onClose={onCancel}>
      <div className="s1-modal__field">
        <span id="move-to-label">Move to</span>
        <Dropdown value={to} onChange={setTo} options={choices} labelId="move-to-label" searchable />
      </div>
      <div className="s1-modal__actions">
        <button className="s1-button" type="button" onClick={onCancel}>
          Cancel
        </button>
        <button className="s1-button s1-button--pri" type="button" disabled={to === current} onClick={() => onMove(to)}>
          Move
        </button>
      </div>
    </Dialog>
  );
}

/* =============================== state cell =============================== */

/** The request's status as one pill, with who acted and how it closed underneath. */
function StateCell({ ask, status, serverRecordsActor }: { ask: Ask; status: AskStatus; serverRecordsActor: boolean }) {
  const acted = serverRecordsActor ? whoActed(ask) : null;
  return (
    <div className="s1-req-state">
      <span
        className={`s1-state s1-state--${STATUS_CHIP[status]} s1-req-state__label`}
        title={ask.requestNumber ? `Request ${ask.requestNumber}` : undefined}
      >
        {STATUS_LABEL[status]}
      </span>
      {acted ? (
        <div className="s1-muted s1-req-state__note">
          {acted.label}
          {acted.at ? ` · ${formatActedAt(acted.at)}` : ""}
        </div>
      ) : null}
      {ask.state === "resolved" && ask.resolution?.link ? (
        <div className="s1-muted s1-req-state__note">answered by {ask.resolution.link}</div>
      ) : null}
    </div>
  );
}

/** Calendar days from `iso` to today, in the reader's own time zone. */
function daysSince(iso: string): number {
  const day = (d: Date) => Date.UTC(d.getFullYear(), d.getMonth(), d.getDate());
  return Math.max(0, Math.round((day(new Date()) - day(new Date(iso))) / 86_400_000));
}

const calendarDate = (iso: string) => {
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", ...(d.getFullYear() === new Date().getFullYear() ? {} : { year: "numeric" }) });
};

/** The Dates column: when it was first sent, then how long it has been with the client or when it ended. A date the
 *  record doesn't hold is left blank. */
function DatesCell({ row, status }: { row: TreeRequest | undefined; status: AskStatus }) {
  if (!row) return null;
  let second: string | null = null;
  if (status === "awaiting_client" && row.pendingSince) {
    const days = daysSince(row.pendingSince);
    second = `Pending ${days} ${days === 1 ? "day" : "days"}`;
  } else if (status === "closed" && row.closedOn) second = `Closed ${calendarDate(row.closedOn)}`;
  else if (status === "withdrawn" && row.withdrawnOn) second = `Withdrawn ${calendarDate(row.withdrawnOn)}`;
  return (
    <>
      {row.sentOn && status !== "not_yet_sent" ? <span className="s1-reqtree-date">Sent {calendarDate(row.sentOn)}</span> : null}
      {second ? <span className="s1-reqtree-date">{second}</span> : null}
    </>
  );
}

/** "Close request" (one dialog for demo and live): what answered it (prefilled with the file saved or replaced from the
 *  thread) and a note, both optional, sent with the resolve. */
function CloseRequestDialog({
  pending,
  initialLink,
  onCancel,
  onClose,
}: {
  pending: boolean;
  initialLink: string;
  onCancel: () => void;
  onClose: (link: string | null, note: string | null) => void;
}) {
  const [link, setLink] = useState(initialLink);
  const [note, setNote] = useState("");
  return (
    <Dialog title="Close request" onClose={onCancel} size="md">
      <form
        className="s1-req-add__form"
        onSubmit={(e) => {
          e.preventDefault();
          onClose(link.trim() || null, note.trim() || null);
        }}
      >
        <label className="s1-modal__field">
          <span>
            What answered it <span className="s1-optional">(optional)</span>
          </span>
          <input className="s1-input" value={link} maxLength={2000} autoFocus onChange={(e) => setLink(e.target.value)} placeholder="e.g. the re-sent file, or the client's reply" />
        </label>
        <label className="s1-modal__field">
          <span>
            Note <span className="s1-optional">(optional)</span>
          </span>
          <input className="s1-input" value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} />
        </label>
        <div className="s1-modal__actions">
          <button className="s1-button" type="button" onClick={onCancel}>
            Cancel
          </button>
          <button className="s1-button s1-button--pri" type="submit" disabled={pending}>
            Close request
          </button>
        </div>
      </form>
    </Dialog>
  );
}

/** "Dana", "Dana and Sam", "Dana, Sam and Lee". */
function firstNames(names: string[]): string {
  const first = names.map((n) => n.split(" ")[0]);
  return first.length < 2 ? (first[0] ?? "") : `${first.slice(0, -1).join(", ")} and ${first[first.length - 1]}`;
}

function WithdrawBox({
  pending,
  onCancel,
  onWithdraw,
}: {
  pending: boolean;
  onCancel: () => void;
  onWithdraw: (reason: string) => void;
}) {
  const [reason, setReason] = useState("");
  return (
    <div className="s1-req-box">
      <strong>Withdraw</strong>
      <label className="s1-setup-field">
        <span>Reason (required)</span>
        <input className="s1-input" value={reason} autoFocus onChange={(e) => setReason(e.target.value)} />
      </label>
      <div className="s1-modal__actions">
        <button className="s1-button" type="button" disabled={!reason.trim() || pending} onClick={() => onWithdraw(reason.trim())}>
          Withdraw
        </button>
        <button className="s1-button" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}

function AskRecord({ ask }: { ask: Ask }) {
  return (
    <div className="s1-ws-record">
      <div className="s1-ws-record__log">
        <strong>Record</strong>
        {ask.history.map((h, i) => (
          <div key={i}>
            <span className="s1-num s1-muted">
              {h.actorName} · {formatDate(h.at)}
            </span>{" "}
            {h.kind}
            {h.detail ? ` · ${h.detail}` : ""}
          </div>
        ))}
        {ask.linkedFromAskId ? <div className="s1-muted">follow-up to a resolved ask ({ask.linkedFromAskId})</div> : null}
      </div>
    </div>
  );
}

/* ================================ send panel ================================ */

/** The message for the selected requests, sent to the Setup client contacts chosen in "To". */
function SendPanel({
  engagement,
  asks,
  problem,
  pending,
  onClose,
  onMarkSent,
  onCopied,
}: {
  engagement: EngagementConfig;
  asks: Ask[];
  /** Why the last try at marking these sent did not go through. */
  problem: string | null;
  pending: boolean;
  onClose: () => void;
  /** `sentTo`: who is checked in "To" when nothing is emailed from here. */
  onMarkSent: (orderedIds: string[], lineNumbers: Record<string, number>, message?: SendMessage, sentTo?: string[]) => void;
  onCopied: () => void;
}) {
  const year = engagement.reportingPeriod.start.slice(0, 4);
  // "2025 emissions", or just "emissions" while the reporting period has no start date.
  const emissions = year ? `${year} emissions` : "emissions";
  const verifierName =
    (engagement.engagementTeam ?? []).find((m) => m.login === engagement.signedInLogin)?.name ??
    engagement.signedInName ??
    "the verification team";
  const built = useMemo(() => buildLines(asks), [asks]);
  const [subject, setSubject] = useState(`${engagement.clientName}: ${emissions} verification`);
  const message = (names: string[]) =>
    assembleMessage(
      `Hi ${firstNames(names) || "there"},\n\nThanks for the materials so far. To finish verifying ${engagement.clientName}'s ${emissions}, could you help with the items below?`,
      `Send these whenever you can, and tell me if anything's unclear.\n\nBest,\n${verifierName}`,
      built
    );
  // Only a contact the server knows (it has an id) can be written to.
  const contacts = (engagement.clientContacts ?? []).filter((c) => c.id);
  // Sending one request again: who it last went to. Otherwise the first Setup contact.
  const [chosen, setChosen] = useState<string[]>(() => {
    const last = asks.length === 1 ? (asks[0].sentTo ?? []).map((r) => r.contactId) : [];
    if (last.length) return contacts.flatMap((c) => (c.id && last.includes(c.id) ? [c.id] : []));
    return contacts[0]?.id ? [contacts[0].id] : [];
  });
  // The title and the greeting name who is ticked; without contacts in Setup, the one client contact it has.
  const namesOf = (ids: string[]) =>
    contacts.length ? contacts.filter((c) => ids.includes(c.id!)).map((c) => c.name) : engagement.clientContact?.name ? [engagement.clientContact.name] : [];
  const [body, setBody] = useState(() => message(namesOf(chosen)));
  const tick = (id: string) => {
    const next = chosen.includes(id) ? chosen.filter((x) => x !== id) : [...chosen, id];
    // A message somebody has edited is theirs: only the one we wrote follows the ticks.
    if (body === message(namesOf(chosen))) setBody(message(namesOf(next)));
    setChosen(next);
  };
  // Mailed by hand: recording that must not email the client a second time.
  const [mailed, setMailed] = useState(false);
  const recordOnly = contacts.length === 0 || chosen.length === 0 || mailed;
  const recipient = contacts.length
    ? contacts.filter((c) => chosen.includes(c.id!)).map((c) => c.email).join(",")
    : (engagement.clientContact?.email ?? "");
  const orderedIds = built.flatMap((l) => l.askIds);
  const lineNumbers: Record<string, number> = {};
  built.forEach((line, i) => line.askIds.forEach((id) => (lineNumbers[id] = i + 1)));

  return (
    <div className="s1-modal-scrim" role="presentation" onClick={onClose}>
      <aside className="s1-req-panel" role="dialog" aria-modal="true" aria-label="Send requests" onClick={(e) => e.stopPropagation()}>
        <div className="s1-req-panel__head">
          <strong>
            Send {asks.length} {asks.length === 1 ? "request" : "requests"} to {namesOf(chosen).join(", ") || "the client"}
          </strong>
        </div>
        {contacts.length ? (
          <div className="s1-setup-field" role="group" aria-label="To">
            <span>To</span>
            {contacts.map((c) => (
              <label key={c.id} className="s1-req-panel__to">
                <input
                  className="s1-checkbox"
                  type="checkbox"
                  checked={chosen.includes(c.id!)}
                  onChange={() => tick(c.id!)}
                />
                <span>{c.name}</span>
                <span className="s1-muted">{c.email}</span>
              </label>
            ))}
          </div>
        ) : (
          <label className="s1-setup-field">
            <span>To</span>
            <input className="s1-input" value={recipient} readOnly />
          </label>
        )}
        <label className="s1-setup-field">
          <span>Subject</span>
          <input className="s1-input" value={subject} onChange={(e) => setSubject(e.target.value)} />
        </label>
        <label className="s1-setup-field">
          <span>Message</span>
          <textarea className="s1-textarea s1-num" rows={12} value={body} onChange={(e) => setBody(e.target.value)} />
        </label>
        {problem ? (
          <div className="s1-system-banner" role="alert">
            <strong>{NOT_SAVED_TITLE}</strong>
            <span>{problem}</span>
          </div>
        ) : null}
        <div className="s1-modal__actions">
          <button
            className="s1-button"
            type="button"
            onClick={() => {
              // "Message copied" only once the copy went through; a refused or missing clipboard says nothing.
              void navigator.clipboard?.writeText(body).then(onCopied, () => undefined);
            }}
          >
            Copy message
          </button>
          <a
            className="s1-button"
            onClick={() => setMailed(true)}
            href={`mailto:${encodeURIComponent(recipient)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`}
          >
            Open in mail
          </a>
          <button
            className="s1-button s1-button--pri"
            type="button"
            disabled={pending}
            onClick={() =>
              onMarkSent(
                orderedIds,
                lineNumbers,
                contacts.length && !recordOnly ? { subject, body, recipients: chosen.map((contactId) => ({ contactId })) } : undefined,
                recordOnly && contacts.length ? chosen : undefined
              )
            }
          >
            {recordOnly ? "Record as sent" : "Send"}
          </button>
        </div>
      </aside>
    </div>
  );
}

/* ============================ message assembly ============================ */

interface AssembledLine {
  askIds: string[];
  facility: string;
  isDocument: boolean;
  text: string;
}

/** Group by facility, collapse asks one document would satisfy, documents first. */
function buildLines(asks: Ask[]): AssembledLine[] {
  const byFacility = new Map<string, Ask[]>();
  for (const a of asks) {
    const key = a.source.facilityName ?? "Entity-level";
    byFacility.set(key, [...(byFacility.get(key) ?? []), a]);
  }
  const lines: AssembledLine[] = [];
  for (const [facility, group] of byFacility) {
    // collapse asks that share a document into one line
    const byDoc = new Map<string, Ask[]>();
    const standalone: Ask[] = [];
    for (const a of group) {
      if (a.source.documentId) byDoc.set(a.source.documentId, [...(byDoc.get(a.source.documentId) ?? []), a]);
      else standalone.push(a);
    }
    const facilityLines: AssembledLine[] = [];
    for (const [, groupAsks] of byDoc) {
      facilityLines.push(lineFromAsks(groupAsks, facility));
    }
    for (const a of standalone) facilityLines.push(lineFromAsks([a], facility));
    // documents before questions
    facilityLines.sort((a, b) => Number(b.isDocument) - Number(a.isDocument));
    lines.push(...facilityLines);
  }
  return lines;
}

function lineFromAsks(asks: Ask[], facility: string): AssembledLine {
  const isDocument = asks.some((a) => DOCUMENT_TYPES.includes(a.type));
  const reasons = asks.map(reasonSentence).filter(Boolean);
  const text = dedupe(reasons).join(" ");
  return { askIds: asks.map((a) => a.id), facility, isDocument, text };
}

/** Plain-language sentence for a client — reason text, or a type fallback. No ids. */
function reasonSentence(ask: Ask): string {
  const tail = messageWords(ask);
  const reason = tail || fallbackByType(ask);
  const period = ask.source.period && ask.source.period !== "period not yet known" ? ` (${readablePeriod(ask.source.period)})` : "";
  return capitalize(reason.endsWith(".") ? reason.slice(0, -1) : reason) + period + ".";
}

function fallbackByType(ask: Ask): string {
  switch (ask.type) {
    case "missing_document":
      return `please send the ${ask.source.itemLabel}`;
    case "replace_document":
      return `please re-send the ${ask.source.itemLabel}`;
    case "missing_data":
      return `we could not find ${ask.source.itemLabel} — please confirm it`;
    case "clarify":
      return `please clarify ${ask.source.itemLabel}`;
    case "confirm_or_restate":
      return `please confirm ${ask.source.itemLabel}`;
    default:
      return `please review ${ask.source.itemLabel}`;
  }
}

function assembleMessage(opening: string, closing: string, lines: AssembledLine[]): string {
  const parts: string[] = [opening.trim(), ""];
  let n = 0;
  let currentFacility = "";
  for (const line of lines) {
    if (line.facility !== currentFacility) {
      if (currentFacility) parts.push("");
      parts.push(`For ${line.facility}:`);
      currentFacility = line.facility;
    }
    n += 1;
    parts.push(`${n}. ${line.text}`);
  }
  parts.push("", closing.trim());
  return parts.join("\n");
}

function dedupe(xs: string[]): string[] {
  return Array.from(new Set(xs));
}
function capitalize(s: string): string {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}
/** When a request's latest step happened, for the line saying who took it: the year only when it is not this one. */
function formatActedAt(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const thisYear = d.getFullYear() === new Date().getFullYear();
  return d.toLocaleString(undefined, {
    ...(thisYear ? {} : { year: "numeric" }),
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}
function formatDate(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? iso
    : d.toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}
/** A request's date on its row: "Today 11:02", "Yesterday", "Sep 14", with the year when it is not this one. */
function shortDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const now = new Date();
  const day = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(now) - day(d)) / 86_400_000);
  if (diff === 0) return `Today ${d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}`;
  if (diff === 1) return "Yesterday";
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", ...(d.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) });
}

/* ================================ the thread ================================ */

/** The server's 409 when the request is open already (requests.md): a reopen that is done. */
const ALREADY_OPEN = /is already open\.$/;

/** The record without one request's entry. */
function without<T>(cur: Record<string, T>, id: string): Record<string, T> {
  return Object.fromEntries(Object.entries(cur).filter(([key]) => key !== id));
}

/** The messages of a request that was sent more than once, each as a message of whoever sent it. */
function sendMessages(ask: Ask, raiser: ThreadAuthor): ThreadMessage[] {
  return (ask.sends ?? []).flatMap((send, i) => {
    const text = [send.subject, send.body].filter(Boolean).join("\n\n");
    if (!text) return []; // recorded as sent: no message was written here
    const name = ask.history.find((h) => h.kind === "sent" && h.at === send.sentAt)?.actorName;
    const author = name && name !== raiser.name ? { name, initials: initials(name), role: raiser.role, title: "Verifier" } : raiser;
    return [{ id: `${ask.id}-send-${i}`, author, at: send.sentAt, text, files: [] }];
  });
}

/** The request's own entry, first in its thread. */
const requestMessageId = (askId: string) => `${askId}-request`;
const fileExt = (name: string) => {
  const ext = (name.split(".").pop() ?? "file").toLowerCase();
  return ext === "jpeg" ? "jpg" : ext === "xls" ? "xlsx" : ext;
};

/** The signed-in team member, as a thread author. */
function teamAuthor(engagement: EngagementConfig): ThreadAuthor {
  const me = (engagement.engagementTeam ?? []).find((m) => m.login === engagement.signedInLogin);
  const name = me?.name ?? engagement.signedInName ?? "You";
  return { name, initials: me?.initials || initials(name), role: "team", title: me?.title || "Verifier" };
}

/** The open request (Claire's artboard 2): the request, every reply and note, then the composer. */
function RequestThreadPanel({
  ask,
  thread,
  status,
  engagement,
  file,
  pending,
  onOpenSource,
  renderFile,
  onCollapse,
  onSend,
  onDeleteReply,
  onClose,
  onReopen,
  reopenProblem,
  sentToNames,
}: {
  ask: Ask;
  /** The names the request's row shows under Sent to, where the server gave them. */
  sentToNames?: string[];
  thread: RequestThread | undefined;
  status: AskStatus;
  engagement: EngagementConfig;
  /** The document the request was raised on. */
  file: string | null;
  pending: boolean;
  onOpenSource: () => void;
  /** A message's file row, with its actions. */
  renderFile: (message: ThreadMessage, file: ThreadFile) => ReactNode;
  onCollapse: () => void;
  onSend: (draft: { text: string; files: File[] }, idempotencyKey: string, clientResponse?: boolean) => Promise<void>;
  onDeleteReply: (replyId: string) => Promise<void>;
  onClose: () => void;
  onReopen: () => void;
  /** Why the last Reopen was refused (the server's sentence), shown where the button is. */
  reopenProblem: string | null;
}) {
  const raiser = (engagement.engagementTeam ?? []).find((m) => m.login === ask.raisedByLogin);
  const original: ThreadMessage = {
    id: requestMessageId(ask.id),
    author: {
      name: ask.raisedByName,
      initials: raiser?.initials || initials(ask.raisedByName),
      role: "team",
      title: raiser?.title || "Verifier",
    },
    at: ask.raisedAt,
    text: ask.whatIsNeeded,
    files: thread?.requestFiles ?? [],
  };
  const notSent = ask.state === "not_yet_sent";
  // Who the request last went to. A draft names the engagement's contact; one sent to nobody recorded names nobody.
  const sentTo = firstNames(sentToNames?.length ? sentToNames : (ask.sentTo ?? []).map((c) => c.name));
  const firstName = sentTo || (notSent && (engagement.clientContact?.name ?? "").split(" ")[0]) || "the client";

  return (
    <div
      className="s1-reqthread"
      role="region"
      aria-label={`Thread: ${ask.source.itemLabel}`}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          onCollapse();
        }
      }}
    >
      <ol className="s1-reqthread__messages">
        {/* The request's own header carries its Notes: team only, kept beside the request, never in the thread. */}
        <Message message={original} renderFile={renderFile} notes={<NoteButton target={{ type: "request", key: ask.id }} name={ask.whatIsNeeded} />}>
          {file ? (
            <span className="s1-reqthread__raised">
              <span aria-hidden className={`s1-et-doc-tag s1-batch__tag--${fileExt(file)}`}>{fileExt(file).toUpperCase()}</span>
              <button className="s1-doc-link" type="button" onClick={onOpenSource}>
                {file}
              </button>
              <span className="s1-muted">· Raised on this document</span>
            </span>
          ) : null}
        </Message>
        {[...(thread?.messages ?? []), ...sendMessages(ask, original.author)]
          .sort((a, b) => a.at.localeCompare(b.at))
          .map((m) => (
          <Message key={m.id} message={m} renderFile={renderFile} onDelete={m.mine && !m.deleted && !m.system ? () => onDeleteReply(m.id) : undefined} />
        ))}
      </ol>
      {status === "closed" || status === "withdrawn" ? (
        // A resolved request reopens where Close request was (and from its ⋯ menu; a withdrawn one from the menu).
        <div className="s1-reqthread__closed">
          <span className="s1-muted">
            {ask.state === "withdrawn"
              ? `Withdrawn${ask.withdrawReason ? ` · ${ask.withdrawReason}` : ""}`
              : ask.resolution
                ? `Closed by ${ask.resolution.by} · ${longDate(ask.resolution.at)}`
                : "Closed"}
          </span>
          {ask.state === "resolved" ? (
            <button className="s1-button" type="button" disabled={pending} title="Reopens the request." onClick={onReopen}>
              Reopen
            </button>
          ) : null}
          {reopenProblem ? (
            <p className="s1-field-error" role="alert">
              {reopenProblem}
            </p>
          ) : null}
        </div>
      ) : notSent ? (
        // Not sent yet: no reply can go to the client (team notes are in Notes on the request).
        <p className="s1-muted s1-reqthread__hint">Send the request to the client first to reply to them.</p>
      ) : (
        <Composer
          key={ask.id}
          firstName={firstName}
          pending={pending}
          onSend={onSend}
          onClose={onClose}
        />
      )}
    </div>
  );
}

function Message({
  message,
  renderFile,
  onDelete,
  notes,
  children,
}: {
  message: ThreadMessage;
  renderFile: (message: ThreadMessage, file: ThreadFile) => ReactNode;
  /** My own reply: it can be deleted (it stays on record as a tombstone). */
  onDelete?: () => Promise<void>;
  /** The request's Notes button, at the right of the request's own header. */
  notes?: ReactNode;
  children?: ReactNode;
}) {
  const { author } = message;
  const [confirming, setConfirming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  if (message.deleted) {
    return (
      <li className="s1-reqthread__system">
        <span className="s1-muted">Reply deleted.</span>
      </li>
    );
  }
  if (message.system) {
    // "modesto_electricity_aug_2025.pdf saved to … by M. Osei": a line, not a message.
    return (
      <li className="s1-reqthread__system">
        <span className="s1-muted">
          {message.text} · {longDate(message.at)}
        </span>
      </li>
    );
  }
  return (
    <li className="s1-reqthread__msg">
      <span className={`s1-team-avatar s1-team-avatar--md s1-team-avatar--${avatarTone(author.name)}`} aria-hidden="true" title={author.name}>
        {author.initials}
      </span>
      <div className="s1-reqthread__body">
        <div className="s1-reqthread__who">
          <strong>{author.name}</strong>
          {message.clientResponse ? (
            <>
              <span className="s1-chip">Client response</span>
              <span className="s1-muted">{author.title}</span>
            </>
          ) : author.role === "client" ? (
            <>
              <span className="s1-chip">Client</span>
              {author.company ? <span className="s1-muted">{author.company}</span> : null}
            </>
          ) : (
            <span className="s1-muted">{author.title}</span>
          )}
          <span className="s1-muted">{longDate(message.at)}</span>
          {onDelete ? (
            confirming ? (
              <span role="group" aria-label="Delete this reply?">
                <span className="s1-muted">Delete this reply?</span>
                <button
                  className="s1-button s1-button--compact"
                  type="button"
                  disabled={deleting}
                  onClick={() => {
                    setDeleting(true);
                    setProblem(null);
                    onDelete()
                      .catch((error: unknown) => setProblem(threadMessage(error)))
                      .finally(() => {
                        setDeleting(false);
                        setConfirming(false);
                      });
                  }}
                >
                  Delete
                </button>
                <button className="s1-button s1-button--compact" type="button" autoFocus onClick={() => setConfirming(false)}>
                  Keep
                </button>
              </span>
            ) : (
              <button className="s1-linklike" type="button" onClick={() => setConfirming(true)}>
                Delete
              </button>
            )
          ) : null}
          {notes ? <span className="s1-reqthread__notes">{notes}</span> : null}
        </div>
        {problem ? <p className="s1-field-error" role="alert">{problem}</p> : null}
        {message.text ? <p className="s1-reqthread__text">{message.text}</p> : null}
        {children}
        {message.files.map((f) => (
          <Fragment key={f.id}>{renderFile(message, f)}</Fragment>
        ))}
      </div>
    </li>
  );
}

/** What a reply file's Save to / Replace did, as its row says it. */
function actionLine(action: FileAction): string {
  if (action.kind === "replaced") {
    const aside = action.setAside ? ` · ${action.setAside} accepted ${action.setAside === 1 ? "value" : "values"} set aside` : "";
    return `Replaced ${action.oldFile ?? "a document"}${aside}`;
  }
  return `Saved to ${action.path ?? "Supporting documents"}`;
}

/** The row's line for a file the server says is already saved or replaced. */
function placedAction(fileName: string, p: PlacedFile): FileAction {
  return {
    kind: p.action,
    filed: true,
    documentId: p.documentId,
    fileName,
    path: p.folderPath.length ? p.folderPath.join(" › ") : undefined,
    oldFile: p.replacedName ?? undefined,
    oldDocumentId: p.replacedDocumentId ?? undefined,
    setAside: p.setAside,
    at: p.at,
    by: p.by ?? "",
  };
}

/** A file on a message: type, name, "PDF · 284 KB", then Preview, Download, Save to… and Replace…
 *  (W-07; not on internal-note files). Once saved or replaced, the row says where and the two are off. */
function FileRow({
  file,
  actions,
}: {
  file: ThreadFile;
  actions?: {
    /** False for the request's own files (its opening message, DA-2): no Save to or Replace. */
    placeable: boolean;
    selected: boolean;
    done: FileAction | null;
    busy: boolean;
    /** False while Supporting documents hasn't loaded, or nothing can take the file. */
    canFile: boolean;
    onPreview: () => void;
    onSave: (anchor: HTMLElement) => void;
    onReplace: (anchor: HTMLElement) => void;
  } | null;
}) {
  const [gone, setGone] = useState(false);
  const ext = fileExt(file.name);
  const off = !actions || Boolean(actions.done) || actions.busy || !actions.canFile;
  return (
    <div className={`s1-reqthread__file${actions?.selected ? " is-selected" : ""}`}>
      <span aria-hidden className={`s1-et-doc-tag s1-batch__tag--${ext}`}>{ext.toUpperCase()}</span>
      <span className="s1-reqthread__file-name">
        <strong>{file.name}</strong>
        <span className="s1-muted">{gone ? "No longer available in this browser" : fileMeta(file)}</span>
      </span>
      <span className="s1-reqthread__file-actions">
        {actions ? (
          <button
            className="s1-button s1-button--compact"
            type="button"
            disabled={gone}
            data-preview-for={file.id}
            aria-label={`Preview ${file.name}`}
            onClick={actions.onPreview}
          >
            <IconEvidence size={15} aria-hidden /> Preview
          </button>
        ) : null}
        <button
          className="s1-button s1-button--compact"
          type="button"
          disabled={gone}
          aria-label={`Download ${file.name}`}
          onClick={() => void downloadFile(file).then((ok) => setGone(!ok))}
        >
          <IconDownload size={15} aria-hidden /> Download
        </button>
        {actions?.placeable ? (
          <>
            <button
              className="s1-button s1-button--compact"
              type="button"
              aria-haspopup="dialog"
              aria-label={`Save ${file.name} to Supporting documents`}
              disabled={off || gone}
              onClick={(e) => actions.onSave(e.currentTarget)}
            >
              Save to… <IconChevronDown size={14} aria-hidden />
            </button>
            <button
              className="s1-button s1-button--compact"
              type="button"
              aria-haspopup="dialog"
              aria-label={`Replace a document with ${file.name}`}
              disabled={off || gone}
              onClick={(e) => actions.onReplace(e.currentTarget)}
            >
              Replace… <IconChevronDown size={14} aria-hidden />
            </button>
          </>
        ) : null}
      </span>
      {actions?.done ? <span className="s1-reqthread__file-status s1-muted">{actionLine(actions.done)}</span> : null}
    </div>
  );
}

/* ============================ Save to / Replace (W-07) ============================ */

/** A popover anchored to its button, styled as the Dropdown's panel. Escape or a click outside
 *  closes it and gives focus back to the button. */
function FilePopover({ anchor, label, onClose, children }: { anchor: HTMLElement; label: string; onClose: () => void; children: ReactNode }) {
  return (
    <AnchoredPopover anchor={anchor} label={label} onClose={onClose} className="s1-filepop">
      {children}
    </AnchoredPopover>
  );
}

/** "Scope 1 › Stationary combustion › Natural gas › **Modesto Bottling**". */
function PathText({ parts }: { parts: string[] }) {
  return (
    <span className="s1-filepop__path">
      {parts.slice(0, -1).map((p) => `${p} › `).join("")}
      <strong>{parts[parts.length - 1]}</strong>
    </span>
  );
}

/** One choice in a popover's list, picked like a radio button. */
function Choice({ on, onPick, children }: { on: boolean; onPick: () => void; children: ReactNode }) {
  return (
    <button type="button" role="radio" aria-checked={on} className={`s1-dd__opt s1-filepop__opt${on ? " is-on" : ""}`} onClick={onPick}>
      {children}
    </button>
  );
}

/** Where the suggestions stand: loading, still being read by Sustentra's AI, ready, or not loaded. */
type SuggestState = "loading" | "pending" | "ready" | "failed";

const SUGGEST_POLL_MS = 3000;
const SUGGEST_POLL_TRIES = 5;

/**
 * Loads a file's placement suggestions when its popover opens (requests.md). While the file is still being read
 * (`ai_pending`) it shows the lists it has and asks again every few seconds, a few times, then stops.
 */
function Suggestions({
  load,
  children,
}: {
  /** `background`: a timed re-ask while the AI works, which does not keep the sign-in alive. */
  load: ((background: boolean) => Promise<PlacementSuggestions>) | null;
  children: (data: PlacementSuggestions | null, state: SuggestState) => ReactNode;
}) {
  const [data, setData] = useState<PlacementSuggestions | null>(null);
  const [state, setState] = useState<SuggestState>(load ? "loading" : "failed");
  const loadRef = useRef(load);
  useEffect(() => {
    const read = loadRef.current;
    if (!read) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const ask = (tries: number) => {
      read(tries > 1)
        .then((answer) => {
          if (!live) return;
          setData(answer);
          const again = answer.ai_pending && tries < SUGGEST_POLL_TRIES;
          setState(again ? "pending" : "ready");
          if (again) timer = setTimeout(() => ask(tries + 1), SUGGEST_POLL_MS);
        })
        .catch(() => {
          if (live) setState((cur) => (cur === "loading" ? "failed" : "ready"));
        });
    };
    ask(1);
    return () => {
      live = false;
      if (timer) clearTimeout(timer);
    };
  }, []);
  return <>{children(data, state)}</>;
}

/** Loading, the AI's reading note, or the load failure, above a popover's lists. */
function SuggestNote({ state, what }: { state: SuggestState; what: string }) {
  if (state === "loading") return <span className="s1-muted">Loading {what}.</span>;
  if (state === "pending") return <span className="s1-muted" role="status">Sustentra&rsquo;s AI is still reading this file. The suggestion will appear in a moment.</span>;
  if (state === "failed") return <span className="s1-muted" role="alert">The {what} couldn&rsquo;t be loaded. Close this and try again.</span>;
  return null;
}

/** The suggested choice. Labelled as AI work when Sustentra's AI read the file (`ai_used`), else plain. */
function Suggestion({ on, label, ai, onPick, reason, children }: { on: boolean; label: string; ai: boolean; onPick: () => void; reason?: string; children: ReactNode }) {
  return (
    <button type="button" role="radio" aria-checked={on} className={`s1-filepop__suggest${on ? " is-on" : ""}`} onClick={onPick}>
      <span className="s1-filepop__suggest-label">
        {ai ? (
          <>
            <IconSparkle size={14} aria-hidden /> Suggested by Sustentra&rsquo;s AI
          </>
        ) : (
          label
        )}
      </span>
      {children}
      {reason ? <span className="s1-muted">{reason}</span> : null}
    </button>
  );
}

/** The one folder a new folder can be made in (requests.md: new_folder_label only with block:summary). */
const NEW_FOLDER_PARENT = "block:summary";

function SaveChoices({
  fileName,
  data,
  pending,
  busy,
  problem,
  onPicked,
  onCancel,
  onSave,
}: {
  fileName: string;
  data: PlacementSuggestions | null;
  pending: SuggestState;
  busy: boolean;
  /** Why the server refused the last try. */
  problem: string | null;
  onPicked: () => void;
  onCancel: () => void;
  onSave: (folderKey: string, newFolderLabel: string | null) => void;
}) {
  const folders: SuggestedFolder[] = data?.folders ?? [];
  const suggestion = data?.folder ?? null;
  const [picked, setPicked] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [newFolder, setNewFolder] = useState<string | null>(null);
  // Until a folder is picked, the suggestion is the choice (a later, AI suggestion replaces the first one).
  const chosen = picked ?? suggestion?.key ?? folders[0]?.key ?? "";
  const others = folders.filter((f) => f.key !== suggestion?.key && f.path.join(" ").toLowerCase().includes(q.trim().toLowerCase()));
  const target = folders.find((f) => f.key === chosen) ?? (suggestion?.key === chosen ? suggestion : undefined);
  const canMakeFolder = chosen === NEW_FOLDER_PARENT;
  const label = canMakeFolder && newFolder !== null ? newFolder.trim() : "";
  const pick = (key: string) => {
    onPicked();
    setPicked(key);
    if (key !== NEW_FOLDER_PARENT) setNewFolder(null);
  };
  return (
    <>
      <div className="s1-filepop__head">
        <strong className="s1-filepop__title">Save to Supporting documents</strong>
        <span className="s1-muted">{fileName} will be added as a new document.</span>
      </div>
      <div className="s1-filepop__body" role="radiogroup" aria-label="Folder">
        <SuggestNote state={pending} what="folders" />
        {suggestion ? (
          <Suggestion on={chosen === suggestion.key} label="Suggested folder" ai={Boolean(data?.ai_used)} reason={suggestion.reason} onPick={() => pick(suggestion.key)}>
            <PathText parts={suggestion.path} />
          </Suggestion>
        ) : null}
        {folders.length ? (
          <>
            <span className="s1-filepop__label">Choose another folder</span>
            {folders.length > 8 ? (
              <label className="s1-search">
                <IconSearch size={15} aria-hidden />
                <input type="search" placeholder="Search folders" aria-label="Search folders" value={q} onChange={(e) => setQ(e.target.value)} />
              </label>
            ) : null}
            <div className="s1-filepop__list">
              {others.map((f) => (
                <Choice key={f.key} on={chosen === f.key} onPick={() => pick(f.key)}>
                  <PathText parts={f.path} />
                </Choice>
              ))}
              {others.length === 0 ? <span className="s1-muted">No folders match.</span> : null}
            </div>
          </>
        ) : null}
      </div>
      {/* Outside the scrolling list, so it stays in view under the chosen folder. */}
      {canMakeFolder ? (
        <div className="s1-filepop__newfolder">
          {newFolder === null ? (
            <button className="s1-button s1-button--compact" type="button" onClick={() => {
              onPicked();
              setNewFolder("");
            }}>
              <IconPlus size={14} aria-hidden /> New folder here
            </button>
          ) : (
            <label className="s1-filepop__newfolder">
              <span className="s1-field-label">New folder name</span>
              <input className="s1-input" type="text" maxLength={80} autoFocus value={newFolder} onChange={(e) => {
                onPicked();
                setNewFolder(e.target.value);
              }} />
            </label>
          )}
        </div>
      ) : null}
      {problem ? (
        <p className="s1-system-banner" role="alert">
          {problem}
        </p>
      ) : null}
      <div className="s1-filepop__foot">
        <span className="s1-muted">Values in this file wait for acceptance on Supporting documents.</span>
        <span className="s1-filepop__buttons">
          <button className="s1-button s1-button--compact" type="button" onClick={onCancel}>
            Cancel
          </button>
          <button
            className="s1-button s1-button--pri s1-button--compact"
            type="button"
            disabled={!target || busy || (newFolder !== null && canMakeFolder && !label)}
            onClick={() => target && onSave(target.key, label || null)}
          >
            Save
          </button>
        </span>
      </div>
    </>
  );
}

/** "scan_0417.pdf · Kent Cannery · Jan 2025". */
const docLine = (d: ReplaceChoice) => [d.file_name, d.facility, d.period].filter(Boolean).join(" · ");

function ReplaceChoices({
  fileName,
  data,
  pending,
  busy,
  problem,
  onPicked,
  onCancel,
  onReplace,
}: {
  fileName: string;
  data: PlacementSuggestions | null;
  pending: SuggestState;
  busy: boolean;
  /** Why the server refused the last try. */
  problem: string | null;
  onPicked: () => void;
  onCancel: () => void;
  onReplace: (doc: ReplaceChoice) => void;
}) {
  const documents = data?.documents ?? [];
  const suggestion = data?.replace ?? null;
  const [picked, setPicked] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const query = q.trim().toLowerCase();
  const chosen = picked ?? suggestion?.document_id ?? "";
  // The server sends the closest documents first.
  const others = documents.filter((d) => d.document_id !== suggestion?.document_id && [d.file_name, d.facility, d.period].join(" ").toLowerCase().includes(query));
  const doc = suggestion?.document_id === chosen ? suggestion : documents.find((d) => d.document_id === chosen);
  // Only the suggested document says how many values it has accepted.
  const accepted = doc && doc.document_id === suggestion?.document_id ? suggestion.accepted_values : undefined;
  return (
    <>
      <div className="s1-filepop__head">
        <strong className="s1-filepop__title">Replace an existing document</strong>
        <span className="s1-muted">{fileName} takes the place of the document you pick.</span>
      </div>
      <div className="s1-filepop__body" role="radiogroup" aria-label="Document">
        <SuggestNote state={pending} what="documents" />
        {suggestion ? (
          <Suggestion on={chosen === suggestion.document_id} label="Suggested document" ai={Boolean(data?.ai_used)} reason={suggestion.reason} onPick={() => {
            onPicked();
            setPicked(suggestion.document_id);
          }}>
            <span className="s1-filepop__doc">
              <span aria-hidden className={`s1-et-doc-tag s1-batch__tag--${fileExt(suggestion.file_name)}`}>{fileExt(suggestion.file_name).toUpperCase()}</span>
              <span className="s1-filepop__doc-text">
                <strong>{suggestion.file_name}</strong>
                <span className="s1-muted">
                  {[
                    [suggestion.folder?.filter((p) => p !== suggestion.facility).at(-1), suggestion.facility].filter(Boolean).join(" › "),
                    suggestion.period,
                    suggestion.accepted_values !== undefined ? `${suggestion.accepted_values} ${suggestion.accepted_values === 1 ? "value" : "values"} accepted` : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              </span>
            </span>
          </Suggestion>
        ) : null}
        {documents.length ? (
          <>
            <span className="s1-filepop__label">Choose another document</span>
            <div className="s1-filepop__list">
              {others.slice(0, query ? undefined : 6).map((d) => (
                <Choice key={d.document_id} on={chosen === d.document_id} onPick={() => {
                  onPicked();
                  setPicked(d.document_id);
                }}>
                  <span className="s1-filepop__path">{docLine(d)}</span>
                </Choice>
              ))}
              {others.length === 0 ? <span className="s1-muted">No documents match.</span> : null}
            </div>
            <label className="s1-search">
              <IconSearch size={15} aria-hidden />
              <input type="search" placeholder="Search all documents" aria-label="Search all documents" value={q} onChange={(e) => setQ(e.target.value)} />
            </label>
          </>
        ) : pending === "ready" ? (
          <span className="s1-muted">There are no documents to replace yet.</span>
        ) : null}
        {doc ? (
          <p className="s1-filepop__info">
            {doc.file_name} stays on record as a superseded version.{" "}
            {accepted === undefined
              ? "Any values accepted from it stop counting in the recalculation until you accept values from the new file."
              : accepted
                ? `Its ${accepted} accepted ${accepted === 1 ? "value stops" : "values stop"} counting in the recalculation until you accept values from the new file.`
                : "It has no accepted values, so nothing in the recalculation changes until you accept values from the new file."}
          </p>
        ) : null}
      </div>
      {problem ? (
        <p className="s1-system-banner" role="alert">
          {problem}
        </p>
      ) : null}
      <div className="s1-filepop__foot">
        <span className="s1-filepop__buttons">
          <button className="s1-button s1-button--compact" type="button" onClick={onCancel}>
            Cancel
          </button>
          <button className="s1-button s1-button--pri s1-button--compact" type="button" disabled={!doc || busy} onClick={() => doc && onReplace(doc)}>
            Replace
          </button>
        </span>
      </div>
    </>
  );
}

/* ================================ Preview (W-07) ================================ */

/** Preview of a reply file in a side panel (Claire's artboard 3): the open request stays on the left. The file comes
 *  from the server's preview route; its page count is the server's (`pageCount`). */
/** The files the content route reads (B-5): they have no page to show. */
const CONTENT_EXTENSIONS = new Set(["csv", "xlsx", "xls", "docx", "txt", "eml"]);

function PreviewPanel({
  file,
  from,
  status,
  placeable,
  canFile,
  load,
  loadContent,
  busy,
  onClose,
  onSave,
  onReplace,
}: {
  file: ThreadFile;
  /** "From Dana Whitfield · Sep 16, 2025, 9:40 AM". */
  from: string;
  status: string;
  /** False for the request's own files (its opening message): they can't be saved or used to replace a document. */
  placeable: boolean;
  canFile: boolean;
  /** The preview route; null when the server has no preview of this file. */
  load: (() => Promise<Blob>) | null;
  /** A CSV, Excel, Word, text or email file's content (B-5); null when the server has none. */
  loadContent: (() => Promise<DocumentContent>) | null;
  busy: boolean;
  onClose: () => void;
  onSave: (anchor: HTMLElement) => void;
  onReplace: (anchor: HTMLElement) => void;
}) {
  const ext = fileExt(file.name);
  // These files are read as content, not shown as a page; any other file that has no preview falls back to it too.
  const asContent = Boolean(loadContent) && CONTENT_EXTENSIONS.has(ext);
  const [content, setContent] = useState(asContent);
  const [view, setView] = useState<{ url: string | null; pdf: boolean; problem: "unsupported" | "failed" | null }>({ url: null, pdf: false, problem: load || asContent ? null : "unsupported" });
  const loadRef = useRef(load);
  const contentRef = useRef(loadContent);
  useEffect(() => {
    const read = loadRef.current;
    if (!read || asContent) return;
    let live = true;
    let made: string | null = null;
    read()
      .then((blob) => {
        if (!live) return;
        const pdf = blob.type === "application/pdf" || (!blob.type && ext === "pdf");
        made = URL.createObjectURL(pdf && !blob.type ? new Blob([blob], { type: "application/pdf" }) : blob);
        setView({ url: made, pdf, problem: null });
      })
      .catch((error: unknown) => {
        if (!live) return;
        const unsupported = (error as { status?: number } | null)?.status === 415 || isTreeCode(error, "preview_not_available");
        if (unsupported && contentRef.current) {
          setContent(true);
          return;
        }
        setView({ url: null, pdf: false, problem: unsupported ? "unsupported" : "failed" });
      });
    return () => {
      live = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [ext, asContent]);
  const pages = file.pageCount ?? null;
  const pagesText = pages ? ` · ${pages} ${pages === 1 ? "page" : "pages"}` : "";
  return (
    <div className="s1-modal-scrim" role="presentation" onClick={onClose}>
      <aside
        className="s1-req-panel s1-reqpreview"
        role="dialog"
        aria-modal="true"
        aria-label={`Preview ${file.name}`}
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            e.stopPropagation();
            onClose();
          }
        }}
      >
        <div className="s1-reqpreview__head">
          <span aria-hidden className={`s1-et-doc-tag s1-batch__tag--${ext}`}>{ext.toUpperCase()}</span>
          <span className="s1-reqthread__file-name">
            <strong>{file.name}</strong>
            <span className="s1-muted">
              {from}
              {pagesText}
            </span>
          </span>
          <button className="s1-button s1-button--compact" type="button" onClick={() => void downloadFile(file)}>
            <IconDownload size={15} aria-hidden /> Download
          </button>
          <button className="s1-button s1-button--icon" type="button" aria-label="Close preview" autoFocus onClick={onClose}>
            <IconClose size={15} aria-hidden />
          </button>
        </div>
        <div className="s1-reqpreview__body">
          {content && loadContent ? (
            <DocumentContentView
              documentId={file.id}
              load={loadContent}
              marks={[]}
              selectedId={null}
              failure={<p className="s1-muted" role="alert">The preview couldn&rsquo;t be loaded. Download the file to open it.</p>}
            />
          ) : view.problem === "unsupported" ? (
            <p className="s1-muted">Preview isn&rsquo;t available for this file type. Download it to open it.</p>
          ) : view.problem === "failed" ? (
            <p className="s1-muted" role="alert">The preview couldn&rsquo;t be loaded. Download the file to open it.</p>
          ) : view.url ? (
            view.pdf ? (
              <iframe className="s1-reqpreview__frame" title={file.name} src={view.url} />
            ) : (
              // eslint-disable-next-line @next/next/no-img-element
              <img className="s1-reqpreview__image" src={view.url} alt={file.name} />
            )
          ) : (
            <p className="s1-muted">Loading the file.</p>
          )}
        </div>
        {placeable ? (
          <div className="s1-reqpreview__foot">
            <span className="s1-muted">{status}</span>
            <span className="s1-filepop__buttons">
              <button className="s1-button s1-button--compact" type="button" aria-haspopup="dialog" disabled={!canFile || busy} onClick={(e) => onReplace(e.currentTarget)}>
                <IconSwitch size={14} aria-hidden /> Replace… <IconChevronDown size={14} aria-hidden />
              </button>
              <button className="s1-button s1-button--pri s1-button--compact" type="button" aria-haspopup="dialog" disabled={!canFile || busy} onClick={(e) => onSave(e.currentTarget)}>
                Save to… <IconChevronDown size={14} aria-hidden />
              </button>
            </span>
          </div>
        ) : null}
      </aside>
    </div>
  );
}

/** Files picked for a message or a new request: the W-05 Attach file control (PDF, Excel, CSV,
 *  PNG or JPG, 25 MB at most). Returns its parts so each place can lay them out. */
function useAttach() {
  const [files, setFiles] = useState<File[]>([]);
  const [problem, setProblem] = useState<string | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const input = (
    <input
      ref={picker}
      className="s1-file-input"
      type="file"
      multiple
      tabIndex={-1}
      aria-hidden="true"
      accept=".pdf,.xlsx,.xls,.csv,.png,.jpg,.jpeg"
      onChange={(e) => {
        const picked = [...(e.target.files ?? [])];
        e.target.value = "";
        setProblem(picked.map(attachProblem).find(Boolean) ?? null);
        setFiles((cur) => [...cur, ...picked.filter((f) => !attachProblem(f))]);
      }}
    />
  );
  const button = (
    <button className="s1-button s1-button--soft s1-button--compact" type="button" onClick={() => picker.current?.click()}>
      <IconCloudUpload size={15} aria-hidden /> Attach file
    </button>
  );
  const list = files.length ? (
    <ul className="s1-reqthread__pending" aria-label="Files to send">
      {files.map((f, i) => (
        <li key={`${f.name}-${i}`} className="s1-reqthread__file">
          <span aria-hidden className={`s1-et-doc-tag s1-batch__tag--${fileExt(f.name)}`}>{fileExt(f.name).toUpperCase()}</span>
          <span className="s1-reqthread__file-name">
            <strong>{f.name}</strong>
            <span className="s1-muted">{fileMeta(f)}</span>
          </span>
          <span className="s1-reqthread__file-actions">
            <button
              className="s1-button s1-button--icon"
              type="button"
              aria-label={`Remove ${f.name}`}
              onClick={() => setFiles((cur) => cur.filter((_, j) => j !== i))}
            >
              <IconClose size={14} aria-hidden />
            </button>
          </span>
        </li>
      ))}
    </ul>
  ) : null;
  const error = problem ? (
    <p className="s1-field-error" role="alert">
      {problem}
    </p>
  ) : null;
  const clear = () => {
    setFiles([]);
    setProblem(null);
  };
  return { files, input, button, list, error, clear };
}

function Composer({
  firstName,
  pending,
  onSend,
  onClose,
}: {
  firstName: string;
  pending: boolean;
  /** A reply goes to the server; `clientResponse`: the client's own answer, written down by the team. */
  onSend: (draft: { text: string; files: File[] }, idempotencyKey: string, clientResponse?: boolean) => Promise<void>;
  onClose: () => void;
}) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  // One key per submit, reused when that same submit is tried again after a failure.
  const key = useRef<string | null>(null);
  const attach = useAttach();

  // The same text sent as a reply and as a client response are two submits: each keeps its own key.
  const keyFor = useRef(false);
  const send = (clientResponse = false) => {
    if (sending || (!text.trim() && attach.files.length === 0)) return;
    if (keyFor.current !== clientResponse) key.current = null;
    keyFor.current = clientResponse;
    key.current ??= newIdempotencyKey();
    setSending(true);
    setProblem(null);
    const draft = { text: text.trim(), files: attach.files };
    (clientResponse ? onSend(draft, key.current, true) : onSend(draft, key.current))
      .then(() => {
        key.current = null;
        setText("");
        attach.clear();
      })
      // The text and the files stay, to send again.
      .catch((error: unknown) => setProblem(threadMessage(error)))
      .finally(() => setSending(false));
  };

  return (
    <div className="s1-reqthread__composer">
      <textarea
        className="s1-textarea"
        rows={3}
        aria-label="Reply"
        placeholder={`Reply to ${firstName}`}
        value={text}
        onChange={(e) => {
          key.current = null;
          setText(e.target.value);
        }}
      />
      {attach.list}
      {attach.error}
      {problem ? <p className="s1-field-error" role="alert">{problem}</p> : null}
      <div className="s1-reqthread__bar">
        <div className="s1-reqthread__bar-left">
          {attach.input}
          {attach.button}
        </div>
        <div className="s1-reqthread__bar-right">
          <button
            className="s1-button"
            type="button"
            disabled={sending || (!text.trim() && attach.files.length === 0)}
            onClick={() => send(true)}
          >
            Add client response
          </button>
          <button className="s1-button" type="button" disabled={pending} onClick={onClose}>
            Close request
          </button>
          <button
            className="s1-button s1-button--pri"
            type="button"
            disabled={sending || (!text.trim() && attach.files.length === 0)}
            onClick={() => send()}
          >
            <IconSend size={14} aria-hidden /> {sending ? "Sending…" : "Send reply"}
          </button>
        </div>
      </div>
    </div>
  );
}

/** A message's date and time: "Sep 16, 2025, 3:40 PM", the year only when it is not this one. */
function longDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    ...(d.getFullYear() === new Date().getFullYear() ? {} : { year: "numeric" }),
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}
