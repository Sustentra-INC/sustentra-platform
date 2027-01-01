/** The portal's routes (docs/api-contracts/client-portal.md). The page calls nothing else but sign-out. */
import { api, apiPath, ApiError } from "../../lib/api";

export interface PortalEngagement {
  id: string;
  name: string;
  clientName: string | null;
  periodStart: string | null;
  periodEnd: string | null;
  status: string;
  auditorName: string;
  lastDoneAt: string | null;
}

export interface PortalRequest {
  id: string;
  requestNumber: number | null;
  title: string | null;
  text: string | null;
  type: string;
  status: string;
  createdAt: string | null;
  sentAt: string | null;
  replyCount: number;
}

export interface PortalGroup {
  key: string;
  label: string;
  requests: PortalRequest[];
}

export interface PortalFile {
  id: string;
  name: string;
  type: string;
  size: number;
  pageCount?: number | null;
}

export interface PortalReply {
  id: string;
  kind: "team" | "client" | "system";
  authorName: string | null;
  mine: boolean;
  body: string | null;
  createdAt: string;
  files: PortalFile[];
}

export interface PortalThread {
  request: PortalRequest;
  replies: PortalReply[];
}

/** One document the audit team asked this client for (an Inquiry line that was sent to them). */
export interface PortalDocument {
  id: string;
  title: string;
  period: string | null;
  due: string | null;
  /** What the audit team wrote, as sent. The answer's `missing` is not for the client to read (open question). */
  message?: string | null;
  /** The files this client uploaded for it. */
  files: { name: string; uploadedAt: string }[];
}

export interface PortalNotification {
  id: string;
  title: string;
  engagementId: string;
  askId: string | null;
  readAt: string | null;
  createdAt: string;
}

const part = encodeURIComponent;
const engagementPath = (e: string) => `/portal/engagements/${part(e)}`;
const requestPath = (e: string, ask: string) => `${engagementPath(e)}/requests/${part(ask)}`;

/** Whose session this browser holds now: asked before anything typed or picked is sent. */
export const signedInEmail = () => api<{ email: string }>("/auth/me").then((r) => r.email);
export const listEngagements = () => api<{ items: PortalEngagement[] }>("/portal/engagements").then((r) => r.items);

export const listRequests = (e: string) => api<{ groups: PortalGroup[] }>(`${engagementPath(e)}/requests`).then((r) => r.groups);

export const getThread = (e: string, ask: string) => api<PortalThread>(`${requestPath(e, ask)}/thread`);

export function postReply(e: string, ask: string, body: string, files: File[], idempotencyKey: string): Promise<PortalReply> {
  const form = new FormData();
  form.append("body", body);
  for (const file of files) form.append("files", file, file.name);
  return api<PortalReply>(`${requestPath(e, ask)}/replies`, { method: "POST", body: form, headers: { "Idempotency-Key": idempotencyKey } });
}

export const listDocuments = (e: string) => api<{ items: PortalDocument[] }>(`${engagementPath(e)}/inquiry`).then((r) => r.items);

/** One file per call, so progress can be counted; the same id again stores no second copy. */
export function uploadFile(e: string, file: File, uploadId: string, lineId: string | null): Promise<unknown> {
  const form = new FormData();
  form.append("files", file, file.name);
  form.append("client_upload_id", uploadId);
  if (lineId) form.append("inquiry_line_id", lineId);
  return api(`${engagementPath(e)}/uploads`, { method: "POST", body: form });
}

export const markDone = (e: string) => api<{ doneAt: string }>(`${engagementPath(e)}/done`, { method: "POST", body: {} });

export const listNotifications = () =>
  api<{ items: PortalNotification[]; unreadCount: number }>("/portal/notifications?limit=50");

export const readNotification = (id: string) => api(`/portal/notifications/${part(id)}/read`, { method: "POST" });

export const readAllNotifications = () => api("/portal/notifications/read-all", { method: "POST" });

const filePath = (e: string, ask: string, reply: string, file: string) =>
  apiPath(`${requestPath(e, ask)}/replies/${part(reply)}/files/${part(file)}`);

export const previewPath = (e: string, ask: string, reply: string, file: string) => `${filePath(e, ask, reply, file)}/preview`;

export const pagePath = (e: string, ask: string, reply: string, file: string, page: number) =>
  `${filePath(e, ask, reply, file)}/pages/${page}/image`;

/** A file's bytes. Read here rather than linked, so a refusal (access removed) is handled, not shown as raw text. */
export async function fetchFile(e: string, ask: string, reply: string, file: string): Promise<Blob> {
  const response = await fetch(`${filePath(e, ask, reply, file)}/download`, { credentials: "same-origin", cache: "no-store" });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(response.status, errorCode(body) ?? "", body, null);
  }
  return response.blob();
}

function errorCode(body: unknown): string | null {
  const detail = (body as { detail?: unknown } | null)?.detail;
  return typeof detail === "string" ? detail : null;
}

/** The refusal's code (`engagement_not_found`, `unsupported_type`, ...), or null when there was no answer. */
export function codeOf(error: unknown): string | null {
  return error instanceof ApiError ? errorCode(error.body) : null;
}

/** A UUID for one upload or one submit. */
export function newId(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
