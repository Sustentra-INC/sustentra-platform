/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { S1WorkpaperApp } from "../pages/S1WorkpaperApp";

/** Setup's save on staging data: what goes to the server, and when the page says Saved. */

const ROW = {
  id: "ENG-1", org_id: "ORG-1", name: "FY2025 inventory", client_name: "Acme", reporting_period_start: "2025-01-01", reporting_period_end: "2025-12-31",
  status: "active", settings: {}, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
};
const OTHER = { ...ROW, id: "ENG-2", name: "Other engagement" };
let saved = { ...ROW };
let patches: Record<string, unknown>[] = [];
/** A PATCH held open until released, to look at the page while a save is on its way. */
let hold: { promise: Promise<void>; release: () => void } | null = null;

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const path = String(input).replace(/^\/api\/v1/, "");
  if (path === "/auth/me") return json(200, { email: "m@example.com", role: "org_member" });
  if (path === "/engagements") return json(200, { items: [saved, OTHER] });
  if (path === "/engagements/ENG-1" && init?.method === "PATCH") {
    const body = JSON.parse(String(init.body)) as Record<string, unknown>;
    patches.push(body);
    if (hold) await hold.promise;
    saved = { ...saved, ...(body as typeof ROW), updated_at: "2026-12-07T14:41:00" };
    return json(200, saved);
  }
  if (path === "/engagements/ENG-1") return json(200, saved);
  if (path === "/engagements/ENG-1/documents") return json(200, { items: [] });
  if (path.startsWith("/engagements/ENG-1/evidence-tree")) return json(200, { blocks: { summary: [], unassigned: [], supporting: { scopes: [], unassigned: [] } }, facilities: [], lines: [], set_aside: [] });
  if (path === "/engagements/ENG-1/workpaper-items") return json(200, { items: [] });
  if (path === "/engagements/ENG-1/documents/review-state") return json(200, { engagement_id: "ENG-1", items: [] });
  return json(404, { detail: "Not found." });
});

async function settle(ms = 0) {
  for (let i = 0; i < 10; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
  if (ms) await act(async () => new Promise((resolve) => setTimeout(resolve, ms)));
}

const member = { email: "m@example.com", firstName: "Mary", role: "org_member" as const, orgSlug: "acme", orgId: "ORG-1" };
const nameField = () => screen.getByLabelText("Engagement name") as HTMLInputElement;
const saveState = () => screen.queryByRole("status", { name: "Setup save state" });

async function openSetup() {
  window.history.replaceState(null, "", "/?view=setup&e=ENG-1");
  render(<S1WorkpaperApp user={member} />);
  await settle();
  expect(nameField().value).toBe("FY2025 inventory");
}

beforeEach(() => {
  saved = { ...ROW };
  patches = [];
  hold = null;
  vi.stubGlobal("fetch", fetchMock);
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("Setup save on staging data", () => {
  it("sends no save when nothing changed since the server's last answer, and saves a real change once", async () => {
    await openSetup();
    fireEvent.change(nameField(), { target: { value: "FY2025 GHG inventory" } });
    await settle(900);
    expect(patches).toHaveLength(1);
    expect(patches[0].name).toBe("FY2025 GHG inventory");
    expect(saveState()).toHaveTextContent(/^Saved · /);

    // Typed and put back before the save goes: nothing differs from what the server has, so nothing is sent.
    fireEvent.change(nameField(), { target: { value: "FY2025 GHG inventory x" } });
    fireEvent.change(nameField(), { target: { value: "FY2025 GHG inventory" } });
    await settle(900);
    expect(patches).toHaveLength(1);
    expect(saveState()).toHaveTextContent(/^Saved · /);

    // A real change after that is saved.
    fireEvent.change(nameField(), { target: { value: "FY2025 inventory" } });
    await settle(900);
    expect(patches).toHaveLength(2);
  }, 20000);

  it("Save changes with nothing to save sends nothing and says nothing it can't stand behind", async () => {
    await openSetup();
    // No save in this visit yet: the button sends nothing, and the page does not say Saved.
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await settle();
    expect(patches).toHaveLength(0);
    expect(saveState()).toBeNull();
  }, 20000);

  it("says Saving while a save is on its way, even when Save changes is clicked, and Saved at the server's time after", async () => {
    await openSetup();
    let release!: () => void;
    hold = { promise: new Promise<void>((resolve) => (release = resolve)), release: () => release() };
    fireEvent.change(nameField(), { target: { value: "FY2025 GHG inventory" } });
    await settle(900);
    expect(patches).toHaveLength(1);
    expect(saveState()).toHaveTextContent("Saving…");

    // Nothing is waiting, but the save has not come back: the page must not say Saved yet.
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await settle();
    expect(saveState()).toHaveTextContent("Saving…");
    expect(patches).toHaveLength(1);

    hold.release();
    hold = null;
    await settle();
    // The server's updated_at for this save (2:41 PM), not the browser's clock.
    expect(saveState()).toHaveTextContent("Saved · 2:41 PM");
  }, 20000);

  it("an edit made while a save is on its way is saved after it, also when another engagement is opened meanwhile", async () => {
    await openSetup();
    let release!: () => void;
    hold = { promise: new Promise<void>((resolve) => (release = resolve)), release: () => release() };
    fireEvent.change(nameField(), { target: { value: "First" } });
    await settle(900);
    fireEvent.change(nameField(), { target: { value: "Second" } });
    fireEvent.click(screen.getByRole("button", { name: "Switch engagement" }));
    await settle();
    fireEvent.click(screen.getByRole("radio", { name: "Other engagement" }));
    await settle();
    expect(patches.map((p) => p.name)).toEqual(["First"]); // one save at a time
    hold.release();
    hold = null;
    await settle();
    expect(patches.map((p) => p.name)).toEqual(["First", "Second"]);
    expect(saved.name).toBe("Second");
  }, 20000);
});
