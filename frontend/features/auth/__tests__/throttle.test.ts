/* @vitest-environment jsdom */
import { afterEach, describe, expect, it, vi } from "vitest";

import { login } from "../api";
import { throttleWait, waitMessage } from "../throttle";

afterEach(() => vi.unstubAllGlobals());

/** The server's answers, as auth.md writes them. */
function answer(status: number, body: object, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });
}

describe("sign-in throttle (S-13)", () => {
  it("reads the exact wait from Retry-After on a login 429", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(429, { detail: "Too many failed attempts. Try again later." }, { "Retry-After": "61" })));
    const error = await login({ kind: "org", slug: "acme" }, "a@acme.com", "pw").catch((e: unknown) => e);
    expect(throttleWait(error)).toBe(61);
    expect(waitMessage(throttleWait(error) ?? null)).toBe("Too many attempts. Try again in 2 minutes.");
  });

  it("reads the per-IP limit's Retry-After too ({error} body, no detail)", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(429, { error: "Rate limit exceeded: 100 per 5 minutes" }, { "Retry-After": "300" })));
    const error = await login({ kind: "provider" }, "a@acme.com", "pw").catch((e: unknown) => e);
    expect(throttleWait(error)).toBe(300);
  });

  it("has no wait without the header, and nothing to do with other errors", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(429, { detail: "Too many codes requested. Sign in again." })));
    expect(throttleWait(await login({ kind: "provider" }, "a@acme.com", "pw").catch((e: unknown) => e))).toBeNull();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer(401, { detail: "Invalid credentials" })));
    expect(throttleWait(await login({ kind: "provider" }, "a@acme.com", "pw").catch((e: unknown) => e))).toBeUndefined();
  });

  it("rounds minutes up and says under a minute below 60 seconds", () => {
    expect(waitMessage(1)).toBe("Too many attempts. Try again in under a minute.");
    expect(waitMessage(59)).toBe("Too many attempts. Try again in under a minute.");
    expect(waitMessage(60)).toBe("Too many attempts. Try again in 1 minute.");
    expect(waitMessage(61)).toBe("Too many attempts. Try again in 2 minutes.");
    expect(waitMessage(900)).toBe("Too many attempts. Try again in 15 minutes.");
    expect(waitMessage(null)).toBe("Too many attempts. Try again later.");
  });
});
