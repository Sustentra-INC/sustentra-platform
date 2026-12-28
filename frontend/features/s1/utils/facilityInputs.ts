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

/** When the facility list changes, the server moves an input from a facility's name to its id. The page's copy takes that
 *  over, unless the page changed those inputs itself since `last`. */
export function followInputs(config: EngagementConfig, last: object | undefined, now: object | undefined): EngagementConfig {
  const inputs = (settings: object | undefined) => ((settings as { recalculation?: RecalculationSettings } | undefined)?.recalculation ?? {});
  let recalculation = config.recalculation;
  for (const field of ["grid_regions", "steam_heat_content"] as const) {
    const [mine, before, after] = [config.recalculation?.[field] ?? {}, inputs(last)[field] ?? {}, inputs(now)[field] ?? {}].map((v) => JSON.stringify(v));
    if (mine === before && before !== after) recalculation = { ...recalculation, [field]: inputs(now)[field] ?? {} };
  }
  return recalculation === config.recalculation ? config : { ...config, recalculation };
}
