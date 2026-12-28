/**
 * The engagement as the demo backend holds it, answered as staging does (engagement-setup.md): GET one engagement in
 * its read view, PATCH with the complete settings (new contacts and team members get ids, the team's initials are
 * derived when left out, Setup's rules refuse with the same codes), and the company's member directory.
 */
import { ApiError } from "../../../lib/api";
import { engagementConfig } from "../fixtures/engagementConfig";
import { engagementFromBackend, engagementToBackend, type BackendEngagement } from "../api/engagements";
import type { ClientContact, EngagementConfig, TeamMember } from "../types/engagement";
import { initials } from "../utils/personAvatar";
import { demoEngagement, setDemoEngagement } from "./state";
import type { DemoRoute } from "./types";

/** The demo's company (the member directory's org). */
export const DEMO_ORG_ID = "demo-org";
const DEMO_ORG_NAME = "Cascade Assurance Partners";

const DIRECTORY = [
  { id: "5d1c0000-0000-4000-8000-000000000101", email: "priya.natarajan@cascade-assurance.test", name: "Priya Natarajan", status: "active" as const },
  { id: "5d1c0000-0000-4000-8000-000000000102", email: "jonah.weiss@cascade-assurance.test", name: "Jonah Weiss", status: "active" as const },
  { id: "5d1c0000-0000-4000-8000-000000000103", email: "sofia.lund@cascade-assurance.test", name: "Sofia Lund", status: "active" as const },
  { id: "5d1c0000-0000-4000-8000-000000000104", email: "dana.okafor@cascade-assurance.test", name: "Dana Okafor", status: "invited" as const },
];

const unprocessable = (code: string): never => {
  throw new ApiError(422, code, { detail: code }, null);
};

/** A stable 32-hex id for an entry, as the server gives one. */
function demoId(seed: string): string {
  let a = 0x811c9dc5;
  let b = 0x01000193;
  for (const ch of seed) {
    a = Math.imul(a ^ ch.charCodeAt(0), 0x01000193) >>> 0;
    b = Math.imul(b ^ ch.charCodeAt(0), 0x5bd1e995) >>> 0;
  }
  const hex = (n: number) => n.toString(16).padStart(8, "0");
  return `${hex(a)}${hex(b)}${hex((a ^ b) >>> 0)}${hex(Math.imul(a, 31) >>> 0)}`;
}

const isEmail = (text: string) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(text);
const tooLong = (text: unknown) => typeof text === "string" && text.length > 120;

function current(): EngagementConfig {
  return demoEngagement() ?? engagementConfig;
}

function readContacts(config: EngagementConfig): ClientContact[] {
  const list = config.clientContacts?.length ? config.clientContacts : config.clientContact ? [config.clientContact] : [];
  return list.map((c) => ({ ...c, id: c.id ?? demoId(`contact:${c.email.toLowerCase()}`) }));
}

function readTeam(team: TeamMember[] = []): TeamMember[] {
  return team.map((m) => ({
    ...m,
    id: m.id ?? demoId(`team:${m.login}`),
    initials: m.initials || initials(m.name),
    initialsDerived: m.initials ? (m.initialsDerived ?? false) : true,
  }));
}

/** The engagement in its read view: contacts as a list with ids, the team with ids and initials, the materiality
 *  as a number. */
export function demoEngagementRow(config: EngagementConfig = current()): BackendEngagement {
  const { name, client_name, reporting_period_start, reporting_period_end, settings } = engagementToBackend({
    ...config,
    clientContacts: readContacts(config),
    engagementTeam: readTeam(config.engagementTeam),
  });
  const pct = Number.parseFloat(String(config.materialityThreshold ?? ""));
  return {
    id: config.engagementId,
    org_id: DEMO_ORG_ID,
    name,
    client_name,
    reporting_period_start,
    reporting_period_end,
    status: "active",
    settings: {
      ...settings,
      ...(config.evidenceLines ? { evidenceLines: config.evidenceLines } : {}),
      ...(config.evidenceFolders ? { evidenceFolders: config.evidenceFolders } : {}),
      ...(config.evidenceLevel2Names ? { evidenceLevel2Names: config.evidenceLevel2Names } : {}),
      ...(Number.isFinite(pct) ? { materialityThresholdPct: pct } : {}),
    },
    created_at: "2026-10-01T09:00:00Z",
    updated_at: new Date().toISOString(),
  };
}

function checkContacts(contacts: ClientContact[], stored: ClientContact[]): ClientContact[] {
  if (contacts.length > 25) unprocessable("too_many_contacts");
  const known = new Set(stored.map((c) => c.id));
  const emails = new Set<string>();
  return contacts.map((c) => {
    if (c.id && !known.has(c.id)) unprocessable("contact_id_invalid");
    const name = (c.name ?? "").trim();
    const email = (c.email ?? "").trim().toLowerCase();
    if (!name) unprocessable("contact_name_required");
    if (name.length > 120) unprocessable("contact_name_invalid");
    if (!isEmail(email)) unprocessable("contact_email_invalid");
    if (emails.has(email)) unprocessable("contact_email_duplicate");
    if (tooLong(c.company) || tooLong(c.title) || tooLong(c.phone)) unprocessable("contact_field_invalid");
    emails.add(email);
    return { ...c, name, email, id: c.id ?? demoId(`contact:${email}`) };
  });
}

function checkTeam(team: TeamMember[]): TeamMember[] {
  if (team.length > 50) unprocessable("too_many_team_members");
  return team.map((m) => {
    if (!m.name?.trim()) unprocessable("team_name_required");
    if (m.initials !== undefined && !/^\p{L}{1,4}$/u.test(m.initials)) unprocessable("team_initials_invalid");
    return m;
  });
}

function checkMateriality(value: unknown): void {
  if (value === undefined || value === null || value === "") return;
  const text = String(value).replace(/\s*%\s*$/, "");
  const n = Number(text);
  if (!/^\d+(\.\d{1,4})?$/.test(text) || !(n > 0) || n > 100) unprocessable("invalid_materiality");
}

function patch(id: string, body: Record<string, unknown>): BackendEngagement {
  const before = current();
  if (id !== before.engagementId) throw new ApiError(404, "Engagement not found.", { detail: "Engagement not found." }, null);
  const settings = (body.settings ?? {}) as Record<string, unknown>;
  const start = (body.reporting_period_start as string | null | undefined) ?? before.reportingPeriod.start;
  const end = (body.reporting_period_end as string | null | undefined) ?? before.reportingPeriod.end;
  if (start && end && end < start) {
    throw new ApiError(422, "reporting_period_end must not be before reporting_period_start", { detail: "reporting_period_end must not be before reporting_period_start" }, null);
  }
  checkMateriality(settings.materialityThreshold);
  const sent = engagementFromBackend({ ...demoEngagementRow(before), ...body, settings } as BackendEngagement);
  const contacts = checkContacts(sent.clientContacts ?? [], readContacts(before));
  const team = checkTeam(sent.engagementTeam ?? []);
  const next: EngagementConfig = {
    ...before,
    ...sent,
    // A save sends the facility list only when the page changed it.
    facilities: "facilities" in settings ? sent.facilities : before.facilities,
    facilityDraft: "facilityDraft" in settings ? sent.facilityDraft : before.facilityDraft,
    // Server-owned settings never change through a save.
    facilityList: before.facilityList,
    evidenceLines: before.evidenceLines,
    evidenceFolders: before.evidenceFolders,
    evidenceLevel2Names: before.evidenceLevel2Names,
    clientContacts: contacts,
    clientContact: contacts[0],
    engagementTeam: readTeam(team),
  };
  setDemoEngagement(next);
  return demoEngagementRow(next);
}

export const engagementRoutes: DemoRoute[] = [
  {
    method: "GET",
    path: /^\/engagements\/(?<id>[^/]+)$/,
    handle: ({ params }) => {
      if (params.id !== current().engagementId) throw new ApiError(404, "Engagement not found.", { detail: "Engagement not found." }, null);
      return demoEngagementRow();
    },
  },
  {
    method: "PATCH",
    path: /^\/engagements\/(?<id>[^/]+)$/,
    handle: ({ params, body }) => patch(params.id, (body ?? {}) as Record<string, unknown>),
  },
  {
    method: "GET",
    path: /^\/orgs\/(?<org>[^/]+)\/members$/,
    handle: ({ params, query }) => {
      if (params.org !== DEMO_ORG_ID) throw new ApiError(404, "Organization not found", { detail: "Organization not found" }, null);
      const q = (query.get("q") ?? "").trim().toLowerCase();
      const items = DIRECTORY.filter((m) => !q || m.email.includes(q) || m.name.toLowerCase().includes(q));
      return { org_name: DEMO_ORG_NAME, items };
    },
  },
];
