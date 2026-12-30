/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const served = vi.hoisted(() => ({ content: {} as unknown, rendered: null as unknown }));
vi.mock("../../../lib/api", () => ({
  api: vi.fn((path: string) =>
    path.endsWith("/rendered")
      ? served.rendered instanceof Error
        ? Promise.reject(served.rendered)
        : Promise.resolve(served.rendered)
      : Promise.resolve(served.content)
  ),
  apiPath: (path: string) => `/api/v1${path}`,
}));

import { DocumentContentView } from "../components/DocumentContentView";
import { marksByLine, outlineMarks, selectedLineHasBlock, type RenderedDocument } from "../components/RenderedDocumentView";
import type { PageMark } from "../types/review";

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});
afterEach(cleanup);

const HTML = '<h1 data-b="0">Gas bill</h1><p data-b="1">Total 42 therms</p><script>window.hacked = 1</script>';
const RENDERED: RenderedDocument = {
  kind: "html",
  format: "docx",
  html: HTML,
  blocks: 2,
  lines: 3,
  truncated: false,
  line_map: [
    { line: 1, block: null, reason: "header_or_footer" },
    { line: 2, block: 0, start: 0, end: 8 },
    { line: 3, block: 1, start: 0, end: 15 },
  ],
};
const mark = (id: string, line: number): PageMark => ({ id, span: null, anchor: { kind: "line", line }, rawText: null, label: id, reviewState: "to_review" });

beforeEach(() => {
  served.content = { kind: "lines", truncated: false, lines: ["Header text", "Gas bill", "Total 42 therms"] };
  served.rendered = RENDERED;
});

describe("a Word or email file in its original layout (B-9)", () => {
  it("shows the html only in an iframe that runs no script, never in the page", async () => {
    render(<DocumentContentView documentId="D1" layout marks={[]} selectedId={null} />);
    const frame = (await screen.findByTitle("The file in its original layout")) as HTMLIFrameElement;
    expect(frame.getAttribute("sandbox")).not.toMatch(/allow-scripts/);
    expect(frame.getAttribute("srcdoc")).toContain("Total 42 therms");
    expect(frame.getAttribute("srcdoc")).toContain("script-src 'none'");
    // Nothing of the file is in this page.
    expect(screen.queryByText("Total 42 therms")).toBeNull();
    expect(document.querySelector("script")).toBeNull();
  });

  it("offers the lines view beside it, and goes back", async () => {
    render(<DocumentContentView documentId="D1" layout marks={[]} selectedId={null} />);
    await screen.findByTitle("The file in its original layout");
    fireEvent.click(screen.getByRole("tab", { name: "Lines" }));
    expect(screen.getByText("Total 42 therms")).toBeInTheDocument();
    expect(screen.queryByTitle("The file in its original layout")).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Layout" }));
    expect(screen.getByTitle("The file in its original layout")).toBeInTheDocument();
  });

  it("falls back to the lines view when the layout cannot be had", async () => {
    served.rendered = new Error("415");
    render(<DocumentContentView documentId="D1" layout marks={[]} selectedId={null} />);
    expect(await screen.findByText("Total 42 therms")).toBeInTheDocument();
    expect(screen.queryByRole("tablist", { name: "View" })).toBeNull();
  });

  it("is not asked for a file that has no layout", async () => {
    const { api } = await import("../../../lib/api");
    vi.mocked(api).mockClear();
    render(<DocumentContentView documentId="D1" marks={[]} selectedId={null} />);
    await screen.findByText("Total 42 therms");
    expect(vi.mocked(api).mock.calls.map((c) => c[0])).toEqual(["/documents/D1/content"]);
  });

  it("shows a value whose line has no place in the layout in the lines view", async () => {
    const marks = [mark("header", 1), mark("total", 3)];
    expect(selectedLineHasBlock(RENDERED, marks, "total")).toBe(true);
    expect(selectedLineHasBlock(RENDERED, marks, "header")).toBe(false);
    render(<DocumentContentView documentId="D1" layout marks={marks} selectedId="header" />);
    expect(await screen.findByText("Header text")).toBeInTheDocument();
    expect(screen.queryByTitle("The file in its original layout")).toBeNull();
  });

  it("groups marks by their line, ignoring those with no line", () => {
    const byLine = marksByLine([mark("a", 3), mark("b", 3), { ...mark("c", 1), anchor: null }]);
    expect(byLine.get(3)?.map((m) => m.id)).toEqual(["a", "b"]);
    expect(byLine.has(1)).toBe(false);
  });

  it("outlines a value at the characters the line map gives, and picks it on a click", () => {
    // A parsed document runs no script and is not the page's: where the outline is worked out.
    const doc = new DOMParser().parseFromString(`<body>${RENDERED.html.replace(/<script>.*<\/script>/, "")}</body>`, "text/html");
    const onPick = vi.fn();
    const selected = outlineMarks(doc, RENDERED, [mark("total", 3), mark("title", 2)], "total", onPick);
    const outlined = Array.from(doc.querySelectorAll("mark")).map((m) => m.textContent);
    expect(outlined).toEqual(["Gas bill", "Total 42 therms"]);
    expect(selected?.textContent).toBe("Total 42 therms");
    expect(selected?.dataset.selected).toBe("true");
    selected?.click();
    expect(onPick).toHaveBeenCalledWith(["total"]);
    // Drawn again, a value is outlined once.
    outlineMarks(doc, RENDERED, [mark("total", 3)], null, onPick);
    expect(doc.querySelectorAll("mark")).toHaveLength(1);
  });

  it("spreads an outline over the text nodes that hold it", () => {
    const doc = new DOMParser().parseFromString('<body><p data-b="0">Total <b>42</b> therms</p></body>', "text/html");
    outlineMarks(doc, { ...RENDERED, line_map: [{ line: 1, block: 0, start: 0, end: 15 }] }, [mark("x", 1)], null, vi.fn());
    expect(Array.from(doc.querySelectorAll("mark")).map((m) => m.textContent).join("")).toBe("Total 42 therms");
  });
});

describe("the words marked in the layout are the ones marked in the lines", () => {
  const outlined = (line: string, rawText: string, part?: number) => {
    const doc = new DOMParser().parseFromString("<body><p data-b=\"0\"></p></body>", "text/html");
    doc.querySelector("p")!.textContent = line;
    const rendered = { ...RENDERED, line_map: [{ line: 1, block: 0, start: 0, end: line.length }] };
    outlineMarks(doc, rendered, [{ ...mark("x", 1), anchor: { kind: "line", line: 1, part }, rawText }], "x", vi.fn());
    const made = doc.querySelector("mark")!;
    const before = doc.createRange();
    before.setStart(doc.querySelector("p")!, 0);
    before.setEndBefore(made);
    return [before.toString(), made.textContent];
  };

  it.each([
    ["Site 5: 5 gallons", "5", undefined, "Site 5: "],
    ["Total kWh Used: 96,000 kWh", "kWh", undefined, "Total kWh Used: 96,000 "],
    ["Reading\t100\t100", "100", 3, "Reading\t100\t"],
  ] as const)("marks the value in %s", (line, rawText, part, before) => {
    expect(outlined(line, rawText, part)).toEqual([before, rawText]);
  });

  it("marks the whole line when the quote is printed twice and nothing tells them apart, in both views", async () => {
    const line = "We use operational control. We use operational control.";
    expect(outlined(line, "operational control")).toEqual(["", line]);
    served.content = { kind: "lines", truncated: false, lines: [line] };
    const marks = [{ ...mark("x", 1), rawText: "operational control" }];
    render(<DocumentContentView documentId="D2" marks={marks} selectedId="x" />);
    expect((await screen.findByRole("button", { name: /^Select x/ })).textContent).toBe("\u2022");
  });
});
