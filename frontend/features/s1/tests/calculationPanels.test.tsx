/* @vitest-environment jsdom */
import { inputsOpenByDefault } from "../components/VerificationWorkspace";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const responses = vi.hoisted(() => ({ byPath: {} as Record<string, unknown> }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => {
    const answer = responses.byPath[path];
    return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer);
  }),
}));

import type { CalculationLine, Recalculation, RecalculationReference } from "../api/recalculation";
import { ApiError, api } from "../../../lib/api";
import { SignOffContext } from "../components/SignOff";
import { BackendVerificationResults } from "../components/BackendVerificationResults";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EngagementConfig } from "../types";
import { useVerificationStore } from "../verification/verificationStore";
import calcLines from "./fixtures/calculationLines.json";
import unplacedExample from "./fixtures/calculationUnplaced.json";
import liveExample from "./fixtures/recalculationLive.json";
import { choose, optionsOf, shownIn, valueOf } from "./dropdown";
import { openScope1, openScope2 } from "./scope1";
import { formatSavedAt } from "../utils/formatSavedAt";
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
  dataset: "2025 GHG Emission Factors Hub",
  gwp_sets: ["AR4", "AR5", "AR6"],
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


function renderScreen(props: Partial<React.ComponentProps<typeof BackendVerificationResults>> = {}, engagement = ENGAGEMENT, signOffs?: React.ContextType<typeof SignOffContext>) {
  responses.byPath["/engagements/ENG-1/recalculation"] = RESULT;
  responses.byPath["/reference/recalculation"] = REFERENCE;
  const store = renderHook(() => useVerificationStore()).result;
  const screenEl = (
    <BackendVerificationResults
      engagement={engagement}
      store={store.current}
      onSaveInputs={async () => {}}
      onError={() => false}
      {...props}
    />
  );
  const view = render(signOffs ? <SignOffContext.Provider value={signOffs}>{screenEl}</SignOffContext.Provider> : screenEl);
  return { store, view };
}

/** Opens a Results row's panel in the drawer; its lines, by the panel's title. */
const ROWS = { "Scope 1 › Stationary combustion": "Stationary combustion", "Scope 1 › Mobile combustion": "Mobile combustion", "Scope 1 › Fugitive › Refrigerants": "Fugitive emissions", "Scope 2 › Purchased electricity": "Electricity" };
async function panel(title: keyof typeof ROWS) {
  const boxes = await screen.findByRole("region", { name: "Reported vs recomputed" });
  if (title.startsWith("Scope 2")) openScope2(boxes);
  if (title.startsWith("Scope 2")) fireEvent.click(within(boxes).getAllByRole("button", { name: ROWS[title] })[0]!);
  else openScope1(boxes, ROWS[title]);
  return screen.getByRole("region", { name: `${title} by line` });
}
/** Opens a line that the drawer has not opened by itself. */
const expand = (row: HTMLElement) => {
  if (row.getAttribute("aria-expanded") !== "true") fireEvent.click(row);
};

const block = (name: string) => screen.getByRole("region", { name });

const traceUrl = (key: string) => `/engagements/ENG-1/recalculation/lines/${encodeURIComponent(key)}/trace`;
const lineButton = () => screen.getByRole("button", { name: "Kent Cannery · MMBtu" });

/** The stationary fixture with the choices a real line can carry: unit conversion, an Eq. 2 option, EF source, heat content source. */
function traceWithChoices() {
  type Json = Record<string, unknown> & { id?: string; options?: Json[]; blocks?: Json[] };
  const t = structuredClone(traceFixture) as unknown as { choices: Json[]; steps: Json[] };
  const opt = (id: string, label: string) => ({ id, label, available: true, required_inputs: [] as string[] });
  t.choices = [
    ...t.choices.map((c) => (c.id === "equation:CH4" ? { ...c, options: (c.options ?? []).map((o) => (o.id === "eq_2" ? { ...o, available: true, why_unavailable: undefined } : o)) } : c)),
    { id: "unit_conversion", label: "Unit conversion", options: [opt("therm_to_mmbtu", "therms → mmBtu · × 0.1"), opt("none", "No conversion · × 1")], chosen: "therm_to_mmbtu", chosen_by: "default" },
    { id: "ef_source", label: "Emission factor source", options: [opt("epa_2025", "2025 GHG Emission Factors Hub"), opt("epa_2024", "EPA GHG Emission Factors Hub 2024")], chosen: "epa_2025", chosen_by: "default" },
    { id: "hhv_source", label: "Heat content source", options: [opt("bill", "Heat content on the bills"), opt("default", "Typical heat content of the emission factor source")], chosen: "default", chosen_by: "default" },
  ];
  t.steps = t.steps.map((st) => ({ ...st, blocks: (st.blocks ?? []).map((b) => (b.id === "conversion" ? { ...b, choice_id: "unit_conversion" } : b)) }));
  return t;
}
const choicePath = (id: string) => `/engagements/ENG-1/calculation-lines/${encodeURIComponent(STATIONARY)}/choices/${encodeURIComponent(id)}`;

async function openStationaryTrace(change: (t: ReturnType<typeof traceWithChoices>) => void = () => {}) {
  const t = traceWithChoices();
  change(t);
  responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: t };
  renderScreen();
  await panel("Scope 1 › Stationary combustion");
  expand(lineButton());
  await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
}

async function pick(label: string, value: string, optionLabel: string, reason: string) {
  choose(screen.getAllByLabelText(label).find((e) => e.tagName === "BUTTON")!, value);
  fireEvent.change(await screen.findByLabelText(`Reason: ${label}`), { target: { value: reason } });
  fireEvent.click(screen.getByRole("button", { name: `Use ${optionLabel}` }));
}

/** A document opens over this page, which stays: what is saved in it moves the figures here. */
const SIGNED = { type: "calc_line", key: "s1:stationary:natural-gas:fac-kc01", signed: true, stale: false, by: { name: "Thanishque Harshaa", initials: "TH" }, at: "2026-12-28T15:49:00.000Z" };

/** The stationary line's foot, its sign-off as given. */
async function openFoot(state: { stale: boolean }, answer: (action: string) => Promise<unknown>) {
  responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
  const post = vi.fn((_target: unknown, action: string) => answer(action));
  const ctx = { states: new Map([[`calc_line|${STATIONARY}`, { ...SIGNED, ...state }]]), readOnly: null, post, onState: vi.fn(), refresh: vi.fn(), onArchived: vi.fn(), onEngagementGone: vi.fn(), onForbidden: vi.fn() };
  renderScreen({}, ENGAGEMENT, ctx as never);
  await panel("Scope 1 › Stationary combustion");
  expand(lineButton());
  await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
  return { post, ctx, foot: () => document.querySelector<HTMLElement>(".s1-sp-foot")! };
}

describe("a save in a document open over the page", () => {
  it("reads the figures and the open line's working again, and leaves the line open", async () => {
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    const { store, view } = renderScreen({ focusLineKey: STATIONARY });
    const asked = (path: string) => vi.mocked(api).mock.calls.filter(([p]) => p === path).length;
    await waitFor(() => expect(document.querySelector("[data-trace-state]")).toBeTruthy());
    // The panel shows before its working is asked for: count only once both first reads have gone out.
    await waitFor(() => expect([asked("/engagements/ENG-1/recalculation"), asked(traceUrl(STATIONARY))]).toEqual([1, 1]));
    const before = [asked("/engagements/ENG-1/recalculation"), asked(traceUrl(STATIONARY))];
    view.rerender(
      <BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} focusLineKey={STATIONARY} revision={1} />
    );
    // The line's figures are the same (only a record's date changed, say): its working is read again all the same.
    await waitFor(() => expect([asked("/engagements/ENG-1/recalculation"), asked(traceUrl(STATIONARY))]).toEqual(before.map((n) => n + 1)));
    expect(document.querySelector("[data-trace-state]")).toBeTruthy();
  });
});

describe("calculation panels in Verification results", () => {
  it("widens the drawer for the two step-by-step panels only", async () => {
    renderScreen();
    const boxes = await screen.findByRole("region", { name: "Reported vs recomputed" });
    for (const [category, said] of [["Stationary combustion", /Natural Gas/i], ["Mobile combustion", /Diesel Fuel/]] as const) {
      openScope1(boxes, category);
      await waitFor(() => expect(document.querySelector(".s1-vw-panel")?.textContent).toMatch(said));
      expect(document.querySelector(".s1-vw-panel")!.classList.contains("s1-vw-panel--wide")).toBe(true);
      fireEvent.click(within(document.querySelector(".s1-vw-panel") as HTMLElement).getByRole("button", { name: /^Close/ }));
    }
  });

  it("lays the stationary panel out as Claire drew it: figures only, one line per facility", async () => {
    renderScreen();
    const region = await panel("Scope 1 › Stationary combustion");
    const head = document.querySelector(".s1-vw-calc__head")!;
    expect(head.textContent).toContain("Reported 1,250");
    expect(head.textContent).toContain("Recomputed 1,275");
    expect(head.textContent).not.toContain("Difference"); // still partial: not compared, as in its row
    // No status words in the panel header or in a Difference cell.
    expect(head.textContent).not.toMatch(/tolerance|incomplete/);
    const row = within(region).getByRole("button", { name: "Kent Cannery · MMBtu" }).closest("tr")!;
    expect(row.textContent).toContain("Natural gas");
    expect(row.textContent).toContain("3,300.0");
    expect(row.textContent).toContain("3,452.4");
    expect(row.textContent).toContain("+152.4");
    expect(row.textContent).not.toMatch(/tolerance|Examined/);
    fireEvent.click(lineButton()); // folded: the lines table alone
    const headers = within(region).getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers.slice(0, 5)).toEqual(["Fuel", "Facility · unit", "Reported (mtCO₂e)", "Recomputed (mtCO₂e)", "Difference"]);
    expect(headers).not.toContain("Consolidated share");
    expect(headers).not.toContain("Examined");
    expect(within(region).queryByText("Total")).toBeNull();
    // A biogenic line stays, with no heading of its own; records on no line are not listed here.
    expect(within(region).getByRole("button", { name: "Biomass boiler · MMBtu" })).toBeTruthy();
    expect(within(region).queryByText("Biogenic CO₂, reported separately")).toBeNull();
    expect(within(region).queryByRole("button", { name: /Not on a calculation line/ })).toBeNull();
  });

  it("opens the Mobile combustion panel again, with its vehicle group lines", async () => {
    renderScreen();
    const region = await panel("Scope 1 › Mobile combustion");
    expect(within(region).getByRole("button", { name: "Diesel trucks · gal" })).toBeTruthy();
  });

  it("shows Claire's layout from the summary figures while the trace loads, never the old layout", async () => {
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    renderScreen();
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    // Before the trace arrives: the same sections, filled from the line's own numbers, with Accept.
    expect(document.querySelector('[data-trace-state="summary"]')).toBeTruthy();
    expect(screen.getByRole("region", { name: "Step 1 · Activity data" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Step 2 · Unit conversion" })).toBeNull();
    expect(screen.getByRole("button", { name: /^Accept / })).toBeTruthy();
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
  });

  it("keeps Claire's layout, Accept and Notes when the trace is missing or fails", async () => {
    // No trace for the line: the answer carries none.
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: null };
    renderScreen();
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    await waitFor(() => expect(api).toHaveBeenCalledWith(traceUrl(STATIONARY)));
    expect(screen.getByRole("region", { name: "Step 3 · Emissions by gas" })).toBeTruthy();
    expect(screen.getByRole("region", { name: "Results" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /^Accept / })).toBeTruthy();
    expect(screen.queryByText(/could not be loaded/)).toBeNull();
    cleanup();
    // The request fails: one line says so, and the same layout is below it.
    responses.byPath[traceUrl(STATIONARY)] = new Error("boom");
    renderScreen();
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    expect(await screen.findByText(/could not be loaded/)).toBeTruthy();
    expect(screen.getByRole("region", { name: "Step 3 · Emissions by gas" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /^Accept / })).toBeTruthy();
  });

  it("draws a stationary line's trace in Claire's sections, with no Evidence or Review column", async () => {
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    renderScreen();
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
    const method = screen.getByRole("region", { name: "Calculation method" });
    expect(within(method).getByText("EPA stationary combustion guidance (2023)")).toBeTruthy();
    expect(within(method).getByText("Emissions (mtCO₂e) = Σ per gas [ Fuel × emission factor × GWP ], equation chosen per gas")).toBeTruthy();

    const step1 = block("Step 1 · Activity data");
    const headers = within(step1).getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers).toEqual(["Period / Date", "Company values", "Operator", "Recomputed (accepted values)"]);
    expect(headers).not.toContain("Evidence");
    expect(headers).not.toContain("Review");
    // Reading the workbook is one button in the header, not a "+" on every record.
    expect(within(step1).queryByRole("button", { name: /Add company value/ })).toBeNull();
    expect(within(step1).getByText("Total").closest("tr")!.textContent).toContain("650,000");

    const step2 = block("Step 2 · Conversion");
    expect(within(step2).getAllByRole("columnheader").map((h) => h.textContent)).toContain("Activity data (unit converted)");

    const step3 = block("Step 3 · Emissions by gas");
    expect(step3.textContent).toContain("Emission factor source");
    expect(step3.textContent).toContain("GWP set");
    // CO₂, CH₄ and N₂O, each on one row from activity to CO₂e, with its Equation.
    expect(within(step3).getAllByText("Equation")).toHaveLength(3);
    const ch4 = within(step3).getByRole("table", { name: "Step 3 · CH₄" });
    expect(within(ch4).getAllByRole("columnheader").map((h) => h.textContent)).toContain("CH₄ (mtCO₂e)");

    const results = block("Results");
    expect(within(results).getByRole("table", { name: "Results · CO₂" })).toBeTruthy();
    expect(results.textContent).toContain("3,452.44");
  });

  it("posts the Step 2 unit conversion choice, asking for a reason", async () => {
    await openStationaryTrace();
    await pick("Unit conversion", "none", "No conversion · × 1", "The bills are already in MMBtu.");
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith(choicePath("unit_conversion"), { method: "POST", body: { action: "choose", option_id: "none", reason: "The bills are already in MMBtu." } })
    );
  });

  it("posts a Step 3 Equation choice, and the Emission factor source and Heat content source choices", async () => {
    await openStationaryTrace((t) => {
      t.choices.find((c) => c.id === "equation:CO2")!.chosen = "eq_2"; // a line that uses a heat content, on the typical one
    });
    const step3 = block("Step 3 · Emissions by gas");
    expect(within(step3).getByText("Emission factor source")).toBeTruthy();
    expect(within(step3).getByText("Heat content source")).toBeTruthy();
    await pick("CH4 equation", "eq_2", "Eq2 · Fuel × HHV × EF", "The company used the heat content.");
    await waitFor(() => expect(api).toHaveBeenCalledWith(choicePath("equation:CH4"), { method: "POST", body: { action: "choose", option_id: "eq_2", reason: "The company used the heat content." } }));
    choose(screen.getByRole("button", { name: "Emission factor source" }), "epa_2024"); // one click: no reason asked
    await waitFor(() => expect(api).toHaveBeenCalledWith(choicePath("ef_source"), { method: "POST", body: { action: "choose", option_id: "epa_2024" } }));
    await pick("Heat content source", "bill", "Heat content on the bills", "The bills print it.");
    await waitFor(() => expect(api).toHaveBeenCalledWith(choicePath("hhv_source"), { method: "POST", body: { action: "choose", option_id: "bill", reason: "The bills print it." } }));
  });

  it("asks for the heat content source only where there is one to choose", async () => {
    type T = ReturnType<typeof traceWithChoices> & { state?: string };
    const hhv = (t: T) => t.choices.find((c) => c.id === "hhv_source")!;
    const eq2 = (t: T) => void (t.choices.find((c) => c.id === "equation:CO2")!.chosen = "eq_2");
    const shown = async (change: (t: T) => void) => {
      cleanup();
      await openStationaryTrace(change);
      return within(block("Step 3 · Emissions by gas")).queryByText("Heat content source") !== null;
    };
    expect(await shown(() => {})).toBe(false); // no gas uses a heat content
    expect(await shown(eq2)).toBe(true); // Eq2 on the typical value while some bills print one
    expect(await shown((t) => (eq2(t), void (hhv(t).chosen = "bill")))).toBe(false); // it only repeats the value shown
    expect(await shown((t) => (eq2(t), void (hhv(t).company = "default")))).toBe(false); // the company's own method decides it
    expect(await shown((t) => void (hhv(t).decision = { status: "accepted", by: "Dana", at: "2026-12-20T10:00:00Z" }))).toBe(true); // saved: it can be reverted
  });

  it("adds a request about the line from its foot, after Accept (PRO-109)", async () => {
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    const onSaveAsk = vi.fn();
    const { view } = renderScreen({ onSaveAsk });
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
    const foot = Array.from(document.querySelector(".s1-sp-foot")!.querySelectorAll("button")).map((b) => b.textContent);
    expect(foot.slice(0, 2)).toEqual(["Accept", "Add to request"]);
    fireEvent.click(screen.getByRole("button", { name: "Add to request" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog.textContent).toContain("Natural gas");
    // Starts with the line's name and a colon, as every Add to requests window does.
    expect((within(dialog).getByLabelText("What is needed") as HTMLTextAreaElement).value).toMatch(/^.+: $/);
    fireEvent.change(within(dialog).getByLabelText("What is needed"), { target: { value: "Please send the March bill." } });
    fireEvent.click(within(dialog).getByRole("button", { name: /^Add to requests?$/ }));
    await waitFor(() => expect(onSaveAsk).toHaveBeenCalledTimes(1));
    // Filed under the line's fuel on the Verification sub-tab.
    expect(onSaveAsk.mock.calls[0][0]).toMatchObject({ origin: "calculation_line", lineKey: STATIONARY, category: expect.stringMatching(/^verification:stationary:.+/) });
    expect(await screen.findByText("Added to requests")).toBeTruthy();
    view.unmount();
    // A role that can only read has no button.
    renderScreen({ onSaveAsk, canDecide: false });
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
    expect(screen.queryByRole("button", { name: "Add to request" })).toBeNull();
  });

  it("gives a role that can only read no Accept and no Edit company figures, on every kind of line", async () => {
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    const buttons = () => screen.queryAllByRole("button", { name: /^(Accept|Edit company figures)/ }).length;
    const openBoth = async (canDecide: boolean) => {
      const { view } = renderScreen({ canDecide });
      await panel("Scope 1 › Stationary combustion");
      expand(lineButton());
      await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
      const stationary = buttons();
      await panel("Scope 2 › Purchased electricity");
      expand(within(block("Scope 2 › Purchased electricity by line")).getByRole("button", { name: / · (MWh|kWh)$/ }));
      const other = buttons();
      view.unmount();
      return { stationary, other };
    };
    expect(await openBoth(true)).toEqual({ stationary: 2, other: 1 });
    expect(await openBoth(false)).toEqual({ stationary: 0, other: 0 });
  });

  it("gives a role that can only read no Record examination, on a line, and still says who examined", async () => {
    const drawer = () => document.querySelector<HTMLElement>(".s1-vw-panel")!;
    const buttons = () => within(drawer()).queryAllByRole("button", { name: /^(Record examination|Undo)$/ }).length;
    const counts = async (canDecide: boolean, examined: boolean) => {
      const { store, view } = renderScreen({ canDecide });
      await screen.findByRole("region", { name: "Reported vs recomputed" });
      if (examined) {
        act(() => store.current.recordExamination("vr:calc:" + ELECTRICITY));
        view.rerender(<BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} canDecide={canDecide} />);
      }
      await panel("Scope 2 › Purchased electricity");
      expand(within(drawer()).getByRole("button", { name: / · (MWh|kWh)$/ }));
      const line = buttons();
      if (examined) expect(drawer().querySelector(".s1-vw-examined-by")).toBeTruthy();
      view.unmount();
      return { line };
    };
    for (const examined of [false, true]) {
      expect(await counts(true, examined)).toEqual({ line: 1 });
      expect(await counts(false, examined)).toEqual({ line: 0 });
    }
  });

  it("opens the line's data point review from the source of a Step 1 record", async () => {
    const opened: string[] = [];
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    renderScreen({ onOpenEvidence: (key) => opened.push(key) });
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
    const step1 = block("Step 1 · Activity data");
    fireEvent.click(within(step1).getAllByRole("button", { name: "650,000.00 therm" })[0]);
    fireEvent.click(await screen.findByRole("button", { name: /Open in Supporting documents/ }));
    expect(opened).toEqual([STATIONARY]);
  });

  it("opens a line whose records add up to 0 or less on every panel, without taking the page down", async () => {
    const stub = (l: CalculationLine) => {
      const kept: Record<string, unknown> = { ...l };
      for (const absent of ["method", "step2", "step3"]) delete kept[absent];
      return { ...kept, results: null, status: "not_calculated", reason: "negative_activity_total", flags: ["negative_activity_total"], step1: { ...l.step1, total: { quantity: null, unit: null } } };
    };
    const lines = LINES.filter((l) => l.counts_toward !== "stationary").map(stub);
    responses.byPath["/engagements/ENG-1/recalculation"] = { ...RESULT, calculation_lines: lines };
    responses.byPath["/reference/recalculation"] = REFERENCE;
    for (const line of lines as unknown as CalculationLine[]) responses.byPath[traceUrl(line.key)] = { line_key: line.key, trace: null };
    const store = renderHook(() => useVerificationStore()).result;
    render(<BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} />);
    let opened = 0;
    for (const title of ["Scope 1 › Mobile combustion", "Scope 2 › Purchased electricity"] as const) {
      const region = await panel(title);
      const labels = (lines as unknown as CalculationLine[]).map((l) => l.label);
      for (const row of within(region).getAllByRole("button").filter((b) => labels.includes(b.textContent!.trim()) && b.hasAttribute("aria-expanded"))) {
        expand(row);
        expect(row.getAttribute("aria-expanded")).toBe("true");
        await waitFor(() => expect(screen.getAllByRole("region", { name: /^Step 1/ }).length).toBeGreaterThan(0));
        fireEvent.click(row);
        opened += 1;
      }
    }
    expect(opened).toBeGreaterThanOrEqual(lines.filter((l) => (l as unknown as CalculationLine).scope !== "biogenic").length);
  });

  it("keeps Edit company figures on a stationary line, in the Step 1 header", async () => {
    const saved: Record<string, unknown>[] = [];
    renderScreen({ onSaveInputs: async (next) => void saved.push(next as Record<string, unknown>) });
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    fireEvent.click(within(block("Step 1 · Activity data")).getByRole("button", { name: "Edit company figures" }));
    const form = screen.getByRole("group", { name: "Company figures · Kent Cannery" });
    fireEvent.change(within(form).getByLabelText("Company total (mtCO₂e)"), { target: { value: "3300" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save company figures" }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toMatchObject({ reported_lines: { [STATIONARY]: 3300 } });
  });

  it("History (placeholder) lists the line's decisions from the history route, and says when there are none", async () => {
    const historyPath = `/engagements/ENG-1/calculation-lines/${encodeURIComponent(STATIONARY)}/history`;
    await openStationaryTrace();
    responses.byPath[historyPath] = { line_key: STATIONARY, history: [] };
    fireEvent.click(screen.getByRole("button", { name: "History" }));
    expect(await screen.findByText("No decisions have been made on this line yet.")).toBeTruthy();
    responses.byPath[historyPath] = {
      line_key: STATIONARY,
      history: [{ at: "2026-12-16T10:00:00.000Z", by: "Dana", target: "input", id: "activity.total", side: "recomputed", seq: 1, action: "edit", old_status: null, old_value: null, old_unit: null, new_status: "edited", new_value: 640000, new_unit: "therm", reason: "Invoice shows less" },
        { at: "2026-12-16T09:00:00.000Z", by: "Dana", target: "input", id: "unit_conversion", side: "recomputed", seq: 1, action: "edit", old_status: null, old_value: null, old_unit: null, new_status: "edited", new_value: 1.0499999999999998, new_unit: "MMBtu/MMBtu", reason: "Bill" }],
    };
    fireEvent.click(screen.getByRole("button", { name: "History" }));
    fireEvent.click(screen.getByRole("button", { name: "History" }));
    const list = await screen.findByRole("list", { name: "History" });
    expect(list.textContent).toContain("Dana");
    expect(list.textContent).toContain("none → 640000 therm");
    expect(list.textContent).toMatch(/none → 1\.05 MMBtu\/MMBtu/i);
    expect(list.textContent).toContain("Invoice shows less");
    expect(api).toHaveBeenCalledWith(historyPath);
  });

  it("names each history entry as the panel does, with the app's date and no ids", async () => {
    const historyPath = `/engagements/ENG-1/calculation-lines/${encodeURIComponent(STATIONARY)}/history`;
    await openStationaryTrace();
    const inputs = (traceWithChoices() as unknown as { inputs: unknown }).inputs as Record<string, { label: string; rows?: { id: string; label: string; period?: string }[] }>;
    const row = inputs["activity.total"].rows![0];
    const at = "2026-12-28T15:49:05.956Z";
    const entry = (seq: number, id: string, side: string | null, old: [unknown, string | null], now: [unknown, string | null]) => ({
      at, by: "Dana", target: "input", id, side, seq, action: "edit", old_status: null, old_value: old[0], old_unit: old[1], new_status: "edited", new_value: now[0], new_unit: now[1], reason: null,
    });
    responses.byPath[historyPath] = {
      line_key: STATIONARY,
      history: [
        entry(1, `activity.total/${row.id}`, "operator", ["−", null], ["+", null]),
        entry(2, `activity.total/${row.id}`, "recomputed", [null, null], [60, "therm"]),
        entry(3, "ef.CO2", "recomputed", [null, null], [60, "kg_CO2/MMBtu"]),
        entry(4, "activity.total/document::gone::activity_quantity", "recomputed", [null, null], [1, "therm"]),
      ],
    };
    fireEvent.click(screen.getByRole("button", { name: "History" }));
    const lines = (await screen.findAllByRole("listitem")).map((li) => li.textContent);
    const when = formatSavedAt(at);
    expect(lines).toEqual([
      `${when} · Dana · Edited · Operator of ${[row.period, row.label].filter(Boolean).join(" · ")}: − → +`,
      `${when} · Dana · Edited · ${inputs["activity.total"].label} · ${row.label}: none → 60 therm`,
      `${when} · Dana · Edited · ${inputs["ef.CO2"].label}: none → 60 kg CO₂/MMBtu`,
      `${when} · Dana · Edited · ${inputs["activity.total"].label}: none → 1 therm`,
    ]);
  });

  it("says which part of a line with several an entry is about, and shows a deleted choice's stored values", async () => {
    const historyPath = `/engagements/ENG-1/calculation-lines/${encodeURIComponent(STATIONARY)}/history`;
    await openStationaryTrace((t) => {
      const inputs = (t as unknown as { inputs: Record<string, object> }).inputs;
      inputs["activity.total"] = { ...inputs["activity.total"], label: "Activity data (ccf)" };
      inputs["activity.total#natural-gas.therm"] = { ...inputs["activity.total"], id: "activity.total#natural-gas.therm", label: "Activity data (therm)", rows: [] };
      inputs["ef.CO2#natural-gas.therm"] = { ...inputs["ef.CO2"], id: "ef.CO2#natural-gas.therm" };
    });
    const at = "2026-12-28T15:49:05.956Z";
    const entry = (seq: number, target: string, id: string, old: unknown, now: unknown) => ({
      at, by: "Dana", target, id, side: target === "input" ? "recomputed" : null, seq, action: "edit", old_status: null, old_value: old, old_unit: null, new_status: "edited", new_value: now, new_unit: null, reason: null,
    });
    responses.byPath[historyPath] = {
      line_key: STATIONARY,
      history: [entry(1, "input", "ef.CO2", null, 53), entry(2, "input", "ef.CO2#natural-gas.therm", null, 54), entry(3, "choice", "equation:CH4#gone-fuel.gal", "eq_1", "eq_3")],
    };
    fireEvent.click(screen.getByRole("button", { name: "History" }));
    const lines = (await screen.findAllByRole("listitem")).map((li) => li.textContent!.split("Edited · ")[1]);
    expect(lines).toEqual([
      "CO₂ emission factor (ccf): none → 53",
      "CO₂ emission factor (therm): none → 54",
      "Equation (Gone Fuel, gal): eq_1 → eq_3",
    ]);
  });

  it.each([
    ["Undo accept on a line already cancelled is done", false, "Undo accept", ["cancel"]],
    ["Accept again signs in one step, never cancelling first", true, "accept", ["sign"]],
  ])("%s", async (_name, stale, press, calls) => {
    const { post, ctx, foot } = await openFoot({ stale }, (action) =>
      action === "cancel" ? Promise.reject(new ApiError(409, "not_signed", { detail: "not_signed" }, null)) : Promise.resolve(SIGNED)
    );
    const name = press === "accept" ? /^Accept / : press;
    fireEvent.click(within(foot()).getByRole("button", { name }));
    await waitFor(() => expect(post.mock.calls.map((c) => c[1])).toEqual(calls));
    if (!stale) await waitFor(() => expect(ctx.refresh).toHaveBeenCalled());
    else await waitFor(() => expect(ctx.onState).toHaveBeenCalledWith(SIGNED));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each([
    ["Accept", true, /^Accept /, ["sign"]],
    ["Undo accept", false, "Undo accept", ["cancel"]],
  ])("a double-click on %s writes once", async (_name, stale, name, calls) => {
    const { post, foot } = await openFoot({ stale }, () => Promise.resolve(SIGNED));
    const button = within(foot()).getByRole("button", { name });
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => expect((within(foot()).getByRole("button", { name: "Undo accept" }) as HTMLButtonElement).disabled).toBe(false));
    expect(post.mock.calls.map((c) => c[1])).toEqual(calls);
  });

  it("an archived engagement is said and followed", async () => {
    const { ctx, foot } = await openFoot({ stale: false }, () => Promise.reject(new ApiError(409, "engagement_archived", { detail: "engagement_archived" }, null)));
    fireEvent.click(within(foot()).getByRole("button", { name: "Undo accept" }));
    expect((await screen.findByRole("alert")).textContent).toBe("This engagement is archived. Sign-offs can't change.");
    expect(ctx.onArchived).toHaveBeenCalled();
  });

  it("a calculation line's foot and pill say accepted, and ask for Accept again when it needs review", async () => {
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    const target = { type: "calc_line", key: STATIONARY };
    const signed = { ...target, signed: true, stale: false, by: { name: "Thanishque Harshaa", initials: "TH" }, at: "2026-12-28T15:49:00.000Z" };
    const post = vi.fn((_t: unknown, action: string) => Promise.resolve(action === "sign" ? signed : { ...target, signed: false }));
    const ctx = (state: object) => ({ states: new Map([[`calc_line|${STATIONARY}`, state]]), readOnly: null, post, onState: () => {}, refresh: () => {}, onArchived: () => {}, onEngagementGone: () => {}, onForbidden: () => {} });
    renderScreen({}, ENGAGEMENT, ctx({ ...signed, stale: true }) as never);
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
    const foot = document.querySelector<HTMLElement>(".s1-sp-foot")!;
    expect(foot.textContent).toContain("Accepted by TH · 12/28/26");
    expect(foot.textContent).toContain("Needs review again");
    expect(foot.textContent).not.toMatch(/Reviewed|Sign again|examination/);
    expect(within(foot).getAllByRole("button", { name: /^Accept / })).toHaveLength(1);
    fireEvent.click(within(foot).getByRole("button", { name: /^Accept / }));
    await waitFor(() => expect(post.mock.calls.map((c) => c[1])).toEqual(["sign"]));
    post.mockClear();
    fireEvent.click(within(foot).getByRole("button", { name: "Undo accept" }));
    await waitFor(() => expect(post.mock.calls.map((c) => c[1])).toEqual(["cancel"]));
  });

  it("Accept says so when the sign-off fails after the examination is recorded", async () => {
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    const post = vi.fn(() => Promise.reject(new Error("offline")));
    const ctx = { states: new Map(), readOnly: null, post, onState: () => {}, refresh: () => {}, onArchived: () => {}, onEngagementGone: () => {}, onForbidden: () => {} };
    const { store } = renderScreen({}, ENGAGEMENT, ctx);
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: /^Accept / }));
    expect((await screen.findByRole("alert")).textContent).toContain("The examination is recorded, but the sign-off was not saved");
    expect(store.current.examinations["vr:calc:" + STATIONARY]).toMatchObject({ examinationState: "examined_no_exceptions" });
  });

  it("Accept marks only that facility's line, and the fuel row once every line of the fuel is accepted", async () => {
    const second = { ...LINES.find((l) => l.key === STATIONARY)!, key: "s1:stationary:natural-gas:fac-two", label: "Second site" };
    responses.byPath["/engagements/ENG-1/recalculation"] = { ...RESULT, calculation_lines: [...LINES, second] };
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const store = renderHook(() => useVerificationStore()).result;
    const screenFor = () => <BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} />;
    const view = render(screenFor());
    await panel("Scope 1 › Stationary combustion");
    expand(screen.getByRole("button", { name: "Kent Cannery · MMBtu" }));
    fireEvent.click(screen.getByRole("button", { name: /^Accept / }));
    expect(store.current.examinations["vr:calc:" + STATIONARY]).toBeTruthy();
    expect(store.current.examinations["vr:s1-stationary:natural-gas"]).toBeUndefined();
    view.rerender(screenFor());
    expand(screen.getByRole("button", { name: "Second site · MMBtu" }));
    fireEvent.click(screen.getByRole("button", { name: /^Accept / }));
    expect(store.current.examinations["vr:s1-stationary:natural-gas"]).toMatchObject({ examinationState: "examined_no_exceptions" });
  });

  it("Record examination stays on the other panels' lines", async () => {
    const { store } = renderScreen();
    await panel("Scope 2 › Purchased electricity");
    expand(screen.getByRole("button", { name: "Kent Cannery · MWh" }));
    fireEvent.click(screen.getByRole("button", { name: "Record examination" }));
    // The box is its buttons alone: no help line under them.
    expect(screen.getByRole("group", { name: /^Record examination/ }).textContent).not.toMatch(/Saves examiner/);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(store.current.examinations["vr:calc:" + ELECTRICITY]).toMatchObject({ examinationState: "examined_no_exceptions" });
  });

  it("keeps the other panels' rows: Electricity shows its share and the difference as a figure", async () => {
    renderScreen();
    await panel("Scope 2 › Purchased electricity");
    const row = screen.getByRole("button", { name: "Kent Cannery · MWh" }).closest("tr")!;
    expect(row.textContent).toContain("60%");
    expect(row.textContent).toContain("218.8");
    expect(row.textContent).toContain("+3.8 (+1.8%)");
    expect(row.textContent).not.toMatch(/tolerance/);
    expand(screen.getByRole("button", { name: "Kent Cannery · MWh" }));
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
    await panel("Scope 2 › Purchased electricity");
    expand(screen.getByRole("button", { name: "Kent Cannery · MWh" }));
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
    // No count and no chip: the line stands under its category once that is open.
    expect(boxes.textContent).not.toContain("Choose the EPA fuel for 'propane'");
    expect(screen.queryByRole("button", { name: /needed/ })).toBeNull();
    const row = within(boxes).getByRole("button", { name: "Stationary combustion" });
    fireEvent.click(row);
    const lines = row.closest("tr")!.nextElementSibling as HTMLElement;
    expect(lines.textContent).toContain("Choose the EPA fuel for 'propane'");
    choose(within(lines).getByLabelText("Choose the EPA fuel for 'propane'"), "Propane");
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toMatchObject({ fuel_choices: { "stationary:propane": "Propane" } });
    // The old box is not on the page.
    expect(screen.queryByRole("region", { name: "Recalculation inputs" })).toBeNull();
  });

  it("opens a row's input lines by themselves only when the category has no figure without the input", () => {
    const extra = { count: 1, blocking: true, node: null };
    expect(inputsOpenByDefault(extra, null)).toBe(true);
    expect(inputsOpenByDefault(extra, 9040)).toBe(false);
    expect(inputsOpenByDefault({ ...extra, blocking: false }, null)).toBe(false);
    expect(inputsOpenByDefault(undefined, null)).toBe(false);
  });

  it("keeps a saved fuel choice by its row, to change or clear", async () => {
    const saved: Record<string, unknown>[] = [];
    responses.byPath["/engagements/ENG-1/recalculation"] = RESULT;
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const store = renderHook(() => useVerificationStore()).result;
    const engagement = { ...ENGAGEMENT, recalculation: { fuel_choices: { "stationary:propane": "Propane" } } };
    render(<BackendVerificationResults engagement={engagement} store={store.current} onSaveInputs={async (next) => void saved.push(next as Record<string, unknown>)} onError={() => false} />);
    const boxes = await screen.findByRole("region", { name: "Reported vs recomputed" });
    const row = within(boxes).getByRole("button", { name: "Stationary combustion" });
    fireEvent.click(row);
    fireEvent.click(within(row.closest("tr")!.nextElementSibling as HTMLElement).getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect((saved[0] as { fuel_choices: object }).fuel_choices).toEqual({});
  });

  it("market-based electricity with no certificates entered does not show a permanent input needed", async () => {
    responses.byPath["/engagements/ENG-1/recalculation"] = { ...RESULT, needs_input: [] };
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const store = renderHook(() => useVerificationStore()).result;
    render(<BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} />);
    await screen.findByRole("region", { name: "Reported vs recomputed" });
    expect(screen.queryByRole("button", { name: /input.* needed/ })).toBeNull();
  });

  it("Accept examines the line, so the Examined counts move, and reads Accept", async () => {
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    const { store } = renderScreen();
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: /^Accept / }));
    expect(screen.queryByRole("button", { name: /Review/ })).toBeNull();
    expect(store.current.examinations["vr:s1-stationary:natural-gas"]).toMatchObject({ examinationState: "examined_no_exceptions" });
    expect(store.current.examinations["vr:calc:" + STATIONARY]).toMatchObject({ examinationState: "examined_no_exceptions" });
  });

  it("shows an open duplicate flag as one line by its row, and resolves it through the same route", async () => {
    const flag = { check: "Q-003", id: "qf1", open: true, resolved: null, severity: "review", category: "stationary_combustion", facility: "Kent", trigger: "t", documents: [], records: [], document_refs: [], detail: {}, title: "Possible duplicate", message: "Two bills look alike." };
    responses.byPath["/engagements/ENG-1/recalculation"] = { ...RESULT, quality_checks: [flag] };
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const store = renderHook(() => useVerificationStore()).result;
    render(<BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} />);
    const boxes = await screen.findByRole("region", { name: "Reported vs recomputed" });
    expect(boxes.textContent).not.toContain("Possible duplicate");
    const row = within(boxes).getByRole("button", { name: "Stationary combustion" });
    fireEvent.click(row);
    const lines = row.closest("tr")!.nextElementSibling as HTMLElement;
    expect(lines.textContent).toContain("Possible duplicate");
    // The full list is behind the flag; only the row's line shows.
    expect(screen.queryByRole("region", { name: "Data quality checks" })).toBeNull();
    fireEvent.click(within(lines).getByRole("button", { name: "Separate meters" }));
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Two meters at one site." } });
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Separate meters" }));
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith("/engagements/ENG-1/quality-findings/qf1/resolve", { method: "POST", body: { resolution: "separate_meters", reason: "Two meters at one site." } })
    );
  });

  it("renders the stationary panel from the response: header, lines and total", async () => {
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    renderScreen();
    const region = await panel("Scope 1 › Stationary combustion");
    // The header carries the panel's reported and recomputed totals.
    for (const figure of ["1,250", "1,275"]) expect(document.querySelector(".s1-vw-calc__head")!.textContent).toContain(figure);
    const row = within(region).getByRole("button", { name: "Kent Cannery · MMBtu" }).closest("tr")!;
    for (const figure of ["Natural gas", "3,300.0", "3,452.4", "+152.4"]) expect(row.textContent).toContain(figure);
    // Opening the line shows its own total.
    expand(lineButton());
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
    expect(within(block("Step 1 · Activity data")).getByText("Total").closest("tr")!.textContent).toContain("650,000");
    expect(block("Results").textContent).toContain("3,452.44");
  });

  it("lays a line out as Claire's steps, with the numbers as the response gives them", async () => {
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    renderScreen();
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
    const names = ["Calculation method", "Step 1 · Activity data", "Step 2 · Conversion", "Step 3 · Emissions by gas", "Results"];
    const regions = names.map((n) => block(n));
    // In Claire's order, top to bottom.
    regions.slice(1).forEach((r, i) => expect(regions[i].compareDocumentPosition(r) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy());
    expect(block("Step 1 · Activity data").textContent).toContain("650,000");
    expect(block("Results").textContent).toContain("3,452.44");
  });

  it("names the GWP set accepted on Methodology review in Step 3", async () => {
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    renderScreen();
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
    const step3 = block("Step 3 · Emissions by gas");
    expect(step3.textContent).toMatch(/GWP set\s*IPCC AR5/);
    expect(optionsOf(within(step3).getByRole("button", { name: "GWP set" })).map((o) => [o.label, o.disabled])).toEqual([["IPCC AR6", true], ["IPCC AR5", false], ["IPCC AR4", true]]);
  });

  it("opens a row and records the examination through Accept, with no Record examination button", async () => {
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: traceFixture };
    const { store } = renderScreen();
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
    expect(screen.queryByRole("button", { name: "Record examination" })).toBeNull();
    expect(store.current.examinations["vr:calc:" + STATIONARY]).toBeUndefined();
    fireEvent.click(screen.getByRole("button", { name: /^Accept / }));
    expect(store.current.examinations["vr:calc:" + STATIONARY]).toMatchObject({ examinationState: "examined_no_exceptions" });
    expect(store.current.examinations["vr:calc:" + STATIONARY].examinedBy).toBeUndefined(); // the server says who
  });

  it("files a finding raised on a panel's line under that panel's own data point", async () => {
    const { store } = renderScreen();
    await panel("Scope 2 › Purchased electricity");
    expand(screen.getByRole("button", { name: "Kent Cannery · MWh" }));
    fireEvent.click(screen.getByRole("button", { name: "Register finding" }));
    const dialog = screen.getByRole("dialog", { name: "Register finding" });
    fireEvent.change(within(dialog).getByPlaceholderText("What is wrong, in plain words"), { target: { value: "The meter read is missing." } });
    fireEvent.change(within(dialog).getByPlaceholderText("e.g. Emission factor mismatch"), { target: { value: "Missing activity data" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Register finding" }));
    expect(store.current.findings).toEqual([expect.objectContaining({ dataPointId: "vr:s2l-electricity", dataPointLabel: "Scope 2, location-based · Electricity" })]);
  });

  it("opens the stationary panel in the drawer from its row, with figures only", async () => {
    renderScreen();
    const boxes = await screen.findByRole("region", { name: "Reported vs recomputed" });
    openScope1(boxes, "Stationary combustion");
    const card = screen.getByRole("complementary", { name: /^Scope 1 · / });
    expect(within(card).getByRole("button", { name: "Kent Cannery · MMBtu" })).toBeTruthy();
    expect(card.querySelector(".s1-vw-facilities")).toBeNull();
    // Register finding is in the line's footer, after Accept and Notes; the old Record examination is Accept.
    // The drawer opens the line that was chosen.
    expect(within(card).getByRole("button", { name: "Kent Cannery · MMBtu" }).getAttribute("aria-expanded")).toBe("true");
    expect(within(card).getAllByRole("button", { name: "Register finding" })).toHaveLength(1);
    expect(within(card).queryByRole("button", { name: "Record examination" })).toBeNull();
    expect(within(card).queryByText(/Checked by system/)).toBeNull();
    fireEvent.click(within(card).getByRole("button", { name: "Close calculation" }));
    expect(screen.queryByRole("complementary", { name: /^Scope 1 · / })).toBeNull();
  });

  it("gives a role that can only read no Record examination on a facility's card, on a row with no lines", async () => {
    const mobileOnly = LINES.filter((l) => l.key.startsWith("s1:mobile"));
    responses.byPath["/engagements/ENG-1/recalculation"] = { ...RESULT, calculation_lines: mobileOnly, calculation_unplaced: [] };
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const count = async (canDecide: boolean) => {
      const store = renderHook(() => useVerificationStore()).result;
      const view = render(<BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} canDecide={canDecide} />);
      const boxes = await screen.findByRole("region", { name: "Reported vs recomputed" });
      openScope2(boxes);
      fireEvent.click(within(boxes).getAllByRole("button", { name: "Electricity" })[0]!);
      const panel = document.querySelector<HTMLElement>(".s1-vw-panel")!;
      expect(panel.querySelector(".s1-vw-card")).toBeTruthy();
      expect(panel.querySelector(".s1-cp-lines")).toBeNull();
      // A panel with no lines stays the narrow one: only panels with steps are widened.
      expect(panel.classList.contains("s1-vw-panel--wide")).toBe(false);
      const found = within(panel).queryAllByRole("button", { name: /^(Record examination|Undo)$/ }).length;
      view.unmount();
      return found;
    };
    expect(await count(true)).toBe(1);
    expect(await count(false)).toBe(0);
  });

  it("has no Scope 1 row to open when the response carries no calculation lines; a Scope 2 row keeps its facility table", async () => {
    responses.byPath["/engagements/ENG-1/recalculation"] = { ...RESULT, calculation_lines: undefined, calculation_unplaced: undefined };
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const store = renderHook(() => useVerificationStore()).result;
    render(<BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} />);
    const boxes = await screen.findByRole("region", { name: "Reported vs recomputed" });
    openScope2(boxes);
    expect(boxes.querySelector(".s1-vp-line")).toBeNull();
    fireEvent.click(within(boxes).getAllByRole("button", { name: "Electricity" })[0]!);
    expect(document.querySelector(".s1-vw-facilities")).toBeTruthy();
    expect(document.querySelector(".s1-cp-lines")).toBeNull();
  });
});

describe("company workbook column on the stationary panel (placeholder controls)", () => {
  const base = `/engagements/ENG-1/company-workbook`;
  const decidePath = (id: string) => `${base}/values/${encodeURIComponent(id)}`;
  const cell = { kind: "workbook_cell", document_id: "DOC-WB", file_name: "company.xlsx", sheet: "Fuel", cell: "C4", quote: "640000" };
  const values = [
    { id: "activity.record.1", level: "line", step: "activity", label: "Record 1", status: "suggested", value: null, unit: null, row_id: traceFixture.inputs["activity.total"].rows![0].id, suggestion: { value: 640000, unit: "therm", source: cell } },
    { id: "activity.total", level: "line", step: "activity", label: "Activity total", status: "accepted", value: 640000, unit: "therm", source: cell },
  ];

  const docsPath = "/engagements/ENG-1/documents";
  const WB = { document_id: "DOC-WB", file_name: "company.xlsx" };
  const PDF = { document_id: "DOC-PDF", file_name: "bill.pdf" };
  const located = (extra: Record<string, unknown> = {}) => ({ document_id: "DOC-WB", file_name: "company.xlsx", ai: "used", read_in_part: false, lines: [{ line_key: STATIONARY, found: ["a", "b"], not_found: ["c"], ambiguous: [] }], engagement: { found: ["d"], not_found: [], ambiguous: ["e"] }, ...extra });

  async function open(companyValues: unknown[] | null = values, canDecide = true, source: string | null = "workbook", documents: unknown[] = [WB, PDF], lastDocument: string | null = null, inventory: string[] = ["DOC-WB"]) {
    responses.byPath[docsPath] = { items: documents };
    responses.byPath[base] = { document_id: lastDocument, located_at: null, lines: {}, engagement: [], inventory_workbooks: inventory };
    responses.byPath[traceUrl(STATIONARY)] = { line_key: STATIONARY, trace: { ...traceFixture, company_values: companyValues } };
    const lines = LINES.map((l) => (l.key === STATIONARY ? { ...l, company_source: source } : l));
    responses.byPath["/engagements/ENG-1/recalculation"] = { ...RESULT, calculation_lines: lines };
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const store = renderHook(() => useVerificationStore()).result;
    render(<BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} canDecide={canDecide} />);
    await panel("Scope 1 › Stationary combustion");
    expand(lineButton());
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
    return block("Step 1 · Activity data");
  }

  const select = (step1: HTMLElement) => within(step1).getAllByLabelText("Company workbook").find((e) => e.tagName === "BUTTON")!;
  const read = (step1: HTMLElement) => within(step1).getByRole("button", { name: "Read workbook" }) as HTMLButtonElement;

  it("lists only the engagement's Excel workbooks by file name, and starts on the inventory workbook", async () => {
    const step1 = await open();
    await waitFor(() => expect(valueOf(select(step1))).toBe("DOC-WB"));
    expect(optionsOf(select(step1)).map((o) => o.label)).toEqual(["company.xlsx"]);
  });

  it("starts on the inventory workbook read last, and on nothing when there is none or no telling which", async () => {
    const other = { document_id: "DOC-WB2", file_name: "older.xls" };
    const LOG = { document_id: "DOC-LOG", file_name: "Refrigerant_Log_FY2025.xlsx" };
    const step1 = await open(values, true, "workbook", [WB, other], "DOC-WB2", ["DOC-WB", "DOC-WB2"]);
    await waitFor(() => expect(valueOf(select(step1))).toBe("DOC-WB2"));
    // Several never read; only a refrigerant log; a log someone read by mistake.
    for (const [documents, last, inventory] of [[[WB, other], null, ["DOC-WB", "DOC-WB2"]], [[LOG], null, []], [[LOG], "DOC-LOG", []]] as const) {
      cleanup();
      const again = await open(values, true, "workbook", [...documents], last, [...inventory]);
      await waitFor(() => expect(optionsOf(select(again))).toHaveLength(documents.length));
      expect(valueOf(select(again))).toBe("");
      expect(read(again).disabled).toBe(true);
    }
    cleanup();
    const both = await open(values, true, "workbook", [LOG, WB], "DOC-LOG");
    await waitFor(() => expect(valueOf(select(both))).toBe("DOC-WB"));
  });

  it("says No workbook uploaded, and keeps the picker and Read workbook disabled", async () => {
    const step1 = await open(values, true, "workbook", [PDF]);
    await waitFor(() => expect(shownIn(select(step1))).toBe("No workbook uploaded"));
    expect((select(step1) as HTMLButtonElement).disabled).toBe(true);
    expect(read(step1).disabled).toBe(true);
  });

  it("Read workbook calls locate once for the chosen workbook, fetches the trace again and says what it found", async () => {
    const step1 = await open();
    await waitFor(() => expect(valueOf(select(step1))).toBe("DOC-WB"));
    expect(within(step1).queryByRole("button", { name: /Add company value/ })).toBeNull();
    responses.byPath[`${base}/locate`] = located();
    vi.mocked(api).mockClear();
    fireEvent.click(read(step1));
    expect((await within(step1).findByRole("status")).textContent).toBe("Found 3 values, 1 not found, 1 ambiguous.");
    expect(vi.mocked(api).mock.calls.filter((c) => c[0] === `${base}/locate`)).toEqual([[`${base}/locate`, { method: "POST", body: { document_id: "DOC-WB" } }]]);
    await waitFor(() => expect(vi.mocked(api).mock.calls.some((c) => c[0] === traceUrl(STATIONARY))).toBe(true));
  });

  it("warns when Sustentra's AI failed, hit its limit, or the workbook was read in part", async () => {
    const step1 = await open();
    await waitFor(() => expect(valueOf(select(step1))).toBe("DOC-WB"));
    responses.byPath[`${base}/locate`] = located({ ai: "failed", read_in_part: true });
    fireEvent.click(read(step1));
    const line = (await within(step1).findByRole("status")).textContent ?? "";
    expect(line).toContain("Sustentra's AI could not read this workbook");
    expect(line).toContain("Only part of the workbook was read.");
    expect(line).not.toMatch(/Claude/);
    responses.byPath[`${base}/locate`] = located({ ai: "limit_reached" });
    fireEvent.click(read(step1));
    await waitFor(() => expect(within(step1).getByRole("status").textContent).toContain("reached its limit"));
  });

  it("a second click while Read workbook is running is ignored", async () => {
    const step1 = await open();
    await waitFor(() => expect(valueOf(select(step1))).toBe("DOC-WB"));
    let finish: (v: unknown) => void = () => {};
    responses.byPath[`${base}/locate`] = new Promise((resolve) => (finish = resolve));
    vi.mocked(api).mockClear();
    fireEvent.click(read(step1));
    await waitFor(() => expect(read(step1).disabled).toBe(true));
    fireEvent.click(read(step1));
    finish(located());
    await within(step1).findByRole("status");
    expect(vi.mocked(api).mock.calls.filter((c) => c[0] === `${base}/locate`)).toHaveLength(1);
  });

  it("shows the server's sentence when a read fails", async () => {
    const step1 = await open();
    await waitFor(() => expect(valueOf(select(step1))).toBe("DOC-WB"));
    responses.byPath[`${base}/locate`] = new ApiError(422, "The workbook could not be read.", null, null);
    fireEvent.click(read(step1));
    expect((await within(step1).findByRole("alert")).textContent).toContain("The workbook could not be read.");
  });

  it("draws the column with no company values at all (null)", async () => {
    const step1 = await open(null);
    expect(within(step1).queryByRole("group", { name: /Company value/ })).toBeNull();
    expect(within(step1).getByRole("button", { name: "Read workbook" })).toBeTruthy();
  });

  it("a 403 on a decision hides the controls", async () => {
    const step1 = await open();
    responses.byPath[decidePath("activity.record.1")] = new ApiError(403, "Forbidden", null, null);
    fireEvent.click(within(step1).getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(within(step1).queryByRole("button", { name: "Edit" })).toBeNull());
    expect(within(step1).queryByRole("button", { name: "Read workbook" })).toBeNull();
    delete responses.byPath[decidePath("activity.record.1")];
  });

  it("Accept, Edit and Revert post the right body for the line, and the trace is fetched again", async () => {
    const step1 = await open();
    const record = () => within(step1).getByRole("group", { name: "Company value Record 1" });
    const total = () => within(step1).getByRole("group", { name: "Company value Activity total" });
    expect(record().textContent).toMatch(/^Suggested/);
    // The cell itself shows what the workbook says, once.
    expect(record().closest("td")!.textContent).toContain("640,000");
    expect(record().closest("td")!.textContent!.match(/640,?000/g)).toHaveLength(1);
    // On a line of its own under the value, not run into it.
    for (const group of [record(), total()]) expect(group.parentElement?.tagName).toBe("DIV");
    vi.mocked(api).mockClear();

    fireEvent.click(within(record()).getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith(decidePath("activity.record.1"), { method: "POST", body: { line_key: STATIONARY, action: "accept" } }));

    fireEvent.click(within(record()).getByRole("button", { name: "Edit" }));
    fireEvent.change(within(record()).getByLabelText("Value: Record 1"), { target: { value: "630,000" } });
    fireEvent.change(within(record()).getByLabelText("Unit: Record 1"), { target: { value: "therm" } });
    fireEvent.click(within(record()).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith(decidePath("activity.record.1"), { method: "POST", body: { line_key: STATIONARY, action: "edit", value: 630000, unit: "therm" } }));

    // Claire, 28 Dec: no Reject on this panel.
    expect(within(step1).queryByRole("button", { name: /Reject/ })).toBeNull();

    // The accepted total has no Accept, and can be reverted.
    expect(within(total()).queryByRole("button", { name: "Accept" })).toBeNull();
    fireEvent.click(within(total()).getByRole("button", { name: "Revert" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith(decidePath("activity.total"), { method: "POST", body: { line_key: STATIONARY, action: "revert" } }));
    expect(vi.mocked(api).mock.calls.filter((c) => c[0] === traceUrl(STATIONARY)).length).toBeGreaterThan(1);
  });

  it("shows the server's sentence when a decision is refused, and the panel stays", async () => {
    const step1 = await open();
    const sentence = "The company workbook has not been read for this line yet. Run Locate first.";
    responses.byPath[decidePath("activity.record.1")] = new ApiError(409, sentence, { detail: sentence }, null);
    fireEvent.click(within(step1).getByRole("button", { name: "Accept" }));
    expect((await within(step1).findByRole("alert")).textContent).toContain("Run Locate first.");
    expect(within(step1).getByRole("group", { name: "Company value Record 1" })).toBeTruthy();
    delete responses.byPath[decidePath("activity.record.1")];
  });

  it("says where the line's company figures came from, in plain words", async () => {
    expect((await open(values, true, "workbook")).textContent).toContain("From the workbook");
    cleanup();
    expect((await open(values, true, "typed")).textContent).toContain("Typed on Verification");
    cleanup();
    expect((await open(values, true, null)).textContent).not.toMatch(/From the workbook|Typed on Verification/);
  });

  it("a read-only user sees the status but no Accept, Edit, Reject, Revert or workbook field", async () => {
    const step1 = await open(values, false);
    expect(within(step1).getAllByText(/^Suggested$/).length).toBeGreaterThan(0);
    for (const name of ["Accept", "Edit", "Reject", "Revert"]) expect(within(step1).queryByRole("button", { name })).toBeNull();
    expect(within(step1).queryByLabelText("Company workbook")).toBeNull();
    expect(within(step1).queryByRole("button", { name: "Read workbook" })).toBeNull();
  });
});

describe("PRO-79: a calculation line someone else accepted", () => {
  const theirs = (stale: boolean) => ({ name: "Ana Reyes", initials: "AR", user_id: "a", at: "2026-12-28T15:49:00.000Z", mine: false, stale, stale_reason: stale ? "values" : null, stale_parts: stale ? ["values"] : [] });

  it("shows their stamp, with no Accept and no Undo accept", async () => {
    const { foot } = await openFoot({ stale: false, signatures: [theirs(false)] } as { stale: boolean }, () => Promise.resolve(SIGNED));
    expect(foot().textContent).toContain("Accepted by AR · ");
    expect(within(foot()).queryByRole("button", { name: /Accept/ })).toBeNull();
  });

  it("brings Accept back when it needs review again, and signs without cancelling theirs", async () => {
    const { post, foot } = await openFoot({ stale: true, signatures: [theirs(true)] } as { stale: boolean }, () => Promise.resolve(SIGNED));
    fireEvent.click(within(foot()).getByRole("button", { name: /^Accept / }));
    await waitFor(() => expect(post.mock.calls.map((c) => c[1])).toEqual(["sign"]));
  });
});

describe("PRO-163: a click anywhere on a calculation line's row opens it", () => {
  it("opens and closes from the fuel cell and a figure, not from the end of a text selection", async () => {
    renderScreen();
    await panel("Scope 1 › Stationary combustion");
    const open = () => lineButton().getAttribute("aria-expanded");
    const row = lineButton().closest("tr")!;
    const before = open();
    fireEvent.click(row.cells[0]); // the fuel
    expect(open()).not.toBe(before);
    fireEvent.click(row.cells[2]); // a figure
    expect(open()).toBe(before);
    const range = document.createRange();
    range.selectNodeContents(row.cells[0]);
    window.getSelection()!.removeAllRanges(); // jsdom keeps one range
    window.getSelection()!.addRange(range);
    fireEvent.click(row.cells[0]);
    expect(open()).toBe(before);
    window.getSelection()!.removeAllRanges();
    fireEvent.click(lineButton()); // its own button still opens it once, not twice
    expect(open()).not.toBe(before);
  });
});

describe("Verification when the tree cannot be read again", () => {
  it("drops the accepted counts it had from the tree read before", async () => {
    responses.byPath["/engagements/ENG-1/evidence-tree"] = { blocks: { supporting: { scopes: [] } } };
    const { store, view } = renderScreen();
    const boxes = await screen.findByRole("region", { name: "Reported vs recomputed" });
    expect(boxes.textContent).toContain("accepted");
    responses.byPath["/engagements/ENG-1/evidence-tree"] = new Error("down");
    view.rerender(<BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} revision={1} />);
    await waitFor(() => expect(screen.getByRole("region", { name: "Reported vs recomputed" }).textContent).not.toContain("accepted"));
    delete responses.byPath["/engagements/ENG-1/evidence-tree"];
  });

  it("keeps a Scope 2 row's panel at its usual width, and a Scope 1 line's near full", async () => {
    renderScreen();
    const region = await screen.findByRole("region", { name: "Reported vs recomputed" });
    openScope1(region, "Stationary combustion");
    expect(document.querySelector(".s1-vw-panel")!.className).toContain("s1-vw-panel--most");
    openScope2(region);
    fireEvent.click(within(region).getAllByRole("button", { name: "Electricity" })[0]!);
    expect(document.querySelector(".s1-vw-panel")!.className).not.toContain("s1-vw-panel--most");
  });
});
