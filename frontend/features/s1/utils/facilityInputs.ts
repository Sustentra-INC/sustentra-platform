import type { Recalculation } from "../api/recalculation";
import type { EngagementConfig } from "../types";
import type { RecalculationSettings } from "../types/engagement";

/** What a facility's input is shown as. It is saved under the facility's id (`needs_input[].key`). */
export function facilityShown(result: Recalculation, key: string): string {
  return result.needs_input.find((n) => n.key === key && n.facility)?.facility ?? result.facility_labels?.[key] ?? key;
}

/** The key an input is saved under, for a facility as the figures show it. */
export function facilitySavedAs(result: Recalculation, shown: string): string {
  return Object.entries(result.facility_labels ?? {}).find(([, label]) => label === shown)?.[0] ?? shown;
}

/** The page's copy takes over what the server's answer changed in the inputs saved per facility (a colleague's value, or
 *  one moved from a facility's name to its id), but for the ones the page changed itself since `last`: value by value, so
 *  the next save never sends an old value back as if it was chosen here. */
export function followInputs(config: EngagementConfig, last: object | undefined, now: object | undefined): EngagementConfig {
  const inputs = (settings: object | undefined) => ((settings as { recalculation?: RecalculationSettings } | undefined)?.recalculation ?? {});
  let recalculation = config.recalculation;
  for (const field of ["grid_regions", "steam_heat_content"] as const) {
    const [mine, before, after] = [config.recalculation, inputs(last), inputs(now)].map((from) => (from?.[field] ?? {}) as Record<string, string | number>);
    const next: Record<string, string | number> = {};
    for (const key of new Set([...Object.keys(after), ...Object.keys(mine)])) {
      const value = mine[key] === before[key] ? after[key] : mine[key];
      if (value !== undefined) next[key] = value;
    }
    const same = Object.keys(next).length === Object.keys(mine).length && Object.keys(next).every((key) => next[key] === mine[key]);
    if (!same) recalculation = { ...recalculation, [field]: next };
  }
  return recalculation === config.recalculation ? config : { ...config, recalculation };
}
