"use client";

import { useState } from "react";

import { gwpLabel, leftOutMessage, reportedSourceWords, type Recalculation, type RecalculationReference, type ReportedSource } from "../api/recalculation";
import type { RecalculationCertificate, RecalculationSettings } from "../types";
import { facilitySavedAs, facilityShown } from "../utils/facilityInputs";
import { Dropdown } from "./Dropdown";
import { FindingLine, FoldedList } from "./FindingLine";
import { draftProblem, draftsFrom, settingsFrom, VehicleGroupsFieldset, withSavedIds, type VehicleGroupDraft } from "./VehicleGroupsFieldset";
import { savedGwpKey } from "./NeededInputs";

/** Btu per lb as typed: suppliers write "1,194". */
const steamNumber = (text: string) => Number(text.replace(/,/g, "").trim());

/**
 * What the recalculation needs that the evidence does not carry: the eGRID subregion
 * for each facility, the EPA fuel where the match is not clear, renewable energy
 * certificates, the client's reported totals, and the GWP set. Nothing here is
 * defaulted silently: the backend lists what is missing and this panel asks for it.
 */
export function RecalculationInputs({
  result,
  reference,
  settings,
  saving,
  error,
  onSave,
  onOpenDocument,
}: {
  /** Opens a document still awaiting review (Extraction review). */
  onOpenDocument?: (documentId: string) => void;
  result: Recalculation;
  reference: RecalculationReference;
  settings: RecalculationSettings;
  saving: boolean;
  error: string | null;
  onSave: (next: RecalculationSettings) => void;
}) {
  const [draft, setDraft] = useState<RecalculationSettings>(settings);
  const [reportedText, setReportedText] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.entries(settings.reported ?? {}).map(([key, value]) => [key, String(value)]))
  );
  const [certificateText, setCertificateText] = useState<{ label: string; mwh: string }[]>(() =>
    (settings.certificates ?? []).map((c) => ({ label: c.label, mwh: String(c.mwh) }))
  );
  const [typedVehicles, setVehicleDrafts] = useState<VehicleGroupDraft[]>(() => draftsFrom(settings.vehicle_groups));
  // Groups added here have no id until the save answers: show them with the id the server gave.
  const [removedVehicles, setRemovedVehicles] = useState<string[]>([]);
  const vehicleDrafts = withSavedIds(typedVehicles, settings.vehicle_groups, removedVehicles);
  function changeVehicles(next: VehicleGroupDraft[]) {
    const kept = new Set(next.map((d) => d.groupId));
    const gone = vehicleDrafts.map((d) => d.groupId).filter((id): id is string => Boolean(id) && !kept.has(id));
    if (gone.length) setRemovedVehicles((current) => [...current, ...gone]);
    setVehicleDrafts(next);
  }
  // A refrigerant GWP belongs to the set it was entered under; a plain number (saved without a set) belongs to
  // none and is asked about again. Only entries of the set the refrigerants use show here, and any saved value that
  // is not counted, so it can be cleared; the others stay as entered.
  const activeSet = result.gwp_refrigerant_set ?? result.gwp_set;
  const entryOf = (v: number | { value: number; gwp_set: string }) =>
    typeof v === "number" ? { value: v, gwp_set: "" } : v;
  const unused = result.needs_input
    .filter((a) => a.kind === "refrigerant_gwp_not_used")
    .map((a) => savedGwpKey(settings, a.key ?? ""));
  const [gwpText, setGwpText] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      Object.entries(settings.refrigerant_gwps ?? {})
        .map(([gas, v]) => [gas, entryOf(v)] as const)
        .filter(([gas, e]) => e.gwp_set === activeSet || unused.includes(gas))
        .map(([gas, e]) => [gas, String(e.value)])
    )
  );
  const [steamText, setSteamText] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.entries(settings.steam_heat_content ?? {}).map(([site, value]) => [site, String(value)]))
  );
  // A calculation_lines item has no key or message: the questions below are the keyed ones.
  const asks = result.needs_input.map((a) => ({ ...a, key: a.key ?? "", message: a.message ?? (a.kind === "calculation_lines" ? "The per-line calculations could not be built. The totals are not affected." : "") }));
  const [open, setOpen] = useState(asks.length > 0 || result.awaiting_review.length > 0);

  const facilities = Array.from(
    new Set([
      ...asks.filter((a) => a.kind === "grid_region").map((a) => a.key),
      ...(result.categories.purchased_electricity_location_based?.lines.map((l) => facilitySavedAs(result, l.key)) ?? []),
      ...Object.keys(draft.grid_regions ?? {}),
    ])
  );
  const fuelAsks = asks.filter((a) => a.kind === "fuel_choice");
  const gwpAsks = asks.filter((a) => a.kind === "refrigerant_gwp");
  const steamAsks = asks.filter((a) => a.kind === "steam_heat_content");
  const vehicleAsks = asks.filter((a) => a.kind === "vehicle_group");
  const findingAsks = asks.filter((a) => a.kind === "possible_double_count");
  const otherAsks = asks.filter(
    (a) => !["grid_region", "fuel_choice", "refrigerant_gwp", "vehicle_group", "steam_heat_content", "possible_double_count"].includes(a.kind)
  );
  const vehicleTypes = reference.vehicle_types ?? [];
  const mobileFuels = result.categories.mobile_combustion?.lines.map((l) => l.key) ?? [];
  const gases = Array.from(new Set([...gwpAsks.map((a) => a.key), ...Object.keys(gwpText)]));
  const steamSites = Array.from(new Set([...steamAsks.map((a) => a.key), ...Object.keys(steamText)]));

  const badReported = Object.entries(reportedText).filter(([, text]) => text.trim() && !Number.isFinite(Number(text)));
  const badCertificates = certificateText.filter((c) => !c.label.trim() || !(Number(c.mwh) > 0));
  const badGwps = Object.entries(gwpText).filter(([, text]) => text.trim() && !(Number(text) >= 0));
  // Saturated and superheated steam as delivered: 500 to 1,600 Btu per lb (the backend checks the same).
  const badSteam = Object.entries(steamText).filter(
    ([, text]) => text.trim() && !(steamNumber(text) >= 500 && steamNumber(text) <= 1600)
  );
  const badVehicles = vehicleDrafts.filter((d) => draftProblem(d, vehicleTypes) !== null);
  const invalid =
    badReported.length > 0 || badCertificates.length > 0 || badGwps.length > 0 || badVehicles.length > 0 ||
    badSteam.length > 0;

  function save() {
    const reported: Record<string, number> = {};
    for (const [key, text] of Object.entries(reportedText)) if (text.trim()) reported[key] = Number(text);
    const certificates: RecalculationCertificate[] = certificateText.map((c) => ({
      label: c.label.trim(),
      mwh: Number(c.mwh),
    }));
    const refrigerant_gwps: Record<string, number | { value: number; gwp_set: string }> = {};
    for (const [gas, v] of Object.entries(settings.refrigerant_gwps ?? {})) {
      const entry = entryOf(v);
      if (entry.gwp_set !== activeSet) refrigerant_gwps[gas] = v; // another set's, or one saved without a set, stays as entered
    }
    for (const [gas, text] of Object.entries(gwpText)) {
      const before = settings.refrigerant_gwps?.[gas];
      // a value shown only to be cleared keeps its own set while it is left as it was
      if (before !== undefined && text === String(entryOf(before).value) && entryOf(before).gwp_set !== activeSet) continue;
      if (text.trim() && activeSet) refrigerant_gwps[gas] = { value: Number(text), gwp_set: activeSet };
      else delete refrigerant_gwps[gas];
    }
    const steam_heat_content: Record<string, number> = {};
    for (const [site, text] of Object.entries(steamText)) if (text.trim()) steam_heat_content[site] = steamNumber(text);
    onSave({
      ...draft,
      reported,
      certificates,
      refrigerant_gwps,
      steam_heat_content,
      vehicle_groups: settingsFrom(vehicleDrafts, vehicleTypes),
    });
  }

  const setRegion = (facility: string, region: string) => {
    const grid_regions = { ...(draft.grid_regions ?? {}) };
    if (region) grid_regions[facility] = region;
    else delete grid_regions[facility];
    setDraft({ ...draft, grid_regions });
  };
  const setFuel = (key: string, fuel: string) => {
    const fuel_choices = { ...(draft.fuel_choices ?? {}) };
    if (fuel) fuel_choices[key] = fuel;
    else delete fuel_choices[key];
    setDraft({ ...draft, fuel_choices });
  };

  return (
    <section className="s1-rc" aria-label="Recalculation inputs">
      <button className="s1-rc__head s1-rc__head--stack" type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="s1-rc__headline">
          <span className="s1-rc__title">Recalculation inputs</span>
          <span className={`s1-state s1-state--${asks.length ? "open" : "resolved"}`}>
            {asks.length ? `${asks.length} needed` : "Inputs entered"}
          </span>
          {result.awaiting_review.length ? (
            <span className="s1-state s1-state--unverifiable">{result.awaiting_review.length} awaiting review</span>
          ) : null}
        </span>
        <span className="s1-muted s1-rc__meta s1-rc__meta--under">
          {reference.dataset} · ±{result.tolerance_pct}% tolerance
        </span>
      </button>

      {open ? (
        <div className="s1-rc__body">
          {findingAsks.length ? (
            <FoldedList
              items={findingAsks}
              className="s1-fl-list s1-fl-list--inputs"
              render={(a) => (
                <li key={`${a.kind}|${a.key}`}>
                  <FindingLine
                    title={a.title}
                    message={a.message ?? ""}
                    documents={a.document_refs}
                    onOpenDocument={onOpenDocument}
                  />
                </li>
              )}
            />
          ) : null}
          {otherAsks.length || (result.excluded ?? []).length ? (
            <ul className="s1-rc__asks">
              {otherAsks.map((a) => (
                <li key={`${a.kind}|${a.key}`}>{a.message}</li>
              ))}
              {(result.excluded ?? []).map((e) => (
                <li key={`out|${e.document_id}|${e.record}`} className="s1-rc__out">
                  {leftOutMessage(e)}
                </li>
              ))}
            </ul>
          ) : null}
          <AwaitingReview awaiting={result.awaiting_review} onOpenDocument={onOpenDocument} />

          <div className="s1-rc__grid">
            <fieldset className="s1-rc__group">
              <legend>Grid region (eGRID subregion) per facility</legend>
              {facilities.length === 0 ? (
                <p className="s1-muted">No reviewed electricity bills yet.</p>
              ) : (
                facilities.map((facility) => {
                  const ask = asks.find((a) => a.kind === "grid_region" && a.key === facility);
                  // A ZIP code served by several subregions narrows the choice to those.
                  const narrowed = ask?.options && ask.options.length < reference.egrid_subregions.length;
                  const choices = narrowed
                    ? reference.egrid_subregions.filter((r) => ask.options!.includes(r.egrid_subregion))
                    : reference.egrid_subregions;
                  return (
                    <label key={facility} className="s1-rc__field">
                      <span>
                        {facilityShown(result, facility)}
                        {ask ? <span className="s1-rc__need"> needed</span> : null}
                      </span>
                      <Dropdown
                        ariaLabel={`Grid region: ${facilityShown(result, facility)}`}
                        value={draft.grid_regions?.[facility] ?? ""}
                        onChange={(next) => setRegion(facility, next)}
                        options={[{ value: "", label: "Choose a subregion" }, ...choices.map((r) => ({ value: r.egrid_subregion, label: `${r.egrid_subregion} · ${r.name}` }))]}
                      />
                      {ask ? <span className="s1-muted s1-rc__hint">{ask.message}</span> : null}
                    </label>
                  );
                })
              )}
            </fieldset>

            <fieldset className="s1-rc__group">
              <legend>Method</legend>
              <p className="s1-rc__field">
                <span>GWP set</span>
                <span data-testid="results-gwp-set">{gwpLabel(result)}. Change it in Methodology review.</span>
              </p>
              {fuelAsks.map((a) => (
                <label key={a.key} className="s1-rc__field">
                  <span>
                    {a.message}
                    <span className="s1-rc__need"> needed</span>
                  </span>
                  <Dropdown
                    ariaLabel={a.message}
                    value={draft.fuel_choices?.[a.key] ?? ""}
                    onChange={(next) => setFuel(a.key, next)}
                    options={[{ value: "", label: "Choose the EPA fuel" }, ...(a.options ?? []).map((o) => ({ value: o, label: o }))]}
                  />
                </label>
              ))}
              {Object.entries(draft.fuel_choices ?? {})
                .filter(([key]) => !fuelAsks.some((a) => a.key === key))
                .map(([key, fuel]) => (
                  <div key={key} className="s1-rc__chosen">
                    <span className="s1-muted">{key.replace(":", " · ").replace(/_/g, " ")}</span>
                    <span>{fuel}</span>
                    <button className="s1-linklike" type="button" onClick={() => setFuel(key, "")}>
                      Clear
                    </button>
                  </div>
                ))}
            </fieldset>

            {gases.length ? (
              <fieldset className="s1-rc__group">
                <legend>
                Refrigerant GWP ({gases.every((gas) => gwpAsks.some((a) => a.key === gas && a.not_in_reference))
                  ? `not in the reference data for ${gwpLabel(result)}`
                  : gwpLabel(result)})
              </legend>
                {gases.map((gas) => {
                  const ask = gwpAsks.find((a) => a.key === gas);
                  return (
                    <label key={gas} className="s1-rc__field">
                      <span>
                        {gas}
                        {ask ? <span className="s1-rc__need"> needed</span> : null}
                      </span>
                      <input
                        className="s1-input"
                        inputMode="decimal"
                        placeholder={`${activeSet ?? ""} 100-year GWP`}
                        value={gwpText[gas] ?? ""}
                        aria-invalid={badGwps.some(([key]) => key === gas)}
                        onChange={(e) => setGwpText({ ...gwpText, [gas]: e.target.value })}
                      />
                      <span className="s1-muted s1-rc__hint">From the refrigerant&rsquo;s safety data sheet.</span>
                    </label>
                  );
                })}
              </fieldset>
            ) : null}

            {steamSites.length ? (
              <fieldset className="s1-rc__group">
                <legend>Steam billed by weight</legend>
                {steamSites.map((site) => {
                  const ask = steamAsks.find((a) => a.key === site);
                  return (
                    <label key={site} className="s1-rc__field">
                      <span>
                        {facilityShown(result, site)}
                        {ask ? <span className="s1-rc__need"> needed</span> : null}
                      </span>
                      <input
                        className="s1-input"
                        inputMode="decimal"
                        placeholder="Btu per lb, e.g. 1,194"
                        value={steamText[site] ?? ""}
                        aria-invalid={badSteam.some(([key]) => key === site)}
                        onChange={(e) => setSteamText({ ...steamText, [site]: e.target.value })}
                      />
                      <span className="s1-muted s1-rc__hint">
                        The steam&rsquo;s heat content from the supplier (500 to 1,600 Btu per lb).
                      </span>
                    </label>
                  );
                })}
              </fieldset>
            ) : null}

            <fieldset className="s1-rc__group">
              <legend>Renewable energy certificates (market-based)</legend>
              {certificateText.map((c, index) => (
                <div key={index} className="s1-rc__cert">
                  <input
                    className="s1-input"
                    aria-label="Certificate"
                    placeholder="e.g. REC retirement report 1"
                    value={c.label}
                    onChange={(e) =>
                      setCertificateText(certificateText.map((x, i) => (i === index ? { ...x, label: e.target.value } : x)))
                    }
                  />
                  <input
                    className="s1-input"
                    aria-label="MWh"
                    inputMode="decimal"
                    placeholder="MWh"
                    value={c.mwh}
                    onChange={(e) =>
                      setCertificateText(certificateText.map((x, i) => (i === index ? { ...x, mwh: e.target.value } : x)))
                    }
                  />
                  <button
                    className="s1-linklike"
                    type="button"
                    onClick={() => setCertificateText(certificateText.filter((_, i) => i !== index))}
                  >
                    Remove
                  </button>
                </div>
              ))}
              <button
                className="s1-linklike"
                type="button"
                onClick={() => setCertificateText([...certificateText, { label: "", mwh: "" }])}
              >
                Add certificate
              </button>
            </fieldset>

            {mobileFuels.length || vehicleDrafts.length || vehicleAsks.length ? (
              <VehicleGroupsFieldset
                drafts={vehicleDrafts}
                fuels={mobileFuels}
                types={vehicleTypes}
                asks={vehicleAsks}
                onChange={changeVehicles}
              />
            ) : null}

            <fieldset className="s1-rc__group s1-rc__group--wide">
              <legend>Reported values (from the client&rsquo;s summary documents)</legend>
              <div className="s1-rc__reported">
                {reference.reported_data_points.map((p) => (
                  <label key={p.key} className="s1-rc__field s1-rc__field--row">
                    <span>
                      {p.label} <span className="s1-muted">· row {p.workbook_row}</span>
                    </span>
                    <span className="s1-rc__num">
                      <input
                        className="s1-input"
                        inputMode="decimal"
                        value={reportedText[p.key] ?? ""}
                        placeholder={result.reported_sources?.[p.key]?.used === "document" ? String(result.reported_sources[p.key].document?.value ?? "") : undefined}
                        aria-invalid={badReported.some(([key]) => key === p.key)}
                        onChange={(e) => setReportedText({ ...reportedText, [p.key]: e.target.value })}
                      />
                      <span className="s1-muted">{p.unit === "t CO2e" ? "tCO₂e" : p.unit}</span>
                    </span>
                    <ReportedSourceNote source={result.reported_sources?.[p.key]} />
                  </label>
                ))}
              </div>
              {result.reported_only?.length ? (
                <div role="note">
                  <strong>Reported only, not compared (not recalculated)</strong>
                  <ul>
                    {result.reported_only.map((f) => (
                      <li key={f.key}>
                        {f.label}: {f.printed} <span className="s1-muted">· {reportedSourceWords(f)}{f.excluded ? ` · ${f.excluded}` : ""}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </fieldset>
          </div>

          <div className="s1-rc__actions">
            <button className="s1-button s1-button--pri" type="button" disabled={saving || invalid} onClick={save}>
              {saving ? "Saving…" : "Save and recalculate"}
            </button>
            {invalid ? (
              <span className="s1-rc__error">
                {badReported.length ? "Reported values must be numbers. " : ""}
                {badCertificates.length ? "Each certificate needs a name and a positive MWh. " : ""}
                {badGwps.length ? "A GWP must be a number of 0 or more. " : ""}
                {badVehicles.length ? "Finish or remove the vehicle groups marked below." : ""}
              </span>
            ) : error ? (
              <span className="s1-rc__error">{error}</span>
            ) : null}
          </div>
        </div>
      ) : null}
    </section>
  );
}

/** Under a Reported row: where an accepted document figure came from, and that it differs from the typed one. */
export function ReportedSourceNote({ source }: { source?: ReportedSource }) {
  if (!source) return null;
  if (source.conflict?.length) {
    return (
      <span className="s1-muted" role="note">
        Two documents give different figures ({source.conflict.map((f) => `${f.printed}, ${reportedSourceWords(f)}`).join("; ")}): none is used.
      </span>
    );
  }
  const figure = source.document;
  if (!figure) return null;
  return (
    <span className="s1-muted" role="note">
      {reportedSourceWords(figure)} · {figure.printed}
      {source.excluded
        ? ` · ${source.excluded}${source.used === "manual" ? "; the figure entered here is used" : ""}`
        : source.used === "manual"
        ? source.differs
          ? " · differs from the figure entered here, which is used"
          : " · matches the figure entered here"
        : " · used as reported"}
    </span>
  );
}

/** The values still to review, one entry per document: its records' names and every field waiting on any of them. */
export function awaitingByDocument(awaiting: Recalculation["awaiting_review"]): { documentId: string; records: string[]; fields: string[] }[] {
  const byDocument = new Map<string, { documentId: string; records: string[]; fields: string[] }>();
  for (const a of awaiting) {
    const entry = byDocument.get(a.document_id) ?? { documentId: a.document_id, records: [], fields: [] };
    if (!entry.records.includes(a.record)) entry.records.push(a.record);
    for (const f of a.fields) if (!entry.fields.includes(f)) entry.fields.push(f);
    byDocument.set(a.document_id, entry);
  }
  return [...byDocument.values()];
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
/** "d1.csv (record 3)" is a record of d1.csv; any other name is the document's own. */
const documentName = (record: string) => record.replace(/ \(record \d+\)$/, "");

/**
 * The values still to review, as one summary line that folds open to one row per document: its name
 * (opens it) and how much is open in it. A multi-record file is one row, "14 records".
 */
function AwaitingReview({ awaiting, onOpenDocument }: { awaiting: Recalculation["awaiting_review"]; onOpenDocument?: (documentId: string) => void }) {
  const [shown, setShown] = useState(false);
  if (!awaiting.length) return null;
  const documents = awaitingByDocument(awaiting);
  return (
    <div className="s1-rc__await">
      <button className="s1-rc__awaithead" type="button" aria-expanded={shown} onClick={() => setShown((v) => !v)}>
        <span>
          Awaiting review in {plural(documents.length, "document", "documents")}
        </span>
        <span className="s1-rc__meta s1-muted">{shown ? "Hide" : "Show"}</span>
      </button>
      {shown ? (
        <ul className="s1-rc__awaitlist">
          {documents.map((d) => {
            const name = documentName(d.records[0]);
            const fields = d.fields.map((f) => f.replace(/_/g, " "));
            const count = d.records.length > 1 ? plural(d.records.length, "record", "records") : plural(fields.length, "field", "fields");
            const text = fields.length ? `${count}: ${fields.join(", ")}` : count;
            return (
              <li key={d.documentId} className="s1-rc__awaitrow">
                {onOpenDocument ? (
                  <button className="s1-linklike" type="button" onClick={() => onOpenDocument(d.documentId)}>
                    {name}
                  </button>
                ) : (
                  <span>{name}</span>
                )}
                <span className="s1-muted s1-rc__awaitfields" title={text}>
                  {text}
                </span>
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}
