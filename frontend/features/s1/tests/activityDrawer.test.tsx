/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../../../lib/api";
import { ACTIVITY_TABS, type ActivityFilters, type ActivityPage, type EngagementMember } from "../api/activity";
import { ActivityDrawer, type ActivityApi } from "../components/ActivityDrawer";
// The demo backend answers the activity routes as staging does.
import { demoApi } from "../demo-backend";
import { demoActivity, demoActivityCsv, setDemoActivitySources } from "../demo-backend/activity";
import { engagementConfig } from "../fixtures/engagementConfig";
import { manufacturerEvidence } from "../fixtures/evidence/manufacturerEvidence";
import { seedAsks } from "../fixtures/requests/seedAsks";
import type { ReviewValue } from "../types/review";

const E = engagementConfig.engagementId;
const SOON = { timeout: 5000 };

/** A value accepted in one Accept all (two cards), and one accepted by itself. */
const VALUES = [
  { id: "v1", documentId: "DOC-A", filename: "bill_a.pdf", whatItIs: "Electricity consumed", record: [{ kind: "human", at: "2025-12-02T10:00:00Z", actor: "M. Osei", action: "Accepted", code: "accepted", batch: { id: "B1", card: "c1" } }] },
  { id: "v2", documentId: "DOC-A", filename: "bill_a.pdf", whatItIs: "Total amount due", record: [{ kind: "human", at: "2025-12-02T10:00:00Z", actor: "M. Osei", action: "Accepted", code: "accepted", batch: { id: "B1", card: "c2" } }] },
  { id: "v3", documentId: "DOC-B", filename: "=cmd.pdf", whatItIs: "Natural gas consumed", record: [{ kind: "human", at: "2025-12-03T09:00:00Z", actor: "R. Iqbal", action: "Corrected", code: "corrected" }] },
] as unknown as ReviewValue[];

beforeEach(() => {
  // DOC-B's file name starts like a spreadsheet formula (the CSV must not let it run).
  const evidence = [...manufacturerEvidence, { ...manufacturerEvidence[0], documentId: "DOC-B", filename: "=cmd.pdf" }];
  setDemoActivitySources({ evidence, values: VALUES, asks: seedAsks, findings: [], intents: [], evidenceEvents: [], methodology: [] });
});
afterEach(() => setDemoActivitySources(null));

const get = (query = "") => demoApi<ActivityPage>(`/engagements/${E}/activity${query}`);
const code = (p: Promise<unknown>) => p.then(() => "ok", (e: ApiError) => `${e.status} ${e.detail}`);

describe("the activity feed (demo backend, activity-log.md)", () => {
  it("answers 50 events newest first, and pages with next_cursor to the end without repeating one", async () => {
    const all = demoActivity(E);
    expect(all.length).toBeGreaterThan(100);
    const seen: string[] = [];
    let cursor: string | null = null;
    let pages = 0;
    do {
      const page: ActivityPage = await get(`?limit=50${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
      if (pages === 0) expect(page.items).toHaveLength(50);
      seen.push(...page.items.map((i) => i.id));
      cursor = page.next_cursor;
      pages += 1;
    } while (cursor);
    // Every event has its own id, even two with the same content.
    expect(new Set(all.map((e) => e.id)).size).toBe(all.length);
    expect(seen).toHaveLength(all.length);
    expect(new Set(seen).size).toBe(all.length);
    const first = (await get()).items[0];
    expect(first).toMatchObject({ actor: { kind: expect.any(String), initials: expect.any(String) }, label: expect.any(String), summary: expect.any(String) });
    expect((await get()).items.map((i) => i.at)).toEqual([...(await get()).items.map((i) => i.at)].sort().reverse());
  }, 30000);

  it("makes an Accept all one bulk event, and a single decision its own", async () => {
    const reviews = (await get(`?types=review_values_bulk_accepted,review_value_edited`)).items;
    expect(reviews.map((r) => [r.event_type, r.summary])).toEqual([
      ["review_value_edited", "R. Iqbal corrected Natural gas consumed on =cmd.pdf"],
      ["review_values_bulk_accepted", "M. Osei accepted 2 values on bill_a.pdf"],
    ]);
    expect(reviews[1]).toMatchObject({ label: "Values accepted in bulk", target: { type: "document", id: "DOC-A" }, actor: { name: "M. Osei", initials: "MO", kind: "team" } });
  });

  it("filters by person, and answers the contract's codes", async () => {
    const mine = (await get(`?user_id=demo-user-riqbal&limit=200`)).items;
    expect(mine.length).toBeGreaterThan(0);
    expect(mine.every((i) => i.actor.name === "R. Iqbal")).toBe(true);
    const page = await get(`?limit=5`);
    expect(await code(get(`?limit=5&types=document_uploaded&cursor=${encodeURIComponent(page.next_cursor!)}`))).toBe("400 cursor_mismatch");
    expect(await code(get(`?cursor=nonsense`))).toBe("400 invalid_cursor");
    expect(await code(get(`?limit=0`))).toBe("422 invalid_limit");
    expect(await code(get(`?types=Not-A-Type`))).toBe("422 invalid_types");
    expect(await code(get(`?from=2025-13-40`))).toBe("422 invalid_date");
    expect(await code(get(`?from=2025-12-02&to=2025-12-01`))).toBe("422 invalid_date_range");
  });

  it("exports the same events and filters as CSV, with formula cells made safe", () => {
    const csv = demoActivityCsv(E, new URLSearchParams("types=review_value_edited")).split("\n");
    expect(csv[0]).toBe("time_utc,actor,actor_role,actor_kind,event,summary,target_type,target_id,target_name,event_id");
    expect(csv).toHaveLength(2);
    expect(csv[1]).toContain("review_value_edited");
    expect(csv[1]).toContain(",'=cmd.pdf,");
  });

  it("lists the engagement's members for the people filter", async () => {
    const { items } = await demoApi<{ items: EngagementMember[] }>(`/engagements/${E}/members`);
    expect(items.map((m) => m.name)).toEqual(["M. Osei", "R. Iqbal", "T. Brandt", "L. Chen"]);
    expect(items[0].user_id).toBe("demo-user-mosei");
  });
});

/** The drawer's routes through the demo backend, recording what was asked. */
function demoActivityApi(over: Partial<ActivityApi> = {}) {
  const loads: { filters: ActivityFilters; cursor: string | null }[] = [];
  const exportCsv = vi.fn();
  const api: ActivityApi = {
    load: (filters, cursor) => {
      loads.push({ filters, cursor });
      const q = new URLSearchParams({ limit: "50" });
      if (filters.types?.length) q.set("types", filters.types.join(","));
      if (filters.userId) q.set("user_id", filters.userId);
      if (cursor) q.set("cursor", cursor);
      return get(`?${q}`);
    },
    members: () => demoApi<{ items: EngagementMember[] }>(`/engagements/${E}/members`).then((a) => a.items),
    exportCsv,
    ...over,
  };
  return { api, loads, exportCsv };
}

const rows = () => document.querySelectorAll(".s1-actlog__row").length;

describe("the Activity log drawer", () => {
  it("draws the server's lines in day groups, with no tab counts and no 300 cap", async () => {
    const { api } = demoActivityApi();
    render(<ActivityDrawer api={api} onClose={vi.fn()} />);
    await waitFor(() => expect(rows()).toBe(50), SOON);
    const drawer = screen.getByRole("dialog", { name: "Activity log" });
    expect(drawer).toHaveTextContent("R. Iqbal corrected Natural gas consumed on =cmd.pdf");
    expect(drawer).toHaveTextContent("M. Osei accepted 2 values on bill_a.pdf");
    expect(within(drawer).getAllByRole("tab").map((t) => t.textContent)).toEqual(ACTIVITY_TABS.map((t) => t.label));
    expect(drawer).not.toHaveTextContent("Showing the latest");
    expect(document.querySelector(".s1-actlog__daycount")).toBeInTheDocument();
  }, 20000);

  it("shows a run of Setup saves as one line with ×N (count)", async () => {
    const item = (id: string, over: Record<string, unknown> = {}) => ({
      id,
      at: "2026-12-08T10:00:00.000Z",
      actor: { id: "u1", name: "M. Osei", kind: "member" },
      event_type: "engagement_updated",
      label: "Setup changed",
      target: null,
      summary: "M. Osei changed Setup (3 saves): client name",
      ...over,
    });
    const { api } = demoActivityApi({
      load: () => Promise.resolve({ items: [item("e1", { count: 3, first_at: "2026-12-08T09:50:00.000Z", event_ids: ["a", "b", "c"] }), item("e2", { summary: "M. Osei changed Setup: name" })], next_cursor: null } as never),
    });
    render(<ActivityDrawer api={api} onClose={vi.fn()} />);
    await waitFor(() => expect(rows()).toBe(2), SOON);
    const lines = Array.from(document.querySelectorAll(".s1-actlog__row"));
    expect(lines[0]).toHaveTextContent("×3");
    expect(lines[1]).not.toHaveTextContent("×");
  }, 20000);

  it("loads older activity with the same filters and the cursor, until there is no more", async () => {
    const { api, loads } = demoActivityApi();
    render(<ActivityDrawer api={api} onClose={vi.fn()} />);
    await waitFor(() => expect(rows()).toBe(50), SOON);
    const total = demoActivity(E).length;
    for (let shown = 50; shown < total; ) {
      fireEvent.click(screen.getByRole("button", { name: "Load older activity" }));
      shown = Math.min(total, shown + 50);
      const expected = shown;
      await waitFor(() => expect(rows()).toBe(expected), SOON);
    }
    expect(screen.queryByRole("button", { name: "Load older activity" })).toBeNull();
    expect(loads[0]).toEqual({ filters: { types: [], userId: null }, cursor: null });
    expect(loads[1].cursor).toEqual(expect.any(String));
    expect(loads[1].filters).toEqual(loads[0].filters);
  }, 30000);

  it("sends a tab's event types and the chosen person to the server, starting a new list without the cursor", async () => {
    const { api, loads } = demoActivityApi();
    render(<ActivityDrawer api={api} onClose={vi.fn()} />);
    await waitFor(() => expect(rows()).toBe(50), SOON);
    fireEvent.click(screen.getByRole("tab", { name: "Reviews" }));
    await waitFor(() => expect(rows()).toBe(2), SOON);
    expect(loads.at(-1)).toEqual({ filters: { types: ACTIVITY_TABS.find((t) => t.key === "review")!.types, userId: null }, cursor: null });

    fireEvent.click(screen.getByRole("button", { name: /Show activity by/ }));
    fireEvent.click(await screen.findByRole("option", { name: /R\. Iqbal/ }));
    await waitFor(() => expect(rows()).toBe(1), SOON);
    expect(loads.at(-1)).toMatchObject({ filters: { userId: "demo-user-riqbal" }, cursor: null });
    expect(screen.getByRole("dialog", { name: "Activity log" })).toHaveTextContent("R. Iqbal corrected");
  }, 20000);

  it("searches the loaded rows only, and says to load older when nothing matches", async () => {
    const { api, loads } = demoActivityApi();
    render(<ActivityDrawer api={api} onClose={vi.fn()} />);
    await waitFor(() => expect(rows()).toBe(50), SOON);
    const box = screen.getByRole("searchbox", { name: "Search loaded activity" });
    expect(box).toHaveAttribute("placeholder", "Search loaded activity");
    fireEvent.change(box, { target: { value: "bill_a.pdf" } });
    expect(rows()).toBe(1);
    fireEvent.change(box, { target: { value: "nothing has this text" } });
    expect(screen.getByText("Nothing in the loaded activity. Load older to search further.")).toBeInTheDocument();
    // No request went out for the search.
    expect(loads).toHaveLength(1);
  }, 20000);

  it("shows the Sign-offs tab, and it asks for the sign-off events", async () => {
    const { api, loads } = demoActivityApi();
    render(<ActivityDrawer api={api} onClose={vi.fn()} />);
    await waitFor(() => expect(rows()).toBe(50), SOON);
    fireEvent.click(screen.getByRole("tab", { name: "Sign-offs" }));
    await waitFor(() => expect(loads.at(-1)?.filters.types).toEqual(["signoff_signed", "signoff_cancelled"]), SOON);
  }, 20000);

  it("exports with the current filters", async () => {
    const { api, exportCsv } = demoActivityApi();
    render(<ActivityDrawer api={api} onClose={vi.fn()} />);
    await waitFor(() => expect(rows()).toBe(50), SOON);
    fireEvent.click(screen.getByRole("tab", { name: "Uploads" }));
    const button = screen.getByRole("button", { name: "Export as CSV" });
    expect(button).toHaveAttribute("title", "Export as CSV");
    fireEvent.click(button);
    expect(exportCsv).toHaveBeenCalledWith({ types: ["document_uploaded"], userId: null });
  }, 20000);

  it("drops a cursor the server refuses and loads the list again, inside the open drawer", async () => {
    let refuse = true;
    const base = demoActivityApi();
    const api: ActivityApi = {
      ...base.api,
      load: (filters, cursor) => {
        if (cursor && refuse) {
          refuse = false;
          return Promise.reject(new ApiError(400, "cursor_mismatch", { detail: "cursor_mismatch" }, null));
        }
        return base.api.load(filters, cursor);
      },
    };
    render(<ActivityDrawer api={api} onClose={vi.fn()} />);
    await waitFor(() => expect(rows()).toBe(50), SOON);
    fireEvent.click(screen.getByRole("button", { name: "Load older activity" }));
    expect(await screen.findByRole("alert", {}, SOON)).toHaveTextContent("The filters changed, so the list was loaded again.");
    await waitFor(() => expect(base.loads.at(-1)!.cursor).toBeNull(), SOON);
    await waitFor(() => expect(rows()).toBe(50), SOON);
    expect(screen.getByRole("dialog", { name: "Activity log" })).toBeInTheDocument();
  }, 20000);

  it("resets a filter the server refuses, and goes back to the list when the engagement is gone", async () => {
    const gone = vi.fn();
    const base = demoActivityApi();
    const api: ActivityApi = {
      ...base.api,
      load: (filters, cursor) =>
        filters.types?.includes("document_uploaded")
          ? Promise.reject(new ApiError(422, "invalid_types", { detail: "invalid_types" }, null))
          : filters.types?.includes("comment_added")
            ? Promise.reject(new ApiError(404, "engagement_not_found", { detail: "engagement_not_found" }, null))
            : base.api.load(filters, cursor),
    };
    render(<ActivityDrawer api={api} onClose={vi.fn()} onEngagementGone={gone} />);
    await waitFor(() => expect(rows()).toBe(50), SOON);
    fireEvent.click(screen.getByRole("tab", { name: "Uploads" }));
    expect(await screen.findByRole("alert", {}, SOON)).toHaveTextContent("That kind of change can't be filtered on. Showing everything.");
    await waitFor(() => expect(screen.getByRole("tab", { name: "All" })).toHaveAttribute("aria-selected", "true"), SOON);
    fireEvent.click(screen.getByRole("tab", { name: "Notes" }));
    await waitFor(() => expect(gone).toHaveBeenCalled(), SOON);
  }, 20000);
});
