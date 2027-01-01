/* @vitest-environment jsdom */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const calls = vi.hoisted(() => ({ paths: [] as string[], answers: {} as Record<string, unknown> }));
vi.mock("../../../lib/api", () => ({
  api: vi.fn((path: string) => {
    calls.paths.push(path);
    return path in calls.answers ? Promise.resolve(calls.answers[path]) : Promise.reject(new Error("no answer"));
  }),
  apiPath: (path: string) => `/api/v1${path}`,
}));

import { DocumentContentView } from "../components/DocumentContentView";
import type { PageMark } from "../types/review";

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {}; // jsdom has no layout
});

const ROUTE = "/documents/DOC/content";
const row = (number: number, ...cells: string[]) => ({ number, cells });
const whole = (name: string) => `${ROUTE}?sheet=${name}&whole=true`;
const sheets = (...list: object[]) => ({ kind: "sheets", truncated: false, sheets: list });
const mark = (sheet: string, at: number): PageMark => ({
  id: "q", span: null, anchor: { kind: "cell", sheet, row: at, column: 0 }, rawText: "5", label: "q", reviewState: "to_review",
});
const text = () => document.querySelector(".s1-cv__grid tbody")?.textContent;

beforeEach(() => {
  calls.paths = [];
  calls.answers = {
    [ROUTE]: sheets(
      { name: "First", columns: 1, rows: [row(1, "one")] },
      { name: "Empty", columns: 0, rows: [] },
      { name: "Later", columns: 0, rows: [], loaded: false },
    ),
    [whole("Later")]: sheets({ name: "Later", columns: 1, rows: [row(7, "seven")] }),
  };
});

describe("every sheet of a workbook has its tab", () => {
  it("reads a sheet's cells when its tab is opened, once", async () => {
    render(<DocumentContentView documentId="DOC" marks={[]} selectedId={null} />);
    expect((await screen.findAllByRole("tab")).map((t) => t.textContent)).toEqual(["First", "Empty", "Later"]);
    expect(calls.paths).toEqual([ROUTE]);
    fireEvent.click(screen.getByRole("tab", { name: "Later" }));
    await waitFor(() => expect(text()).toContain("seven"));
    fireEvent.click(screen.getByRole("tab", { name: "Empty" }));
    expect(text()).toBe("");
    fireEvent.click(screen.getByRole("tab", { name: "Later" }));
    expect(text()).toContain("seven");
    expect(calls.paths).toEqual([ROUTE, whole("Later")]);
  });

  it("reads the sheet of a source that is opened, and marks its cell", async () => {
    render(<DocumentContentView documentId="DOC" marks={[mark("Later", 7)]} selectedId="q" />);
    await waitFor(() => expect(screen.getByRole("button", { name: /Select q/ }).textContent).toBe("seven"));
    expect(screen.getByRole("tab", { name: "Later" }).getAttribute("aria-selected")).toBe("true");
  });

  it("reads the rows around a source past the ones sent, and keeps the note to that sheet", async () => {
    calls.answers[ROUTE] = {
      kind: "sheets", truncated: true,
      sheets: [
        { name: "Long", columns: 1, rows: [row(1, "one"), row(2, "two")], truncated: true },
        { name: "Short", columns: 1, rows: [row(1, "all of it")] },
      ],
    };
    calls.answers[`${ROUTE}?sheet=Long&cell=A900`] = sheets({ name: "Long", columns: 1, rows: [row(899, "near"), row(900, "deep")] });
    render(<DocumentContentView documentId="DOC" marks={[mark("Long", 900)]} selectedId="q" />);
    await waitFor(() => expect(screen.getByRole("button", { name: /Select q/ }).textContent).toBe("deep"));
    expect(text()).toContain("one");
    expect(screen.getByText("Only the start of a large file is shown.")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Short" }));
    expect(screen.queryByText("Only the start of a large file is shown.")).toBeNull();
    expect(calls.paths).toEqual([ROUTE, `${ROUTE}?sheet=Long&cell=A900`]);
  });

  it("says so when a sheet can't be read, on that sheet only", async () => {
    delete calls.answers[whole("Later")];
    render(<DocumentContentView documentId="DOC" marks={[]} selectedId={null} />);
    fireEvent.click(await screen.findByRole("tab", { name: "Later" }));
    await waitFor(() => expect(screen.getByText("Download it")).toBeTruthy());
    fireEvent.click(screen.getByRole("tab", { name: "First" }));
    expect(text()).toContain("one");
  });

  it("reads a sheet that could not be read again when it is next opened", async () => {
    const answer = calls.answers[whole("Later")];
    delete calls.answers[whole("Later")];
    render(<DocumentContentView documentId="DOC" marks={[]} selectedId={null} />);
    fireEvent.click(await screen.findByRole("tab", { name: "Later" }));
    await waitFor(() => expect(screen.getByText("Download it")).toBeTruthy());
    await new Promise((done) => setTimeout(done, 20));
    expect(calls.paths).toEqual([ROUTE, whole("Later")]); // not asked again and again
    calls.answers[whole("Later")] = answer;
    fireEvent.click(screen.getByRole("tab", { name: "First" }));
    fireEvent.click(screen.getByRole("tab", { name: "Later" }));
    await waitFor(() => expect(text()).toContain("seven"));
    expect(calls.paths).toEqual([ROUTE, whole("Later"), whole("Later")]);
  });
});
