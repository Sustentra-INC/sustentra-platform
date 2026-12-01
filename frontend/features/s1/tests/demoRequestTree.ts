// The demo backend registers its routes from its index; load it before one of its modules.
import { demoApi } from "../demo-backend";
import { demoRequestTree, setDemoRequestLayout, setDemoRequests } from "../demo-backend/requestsTree";
import { demoReplyFileUrl, demoThread, setDemoReplies } from "../demo-backend/requestThreads";
import type { RequestThreadApi, RequestTreeApi } from "../components/EvidenceRequests";
import type { FiledAnswer, PlacementSuggestions, Reply, ThreadResponse } from "../api/requestThreads";
import type { DeletedCategory, RequestTreeResponse } from "../api/requestTree";
import type { RequestTab } from "../requests/requestTree";
import type { RequestThreads } from "../requests/threads";
import type { Ask } from "../types/requests";

/** The Requests tree answered by the demo backend's routes (as staging answers them), over what a test holds. */
export function demoTreeApi(read: () => { asks: Ask[]; threads?: RequestThreads }, engagementId = "ENG-CASCADE-2025") {
  const base = `/engagements/${engagementId}`;
  const calls: { path: string; body?: unknown }[] = [];
  const sync = () => {
    const { asks, threads } = read();
    setDemoRequests(asks, threads ?? {});
  };
  const call = <T>(path: string, options?: { method: "POST" | "PATCH" | "DELETE"; body?: unknown }) => {
    sync();
    calls.push({ path, ...(options?.body !== undefined ? { body: options.body } : {}) });
    return demoApi<T>(path, options);
  };
  const api: RequestTreeApi = {
    load: (tab: RequestTab) => call<RequestTreeResponse>(`${base}/requests/tree?tab=${tab}`),
    createCategory: (tab, parentKey, label) => call(`${base}/request-categories`, { method: "POST", body: { tab, parentKey, label } }),
    renameCategory: (key, label) => call(`${base}/request-categories/${key}`, { method: "PATCH", body: { label } }),
    deleteCategory: (key) => call<DeletedCategory>(`${base}/request-categories/${key}`, { method: "DELETE" }),
    move: (askId, category) => call(`${base}/requests/${askId}/category`, { method: "POST", body: { category } }),
    loadNow: (tab: RequestTab) => {
      sync();
      return demoRequestTree(engagementId, tab);
    },
  };
  return { api, calls, reset: () => setDemoRequestLayout(null) };
}

/** A request's thread answered by the demo backend's routes (the seeded client reply with its PDF to start). */
export function demoThreadApi(engagementId = "ENG-CASCADE-2025") {
  const one = (askId: string) => `/engagements/${engagementId}/requests/${askId}`;
  const posts: { askId: string; body: string; files: string[]; key: string }[] = [];
  /** Save to and Replace calls, as sent (path and body). */
  const filed: { path: string; body: unknown }[] = [];
  const file = (askId: string, replyId: string, fileId: string) => `${one(askId)}/replies/${replyId}/files/${fileId}`;
  const post = (path: string, body: unknown) => {
    filed.push({ path, body });
    return demoApi<FiledAnswer>(path, { method: "POST", body });
  };
  const api: RequestThreadApi = {
    load: (askId) => demoApi<ThreadResponse>(`${one(askId)}/thread`),
    reply: (askId, body, files, key) => {
      posts.push({ askId, body, files: files.map((f) => f.name), key });
      const form = new FormData();
      form.append("body", body);
      for (const f of files) form.append("files", f, f.name);
      return demoApi<Reply>(`${one(askId)}/replies`, { method: "POST", body: form, headers: { "Idempotency-Key": key } });
    },
    deleteReply: (askId, replyId) => demoApi<Reply>(`${one(askId)}/replies/${replyId}`, { method: "DELETE" }),
    fileUrl: (_ask, _reply, fileId) => demoReplyFileUrl(fileId),
    loadNow: (askId) => demoThread(engagementId, askId),
    preview: (askId, replyId, fileId) => demoApi<Blob>(`${file(askId, replyId, fileId)}/preview`),
    suggestions: (askId, replyId, fileId) => demoApi<PlacementSuggestions>(`${file(askId, replyId, fileId)}/placement-suggestions`),
    save: (askId, replyId, fileId, folderKey, label) => post(`${file(askId, replyId, fileId)}/save`, { folder_key: folderKey, new_folder_label: label }),
    replace: (askId, replyId, fileId, documentId) => post(`${file(askId, replyId, fileId)}/replace`, { document_id: documentId }),
  };
  return { api, posts, filed };
}

/** The demo's replies back to the seeded client reply. */
export const resetDemoReplies = () => setDemoReplies(null);
