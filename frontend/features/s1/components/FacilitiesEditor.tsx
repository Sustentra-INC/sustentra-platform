"use client";

import { IconBuilding, IconPin, IconPlus, IconTrash } from "./icons";

import type { FacilityShares } from "../api/methodologyReview";
import type { EngagementConfig, FacilityOption } from "../types";
import { numbersOf, sharedNumberNote, sharedNumbers } from "../utils/facilityNumbers";
import { Dropdown } from "./Dropdown";
import { FacilityNumbersField } from "./FacilityNumbersField";
import { ZipRegionHint } from "./ZipRegionHint";

/**
 * The facility list: name, street address, grid region, account and meter numbers. It feeds document placement and
 * Scope 2, and is edited on Methodology review (the "Facilities in the organizational boundary" box). Edits go
 * through the engagement, so they save with the rest of Engagement setup's data.
 *
 * PRO-20: with `shares` (Methodology review), each row has a Share (%) cell under a header that names the approach, the
 * "Changed from" / "Corrected from" labels, and one Accept for the whole list. A plain placeholder for Debo to restyle.
 */

const pct = (n: number) => `${Number(n.toFixed(4))}%`;

/** The facility's key as the server keys its share (`calculation_lines.facility_anchor_id`): its id, else `name-<slug>`. */
export function facilityAnchor(f: Pick<FacilityOption, "facilityId" | "name">): string {
  if (f.facilityId) return f.facilityId;
  const slug = f.name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60).replace(/-+$/, "");
  return `name-${slug || "none"}`;
}

let facilitySeq = 0;
/** A new facility's id: unique within the engagement, stable once saved. */
function newFacilityId(): string {
  facilitySeq += 1;
  return `facility-${Date.now().toString(36)}-${facilitySeq}`;
}

export function FacilitiesEditor({
  engagement,
  onChange,
  gridRegions,
  lookupZip,
  foundFacilities = [],
  readOnly = false,
  shares,
  onAcceptShares,
}: {
  engagement: EngagementConfig;
  onChange: (next: EngagementConfig) => void;
  /** eGRID subregions to pick a facility's grid region from (backend mode). */
  gridRegions?: { code: string; name: string }[];
  /** eGRID subregions for a ZIP code (backend mode), to suggest each facility's grid region. */
  lookupZip?: (zip: string) => Promise<string[]>;
  /** Facilities named on uploaded bills that match no facility yet. */
  foundFacilities?: { name: string; address: string | null }[];
  readOnly?: boolean;
  /** The share column (Methodology review only): the server's view of the list. */
  shares?: FacilityShares;
  /** The one Accept for the whole share list. */
  onAcceptShares?: () => void;
}) {
  const set = (facilities: FacilityOption[]) => onChange({ ...engagement, facilities });
  function addFacility(seed?: { name: string; address: string | null }) {
    set([...engagement.facilities, { facilityId: newFacilityId(), name: seed?.name ?? "New facility", ...(seed?.address ? { address: seed.address } : {}) }]);
  }
  const patchFacility = (facilityId: string, patch: Partial<FacilityOption>) =>
    set(engagement.facilities.map((f) => (f.facilityId === facilityId ? { ...f, ...patch } : f)));
  const removeFacility = (facilityId: string) => set(engagement.facilities.filter((f) => f.facilityId !== facilityId));
  const shared = sharedNumbers(engagement.facilities);
  const equity = shares?.approach === "Equity Share";
  const shareHeader = shares?.approach ? `Share (${shares.approach})` : "Share (%)";
  const shareRow = (f: FacilityOption) => shares?.rows.find((r) => r.facilityId === facilityAnchor(f));

  return (
    <fieldset className="s1-fac-set" disabled={readOnly}>
      <div className="s1-people">
        {engagement.facilities.length ? (
          <div className="s1-fac">
            {shares ? <div className="s1-fac__share-head">{shareHeader}</div> : null}
            {engagement.facilities.map((f) => (
              <div className="s1-fac__row" key={f.facilityId}>
                <span aria-hidden="true" className="s1-fac__icon">
                  <IconBuilding size={18} />
                </span>
                <input className="s1-input s1-fac__name" aria-label="Facility name" value={f.name} onChange={(e) => patchFacility(f.facilityId, { name: e.target.value })} />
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
                        options={[{ value: "", label: "Not set" }, ...gridRegions.map((r) => ({ value: r.code, label: `${r.code} · ${r.name}` }))]}
                        placeholder="Not set"
                        labelId={`grl-${f.facilityId}`}
                      />
                    </div>
                  </>
                ) : null}
                {shares ? (
                  <div className="s1-fac__share">
                    {equity ? (
                      <input
                        className="s1-input"
                        type="number"
                        min={0}
                        max={100}
                        step="any"
                        aria-label={`${shareHeader}, ${f.name || "facility"}`}
                        value={f.sharePct ?? ""}
                        onChange={(e) => {
                          const n = e.target.value === "" ? undefined : Number(e.target.value);
                          patchFacility(f.facilityId, { sharePct: n !== undefined && Number.isFinite(n) ? n : undefined });
                        }}
                      />
                    ) : (
                      <span aria-label={`${shareHeader}, ${f.name || "facility"}`}>{pct(shareRow(f)?.sharePct ?? 100)}</span>
                    )}
                    {shareRow(f)?.changedFromPct != null ? <span className="s1-muted">Changed from {pct(shareRow(f)!.changedFromPct!)}</span> : null}
                    {shareRow(f)?.correctedFromPct != null ? <span className="s1-muted">Corrected from {pct(shareRow(f)!.correctedFromPct!)}</span> : null}
                  </div>
                ) : null}
                <button className="s1-button s1-button--icon" type="button" aria-label={`Remove ${f.name || "facility"}`} onClick={() => removeFacility(f.facilityId)}>
                  <IconTrash size={16} aria-hidden="true" />
                </button>
                {gridRegions && lookupZip ? (
                  <ZipRegionHint address={f.address} region={f.gridRegion} lookup={lookupZip} onUse={(code) => patchFacility(f.facilityId, { gridRegion: code })} />
                ) : null}
                <FacilityNumbersField kind="account" facilityName={f.name} values={numbersOf(f, "account")} onChange={(accountNumbers) => patchFacility(f.facilityId, { accountNumbers })} />
                <FacilityNumbersField kind="meter" facilityName={f.name} values={numbersOf(f, "meter")} onChange={(meterNumbers) => patchFacility(f.facilityId, { meterNumbers })} />
              </div>
            ))}
          </div>
        ) : null}
        {shared.length ? (
          <ul className="s1-fac__notes" aria-label="Numbers on more than one facility">
            {shared.map((s) => (
              <li key={`${s.kind}:${s.value}`}>{sharedNumberNote(s)}</li>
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
                    <button className="s1-button s1-button--soft s1-button--compact" type="button" onClick={() => addFacility(found)}>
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
        {shares && shares.state !== "no_approach" && engagement.facilities.length ? (
          shares.state === "accepted" ? (
            <span className="s1-fac__share-state">Accepted</span>
          ) : onAcceptShares ? (
            <button className="s1-button s1-button--compact" type="button" onClick={onAcceptShares}>
              Accept
            </button>
          ) : null
        ) : null}
      </div>
    </fieldset>
  );
}
