/* @vitest-environment jsdom */
import { fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const responses = vi.hoisted(() => ({ byPath: {} as Record<string, unknown> }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => Promise.resolve(responses.byPath[path])),
}));

import type { CalculationLine, Recalculation, RecalculationReference } from "../api/recalculation";
import { BackendVerificationResults } from "../components/BackendVerificationResults";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EngagementConfig } from "../types";
import { useVerificationStore } from "../verification/verificationStore";
import calcLines from "./fixtures/calculationLines.json";
import unplacedExample from "./fixtures/calculationUnplaced.json";
import liveExample from "./fixtures/recalculationLive.json";
import { choose } from "./dropdown";
import traceFixture from "../api/__fixtures__/calcTraceStationary.json";

/*
 * The backend's calculation_lines (Task 2) are mocked: a stationary line with a company side
 * (650,000 therms → 65,000 MMBtu), a mobile diesel group with distance rows, and a purchased
 * electricity line at a 60% consolidated share. Every number below is read off the response.
 */
const LINES = calcLines as unknown as CalculationLine[];
const STATIONARY = "s1:stationary:natural-gas:fac-kc01";
const ELECTRICITY = "s2:purchased_energy:electricity:fac-kc01";

const RESULT = { ...(liveExample as unknown as Recalculation), engagement_id: "ENG-1", calculation_lines: LINES, ...unplacedExample } as unknown as Recalculation;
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

async function panel(name: RegExp) {
  const region = await screen.findByRole("region", { name: "Calculation by line" });
  return within(region).getByRole("button", { name });
}

const block = (name: string) => screen.getByRole("region", { name });

const traceUrl = (key: string) => `/engagements/ENG-1/recalculation/lines/${encodeURIComponent(key)}/trace`;
const lineButton = () => screen.getByRole("button", { name: "Kent Cannery · MMBtu" });

describe("calculation panels in Verification results", () => {
  it("lays the stationary panel out as Claire drew it: figures only, one line per facility", async () => {
    renderScreen();
    const head = await panel(/Scope 1 › Stationary combustion/);
    expect(head.textContent).toContain("1,250.0");
    expect(head.textContent).toContain("1,274.7");
    expect(head.textContent).toContain("+24.7");
    // No status words in the panel header or in a Difference cell.
    expect(head.textContent).not.toMatch(/tolerance|incomplete/);
    const region = screen.getByRole("region", { name: "Calculation by line" });
    const row = within(region).getByRole("button", { name: "Kent Cannery · MMBtu" }).closest("tr")!;
    expect(row.textContent).toContain("Natural gas");
    expect(row.textContent).toContain("3,300.0");
    expect(row.textContent).toContain("3,452.4");
    expect(row.textContent).toContain("+152.4");
    expect(row.textContent).not.toMatch(/tolerance|Examined/);
    const headers = within(region).getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers.slice(0, 5)).toEqual(["Fuel", "Facility · unit", "Reported (t CO₂e)", "Recomputed (t CO₂e)", "Difference"]);
    expect(headers).not.toContain("Consolidated share");
    expect(headers).not.toContain("Examined");
    expect(within(region).queryByText("Total")).toBeNull();
    // A biogenic line stays, with no heading of its own; records on no line are not listed here.
    expect(within(region).getByRole("button", { name: "Biomass boiler · MMBtu" })).toBeTruthy();
    expect(within(region).queryByText("Biogenic CO₂, reported separately")).toBeNull();
    expect(within(region).queryByRole("button", { name: /Not on a calculation line/ })).toBeNull();
  });

  it("opens no panel for Mobile combustion", async () => {
    renderScreen();
    await panel(/Scope 1 › Stationary combustion/);
    const region = screen.getByRole("region", { name: "Calculation by line" });
    expect(within(region).queryByRole("button", { name: /Mobile combustion/ })).toBeNull();
    expect(within(region).queryByRole("button", { name: "Diesel trucks · gal" })).toBeNull();
  });

  it("shows a loading line, never the old layout, until the line's trace arrives", async () => {
    renderScreen();
    await panel(/Scope 1 › Stationary combustion/);
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    fireEvent.click(lineButton());
    expect(screen.getByText("Loading the calculation…")).toBeTruthy();
    expect(screen.queryByRole("region", { name: /Step 1/ })).toBeNull();
    expect(await screen.findByRole("region", { name: "Step 1 · Activity data" })).toBeTruthy();
    expect(screen.queryByText("Loading the calculation…")).toBeNull();
  });

  it("draws a stationary line's trace in Claire's sections, with no Evidence or Review column", async () => {
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    renderScreen();
    await panel(/Scope 1 › Stationary combustion/);
    fireEvent.click(lineButton());
    const method = await screen.findByRole("region", { name: "Calculation method" });
    expect(within(method).getByText(/EPA stationary combustion guidance/)).toBeTruthy();
    expect(within(method).getByText(/equation chosen per gas/)).toBeTruthy();

    const step1 = block("Step 1 · Activity data");
    const headers = within(step1).getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers).toEqual(["Record", "Company values", "Recomputed (accepted values)"]);
    expect(headers).not.toContain("Evidence");
    expect(headers).not.toContain("Review");
    // The "+" is there but cannot be used yet.
    expect((within(step1).getAllByRole("button", { name: /Add company value/ })[0] as HTMLButtonElement).disabled).toBe(true);
    expect(within(step1).getByText("Total").closest("tr")!.textContent).toContain("650,000");

    const step2 = block("Step 2 · Conversion");
    expect(within(step2).getAllByRole("columnheader").map((h) => h.textContent)).toContain("Activity data (unit converted)");

    const step3 = block("Step 3 · Emissions by gas");
    expect(step3.textContent).toContain("Emission factor source");
    expect(step3.textContent).toContain("GWP set");
    // CH₄, N₂O and CO₂, each on one row from activity to CO₂e, with its Equation.
    expect(within(step3).getAllByText("Equation")).toHaveLength(3);
    const ch4 = within(step3).getByRole("table", { name: "Step 3 · CH₄" });
    expect(within(ch4).getAllByRole("columnheader").map((h) => h.textContent)).toContain("CH₄ (mtCO₂e)");

    const results = block("Results");
    expect(within(results).getByRole("table", { name: "Results · CO₂" })).toBeTruthy();
    expect(results.textContent).toContain("3,452.44");
  });

  it("keeps the other panels' rows: Electricity shows its share and the difference as a figure", async () => {
    renderScreen();
    fireEvent.click(await panel(/Scope 2 › Purchased electricity/));
    const row = screen.getByRole("button", { name: "Kent Cannery · MWh" }).closest("tr")!;
    expect(row.textContent).toContain("60%");
    expect(row.textContent).toContain("218.8");
    expect(row.textContent).toContain("+3.8 (+1.8%)");
    expect(row.textContent).not.toMatch(/tolerance/);
    fireEvent.click(screen.getByRole("button", { name: "Kent Cannery · MWh" }));
    expect(within(block("Results")).getByText("× Consolidated share").closest("tr")!.textContent).toContain("60%");
    // Step 1 has no Evidence or Review column.
    const headers = within(block("Step 1 · Activity data")).getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers).not.toContain("Evidence");
    expect(headers).not.toContain("Review");
    expect(headers).toContain("Company values");
  });

  it("opens Verification focused on a line key, and offers Open in Evidence when wired", async () => {
    const opened: string[] = [];
    renderScreen({ focusLineKey: ELECTRICITY, onOpenEvidence: (key) => opened.push(key) });
    const row = await screen.findByRole("button", { name: "Kent Cannery · MWh" });
    expect(row.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Open in Supporting documents" }));
    expect(opened).toEqual([ELECTRICITY]);
  });

  it("saves company figures for a line, and says in words what is wrong", async () => {
    const saved: Record<string, unknown>[] = [];
    renderScreen({ onSaveInputs: async (next) => void saved.push(next as Record<string, unknown>) });
    fireEvent.click(await panel(/Scope 2 › Purchased electricity/));
    fireEvent.click(screen.getByRole("button", { name: "Kent Cannery · MWh" }));
    fireEvent.click(screen.getByRole("button", { name: "Edit company figures" }));
    const form = screen.getByRole("group", { name: "Company figures · Kent Cannery" });
    fireEvent.change(within(form).getByLabelText("Company total (t CO₂e)"), { target: { value: "abc" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save company figures" }));
    expect(within(form).getByRole("alert").textContent).toContain("Enter the company's total as a number");
    expect(saved).toEqual([]);
    fireEvent.change(within(form).getByLabelText("Company total (t CO₂e)"), { target: { value: "215" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save company figures" }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toMatchObject({ reported_lines: { [ELECTRICITY]: 215 } });
  });

  it("shows an input with no other screen as one line by its row, only while it is needed", async () => {
    const saved: Record<string, unknown>[] = [];
    const ask = { kind: "fuel_choice", key: "stationary:propane", message: "Choose the EPA fuel for 'propane'", options: ["Propane", "Liquefied Petroleum Gases (LPG)"] };
    responses.byPath["/engagements/ENG-1/recalculation"] = { ...RESULT, needs_input: [ask] };
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const store = renderHook(() => useVerificationStore()).result;
    render(<BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async (next) => void saved.push(next as Record<string, unknown>)} onError={() => false} />);
    const boxes = await screen.findByRole("region", { name: "Reported vs recomputed" });
    const row = within(boxes).getByRole("button", { name: "Natural Gas" }).closest("tr")!;
    expect(row.textContent).toContain("Choose the EPA fuel for 'propane'");
    choose(within(row).getByLabelText("Choose the EPA fuel for 'propane'"), "Propane");
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toMatchObject({ fuel_choices: { "stationary:propane": "Propane" } });
    // The old box is not on the page.
    expect(screen.queryByRole("region", { name: "Recalculation inputs" })).toBeNull();
  });

  it("keeps a saved fuel choice by its row, to change or clear", async () => {
    const saved: Record<string, unknown>[] = [];
    responses.byPath["/engagements/ENG-1/recalculation"] = RESULT;
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const store = renderHook(() => useVerificationStore()).result;
    const engagement = { ...ENGAGEMENT, recalculation: { fuel_choices: { "stationary:propane": "Propane" } } };
    render(<BackendVerificationResults engagement={engagement} store={store.current} onSaveInputs={async (next) => void saved.push(next as Record<string, unknown>)} onError={() => false} />);
    const boxes = await screen.findByRole("region", { name: "Reported vs recomputed" });
    const row = within(boxes).getByRole("button", { name: "Natural Gas" }).closest("tr")!;
    fireEvent.click(within(row).getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect((saved[0] as { fuel_choices: object }).fuel_choices).toEqual({});
  });

  it("Accept examines the line, so the Examined counts move, and reads Accept", async () => {
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    const { store } = renderScreen();
    await panel(/Scope 1 › Stationary combustion/);
    fireEvent.click(lineButton());
    fireEvent.click(await screen.findByRole("button", { name: /^Accept / }));
    expect(screen.queryByRole("button", { name: /Review/ })).toBeNull();
    expect(store.current.examinations["vr:s1-stationary:natural-gas"]).toMatchObject({ examinationState: "examined_no_exceptions" });
    expect(store.current.examinations["vr:calc:" + STATIONARY]).toMatchObject({ examinationState: "examined_no_exceptions" });
  });

  it("opens the stationary panel in the drawer from its row, with figures only", async () => {
    renderScreen();
    const boxes = await screen.findByRole("region", { name: "Reported vs recomputed" });
    fireEvent.click(within(boxes).getByRole("button", { name: "Natural Gas" }));
    const card = screen.getByRole("complementary", { name: "Scope 1 · Natural Gas" });
    expect(within(card).getByRole("button", { name: "Kent Cannery · MMBtu" })).toBeTruthy();
    expect(card.querySelector(".s1-vw-facilities")).toBeNull();
    // The old drawer pieces are gone.
    expect(within(card).queryByRole("button", { name: "Register finding" })).toBeNull();
    expect(within(card).queryByRole("button", { name: "Record examination" })).toBeNull();
    expect(within(card).queryByText(/Checked by system/)).toBeNull();
    fireEvent.click(within(card).getByRole("button", { name: "Close calculation" }));
    expect(screen.queryByRole("complementary", { name: "Scope 1 · Natural Gas" })).toBeNull();
  });

  it("keeps the facility table in a drawer whose panel has no lines", async () => {
    const mobileOnly = LINES.filter((l) => l.key.startsWith("s1:mobile"));
    responses.byPath["/engagements/ENG-1/recalculation"] = { ...RESULT, calculation_lines: mobileOnly, calculation_unplaced: [] };
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const store = renderHook(() => useVerificationStore()).result;
    render(<BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} />);
    const boxes = await screen.findByRole("region", { name: "Reported vs recomputed" });
    fireEvent.click(within(boxes).getByRole("button", { name: "Natural Gas" }));
    const card = screen.getByRole("complementary", { name: "Scope 1 · Natural Gas" });
    expect(card.querySelector(".s1-vw-facilities")).toBeTruthy();
    expect(card.querySelector(".s1-cp-lines")).toBeNull();
  });

  it("leaves the page as it was when the response carries no calculation lines", async () => {
    responses.byPath["/engagements/ENG-1/recalculation"] = { ...RESULT, calculation_lines: undefined };
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const store = renderHook(() => useVerificationStore()).result;
    render(<BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} />);
    await screen.findByRole("region", { name: "Reported vs recomputed" });
    expect(screen.queryByRole("region", { name: "Calculation by line" })).toBeNull();
  });
});
