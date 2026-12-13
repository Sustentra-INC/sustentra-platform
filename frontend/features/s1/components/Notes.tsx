"use client";

import { createContext, useContext, useState, type KeyboardEvent } from "react";

import { addNote, deleteNote, editNote, isAuthor, visibleNotes, type Note, type NoteAuthor, type NoteTarget, type NoteThreads } from "../notes/notes";
import { formatSavedAt } from "../requests/arrivals";
import { avatarTone } from "../utils/personAvatar";
import { AnchoredPopover } from "./AnchoredPopover";
import { CountBadge } from "./CountBadge";
import { IconNote } from "./icons";

/**
 * Internal notes on a box, block or calculation line (W-09): the note icon at the right of its
 * header, and the popover it opens. The app gives the notes through NotesContext; without it
 * (a screen shown on its own, in a test) no icon shows.
 */

export interface NotesContextValue {
  threads: NoteThreads;
  /** The signed-in person: the author of new notes, and the only one who edits or deletes theirs. */
  me: NoteAuthor;
  onChange: (update: (threads: NoteThreads) => NoteThreads) => void;
}

export const NotesContext = createContext<NotesContextValue | null>(null);

/** The note icon: muted with "Add an internal note", accent with a count once there are notes. */
export function NoteButton({ target, name, label: text }: { target: NoteTarget; name: string; /** A word beside the icon, where a design shows one. */ label?: string }) {
  const notes = useContext(NotesContext);
  // The open popover's anchor: this button.
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  if (!notes) return null;
  const count = visibleNotes(notes.threads, target).length;
  const label = count ? `${count} internal ${count === 1 ? "note" : "notes"}` : "Add an internal note";
  return (
    <>
      <button
        type="button"
        className={`${text ? "s1-mr-btn s1-notebtn--text" : "s1-button s1-button--icon s1-notebtn"}${count ? " has-notes" : ""}`}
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
        {text}
        {count ? <CountBadge>{count}</CountBadge> : null}
      </button>
      {anchor ? (
        <AnchoredPopover anchor={anchor} label={`Internal notes · ${name}`} onClose={() => setAnchor(null)} className="s1-notepop" focusSelector="textarea">
          <NotesPanel target={target} name={name} value={notes} />
        </AnchoredPopover>
      ) : null}
    </>
  );
}

function NotesPanel({ target, name, value }: { target: NoteTarget; name: string; value: NotesContextValue }) {
  const { threads, me, onChange } = value;
  const notes = visibleNotes(threads, target);
  const [draft, setDraft] = useState("");
  const add = () => {
    if (!draft.trim()) return;
    onChange((cur) => addNote(cur, target, me, draft));
    setDraft("");
  };
  return (
    <>
      <div className="s1-filepop__head">
        <span className="s1-filepop__title">Internal notes · {name}</span>
        <span className="s1-muted">Team only. Not included in the audit file.</span>
      </div>
      {notes.length ? (
        <ul className="s1-notepop__list" aria-label="Internal notes">
          {notes.map((note) => (
            <NoteItem key={note.id} note={note} mine={isAuthor(note, me)} target={target} onChange={onChange} />
          ))}
        </ul>
      ) : null}
      <div className="s1-notepop__add">
        <textarea
          className="s1-textarea s1-notepop__text"
          aria-label={`Add an internal note on ${name}`}
          placeholder="Add an internal note"
          rows={2}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => submitOnModEnter(e, add)}
        />
        <button type="button" className="s1-button s1-button--pri" disabled={!draft.trim()} onClick={add}>
          Add note
        </button>
      </div>
    </>
  );
}

function NoteItem({ note, mine, target, onChange }: { note: Note; mine: boolean; target: NoteTarget; onChange: NotesContextValue["onChange"] }) {
  const [mode, setMode] = useState<"view" | "edit" | "delete">("view");
  const [draft, setDraft] = useState(note.text);
  const save = () => {
    if (!draft.trim()) return;
    onChange((cur) => editNote(cur, target, note.id, draft));
    setMode("view");
  };
  return (
    <li className="s1-notepop__note">
      <span className={`s1-team-avatar s1-team-avatar--sm s1-team-avatar--${avatarTone(note.author.name)}`} aria-hidden="true">
        {note.author.initials}
      </span>
      <div className="s1-notepop__body">
        <div className="s1-notepop__who">
          <strong>{note.author.name}</strong>
          <span className="s1-muted">{formatSavedAt(note.at)}</span>
          {note.editedAt ? <span className="s1-muted">· edited</span> : null}
        </div>
        {mode === "edit" ? (
          <div className="s1-notepop__add">
            <textarea
              className="s1-textarea s1-notepop__text"
              aria-label="Edit internal note"
              rows={2}
              autoFocus
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => submitOnModEnter(e, save)}
            />
            <span className="s1-notepop__actions">
              <button type="button" className="s1-button s1-button--pri" disabled={!draft.trim()} onClick={save}>
                Save
              </button>
              <button type="button" className="s1-button" onClick={() => setMode("view")}>
                Cancel
              </button>
            </span>
          </div>
        ) : (
          <p className="s1-notepop__textline">{note.text}</p>
        )}
        {mode === "delete" ? (
          <div className="s1-notepop__actions" role="group" aria-label="Delete this note?">
            <span>Delete this note?</span>
            <button type="button" className="s1-button" onClick={() => onChange((cur) => deleteNote(cur, target, note.id))}>
              Delete
            </button>
            <button type="button" className="s1-button" autoFocus onClick={() => setMode("view")}>
              Cancel
            </button>
          </div>
        ) : mine && mode === "view" ? (
          <span className="s1-notepop__actions">
            <button
              type="button"
              className="s1-linklike"
              onClick={() => {
                setDraft(note.text);
                setMode("edit");
              }}
            >
              Edit
            </button>
            <button type="button" className="s1-linklike" onClick={() => setMode("delete")}>
              Delete
            </button>
          </span>
        ) : null}
      </div>
    </li>
  );
}

/** Cmd+Enter (Ctrl+Enter off a Mac) does the form's action. */
function submitOnModEnter(e: KeyboardEvent<HTMLTextAreaElement>, run: () => void) {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
    e.preventDefault();
    run();
  }
}
