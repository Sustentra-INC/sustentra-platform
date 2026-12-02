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
 * SHOW_ACTIVITY_SIGNOFF_TAB: the Sign-offs tab of the Activity log. The feed doesn't write signoff_* events yet
 * (activity-log.md), so the tab would always be empty. true shows it once the backend PR that writes them merges.
 */
export const SHOW_ACTIVITY_SIGNOFF_TAB: boolean = false;
