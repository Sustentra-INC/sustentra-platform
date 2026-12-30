/* @vitest-environment jsdom */
/** PRO-162: a stationary line on its own GWP set, in the results' fuel rows, their working and the named basis. */
import { cleanup, render, renderHook, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import { gwpBasis, type CalculationLine, type Recalculation } from "../api/recalculation";
import { StationaryFallback } from "../components/calc-trace/StationaryFallback";
import { useVerificationStore } from "../verification/verificationStore";
import live from "./fixtures/recalculationLive.json";
import panels from "./fixtures/stationaryPanelTraces.json";

afterEach(cleanup);

/** The live example with its natural gas line moved to IPCC AR6: 0.024 t CH₄ × (27 − 28) + 0.0024 t N₂O × (273 − 265). */
const EXTRA = 0.024 * (27 - 28) + 0.0024 * (273 - 265);
function moved(entries: object[]): Recalculation {
  const result = structuredClone(live) as unknown as Recalculation;
  const category = result.categories.stationary_combustion!;
  category.details = { ...category.details, line_gwp: entries as never };
  result.calculation_lines = [{ ...result.calculation_lines?.[0], key: "k", level2: "Natural gas", label: "Plant A" } as CalculationLine];
  return result;
}
const ENTRIES = [
  { line_key: "k", gas: "CH4", gwp: 27, gwp_set: "AR6", category_line: 0, co2e_t: 0.024 * (27 - 28) },
  { line_key: "k", gas: "N2O", gwp: 273, gwp_set: "AR6", category_line: 0, co2e_t: 0.0024 * (273 - 265) },
];
const gas = (result: Recalculation) => liveResultsFromRecalculation(result).lines.find((l) => l.id === "s1-stationary")!.facilities![0];

describe("a fuel row with a line on its own GWP set", () => {
  it("counts the CO₂e the line's set adds and says so in the working", () => {
    const plain = gas(moved([]));
    const row = gas(moved(ENTRIES));
    expect(row.recomputed! - plain.recomputed!).toBeCloseTo(EXTRA, 9);
    const how = (r: typeof row) => r.steps.at(-1)!.how.map((c) => c.text).join("");
    expect(how(row)).toBe(`${how(plain)} − 0.0048 tCO₂e (IPCC AR6 · Natural gas · Plant A)`);
  });

  it("counts a GWP typed on a line too, said apart", () => {
    const plain = gas(moved([]));
    const row = gas(moved([ENTRIES[0], { line_key: "k", gas: "N2O", gwp: 300, category_line: 0, co2e_t: 0.0024 * (300 - 265) }]));
    expect(row.recomputed! - plain.recomputed!).toBeCloseTo(-0.024 + 0.084, 9);
    expect(row.steps.at(-1)!.how.map((c) => c.text).join("")).toMatch(/265 − 0.024 tCO₂e \(IPCC AR6 · Natural gas · Plant A\) \+ 0.084 tCO₂e \(GWP 300 entered on the line\)$/);
  });

  it("leaves another fuel's entry, and one that names no fuel row, out of it", () => {
    const plain = gas(moved([]));
    expect(gas(moved([{ ...ENTRIES[0], category_line: 1 }, { ...ENTRIES[1], category_line: undefined }]))).toEqual(plain);
  });
});

describe("the GWP set the results name", () => {
  const line = (gwp_set?: CalculationLine["gwp_set"], results: unknown = {}) => ({ level2: "Natural gas", label: "Plant A", results, gwp_set }) as unknown as CalculationLine;
  const basis = (...calculation_lines: CalculationLine[]) => gwpBasis({ gwp_set: "AR5", gwp_label: "IPCC AR5", calculation_lines } as Recalculation);

  it("adds each line on another set, and nothing for a line on the same one or with no figure", () => {
    expect(basis(line())).toBe("IPCC AR5");
    expect(basis(line({ id: "AR6", scope_default: "AR5", chosen_by: "reviewer" }), line())).toBe("IPCC AR5; IPCC AR6 · Natural gas · Plant A");
    expect(basis(line({ id: "AR5", scope_default: "AR5", chosen_by: "reviewer" }))).toBe("IPCC AR5");
    expect(basis(line({ id: "AR6", scope_default: "AR5", chosen_by: "reviewer" }, null))).toBe("IPCC AR5");
  });

  it("shows the line's own set while its working can't be loaded", () => {
    const store = renderHook(() => useVerificationStore()).result.current;
    const own = { ...(Object.values(panels.lines)[0] as unknown as CalculationLine), gwp_set: { id: "AR4", scope_default: "AR5", chosen_by: "reviewer" as const } };
    render(<StationaryFallback line={own} extras={{ name: "k", totalName: "k", gwpSet: "IPCC AR5", accept: { key: "vr:calc:k", store } }} />);
    expect(screen.getByText("GWP set").parentElement?.textContent).toBe("GWP set IPCC AR4");
  });
});
