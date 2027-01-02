/* @vitest-environment jsdom */
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const content = vi.hoisted(() => ({ body: {} as unknown }));
vi.mock("../../../lib/api", () => ({ api: vi.fn(() => Promise.resolve(content.body)), apiPath: (path: string) => path }));

import { DocumentContentView } from "../components/DocumentContentView";
import type { RecordMark } from "../document-panel/highlights";
import { DocumentSource } from "../document-panel/DocumentSource";
import type { PageMark } from "../types/review";

/** A marked printed total far down and to the right of a workbook is brought into the viewer, and only the viewer. */

const row = (number: number) => ({ number, cells: ["a", "b", "c", "d"] });
const mark = (id: string, sheet: string, cell: [number, number]): PageMark => ({ id, label: id, reviewState: "to_review", span: null, rawText: null, anchor: { kind: "cell", sheet, row: cell[0], column: cell[1] } });
const TOTAL = mark("total", "Gas", [14, 3]);
const DATE = mark("date", "Summary", [1, 0]);

// The viewer is 200 by 100; a cell is 100 wide and 20 tall, moved by how far the viewer is scrolled.
const rect = (left: number, top: number, width: number, height: number) => ({ left, top, width, height, right: left + width, bottom: top + height, x: left, y: top, toJSON: () => null }) as DOMRect;
const real = Element.prototype.getBoundingClientRect;
const focused = vi.fn();

beforeEach(() => {
  content.body = { kind: "sheets", truncated: false, sheets: [{ name: "Summary", columns: 4, rows: [row(1)] }, { name: "Gas", columns: 4, rows: Array.from({ length: 14 }, (_, i) => row(i + 1)) }] };
  document.head.innerHTML = "<style>.s1-cv__scroll { overflow-x: auto; overflow-y: auto; }</style>";
  Element.prototype.scrollIntoView = () => {};
  Element.prototype.getBoundingClientRect = function (this: Element) {
    if (this.className === "s1-cv__scroll") return rect(0, 0, 200, 100);
    const at = /^([A-D])(\d+)$/.exec(this.getAttribute("data-cell") ?? "");
    if (!at) return rect(0, 0, 0, 0);
    const scroller = this.closest(".s1-cv__scroll")!;
    return rect("ABCD".indexOf(at[1]) * 100 - scroller.scrollLeft, (Number(at[2]) - 1) * 20 - scroller.scrollTop, 100, 20);
  };
  HTMLElement.prototype.focus = focused;
});
afterEach(() => {
  cleanup();
  Element.prototype.getBoundingClientRect = real;
  focused.mockReset();
});

const view = (selectedId: string | null, goTo: object | null, reveal: string[] | undefined = ["total"]) => (
  <DocumentContentView documentId="D" marks={[DATE, TOTAL]} selectedId={selectedId} goTo={goTo} reveal={reveal} />
);
const scroller = () => document.querySelector<HTMLElement>(".s1-cv__scroll")!;

describe("the marked quantity is kept in sight", () => {
  it("opens on its sheet, scrolled both ways, without moving focus or the page", async () => {
    render(view(null, null));
    await waitFor(() => expect(scroller().scrollLeft).toBe(200));
    expect(document.querySelector('[role="tab"][aria-selected="true"]')?.textContent).toBe("Gas");
    expect(scroller().scrollTop).toBe(220);
    expect([document.documentElement.scrollTop, window.scrollY]).toEqual([0, 0]);
    expect(focused).not.toHaveBeenCalled();
  });

  it("leaves the reviewer's scrolling alone until the value is asked for again", async () => {
    const shown = render(view(null, null));
    await waitFor(() => expect(scroller().scrollLeft).toBe(200));
    Object.assign(scroller(), { scrollLeft: 0, scrollTop: 0 });
    shown.rerender(view(null, null, ["total"]));
    expect(scroller().scrollLeft).toBe(0);
    shown.rerender(view("total", {}));
    expect([scroller().scrollLeft, scroller().scrollTop]).toEqual([200, 220]);
    Object.assign(scroller(), { scrollLeft: 0, scrollTop: 0 });
    shown.rerender(view("total", {}));
    expect(scroller().scrollLeft).toBe(200);
  });

  it("leaves a reviewer who scrolled before the total was known where they are", async () => {
    const shown = render(view(null, null, []));
    await waitFor(() => expect(document.querySelector("table")).toBeTruthy());
    fireEvent.wheel(scroller(), { deltaY: 40 });
    shown.rerender(view(null, null, ["total"]));
    expect(document.querySelector('[role="tab"][aria-selected="true"]')?.textContent).toBe("Summary");
    expect([scroller().scrollLeft, scroller().scrollTop]).toEqual([0, 0]);
    shown.rerender(view("total", {})); // asked for: shown as before
    expect([scroller().scrollLeft, scroller().scrollTop]).toEqual([200, 220]);
  });

  it("does not scroll when there is no quantity to show", async () => {
    render(view(null, null, []));
    await waitFor(() => expect(document.querySelector("table")).toBeTruthy());
    expect([scroller().scrollLeft, scroller().scrollTop]).toEqual([0, 0]);
  });
});

describe("on opening, only a marked printed total is scrolled to", () => {
  const quantity = (total: boolean): RecordMark => ({ ...mark(total ? "quantity|number" : "quantity|number|0", "Gas", [14, 3]), field: "quantity", kind: "record", ...(total ? { total: true as const } : {}) });
  const file = { documentId: "D", filename: "gas.xlsx", format: "xlsx" as const };
  const source = (marks: RecordMark[], selected: string | null = null) => (
    <DocumentSource file={file} marks={marks} selected={selected} goTo={selected ? { field: selected } : null} onPick={() => {}} />
  );
  const drawn = () => waitFor(() => expect(document.querySelector("table")).toBeTruthy());

  it("scrolls to a total", async () => {
    render(source([quantity(true)]));
    await waitFor(() => expect(scroller().scrollLeft).toBe(200));
  });

  it("opens where it always has without one, and still brings the cell into view when the box is asked for", async () => {
    const marks = [quantity(false)];
    const shown = render(source(marks));
    await drawn();
    expect([scroller().scrollLeft, scroller().scrollTop]).toEqual([0, 0]);
    expect(document.querySelector('[role="tab"][aria-selected="true"]')?.textContent).toBe("Summary");
    shown.rerender(source(marks, "quantity"));
    await waitFor(() => expect(scroller().scrollLeft).toBe(200));
  });
});
