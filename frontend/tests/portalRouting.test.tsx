import { beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

const flags = vi.hoisted(() => ({ portal: true }));
vi.mock("../features/s1/constants/features", async () => {
  const actual = await vi.importActual<typeof import("../features/s1/constants/features")>("../features/s1/constants/features");
  return { ...actual, get SHOW_CLIENT_PORTAL() { return flags.portal; } };
});
const nav = vi.hoisted(() => ({ me: null as null | Record<string, unknown>, realm: undefined as string | undefined }));
vi.mock("next/navigation", () => ({
  redirect: (url: string): never => {
    throw new Error(`REDIRECT:${url}`);
  },
  notFound: (): never => {
    throw new Error("NOT_FOUND");
  },
}));
vi.mock("next/headers", () => ({ cookies: async () => ({ get: () => (nav.realm ? { value: nav.realm } : undefined) }) }));
vi.mock("../lib/auth-guard", async () => {
  const actual = await vi.importActual<typeof import("../lib/auth-guard")>("../lib/auth-guard");
  return { ...actual, getMe: async () => nav.me };
});
vi.mock("../features/s1/pages/S1WorkpaperApp", () => ({ S1WorkpaperApp: () => null }));
vi.mock("../features/portal/PortalApp", () => ({ PortalApp: () => null }));

import HomePage from "../app/page";
import PortalPage from "../app/portal/page";
import { signedInRedirect } from "../features/auth/signedIn";
import { orgAreaRedirect, type Me } from "../lib/auth-guard";
import { config, middleware } from "../middleware";
import { landingPath } from "../lib/portal-path";

const client: Me = { id: "c1", email: "c@client.test", role: "client", org_slug: "acme" };
const member: Me = { ...client, id: "m1", role: "org_member" };
const LINK = "/portal?e=E1&ask=ASK-1";
const open = (query: Record<string, string> = {}) => PortalPage({ searchParams: Promise.resolve(query) });
const home = () => HomePage({ searchParams: Promise.resolve({}) });

beforeEach(() => {
  flags.portal = true;
  nav.me = null;
  nav.realm = undefined;
});

describe("landingPath", () => {
  const away = [
    "/", "/?view=evidence", "/org/acme", "/org/acme/tasks", "/provider-admin/orgs", "//evil.test", "https://evil.test",
    "/\\evil.test", "/portal/..", "/portal/../org/acme", "/portal/%2e%2e/org/acme", "/portalx", "/ok\nx", "javascript:alert(1)", null,
  ];
  it("keeps a client on the portal whatever next says", () => {
    for (const next of away) expect(landingPath("client", next, "/"), String(next)).toBe("/portal");
    expect(landingPath("client", LINK, "/")).toBe(LINK);
  });

  it("never sends a team user to the portal, and never off the site", () => {
    for (const next of ["/portal", LINK, "/portal/x", "/org/../portal", "//evil.test", "https://evil.test"]) {
      expect(landingPath("org_member", next, "/"), next).toBe("/");
    }
    expect(landingPath("org_admin", "/org/acme/tasks?x=1", "/")).toBe("/org/acme/tasks?x=1");
    expect(landingPath("provider_admin", LINK, "/provider-admin/orgs")).toBe("/provider-admin/orgs");
  });

  it("with the switch off behaves as before", () => {
    flags.portal = false;
    expect(landingPath("client", "/org/acme", "/")).toBe("/org/acme");
    expect(landingPath("client", null, "/")).toBe("/");
    expect(landingPath("org_member", "//evil.test", "/")).toBe("/");
  });
});

describe("server guards", () => {
  it("sends a client away from the auditor app and the org pages", async () => {
    nav.me = client as unknown as Record<string, unknown>;
    await expect(home()).rejects.toThrow("REDIRECT:/portal");
    expect(orgAreaRedirect(client, "acme", { admin: false })).toBe("/portal");
    expect(orgAreaRedirect(client, "other", { admin: true })).toBe("/portal");
    expect(signedInRedirect(client, { kind: "org", slug: "acme" }, "/org/acme/tasks")).toBe("/portal");
    expect(signedInRedirect(client, { kind: "org", slug: "acme" }, LINK)).toBe(LINK);
  });

  it("sends a team user and a provider admin away from the portal", async () => {
    nav.me = member as unknown as Record<string, unknown>;
    await expect(open()).rejects.toThrow("REDIRECT:/");
    nav.me = { ...member, role: "provider_admin" } as unknown as Record<string, unknown>;
    await expect(open()).rejects.toThrow("REDIRECT:/provider-admin/orgs");
  });

  it("shows the portal to a client, and sends a signed-out visitor to sign in with the link kept", async () => {
    nav.me = client as unknown as Record<string, unknown>;
    await expect(open({ e: "E1" })).resolves.toBeTruthy();
    nav.me = null;
    nav.realm = "org:acme";
    await expect(open({ e: "E1", ask: "ASK-1", next: "//evil.test" })).rejects.toThrow(
      `REDIRECT:/org/acme/login?next=${encodeURIComponent(LINK)}`,
    );
  });

  it("with the switch off there is no portal and a client gets what they got before", async () => {
    flags.portal = false;
    nav.me = client as unknown as Record<string, unknown>;
    await expect(open()).rejects.toThrow("NOT_FOUND");
    await expect(home()).resolves.toBeTruthy();
    expect(orgAreaRedirect(client, "acme", { admin: false })).toBeNull();
  });
});

describe("middleware", () => {
  const location = (path: string, realm?: string) => {
    const request = new NextRequest(new URL(`https://app.sustentra.com${path}`));
    if (realm) request.cookies.set("sustentra_realm", realm);
    const to = middleware(request).headers.get("location");
    return to ? new URL(to) : null;
  };

  it("keeps an emailed link through the sign-in, and never offers the provider login", () => {
    expect(config.matcher).toContain("/portal/:path*");
    const to = location(LINK, "org:acme");
    expect(to?.pathname).toBe("/org/acme/login");
    expect(to?.searchParams.get("next")).toBe(LINK);
    expect(location(LINK, "provider")?.pathname).toBe("/sign-in");
    expect(location(LINK)?.searchParams.get("next")).toBe(LINK);
  });

  it("does nothing with the switch off", () => {
    flags.portal = false;
    expect(location(LINK, "org:acme")).toBeNull();
  });
});
