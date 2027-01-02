/* @vitest-environment jsdom */
/** Work belongs to the engagement it was entered in: it is saved there and nowhere else, whatever is open when it is sent. */
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../api/workpaper", async (original) => ({
  ...(await original<typeof import("../api/workpaper")>()),
  loadWorkpaper: vi.fn(),
  saveWorkpaperItem: vi.fn(),
}));

import { useState } from "react";

import { loadWorkpaper, saveWorkpaperItem, type SavedWorkpaper, type WorkpaperKind } from "../api/workpaper";
import type { DocumentDecision } from "../types";
import type { Ask } from "../types/requests";
import type { Examination, Finding } from "../types/verification";
import { useVerificationStore } from "../verification/verificationStore";
import { useWorkpaperSync } from "../verification/useWorkpaperSync";

const onError = vi.fn();
function useSynced(engagementId: string) {
  const store = useVerificationStore({}, [], "M. Osei");
  const [documents, setDocuments] = useState<Record<string, DocumentDecision>>({});
  const [asks, setAsks] = useState<Ask[]>([]);
  const sync = useWorkpaperSync({
    enabled: true, engagementId, findings: store.findings, examinations: store.examinations, documents,
    replaceAsks: setAsks, replaceVerification: store.replaceAll, replaceDocuments: setDocuments, onError,
    onSaved: (kind, id, stored) => void ((kind === "finding" || kind === "examination") && store.applyStored(kind, id, stored)),
  });
  return { store, documents, setDocuments, asks, sync };
}

/** The server: what each engagement holds, and every save it was sent. */
let server: Record<string, Map<string, { kind: WorkpaperKind; id: string; payload: Record<string, unknown> }>>;
let sent: string[];
let loads: { id: string; land: () => void; fail: () => void }[];
let refuses: (engagement: string) => boolean;
let holds: (() => void)[] | null;

const answer = (id: string): SavedWorkpaper => {
  const out: SavedWorkpaper = { asks: [{ id: `ASK-${id}` } as Ask], findings: [], examinations: {}, documents: {} };
  for (const { kind, id: key, payload } of server[id]?.values() ?? []) {
    if (kind === "finding") out.findings.push(payload as unknown as Finding);
    else if (kind === "document") out.documents[key] = payload as unknown as DocumentDecision;
    else {
      const { dataPointId: _id, ...examination } = payload;
      void _id;
      out.examinations[key] = examination as unknown as Examination;
    }
  }
  return out;
};

beforeEach(() => {
  server = {};
  sent = [];
  loads = [];
  refuses = () => false;
  holds = null;
  onError.mockClear();
  vi.mocked(loadWorkpaper).mockImplementation((id) => new Promise((resolve, reject) => loads.push({ id, land: () => resolve(answer(id)), fail: () => reject(new Error("Server error")) })));
  vi.mocked(saveWorkpaperItem).mockImplementation(async (engagement, kind, id, payload) => {
    sent.push(`${engagement} ${kind} ${id}`);
    if (holds) await new Promise<void>((resolve) => holds!.push(resolve));
    if (refuses(engagement)) throw new Error("Server error");
    (server[engagement] ??= new Map()).set(`${kind}|${id}`, { kind, id, payload: structuredClone(payload) as Record<string, unknown> });
    return { kind, item_key: id, payload: { ...payload, examinedBy: `by ${engagement}` } } as never;
  });
});

const last = (id: string) => loads.filter((l) => l.id === id).at(-1)!;
const land = (id: string) => act(async () => last(id).land());
const fail = (id: string) => act(async () => last(id).fail());
const settled = () => act(async () => void (await new Promise((resolve) => setTimeout(resolve, 0))));
const start = (id = "ENG-1") => {
  const hook = renderHook(({ id: open }) => useSynced(open), { initialProps: { id } });
  return { now: () => hook.result.current, open: (next: string) => act(async () => hook.rerender({ id: next })) };
};
const held = (engagement: string) => [...(server[engagement]?.keys() ?? [])];

/** One of every kind this hook saves, entered on the screen now open. */
const KINDS: [WorkpaperKind, (now: ReturnType<typeof useSynced>) => void, (now: ReturnType<typeof useSynced>) => boolean][] = [
  ["examination", (now) => now.store.recordExamination("vr:line"), (now) => now.store.examinations["vr:line"]?.examinationState === "examined_no_exceptions"],
  ["finding", (now) => now.store.replaceAll(now.store.examinations, [...now.store.findings, { id: "FND-1", sentence: "A finding" } as Finding]), (now) => now.store.findings.some((f) => f.id === "FND-1")],
  ["document", (now) => now.setDocuments((cur) => ({ ...cur, DOC: { documentId: "DOC", facilityId: "fac-1" } as DocumentDecision })), (now) => now.documents.DOC?.facilityId === "fac-1"],
];

describe.each(KINDS)("a %s", (kind, enter, shown) => {
  it("entered in 2, whose load failed, never goes to 1 on the way back; it is kept and saved in 2 once 2 loads", async () => {
    const { now, open } = start();
    await land("ENG-1");
    await open("ENG-2");
    await fail("ENG-2");
    act(() => enter(now()));
    await open("ENG-1");
    expect(shown(now())).toBe(false);
    await land("ENG-1");
    await settled();
    expect(sent).toEqual([]);

    await open("ENG-2");
    expect(shown(now())).toBe(true); // theirs, back on the screen at once
    expect(sent).toEqual([]); // and not saved before 2's own work is in
    await land("ENG-2");
    await settled();
    expect(new Set(sent.map((s) => s.split(" ").slice(0, 2).join(" ")))).toEqual(new Set([`ENG-2 ${kind}`]));
    expect(shown(now())).toBe(true);
    expect(held("ENG-1")).toEqual([]);
  });

  it("entered in 2 while its load is slow is saved in 2 when it lands, and only there", async () => {
    const { now, open } = start();
    act(() => enter(now())); // the very same entry in 1
    await land("ENG-1");
    await settled();
    expect(sent).toHaveLength(1);
    await open("ENG-2");
    expect(shown(now())).toBe(false);
    act(() => enter(now()));
    expect(sent).toHaveLength(1);
    await land("ENG-2");
    await settled();
    expect(sent).toHaveLength(2);
    expect(sent[1]).toMatch(new RegExp(`^ENG-2 ${kind} `));
    expect(shown(now())).toBe(true);
  });

  it("entered in 1, in 2 and in 3 with failures in between: each is saved in its own", async () => {
    const { now, open } = start();
    await fail("ENG-1");
    act(() => enter(now()));
    await open("ENG-2");
    await fail("ENG-2");
    expect(shown(now())).toBe(false);
    await open("ENG-3");
    act(() => enter(now()));
    await fail("ENG-3");
    await open("ENG-2");
    await land("ENG-2");
    await settled();
    expect(shown(now())).toBe(false);
    expect(sent).toEqual([]);
    for (const id of ["ENG-3", "ENG-1"]) {
      await open(id);
      await land(id);
      await settled();
      expect(shown(now())).toBe(true);
    }
    expect(sent.map((s) => s.split(" ")[0])).toEqual(["ENG-3", "ENG-1"]);
    expect(held("ENG-2")).toEqual([]);
  });

  it("whose save in 1 failed is sent to 1 again after the switch to 2, and is still there on the way back when that fails too", async () => {
    const { now, open } = start();
    await land("ENG-1");
    refuses = (id) => id === "ENG-1";
    act(() => enter(now()));
    await settled();
    expect(sent).toHaveLength(1);
    await open("ENG-2");
    await land("ENG-2");
    await settled();
    expect(sent).toHaveLength(2);
    expect(sent.every((s) => s.startsWith("ENG-1 "))).toBe(true);
    expect(shown(now())).toBe(false);
    refuses = () => false;
    await open("ENG-1");
    await land("ENG-1");
    await settled();
    expect(sent).toHaveLength(3);
    expect(sent[2]).toMatch(/^ENG-1 /);
    expect(held("ENG-1")).toHaveLength(1);
    expect(held("ENG-2")).toEqual([]);
    expect(shown(now())).toBe(true);
  });

  it("whose save fails only after 2 is open is kept for 1", async () => {
    const { now, open } = start();
    await land("ENG-1");
    holds = [];
    refuses = (id) => id === "ENG-1";
    act(() => enter(now()));
    await open("ENG-2");
    await land("ENG-2");
    await act(async () => holds!.forEach((go) => go()));
    await settled();
    expect(shown(now())).toBe(false);
    refuses = () => false;
    holds = null;
    await open("ENG-1");
    await land("ENG-1");
    await settled();
    expect(held("ENG-1")).toHaveLength(1);
    expect(held("ENG-2")).toEqual([]);
  });

  it("entered in 1 again before its work is back in waits for it, although 1 had loaded before", async () => {
    const { now, open } = start();
    await land("ENG-1");
    await open("ENG-2");
    await fail("ENG-2");
    await open("ENG-1");
    act(() => enter(now()));
    await settled();
    expect(now().sync.loaded).toBe(false);
    expect(sent).toEqual([]);
    await land("ENG-1");
    await settled();
    expect(sent).toHaveLength(1);
    expect(sent[0]).toMatch(/^ENG-1 /);
  });

  it("saved before the switch is not sent again on the way back", async () => {
    const { now, open } = start();
    await land("ENG-1");
    act(() => enter(now()));
    await settled();
    await open("ENG-2");
    await land("ENG-2");
    await open("ENG-1");
    await land("ENG-1");
    await settled();
    expect(sent).toHaveLength(1);
    expect(shown(now())).toBe(true);
  });
});

describe("what is on the screen of an engagement just opened", () => {
  it("is nothing of the one left: not while it loads, not when its load fails, not from an answer that comes late", async () => {
    server["ENG-1"] = new Map([["finding|F", { kind: "finding", id: "F", payload: { id: "F", sentence: "Theirs" } }], ["document|D", { kind: "document", id: "D", payload: { documentId: "D" } }]]);
    const { now, open } = start();
    await land("ENG-1");
    expect(now().store.findings).toHaveLength(1);
    expect(now().asks.map((a) => a.id)).toEqual(["ASK-ENG-1"]);
    const nothing = () => expect([now().store.findings, now().store.examinations, now().documents, now().asks]).toEqual([[], {}, {}, []]);
    await open("ENG-2");
    nothing();
    await fail("ENG-2");
    nothing();
    await open("ENG-1"); // slow this time
    await open("ENG-2");
    await act(async () => loads.filter((l) => l.id === "ENG-1").at(-1)!.land());
    nothing();
  });

  it("takes no name or time from a save of the same row in the one left", async () => {
    const { now, open } = start();
    await land("ENG-1");
    holds = [];
    act(() => now().store.recordExamination("vr:line"));
    await settled();
    await open("ENG-2");
    act(() => now().store.recordExamination("vr:line"));
    await act(async () => holds!.forEach((go) => go()));
    await settled();
    expect(now().store.examinations["vr:line"].examinedBy).toBeUndefined();
  });
});
