/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../../../lib/api";
import { activityLogExportPath, type LogFilters, type LogPage, type LogRow } from "../api/activity";
import { ActivityLogPage, dayHeading, timeFilters, type ActivityLogApi } from "../components/ActivityLogPage";
import { SHOW_NEW_ACTIVITY_LOG } from "../constants/features";
import { parseViewFromSearch } from "../utils/viewHistory";

afterEach(cleanup);

const NOW = new Date(2027, 0, 12, 15, 0);
const row = (id: string, over: Partial<LogRow> = {}): LogRow => ({
  id,
  at: new Date().toISOString(),
  who: { kind: "team", name: "Jane Doe", initials: "JD" },
  action: "Accepted 13 values",
  detail: "bill.pdf",
  step: "Supporting documents",
  count: 14,
  ...over,
});
const first = (items: LogRow[], over: Partial<LogPage> = {}): LogPage => ({
  items,
  shown: items.length,
  total: items.length,
  summary: { accepted: 307, after_edit: 14 },
  people: [{ user_id: "u1", name: "Jane Doe", initials: "JD" }],
  ...over,
});

function setup(load: ActivityLogApi["load"]) {
  const api = { load: vi.fn(load), exportCsv: vi.fn() };
  render(<ActivityLogPage api={api} />);
  return api;
}

const choose = (filter: string, option: RegExp) => {
  fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${filter}`) }));
  fireEvent.click(screen.getByRole("option", { name: option }));
};

describe("the Activity log page (SHOW_NEW_ACTIVITY_LOG)", () => {
  it("is off, and off means its address opens nothing", () => {
    expect(SHOW_NEW_ACTIVITY_LOG).toBe(false);
    expect(parseViewFromSearch("view=activity")).toBeNull();
  });

  it("shows the summary, the count and one row per action; the detail shows only after a click", async () => {
    setup(async () => first([row("a")], { total: 40 }));
    const table = await screen.findByRole("table", { name: "Activity log" });
    expect(screen.getByText("Decisions so far")).toBeInTheDocument();
    expect(document.querySelector(".s1-alog__summary p")!.textContent).toBe("307 Accepted, 14 after an edit");
    expect(screen.getByRole("status").textContent).toBe("1 of 40 shown");
    expect(within(table).getByRole("img", { name: "Jane Doe" })).toHaveTextContent("JD");
    expect(within(table).getByText(/^Today · /)).toBeInTheDocument();
    expect(screen.queryByText("bill.pdf")).toBeNull();
    fireEvent.click(screen.getByText("Accepted 13 values"));
    expect(screen.getByText("bill.pdf")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Accepted 13 values" }));
    expect(screen.queryByText("bill.pdf")).toBeNull();
    expect(screen.queryByText(/Reject|Export AI record|Pending/)).toBeNull();
  });

  it("names a client and Sustentra's AI on their badges, and shows HTML in a row as text", async () => {
    const html = "<img src=x onerror=alert(1)>";
    setup(async () =>
      first([
        row("c", { who: { kind: "client", name: "Rosa Marin", initials: "RM", company: "Kent Foods" }, detail: html }),
        row("s", { who: { kind: "system", name: "Sustentra's AI", initials: "" }, detail: "" }),
      ])
    );
    await screen.findByRole("table");
    expect(screen.getByRole("img", { name: "Rosa Marin, Kent Foods (client)" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Sustentra's AI" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Accepted 13 values" })).toHaveLength(1); // no detail, no arrow
    fireEvent.click(screen.getByRole("button", { name: "Accepted 13 values" }));
    expect(screen.getByText(html)).toBeInTheDocument();
  });

  it("asks the server for each filter, clears them, and exports with them", async () => {
    const api = setup(async (filters) => first(filters.step ? [] : [row("a")], filters.step ? { shown: 0, total: 1 } : {}));
    await screen.findByRole("table");
    expect(screen.queryByRole("button", { name: "Clear" })).toBeNull();
    choose("Step", /Findings/);
    expect(await screen.findByText("Nothing matches. Clear a filter to see more.")).toBeInTheDocument();
    expect(api.load).toHaveBeenLastCalledWith({ step: "findings" }, null);
    choose("Who", /Client/);
    await waitFor(() => expect(api.load).toHaveBeenLastCalledWith({ who: "client", step: "findings" }, null));
    fireEvent.click(screen.getByRole("button", { name: "Export log" }));
    expect(api.exportCsv).toHaveBeenLastCalledWith({ who: "client", step: "findings" });
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await screen.findByRole("table");
    expect(api.load).toHaveBeenLastCalledWith({}, null);
  });

  it("loads older rows and keeps the first page's count", async () => {
    const api = setup(async (_filters: LogFilters, cursor) =>
      cursor ? { items: [row("b", { action: "Replied to request 7" })] } : first([row("a")], { next_cursor: "c1", total: 2, shown: 2 })
    );
    await screen.findByRole("table");
    fireEvent.click(screen.getByRole("button", { name: "Load older activity" }));
    expect(await screen.findByText("Replied to request 7")).toBeInTheDocument();
    expect(api.load).toHaveBeenLastCalledWith({}, "c1");
    expect(screen.getByRole("status").textContent).toBe("2 of 2 shown");
  });

  it("says when the log is empty, and when it cannot be read", async () => {
    setup(async () => first([]));
    expect(await screen.findByText("Nothing recorded yet.")).toBeInTheDocument();
    cleanup();
    setup(async () => {
      throw new ApiError(500, "boom", null, null);
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("The activity couldn't be loaded. Try again.");
  });

  it("uses the reader's own day boundaries, and writes the day as the design does", () => {
    const at = (d: number) => new Date(2027, 0, d).toISOString();
    expect(timeFilters("today", "", "", NOW)).toEqual({ from: at(12), to: at(13) });
    expect(timeFilters("7d", "", "", NOW)).toEqual({ from: at(6), to: at(13) });
    expect(timeFilters("custom", "2027-01-02", "2027-01-02", NOW)).toEqual({ from: at(2), to: at(3) });
    expect(timeFilters("custom", "0002-01-02", "", NOW)).toEqual({}); // a year still being typed
    expect(timeFilters("signoff", "", "", NOW)).toEqual({ sinceSignoff: true });
    expect(dayHeading(new Date(2027, 0, 12, 0, 0).toISOString(), NOW)).toBe("Today · 12 Jan");
    expect(dayHeading(new Date(2027, 0, 11, 23, 59).toISOString(), NOW)).toBe("Yesterday · 11 Jan");
    expect(dayHeading(new Date(2027, 0, 8, 9, 0).toISOString(), NOW)).toBe("Friday · 8 Jan");
    expect(dayHeading(new Date(2026, 11, 31, 9, 0).toISOString(), NOW)).toBe("Thursday · 31 Dec 2026");
    expect(activityLogExportPath("e1", { who: "ai", sinceSignoff: true })).toContain("/engagements/e1/activity-log/export.csv?who=ai&since_signoff=true");
  });

  it("keeps Load older activity usable after the filter is changed while it loads, then changed back", async () => {
    const load = vi.fn(async (filters: LogFilters, cursor: string | null) =>
      cursor ? new Promise<LogPage>(() => {}) : first([row(filters.step ?? "all", { detail: "" })], { next_cursor: "c", total: 9 })
    );
    setup(load);
    await screen.findByRole("table");
    fireEvent.click(screen.getByRole("button", { name: "Load older activity" }));
    expect(screen.getByRole("button", { name: "Load older activity" })).toBeDisabled();
    choose("Step", /Findings/);
    await waitFor(() => expect(load).toHaveBeenCalledTimes(3));
    choose("Step", /Everything/);
    await waitFor(() => expect(screen.getByRole("button", { name: "Load older activity" })).toBeEnabled());
  });
});
