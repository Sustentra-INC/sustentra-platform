/* @vitest-environment jsdom */
import { afterEach, describe, expect, it, vi } from "vitest";

// The bell asks by itself every minute: its request says so, and what a person does says nothing of the kind.

import { listNotifications, getUnreadCount, markAllNotificationsRead } from "../tasksApi";

afterEach(() => vi.unstubAllGlobals());

const sent = async (call: () => Promise<unknown>) => {
  const fetch = vi.fn().mockResolvedValue(new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", fetch);
  await call().catch(() => {});
  return new Headers(fetch.mock.calls[0][1].headers).get("X-Background-Poll");
};

describe("background polling", () => {
  it("marks the bell's poll", async () => {
    expect(await sent(() => getUnreadCount("o1"))).toBe("1");
  });

  it("does not mark what a person does", async () => {
    expect(await sent(() => listNotifications("o1", { limit: 10 }))).toBeNull();
    expect(await sent(() => markAllNotificationsRead("o1"))).toBeNull();
  });
});
