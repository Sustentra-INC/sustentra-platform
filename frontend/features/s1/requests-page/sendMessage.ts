/**
 * The email a send carries, as today's send window writes it (copied from EvidenceRequests.tsx, which goes once the
 * switch is on): asks grouped by facility, documents first, in plain words with no internal id.
 */
import { messageWords } from "../requests/requestText";
import type { Ask, RequestType } from "../types/requests";
import { readablePeriod } from "../utils/formatPeriod";

const DOCUMENT_TYPES: RequestType[] = ["missing_document", "replace_document"];

export interface AssembledLine {
  askIds: string[];
  facility: string;
  isDocument: boolean;
  text: string;
}

/** Group by facility, collapse asks one document would satisfy, documents first. */
export function buildLines(asks: Ask[]): AssembledLine[] {
  const byFacility = new Map<string, Ask[]>();
  for (const a of asks) {
    const key = a.source.facilityName ?? "Entity-level";
    byFacility.set(key, [...(byFacility.get(key) ?? []), a]);
  }
  const lines: AssembledLine[] = [];
  for (const [facility, group] of byFacility) {
    // collapse asks that share a document into one line
    const byDoc = new Map<string, Ask[]>();
    const standalone: Ask[] = [];
    for (const a of group) {
      if (a.source.documentId) byDoc.set(a.source.documentId, [...(byDoc.get(a.source.documentId) ?? []), a]);
      else standalone.push(a);
    }
    const facilityLines: AssembledLine[] = [];
    for (const [, groupAsks] of byDoc) {
      facilityLines.push(lineFromAsks(groupAsks, facility));
    }
    for (const a of standalone) facilityLines.push(lineFromAsks([a], facility));
    // documents before questions
    facilityLines.sort((a, b) => Number(b.isDocument) - Number(a.isDocument));
    lines.push(...facilityLines);
  }
  return lines;
}

function lineFromAsks(asks: Ask[], facility: string): AssembledLine {
  const isDocument = asks.some((a) => DOCUMENT_TYPES.includes(a.type));
  const reasons = asks.map(reasonSentence).filter(Boolean);
  const text = dedupe(reasons).join(" ");
  return { askIds: asks.map((a) => a.id), facility, isDocument, text };
}

/** Plain-language sentence for a client — reason text, or a type fallback. No ids. */
function reasonSentence(ask: Ask): string {
  const tail = messageWords(ask);
  const reason = tail || fallbackByType(ask);
  const period = ask.source.period && ask.source.period !== "period not yet known" ? ` (${readablePeriod(ask.source.period)})` : "";
  // A question keeps its own mark, after the period: never "?.".
  const end = /[?!]$/.test(reason) ? reason.slice(-1) : ".";
  return capitalize(/[.?!]$/.test(reason) ? reason.slice(0, -1) : reason) + period + end;
}

function fallbackByType(ask: Ask): string {
  switch (ask.type) {
    case "missing_document":
      return `please send the ${ask.source.itemLabel}`;
    case "replace_document":
      return `please re-send the ${ask.source.itemLabel}`;
    case "missing_data":
      return `we could not find ${ask.source.itemLabel} — please confirm it`;
    case "clarify":
      return `please clarify ${ask.source.itemLabel}`;
    case "confirm_or_restate":
      return `please confirm ${ask.source.itemLabel}`;
    default:
      return `please review ${ask.source.itemLabel}`;
  }
}

export function assembleMessage(opening: string, closing: string, lines: AssembledLine[]): string {
  const parts: string[] = [opening.trim(), ""];
  let n = 0;
  let currentFacility = "";
  for (const line of lines) {
    if (line.facility !== currentFacility) {
      if (currentFacility) parts.push("");
      parts.push(`For ${line.facility}:`);
      currentFacility = line.facility;
    }
    n += 1;
    parts.push(`${n}. ${line.text}`);
  }
  parts.push("", closing.trim());
  return parts.join("\n");
}

function dedupe(xs: string[]): string[] {
  return Array.from(new Set(xs));
}
function capitalize(s: string): string {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}
