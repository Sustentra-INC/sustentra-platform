"use client";

import { useRef, useState } from "react";

import { IconBuilding, IconPin, IconPlus, IconTrash } from "./icons";

import type { FacilityList, FacilityShares, SourceAt } from "../api/methodologyReview";
import { SHOW_FACILITY_ADDRESS_AND_NUMBERS } from "../constants/features";
import type { EngagementConfig, FacilityOption } from "../types";
import { numbersOf, sharedNumberNote, sharedNumbers } from "../utils/facilityNumbers";
import { openedPlace, type OpenedPlace } from "../utils/sourceAnchor";
import { Dropdown } from "./Dropdown";
import { FacilityNumbersField } from "./FacilityNumbersField";
import { ZipRegionHint } from "./ZipRegionHint";

/**
 * The facility list: names and shares (Claire's sheet, row 6), edited on Methodology review (the "Facilities in the
 * organizational boundary" box). Edits go through the engagement, so they save with the rest of Engagement setup's data.
 * Each row also has the grid region, which decides its Scope 2 factor. The address, account and meter numbers, which place
 * its documents, are kept and not shown: see SHOW_FACILITY_ADDRESS_AND_NUMBERS.
 *
 * PRO-121: the list comes from the company's documents, and a reviewer can add to it. While the list read from them
 * (`list`, state "pending") waits, the box shows it: edits are saved as `facilityDraft`, and the box's one Accept puts it
 * in place of the facility list. An edit of the accepted list clears its Accept.
 *
 * PRO-20: with `shares` (Methodology review), each row has a Share (%) cell under a header that names the approach, the
 * "Changed from" / "Corrected from" labels, and one Accept for the whole list. A plain placeholder for Debo to restyle.
 */

const pct = (n: number) => `${Number(n.toFixed(4))}%`;

/** The facility's key as the server keys its share (`calculation_lines.facility_anchor_id`): its id, else `name-<slug>`. */
export function facilityAnchor(f: Pick<FacilityOption, "facilityId" | "name">): string {
  if (f.facilityId) return f.facilityId;
  const slug = (f.name ?? "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60).replace(/-+$/, "");
  return `name-${slug || "none"}`;
}

const SHOWN_CHARACTERS = 40;

/** "3 rows in Sites.xlsx could not be read: 'As of Right Mall', 'Source: Boise' and 1 more." */
function unreadNote({ file_name, count, rows }: NonNullable<FacilityList["unread_rows"]>[number]): string {
  const what = file_name === null ? (count === 1 ? "entry" : "entries") : count === 1 ? "row" : "rows";
  const shown = rows.map((text) => `'${text.length > SHOWN_CHARACTERS ? `${text.slice(0, SHOWN_CHARACTERS).trimEnd()}…` : text}'`).join(", ");
  const more = count > rows.length ? ` and ${count - rows.length} more` : "";
  return `${count} ${what} in ${file_name ?? "the excluded facilities"} could not be read: ${shown}${more}.`;
}

const OPERATIONAL = "Operational Control";
const FINANCIAL = "Financial Control";

/** The share under a control approach (Claire, row 6): 0 or 100, or under Financial Control the joint venture's %. It is
 *  100 until another is chosen under this approach (`controlShare`): the Equity Share % is not read. */
function ControlShare({ facility, approach, label, onChange }: { facility: FacilityOption; approach: string; label: string; onChange: (patch: Partial<FacilityOption>) => void }) {
  const financial = approach === FINANCIAL;
  const venture = facility.jointVenturePct;
  const [marking, setMarking] = useState(false);
  const chosen = facility.controlShare?.approach === approach ? facility.controlShare.pct : undefined;
  const pick = (share: number | undefined) => ({ controlShare: share === undefined || share === 100 ? undefined : { approach, pct: share } });
  const isVenture = financial && venture != null && chosen === venture;
  const value = marking || (isVenture && venture !== 0 && venture !== 100) ? "jv" : chosen === 0 ? "0" : "100";
  return (
    <>
      <Dropdown
        ariaLabel={label}
        value={value}
        onChange={(v) => {
          setMarking(v === "jv");
          if (v !== "jv") onChange(pick(Number(v)));
          else if (venture != null) onChange(pick(venture));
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
            onChange({ jointVenturePct: next, ...pick(next) });
          }}
        />
      ) : null}
    </>
  );
}

let facilitySeq = 0;
/** A new facility's id: unique within the engagement, stable once saved. */
function newFacilityId(): string {
  facilitySeq += 1;
  return `facility-${Date.now().toString(36)}-${facilitySeq}`;
}

/** The list the box shows: the company's list while it waits (as the reviewer has edited it), else the engagement's. */
export function shownFacilities(engagement: EngagementConfig, list: FacilityList | undefined): FacilityOption[] {
  if (list?.state !== "pending") return engagement.facilities;
  return engagement.facilityDraft?.signature === list.signature
    ? engagement.facilityDraft.facilities
    : list.facilities.map(({ source: _source, ...facility }) => facility);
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
  /** The one Accept for the whole list, as it is shown. */
  onAccept?: (shown: { signature: string; facilities: FacilityOption[] }) => void;
  /** An action is running (an Accept, for one): nothing can be changed or accepted meanwhile. */
  busy?: boolean;
  onOpenDocument?: (documentId: string, at?: SourceAt, place?: OpenedPlace) => void;
}) {
  const pending = list?.state === "pending";
  const draft = pending && engagement.facilityDraft?.signature === list.signature ? engagement.facilityDraft : undefined;
  const facilities = shownFacilities(engagement, list);
  const removed = draft?.removed ?? list?.removed ?? [];
  const set = (next: FacilityOption[], gone: string[] = removed) =>
    onChange(pending ? { ...engagement, facilityDraft: { signature: list.signature, facilities: next, removed: gone } } : { ...engagement, facilities: next });
  // The new facility's name field takes the cursor.
  const [added, setAdded] = useState<string | null>(null);
  // A share box the reviewer has emptied stays empty while they are in it; then a carried share shows again (it counts).
  const [emptied, setEmptied] = useState<string | null>(null);
  const addFacility = () => {
    const facilityId = newFacilityId();
    setAdded(facilityId);
    set([...facilities, { facilityId, name: "", added: true }]);
  };
  /** A region chosen earlier under Recalculation inputs: it counts, and shows, while the facility has none of its own (the
   *  server's `electricity.facility_region`). It goes by the facility's id; an older one by its name, which counts only when
   *  one facility can be meant (the server's `facility_choices.of`). */
  const chosenRegion = (f: FacilityOption) => {
    const saved = engagement.recalculation?.grid_regions ?? {};
    const tidy = (text?: string | null) => (text ?? "").trim().replace(/\s+/g, " ").toLowerCase();
    const stored = engagement.facilities;
    const alone = stored.filter((o) => tidy(o.name) === tidy(f.name) || tidy(o.name).startsWith(`${tidy(f.name)} (`)).length <= 1 && !stored.some((o) => o.facilityId === f.name);
    const code = saved[f.facilityId] ?? (alone ? saved[f.name] : undefined);
    return gridRegions?.find((r) => r.code === code)?.code;
  };
  // A facility keeps that region when it is renamed: it becomes its own at the first edit of the name.
  const renamed = useRef(new Set<string>());
  const patchFacility = (facilityId: string, patch: Partial<FacilityOption>) => {
    const keepsRegion = patch.name !== undefined && !renamed.current.has(facilityId);
    if (keepsRegion) renamed.current.add(facilityId);
    set(facilities.map((f) => {
      if (f.facilityId !== facilityId) return f;
      const region = keepsRegion && !f.gridRegion ? chosenRegion(f) : undefined;
      return { ...f, ...(region ? { gridRegion: region } : {}), ...patch };
    }));
  };
  const removeFacility = (facility: FacilityOption) =>
    set(facilities.filter((f) => f.facilityId !== facility.facilityId), facility.listKey ? [...removed, facility.listKey] : removed);
  const shared = SHOW_FACILITY_ADDRESS_AND_NUMBERS ? sharedNumbers(facilities) : [];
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
            {shares || gridRegions ? (
              <div className="s1-fac__head">
                {gridRegions ? <span aria-hidden="true" className="s1-fac__head-region">Grid region</span> : null}
                {shares ? <span className="s1-fac__head-share">{shareHeader}</span> : null}
              </div>
            ) : null}
            {facilities.map((f) => (
              <div className="s1-fac__row" key={f.facilityId}>
                <span aria-hidden="true" className="s1-fac__icon">
                  <IconBuilding size={18} />
                </span>
                <input className="s1-input s1-fac__name" aria-label="Facility name" value={f.name} autoFocus={f.facilityId === added} onChange={(e) => patchFacility(f.facilityId, { name: e.target.value })} />
                {SHOW_FACILITY_ADDRESS_AND_NUMBERS ? (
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
                ) : null}
                {gridRegions ? (
                  <>
                    <span id={`grl-${f.facilityId}`} className="s1-sr-only">Grid region</span>
                    <div className="s1-fac__region-wrap">
                      <Dropdown
                        value={f.gridRegion || chosenRegion(f) || ""}
                        onChange={(v) => patchFacility(f.facilityId, { gridRegion: v || undefined })}
                        options={[...(chosenRegion(f) ? [] : [{ value: "", label: "Not set" }]), ...gridRegions.map((r) => ({ value: r.code, label: `${r.code} · ${r.name}` }))]}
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
                        value={f.sharePct ?? (emptied === f.facilityId ? "" : shares?.carried?.[facilityAnchor(f)] ?? "")}
                        onBlur={() => setEmptied(null)}
                        onChange={(e) => {
                          setEmptied(e.target.value === "" ? f.facilityId : null);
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
                <button className="s1-button s1-button--icon s1-fac__remove" type="button" aria-label={`Remove ${f.name || "facility"}`} onClick={() => removeFacility(f)}>
                  <IconTrash size={16} aria-hidden="true" />
                </button>
                {SHOW_FACILITY_ADDRESS_AND_NUMBERS && gridRegions && lookupZip ? (
                  <ZipRegionHint address={f.address} region={f.gridRegion} lookup={lookupZip} onUse={(code) => patchFacility(f.facilityId, { gridRegion: code })} />
                ) : null}
                {SHOW_FACILITY_ADDRESS_AND_NUMBERS ? (
                  <>
                    <FacilityNumbersField kind="account" facilityName={f.name} values={numbersOf(f, "account")} onChange={(accountNumbers) => patchFacility(f.facilityId, { accountNumbers })} />
                    <FacilityNumbersField kind="meter" facilityName={f.name} values={numbersOf(f, "meter")} onChange={(meterNumbers) => patchFacility(f.facilityId, { meterNumbers })} />
                  </>
                ) : null}
                {sourceOf(f) ? (
                  <span className="s1-mr-muted s1-fac__source">
                    <button className="s1-linklike s1-mb-source" type="button" onClick={() => onOpenDocument?.(sourceOf(f)!.documentId, undefined, openedPlace(sourceOf(f)!.reference, f.name))}>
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
        {list?.unread_rows?.map((file, i) => <span className="s1-muted" key={i}>{unreadNote(file)}</span>)}
        {list?.unread_documents?.length ? <span className="s1-muted">{list.unread_documents.join(", ")} could not be read.</span> : null}
        {list?.blocked_by?.length ? (
          <span className="s1-muted">Replace or set aside {list.blocked_by.join(", ")} to accept the updated facility list.</span>
        ) : null}
        {!facilities.length && list ? <p className="s1-mr-none">Not detected</p> : null}
        <button className="s1-button s1-button--soft s1-people__add" type="button" onClick={addFacility}>
          <IconPlus size={15} aria-hidden="true" /> Add facility
        </button>
        {shares && facilities.length ? (
          shares.state === "no_approach" ? (
            pending ? <span className="s1-muted">Accept the organizational boundary approach first.</span> : null
          ) : !pending && shares.state === "accepted" ? (
            <span className="s1-fac__share-state">Accepted</span>
          ) : onAccept ? (
            <button className="s1-button s1-button--compact" type="button" onClick={() => onAccept({ signature: list?.signature ?? "", facilities })}>
              Accept
            </button>
          ) : null
        ) : null}
      </div>
    </fieldset>
  );
}
