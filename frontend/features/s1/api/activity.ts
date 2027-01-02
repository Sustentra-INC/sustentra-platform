import { ApiError, api, apiPath } from "../../../lib/api";

/**
 * The engagement's activity log (activity-log.md): every audit event as a plain-English line, newest first,
 * cursor-paginated, with filters and a CSV export. Events carry ids, counts and labels only.
 */

export interface ActivityActor {
  name: string;
  initials: string;
  /** org_admin, org_member, provider_admin, client, system. */
  role: string;
  kind: "team" | "client" | "system";
}

export interface ActivityItem {
  id: string;
  at: string;
  actor: ActivityActor;
  event_type: string;
  label: string;
  /** `name` is left out when unknown and is "(deleted)" when the thing is gone. */
  target: { type: string; id: string; name?: string } | null;
  summary: string;
  /** B-7: a run of Setup saves by one person comes back as one item; `count` is how many saves. Absent on a single event. */
  count?: number;
  first_at?: string;
  event_ids?: string[];
}

export interface ActivityPage {
  items: ActivityItem[];
  next_cursor: string | null;
}

/** The filters the drawer sends: the same on every page (a changed filter is a new list). */
export interface ActivityFilters {
  types?: string[];
  userId?: string | null;
}

/** Every kind tab and the contract's event types each one sends (activity-log.md, event labels). */
export const ALL_ACTIVITY_TABS: { key: string; label: string; types: string[] }[] = [
  { key: "all", label: "All", types: [] },
  { key: "upload", label: "Uploads", types: ["document_uploaded"] },
  {
    key: "review",
    label: "Reviews",
    types: ["review_value_accepted", "review_value_edited", "review_value_rejected", "review_value_more_evidence_requested", "review_values_bulk_accepted", "calc_line_decision"],
  },
  {
    key: "document",
    label: "Document changes",
    types: [
      "evidence_line_created", "evidence_line_renamed", "evidence_line_deleted", "evidence_level2_renamed", "evidence_level2_deleted",
      "evidence_document_moved", "evidence_document_facility_set", "evidence_folder_created", "evidence_folder_renamed", "evidence_folder_deleted",
      "evidence_document_folder_set", "document_read_requested", "document_downloaded",
    ],
  },
  {
    key: "request",
    label: "Requests",
    types: [
      "request_created", "request_edited", "request_sent", "request_resolved", "request_reopened", "request_withdrawn", "request_moved", "request_reply_added",
      "request_reply_deleted", "request_people_changed", "request_follow_up", "request_file_downloaded", "request_category_created",
      "request_category_renamed", "request_category_deleted",
    ],
  },
  { key: "finding", label: "Findings", types: ["workpaper_item_saved", "workpaper_exported", "workpaper_copy_downloaded"] },
  { key: "methodology", label: "Methodology", types: ["methodology_decision", "methodology_box_accepted", "methodology_box_accept_undone", "methodology_prefill", "methodology_prefill_reused"] },
  { key: "note", label: "Notes", types: ["comment_added", "comment_edited", "comment_deleted"] },
  { key: "signoff", label: "Sign-offs", types: ["signoff_signed", "signoff_cancelled"] },
];

/** The tabs the drawer shows: all of them. The feed writes signoff_signed and signoff_cancelled (activity-log.md). */
export const ACTIVITY_TABS = ALL_ACTIVITY_TABS;

/** Which tab an event belongs to (its badge); "other" for a type on no tab (shown under All only). */
export function tabOf(eventType: string): string {
  return ALL_ACTIVITY_TABS.find((t) => t.key !== "all" && t.types.includes(eventType))?.key ?? "other";
}

function query(filters: ActivityFilters, extra: Record<string, string> = {}): string {
  const q = new URLSearchParams(extra);
  if (filters.types?.length) q.set("types", filters.types.join(","));
  if (filters.userId) q.set("user_id", filters.userId);
  const s = q.toString();
  return s ? `?${s}` : "";
}

const base = (engagementId: string) => `/engagements/${encodeURIComponent(engagementId)}/activity`;

export function getActivity(engagementId: string, filters: ActivityFilters, cursor?: string | null, limit = 50): Promise<ActivityPage> {
  return api<ActivityPage>(`${base(engagementId)}${query(filters, { limit: String(limit), ...(cursor ? { cursor } : {}) })}`);
}

/** The CSV export's address with the current filters (no cursor or limit): a normal browser download. */
export function activityExportPath(engagementId: string, filters: ActivityFilters): string {
  return apiPath(`${base(engagementId)}/export.csv${query(filters)}`);
}

/** The members of the engagement, for the people filter (members-and-invites.md). */
export interface EngagementMember {
  user_id: string;
  name: string;
  email?: string;
  role: string;
}

export function getEngagementMembers(engagementId: string): Promise<{ items: EngagementMember[] }> {
  return api<{ items: EngagementMember[] }>(`/engagements/${encodeURIComponent(engagementId)}/members`);
}

// --- the Activity log page (SHOW_NEW_ACTIVITY_LOG): one row per action, filtered and counted on the server ----

export interface LogWho {
  kind: "team" | "client" | "system";
  name: string;
  initials: string;
  /** A client's company, for the badge's hover. */
  company?: string;
}

export interface LogRow {
  id: string;
  at: string;
  who: LogWho;
  action: string;
  detail: string;
  step: string;
  count: number;
}

export interface LogPage {
  items: LogRow[];
  next_cursor?: string;
  /** With the first page only, counted over the whole log. */
  shown?: number;
  total?: number;
  summary?: { accepted: number; after_edit: number };
  people?: { user_id: string; name: string; initials: string }[];
}

export interface LogFilters {
  /** "client", "ai" or a team member's id. */
  who?: string;
  step?: string;
  /** ISO times: the reader's own day boundaries; `to` is the first moment left out. */
  from?: string;
  to?: string;
  sinceSignoff?: boolean;
}

function logQuery(filters: LogFilters, extra: Record<string, string> = {}): string {
  const q = new URLSearchParams(extra);
  if (filters.who) q.set("who", filters.who);
  if (filters.step) q.set("step", filters.step);
  if (filters.from) q.set("from", filters.from);
  if (filters.to) q.set("to", filters.to);
  if (filters.sinceSignoff) q.set("since_signoff", "true");
  const s = q.toString();
  return s ? `?${s}` : "";
}

const logBase = (engagementId: string) => `/engagements/${encodeURIComponent(engagementId)}/activity-log`;

export function getActivityLog(engagementId: string, filters: LogFilters, cursor?: string | null): Promise<LogPage> {
  return api<LogPage>(`${logBase(engagementId)}${logQuery(filters, cursor ? { cursor } : {})}`);
}

export function activityLogExportPath(engagementId: string, filters: LogFilters): string {
  return apiPath(`${logBase(engagementId)}/export.csv${logQuery(filters)}`);
}

/** The code the activity route answered with, if any. */
export function activityCode(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const body = error.body as { detail?: unknown } | null;
  return typeof body?.detail === "string" ? body.detail : error.detail || null;
}

const TEXT: Record<string, string> = {
  invalid_cursor: "The list was out of date, so it was loaded again.",
  cursor_mismatch: "The filters changed, so the list was loaded again.",
  invalid_limit: "The activity couldn't be loaded with that page size.",
  invalid_types: "That kind of change can't be filtered on. Showing everything.",
  invalid_user_id: "That person can't be filtered on. Showing everyone.",
  invalid_date: "That date can't be used. The date filter was cleared.",
  invalid_date_range: "The start date is after the end date. The date filter was cleared.",
  engagement_not_found: "This engagement is no longer available.",
};

export function activityMessage(error: unknown): string {
  const code = activityCode(error);
  if (code && TEXT[code]) return TEXT[code];
  return "The activity couldn't be loaded. Try again.";
}
