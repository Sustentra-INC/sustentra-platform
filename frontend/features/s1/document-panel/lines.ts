/** Which calculation lines a document is on, and which of its records each line holds. */
import type { ReviewValue } from "../types/review";
import { getLineSchedule, isGeneralKey, SUPPORTING_UNASSIGNED, treeLineTitle, type EvidenceTree } from "../api/evidenceTree";

export interface DocumentLine {
  key: string;
  label: string;
}

/** The lines each document sits on, in the tree's order, then where the rest of it waits to be placed. */
export function linesOfDocuments(tree: EvidenceTree): Map<string, DocumentLine[]> {
  const out = new Map<string, DocumentLine[]>();
  const add = (documentId: string, line: DocumentLine) => out.set(documentId, [...(out.get(documentId) ?? []), line]);
  for (const scope of tree.blocks.supporting.scopes)
    for (const category of scope.categories) {
      for (const level2 of category.level2s)
        for (const { line, documents } of level2.lines) for (const doc of documents) add(doc.document_id, { key: line.key, label: treeLineTitle(line) });
      for (const doc of category.general?.documents ?? []) add(doc.document_id, { key: category.general!.key, label: `${category.label} › ${category.general!.label}` });
    }
  for (const doc of tree.blocks.supporting.unassigned) add(doc.document_id, { key: SUPPORTING_UNASSIGNED, label: "Unassigned supporting evidence" });
  return out;
}

/** The numbers of the document's records on each of its lines, as each line's own page lists them. Records on no line are
 *  the ones that wait to be placed. */
export async function recordsByLine(engagementId: string, documentId: string, lines: DocumentLine[], all: number[]): Promise<Map<string, number[]>> {
  const isPlaced = (line: DocumentLine) => line.key !== SUPPORTING_UNASSIGNED && !isGeneralKey(line.key);
  const placed = lines.filter(isPlaced);
  const found = new Map<string, number[]>(
    await Promise.all(
      placed.map(async (line): Promise<[string, number[]]> => {
        const { rows } = await getLineSchedule(engagementId, line.key);
        return [line.key, all.filter((n) => rows.some((r) => r.document_id === documentId && r.record_index === n))];
      })
    )
  );
  const taken = new Set([...found.values()].flat());
  for (const line of lines) if (!isPlaced(line)) found.set(line.key, all.filter((n) => !taken.has(n)));
  return found;
}

/** The numbers of the records read on the document, in order. */
export function recordNumbers(readings: ReviewValue[]): number[] {
  return [...new Set(readings.flatMap((v) => (v.recordIndex == null ? [] : [v.recordIndex])))].sort((a, b) => a - b);
}

/** Whether the document's records are of two or more fuels or facilities. Such records are never added up: the document's
 *  record is then its first record's own values (docs/api-contracts/supporting-documents.md, "One record per document"). */
export function isMixed(readings: ReviewValue[]): boolean {
  const several = (fields: string[]) =>
    new Set(readings.filter((v) => fields.includes(v.methodologyFieldId ?? "") && !v.missing && v.value).map((v) => v.value.trim().toLowerCase())).size > 1;
  return several(["fuel_type", "energy_type"]) || several(["facility_name"]);
}

/** "Record 1", "Records 2 to 4": the numbers each value's card carries. */
export function recordsLabel(numbers: number[]): string {
  const [from, to] = [numbers[0], numbers[numbers.length - 1]];
  if (numbers.length === 1) return `Record ${from}`;
  if (to - from + 1 === numbers.length) return `Records ${from} to ${to}`;
  return numbers.length < 5 ? `Records ${numbers.slice(0, -1).join(", ")} and ${to}` : "Other records";
}
