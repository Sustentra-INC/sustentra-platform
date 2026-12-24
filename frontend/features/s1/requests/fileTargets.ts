import type { EvidenceTree } from "../api/evidenceTree";
import { formatDocumentPeriod } from "../utils/formatPeriod";

/**
 * Where a reply file can go on Supporting documents, and the suggestion for it: the demo backend's
 * placement-suggestions route (requests.md). The demo has no AI (`ai_used: false`): the suggestion is the
 * request's own category, refined by the facility and period the request text or the file name names.
 */

export interface SaveTarget {
  /** The Supporting documents placement: a calculation line's key, or a block. */
  key: string;
  /** "Scope 1", "Stationary combustion", "Natural gas", "Modesto Bottling". */
  path: string[];
  facility: string | null;
  /** A category's General folder (no one fuel). */
  general?: boolean;
}

export interface ReplaceCandidate {
  documentId: string;
  fileName: string;
  facility: string | null;
  period: string | null;
  /** "Natural gas" (the fuel it sits under), else the block's name. */
  where: string;
  accepted: number;
  /** Its place on Supporting documents (a line's key or a block): a replacement goes there. */
  target: string;
}

const BLOCK_SUMMARY = "block:summary";
const SUPPORTING_UNASSIGNED = "supporting:unassigned";

/** Every folder a file can be saved to, in screen order. */
export function saveTargets(tree: EvidenceTree | null | undefined): SaveTarget[] {
  if (!tree) return [];
  const out: SaveTarget[] = [{ key: BLOCK_SUMMARY, path: ["Summary documents and workbook"], facility: null }];
  for (const scope of tree.blocks.supporting.scopes) {
    for (const category of scope.categories) {
      for (const l2 of category.level2s) {
        for (const line of l2.lines) {
          out.push({
            key: line.line.key,
            // A company-wide (contractual instrument) line has no Level 3: its path ends at the type.
            path: [scope.label, category.label, l2.label, ...(line.line.anchor_kind === "company" ? [] : [line.line.label])],
            facility: line.line.anchor_kind === "facility" ? line.line.label : null,
          });
        }
      }
      // The category's General folder: this category, no one fuel. Saved to by the key the tree gives it.
      if (category.general) {
        out.push({
          key: category.general.key,
          path: [scope.label, category.label, category.general.label],
          facility: null,
          general: true,
        });
      }
    }
  }
  out.push({ key: SUPPORTING_UNASSIGNED, path: ["Unassigned supporting evidence"], facility: null });
  return out;
}

/** Every document a file can replace, in screen order (set-aside documents can't be replaced). */
export function replaceCandidates(tree: EvidenceTree | null | undefined): ReplaceCandidate[] {
  if (!tree) return [];
  const period = (s: string | null, e: string | null) => (s && e ? formatDocumentPeriod(s, e) : null);
  const out: ReplaceCandidate[] = [];
  const seen = new Set<string>();
  const add = (c: ReplaceCandidate) => {
    if (seen.has(c.documentId)) return;
    seen.add(c.documentId);
    out.push(c);
  };
  for (const d of tree.blocks.summary) add({ documentId: d.document_id, fileName: d.file_name, facility: d.facility_name, period: period(d.period_start, d.period_end), where: "Summary documents and workbook", accepted: d.accepted, target: BLOCK_SUMMARY });
  for (const scope of tree.blocks.supporting.scopes)
    for (const category of scope.categories)
      for (const l2 of category.level2s)
        for (const line of l2.lines)
          for (const d of line.documents)
            add({ documentId: d.document_id, fileName: d.file_name, facility: d.facility_name ?? (line.line.anchor_kind === "facility" ? line.line.label : null), period: period(d.period_start, d.period_end), where: l2.label, accepted: d.accepted, target: line.line.key });
  for (const scope of tree.blocks.supporting.scopes)
    for (const category of scope.categories)
      for (const d of category.general?.documents ?? [])
        add({ documentId: d.document_id, fileName: d.file_name, facility: d.facility_name, period: period(d.period_start, d.period_end), where: `${category.label}, ${category.general!.label}`, accepted: d.accepted, target: category.general!.key });
  for (const d of tree.blocks.unassigned)
    add({ documentId: d.document_id, fileName: d.file_name, facility: d.facility_name, period: period(d.period_start, d.period_end), where: "Unassigned", accepted: d.accepted, target: "block:unassigned" });
  for (const d of tree.blocks.supporting.unassigned)
    add({ documentId: d.document_id, fileName: d.file_name, facility: d.facility_name, period: period(d.period_start, d.period_end), where: "Unassigned", accepted: d.accepted, target: SUPPORTING_UNASSIGNED });
  return out;
}

const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "modesto_electricity_aug_2025.pdf" → "modesto electricity aug 2025 pdf". */
const words = (text: string) => text.toLowerCase().replace(/[_\-.]+/g, " ");

/** A facility the text names: its full name, or its first word ("Modesto"). */
export function facilityIn(text: string, facilities: string[]): string | null {
  const t = words(text);
  return facilities.find((f) => t.includes(f.toLowerCase()) || new RegExp(`\\b${f.split(" ")[0].toLowerCase()}\\b`).test(t)) ?? null;
}

/** A month and year the text names ("aug 2025", "August 2025"), as "Aug 2025". */
export function periodIn(text: string): string | null {
  const m = /\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(20\d\d)\b/.exec(words(text));
  return m ? `${MONTH_NAMES[MONTHS.indexOf(m[1])]} ${m[2]}` : null;
}

/**
 * The suggested folder and why: the request's node on the Requests tree, refined by the facility named. The node is
 * matched by its path of labels ("Scope 2 › Purchased energy › Electricity"), the same labels Supporting documents shows,
 * so no key is built here.
 */
export function suggestFolder(
  targets: SaveTarget[],
  /** The labels from the top of the Requests tree down to the request's node; `general`: the node is a General folder. */
  node: { path: string[]; general?: boolean },
  categoryPath: string,
  requestText: string,
  fileName: string
): { target: SaveTarget; reason: string } | null {
  if (!targets.length) return null;
  const facilities = [...new Set(targets.map((t) => t.facility).filter((f): f is string => Boolean(f)))];
  const fromFile = { facility: facilityIn(fileName, facilities), period: periodIn(fileName) };
  const facility = fromFile.facility ?? facilityIn(requestText, facilities);
  const period = fromFile.period ?? periodIn(requestText);
  // Folders under the request's node: a fuel's lines, a category's lines (from its General folder too), or the block.
  const prefix = node.general ? node.path.slice(0, -1) : node.path;
  const under = (t: SaveTarget) => prefix.length > 0 && prefix.every((label, i) => t.path[i] === label);
  const inCategory = targets.filter((t) => under(t) && !t.general);
  const pool = inCategory.length ? inCategory : targets;
  // A category with no lines yet: its General folder.
  const category = prefix.slice(0, 2);
  const general = category.length === 2 ? targets.find((t) => t.general && category.every((label, i) => t.path[i] === label)) : undefined;
  const target = (facility ? pool.find((t) => t.facility === facility) : null) ?? (!inCategory.length ? general : null) ?? (inCategory.length === 1 ? inCategory[0] : null) ?? pool.find((t) => t.facility) ?? pool[0];
  const named = [facility, period].filter(Boolean).join(", ");
  const source = fromFile.facility || fromFile.period ? "The file name points to" : "The request names";
  const reason = `${categoryPath ? `The request sits under ${categoryPath}.` : "The request has no category yet."}${named ? ` ${source} ${named}.` : ""}`;
  return { target, reason };
}

/** How close a document is to a file: the same facility (2), period (2) and kind of bill (1). */
export function matchScore(c: ReplaceCandidate, fileName: string): number {
  const facility = facilityIn(fileName, c.facility ? [c.facility] : []);
  const period = periodIn(fileName);
  const kind = /electric/.test(words(fileName)) ? "electric" : /gas/.test(words(fileName)) ? "gas" : null;
  return (facility ? 2 : 0) + (period && c.period === period ? 2 : 0) + (kind && words(c.fileName).includes(kind) ? 1 : 0);
}

/** The suggested document to replace and why: the one the request was raised on, else the closest match. */
export function suggestReplacement(
  candidates: ReplaceCandidate[],
  raisedOn: string | null,
  fileName: string
): { doc: ReplaceCandidate; reason: string } | null {
  if (!candidates.length) return null;
  const facilities = [...new Set(candidates.map((c) => c.facility).filter((f): f is string => Boolean(f)))];
  const facility = facilityIn(fileName, facilities);
  const period = periodIn(fileName);
  const same = (c: ReplaceCandidate) =>
    [facility && c.facility === facility ? "facility" : null, period && c.period === period ? "period" : null].filter(Boolean).join(" and ");
  const raised = raisedOn ? candidates.find((c) => c.documentId === raisedOn) : undefined;
  if (raised) {
    const both = same(raised);
    return { doc: raised, reason: `This request was raised on ${raised.fileName}${both ? `, and both files cover the same ${both}` : ""}.` };
  }
  const score = (c: ReplaceCandidate) => matchScore(c, fileName);
  const best = [...candidates].sort((a, b) => score(b) - score(a))[0];
  if (score(best) === 0) return null;
  const both = same(best);
  return { doc: best, reason: `${best.fileName} is the closest match${both ? `: both files cover the same ${both}` : ""}.` };
}
