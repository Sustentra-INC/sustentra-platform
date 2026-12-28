import type { ProvenanceAction } from "../components/ProvenanceLabel";
import type { EvidenceItem, ExtractedField } from "../types";
import type { ReviewValue, ScopePlacement, SourceKind, ValueRecordEntry } from "../types/review";
import type { Ask } from "../types/requests";
import { resolveCanonicalTypeDisplayName } from "./evidenceAdapter";
import { periodAsData } from "../utils/formatPeriod";
import { anchorOf } from "../utils/sourceAnchor";
import { decodeReviewCandidateToken } from "./fieldAdapter";
import { asPrinted, printedUnitsByRecord } from "./printedValue";
import { warningFlags } from "../utils/valueWarnings";

/**
 * Extracted fields from the backend (one per candidate) as Extraction Review cards.
 * Only values the extractor found are cards: an empty field has nothing to accept
 * and stays visible as "n of m fields" in the Evidence Workspace.
 */
/** Fields the numbers depend on: when one is not found, the reviewer gets a card to enter it. The backend's
 *  `reviewed_evidence.MUST_ENTER_FIELDS` is this list (a test keeps the two equal): the Evidence tree counts these
 *  fields, and the ones the read flagged `field_not_found`, as values to review exactly because this screen lists them. */
export const KEY_FIELDS = new Set([
  "fuel_type",
  "activity_quantity",
  "activity_unit",
  "service_period_start",
  "service_period_end",
  "transaction_date",
  "facility_name",
  "service_address",
  // refrigerant service records (simplified material balance)
  "refrigerant_type",
  "refrigerant_added",
  "refrigerant_recovered",
  "equipment_capacity",
  "service_date",
]);

/** Fields whose value is a number in a unit: the backend's quantity fields that list units, and the second quantity of a
 *  bill (a test keeps the two equal). */
export const UNIT_FIELDS = new Set(
  (
    "activity_quantity alternate_quantity attributes_sold_quantity biogenic_co2 carbon_content_value " +
    "co2_concentration conveyed_emission_rate disposed_equipment_capacity distance distance_traveled " +
    "emission_factor_ch4 emission_factor_co2 emission_factor_n2o equipment_capacity flue_gas_flow_rate " +
    "fuel_consumption_rate fuel_economy_value fugitive_total gas_pressure gas_temperature heat_content hhv_value " +
    "horsepower_hours hourly_fuel_consumption_rate idling_duration idling_fuel_quantity idling_fuel_rate " +
    "instrument_quantity measured_leak_rate mobile_combustion_total molar_conversion_factor molecular_weight " +
    "nameplate_capacity new_equipment_capacity new_equipment_charge o2_concentration odometer_end odometer_start " +
    "operating_hours operating_time process_total purchased_cooling_total purchased_electricity_total " +
    "purchased_heating_total purchased_steam_total rated_capacity refrigerant_added refrigerant_recovered " +
    "retiring_equipment_capacity retrofit_away_capacity retrofit_to_gas_capacity scope1_ch4 scope1_co2 scope1_hfcs " +
    "scope1_n2o scope1_nf3 scope1_pfcs scope1_sf6 scope1_total scope2_ch4 scope2_co2 scope2_hfcs " +
    "scope2_location_total scope2_market_ch4 scope2_market_co2 scope2_market_hfcs scope2_market_n2o " +
    "scope2_market_nf3 scope2_market_pfcs scope2_market_sf6 scope2_market_total scope2_n2o scope2_nf3 scope2_pfcs " +
    "scope2_sf6 scope3_ch4 scope3_co2 scope3_hfcs scope3_n2o scope3_total selfgen_consumed_quantity sf6_added " +
    "sf6_nameplate_capacity sf6_recovered sf6_removed stationary_combustion_total time_in_service_years ton_miles " +
    "total_charge_capacity"
  ).split(" ")
);

/** Whether a value can't be saved without a unit: its field is one that has a unit, or the read gave it one. Never by the
 *  unit it has now, so a unit typed on a field that has none can be cleared (the server's `unit_left_out` agrees). */
export function hasUnit(field: string | undefined, readUnit: string): boolean {
  return Boolean(readUnit.trim()) || UNIT_FIELDS.has(field ?? "");
}

/** What a rejection says on the value's record, here and when the card rejects it in the session. */
export const REJECTED_ACTION = "rejected, not used in the calculation";

/** Something was read: a blank text is nothing (the backend's `_blank`), a zero or false is a value. */
const readSomething = (value: unknown): boolean => value !== null && value !== undefined && !(typeof value === "string" && value.trim() === "");

export function reviewValuesFromFields(fields: ExtractedField[], evidence: EvidenceItem[]): ReviewValue[] {
  const documents = new Map(evidence.map((item) => [item.documentId, item]));
  const periods = periodsByDocument(fields);
  const recordPeriods = periodsByRecord(fields);
  const printedUnits = printedUnitsByRecord(fields);
  const seen = new Map<string, number>();

  return fields
    .filter(
      // The same rule as the backend's `value_counts`: a value that was read, one with a decision, a field the read
      // missed that the reviewer must enter, or one the read flagged `field_not_found`. Any other empty field is no card.
      (field) =>
        readSomething(field.value) ||
        readSomething(field.correctedValue) ||
        field.reviewStatus !== "unreviewed" ||
        (field.validationFlags ?? []).includes("field_not_found") ||
        KEY_FIELDS.has(fieldNameOf(field) ?? "")
    )
    .map((field) => {
      const document = documents.get(field.documentId);
      const placed = field.reviewedLocation;
      // A value a reviewer placed is drawn where they put it; the read's own place is not changed.
      const location =
        placed?.kind === "page"
          ? ({ kind: "page", page: placed.page_number, region: { x: placed.bounding_box.x, y: placed.bounding_box.y, w: placed.bounding_box.width, h: placed.bounding_box.height } } as const)
          : placed?.kind === "cell"
            ? ({ kind: "cells", sheet: placed.sheet_name ?? "", range: placed.cell_or_range } as const)
            : field.location;
      const candidate = field.reviewToken ? decodeReviewCandidateToken(field.reviewToken) : null;
      const rawValue = candidate?.raw_value ?? candidate?.normalized_value;
      const page = location?.kind === "page" ? location.page : 1;
      const accepted = field.reviewStatus === "accepted";
      const rejected = field.reviewStatus === "rejected";
      const corrected = field.reviewStatus === "corrected" || field.reviewStatus === "keyed_by_reviewer";
      // A card id must be unique even if an extraction repeats a candidate id.
      const repeat = seen.get(field.fieldKey) ?? 0;
      seen.set(field.fieldKey, repeat + 1);
      return {
        id: repeat ? `${field.fieldKey}#${repeat + 1}` : field.fieldKey,
        documentId: field.documentId,
        filename: document?.filename ?? field.documentId,
        documentType:
          document?.detectedType ??
          resolveCanonicalTypeDisplayName({ canonical_type_id: field.canonicalTypeId }) ??
          "Unclassified document",
        facilityId: null,
        notYetKnown: true,
        period: periods.get(field.documentId) ?? "Period not extracted",
        ...(recordPeriods.has(recordKey(field)) ? { recordPeriod: recordPeriods.get(recordKey(field)) } : {}),
        whatItIs: field.fieldLabel,
        scope: scopeOf(field.canonicalTypeId, fieldNameOf(field)),
        value: (corrected ? field.correctedValue : field.value) ?? "",
        unit: (corrected ? field.correctedUnit ?? field.unit : field.unit) ?? "",
        // A value added by hand was not read, whatever unit it was first added with.
        readUnit: field.addedByHand ? "" : field.unit ?? "",
        methodologyFieldId: fieldNameOf(field) ?? undefined,
        reviewState: accepted ? "accepted" : corrected ? "corrected" : rejected ? "rejected" : "to_review",
        originalValue: corrected ? field.value : undefined,
        originalAs: corrected && field.value !== null ? asPrinted(field, candidate, printedUnits) ?? { value: field.value, unit: field.unit ?? "" } : undefined,
        record: [
          {
            kind: "machine",
            actor: field.valueProperties.includes("ai_suggested") ? "Sustentra's AI" : "Extraction",
            at: field.readAt ?? document?.uploadedAt ?? "",
            action: field.value === null || field.addedByHand ? "did not find this on the document" : field.snippet ? `read "${field.snippet}"` : "extracted",
          },
          ...(accepted || corrected || rejected
            ? [{
                kind: "human" as const,
                code: (accepted ? "accepted" : rejected ? "rejected" : field.value === null ? "keyed" : "corrected") as ProvenanceAction,
                actor: field.reviewedBy ?? "Reviewer",
                at: field.reviewedAt ?? "",
                action: field.addedDecisionId && corrected
                  ? "added by hand"
                  : accepted
                  ? field.addedByHand ? "accepted" : "accepted as read"
                  : rejected
                    ? REJECTED_ACTION
                    : field.value === null
                      ? "entered a value the extractor did not find"
                      : `corrected from ${field.value}${field.unit ? ` ${field.unit}` : ""}`,
                ...(rejected && field.rejectionReason ? { reason: field.rejectionReason } : {}),
              }]
            : []),
        ],
        sourceKind: sourceKindOf(document?.format),
        page,
        pageCount: page,
        span:
          location?.kind === "page" && location.region
            ? { page: location.page, ...location.region }
            : null,
        snippet: field.snippet,
        sheet: location?.kind === "cells" ? location.sheet || null : null,
        cell: location?.kind === "cells" ? location.range : null,
        anchor: placed
          ? placedAnchor(document?.format, placed)
          : field.value === null
            ? null
            : anchorOf(document?.format, candidate?.source_reference),
        rawText: rawValue === null || rawValue === undefined ? null : String(rawValue),
        reviewToken: field.reviewToken,
        recordIndex: field.recordIndex ?? null,
        ...(field.addedDecisionId ? { addedDecisionId: field.addedDecisionId } : {}),
        ...(field.addedByHand ? { addedByHand: true } : {}),
        missing: field.value === null && field.correctedValue === null,
        asPrinted: corrected ? undefined : asPrinted(field, candidate, printedUnits),
        ai: aiOf(field),
        ...(warningFlags(field.validationFlags).length ? { warnings: warningFlags(field.validationFlags) } : {}),
        ...(field.valueProperties.includes("estimated_read") ? { estimatedRead: true } : {}),
        ...(field.rereadChanged ? { rereadChanged: true } : {}),
        ...(field.outsideRecord ? { outsideRecord: field.outsideRecord } : {}),
        ...(field.valueChangedSinceReview ? { valueChangedSinceReview: true } : {}),
      } satisfies ReviewValue;
    });
}

/** Where a reviewer put a value, as the content views mark it. */
function placedAnchor(format: EvidenceItem["format"] | undefined, placed: NonNullable<ExtractedField["reviewedLocation"]>) {
  if (placed.kind === "line") return { kind: "line" as const, line: placed.line };
  if (placed.kind === "cell") return anchorOf(format, { sheet_name: placed.sheet_name, cell_or_range: placed.cell_or_range });
  return null;
}

/** Claude's part in a value, from the flags the backend set; undefined when it read nothing here. */
function aiOf(field: ExtractedField): ReviewValue["ai"] {
  const flags = field.valueProperties;
  const alt = field.aiAlternative;
  const suggested = flags.includes("ai_suggested");
  const conflict = flags.includes("ai_conflict");
  const disagrees =
    flags.includes("ai_disagrees") && alt && alt.value !== null
      ? { value: alt.value, unit: alt.unit ?? "", quote: alt.quote ?? "", page: alt.page, ...(alt.readBy ? { readBy: alt.readBy } : {}) }
      : undefined;
  if (!suggested && !conflict && !disagrees) return undefined;
  return { ...(suggested ? { suggested } : {}), ...(conflict ? { conflict } : {}), ...(disagrees ? { disagrees } : {}) };
}

function fieldNameOf(field: ExtractedField): string | null {
  const candidate = field.reviewToken ? decodeReviewCandidateToken(field.reviewToken) : null;
  return typeof candidate?.field_name === "string" ? candidate.field_name : null;
}

/** "2025-01-01 to 2025-06-30" from a document's service period, or the span of its
 *  transaction or service dates (fuel purchases and refrigerant service have a date,
 *  not a billing period). This is data: a request raised from a card saves it as it is, and
 *  the screens show it with readablePeriod ("Jan–Jun 2025"). */
function periodsByDocument(fields: ExtractedField[]): Map<string, string> {
  const found = new Map<string, { start: Set<string>; end: Set<string>; dates: string[] }>();
  for (const field of fields) {
    const name = fieldNameOf(field);
    const value = field.correctedValue ?? field.value;
    if (!value || !name || !["service_period_start", "service_period_end", "transaction_date", "service_date"].includes(name)) continue;
    const entry = found.get(field.documentId) ?? { start: new Set(), end: new Set(), dates: [] };
    if (name === "service_period_start") entry.start.add(value);
    else if (name === "service_period_end") entry.end.add(value);
    else entry.dates.push(value);
    found.set(field.documentId, entry);
  }
  const out = new Map<string, string>();
  found.forEach(({ start, end, dates }, documentId) => {
    if (start.size || end.size) {
      if (start.size > 1 || end.size > 1) {
        const first = [...start].sort()[0];
        const last = [...end].sort().at(-1);
        out.set(documentId, first && last ? `${first} to ${last}` : "Several service periods");
      } else out.set(documentId, periodAsData([...start][0], [...end][0]));
    } else if (dates.length) {
      const sorted = [...dates].sort();
      out.set(documentId, sorted[0] === sorted.at(-1) ? sorted[0] : `${sorted[0]} to ${sorted.at(-1)}`);
    }
  });
  return out;
}

const recordKey = (field: ExtractedField) => `${field.documentId}|${field.recordIndex ?? ""}`;

/** Each record's own period, where a document has several records: none for a record with no date left. */
function periodsByRecord(fields: ExtractedField[]): Map<string, string> {
  const records = new Map<string, ExtractedField[]>();
  for (const field of fields) {
    if (field.recordIndex === null || field.recordIndex === undefined) continue;
    records.set(recordKey(field), [...(records.get(recordKey(field)) ?? []), field]);
  }
  const perDocument = new Map<string, number>();
  records.forEach(([first]) => perDocument.set(first.documentId, (perDocument.get(first.documentId) ?? 0) + 1));
  const out = new Map<string, string>();
  records.forEach((own, key) => {
    if ((perDocument.get(own[0].documentId) ?? 0) < 2) return;
    // The reviewer's date before the read one; a date they rejected or took out of the record is gone.
    const rank = (f: ExtractedField) => (f.reviewStatus === "corrected" || f.reviewStatus === "keyed_by_reviewer" ? 2 : f.reviewStatus === "accepted" ? 1 : 0);
    const dates = own
      .filter((f) => f.reviewStatus !== "rejected" && f.outsideRecord !== "taken_out" && (f.correctedValue ?? f.value))
      .sort((a, b) => rank(b) - rank(a));
    const find = (...names: string[]) => dates.find((f) => names.includes(fieldNameOf(f) ?? ""));
    const start = find("service_period_start");
    const end = find("service_period_end");
    const date = find("transaction_date", "service_date");
    const text = (f: ExtractedField | undefined) => (f ? f.correctedValue ?? f.value ?? "" : "");
    const entered = (f: ExtractedField | undefined) => Boolean(f) && rank(f!) === 2;
    const usePeriod = (start || end) && !(entered(date) && !entered(start) && !entered(end));
    const period = usePeriod ? periodAsData(text(start), text(end)) : text(date);
    if (period) out.set(key, period);
  });
  return out;
}

/** Fields that say whose, where and when a record is: they serve every scope. */
const GENERAL_FIELDS = new Set([
  "facility_name",
  "service_address",
  "account_number",
  "meter_number", // printed on a utility bill; display only
  "statement_date", // the bill's own date; display only, never the service period
  "supersedes_reference", // the earlier bill a revised bill says it replaces
  "supplier_name",
  "service_period_start",
  "service_period_end",
  "transaction_date",
  "service_date",
  "merchant_or_supplier",
  "fueling_location",
  "vehicle_or_equipment_id",
  "transaction_id",
  "equipment_id",
  "service_provider",
  "technician",
]);

/** Fields the recalculation turns into emissions: the quantity, its unit, what was burned,
 *  bought or charged, and (refrigerant) the material balance's terms. */
const CALCULATION_FIELDS = new Set([
  "activity_quantity",
  "activity_unit",
  "fuel_type",
  "energy_type",
  "refrigerant_type",
  "refrigerant_added",
  "refrigerant_recovered",
  "equipment_capacity",
  "service_type",
]);

/**
 * Where a value counts, by its document's type and its field, as the demo places its values:
 * an electricity or thermal quantity feeds Scope 2 location- and market-based alike (the
 * recalculation computes both bases from it), a fuel or refrigerant quantity feeds Scope 1, the
 * fields that say whose, where and when are general, and anything else is not placed.
 */
function scopeOf(canonicalTypeId: string | null, fieldName: string | null): ScopePlacement {
  if (fieldName && GENERAL_FIELDS.has(fieldName)) return "general";
  if (!fieldName || !CALCULATION_FIELDS.has(fieldName)) return "not_placed";
  if (canonicalTypeId === "CT-S2-ELEC" || canonicalTypeId === "CT-S2-THERMAL") return "scope2_both";
  if (canonicalTypeId?.startsWith("CT-S1-")) return "scope1";
  return "not_placed";
}

function sourceKindOf(format: EvidenceItem["format"] | undefined): SourceKind {
  if (format === "pdf") return "pdf";
  if (format === "image") return "image";
  if (format === "xlsx" || format === "csv") return "spreadsheet";
  return "text";
}

/**
 * The engagement's asks laid over the review values, so a card's request decides its state the
 * same way in the session and after a reload. The review API records accepts and corrections
 * only; an ask is saved with the requests and names the card it was raised from
 * (`source.fieldKey`, the card id, which is the candidate id and the same on every load). In the
 * session, the record of every value the request was raised for also points at the ask.
 *
 * A card not accepted or corrected follows its latest request (as the card's chip does): while
 * that request is not yet sent, or sent and waiting, the card is "requested"; once it is
 * resolved or withdrawn, the card is back to review, so it can be accepted or requested again.
 * Its record keeps the line that added it to requests and a line with each request's outcome
 * ("Request 3 resolved", "Request withdrawn"). A card accepted or corrected keeps that state,
 * with the same lines. A follow-up is raised from the request, not the card: it adds no
 * "added to requests" line, but it is the card's latest request.
 */
export function withRequestsFromAsks(values: ReviewValue[], asks: Ask[]): ReviewValue[] {
  const fromCards = asks.filter((ask) => ask.source.origin === "review_value");
  if (fromCards.length === 0) return values;
  const byId = new Map(fromCards.map((ask) => [ask.id, ask]));
  // The values each ask is for: its card, every value whose record points at it, and (for a
  // follow-up) the values of the request it follows.
  const recordedFor = new Map<string, Set<string>>();
  for (const value of values) {
    for (const entry of value.record) {
      if (entry.askId) recordedFor.set(entry.askId, (recordedFor.get(entry.askId) ?? new Set()).add(value.id));
    }
  }
  const forValues = (ask: Ask, seen = new Set<string>()): Set<string> => {
    const ids = new Set(recordedFor.get(ask.id) ?? []);
    if (ask.source.fieldKey) ids.add(ask.source.fieldKey);
    const from = ask.linkedFromAskId ? byId.get(ask.linkedFromAskId) : undefined;
    if (from && !seen.has(from.id)) forValues(from, seen.add(ask.id)).forEach((id) => ids.add(id));
    return ids;
  };
  const byValue = new Map<string, Ask[]>();
  for (const ask of fromCards) {
    forValues(ask).forEach((id) => byValue.set(id, [...(byValue.get(id) ?? []), ask]));
  }
  return values.map((value) => {
    const linked = byValue.get(value.id);
    if (!linked) return value;
    const added = new Set(value.record.flatMap((entry) => (entry.askId ? [entry.askId] : [])));
    const settled = new Set(value.record.flatMap((entry) => (entry.outcomeOf ? [entry.outcomeOf] : [])));
    const lines: ValueRecordEntry[] = [
      ...linked
        .filter((ask) => !ask.linkedFromAskId && !added.has(ask.id))
        .map((ask): ValueRecordEntry => ({ kind: "human", code: ask.state === "not_yet_sent" ? "queued" : "requested", actor: ask.raisedByName, at: ask.raisedAt, action: "added to requests", askId: ask.id })),
      ...linked.filter((ask) => !settled.has(ask.id)).flatMap(outcomeLine),
    ];
    const open = isOpen(latestOf(linked));
    const undecided = value.reviewState === "to_review" || value.reviewState === "requested";
    return {
      ...value,
      reviewState: undecided ? (open ? "requested" : "to_review") : value.reviewState,
      record: lines.length ? inTimeOrder([...value.record, ...lines]) : value.record,
    };
  });
}

/** The card's latest request: the one raised last (a follow-up comes after the request it follows). */
function latestOf(asks: Ask[]): Ask {
  return asks.reduce((latest, ask) => (ask.raisedAt >= latest.raisedAt ? ask : latest));
}

/** Not yet sent, or sent and waiting on the client. */
function isOpen(ask: Ask): boolean {
  return ask.state === "not_yet_sent" || ask.state === "requested";
}

/** A request's outcome on the card's record: "Request 3 resolved", "Request withdrawn". */
function outcomeLine(ask: Ask): ValueRecordEntry[] {
  if (ask.state !== "resolved" && ask.state !== "withdrawn") return [];
  const event = [...ask.history].reverse().find((e) => e.kind === ask.state);
  const name = ask.requestNumber != null ? `Request ${ask.requestNumber}` : "Request";
  const reason = ask.state === "withdrawn" ? ask.withdrawReason : ask.resolution?.note;
  return [
    {
      kind: "human",
      code: ask.state === "resolved" ? "resolved" : "withdrawn",
      actor: event?.actorName ?? ask.resolution?.by ?? ask.raisedByName,
      at: event?.at ?? ask.resolution?.at ?? ask.raisedAt,
      action: `${name} ${ask.state}`,
      ...(reason ? { reason } : {}),
      outcomeOf: ask.id,
    },
  ];
}

/** The reading first, then what people did, oldest first (a line with no time stays last). */
function inTimeOrder(record: ValueRecordEntry[]): ValueRecordEntry[] {
  const time = (entry: ValueRecordEntry) => {
    const t = Date.parse(entry.at);
    return Number.isNaN(t) ? Number.POSITIVE_INFINITY : t;
  };
  return [
    ...record.filter((entry) => entry.kind === "machine"),
    ...record.filter((entry) => entry.kind !== "machine").sort((a, b) => time(a) - time(b)),
  ];
}
