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

/**
 * SHOW_RECALCULATION_INPUTS_BOX: the whole Recalculation inputs box, its data quality list and the "not counted" notice at
 * the top of Verification. Off: Claire never designed it. The five inputs with no other screen (EPA fuel choice, renewable
 * energy certificates, a reported total, steam heat content, refrigerant GWP) show as one compact line by the row that
 * needs them. true brings the box back as it was.
 */
export const SHOW_RECALCULATION_INPUTS_BOX: boolean = false;

/**
 * SHOW_FACILITY_DETAILS: a facility's address (with its ZIP hint), grid region, account numbers and meter numbers (with the
 * "on two facilities" note) on Methodology review. Off: Claire's sheet (row 6) gives the list two columns, Facility and
 * Share. The data stays, is saved with every edit and is still used to place documents and to pick the Scope 2 factor; the
 * grid region's own field is in the Recalculation inputs box on Verification, whose choice wins (that box is off too, so
 * no screen sets a region while both are). true brings them back.
 */
export const SHOW_FACILITY_DETAILS: boolean = false;

/**
 * SHOW_METHODOLOGY_BIOGENIC: the Biogenic emissions box on Methodology review. Off: Claire's sheet marks it "delay" (grey,
 * 14 Dec). The data, its API calls and the Verification biogenic box stay; true brings the box back as it was.
 */
export const SHOW_METHODOLOGY_BIOGENIC: boolean = false;
