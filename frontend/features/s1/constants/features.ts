/**
 * Feature switches: one place to turn a part of the product on or off.
 *
 * SHOW_COVERAGE: the coverage checks (what can and cannot be checked with the evidence held).
 * Hidden until they can be built properly (Claire, 27 Nov 2026). The data, its API calls and the
 * coverage components stay; true brings every coverage surface back as it was.
 */
export const SHOW_COVERAGE: boolean = false;

/** What the built-in help says when someone asks about coverage while it is hidden. */
export const COVERAGE_HIDDEN_ANSWER = "Coverage checks aren't available yet.";

/**
 * SHOW_SETUP_DATA_POINTS: the In-scope data points card at the bottom of Engagement setup. Hidden
 * (PRO-56, 12 Dec call). Live mode still stores the data points set out of scope and they keep their
 * effect; false hides the card and nothing else. The Facilities card is not here: it moved to
 * Methodology review.
 */
export const SHOW_SETUP_DATA_POINTS: boolean = false;
