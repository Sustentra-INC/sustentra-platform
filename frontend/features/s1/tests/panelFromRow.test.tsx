/* @vitest-environment jsdom */
import { cleanup, fireEvent, render, renderHook, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const server = vi.hoisted(() => ({ result: null as unknown }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => Promise.resolve(path.startsWith("/reference") ? { reported_data_points: [] } : path.endsWith("/trace") ? { line_key: "", trace: null } : server.result)),
}));

import type { CalculationLine, CalcUnplaced, Recalculation } from "../api/recalculation";
import { BackendVerificationResults } from "../components/BackendVerificationResults";
import { NotesContext, type NotesApi } from "../components/Notes";
import { engagementConfig } from "../fixtures/engagementConfig";
import { useVerificationStore } from "../verification/verificationStore";
import { summaryKey } from "../api/comments";
import calcLines from "./fixtures/calculationLines.json";
import liveExample from "./fixtures/recalculationLive.json";

afterEach(cleanup);

const LINES = calcLines as unknown as CalculationLine[];
const ELECTRICITY = LINES.find((l) => l.counts_toward === "purchased_energy")!;
const line = (over: Partial<CalculationLine>): CalculationLine => ({ ...structuredClone(ELECTRICITY), ...over });
const FUGITIVE = line({ key: "s1:fugitive:r-410a:fac-1", scope: "s1", category: "fugitive", counts_toward: "fugitive", level2: "R-410A", level2_key: "r-410a", label: "Cold store" });
const STEAM = line({ key: "s2:purchased_energy:steam:fac-1", counts_toward: "steam", level2: "Steam", level2_key: "steam", label: "Boiler house" });

/** Nothing reported and nothing calculated for the category: its row says why instead of showing figures. */
function emptied(result: Recalculation, prefix: string, category: keyof Recalculation["categories"]) {
  for (const [key, node] of Object.entries(result.rollup!.nodes)) if (key.startsWith(prefix)) Object.assign(node, { co2e_t: null, status: "not_available", missing: [] });
  for (const out of result.rollup!.final_outputs) if (out.key.startsWith(prefix)) Object.assign(out, { reported: null, recalculated: null, status: "no_evidence", reason: "no_evidence" });
  result.categories[category] = null;
}

async function show(lines: CalculationLine[], props: { focusLineKey?: string; unplaced?: CalcUnplaced[]; empty?: boolean } = {}) {
  const result = structuredClone(liveExample) as unknown as Recalculation;
  result.calculation_lines = lines;
  result.calculation_unplaced = props.unplaced ?? [];
  if (props.empty) {
    emptied(result, "fugitive", "fugitive_refrigerants");
    emptied(result, "purchased_steam", "purchased_steam_location_based");
  }
  server.result = result;
  const store = renderHook(() => useVerificationStore()).result.current;
  const counts = new Map([[summaryKey({ target_type: "verification_block", target_key: "purchased_energy:solar contract" }), 2]]);
  const screenFor = (focusLineKey?: string) => (
    <NotesContext.Provider value={{ api: {} as NotesApi, counts, me: { userId: "u", isAdmin: false }, onChanged: () => {} }}>
    <BackendVerificationResults engagement={{ ...engagementConfig, engagementId: result.engagement_id }} store={store} onSaveInputs={async () => {}} onError={() => false} focusLineKey={focusLineKey} />
    </NotesContext.Provider>
  );
  const view = render(screenFor(props.focusLineKey));
  const boxes = await screen.findByRole("region", { name: "Reported vs recomputed" });
  const openBox = (name: RegExp) => {
    const head = within(boxes).getAllByRole("button", { name }).find((b) => b.hasAttribute("aria-controls"))!;
    if (head.getAttribute("aria-expanded") !== "true") fireEvent.click(head);
  };
  return { boxes, openBox, focus: (key: string) => view.rerender(screenFor(key)) };
}
const drawer = () => document.querySelector<HTMLElement>(".s1-vw-panel")!;

describe("the calculation is in the right-hand panel only (V1)", () => {
  it("draws no list of lines under the boxes", async () => {
    await show([...LINES, FUGITIVE, STEAM]);
    expect(screen.queryByRole("region", { name: "Calculation by line" })).toBeNull();
    expect(document.querySelector(".s1-cp-lines")).toBeNull();
  });

  it("opens fugitive and steam lines from their rows, also when nothing is reported or calculated yet", async () => {
    const { boxes, openBox } = await show([FUGITIVE, STEAM], { empty: true });
    fireEvent.click(within(boxes).getByRole("button", { name: "Fugitive emissions" }));
    expect(within(drawer()).getByRole("button", { name: /^Cold store/ })).toBeTruthy();
    openBox(/Scope 2.*location-based/i);
    fireEvent.click(within(boxes).getAllByRole("button", { name: "Steam" })[0]);
    expect(within(drawer()).getByRole("button", { name: /^Boiler house/ })).toBeTruthy();
    expect(drawer().classList.contains("s1-vw-panel--wide")).toBe(true); // room for the line's Examined, sign-off and notes
    for (const name of ["Record examination", "Register finding"]) expect(within(drawer()).getAllByRole("button", { name }).length).toBeGreaterThan(0);
  });

  it("does not open a row that has nothing to show", async () => {
    const { boxes } = await show([STEAM], { empty: true });
    expect(within(boxes).queryByRole("button", { name: "Fugitive emissions" })).toBeNull();
  });

  it("opens the panel on the line a link points at, again when the link changes", async () => {
    const { focus } = await show([...LINES, STEAM], { focusLineKey: STEAM.key });
    expect(within(drawer()).getByRole("button", { name: /^Boiler house/ }).getAttribute("aria-expanded")).toBe("true");
    focus(ELECTRICITY.key);
    expect(within(drawer()).queryByRole("button", { name: /^Boiler house/ })).toBeNull();
    expect(within(drawer()).getByRole("button", { name: new RegExp(`^${ELECTRICITY.label}`) }).getAttribute("aria-expanded")).toBe("true");
  });

  it("finds a renamed energy type by its key, and lists records on no line", async () => {
    const unplaced = { ...structuredClone(ELECTRICITY), key: null, company: null, reason: "no_facility", target: null, label: "Loose bill" } as unknown as CalcUnplaced;
    await show([line({ level2: "Grid power", label: "Mill" })], { focusLineKey: ELECTRICITY.key, unplaced: [unplaced] });
    expect(within(drawer()).getByRole("button", { name: /^Mill/ })).toBeTruthy();
    fireEvent.click(within(drawer()).getByRole("button", { name: /Not on a calculation line · 1/ }));
    expect(drawer().textContent).toContain("Loose bill");
  });

  const SOLAR = line({ key: "s2:purchased_energy:solar-contract:fac-stl", level2: "Solar contract", level2_key: "solar contract", label: "St Louis Plant", results: { ...structuredClone(ELECTRICITY.results!), total_co2e_t: 1131.3 } });

  it("draws every energy type of the Electricity row, each with its name and Note button, and opens a link to the second (B3)", async () => {
    const { focus } = await show([ELECTRICITY, SOLAR], { focusLineKey: SOLAR.key });
    const own = within(drawer());
    expect(own.getByRole("button", { name: /^St Louis Plant/ }).getAttribute("aria-expanded")).toBe("true");
    expect(own.getByRole("button", { name: new RegExp(`^${ELECTRICITY.label}`) }).getAttribute("aria-expanded")).toBe("false");
    for (const name of ["Scope 2 › Purchased electricity", "Scope 2 › Purchased solar contract"]) expect(own.getByRole("heading", { name })).toBeTruthy();
    expect(own.getAllByRole("button", { name: "Add a note on Scope 2 › Purchased electricity" })).toHaveLength(1);
    expect(own.getAllByRole("button", { name: "2 notes on Scope 2 › Purchased solar contract" })).toHaveLength(1); // a note saved before
    expect(drawer().querySelectorAll(".s1-cp-lines > tbody > .s1-vw-total")).toHaveLength(1); // the row's own total, once, under all its lines
    focus(ELECTRICITY.key);
    expect(own.getByRole("button", { name: new RegExp(`^${ELECTRICITY.label}`) }).getAttribute("aria-expanded")).toBe("true");
  });

  it("lists on a row's panel every line that counts on it", async () => {
    const all = [...LINES, FUGITIVE, STEAM, SOLAR, line({ key: "s2:purchased_energy:wind:fac-1", level2: "Wind", level2_key: "wind", label: "Wind site" }),
      ...["Heating", "Cooling"].map((name) => line({ key: `s2:purchased_energy:${name}:fac-1`, level2: name, level2_key: name.toLowerCase(), label: `${name} site` }))];
    const { focus } = await show(all, { focusLineKey: all[0].key });
    const listed = () => [...drawer().querySelectorAll(".s1-cp-lines tr.s1-vw-row .s1-vw-rowbtn")].map((b) => b.textContent!.split(" · ")[0]);
    const seen: string[] = [];
    for (const l of all) {
      focus(l.key);
      expect(listed(), l.key).toContain(l.label);
      expect(drawer().querySelector(`.s1-cp-lines [aria-expanded="true"]`)!.textContent, l.key).toContain(l.label);
      seen.push(...listed());
    }
    expect(new Set(seen)).toEqual(new Set(all.map((l) => l.label)));
  });

  const energy = (name: string, tonnes: number) =>
    line({ key: `s2:purchased_energy:${name.toLowerCase()}:fac-1`, level2: name, level2_key: name.toLowerCase(), label: `${name} site`, results: { ...structuredClone(ELECTRICITY.results!), total_co2e_t: tonnes } });
  const tonnes = (text: string | null) => Number(text!.replace(/,/g, ""));

  it.each([
    ["beside an electricity line", [energy("Electricity", 100), energy("Heating", 48.1), energy("Cooling", 200)]],
    ["with no other electricity line", [energy("Heating", 148.1), energy("Cooling", 200)]],
  ])("lists an electricity bill on a Heating or Cooling line under Electricity, whose total counts it, %s (B4)", async (_name, all) => {
    const { boxes, openBox, focus } = await show([...all, line({ ...STEAM, results: { ...structuredClone(ELECTRICITY.results!), total_co2e_t: 83 } })]);
    openBox(/Scope 2.*location-based/i);
    const seen: string[] = [];
    for (const name of ["Electricity", "Steam", "Heating", "Cooling"]) {
      const row = within(boxes).queryAllByRole("button", { name })[0];
      if (!row) continue;
      fireEvent.click(row);
      const rows = [...drawer().querySelectorAll(".s1-cp-lines tr.s1-vw-row")];
      if (!rows.length) continue;
      const header = /Recomputed ([\d,.]+)/.exec(drawer().querySelector(".s1-vw-summary")!.textContent!)![1];
      expect(Math.abs(rows.reduce((sum, r) => sum + tonnes(r.children[4].textContent), 0) - tonnes(header)), name).toBeLessThan(0.6); // the header is in whole tonnes
      seen.push(...rows.map((r) => r.querySelector(".s1-vw-rowbtn")!.textContent!.split(" · ")[0]));
    }
    expect(seen.sort()).toEqual([...all.map((l) => l.label), "Boiler house"].sort()); // each once
    for (const l of all) {
      focus(l.key);
      expect(drawer().getAttribute("aria-label")).toContain("Electricity");
      expect(drawer().querySelector(`.s1-cp-lines [aria-expanded="true"]`)!.textContent).toContain(l.label);
    }
    // Electricity's own comparison: the client's reported total and whether it differs.
    expect(drawer().querySelector(".s1-vw-summary")!.textContent).toContain("Reported 348");
  });

  it("gives the keyboard focus back to the row when the panel closes", async () => {
    const { boxes } = await show([FUGITIVE, STEAM], { empty: true });
    for (const close of [() => fireEvent.click(within(drawer()).getByRole("button", { name: "Close calculation" })), () => fireEvent.keyDown(window, { key: "Escape" })]) {
      const row = within(boxes).getByRole("button", { name: "Fugitive emissions" });
      fireEvent.click(row);
      within(drawer()).getByRole("button", { name: "Close calculation" }).focus();
      close();
      expect(drawer()).toBeNull();
      expect(document.activeElement).toBe(row);
    }
  });

  it("says a figure that is not there is not calculated", async () => {
    const { boxes } = await show([FUGITIVE], { empty: true });
    fireEvent.click(within(boxes).getByRole("button", { name: "Fugitive emissions" }));
    expect(drawer().querySelector(".s1-vw-summary")!.textContent).toContain("Recomputed Not calculated");
  });
});
