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

describe("a first load that failed, tried again (PRO-198)", () => {
  const finding = (id: string, sentence: string) => ({ id, dataPointId: "vr:x", dataPointLabel: "X", sentence, cause: "c", magnitude: "", status: "open", withClientSince: null });
  const { id: _id, ...typed } = finding("", "Registered meanwhile");
  void _id;
  const saved = (findings: ReturnType<typeof finding>[]): SavedWorkpaper => ({ asks: [], examinations: {}, documents: {}, findings } as SavedWorkpaper);
  const sentences = (result: { current: ReturnType<typeof useSynced> }) => result.current.store.findings.map((f) => f.sentence).sort();
  const sent = () => vi.mocked(saveWorkpaperItem).mock.calls.filter(([, kind]) => kind === "finding").map(([to, , , payload]) => [to, (payload as { sentence: string }).sentence]);
  beforeEach(() => {
    vi.mocked(saveWorkpaperItem).mockReset();
    vi.mocked(saveWorkpaperItem).mockResolvedValue(undefined as never);
    vi.mocked(loadWorkpaper).mockReset();
  });

  it("keeps what is stored and what was registered since the first try, and saves it", async () => {
    vi.mocked(loadWorkpaper).mockRejectedValue(new Error("down"));
    const { result } = renderHook(() => useSynced("ENG-1"));
    await waitFor(() => expect(result.current.sync.loadProblem).toEqual(new Error("down")));
    act(() => void result.current.store.registerFinding(typed as never));
    await act(async () => result.current.sync.reloadFindings()); // fails again
    expect(result.current.sync.loaded).toBe(false);
    expect(sent()).toEqual([]);
    vi.mocked(loadWorkpaper).mockResolvedValue(saved([finding("F1", "Stored")]));
    await act(async () => result.current.sync.reloadFindings());
    await waitFor(() => expect(result.current.sync.loaded).toBe(true));
    expect(result.current.sync.loadProblem).toBeNull();
    expect(sentences(result)).toEqual(["Registered meanwhile", "Stored"]);
    await waitFor(() => expect(sent()).toEqual([["ENG-1", "Registered meanwhile"]])); // the stored one is not sent again
  });

  it("keeps a finding whose own save failed beside the load, and sends it once more", async () => {
    vi.mocked(loadWorkpaper).mockRejectedValueOnce(new Error("down")).mockResolvedValue(saved([finding("F1", "Stored")]));
    vi.mocked(saveWorkpaperItem).mockRejectedValueOnce(new Error("down"));
    const { result } = renderHook(() => useSynced("ENG-1"));
    await waitFor(() => expect(result.current.sync.loadProblem).toBeTruthy());
    await act(async () => {
      const made = result.current.store.registerFinding(typed as never);
      await result.current.sync.save("finding", made.id, made).catch(() => undefined);
    });
    await act(async () => result.current.sync.reloadFindings());
    expect(sentences(result)).toEqual(["Registered meanwhile", "Stored"]);
    await waitFor(() => expect(sent()).toHaveLength(2));
  });

  it("a finding saved on its own after the failed try is the server's from then on: a colleague's later change to it wins", async () => {
    vi.mocked(loadWorkpaper).mockRejectedValueOnce(new Error("down"));
    const { result } = renderHook(() => useSynced("ENG-1"));
    await waitFor(() => expect(result.current.sync.loadProblem).toBeTruthy());
    let id = "";
    await act(async () => {
      const made = result.current.store.registerFinding(typed as never);
      id = made.id;
      await result.current.sync.save("finding", made.id, made);
    });
    vi.mocked(loadWorkpaper).mockResolvedValue(saved([finding(id, "Changed by a colleague")]));
    await act(async () => result.current.sync.reloadFindings());
    expect(sentences(result)).toEqual(["Changed by a colleague"]);
    expect(sent()).toEqual([["ENG-1", "Registered meanwhile"]]); // the older text is not sent over it
  });

  it("a finding saved on its own while a try is on its way stays, when that try was read before the save", async () => {
    let land!: (loaded: SavedWorkpaper) => void;
    vi.mocked(loadWorkpaper).mockRejectedValueOnce(new Error("down")).mockReturnValueOnce(new Promise((resolve) => (land = resolve)));
    const { result } = renderHook(() => useSynced("ENG-1"));
    await waitFor(() => expect(result.current.sync.loadProblem).toBeTruthy());
    await act(async () => result.current.sync.reloadFindings());
    await act(async () => {
      const made = result.current.store.registerFinding(typed as never);
      await result.current.sync.save("finding", made.id, made);
    });
    await act(async () => land(saved([finding("F1", "Stored")])));
    expect(sentences(result)).toEqual(["Registered meanwhile", "Stored"]);
  });

  it("another engagement's findings on the screen never come along, and its failure is not this one's", async () => {
    vi.mocked(loadWorkpaper).mockResolvedValueOnce(saved([finding("A1", "Of the first")])).mockRejectedValueOnce(new Error("down"));
    const { result, rerender } = renderHook(({ id }) => useSynced(id), { initialProps: { id: "ENG-1" } });
    await waitFor(() => expect(result.current.sync.loaded).toBe(true));
    rerender({ id: "ENG-2" });
    await waitFor(() => expect(result.current.sync.loadProblem).toBeTruthy());
    vi.mocked(loadWorkpaper).mockResolvedValue(saved([finding("B1", "Of the second")]));
    await act(async () => result.current.sync.reloadFindings());
    expect(sentences(result)).toEqual(["Of the second"]);
    vi.mocked(loadWorkpaper).mockRejectedValueOnce(new Error("down"));
    rerender({ id: "ENG-3" });
    await waitFor(() => expect(result.current.sync.loadProblem).toBeTruthy());
    vi.mocked(loadWorkpaper).mockReturnValue(new Promise(() => {}));
    rerender({ id: "ENG-1" });
    expect(result.current.sync.loadProblem).toBeNull();
    expect(sent()).toEqual([]);
  });
});

// Verification and Methodology review use this hook today. These hold on the hook as it was before another try existed.
describe("the hook as the live pages use it", () => {
  const exam = (by: string) => ({ examinationState: "examined_no_exceptions" as const, nextActionWith: "none" as const, examinedBy: by });
  const saved = (examinations: SavedWorkpaper["examinations"]): SavedWorkpaper => ({ asks: [], findings: [], documents: {}, examinations });
  beforeEach(() => {
    vi.mocked(saveWorkpaperItem).mockReset();
    vi.mocked(saveWorkpaperItem).mockResolvedValue(undefined as never);
    vi.mocked(loadWorkpaper).mockReset();
  });

  it("an ordinary first load reads once and sends nothing", async () => {
    vi.mocked(loadWorkpaper).mockResolvedValue(saved({ "line:a": exam("R. Iqbal") }));
    const { result, rerender } = renderHook(() => useSynced("ENG-1"));
    await waitFor(() => expect(result.current.sync.loaded).toBe(true));
    rerender();
    expect(vi.mocked(loadWorkpaper).mock.calls).toEqual([["ENG-1"]]);
    expect(saveWorkpaperItem).not.toHaveBeenCalled();
  });

  it("a failed save is sent again on the item's next change, and reads nothing again", async () => {
    vi.mocked(loadWorkpaper).mockResolvedValue(saved({}));
    const { result } = renderHook(() => useSynced("ENG-1"));
    await waitFor(() => expect(result.current.sync.loaded).toBe(true));
    vi.mocked(saveWorkpaperItem).mockRejectedValueOnce(new Error("down"));
    await act(async () => result.current.store.recordExamination("line:a"));
    expect(saveWorkpaperItem).toHaveBeenCalledTimes(1);
    expect(result.current.store.examinations["line:a"]).toMatchObject({ examinationState: "examined_no_exceptions" });
    await act(async () => result.current.store.recordExamination("line:b"));
    expect(vi.mocked(saveWorkpaperItem).mock.calls.map((c) => c[2])).toEqual(["line:a", "line:a", "line:b"]);
    expect(loadWorkpaper).toHaveBeenCalledTimes(1);
    expect(result.current.sync.loaded).toBe(true);
  });

  it("a change of engagement reads each once, back again too, and carries nothing over", async () => {
    vi.mocked(loadWorkpaper).mockImplementation(async (id) => saved({ [`line:${id}`]: exam("R. Iqbal") }));
    const { result, rerender } = renderHook(({ id }) => useSynced(id), { initialProps: { id: "ENG-1" } });
    for (const id of ["ENG-1", "ENG-2", "ENG-1"]) {
      rerender({ id });
      await waitFor(() => expect(Object.keys(result.current.store.examinations)).toEqual([`line:${id}`]));
      expect(result.current.sync.loaded).toBe(true);
    }
    expect(vi.mocked(loadWorkpaper).mock.calls.map(([id]) => id)).toEqual(["ENG-1", "ENG-2", "ENG-1"]);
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
  it("drops the answer when another engagement was opened meanwhile", async () => {
    const answer = (id: string, sentence: string) => ({ asks: [], examinations: {}, documents: {}, findings: [{ id, sentence }] }) as unknown as SavedWorkpaper;
    let late!: (loaded: SavedWorkpaper) => void;
    vi.mocked(loadWorkpaper).mockReset();
    vi.mocked(saveWorkpaperItem).mockReset();
    vi.mocked(loadWorkpaper)
      .mockResolvedValueOnce(answer("A1", "Of the first"))
      .mockReturnValueOnce(new Promise((resolve) => (late = resolve)))
      .mockResolvedValueOnce(answer("B1", "Of the second"));
    const { result, rerender } = renderHook(({ id }) => useSynced(id), { initialProps: { id: "ENG-1" } });
    await waitFor(() => expect(result.current.sync.loaded).toBe(true));
    act(() => result.current.sync.reloadFindings());
    rerender({ id: "ENG-2" });
    await waitFor(() => expect(result.current.store.findings.map((f) => f.sentence)).toEqual(["Of the second"]));
    await act(async () => late(answer("A1", "Of the first")));
    expect(result.current.store.findings.map((f) => f.sentence)).toEqual(["Of the second"]);
    expect(saveWorkpaperItem).not.toHaveBeenCalled();
  });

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
