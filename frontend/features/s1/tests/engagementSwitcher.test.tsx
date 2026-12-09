/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../components/BackendVerificationResults", async (importActual) => {
  const actual = await importActual<typeof import("../components/BackendVerificationResults")>();
  return { ...actual, BackendVerificationResults: () => <div data-testid="results" /> };
});
vi.mock("../components/BackendDashboard", async (importActual) => {
  const actual = await importActual<typeof import("../components/BackendDashboard")>();
  return { ...actual, BackendDashboard: () => <div data-testid="dashboard" /> };
});

import { S1Chrome } from "../components/S1Chrome";
import { S1WorkpaperApp } from "../pages/S1WorkpaperApp";
import type { EngagementConfig } from "../types";

/** The sidebar's "Switch engagement" (report section 9): lists GET /engagements and opens the picked one. */

const row = (id: string, name: string, client: string) => ({
  id, org_id: "ORG-1", name, client_name: client, reporting_period_start: "2025-01-01", reporting_period_end: "2025-12-31",
  status: "active", settings: {}, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
});
const ACME = row("ENG-1", "FY2025 inventory", "Acme");
const BOLT = row("ENG-2", "FY2025 Bolt verification", "Bolt Freight");

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
let listCalls = 0;
let listFailsAfterFirst = false;
const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
  const path = String(input).replace(/^\/api\/v1/, "");
  if (path === "/auth/me") return json(200, { email: "m@example.com", role: "org_member" });
  if (path === "/engagements") {
    listCalls += 1;
    if (listFailsAfterFirst && listCalls > 1) return json(500, { detail: "Server error." });
    return json(200, { items: [ACME, BOLT] });
  }
  const m = /^\/engagements\/(ENG-[12])(.*)$/.exec(path);
  if (m) {
    const [, id, rest] = m;
    if (rest === "") return json(200, id === "ENG-1" ? ACME : BOLT);
    if (rest === "/documents") return json(200, { items: [] });
    if (rest === "/documents/review-state") return json(200, { engagement_id: id, items: [] });
    if (rest.startsWith("/evidence-tree")) return json(200, { blocks: { summary: [], unassigned: [], supporting: { scopes: [], unassigned: [] } }, facilities: [], lines: [], set_aside: [] });
    if (rest === "/workpaper-items") return json(200, { items: [] });
  }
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

const member = { email: "m@example.com", firstName: "Mary", role: "org_member" as const, orgSlug: "acme", orgId: "ORG-1" };

beforeEach(() => {
  listCalls = 0;
  listFailsAfterFirst = false;
  vi.stubGlobal("fetch", fetchMock);
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("Switch engagement in the sidebar", () => {
  it("lists the engagements from GET /engagements, marks the open one, and opens the picked one on its Dashboard", async () => {
    window.history.replaceState(null, "", "/?view=results&e=ENG-1");
    render(<S1WorkpaperApp user={member} />);
    await settle();
    expect(await screen.findByTestId("results")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Switch engagement" }));
    await settle();
    const list = screen.getByRole("dialog", { name: "Switch engagement" });
    expect(within(list).getByRole("radio", { name: "FY2025 inventory" })).toHaveAttribute("aria-checked", "true");
    expect(within(list).getByRole("radio", { name: "FY2025 Bolt verification" })).toHaveAttribute("aria-checked", "false");
    expect(listCalls).toBe(2); // read again when the list opens

    fireEvent.click(within(list).getByRole("radio", { name: "FY2025 Bolt verification" }));
    await settle();
    expect(screen.queryByRole("dialog", { name: "Switch engagement" })).toBeNull();
    expect(await screen.findByTestId("dashboard")).toBeInTheDocument();
    expect(within(screen.getByRole("button", { name: "Switch engagement" })).getByText("Bolt Freight")).toBeInTheDocument();
    const params = new URLSearchParams(window.location.search);
    expect(params.get("e")).toBe("ENG-2");
    expect(params.get("view")).toBe("dashboard");
  });

  it("says Couldn't load engagements when the list can't be read, and stays on the open engagement", async () => {
    listFailsAfterFirst = true;
    window.history.replaceState(null, "", "/?view=results&e=ENG-1");
    render(<S1WorkpaperApp user={member} />);
    await settle();
    expect(await screen.findByTestId("results")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Switch engagement" }));
    await settle();
    const list = screen.getByRole("dialog", { name: "Switch engagement" });
    expect(within(list).getByText("Couldn’t load engagements")).toBeInTheDocument();
    expect(within(list).queryByRole("radio")).toBeNull();
    expect(screen.getByTestId("results")).toBeInTheDocument();
    expect(new URLSearchParams(window.location.search).get("e")).toBe("ENG-1");
  });

  it("says No other engagements when the open one is the only one", async () => {
    const engagement = { clientName: "Acme", engagementId: "ENG-1", engagementName: "FY2025 inventory", reportingPeriod: { start: null, end: null }, facilities: [] } as unknown as EngagementConfig;
    const onSelect = vi.fn();
    render(
      <S1Chrome engagement={engagement} switcher={{ currentId: "ENG-1", load: async () => [{ id: "ENG-1", name: "FY2025 inventory" }], onSelect }}>
        <p>content</p>
      </S1Chrome>
    );
    fireEvent.click(screen.getByRole("button", { name: "Switch engagement" }));
    await settle();
    const list = screen.getByRole("dialog", { name: "Switch engagement" });
    expect(within(list).getByText("No other engagements")).toBeInTheDocument();
    fireEvent.click(within(list).getByRole("radio", { name: "FY2025 inventory" }));
    expect(onSelect).not.toHaveBeenCalled();
  });
});
