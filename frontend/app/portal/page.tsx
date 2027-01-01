import { cookies } from "next/headers";
import { notFound, redirect } from "next/navigation";

import { PortalApp } from "../../features/portal/PortalApp";
import { SHOW_CLIENT_PORTAL } from "../../features/s1/constants/features";
import { getMe } from "../../lib/auth-guard";
import { PORTAL_PATH } from "../../lib/portal-path";
import { loginUrlFor, parseRealm, REALM_COOKIE } from "../../lib/realm-cookie";

/** The client portal. Client users only: anyone else goes to their own home. */
export default async function PortalPage({
  searchParams,
}: {
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}) {
  if (!SHOW_CLIENT_PORTAL || process.env.NEXT_PUBLIC_S1_DATA_MODE === "fixture") notFound();
  const { e, ask } = await searchParams;
  const engagementId = typeof e === "string" ? e : null;
  const askId = typeof ask === "string" ? ask : null;
  const me = await getMe();
  if (!me) {
    const query = new URLSearchParams();
    if (engagementId) query.set("e", engagementId);
    if (askId) query.set("ask", askId);
    const search = query.toString();
    const realm = parseRealm((await cookies()).get(REALM_COOKIE)?.value);
    redirect(loginUrlFor(realm?.kind === "org" ? realm : null, search ? `${PORTAL_PATH}?${search}` : PORTAL_PATH));
  }
  if (me.role === "provider_admin") redirect("/provider-admin/orgs");
  if (me.role !== "client") redirect("/");
  return <PortalApp email={me.email} initialEngagementId={engagementId} initialAskId={askId} />;
}
