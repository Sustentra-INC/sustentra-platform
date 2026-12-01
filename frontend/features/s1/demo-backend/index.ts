/**
 * The demo site's backend (fixture mode only). `lib/api.ts` sends every request here instead of
 * the network, so the demo runs the same screens as staging (Evidence tree, supporting schedule,
 * calculation panels, methodology review, batch upload) over the Cascade Provisions demo data.
 *
 * Each module registers the routes it answers. Answers follow the backend's response shapes in
 * `features/s1/api/*` exactly. State lives in memory for the tab; the demo's Reset reloads it.
 * A route nobody answers is a 404, which the screens already treat as "not there yet".
 */
import { ApiError, type ApiOptions } from "../../../lib/api";
import { evidenceActionRoutes } from "./evidenceActions";
import { evidenceTreeRoutes } from "./evidenceTree";
import { methodologyRoutes } from "./methodology";
import { calcTraceRoutes } from "./calcTrace";
import { recalculationRoutes } from "./recalculation";
import { batchRoutes } from "./batches";
import { engagementRoutes } from "./engagement";
import { acceptAllRoutes } from "./acceptAll";
import { requestTreeRoutes } from "./requestsTree";
import { requestThreadRoutes } from "./requestThreads";
import { arrivalRoutes } from "./arrivals";
import { commentRoutes } from "./comments";
import { signoffRoutes } from "./signoffs";
import { activityRoutes } from "./activity";
import { workspaceReadRoutes } from "./workspaceReads";
import type { DemoRoute } from "./types";

const ROUTES: DemoRoute[] = [...evidenceTreeRoutes, ...evidenceActionRoutes, ...methodologyRoutes, ...recalculationRoutes, ...calcTraceRoutes, ...batchRoutes, ...engagementRoutes, ...acceptAllRoutes, ...requestTreeRoutes, ...requestThreadRoutes, ...arrivalRoutes, ...commentRoutes, ...signoffRoutes, ...activityRoutes, ...workspaceReadRoutes];

/** A short pause so loading states show briefly, as they do on staging. */
const LATENCY_MS = 180;

export async function demoApi<T>(path: string, options: ApiOptions = {}): Promise<T> {
  const method = (options.method ?? "GET").toUpperCase();
  const [pathname, search = ""] = path.split("?");
  const query = new URLSearchParams(search);
  for (const route of ROUTES) {
    if (route.method !== method) continue;
    const match = route.path.exec(pathname);
    if (!match) continue;
    await new Promise((resolve) => setTimeout(resolve, LATENCY_MS));
    const params = (match.groups ?? {}) as Record<string, string>;
    const decoded = Object.fromEntries(Object.entries(params).map(([k, v]) => [k, decodeURIComponent(v)]));
    return (await route.handle({ params: decoded, query, body: options.body, headers: new Headers(options.headers) })) as T;
  }
  throw new ApiError(404, "Not found.", { detail: "Not found." }, null);
}

// Kept in its own module, so the route modules don't import this index (an import cycle runs a module before the data
// it reads is ready).
export { demoError } from "./errors";
