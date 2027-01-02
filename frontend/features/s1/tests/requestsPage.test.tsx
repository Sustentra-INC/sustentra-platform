/* @vitest-environment jsdom */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, cleanup, createEvent, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { ApiError } from "../../../lib/api";
import { awaitingReviewCount, requestTreeView, type TreeNode } from "../api/requestTree";
import { EvidenceRequests } from "../components/EvidenceRequests";
import { S1Chrome } from "../components/S1Chrome";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import { messageWords, requestSubject, requestWords } from "../requests/requestText";
import type { Ask } from "../types/requests";
import { demoTreeApi } from "./demoRequestTree";

const ask = (over: Partial<Ask> & { id: string }): Ask => ({ ...seedAsks[1], ...over, source: { ...seedAsks[1].source, ...(over.source ?? {}) } });
const keys = (nodes: TreeNode[]): string[] => nodes.flatMap((n) => [n.key, ...keys(n.children)]);

beforeEach(() => demoTreeApi(() => ({ asks: [] })).reset());

describe("the Requests tree from the demo backend, in the contract's shape (S-05)", () => {
  it("has the server's keys and labels on every sub-tab, never one built by the page", async () => {
    const { api } = demoTreeApi(() => ({ asks: seedAsks }));
    const docs = await api.load("documents");
    expect(docs.uncategorised).toMatchObject({ key: "root:documents", label: "", kind: "system" });
    const all = keys(docs.nodes);
    expect(all).toEqual(expect.arrayContaining(["block:summary", "scope:s1", "stationary", "stationary:natural-gas", "stationary:general", "scope:s2", "purchased_energy", "block:unassigned", "supporting:unassigned"]));
    expect(all.every((k) => /^(block:(summary|unassigned)|supporting:unassigned|scope:[a-z0-9]+|[a-z_]+|[a-z_]+:[a-z0-9-]+|[a-z_]+:general)$/.test(k))).toBe(true);
    const meth = await api.load("methodology");
    expect(meth.uncategorised.key).toBe("root:methodology");
    expect(keys(meth.nodes).every((k) => k.startsWith("methodology:"))).toBe(true);
    const ver = await api.load("verification");
    expect(keys(ver.nodes)).toEqual(expect.arrayContaining(["verification:scope:s1", "verification:stationary"]));
    // The demo's locked category carries `locked` on both trees.
    expect(docs.nodes.flatMap((n) => n.children).find((n) => n.key === "process")?.locked).toBe(true);
    expect(ver.nodes.flatMap((n) => n.children).find((n) => n.key === "verification:process")?.locked).toBe(true);
  });

  it("files each request on one node, with its status, counts and the strip's tabCounts", async () => {
    // The demo backend's seeded client reply (with its PDF) is on ASK-SEED-1.
    const { api } = demoTreeApi(() => ({ asks: seedAsks }));
    const docs = await api.load("documents");
    const view = requestTreeView({ documents: docs });
    expect(view.placement.get("ASK-SEED-2")).toBe("stationary:natural-gas");
    expect(view.placement.get("ASK-SEED-1")).toBe("purchased_energy:electricity");
    expect(view.requests.get("ASK-SEED-2")).toMatchObject({ status: "draft", fileName: "kent_gas_sep_2025.pdf", replyCount: 0 });
    // The seeded client reply with a file: awaiting your review, with a new file.
    expect(view.requests.get("ASK-SEED-1")).toMatchObject({ status: "awaiting_review", replyCount: 1, fileCount: 1, hasNewClientFile: true });
    expect(docs.statusCounts).toEqual({ all: 2, draft: 1, awaiting_client: 0, awaiting_review: 1, closed: 0, withdrawn: 0 });
    expect(docs.tabCounts?.methodology?.openCount).toBe(0);
    expect(awaitingReviewCount(docs)).toBe(1);
    const stationary = docs.nodes.flatMap((n) => n.children).find((n) => n.key === "stationary")!;
    expect(stationary).toMatchObject({ openCount: 1, closedCount: 0 });
  });

  it("a withdrawn request has its own status, as the server counts it", async () => {
    const { api } = demoTreeApi(() => ({ asks: [ask({ id: "W", state: "withdrawn" })] }));
    const docs = await api.load("documents");
    expect(requestTreeView({ documents: docs }).requests.get("W")?.status).toBe("withdrawn");
  });

  it("answers categories and moves with the contract's codes", async () => {
    const { api } = demoTreeApi(() => ({ asks: seedAsks }));
    const refused = (p: Promise<unknown>, status: number, code: string) => expect(p).rejects.toMatchObject({ status, detail: code });
    const { category } = (await api.createCategory("documents", null, "Utility bills")) as { category: { key: string; depth: number } };
    expect(category.key).toMatch(/^cat-[0-9a-f]{12}$/);
    expect(category.depth).toBe(1);
    await refused(api.createCategory("documents", null, "utility BILLS"), 409, "category_exists");
    const { category: sub } = (await api.createCategory("documents", category.key, "Electricity")) as { category: { key: string; depth: number } };
    expect(sub.depth).toBe(2);
    await refused(api.createCategory("documents", sub.key, "Too deep"), 422, "category_too_deep");
    await refused(api.createCategory("documents", null, "  "), 422, "label_required");
    await refused(api.createCategory("methodology", "stationary", "Wrong tab"), 422, "parent_tab_mismatch");
    await refused(api.renameCategory("stationary", "Mine"), 409, "system_category");
    await refused(api.move("ASK-SEED-2", "doc:unassigned"), 422, "invalid_category");

    await api.move("ASK-SEED-2", sub.key);
    const answer = await api.deleteCategory(category.key);
    expect(answer).toEqual({ deleted: [category.key, sub.key], movedRequests: 1, movedTo: "supporting:unassigned", message: "1 request was moved to Unassigned supporting evidence." });
    const docs = await api.load("documents");
    expect(docs.nodes.find((n) => n.key === "supporting:unassigned")?.requests.map((r) => r.id)).toEqual(["ASK-SEED-2"]);
    await refused(api.deleteCategory(category.key), 404, "category_not_found");
    await refused(api.load("nope" as never), 422, "invalid_tab");
  });
});

/** Requests over the demo backend's tree, with its own asks, as the app holds them. */
function setup(asks: Ask[] = seedAsks, onSaveAsk = vi.fn()) {
  const tree = demoTreeApi(() => ({ asks: current }));
  let current = asks;
  function Page() {
    const [list, setList] = useState(asks);
    current = list;
    return (
      <EvidenceRequests
        treeApi={tree.api}
        engagement={engagementConfig}
        asks={list}
        coverage={{ rules: [] }}
        onSaveAsk={(draft) => {
          const saved = onSaveAsk(draft);
          if (saved) setList((cur) => [...cur, saved]);
          return saved;
        }}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onReopen={vi.fn()}
        onOpenSource={vi.fn()}
      />
    );
  }
  render(<Page />);
  return tree;
}

const requestRows = () => [...document.querySelectorAll("tr.s1-req-row")] as HTMLElement[];
const folderRow = (label: string) =>
  [...document.querySelectorAll("tr.s1-reqtree-group")].find((r) => r.querySelector(".s1-reqtree-name")?.textContent === label) as HTMLElement;
const menuItem = (opener: string, item: string) => {
  fireEvent.click(screen.getByRole("button", { name: opener }));
  fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: item }));
};
/** Each change re-reads the three sub-tabs through the demo backend's latency. */
const SOON = { timeout: 5000 };
const loaded = () => waitFor(() => expect(requestRows().length).toBeGreaterThan(0), SOON);

describe("Requests page", () => {
  it("has the header, three sub-tabs without counts, the five filters with counts and Claire's columns", async () => {
    setup();
    await loaded();
    expect(screen.getByRole("heading", { level: 1, name: "Requests" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New category" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New request" })).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Supporting documents", "Methodology review", "Verification"])
    , SOON);
    expect(within(screen.getByRole("group", { name: "Show requests" })).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "All 2",
      "Draft 1",
      "Sent 0",
      "Response received 1",
      "Closed 0",
      "Withdrawn 0",
    ]);
    expect(screen.queryByLabelText("Search requests")).toBeNull();
    expect(screen.getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Move", "Request", "Sent to", "Status", "Dates", "Last activity", "Actions"]);
  });

  it("every row of the list has the header's number of columns: one more would squeeze the Request column", async () => {
    setup();
    await loaded();
    const columns = screen.getAllByRole("columnheader").length;
    const rows = [...document.querySelectorAll<HTMLTableRowElement>(".s1-reqtree tbody tr")];
    expect(rows.some((r) => r.classList.contains("s1-reqtree-heading"))).toBe(true);
    for (const r of rows) expect([...r.cells].reduce((n, c) => n + c.colSpan, 0)).toBe(columns);
  });

  it("Escape in the category list closes the list and keeps the New request window; a second one closes the window", async () => {
    setup();
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "New request" }));
    const dialog = await screen.findByRole("dialog", { name: "New request" });
    fireEvent.click(within(dialog).getByText("Category").parentElement!.querySelector("button")!);
    await screen.findByRole("listbox");
    fireEvent.keyDown(screen.getByPlaceholderText("Search…"), { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
    expect(screen.getByRole("dialog", { name: "New request" })).toBeInTheDocument();
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "New request" })).toBeNull());
  });

  it("lists every request once, on the server's node, with its status and sub-line", async () => {
    setup();
    await loaded();
    expect(requestRows()).toHaveLength(2);
    const kent = requestRows().find((r) => r.querySelector('[data-thread-for="ASK-SEED-2"]'))!;
    // The description only: no document or facility line under it.
    expect(kent.querySelector(".s1-req-meta")).toBeNull();
    expect(kent.querySelector(".s1-req-last__by")).toHaveTextContent("Raised by M. Osei");
    expect(kent.querySelector(".s1-req-state__label")).toHaveTextContent("Draft");
    const rows = [...document.querySelectorAll(".s1-reqtree tbody tr")];
    expect(rows.indexOf(kent)).toBeGreaterThan(rows.indexOf(folderRow("Natural gas")));
    expect(folderRow("Stationary combustion")).not.toHaveTextContent("open");
    const groups = [...document.querySelectorAll("tr.s1-reqtree-group .s1-reqtree-name")].map((n) => n.textContent);
    // The Supporting documents tab's order: the supporting folder closes the evidence, the unidentified documents follow.
    expect(groups[0]).toBe("Summary documents and workbook");
    expect(groups.slice(-2)).toEqual(["Unassigned supporting evidence", "Unassigned documents"]);
    expect(groups).not.toContain("Uncategorised");
  });

  it("opens a request's thread at the request's own level, so it sits under it (PRO-168)", async () => {
    setup();
    await loaded();
    const row = requestRows()[0];
    fireEvent.click(row.querySelector<HTMLElement>("[data-thread-for]")!);
    const thread = document.querySelector<HTMLElement>("tr.s1-reqthread-row")!;
    expect(thread).toHaveClass("s1-reqtree-under");
    const depth = row.querySelector<HTMLElement>(".s1-reqtree-label")!.style.getPropertyValue("--reqtree-depth");
    expect(depth).not.toBe("");
    expect(thread.style.getPropertyValue("--reqtree-depth")).toBe(depth);
  });

  describe("a request row says each fact once", () => {
    const JOINED = "NPL_Fresno_Gas_2025-01.pdf · FRESNO PLANT · General · Fresno Plant · Jan 2025: I dont htink its filled right";
    const joined = () =>
      ask({
        id: "ASK-JOINED",
        whatIsNeeded: JOINED,
        source: { ...seedAsks[1].source, documentId: "DOC-NPL", itemLabel: "NPL_Fresno_Gas_2025-01.pdf", facilityName: "Fresno Plant", period: "Jan 2025" },
        raisedByName: "Thanishque Harshaa",
        raisedAt: "2025-11-19T21:00:00Z",
        history: [{ kind: "raised", actorName: "Thanishque Harshaa", actorLogin: "tharshaa", at: "2025-11-19T21:00:00Z" }],
      });
    const row = () => requestRows().find((r) => r.querySelector('[data-thread-for="ASK-JOINED"]'))!;

    it("shows the person's words alone, with no document or facility line", async () => {
      setup([...seedAsks, joined()]);
      await loaded();
      const title = row().querySelector<HTMLElement>("[data-thread-for]")!;
      expect(title.textContent).toBe("I dont htink its filled right");
      // The whole saved text stays one hover away.
      expect(title.getAttribute("title")).toBe(JOINED);
      expect(row().querySelector(".s1-req-meta")).toBeNull();
    });

    it("keeps the title to one line, with the rest on hover", async () => {
      setup([...seedAsks, joined()]);
      await loaded();
      const title = row().querySelector<HTMLElement>("[data-thread-for]")!;
      expect(title.closest(".s1-reqtree-request")!.firstElementChild).toBe(title);
      // The one-line rule is the stylesheet's (nowrap with an ellipsis).
      const css = readFileSync(resolve(__dirname, "../styles/s1-workpaper.css"), "utf8");
      const rule = /\.s1-reqtree-request > \.s1-reqtree-title \{([^}]*)\}/.exec(css)?.[1] ?? "";
      expect(rule).toContain("white-space: nowrap");
      expect(rule).toContain("text-overflow: ellipsis");
    });

    it("names the document, facility and who raised it once each, and the status column is the chip alone", async () => {
      setup([...seedAsks, joined()]);
      await loaded();
      const text = row().textContent ?? "";
      const count = (needle: string) => text.split(needle).length - 1;
      // The document and facility are not written under the description.
      expect(count("Fresno Plant")).toBe(0);
      expect(count("FRESNO PLANT")).toBe(0);
      expect(count("Raised by")).toBe(1);
      expect(count("Thanishque Harshaa")).toBe(1);
      expect(count("General")).toBe(0);
      // Who and when sit in Last activity; Status holds the chip alone.
      const cells = row().querySelectorAll("td");
      const status = [...cells].find((c) => c.querySelector(".s1-req-state__label"))!;
      expect(status.textContent).toBe("Draft");
      expect(row().querySelector(".s1-reqtree-c-last")!.textContent).toContain("Raised by Thanishque Harshaa");
    });

    it("shows the raised date once, only when it is not the day already shown as the last activity", async () => {
      setup();
      await loaded();
      const by = (id: string) => requestRows().find((r) => r.querySelector(`[data-thread-for="${id}"]`))!.querySelector(".s1-req-last__by")!.textContent;
      // Raised Sep 14, last activity Sep 16: the raised date is named.
      expect(by("ASK-SEED-1")).toBe("Raised by M. Osei · Sep 14, 2025");
      // Raised and last active on the same day: no second date.
      expect(by("ASK-SEED-2")).toBe("Raised by M. Osei");
    });

    it("splits only text that has the lead-in, and shows other text whole", () => {
      const DOC = ["NPL_Fresno_Gas_2025-01.pdf"];
      expect(requestWords(JOINED, DOC)).toBe("I dont htink its filled right");
      expect(requestWords("Please send the March bill", DOC)).toBe("Please send the March bill");
      expect(requestWords("Note: please send it", DOC)).toBe("Note: please send it");
      expect(requestWords("NPL_Fresno_Gas_2025-01.pdf · Plant · Jan 2025: ", DOC)).toBe("NPL_Fresno_Gas_2025-01.pdf · Plant · Jan 2025: ");
      expect(requestWords(": nothing before", DOC)).toBe(": nothing before");
      // A " · " the person typed is theirs: only the row's own document starts a lead-in.
      expect(requestWords("Gas · electricity: send both March bills", DOC)).toBe("Gas · electricity: send both March bills");
      expect(requestWords("Plant A: Fresno · Gas: send it", DOC)).toBe("Plant A: Fresno · Gas: send it");
      expect(requestWords(JOINED, [null, "Other.pdf"])).toBe(JOINED);
    });

    it("sends the person's words to the client: a saved lead-in goes, a colon of their own stays", () => {
      const from = (whatIsNeeded: string, source: object = {}) => messageWords({ ...joined(), whatIsNeeded, source: { ...joined().source, origin: "review_value", itemLabel: "Electricity · bill.pdf", ...source } });
      expect(from("bill.pdf · 12 kWh · Plant · Jan 2025: please send: the March bill")).toBe("please send: the March bill");
      expect(from("Please send: the March bill")).toBe("Please send: the March bill");
      expect(from("Plant · Gas · FY 2025: the June bill", { origin: "calculation_line", itemLabel: "Plant · Gas" })).toBe("the June bill");
      expect(from("Organizational boundary: please confirm", { origin: "methodology_row" })).toBe("Organizational boundary: please confirm");
    });

    it("lists the subject without repeating a part", () => {
      const a = joined();
      expect(requestSubject(a, "NPL_Fresno_Gas_2025-01.pdf")).toEqual(["NPL_Fresno_Gas_2025-01.pdf", "Fresno Plant", "Jan 2025"]);
      expect(requestSubject({ ...a, source: { ...a.source, facilityName: "FRESNO PLANT", itemLabel: "Fresno Plant" } }, "Fresno Plant")).toEqual(["Fresno Plant", "Jan 2025"]);
      expect(requestSubject({ ...a, source: { ...a.source, origin: "requests_tab", facilityName: null, period: null } }, null)).toEqual(["Added from Requests"]);
    });

    it("names the line of a request raised from the data point review, its facility once", () => {
      const source = { ...joined().source, origin: "calculation_line" as const, documentId: null, lineKey: "l1", itemLabel: "Fresno Plant · Natural gas", facilityName: "Fresno Plant", period: "FY 2025" };
      expect(requestSubject({ ...joined(), source }, null)).toEqual(["Fresno Plant · Natural gas", "FY 2025"]);
      expect(requestSubject({ ...joined(), source: { ...source, itemLabel: "Boiler gas" } }, null)).toEqual(["Boiler gas", "Fresno Plant", "FY 2025"]);
      expect(requestWords("Fresno Plant · Natural gas · FY 2025: the June bill", [null, source.itemLabel])).toBe("the June bill");
    });
  });

  it("shows a withdrawn request as Withdrawn, crossed out, with its date", async () => {
    const withdrawn = ask({
      id: "ASK-W",
      state: "withdrawn",
      whatIsNeeded: "Old ask",
      source: { ...seedAsks[1].source, documentId: "DOC-PARTIAL" },
      history: [{ kind: "withdrawn", actorName: "M. Osei", actorLogin: "mosei", at: "2025-09-20T12:00:00Z" }],
    });
    setup([...seedAsks, withdrawn]);
    await loaded();
    const old = requestRows().find((r) => r.textContent?.includes("Old ask"))!;
    expect(old.querySelector(".s1-req-state__label")).toHaveTextContent("Withdrawn");
    expect(old).toHaveClass("s1-req-row--withdrawn");
    expect(old).toHaveTextContent("Withdrawn Sep 20, 2025");
  });

  it("narrows the rows with a status filter", async () => {
    setup();
    await loaded();
    const filters = within(screen.getByRole("group", { name: "Show requests" }));
    fireEvent.click(filters.getByRole("button", { name: "Response received 1" }));
    expect(requestRows().map((r) => r.querySelector("[data-thread-for]")?.getAttribute("data-thread-for"))).toEqual(["ASK-SEED-1"]);
    fireEvent.click(filters.getByRole("button", { name: "All 2" }));
    expect(requestRows()).toHaveLength(2);
  });

  it("creates a category and a sub-category, renames and deletes it through the routes, and says what the server said", async () => {
    const tree = setup();
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "New category" }));
    const dialog = screen.getByRole("dialog", { name: "New category" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Name" }), { target: { value: "Questions for CFO" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create category" }));
    await waitFor(() => expect(folderRow("Questions for CFO")).toHaveTextContent("Your category"), SOON);
    expect(tree.calls.find((c) => c.path.endsWith("/request-categories"))?.body).toEqual({ tab: "documents", parentKey: null, label: "Questions for CFO" });

    menuItem("Actions for Questions for CFO", "Add sub-category");
    const sub = screen.getByRole("dialog", { name: "New category" });
    fireEvent.change(within(sub).getByRole("textbox", { name: "Name" }), { target: { value: "Board pack" } });
    fireEvent.click(within(sub).getByRole("button", { name: "Create category" }));
    await waitFor(() => expect(folderRow("Board pack")).toBeDefined(), SOON);
    // A second-level category takes no further sub-category.
    fireEvent.click(screen.getByRole("button", { name: "Actions for Board pack" }));
    expect(within(screen.getByRole("menu")).getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Rename", "Delete"]);
    fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });

    menuItem("Actions for Questions for CFO", "Rename");
    const input = screen.getByRole("textbox", { name: "Category name" });
    fireEvent.change(input, { target: { value: "Questions for the CFO" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(folderRow("Questions for the CFO")).toBeDefined(), SOON);

    // Move a request into it, then delete it: its request goes where the server says, with its message.
    menuItem("Actions for kent_gas_sep_2025.pdf", "Move to…");
    const move = screen.getByRole("dialog", { name: "Move request" });
    fireEvent.click(within(move).getByRole("button", { name: /Move to/ }));
    fireEvent.click(screen.getByRole("option", { name: "Supporting documents › Questions for the CFO › Board pack" }));
    fireEvent.click(within(move).getByRole("button", { name: "Move" }));
    await waitFor(() => expect(tree.calls.some((c) => c.path.endsWith("/requests/ASK-SEED-2/category"))).toBe(true), SOON);
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Move request" })).toBeNull(), SOON);
    await waitFor(() => {
      const rows = [...document.querySelectorAll(".s1-reqtree tbody tr")];
      const kent = requestRows().find((r) => r.querySelector('[data-thread-for="ASK-SEED-2"]'))!;
      expect(rows.indexOf(kent)).toBeGreaterThan(rows.indexOf(folderRow("Board pack")));
    }, SOON);
    menuItem("Actions for Questions for the CFO", "Delete");
    const confirm = screen.getByRole("dialog", { name: "Delete Questions for the CFO?" });
    expect(confirm).toHaveTextContent("Its request moves to Unassigned supporting evidence. Its sub-categories are deleted too.");
    fireEvent.click(within(confirm).getByRole("button", { name: "Delete category" }));
    expect(await screen.findByText("1 request was moved to Unassigned supporting evidence.", {}, SOON)).toBeInTheDocument();
    await waitFor(() => expect(folderRow("Questions for the CFO")).toBeUndefined(), SOON);
    // Many round trips, each through the demo backend's latency.
  }, 20_000);

  it("built-in folders take sub-categories but can't be renamed; Unassigned, General and a locked category take nothing", async () => {
    setup();
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "Actions for Natural gas" }));
    expect(within(screen.getByRole("menu")).getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Add sub-category"]);
    fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
    expect(within(folderRow("Unassigned supporting evidence")).queryByRole("button", { name: /^Actions for/ })).toBeNull();
    const locked = folderRow("Process emissions");
    expect(locked).toHaveTextContent("Not in scope for this engagement");
    expect(within(locked).queryByRole("button", { name: /^Actions for/ })).toBeNull();
  });

  it("moves a request by drag and drop onto a folder through the move route", async () => {
    const tree = setup();
    await loaded();
    fireEvent.click(within(folderRow("Mobile combustion")).getByRole("button", { name: "Mobile combustion" }));
    const handle = requestRows().find((r) => r.querySelector('[data-thread-for="ASK-SEED-2"]'))!.querySelector(".s1-reqtree-handle [draggable]")!;
    const data = new Map<string, string>();
    const dataTransfer = { setData: (k: string, v: string) => data.set(k, v), getData: (k: string) => data.get(k) ?? "", effectAllowed: "", dropEffect: "" };
    fireEvent(handle, Object.assign(createEvent.dragStart(handle), { dataTransfer }));
    const target = folderRow("Mobile combustion");
    fireEvent(target, Object.assign(createEvent.dragOver(target), { dataTransfer }));
    expect(target).toHaveClass("is-drop");
    fireEvent(target, Object.assign(createEvent.drop(target), { dataTransfer }));
    await waitFor(() => expect(tree.calls.some((c) => c.path.endsWith("/requests/ASK-SEED-2/category"))).toBe(true), SOON);
    expect(tree.calls.find((c) => c.path.endsWith("/category"))?.body).toEqual({ category: "mobile" });
  });

  it("a refused move leaves the request where it was and says why", async () => {
    const tree = setup();
    await loaded();
    tree.api.move = () => Promise.reject(new ApiError(422, "invalid_category", { detail: "invalid_category" }, null));
    menuItem("Actions for kent_gas_sep_2025.pdf", "Move to…");
    const move = screen.getByRole("dialog", { name: "Move request" });
    fireEvent.click(within(move).getByRole("button", { name: /Move to/ }));
    fireEvent.click(screen.getByRole("option", { name: "Supporting documents › Scope 1 › Mobile combustion" }));
    await act(async () => fireEvent.click(within(move).getByRole("button", { name: "Move" })));
    expect(await screen.findByText("That folder is no longer on the tree. Reload Requests and pick another.", {}, SOON)).toBeInTheDocument();
    const rows = [...document.querySelectorAll(".s1-reqtree tbody tr")];
    const kent = requestRows().find((r) => r.querySelector('[data-thread-for="ASK-SEED-2"]'))!;
    expect(rows.indexOf(kent)).toBeGreaterThan(rows.indexOf(folderRow("Natural gas")));
  });

  it("New request goes with origin requests_tab, its title as itemLabel and the picked node's key", async () => {
    const saved: Ask = { ...seedAsks[1], id: "ASK-NEW", source: { origin: "requests_tab", itemLabel: "Confirm the boundary.", facilityName: null, period: null } };
    const onSaveAsk = vi.fn(() => saved);
    setup(seedAsks, onSaveAsk);
    await loaded();
    fireEvent.click(screen.getByRole("tab", { name: /Methodology review/ }));
    await waitFor(() => expect(folderRow("Exclusions")).toBeDefined(), SOON);
    fireEvent.click(screen.getByRole("button", { name: "New request" }));
    const dialog = screen.getByRole("dialog", { name: "New request" });
    expect(within(dialog).getByRole("radio", { name: "Methodology review" })).toBeChecked();
    fireEvent.change(within(dialog).getByRole("textbox", { name: "What is needed" }), { target: { value: "Confirm the boundary." } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add request" }));
    expect(onSaveAsk).toHaveBeenCalledWith(expect.objectContaining({ origin: "requests_tab", itemLabel: "Confirm the boundary.", category: "root:methodology" }));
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

describe("Requests page when the tree can't be read", () => {
  it("says so and lists the requests the page holds, with their status and no folders", async () => {
    const tree = demoTreeApi(() => ({ asks: seedAsks }));
    // The server's route, not the demo's instant answer.
    tree.api.loadNow = undefined;
    tree.api.load = () => Promise.reject(new ApiError(500, "Server error", { detail: "Server error" }, null));
    render(
      <EvidenceRequests
        treeApi={tree.api}
        engagement={engagementConfig}
        asks={seedAsks}
        coverage={{ rules: [] }}
        onSaveAsk={vi.fn()}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onReopen={vi.fn()}
        onOpenSource={vi.fn()}
      />
    );
    expect(await screen.findByText("Couldn’t load Requests", {}, SOON)).toBeInTheDocument();
    expect(requestRows()).toHaveLength(seedAsks.length);
    expect(document.querySelectorAll("tr.s1-reqtree-group")).toHaveLength(0);
    for (const ask of seedAsks) {
      const title = document.querySelector(`[data-thread-for="${ask.id}"]`);
      expect(title).toHaveTextContent(requestWords(ask.whatIsNeeded, [ask.source.itemLabel]));
      expect(title).toHaveAttribute("title", ask.whatIsNeeded);
    }
    expect(screen.queryByText("No requests match.")).toBeNull();
  });
});
