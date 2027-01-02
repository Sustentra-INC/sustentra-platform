/**
 * Demo backend: the Evidence tree, a line's supporting schedule and the document placement save.
 * Shapes are those of `features/s1/api/evidenceTree.ts` (the backend's evidence_tree_service);
 * the data is the demo line model (`linesModel.ts`), built from the fixture documents.
 */
import type {
  CalculationLine, CoverageStatus, EvidenceTree, IdentifierGroup, LineSchedule, ScheduleHistoryEntry, ScheduleRow, ScheduleValue, TreeCounts, TreeDocRow, TreeLevel2,
} from "../api/evidenceTree";
import type { WorkpaperItem } from "../api/workpaper";
import type { DocumentDecision } from "../types/evidence";
import {
  BLOCK_SUMMARY, BLOCK_UNASSIGNED, CATEGORIES, SCOPES, SUPPORTING_UNASSIGNED, buildModel, daysBetween, generalPlacement, monthCoverage, recordsOn,
  type Model, type ModelLine, type ModelRecord,
} from "./linesModel";
import { DEMO_LOCKED_CATEGORIES } from "./recalcDataRollup";
import { demoError } from "./errors";
import { largeFixtureSize, padTree } from "./largeFixture";
import { demoDecisions, demoEngagement, demoFromRequests, saveDemoDecision } from "./state";
import type { DemoRoute } from "./types";

const CATEGORY_SCOPE = Object.fromEntries(CATEGORIES.map(([k, , s]) => [k, s]));

/** The calculation a line feeds (the backend's CalculationLine.family): null when none reads it. */
function familyOfLine(line: ModelLine): CalculationLine["family"] {
  if (line.category === "fugitive") return "fugitive";
  if (line.category === "purchased_energy") return line.level2 === "electricity" ? "electricity" : line.level2 === "steam" ? "steam" : null;
  if (line.category === "mobile" || line.anchor_kind === "vehicle_group") return "mobile";
  if ((line.category === "stationary" || line.category === "biogenic") && line.anchor_kind === "facility") return "stationary";
  return null;
}

const FAMILY_OF_KIND: Partial<Record<ModelRecord["kind"], TreeDocRow["value_family"]>> = {
  gas: "stationary", propane: "stationary", fleet: "mobile", electricity: "electricity", refrigerant: "fugitive", steam: "steam",
};

function lineOf(line: ModelLine): CalculationLine {
  return { ...line, family: familyOfLine(line) };
}

function counts(parts: ModelRecord[]): TreeCounts {
  const seen = new Map<string, ModelRecord>();
  for (const r of parts) seen.set(r.documentId, r);
  let values = 0, accepted = 0, issues = 0;
  for (const r of seen.values()) { values += r.values; accepted += r.acceptedValues; issues += r.issues; }
  return {
    documents: seen.size, values, accepted, to_review: Math.max(0, values - accepted - issues), issues,
    pct_accepted: values ? Math.round((1000 * accepted) / values) / 10 : 0,
  };
}

function periodOf(r: ModelRecord): { start: string | null; end: string | null } {
  return { start: r.start, end: r.end };
}

export function buildTree(facilityId: string | null): EvidenceTree {
  const model = buildModel();
  const byKey = new Map(model.lines.map((l) => [l.key, l]));
  const facilityName = new Map(model.facilities.map((f) => [f.facilityId, f.name]));
  const shown = model.lines.filter((l) => !facilityId || l.facility_id === facilityId);

  const rows = new Map<string, { row: TreeDocRow; record: ModelRecord }[]>();
  for (const record of model.records) {
    const slots = model.slots.get(record.documentId) ?? [];
    for (const slot of slots) {
      const line = byKey.get(slot.target);
      const fid = line ? line.facility_id : record.facilityId;
      const p = periodOf(record);
      const row: TreeDocRow = {
        document_id: record.documentId, file_name: record.fileName, period_start: p.start, period_end: p.end,
        facility_id: fid, facility_name: fid ? facilityName.get(fid) ?? null : null,
        facility_note: fid ? null : record.facilityNote,
        processing_status: record.processingStatus, detected_type: record.detectedType,
        also_in: slots.filter((s) => s.target !== slot.target && byKey.has(s.target)).map((s) => s.target),
        // Block 1 is reference only: its documents carry no values to accept, whatever their type
        values: slot.target === BLOCK_SUMMARY ? 0 : record.values, accepted: slot.target === BLOCK_SUMMARY ? 0 : record.acceptedValues, flags: [...slot.flags], placement_from: slot.target,
        value_family: FAMILY_OF_KIND[record.kind] ?? null,
      };
      // Documents from requests (requests.md, evidence-tree additions): where it came from, and what still waits.
      row.valuesToAccept = Math.max(0, row.values - row.accepted);
      const from = demoFromRequests().get(record.documentId);
      row.fromRequest = from
        ? { by: from.by, at: from.at, action: from.action, askId: from.askId, replyId: from.replyId, fileId: from.fileId, replacedDocumentId: from.replacedDocumentId, listedUntilOpened: from.listedUntilOpened }
        : null;
      if (facilityId && row.facility_id !== facilityId) continue;
      rows.set(slot.target, [...(rows.get(slot.target) ?? []), { row, record }]);
    }
  }
  // A replaced document stays on record where its replacement now sits (the replacement takes the old one's folder).
  const supersededAt = new Map<string, TreeDocRow[]>();
  const replacedFromRequests = new Set([...demoFromRequests().values()].map((f) => f.replacedDocumentId).filter(Boolean));
  for (const aside of model.setAside) {
    if (!aside.superseded_by || !aside.kept || !replacedFromRequests.has(aside.document_id)) continue;
    const k = aside.kept;
    const fid = k.facilityId;
    if (facilityId && fid !== facilityId) continue;
    const row: TreeDocRow = {
      document_id: aside.document_id, file_name: aside.file_name, period_start: k.start, period_end: k.end,
      facility_id: fid, facility_name: fid ? facilityName.get(fid) ?? null : null, processing_status: k.processingStatus, detected_type: k.detectedType,
      also_in: [], values: k.values, accepted: k.accepted, flags: [], valuesToAccept: 0, fromRequest: null,
      superseded: true, supersededBy: aside.superseded_by,
    };
    for (const slot of model.slots.get(aside.superseded_by.document_id) ?? []) supersededAt.set(slot.target, [...(supersededAt.get(slot.target) ?? []), { ...row, placement_from: slot.target }]);
  }
  const superseded = (target: string) => supersededAt.get(target) ?? [];
  /** Values not decided yet on documents from requests, each document once (a document on two lines counts once). */
  const pending = (rowsOf: TreeDocRow[]) =>
    [...new Map(rowsOf.filter((r) => r.fromRequest).map((r) => [r.document_id, r.valuesToAccept ?? 0])).values()].reduce((a, b) => a + b, 0);
  const documents = (target: string) =>
    (rows.get(target) ?? []).map((e) => e.row).sort((a, b) => (a.period_start ?? "9999").localeCompare(b.period_start ?? "9999") || a.file_name.localeCompare(b.file_name));
  const countsOf = (targets: string[]) =>
    targets.includes(BLOCK_SUMMARY)
      ? // Block 1 is reference only: documents are counted, values are not
        { ...counts([]), documents: new Set((rows.get(BLOCK_SUMMARY) ?? []).map((e) => e.record.documentId)).size }
      : counts(targets.flatMap((t) => (rows.get(t) ?? []).map((e) => e.record)));

  const scopes = SCOPES.map(([scope, label]) => {
    const categories = CATEGORIES.filter(([, , owner]) => owner === scope).map(([category, clabel]) => {
      const inCategory = shown.filter((l) => l.category === category);
      const level2s = new Map<string, TreeLevel2>();
      for (const line of inCategory) {
        const level2 = level2s.get(line.level2) ?? { level2: line.level2, label: line.level2_label, counts: counts([]), lines: [] };
        const docs = documents(line.key);
        level2.lines.push({ line: lineOf(line), counts: countsOf([line.key]), documents: docs, pendingFromRequests: pending(docs), supersededDocuments: superseded(line.key) });
        level2s.set(line.level2, level2);
      }
      for (const level2 of level2s.values()) {
        level2.counts = countsOf(level2.lines.map((e) => e.line.key));
        level2.pendingFromRequests = pending(level2.lines.flatMap((e) => e.documents));
        // Whose it is: every line of it a reviewer's (in the whole model, filtered or not); the first one made names it.
        const every = model.lines.filter((l) => l.category === category && l.level2 === level2.level2);
        level2.created_by_user = every.every((l) => l.created_by_user);
        if (level2.created_by_user) {
          const first = [...every].sort((a, b) => (a.created_at ?? "").localeCompare(b.created_at ?? "") || a.key.localeCompare(b.key))[0];
          level2.created_by = first?.created_by ?? null;
          level2.created_at = first?.created_at ?? null;
          level2.created_by_name = first?.created_by_name ?? null;
        }
      }
      const general = generalPlacement(category);
      const generalDocs = documents(general);
      const lineDocs = [...level2s.values()].flatMap((l2) => l2.lines.flatMap((e) => e.documents));
      return {
        category, label: clabel, counts: countsOf([...inCategory.map((l) => l.key), general]), level2s: [...level2s.values()],
        pendingFromRequests: pending([...lineDocs, ...generalDocs]),
        general: {
          key: general, label: "Unassigned", kind: "general" as const, feedsCalculation: false, counts: countsOf([general]), documents: generalDocs,
          pendingFromRequests: pending(generalDocs), supersededDocuments: superseded(general),
        },
        // Not in scope for the demo engagement (locked-categories.md): the tree carries `locked`.
        locked: DEMO_LOCKED_CATEGORIES.includes(category),
      };
    });
    const generals = categories.map((c) => c.general.key);
    const scopeDocs = categories.flatMap((c) => [...c.level2s.flatMap((l2) => l2.lines.flatMap((e) => e.documents)), ...c.general.documents]);
    return { scope, label, categories, pendingFromRequests: pending(scopeDocs), counts: countsOf([...shown.filter((l) => CATEGORY_SCOPE[l.category] === scope).map((l) => l.key), ...generals]) };
  });

  const folders = demoEngagement()?.evidenceFolders ?? [];
  const folderIds = new Set(folders.map((f) => f.id));
  const summary = documents(BLOCK_SUMMARY).map((row): TreeDocRow => {
    const folder = demoDecisions().get(row.document_id)?.folderId;
    return { ...row, folder_id: folder && folderIds.has(folder) ? folder : null };
  });
  const blockUnassigned = documents(BLOCK_UNASSIGNED);
  const supportingUnassigned = documents(SUPPORTING_UNASSIGNED);
  const everyRow = [...summary, ...blockUnassigned, ...supportingUnassigned, ...[...rows.values()].flat().map((e) => e.row)];
  const tree: EvidenceTree = {
    blocks: {
      summary, summary_counts: countsOf([BLOCK_SUMMARY]),
      summary_folders: folders.map((f) => ({ folder_id: f.id, name: f.name, documents: summary.filter((r) => r.folder_id === f.id).length })),
      // Summary documents carry no values to accept, so nothing waits there.
      summary_pendingFromRequests: 0,
      summary_superseded: superseded(BLOCK_SUMMARY),
      unassigned: blockUnassigned, unassigned_counts: countsOf([BLOCK_UNASSIGNED]),
      unassigned_pendingFromRequests: pending(blockUnassigned),
      unassigned_superseded: superseded(BLOCK_UNASSIGNED),
      supporting: {
        scopes, unassigned: supportingUnassigned, unassigned_counts: countsOf([SUPPORTING_UNASSIGNED]),
        pendingFromRequests: pending([...scopes.flatMap((sc) => sc.categories.flatMap((c) => [...c.level2s.flatMap((l2) => l2.lines.flatMap((e) => e.documents)), ...(c.general?.documents ?? [])])), ...supportingUnassigned]),
        unassigned_pendingFromRequests: pending(supportingUnassigned),
        unassigned_superseded: superseded(SUPPORTING_UNASSIGNED),
      },
    },
    facilities: model.facilities.map((f) => ({
      facility_id: f.facilityId, name: f.name, address: f.address,
      pendingFromRequests: pending(everyRow.filter((r) => r.facility_id === f.facilityId)),
    })),
    lines: shown.map(lineOf),
    vehicle_groups: model.vehicleGroups,
    anchors_for_contractual: "company",
    // The row parts kept for a superseded document are the demo's own, not the contract's.
    set_aside: model.setAside.map((s) => ({ document_id: s.document_id, file_name: s.file_name, reason: s.reason, ...(s.superseded_by ? { superseded_by: s.superseded_by } : {}) })),
  };
  const large = largeFixtureSize(); // a dev-only switch: the normal demo never pads the tree
  return large === null || facilityId ? tree : padTree(tree, large);
}

/* ------------------------------------ schedule ------------------------------------ */

const NOTES: Record<string, string> = { stationary: "fuel quantity combusted", biogenic: "fuel quantity combusted", mobile: "fuel use quantity", contractual: "certificates retired (MWh)" };

function dateLabel(r: ModelRecord): string {
  return r.kind === "fleet" ? "Statement period" : r.kind === "propane" ? "Delivery date" : r.kind === "refrigerant" ? "Service date" : "Service period";
}

/** Same rule as the backend: Facility and statement date on every line; address, account and meter only on utility-bill lines. */
function isUtilityLine(line: { category: string; level2: string }): boolean {
  return line.category === "purchased_energy" || (line.category === "stationary" && line.level2 === "natural-gas");
}

/** Whitespace collapsed for display; the comparison key is NFKC, case-folded and space-collapsed (the backend's rule). */
function spelling(raw: string | null): [string, string] {
  const text = raw ? raw.split(/\s+/).filter(Boolean).join(" ") : "";
  return [text, text.normalize("NFKC").toLowerCase().split(/\s+/).filter(Boolean).join(" ")];
}

function groupsOf(model: Model, line: { category: string; level2: string }, on: ModelRecord[]): IdentifierGroup[] {
  const all: [string, (r: ModelRecord) => string | null][] = [
    ["Facility", (r) => (r.facilityId ? model.facilities.find((f) => f.facilityId === r.facilityId)?.name ?? null : null)],
    ["Service address", (r) => r.address],
    ["Account number", (r) => r.account],
    ["Meter number", (r) => r.meter],
    // The bill's own date, on every line. The demo documents carry none, so the group says so (never the period).
    ["Statement date", () => null],
  ];
  const defs = isUtilityLine(line) ? all : [all[0], all[4]];
  return defs.map(([label, get]) => {
    const groups = new Map<string, { document_id: string; file_name: string; matched_by?: string }[]>();
    const shown = new Map<string, string>();
    for (const r of on) {
      const [text, norm] = spelling(get(r));
      if (!text) continue;
      if (!shown.has(norm)) shown.set(norm, text);
      groups.set(norm, [...(groups.get(norm) ?? []), { document_id: r.documentId, file_name: r.fileName, ...(label === "Facility" ? { matched_by: r.matchedBy } : {}) }]);
    }
    const withValue = new Set([...groups.values()].flat().map((d) => d.document_id));
    const group: IdentifierGroup = {
      label,
      values: [...groups.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([norm, documents]) => ({ value: shown.get(norm) as string, documents: documents.sort((a, b) => a.file_name.localeCompare(b.file_name)) })),
      not_found: on.filter((r) => !withValue.has(r.documentId)).map((r) => ({ document_id: r.documentId, file_name: r.fileName })),
      documents_with: withValue.size, documents_total: on.length,
    };
    if (label === "Facility") group.matched_by = [...new Set([...groups.values()].flat().map((d) => d.matched_by as string))].sort();
    return group;
  });
}

function money(n: number): string {
  return n.toLocaleString("en-US", { maximumFractionDigits: 4 });
}

export function buildSchedule(lineKey: string): LineSchedule | null {
  const model = buildModel();
  const line = model.lines.find((l) => l.key === lineKey);
  if (!line) return null;
  const on = recordsOn(model, lineKey).sort((a, b) => (a.start ?? "9999").localeCompare(b.start ?? "9999") || a.fileName.localeCompare(b.fileName));
  const quantified = on.filter((r) => r.quantity !== null);
  const rows: ScheduleRow[] = [];
  const values: ScheduleValue[] = [];
  const history: ScheduleHistoryEntry[] = [];
  const hasDistance = quantified.some((r) => r.distance !== null);
  for (const r of on) {
    const days = r.start && r.end && r.end >= r.start ? daysBetween(r.start, r.end) : null;
    const label = dateLabel(r);
    rows.push({
      record_key: `${r.documentId}:0`, record_index: 0, accepted: r.accepted, decision: r.decision,
      waiting_on: [...r.waiting], rejected_fields: [],
      date: { start: r.start, end: r.end, days, label },
      // As the bill prints it: the backend returns the value's text, separators included.
      activity_quantity: { value: r.quantity === null ? null : r.quantity.toLocaleString("en-US"), unit: r.quantity === null ? null : r.unit },
      cells: r.distance !== null ? { distance: { value: r.distance.toLocaleString("en-US"), unit: "mi", candidate_id: r.candidateId, page: r.page } } : {},
      saved_by: r.accepted && r.reviewer ? { name: r.reviewer, at: r.reviewedAt } : null,
      document_id: r.documentId, file_name: r.fileName, page: r.quantity === null ? null : r.page, candidate_id: r.candidateId,
    });
    if (r.quantity === null) continue;
    values.push({
      service_period_start: r.start ?? "", service_period_end: r.end ?? "", days: days ?? 0, quantity: r.quantity, unit: r.unit ?? "",
      document_id: r.documentId, file_name: r.fileName, page: r.page, candidate_id: r.candidateId,
      decided_by: r.accepted ? r.reviewer : null, decided_at: r.accepted ? r.reviewedAt : null, decision: r.decision,
    });
    if (r.accepted && r.reviewer && r.reviewedAt) {
      history.push({
        action: r.decision === "edited" ? "corrected" : "accepted", actor_name: r.reviewer, at: r.reviewedAt, field: "Activity quantity",
        value: money(r.quantity), unit: r.unit, file_name: r.fileName, page: r.page, count: 1,
      });
    }
  }
  if (values.length) history.push({ action: "extracted", actor_name: "System", at: "2025-09-10T08:00:00Z", field: null, value: null, unit: null, file_name: null, page: null, count: values.length, documents: on.length });
  history.sort((a, b) => (b.at ?? "").localeCompare(a.at ?? ""));
  const historyShown = history.slice(0, 200);

  const columns = [{ key: "date", label: "Date", unit_in_cells: true }, { key: "activity_quantity", label: "Activity quantity", unit_in_cells: true }];
  if (hasDistance) columns.push({ key: "distance", label: "Distance", unit_in_cells: true });
  const calculated = ["stationary", "mobile", "purchased_energy", "fugitive"].includes(line.category) && on.some((r) => r.accepted && r.quantity !== null);
  const what = line.category === "purchased_energy" ? (["steam", "heating", "cooling"].includes(line.level2) ? "energy quantity purchased" : "electricity quantity purchased / consumed") : NOTES[line.category];
  const groups = groupsOf(model, line, on);
  const identifiers = groups.flatMap((g) => g.values.map((v) => ({ label: g.label, value: v.value, documents_with: v.documents.length, documents_total: on.length })));

  return {
    line: lineOf(line), calculated,
    reporting_period: { start: model.period.start, end: model.period.end },
    coverage: monthCoverage(model.period, on).map((m) => ({ ...m, status: m.status as CoverageStatus })),
    identifiers, identifier_groups: groups,
    values, rows, columns, activity_quantity_note: what ? `Activity quantity: ${what}` : null, history: historyShown, history_total: history.length,
  };
}

/* ------------------------------------ routes ------------------------------------ */

export const evidenceTreeRoutes: DemoRoute[] = [
  { method: "GET", path: /^\/engagements\/(?<id>[^/]+)\/evidence-tree$/, handle: ({ query }) => buildTree(query.get("facility_id")) },
  {
    method: "GET",
    path: /^\/engagements\/(?<id>[^/]+)\/calculation-lines\/(?<key>[^/]+)\/schedule$/,
    handle: ({ params }) => buildSchedule(params.key) ?? demoError(404, "This engagement has no such calculation line."),
  },
  {
    method: "PUT",
    path: /^\/engagements\/(?<id>[^/]+)\/workpaper-items\/document\/(?<key>[^/]+)$/,
    handle: ({ params, body }): WorkpaperItem => {
      const payload = ((body as { payload?: Record<string, unknown> } | null)?.payload ?? {}) as Record<string, unknown>;
      const documentId = typeof payload.documentId === "string" ? payload.documentId : params.key;
      const decision = { ...payload, documentId } as unknown as DocumentDecision;
      saveDemoDecision(decision);
      return { kind: "document", item_key: params.key, payload: { ...payload, documentId }, created_at: "2026-01-20T10:00:00Z", updated_at: "2026-01-20T10:00:00Z" };
    },
  },
];
