/**
 * Internal notes in the demo, answered as staging answers them (comments-and-signoff.md, Comments): list, summary,
 * add (a double post within 10 seconds is the same note), edit (author only; a new version), delete (author or org
 * admin; a tombstone) and versions. The demo keeps them here and saves them with the rest of its state.
 */
import { MOVED_NOTE_PREFIX, type Comment, type CommentSummaryItem, type CommentTargetType, type CommentVersions } from "../api/comments";
import { engagementConfig } from "../fixtures/engagementConfig";
import { examinationKey } from "../utils/verificationTable";
import { demoError } from "./errors";
import { DEMO_ACTOR } from "./methodologyData";
import { demoAsks } from "./requestsTree";
import { DEMO_USER_ID } from "./requestThreads";
import type { DemoRoute } from "./types";

const TYPES: CommentTargetType[] = ["methodology_field", "methodology_section", "calc_line", "verification_block", "document", "data_point", "page", "calc_box", "request"];
/** A possible request id: it starts with a letter or digit (comments-and-signoff.md, DA-1). */
const REQUEST_ID = /^[A-Za-z0-9]/;
const KEY = /^[A-Za-z0-9_:.\-/]{1,200}$/;
const DEDUPE_MS = 10_000;

interface Stored {
  comment: Comment;
  versions: { version: number; body: string; created_at: string; created_by: string | null }[];
}

/**
 * The demo's one note from before Notes: R. Iqbal's examination note, as a data_point note on the facility card of his
 * seeded examination (R-404A, one the demo shows), moved the way migration 0054 moves one: its first line marks it.
 */
const MOVED_AT = "2026-02-03T15:20:00.000Z";
const MOVED_BODY = `${MOVED_NOTE_PREFIX}\n\nAgreed the service log top-ups to the workbook.`;
export const DEMO_MOVED_NOTE_KEY = examinationKey("s1-fugitive", "r-404a");
const seed = (): Stored[] => [
  {
    comment: {
      id: "cmt-moved-exam-1", engagement_id: engagementConfig.engagementId, target_type: "data_point", target_key: DEMO_MOVED_NOTE_KEY,
      body: MOVED_BODY, author_user_id: "demo-user-riqbal", author_name: "R. Iqbal", created_at: MOVED_AT,
      edited: false, edited_at: null, deleted: false, deleted_at: null, deleted_by: null,
    },
    versions: [{ version: 1, body: MOVED_BODY, created_at: MOVED_AT, created_by: "demo-user-riqbal" }],
  },
];

let comments: Stored[] = seed();
let seq = 0;

/** The demo's notes, for its saved state; a saved copy is read back once on start. */
export function demoCommentsSnapshot(): Stored[] {
  return comments;
}

export function setDemoComments(saved: unknown): void {
  comments = Array.isArray(saved) ? (saved as Stored[]).filter((s) => s && typeof s === "object" && s.comment && Array.isArray(s.versions)) : seed();
}

const newId = () => `cmt-${Date.now().toString(36)}-${(seq++).toString(36)}`;

function validTarget(type: unknown, key: unknown): { type: CommentTargetType; key: string } {
  if (typeof type !== "string" || !TYPES.includes(type as CommentTargetType)) demoError(422, "invalid_target_type");
  if (typeof key !== "string" || !KEY.test(key) || key.includes("..")) demoError(422, "invalid_target_key");
  return { type: type as CommentTargetType, key: key as string };
}

function validBody(body: unknown): string {
  const text = typeof body === "string" ? body.trim() : "";
  if (!text || text.length > 5000 || text.includes("\u0000")) demoError(422, "invalid_body");
  return text;
}

function find(id: string): Stored {
  const found = comments.find((s) => s.comment.id === id);
  if (!found) demoError(404, "comment_not_found");
  return found!;
}

function replace(next: Stored): Comment {
  comments = comments.map((s) => (s.comment.id === next.comment.id ? next : s));
  return next.comment;
}

const BASE = "^/engagements/(?<id>[^/]+)/comments";

export const commentRoutes: DemoRoute[] = [
  {
    method: "GET",
    path: new RegExp(`${BASE}/summary$`),
    handle: ({ params }): { items: CommentSummaryItem[] } => {
      const counts = new Map<string, CommentSummaryItem>();
      for (const { comment: c } of comments) {
        if (c.engagement_id !== params.id || c.deleted) continue;
        const k = `${c.target_type}|${c.target_key}`;
        const cur = counts.get(k);
        counts.set(k, {
          target_type: c.target_type,
          target_key: c.target_key,
          count: (cur?.count ?? 0) + 1,
          latest_created_at: cur && cur.latest_created_at > c.created_at ? cur.latest_created_at : c.created_at,
        });
      }
      return { items: [...counts.values()] };
    },
  },
  {
    method: "GET",
    path: new RegExp(`${BASE}$`),
    handle: ({ params, query }) => {
      const type = query.get("target_type");
      const key = query.get("target_key");
      if (type !== null && !TYPES.includes(type as CommentTargetType)) demoError(422, "invalid_target_type");
      if (key !== null && (!KEY.test(key) || key.includes(".."))) demoError(422, "invalid_target_key");
      const limit = Math.min(1000, Math.max(1, Number(query.get("limit") ?? 500) || 500));
      const all = comments
        .map((s) => s.comment)
        .filter((c) => c.engagement_id === params.id && (type === null || c.target_type === type) && (key === null || c.target_key === key))
        .sort((a, b) => a.created_at.localeCompare(b.created_at));
      return { items: all.slice(-limit), total: all.filter((c) => !c.deleted).length, truncated: all.length > limit };
    },
  },
  {
    method: "POST",
    path: new RegExp(`${BASE}$`),
    handle: ({ params, body }): Comment => {
      const b = (body ?? {}) as Record<string, unknown>;
      if (Object.keys(b).some((k) => !["target_type", "target_key", "body"].includes(k))) demoError(422, "invalid_body");
      const target = validTarget(b.target_type, b.target_key);
      const text = validBody(b.body);
      const now = new Date();
      // A double submit: the same author, text and target within 10 seconds is the note already there (200).
      const twin = comments.find(
        ({ comment: c }) =>
          c.engagement_id === params.id && !c.deleted && c.author_user_id === DEMO_USER_ID && c.target_type === target.type && c.target_key === target.key &&
          c.body === text && now.getTime() - Date.parse(c.created_at) < DEDUPE_MS
      );
      if (twin) return twin.comment;
      // A note on a request: the request must be one of this engagement's, in any state (after the double-submit check).
      if (target.type === "request" && (!REQUEST_ID.test(target.key) || !demoAsks().some((a) => a.id === target.key))) {
        demoError(404, "request_not_found");
      }
      const at = now.toISOString();
      const comment: Comment = {
        id: newId(), engagement_id: params.id, target_type: target.type, target_key: target.key, body: text,
        author_user_id: DEMO_USER_ID, author_name: DEMO_ACTOR.name, created_at: at,
        edited: false, edited_at: null, deleted: false, deleted_at: null, deleted_by: null,
      };
      comments = [...comments, { comment, versions: [{ version: 1, body: text, created_at: at, created_by: DEMO_USER_ID }] }];
      return comment;
    },
  },
  {
    method: "PATCH",
    path: new RegExp(`${BASE}/(?<comment>[^/]+)$`),
    handle: ({ body, params }): Comment => {
      const stored = find(params.comment);
      if (stored.comment.deleted) demoError(409, "comment_deleted");
      if (stored.comment.author_user_id !== DEMO_USER_ID) demoError(403, "not_author");
      const text = validBody((body as { body?: unknown } | null)?.body);
      if (text === stored.comment.body) return stored.comment;
      const at = new Date().toISOString();
      return replace({
        comment: { ...stored.comment, body: text, edited: true, edited_at: at },
        versions: [...stored.versions, { version: stored.versions.length + 1, body: text, created_at: at, created_by: DEMO_USER_ID }],
      });
    },
  },
  {
    method: "DELETE",
    path: new RegExp(`${BASE}/(?<comment>[^/]+)$`),
    handle: ({ params }): Comment => {
      const stored = find(params.comment);
      if (stored.comment.deleted) return stored.comment;
      // The demo user is the author of the demo's notes; another author's note would be refused (not an admin).
      if (stored.comment.author_user_id !== DEMO_USER_ID) demoError(403, "not_author_or_admin");
      const at = new Date().toISOString();
      return replace({ ...stored, comment: { ...stored.comment, body: null, deleted: true, deleted_at: at, deleted_by: DEMO_USER_ID } });
    },
  },
  {
    method: "GET",
    path: new RegExp(`${BASE}/(?<comment>[^/]+)/versions$`),
    handle: ({ params }): CommentVersions => {
      const stored = find(params.comment);
      const gone = stored.comment.deleted;
      return { comment_id: stored.comment.id, deleted: gone, items: stored.versions.map((v) => ({ ...v, body: gone ? null : v.body })) };
    },
  },
];
