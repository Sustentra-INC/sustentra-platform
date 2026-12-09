/* @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";

import { mergeStoredNotes, saveWorkpaperItem, withoutServerStamps } from "../api/workpaper";
import { useVerificationStore } from "../verification/verificationStore";

const fetchMock = vi.fn();
beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockImplementation(() => Promise.resolve(new Response(JSON.stringify({ kind: "finding", item_key: "k", payload: {} }))));
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

const sentPayload = () => JSON.parse((fetchMock.mock.calls.at(-1)![1] as RequestInit).body as string).payload;

describe("who and when are the server's (R-1)", () => {
  it("sends a finding without its registered or recorded person and time", async () => {
    await saveWorkpaperItem("ENG-1", "finding", "FND-1", {
      id: "FND-1",
      sentence: "S",
      registeredBy: "A",
      registeredAt: "2026-12-01T00:00:00Z",
      recordedBy: "A",
      recordedAt: "2026-12-01T00:00:00Z",
    });
    expect(sentPayload()).toEqual({ id: "FND-1", sentence: "S" });
  });

  it("sends an examination without examinedBy, examinedByLogin, examinedAt or recorded fields", async () => {
    await saveWorkpaperItem("ENG-1", "examination", "line:a", {
      dataPointId: "line:a",
      examinationState: "examined_no_exceptions",
      nextActionWith: "none",
      examinedBy: "A",
      examinedByLogin: "a",
      examinedAt: "2026-12-01T00:00:00Z",
      recordedBy: "A",
      recordedAt: "2026-12-01T00:00:00Z",
    });
    expect(sentPayload()).toEqual({ dataPointId: "line:a", examinationState: "examined_no_exceptions", nextActionWith: "none" });
  });

  it("sends a note by its id and text, and an older note with no id whole, so the server can find it", () => {
    const sent = withoutServerStamps("document", {
      documentId: "D1",
      notes: [
        { id: "n-1", author: "A", at: "t1", text: "kept", author_id: "u1" },
        { author: "B", at: "t2", text: "older" },
      ],
    });
    expect(sent).toEqual({
      documentId: "D1",
      notes: [{ id: "n-1", text: "kept" }, { author: "B", at: "t2", text: "older" }],
    });
  });

  it("makes no person or time on the screen when examining or registering live, and shows what the server stored", () => {
    const { result } = renderHook(() => useVerificationStore({}, [], "M. Osei"));
    act(() => result.current.recordExamination("line:a"));
    expect(result.current.examinations["line:a"]).toEqual({ examinationState: "examined_no_exceptions", nextActionWith: "none" });
    let finding!: ReturnType<typeof result.current.registerFinding>;
    act(() => {
      finding = result.current.registerFinding({ dataPointId: "line:b", dataPointLabel: "L", sentence: "s", cause: "c", magnitude: "m", status: "Open", withClientSince: null });
    });
    expect(finding.registeredBy).toBeUndefined();
    expect(finding.registeredAt).toBeUndefined();

    act(() => result.current.applyStored("examination", "line:a", { examinationState: "examined_no_exceptions", examinedBy: "Dana", examinedAt: "2026-12-09T10:00:00.000Z" }));
    expect(result.current.examinations["line:a"]).toMatchObject({ examinedBy: "Dana", examinedAt: "2026-12-09T10:00:00.000Z" });
    act(() => result.current.applyStored("finding", finding.id, { registeredBy: "Dana", registeredAt: "2026-12-09T10:00:00.000Z" }));
    expect(result.current.findings[0]).toMatchObject({ registeredBy: "Dana", registeredAt: "2026-12-09T10:00:00.000Z" });
  });

  it("ignores an answer for a state the screen has moved on from", () => {
    const { result } = renderHook(() => useVerificationStore({}, [], "M. Osei"));
    act(() => result.current.recordExamination("line:a"));
    act(() => result.current.clearExamination("line:a"));
    act(() => result.current.applyStored("examination", "line:a", { examinationState: "examined_no_exceptions", examinedBy: "Dana" }));
    expect(result.current.examinations["line:a"].examinedBy).toBeUndefined();
  });

  it("stamps in the demo, which has no server", () => {
    const { result } = renderHook(() => useVerificationStore({}, [], "M. Osei", true));
    act(() => result.current.recordExamination("line:a"));
    expect(result.current.examinations["line:a"].examinedBy).toBe("M. Osei");
  });

  it("keeps two notes with no id apart, saved twice", () => {
    const one = { author: "A", at: "t1", text: "first" };
    const two = { author: "A", at: "t2", text: "second" };
    const withId = { id: "n-1", author: "A", at: "t3", text: "new" };
    let held = [one, two, { id: "n-1", text: "new" }] as { id?: string; author?: string; at?: string; text: string }[];
    for (let i = 0; i < 2; i += 1) held = mergeStoredNotes(held, [one, two, withId]);
    expect(held).toEqual([one, two, withId]);
    // What is sent for them: each whole, so the server finds its own.
    expect((withoutServerStamps("document", { documentId: "D", notes: [one, two] }) as { notes: unknown[] }).notes).toEqual([one, two]);
  });
});
