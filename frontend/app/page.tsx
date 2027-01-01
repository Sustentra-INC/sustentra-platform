import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { SHOW_CLIENT_PORTAL } from "../features/s1/constants/features";
import { S1WorkpaperApp } from "../features/s1/pages/S1WorkpaperApp";
import { getMe, type TeamRole } from "../lib/auth-guard";
import { PORTAL_PATH } from "../lib/portal-path";
import { loginUrlFor, parseRealm, REALM_COOKIE } from "../lib/realm-cookie";

/**
 * The product home: the S1 evidence workpaper. Fixture vs. live data is chosen
 * at runtime by `NEXT_PUBLIC_S1_DATA_MODE` (fixture | backend) inside
 * `S1WorkpaperApp`; see docs/frontend_backend_integration.md.
 *
 * Backend mode needs a session (FE-006): the edge middleware redirects when the
 * cookie is missing, and this re-checks it against the API, so an expired or
 * revoked session also lands on the right login page.
 */
export default async function HomePage({
  searchParams,
}: {
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}) {
  if (process.env.NEXT_PUBLIC_S1_DATA_MODE === "fixture") return <S1WorkpaperApp />;

  const me = await getMe();
  if (!me) {
    const realm = parseRealm((await cookies()).get(REALM_COOKIE)?.value);
    // Keep the screen the link named (?view=review&doc=...&e=...): signing in returns to it.
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(await searchParams)) {
      for (const one of Array.isArray(value) ? value : value === undefined ? [] : [value])
        query.append(key, one);
    }
    const search = query.toString();
    redirect(loginUrlFor(realm, search ? `/?${search}` : "/"));
  }
  // A client never gets the auditor app.
  if (SHOW_CLIENT_PORTAL && me.role === "client") redirect(PORTAL_PATH);
  return (
    <S1WorkpaperApp
      user={{
        id: me.id,
        email: me.email,
        firstName: me.first_name ?? null,
        // With the portal switch off a client gets the app as before; the server refuses their calls.
        role: me.role as TeamRole,
        orgSlug: me.org_slug ?? null,
        orgId: me.org_id ?? null,
        orgName: me.org_name ?? null,
      }}
    />
  );
}
