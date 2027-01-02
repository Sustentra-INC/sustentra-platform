import type { CalculationLine } from "../api/recalculation";
import { isLockedLine } from "../api/recalculation";
import { rowOfLine } from "../adapters/recalculationResultsAdapter";
import type { ResultLine } from "../types/verificationResults";
import type { Finding } from "../types/verification";
import type { pageFigures } from "./pageFigures";
import { lineTotal, ownFigures, NO_FIGURES, type Figures } from "./verificationPage";
import { facilityRecomputed, facilityReported, lineRecomputed, lineReported } from "./verificationTable";

/**
 * The rows of the detail table on Findings and conclusions, in the sheet's order: Scope 1 total, each category and its
 * calculation lines, then each Scope 2 basis: its total, each energy type and what Verification lists under it. Every
 * figure is the Verification page's own (utils/pageFigures).
 */

export interface DetailRow {
  key: string;
  level: "total" | "group" | "line";
  name: string;
  figures: Figures;
  /** Not in scope for this engagement. */
  locked?: boolean;
  unknown?: boolean;
  /** Said in place of a missing Reported value, as Verification says it. */
  reportedNote?: string;
  findings: Finding[];
}

export function detailRows(
  figures: ReturnType<typeof pageFigures>,
  lines: ResultLine[],
  calcLines: CalculationLine[],
  findings: Finding[]
): { rows: DetailRow[]; others: Finding[] } {
  const placed = new Set<string>();
  /** A finding is registered on a row of Verification ("vr:<row>"); one that names a calculation line goes to it. */
  const of = (id: string) => {
    const mine = findings.filter((f) => f.dataPointId === `vr:${id}`);
    mine.forEach((f) => placed.add(f.id));
    return mine;
  };
  const rows: DetailRow[] = [];
  const { categories, categoryFigures, s1Total, inventory } = figures;

  rows.push({ key: "s1", level: "total", name: "Scope 1 total", figures: s1Total, findings: [] });
  for (const category of categories) {
    rows.push({
      key: `s1-${category.category}`,
      level: "group",
      name: category.name,
      figures: categoryFigures(category),
      locked: category.locked,
      unknown: category.unknown,
      findings: of(`s1-${category.category}`),
    });
    for (const level2 of category.level2s) {
      for (const line of level2.lines) {
        rows.push({
          key: `s1|${line.key}`,
          level: "line",
          name: `${level2.name} · ${line.name}`,
          figures: line.figures,
          locked: line.locked,
          unknown: line.unknown,
          findings: of(line.key),
        });
      }
    }
  }

  for (const [box, total] of [
    ["scope2_location", "Scope 2 location-based total"],
    ["scope2_market", "Scope 2 market-based total"],
  ] as const) {
    rows.push({ key: box, level: "total", name: total, figures: inventory(box).two, findings: [] });
    for (const energy of lines.filter((l) => l.box === box)) {
      // The calculation lines are the location-based row's; the market-based row lists its facilities.
      const own = calcLines.filter((c) => c.scope === "s2" && rowOfLine(c) === energy.id);
      const facilities = own.length ? [] : (energy.facilities ?? []);
      const reported = lineReported(energy);
      const recomputed = lineRecomputed(energy);
      const found = of(energy.id);
      if (!own.length && !facilities.length && !found.length && reported === null && recomputed === null && !energy.state) continue;
      rows.push({
        key: energy.id,
        level: "group",
        name: energy.activity,
        figures: { ...ownFigures(reported, recomputed), ...(energy.inconclusive ? { partial: true } : {}) },
        locked: energy.locked,
        reportedNote: energy.reportedNote,
        findings: found,
      });
      for (const line of own) {
        const off = isLockedLine(line);
        rows.push({
          key: `${box}|${line.key}`,
          level: "line",
          name: line.level2 === energy.activity ? line.label : `${line.level2} · ${line.label}`,
          figures: off ? NO_FIGURES : ownFigures(line.reported_total_co2e_t ?? null, lineTotal(line)),
          locked: off,
          findings: of(line.key),
        });
      }
      for (const facility of facilities) {
        rows.push({
          key: `${energy.id}|${facility.facilityId}`,
          level: "line",
          name: facility.facility,
          figures: ownFigures(facilityReported(energy, facility), facilityRecomputed(energy, facility)),
          findings: [],
        });
      }
    }
  }
  return { rows, others: findings.filter((f) => !placed.has(f.id)) };
}
