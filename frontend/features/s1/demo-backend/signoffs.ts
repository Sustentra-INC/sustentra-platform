/**
 * Reviewer sign-off in the demo, answered as staging answers it (comments-and-signoff.md, Sign-off): add-only sign and
 * cancel events, each target's state from its latest event, and the history. A sign-off goes stale when a part it
 * depends on changed after it was signed (the demo's change counters, demo-backend/state.ts): the Methodology page
 * depends on `methodology` only; the Verification page, its blocks and the lines on every part.
 */
import { ApiError } from "../../../lib/api";
import type { SignoffEvent, SignoffState, SignoffTargetType, StalePart } from "../api/signoffs";
import { demoError } from "./errors";
import { buildTree } from "./evidenceTree";
import { engagementNow } from "./linesModel";
import { DEMO_ACTOR } from "./methodologyData";
import { DEMO_USER_ID } from "./requestThreads";
import { demoParts, setDemoParts, type DemoPart } from "./state";
import type { DemoRoute } from "./types";

const TYPES: SignoffTargetType[] = ["page", "verification_block", "calc_line", "evidence_line"];
const KEY = /^[A-Za-z0-9_:.-]{1,200}$/;
const PAGES = ["methodology_review", "verification"];
const EVERY_PART: StalePart[] = ["values", "lines", "methodology", "settings", "documents"];

interface Stored {
  engagementId: string;
  event: SignoffEvent;
  /** The change counters when it was signed (sign events only). */
  parts?: Record<DemoPart, number>;
}

let events: Stored[] = [];
let seq = 0;

/** The demo's sign-offs and change counters, for its saved state; read back once on start. */
export function demoSignoffsSnapshot(): { events: Stored[]; parts: Record<DemoPart, number> } {
  return { events, parts: { ...demoParts() } };
}

export function setDemoSignoffs(saved: unknown): void {
  const s = saved as { events?: unknown; parts?: unknown } | null;
  events = Array.isArray(s?.events) ? (s!.events as Stored[]).filter((e) => e && e.event) : [];
  setDemoParts(s?.parts ?? null);
}

const dependsOn = (type: SignoffTargetType, key: string): StalePart[] => (type === "page" && key === "methodology_review" ? ["methodology"] : EVERY_PART);

function stateOf(engagementId: string, type: SignoffTargetType, key: string): SignoffState | null {
  const mine = events.filter((e) => e.engagementId === engagementId && e.event.target_type === type && e.event.target_key === key);
  const last = mine.at(-1);
  if (!last) return null;
  const signed = last.event.action === "signed";
  const now = demoParts();
  const stale_parts = signed && last.parts ? dependsOn(type, key).filter((p) => now[p as DemoPart] !== last.parts![p as DemoPart]) : [];
  return {
    target_type: type,
    target_key: key,
    role: "reviewer",
    signed,
    by: signed ? { name: last.event.name, initials: last.event.initials, user_id: last.event.user_id } : null,
    at: last.event.at,
    stale: stale_parts.length > 0,
    stale_reason: stale_parts.length ? stale_parts.join(", ") : null,
    stale_parts,
  };
}

/** The signer's initials come from the Setup team (matched by name), else from the name. */
function signer(): { name: string; initials: string } {
  const member = engagementNow().engagementTeam?.find((m) => m.name === DEMO_ACTOR.name || m.login === DEMO_ACTOR.login);
  const fromName = DEMO_ACTOR.name.split(/\s+/).map((w) => w.replace(/[^A-Za-z]/g, "")[0] ?? "").join("").toUpperCase();
  return { name: DEMO_ACTOR.name, initials: member?.initials || fromName };
}

function targets(engagementId: string): [SignoffTargetType, string][] {
  const seen = new Set<string>();
  const out: [SignoffTargetType, string][] = [];
  for (const e of events) {
    if (e.engagementId !== engagementId) continue;
    const k = `${e.event.target_type}|${e.event.target_key}`;
    if (seen.has(k)) continue;
    seen.add(k);
    out.push([e.event.target_type, e.event.target_key]);
  }
  return out;
}

const BASE = "^/engagements/(?<id>[^/]+)/signoffs";

export const signoffRoutes: DemoRoute[] = [
  {
    method: "GET",
    path: new RegExp(`${BASE}$`),
    handle: ({ params }) => ({ items: targets(params.id).map(([t, k]) => stateOf(params.id, t, k)!) }),
  },
  {
    method: "GET",
    path: new RegExp(`${BASE}/history$`),
    handle: ({ params, query }) => {
      const type = query.get("target_type");
      const key = query.get("target_key");
      if (type !== null && !TYPES.includes(type as SignoffTargetType)) demoError(422, "invalid_target_type");
      if (key !== null && !KEY.test(key)) demoError(422, "invalid_target_key");
      return {
        items: events
          .filter((e) => e.engagementId === params.id && (type === null || e.event.target_type === type) && (key === null || e.event.target_key === key))
          .slice(0, 5000)
          .map((e) => e.event),
      };
    },
  },
  {
    method: "POST",
    path: new RegExp(`${BASE}$`),
    handle: ({ params, body }): SignoffState => {
      const b = (body ?? {}) as Record<string, unknown>;
      const type = b.target_type as SignoffTargetType;
      const key = b.target_key as string;
      if (!TYPES.includes(type)) demoError(422, "invalid_target_type");
      if (typeof key !== "string" || !KEY.test(key)) demoError(422, "invalid_target_key");
      if (type === "page" && !PAGES.includes(key)) demoError(422, "invalid_target_key");
      if (b.action !== "sign" && b.action !== "cancel") demoError(422, "invalid_action");
      const note = typeof b.note === "string" ? b.note.trim() || null : b.note == null ? null : "";
      if (note === "" || (note && note.length > 500)) demoError(422, "invalid_note");
      const current = stateOf(params.id, type, key);
      if (b.action === "sign") {
        // A stale sign-off is signed again in one step; a current one is not signed twice.
        if (current?.signed && !current.stale) throw new ApiError(409, "already_signed", { detail: "already_signed", current }, null);
        if ((type === "calc_line" || type === "evidence_line") && !buildTree(null).lines.some((l) => l.key === key)) demoError(404, "line_not_found");
      } else if (!current?.signed) {
        demoError(409, "not_signed");
      }
      const who = signer();
      const event: SignoffEvent = {
        id: `sgn-${Date.now().toString(36)}-${(seq++).toString(36)}`,
        target_type: type,
        target_key: key,
        action: b.action === "sign" ? "signed" : "cancelled",
        role: "reviewer",
        user_id: DEMO_USER_ID,
        name: who.name,
        initials: who.initials,
        note,
        at: new Date().toISOString(),
      };
      // Signing over a stale sign-off writes its cancel and the new one together, as the server does.
      const replaced: SignoffEvent[] = b.action === "sign" && current?.signed ? [{ ...event, id: `${event.id}-c`, action: "cancelled" }] : [];
      events = [...events, ...replaced.map((e) => ({ engagementId: params.id, event: e })), { engagementId: params.id, event, ...(b.action === "sign" ? { parts: { ...demoParts() } } : {}) }];
      return stateOf(params.id, type, key)!;
    },
  },
];
