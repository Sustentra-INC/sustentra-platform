/**
 * The engagement's activity log in the demo, answered as staging answers it (activity-log.md): every event as a
 * plain-English line, newest first, with the `types` and `user_id` filters, cursor paging and the CSV export. The
 * events are built from the demo's own history, the same sources the drawer used to read from the page: uploads, value
 * reviews (an Accept all is one bulk event), requests, findings, document decisions, Supporting documents changes,
 * Methodology review decisions, and internal notes.
 */
import type { ActivityActor, ActivityItem, ActivityPage, EngagementMember } from "../api/activity";
import type { EvidenceActivityItem } from "../api/evidenceTree";
import type { EvidenceItem, ReviewValue } from "../types";
import type { Ask } from "../types/requests";
import type { Finding } from "../types/verification";
import type { SessionAuditEntry } from "../utils/auditIntent";
import { evidenceEventText, type MethodologyLogEntry } from "../utils/engagementActivity";
import { initials } from "../utils/personAvatar";
import { demoCommentsSnapshot } from "./comments";
import { demoError } from "./errors";
import { engagementNow } from "./linesModel";
import type { DemoRoute } from "./types";

/** What the app holds of the engagement's history; it hands them over as the screens change them. */
export interface DemoActivitySources {
  evidence: EvidenceItem[];
  values: ReviewValue[];
  asks: Ask[];
  findings: Finding[];
  intents: SessionAuditEntry[];
  evidenceEvents: EvidenceActivityItem[];
  methodology: MethodologyLogEntry[];
}

let sources: DemoActivitySources | null = null;

export function setDemoActivitySources(next: DemoActivitySources | null): void {
  sources = next;
}

/** activity-log.md, "Event labels". A type not on the list still shows, with a label from its name. */
const LABELS: Record<string, string> = {
  document_uploaded: "Document uploaded",
  review_value_accepted: "Value accepted",
  review_value_edited: "Value edited",
  review_value_rejected: "Value rejected",
  review_value_more_evidence_requested: "More evidence requested",
  review_values_bulk_accepted: "Values accepted in bulk",
  methodology_decision: "Methodology decision",
  methodology_box_accepted: "Methodology box accepted",
  methodology_box_accept_undone: "Methodology box Accept undone",
  methodology_prefill: "Methodology suggestions",
  comment_added: "Comment added",
  comment_edited: "Comment edited",
  comment_deleted: "Comment deleted",
  request_created: "Request created",
  request_edited: "Request edited",
  request_sent: "Request sent",
  request_resolved: "Request resolved",
  request_reopened: "Request reopened",
  request_withdrawn: "Request withdrawn",
  workpaper_item_saved: "Saved",
  evidence_line_created: "Evidence line added",
  evidence_line_renamed: "Evidence line renamed",
  evidence_line_deleted: "Evidence line deleted",
  evidence_level2_renamed: "Fuel renamed",
  evidence_level2_deleted: "Fuel deleted",
  evidence_document_moved: "Document moved",
  evidence_document_facility_set: "Facility chosen",
  evidence_folder_created: "Folder created",
  evidence_folder_renamed: "Folder renamed",
  evidence_folder_deleted: "Folder deleted",
  evidence_document_folder_set: "Document filed",
};
const labelOf = (type: string) => LABELS[type] ?? `${type[0].toUpperCase()}${type.slice(1).replaceAll("_", " ")}`;

const slug = (text: string) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

/** The demo's people: the Setup team (their login is their user id), then whoever else acted. */
function userIdOf(name: string): string {
  const member = engagementNow().engagementTeam?.find((m) => m.name === name);
  return member?.login ? `demo-user-${member.login}` : `demo-person-${slug(name)}`;
}

const AI = "Sustentra's AI";

function actorOf(name: string, kind: ActivityActor["kind"] = "team"): ActivityActor & { user_id: string | null } {
  if (kind === "system") return { name, initials: "", role: "system", kind, user_id: null };
  const member = engagementNow().engagementTeam?.find((m) => m.name === name);
  return { name, initials: member?.initials || initials(name), role: kind === "client" ? "client" : "org_member", kind, user_id: userIdOf(name) };
}

/** "You" is the signed-in person (the demo's first team member signs in). */
function person(name: string): string {
  if (name !== "You") return name;
  const e = engagementNow();
  return e.engagementTeam?.find((m) => m.login === e.signedInLogin)?.name ?? e.signedInName ?? name;
}

type Event = ActivityItem & { user_id: string | null };

const REVIEW_EVENT: Record<string, [string, string]> = {
  accepted: ["review_value_accepted", "accepted"],
  corrected: ["review_value_edited", "corrected"],
  edited: ["review_value_edited", "edited"],
  adjusted: ["review_value_edited", "adjusted"],
  keyed: ["review_value_edited", "keyed in"],
  rejected: ["review_value_rejected", "rejected"],
  requested: ["review_value_more_evidence_requested", "asked for more evidence on"],
};
const REQUEST_EVENT: Record<string, [string, string]> = {
  raised: ["request_created", "added a request"],
  edited: ["request_edited", "edited a request"],
  sent: ["request_sent", "sent a request"],
  resolved: ["request_resolved", "closed a request"],
  reopened: ["request_reopened", "reopened a request"],
  withdrawn: ["request_withdrawn", "withdrew a request"],
};

/** Every event the demo has, newest first. */
export function demoActivity(engagementId: string): Event[] {
  const s = sources;
  const out: Event[] = [];
  const seenContent = new Map<string, number>();
  const add = (at: string, who: string, kind: ActivityActor["kind"], event_type: string, target: ActivityItem["target"], rest: string) => {
    const name = person(who);
    const { user_id, ...actor } = actorOf(name, kind);
    // Two events can have the same content (two values with one name, decided together): the nth of them is its own.
    const content = `${event_type}|${at}|${target?.id ?? ""}|${rest}`;
    const nth = (seenContent.get(content) ?? 0) + 1;
    seenContent.set(content, nth);
    const key = `${content}|${nth}`;
    out.push({ id: `evt-${hash(key)}`, at, actor, user_id, event_type, label: labelOf(event_type), target, summary: `${name} ${rest}` });
  };
  if (s) {
    const filename = new Map(s.evidence.map((e) => [e.documentId, e.filename]));
    const doc = (id: string | undefined | null) => (id ? { type: "document", id, ...(filename.get(id) ? { name: filename.get(id)! } : {}) } : null);
    for (const item of s.evidence) {
      const kind = item.uploadedBy.actorType === "client" ? "client" : item.uploadedBy.actorType === "system" ? "system" : "team";
      const answering = item.answeredRequestNumber != null ? `, answering request ${item.answeredRequestNumber}` : "";
      add(item.uploadedAt, item.uploadedBy.name, kind, "document_uploaded", doc(item.documentId), `uploaded ${item.filename}${answering}`);
    }
    // An Accept all is one bulk event for the document, not one per value.
    const batches = new Map<string, { at: string; who: string; documentId: string; file: string; cards: Set<string> }>();
    for (const value of s.values) {
      for (const entry of value.record) {
        if (entry.kind !== "human" || !entry.at) continue;
        if (entry.batch) {
          const seen = batches.get(entry.batch.id);
          if (seen) seen.cards.add(entry.batch.card);
          else batches.set(entry.batch.id, { at: entry.at, who: entry.actor, documentId: value.documentId, file: value.filename, cards: new Set([entry.batch.card]) });
          continue;
        }
        // A request's outcome on a card is the request's own event, below.
        if (entry.outcomeOf) continue;
        const [type, verb] = (entry.code && REVIEW_EVENT[entry.code]) || ["review_value_edited", entry.action.toLowerCase()];
        add(entry.at, entry.actor, "team", type, doc(value.documentId), `${verb} ${value.whatItIs} on ${value.filename}`);
      }
    }
    for (const b of batches.values()) {
      add(b.at, b.who, "team", "review_values_bulk_accepted", doc(b.documentId), `accepted ${b.cards.size} ${b.cards.size === 1 ? "value" : "values"} on ${b.file}`);
    }
    for (const ask of s.asks) {
      for (const event of ask.history) {
        const [type, verb] = REQUEST_EVENT[event.kind] ?? ["request_edited", `${event.kind} a request`];
        add(event.at, event.actorName, "team", type, { type: "request", id: ask.id, name: ask.source.itemLabel }, `${verb}: ${ask.source.itemLabel}`);
      }
    }
    for (const finding of s.findings) {
      if (!finding.registeredAt) continue;
      add(finding.registeredAt, finding.registeredBy ?? "Reviewer", "team", "workpaper_item_saved", { type: "workpaper", id: finding.id, name: finding.dataPointLabel }, `registered a finding on ${finding.dataPointLabel}`);
    }
    for (const intent of s.intents) {
      const name = filename.get(intent.documentId) ?? intent.documentId;
      const change = intent.newValue ? `: ${intent.newValue}` : "";
      const kind = intent.actor.actorType === "client" ? "client" : intent.actor.actorType === "system" ? "system" : "team";
      add(intent.timestamp, intent.actor.name, kind, "workpaper_item_saved", doc(intent.documentId), `${intent.action.replaceAll("_", " ")} on ${name}${change}`);
    }
    for (const event of s.evidenceEvents) {
      add(event.at, event.actor_name ?? "A team member", "team", event.event_type, doc(event.document_id) ?? { type: "engagement", id: engagementId }, evidenceEventText(event, filename));
    }
    for (const change of s.methodology) {
      const ai = change.source === "ai";
      const system = change.source === "system";
      const verb = change.source === "human" && change.action ? `${change.action} ` : "";
      add(change.at, ai ? AI : system ? "Sustentra" : change.who, ai || system ? "system" : "team", ai ? "methodology_prefill" : "methodology_decision", { type: "engagement", id: engagementId }, `${verb}${change.what}`);
    }
  }
  // Internal notes: ids and targets only, never the text.
  for (const { comment: c, versions } of demoCommentsSnapshot()) {
    if (c.engagement_id !== engagementId) continue;
    const target = c.target_type === "methodology_field" || c.target_type === "calc_line" ? { type: c.target_type, id: c.target_key } : { type: "engagement", id: engagementId };
    const on = c.target_type === "calc_line" ? "a calculation line" : c.target_type === "methodology_field" ? "a Methodology review item" : c.target_type === "methodology_section" ? "a Methodology review section" : c.target_type === "request" ? "a request" : "a Verification block";
    add(c.created_at, c.author_name, "team", "comment_added", target, `added a comment on ${on}`);
    for (const v of versions.slice(1)) add(v.created_at, c.author_name, "team", "comment_edited", target, `edited a comment on ${on}`);
    if (c.deleted && c.deleted_at) add(c.deleted_at, c.author_name, "team", "comment_deleted", target, `deleted a comment on ${on}`);
  }
  return out.sort((a, b) => b.at.localeCompare(a.at) || b.id.localeCompare(a.id));
}

/** A short stable id from an event's content (the demo has no event table). */
function hash(text: string): string {
  let h = 5381;
  for (let i = 0; i < text.length; i += 1) h = ((h << 5) + h + text.charCodeAt(i)) >>> 0;
  return h.toString(36).padStart(7, "0");
}

const KNOWN_TYPE = /^[a-z][a-z0-9_]{1,63}$/;

function filtered(engagementId: string, query: URLSearchParams): { events: Event[]; signature: string } {
  const typesRaw = query.get("types");
  const types = typesRaw === null ? null : typesRaw.split(",").map((t) => t.trim());
  if (types && (types.length > 50 || types.some((t) => !KNOWN_TYPE.test(t)))) demoError(422, "invalid_types");
  const userId = query.get("user_id");
  if (userId !== null && !/^[A-Za-z0-9-]{1,64}$/.test(userId)) demoError(422, "invalid_user_id");
  const day = (raw: string | null, end: boolean): string | null => {
    if (raw === null) return null;
    const whole = /^\d{4}-\d{2}-\d{2}$/.test(raw);
    const t = Date.parse(whole ? `${raw}T00:00:00Z` : raw);
    if (Number.isNaN(t) || new Date(t).getUTCFullYear() > 9000) demoError(422, "invalid_date");
    // A whole day as `to` is inclusive: up to the start of the next day.
    return new Date(whole && end ? t + 86_400_000 : t).toISOString();
  };
  const from = day(query.get("from"), false);
  const to = day(query.get("to"), true);
  // Compared as given (before a whole-day `to` is made inclusive): a start after the end is refused.
  const toAsGiven = day(query.get("to"), false);
  if (from && toAsGiven && from > toAsGiven) demoError(422, "invalid_date_range");
  const events = demoActivity(engagementId).filter(
    (e) => (!types || types.includes(e.event_type)) && (!userId || e.user_id === userId) && (!from || e.at >= from) && (!to || e.at < to)
  );
  return { events, signature: `${engagementId}|${types?.join(",") ?? ""}|${userId ?? ""}|${from ?? ""}|${to ?? ""}` };
}

const encode = (text: string) => btoa(unescape(encodeURIComponent(text)));
const decode = (text: string): string | null => {
  try {
    return decodeURIComponent(escape(atob(text)));
  } catch {
    return null;
  }
};

const publicItem = (e: Event): ActivityItem => ({ id: e.id, at: e.at, actor: e.actor, event_type: e.event_type, label: e.label, target: e.target, summary: e.summary });

/** A cell that would start a formula gets a leading apostrophe, so a spreadsheet does not run it. */
function cell(value: string): string {
  const safe = /^[=+\-@]/.test(value) ? `'${value}` : value;
  return /[",\n]/.test(safe) ? `"${safe.replaceAll('"', '""')}"` : safe;
}

/** The export, as the route streams it: the same events and filters, newest first. */
export function demoActivityCsv(engagementId: string, query: URLSearchParams): string {
  const { events } = filtered(engagementId, query);
  const rows = events.map((e) =>
    [e.at, e.actor.name, e.actor.role, e.actor.kind, e.event_type, e.summary, e.target?.type ?? "", e.target?.id ?? "", e.target?.name ?? "", e.id].map(cell).join(",")
  );
  return ["time_utc,actor,actor_role,actor_kind,event,summary,target_type,target_id,target_name,event_id", ...rows].join("\n");
}

export const activityRoutes: DemoRoute[] = [
  {
    method: "GET",
    path: /^\/engagements\/(?<id>[^/]+)\/activity$/,
    handle: ({ params, query }): ActivityPage => {
      const limitRaw = query.get("limit");
      const limit = limitRaw === null ? 50 : Number(limitRaw);
      if (!Number.isInteger(limit) || limit < 1) demoError(422, "invalid_limit");
      const { events, signature } = filtered(params.id, query);
      let start = 0;
      const cursor = query.get("cursor");
      if (cursor !== null) {
        const parts = decode(cursor)?.split("\u0001");
        if (!parts || parts.length !== 3) demoError(400, "invalid_cursor");
        const [sig, at, id] = parts!;
        if (sig !== signature) demoError(400, "cursor_mismatch");
        // Everything strictly older than the last row of the page before.
        start = events.findIndex((e) => e.at < at || (e.at === at && e.id < id));
        if (start < 0) start = events.length;
      }
      const page = events.slice(start, start + Math.min(limit, 200));
      const last = page.at(-1);
      const more = start + page.length < events.length;
      return { items: page.map(publicItem), next_cursor: more && last ? encode([signature, last.at, last.id].join("\u0001")) : null };
    },
  },
  {
    method: "GET",
    path: /^\/engagements\/(?<id>[^/]+)\/activity\/export\.csv$/,
    handle: ({ params, query }) => demoActivityCsv(params.id, query),
  },
  {
    method: "GET",
    path: /^\/engagements\/(?<id>[^/]+)\/members$/,
    handle: (): { items: EngagementMember[] } => ({
      items: (engagementNow().engagementTeam ?? [])
        .filter((m) => m.login)
        .map((m) => ({ user_id: `demo-user-${m.login}`, name: m.name, role: "org_member" })),
    }),
  },
];
