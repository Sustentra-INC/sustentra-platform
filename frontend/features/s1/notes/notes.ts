/**
 * Internal notes on Methodology review and Verification (W-09, Claire's spec): one thread per box,
 * block or calculation line, for the reviewer and their coworkers. Every note is kept on record:
 * an edit keeps the earlier text in its history, and a deleted note is marked deleted, not dropped.
 * Notes are never part of the audit file or any export.
 * TODO(backend): store notes with their history per target, see W-12. Live mode keeps them in page state.
 */

export type NoteScreen = "methodology" | "verification";

/** What a note is about. The key is the API's own id for it, so it stays the same across loads:
 *  methodology "group:boundary", "field:consolidation_approach"; verification "box:scope1",
 *  "panel:stationary", "line:<calculation line key>". */
export interface NoteTarget {
  screen: NoteScreen;
  key: string;
}

export interface NoteAuthor {
  name: string;
  initials: string;
  /** The signed-in login, when known: who may edit or delete the note. */
  login?: string;
}

export interface Note {
  id: string;
  author: NoteAuthor;
  at: string;
  text: string;
  editedAt?: string;
  /** Every earlier text, oldest first, with when it was written. */
  history: { text: string; at: string }[];
  /** Deleted by its author: kept on record, no longer shown. */
  deletedAt?: string;
}

/** Every thread, by target ("methodology:group:boundary"). */
export type NoteThreads = Record<string, Note[]>;

export const targetId = (t: NoteTarget) => `${t.screen}:${t.key}`;

/** The notes a target shows, oldest first. */
export function visibleNotes(threads: NoteThreads, target: NoteTarget): Note[] {
  return (threads[targetId(target)] ?? []).filter((n) => !n.deletedAt).sort((a, b) => a.at.localeCompare(b.at));
}

/** Only the author edits or deletes a note. */
export function isAuthor(note: Note, me: NoteAuthor): boolean {
  return note.author.login && me.login ? note.author.login === me.login : note.author.name === me.name;
}

const now = () => new Date().toISOString();
let seq = 0;
const newId = () => `NOTE-${Date.now().toString(36)}-${(seq++).toString(36)}`;

export function addNote(threads: NoteThreads, target: NoteTarget, author: NoteAuthor, text: string, at = now()): NoteThreads {
  const id = targetId(target);
  return { ...threads, [id]: [...(threads[id] ?? []), { id: newId(), author, at, text: text.trim(), history: [] }] };
}

function patch(threads: NoteThreads, target: NoteTarget, noteId: string, change: (n: Note) => Note): NoteThreads {
  const id = targetId(target);
  return { ...threads, [id]: (threads[id] ?? []).map((n) => (n.id === noteId ? change(n) : n)) };
}

/** A new text; the old one goes to the note's history. */
export function editNote(threads: NoteThreads, target: NoteTarget, noteId: string, text: string, at = now()): NoteThreads {
  return patch(threads, target, noteId, (n) =>
    n.text === text.trim() ? n : { ...n, text: text.trim(), editedAt: at, history: [...n.history, { text: n.text, at: n.editedAt ?? n.at }] }
  );
}

export function deleteNote(threads: NoteThreads, target: NoteTarget, noteId: string, at = now()): NoteThreads {
  return patch(threads, target, noteId, (n) => ({ ...n, deletedAt: at }));
}
