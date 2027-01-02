/* @vitest-environment jsdom */
/** Work kept while another engagement was open never replaces what a colleague changed meanwhile, and is never lost
 *  without a word. The server here stores like the real one: fields come back in another order, with who and when. */
import { act, cleanup, renderHook } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../api/workpaper", async (original) => ({
  ...(await original<typeof import("../api/workpaper")>()),
  loadWorkpaper: vi.fn(),
  saveWorkpaperItem: vi.fn(),
}));

import { loadWorkpaper, saveWorkpaperItem, type SavedWorkpaper, type WorkpaperKind } from "../api/workpaper";
import type { DocumentDecision } from "../types";
import type { Examination, Finding } from "../types/verification";
import { useVerificationStore } from "../verification/verificationStore";
import { useWorkpaperSync } from "../verification/useWorkpaperSync";

type Payload = Record<string, unknown>;
type Outcome = "ok" | "refused" | "lost";

/** What was said: a save that failed, or a kept change that gave way. */
let said: string[];
let server: Map<string, Payload>; // "ENG-1|finding|X"
let puts: { engagement: string; kind: WorkpaperKind; id: string; payload: Payload }[];
let loads: { id: string; land: () => void; fail: () => void }[];
/** How the next saves end, and where one waits: before the server stores it, or after, before its answer. */
let outcome: () => Outcome;
let waits: () => "no" | "before" | "after";
let held: (() => void)[];
let onStore: (engagement: string, key: string, payload: Payload) => void;

const reordered = (payload: Payload): Payload => Object.fromEntries(Object.entries(structuredClone(payload)).reverse());
const stamped = (kind: WorkpaperKind, payload: Payload, by: string): Payload => (kind === "document" ? reordered(payload) : { recordedBy: by, ...reordered(payload) });

function answer(engagement: string): SavedWorkpaper {
  const out: SavedWorkpaper = { asks: [], findings: [], examinations: {}, documents: {} };
  for (const [place, stored] of server) {
    const [of, kind, id] = place.split("|");
    if (of !== engagement) continue;
    const payload = structuredClone(stored);
    if (kind === "finding") out.findings.push(payload as unknown as Finding);
    else if (kind === "document") out.documents[id] = payload as unknown as DocumentDecision;
    else {
      const { dataPointId: _id, ...examination } = payload;
      void _id;
      out.examinations[id] = examination as unknown as Examination;
    }
  }
  return out;
}

beforeEach(() => {
  said = [];
  server = new Map();
  puts = [];
  loads = [];
  held = [];
  outcome = () => "ok";
  waits = () => "no";
  onStore = () => undefined;
  vi.mocked(loadWorkpaper).mockImplementation((id) => new Promise((resolve, reject) => loads.push({ id, land: () => resolve(answer(id)), fail: () => reject(new Error("load")) })));
  vi.mocked(saveWorkpaperItem).mockImplementation(async (engagement, kind, id, sent) => {
    const payload = structuredClone(sent) as Payload;
    puts.push({ engagement, kind, id, payload });
    const [ends, wait] = [outcome(), waits()];
    const hold = () => new Promise<void>((resolve) => held.push(resolve));
    if (wait === "before") await hold();
    if (ends === "refused") throw new Error("refused");
    const stored = stamped(kind, payload, "me");
    onStore(engagement, `${kind}|${id}`, payload);
    server.set(`${engagement}|${kind}|${id}`, stored);
    if (wait === "after") await hold();
    if (ends === "lost") throw new Error("lost");
    return { kind, item_key: id, payload: structuredClone(stored) } as never;
  });
});
afterEach(cleanup);

const noAsks = () => undefined; // one function, as the app gives: a new one each time would load again
function useSynced(engagementId: string) {
  const store = useVerificationStore({}, [], "M. Osei");
  const [documents, setDocuments] = useState<Record<string, DocumentDecision>>({});
  const sync = useWorkpaperSync({
    enabled: true, engagementId, findings: store.findings, examinations: store.examinations, documents,
    replaceAsks: noAsks, replaceVerification: store.replaceAll, replaceDocuments: setDocuments,
    onSaved: (kind, id, stored) => void ((kind === "finding" || kind === "examination") && store.applyStored(kind, id, stored)),
    onError: (error) => void said.push((error as Error).message),
    onDropped: () => void said.push("dropped"),
  });
  return { store, documents, setDocuments, sync };
}
type Screen = ReturnType<typeof useSynced>;

/** Each kind: one item saying `text`, how a person enters it, and what the screen and the server say. */
interface Kind {
  kind: WorkpaperKind;
  field: string;
  item: (id: string, text: string) => Payload;
  aside: Payload;
  enter: (now: Screen, id: string, text: string) => void;
  shown: (now: Screen, id: string) => unknown;
}
const KINDS: Kind[] = [
  {
    kind: "finding",
    field: "sentence",
    item: (id, sentence) => ({ id, sentence, status: "Open" }),
    aside: { status: "Withdrawn" },
    enter: ({ store }, id, sentence) => {
      const has = store.findings.find((f) => f.id === id) ?? ({ id, status: "Open" } as Finding);
      store.replaceAll(store.examinations, [...store.findings.filter((f) => f.id !== id), { ...has, sentence }]);
    },
    shown: (now, id) => now.store.findings.find((f) => f.id === id)?.sentence,
  },
  {
    kind: "examination",
    field: "note",
    item: (dataPointId, note) => ({ dataPointId, examinationState: "examined_no_exceptions", nextActionWith: "none", note }),
    aside: { examinationState: "not_examined" },
    enter: ({ store }, id, note) => store.replaceAll({ ...store.examinations, [id]: { ...(store.examinations[id] ?? { examinationState: "examined_no_exceptions", nextActionWith: "none" }), note } as Examination }, store.findings),
    shown: (now, id) => now.store.examinations[id]?.note,
  },
  {
    kind: "document",
    field: "note",
    item: (documentId, note) => ({ documentId, disposition: "in_use", note }),
    aside: { disposition: "withdrawn" },
    enter: (now, id, note) => now.setDocuments((cur) => ({ ...cur, [id]: { ...(cur[id] ?? { documentId: id, disposition: "in_use" }), note } as DocumentDecision })),
    shown: (now, id) => now.documents[id]?.note,
  },
];

const settled = () => act(async () => void (await new Promise((resolve) => setTimeout(resolve, 0))));
const land = async (id: string) => {
  await act(async () => loads.filter((l) => l.id === id).at(-1)!.land());
  await settled();
};
const fail = (id: string) => act(async () => loads.filter((l) => l.id === id).at(-1)!.fail());
const release = async () => {
  await act(async () => held.splice(0).forEach((go) => go()));
  await settled();
};
function start() {
  const hook = renderHook(({ id }) => useSynced(id), { initialProps: { id: "ENG-1" } });
  return { now: () => hook.result.current, open: (id: string) => act(async () => hook.rerender({ id })) };
}

type Row = { row: string; saidThen: string[]; mineReached: boolean; unseen?: boolean; leave: (app: ReturnType<typeof start>, enter: () => void) => Promise<void> };
const ROWS: Row[] = [
  { row: "its save failed", saidThen: ["refused"], mineReached: false, leave: async ({ open }, enter) => {
    await land("ENG-1");
    outcome = () => "refused";
    enter();
    await settled();
    await open("ENG-2");
  } },
  { row: "its save failed only after leaving", saidThen: ["refused"], mineReached: false, leave: async ({ open }, enter) => {
    await land("ENG-1");
    outcome = () => "refused";
    waits = () => "before";
    enter();
    await settled();
    await open("ENG-2");
    await release();
  } },
  { row: "its save was stored and the answer lost", saidThen: ["lost"], mineReached: false, leave: async ({ open }, enter) => {
    await land("ENG-1");
    outcome = () => "lost";
    enter();
    await settled();
    await open("ENG-2");
  } },
  { row: "its save is stored and still unanswered on the way back", saidThen: [], mineReached: true, leave: async ({ open }, enter) => {
    await land("ENG-1");
    waits = () => "after";
    enter();
    await settled();
    await open("ENG-2");
  } },
  { row: "it was entered while the load had failed", saidThen: ["load"], mineReached: false, unseen: true, leave: async ({ open }, enter) => {
    await fail("ENG-1");
    enter();
    await settled();
    await open("ENG-2");
  } },
];
const cases = KINDS.flatMap((k) => ROWS.map((row): [string, string, Kind, Row] => [k.kind, row.row, k, row]));

describe.each(cases)("a %s kept because %s", (_kind, _row, k, row) => {
  const at = `ENG-1|${k.kind}|X`;
  const mine = () => puts.filter((p) => p.payload[k.field] === "mine");
  const back = async (app: ReturnType<typeof start>) => {
    await land("ENG-2");
    [outcome, waits] = [() => "ok", () => "no"];
    await app.open("ENG-1");
    await release();
    await land("ENG-1");
  };

  it.each([["changed", {}], ["set aside", k.aside]])("leaves what a colleague %s meanwhile, and says mine wasn't saved", async (_what, aside) => {
    server.set(at, k.item("X", "before"));
    const app = start();
    await row.leave(app, () => act(() => k.enter(app.now(), "X", "mine")));
    const sent = puts.length;
    const theirs = { ...k.item("X", "theirs"), ...aside };
    server.set(at, theirs);
    await back(app);
    expect(server.get(at)).toBe(theirs);
    expect(k.shown(app.now(), "X")).toBe("theirs");
    expect(puts).toHaveLength(sent);
    // Saved first and changed by the colleague after that: nothing of mine was lost, so nothing is said.
    expect(said).toEqual([...row.saidThen, ...(row.mineReached ? [] : ["dropped"])]);
  });

  it("leaves one a colleague made where there was none", async () => {
    const app = start();
    await row.leave(app, () => act(() => k.enter(app.now(), "X", "mine")));
    const theirs = k.item("X", "theirs");
    server.set(at, theirs);
    await back(app);
    expect(server.get(at)).toBe(theirs);
    expect(said).toEqual([...row.saidThen, ...(row.mineReached ? [] : ["dropped"])]);
  });

  it.each(row.unseen ? [["nothing was there", false]] : [["nothing was there", false], ["nobody changed it", true]])("is saved when %s, and nothing is lost", async (_when, before) => {
    if (before) server.set(at, k.item("X", "before"));
    const app = start();
    await row.leave(app, () => act(() => k.enter(app.now(), "X", "mine")));
    await back(app);
    expect(server.get(at)?.[k.field]).toBe("mine");
    expect(k.shown(app.now(), "X")).toBe("mine");
    expect(said).toEqual(row.saidThen);
    expect(mine().every((p) => p.engagement === "ENG-1")).toBe(true);
    // Sent again only when the server did not have it.
    expect(mine()).toHaveLength(row.saidThen[0] === "refused" ? 2 : 1);
  });

  it("changed again before its engagement is back in, still gives way to the colleague's", async () => {
    server.set(at, k.item("X", "before"));
    const app = start();
    await row.leave(app, () => act(() => k.enter(app.now(), "X", "mine")));
    const theirs = k.item("X", "theirs");
    server.set(at, theirs);
    await land("ENG-2");
    [outcome, waits] = [() => "ok", () => "no"];
    await app.open("ENG-1");
    await release();
    act(() => k.enter(app.now(), "X", "mine, longer"));
    await land("ENG-1");
    expect(server.get(at)).toBe(theirs);
    expect(said).toEqual([...row.saidThen, "dropped"]);
  });
});

describe.each(KINDS.map((k): [string, Kind] => [k.kind, k]))("a %s", (_kind, k) => {
  const at = `ENG-1|${k.kind}|X`;

  it("entered while an ordinary load is slow is saved over what the load brings, as before", async () => {
    server.set(at, k.item("X", "before"));
    const app = start();
    act(() => k.enter(app.now(), "X", "mine"));
    await land("ENG-1");
    expect(server.get(at)?.[k.field]).toBe("mine");
    expect(said).toEqual([]);
  });

  it("entered where the last copy was seen on an earlier visit is saved if that copy is still there", async () => {
    server.set(at, k.item("X", "before"));
    const app = start();
    await land("ENG-1");
    await app.open("ENG-2");
    await app.open("ENG-1");
    await fail("ENG-1");
    act(() => k.enter(app.now(), "X", "mine"));
    await app.open("ENG-2");
    await app.open("ENG-1");
    await land("ENG-1");
    expect(server.get(at)?.[k.field]).toBe("mine");
    expect(said).toEqual(["load"]);
  });

  it("saved twice quickly lands in the order it was entered", async () => {
    const app = start();
    await land("ENG-1");
    waits = () => "before";
    act(() => k.enter(app.now(), "X", "first"));
    await settled();
    waits = () => "no";
    act(() => k.enter(app.now(), "X", "second"));
    await settled();
    await release();
    expect(puts.map((p) => p.payload[k.field])).toEqual(["first", "second"]);
    expect(server.get(at)?.[k.field]).toBe("second");
  });

  it.each([["one newer text", ["second"]], ["several newer texts", ["second", "third", "fourth"]]])("whose save never gets an answer does not hold back %s: sent after the wait, the last one stands", async (_what, newer) => {
    const app = start();
    await land("ENG-1");
    waits = () => "before";
    act(() => k.enter(app.now(), "X", "first"));
    await settled();
    waits = () => "no";
    vi.useFakeTimers();
    try {
      for (const v of newer) await act(async () => k.enter(app.now(), "X", v));
      await act(() => vi.advanceTimersByTimeAsync(4999));
      expect(puts.map((p) => p.payload[k.field])).toEqual(["first"]);
      await act(() => vi.advanceTimersByTimeAsync(1));
      expect(puts.map((p) => p.payload[k.field])).toEqual(["first", ...newer]);
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
    expect(server.get(at)?.[k.field]).toBe(newer.at(-1));
    expect(k.shown(app.now(), "X")).toBe(newer.at(-1));
    expect(said).toEqual([]);
  });

  it("whose save is answered within the wait is followed at once by the newer one, and no timer is left", async () => {
    const app = start();
    await land("ENG-1");
    waits = () => "before";
    act(() => k.enter(app.now(), "X", "first"));
    await settled();
    waits = () => "no";
    vi.useFakeTimers();
    try {
      await act(async () => k.enter(app.now(), "X", "second"));
      await act(() => vi.advanceTimersByTimeAsync(3000));
      expect(puts).toHaveLength(1);
      await act(async () => held.splice(0).forEach((go) => go()));
      await act(() => vi.advanceTimersByTimeAsync(0));
      expect(puts.map((p) => p.payload[k.field])).toEqual(["first", "second"]);
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
    expect(server.get(at)?.[k.field]).toBe("second");
  });

  it("whose save hangs does not keep its engagement shut: it loads after a few seconds", async () => {
    const app = start();
    await land("ENG-1");
    waits = () => "before";
    act(() => k.enter(app.now(), "X", "mine"));
    await settled();
    await app.open("ENG-2");
    vi.useFakeTimers();
    try {
      await app.open("ENG-1");
      expect(loads.at(-1)!.id).toBe("ENG-2");
      await act(() => vi.advanceTimersByTimeAsync(5000));
      expect(loads.at(-1)!.id).toBe("ENG-1");
    } finally {
      vi.useRealTimers();
    }
    waits = () => "no";
    await land("ENG-1");
    expect(k.shown(app.now(), "X")).toBe("mine");
    await release();
    expect(server.get(at)?.[k.field]).toBe("mine");
    expect(said).toEqual([]);
  });
});

it("a document put back keeps where a colleague moved it: a move is not a change to what I entered", async () => {
  const doc = KINDS[2];
  server.set("ENG-1|document|X", { ...doc.item("X", "before"), placements: [{ from: "a", to: "b" }] });
  const app = start();
  await land("ENG-1");
  outcome = () => "refused";
  act(() => doc.enter(app.now(), "X", "mine"));
  await settled();
  await app.open("ENG-2");
  outcome = () => "ok";
  const placements = [{ from: "a", to: "b" }, { from: "b", to: "c" }];
  server.set("ENG-1|document|X", { ...doc.item("X", "before"), placements });
  await app.open("ENG-1");
  await land("ENG-1");
  expect(app.now().documents.X).toMatchObject({ note: "mine", placements });
  expect(said).toEqual(["refused"]);
});

/** A small seeded generator, so a failing run can be run again. */
const random = (seed: number) => () => {
  seed = (seed + 0x6d2b79f5) | 0;
  let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
};

const ENGAGEMENTS = ["ENG-1", "ENG-2", "ENG-3"];

/** One person switching, editing and losing connections, with or without a second person editing the same items. */
async function run(seed: number, colleague: boolean) {
  const next = random(seed);
  const pick = <T,>(of: readonly T[]): T => of[Math.floor(next() * of.length)];
  let clock = 0;
  const visits: { id: string; landed: number | null }[] = [{ id: "ENG-1", landed: null }];
  const mine = new Map<string, { engagement: string; key: string; at: number; visit: number; stored: boolean }>();
  const theirs = new Map<string, number>(); // the time of each of the colleague's changes, by its text
  const saidAt: number[] = [];
  const wrong: string[] = [];
  const text = (payload: Payload | undefined, key: string) => payload?.[KINDS.find((k) => key.startsWith(k.kind))!.field] as string;
  onStore = (engagement, key, payload) => {
    const v = text(payload, key);
    const entry = mine.get(v);
    const over = text(server.get(`${engagement}|${key}`), key);
    if (!entry || entry.engagement !== engagement || entry.key !== key) wrong.push(`${v} went to ${engagement}`);
    if (entry) entry.stored = true;
    // Sent on a later visit than it was entered on, over a colleague's change that no load had brought by the time it was
    // left, and that this visit's load did bring. (A change made after that load is the gap every save has.)
    const c = theirs.get(over);
    const visit = visits.at(-1)!;
    const known = Math.max(-1, ...visits.slice(0, (entry?.visit ?? 0) + 1).map((x) => (x.id === engagement ? (x.landed ?? -1) : -1)));
    if (entry && c !== undefined && visits.length - 1 > entry.visit && visit.id === engagement && visit.landed !== null && c < visit.landed && c > known) wrong.push(`${v} replaced ${over}`);
  };
  outcome = () => pick(["ok", "ok", "refused", "lost"] as const);
  waits = () => pick(["no", "no", "before", "after"] as const);
  const app = start();
  const pushed = said.push.bind(said);
  said.push = (...what) => {
    if (what.some((w) => w !== "load")) saidAt.push(clock);
    return pushed(...what);
  };
  const landNow = async () => {
    const visit = visits.at(-1)!;
    const load = loads.at(-1);
    if (!load || load.id !== visit.id) return;
    visit.landed ??= ++clock;
    await land(visit.id);
  };
  const open = async (id: string) => {
    if (visits.at(-1)!.id === id) return;
    visits.push({ id, landed: null });
    await app.open(id);
  };
  for (let step = 0; step < 40; step += 1) {
    clock += 1;
    const k = pick(KINDS);
    const key = `${k.kind}|${pick(["X", "Y"])}`;
    const what = next();
    if (what < 0.35) {
      const visit = visits.at(-1)!;
      const v = `mine ${clock}`;
      mine.set(v, { engagement: visit.id, key, at: clock, visit: visits.length - 1, stored: false });
      act(() => k.enter(app.now(), key.split("|")[1], v));
      if (next() < 0.7) await settled(); // else the next thing happens before the save is answered
    } else if (what < 0.5) {
      if (!colleague) continue;
      const v = `theirs ${clock}`;
      theirs.set(v, clock);
      server.set(`${pick(ENGAGEMENTS)}|${key}`, { ...k.item(key.split("|")[1], v), ...(next() < 0.3 ? k.aside : {}) });
    } else if (what < 0.7) await open(pick(ENGAGEMENTS));
    else if (what < 0.85) await landNow();
    else if (what < 0.9 && visits.at(-1)!.landed === null && loads.at(-1)?.id === visits.at(-1)!.id) await fail(visits.at(-1)!.id);
    else {
      await act(async () => held.splice(Math.floor(next() * held.length), 1).forEach((go) => go()));
      await settled();
    }
  }
  // Everything works again, and each engagement is opened once more.
  [outcome, waits] = [() => "ok", () => "no"];
  for (const id of ["ENG-4", ...ENGAGEMENTS, "ENG-4"]) {
    clock += 1;
    await open(id);
    while (held.length) await release();
    await landNow();
  }
  const last = new Map([...mine].map(([v, entry]) => [`${entry.engagement}|${entry.key}`, { v, ...entry }]));
  for (const [place, entry] of last) {
    const there = text(server.get(place), entry.key);
    if (there === entry.v) continue;
    if (!colleague) wrong.push(`${entry.v} lost: the server has ${there}`);
    else if (!theirs.has(there)) wrong.push(`${entry.v} gave way to ${there}, an older one of mine`);
    else if (!entry.stored && !saidAt.some((at) => at >= entry.at)) wrong.push(`${entry.v} dropped without a word`);
  }
  for (const [place, payload] of server) {
    const [engagement, ...key] = place.split("|");
    const v = text(payload, key.join("|"));
    if (mine.has(v) && mine.get(v)!.engagement !== engagement) wrong.push(`${v} is in ${engagement}`);
  }
  cleanup();
  return { wrong, puts: puts.length, theirs: theirs.size, dropped: said.filter((s) => s === "dropped").length };
}

describe("random switching, editing and failures", () => {
  const RUNS = Number(process.env.RUNS ?? 60);
  it.each([["with a colleague editing the same items", true], ["alone", false]])("%s: nothing goes astray", async (_name, colleague) => {
    const wrong: string[] = [];
    let [sent, changed, dropped] = [0, 0, 0];
    for (let seed = 1; seed <= RUNS; seed += 1) {
      [said, server, puts, loads, held] = [[], new Map(), [], [], []];
      const result = await run(seed, colleague);
      wrong.push(...result.wrong.map((w) => `run ${seed}: ${w}`));
      sent += result.puts;
      changed += result.theirs;
      dropped += result.dropped;
    }
    expect(wrong).toEqual([]);
    expect(sent).toBeGreaterThan(RUNS * 5);
    if (colleague) {
      expect(changed).toBeGreaterThan(RUNS);
      expect(dropped).toBeGreaterThan(0);
    } else expect(dropped).toBe(0);
  }, 120_000);
});
