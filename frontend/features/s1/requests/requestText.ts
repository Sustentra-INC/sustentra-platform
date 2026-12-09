import type { Ask } from "../types/requests";
import { readablePeriod } from "../utils/formatPeriod";

/**
 * A request raised from a document is saved as "document · what it is · facility · period: the
 * person's words". The row shows the person's words on its first line and says the document,
 * facility and period once on the second, so the words after the first ": " are the request.
 * Text with no such lead-in (or nothing after it) is shown whole.
 */
export function requestWords(text: string): string {
  const at = text.indexOf(": ");
  if (at <= 0) return text;
  const lead = text.slice(0, at);
  const tail = text.slice(at + 2).trim();
  return lead.includes(" · ") && tail ? tail : text;
}

/** The second line of a request row: document, facility, period, each once. */
export function requestSubject(ask: Ask, file: string | null): string[] {
  const document = file ?? (ask.source.origin === "data_point" ? ask.source.itemLabel : "Added from Requests");
  const period = ask.source.period && ask.source.period !== "period not yet known" ? readablePeriod(ask.source.period) : null;
  const seen = new Set<string>();
  return [document, ask.source.facilityName, period].filter((part): part is string => {
    if (!part) return false;
    const key = part.trim().toLowerCase();
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}
