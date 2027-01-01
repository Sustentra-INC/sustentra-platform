"use client";

/**
 * What a person can do with a file in a request's conversation: Preview, Download, Save to, Replace. Taken over from
 * EvidenceRequests.tsx (which goes once the switch is on), with its words moved to text.ts.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";

import { AnchoredPopover } from "../components/AnchoredPopover";
import { DocumentContentView, type DocumentContent } from "../components/DocumentContentView";
import { IconChevronDown, IconClose, IconDownload, IconEvidence, IconPlus, IconSearch, IconSparkle, IconSwitch } from "../components/icons";
import {
  getPlacementSuggestions,
  getReplyFileContent,
  getReplyFilePreview,
  replaceWithReplyFile,
  replyFileMessage,
  saveReplyFile,
  type FiledAnswer,
  type PlacementSuggestions,
  type ReplaceChoice,
  type SuggestedFolder,
} from "../api/requestThreads";
import { isCode } from "../api/requestTree";
import { requestRead } from "../api/processingRuns";
import { downloadFile } from "../requests/threadFiles";
import { fileMeta, type FileAction, type RequestThread, type ThreadFile } from "../requests/threads";
import { T } from "./text";

export const fileExt = (name: string) => {
  const ext = (name.split(".").pop() ?? "file").toLowerCase();
  return ext === "jpeg" ? "jpg" : ext === "xls" ? "xlsx" : ext;
};

/** What a reply file's Save to / Replace did, as its row says it. */
function actionLine(action: FileAction): string {
  if (action.kind === "replaced") {
    return T.files.replacedLine(action.oldFile ?? T.files.aDocument, action.setAside ?? 0);
  }
  return T.savedTo(action.path ?? T.files.supporting);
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
        <span className="s1-muted">{gone ? T.files.gone : fileMeta(file)}</span>
      </span>
      <span className="s1-reqthread__file-actions">
        {actions ? (
          <button
            className="s1-button s1-button--compact"
            type="button"
            disabled={gone}
            data-preview-for={file.id}
            aria-label={T.files.previewOf(file.name)}
            onClick={actions.onPreview}
          >
            <IconEvidence size={15} aria-hidden /> {T.files.preview}
          </button>
        ) : null}
        <button
          className="s1-button s1-button--compact"
          type="button"
          disabled={gone}
          aria-label={T.files.downloadOf(file.name)}
          onClick={() => void downloadFile(file).then((ok) => setGone(!ok))}
        >
          <IconDownload size={15} aria-hidden /> {T.files.download}
        </button>
        {actions?.placeable ? (
          <>
            <button
              className="s1-button s1-button--compact"
              type="button"
              aria-haspopup="dialog"
              aria-label={T.files.saveOf(file.name)}
              disabled={off || gone}
              onClick={(e) => actions.onSave(e.currentTarget)}
            >
              {T.files.saveTo} <IconChevronDown size={14} aria-hidden />
            </button>
            <button
              className="s1-button s1-button--compact"
              type="button"
              aria-haspopup="dialog"
              aria-label={T.files.replaceWith(file.name)}
              disabled={off || gone}
              onClick={(e) => actions.onReplace(e.currentTarget)}
            >
              {T.files.replace} <IconChevronDown size={14} aria-hidden />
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
  load: (() => Promise<PlacementSuggestions>) | null;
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
      read()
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
  if (state === "loading") return <span className="s1-muted">{T.files.loadingWhat(what)}</span>;
  if (state === "pending") return <span className="s1-muted" role="status">{T.files.stillReading}</span>;
  if (state === "failed") return <span className="s1-muted" role="alert">{T.files.couldNotLoad(what)}</span>;
  return null;
}

/** The suggested choice. Labelled as AI work when Sustentra's AI read the file (`ai_used`), else plain. */
function Suggestion({ on, label, ai, onPick, reason, children }: { on: boolean; label: string; ai: boolean; onPick: () => void; reason?: string; children: ReactNode }) {
  return (
    <button type="button" role="radio" aria-checked={on} className={`s1-filepop__suggest${on ? " is-on" : ""}`} onClick={onPick}>
      <span className="s1-filepop__suggest-label">
        {ai ? (
          <>
            <IconSparkle size={14} aria-hidden /> {T.files.suggestedByAi}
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
  onCancel,
  onSave,
}: {
  fileName: string;
  data: PlacementSuggestions | null;
  pending: SuggestState;
  busy: boolean;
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
    setPicked(key);
    if (key !== NEW_FOLDER_PARENT) setNewFolder(null);
  };
  return (
    <>
      <div className="s1-filepop__head">
        <strong className="s1-filepop__title">{T.files.saveTitle}</strong>
        <span className="s1-muted">{T.files.saveSub(fileName)}</span>
      </div>
      <div className="s1-filepop__body" role="radiogroup" aria-label={T.files.folder}>
        <SuggestNote state={pending} what={T.files.folders} />
        {suggestion ? (
          <Suggestion on={chosen === suggestion.key} label={T.files.suggestedFolder} ai={Boolean(data?.ai_used)} reason={suggestion.reason} onPick={() => pick(suggestion.key)}>
            <PathText parts={suggestion.path} />
          </Suggestion>
        ) : null}
        {folders.length ? (
          <>
            <span className="s1-filepop__label">{T.files.otherFolder}</span>
            {folders.length > 8 ? (
              <label className="s1-search">
                <IconSearch size={15} aria-hidden />
                <input type="search" placeholder={T.files.searchFolders} aria-label={T.files.searchFolders} value={q} onChange={(e) => setQ(e.target.value)} />
              </label>
            ) : null}
            <div className="s1-filepop__list">
              {others.map((f) => (
                <Choice key={f.key} on={chosen === f.key} onPick={() => pick(f.key)}>
                  <PathText parts={f.path} />
                </Choice>
              ))}
              {others.length === 0 ? <span className="s1-muted">{T.files.noFolders}</span> : null}
            </div>
          </>
        ) : null}
      </div>
      {/* Outside the scrolling list, so it stays in view under the chosen folder. */}
      {canMakeFolder ? (
        <div className="s1-filepop__newfolder">
          {newFolder === null ? (
            <button className="s1-button s1-button--compact" type="button" onClick={() => setNewFolder("")}>
              <IconPlus size={14} aria-hidden /> {T.files.newFolderHere}
            </button>
          ) : (
            <label className="s1-filepop__newfolder">
              <span className="s1-field-label">{T.files.newFolderName}</span>
              <input className="s1-input" type="text" maxLength={80} autoFocus value={newFolder} onChange={(e) => setNewFolder(e.target.value)} />
            </label>
          )}
        </div>
      ) : null}
      <div className="s1-filepop__foot">
        <span className="s1-muted">{T.files.saveNote}</span>
        <span className="s1-filepop__buttons">
          <button className="s1-button s1-button--compact" type="button" onClick={onCancel}>
            {T.cancel}
          </button>
          <button
            className="s1-button s1-button--pri s1-button--compact"
            type="button"
            disabled={!target || busy || (newFolder !== null && canMakeFolder && !label)}
            onClick={() => target && onSave(target.key, label || null)}
          >
            {T.save}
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
  onCancel,
  onReplace,
}: {
  fileName: string;
  data: PlacementSuggestions | null;
  pending: SuggestState;
  busy: boolean;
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
        <strong className="s1-filepop__title">{T.files.replaceTitle}</strong>
        <span className="s1-muted">{T.files.replaceSub(fileName)}</span>
      </div>
      <div className="s1-filepop__body" role="radiogroup" aria-label={T.files.document}>
        <SuggestNote state={pending} what={T.files.documents} />
        {suggestion ? (
          <Suggestion on={chosen === suggestion.document_id} label={T.files.suggestedDocument} ai={Boolean(data?.ai_used)} reason={suggestion.reason} onPick={() => setPicked(suggestion.document_id)}>
            <span className="s1-filepop__doc">
              <span aria-hidden className={`s1-et-doc-tag s1-batch__tag--${fileExt(suggestion.file_name)}`}>{fileExt(suggestion.file_name).toUpperCase()}</span>
              <span className="s1-filepop__doc-text">
                <strong>{suggestion.file_name}</strong>
                <span className="s1-muted">
                  {[
                    [suggestion.folder?.filter((p) => p !== suggestion.facility).at(-1), suggestion.facility].filter(Boolean).join(" › "),
                    suggestion.period,
                    suggestion.accepted_values !== undefined ? T.files.accepted(suggestion.accepted_values) : null,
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
            <span className="s1-filepop__label">{T.files.otherDocument}</span>
            <div className="s1-filepop__list">
              {others.slice(0, query ? undefined : 6).map((d) => (
                <Choice key={d.document_id} on={chosen === d.document_id} onPick={() => setPicked(d.document_id)}>
                  <span className="s1-filepop__path">{docLine(d)}</span>
                </Choice>
              ))}
              {others.length === 0 ? <span className="s1-muted">{T.files.noDocumentsMatch}</span> : null}
            </div>
            <label className="s1-search">
              <IconSearch size={15} aria-hidden />
              <input type="search" placeholder={T.files.searchDocuments} aria-label={T.files.searchDocuments} value={q} onChange={(e) => setQ(e.target.value)} />
            </label>
          </>
        ) : pending === "ready" ? (
          <span className="s1-muted">{T.files.nothingToReplace}</span>
        ) : null}
        {doc ? (
          <p className="s1-filepop__info">
            {T.files.superseded(doc.file_name)}{" "}
            {accepted === undefined ? T.files.stopUnknown : accepted ? T.files.stop(accepted) : T.files.stopNone}
          </p>
        ) : null}
      </div>
      <div className="s1-filepop__foot">
        <span className="s1-filepop__buttons">
          <button className="s1-button s1-button--compact" type="button" onClick={onCancel}>
            {T.cancel}
          </button>
          <button className="s1-button s1-button--pri s1-button--compact" type="button" disabled={!doc || busy} onClick={() => doc && onReplace(doc)}>
            {T.files.replaceButton}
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
        const unsupported = (error as { status?: number } | null)?.status === 415 || isCode(error, "preview_not_available");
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
  const pagesText = pages ? ` · ${T.files.pages(pages)}` : "";
  return (
    <div className="s1-modal-scrim" role="presentation" onClick={onClose}>
      <aside
        className="s1-req-panel s1-reqpreview"
        role="dialog"
        aria-modal="true"
        aria-label={T.files.previewOf(file.name)}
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
            <IconDownload size={15} aria-hidden /> {T.files.download}
          </button>
          <button className="s1-button s1-button--icon" type="button" aria-label={T.files.closePreview} autoFocus onClick={onClose}>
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
              failure={<p className="s1-muted" role="alert">{T.files.previewFailed}</p>}
            />
          ) : view.problem === "unsupported" ? (
            <p className="s1-muted">{T.files.noPreview}</p>
          ) : view.problem === "failed" ? (
            <p className="s1-muted" role="alert">{T.files.previewFailed}</p>
          ) : view.url ? (
            view.pdf ? (
              <iframe className="s1-reqpreview__frame" title={file.name} src={view.url} />
            ) : (
              // eslint-disable-next-line @next/next/no-img-element
              <img className="s1-reqpreview__image" src={view.url} alt={file.name} />
            )
          ) : (
            <p className="s1-muted">{T.files.loadingFile}</p>
          )}
        </div>
        {placeable ? (
          <div className="s1-reqpreview__foot">
            <span className="s1-muted">{status}</span>
            <span className="s1-filepop__buttons">
              <button className="s1-button s1-button--compact" type="button" aria-haspopup="dialog" disabled={!canFile || busy} onClick={(e) => onReplace(e.currentTarget)}>
                <IconSwitch size={14} aria-hidden /> {T.files.replace} <IconChevronDown size={14} aria-hidden />
              </button>
              <button className="s1-button s1-button--pri s1-button--compact" type="button" aria-haspopup="dialog" disabled={!canFile || busy} onClick={(e) => onSave(e.currentTarget)}>
                {T.files.saveTo} <IconChevronDown size={14} aria-hidden />
              </button>
            </span>
          </div>
        ) : null}
      </aside>
    </div>
  );
}

/** A file in the open conversation. `opening`: it came with the request (the team's own), so it cannot be filed. */
export interface ChatFile {
  file: ThreadFile;
  from: string;
  at: string;
  opening: boolean;
}

export interface ReplyFilesProps {
  engagementId: string;
  askId: string;
  files: ChatFile[];
  thread: RequestThread | undefined;
  /** Records where a file went (the line under it) on the request's thread. */
  onRecord: (fileId: string, action: FileAction, answer: { fileName: string; documentId: string }) => void;
  onFiled: (file: ThreadFile, answer: FiledAnswer, line: string) => void | Promise<void>;
  onProblem: (text: string) => void;
  /** Read the conversation again (the server adds its line there). */
  onReread: () => void;
  /** Who is acting, for the line kept under the file. */
  me: string;
}

/** The file rows of one request's conversation, with the preview panel and the Save to / Replace popover. */
export function useReplyFiles({ engagementId, askId, files, thread, onRecord, onFiled, onProblem, onReread, me }: ReplyFilesProps) {
  const [preview, setPreview] = useState<string | null>(null);
  const [pop, setPop] = useState<{ fileId: string; kind: "save" | "replace"; anchor: HTMLElement } | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const find = (fileId: string) => files.find((f) => f.file.id === fileId) ?? null;

  function place(file: ThreadFile, choice: { kind: "save"; folderKey: string; newFolderLabel: string | null } | { kind: "replace"; documentId: string; fileName: string }) {
    if (!file.replyId || pending) return;
    const replyId = file.replyId;
    setPending(file.id);
    const call =
      choice.kind === "save"
        ? saveReplyFile(engagementId, askId, replyId, file.id, choice.folderKey, choice.newFolderLabel)
        : replaceWithReplyFile(engagementId, askId, replyId, file.id, choice.documentId);
    call
      .then(async (answer) => {
        // The first read of the new document, when the server did not queue it. The file is placed either way.
        if (!answer.document?.processing_run && !answer.already_saved) await requestRead(answer.document_id).catch(() => undefined);
        setPending(null);
        setPop(null);
        const path = answer.folder_path.join(" › ");
        const at = new Date().toISOString();
        const action: FileAction =
          answer.action === "saved"
            ? { kind: "saved", filed: true, documentId: answer.document_id, fileName: file.name, path, at, by: me }
            : {
                kind: "replaced",
                filed: true,
                documentId: answer.document_id,
                fileName: file.name,
                oldFile: choice.kind === "replace" ? choice.fileName : undefined,
                oldDocumentId: answer.replaced_document_id,
                setAside: answer.old_accepted_values_set_aside,
                path,
                at,
                by: me,
              };
        onRecord(file.id, action, { fileName: file.name, documentId: answer.document_id });
        const line =
          answer.action === "saved"
            ? T.savedTo(answer.folder_path.at(-1) ?? T.files.supporting)
            : T.replaced(action.oldFile ?? T.files.theDocument);
        await onFiled(file, answer, line);
      })
      .catch((error: unknown) => {
        setPending(null);
        onProblem(replyFileMessage(error));
        // Already placed elsewhere: the conversation says where.
        if (isCode(error, "already_placed")) onReread();
      });
  }

  const row = ({ file, opening }: ChatFile) => (
    <FileRow
      key={file.id}
      file={file}
      actions={{
        placeable: !opening,
        selected: preview === file.id,
        done: thread?.fileActions?.[file.id] ?? null,
        busy: pending === file.id,
        canFile: Boolean(file.replyId),
        onPreview: () => setPreview(file.id),
        onSave: (anchor) => setPop({ fileId: file.id, kind: "save", anchor }),
        onReplace: (anchor) => setPop({ fileId: file.id, kind: "replace", anchor }),
      }}
    />
  );

  const popFile = pop ? find(pop.fileId) : null;
  const shown = preview ? find(preview) : null;
  const done = shown ? thread?.fileActions?.[shown.file.id] : undefined;
  const overlays = (
    <>
      {shown ? (
        <PreviewPanel
          file={shown.file}
          from={T.files.from(shown.from, shown.at)}
          status={done ? actionLine(done) : T.files.notSaved}
          placeable={!shown.opening}
          canFile={Boolean(shown.file.replyId) && !done}
          load={shown.file.replyId ? () => getReplyFilePreview(engagementId, askId, shown.file.replyId!, shown.file.id) : null}
          loadContent={shown.file.replyId ? () => getReplyFileContent(engagementId, askId, shown.file.replyId!, shown.file.id) : null}
          busy={pending === shown.file.id}
          onClose={() => {
            const id = shown.file.id;
            setPreview(null);
            setPop(null);
            requestAnimationFrame(() => document.querySelector<HTMLElement>(`[data-preview-for="${CSS.escape(id)}"]`)?.focus());
          }}
          onSave={(anchor) => setPop({ fileId: shown.file.id, kind: "save", anchor })}
          onReplace={(anchor) => setPop({ fileId: shown.file.id, kind: "replace", anchor })}
        />
      ) : null}
      {pop && popFile ? (
        <FilePopover key={`${pop.fileId}-${pop.kind}`} anchor={pop.anchor} label={pop.kind === "save" ? T.files.saveTitle : T.files.replaceTitle} onClose={() => setPop(null)}>
          <Suggestions load={popFile.file.replyId ? () => getPlacementSuggestions(engagementId, askId, popFile.file.replyId!, popFile.file.id) : null}>
            {(data, state) =>
              pop.kind === "save" ? (
                <SaveChoices
                  fileName={popFile.file.name}
                  data={data}
                  pending={state}
                  busy={pending === popFile.file.id}
                  onCancel={() => setPop(null)}
                  onSave={(folderKey, newFolderLabel) => place(popFile.file, { kind: "save", folderKey, newFolderLabel })}
                />
              ) : (
                <ReplaceChoices
                  fileName={popFile.file.name}
                  data={data}
                  pending={state}
                  busy={pending === popFile.file.id}
                  onCancel={() => setPop(null)}
                  onReplace={(doc) => place(popFile.file, { kind: "replace", documentId: doc.document_id, fileName: doc.file_name })}
                />
              )
            }
          </Suggestions>
        </FilePopover>
      ) : null}
    </>
  );
  return { row, overlays };
}
