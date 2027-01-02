import type { Ask } from "../types/requests";
import { readablePeriod } from "../utils/formatPeriod";

/**
 * A request raised from a document is saved as "document · what it is · facility · period: the
 * person's words". The row shows the person's words on its first line and says the document,
 * facility and period once on the second. The text is split at the first ": " only when what
 * comes before it starts with the row's own document; anything else, including a " · " the
 * person typed, is shown whole.
 */
export function requestWords(text: string, documents: (string | null | undefined)[]): string {
  const at = text.indexOf(": ");
  if (at <= 0) return text;
  const lead = text.slice(0, at);
  const tail = text.slice(at + 2).trim();
  const own = documents.some((d) => d && lead.startsWith(`${d} · `));
  return own && tail ? tail : text;
}

/** Origins whose requests were once saved with the lead-in; their text can now hold a ": " of the person's own. */
const LED: readonly Ask["source"]["origin"][] = ["workspace_document", "review_value", "calculation_line"];

/** The words that go into the message to the client: without a saved lead-in, and never cut at a ": " the person typed. */
export function messageWords(ask: Ask): string {
  const text = ask.whatIsNeeded.trim();
  const { origin, itemLabel } = ask.source;
  if (LED.includes(origin)) return requestWords(text, [itemLabel, itemLabel.split(" · ").at(-1)]);
  // Methodology review: what is before the colon is the box or row the question is about, and the client needs it.
  if (origin === "methodology_row") return text;
  const at = text.indexOf(": ");
  return at >= 0 ? text.slice(at + 2).trim() : text;
}

/** The second line of a request row: document, facility, period, each once. */
export function requestSubject(ask: Ask, file: string | null): string[] {
  const { origin, itemLabel, facilityName } = ask.source;
  const document = file ?? (origin === "data_point" || origin === "calculation_line" ? itemLabel : "Added from Requests");
  // A calculation line's name often carries its facility already.
  const facility = origin === "calculation_line" && facilityName && itemLabel.includes(facilityName) ? null : facilityName;
  const period = ask.source.period && ask.source.period !== "period not yet known" ? readablePeriod(ask.source.period) : null;
  const seen = new Set<string>();
  return [document, facility, period].filter((part): part is string => {
    if (!part) return false;
    const key = part.trim().toLowerCase();
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}
