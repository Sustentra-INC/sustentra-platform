/* @vitest-environment jsdom */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { render, screen } from "@testing-library/react";
import { beforeAll, describe, expect, it, vi } from "vitest";

const answers = vi.hoisted(() => ({ content: null as unknown }));
vi.mock("../../../lib/api", () => ({
  api: vi.fn(() => Promise.resolve(answers.content)),
  apiPath: (path: string) => `/api/v1${path}`,
}));

import { DocumentContentView, placeMarks, type DocumentContent } from "../components/DocumentContentView";
import type { PageMark } from "../types/review";

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {}; // jsdom has no layout
});

const read = ["2025-01-01T00:00:00", "2025-01-31T14:30:00", "2025-01-01T00:00:00", "0.15", "1234.5", null];
const content: DocumentContent = {
  kind: "sheets",
  truncated: false,
  sheets: [{ name: "Log", columns: 6, rows: [{ number: 2, cells: read, shown: { "0": "1/1/2025", "1": "2025-01-31 14:30" } }] }],
};
const mark = (anchor: PageMark["anchor"], rawText: string): PageMark => ({ id: "d", span: null, anchor, rawText, label: "d", reviewState: "to_review" });
const cell = (at: string) => document.querySelector(`[data-cell="${at}"]`)?.textContent;

describe("date cells in the sheet view", () => {
  it("prints the sheet's own text for a date and every other cell as it was read", async () => {
    answers.content = content;
    render(<DocumentContentView documentId="DOC" marks={[]} selectedId={null} />);
    await screen.findByRole("table");
    expect(["A2", "B2", "C2", "D2", "E2", "F2"].map(cell)).toEqual(["1/1/2025", "2025-01-31 14:30", "2025-01-01T00:00:00", "0.15", "1234.5", ""]);
  });

  it("keeps the highlight of a date value on its cell", async () => {
    answers.content = content;
    render(<DocumentContentView documentId="DOC" marks={[mark({ kind: "cell", sheet: "Log", row: 2, column: 0 }, read[0]!)]} selectedId="d" />);
    const button = await screen.findByRole("button", { name: /Select d/ });
    expect(button.textContent).toBe("1/1/2025");
    expect(button.closest("td")?.getAttribute("data-cell")).toBe("A2");
  });

  it("still finds a row's date by the text that was read", () => {
    const rows: DocumentContent = { ...content, sheets: [{ name: null, columns: 2, rows: [{ number: 3, cells: ["7", read[1]], shown: { "1": "31 Jan" } }] }] };
    const [spot] = [...placeMarks(rows, [mark({ kind: "row", row: 3 }, read[1]!)]).values()];
    expect(spot.spot.column).toBe(1);
  });
});

describe("the pinned row numbers and column letters", () => {
  const css = readFileSync(resolve(__dirname, "../styles/s1-workpaper.css"), "utf8");
  const rule = (selector: string) => css.split("\n").find((line) => line.startsWith(`${selector} {`)) ?? "";

  // With collapsed borders a pinned cell sits half a border in from the edge, so the text passing under it shows there,
  // and its border scrolls away with the table.
  it("carry their own borders, so they sit at the very edge and cover what passes under them", () => {
    expect(rule(".s1-cv__grid")).toContain("border-collapse: separate; border-spacing: 0;");
    const cells = rule(".s1-cv__grid th, .s1-cv__grid td");
    expect(cells).toContain("border: 0; border-right: var(--border-hairline); border-bottom: var(--border-hairline);");
  });
});
