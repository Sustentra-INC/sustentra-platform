/* @vitest-environment jsdom */
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { createEvent, fireEvent, render, screen, within } from "@testing-library/react";

import type { EvidenceTree, TreeCounts, TreeDocRow } from "../api/evidenceTree";
import { EvidenceRequests } from "../components/EvidenceRequests";
import { S1Chrome } from "../components/S1Chrome";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import {
  askStatus,
  buildGroups,
  deleteUserCategory,
  EMPTY_LAYOUT,
  indexGroups,
  placeAsks,
  type RequestLayout,
  type RequestSources,
} from "../requests/requestTree";
import type { Ask } from "../types/requests";

const COUNTS: TreeCounts = { documents: 1, values: 2, accepted: 0, to_review: 2, issues: 0, pct_accepted: 0 };
const doc = (document_id: string, file_name: string): TreeDocRow => ({
  document_id, file_name, period_start: null, period_end: null, facility_id: null, facility_name: null,
  processing_status: "done", detected_type: null, also_in: [], values: 2, accepted: 0, flags: [],
});
const line = (key: string, category: string, level2: string, label: string, docs: TreeDocRow[]) => ({
  line: { key, scope: "s1", category, level2, level2_label: label, anchor_kind: "facility" as const, anchor_id: "f", label: "Kent Cannery", facility_id: "f", created_by_user: false },
  counts: COUNTS,
  documents: docs,
});

/** A small Supporting documents tree: Scope 1 with two categories, Scope 2 with one. */
const TREE: EvidenceTree = {
  blocks: {
    summary: [doc("DOC-SUM", "inventory_workbook.xlsx")],
    unassigned: [doc("DOC-UN", "notes_from_client.docx")],
    supporting: {
      unassigned: [],
      scopes: [
        {
          scope: "s1",
          label: "Scope 1",
          categories: [
            { category: "stationary", label: "Stationary combustion", counts: COUNTS, level2s: [{ level2: "natural-gas", label: "Natural gas", counts: COUNTS, lines: [line("s1|stationary|natural-gas|kent", "stationary", "natural-gas", "Natural gas", [doc("DOC-PARTIAL", "kent_gas_sep_2025.pdf")])] }] },
            { category: "mobile", label: "Mobile combustion", counts: COUNTS, level2s: [] },
          ],
        },
        {
          scope: "s2",
          label: "Scope 2",
          categories: [
            { category: "purchased_energy", label: "Purchased energy", counts: COUNTS, level2s: [{ level2: "electricity", label: "Electricity", counts: COUNTS, lines: [line("s2|purchased_energy|electricity|modesto", "purchased_energy", "electricity", "Electricity", [doc("DOC-BLOCKED", "scan_0417.pdf")])] }] },
          ],
        },
      ],
    },
  },
  facilities: [],
  lines: [],
  set_aside: [],
};
const SOURCES: RequestSources = {
  tree: TREE,
  methodologyGroups: [
    { group: "boundary", label: "Organizational boundary" },
    { group: "exclusions", label: "Exclusions" },
  ],
};

const ask = (over: Partial<Ask> & { id: string }): Ask => ({ ...seedAsks[1], ...over, source: { ...seedAsks[1].source, ...(over.source ?? {}) } });

describe("requestTree: where each request sits", () => {
  const roots = buildGroups(SOURCES, EMPTY_LAYOUT);
  const index = indexGroups(roots);

  it("mirrors each screen, with a General folder under every emission category", () => {
    expect(roots.documents.map((n) => n.label)).toEqual(["Summary documents and workbook", "Unassigned", "Scope 1", "Scope 2"]);
    const stationary = index.get("doc:cat:s1:stationary")!;
    expect(stationary.children.map((n) => n.label)).toEqual(["Natural gas", "General"]);
    expect(index.get("doc:cat:s1:mobile")!.children.map((n) => n.label)).toEqual(["General"]);
    expect(roots.methodology.map((n) => n.label)).toEqual(["Unassigned", "Organizational boundary", "Exclusions"]);
    expect(roots.verification.map((n) => n.label)).toEqual(["Unassigned", "Scope 1", "Scope 2, location-based", "Scope 2, market-based", "Biogenic CO₂"]);
    expect(index.get("ver:cat:scope1:stationary")!.children.map((n) => n.label)).toEqual(["Natural gas · Kent Cannery", "General"]);
  });

  it("places a request by its document, a data point by its box, and the rest in Unassigned", () => {
    const asks = [
      ask({ id: "a", source: { ...seedAsks[1].source, documentId: "DOC-PARTIAL" } }),
      ask({ id: "b", source: { ...seedAsks[1].source, documentId: "DOC-SUM" } }),
      ask({ id: "c", source: { ...seedAsks[1].source, documentId: "DOC-UN" } }),
      ask({ id: "d", source: { ...seedAsks[1].source, documentId: "DOC-GONE" } }),
      ask({ id: "e", source: { origin: "data_point", fieldKey: "scope2_market_total", itemLabel: "scope2_market_total", facilityName: null, period: null, documentId: null } }),
      ask({ id: "f", source: { origin: "expected_item", itemLabel: "General request", facilityName: null, period: null, documentId: null } }),
    ];
    const placed = placeAsks(asks, SOURCES, EMPTY_LAYOUT, index);
    expect(Object.fromEntries(placed)).toEqual({
      a: "doc:fuel:s1:stationary:natural-gas",
      b: "doc:summary",
      c: "doc:unassigned",
      d: "doc:unassigned",
      e: "ver:box:scope2_market",
      f: "doc:unassigned",
    });
  });

  it("takes a move over the request's own home, unless that folder is gone", () => {
    const asks = [ask({ id: "a", source: { ...seedAsks[1].source, documentId: "DOC-PARTIAL" } })];
    const moved = placeAsks(asks, SOURCES, { categories: [], moves: { a: "mr:section:exclusions" } }, index);
    expect(moved.get("a")).toBe("mr:section:exclusions");
    const gone = placeAsks(asks, SOURCES, { categories: [], moves: { a: "user:deleted" } }, index);
    expect(gone.get("a")).toBe("doc:fuel:s1:stationary:natural-gas");
  });

  it("deleting a category sends its requests back home, with its sub-categories; only one with no home goes to Unassigned", () => {
    const layout: RequestLayout = {
      categories: [
        { id: "meters", tab: "documents", parent: "doc:fuel:s1:stationary:natural-gas", name: "Meter questions" },
        { id: "inner", tab: "documents", parent: "user:meters", name: "Inner" },
        { id: "cfo", tab: "methodology", parent: null, name: "Questions for CFO" },
      ],
      moves: { a: "user:inner", b: "user:cfo", c: "user:cfo", d: "doc:summary" },
    };
    const asks = [
      ask({ id: "a", source: { ...seedAsks[1].source, documentId: "DOC-PARTIAL" } }),
      ask({ id: "b", source: { ...seedAsks[1].source, documentId: "DOC-BLOCKED" } }),
      ask({ id: "c", source: { origin: "expected_item", itemLabel: "General request", facilityName: null, period: null, documentId: null } }),
      ask({ id: "d", source: { ...seedAsks[1].source, documentId: "DOC-PARTIAL" } }),
    ];
    const afterMeters = deleteUserCategory(layout, "meters", asks);
    expect(afterMeters.categories.map((c) => c.id)).toEqual(["cfo"]);
    expect(afterMeters.moves).toEqual({ b: "user:cfo", c: "user:cfo", d: "doc:summary" });
    const index = indexGroups(buildGroups(SOURCES, afterMeters));
    expect(placeAsks(asks, SOURCES, afterMeters, index).get("a")).toBe("doc:fuel:s1:stationary:natural-gas");

    // Its own document's folder for one, the category's sub-tab Unassigned for the one with no home.
    const afterCfo = deleteUserCategory(layout, "cfo", asks);
    expect(afterCfo.moves).toEqual({ a: "user:inner", c: "mr:unassigned", d: "doc:summary" });
    const placed = placeAsks(asks, SOURCES, afterCfo, indexGroups(buildGroups(SOURCES, afterCfo)));
    expect(placed.get("b")).toBe("doc:fuel:s2:purchased_energy:electricity");
    expect(placed.get("c")).toBe("mr:unassigned");
  });

  it("uses Requests' words for today's states and leaves withdrawn requests out", () => {
    expect(askStatus({ ...seedAsks[1], state: "not_yet_sent" })).toBe("not_yet_sent");
    expect(askStatus({ ...seedAsks[1], state: "requested" })).toBe("awaiting_client");
    expect(askStatus({ ...seedAsks[1], state: "resolved" })).toBe("closed");
    expect(askStatus({ ...seedAsks[1], state: "withdrawn" })).toBeNull();
  });
});

/** Requests with its own layout state, as the app keeps it. */
function setup(asks: Ask[] = seedAsks, onSaveAsk = vi.fn()) {
  const layouts: RequestLayout[] = [];
  function Page() {
    const [layout, setLayout] = useState<RequestLayout>(EMPTY_LAYOUT);
    return (
      <EvidenceRequests
        engagement={engagementConfig}
        asks={asks}
        coverage={{ rules: [] }}
        sources={SOURCES}
        layout={layout}
        onLayoutChange={(next) => {
          layouts.push(next);
          setLayout(next);
        }}
        onSaveAsk={onSaveAsk}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onRaiseFollowUp={vi.fn()}
        onOpenSource={vi.fn()}
      />
    );
  }
  render(<Page />);
  return { last: () => layouts[layouts.length - 1] };
}

const requestRows = () => [...document.querySelectorAll("tr.s1-req-row")] as HTMLElement[];
const folderRow = (label: string) =>
  [...document.querySelectorAll("tr.s1-reqtree-group")].find((r) => r.querySelector(".s1-reqtree-name")?.textContent === label) as HTMLElement;
const menuItem = (opener: string, item: string) => {
  fireEvent.click(screen.getByRole("button", { name: opener }));
  fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: item }));
};

describe("Requests page", () => {
  it("has the header, three sub-tabs with open counts, the filters and Claire's columns", () => {
    setup();
    expect(screen.getByRole("heading", { level: 1, name: "Requests" })).toBeInTheDocument();
    expect(screen.getByText("Every request and reply for this engagement, for your team and the client, in one place.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New category" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New request" })).toBeInTheDocument();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual([
      "Supporting documents2 open",
      "Methodology review0 open",
      "Verification0 open",
    ]);
    expect(within(screen.getByRole("group", { name: "Show requests" })).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "All",
      "1awaiting client",
      "0awaiting your review",
      "0closed",
    ]);
    expect(screen.getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Move", "Request", "Status", "Replies", "Last activity", "Actions"]);
    expect(screen.getByText("Drag a request by its handle to move it. Use ⋯ on a category to rename, add a sub-category or delete it.")).toBeInTheDocument();
  });

  it("lists every request once, in its document's folder, with its status and sub-line", () => {
    setup();
    expect(requestRows()).toHaveLength(2);
    const kent = requestRows().find((r) => r.textContent?.includes("kent_gas_sep_2025.pdf"))!;
    expect(kent).toHaveTextContent("Raised on kent_gas_sep_2025.pdf · M. Osei · Sep 15, 2025");
    expect(kent.querySelector(".s1-req-state__label")).toHaveTextContent("Not yet sent");
    // The row sits after its fuel folder, Natural gas, under Stationary combustion.
    const rows = [...document.querySelectorAll(".s1-reqtree tbody tr")];
    expect(rows.indexOf(kent)).toBeGreaterThan(rows.indexOf(folderRow("Natural gas")));
    expect(folderRow("Stationary combustion")).toHaveTextContent("· 1 open");
    const scan = requestRows().find((r) => r.textContent?.includes("scan_0417.pdf"))!;
    expect(scan.querySelector(".s1-req-state__label")).toHaveTextContent("Awaiting client");
    expect(rows.indexOf(scan)).toBeGreaterThan(rows.indexOf(folderRow("Electricity")));
  });

  it("narrows the rows with a filter and with search", () => {
    setup();
    fireEvent.click(within(screen.getByRole("group", { name: "Show requests" })).getByRole("button", { name: /awaiting client/ }));
    expect(requestRows().map((r) => r.textContent)).toEqual([expect.stringContaining("scan_0417.pdf")]);
    expect(folderRow("Stationary combustion")).toBeUndefined();
    fireEvent.click(within(screen.getByRole("group", { name: "Show requests" })).getByRole("button", { name: "All" }));
    fireEvent.change(screen.getByLabelText("Search requests"), { target: { value: "kent_gas" } });
    expect(requestRows()).toHaveLength(1);
    fireEvent.change(screen.getByLabelText("Search requests"), { target: { value: "nothing like this" } });
    expect(screen.getByText("No requests match.")).toBeInTheDocument();
  });

  it("creates a category, adds a sub-category, renames it inline and deletes it after confirming", () => {
    const { last } = setup();
    fireEvent.click(screen.getByRole("button", { name: "New category" }));
    const dialog = screen.getByRole("dialog", { name: "New category" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Name" }), { target: { value: "Questions for CFO" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create category" }));
    expect(folderRow("Questions for CFO")).toHaveTextContent("Your category· 0 open · 0 closed");
    expect(within(folderRow("Questions for CFO")).getByRole("button", { name: "Questions for CFO" })).toHaveAttribute("aria-expanded", "false");

    menuItem("Actions for Questions for CFO", "Add sub-category");
    const sub = screen.getByRole("dialog", { name: "New category" });
    fireEvent.change(within(sub).getByRole("textbox", { name: "Name" }), { target: { value: "Board pack" } });
    fireEvent.click(within(sub).getByRole("button", { name: "Create category" }));
    expect(last().categories.map((c) => [c.name, c.parent])).toEqual([
      ["Questions for CFO", null],
      ["Board pack", `user:${last().categories[0].id}`],
    ]);

    menuItem("Actions for Questions for CFO", "Rename");
    const input = screen.getByRole("textbox", { name: "Category name" });
    fireEvent.change(input, { target: { value: "Questions for the CFO" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(folderRow("Questions for the CFO")).toBeDefined();

    menuItem("Actions for Questions for the CFO", "Delete");
    const confirm = screen.getByRole("dialog", { name: "Delete Questions for the CFO?" });
    expect(confirm).toHaveTextContent("It has no requests. Its sub-categories are deleted too.");
    fireEvent.click(within(confirm).getByRole("button", { name: "Delete category" }));
    expect(last().categories).toEqual([]);
  });

  it("built-in folders only take sub-categories; Unassigned and General take nothing", () => {
    setup();
    fireEvent.click(screen.getByRole("button", { name: "Actions for Natural gas" }));
    expect(within(screen.getByRole("menu")).getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Add sub-category"]);
    expect(within(folderRow("Unassigned")).queryByRole("button", { name: /^Actions for/ })).toBeNull();
  });

  it("moves a request with Move to…, and with drag and drop onto a folder", () => {
    const { last } = setup();
    menuItem("Actions for kent_gas_sep_2025.pdf", "Move to…");
    const dialog = screen.getByRole("dialog", { name: "Move request" });
    fireEvent.click(within(dialog).getByRole("button", { name: /Move to/ }));
    fireEvent.click(screen.getByRole("option", { name: "Methodology review › Exclusions" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    expect(last().moves).toEqual({ "ASK-SEED-2": "mr:section:exclusions" });
    expect(screen.getAllByRole("tab")[1]).toHaveTextContent("Methodology review1 open");

    // Drag the other request onto Mobile combustion's General folder.
    fireEvent.click(within(folderRow("Mobile combustion")).getByRole("button", { name: "Mobile combustion" }));
    const handle = requestRows()[0].querySelector(".s1-reqtree-handle [draggable]")!;
    const data = new Map<string, string>();
    const dataTransfer = { setData: (k: string, v: string) => data.set(k, v), getData: (k: string) => data.get(k) ?? "", effectAllowed: "", dropEffect: "" };
    fireEvent(handle, Object.assign(createEvent.dragStart(handle), { dataTransfer }));
    const target = folderRow("Mobile combustion").nextElementSibling as HTMLElement;
    expect(target).toHaveTextContent(/^General$/);
    fireEvent(target, Object.assign(createEvent.dragOver(target), { dataTransfer }));
    expect(target).toHaveClass("is-drop");
    fireEvent(target, Object.assign(createEvent.drop(target), { dataTransfer }));
    expect(last().moves["ASK-SEED-1"]).toBe("doc:general:s1:mobile");
  });

  it("opens New request on the sub-tab it is on, in that sub-tab's Unassigned folder by default", () => {
    const saved: Ask = { ...seedAsks[1], id: "ASK-NEW", source: { origin: "expected_item", itemLabel: "Confirm the boundary.", facilityName: null, period: null } };
    const { last } = setup(seedAsks, vi.fn(() => saved));
    fireEvent.click(screen.getByRole("tab", { name: /Methodology review/ }));
    fireEvent.click(screen.getByRole("button", { name: "New request" }));
    const dialog = screen.getByRole("dialog", { name: "New request" });
    expect(within(dialog).getByRole("radio", { name: "Methodology review" })).toBeChecked();
    fireEvent.change(within(dialog).getByRole("textbox", { name: "What is needed" }), { target: { value: "Confirm the boundary." } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add request" }));
    expect(last().moves).toEqual({ "ASK-NEW": "mr:unassigned" });
  });
});

describe("sidebar: Requests in the bottom group", () => {
  const footer = () => document.querySelector(".s1-side__footer") as HTMLElement;

  it("comes first in the bottom group, and out of WORKFLOW", () => {
    render(
      <S1Chrome engagement={engagementConfig} onOpenActivity={vi.fn()} onOpenGlossary={vi.fn()}>
        <div />
      </S1Chrome>
    );
    expect(within(footer()).getAllByRole("button").map((b) => b.textContent)).toEqual(["Requests", "Activity log", "Glossary"]);
    expect(within(screen.getByRole("navigation", { name: "Primary" })).queryByRole("button", { name: "Requests" })).toBeNull();
  });

  it("shows how many requests await review, and nothing at 0", () => {
    const { rerender } = render(
      <S1Chrome engagement={engagementConfig} navCounts={{ requests: 0 }}>
        <div />
      </S1Chrome>
    );
    expect(within(footer()).getByRole("button", { name: "Requests" })).toHaveTextContent(/^Requests$/);
    rerender(
      <S1Chrome engagement={engagementConfig} navCounts={{ requests: 2 }}>
        <div />
      </S1Chrome>
    );
    expect(within(footer()).getByLabelText("2 awaiting your review")).toHaveTextContent("2");
  });
});
