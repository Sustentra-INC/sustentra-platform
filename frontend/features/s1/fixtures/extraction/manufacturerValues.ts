import type { ReviewValue, ScopePlacement, SourceKind, ValueRecordEntry } from "../../types/review";
import type { SourceRef } from "../../types/verificationResults";
import { claudeReadings } from "../ai/claudeReadings";
import { manufacturerEvidence } from "../evidence/manufacturerEvidence";
import { verificationLines } from "../verification/resultsDataset";
import { engagementConfig } from "../engagementConfig";
import {
  FACTOR_ROWS,
  LETTER_FACTS,
  WORKBOOK_CELLS,
  billFacts,
  billModel,
  fleetFacts,
  num,
  photoFacts,
  propaneFacts,
  propaneModel,
  ticketFacts,
  type Fact,
} from "../../utils/demoDocFacts";
import { PROPANE_BY_DOC, fleetQuarter } from "./demoQuantities";
import { applyReviewDecisions } from "./reviewDecisions";

/**
 * Extracted values for Cascade Provisions, keyed to the workspace documents.
 * Enough breadth to exercise the navigator (facility -> type, entity-level
 * workbook sections, not-yet-known), plus:
 *   - Scope 2 always as two values (location-based + market-based)
 *   - a corrected value that keeps the machine original visible
 *   - a requested value
 *   - a value the extractor could not find (Missing data pre-fill)
 *   - values with a span (overlay renderer) and values without (fallback)
 *   - the two stressor walls (312 mileage rows, 218 supplier rows)
 */

const FAC = { tualatin: "facility-tualatin", kent: "facility-kent", modesto: "facility-modesto" } as const;
const FAC_NAME: Record<string, string> = {
  "facility-tualatin": "Tualatin Plant",
  "facility-kent": "Kent Cannery",
  "facility-modesto": "Modesto Bottling",
};

let n = 0;
const machine = (value: string, from = "from page"): ValueRecordEntry[] => [
  { kind: "machine", actor: "System", at: "2025-09-10T08:00:00Z", action: "read", reason: `${value} · ${from}` },
];

/** Placeholder methodology field id, stable per (what-it-is + scope). */
function mfPlaceholder(whatItIs: string, scope: ScopePlacement): string {
  const slug = whatItIs.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  const scopeTag = scope.startsWith("scope2") ? `-${scope}` : "";
  return `MF-PLH-${slug}${scopeTag}`;
}

function rv(p: Partial<ReviewValue> & { documentId: string; filename: string; documentType: string; whatItIs: string; scope: ScopePlacement; value: string; unit: string }): ReviewValue {
  n += 1;
  return {
    id: p.id ?? `V-${String(n).padStart(4, "0")}`,
    methodologyFieldId: p.methodologyFieldId ?? mfPlaceholder(p.whatItIs, p.scope),
    facilityId: p.facilityId ?? null,
    period: p.period ?? "2025",
    reviewState: p.reviewState ?? "to_review",
    record: p.record ?? machine(`${p.value} ${p.unit}`),
    sourceKind: (p.sourceKind ?? "pdf") as SourceKind,
    page: p.page ?? 1,
    pageCount: p.pageCount ?? 2,
    span: p.span ?? null,
    snippet: p.snippet ?? null,
    ...p,
  };
}

const values: ReviewValue[] = [];
const slug = (fid: string) => FAC_NAME[fid].split(" ")[0].toLowerCase();

// electricity · Scope 2 always two values (location + market), with a span.
function electricity(fid: string, month: string, kwh: number, documentId = `DOC-${slug(fid)}-elec-${month.toLowerCase()}`) {
  const file = `${slug(fid)}_electric_${month.toLowerCase()}_2025.pdf`;
  const period = `${month} 2025`;
  const span = { page: 1, x: 0.58, y: 0.42, w: 0.3, h: 0.05 };
  values.push(
    rv({
      documentId,
      filename: file,
      documentType: "Electricity bill",
      facilityId: fid,
      period,
      whatItIs: "Electricity consumed",
      scope: "scope2_location",
      value: kwh.toLocaleString(),
      unit: "kWh",
      sourceKind: "pdf",
      span,
      requestPreselect: "clarify",
    }),
    rv({
      documentId,
      filename: file,
      documentType: "Electricity bill",
      facilityId: fid,
      period,
      whatItIs: "Electricity consumed",
      scope: "scope2_market",
      value: kwh.toLocaleString(),
      unit: "kWh",
      sourceKind: "pdf",
      span,
      requestPreselect: "clarify",
    })
  );
}

// natural gas · Scope 1, with a span.
function gas(fid: string, month: string, therms: number, extra?: Partial<ReviewValue>) {
  const file = `${slug(fid)}_gas_${month.toLowerCase()}_2025.pdf`;
  values.push(
    rv({
      documentId: `DOC-${slug(fid)}-gas-${month.toLowerCase()}`,
      filename: file,
      documentType: "Natural gas bill",
      facilityId: fid,
      period: `${month} 2025`,
      whatItIs: "Natural gas consumed",
      scope: "scope1",
      value: therms.toLocaleString(),
      unit: "therms",
      sourceKind: "pdf",
      span: { page: 1, x: 0.6, y: 0.5, w: 0.28, h: 0.05 },
      requestPreselect: "clarify",
      ...extra,
    })
  );
}

/**
 * What each bill reads, taken from the documents Verification results recomputes from, so a
 * bill shows the same figure on Evidence, in review and in Verification results.
 * Electricity is in MWh there and in kWh on the bill.
 */
const BILL_READS = (() => {
  const reads = new Map<string, number>();
  const take = (source?: SourceRef) => {
    if (source?.kind === "records") source.items.forEach((d) => reads.set(d.filename, d.quantity));
    else if (source?.kind === "document") reads.set(source.filename, source.quantity);
  };
  for (const line of verificationLines)
    for (const facility of line.facilities ?? []) for (const step of facility.steps) [...step.how, step.reported, step.recomputed].forEach((c) => take(c?.source));
  return reads;
})();

const isMissingValue = (v: ReviewValue) => Boolean(v.missing) || v.value === "not found";

const MONTH_NAME = (m: string) => m.charAt(0).toUpperCase() + m.slice(1);

// Every monthly electricity and gas bill on Evidence gets its reading.
for (const doc of manufacturerEvidence) {
  const bill = /^(tualatin|kent|modesto)_(electric|gas)_([a-z]{3})_2025\.pdf$/.exec(doc.filename);
  const read = BILL_READS.get(doc.filename);
  if (!bill || read === undefined || !doc.facilityId) continue;
  if (bill[2] === "electric") electricity(doc.facilityId, MONTH_NAME(bill[3]), Math.round(read * 1000), doc.documentId);
  else gas(doc.facilityId, MONTH_NAME(bill[3]), Math.round(read), { documentId: doc.documentId });
}

([FAC.tualatin, FAC.kent, FAC.modesto] as string[]).forEach((fid, i) => {
  // refrigerant · Scope 1, no span (fallback state).
  values.push(
    rv({
      documentId: `DOC-${slug(fid)}-refrig`,
      filename: `${slug(fid)}_refrigerant_service.pdf`,
      documentType: "Refrigerant service log or refrigerant purchase invoice",
      facilityId: fid,
      period: "2025",
      whatItIs: "R-404A added on service",
      scope: "scope1",
      value: `${12 + i * 3}`,
      unit: "kg",
      sourceKind: "pdf",
      span: null,
      snippet: "Charge added: R-404A 12 kg · unit RTU-3",
      requestPreselect: "clarify",
    })
  );
  // meter · Scope 2 location, image, no span.
  values.push(
    rv({
      documentId: `DOC-${slug(fid)}-meter`,
      filename: `${slug(fid)}_meter_dec.jpg`,
      documentType: "Meter reading or meter photo",
      facilityId: fid,
      period: "Dec 2025",
      whatItIs: "Electricity meter read",
      scope: "scope2_location",
      value: (512340 + i * 1000).toLocaleString(),
      unit: "kWh",
      sourceKind: "image",
      span: null,
      snippet: "Photo of dial meter · read entered by verifier",
    })
  );
});

// a withdrawn document open in review · cards grey, actions disabled, reason.
values.push(
  rv({
    documentId: "DOC-tualatin-elec-jul-dupe",
    filename: "tualatin_electric_july_copy.pdf",
    documentType: "Electricity bill",
    facilityId: FAC.tualatin,
    period: "Jul 2025",
    whatItIs: "Electricity consumed",
    scope: "scope2_location",
    value: Math.round((BILL_READS.get("tualatin_electric_jul_2025.pdf") ?? 0) * 1000).toLocaleString(),
    unit: "kWh",
    withdrawn: true,
    withdrawnReason: "Document withdrawn · duplicate of the July electricity bill.",
    span: { page: 1, x: 0.58, y: 0.42, w: 0.3, h: 0.05 },
  })
);

// one corrected value (machine original stays visible) · Tualatin April gas.
// The corrected April bill reads what the April bill reads; the reading dropped a digit.
const APRIL_GAS = Math.round(BILL_READS.get("tualatin_gas_apr_2025.pdf") ?? 34200);
const APRIL_MISREAD = Math.round(APRIL_GAS / 10).toLocaleString();
gas(FAC.tualatin, "AprCorr", APRIL_GAS, {
  documentId: "DOC-tualatin-gas-aprcorr",
  filename: "tualatin_gas_apr_2025_corrected.pdf",
  period: "Apr 2025",
  reviewState: "corrected",
  originalValue: APRIL_MISREAD,
  record: [
    { kind: "machine", actor: "System", at: "2025-09-10T08:00:00Z", action: "read", reason: `${APRIL_MISREAD} therms · from page` },
    { kind: "human", actor: "M. Osei", at: "2025-09-15T10:24:00Z", action: "corrected value", reason: `OCR dropped a digit · ${APRIL_GAS.toLocaleString()} on the page` },
  ],
});

// one accepted value · Kent January electricity location-based.
values.push(
  rv({
    documentId: "DOC-kent-elec-jan",
    filename: "kent_electric_jan_2025.pdf",
    documentType: "Electricity bill",
    facilityId: FAC.kent,
    period: "Jan 2025",
    whatItIs: "Peak demand",
    scope: "not_placed",
    value: "1,240",
    unit: "kW",
    reviewState: "accepted",
    record: [
      { kind: "machine", actor: "System", at: "2025-09-10T08:00:00Z", action: "read", reason: "1,240 kW · from page" },
      { kind: "human", actor: "M. Osei", at: "2025-09-15T10:05:00Z", action: "accepted as read" },
    ],
    span: { page: 1, x: 0.6, y: 0.62, w: 0.2, h: 0.04 },
  })
);

// one requested value · Modesto refrigerant recovered (illegible).
values.push(
  rv({
    documentId: "DOC-modesto-refrig",
    filename: "modesto_refrigerant_service.pdf",
    documentType: "Refrigerant service log or refrigerant purchase invoice",
    facilityId: FAC.modesto,
    period: "2025",
    whatItIs: "R-404A recovered on service",
    scope: "scope1",
    value: "n/a",
    unit: "kg",
    reviewState: "requested",
    requestPreselect: "clarify",
    record: [
      { kind: "machine", actor: "System", at: "2025-09-10T08:00:00Z", action: "read", reason: "no value · illegible" },
      { kind: "human", actor: "M. Osei", at: "2025-09-15T09:58:00Z", action: "requested from client", reason: "service log illegible · asked for the invoice" },
    ],
    span: null,
    snippet: "Recovered to cylinder: (illegible)",
  })
);

// a value the extractor could not find (Missing data pre-fill).
values.push(
  rv({
    documentId: "DOC-PARTIAL",
    filename: "kent_gas_sep_2025.pdf",
    documentType: "Natural gas bill",
    facilityId: FAC.kent,
    period: "Sep 2025",
    whatItIs: "Service period end date",
    scope: "not_placed",
    value: "not found",
    unit: "",
    // Not printed on the bill: the reviewer enters it or asks for it, never accepts it as read (W-13).
    missing: true,
    requestPreselect: "missing_data",
    span: null,
    snippet: "Service period: 2025-09-01 to (not printed)",
  })
);

// entity-level: inventory workbook, children are its sections.
const wbSpread = (cell: string) => ({ sourceKind: "spreadsheet" as SourceKind, sheet: "Inventory", cell, span: null });
values.push(
  rv({ documentId: "DOC-WORKBOOK", filename: "cascade_inventory_workbook_2025.xlsx", documentType: "Inventory workbook", entityLevel: true, section: "general", period: "FY2025", whatItIs: "Organizational boundary approach", scope: "general", value: "Operational control", unit: "", ...wbSpread("B3") }),
  rv({ documentId: "DOC-WORKBOOK", filename: "cascade_inventory_workbook_2025.xlsx", documentType: "Inventory workbook", entityLevel: true, section: "scope1", period: "FY2025", whatItIs: "Total Scope 1 (client calc)", scope: "scope1", value: "18,240", unit: "tCO₂e", ...wbSpread("D12") }),
  rv({ documentId: "DOC-WORKBOOK", filename: "cascade_inventory_workbook_2025.xlsx", documentType: "Inventory workbook", entityLevel: true, section: "scope1", period: "FY2025", whatItIs: "Stationary combustion subtotal", scope: "scope1", value: "12,110", unit: "tCO₂e", ...wbSpread("D14") }),
  rv({ documentId: "DOC-WORKBOOK", filename: "cascade_inventory_workbook_2025.xlsx", documentType: "Inventory workbook", entityLevel: true, section: "scope2", period: "FY2025", whatItIs: "Total Scope 2, location-based (client calc)", scope: "scope2_location", value: "9,880", unit: "tCO₂e", ...wbSpread("D20") }),
  rv({ documentId: "DOC-WORKBOOK", filename: "cascade_inventory_workbook_2025.xlsx", documentType: "Inventory workbook", entityLevel: true, section: "scope2", period: "FY2025", whatItIs: "Total Scope 2, market-based (client calc)", scope: "scope2_market", value: "7,410", unit: "tCO₂e", ...wbSpread("D21") })
);

// entity-level: boundary statement (text) and factor list.
values.push(
  rv({ documentId: "DOC-BOUNDARY", filename: "cascade_org_boundary_statement.pdf", documentType: "Organizational boundary statement", entityLevel: true, period: "FY2025", whatItIs: "Consolidation approach stated", scope: "general", value: "Operational control", unit: "", sourceKind: "text", span: null, snippet: "“The company consolidates on an operational-control basis for the 2025 reporting year.”" }),
  rv({ documentId: "DOC-FACTORS", filename: "cascade_emission_factors_2025.pdf", documentType: "Emission factor source list", entityLevel: true, period: "FY2025", whatItIs: "Grid emission factor cited (WECC)", scope: "not_placed", value: "0.223", unit: "kgCO₂e/kWh", sourceKind: "pdf", span: { page: 1, x: 0.5, y: 0.3, w: 0.24, h: 0.04 } })
);

// not-yet-known: a value read from an unclassified file.
values.push(
  rv({ documentId: "DOC-UNCLASS-1", filename: "IMG_2231.jpg", documentType: "Type unresolved", notYetKnown: true, period: "unknown", whatItIs: "Number read from an unclassified image", scope: "not_placed", value: "1,204", unit: "(unit unread)", sourceKind: "image", span: null, snippet: "1,204 · type not set" })
);

// ---- stressor 1: mileage report, 312 rows from one file (Scope 1) ----
for (let i = 1; i <= 312; i += 1) {
  values.push(
    rv({
      documentId: "DOC-MILEAGE",
      filename: "mileage_reimbursement_2025.xlsx",
      documentType: "Mileage or expense report",
      facilityId: FAC.tualatin,
      period: "2025",
      whatItIs: `Trip ${String(i).padStart(3, "0")} · mileage claimed`,
      scope: "scope1",
      value: `${18 + ((i * 7) % 140)}`,
      unit: "mi",
      sourceKind: "spreadsheet",
      sheet: "Mileage",
      cell: `C${i + 1}`,
      span: null,
    })
  );
}

// ---- stressor 2: supplier roster, 218 entries (not placed) ----
for (let i = 1; i <= 218; i += 1) {
  values.push(
    rv({
      documentId: "DOC-ROSTER",
      filename: "supplier_roster_FY2025.csv",
      documentType: "Supplier roster",
      entityLevel: true,
      period: "FY2025",
      whatItIs: `Supplier ${String(i).padStart(3, "0")} · annual spend`,
      scope: "not_placed",
      value: `$${((12 + ((i * 13) % 900)) * 1000).toLocaleString()}`,
      unit: "",
      sourceKind: "spreadsheet",
      sheet: "Suppliers",
      cell: `E${i + 1}`,
      span: null,
    })
  );
}

// What Claude read where the rules found nothing, or read differently (fixtures/ai/claudeReadings.ts).
values.push(...claudeReadings(values).map((r) => rv(r)));

// Each value belongs to the Evidence row for its file: where a value was keyed to another id
// (refrigerant logs, meter photos, reference documents), it takes the row's.
const evidenceIds = new Set(manufacturerEvidence.map((e) => e.documentId));
const rowForFile = new Map<string, string | null>();
for (const e of manufacturerEvidence) rowForFile.set(e.filename, rowForFile.has(e.filename) ? null : e.documentId);
for (const v of values) {
  const row = evidenceIds.has(v.documentId) ? null : rowForFile.get(v.filename);
  if (row) v.documentId = row;
}

// Fleet statements and propane invoices the rules read nothing else from: the quantity the
// schedule counts, so a reviewer's decision on the document has a value to sit on.
const CODE_OF: Record<string, string> = { "facility-tualatin": "tualatin", "facility-kent": "kent", "facility-modesto": "modesto" };
const MONTH_LABEL = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
for (const doc of manufacturerEvidence) {
  const own = values.filter((v) => v.documentId === doc.documentId);
  const code = doc.facilityId ? CODE_OF[doc.facilityId] : undefined;
  const common = { documentId: doc.documentId, filename: doc.filename, documentType: doc.detectedType ?? "", facilityId: doc.facilityId };
  if (doc.detectedType === "Fleet fuel statement" && code) {
    const q = Number(/_q(\d)_/.exec(doc.filename)?.[1] ?? 1);
    const period = `Q${q} 2025`;
    const gal = fleetQuarter(code, q).gal.toLocaleString();
    if (!own.length) {
      values.push(rv({ ...common, period, whatItIs: "Fuel purchased", scope: "scope1", value: gal, unit: "gal", docAnchor: "fuel-purchased", snippet: `Fuel purchased (statement summary) ${gal} gal` }));
    } else if (!own.some((v) => !v.ai)) {
      // Every value on this statement is Claude's note: the statement's own period is what the rules read.
      values.push(rv({ ...common, period, whatItIs: "Statement period", scope: "not_placed", value: `Q${q} 2025`, unit: "", docAnchor: "statement-period", snippet: `Statement period Q${q} 2025` }));
    }
  }
  if (doc.detectedType === "Other fuel invoice" && code && PROPANE_BY_DOC[doc.filename] !== undefined) {
    const period = `${MONTH_LABEL[Number((doc.periodStart ?? "2025-01").slice(5, 7)) - 1]} 2025`;
    const gal = PROPANE_BY_DOC[doc.filename].toLocaleString();
    values.push(rv({ ...common, period, whatItIs: "Fuel delivered", scope: "scope1", value: gal, unit: "gal", snippet: `Propane delivered ${gal} gal` }));
    // The August invoice does not print the fuel type: the reviewer still has to fill it in.
    if (doc.filename === "modesto_propane_aug.pdf") values.push(rv({ ...common, period, whatItIs: "Fuel type", scope: "not_placed", value: "not found", unit: "", missing: true, requestPreselect: "missing_data", snippet: "Fuel type (not printed)" }));
  }
  // A December 2024 bill that is in the folder by mistake: the quantity it reads is still a reading.
  if (doc.documentId === "DOC-WRONGYEAR" && !own.length) {
    values.push(rv({ ...common, period: "Dec 2024", whatItIs: "Electricity consumed", scope: "scope2_location", value: (590_000).toLocaleString(), unit: "kWh", span: { page: 1, x: 0.58, y: 0.42, w: 0.3, h: 0.05 } }));
  }
}

// Every figure a drawn document prints that the reading takes gets its own value, so each
// highlight on the page has a card on the right (the page and the cards share demoDocFacts).
// These stay "to review" like every other reading, and none is placed in a scope.
{
  const byDoc = new Map<string, ReviewValue[]>();
  for (const v of values) byDoc.set(v.documentId, [...(byDoc.get(v.documentId) ?? []), v]);
  const added: ReviewValue[] = [];
  for (const own of byDoc.values()) {
    const first = own[0];
    const has = (what: string) => own.some((v) => v.whatItIs === what);
    const hasAnchor = (anchor: string) => own.some((v) => v.docAnchor === anchor);
    const find = (re: RegExp) => own.find((v) => re.test(v.whatItIs) && !v.docAnchor);
    const facility = engagementConfig.facilities.find((f) => f.facilityId === first.facilityId);
    const address = facility?.address ?? "Corporate office";
    const base = {
      documentId: first.documentId,
      filename: first.filename,
      documentType: first.documentType,
      facilityId: first.facilityId,
      period: first.period,
      scope: "not_placed" as ScopePlacement,
      sourceKind: first.sourceKind,
      entityLevel: first.entityLevel,
      withdrawn: first.withdrawn,
      withdrawnReason: first.withdrawnReason,
    };
    const take = (facts: Fact[], pageCount: number) => {
      for (const fact of facts) {
        if (hasAnchor(fact.anchor) || has(fact.whatItIs)) continue;
        const text = `${fact.value}${fact.unit ? ` ${fact.unit}` : ""}`;
        added.push(rv({ ...base, whatItIs: fact.whatItIs, value: fact.value, unit: fact.unit, docAnchor: fact.anchor, page: fact.page, pageCount, span: null, snippet: `${fact.whatItIs} ${text}` }));
      }
    };
    if (first.documentType === "Electricity bill" || first.documentType === "Natural gas bill") {
      const kind = first.documentType === "Electricity bill" ? "electricity" : "gas";
      const model = billModel({ documentId: first.documentId, kind, facilityId: first.facilityId ?? null, period: first.period, qty: num(find(/consumed/i)?.value), demandKw: num(find(/peak demand/i)?.value) });
      // A bill that does not print its end date has no end-of-period read to highlight either.
      const noEnd = own.some((v) => /service period end/i.test(v.whatItIs) && isMissingValue(v));
      take(billFacts(model, address).filter((f) => !(noEnd && (f.anchor === "service-period-end" || f.anchor === "current-read-date"))), 2);
    } else if (first.documentType === "Fleet fuel statement") {
      const fuel = find(/fuel purchased/i);
      take(fleetFacts(first.documentId, first.period, address, fuel?.ai?.disagrees?.value ?? fuel?.value ?? "1,800", has), 2);
    } else if (/refrigerant/i.test(first.documentType)) {
      take(ticketFacts(first.documentId, address, own.some((v) => /recovered/i.test(v.whatItIs) && !v.docAnchor)), 1);
    } else if (first.documentType === "Other fuel invoice") {
      const gal = find(/fuel delivered/i);
      const model = propaneModel(first.documentId, first.period, num(gal?.value));
      take(propaneFacts(model, address, has("Fuel type")), 1);
    } else if (first.documentType === "Meter reading or meter photo") {
      take(photoFacts(first.documentId), 1);
    } else if (first.documentType === "Inventory workbook") {
      for (const c of WORKBOOK_CELLS) {
        if (own.some((v) => v.cell === c.cell)) continue;
        added.push(rv({ ...base, section: c.section, whatItIs: c.whatItIs, value: c.value, unit: c.unit, sourceKind: "spreadsheet", sheet: "Inventory", cell: c.cell, span: null, snippet: `${c.whatItIs} ${c.value}${c.unit ? ` ${c.unit}` : ""}` }));
      }
    } else if (first.documentType === "Emission factor source list") {
      for (const r of FACTOR_ROWS) {
        added.push(rv({ ...base, whatItIs: r.whatItIs, value: r.value, unit: r.unit, docAnchor: `factor-${r.source}`, page: 1, pageCount: 1, span: null, snippet: `${r.whatItIs} ${r.value}${r.unit ? ` ${r.unit}` : ""}` }));
      }
    } else if (first.documentType === "Organizational boundary statement") {
      take(LETTER_FACTS, 1);
    }
  }
  values.push(...added);
}

// A withdrawn document's values stay on it, greyed (the reason is the Evidence row's note).
for (const doc of manufacturerEvidence) {
  if (doc.disposition !== "withdrawn") continue;
  for (const v of values) if (v.documentId === doc.documentId) { v.withdrawn = true; v.withdrawnReason = `Document withdrawn · ${doc.note ?? "set aside by the reviewer."}`; }
}

// The review decisions: who accepted what, once, for every screen.
applyReviewDecisions(values, manufacturerEvidence);

export const manufacturerValues: ReviewValue[] = values;
export const FACILITY_NAMES = FAC_NAME;
