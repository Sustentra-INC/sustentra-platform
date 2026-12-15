"use client";

import { useState, type ReactNode } from "react";

import { type Recalculation, type RecalculationReference, type RecalcNeedsInput } from "../api/recalculation";
import type { RecalculationSettings } from "../types";
import type { ResultLine } from "../types/verificationResults";
import { lineReported } from "../utils/verificationTable";
import { Dropdown } from "./Dropdown";

/**
 * The recalculation inputs that have no other screen, each shown as one compact line next to the category row
 * that needs it, and only while it is needed: the EPA fuel choice, a refrigerant GWP, steam heat content, renewable
 * energy certificates (market-based electricity with none entered) and a reported total that is missing. Everything
 * else the old Recalculation inputs box held lives elsewhere (grid region on the facility, vehicle groups in Setup,
 * the GWP set in Methodology review). SHOW_RECALCULATION_INPUTS_BOX brings the whole box back.
 */

type Save = (next: RecalculationSettings) => Promise<string | null>;

const steamNumber = (text: string) => Number(text.replace(/,/g, "").trim());

/** One line: its text, its field, a Save button and the failure, if any. */
function Line({ children, error }: { children: ReactNode; error: string | null }) {
  return (
    <span className="s1-ni" onClick={(e) => e.stopPropagation()}>
      {children}
      {error ? (
        <span className="s1-ni__error" role="alert">
          {error}
        </span>
      ) : null}
    </span>
  );
}

function FuelLine({ ask, settings, save }: { ask: RecalcNeedsInput; settings: RecalculationSettings; save: Save }) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <Line error={error}>
      <span>{ask.message}</span>
      <Dropdown
        ariaLabel={ask.message ?? "Choose the EPA fuel"}
        value=""
        disabled={busy}
        onChange={async (fuel) => {
          if (!fuel) return;
          setBusy(true);
          setError(await save({ ...settings, fuel_choices: { ...(settings.fuel_choices ?? {}), [ask.key ?? ""]: fuel } }));
          setBusy(false);
        }}
        options={[{ value: "", label: "Choose the EPA fuel" }, ...(ask.options ?? []).map((o) => ({ value: o, label: o }))]}
      />
    </Line>
  );
}

/** A fuel choice already saved: still shown by its row, to change or clear. */
function SavedFuelLine({ fuelKey, fuel, options, settings, save }: { fuelKey: string; fuel: string; options: string[]; settings: RecalculationSettings; save: Save }) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const label = `EPA fuel for ${fuelKey.replace(/^[a-z]+:/, "").replace(/_/g, " ")}`;
  const write = async (next: string) => {
    setBusy(true);
    const fuel_choices = { ...(settings.fuel_choices ?? {}) };
    if (next) fuel_choices[fuelKey] = next;
    else delete fuel_choices[fuelKey];
    setError(await save({ ...settings, fuel_choices }));
    setBusy(false);
  };
  return (
    <Line error={error}>
      <span>{label}</span>
      <Dropdown ariaLabel={label} value={fuel} disabled={busy} onChange={(v) => void write(v)} options={[...new Set([fuel, ...options])].map((o) => ({ value: o, label: o }))} />
      <button className="s1-linklike" type="button" disabled={busy} onClick={() => void write("")}>
        Clear
      </button>
    </Line>
  );
}

function NumberLine({ label, placeholder, valid, store, ariaLabel }: { label: string; placeholder: string; valid: (n: number) => boolean; store: (n: number) => Promise<string | null>; ariaLabel: string }) {
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const n = steamNumber(text);
  return (
    <Line error={error}>
      <span>{label}</span>
      <input className="s1-input s1-ni__input" inputMode="decimal" aria-label={ariaLabel} placeholder={placeholder} value={text} onChange={(e) => setText(e.target.value)} />
      <button
        className="s1-button s1-button--compact"
        type="button"
        disabled={busy || !text.trim() || !valid(n)}
        onClick={async () => {
          setBusy(true);
          const failure = await store(n);
          setError(failure);
          if (!failure) setText("");
          setBusy(false);
        }}
      >
        Save
      </button>
    </Line>
  );
}

function CertificatesLine({ settings, save }: { settings: RecalculationSettings; save: Save }) {
  const [label, setLabel] = useState("");
  const [mwh, setMwh] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const mwhValue = steamNumber(mwh);
  return (
    <Line error={error}>
      <span>Renewable energy certificates</span>
      <input className="s1-input s1-ni__input" aria-label="Certificate" placeholder="Certificate" value={label} onChange={(e) => setLabel(e.target.value)} />
      <input className="s1-input s1-ni__input" aria-label="MWh" inputMode="decimal" placeholder="MWh" value={mwh} onChange={(e) => setMwh(e.target.value)} />
      <button
        className="s1-button s1-button--compact"
        type="button"
        disabled={busy || !label.trim() || !(mwhValue > 0)}
        onClick={async () => {
          setBusy(true);
          const failure = await save({ ...settings, certificates: [...(settings.certificates ?? []), { label: label.trim(), mwh: mwhValue }] });
          setError(failure);
          if (!failure) {
            setLabel("");
            setMwh("");
          }
          setBusy(false);
        }}
      >
        Add
      </button>
    </Line>
  );
}

/** The row id each reported data point's comparison sits on. */
function reportedKey(rowId: string): string | null {
  if (rowId === "s1-stationary") return "stationary_combustion_total";
  if (rowId === "s1-mobile") return "mobile_combustion_total";
  if (rowId === "s1-fugitive") return "fugitive_total";
  const energy = /^s2l-(electricity|steam|heating|cooling)$/.exec(rowId);
  return energy ? `purchased_${energy[1]}_total` : null;
}

/**
 * The compact input lines by Results row id. Empty when nothing is needed.
 */
export function neededInputRows({
  result,
  reference,
  settings,
  lines,
  save,
}: {
  result: Recalculation;
  reference: RecalculationReference;
  settings: RecalculationSettings;
  lines: ResultLine[];
  save: Save;
}): Record<string, ReactNode> {
  const rows: Record<string, ReactNode[]> = {};
  const add = (row: string, node: ReactNode) => (rows[row] ??= []).push(node);
  const activeSet = result.gwp_refrigerant_set ?? result.gwp_set;
  const entryOf = (v: number | { value: number; gwp_set: string }) => (typeof v === "number" ? { value: v, gwp_set: "" } : v);

  for (const ask of result.needs_input) {
    const key = ask.key ?? "";
    if (ask.kind === "fuel_choice") add(key.startsWith("mobile") ? "s1-mobile" : "s1-stationary", <FuelLine key={`fuel|${key}`} ask={ask} settings={settings} save={save} />);
    if (ask.kind === "refrigerant_gwp")
      add(
        "s1-fugitive",
        <NumberLine
          key={`gwp|${key}`}
          label={`GWP of ${key}${activeSet ? ` (${activeSet})` : ""}`}
          placeholder="100-year GWP"
          ariaLabel={`GWP of ${key}`}
          valid={(n) => n >= 0}
          store={(n) => {
            const refrigerant_gwps = { ...(settings.refrigerant_gwps ?? {}) };
            for (const [gas, v] of Object.entries(refrigerant_gwps)) if (entryOf(v).gwp_set !== activeSet) refrigerant_gwps[gas] = v;
            refrigerant_gwps[key] = { value: n, gwp_set: activeSet ?? "" };
            return save({ ...settings, refrigerant_gwps });
          }}
        />
      );
    if (ask.kind === "steam_heat_content")
      add(
        "s2l-steam",
        <NumberLine
          key={`steam|${key}`}
          label={`Steam heat content, ${key}`}
          placeholder="Btu per lb, e.g. 1,194"
          ariaLabel={`Steam heat content: ${key}`}
          valid={(n) => n >= 500 && n <= 1600}
          store={(n) => save({ ...settings, steam_heat_content: { ...(settings.steam_heat_content ?? {}), [key]: n } })}
        />
      );
  }
  // A saved fuel choice stays visible, to change or clear.
  const asked = new Set(result.needs_input.filter((a) => a.kind === "fuel_choice").map((a) => a.key));
  for (const [key, fuel] of Object.entries(settings.fuel_choices ?? {})) {
    if (asked.has(key)) continue;
    const mobile = key.startsWith("mobile");
    add(mobile ? "s1-mobile" : "s1-stationary", <SavedFuelLine key={`fuelsaved|${key}`} fuelKey={key} fuel={fuel} options={(mobile ? reference.mobile_fuels : reference.stationary_fuels) ?? []} settings={settings} save={save} />);
  }
  // Market-based electricity with no certificates entered equals location-based: the certificates are the input.
  const hasElectricity = lines.some((l) => l.id === "s2m-electricity" && !l.locked && l.facilities);
  if (hasElectricity && !(settings.certificates ?? []).length) add("s2m-electricity", <CertificatesLine key="recs" settings={settings} save={save} />);
  // A reported total nothing has filled (no summary document, none typed): it is entered where it is missing.
  for (const line of lines) {
    const key = reportedKey(line.id);
    if (!key || line.locked || !line.facilities || lineReported(line) !== null) continue;
    const point = reference.reported_data_points.find((p) => p.key === key);
    if (!point || settings.reported?.[key] !== undefined) continue;
    add(
      line.id,
      <NumberLine
        key={`reported|${key}`}
        label={`Reported ${point.label}`}
        placeholder={point.unit === "t CO2e" ? "tCO₂e" : point.unit}
        ariaLabel={`Reported: ${point.label}`}
        valid={(n) => Number.isFinite(n)}
        store={(n) => save({ ...settings, reported: { ...(settings.reported ?? {}), [key]: n } })}
      />
    );
  }
  return Object.fromEntries(Object.entries(rows).map(([row, nodes]) => [row, <span key={row} className="s1-ni-group">{nodes}</span>]));
}
