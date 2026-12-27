"use client";

import { useState } from "react";

import { IconBuilding, IconPin, IconTrash } from "./icons";

import type { FacilityList, FacilityShares, SourceAt } from "../api/methodologyReview";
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
 * PRO-121: facilities only come from the company's documents. While the list read from them (`list`, state
 * "pending") waits, the box shows it: its fields can be edited and a facility removed (saved as `facilityDraft`),
 * and the box's one Accept puts it in place of the facility list. There is no adding by hand.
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

const OPERATIONAL = "Operational Control";
const FINANCIAL = "Financial Control";

/** The share under a control approach (Claire, row 6): 0 or 100, or under Financial Control the joint venture's %. A
 *  share the approach does not allow is not read: 100 (the server's `consolidation_basis.effective`). */
function ControlShare({ facility, approach, label, onChange }: { facility: FacilityOption; approach: string; label: string; onChange: (patch: Partial<FacilityOption>) => void }) {
  const financial = approach === FINANCIAL;
  const venture = facility.jointVenturePct;
  const [marking, setMarking] = useState(false);
  const isVenture = financial && venture != null && facility.sharePct === venture;
  const value = marking || (isVenture && venture !== 0 && venture !== 100) ? "jv" : facility.sharePct === 0 ? "0" : "100";
  return (
    <>
      <Dropdown
        ariaLabel={label}
        value={value}
        onChange={(v) => {
          setMarking(v === "jv");
          if (v !== "jv") onChange({ sharePct: Number(v) });
          else if (venture != null) onChange({ sharePct: venture });
        }}
        options={[
          { value: "100", label: "100%" },
          { value: "0", label: "0%" },
          ...(financial ? [{ value: "jv", label: venture != null ? `${pct(venture)} (joint venture)` : "Joint venture" }] : []),
        ]}
      />
      {value === "jv" ? (
        <input
          className="s1-input"
          type="number"
          min={0}
          max={100}
          step="any"
          aria-label={`Joint venture %, ${facility.name || "facility"}`}
          value={venture ?? ""}
          onChange={(e) => {
            const n = e.target.value === "" ? undefined : Number(e.target.value);
            const next = n !== undefined && Number.isFinite(n) ? n : undefined;
            setMarking(true);
            onChange({ jointVenturePct: next, sharePct: next });
          }}
        />
      ) : null}
    </>
  );
}

export function FacilitiesEditor({
  engagement,
  onChange,
  gridRegions,
  lookupZip,
  readOnly = false,
  shares,
  list,
  onAccept,
  busy = false,
  onOpenDocument,
}: {
  engagement: EngagementConfig;
  onChange: (next: EngagementConfig) => void;
  /** eGRID subregions to pick a facility's grid region from (backend mode). */
  gridRegions?: { code: string; name: string }[];
  /** eGRID subregions for a ZIP code (backend mode), to suggest each facility's grid region. */
  lookupZip?: (zip: string) => Promise<string[]>;
  readOnly?: boolean;
  /** The share column (Methodology review only): the server's view of the list. */
  shares?: FacilityShares;
  /** The company's facility list as its documents give it (Methodology review only). */
  list?: FacilityList;
  /** The one Accept for the whole list; with the suggested list when it is the one waiting. */
  onAccept?: (suggested?: { signature: string; facilities: FacilityOption[] }) => void;
  /** An action is running (an Accept, for one): nothing can be changed or accepted meanwhile. */
  busy?: boolean;
  onOpenDocument?: (documentId: string, at?: SourceAt) => void;
}) {
  const pending = list?.state === "pending";
  // An accepted list is the company's: its names stand, and a change to the list comes with a new suggestion. It stays
  // so when its documents are removed or cannot be read.
  const locked = !pending && Boolean(engagement.facilityList);
  const draft = engagement.facilityDraft;
  const facilities: FacilityOption[] = !pending
    ? engagement.facilities
    : draft && draft.signature === list.signature
      ? draft.facilities
      : list.facilities.map(({ source: _source, ...facility }) => facility);
  const set = (next: FacilityOption[]) =>
    onChange(pending ? { ...engagement, facilityDraft: { signature: list.signature, facilities: next } } : { ...engagement, facilities: next });
  const patchFacility = (facilityId: string, patch: Partial<FacilityOption>) =>
    set(facilities.map((f) => (f.facilityId === facilityId ? { ...f, ...patch } : f)));
  const removeFacility = (facilityId: string) => set(facilities.filter((f) => f.facilityId !== facilityId));
  const shared = sharedNumbers(facilities);
  const approach = shares?.approach;
  const equity = approach === "Equity Share";
  const control = approach === OPERATIONAL || approach === FINANCIAL;
  const shareHeader = approach ? `Share (${approach})` : "Share (%)";
  // The "Changed from" / "Corrected from" labels belong to the accepted list, not the one waiting.
  const shareRow = (f: FacilityOption) => (pending ? undefined : shares?.rows.find((r) => r.facilityId === facilityAnchor(f)));
  const sourceOf = (f: FacilityOption) => (pending ? list.facilities.find((s) => s.facilityId === f.facilityId)?.source : undefined);

  return (
    <fieldset className="s1-fac-set" disabled={readOnly || busy}>
      <div className="s1-people">
        {facilities.length ? (
          <div className="s1-fac">
            {shares ? <div className="s1-fac__share-head">{shareHeader}</div> : null}
            {facilities.map((f) => (
              <div className="s1-fac__row" key={f.facilityId}>
                <span aria-hidden="true" className="s1-fac__icon">
                  <IconBuilding size={18} />
                </span>
                <input className="s1-input s1-fac__name" aria-label="Facility name" value={f.name} readOnly={locked} onChange={(e) => patchFacility(f.facilityId, { name: e.target.value })} />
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
                    ) : control ? (
                      <ControlShare facility={f} approach={approach!} label={`${shareHeader}, ${f.name || "facility"}`} onChange={(patch) => patchFacility(f.facilityId, patch)} />
                    ) : (
                      <span aria-label={`${shareHeader}, ${f.name || "facility"}`}>{pct(shareRow(f)?.sharePct ?? 100)}</span>
                    )}
                    {shareRow(f)?.changedFromPct != null ? <span className="s1-muted">Changed from {pct(shareRow(f)!.changedFromPct!)}</span> : null}
                    {shareRow(f)?.correctedFromPct != null ? <span className="s1-muted">Corrected from {pct(shareRow(f)!.correctedFromPct!)}</span> : null}
                  </div>
                ) : null}
                {locked ? null : (
                  <button className="s1-button s1-button--icon" type="button" aria-label={`Remove ${f.name || "facility"}`} onClick={() => removeFacility(f.facilityId)}>
                    <IconTrash size={16} aria-hidden="true" />
                  </button>
                )}
                {gridRegions && lookupZip ? (
                  <ZipRegionHint address={f.address} region={f.gridRegion} lookup={lookupZip} onUse={(code) => patchFacility(f.facilityId, { gridRegion: code })} />
                ) : null}
                <FacilityNumbersField kind="account" facilityName={f.name} values={numbersOf(f, "account")} onChange={(accountNumbers) => patchFacility(f.facilityId, { accountNumbers })} />
                <FacilityNumbersField kind="meter" facilityName={f.name} values={numbersOf(f, "meter")} onChange={(meterNumbers) => patchFacility(f.facilityId, { meterNumbers })} />
                {sourceOf(f) ? (
                  <span className="s1-mr-muted s1-fac__source">
                    <button className="s1-linklike s1-mb-source" type="button" onClick={() => onOpenDocument?.(sourceOf(f)!.documentId)}>
                      {sourceOf(f)!.fileName}
                    </button>
                  </span>
                ) : null}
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
        {list?.unread ? <span className="s1-muted">{list.unread === 1 ? "1 row" : `${list.unread} rows`} in the company&apos;s documents could not be read.</span> : null}
        {list?.unread_documents?.length ? <span className="s1-muted">{list.unread_documents.join(", ")} could not be read.</span> : null}
        {list?.blocked_by?.length ? (
          <span className="s1-muted">{list.blocked_by.join(", ")} could not be read. An updated facility list can&apos;t be accepted until it is replaced or set aside.</span>
        ) : null}
        {list?.all_excluded ? <span className="s1-muted">The company&apos;s documents now list all of these facilities as out of scope.</span> : null}
        {!facilities.length && list ? <p className="s1-mr-none">Not detected</p> : null}
        {shares && facilities.length ? (
          shares.state === "no_approach" ? (
            pending ? <span className="s1-muted">Accept the organizational boundary approach first.</span> : null
          ) : pending && list.too_large ? (
            <span className="s1-muted">The facility list is over the size limit, so it can&apos;t be accepted.</span>
          ) : !pending && shares.state === "accepted" ? (
            <span className="s1-fac__share-state">Accepted</span>
          ) : onAccept ? (
            <button className="s1-button s1-button--compact" type="button" onClick={() => onAccept(pending ? { signature: list.signature, facilities } : undefined)}>
              Accept
            </button>
          ) : null
        ) : null}
      </div>
    </fieldset>
  );
}
