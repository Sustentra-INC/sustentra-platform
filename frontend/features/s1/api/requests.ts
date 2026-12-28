import { api, ApiError } from "../../../lib/api";
import type { Reply } from "./requestThreads";
import type { AskDraft } from "../requests/requestsStore";
import type { Ask, AskOrigin, RequestType } from "../types/requests";
import { workpaperKey } from "./workpaper";
import type { WorkpaperItem } from "./workpaper";

/**
 * Evidence requests change only through these actions (MVP-86): create, edit, send,
 * resolve and withdraw. The server checks the request's state, numbers sent requests
 * and records the signed-in user as the person who acted, so none of these bodies
 * carries a name, a login, a state, a number or a history.
 */

export type RequestAction = "create" | "edit" | "send" | "resolve" | "reopen" | "withdraw" | "follow_up" | "people";

/** A failed request action. `status` is null when no answer came back. */
export class RequestActionError extends Error {
  constructor(message: string, readonly status: number | null) {
    super(message);
    this.name = "RequestActionError";
  }
}

export interface CreateRequestBody {
  id: string;
  type: RequestType;
  whatIsNeeded: string;
  source: {
    origin: AskOrigin;
    documentId: string | null;
    fieldKey: string | null;
    itemLabel: string;
    facilityName: string | null;
    period: string | null;
    sourcePage: number | null;
    arrival: string | null;
    /** `calculation_line` only; the server refuses it on any other origin. */
    lineKey?: string;
  };
  linkedFromAskId: string | null;
  /** A tree node key; left out for the request's default node. */
  category?: string;
  /** Setup client contact ids, at most 50; they are told when it is sent. */
  client_contacts?: string[];
}

/** One request's email in the send answer (requests.md, R-5): `queued` is true only when an email was handed to the sender. */
export interface EmailResult {
  ask_id: string;
  queued: boolean;
  /** null, or why not: no_recipients, no_address, no_portal_access. */
  reason: string | null;
  recipients: {
    contact_id: string | null;
    name: string;
    kind: "message" | "notice";
    status: "queued" | "no_address";
    portal_access: boolean;
  }[];
}

export interface SentRequest {
  requestNumber: number;
  sentAt: string;
  askIds: string[];
  asks: Ask[];
  /** Emails handed to the sender for the whole send; 0 means nothing went out. Absent on the demo. */
  emails_queued?: number;
  email_results?: EmailResult[];
  unreached_ask_ids?: string[];
  warning?: string | null;
}

/** The message as the sender edited it. The recipients are Setup client contacts, by id. */
export interface SendMessage {
  subject: string;
  body: string;
  recipients: { contactId: string }[];
}

// The server's limits (api/requests.py). It forbids extra fields and refuses longer text.
const LABEL_MAX = 300;
const SHORT_MAX = 300;
const REF_MAX = 500;
const UNNAMED_ITEM = "Unnamed item";

/** The first `max` characters, counted as the server counts them (code points). */
function cut(text: string, max: number): string {
  const chars = Array.from(text);
  return chars.length > max ? chars.slice(0, max).join("") : text;
}

function itemLabel(raw: string): string {
  const label = raw.trim();
  if (!label) return UNNAMED_ITEM;
  const chars = Array.from(label);
  return chars.length > LABEL_MAX ? `${chars.slice(0, LABEL_MAX - 1).join("")}…` : label;
}

function shortText(raw: string | null | undefined): string | null {
  const text = (raw ?? "").trim();
  return text ? cut(text, SHORT_MAX) : null;
}

function reference(raw: string | null | undefined): string | null {
  return raw && Array.from(raw).length <= REF_MAX ? raw : null;
}

/** The create body for a draft: only what a person writes. The draft's raisedByName and
 *  raisedByLogin stay on the browser; the server takes the actor from the session. */
export function requestBodyFromDraft(id: string, draft: AskDraft): CreateRequestBody {
  const page = draft.sourcePage;
  return {
    id,
    type: draft.type,
    whatIsNeeded: draft.whatIsNeeded.trim(),
    source: {
      origin: draft.origin ?? "workspace_document",
      documentId: reference(draft.documentId),
      fieldKey: reference(draft.fieldKey),
      itemLabel: itemLabel(draft.itemLabel),
      facilityName: shortText(draft.facilityName),
      period: shortText(draft.period),
      sourcePage: typeof page === "number" && Number.isFinite(page) && page >= 1 ? Math.floor(page) : null,
      arrival: shortText(draft.arrival),
      ...(draft.lineKey ? { lineKey: draft.lineKey } : {}),
    },
    linkedFromAskId: draft.linkedFromAskId ?? null,
    ...(draft.category ? { category: draft.category } : {}),
    ...(draft.clientContacts?.length ? { client_contacts: draft.clientContacts } : {}),
  };
}

const base = (engagementId: string) => `/engagements/${encodeURIComponent(engagementId)}`;
const one = (engagementId: string, askId: string) =>
  `${base(engagementId)}/requests/${encodeURIComponent(workpaperKey(askId))}`;

// Each action takes an optional `signal`, so a caller can stop waiting for an answer that never comes.

/** Raise a request (201). It starts not yet sent, raised by the signed-in user. */
export function createRequest(engagementId: string, body: CreateRequestBody, signal?: AbortSignal): Promise<Ask> {
  return api<Ask>(`${base(engagementId)}/requests`, { method: "POST", body, signal });
}

/** A request created with files (DA-2): the request, and its opening message as the thread lists it. */
export type CreatedWithFiles = Ask & { openingReply: Reply };

/**
 * Raise a request with its attachment(s) (DA-2): multipart, the JSON body as the `payload` part and each file as a
 * `files` part; the browser sets the Content-Type. One `idempotencyKey` per submit, the same on a retry of it: the
 * retry answers 200 with the same request and opening message.
 */
export function createRequestWithFiles(
  engagementId: string,
  body: CreateRequestBody,
  files: File[],
  idempotencyKey: string,
  signal?: AbortSignal
): Promise<CreatedWithFiles> {
  const form = new FormData();
  form.append("payload", JSON.stringify(body));
  for (const f of files) form.append("files", f, f.name);
  return api<CreatedWithFiles>(`${base(engagementId)}/requests`, {
    method: "POST",
    body: form,
    headers: { "Idempotency-Key": idempotencyKey },
    signal,
  });
}

/** Change a request's text while it is not yet sent. */
export function editRequest(
  engagementId: string,
  askId: string,
  whatIsNeeded: string,
  signal?: AbortSignal
): Promise<Ask> {
  return api<Ask>(one(engagementId, askId), { method: "PATCH", body: { whatIsNeeded }, signal });
}

/** Send requests together as one numbered request. `lineNumbers` lets several lines
 *  share a line number; it is left out when there is none. */
export function sendRequests(
  engagementId: string,
  askIds: string[],
  lineNumbers?: Record<string, number>,
  message?: SendMessage,
  signal?: AbortSignal
): Promise<SentRequest> {
  const body: { askIds: string[]; lineNumbers?: Record<string, number> } & Partial<SendMessage> = { askIds };
  if (lineNumbers && Object.keys(lineNumbers).length > 0) body.lineNumbers = lineNumbers;
  if (message) {
    body.subject = message.subject;
    body.body = message.body;
    body.recipients = message.recipients;
  }
  return api<SentRequest>(`${base(engagementId)}/requests/send`, { method: "POST", body, signal });
}

/** Close a request (requests.md): the body is optional. With a resolution, what answered it (`link`) and a `note` are
 *  sent, a blank one as null; without one, no body. */
export function resolveRequest(
  engagementId: string,
  askId: string,
  resolution?: { link?: string | null; note?: string | null },
  signal?: AbortSignal
): Promise<Ask> {
  if (!resolution) return api<Ask>(`${one(engagementId, askId)}/resolve`, { method: "POST", signal });
  return api<Ask>(`${one(engagementId, askId)}/resolve`, {
    method: "POST",
    body: { link: resolution.link || null, note: resolution.note || null },
    signal,
  });
}

/** Reopen a resolved request (POST .../reopen, no body): back to `requested`, `resolution` cleared. The listed status is
 *  the server's to work out (requests.md), so read the tree and thread again rather than computing it from this. */
export function reopenRequest(engagementId: string, askId: string, signal?: AbortSignal): Promise<Ask> {
  return api<Ask>(`${one(engagementId, askId)}/reopen`, { method: "POST", signal });
}

export function withdrawRequest(
  engagementId: string,
  askId: string,
  reason: string,
  signal?: AbortSignal
): Promise<Ask> {
  return api<Ask>(`${one(engagementId, askId)}/withdraw`, { method: "POST", body: { reason }, signal });
}

/** People to add to a request: team user ids and Setup client contact ids. Who is on it stays. */
export interface RequestPeople {
  assignees?: string[];
  client_contacts?: string[];
  /** The contacts the confirmation said would be emailed. */
  confirmed_contacts?: string[];
}

export interface PeopleAdded {
  ask: Ask;
  contacts_added: number;
  /** Of those added, how many were emailed (portal access, on a sent request). */
  contacts_emailed: number;
}

export function addRequestPeople(engagementId: string, askId: string, people: RequestPeople, signal?: AbortSignal): Promise<PeopleAdded> {
  return api<PeopleAdded>(`${one(engagementId, askId)}/people`, { method: "POST", body: people, signal });
}

/** A team reply that emails the request's client contacts again (the server's short default line). `contacts`: those the
 *  confirmation named; the server refuses when the request has others now. `notified`: those with portal access, who
 *  were emailed. At most one an hour per request that emails somebody. */
export function followUpRequest(engagementId: string, askId: string, contacts: string[], signal?: AbortSignal): Promise<{ reply: Reply; notified: number }> {
  return api<{ reply: Reply; notified: number }>(`${one(engagementId, askId)}/follow-up`, {
    method: "POST",
    body: { client_contacts: contacts },
    signal,
  });
}

/** The engagement's requests, as the server stores them. */
export async function loadAsks(engagementId: string, signal?: AbortSignal): Promise<Ask[]> {
  const { items } = await api<{ items: WorkpaperItem[] }>(`${base(engagementId)}/workpaper-items?kind=ask`, {
    signal,
  });
  return items.map((item) => item.payload as unknown as Ask);
}

// --- Messages ---------------------------------------------------------------------

/** What did not happen, for "Something went wrong on our side, so …". */
const NOUN: Record<RequestAction, string> = {
  create: "the request wasn't added",
  edit: "the text wasn't saved",
  send: "the requests weren't marked sent",
  resolve: "the request wasn't resolved",
  reopen: "the request wasn't reopened",
  withdraw: "the request wasn't withdrawn",
  follow_up: "the follow-up wasn't sent",
  people: "the people weren't added",
};

/** A follow-up or an add-people refused by its code (the server sends the bare code). */
const PEOPLE_CODE_TEXT: Record<string, string> = {
  no_client_contacts: "Add a client contact to this request first.",
  request_not_open: "This request is no longer open, so no follow-up was sent.",
  request_closed: "This request is closed, so nobody was added.",
  unknown_contact: "A contact isn't one of this engagement's client contacts.",
  not_a_member: "Someone chosen isn't on this engagement's team.",
  too_many_people: "That is too many people for one request.",
  contacts_changed: "Who is on this request has changed, so nothing was sent. Check the list and try again.",
};

function followUpTooSoon(retryAfter: number | null): string {
  const lead = "A follow-up was already sent on this request in the last hour.";
  if (!retryAfter) return `${lead} Try again later.`;
  const minutes = Math.max(1, Math.ceil(retryAfter / 60));
  return `${lead} Try again in ${minutes} ${minutes === 1 ? "minute" : "minutes"}.`;
}

const ARCHIVED_DETAIL = "Engagement is archived.";
const DUPLICATE_DETAIL = "A request with this id already exists.";
const REQUEST_NOT_FOUND_DETAIL = "Request not found.";

const ARCHIVED = "This engagement is archived, so its requests can't change.";
const ALREADY_ADDED = "This request was already added. The list now shows it.";
const REQUEST_GONE = "This request is no longer in this engagement. The list now shows the current requests.";
const NOT_ALLOWED = "Your role can view requests but not change them.";
/** What the person reads when the session has ended. */
export const SESSION_ENDED = "Your session ended. Sign in again to continue.";
const NOT_VALID =
  "This change couldn't be saved because some of its details aren't valid. Reload the page and try again.";
const NOT_SAVED = "The change wasn't saved. Check your connection and try again.";

/** What the server refused, by the name of the field in the 422 body. */
const FIELD_MESSAGE: Record<string, string> = {
  whatIsNeeded: "Write what is needed, in up to 2,000 characters.",
  reason: "Give a reason for withdrawing, in up to 1,000 characters.",
  link: "Keep the link and the note under 2,000 characters each.",
  note: "Keep the link and the note under 2,000 characters each.",
  itemLabel: "The item's name is too long to save. Shorten it and try again.",
};
const TOO_MANY = "Send at most 200 requests at once.";

/** A send refused by its code (R-5). The server sends the bare code, so the sentence is ours. */
const SEND_CODE_TEXT: Record<string, string> = {
  recipients_required: "Choose who to send the message to.",
  unknown_recipient: "A recipient isn't one of this engagement's client contacts.",
  too_many_recipients: "Send to at most 10 recipients.",
};

/** 429 too_many_emails: the hourly budget of typed messages. `Retry-After` is in seconds. */
function tooManyEmails(retryAfter: number | null): string {
  const lead = "You have sent a lot of messages to clients in the last hour.";
  if (!retryAfter) return `${lead} Try again later.`;
  const minutes = Math.max(1, Math.ceil(retryAfter / 60));
  return `${lead} Try again in ${minutes} ${minutes === 1 ? "minute" : "minutes"}.`;
}

/** A create with files refused (DA-2), by its code: what went wrong with the files, and what to do. The files stay. */
const CREATE_FILE_TEXT: Record<string, string> = {
  file_too_large: "A file, or the files together, are over the 25 MB limit. Remove it or attach a smaller one.",
  unsupported_type: "A file isn't a type that can be attached, or its content doesn't match its name. Use a PDF, Excel, CSV, PNG or JPG file.",
  too_many_files: "Attach at most 10 files to one request.",
  empty_file: "A file is empty. Remove it, or attach it again.",
  invalid_file_name: "A file has no extension or a name that can't be saved. Rename it and attach it again.",
  request_already_open:
    "This Methodology row already has an open request, so nothing was added. Add the file as a reply to that request once it is sent.",
  idempotency_key_reused: "This submit was already used for another request, so nothing was added. Click Add request again.",
};

/** The code of a create with files that was refused, if it is one of DA-2's. */
export function createFileCode(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const detail = bodyDetail(error);
  return typeof detail === "string" && Object.hasOwn(CREATE_FILE_TEXT, detail) ? detail : null;
}

/** `api` makes up this text when the answer has no detail of its own. */
const STATUS_ONLY = /^Request failed \(\d+\)$/;

/** The detail in the error's body: a string, a FastAPI validation list, or undefined. */
function bodyDetail(error: ApiError): unknown {
  const body = error.body;
  return body && typeof body === "object" && "detail" in body ? (body as { detail: unknown }).detail : undefined;
}

/** The sentence the server sent, or null when it sent none (or only a validation list). */
function serverSentence(error: ApiError): string | null {
  const detail = bodyDetail(error);
  if (typeof detail === "string") return detail.trim() ? detail : null;
  if (detail !== undefined) return null;
  return error.detail && !STATUS_ONLY.test(error.detail) ? error.detail : null;
}

const isSentence = (text: string) => /[.!?]$/.test(text.trim());

/** The message for the first field error in a 422 list that we can name. */
function validationMessage(error: ApiError): string {
  const list = bodyDetail(error);
  if (!Array.isArray(list)) return NOT_VALID;
  for (const item of list) {
    if (!item || typeof item !== "object") continue;
    const { loc, type } = item as { loc?: unknown; type?: unknown };
    const field = Array.isArray(loc) ? loc[loc.length - 1] : undefined;
    if (field === "askIds") {
      // The same field also fails for an empty list and for a repeated id.
      if (type === "too_long") return TOO_MANY;
    } else if (typeof field === "string" && Object.hasOwn(FIELD_MESSAGE, field)) {
      return FIELD_MESSAGE[field];
    }
  }
  return NOT_VALID;
}

/**
 * The sentence to show when a request action fails: what went wrong and what to do.
 * It reads the status and detail of an `ApiError`; anything else is a lost connection.
 */
export function requestActionMessage(error: unknown, action: RequestAction): string {
  if (!(error instanceof ApiError)) return NOT_SAVED;
  const { status } = error;
  const sentence = serverSentence(error);
  const fileCode = createFileCode(error);
  if (fileCode) return CREATE_FILE_TEXT[fileCode];

  if (action === "follow_up" || action === "people") {
    const code = bodyDetail(error);
    if (status === 429 && code === "follow_up_too_soon") return followUpTooSoon(error.retryAfter);
    if (typeof code === "string" && Object.hasOwn(PEOPLE_CODE_TEXT, code)) return PEOPLE_CODE_TEXT[code];
  }
  if (action === "send") {
    const code = bodyDetail(error);
    if (status === 429 && code === "too_many_emails") return tooManyEmails(error.retryAfter);
    if (status === 422 && typeof code === "string" && Object.hasOwn(SEND_CODE_TEXT, code)) return SEND_CODE_TEXT[code];
  }
  if (status >= 500) {
    return `Something went wrong on our side, so ${NOUN[action]}. Try again; if it happens again, tell us.`;
  }
  if (status === 401) return SESSION_ENDED;
  if (status === 403) return NOT_ALLOWED;
  if (status === 409) {
    if (sentence === ARCHIVED_DETAIL) return ARCHIVED;
    if (sentence === DUPLICATE_DETAIL) return ALREADY_ADDED;
    return sentence ?? NOT_VALID;
  }
  if (status === 404) {
    // The send endpoint names the request it could not find; the others answer "Request not found."
    if (sentence && sentence !== REQUEST_NOT_FOUND_DETAIL && isSentence(sentence)) return sentence;
    return REQUEST_GONE;
  }
  if (status === 422) return sentence ?? validationMessage(error);
  // Any other answer (400, 405, 413, 429 ...): the server replied, so the connection is not the
  // problem, and the change did not go through as sent.
  return status >= 400 ? NOT_VALID : NOT_SAVED;
}
