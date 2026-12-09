import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { getReplyFileContent } from "../api/requestThreads";

const fetchMock = vi.fn();
beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockImplementation(() => Promise.resolve(new Response(JSON.stringify({ kind: "lines", lines: ["a"], truncated: false }))));
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

describe("a reply file's content (B-5)", () => {
  it("reads the content route, with the sheet and cell only when asked", async () => {
    await getReplyFileContent("ENG-1", "ASK 1", "R1", "F1");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/engagements/ENG-1/requests/ASK%201/replies/R1/files/F1/content");
    await getReplyFileContent("ENG-1", "ASK 1", "R1", "F1", { sheet: "Fuel log", cell: "C3500" });
    expect(fetchMock.mock.calls[1][0]).toBe("/api/v1/engagements/ENG-1/requests/ASK%201/replies/R1/files/F1/content?sheet=Fuel%20log&cell=C3500");
  });
});
