/* @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

const content = vi.hoisted(() => ({ body: {} as unknown, locations: [] as unknown[] }));
vi.mock("../../../lib/api", () => ({
  api: vi.fn(() => Promise.resolve(content.body)),
  apiPath: (path: string) => `/api/v1${path}`,
}));
vi.mock("../api/methodologyReview", async (original) => ({
  ...(await original<typeof import("../api/methodologyReview")>()),
  getDocumentLocations: vi.fn(() => Promise.resolve(content.locations)),
  getMethodologyReview: vi.fn(() => Promise.resolve({ fields: [], catalog: [], groups: [], ai: { enabled: true } })),
}));

import { DocumentContentView, OpenedSourceContext } from "../components/DocumentContentView";
import { SummaryDocumentReview, type SummaryViewerProps } from "../components/SummaryDocumentReview";
import type { PageMark } from "../types/review";

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {}; // jsdom has no layout
});
afterEach(cleanup);

const LONG = "A very long sheet name 31 chars";
const book = {
  kind: "sheets",
  truncated: false,
  sheets: ["Cover", "Gas", LONG, "Factors (2025) - 'EF'"].map((name) => ({ name, columns: 2, rows: [{ number: 2, cells: ["same", name] }] })),
};
const tab = (name: string) => screen.getByRole("tab", { name });
const selected = () => screen.getAllByRole("tab").filter((t) => t.getAttribute("aria-selected") === "true").map((t) => t.textContent);

describe("sheet tabs", () => {
  it("opens the next, previous, first and last sheet from the keyboard, keeping one tab in the tab order", async () => {
    content.body = book;
    render(<DocumentContentView documentId="DOC" marks={[]} selectedId={null} />);
    await screen.findByRole("tablist", { name: "Sheets" });
    fireEvent.keyDown(tab("Cover"), { key: "ArrowRight" });
    expect(selected()).toEqual(["Gas"]);
    expect(document.activeElement).toBe(tab("Gas"));
    fireEvent.keyDown(tab("Gas"), { key: "End" });
    expect(selected()).toEqual(["Factors (2025) - 'EF'"]);
    fireEvent.keyDown(tab("Cover"), { key: "ArrowRight" });
    expect(selected()).toEqual(["Factors (2025) - 'EF'"]);
    fireEvent.keyDown(tab("Cover"), { key: "Home" });
    expect(screen.getAllByRole("tab").map((t) => t.tabIndex)).toEqual([0, -1, -1, -1]);
  });

  it("moves along the row with the mouse wheel", async () => {
    content.body = book;
    render(<DocumentContentView documentId="DOC" marks={[]} selectedId={null} />);
    const row = await screen.findByRole("tablist", { name: "Sheets" });
    fireEvent.wheel(row, { deltaY: 120 });
    expect(row.scrollLeft).toBe(120);
  });
});

describe("a facility's source cell", () => {
  it("opens its sheet and marks that cell alone, and another pick on the document takes over", async () => {
    content.body = book;
    const marks: PageMark[] = [{ id: "v", span: null, anchor: { kind: "cell", sheet: "Cover", row: 2, column: 0 }, label: "v", reviewState: "to_review" }];
    const onPickAmong = vi.fn();
    const opened = { cell: { sheet: "Gas", cell: "B2", label: "Kent Cannery" } };
    render(
      <OpenedSourceContext.Provider value={opened}>
        <DocumentContentView documentId="DOC" marks={marks} selectedId={null} onPickAmong={onPickAmong} />
      </OpenedSourceContext.Provider>
    );
    const mark = await screen.findByRole("button", { name: /^Select Kent Cannery/ });
    expect(selected()).toEqual(["Gas"]);
    expect(mark.closest("td")?.getAttribute("data-cell")).toBe("B2");
    expect(mark.className).toContain("s1-cv__mark--selected");
    fireEvent.click(mark);
    expect(onPickAmong).not.toHaveBeenCalled();
  });
});

describe("a methodology source in a workbook", () => {
  const viewer = (props: SummaryViewerProps) => (
    <>
      <p data-testid="note">{props.pageNote}</p>
      <DocumentContentView documentId="DOC" marks={props.marks} selectedId={props.selectedMarkIds[0] ?? null} selectedIds={props.selectedMarkIds} goTo={props.goTo} />
    </>
  );

  it("opens the stored sheet and cell, also for a list opened by its box's Source button", async () => {
    content.body = book;
    content.locations = [
      { fieldId: "scopes", entry: 0, page: null, located: true, rects: [], anchors: [{ kind: "cell", sheet: LONG, cell: "A2" }] },
    ];
    render(<SummaryDocumentReview engagementId="E" documentId="DOC" at={{ fieldId: "scopes" }} renderViewer={viewer} />);
    await waitFor(() => expect(selected()).toEqual([LONG]));
    expect(screen.getByRole("button", { name: /^Select scopes/ }).closest("td")?.getAttribute("data-cell")).toBe("A2");
    expect(screen.getByTestId("note").textContent).toBe("");
  });

  it("highlights nothing and says so when the quote is not in the file", async () => {
    content.body = book;
    content.locations = [{ fieldId: "gas:co2", entry: null, page: null, located: false, rects: [], anchors: [] }];
    render(<SummaryDocumentReview engagementId="E" documentId="DOC" at={{ fieldId: "gas:co2" }} renderViewer={viewer} />);
    await screen.findByRole("tablist", { name: "Sheets" });
    expect(screen.getByTestId("note").textContent).toBe("Quote not located");
    expect(screen.queryByRole("button", { name: /^Select/ })).toBeNull();
  });
});
