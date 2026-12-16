import type { ReviewValue } from "../types/review";

/**
 * One reading of a document can feed several data points: an electricity bill's kWh is
 * both Scope 2 location-based and market-based. Values with the same figure, from the same
 * spot, in the same review state are one card, reviewed together.
 */
function cardKey(v: ReviewValue): string {
  const at = v.span ? `${v.span.page}:${v.span.x.toFixed(3)},${v.span.y.toFixed(3)}` : (v.docAnchor ?? "");
  return [v.documentId, v.whatItIs, v.value, v.unit, v.page, v.period, at, v.reviewState, v.missing ? "missing" : "", v.withdrawn ? "withdrawn" : ""].join("|");
}

/** Values grouped into the cards the document view lists. Cards only group how values are listed: every count of
 *  "values" a person sees (the tree, the filters, Accept all and what it leaves) counts values, as the server does. */
export function valueCards(values: ReviewValue[]): ReviewValue[][] {
  const map = new Map<string, ReviewValue[]>();
  for (const v of values) {
    const key = cardKey(v);
    const same = map.get(key);
    if (same) same.push(v);
    else map.set(key, [v]);
  }
  return [...map.values()];
}
