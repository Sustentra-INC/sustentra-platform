import type { EngagementConfig } from "../types";

/**
 * Fixture engagement: Cascade Provisions Co., a three-facility food
 * manufacturer, 2025 reporting year. Regulation and methodology are stored as
 * real values here (and are live selectors on Setup) — nothing downstream
 * assumes SB 253.
 */
export const engagementConfig: EngagementConfig = {
  clientName: "Cascade Provisions Co.",
  engagementId: "ENG-CASCADE-2025",
  engagementName: "2025 GHG assurance",
  reportingPeriod: {
    start: "2025-01-01",
    end: "2025-12-31",
  },
  facilities: [
    { facilityId: "facility-tualatin", name: "Tualatin Plant", address: "1200 Industrial Way, Tualatin, OR 97062" },
    { facilityId: "facility-kent", name: "Kent Cannery", address: "450 Valley Freight Rd, Kent, WA 98032", accountNumbers: ["GRG-77120"] },
    { facilityId: "facility-modesto", name: "Modesto Bottling", address: "88 Orchard Park Dr, Modesto, CA 95354" },
  ],
  regulation: "California Senate Bill 253",
  regulationJurisdiction:
    "California Senate Bill 253: Climate Corporate Data Accountability Act (California, USA)",
  methodology: "GHG Protocol Corporate Standard",
  dataScope: "Scope 1 & 2",
  assuranceStandard: "ISO 14064-3",
  materialityThreshold: "5%",
  conclusionType: "GHG assurance",
  assuranceLevel: "Limited assurance",
  boundaryApproach: "Operational control",
  scopeBoundaryStatement:
    "Electricity, stationary and mobile combustion, and supporting corporate inventory evidence for in-scope facilities.",
  clientContact: {
    name: "Dana Whitfield",
    email: "dana.whitfield@cascadeprovisions.example",
    company: "Cascade Provisions Co.",
  },
  engagementTeam: [
    { name: "M. Osei", login: "mosei", initials: "MO", title: "Engagement Manager" },
    { name: "R. Iqbal", login: "riqbal", initials: "RI", title: "Senior Associate" },
    { name: "T. Brandt", login: "tbrandt", initials: "TB", title: "Associate" },
    { name: "L. Chen", login: "lchen", initials: "LC" },
  ],
  signedInLogin: "mosei",
  verifierEmail: "m.osei@verifier.example",
};
