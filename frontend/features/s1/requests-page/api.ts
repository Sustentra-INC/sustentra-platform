import { api } from "../../../lib/api";
import type { SendMessage, SentRequest } from "../api/requests";
import { REQUEST_TIMEOUT_MS } from "../requests/backendRequestsStore";

/** The Requests page's own routes (requests.md, "The Requests page: list, reminder, conclusion"). */

export type ListStatus = "draft" | "sent" | "pending" | "closed" | "withdrawn";
export type ListTab = "review" | "awaiting" | "closed";
export type FromStep = "inquiry" | "supporting_documents" | "methodology_review" | "verification" | "requests";
export type ReminderDays = 1 | 3 | 7 | null;
export type Outcome = "no_issue" | "misstatement" | "nonconformity" | "no_evidence";

export interface Conclusion {
  result: string;
  label: string;
  reason: string;
  reasonDraftedByAi: boolean;
  by: string;
  at: string;
}

export interface ListItem {
  id: string;
  number: number | null;
  title: string | null;
  text: string | null;
  type: string;
  category: { key: string; label: string };
  facility: string | null;
  period: string | null;
  from: FromStep;
  source: { documentId: string | null; fieldKey: string | null; lineKey: string | null; inputId: string | null };
  state: string;
  status: ListStatus;
  tab: ListTab;
  reminderDays: ReminderDays;
  followUpOn: string | null;
  followUpDue: boolean;
  sentAt: string | null;
  lastActivityAt: string | null;
  lastReplyKind: "team" | "client" | null;
  hasNewClientFile: boolean;
  /** Null while open, and on a request closed without one: no result is made up. */
  conclusion: Conclusion | null;
  resolution: { at: string; by: string; link?: string | null; note?: string | null } | null;
  withdrawReason: string | null;
}

export interface RequestList {
  items: ListItem[];
  counts: Record<ListTab, number>;
}

/** Stops waiting after the store's limit: a call that never answers must not read as an empty list or stay "Sending". */
export async function bounded<T>(call: (signal: AbortSignal) => Promise<T>): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    return await call(controller.signal);
  } finally {
    clearTimeout(timer);
  }
}

const base = (engagementId: string) => `/engagements/${encodeURIComponent(engagementId)}/requests`;
const one = (engagementId: string, askId: string) => `${base(engagementId)}/${encodeURIComponent(askId)}`;

export function getList(engagementId: string): Promise<RequestList> {
  // The viewer's zone (requests.md): follow-up days are counted in it. Without it a US evening reads a day off.
  const tz = encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone ?? "");
  return bounded((signal) => api<RequestList>(`${base(engagementId)}/list?tz=${tz}`, { signal }));
}

/** POST .../requests/send, with the auditor's own reminder. */
export function send(
  engagementId: string,
  askIds: string[],
  reminderDays: ReminderDays,
  lineNumbers: Record<string, number>,
  message?: SendMessage
): Promise<SentRequest> {
  const body = { askIds, reminderDays, ...(Object.keys(lineNumbers).length ? { lineNumbers } : {}), ...(message ?? {}) };
  return bounded((signal) => api<SentRequest>(`${base(engagementId)}/send`, { method: "POST", body, signal }));
}

/** A chaser (requests.md, follow-up): a team reply that notifies the tagged contacts, once an hour per request, with its
 *  own record. It takes no files. */
export function followUp(engagementId: string, askId: string, message: string): Promise<unknown> {
  return bounded((signal) => api(`${one(engagementId, askId)}/follow-up`, { method: "POST", body: { message }, signal }));
}

export function setReminder(engagementId: string, askId: string, days: ReminderDays): Promise<unknown> {
  return bounded((signal) => api(`${one(engagementId, askId)}/reminder`, { method: "PUT", body: { days }, signal }));
}

export interface ConcludeBody {
  outcome: Outcome;
  corrected?: boolean;
  material?: boolean;
  reason: string;
  /** The reason is Sustentra's AI's grey text, taken with Tab. */
  reasonDraftedByAi?: boolean;
}

export type DraftKind = "improve" | "chaser" | "reason";

export function draftsAvailable(engagementId: string): Promise<{ available: boolean }> {
  return bounded((signal) => api<{ available: boolean }>(`/engagements/${encodeURIComponent(engagementId)}/request-drafts`, { signal }));
}

/** Saves and sends nothing. Its own, longer wait: the AI takes longer than a read. */
export function draftText(engagementId: string, askId: string, kind: DraftKind, text?: string): Promise<{ text: string }> {
  return api<{ text: string }>(`${one(engagementId, askId)}/draft`, { method: "POST", body: { kind, ...(text ? { text } : {}) } });
}

export function conclude(engagementId: string, askId: string, body: ConcludeBody): Promise<unknown> {
  return bounded((signal) => api(`${one(engagementId, askId)}/conclude`, { method: "POST", body, signal }));
}
