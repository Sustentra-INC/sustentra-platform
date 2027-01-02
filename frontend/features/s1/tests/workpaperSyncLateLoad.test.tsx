/* @vitest-environment jsdom */
import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../api/workpaper", async (original) => ({
  ...(await original<typeof import("../api/workpaper")>()),
  loadWorkpaper: vi.fn(),
  saveWorkpaperItem: vi.fn().mockResolvedValue(undefined),
}));

import { loadWorkpaper, saveWorkpaperItem, type SavedWorkpaper } from "../api/workpaper";
import { useVerificationStore } from "../verification/verificationStore";
import { useWorkpaperSync } from "../verification/useWorkpaperSync";

const NOOP = () => {};

function useSynced(engagementId: string) {
  const store = useVerificationStore({}, [], "M. Osei", true);
  const sync = useWorkpaperSync({
    enabled: true, engagementId, findings: store.findings, examinations: store.examinations, documents: {},
    replaceAsks: NOOP, replaceVerification: store.replaceAll, replaceDocuments: NOOP, onError: NOOP,
  });
  return { store, sync };
}

describe("Verification work entered before the saved work has loaded (H1)", () => {
  let land: (saved: SavedWorkpaper) => void;
  beforeEach(() => {
    vi.mocked(saveWorkpaperItem).mockClear();
    vi.mocked(loadWorkpaper).mockImplementation(() => new Promise<SavedWorkpaper>((resolve) => (land = resolve)));
  });

  it("is kept when the load lands, and is then saved: a late load never overwrites it", async () => {
    const { result } = renderHook(() => useSynced("ENG-1"));
    // Recorded while the load is still on its way: nothing is sent yet.
    act(() => result.current.store.recordExamination("line:a"));
    expect(saveWorkpaperItem).not.toHaveBeenCalled();
    // The load lands with another line's saved examination, and an older state for this one.
    await act(async () =>
      land({
        asks: [], findings: [], documents: {},
        examinations: {
          "line:a": { examinationState: "not_examined", nextActionWith: "none" },
          "line:b": { examinationState: "examined_no_exceptions", nextActionWith: "none", examinedBy: "R. Iqbal" },
        },
      })
    );
    await waitFor(() => expect(result.current.sync.loaded).toBe(true));
    // The entry made meanwhile is still there, the saved line arrived, and only the entry is sent.
    expect(result.current.store.examinations["line:a"]).toMatchObject({ examinationState: "examined_no_exceptions", examinedBy: "M. Osei" });
    expect(result.current.store.examinations["line:b"]).toMatchObject({ examinedBy: "R. Iqbal" });
    await waitFor(() => expect(saveWorkpaperItem).toHaveBeenCalledTimes(1));
    expect(saveWorkpaperItem).toHaveBeenCalledWith("ENG-1", "examination", "line:a", expect.objectContaining({ examinedBy: "M. Osei" }));
  });

  it("never carries the engagement left behind into the one being opened", async () => {
    const { result, rerender } = renderHook(({ id }) => useSynced(id), { initialProps: { id: "ENG-1" } });
    await act(async () => land({ asks: [], findings: [], documents: {}, examinations: { "line:a": { examinationState: "examined_no_exceptions", nextActionWith: "none" } } }));
    await waitFor(() => expect(result.current.sync.loaded).toBe(true));
    vi.mocked(saveWorkpaperItem).mockClear();
    // Another engagement opens: until its load lands the screen still holds ENG-1's items.
    rerender({ id: "ENG-2" });
    await act(async () => land({ asks: [], findings: [], documents: {}, examinations: {} }));
    await waitFor(() => expect(result.current.sync.loaded).toBe(true));
    expect(result.current.store.examinations).toEqual({});
    expect(saveWorkpaperItem).not.toHaveBeenCalled();
  });
});

describe("a Verification save that failed (H1)", () => {
  it("is shown at the top of Verification", async () => {
    const { VerificationSaveProblem } = await import("../components/BackendVerificationResults");
    render(<VerificationSaveProblem problem={{ title: "Your last change wasn't saved", message: "Server error" }} />);
    expect(screen.getByRole("alert").textContent).toBe("Your last change wasn't savedServer error");
  });
});

describe("reading the findings again (PRO-198)", () => {
  it("takes what someone else registered and keeps an edit the server does not have", async () => {
    const finding = (id: string, sentence: string) => ({ id, dataPointId: "vr:x", dataPointLabel: "X", sentence, cause: "c", magnitude: "", status: "open", withClientSince: null });
    const saved = (findings: ReturnType<typeof finding>[]) => ({ asks: [], examinations: {}, documents: {}, findings });
    vi.mocked(loadWorkpaper).mockResolvedValue(saved([finding("F1", "one"), finding("F2", "two")]));
    const { result } = renderHook(() => useSynced("ENG-1"));
    await waitFor(() => expect(result.current.sync.loaded).toBe(true));
    vi.mocked(saveWorkpaperItem).mockReset();
    vi.mocked(saveWorkpaperItem).mockRejectedValue(new Error("down"));
    await act(async () => result.current.store.replaceAll({}, [finding("F1", "one"), finding("F2", "mine, not saved")]));
    vi.mocked(loadWorkpaper).mockResolvedValue(saved([finding("F1", "changed by Taylor"), finding("F2", "two"), finding("F3", "new")]));
    await act(async () => result.current.sync.reloadFindings());
    expect(result.current.store.findings.map((f) => f.sentence).sort()).toEqual(["changed by Taylor", "mine, not saved", "new"]);
  });
});
