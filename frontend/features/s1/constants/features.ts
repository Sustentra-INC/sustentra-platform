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
 * SHOW_SETUP_FACILITIES / SHOW_SETUP_DATA_POINTS: the Facilities and In-scope data points cards at
 * the bottom of Engagement setup. Shown for now: facilities are only edited here, and live mode
 * stores the data points set out of scope. false hides the card and nothing else.
 */
export const SHOW_SETUP_FACILITIES: boolean = true;
export const SHOW_SETUP_DATA_POINTS: boolean = true;

/**
 * SHOW_RECALCULATION_INPUTS_BOX: the whole Recalculation inputs box, its data quality list and the "not counted" notice at
 * the top of Verification. Off: Claire never designed it. The five inputs with no other screen (EPA fuel choice, renewable
 * energy certificates, a reported total, steam heat content, refrigerant GWP) show as one compact line by the row that
 * needs them. true brings the box back as it was.
 */
export const SHOW_RECALCULATION_INPUTS_BOX: boolean = false;
