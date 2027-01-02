"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState, type KeyboardEvent } from "react";

import { commentCode, commentMessage, movedNoteText, summaryKey, type Comment, type CommentTarget, type CommentVersions } from "../api/comments";
import { formatSavedAt } from "../utils/formatSavedAt";
import { avatarTone, initials } from "../utils/personAvatar";
import { AnchoredPopover } from "./AnchoredPopover";
import { CountBadge } from "./CountBadge";
import { IconNote } from "./icons";

/**
 * Notes on a box, block or calculation line (W-09), on the comments API (comments-and-signoff.md): the note
 * icon at the right of its header, and the popover it opens. The badge counts come from one summary read per screen;
 * the popover reads its target's thread when it opens. The app gives the routes through NotesContext; without it (a
 * screen shown on its own, in a test) no icon shows.
 */

/** The six comment routes, for one engagement. */
export interface NotesApi {
  list: (target: CommentTarget) => Promise<{ items: Comment[] }>;
  add: (target: CommentTarget, body: string) => Promise<Comment>;
  edit: (commentId: string, body: string) => Promise<Comment>;
  remove: (commentId: string) => Promise<Comment>;
  versions: (commentId: string) => Promise<CommentVersions>;
}

export interface NotesContextValue {
  api: NotesApi;
  /** Live counts by target, from GET …/comments/summary ("<type>|<key>"). */
  counts: ReadonlyMap<string, number>;
  /** The signed-in person: the author of new notes; edits are the author's, deletes the author's or an org admin's. */
  me: { userId: string | null; isAdmin: boolean };
  /** A note was added, edited or deleted: the badges are read again. */
  onChanged: () => void;
}

export const NotesContext = createContext<NotesContextValue | null>(null);

/** Targets whose button is the icon alone: a calculation box (Claire's spec: a Notes icon) and a Methodology review line. */
const ICON_ONLY: ReadonlySet<CommentTarget["type"]> = new Set(["calc_box", "methodology_field"]);
/** Targets whose button stands among full-size buttons, at the foot of a panel. */
const FULL_SIZE: ReadonlySet<CommentTarget["type"]> = new Set(["calc_line", "data_point"]);

/**
 * The note button: the icon with the word "Note" in a header or a foot, the icon alone in a table's cell (PRO-49).
 * Muted with "Add a note", accent with a count once there are notes.
 */
export function NoteButton({ target, name, onlyWithNotes = false }: { target: CommentTarget; name: string; /** Shown only once the target has notes (a line whose notes live on its box's Note button). */ onlyWithNotes?: boolean }) {
  const notes = useContext(NotesContext);
  // The open popover's anchor: this button.
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  const [inCell, setInCell] = useState(false);
  const place = useCallback((node: HTMLButtonElement | null) => {
    if (node) setInCell(Boolean(node.closest("td, th")));
  }, []);
  if (!notes) return null;
  const count = notes.counts.get(summaryKey(target)) ?? 0;
  if (onlyWithNotes && !count && !anchor) return null;
  const iconOnly = inCell || ICON_ONLY.has(target.type);
  const label = count ? `${count} ${count === 1 ? "note" : "notes"}` : "Add a note";
  return (
    <>
      <button
        ref={place}
        type="button"
        className={`s1-button${iconOnly ? " s1-button--icon" : FULL_SIZE.has(target.type) ? "" : " s1-button--compact"} s1-notebtn${count ? " has-notes" : ""}`}
        aria-label={`${label} on ${name}`}
        title={label}
        aria-haspopup="dialog"
        aria-expanded={Boolean(anchor)}
        onClick={(e) => {
          // A header that folds open on click doesn't fold when its note icon is used.
          e.stopPropagation();
          setAnchor(anchor ? null : e.currentTarget);
        }}
      >
        <IconNote size={16} aria-hidden />
        {iconOnly ? null : "Note"}
        {count ? <CountBadge>{count}</CountBadge> : null}
      </button>
      {anchor ? (
        <AnchoredPopover anchor={anchor} label={`Notes · ${name}`} onClose={() => setAnchor(null)} className="s1-notepop" focusSelector="textarea">
          <NotesPanel target={target} name={name} value={notes} />
        </AnchoredPopover>
      ) : null}
    </>
  );
}

/** Codes that mean the thread changed under us: read it again. */
const REREAD = new Set(["comment_deleted", "comment_not_found", "document_not_found", "request_not_found"]);

function NotesPanel({ target, name, value }: { target: CommentTarget; name: string; value: NotesContextValue }) {
  const { api, me, onChanged } = value;
  const [items, setItems] = useState<Comment[] | null>(null);
  const [loadProblem, setLoadProblem] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  // An archived engagement: the notes can be read, not changed.
  const [readOnly, setReadOnly] = useState(false);
  const [draft, setDraft] = useState("");
  const [adding, setAdding] = useState(false);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);

  const read = useCallback(() => {
    api
      .list(target)
      .then((answer) => {
        if (!live.current) return;
        setItems(answer.items);
        setLoadProblem(null);
      })
      .catch((error: unknown) => {
        if (live.current) setLoadProblem(commentMessage(error));
      });
    // The target is the same for the popover's life.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, target.type, target.key]);
  useEffect(read, [read]);

  /** What every write does with an error: say it, keep the text, go read-only when archived, re-read when stale. */
  const failed = (error: unknown) => {
    if (!live.current) return;
    const code = commentCode(error);
    setProblem(commentMessage(error));
    if (code === "engagement_archived") setReadOnly(true);
    if (code && REREAD.has(code)) read();
  };
  const put = (comment: Comment) =>
    setItems((cur) => {
      const list = cur ?? [];
      return list.some((c) => c.id === comment.id) ? list.map((c) => (c.id === comment.id ? comment : c)) : [...list, comment];
    });

  const add = () => {
    const text = draft.trim();
    if (!text || adding) return;
    setAdding(true);
    setProblem(null);
    api
      .add(target, text)
      .then((comment) => {
        if (!live.current) return;
        // A double post within 10 seconds answers the note already there: the same note, no duplicate.
        put(comment);
        setDraft("");
        onChanged();
      })
      .catch(failed)
      .finally(() => {
        if (live.current) setAdding(false);
      });
  };

  return (
    <>
      <div className="s1-filepop__head">
        <span className="s1-filepop__title">Notes · {name}</span>
        {/* A request is the one target the client takes part in: say plainly that its notes stay with the team. */}
        <span className="s1-muted">{target.type === "request" ? "Team only. The client never sees these." : "Team only."}</span>
      </div>
      {loadProblem ? (
        <p className="s1-muted" role="alert">
          The notes couldn&rsquo;t be loaded. {loadProblem}
        </p>
      ) : items === null ? (
        <p className="s1-muted">Loading notes.</p>
      ) : items.length ? (
        <ul className="s1-notepop__list" aria-label="Notes">
          {items.map((note) => (
            <NoteItem
              key={note.id}
              note={note}
              api={api}
              me={me}
              readOnly={readOnly}
              onSaved={(c) => {
                put(c);
                onChanged();
              }}
              onFailed={failed}
            />
          ))}
        </ul>
      ) : null}
      {problem ? (
        <p className="s1-muted" role="alert">
          {problem}
        </p>
      ) : null}
      {readOnly ? (
        <p className="s1-muted">This engagement is archived: its notes can be read, not changed.</p>
      ) : (
        <div className="s1-notepop__add">
          <textarea
            className="s1-textarea s1-notepop__text"
            aria-label={`Add a note on ${name}`}
            placeholder="Add a note"
            rows={2}
            maxLength={5000}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => submitOnModEnter(e, add)}
          />
          <button type="button" className="s1-button s1-button--pri" disabled={!draft.trim() || adding} onClick={add}>
            Add note
          </button>
        </div>
      )}
    </>
  );
}

function NoteItem({
  note,
  api,
  me,
  readOnly,
  onSaved,
  onFailed,
}: {
  note: Comment;
  api: NotesApi;
  me: NotesContextValue["me"];
  readOnly: boolean;
  onSaved: (comment: Comment) => void;
  onFailed: (error: unknown) => void;
}) {
  const [mode, setMode] = useState<"view" | "edit" | "delete">("view");
  const [draft, setDraft] = useState(note.body ?? "");
  const [busy, setBusy] = useState(false);
  // The server said no for this person: the action is hidden from then on.
  const [refused, setRefused] = useState<{ edit: boolean; remove: boolean }>({ edit: false, remove: false });
  const [versions, setVersions] = useState<CommentVersions["items"] | null>(null);
  const [versionsProblem, setVersionsProblem] = useState<string | null>(null);
  const mine = Boolean(me.userId) && note.author_user_id === me.userId;
  const canEdit = mine && !refused.edit && !readOnly;
  const canDelete = (mine || me.isAdmin) && !refused.remove && !readOnly;
  const name = note.author_name || "Former team member";

  const run = (call: Promise<Comment>, kind: "edit" | "remove") => {
    setBusy(true);
    call
      .then((c) => {
        setMode("view");
        setVersions(null);
        onSaved(c);
      })
      .catch((error: unknown) => {
        const code = commentCode(error);
        if (code === "not_author") setRefused((r) => ({ ...r, edit: true }));
        if (code === "not_author_or_admin") setRefused((r) => ({ ...r, remove: true }));
        if (kind === "remove" || code === "not_author" || code === "comment_deleted") setMode("view");
        onFailed(error);
      })
      .finally(() => setBusy(false));
  };
  const save = () => {
    if (!draft.trim() || busy) return;
    run(api.edit(note.id, draft.trim()), "edit");
  };

  if (note.deleted) {
    return (
      <li className="s1-notepop__note">
        <span className="s1-notepop__textline s1-muted">Note deleted.</span>
      </li>
    );
  }
  return (
    <li className="s1-notepop__note">
      <span className={`s1-team-avatar s1-team-avatar--sm s1-team-avatar--${avatarTone(name)}`} aria-hidden="true" title={name}>
        {note.author_initials || initials(name)}
      </span>
      <div className="s1-notepop__body">
        <div className="s1-notepop__who">
          <strong>{name}</strong>
          <span className="s1-muted">{formatSavedAt(note.created_at)}</span>
          {note.edited ? <span className="s1-muted">· edited</span> : null}
        </div>
        {mode === "edit" ? (
          <div className="s1-notepop__add">
            <textarea
              className="s1-textarea s1-notepop__text"
              aria-label="Edit note"
              rows={2}
              maxLength={5000}
              autoFocus
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => submitOnModEnter(e, save)}
            />
            <span className="s1-notepop__actions">
              <button type="button" className="s1-button s1-button--pri" disabled={!draft.trim() || busy} onClick={save}>
                Save
              </button>
              <button type="button" className="s1-button" onClick={() => setMode("view")}>
                Cancel
              </button>
            </span>
          </div>
        ) : (
          <NoteText body={note.body} />
        )}
        {note.edited && mode !== "edit" ? (
          versions ? (
            <ol className="s1-notepop__versions" aria-label="Earlier versions">
              {versions.map((v) => (
                <li key={v.version}>
                  <span className="s1-muted">
                    Version {v.version} · {formatSavedAt(v.created_at)}
                  </span>
                  <span className="s1-notepop__textline">{v.body}</span>
                </li>
              ))}
            </ol>
          ) : (
            <span className="s1-notepop__actions">
              <button
                type="button"
                className="s1-linklike"
                onClick={() => {
                  setVersionsProblem(null);
                  api
                    .versions(note.id)
                    .then((answer) => setVersions(answer.items))
                    .catch((error: unknown) => setVersionsProblem(commentMessage(error)));
                }}
              >
                View earlier versions
              </button>
              {versionsProblem ? <span role="alert">{versionsProblem}</span> : null}
            </span>
          )
        ) : null}
        {mode === "delete" ? (
          <div className="s1-notepop__actions" role="group" aria-label="Delete this note?">
            <span>Delete this note?</span>
            <button type="button" className="s1-button" disabled={busy} onClick={() => run(api.remove(note.id), "remove")}>
              Delete
            </button>
            <button type="button" className="s1-button" autoFocus onClick={() => setMode("view")}>
              Cancel
            </button>
          </div>
        ) : mode === "view" && (canEdit || canDelete) ? (
          <span className="s1-notepop__actions">
            {canEdit ? (
              <button
                type="button"
                className="s1-linklike"
                onClick={() => {
                  setDraft(note.body ?? "");
                  setMode("edit");
                }}
              >
                Edit
              </button>
            ) : null}
            {canDelete ? (
              <button type="button" className="s1-linklike" onClick={() => setMode("delete")}>
                Delete
              </button>
            ) : null}
          </span>
        ) : null}
      </div>
    </li>
  );
}

/** A note's text. A note moved from a Verification examination starts with the migration's line: it shows as a small
 *  label, and the note itself as usual. An edit keeps that line unless the author deletes it. */
function NoteText({ body }: { body: string | null }) {
  const moved = movedNoteText(body);
  if (moved === null) return <p className="s1-notepop__textline">{body}</p>;
  return (
    <>
      <span className="s1-notepop__moved s1-muted">Moved from examination note</span>
      {moved ? <p className="s1-notepop__textline">{moved}</p> : null}
    </>
  );
}

/** Cmd+Enter (Ctrl+Enter off a Mac) does the form's action. */
function submitOnModEnter(e: KeyboardEvent<HTMLTextAreaElement>, run: () => void) {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
    e.preventDefault();
    run();
  }
}
