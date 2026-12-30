/* @vitest-environment jsdom */
import { cleanup, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const server = vi.hoisted(() => ({ trace: null as unknown, fail: false, hang: false, posts: [] as { path: string; body: unknown }[] }));
vi.mock("../../../lib/api", async (importActual) => ({
  ...(await importActual<typeof import("../../../lib/api")>()),
  api: vi.fn(async (path: string, options?: { method?: string; body?: unknown }) => {
    if (options?.method === "POST") {
      server.posts.push({ path, body: options.body });
      return path.endsWith("/locate") ? { lines: [{ found: ["activity.total"] }], engagement: {} } : {};
    }
    if (path.endsWith("/trace")) {
      if (server.hang) return new Promise(() => {});
      if (server.fail) throw new Error("offline");
      return { line_key: "k", trace: server.trace };
    }
    if (path.endsWith("/company-workbook")) return { document_id: "WB", inventory_workbooks: ["WB"] };
    if (path.includes("/documents")) return { items: [{ id: "WB", document_id: "WB", file_name: "Inventory.xlsx" }], documents: [{ document_id: "WB", file_name: "Inventory.xlsx" }] };
    return { items: [] };
  }),
}));

import type { LineTrace } from "../api/calcTrace";
import type { CalculationLine } from "../api/recalculation";
import { StationaryFallback } from "../components/calc-trace/StationaryFallback";
import type { StationaryExtras } from "../components/calc-trace/StationaryTrace";
import { TraceSection } from "../components/calc-trace/TraceSection";
import { useVerificationStore } from "../verification/verificationStore";
import real from "./fixtures/stationaryPanelTraces.json";

/** Steps 1 and 2 and Read workbook stay on the panel, whatever keeps the line from being calculated (PRO-162, items 12 and 15). */

const traceOf = (name: keyof typeof real.traces) => structuredClone(real.traces[name]) as unknown as LineTrace;
const line = structuredClone(real.lines.credit) as unknown as CalculationLine;
function extras(examined = false): StationaryExtras {
  const { result } = renderHook(() => useVerificationStore());
  if (examined) result.current.recordExamination("vr:calc:k");
  return { name: "Natural gas · Kansas City Plant", totalName: "Total mtCO₂e of Kansas City Plant / Natural Gas / Scope 1", gwpSet: "IPCC AR5", accept: { key: "vr:calc:k", store: result.current } };
}
/** A line the server could not calculate: no step at all, and why. */
function blocked(message: string, inputId = "ef_source"): LineTrace {
  return { ...traceOf("waiting_no_company"), state: "blocked", steps: [], inputs: {}, blocking: [{ input_id: inputId, message }] };
}
/** A line waiting for its heat content: Step 3's boxes only (`stationary_heat.show_waiting`). */
function waitingForHeat(): LineTrace {
  const t = traceOf("waiting_no_company");
  return { ...t, state: "blocked", steps: t.steps.filter((s) => s.id === "emissions" || s.id === "gwp"), blocking: [{ input_id: "ef_source", message: "Subpart C has no per-scf factor for Natural Gas." }] };
}
const draw = (props: { canDecide?: boolean; examined?: boolean } = {}) => {
  const own = extras(props.examined);
  return render(<TraceSection engagementId="E1" lineKey="k" version="1" fallback={<StationaryFallback line={line} extras={own} />} stationary={own} canDecide={props.canDecide} />);
};
const cells = (name: string) => within(screen.getByRole("table", { name })).getAllByRole("row").map((r) => Array.from(r.children).map((c) => c.textContent));

beforeEach(() => Object.assign(server, { trace: null, fail: false, hang: false, posts: [] }));
afterEach(cleanup);

describe("Step 1, Step 2 and Read workbook never vanish", () => {
  it.each([
    ["the source has no factor for the fuel", () => blocked("eGRID2023 has no factor for Natural Gas."), "eGRID2023 has no factor for Natural Gas."],
    ["the line waits for its heat content", waitingForHeat, "Subpart C has no per-scf factor for Natural Gas."],
    ["a heat content of 1 MMBtu was typed for a unit it can't be", () => blocked("A heat content of 1 MMBtu per scf is outside 0.000513 to 0.002052."), "A heat content of 1 MMBtu per scf"],
    ["no record is accepted", () => blocked("No accepted activity data for this line.", "activity.total"), "No accepted activity data"],
  ])("when %s", async (_, trace, reason) => {
    server.trace = trace();
    draw();
    expect(await screen.findByText(new RegExp(`Awaiting review: ${reason}`))).toBeTruthy();
    expect(screen.getByRole("table", { name: "Step 1 · Activity data" })).toBeTruthy();
    const [head, company, recomputed] = cells("Step 2 · Conversion");
    expect(head.filter(Boolean)).toEqual(["Activity data", "Unit conversion", "Activity data (unit converted)"]);
    expect(company).toEqual(["Company", "—", "×", "—", "=", "—"]);
    expect(recomputed).toEqual(["Recomputed", "—", "×", "—", "=", "—"]); // empty, never 0
    expect(screen.getByRole("button", { name: "Read workbook" })).toBeTruthy();
    for (const name of ["Step 3 · Emissions by gas", "Results"]) expect(screen.getByRole("region", { name })).toBeTruthy();
  });

  it("when the source is accepted and not loaded, the GWP set waits, or the line is accepted", async () => {
    for (const examined of [false, true]) {
      server.trace = traceOf("waiting");
      draw({ examined });
      await waitFor(() => expect(document.querySelector('[data-trace-state="complete"], [data-trace-state="blocked"], [data-trace-state="partial"]')).toBeTruthy());
      expect(screen.getByRole("table", { name: "Step 2 · Conversion" })).toBeTruthy();
      expect(screen.getByRole("button", { name: "Read workbook" })).toBeTruthy();
      cleanup();
    }
  });

  it.each([
    ["while the working loads", { hang: true }],
    ["when the server has no working for the line", {}],
    ["when the working can't be loaded", { fail: true }],
  ] as [string, { hang?: boolean; fail?: boolean }][])("%s", async (_, state) => {
    Object.assign(server, state);
    draw();
    await waitFor(() => expect(screen.getByRole("button", { name: "Read workbook" })).toBeTruthy());
    expect(screen.getByRole("table", { name: "Step 2 · Conversion" })).toBeTruthy();
    if (state.fail) expect((await screen.findByRole("alert")).textContent).toContain("could not be loaded");
    expect(screen.getAllByRole("button", { name: "Read workbook" })).toHaveLength(1);
  });

  it("keeps what Read workbook found when the figures it changed draw the panel again", async () => {
    server.trace = traceOf("added");
    const own = extras();
    const at = (version: string) => <TraceSection engagementId="E1" lineKey="k" version={version} fallback={<p>Summary</p>} stationary={own} />;
    const view = render(at("1"));
    const button = await screen.findByRole("button", { name: "Read workbook" });
    await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(false));
    await userEvent.click(button);
    expect(await screen.findByText(/^Found 1 values/)).toBeTruthy();
    view.rerender(at("2"));
    await waitFor(() => expect(screen.getByText(/^Found 1 values/)).toBeTruthy());
    expect((screen.getByRole("button", { name: "Read workbook" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("when the accepted source has no factor for the fuel, as the server says it: every figure it can't work out empty", async () => {
    server.trace = traceOf("no_factor");
    const failed = structuredClone(real.lines.no_factor) as unknown as CalculationLine;
    const own = { ...extras(), noFactor: failed.failed_runs!.filter((f) => f.no_factor) };
    render(<TraceSection engagementId="E1" lineKey="k" version="1" fallback={<StationaryFallback line={failed} extras={own} />} stationary={own} />);
    await waitFor(() => expect(document.querySelector('[data-trace-state="blocked"]')).toBeTruthy());
    expect(screen.getByText(/^Not available: .*has no per-gallon factor/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Read workbook" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /^Company workbook|workbook$/i, expanded: false })).toBeTruthy();
    expect(cells("Step 1 · Activity data").at(-1)!.at(-1)).toBe("—");
    expect(cells("Step 2 · Conversion")[2].filter((c) => /\d/.test(c ?? ""))).toEqual([]);
    for (const gas of ["CO₂", "CH₄", "N₂O"]) {
      expect(cells(`Step 3 · ${gas}`)[2].at(-1)).toBe("—");
      expect(cells(`Results · ${gas}`)[2].at(-1)).toBe("—");
    }
    expect(cells(own.totalName!)[2].at(-1)).toBe("Not available");
  });

  it("offers Read workbook to nobody who can't act", async () => {
    server.trace = blocked("eGRID2023 has no factor for Natural Gas.");
    draw({ canDecide: false });
    await screen.findByText(/eGRID2023 has no factor/);
    expect(screen.getByRole("table", { name: "Step 2 · Conversion" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Read workbook" })).toBeNull();
  });
});
