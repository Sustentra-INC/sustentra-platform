"use client";

import { useState, type ReactNode } from "react";

import { type Recalculation, type RecalculationReference, type RecalcNeedsInput } from "../api/recalculation";
import type { RecalculationSettings } from "../types";
import type { ResultLine } from "../types/verificationResults";
import { facilityShown } from "../utils/facilityInputs";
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

function FuelLine({ ask, settings, save, readOnly }: { ask: RecalcNeedsInput; settings: RecalculationSettings; save: Save; readOnly: boolean }) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <Line error={error}>
      <span>{ask.message}</span>
      <Dropdown
        ariaLabel={ask.message ?? "Choose the EPA fuel"}
        value=""
        disabled={busy || readOnly}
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
function SavedFuelLine({ fuelKey, fuel, options, settings, save, readOnly }: { fuelKey: string; fuel: string; options: string[]; settings: RecalculationSettings; save: Save; readOnly: boolean }) {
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
      <Dropdown ariaLabel={label} value={fuel} disabled={busy || readOnly} onChange={(v) => void write(v)} options={[...new Set([fuel, ...options])].map((o) => ({ value: o, label: o }))} />
      <button className="s1-linklike" type="button" disabled={busy || readOnly} onClick={() => void write("")}>
        Clear
      </button>
    </Line>
  );
}

/**
 * A number input line. Shown while it is asked for and after it is saved: the saved value is in the field, Save changes
 * it and Clear removes it.
 */
function NumberLine({
  label,
  placeholder,
  valid,
  current,
  store,
  ariaLabel,
  readOnly,
}: {
  label: string;
  placeholder: string;
  valid: (n: number) => boolean;
  /** The saved value, if any. */
  current: number | undefined;
  /** Saves the number, or clears the input when null. */
  store: (n: number | null) => Promise<string | null>;
  ariaLabel: string;
  readOnly: boolean;
}) {
  const saved = current === undefined ? "" : String(current);
  // What is typed and not saved yet; without it the field shows the value that counts, whoever saved it.
  const [typed, setTyped] = useState<string | null>(null);
  const text = typed ?? saved;
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const n = steamNumber(text);
  const run = async (value: number | null) => {
    setBusy(true);
    const failure = await store(value);
    setError(failure);
    // Anything typed while the save ran is kept.
    if (!failure) setTyped((now) => (now === typed ? null : now));
    setBusy(false);
  };
  return (
    <Line error={error}>
      <span>{label}</span>
      <input className="s1-input s1-ni__input" inputMode="decimal" aria-label={ariaLabel} placeholder={placeholder} value={text} disabled={readOnly} onChange={(e) => setTyped(e.target.value)} />
      <button className="s1-button s1-button--compact" type="button" disabled={readOnly || busy || !text.trim() || text.trim() === saved || !valid(n)} onClick={() => void run(n)}>
        Save
      </button>
      {current !== undefined ? (
        <button className="s1-linklike" type="button" disabled={readOnly || busy} onClick={() => void run(null)}>
          Clear
        </button>
      ) : null}
    </Line>
  );
}

function CertificatesLine({ settings, save, readOnly }: { settings: RecalculationSettings; save: Save; readOnly: boolean }) {
  const [label, setLabel] = useState("");
  const [mwh, setMwh] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const mwhValue = steamNumber(mwh);
  const list = settings.certificates ?? [];
  const write = async (next: typeof list) => {
    setBusy(true);
    const failure = await save({ ...settings, certificates: next });
    setError(failure);
    if (!failure) {
      setLabel("");
      setMwh("");
    }
    setBusy(false);
  };
  return (
    <Line error={error}>
      <span>Renewable energy certificates</span>
      {list.map((c, i) => (
        <span key={`${c.label}|${i}`}>
          {c.label} · {c.mwh} MWh{" "}
          <button className="s1-linklike" type="button" disabled={readOnly || busy} aria-label={`Remove certificate ${c.label}`} onClick={() => void write(list.filter((_, j) => j !== i))}>
            Remove
          </button>
        </span>
      ))}
      <input className="s1-input s1-ni__input" aria-label="Certificate" placeholder="Certificate" value={label} disabled={readOnly} onChange={(e) => setLabel(e.target.value)} />
      <input className="s1-input s1-ni__input" aria-label="MWh" inputMode="decimal" placeholder="MWh" value={mwh} disabled={readOnly} onChange={(e) => setMwh(e.target.value)} />
      <button className="s1-button s1-button--compact" type="button" disabled={readOnly || busy || !label.trim() || !(mwhValue > 0)} onClick={() => void write([...list, { label: label.trim(), mwh: mwhValue }])}>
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
 * The rows whose category has no figure until an input is given: an unanswered fuel choice, refrigerant GWP or steam
 * heat content. A missing reported total or certificates never block the recalculation.
 */
export function rowsBlockedByInput(result: Recalculation): Set<string> {
  const rows = new Set<string>();
  for (const ask of result.needs_input) {
    if (ask.kind === "fuel_choice") rows.add((ask.key ?? "").startsWith("mobile") ? "s1-mobile" : "s1-stationary");
    else if (ask.kind === "refrigerant_gwp") rows.add("s1-fugitive");
    else if (ask.kind === "steam_heat_content") rows.add("s2l-steam");
  }
  return rows;
}

/** The saved refrigerant_gwps key for a gas, which the recalculation matches ignoring case. */
export function savedGwpKey(settings: RecalculationSettings, gas: string): string {
  return Object.keys(settings.refrigerant_gwps ?? {}).find((k) => k.trim().toLowerCase() === gas.toLowerCase()) ?? gas;
}

/**
 * How many inputs are still open per Results row: unanswered asks and missing reported totals. Saved choices, typed
 * totals and the optional certificates line are settled, so they are not counted.
 */
export function openInputCounts(result: Recalculation, reference: RecalculationReference, settings: RecalculationSettings, lines: ResultLine[]): Record<string, number> {
  const counts: Record<string, number> = {};
  const bump = (row: string) => (counts[row] = (counts[row] ?? 0) + 1);
  for (const ask of result.needs_input) {
    if (ask.kind === "fuel_choice") bump((ask.key ?? "").startsWith("mobile") ? "s1-mobile" : "s1-stationary");
    else if (ask.kind === "refrigerant_gwp" || ask.kind === "refrigerant_gwp_not_used") bump("s1-fugitive");
    else if (ask.kind === "steam_heat_content") bump("s2l-steam");
  }
  for (const line of lines) {
    const key = reportedKey(line.id);
    if (!key || line.locked || !line.facilities) continue;
    if (!reference.reported_data_points.some((p) => p.key === key)) continue;
    if (lineReported(line) === null && settings.reported?.[key] === undefined) bump(line.id);
  }
  return counts;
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
  readOnly = false,
}: {
  result: Recalculation;
  reference: RecalculationReference;
  settings: RecalculationSettings;
  lines: ResultLine[];
  save: Save;
  /** A role that cannot write: the lines show, no control works. */
  readOnly?: boolean;
}): Record<string, ReactNode> {
  const rows: Record<string, ReactNode[]> = {};
  const add = (row: string, node: ReactNode) => (rows[row] ??= []).push(node);
  const activeSet = result.gwp_refrigerant_set ?? result.gwp_set;
  const entryOf = (v: number | { value: number; gwp_set: string }) => (typeof v === "number" ? { value: v, gwp_set: "" } : v);
  const asks = result.needs_input;

  for (const ask of asks) if (ask.kind === "fuel_choice") add((ask.key ?? "").startsWith("mobile") ? "s1-mobile" : "s1-stationary", <FuelLine key={`fuel|${ask.key}`} ask={ask} settings={settings} save={save} readOnly={readOnly} />);
  // A saved fuel choice stays visible, to change or clear.
  const asked = new Set(asks.filter((a) => a.kind === "fuel_choice").map((a) => a.key));
  for (const [key, fuel] of Object.entries(settings.fuel_choices ?? {})) {
    if (asked.has(key)) continue;
    const mobile = key.startsWith("mobile");
    add(mobile ? "s1-mobile" : "s1-stationary", <SavedFuelLine key={`fuelsaved|${key}`} fuelKey={key} fuel={fuel} options={(mobile ? reference.mobile_fuels : reference.stationary_fuels) ?? []} settings={settings} save={save} readOnly={readOnly} />);
  }

  // Refrigerant GWP: asked, saved under the set the refrigerants use (another set's entries stay as entered), or
  // saved and not counted, whatever its set, so it can be cleared.
  const savedGwp = Object.entries(settings.refrigerant_gwps ?? {}).filter(([, v]) => entryOf(v).gwp_set === activeSet);
  const unused = asks.filter((a) => a.kind === "refrigerant_gwp_not_used").map((a) => savedGwpKey(settings, a.key ?? ""));
  const gases = [...new Set([...asks.filter((a) => a.kind === "refrigerant_gwp").map((a) => a.key ?? ""), ...unused, ...savedGwp.map(([g]) => g)])];
  for (const key of gases) {
    const saved = settings.refrigerant_gwps?.[key];
    const shown = saved !== undefined && (unused.includes(key) || entryOf(saved).gwp_set === activeSet);
    add(
      "s1-fugitive",
      <NumberLine
        key={`gwp|${key}`}
        label={`GWP of ${key}${activeSet ? ` (${activeSet})` : ""}`}
        placeholder="100-year GWP"
        ariaLabel={`GWP of ${key}`}
        readOnly={readOnly}
        valid={(n) => n >= 0}
        current={shown ? entryOf(saved).value : undefined}
        store={(n) => {
          const refrigerant_gwps = { ...(settings.refrigerant_gwps ?? {}) };
          if (n === null) delete refrigerant_gwps[key];
          else refrigerant_gwps[key] = { value: n, gwp_set: activeSet ?? "" };
          return save({ ...settings, refrigerant_gwps });
        }}
      />
    );
  }

  // Steam heat content: asked, or saved.
  const sites = [...new Set([...asks.filter((a) => a.kind === "steam_heat_content").map((a) => a.key ?? ""), ...Object.keys(settings.steam_heat_content ?? {})])];
  for (const key of sites) {
    const site = facilityShown(result, key);
    add(
      "s2l-steam",
      <NumberLine
        key={`steam|${key}`}
        label={`Steam heat content, ${site}`}
        placeholder="Btu per lb, e.g. 1,194"
        ariaLabel={`Steam heat content: ${site}`}
        readOnly={readOnly}
        valid={(n) => n >= 500 && n <= 1600}
        current={settings.steam_heat_content?.[key]}
        store={(n) => {
          const steam_heat_content = { ...(settings.steam_heat_content ?? {}) };
          if (n === null) delete steam_heat_content[key];
          else steam_heat_content[key] = n;
          return save({ ...settings, steam_heat_content });
        }}
      />
    );
  }

  // Certificates: market-based electricity reads them, so the line stays by its row, with what is saved.
  const hasElectricity = lines.some((l) => l.id === "s2m-electricity" && !l.locked && l.facilities);
  if (hasElectricity || (settings.certificates ?? []).length) add("s2m-electricity", <CertificatesLine key="recs" settings={settings} save={save} readOnly={readOnly} />);

  // A reported total: while it is missing, and once typed (to change or clear it).
  for (const line of lines) {
    const key = reportedKey(line.id);
    if (!key || line.locked || !line.facilities) continue;
    const point = reference.reported_data_points.find((p) => p.key === key);
    const typed = settings.reported?.[key];
    if (!point || (lineReported(line) !== null && typed === undefined)) continue;
    add(
      line.id,
      <NumberLine
        key={`reported|${key}`}
        label={`Reported ${point.label}`}
        placeholder={point.unit === "t CO2e" ? "tCO₂e" : point.unit}
        ariaLabel={`Reported: ${point.label}`}
        readOnly={readOnly}
        valid={(n) => Number.isFinite(n)}
        current={typed}
        store={(n) => {
          const reported = { ...(settings.reported ?? {}) };
          if (n === null) delete reported[key];
          else reported[key] = n;
          return save({ ...settings, reported });
        }}
      />
    );
  }
  return Object.fromEntries(Object.entries(rows).map(([row, nodes]) => [row, <span key={row} className="s1-ni-group">{nodes}</span>]));
}
