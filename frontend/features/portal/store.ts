/**
 * Everything the client has typed, attached or is sending, kept above the screens. Changing request or engagement
 * unmounts a screen, never this: a reply or upload finishes (or fails) here and is shown when the client looks again.
 * The words, the file names and the retry keys are also kept in this browser tab (sessionStorage), so they are still
 * there after signing in again. Files themselves cannot be kept. Sign-out clears it.
 */
import { codeOf, markDone, newId, postReply, signedInEmail, uploadFile, type PortalReply } from "./api";
import { fileProblem, problemText, replyFilesProblem } from "./files";
import { PORTAL_TEXT } from "./text";

export interface Draft {
  engagementId: string;
  askId: string;
  /** For the notice shown elsewhere when a send fails. */
  engagementName: string;
  title: string;
  text: string;
  files: File[];
  problems: string[];
  sending: boolean;
  /** The last send did not go through. */
  failed: boolean;
  /** ... and never will: the request or the access to it is gone. */
  final: boolean;
  /** Counts finished sends, so an open conversation is read again. */
  rev: number;
  /** One key per content sent and not confirmed: the same words and files again are the same reply. */
  keys: Record<string, string>;
}

export interface UploadItem {
  id: string; // also the server's upload id: sending it again stores no second copy
  name: string;
  size: number;
  modified: number;
  /** Absent once the page was left: the file has to be chosen again. */
  file?: File;
  state: "waiting" | "sent" | "failed";
  problem: string | null;
  /** The browser refused it: trying again cannot help. */
  refused: boolean;
}

export interface Uploads {
  engagementName: string;
  items: UploadItem[];
  progress: { at: number; of: number } | null;
  done: "idle" | "sending" | "sent" | "failed";
  doneAt: string | null;
}

const STORAGE = "sustentra.portal.unsent";
/** A reply refused with one of these can never be sent. */
const FINAL = ["request_withdrawn", "request_not_found", "engagement_not_found", "engagement_archived"];
/** After these the rest of a queue would be refused the same way. */
const STOP = ["too_many_uploads", "engagement_not_found", "engagement_archived", "Not authenticated"];

export const draftKey = (engagementId: string, askId: string) => `${engagementId}/${askId}`;

const signature = (text: string, files: File[]) =>
  JSON.stringify([text.trim(), files.map((f) => [f.name, f.size, f.lastModified])]);

const emptyUploads: Uploads = { engagementName: "", items: [], progress: null, done: "idle", doneAt: null };

interface Kept {
  email: string;
  drafts: (Pick<Draft, "engagementId" | "askId" | "engagementName" | "title" | "text" | "keys"> & { hadFiles: boolean; failed: boolean })[];
  uploads: [string, string, Pick<UploadItem, "id" | "name" | "size" | "modified" | "problem">[]][];
}

export function forgetUnsent(): void {
  try {
    window.sessionStorage.removeItem(STORAGE);
  } catch {
    // Storage blocked: nothing was kept.
  }
}

export function createStore(email: string, otherPerson: () => void) {
  const drafts = new Map<string, Draft>();
  const uploads = new Map<string, Uploads>();
  const listeners = new Set<() => void>();
  const sentListeners = new Set<(draft: Draft, reply: PortalReply) => void>();
  let version = 0;
  let closed = false;

  restore();

  /** False, with everything forgotten, when someone else has signed in in this browser since. */
  async function sameWriter(): Promise<boolean> {
    const now = await signedInEmail();
    if (now.toLowerCase() === email.toLowerCase()) return true;
    clear();
    otherPerson();
    return false;
  }

  function clear() {
    closed = true;
    drafts.clear();
    uploads.clear();
    forgetUnsent();
  }

  function restore() {
    try {
      const kept = JSON.parse(window.sessionStorage.getItem(STORAGE) ?? "null") as Kept | null;
      if (!kept) return;
      if (kept.email !== email) return forgetUnsent();
      for (const d of kept.drafts) {
        drafts.set(draftKey(d.engagementId, d.askId), {
          engagementId: d.engagementId, askId: d.askId, engagementName: d.engagementName, title: d.title, text: d.text,
          keys: d.keys, files: [], sending: false, rev: 0, failed: d.failed, final: false,
          problems: [...(d.failed ? [PORTAL_TEXT.failed] : []), ...(d.hadFiles ? [PORTAL_TEXT.attachAgain] : [])],
        });
      }
      for (const [id, engagementName, items] of kept.uploads) {
        uploads.set(id, {
          ...emptyUploads,
          engagementName,
          items: items.map((i) => ({ ...i, state: "failed", refused: false, problem: i.problem ?? PORTAL_TEXT.failed })),
        });
      }
    } catch {
      // No storage, or something else under the key: start empty.
    }
  }

  function keep() {
    if (closed) return;
    const kept: Kept = {
      email,
      drafts: [...drafts.values()]
        .filter((d) => d.text || d.files.length || d.failed || Object.keys(d.keys).length)
        .map((d) => ({
          engagementId: d.engagementId, askId: d.askId, engagementName: d.engagementName, title: d.title, text: d.text,
          keys: d.keys, hadFiles: d.files.length > 0, failed: d.failed || d.sending,
        })),
      uploads: [...uploads]
        .map(([id, u]): Kept["uploads"][number] => [
          id,
          u.engagementName,
          u.items.filter((i) => i.state !== "sent" && !i.refused).map(({ id: item, name, size, modified, problem }) => ({ id: item, name, size, modified, problem })),
        ])
        .filter(([, , items]) => items.length),
    };
    try {
      window.sessionStorage.setItem(STORAGE, JSON.stringify(kept));
    } catch {
      // Storage full or blocked: what is typed stays on the page.
    }
  }

  function emit() {
    version += 1;
    keep();
    listeners.forEach((l) => l());
  }

  function draftOf(engagementId: string, askId: string): Draft {
    return (
      drafts.get(draftKey(engagementId, askId)) ?? {
        engagementId, askId, engagementName: "", title: "", text: "", files: [], problems: [], sending: false,
        failed: false, final: false, rev: 0, keys: {},
      }
    );
  }

  function patchDraft(engagementId: string, askId: string, change: Partial<Draft>) {
    drafts.set(draftKey(engagementId, askId), { ...draftOf(engagementId, askId), ...change });
    emit();
  }

  const uploadsOf = (engagementId: string) => uploads.get(engagementId) ?? emptyUploads;

  function patchUploads(engagementId: string, change: Partial<Uploads>) {
    uploads.set(engagementId, { ...uploadsOf(engagementId), ...change });
    emit();
  }

  function patchItem(engagementId: string, id: string, change: Partial<UploadItem>) {
    patchUploads(engagementId, { items: uploadsOf(engagementId).items.map((i) => (i.id === id ? { ...i, ...change } : i)) });
  }

  async function run(engagementId: string, refused: (error: unknown) => void) {
    if (uploadsOf(engagementId).progress) return; // the run on its way takes the new ones too
    let at = 0;
    for (;;) {
      const waiting = uploadsOf(engagementId).items.filter((i) => i.state === "waiting");
      const item = waiting[0];
      if (!item?.file) break;
      at += 1;
      patchUploads(engagementId, { progress: { at, of: at - 1 + waiting.length } });
      try {
        if (!(await sameWriter())) return;
        await uploadFile(engagementId, item.file, item.id);
        patchItem(engagementId, item.id, { state: "sent", problem: null });
      } catch (error) {
        const problem = problemText(error);
        const stop = STOP.includes(codeOf(error) ?? "");
        patchUploads(engagementId, {
          items: uploadsOf(engagementId).items.map((i) =>
            i.id === item.id || (stop && i.state === "waiting") ? { ...i, state: "failed", problem } : i
          ),
        });
        refused(error);
      }
    }
    patchUploads(engagementId, { progress: null });
  }

  return {
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },
    version: () => version,
    onSent(listener: (draft: Draft, reply: PortalReply) => void) {
      sentListeners.add(listener);
      return () => void sentListeners.delete(listener);
    },
    draftOf,
    uploadsOf,
    /** Replies with something in them: typed, attached or failed. */
    unsentDrafts: () => [...drafts.values()].filter((d) => d.failed || d.text.trim() !== "" || d.files.length > 0),
    failedDrafts: () => [...drafts.values()].filter((d) => d.failed),
    failedUploads: () =>
      [...uploads].flatMap(([engagementId, u]) =>
        u.items.filter((i) => i.state === "failed").map((item) => ({ engagementId, engagementName: u.engagementName, item }))
      ),
    /** Something would be lost by leaving the page now. */
    unsaved: () =>
      !closed &&
      ([...drafts.values()].some((d) => d.sending || d.text.trim() !== "" || d.files.length > 0) ||
        [...uploads.values()].some((u) => u.progress !== null)),
    /** Leaving on purpose (sign in again): no warning. */
    leave() {
      keep();
      closed = true;
    },
    /** Signing out, or another person's session: nothing is kept. */
    clear,
    /** The client gives up on a reply. */
    dismiss(engagementId: string, askId: string) {
      drafts.delete(draftKey(engagementId, askId));
      emit();
    },
    dismissUpload(engagementId: string, id: string) {
      patchUploads(engagementId, { items: uploadsOf(engagementId).items.filter((i) => i.id !== id) });
    },

    type(engagementId: string, askId: string, text: string, about?: { engagementName: string; title: string }) {
      patchDraft(engagementId, askId, { ...about, text, problems: [], failed: false });
    },
    attach(engagementId: string, askId: string, picked: File[], about?: { engagementName: string; title: string }) {
      const refused = picked.map(fileProblem).filter((p): p is string => p !== null);
      const files = [...draftOf(engagementId, askId).files, ...picked.filter((f) => !fileProblem(f))];
      patchDraft(engagementId, askId, { ...about, files, problems: refused, failed: false });
    },
    detach(engagementId: string, askId: string, index: number) {
      const files = draftOf(engagementId, askId).files.filter((_, i) => i !== index);
      patchDraft(engagementId, askId, { files, problems: [], failed: false });
    },
    async send(engagementId: string, askId: string, about: { engagementName: string; title: string }, refused: (error: unknown) => void) {
      const draft = draftOf(engagementId, askId);
      if (draft.sending) return;
      const stop = !draft.text.trim() && draft.files.length === 0 ? PORTAL_TEXT.emptyReply : replyFilesProblem(draft.files);
      if (stop) return patchDraft(engagementId, askId, { problems: [stop] });
      const content = signature(draft.text, draft.files);
      const key = draft.keys[content] ?? newId();
      patchDraft(engagementId, askId, { ...about, sending: true, failed: false, final: false, problems: [], keys: { ...draft.keys, [content]: key } });
      try {
        if (!(await sameWriter())) return;
        const reply = await postReply(engagementId, askId, draft.text, draft.files, key);
        patchDraft(engagementId, askId, { text: "", files: [], sending: false, rev: draft.rev + 1, keys: {} });
        sentListeners.forEach((l) => l(draftOf(engagementId, askId), reply));
      } catch (error) {
        patchDraft(engagementId, askId, {
          sending: false, failed: true, final: FINAL.includes(codeOf(error) ?? ""), problems: [problemText(error)],
          rev: draft.rev + 1,
        });
        refused(error);
      }
    },

    addUploads(engagementId: string, engagementName: string, picked: File[], refused: (error: unknown) => void) {
      let items = uploadsOf(engagementId).items;
      for (const file of picked) {
        const problem = fileProblem(file);
        // The same file again after a failure keeps its id, so it cannot be stored twice.
        const before = items.find(
          (i) => i.state === "failed" && !i.refused && i.name === file.name && i.size === file.size && i.modified === file.lastModified
        );
        const item: UploadItem = {
          id: before?.id ?? newId(), name: file.name, size: file.size, modified: file.lastModified, file,
          state: problem ? "failed" : "waiting", problem, refused: problem !== null,
        };
        items = before ? items.map((i) => (i === before ? item : i)) : [...items, item];
      }
      patchUploads(engagementId, { engagementName, items, done: "idle" });
      void run(engagementId, refused);
    },
    retryUploads(engagementId: string, refused: (error: unknown) => void) {
      const items = uploadsOf(engagementId).items.map((i): UploadItem =>
        i.state === "failed" && !i.refused && i.file ? { ...i, state: "waiting", problem: null } : i
      );
      patchUploads(engagementId, { items, done: "idle" });
      void run(engagementId, refused);
    },
    async finish(engagementId: string, refused: (error: unknown) => void) {
      if (uploadsOf(engagementId).done === "sending") return;
      patchUploads(engagementId, { done: "sending" });
      try {
        if (!(await sameWriter())) return;
        const answer = await markDone(engagementId);
        patchUploads(engagementId, { done: "sent", doneAt: answer.doneAt });
      } catch (error) {
        patchUploads(engagementId, { done: "failed" });
        refused(error);
      }
    },
  };
}

export type PortalStore = ReturnType<typeof createStore>;
