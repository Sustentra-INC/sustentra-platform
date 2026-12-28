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
import { engagementConfig } from "../fixtures/engagementConfig";
import { useVerificationStore } from "../verification/verificationStore";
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
  const screenFor = (focusLineKey?: string) => (
    <BackendVerificationResults engagement={{ ...engagementConfig, engagementId: result.engagement_id }} store={store} onSaveInputs={async () => {}} onError={() => false} focusLineKey={focusLineKey} />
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
});
