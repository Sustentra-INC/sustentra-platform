/**
 * The standard spelling of a unit as it is typed ("mmbtu", "MMBTU", "thm"), from the units the server takes
 * (`RecordFields.units`). Pure.
 */
import type { RecordFields, UnitWord } from "./recordClient";

/** A unit without what people write differently: capitals, spaces and dots. */
const bare = (text: string) => text.toLowerCase().replace(/[\s.]+/g, "");

const named = (words: UnitWord[], typed: string): string[] =>
  words.filter((w) => bare(w.unit) === typed || w.names.some((n) => bare(n) === typed)).map((w) => w.unit);
const starting = (words: UnitWord[], typed: string): string[] => words.filter((w) => bare(w.unit).startsWith(typed)).map((w) => w.unit);
const only = (found: string[]): string | null => (found.length === 1 ? found[0] : null);

type Units = RecordFields["units"];
export type UnitKind = "quantity" | "heat_content";

function find(units: Units, kind: UnitKind, text: string, pick: (words: UnitWord[], typed: string) => string | null): string | null {
  if (!units || !bare(text)) return null;
  if (kind === "quantity") return pick(units.quantity, bare(text));
  // A heat content is energy per an amount of fuel: "MMBtu" alone is not one, so nothing is offered for it.
  const parts = text.trim().split(/\s*\/\s*|\s+per\s+/i);
  if (parts.length !== 2 || !bare(parts[0]) || !bare(parts[1])) return null;
  const energy = only(named(units.heat_content.energy, bare(parts[0])));
  const per = pick(units.heat_content.per, bare(parts[1]));
  return energy && per ? `${energy}/${per}` : null;
}

/** The one unit the text names, in its standard spelling; null when it names none, or more than one. */
export const standardUnit = (units: Units, kind: UnitKind, text: string): string | null =>
  find(units, kind, text, (words, typed) => only(named(words, typed)));

/** What is offered while a unit is typed: the unit it names, else the one it starts. Null when that is what is typed. */
export function suggestedUnit(units: Units, kind: UnitKind, text: string): string | null {
  const found = find(units, kind, text, (words, typed) => only(named(words, typed)) ?? (typed.length > 1 ? only(starting(words, typed)) : null));
  return found === text.trim() ? null : found;
}
