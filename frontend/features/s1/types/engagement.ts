import type { EvidenceFolderSetting, EvidenceLineSetting } from "../api/evidenceTree";

export interface Actor {
  id: string;
  name: string;
  actorType: "preparer" | "reviewer" | "client" | "system";
}

export interface FacilityOption {
  /** PRO-121: the joint venture's %, from the company's documents or the reviewer (Financial Control). */
  jointVenturePct?: number;
  /** PRO-121: the name the company's list gives it, kept so a later list matches it again. */
  listKey?: string;
  /** PRO-121: added by a reviewer, not by the company's documents. */
  added?: boolean;
  facilityId: string;
  name: string;
  /** Street address, used to match bills to this facility. */
  address?: string;
  /** eGRID subregion for purchased electricity (Scope 2 location-based). */
  gridRegion?: string;
  /** Optional account numbers on the client's bills for this facility (provisional, see utils/facilityNumbers.ts). */
  accountNumbers?: string[];
  /** Optional meter numbers, same pattern. */
  meterNumbers?: string[];
  /** The facility's share (%, 0-100), read only under Equity Share (PRO-20). */
  sharePct?: number;
  /** PRO-121: a share other than 100 chosen under a control approach. It counts once the list is accepted under that approach. */
  controlShare?: { approach: string; pct: number };
}

/** A client contact (the API's `clientContacts` entry). The first one is the recipient of every request. */
export interface ClientContact {
  /** The server's id (32 hex). Sent back unchanged; left out for a new contact. */
  id?: string;
  name: string;
  email: string;
  company: string;
  title?: string;
  phone?: string;
  /** Their client portal access: worked out by the server, never typed and never stored in settings. */
  portal?: ContactPortal;
}

export interface ContactPortal {
  status: "none" | "invited" | "active" | "revoked";
  userId: string | null;
  invitedAt: string | null;
  lastLoginAt: string | null;
}

/** A member of the engagement team, selectable as "raised by" on a request. */
export interface TeamMember {
  /** The chosen display name. */
  name: string;
  /** The login that saved the action; stored alongside the chosen name. The member's key. */
  login: string;
  /** Short initials, 1-4 letters, e.g. "MO" (the API's `initials`). When missing the server derives them from the name. */
  initials?: string;
  /** Set by the server: true while the initials are the ones it derived from the name. Sent back unchanged. */
  initialsDerived?: boolean;
  /** The server's id for this entry (32 hex). Sent back unchanged; left out for a new member. */
  id?: string;
  /** Role on the engagement, e.g. "Senior Associate". */
  title?: string;
  /** The person's email, from the company directory. */
  email?: string;
  /** The company user this member is (an active user of the org), from the directory. */
  userId?: string;
}

/** The reviewer's saved edits of the suggested facility list. */
export interface FacilityDraft {
  signature: string;
  facilities: FacilityOption[];
  /** The names (`listKey`) of the company's facilities the reviewer removed. */
  removed?: string[];
}

/** The record of the facility list's Accept, written by the server. */
export interface AcceptedFacilityList {
  signature: string;
  by?: string;
  at: string;
}

export interface EngagementConfig {
  clientName: string;
  engagementId: string;
  /** The engagement's own name, shown in the Setup picker (S1-BE-002). */
  engagementName?: string;
  reportingPeriod: {
    start: string;
    end: string;
  };
  facilities: FacilityOption[];
  /** PRO-121: the reviewer's edits of the suggested facility list before its Accept. */
  facilityDraft?: FacilityDraft;
  /** PRO-121: which of the company's lists `facilities` was accepted from (the server's record). */
  facilityList?: AcceptedFacilityList;
  regulation: string;
  conclusionType: string;
  assuranceLevel: string;
  boundaryApproach: string;
  scopeBoundaryStatement: string;

  // --- Revised-spec (09/16) additions, optional for back-compat. ---
  /** Regulation shown by full name + jurisdiction; drives the in-scope list. */
  regulationJurisdiction?: string;
  methodology?: string;
  /** Screen-4 precondition: one recipient for the whole engagement. Always the first of clientContacts. */
  clientContact?: ClientContact;
  /** Every client contact (up to 25), the first being clientContact. */
  clientContacts?: ClientContact[];
  /** Screen-4 precondition: the "raised by" options, typically up to four. */
  engagementTeam?: TeamMember[];
  /** The signed-in user's login, pre-selected as "raised by". */
  signedInLogin?: string;
  /** The signed-in user's display name, used when the engagement team is empty. */
  signedInName?: string;
  /** The verifier's own email — the "from" address for Request-by-email. */
  verifierEmail?: string;

  // --- Scope & assurance (Setup) additions, optional for back-compat. ---
  /** Which scopes the engagement covers, e.g. "Scope 1 & 2" or "Scope 1, 2, and 3". */
  dataScope?: string;
  /** The assurance standard applied, e.g. "ISO 14064-3". */
  assuranceStandard?: string;
  /** The materiality threshold as a percentage of total, e.g. "5%". */
  materialityThreshold?: string;

  /** Inputs the emissions recalculation needs that the evidence does not carry. */
  recalculation?: RecalculationSettings;
  /** Workbook data point keys the engagement does not cover (set in Setup's in-scope list). */
  outOfScopeDataPoints?: string[];
  /** Calculation lines a reviewer added in Evidence (the system's own lines are not stored). */
  evidenceLines?: EvidenceLineSetting[];
  /** Folders a reviewer made in Evidence Block 1 (summary documents). Changed only through the Evidence actions. */
  evidenceFolders?: EvidenceFolderSetting[];
  /** Fuels (Level 2) a reviewer renamed in Evidence, by `<category>:<level2>`. Changed only through the Evidence actions. */
  evidenceLevel2Names?: Record<string, { label: string; renamed_by?: string; renamed_at?: string }>;
}

/** A renewable energy certificate applied to the market-based Scope 2 total. */
export interface RecalculationCertificate {
  label: string;
  mwh: number;
}

/** Stored by the API under settings.recalculation; the backend validates every value. */
export interface RecalculationSettings {
  /** Facility id to eGRID subregion, e.g. { "fac-1": "NYUP" }: the `key` of the question in `needs_input`. The facility's
   *  name in older engagements, and the name on the bill for one that is not in the list. */
  grid_regions?: Record<string, string>;
  /** "stationary:<fuel code>" or "mobile:<fuel code>" to the EPA fuel name chosen for it. */
  fuel_choices?: Record<string, string>;
  certificates?: RecalculationCertificate[];
  /** Reported data point key to the client's reported value. */
  reported?: Record<string, number>;
  /** Refrigerant to the GWP entered from its safety data sheet, for gases the EPA Hub does not list. */
  /** Each entered under a GWP set (Methodology review's); a bare number is an AR5 value saved before sets were recorded. */
  refrigerant_gwps?: Record<string, number | { value: number; gwp_set: string }>;
  /** Which vehicles used each mobile fuel, for CH4 and N2O (workbook Eq 4 / Eq 5). */
  vehicle_groups?: VehicleGroupSetting[];
  /** Emission source (roll-up key) to the reviewer's reason the company has none: a true 0. */
  absent_sources?: Record<string, string>;
  /** Per-gas data point (workbook rows 23-28, 30-36) to the unit the company reported it in. */
  reported_units?: Record<string, "t" | "t CO2e">;
  /** Facility to the heat content (Btu per lb) of the steam it buys, for steam billed by weight. Keyed as `grid_regions`. */
  steam_heat_content?: Record<string, number>;
  /** Calculation line key to the company's reported total for it (t CO2e). */
  reported_lines?: Record<string, number>;
  /** Calculation line key to the company's annual activity, which the company side is computed from. */
  reported_activity?: Record<string, { quantity: number; unit: string }>;
  /** Facility id to its consolidated share, 0 to 100 (default 100). */
  consolidated_shares?: Record<string, number>;
}

/** One vehicle group: on-road by distance (and model year where the factor needs it),
 *  non-road by the fuel it used. */
export interface VehicleGroupSetting {
  /** The EPA Table 2 fuel of the reviewed records, e.g. "Diesel Fuel". */
  fuel: string;
  vehicle_type: string;
  /** The fuel as the CH4/N2O table names it, e.g. "Diesel", "Gasoline (4 stroke)". */
  factor_fuel_type: string;
  on_road: boolean;
  model_year?: number;
  distance?: number;
  distance_unit?: "mi" | "km";
  fuel_quantity?: number;
  fuel_unit?: "gal" | "L";
  label?: string;
  /** Set by the server when the group is created and kept through renames, reordering and removal of other
   *  groups. A mobile line is anchored on it. Send it back unchanged; a new group has none. */
  group_id?: string;
}
