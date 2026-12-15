/**
 * The demo's calculation lines and the records on them, built from the fixture documents
 * (`fixtures/evidence/manufacturerEvidence.ts`) and extracted values (`fixtures/extraction/
 * manufacturerValues.ts`). Evidence tree, supporting schedule and recalculation all read this one
 * model, so a line key, a documentId and a quantity are the same on every screen. Pure functions:
 * a fresh model per call, no randomness.
 *
 * Ports the backend's rules (`backend/app/services/calculation_lines.py`): line keys, default
 * placement, the reviewer's moves, and the month coverage.
 */
import { GAS_METERS } from "../fixtures/ai/claudeReadings";
import { engagementConfig } from "../fixtures/engagementConfig";
import { PROPANE_BY_DOC, fleetQuarter } from "../fixtures/extraction/demoQuantities";
import { documentReview } from "../fixtures/extraction/reviewDecisions";
import { manufacturerEvidence } from "../fixtures/evidence/manufacturerEvidence";
import { manufacturerValues } from "../fixtures/extraction/manufacturerValues";
import type { EngagementConfig, FacilityOption } from "../types/engagement";
import type { EvidenceLineSetting } from "../api/evidenceTree";
import type { EvidenceItem } from "../types/evidence";
import { placeRecord } from "../utils/documentView";
import { demoAddedDocuments, demoDecisions, demoEngagement, demoValues } from "./state";
import { valueCards } from "../utils/valueCards";

export const BLOCK_SUMMARY = "block:summary";
export const BLOCK_UNASSIGNED = "block:unassigned";
export const SUPPORTING_UNASSIGNED = "supporting:unassigned";

export const SCOPES: [string, string][] = [["s1", "Scope 1"], ["s2", "Scope 2"], ["biogenic", "Biogenic"]];
export const CATEGORIES: [string, string, string][] = [
  ["stationary", "Stationary combustion", "s1"],
  ["mobile", "Mobile combustion", "s1"],
  ["fugitive", "Fugitive emissions", "s1"],
  ["process", "Process emissions", "s1"],
  ["purchased_energy", "Purchased energy", "s2"],
  ["contractual", "Contractual instruments", "s2"],
  ["biogenic", "Biogenic CO₂", "biogenic"],
];
export const CATEGORY_SCOPE = Object.fromEntries(CATEGORIES.map(([k, , s]) => [k, s]));
// Fixed placements: the blocks, and every category's General folder ("stationary:general", as the server keys it).
export const generalPlacement = (category: string) => `${category}:general`;
const FIXED = new Set([BLOCK_SUMMARY, BLOCK_UNASSIGNED, SUPPORTING_UNASSIGNED, ...CATEGORIES.map(([category]) => generalPlacement(category))]);
/** A demo saved before S-03 kept General folders as "general:<scope>:<category>": read it as the server's key. */
const asContractKey = (key: string) => {
  const legacy = /^general:[^:]+:(.+)$/.exec(key);
  return legacy ? generalPlacement(legacy[1]) : key;
};

export function slug(text: string): string {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60).replace(/-+$/g, "") || "none";
}

export interface ModelLine {
  key: string;
  scope: string;
  category: string;
  level2: string;
  level2_label: string;
  anchor_kind: "facility" | "vehicle_group" | "company";
  anchor_id: string;
  label: string;
  facility_id: string | null;
  created_by_user: boolean;
  created_by?: string | null;
  created_at?: string | null;
  created_by_name?: string | null;
}

export function lineKey(scope: string, category: string, level2: string, anchorKind: string, anchorId: string): string {
  return `${scope}:${category}:${slug(level2)}:${anchorKind === "company" ? "company" : slug(anchorId)}`;
}

export function makeLine(category: string, level2: string, level2Label: string, kind: ModelLine["anchor_kind"], anchorId: string, label: string, byUser: boolean): ModelLine {
  const scope = CATEGORY_SCOPE[category];
  const anchor = kind === "company" ? "company" : anchorId;
  return {
    key: lineKey(scope, category, level2, kind, anchorId), scope, category, level2: slug(level2), level2_label: level2Label,
    anchor_kind: kind, anchor_id: anchor, label, facility_id: kind === "facility" ? anchorId : null, created_by_user: byUser,
  };
}

/* ------------------------------------ setup ------------------------------------ */

export interface VehicleGroupAnchor { anchor_id: string; label: string; fuel: string }
export const DEFAULT_VEHICLE_GROUP = { fuel: "Diesel Fuel", vehicle_type: "Medium- and Heavy-Duty Vehicles", factor_fuel_type: "Diesel", on_road: true, model_year: 2018, distance: 3_047_850, distance_unit: "mi" as const, label: "Diesel trucks" };

export function engagementNow(): EngagementConfig {
  return demoEngagement() ?? engagementConfig;
}

/* ------------------------------------ records ------------------------------------ */

export type RecordKind = "gas" | "electricity" | "fleet" | "propane" | "refrigerant" | "steam" | "other";

export interface ModelRecord {
  documentId: string;
  fileName: string;
  kind: RecordKind;
  /** The Setup facility the document belongs to. */
  facilityId: string | null;
  defaultTarget: string;
  start: string | null;
  end: string | null;
  quantity: number | null;
  unit: string | null;
  /** Mobile statements: the distance the vehicles drove. */
  distance: number | null;
  /** A reviewer accepted (or corrected) the quantity. */
  accepted: boolean;
  decision: "accepted" | "edited" | "not_reviewed" | "awaiting_other_fields";
  reviewer: string | null;
  reviewedAt: string | null;
  candidateId: string | null;
  page: number;
  /** Labels of the record's other fields still open (the quantity does not count meanwhile). */
  waiting: string[];
  /** Backend field names of the same (the recalculation's awaiting_review). */
  waitingFields: string[];
  values: number;
  acceptedValues: number;
  issues: number;
  account: string | null;
  meter: string | null;
  address: string | null;
  processingStatus: string;
  detectedType: string | null;
  matchedBy: string;
  /** Why the account or meter number placed nothing (listed on two facilities). */
  facilityNote: string | null;
  /** Kinds of quality note the record carries. */
  flags: string[];
}

export interface SetAside {
  document_id: string;
  file_name: string;
  reason: string;
  superseded_by?: { document_id: string; file_name: string };
  /** A superseded document's own row parts (the tree keeps it on record where its replacement sits). */
  kept?: { values: number; accepted: number; facilityId: string | null; start: string | null; end: string | null; processingStatus: string; detectedType: string | null };
}

const FAC_CODE: Record<string, string> = { "facility-tualatin": "tualatin", "facility-kent": "kent", "facility-modesto": "modesto" };
const GAS_ACCOUNT: Record<string, string> = { tualatin: "WG-30418-2", kent: "GRG-77120", modesto: "SGP-5521-09" };
const ELEC_ACCOUNT: Record<string, string> = { tualatin: "TVP-88213", kent: "GRP-40977", modesto: "SGP-5521-10" };
const ELEC_METER: Record<string, string> = { tualatin: "E-31877", kent: "E-55604", modesto: "E-90412" };
const PROPANE_ACCOUNT: Record<string, string> = { kent: "KP-2031", modesto: "VP-6630", tualatin: "CP-1189" };

/**
 * What the fixtures cannot say. Whether a document is accepted, by whom and when comes from its
 * fixture values (`fixtures/extraction/reviewDecisions.ts`); a withdrawn document and a billing
 * cycle across the year come from the Evidence row. What is left here: the backend's name for an
 * open field.
 */
const FIELD_NAME: Record<string, string> = { "Fuel type": "fuel_type" };
const fieldName = (label: string) => FIELD_NAME[label] ?? label.toLowerCase().replace(/[^a-z0-9]+/g, "_");

const SUMMARY_TYPES = new Set(["Inventory workbook", "Organizational boundary statement", "Inventory methodology statement", "Facility list", "Emission factor source list", "Prior-year inventory or report"]);

function parseNumber(text: string): number | null {
  const n = Number(text.replace(/[, ]/g, ""));
  return Number.isFinite(n) ? n : null;
}

function addDays(iso: string, n: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}
export function daysBetween(start: string, end: string): number {
  return Math.round((Date.parse(`${end}T00:00:00Z`) - Date.parse(`${start}T00:00:00Z`)) / 86_400_000) + 1;
}

interface Built { records: ModelRecord[]; setAside: SetAside[] }

/** Each document's values: the app's when it has handed them over, else the fixtures and added documents'. */
function valuesByDocument() {
  const byDoc = new Map<string, typeof manufacturerValues>();
  for (const v of demoValues() ?? [...manufacturerValues, ...demoAddedDocuments().values]) byDoc.set(v.documentId, [...(byDoc.get(v.documentId) ?? []), v]);
  return byDoc;
}

export function buildRecords(facilities: FacilityOption[]): Built {
  const byDoc = valuesByDocument();
  const decisions = demoDecisions();
  const records: ModelRecord[] = [];
  const setAside: SetAside[] = [];
  const address = (id: string | null) => facilities.find((f) => f.facilityId === id)?.address ?? null;
  const facName = (id: string | null) => facilities.find((f) => f.facilityId === id)?.name ?? null;

  // The fixture documents, then those saved from Requests (W-07), which may supersede a fixture one.
  const added = demoAddedDocuments().items;
  const supersededBy = new Map(added.flatMap((d) => d.relationships.filter((r) => r.kind === "supersedes").map((r) => [r.otherDocumentId, d.documentId] as const)));
  const docs = [...manufacturerEvidence, ...added].filter((d: EvidenceItem) => d.evidenceClass === "main");
  const fileOf = new Map(docs.map((d) => [d.documentId, d.filename]));
  for (const doc of docs) {
    const decision = decisions.get(doc.documentId);
    if (doc.disposition === "withdrawn" || decision?.disposition === "withdrawn") {
      // The Evidence row's note is the reason the reviewer gave.
      const why = doc.disposition === "withdrawn" && doc.note ? `: ${doc.note}` : ".";
      setAside.push({ document_id: doc.documentId, file_name: doc.filename, reason: `Withdrawn by the reviewer${why}` });
      continue;
    }
    const newer = doc.relationships.find((r) => r.kind === "superseded_by")?.otherDocumentId ?? supersededBy.get(doc.documentId);
    if (newer) {
      const live = (byDoc.get(doc.documentId) ?? []).filter((v) => !v.withdrawn);
      setAside.push({
        document_id: doc.documentId, file_name: doc.filename, reason: `Superseded by ${fileOf.get(newer) ?? newer}.`,
        superseded_by: { document_id: newer, file_name: fileOf.get(newer) ?? newer },
        kept: {
          values: valueCards(live).length || doc.fieldsExtracted,
          accepted: valueCards(live.filter((v) => v.reviewState === "accepted" || v.reviewState === "corrected")).length,
          facilityId: doc.facilityId ?? null, start: doc.periodStart ?? null, end: doc.periodEnd ?? null,
          processingStatus: doc.processingState, detectedType: doc.detectedType,
        },
      });
      continue;
    }
    if (doc.documentId === "DOC-DUPE-B") {
      setAside.push({ document_id: doc.documentId, file_name: doc.filename, reason: `Duplicate of ${fileOf.get("DOC-DUPE-A")}.` });
      continue;
    }

    const type = doc.detectedType;
    // The account or meter number places a bill only when the name and address steps found no facility.
    // The same decision the screen and the backend make (placeRecord): the bill's own name, then, only when it
    // gives no name and no address, its account or meter number; a name that is not in Setup is never overridden.
    const placed = doc.facilityId
      ? null
      : placeRecord({ name: doc.facilityName, address: null, account: doc.accountNumber ?? null, meter: doc.meterNumber ?? null }, facilities, engagementConfig.clientName);
    const facilityId = doc.facilityId ?? placed?.facility?.facilityId ?? null;
    const code = facilityId ? FAC_CODE[facilityId] ?? slug(facName(facilityId) ?? "") : "";
    let kind: RecordKind = "other";
    let target = SUPPORTING_UNASSIGNED;
    let unit: string | null = null;
    if (type === null) target = BLOCK_UNASSIGNED;
    else if (SUMMARY_TYPES.has(type)) target = BLOCK_SUMMARY;
    else if (type === "Natural gas bill" && facilityId) { kind = "gas"; unit = "therms"; target = lineKey("s1", "stationary", "natural-gas", "facility", facilityId); }
    else if (type === "Electricity bill" && facilityId) { kind = "electricity"; unit = "kWh"; target = lineKey("s2", "purchased_energy", "electricity", "facility", facilityId); }
    else if (type === "Fleet fuel statement") { kind = "fleet"; unit = "gal"; target = lineKey("s1", "mobile", "diesel-fuel", "vehicle_group", "vg-diesel-trucks"); }
    else if (type === "Other fuel invoice" && facilityId) { kind = "propane"; unit = "gal"; target = lineKey("s1", "stationary", "propane", "facility", facilityId); }
    else if (type === "Purchased steam statement" && facilityId) { kind = "steam"; unit = "Mlb"; target = lineKey("s2", "purchased_energy", "steam", "facility", facilityId); }
    else if (type?.startsWith("Refrigerant") && facilityId) { kind = "refrigerant"; unit = "kg"; target = lineKey("s1", "fugitive", "r-404a", "facility", facilityId); }
    else if (type === "Renewable energy certificate or retirement statement" || type === "Power purchase agreement or supplier contract") target = lineKey("s2", "contractual", "renewable-energy-certificates", "company", "company");
    else if (type === "Supplier-specific factor documentation") target = lineKey("s2", "contractual", "supplier-specific-factors", "company", "company");

    if (doc.requestPlacement) target = asContractKey(doc.requestPlacement);

    const own = byDoc.get(doc.documentId) ?? [];
    const read = own.find((v) => /consumed|added on service/i.test(v.whatItIs) && (v.scope !== "scope2_market"));
    let quantity: number | null = read ? parseNumber(read.value) : null;
    let distance: number | null = null;
    const start = doc.periodStart ?? null;
    let end = doc.periodEnd ?? null;
    if (kind === "fleet" && facilityId && start) {
      const q = Math.ceil(Number(start.slice(5, 7)) / 3);
      ({ gal: quantity, mi: distance } = fleetQuarter(code, q));
      end = `${start.slice(0, 4)}-${["", "03-31", "06-30", "09-30", "12-31"][q]}`;
    }
    if (kind === "propane") quantity = PROPANE_BY_DOC[doc.filename] ?? null;

    const calc = kind !== "other";
    // The review decision is the fixture values' own: accepted, by whom, when, and what is still open.
    const review = documentReview(own);
    const accepted = calc && quantity !== null && doc.processingState !== "blocked" && review.done;
    const waiting = accepted ? review.open : [];
    const waitingFields = accepted ? waiting.map(fieldName) : kind !== "other" && doc.processingState !== "blocked" && quantity !== null ? ["activity_quantity"] : [];
    const edited = review.edited;
    const fields = doc.fieldsExtracted;
    const liveValues = own.filter((v) => !v.withdrawn);
    const accountMap = kind === "gas" ? GAS_ACCOUNT : kind === "electricity" ? ELEC_ACCOUNT : kind === "propane" ? PROPANE_ACCOUNT : null;
    const utility = kind === "gas" || kind === "electricity";
    records.push({
      documentId: doc.documentId, fileName: doc.filename, kind, facilityId, defaultTarget: target, start, end, quantity, unit, distance,
      accepted: accepted && waiting.length === 0, decision: waiting.length ? "awaiting_other_fields" : accepted ? (edited ? "edited" : "accepted") : "not_reviewed",
      reviewer: accepted ? review.reviewer : null,
      reviewedAt: accepted ? review.at : null,
      candidateId: read?.id ?? null, page: read?.page ?? 1,
      waiting, waitingFields,
      // Counted as the document view's cards (utils/valueCards), from the values as the app holds
      // them: % accepted moves with every Accept, and "N of M accepted" matches "N values to accept"
      // and Accept all (W-13). A document with no values keeps the number of fields read.
      values: valueCards(liveValues).length || fields, acceptedValues: valueCards(liveValues.filter((v) => v.reviewState === "accepted" || v.reviewState === "corrected")).length, issues: doc.filename === "modesto_refrigerant_service.pdf" ? 1 : 0,
      account: accountMap && facilityId ? accountMap[code] ?? null : null,
      meter: utility && facilityId && doc.documentId !== "DOC-PARTIAL" ? (kind === "gas" ? GAS_METERS[facilityId] : ELEC_METER[code]) ?? null : null,
      address: utility ? address(facilityId) : null,
      processingStatus: doc.processingState, detectedType: type,
      matchedBy: placed?.facility ? placed.how ?? "" : doc.documentId === "DOC-PARTIAL" ? "Service address in Methodology review" : "Facility name in Methodology review",
      facilityNote: placed?.note ?? null,
      flags: [],
    });
  }
  return { records, setAside };
}

/* ------------------------------------ lines and placement ------------------------------------ */

export interface Slot { target: string; flags: string[] }

export interface Model {
  facilities: FacilityOption[];
  period: { start: string | null; end: string | null };
  vehicleGroups: VehicleGroupAnchor[];
  lines: ModelLine[];
  /** Every record with where it is filed now (default placement, then the reviewer's moves). */
  records: ModelRecord[];
  slots: Map<string, Slot[]>;
  setAside: SetAside[];
}

function userLine(entry: EvidenceLineSetting): ModelLine | null {
  if (!entry.category || !CATEGORY_SCOPE[entry.category] || !entry.level2_label || !entry.label || !entry.anchor_kind) return null;
  const anchorId = entry.anchor_kind === "company" ? "company" : entry.anchor_id;
  if (!anchorId) return null;
  const line = makeLine(entry.category, entry.level2 ?? entry.level2_label, entry.level2_label, entry.anchor_kind, anchorId, entry.label, true);
  const login = entry.created_by ?? null;
  const person = login ? engagementNow().engagementTeam?.find((m) => m.login === login) : undefined;
  return { ...line, created_by: login, created_at: entry.created_at ?? null, created_by_name: login ? (person?.name ?? login) : null };
}

/**
 * The demo's copy of the server's stamp (`stamp_new_lines`): a line the save adds gets the signed-in
 * login and the time; a line already saved keeps what it has; whatever the caller sent is dropped.
 */
export function stampDemoLines(engagement: EngagementConfig, lines: EvidenceLineSetting[], login: string, now: string): EvidenceLineSetting[] {
  const keyOf = (e: EvidenceLineSetting) =>
    lineKey(CATEGORY_SCOPE[e.category] ?? e.scope ?? "", e.category, e.level2 ?? e.level2_label, e.anchor_kind, e.anchor_id);
  const stored = new Map((engagement.evidenceLines ?? []).map((e) => [keyOf(e), e]));
  return lines.map((e) => {
    const { created_by: _by, created_at: _at, ...rest } = e;
    void _by;
    void _at;
    const old = stored.get(keyOf(e));
    if (!old) return { ...rest, created_by: login, created_at: now };
    return { ...rest, ...(old.created_by ? { created_by: old.created_by } : {}), ...(old.created_at ? { created_at: old.created_at } : {}) };
  });
}

/**
 * The demo's copy of the server's check on new reviewer lines (`check_new_lines` in
 * `backend/app/services/calculation_lines.py`): a line the save adds must sit on a Setup facility,
 * a Setup vehicle group, or the company (contractual only). Lines already saved are not re-checked.
 * Returns the sentence the server would answer with, or null when the save is fine.
 */
export function newLineProblem(engagement: EngagementConfig, lines: EvidenceLineSetting[]): string | null {
  const keyOf = (e: EvidenceLineSetting) =>
    lineKey(CATEGORY_SCOPE[e.category] ?? e.scope ?? "", e.category, e.level2 ?? e.level2_label, e.anchor_kind, e.anchor_id);
  const stored = new Set((engagement.evidenceLines ?? []).map(keyOf));
  const added = lines.filter((e) => !stored.has(keyOf(e)));
  if (!added.length) return null;
  const facilities = engagement.facilities.filter((f) => f.name);
  const facilityIds = new Set(facilities.map((f) => f.facilityId || `name-${slug(f.name)}`));
  const groupIds = new Set(vehicleGroupAnchors(engagement).map((g) => g.anchor_id));
  for (const e of added) {
    if (!/[A-Za-z0-9]/.test(e.level2_label) && !e.level2) return "Use letters or numbers in the name of the fuel or energy type.";
    if (e.anchor_kind === "company" && e.category !== "contractual") {
      return "Only contractual instruments can apply to the whole company.";
    }
    if (e.anchor_kind === "facility" && !facilities.length) return "Add a facility in Methodology review first, then add the line.";
    if (e.anchor_kind === "facility" && !facilityIds.has(e.anchor_id)) {
      return "That facility isn't in Methodology review. Pick a facility from the list, or add it in Methodology review first.";
    }
    if (e.anchor_kind === "vehicle_group" && !groupIds.has(e.anchor_id)) {
      return "That vehicle group isn't in Engagement setup. Pick one from the list, or add it in Engagement setup first.";
    }
  }
  return null;
}

/** The server's `vehicle_group_anchors`: a group's own `group_id`; a group without one (the demo's built-in fleet) takes
 *  its old anchor, `vg-<label slug>` numbered by order among groups with the same slug. */
function vehicleGroupAnchors(engagement: EngagementConfig): { anchor_id: string; label: string; fuel: string }[] {
  const groups = engagement.recalculation?.vehicle_groups ?? [DEFAULT_VEHICLE_GROUP];
  const labelOf = (g: { label?: string; vehicle_type: string; factor_fuel_type: string }) => g.label ?? `${g.vehicle_type} (${g.factor_fuel_type})`;
  const own = new Set(groups.map((g) => (g as { group_id?: string }).group_id).filter((id): id is string => Boolean(id)));
  const seen = new Map<string, number>();
  return groups.map((g) => {
    const label = labelOf(g);
    const base = `vg-${slug(label)}`;
    const n = (seen.get(base) ?? 0) + 1;
    seen.set(base, n);
    const given = (g as { group_id?: string }).group_id;
    let anchor = given ?? (n === 1 ? base : `${base}-${n}`);
    for (let k = 2; !given && own.has(anchor); k += 1) anchor = `${base}-x${k}`;
    if (!given) own.add(anchor);
    return { anchor_id: anchor, label, fuel: g.fuel };
  });
}

export function applyMoves(slots: Slot[], moves: { from: string; to: string }[] | undefined, known: Set<string>): Slot[] {
  const effective = (s: Slot) => (FIXED.has(s.target) || known.has(s.target) ? s.target : SUPPORTING_UNASSIGNED);
  let out = slots.map((s) => ({ ...s, flags: [...s.flags] }));
  for (const saved of moves ?? []) {
    const move = { from: asContractKey(saved.from), to: asContractKey(saved.to) };
    if (!move.from || !move.to || move.from === move.to) continue;
    const moving = out.filter((s) => s.target === move.from || effective(s) === move.from);
    if (!moving.length) continue;
    const stay = out.filter((s) => !moving.includes(s));
    const existing = stay.find((s) => s.target === move.to || effective(s) === move.to);
    out = existing ? stay : [...stay, { target: move.to, flags: [] }];
  }
  return out;
}

export function buildModel(): Model {
  const engagement = engagementNow();
  const facilities = engagement.facilities;
  const { records, setAside } = buildRecords(facilities);
  const decisions = demoDecisions();
  const groups = vehicleGroupAnchors(engagement);

  // The system lines: one per facility for each level 2 that has a record, one per vehicle group for a mobile fuel.
  const system = new Map<string, ModelLine>();
  const levels = new Map<string, { category: string; level2: string; label: string; kind: ModelLine["anchor_kind"] }>();
  const LABEL: Record<string, string> = { "natural-gas": "Natural gas", electricity: "Electricity", propane: "Propane", "r-404a": "R-404A", "diesel-fuel": "Diesel Fuel", steam: "Steam" };
  for (const r of records) {
    const parts = r.defaultTarget.split(":");
    if (parts.length !== 4 || parts[3] === "company") continue;
    levels.set(`${parts[1]}:${parts[2]}`, { category: parts[1], level2: parts[2], label: LABEL[parts[2]] ?? parts[2], kind: parts[1] === "mobile" ? "vehicle_group" : "facility" });
  }
  for (const lv of levels.values()) {
    if (lv.kind === "facility") {
      for (const f of facilities) {
        const line = makeLine(lv.category, lv.level2, lv.label, "facility", f.facilityId, f.name, false);
        system.set(line.key, line);
      }
    } else {
      for (const g of groups.filter((x) => x.fuel.toLowerCase() === lv.label.toLowerCase())) {
        const line = makeLine(lv.category, lv.level2, lv.label, "vehicle_group", g.anchor_id, `${lv.label}, ${g.label}`, false);
        // The label a vehicle group line carries is the group's, as the recalculation names it.
        system.set(line.key, { ...line, label: g.label });
      }
    }
  }
  // Contractual lines (company anchor): the documents that carry them.
  const company: [string, string][] = [["renewable-energy-certificates", "Renewable energy certificates"], ["supplier-specific-factors", "Supplier-specific factors"]];
  for (const [level2, label] of company) {
    if (records.some((r) => r.defaultTarget === lineKey("s2", "contractual", level2, "company", "company"))) {
      const line = makeLine("contractual", level2, label, "company", "company", "Company", false);
      system.set(line.key, line);
    }
  }
  const created = (engagement.evidenceLines ?? []).map(userLine).filter((l): l is ModelLine => l !== null);
  const merged = new Map<string, ModelLine>();
  const names = engagement.evidenceLevel2Names ?? {};
  // A renamed fuel shows its new name; its id (the slug in every line key) is what the lines and documents keep.
  const renamed = (l: ModelLine): ModelLine => {
    const name = names[`${l.category}:${l.level2}`]?.label;
    if (!name || name === l.level2_label) return l;
    const old = l.level2_label;
    return { ...l, level2_label: name, label: l.label === old || l.label.startsWith(`${old}, `) ? name + l.label.slice(old.length) : l.label };
  };
  for (const l of [...created, ...system.values()].map(renamed)) merged.set(l.key, l);
  const order = new Map(CATEGORIES.map(([k], i) => [k, i]));
  const lines = [...merged.values()].sort((a, b) => (order.get(a.category)! - order.get(b.category)!) || a.level2_label.toLowerCase().localeCompare(b.level2_label.toLowerCase()) || a.label.toLowerCase().localeCompare(b.label.toLowerCase()) || a.key.localeCompare(b.key));
  const known = new Set(lines.map((l) => l.key));

  const slots = new Map<string, Slot[]>();
  for (const r of records) {
    const moved = applyMoves([{ target: r.defaultTarget, flags: [] }], decisions.get(r.documentId)?.placements, known);
    const resolved = moved.map((s) => (FIXED.has(s.target) || known.has(s.target) ? s : { target: SUPPORTING_UNASSIGNED, flags: [...s.flags, "unknown_line"] }));
    const merged2 = new Map<string, Slot>();
    for (const s of resolved) {
      const into = merged2.get(s.target) ?? { target: s.target, flags: [] };
      into.flags = [...new Set([...into.flags, ...s.flags])].sort();
      merged2.set(s.target, into);
    }
    slots.set(r.documentId, [...merged2.values()]);
  }
  return {
    facilities, period: { start: engagement.reportingPeriod?.start ?? null, end: engagement.reportingPeriod?.end ?? null },
    vehicleGroups: groups, lines, records, slots, setAside,
  };
}

export function recordsOn(model: Model, lineKeyValue: string): ModelRecord[] {
  return model.records.filter((r) => model.slots.get(r.documentId)?.some((s) => s.target === lineKeyValue));
}

/* ------------------------------------ coverage ------------------------------------ */

export type Coverage = { month: string; status: "counted" | "counted_in_part" | "not_reviewed" | "no_document"; quantity: number | null; unit: string | null; document_ids: string[]; flags: string[]; waiting_on: string[] };

/** The backend's `month_coverage`: a value's quantity spreads evenly over its service period's days. */
export function monthCoverage(period: { start: string | null; end: string | null }, records: ModelRecord[]): Coverage[] {
  if (!period.start || !period.end) return [];
  const dated = records
    .map((r) => ({ r, start: r.start ?? r.end, end: r.end ?? r.start }))
    .filter((d): d is { r: ModelRecord; start: string; end: string } => Boolean(d.start && d.end && d.start <= d.end));
  const unit = dated.find((d) => d.r.accepted && d.r.quantity !== null)?.r.unit ?? null;
  const out: Coverage[] = [];
  let year = Number(period.start.slice(0, 4));
  let month = Number(period.start.slice(5, 7));
  const lastY = Number(period.end.slice(0, 4));
  const lastM = Number(period.end.slice(5, 7));
  while (year < lastY || (year === lastY && month <= lastM)) {
    const first = `${year}-${String(month).padStart(2, "0")}-01`;
    const next = month === 12 ? `${year + 1}-01-01` : `${year}-${String(month + 1).padStart(2, "0")}-01`;
    const lastDay = addDays(next, -1);
    const from = first < period.start ? period.start : first;
    const to = lastDay > period.end ? period.end : lastDay;
    const all = daysBetween(from, to);
    let counted = 0;
    let present = 0;
    let quantity = 0;
    let hasQuantity = false;
    const documents: string[] = [];
    const waiting: string[] = [];
    // Days are counted per record; records that overlap each other count the days once in the real service,
    // and the demo's records do not overlap.
    for (const d of dated) {
      const a = d.start > from ? d.start : from;
      const b = d.end < to ? d.end : to;
      if (a > b) continue;
      const overlap = daysBetween(a, b);
      present += overlap;
      for (const w of d.r.waiting) if (!waiting.includes(w)) waiting.push(w);
      if (!documents.includes(d.r.documentId)) documents.push(d.r.documentId);
      if (d.r.accepted) {
        counted += overlap;
        if (d.r.quantity !== null) { quantity += (d.r.quantity * overlap) / daysBetween(d.start, d.end); hasQuantity = true; }
      }
    }
    const status = counted >= all ? "counted" : counted > 0 ? "counted_in_part" : present > 0 ? "not_reviewed" : "no_document";
    out.push({ month: `${year}-${String(month).padStart(2, "0")}`, status, quantity: counted && hasQuantity ? Math.round(quantity * 10_000) / 10_000 : null, unit: counted && hasQuantity ? unit : null, document_ids: documents, flags: [], waiting_on: waiting });
    [year, month] = month === 12 ? [year + 1, 1] : [year, month + 1];
  }
  return out;
}

/** The share of a record's service period that falls in the reporting period (a bill crossing the year is prorated). */
export function shareInPeriod(r: ModelRecord, period: { start: string | null; end: string | null }): number {
  if (!r.start || !r.end || !period.start || !period.end) return 1;
  const a = r.start > period.start ? r.start : period.start;
  const b = r.end < period.end ? r.end : period.end;
  if (a > b) return 0;
  return daysBetween(a, b) / daysBetween(r.start, r.end);
}
