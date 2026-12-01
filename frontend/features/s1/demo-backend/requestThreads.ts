/**
 * Request threads in the demo, answered as staging answers them (requests.md, "Threads and replies"): the thread,
 * posting a reply (multipart, with an Idempotency-Key), deleting my reply (a tombstone), a reply file's download, and
 * closing a request. The demo keeps the replies here and saves them with the rest of its state; a reply's files are
 * kept in the browser (requests/threadFiles.ts). The seeded client reply with its PDF is the starting point.
 */
import { ApiError } from "../../../lib/api";
import type { Reply, ReplyFile, ThreadResponse } from "../api/requestThreads";
import { ATTACH_MAX_BYTES, ATTACH_TYPES } from "../requests/threads";
import { fileBlob, keepFile } from "../requests/threadFiles";
import type { Ask } from "../types/requests";
import { DEMO_ACTOR } from "./methodologyData";
import { demoAsks, demoTreeRequest } from "./requestsTree";
import type { DemoRoute } from "./types";

/** Who the demo is signed in as: the author of the team's replies. */
export const DEMO_USER_ID = "demo-user-mosei";

export const SEED_FILE: ReplyFile = { id: "FILE-SEED-1", name: "modesto_electricity_aug_2025.pdf", type: "application/pdf", size: 2979, pageCount: 1 };
/** Files the demo serves from a fixed address (the seeded one); the others are kept in the browser by their id. */
const FILE_URLS: Record<string, string> = { [SEED_FILE.id]: "/demo/requests/modesto_electricity_aug_2025.pdf" };

const seed = (): Record<string, Reply[]> => ({
  "ASK-SEED-1": [
    {
      id: "MSG-SEED-1", askId: "ASK-SEED-1", authorUserId: "demo-client-dana", authorName: "Dana Whitfield", authorKind: "client",
      body: "The scan came off our old office printer. Here is the portal copy of the August electricity bill for Modesto Bottling.",
      createdAt: "2025-09-16T15:40:00.000Z", editedAt: null, deleted: false, deletedAt: null, files: [SEED_FILE],
    },
  ],
});

let replies: Record<string, Reply[]> = seed();
const byKey = new Map<string, Reply>();

/** The demo's replies, for the demo's saved state; a saved copy is read back once on start. */
export function demoRepliesSnapshot(): Record<string, Reply[]> {
  return replies;
}

export function setDemoReplies(saved: unknown): void {
  const ok = saved && typeof saved === "object" && Object.values(saved as object).every((list) => Array.isArray(list));
  replies = ok ? { ...(saved as Record<string, Reply[]>) } : seed();
}

/** One request's thread, as the route answers it (synchronous: the demo's screens draw it at once). */
export function demoThread(engagementId: string, askId: string): ThreadResponse {
  askOf(askId);
  return { ask: demoTreeRequest(engagementId, askId)!, replies: repliesOf(askId) };
}

/** A request's replies, oldest first (deleted ones as tombstones). */
export function repliesOf(askId: string): Reply[] {
  return replies[askId] ?? [];
}

/** Where the demo serves a reply file from: a fixed address, or null (kept in the browser by its id). */
export function demoReplyFileUrl(fileId: string): string | null {
  return FILE_URLS[fileId] ?? null;
}

const refuse = (status: number, code: string): never => {
  throw new ApiError(status, code, { detail: code }, null);
};

function askOf(askId: string): Ask {
  const ask = demoAsks().find((a) => a.id === askId);
  if (!ask) refuse(404, "request_not_found");
  return ask!;
}

const newId = (prefix: string) => `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

async function post(engagementId: string, askId: string, form: FormData, key: string | null): Promise<Reply> {
  const ask = askOf(askId);
  if (key) {
    if (!/^[A-Za-z0-9._:-]{1,128}$/.test(key)) refuse(422, "invalid_idempotency_key");
    const seen = byKey.get(key);
    if (seen) return seen.askId === askId ? seen : refuse(409, "idempotency_key_reused");
  }
  if (ask.state === "not_yet_sent") refuse(409, "request_not_sent");
  const body = String(form.get("body") ?? "").trim();
  const files = form.getAll("files").filter((f): f is File => f instanceof File);
  if (Array.from(body).length > 10000) refuse(422, "invalid_body");
  if (files.length > 10) refuse(422, "too_many_files");
  if (!body && !files.length) refuse(422, "empty_reply");
  for (const f of files) {
    const ext = f.name.includes(".") ? f.name.split(".").pop()!.toLowerCase() : "";
    if (!ext) refuse(422, "invalid_file_name");
    if (!(ext in ATTACH_TYPES)) refuse(415, "unsupported_type");
    if (f.size === 0) refuse(422, "empty_file");
    if (f.size > ATTACH_MAX_BYTES) refuse(413, "file_too_large");
  }
  const kept: ReplyFile[] = [];
  for (const f of files) {
    const id = newId("FILE");
    await keepFile(id, f, true);
    kept.push({ id, name: f.name, type: f.type || ATTACH_TYPES[f.name.split(".").pop()!.toLowerCase()], size: f.size, pageCount: null });
  }
  const reply: Reply = {
    id: newId("MSG"), askId, authorUserId: DEMO_USER_ID, authorName: DEMO_ACTOR.name, authorKind: "team",
    body, createdAt: new Date().toISOString(), editedAt: null, deleted: false, deletedAt: null, files: kept,
  };
  replies = { ...replies, [askId]: [...repliesOf(askId), reply] };
  if (key) byKey.set(key, reply);
  void engagementId;
  return reply;
}

const ONE = "^/engagements/(?<id>[^/]+)/requests/(?<ask>[^/]+)";

export const requestThreadRoutes: DemoRoute[] = [
  {
    method: "GET",
    path: new RegExp(`${ONE}/thread$`),
    handle: ({ params }): ThreadResponse => demoThread(params.id, params.ask),
  },
  {
    method: "POST",
    path: new RegExp(`${ONE}/replies$`),
    handle: ({ params, body, headers }) => post(params.id, params.ask, body instanceof FormData ? body : new FormData(), headers.get("Idempotency-Key")),
  },
  {
    method: "DELETE",
    path: new RegExp(`${ONE}/replies/(?<reply>[^/]+)$`),
    handle: ({ params }) => {
      askOf(params.ask);
      const reply = repliesOf(params.ask).find((r) => r.id === params.reply);
      if (!reply) refuse(404, "reply_not_found");
      if (reply!.deleted) return reply;
      if (reply!.authorUserId !== DEMO_USER_ID) refuse(403, "not_author");
      const tombstone: Reply = { ...reply!, deleted: true, deletedAt: new Date().toISOString(), body: null, files: [] };
      replies = { ...replies, [params.ask]: repliesOf(params.ask).map((r) => (r.id === tombstone.id ? tombstone : r)) };
      return tombstone;
    },
  },
  {
    method: "GET",
    path: new RegExp(`${ONE}/replies/(?<reply>[^/]+)/files/(?<file>[^/]+)/download$`),
    handle: async ({ params }) => {
      const file = repliesOf(params.ask).find((r) => r.id === params.reply)?.files.find((f) => f.id === params.file);
      if (!file) refuse(404, "file_not_found");
      const blob = await fileBlob({ id: file!.id, name: file!.name, type: file!.type, size: file!.size, url: demoReplyFileUrl(file!.id) });
      if (!blob) refuse(404, "file_missing");
      return blob;
    },
  },
  {
    method: "POST",
    path: new RegExp(`${ONE}/resolve$`),
    handle: ({ params, body }) => {
      const ask = askOf(params.ask);
      const { link = null, note = null } = (body ?? {}) as { link?: string | null; note?: string | null };
      if ((link?.length ?? 0) > 2000 || (note?.length ?? 0) > 2000) throw new ApiError(422, "Link and note are at most 2000 characters.", { detail: "Link and note are at most 2000 characters." }, null);
      if (ask.state !== "requested") {
        const why = ask.state === "not_yet_sent" ? "it hasn't been sent yet" : "it is already closed";
        const sentence = `"${ask.source.itemLabel}" can't be closed: ${why}.`;
        throw new ApiError(409, sentence, { detail: sentence }, null);
      }
      return { ...ask, state: "resolved", resolution: { at: new Date().toISOString(), by: DEMO_ACTOR.name, link: link || null, note: note || null } };
    },
  },
];
