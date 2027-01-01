/**
 * Where the client portal lives, and where a sign-in may land. A client user only ever lands on the portal, a team user
 * never does, and `?next=` cannot be used to get around either (or to leave the site). With the portal switch off this
 * is the behaviour from before the portal: `next` if it is a path of this app, else the realm's home.
 */
import { SHOW_CLIENT_PORTAL } from "../features/s1/constants/features";
import { sameOriginPath } from "./realm-cookie";

export const PORTAL_PATH = "/portal";

const BASE = "https://app.invalid";

/** The path and query of `next` once the browser has resolved it (`..`, `%2e`), or null when it leaves the app. */
function resolved(next: string | null | undefined): URL | null {
  const path = sameOriginPath(next);
  if (!path) return null;
  try {
    const url = new URL(path, BASE);
    return url.origin === BASE ? url : null;
  } catch {
    return null;
  }
}

export function isPortalPath(pathname: string): boolean {
  return pathname === PORTAL_PATH || pathname.startsWith(`${PORTAL_PATH}/`);
}

/** Where a user of this role goes after signing in: `next` when it is theirs to open, else their home. */
export function landingPath(role: string | null | undefined, next: string | null | undefined, home: string): string {
  if (!SHOW_CLIENT_PORTAL) return sameOriginPath(next) ?? home;
  const url = resolved(next);
  if (role === "client") return url?.pathname === PORTAL_PATH ? `${url.pathname}${url.search}` : PORTAL_PATH;
  return url && !isPortalPath(url.pathname) ? (next as string) : home;
}
