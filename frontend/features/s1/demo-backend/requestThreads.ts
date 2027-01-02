/**
 * Request threads in the demo, answered as staging answers them (requests.md, "Threads and replies"): the thread,
 * posting a reply (multipart, with an Idempotency-Key), deleting my reply (a tombstone), a reply file's download,
 * creating a request with files (DA-2: its opening message), and closing and reopening a request. The demo keeps the replies here and saves them with the rest of its state; a reply's files are
 * kept in the browser (requests/threadFiles.ts). The seeded client reply with its PDF is the starting point.
 */
import { ApiError } from "../../../lib/api";
import type { CreateRequestBody } from "../api/requests";
import type { FiledAnswer, PlacedFile, PlacementSuggestions, Reply, ReplyFile, ThreadResponse } from "../api/requestThreads";
import type { EvidenceFolderSetting } from "../api/evidenceTree";
import { matchScore, replaceCandidates, saveTargets, suggestFolder, suggestReplacement } from "../requests/fileTargets";
import { ATTACH_MAX_BYTES, ATTACH_TYPES } from "../requests/threads";
import { fileBlob, keepFile, pdfPageCount } from "../requests/threadFiles";
import { buildTree } from "./evidenceTree";
import { engagementNow } from "./linesModel";
import { demoArrivalsDismissedAt, demoArrivalsOpened, saveDemoDecision, setDemoArrivalsDismissedAt, setDemoArrivalsOpened, setDemoEngagement, setDemoFromRequests } from "./state";
import { REQUEST_TYPES, type Ask } from "../types/requests";
import { DEMO_ACTOR } from "./methodologyData";
import { demoAsks, demoRequestNodePath, demoTreeRequest } from "./requestsTree";
import type { DemoRoute } from "./types";

/** Who the demo is signed in as: the author of the team's replies. */
export const DEMO_USER_ID = "demo-user-mosei";

export const SEED_FILE: ReplyFile = { id: "FILE-SEED-1", name: "modesto_electricity_aug_2025.pdf", type: "application/pdf", size: 2979, pageCount: 2 };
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
/** Creates with files, by Idempotency-Key: the request and its opening message, answered again on a repeat. */
const createdByKey = new Map<string, Ask & { openingReply: Reply }>();

/** What became of each reply file saved or used to replace a document (the file is placed once). */
interface Placed {
  call: string;
  answer: FiledAnswer;
  /** When and by whom (the tree's `fromRequest`); absent on a copy saved before S-08. */
  at?: string;
  by?: string;
  /** Replace: the name of the document it took the place of. */
  replacedName?: string;
}
let placed: Record<string, Placed> = {};

/** The placed files as the tree and the arrivals read them (`fromRequest`), by document id. */
function publishPlaced(): void {
  const out = new Map<string, Parameters<typeof setDemoFromRequests>[0] extends Map<string, infer V> ? V : never>();
  for (const [id, p] of Object.entries(placed)) {
    const [askId, replyId, fileId] = id.split("|");
    const file = repliesOf(askId).find((r) => r.id === replyId)?.files.find((f) => f.id === fileId);
    out.set(p.answer.document_id, {
      by: p.by ?? DEMO_ACTOR.name, at: p.at ?? new Date(0).toISOString(), action: p.answer.action, askId, replyId, fileId,
      replacedDocumentId: p.answer.replaced_document_id ?? null,
      listedUntilOpened: true,
      fileName: p.answer.document.file_name ?? file?.name ?? p.answer.document_id, folderPath: p.answer.folder_path, byUserId: DEMO_USER_ID,
    });
  }
  setDemoFromRequests(out);
}

/** The demo's replies, placed files and banner dismissal, for the demo's saved state; read back once on start. */
export function demoRepliesSnapshot(): { replies: Record<string, Reply[]>; placed: Record<string, Placed>; arrivalsDismissedAt: string | null; arrivalsOpened: string[] } {
  return { replies, placed, arrivalsDismissedAt: demoArrivalsDismissedAt(), arrivalsOpened: demoArrivalsOpened() };
}

export function setDemoReplies(saved: unknown): void {
  const s = saved as { replies?: unknown; placed?: unknown } | null;
  const list = s && typeof s === "object" && "replies" in s ? s.replies : null;
  const ok = list && typeof list === "object" && Object.values(list as object).every((l) => Array.isArray(l));
  replies = ok ? { ...(list as Record<string, Reply[]>) } : seed();
  placed = ok && s?.placed && typeof s.placed === "object" ? { ...(s.placed as Record<string, Placed>) } : {};
  const dismissed = ok ? (s as { arrivalsDismissedAt?: unknown }).arrivalsDismissedAt : null;
  setDemoArrivalsDismissedAt(typeof dismissed === "string" ? dismissed : null);
  const opened = ok ? (s as { arrivalsOpened?: unknown }).arrivalsOpened : null;
  setDemoArrivalsOpened(Array.isArray(opened) ? (opened as string[]) : []);
  publishPlaced();
}

/** One request's thread, as the route answers it (synchronous: the demo's screens draw it at once). */
export function demoThread(engagementId: string, askId: string): ThreadResponse {
  askOf(askId);
  const replies = repliesOf(askId).map((r) => ({
    ...r,
    files: r.files.map((f) => {
      const p = placed[`${askId}|${r.id}|${f.id}`];
      return p ? { ...f, placed: placedFileOf(p) } : f;
    }),
  }));
  return { ask: demoTreeRequest(engagementId, askId)!, replies };
}

function placedFileOf(p: Placed): PlacedFile {
  return {
    action: p.answer.action, documentId: p.answer.document_id, at: p.at ?? new Date(0).toISOString(), by: p.by ?? DEMO_ACTOR.name,
    folderPath: p.answer.folder_path, replacedName: p.replacedName ?? null,
    replacedDocumentId: p.answer.replaced_document_id ?? null, setAside: p.answer.old_accepted_values_set_aside ?? 0,
  };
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
    // A key belongs to its route: one used to create a request can't post a reply.
    if (createdByKey.has(key)) refuse(409, "idempotency_key_reused");
  }
  if (ask.state === "not_yet_sent") refuse(409, "request_not_sent");
  const body = String(form.get("body") ?? "").trim();
  const files = form.getAll("files").filter((f): f is File => f instanceof File);
  if (Array.from(body).length > 10000) refuse(422, "invalid_body");
  if (files.length > 10) refuse(422, "too_many_files");
  if (!body && !files.length) refuse(422, "empty_reply");
  checkFiles(files);
  const kept = await keepFiles(files);
  const reply: Reply = {
    id: newId("MSG"), askId, authorUserId: DEMO_USER_ID, authorName: DEMO_ACTOR.name, authorKind: "team", ...(form.get("clientResponse") === "true" ? { clientResponse: true } : {}),
    body, createdAt: new Date().toISOString(), editedAt: null, deleted: false, deletedAt: null, files: kept,
  };
  replies = { ...replies, [askId]: [...repliesOf(askId), reply] };
  if (key) byKey.set(key, reply);
  void engagementId;
  return reply;
}

/** A reply's (or a new request's) files, checked as the server checks them: a name with an extension, a type it takes, not
 *  empty, at most 25 MB each. */
function checkFiles(files: File[]): void {
  for (const f of files) {
    const ext = f.name.includes(".") ? f.name.split(".").pop()!.toLowerCase() : "";
    if (!ext) refuse(422, "invalid_file_name");
    if (!(ext in ATTACH_TYPES)) refuse(415, "unsupported_type");
    if (f.size === 0) refuse(422, "empty_file");
    if (f.size > ATTACH_MAX_BYTES) refuse(413, "file_too_large");
  }
}

/** Keeps the files in the browser (the demo's byte store) and describes them as the server does. */
async function keepFiles(files: File[]): Promise<ReplyFile[]> {
  const kept: ReplyFile[] = [];
  for (const f of files) {
    const id = newId("FILE");
    await keepFile(id, f, true);
    const ext = f.name.split(".").pop()!.toLowerCase();
    // The server counts a PDF's pages (an image is one page).
    const pageCount = ext === "pdf" ? await pdfPageCount(f) : ext === "csv" || ext.startsWith("xls") ? null : 1;
    kept.push({ id, name: f.name, type: f.type || ATTACH_TYPES[ext], size: f.size, pageCount });
  }
  return kept;
}

/** The whole create body's limit: the 25 MB file limit plus 1 MB for the multipart envelope, over all files. */
const CREATE_BODY_MAX = ATTACH_MAX_BYTES + 1024 * 1024;
const ID = /^[A-Za-z0-9:._-]{1,200}$/;

const invalid = (field: string, msg: string): never => {
  const detail = [{ loc: ["body", field], msg, type: "value_error" }];
  throw new ApiError(422, msg, { detail }, null);
};

/**
 * POST …/requests with files (DA-2), as staging answers it: `payload` (the JSON body) and 0-10 `files`, an optional
 * Idempotency-Key. The files become the request's opening message; the answer is the request plus `openingReply`. The
 * same key again answers the same (200); a key used for another request, or for a reply, is refused. The request
 * itself is the demo store's to keep (the app adds it under the id answered here).
 */
async function create(engagementId: string, form: FormData, key: string | null): Promise<Ask & { openingReply?: Reply }> {
  void engagementId;
  for (const [name, value] of form.entries()) {
    if (name !== "payload" && name !== "files") refuse(422, "unknown_form_field");
    if (name === "files" && !(value instanceof File)) refuse(422, "invalid_files");
  }
  const raw = form.get("payload");
  if (typeof raw !== "string") refuse(422, "payload_required");
  let payload: CreateRequestBody;
  try {
    payload = JSON.parse(raw as string) as CreateRequestBody;
  } catch {
    return invalid("payload", "The payload is not JSON.");
  }
  if (key !== null && !/^[A-Za-z0-9._:-]{1,128}$/.test(key)) refuse(422, "invalid_idempotency_key");
  // A browser's empty file input is no file.
  const files = form.getAll("files").filter((f): f is File => f instanceof File && !(f.name === "" && f.size === 0));
  const row = payload.source?.origin === "methodology_row" ? (payload.source.fieldKey ?? null) : null;
  if (key) {
    // The same submit again: the same request and opening message, nothing new. For a Methodology row, the same row.
    const seen = createdByKey.get(key);
    if (seen) return (row ? seen.source.fieldKey === row : seen.id === payload.id) ? seen : refuse(409, "idempotency_key_reused");
    if (byKey.has(key)) refuse(409, "idempotency_key_reused");
  }
  const text = typeof payload.whatIsNeeded === "string" ? payload.whatIsNeeded.trim() : "";
  if (!text || Array.from(text).length > 2000) invalid("whatIsNeeded", "Write what is needed.");
  if (!REQUEST_TYPES.some((t) => t.value === payload.type)) invalid("type", "Not a request type.");
  if (!payload.source?.itemLabel?.trim()) invalid("itemLabel", "Name the item.");
  if (!row && (typeof payload.id !== "string" || !ID.test(payload.id))) invalid("id", "Not a request id.");
  if (!row && payload.id.startsWith("ASK-METH-")) refuse(422, "reserved_request_id");
  const held = demoAsks();
  if (row && files.length && held.some((a) => a.source.fieldKey === row && a.source.origin === "methodology_row" && (a.state === "not_yet_sent" || a.state === "requested"))) {
    refuse(409, "request_already_open");
  }
  if (!row && held.some((a) => a.id === payload.id)) throw new ApiError(409, "A request with this id already exists.", { detail: "A request with this id already exists." }, null);
  if (files.length > 10) refuse(422, "too_many_files");
  if (files.reduce((n, f) => n + f.size, 0) > CREATE_BODY_MAX) refuse(413, "file_too_large");
  checkFiles(files);
  // A Methodology row's request takes the server's id (the next free one).
  let id = payload.id;
  if (row) {
    id = `ASK-METH-${row}`;
    for (let n = 2; held.some((a) => a.id === id); n += 1) id = `ASK-METH-${row}-${n}`;
  }
  const at = new Date().toISOString();
  const ask: Ask = {
    id, type: payload.type, whatIsNeeded: text,
    source: { ...payload.source, itemLabel: payload.source.itemLabel.trim() },
    raisedByName: DEMO_ACTOR.name, raisedByLogin: DEMO_ACTOR.login, raisedAt: at,
    state: "not_yet_sent", requestNumber: null, lineNumber: null, linkedFromAskId: payload.linkedFromAskId ?? null,
    ...(payload.category ? { category: payload.category } : {}),
    resolution: null, withdrawReason: null,
    history: [{ kind: "raised", actorName: DEMO_ACTOR.name, actorLogin: DEMO_ACTOR.login, at }],
  };
  if (!files.length) return ask;
  const opening: Reply = {
    id: newId("MSG"), askId: id, authorUserId: DEMO_USER_ID, authorName: DEMO_ACTOR.name, authorKind: "team",
    body: "", createdAt: at, editedAt: null, deleted: false, deletedAt: null, files: await keepFiles(files), opening: true,
  };
  replies = { ...replies, [id]: [opening, ...repliesOf(id)] };
  const answer = { ...ask, openingReply: opening };
  if (key) createdByKey.set(key, answer);
  return answer;
}

/** The request's opening files are the team's, not something the client sent: they can't be placed. */
function refuseOpening(askId: string, replyId: string): void {
  if (repliesOf(askId).find((r) => r.id === replyId)?.opening) refuse(409, "opening_file_not_placeable");
}

const ONE = "^/engagements/(?<id>[^/]+)/requests/(?<ask>[^/]+)";
const FILE = `${ONE}/replies/(?<reply>[^/]+)/files/(?<file>[^/]+)`;

function fileOf(askId: string, replyId: string, fileId: string): ReplyFile {
  askOf(askId);
  const file = repliesOf(askId).find((r) => r.id === replyId && !r.deleted)?.files.find((f) => f.id === fileId);
  if (!file) refuse(404, "file_not_found");
  return file!;
}

async function blobOf(file: ReplyFile): Promise<Blob> {
  const blob = await fileBlob({ id: file.id, name: file.name, type: file.type, size: file.size, url: demoReplyFileUrl(file.id) });
  if (!blob) refuse(404, "file_missing");
  return new Blob([blob!], { type: file.type });
}

const refusePlaced = (answer: FiledAnswer): never => {
  throw new ApiError(409, "already_placed", { detail: "already_placed", action: answer.action, document_id: answer.document_id }, null);
};

/** "Saved to … by …": a system line the server adds to the thread (not a reply, not counted). */
function systemLine(askId: string, text: string): void {
  const line: Reply = {
    id: newId("SYS"), askId, authorUserId: null, authorName: null, authorKind: "system", body: text,
    createdAt: new Date().toISOString(), editedAt: null, deleted: false, deletedAt: null, files: [],
  };
  replies = { ...replies, [askId]: [...repliesOf(askId), line] };
}

/**
 * Where a reply's file could go, as staging answers it: every folder (lines, General folders, Summary documents and
 * its folders), the suggested one from where the request sits and what the file's name says, and the documents it
 * could replace (closest first). The demo's suggestion is structural: Sustentra's AI reads nothing here (ai_used
 * false).
 */
function suggestions(engagementId: string, askId: string, replyId: string, fileId: string): PlacementSuggestions {
  const ask = askOf(askId);
  const file = fileOf(askId, replyId, fileId);
  const tree = buildTree(null);
  const targets = saveTargets(tree).filter((t) => t.key !== "supporting:unassigned");
  const blockFolders = (engagementNow().evidenceFolders ?? []).map((f) => ({ key: `folder:${f.id}`, path: ["Summary documents and workbook", f.name] }));
  const node = demoRequestNodePath(engagementId, askId);
  const folder = suggestFolder(targets, node, node.path.slice(-2).join(" › "), ask.whatIsNeeded, file.name);
  const candidates = replaceCandidates(tree);
  const pick = suggestReplacement(candidates, ask.source.documentId ?? null, file.name);
  const choice = (c: (typeof candidates)[number]) => ({
    document_id: c.documentId, file_name: c.fileName, facility: c.facility, period: c.period,
    folder: saveTargets(tree).find((t) => t.key === c.target)?.path ?? [c.where],
  });
  return {
    folder: folder ? { key: folder.target.key, path: folder.target.path, reason: folder.reason } : null,
    folders: [...targets.map((t) => ({ key: t.key, path: t.path })), ...blockFolders],
    replace: pick ? { ...choice(pick.doc), accepted_values: pick.doc.accepted, reason: pick.reason } : null,
    documents: [...candidates].sort((a, b) => matchScore(b, file.name) - matchScore(a, file.name)).slice(0, 50).map(choice),
    ai_used: false,
    ai_pending: false,
  };
}

export const requestThreadRoutes: DemoRoute[] = [
  {
    method: "POST",
    path: /^\/engagements\/(?<id>[^/]+)\/requests$/,
    handle: ({ params, body, headers }) => {
      if (body instanceof FormData) return create(params.id, body, headers.get("Idempotency-Key"));
      const form = new FormData();
      form.append("payload", JSON.stringify(body ?? {}));
      return create(params.id, form, null);
    },
  },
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
      // The opening message stays with the request (withdraw the request instead).
      if (reply!.opening) refuse(409, "opening_files_locked");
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
    method: "GET",
    path: new RegExp(`${FILE}/preview$`),
    handle: async ({ params }) => {
      const file = fileOf(params.ask, params.reply, params.file);
      if (!/^(application\/pdf|image\/png|image\/jpeg)$/.test(file.type)) refuse(415, "preview_not_available");
      return blobOf(file);
    },
  },
  {
    method: "GET",
    path: new RegExp(`${FILE}/pages/(?<n>[^/]+)/image$`),
    handle: async ({ params }) => {
      const file = fileOf(params.ask, params.reply, params.file);
      const n = Number(params.n);
      if (!Number.isInteger(n) || n < 1 || n > (file.pageCount ?? 1)) refuse(404, "page_not_found");
      // The demo draws no page pictures of a PDF; an image is its own page 1.
      if (file.type === "application/pdf") refuse(422, "page_unrenderable");
      return blobOf(file);
    },
  },
  {
    method: "GET",
    path: new RegExp(`${FILE}/placement-suggestions$`),
    handle: ({ params }) => {
      refuseOpening(params.ask, params.reply);
      return suggestions(params.id, params.ask, params.reply, params.file);
    },
  },
  {
    method: "POST",
    path: new RegExp(`${FILE}/save$`),
    handle: ({ params, body }) => {
      const { folder_key, new_folder_label = null } = (body ?? {}) as { folder_key?: string; new_folder_label?: string | null };
      const file = fileOf(params.ask, params.reply, params.file);
      refuseOpening(params.ask, params.reply);
      const id = `${params.ask}|${params.reply}|${params.file}`;
      const call = JSON.stringify({ kind: "save", folder_key, new_folder_label });
      const before = placed[id];
      if (before) return before.call === call ? { ...before.answer, already_saved: true } : refusePlaced(before.answer);
      const folders = suggestions(params.id, params.ask, params.reply, params.file).folders;
      const folder = folders.find((f) => f.key === folder_key);
      if (!folder) refuse(422, "invalid_folder");
      if (new_folder_label && folder_key !== "block:summary") refuse(422, "new_folder_not_allowed");
      if (file.size === 0) refuse(422, "empty_file");
      let created: EvidenceFolderSetting | null = null;
      let path = folder!.path;
      if (new_folder_label) {
        const name = new_folder_label.trim();
        if (!name || name.length > 80) refuse(422, "invalid_folder_label");
        const existing = engagementNow().evidenceFolders ?? [];
        if (existing.length >= 50) refuse(422, "too_many_folders");
        if (existing.some((f) => f.name.toLowerCase() === name.toLowerCase())) refuse(409, "folder_exists");
        created = { id: `fld-req${Date.now().toString(36)}`, name, created_by: DEMO_ACTOR.login, created_at: new Date().toISOString() };
        setDemoEngagement({ ...engagementNow(), evidenceFolders: [...existing, created] });
        path = [...folder!.path, name];
      }
      const documentId = newId("DOC-REQ");
      const folderId = created?.id ?? (folder_key!.startsWith("folder:") ? folder_key!.slice("folder:".length) : null);
      if (folderId) saveDemoDecision({ documentId, folderId } as Parameters<typeof saveDemoDecision>[0]);
      const answer: FiledAnswer = {
        document_id: documentId, document: { document_id: documentId, file_name: file.name, processing_run: null },
        already_saved: false, action: "saved", folder_key: folder_key!, folder_path: path,
        ...(created ? { created_folder: { id: created.id, name: created.name } } : {}),
      };
      placed = { ...placed, [id]: { call, answer, at: new Date().toISOString(), by: DEMO_ACTOR.name } };
      publishPlaced();
      systemLine(params.ask, `Saved to ${path.join(" › ")} by ${DEMO_ACTOR.name}`);
      return answer;
    },
  },
  {
    method: "POST",
    path: new RegExp(`${FILE}/replace$`),
    handle: ({ params, body }) => {
      const documentIdOld = (body as { document_id?: string } | null)?.document_id;
      const file = fileOf(params.ask, params.reply, params.file);
      refuseOpening(params.ask, params.reply);
      const id = `${params.ask}|${params.reply}|${params.file}`;
      const call = JSON.stringify({ kind: "replace", documentIdOld });
      const before = placed[id];
      if (before) return before.call === call ? { ...before.answer, already_saved: true } : refusePlaced(before.answer);
      const tree = buildTree(null);
      const aside = tree.set_aside.find((d) => d.document_id === documentIdOld);
      if (aside) refuse(409, /^superseded/i.test(aside.reason ?? "") ? "already_superseded" : "document_set_aside");
      const old = replaceCandidates(tree).find((c) => c.documentId === documentIdOld);
      if (!old) refuse(404, "document_not_found");
      // A reply's file is supporting evidence: it takes the place of a supporting document only.
      if (old!.target === "block:summary") refuse(409, "kind_mismatch");
      const documentId = newId("DOC-REQ");
      const path = saveTargets(tree).find((t) => t.key === old!.target)?.path ?? [old!.where];
      const answer: FiledAnswer = {
        document_id: documentId, document: { document_id: documentId, file_name: file.name, processing_run: null },
        already_saved: false, action: "replaced", folder_key: old!.target, folder_path: path,
        replaced_document_id: old!.documentId, old_accepted_values_set_aside: old!.accepted,
      };
      placed = { ...placed, [id]: { call, answer, at: new Date().toISOString(), by: DEMO_ACTOR.name, replacedName: old!.fileName } };
      publishPlaced();
      systemLine(params.ask, `Replaced ${old!.fileName} by ${DEMO_ACTOR.name}`);
      return answer;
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
  {
    // Reopen (requests.md): closed or withdrawn, back to what it was. The same 409 sentences as the server; the demo
    // sends no notifications.
    method: "POST",
    path: new RegExp(`${ONE}/reopen$`),
    handle: ({ params }) => {
      const ask = askOf(params.ask);
      if (ask.state !== "resolved" && ask.state !== "withdrawn") {
        const name = ask.requestNumber ? `Request ${ask.requestNumber}` : `The request for '${ask.source.itemLabel}'`;
        const sentence = ask.state === "requested" ? `${name} is already open.` : `${name} hasn't been sent yet, so there is nothing to reopen.`;
        throw new ApiError(409, sentence, { detail: sentence }, null);
      }
      const at = new Date().toISOString();
      const reopened: Ask = {
        ...ask,
        state: ask.state === "resolved" || ask.history.some((h) => h.kind === "sent") ? "requested" : "not_yet_sent",
        resolution: null,
        withdrawReason: null,
        history: [...ask.history, { kind: "reopened", actorName: DEMO_ACTOR.name, actorLogin: DEMO_ACTOR.login, actorUserId: DEMO_USER_ID, at }],
      };
      return reopened;
    },
  },
];
