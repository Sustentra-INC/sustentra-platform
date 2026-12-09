/* @vitest-environment jsdom */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// Verification as far as this test needs it: a signed block and "Save and recalculate" (the inputs' save).
vi.mock("../components/BackendVerificationResults", async (importActual) => {
  const actual = await importActual<typeof import("../components/BackendVerificationResults")>();
  const { SignOffControl } = await import("../components/SignOff");
  return {
    ...actual,
    BackendVerificationResults: (props: { onSaveInputs: (settings: object) => Promise<unknown> }) => (
      <div>
        <SignOffControl target={{ type: "verification_block", key: "scope1" }} name="Scope 1" />
        <button type="button" onClick={() => void props.onSaveInputs({})}>
          Save and recalculate
        </button>
      </div>
    ),
  };
});

import { S1WorkpaperApp } from "../pages/S1WorkpaperApp";

/** S-10 (d9f481e9): after "Save and recalculate" the app reads the sign-offs again, so a block made stale shows it. */

const ENGAGEMENT_ROW = {
  id: "ENG-1", org_id: "ORG-1", name: "FY2025 inventory", client_name: "Acme", reporting_period_start: "2025-01-01", reporting_period_end: "2025-12-31",
  status: "active", settings: {}, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
};
const signed = (stale: boolean) => ({
  target_type: "verification_block", target_key: "scope1", role: "reviewer", signed: true,
  by: { name: "Mary Osei", initials: "MO", user_id: "u-1" }, at: "2026-11-30T10:00:00Z",
  stale, stale_reason: stale ? "settings" : null, stale_parts: stale ? ["settings"] : [],
});
const state = { saved: false, signoffReads: 0 };
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const path = String(input).replace(/^\/api\/v1/, "");
  const method = init?.method ?? "GET";
  if (path === "/auth/me") return json(200, { email: "m@example.com", role: "org_member" });
  if (path === "/engagements/ENG-1" && method === "PATCH") {
    state.saved = true;
    return json(200, ENGAGEMENT_ROW);
  }
  if (path === "/engagements/ENG-1") return json(200, ENGAGEMENT_ROW);
  if (path === "/engagements") return json(200, { items: [ENGAGEMENT_ROW] });
  if (path === "/engagements/ENG-1/signoffs") {
    state.signoffReads += 1;
    // The server's answer once the inputs changed: the block depends on the settings, so it went stale.
    return json(200, { items: [signed(state.saved)] });
  }
  if (path === "/engagements/ENG-1/documents") return json(200, { items: [] });
  if (path.startsWith("/engagements/ENG-1/evidence-tree")) return json(200, { blocks: { summary: [], unassigned: [], supporting: { scopes: [], unassigned: [] } }, facilities: [], lines: [], set_aside: [] });
  if (path === "/engagements/ENG-1/workpaper-items") return json(200, { items: [] });
  if (path === "/engagements/ENG-1/documents/review-state") return json(200, { engagement_id: "ENG-1", items: [] });
  return json(404, { detail: "Not found." });
});

async function settle() {
  for (let i = 0; i < 10; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

beforeEach(() => {
  state.saved = false;
  state.signoffReads = 0;
  vi.stubGlobal("fetch", fetchMock);
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("sign-offs after Save and recalculate", () => {
  it("reads the sign-offs again, and a block the save made stale says it needs review again", async () => {
    window.history.replaceState(null, "", "/?view=results&e=ENG-1");
    render(<S1WorkpaperApp user={{ email: "m@example.com", firstName: "Mary", role: "org_member", orgSlug: "acme", orgId: "ORG-1" }} />);
    await settle();
    await screen.findByRole("button", { name: "Save and recalculate" });
    const readsBefore = state.signoffReads;
    expect(readsBefore).toBeGreaterThan(0);
    expect(screen.queryByText("Needs review again")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Save and recalculate" }));
    await settle();

    expect(state.saved).toBe(true);
    expect(state.signoffReads).toBe(readsBefore + 1);
    expect(await screen.findByText("Needs review again")).toBeTruthy();
  });
});
