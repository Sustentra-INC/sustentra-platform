/* @vitest-environment jsdom */
import { fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const responses = vi.hoisted(() => ({ byPath: {} as Record<string, unknown> }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => Promise.resolve(responses.byPath[path])),
}));

import { api } from "../../../lib/api";
import type { CalculationLine, Recalculation, RecalculationReference } from "../api/recalculation";
import { BackendVerificationResults } from "../components/BackendVerificationResults";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EngagementConfig } from "../types";
import { examinationKey } from "../utils/verificationTable";
import { useVerificationStore } from "../verification/verificationStore";
import calcLines from "./fixtures/calculationLines.json";
import liveExample from "./fixtures/recalculationLive.json";

/*
 * The backend's calculation_lines (Task 2) are mocked: a stationary line with a company side
 * (650,000 therms → 65,000 MMBtu), a mobile diesel group with distance rows, and a purchased
 * electricity line at a 60% consolidated share. Every number below is read off the response.
 */
const LINES = calcLines as unknown as CalculationLine[];
const STATIONARY = "s1:stationary:natural-gas:fac-kc01";

const RESULT = { ...(liveExample as unknown as Recalculation), engagement_id: "ENG-1", calculation_lines: LINES } as unknown as Recalculation;
const REFERENCE: RecalculationReference = {
  dataset: "EPA GHG Emission Factors Hub 2025",
  gwp_sets: ["AR4", "AR5", "AR6"],
  default_gwp_set: "AR5",
  egrid_subregions: [{ egrid_subregion: "NYUP", name: "NPCC Upstate NY" }],
  stationary_fuels: ["Natural Gas"],
  mobile_fuels: ["Diesel Fuel"],
  reported_data_points: [{ key: "scope1_total", label: "Scope 1 (Total)", workbook_row: 22, unit: "t CO2e" }],
};
const ENGAGEMENT: EngagementConfig = {
  ...engagementConfig,
  engagementId: "ENG-1",
  engagementTeam: [{ name: "Dana", login: "dana@verifier.test" }],
  signedInLogin: "dana@verifier.test",
  signedInName: "Dana",
};

const recalcCalls = () => vi.mocked(api).mock.calls.filter(([path]) => path === "/engagements/ENG-1/recalculation").length;

function renderScreen(props: Partial<React.ComponentProps<typeof BackendVerificationResults>> = {}, engagement = ENGAGEMENT) {
  responses.byPath["/engagements/ENG-1/recalculation"] = RESULT;
  responses.byPath["/reference/recalculation"] = REFERENCE;
  const store = renderHook(() => useVerificationStore()).result;
  const view = render(
    <BackendVerificationResults
      engagement={engagement}
      store={store.current}
      onSaveInputs={async () => {}}
      onError={() => false}
      {...props}
    />
  );
  return { store, view };
}

const OPEN_LINE = () => screen.getByRole("button", { name: /Kent Cannery/ });

/** A click on the Stationary combustion row of the Scope 1 table opens the panel. */
async function panelRegion() {
  if (!screen.queryByRole("region", { name: "Calculation by line" })) {
    const category = await screen.findByText("Stationary combustion", { selector: ".s1-vw-cat" });
    fireEvent.click(category.closest("tr")!);
  }
  return screen.findByRole("region", { name: "Calculation by line" });
}

describe("the stationary calculation panel in Verification results", () => {
  it("has the header, the lines table and the close button of Claire's design", async () => {
    renderScreen();
    const region = await panelRegion();
    expect(within(region).getByRole("heading", { name: "Scope 1 › Stationary combustion" })).toBeTruthy();
    // The header takes its figures from the live results line, not a sum made here.
    expect(region.textContent).toContain("1,250.0");
    expect(region.textContent).toContain("1,274.7");
    expect(region.textContent).toContain("+24.7");
    // The design shows figures only: no status words, no percentages.
    expect(region.textContent).not.toMatch(/tolerance|inputs incomplete|Not compared/);
    expect(within(region).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Fuel",
      "Facility · unit",
      "Reported (mtCO₂e)",
      "Recomputed (mtCO₂e)",
      "Difference",
    ]);
    const row = OPEN_LINE().closest("tr")!;
    expect(row.textContent).toContain("Natural gas");
    expect(row.textContent).toContain("Metered bills");
    expect(row.textContent).toContain("3,300.0");
    expect(row.textContent).toContain("3,452.4");
    expect(row.textContent).toContain("+152.4");
    expect(row.textContent).not.toContain("%");
    // No Examined column and no Total row: neither is in the design.
    expect(row.textContent).not.toContain("Not examined");
    expect(within(region).queryByText("Total")).toBeNull();
  });

  it("opens only from the Stationary combustion row, with no panel before it is clicked", async () => {
    renderScreen();
    await screen.findByText("Stationary combustion", { selector: ".s1-vw-cat" });
    expect(screen.queryByRole("region", { name: "Calculation by line" })).toBeNull();
    expect(screen.queryByRole("complementary")).toBeNull();
    const region = await panelRegion();
    expect(within(region).getByRole("heading", { name: "Scope 1 › Stationary combustion" })).toBeTruthy();
  });

  it("closes from the header's ✕ and opens again from the row", async () => {
    renderScreen();
    const region = await panelRegion();
    fireEvent.click(within(region).getByRole("button", { name: "Close Scope 1 › Stationary combustion" }));
    expect(screen.queryByRole("region", { name: "Calculation by line" })).toBeNull();
    expect((await panelRegion()).querySelector("table")).toBeTruthy();
  });

  it("opens no panel from the mobile, fugitive or other rows, and not the old drawer", async () => {
    renderScreen();
    for (const category of ["Mobile combustion", "Fugitive emissions"]) {
      const cell = screen.queryByText(category, { selector: ".s1-vw-cat" });
      if (!cell) continue;
      fireEvent.click(cell.closest("tr")!);
      expect(screen.queryByRole("region", { name: "Calculation by line" })).toBeNull();
      expect(screen.queryByRole("complementary")).toBeNull();
    }
  });

  it("lays an expanded line out as the design's boxes, in order, with no Evidence or Review column", async () => {
    renderScreen();
    const region = await panelRegion();
    fireEvent.click(OPEN_LINE());
    expect(within(region).getByRole("heading", { name: "Natural gas · Kent Cannery" })).toBeTruthy();
    expect(within(region).getAllByRole("heading", { level: 4 }).map((h) => h.textContent)).toEqual([
      "Calculation method",
      "Step 1 · Activity data",
      "Step 2 · Conversion",
      "Step 3 · Emissions by gas",
      "Results",
    ]);
    expect(within(region).getByText("EPA stationary combustion guidance (2023)")).toBeTruthy();
    const step1 = within(region).getByRole("heading", { name: "Step 1 · Activity data" }).closest("section")!;
    expect(within(step1).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Record", "Company values", "Recomputed (accepted values)"]);
    expect(within(step1).getByText("2025-01-01 to 2025-01-31")).toBeTruthy();
    expect(within(step1).getAllByText("not reported").length).toBeGreaterThan(0);
    expect(within(step1).getByRole("row", { name: /Total/ }).textContent).toContain("650,000 therms");
    // Step 2: Company and Recomputed, activity × conversion = converted.
    const step2 = within(region).getByRole("heading", { name: "Step 2 · Conversion" }).closest("section")!;
    expect(within(step2).getByText("Company").closest("tr")!.textContent).toContain("×0.1");
    expect(within(step2).getByRole("combobox", { name: "Unit conversion" })).toBeTruthy();
    // Notes on each section, and Accept with Notes at the foot.
    expect(within(region).getByRole("button", { name: "Accept" })).toBeTruthy();
  });

  it("shows one block per gas with an equation choice that offers only Eq1 as selectable", async () => {
    renderScreen();
    const region = await panelRegion();
    fireEvent.click(OPEN_LINE());
    const step3 = within(region).getByRole("heading", { name: "Step 3 · Emissions by gas" }).closest("section")!;
    expect(within(step3).getByRole("combobox", { name: "Emission factor source" })).toBeTruthy();
    expect(within(step3).getByRole("combobox", { name: "GWP set" })).toBeTruthy();
    expect(within(step3).getByText("Options: Eq1, Eq2, Eq3")).toBeTruthy();
    expect(within(step3).getAllByText("Options: Eq1, Eq2")).toHaveLength(2);
    const equations = within(step3).getAllByRole("combobox", { name: "Equation" }) as HTMLSelectElement[];
    expect(equations).toHaveLength(3);
    for (const select of equations) {
      expect(select.value).toBe("Eq1");
      const options = Array.from(select.options);
      expect(options[0].textContent).toBe("Eq1 · Fuel × EF");
      expect(options[0].disabled).toBe(false);
      expect(options.slice(1).every((o) => o.disabled)).toBe(true);
    }
    // The panel never shows an equation the demo cannot calculate.
    expect(within(step3).queryByText("Heat content (HHV)")).toBeNull();
    expect(within(step3).queryByText("Carbon content (CC)")).toBeNull();
  });

  it("has no empty trailing cell after the last boxed column", async () => {
    renderScreen();
    const region = await panelRegion();
    fireEvent.click(OPEN_LINE());
    const step2 = within(region).getByRole("heading", { name: "Step 2 · Conversion" }).closest("section")!;
    const cells = Array.from(step2.querySelectorAll("tr")).find((r) => r.textContent?.startsWith("Company"))!.querySelectorAll("td");
    expect(cells.length).toBeGreaterThan(1);
    expect(cells[cells.length - 1].textContent).not.toBe("");
  });

  it("shows Results per gas, share-adjusted, and the total for the facility, fuel and scope", async () => {
    renderScreen();
    const region = await panelRegion();
    fireEvent.click(OPEN_LINE());
    const results = within(region).getByRole("heading", { name: "Results" }).closest("section")!;
    expect(within(results).getByText("Total mtCO₂e of Kent Cannery / Natural gas / Scope 1")).toBeTruthy();
    expect(within(results).getByText("Total (mtCO₂e)")).toBeTruthy();
    expect(within(results).getAllByText("Consolidated share").length).toBe(3);
    expect(results.textContent).toContain("3,452.4");
  });

  it("saves a GWP set change through the existing save path and refetches", async () => {
    const saved: unknown[] = [];
    renderScreen({ onSaveInputs: async (next) => void saved.push(next) });
    const region = await panelRegion();
    fireEvent.click(OPEN_LINE());
    const before = recalcCalls();
    fireEvent.change(within(region).getByRole("combobox", { name: "GWP set" }), { target: { value: "AR6" } });
    await waitFor(() => expect(saved).toEqual([expect.objectContaining({ gwp_set: "AR6" })]));
    await waitFor(() => expect(recalcCalls()).toBe(before + 1));
  });

  it("Accept records the examination against the line key, and a second click takes it back", async () => {
    const { store, view } = renderScreen();
    const region = await panelRegion();
    fireEvent.click(OPEN_LINE());
    fireEvent.click(within(region).getByRole("button", { name: "Accept" }));
    expect(store.current.examinations[examinationKey("calc", STATIONARY)]?.examinedBy).toBe("Dana");
    view.rerender(<BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} />);
    fireEvent.click(within(await panelRegion()).getByRole("button", { name: "Accept" }));
    expect(store.current.examinations[examinationKey("calc", STATIONARY)]?.examinedBy).toBeUndefined();
  });

  it("opens the line a focus key names", async () => {
    renderScreen({ focusLineKey: STATIONARY });
    const region = await screen.findByRole("region", { name: "Calculation by line" });
    expect(within(region).getByRole("heading", { name: "Natural gas · Kent Cannery" })).toBeTruthy();
  });
});
