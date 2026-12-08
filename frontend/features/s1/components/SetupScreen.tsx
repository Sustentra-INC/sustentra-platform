"use client";

import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";

import { IconBuilding, IconPin, IconPlus, IconTrash } from "./icons";

import { SHOW_SETUP_DATA_POINTS, SHOW_SETUP_FACILITIES } from "../constants/features";
import type { ClientContact, EngagementConfig, FacilityOption, TeamMember } from "../types";
import type { InScopeField } from "../types/scope";
import type { VehicleTypeOption } from "../api/recalculation";
import { MAX_CONTACTS, type SetupErrorPlace } from "../api/engagements";
import { avatarTone, initials } from "../utils/personAvatar";
import { DateRangePicker } from "./DateRangePicker";
import { Dropdown } from "./Dropdown";
import { InfoTip } from "./InfoTip";
import { SaveStatus, type SetupSaveInfo } from "./SetupSaveStatus";
import { TeamMemberPicker, type TeamDirectory } from "./TeamMemberPicker";
import { SetupVehicleGroups } from "./SetupVehicleGroups";
import { ZipRegionHint } from "./ZipRegionHint";
import { FacilityNumbersField } from "./FacilityNumbersField";
import { numbersOf, sharedNumberNote, sharedNumbers } from "../utils/facilityNumbers";

/**
 * Engagement setup (screen 0), one page. Records what the engagement covers so every later page
 * knows which data points apply: the engagement details, the client contacts (the first one
 * receives the requests), the engagement team, then the facilities and the in-scope data points.
 * Facilities are a hard precondition for Supporting documents; the client contact and the team
 * are preconditions for Requests. Regulation and methodology are real selectors: nothing
 * downstream assumes SB 253, and no deadlines are derived here.
 *
 * In-scope data points: on live data the rows are the reported data points of the GHG Required
 * Data workbook (rows carry ``workbookRow``); a data point set out of scope shows on Verification
 * results as not in scope and is left out of coverage and materiality. The fixture demo keeps its
 * placeholder rows.
 */

const REGULATION_OPTIONS = [
  {
    short: "California Senate Bill 253",
    full: "California Senate Bill 253: Climate Corporate Data Accountability Act (California, USA)",
  },
  {
    // Official statute title unconfirmed — jurisdiction only until confirmed.
    short: "New York Part 253",
    full: "New York Part 253 (New York, USA)",
  },
];

const METHODOLOGY_OPTIONS = ["GHG Protocol Corporate Standard"];
// Scope 3 is not calculated, so it is not offered (realness audit, M8). An engagement saved with another scope keeps
// showing its saved choice until it is changed.
const DATA_SCOPE_OPTIONS = ["Scope 1 & 2"];
const ASSURANCE_STANDARD_OPTIONS = ["ISO 14064-3"];
const ASSURANCE_LEVEL_SEG = [
  { value: "Limited assurance", label: "Limited" },
  { value: "Reasonable assurance", label: "Reasonable" },
];
const DEFAULT_MATERIALITY = "5%";
const MATERIALITY_ERROR = "Enter a number above 0 and up to 100, with at most 4 decimals.";
/** Longest initials a team member can have (the API takes 1-4 letters). */
const INITIAL_MAX = 4;

const LAYER_LABEL: Record<InScopeField["layer"], string> = {
  general: "General",
  scope1: "Scope 1",
  scope2: "Scope 2",
};

let facilitySeq = 0;
/** A new facility's id: unique within the engagement, stable once saved. */
function newFacilityId(): string {
  facilitySeq += 1;
  return `facility-${Date.now().toString(36)}-${facilitySeq}`;
}

let teamSeq = 0;
/** A team row's id on this page: the row is keyed by it, so editing its name keeps focus (a login can repeat while typed). */
function newTeamRowId(): string {
  teamSeq += 1;
  return `member-${teamSeq}`;
}

/** A row key for a client contact the server hasn't given an id yet. Never sent: the server makes the id. */
function newContactRowId(): string {
  teamSeq += 1;
  return `contact-${teamSeq}`;
}

export function SetupScreen({
  engagement,
  onChange,
  inScopeFields,
  onInScopeChange,
  picker,
  gridRegions,
  lookupZip,
  foundFacilities = [],
  vehicleReference,
  teamDirectory,
  save,
  readOnly = false,
}: {
  engagement: EngagementConfig;
  onChange: (next: EngagementConfig) => void;
  inScopeFields: InScopeField[];
  onInScopeChange: (fields: InScopeField[]) => void;
  /** Backend mode: choose / create the engagement being edited (S1-BE-002). */
  picker?: ReactNode;
  /** Live data (backend mode). */
  backend?: boolean;
  /** eGRID subregions to pick a facility's grid region from (backend mode). */
  gridRegions?: { code: string; name: string }[];
  /** eGRID subregions for a ZIP code (backend mode), to suggest each facility's grid region. */
  lookupZip?: (zip: string) => Promise<string[]>;
  /** Facilities named on uploaded bills that match no Engagement setup facility yet. */
  foundFacilities?: { name: string; address: string | null }[];
  /** The fuels and vehicle types a vehicle group is chosen from (backend mode); without them the section is hidden. */
  vehicleReference?: { fuels: string[]; types: VehicleTypeOption[] };
  /** Backend mode: the company's people. The team is picked from them (or invited) instead of typed. */
  teamDirectory?: TeamDirectory;
  /** Whether Engagement setup's edits are saved. Without it no save state shows. */
  save?: SetupSaveInfo;
  /** Sustentra staff (provider_admin) can read Setup but not change it: every field is disabled. */
  readOnly?: boolean;
}) {
  // Why some vehicle groups are not saved, reported by that section.
  const [vehicleProblem, setVehicleProblem] = useState<string | null>(null);
  const shownSave = useMemo<SetupSaveInfo | undefined>(
    () => (save && vehicleProblem ? { ...save, problems: { ...save.problems, vehicles: vehicleProblem } } : save),
    [save, vehicleProblem]
  );
  const reportVehicleProblem = useCallback((problem: string | null) => setVehicleProblem(problem), []);
  const set = (patch: Partial<EngagementConfig>) => onChange({ ...engagement, ...patch });
  // Live data: the rows are the workbook's data points, each with its workbook row.
  const live = inScopeFields.some((f) => f.workbookRow !== undefined);
  const team = engagement.engagementTeam ?? [];
  const contacts = clientContacts(engagement);
  const inScope = inScopeFields.filter((f) => f.inScope).length;
  const setupComplete = Boolean(engagement.clientName);
  // A refused save's message shows under the field it is about. For a contact or member field, that is the row last
  // edited (the server checks only the entries that changed).
  const saveError = save?.error ?? null;
  const errorAt = (place: SetupErrorPlace) => (saveError?.place === place ? saveError.message : null);
  const [lastContact, setLastContact] = useState(0);
  // One key per contact row: the server's id, or a temporary one for a new row. It stays the row's key after a save
  // gives the row its id, so removing a contact never moves another row's fields, focus or error.
  const [contactKeys, setContactKeys] = useState<string[]>(() => contacts.map((c) => c.id ?? newContactRowId()));
  const [lastMember, setLastMember] = useState(0);

  // "Add contact" focuses the new row's Name once it is on the page.
  const contactNames = useRef<(HTMLInputElement | null)[]>([]);
  const focusContact = useRef<number | null>(null);
  useEffect(() => {
    if (focusContact.current === null) return;
    contactNames.current[focusContact.current]?.focus();
    focusContact.current = null;
  });

  function addFacility(seed?: { name: string; address: string | null }) {
    const id = newFacilityId();
    set({
      facilities: [
        ...engagement.facilities,
        { facilityId: id, name: seed?.name ?? "New facility", ...(seed?.address ? { address: seed.address } : {}) },
      ],
    });
  }
  function patchFacility(facilityId: string, patch: Partial<FacilityOption>) {
    set({ facilities: engagement.facilities.map((f) => (f.facilityId === facilityId ? { ...f, ...patch } : f)) });
  }
  function removeFacility(facilityId: string) {
    set({ facilities: engagement.facilities.filter((f) => f.facilityId !== facilityId) });
  }

  // Every contact is saved (clientContacts); the first is also clientContact, which Requests sends to.
  function setContacts(next: ClientContact[]) {
    set({ clientContact: next[0], clientContacts: next });
  }
  function patchContact(index: number, patch: Partial<ClientContact>) {
    setLastContact(index);
    // A first contact typed in from nothing starts with the client's company, as before.
    const fresh = !engagement.clientContact && !engagement.clientContacts?.length;
    setContacts(
      contacts.map((c, i) => (i === index ? { ...c, ...(fresh && i === 0 ? { company: engagement.clientName } : {}), ...patch } : c))
    );
  }
  function addContact() {
    if (contacts.length >= MAX_CONTACTS) return;
    setContacts([...contacts, { name: "", email: "", company: "" }]);
    setContactKeys([...contactKeys, newContactRowId()]);
    focusContact.current = contacts.length;
  }

  function setTeam(next: TeamMember[]) {
    set({ engagementTeam: next });
  }

  return (
    <section className="s1-content s1-setup">
      <header className="s1-ws-header">
        <div className="s1-ws-header__id">
          <h1>Engagement setup</h1>
          <InfoTip label="Engagement setup">
            What this engagement covers, who the client contacts are, and who is on the team.
          </InfoTip>
          <span className={`s1-state ${setupComplete ? "s1-state--resolved" : "s1-state--open"}`}>
            {setupComplete ? "Setup complete" : "Setup incomplete"}
          </span>
        </div>
        {shownSave && !readOnly ? (
          <div className="s1-setup-savebar">
            <SaveStatus info={shownSave} />
            <button
              className="s1-button s1-button--pri"
              type="button"
              disabled={shownSave.state === "saving"}
              onClick={shownSave.onSaveNow}
            >
              Save changes
            </button>
          </div>
        ) : null}
      </header>

      {picker}

      {readOnly && engagement.engagementId ? (
        <p className="s1-muted s1-setup-readonly">Sustentra staff can view Engagement setup but not change it.</p>
      ) : null}

      {/* Section cards. Only shown once an engagement is selected in backend mode. */}
      {picker && !engagement.engagementId ? null : (
        <fieldset className="s1-setup-fields" disabled={readOnly}>
          <SetupCard
            title="Engagement details"
            tip="The company being assured, the period it reports on, the rules it reports under, and the assurance the opinion is issued at."
            aside={<SaveStatus info={shownSave} section="company" />}
          >
            <div className="s1-setup-grid">
              <label className="s1-setup-field">
                <span className="s1-field-label">Engagement name</span>
                <input
                  className="s1-input"
                  value={engagement.engagementName ?? ""}
                  maxLength={200}
                  onChange={(e) => set({ engagementName: e.target.value })}
                />
              </label>
              <label className="s1-setup-field">
                <span className="s1-field-label">Company name</span>
                <input className="s1-input" value={engagement.clientName} onChange={(e) => set({ clientName: e.target.value })} />
              </label>
              <div className="s1-setup-field">
                <span id="setup-rp-label" className="s1-field-label">Reporting period</span>
                <DateRangePicker
                  start={engagement.reportingPeriod.start}
                  end={engagement.reportingPeriod.end}
                  onChange={(s, e) => set({ reportingPeriod: { start: s, end: e } })}
                  labelId="setup-rp-label"
                />
                {errorAt("period") ? (
                  <span className="s1-field-error" role="alert">{errorAt("period")}</span>
                ) : null}
              </div>
              <div className="s1-setup-field">
                <span id="setup-regulation-label" className="s1-field-label">Regulation</span>
                <Dropdown
                  value={engagement.regulation ?? ""}
                  onChange={(v) => {
                    const opt = REGULATION_OPTIONS.find((o) => o.short === v);
                    if (opt) set({ regulation: opt.short, regulationJurisdiction: opt.full });
                  }}
                  options={REGULATION_OPTIONS.map((o) => ({ value: o.short, label: o.short, description: o.full }))}
                  placeholder="Choose a regulation"
                  labelId="setup-regulation-label"
                  descriptionInTrigger={false}
                />
              </div>
              <div className="s1-setup-field">
                <span id="setup-methodology-label" className="s1-field-label">Methodology</span>
                <Dropdown
                  value={engagement.methodology ?? METHODOLOGY_OPTIONS[0]}
                  onChange={(v) => set({ methodology: v })}
                  options={METHODOLOGY_OPTIONS.map((m) => ({ value: m, label: m }))}
                  labelId="setup-methodology-label"
                />
              </div>
              <div className="s1-setup-field">
                <span id="setup-standard-label" className="s1-field-label">Assurance standard</span>
                <Dropdown
                  value={engagement.assuranceStandard ?? ASSURANCE_STANDARD_OPTIONS[0]}
                  onChange={(v) => set({ assuranceStandard: v })}
                  options={ASSURANCE_STANDARD_OPTIONS.map((o) => ({ value: o, label: o }))}
                  labelId="setup-standard-label"
                />
              </div>
              <SegmentedField
                id="setup-datascope-label"
                label="Data scope"
                options={[...DATA_SCOPE_OPTIONS, ...(engagement.dataScope && !DATA_SCOPE_OPTIONS.includes(engagement.dataScope) ? [engagement.dataScope] : [])].map((v) => ({ value: v, label: v }))}
                value={engagement.dataScope ?? DATA_SCOPE_OPTIONS[0]}
                onChange={(v) => set({ dataScope: v })}
              />
              <SegmentedField
                id="setup-level-label"
                label="Assurance level"
                options={ASSURANCE_LEVEL_SEG}
                value={engagement.assuranceLevel ?? ""}
                onChange={(v) => set({ assuranceLevel: v })}
              />
              <MaterialityField
                stored={engagement.materialityThreshold ?? DEFAULT_MATERIALITY}
                onSave={(v) => set({ materialityThreshold: v })}
                serverError={errorAt("materiality")}
              />
            </div>
          </SetupCard>

          <SetupCard
            title="Client contacts"
            count={contacts.length}
            tip="The people at the client the requests go to."
            aside={<SaveStatus info={shownSave} section="contacts" />}
          >
            <div className="s1-people">
              <div className="s1-people__head s1-people__row--contact" aria-hidden="true">
                <span className="s1-people__avatar" />
                <span>Name</span>
                <span>Email</span>
                <span>Company</span>
                <span />
              </div>
              {contacts.map((c, i) => (
                <div className="s1-people__row s1-people__row--contact" key={contactKeys[i] ?? c.id ?? `contact-at-${i}`}>
                  <PersonAvatar name={c.name} />
                  <input
                    ref={(el) => {
                      contactNames.current[i] = el;
                    }}
                    className="s1-input s1-people__name"
                    aria-label="Name"
                    placeholder="Name"
                    title={c.name || undefined}
                    value={c.name}
                    onChange={(e) => patchContact(i, { name: e.target.value })}
                  />
                  <input
                    className="s1-input"
                    type="email"
                    aria-label="Email"
                    placeholder="Email"
                    title={c.email || undefined}
                    value={c.email}
                    onChange={(e) => patchContact(i, { email: e.target.value })}
                  />
                  <input
                    className="s1-input"
                    aria-label="Company"
                    placeholder="Company"
                    title={c.company || undefined}
                    value={c.company}
                    onChange={(e) => patchContact(i, { company: e.target.value })}
                  />
                  <input
                    className="s1-input s1-people__title"
                    aria-label="Title"
                    placeholder="Title"
                    title={c.title || undefined}
                    value={c.title ?? ""}
                    onChange={(e) => patchContact(i, { title: e.target.value })}
                  />
                  <input
                    className="s1-input s1-people__phone"
                    type="tel"
                    aria-label="Phone"
                    placeholder="Phone"
                    title={c.phone || undefined}
                    value={c.phone ?? ""}
                    onChange={(e) => patchContact(i, { phone: e.target.value })}
                  />
                  {i === lastContact && errorAt("contact-name") ? (
                    <span className="s1-field-error s1-people__error s1-people__error--c2" role="alert">{errorAt("contact-name")}</span>
                  ) : null}
                  {i === lastContact && errorAt("contact-email") ? (
                    <span className="s1-field-error s1-people__error s1-people__error--c3" role="alert">{errorAt("contact-email")}</span>
                  ) : null}
                  <RemoveButton
                    label={`Remove ${c.name || "contact"}`}
                    blockedReason={contacts.length === 1 ? "At least one contact" : undefined}
                    onRemove={() => {
                      setLastContact(Math.max(0, i - 1));
                      setContacts(contacts.filter((_, j) => j !== i));
                      setContactKeys(contactKeys.filter((_, j) => j !== i));
                    }}
                  />
                </div>
              ))}
              <button
                className="s1-button s1-button--soft s1-people__add"
                type="button"
                aria-disabled={contacts.length >= MAX_CONTACTS || undefined}
                title={contacts.length >= MAX_CONTACTS ? `At most ${MAX_CONTACTS} contacts` : undefined}
                onClick={addContact}
              >
                <IconPlus size={15} aria-hidden="true" /> Add contact
              </button>
              <p className="s1-people__note">Contacts added here also get access to the Requests portal.</p>
            </div>
          </SetupCard>

          <SetupCard
            title="Engagement team"
            count={team.length}
            tip="Who can raise a request or examine a result. Typically up to four people."
            aside={<SaveStatus info={shownSave} section="team" />}
          >
            <TeamRows
              key={engagement.engagementId}
              team={team}
              setTeam={setTeam}
              directory={teamDirectory}
              lastMember={lastMember}
              onEditMember={setLastMember}
              errorAt={errorAt}
            />
          </SetupCard>

          {SHOW_SETUP_FACILITIES ? (
            <SetupCard
              title="Facilities"
              count={engagement.facilities.length}
              tip="Bills are matched to a facility by its name or street address. A bill that matches neither is matched by the account or meter numbers listed here. The grid region sets the factor for its electricity (Scope 2, location-based)."
              aside={<SaveStatus info={shownSave} section="facilities" />}
            >
              <div className="s1-people">
                {engagement.facilities.length ? (
                  <div className="s1-fac">
                    {engagement.facilities.map((f) => (
                      <div className="s1-fac__row" key={f.facilityId}>
                        <span aria-hidden="true" className="s1-fac__icon">
                          <IconBuilding size={18} />
                        </span>
                        <input
                          className="s1-input s1-fac__name"
                          aria-label="Facility name"
                          value={f.name}
                          onChange={(e) => patchFacility(f.facilityId, { name: e.target.value })}
                        />
                        <div className="s1-fac__address-wrap">
                          <IconPin size={16} aria-hidden="true" />
                          <input
                            className="s1-input s1-input--bare"
                            aria-label="Street address"
                            placeholder="e.g. 15 State Street, Albany, NY"
                            value={f.address ?? ""}
                            onChange={(e) => patchFacility(f.facilityId, { address: e.target.value })}
                          />
                        </div>
                        {gridRegions ? (
                          <>
                            <span id={`grl-${f.facilityId}`} className="s1-sr-only">Grid region</span>
                            <div className="s1-fac__region-wrap">
                              <Dropdown
                                value={f.gridRegion ?? ""}
                                onChange={(v) => patchFacility(f.facilityId, { gridRegion: v || undefined })}
                                options={[
                                  { value: "", label: "Not set" },
                                  ...gridRegions.map((r) => ({ value: r.code, label: `${r.code} · ${r.name}` })),
                                ]}
                                placeholder="Not set"
                                labelId={`grl-${f.facilityId}`}
                              />
                            </div>
                          </>
                        ) : null}
                        <RemoveButton label={`Remove ${f.name || "facility"}`} onRemove={() => removeFacility(f.facilityId)} />
                        {gridRegions && lookupZip ? (
                          <ZipRegionHint
                            address={f.address}
                            region={f.gridRegion}
                            lookup={lookupZip}
                            onUse={(code) => patchFacility(f.facilityId, { gridRegion: code })}
                          />
                        ) : null}
                        <FacilityNumbersField
                          kind="account"
                          facilityName={f.name}
                          values={numbersOf(f, "account")}
                          onChange={(accountNumbers) => patchFacility(f.facilityId, { accountNumbers })}
                        />
                        <FacilityNumbersField
                          kind="meter"
                          facilityName={f.name}
                          values={numbersOf(f, "meter")}
                          onChange={(meterNumbers) => patchFacility(f.facilityId, { meterNumbers })}
                        />
                      </div>
                    ))}
                  </div>
                ) : null}
                {sharedNumbers(engagement.facilities).length ? (
                  <ul className="s1-fac__notes" aria-label="Numbers on more than one facility">
                    {sharedNumbers(engagement.facilities).map((shared) => (
                      <li key={`${shared.kind}:${shared.value}`}>{sharedNumberNote(shared)}</li>
                    ))}
                  </ul>
                ) : null}
                {foundFacilities.length ? (
                  <div className="s1-fac__found">
                    <span className="s1-fac__found-label">Found on uploaded bills</span>
                    <ul>
                      {foundFacilities.map((found) => (
                        <li key={`${found.name}|${found.address ?? ""}`}>
                          <div className="s1-fac__found-row">
                            <span>
                              {found.name}
                              {found.address ? <span className="s1-muted"> · {found.address}</span> : null}
                            </span>
                            <button
                              className="s1-button s1-button--soft s1-button--compact"
                              type="button"
                              onClick={() => addFacility(found)}
                            >
                              Add as facility
                            </button>
                          </div>
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
                <button className="s1-button s1-button--soft s1-people__add" type="button" onClick={() => addFacility()}>
                  <IconPlus size={15} aria-hidden="true" /> Add facility
                </button>
              </div>
            </SetupCard>
          ) : null}

          {vehicleReference ? (
            <SetupVehicleGroups
              key={engagement.engagementId}
              engagement={engagement}
              onChange={onChange}
              fuels={vehicleReference.fuels}
              types={vehicleReference.types}
              save={shownSave}
              onProblem={reportVehicleProblem}
            />
          ) : null}

          {/* In-scope data points: the workbook's reported data points (live), placeholders (demo) */}
          {SHOW_SETUP_DATA_POINTS ? (
            <SetupCard
              title="In-scope data points"
              tip={
                <>
                  The reported data points of the client&rsquo;s inventory. Turn one off if the client doesn&rsquo;t report it: it
                  then shows as not in scope on Verification and is left out of coverage and materiality.
                </>
              }
              aside={
                <span className="s1-points-chip">
                  <span className="s1-points-chip__bar" aria-hidden="true">
                    <span
                      className="s1-points-chip__fill"
                      style={{ width: `${Math.round((inScope / Math.max(inScopeFields.length, 1)) * 100)}%` }}
                    />
                  </span>
                  {inScope} of {inScopeFields.length} in scope
                </span>
              }
            >
              <div className="s1-points-wrap">
                <table className="s1-points-table">
                  <colgroup>
                    <col style={{ width: "var(--points-col-toggle)" }} />
                    <col />
                    <col style={{ width: "var(--points-col-scope)" }} />
                    <col style={{ width: "var(--points-col-req)" }} />
                    {live ? <col style={{ width: "var(--points-col-ev)" }} /> : null}
                    <col style={{ width: "var(--points-col-ev)" }} />
                  </colgroup>
                  <thead>
                    <tr>
                      <th>In scope</th>
                      <th>Data point</th>
                      <th>Scope</th>
                      <th>Requirement</th>
                      {live ? <th>Workbook row</th> : null}
                      <th>{live ? "How it is checked" : "Evidence"}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {inScopeFields.map((field, i) => (
                      <tr key={field.methodologyFieldId} className={field.inScope ? undefined : "is-off"}>
                        <td>
                          <label className="s1-switch">
                            <input
                              type="checkbox"
                              role="switch"
                              checked={field.inScope}
                              aria-label={`In scope: ${field.label}`}
                              onChange={(e) =>
                                onInScopeChange(inScopeFields.map((f, j) => (j === i ? { ...f, inScope: e.target.checked } : f)))
                              }
                            />
                            <span className="s1-switch__track" aria-hidden="true" />
                          </label>
                        </td>
                        <td>{field.label}</td>
                        <td>
                          <span className={`s1-scope-chip s1-scope-chip--${field.layer}`}>
                            <span className="s1-scope-chip__dot" aria-hidden="true" />
                            {LAYER_LABEL[field.layer]}
                          </span>
                        </td>
                        <td>{field.requirementLevel ?? "None"}</td>
                        {live ? (
                          <>
                            <td className="s1-num s1-muted">{field.workbookRow}</td>
                            <td className="s1-muted">{field.checkedBy}</td>
                          </>
                        ) : (
                          <td>
                            <span className="s1-evidence">
                              <span className="s1-evidence__dot" aria-hidden="true" />
                              {field.completenessStatus ?? "Pending"}
                            </span>
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </SetupCard>
          ) : null}
        </fieldset>
      )}
    </section>
  );
}

/** The client contacts, the first one being clientContact (which older engagements carry alone). */
export function clientContacts(engagement: EngagementConfig): ClientContact[] {
  if (engagement.clientContacts?.length) return engagement.clientContacts;
  return [engagement.clientContact ?? { name: "", email: "", company: "" }];
}

/** The first `loginN` no team member has: a removed member's login is never handed to someone else's row. */
export function unusedLogin(team: TeamMember[]): string {
  const taken = new Set(team.map((m) => m.login));
  let n = 1;
  while (taken.has(`login${n}`)) n += 1;
  return `login${n}`;
}

/** The engagement team in the W-03 row look (name, initial, title, login). Each row has an id of its own (never saved) and is
 *  keyed by it, so editing a row keeps the cursor in the field. In backend mode members are picked from the company's
 *  people (or invited) instead of typed, and an invited member's row says so. */
function TeamRows({
  team,
  setTeam,
  directory,
  lastMember,
  onEditMember,
  errorAt,
}: {
  team: TeamMember[];
  setTeam: (next: TeamMember[]) => void;
  directory?: TeamDirectory;
  /** The row last edited, where a refused save's message for a member field shows. */
  lastMember: number;
  onEditMember: (index: number) => void;
  errorAt: (place: SetupErrorPlace) => string | null;
}) {
  const [ids, setIds] = useState<string[]>(() => team.map(() => newTeamRowId()));
  const patchMember = (index: number, patch: Partial<TeamMember>) => {
    onEditMember(index);
    setTeam(team.map((m, i) => (i === index ? { ...m, ...patch } : m)));
  };
  // The directory could not be read: members are typed in, as before, with a short line saying why.
  const picking = directory && !directory.error;
  const invited = (m: TeamMember) =>
    directory?.members.find((p) => p.email.toLowerCase() === m.login.toLowerCase())?.status === "invited";
  return (
    <div className="s1-people">
      {team.length > 0 && (
        <div className="s1-people__head s1-people__row--team" aria-hidden="true">
          <span className="s1-people__avatar" />
          <span>Name</span>
          <span>Initial</span>
          <span>Title</span>
          <span>Login</span>
          <span />
        </div>
      )}
      {team.map((m, i) => (
        <div className="s1-people__row s1-people__row--team" key={ids[i] ?? `member-${i}`}>
          <PersonAvatar name={m.name} initial={m.initials} />
          <input
            className="s1-input s1-people__name"
            aria-label="Name"
            placeholder="Name"
            title={invited(m) ? "Invited. Joins the team's sign-ins once they accept." : m.name || undefined}
            value={m.name}
            onChange={(e) => patchMember(i, { name: e.target.value })}
          />
          <input
            className="s1-input s1-people__initial"
            aria-label="Initial"
            placeholder={initials(m.name)}
            maxLength={INITIAL_MAX}
            value={m.initials ?? initials(m.name)}
            onChange={(e) => patchMember(i, typedInitials(e.target.value))}
          />
          <input
            className="s1-input"
            aria-label="Title"
            placeholder="e.g. Senior Associate"
            title={m.title || undefined}
            value={m.title ?? ""}
            onChange={(e) => patchMember(i, { title: e.target.value })}
          />
          {/* A member picked from the company's people signs in with that account: their login is not typed over. */}
          <input
            className="s1-input s1-num"
            aria-label="Login"
            placeholder="login"
            title={m.login || undefined}
            value={m.login}
            readOnly={Boolean(m.userId)}
            onChange={(e) => patchMember(i, { login: e.target.value })}
          />
          {i === lastMember
            ? (
                [
                  ["member-name", "s1-people__error--c2"],
                  ["member-initials", "s1-people__error--c3"],
                  ["member-title", "s1-people__error--c4"],
                ] as const
              ).map(([place, column]) =>
                errorAt(place) ? (
                  <span key={place} className={`s1-field-error s1-people__error ${column}`} role="alert">{errorAt(place)}</span>
                ) : null
              )
            : null}
          <RemoveButton
            label={`Remove ${m.name}`}
            onRemove={() => {
              onEditMember(Math.max(0, i - 1));
              setIds(ids.filter((_, j) => j !== i));
              setTeam(team.filter((_, j) => j !== i));
            }}
          />
        </div>
      ))}
      {picking ? (
        <TeamMemberPicker
          directory={directory}
          taken={team.map((m) => m.login)}
          onPick={(member) => {
            onEditMember(team.length);
            setIds([...ids, newTeamRowId()]);
            setTeam([...team, member]);
          }}
        />
      ) : (
        <button
          className="s1-button s1-button--soft s1-people__add"
          type="button"
          onClick={() => {
            setIds([...ids, newTeamRowId()]);
            setTeam([...team, { name: "New member", login: unusedLogin(team) }]);
          }}
        >
          <IconPlus size={15} aria-hidden="true" /> Add member
        </button>
      )}
      {directory?.error ? <p className="s1-people__note" role="alert">{directory.error}</p> : null}
    </div>
  );
}

/** What typing in the Initial field saves: letters only (the API refuses digits and punctuation), upper-case, at
 *  most 4, as the API's `initials`. Emptied, the field leaves them to the server, which derives them from the name. */
export function typedInitials(text: string): Pick<TeamMember, "initials" | "initialsDerived"> {
  const letters = Array.from(text.normalize("NFC").replace(/[^\p{L}]/gu, "").toUpperCase()).slice(0, INITIAL_MAX).join("");
  return letters ? { initials: letters, initialsDerived: false } : { initials: undefined, initialsDerived: undefined };
}

/** Valid materiality, as the API accepts it (else 422 invalid_materiality, which blocks every Setup save): a number
 *  above 0 and up to 100 with at most 4 decimals, no exponent. Stored as "7.5%". */
export function materialityFromInput(text: string): string | null {
  const trimmed = text.trim();
  if (!/^(\d+(\.\d{0,4})?|\.\d{1,4})$/.test(trimmed)) return null;
  const n = Number(trimmed);
  if (!Number.isFinite(n) || n <= 0 || n > 100) return null;
  return `${n}%`;
}

function SetupCard({
  title,
  count,
  tip,
  aside,
  children,
}: {
  title: string;
  count?: number;
  tip: ReactNode;
  aside?: ReactNode;
  children: ReactNode;
}) {
  const headingId = useId();
  return (
    <section className="s1-setup-card" aria-labelledby={headingId}>
      <div className="s1-setup-card__col-left">
        <h2 id={headingId}>
          {title}
          {count !== undefined ? <span className="s1-heading-count">{count}</span> : null}
          <InfoTip label={title}>{tip}</InfoTip>
        </h2>
        {aside}
      </div>
      <div className="s1-setup-card__col-right">{children}</div>
    </section>
  );
}

function PersonAvatar({ name, initial }: { name: string; initial?: string }) {
  const shown = initial?.trim() || initials(name);
  return (
    <span
      className={`s1-team-avatar s1-team-avatar--lg s1-people__avatar s1-team-avatar--${name.trim() ? avatarTone(name) : 3}`}
      aria-hidden="true"
    >
      {shown}
    </span>
  );
}

/** Trash button at the end of a row. `blockedReason` keeps it focusable but inert, with the reason as its tooltip. */
function RemoveButton({ label, blockedReason, onRemove }: { label: string; blockedReason?: string; onRemove: () => void }) {
  return (
    <button
      className="s1-button s1-button--icon"
      type="button"
      aria-label={label}
      aria-disabled={blockedReason ? true : undefined}
      title={blockedReason}
      onClick={() => {
        if (!blockedReason) onRemove();
      }}
    >
      <IconTrash size={16} aria-hidden="true" />
    </button>
  );
}

/** Materiality as a number with a fixed "%": invalid input shows the error and is not saved. */
function MaterialityField({ stored, onSave, serverError }: { stored: string; onSave: (value: string) => void; serverError?: string | null }) {
  const [draft, setDraft] = useState<string | null>(null);
  const shown = draft ?? stored.replace(/\s*%\s*$/, "");
  const invalid = (draft !== null && materialityFromInput(draft) === null) || Boolean(serverError);
  // Saved when the field is left or Enter is pressed, so a half-typed number ("12" on the way to
  // "120") is never stored. An invalid entry keeps its error and the last valid value stays.
  function commit() {
    const valid = draft === null ? null : materialityFromInput(draft);
    if (!valid) return;
    if (valid !== stored) onSave(valid);
    setDraft(null);
  }
  return (
    <div className="s1-setup-field">
      <label htmlFor="setup-materiality" className="s1-field-label">Materiality threshold</label>
      <div className={`s1-setup-pct${invalid ? " is-invalid" : ""}`}>
        <input
          id="setup-materiality"
          className="s1-input s1-input--bare"
          type="text"
          inputMode="decimal"
          value={shown}
          aria-invalid={invalid || undefined}
          aria-describedby={invalid ? "setup-materiality-error" : undefined}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === "Enter") commit();
          }}
        />
        <span className="s1-setup-pct__suffix" aria-hidden="true">%</span>
      </div>
      {invalid ? (
        <span id="setup-materiality-error" className="s1-field-error" role="alert">
          {draft !== null && materialityFromInput(draft) === null ? MATERIALITY_ERROR : serverError}
        </span>
      ) : null}
    </div>
  );
}

function SegmentedField({
  id,
  label,
  options,
  value,
  onChange,
}: {
  id: string;
  label: string;
  options: { value: string; label: string }[];
  value: string;
  onChange: (v: string) => void;
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const selectedIdx = options.findIndex((o) => o.value === value);

  function handleKeyDown(e: React.KeyboardEvent) {
    const cur = selectedIdx < 0 ? 0 : selectedIdx;
    let next = -1;
    if (e.key === "ArrowRight" || e.key === "ArrowDown") next = (cur + 1) % options.length;
    else if (e.key === "ArrowLeft" || e.key === "ArrowUp") next = (cur - 1 + options.length) % options.length;
    if (next < 0) return;
    e.preventDefault();
    onChange(options[next].value);
    refs.current[next]?.focus();
  }

  return (
    <div className="s1-setup-field">
      <span id={id} className="s1-field-label">{label}</span>
      <div
        className="s1-ws-factabs s1-ws-factabs--seg"
        role="radiogroup"
        aria-labelledby={id}
        onKeyDown={handleKeyDown}
      >
        {options.map((opt, i) => (
          <button
            key={opt.value}
            ref={(el) => { refs.current[i] = el; }}
            type="button"
            role="radio"
            aria-checked={opt.value === value}
            className={`s1-ws-factab${opt.value === value ? " is-on" : ""}`}
            tabIndex={i === selectedIdx || (selectedIdx < 0 && i === 0) ? 0 : -1}
            onClick={() => onChange(opt.value)}
          >
            {opt.label}
          </button>
        ))}
      </div>
    </div>
  );
}
