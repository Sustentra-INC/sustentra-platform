import { api, ApiError } from "../../../lib/api";
import type { ClientContact, EngagementConfig, FacilityOption, TeamMember } from "../types";
import type { AcceptedFacilityList, FacilityDraft } from "../types/engagement";

/**
 * Workpaper engagements (S1-BE-002): stored by the API in Postgres, scoped to the
 * signed-in user's org. The Setup screen edits one; uploads and the Evidence
 * Workspace use its id.
 */

export interface BackendEngagement {
  id: string;
  org_id: string;
  name: string;
  client_name: string | null;
  reporting_period_start: string | null;
  reporting_period_end: string | null;
  status: "active" | "archived";
  settings: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  /** On the answer to a save: why its facility changes were not taken, in one sentence. */
  facilities_not_saved?: string | null;
}

/** Setup fields the API keeps in `settings` (same names as EngagementConfig). */
export const SETTINGS_KEYS = [
  "facilities",
  "regulation",
  "regulationJurisdiction",
  "conclusionType",
  "assuranceLevel",
  "boundaryApproach",
  "scopeBoundaryStatement",
  "methodology",
  "clientContact",
  "clientContacts",
  "engagementTeam",
  "verifierEmail",
  "dataScope",
  "assuranceStandard",
  "materialityThreshold",
  // Not a Setup field, but PATCH replaces `settings`, so it must round-trip or a Setup save wipes it.
  "recalculation",
  "outOfScopeDataPoints",
  "facilityDraft",
  "facilityList",
] as const satisfies readonly (keyof EngagementConfig)[];

/** Read from `settings` but never sent back. The reviewers' Evidence lines change only through the Evidence
 *  actions (the server keeps them and ignores a save's copy), so a Setup save from a stale tab cannot undo them. */
const READ_ONLY_KEYS = ["evidenceLines", "evidenceFolders", "evidenceLevel2Names"] as const satisfies readonly (keyof EngagementConfig)[];

/** Kept by the server whatever a save sends (changed only by their own routes), and the key it derives itself. A save
 *  leaves them out: the server keeps the stored ones. */
const NOT_SENT = ["evidenceLines", "evidenceFolders", "evidenceLevel2Names", "requestCategories", "facilityShares", "materialityThresholdPct"];

/** Most client contacts an engagement can have (the API refuses more). */
export const MAX_CONTACTS = 25;

export interface EngagementPayload {
  name: string;
  client_name: string | null;
  reporting_period_start: string | null;
  reporting_period_end: string | null;
  settings: Record<string, unknown>;
}

/** The GWP set is chosen in Methodology review; an old save may still carry the retired input, which the
 *  server now refuses. It is dropped on the way in and out. */
function withoutRetiredGwp(value: unknown): unknown {
  if (!value || typeof value !== "object" || Array.isArray(value) || !("gwp_set" in value)) return value;
  const { gwp_set: _retired, ...rest } = value as Record<string, unknown>;
  void _retired;
  return rest;
}

export function engagementFromBackend(row: BackendEngagement): EngagementConfig {
  const settings = row.settings ?? {};
  const text = (key: string) => (typeof settings[key] === "string" ? (settings[key] as string) : "");
  const config: EngagementConfig = {
    engagementId: row.id,
    engagementName: row.name,
    clientName: row.client_name ?? "",
    reportingPeriod: { start: row.reporting_period_start ?? "", end: row.reporting_period_end ?? "" },
    facilities: Array.isArray(settings.facilities) ? (settings.facilities as EngagementConfig["facilities"]) : [],
    regulation: text("regulation"),
    conclusionType: text("conclusionType"),
    assuranceLevel: text("assuranceLevel"),
    boundaryApproach: text("boundaryApproach"),
    scopeBoundaryStatement: text("scopeBoundaryStatement"),
  };
  for (const key of [...SETTINGS_KEYS, ...READ_ONLY_KEYS]) {
    if (key in config) continue;
    // Every key is set, even when the server has none, so an answer laid over the page's copy also clears.
    const value = settings[key] === null ? undefined : settings[key];
    (config as unknown as Record<string, unknown>)[key] = key === "recalculation" ? withoutRetiredGwp(value) : value;
  }
  // The read view: the contacts as a list (an older single contact is a one-entry list, with an id), the first
  // being clientContact; the materiality as the server worked it out.
  if (Array.isArray(settings.clientContacts) && settings.clientContacts.length) {
    config.clientContacts = settings.clientContacts as ClientContact[];
    config.clientContact = config.clientContacts[0];
  }
  if (typeof settings.materialityThresholdPct === "number") config.materialityThreshold = `${settings.materialityThresholdPct}%`;
  return config;
}

/** A new contact (no id yet) that can't be saved yet: it needs a name and an email first. Left out of a save. */
export function contactIncomplete(contact: ClientContact): boolean {
  return !contact.id && (!contact.name.trim() || !contact.email.trim());
}

/** The facility list's settings: a save sends one only when this page changed it, and the server keeps the stored one
 *  otherwise, so an unrelated save never carries an older copy (PRO-121). */
const FACILITY_KEYS: ReadonlySet<string> = new Set(["facilities", "facilityDraft", "facilityList"]);
/** Of an accepted facility: only an Accept changes these. */
const FIXED_FIELDS = ["facilityId", "name", "listKey"];

const facilitiesOf = (settings: Record<string, unknown>) => (Array.isArray(settings.facilities) ? (settings.facilities as FacilityOption[]) : []);
const draftOf = (draft: FacilityDraft | null | undefined) => (draft ? { signature: draft.signature, facilities: draft.facilities } : null);

/** What this page changed in the facility list since the server's last answer (`base`). Of an accepted list, only the
 *  changed fields of the changed facilities (null clears one), so a colleague's newer value of another field stays. */
function facilityEdits(config: EngagementConfig, base: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  const before = facilitiesOf(base);
  if (!config.facilityList) {
    if (sameShape(config.facilities) !== sameShape(before)) out.facilities = config.facilities;
  } else {
    const changed = config.facilities.flatMap((facility) => {
      const mine = facility as unknown as Record<string, unknown>;
      const was = (before.find((f) => f.facilityId === facility.facilityId) ?? {}) as Record<string, unknown>;
      const fields = [...new Set([...Object.keys(mine), ...Object.keys(was)])].filter((k) => !FIXED_FIELDS.includes(k) && sameShape(mine[k]) !== sameShape(was[k]));
      return fields.length ? [{ facilityId: facility.facilityId, ...Object.fromEntries(fields.map((k) => [k, mine[k] ?? null])) }] : [];
    });
    if (changed.length) out.facilities = changed;
  }
  const saved = base.facilityDraft as FacilityDraft | null | undefined;
  if (config.facilityDraft && sameShape(draftOf(config.facilityDraft)) !== sameShape(draftOf(saved))) {
    out.facilityDraft = { ...draftOf(config.facilityDraft), ...(saved?.rev ? { was: saved.rev } : {}) };
  }
  if (Object.keys(out).length && config.facilityList) out.facilityList = config.facilityList;
  return out;
}

/** Whether this page has facility changes the server's last answer (`base`) does not have. */
export function facilitiesEdited(config: EngagementConfig, base: Record<string, unknown>): boolean {
  return Object.keys(facilityEdits(config, base)).length > 0;
}

/**
 * The page's copy after the server answered (`now`), when its last answer before was `before`: what this page changed
 * stays, and everything else becomes the server's. A list accepted in between replaces the page's (`lost`: the page had
 * changes to the old one).
 */
export function rebaseFacilities(
  config: EngagementConfig,
  before: Record<string, unknown>,
  now: Record<string, unknown>,
  refused = false
): { config: EngagementConfig; lost: boolean } {
  const edited = facilitiesEdited(config, before);
  const theirs = {
    facilities: facilitiesOf(now),
    facilityList: (now.facilityList ?? undefined) as EngagementConfig["facilityList"],
    facilityDraft: (now.facilityDraft ?? undefined) as FacilityDraft | undefined,
  };
  const replaced = sameShape(config.facilityList ?? null) !== sameShape(theirs.facilityList ?? null);
  let next = theirs;
  if (!replaced && !refused && edited) {
    const edits = facilityEdits(config, before);
    const changed = new Map(((edits.facilities as Record<string, unknown>[] | undefined) ?? []).map((f) => [f.facilityId, f]));
    next = {
      ...theirs,
      facilities: !edits.facilities
        ? theirs.facilities
        : !config.facilityList
          ? config.facilities
          : theirs.facilities.map((f) => {
              const mine = changed.get(f.facilityId);
              return mine ? (Object.fromEntries(Object.entries({ ...f, ...mine }).filter(([, v]) => v !== null)) as unknown as FacilityOption) : f;
            }),
      facilityDraft: edits.facilityDraft ? config.facilityDraft : theirs.facilityDraft,
    };
  }
  const same =
    sameShape([config.facilities, config.facilityList ?? null, config.facilityDraft ?? null]) ===
    sameShape([next.facilities, next.facilityList ?? null, next.facilityDraft ?? null]);
  return { config: same ? config : { ...config, ...next }, lost: edited && (replaced || refused) };
}

/** `row` with the facility list of `last` when that one was accepted later: an answer from before an Accept, or one
 *  that arrives late, never brings back the list it replaced. */
export function withLaterList(row: BackendEngagement, last: BackendEngagement | undefined): BackendEngagement {
  const at = (r: BackendEngagement | undefined) => (r?.settings?.facilityList as AcceptedFacilityList | undefined)?.at ?? "";
  if (!last || at(row) >= at(last)) return row;
  const { facilities, facilityList, facilityDraft } = last.settings;
  return { ...row, settings: { ...row.settings, facilities, facilityList, facilityDraft } };
}

/**
 * What a save sends. PATCH replaces `settings` as a whole, so it is the complete `settings` of the server's last
 * answer (`base`, from GET or the previous PATCH) with the page's edits laid over it: a key this page doesn't know is
 * sent back as it came. The facility list goes only when this page changed it. Entries go back with their ids. A new contact with no name or email yet stays on the page.
 */
export function engagementToBackend(config: EngagementConfig, base: Record<string, unknown> = {}): EngagementPayload {
  const settings: Record<string, unknown> = { ...base };
  for (const key of NOT_SENT) delete settings[key];
  for (const key of SETTINGS_KEYS) {
    if (FACILITY_KEYS.has(key)) continue;
    const value = config[key];
    if (value === undefined) delete settings[key];
    else settings[key] = key === "recalculation" ? withoutRetiredGwp(value) : value;
  }
  for (const key of FACILITY_KEYS) delete settings[key];
  Object.assign(settings, facilityEdits(config, base));
  if (config.clientContacts) {
    const contacts = config.clientContacts.filter((c) => !contactIncomplete(c));
    settings.clientContacts = contacts;
    // The older single-contact shape, which the server mirrors from the first contact anyway.
    if (contacts[0]) settings.clientContact = { name: contacts[0].name, email: contacts[0].email, company: contacts[0].company };
    else delete settings.clientContact;
  }
  return {
    name: (config.engagementName ?? "").trim() || config.clientName.trim() || "Untitled engagement",
    client_name: config.clientName.trim() || null,
    reporting_period_start: config.reportingPeriod.start || null,
    reporting_period_end: config.reportingPeriod.end || null,
    settings,
  };
}

/** A reason the config cannot be saved yet, or null. */
export function engagementSaveProblem(config: EngagementConfig): string | null {
  const { start, end } = config.reportingPeriod;
  if (start && end && end < start) return "The reporting period ends before it starts.";
  return null;
}

/**
 * What a Setup save sends. Each section saves on its own: one that cannot be saved yet (a reporting period that ends
 * before it starts) keeps the value the server has, and the rest of the page is saved. `problems` says which
 * sections were held back and why.
 */
export function setupSavePayload(
  config: EngagementConfig,
  saved: EngagementConfig | null
): { payload: EngagementConfig; problems: Partial<Record<"company" | "contacts", string>> } {
  const problems: Partial<Record<"company" | "contacts", string>> = {};
  let payload = config;
  const periodProblem = engagementSaveProblem(config);
  if (periodProblem) {
    payload = { ...payload, reportingPeriod: saved?.reportingPeriod ?? { start: "", end: "" } };
    problems.company = periodProblem;
  }
  // A new contact is saved once it has a name and an email (engagementToBackend leaves it out until then).
  if (config.clientContacts?.some((c) => contactIncomplete(c) && (c.name.trim() || c.email.trim() || c.company.trim() || c.title?.trim() || c.phone?.trim()))) {
    problems.contacts = "A new contact needs a name and an email.";
  }
  return { payload, problems };
}

/** One spelling for two equal values, whatever order their keys came in. */
function sameShape(value: unknown): string {
  return JSON.stringify(value, (_key, v: unknown) =>
    v && typeof v === "object" && !Array.isArray(v)
      ? Object.fromEntries(Object.entries(v as Record<string, unknown>).sort(([a], [b]) => a.localeCompare(b)))
      : v
  );
}

/**
 * True when a Setup save would send exactly what the server last answered (`saved`): the same name, client, period
 * and settings. Such a save changes nothing, so it is not sent (it would only add a "changed Setup" row to the
 * Activity log). Any difference, or a doubt, is a save.
 */
export function setupSaveChangesNothing(config: EngagementConfig, saved: BackendEngagement): boolean {
  const body = engagementToBackend(config, saved.settings);
  const kept: Record<string, unknown> = { ...saved.settings };
  for (const key of [...NOT_SENT, ...FACILITY_KEYS]) delete kept[key];
  return (
    body.name === saved.name &&
    (body.client_name ?? null) === (saved.client_name ?? null) &&
    (body.reporting_period_start ?? null) === (saved.reporting_period_start ?? null) &&
    (body.reporting_period_end ?? null) === (saved.reporting_period_end ?? null) &&
    sameShape(body.settings) === sameShape(kept)
  );
}

export async function listEngagements(): Promise<BackendEngagement[]> {
  return (await api<{ items: BackendEngagement[] }>("/engagements")).items;
}

export function createEngagement(name: string): Promise<BackendEngagement> {
  return api<BackendEngagement>("/engagements", { method: "POST", body: { name: name.trim() } });
}

/** A fresh copy of one engagement (Setup reads it when it opens). */
export function getEngagement(id: string): Promise<BackendEngagement> {
  return api<BackendEngagement>(`/engagements/${encodeURIComponent(id)}`);
}

/** PATCH with the complete settings: `base` is the `settings` of the server's last answer for this engagement. */
export function saveEngagement(config: EngagementConfig, base?: Record<string, unknown>): Promise<BackendEngagement> {
  return api<BackendEngagement>(`/engagements/${encodeURIComponent(config.engagementId)}`, {
    method: "PATCH",
    body: engagementToBackend(config, base),
  });
}

/**
 * Takes what the server gave the entries a save sent: ids for new contacts and team members, and the team's
 * initials. Used while newer edits are waiting, so they keep what is typed and send the ids back next time (a new
 * contact without its id would be sent again as new). Contacts match by email, members by login.
 */
export function adoptSavedEntries(config: EngagementConfig, row: BackendEngagement): EngagementConfig {
  const saved = engagementFromBackend(row);
  const contactByEmail = new Map((saved.clientContacts ?? []).map((c) => [c.email.toLowerCase(), c]));
  const memberByLogin = new Map((saved.engagementTeam ?? []).map((m) => [m.login?.toLowerCase(), m]));
  const contacts = config.clientContacts?.map((c) => (c.id ? c : { ...c, id: contactByEmail.get(c.email.trim().toLowerCase())?.id }));
  const team = config.engagementTeam?.map((m): TeamMember => {
    if (m.id) return m;
    const match = memberByLogin.get(m.login?.toLowerCase());
    return match ? { ...m, id: match.id, initials: m.initials ?? match.initials, initialsDerived: m.initials ? m.initialsDerived : match.initialsDerived } : m;
  });
  return {
    ...config,
    ...(contacts ? { clientContacts: contacts.map((c) => (c.id ? c : withoutId(c))), clientContact: contacts[0] } : {}),
    ...(team ? { engagementTeam: team } : {}),
  };
}

function withoutId(contact: ClientContact): ClientContact {
  const { id: _none, ...rest } = contact;
  void _none;
  return rest;
}

/** Where a refused Setup save's message shows: under one field, under a section, or at the top of the page. */
export type SetupErrorPlace =
  | "materiality"
  | "period"
  | "contact-name"
  | "contact-email"
  | "contacts"
  | "member-name"
  | "member-initials"
  | "member-title"
  | "team"
  | "page";

export interface SetupSaveError {
  place: SetupErrorPlace;
  message: string;
}

const RELOAD = "Reload the page and try again.";
const SETUP_ERRORS: Record<string, SetupSaveError> = {
  invalid_materiality: { place: "materiality", message: "Enter a number above 0 and up to 100, with at most 4 decimals." },
  contact_name_required: { place: "contact-name", message: "Give the contact a name." },
  contact_name_invalid: { place: "contact-name", message: "A name is at most 120 characters." },
  contact_email_invalid: { place: "contact-email", message: "Enter a valid email address." },
  contact_email_duplicate: { place: "contact-email", message: "Another contact already has this email." },
  contact_field_invalid: { place: "contacts", message: "Company, title and phone are at most 120 characters each." },
  too_many_contacts: { place: "contacts", message: `An engagement can have at most ${MAX_CONTACTS} client contacts.` },
  contacts_invalid: { place: "contacts", message: `The contacts couldn't be saved. ${RELOAD}` },
  contact_id_invalid: { place: "contacts", message: `The contacts couldn't be saved. ${RELOAD}` },
  team_name_required: { place: "member-name", message: "Give the member a name." },
  team_name_invalid: { place: "member-name", message: "This name can't be saved." },
  team_initials_invalid: { place: "member-initials", message: "Initials are 1 to 4 letters." },
  team_initials_required: { place: "member-initials", message: "Initials are 1 to 4 letters." },
  team_title_invalid: { place: "member-title", message: "This title can't be saved." },
  team_email_invalid: { place: "team", message: "A member's email isn't valid." },
  team_login_invalid: { place: "team", message: "A member's sign-in isn't valid." },
  team_user_not_in_org: { place: "team", message: "That person isn't an active user of your company." },
  too_many_team_members: { place: "team", message: "An engagement team can have at most 50 people." },
  team_invalid: { place: "team", message: `The team couldn't be saved. ${RELOAD}` },
  team_id_invalid: { place: "team", message: `The team couldn't be saved. ${RELOAD}` },
  settings_too_large: { place: "page", message: "Setup is too large to save. Remove some entries and try again." },
};

/** A 422 from a Setup save, as the message to show and where; null for any other failure. */
export function setupSaveError(error: unknown): SetupSaveError | null {
  if (!(error instanceof ApiError) || error.status !== 422) return null;
  const detail = (error.body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") {
    if (SETUP_ERRORS[detail]) return SETUP_ERRORS[detail];
    if (/reporting_period_end/.test(detail)) return { place: "period", message: "The reporting period ends before it starts." };
    return { place: "page", message: detail };
  }
  // R-6: a data scope the server refuses ({code, message}); its sentence shows as sent.
  const refusal = detail as { code?: unknown; message?: unknown } | null | undefined;
  if (refusal && ["scope3_not_available", "data_scope_invalid", "facility_list_too_large"].includes(String(refusal.code)) && typeof refusal.message === "string") {
    return { place: "page", message: refusal.message };
  }
  return { place: "page", message: error.detail };
}

// --- the engagement this browser last worked on -------------------------------------

const LAST_KEY = "sustentra.s1.engagementId";

export function rememberEngagement(id: string): void {
  try {
    window.localStorage.setItem(LAST_KEY, id);
  } catch {
    // Storage blocked: the most recently updated engagement opens instead.
  }
}

function rememberedEngagement(): string | null {
  try {
    return window.localStorage.getItem(LAST_KEY);
  } catch {
    return null;
  }
}

/** The remembered engagement if it is still in the list, else the most recently updated. */
export function pickEngagement(items: BackendEngagement[]): BackendEngagement | null {
  const remembered = rememberedEngagement();
  return items.find((item) => item.id === remembered) ?? items[0] ?? null;
}
