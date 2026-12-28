/* @vitest-environment jsdom */
import { cleanup, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const server = vi.hoisted(() => ({ now: null as unknown as { trace: unknown; decisions?: unknown }, after: null as unknown, posts: [] as { path: string; body: unknown }[], history: [] as unknown[] }));
vi.mock("../../../lib/api", async (importActual) => ({
  ...(await importActual<typeof import("../../../lib/api")>()),
  api: vi.fn(async (path: string, options?: { method?: string; body?: unknown }) => {
    if (options?.method === "POST") {
      server.posts.push({ path, body: options.body });
      if (server.after) server.now = server.after as typeof server.now;
      return {};
    }
    if (path.endsWith("/history")) return { line_key: "k", history: server.history };
    return path.endsWith("/trace") ? { line_key: "k", ...server.now } : { items: [] };
  }),
}));

import { TraceSection } from "../components/calc-trace/TraceSection";
import type { StationaryExtras } from "../components/calc-trace/StationaryTrace";
import type { CalculationLine } from "../api/recalculation";
import { useVerificationStore } from "../verification/verificationStore";
import { optionsOf, shownIn } from "./dropdown";
import served from "./fixtures/heatContentLines.json";

/* What the backend serves (backend/tests/api/test_heat_content_box.py): 1,000 gal of distillate at Subpart C, alone (`one`)
 * and with 500 MMBtu on the same line (`mixed`), before its heat content is entered and with 0.138. */
type Name = keyof typeof served;

async function open(name: Name) {
  server.now = structuredClone(served[name]) as typeof server.now;
  const line = served[name].line as unknown as CalculationLine;
  const store = renderHook(() => useVerificationStore()).result.current;
  const extras: StationaryExtras = { name: "Distillate", gwpSet: "IPCC AR5", accept: { key: "vr:calc:k", store }, noFactor: (line.failed_runs ?? []).filter((f) => f.no_factor) };
  render(<TraceSection engagementId="E1" lineKey="k" version="1" fallback={<p>Summary</p>} stationary={extras} />);
  await waitFor(() => expect(document.querySelector("[data-trace-state]")).toBeTruthy());
}
const step3 = () => within(screen.getByRole("region", { name: "Step 3 · Emissions by gas" }));
const tables = (gas: string) => step3().getAllByRole("table", { name: `Step 3 · ${gas}` });
const row = (table: HTMLElement, i: number) => Array.from(within(table).getAllByRole("row")[i].children).map((c) => c.textContent ?? "").filter(Boolean);
const equations = () => step3().getAllByRole("button", { name: /^CO2 equation/ });
const HEADS = ["Activity data (unit converted)", "Heat content (HHV)", "Emission factor", "Unit conversion", "Mass (mt)", "GWP", "CO₂ (mtCO₂e)"];

beforeEach(() => Object.assign(server, { after: null, posts: [], history: [] }));
afterEach(cleanup);

async function enter(user: ReturnType<typeof userEvent.setup>, table: HTMLElement, value: string) {
  await user.click(within(table).getByRole("button", { name: "Actions for Site heat content (HHV)" }));
  await user.click(screen.getByRole("menuitem", { name: "Edit" }));
  const field = screen.getByLabelText("Value: Site heat content (HHV)");
  await user.clear(field);
  await user.type(field, value);
  await user.type(screen.getByLabelText("Reason: Site heat content (HHV)"), "Supplier's certificate");
}

describe("the heat content of a line its factor source needs one for (PRO-132)", () => {
  it("Step 3 has the Equation dropdown on Eq2 and an empty Heat content box beside the values the line has", async () => {
    await open("one_waiting");
    expect(tables("CO₂")).toHaveLength(1);
    const [table] = tables("CO₂");
    expect(row(table, 0)).toEqual(HEADS);
    const cells = row(table, 2);
    expect(cells[1]).toContain("1,000");
    expect(cells[3]).toBe("—");
    expect(cells[5]).toContain("73.96");
    expect(optionsOf(equations()[0]).map((o) => [o.label, o.disabled])).toEqual([["Eq1 · Fuel × EF", true], ["Eq2 · Fuel × HHV × EF", false], ["Eq3 · Fuel × CC × 44/12", true]]);
    expect(within(screen.getByRole("region", { name: "Results" })).getByText("Not available")).toBeTruthy(); // as before: no result yet
  });

  it("saves the value with its unit, shows the figure, and takes it back", async () => {
    const user = userEvent.setup();
    await open("one_waiting");
    server.after = structuredClone(served.one_entered);
    await enter(user, tables("CO₂")[0], "0.138");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(row(tables("CO₂")[0], 2)[3]).toContain("0.138"));
    expect(server.posts).toEqual([{ path: expect.stringContaining("/inputs/hhv/recomputed"), body: { action: "edit", value: 0.138, unit: "MMBtu/gal", reason: "Supplier's certificate" } }]);
    expect(row(tables("CO₂")[0], 2)[1]).toContain("1,000");
    expect(within(screen.getByRole("region", { name: "Results" })).getByRole("table", { name: /^Total mtCO₂e of/ }).textContent).toContain("10.24");

    server.after = structuredClone(served.one_waiting);
    await user.click(within(tables("CO₂")[0]).getByRole("button", { name: "Actions for Site heat content (HHV)" }));
    await user.click(screen.getByRole("menuitem", { name: "Revert" }));
    await waitFor(() => expect(row(tables("CO₂")[0], 2)[3]).toBe("—"));
    expect(server.posts[1].body).toEqual({ action: "revert" });
  });

  it("text is refused in the box and nothing is sent", async () => {
    const user = userEvent.setup();
    await open("one_waiting");
    await enter(user, tables("CO₂")[0], "abc");
    expect(screen.getByRole("alert").textContent).toBe("Enter a number");
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Save" }).disabled).toBe(true);
    expect(server.posts).toEqual([]);
  });

  it("says the expected range on its own line under the value, not inside the reason field where it was cut off", async () => {
    const user = userEvent.setup();
    await open("one_waiting");
    await user.click(within(tables("CO₂")[0]).getByRole("button", { name: "Actions for Site heat content (HHV)" }));
    await user.click(screen.getByRole("menuitem", { name: "Edit" }));
    expect(screen.getByText("Expected 0.069 to 0.276 MMBtu per gal.")).toBeTruthy();
    expect(screen.getByLabelText<HTMLInputElement>("Reason: Site heat content (HHV)").placeholder).toBe("Its source");
  });

  it("on a mixed line a part's value is saved on the input that names the part (PRO-128)", async () => {
    const user = userEvent.setup();
    await open("mixed_entered");
    await enter(user, tables("CO₂")[1], "0.14");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(server.posts).toHaveLength(1));
    expect(server.posts[0].path).toContain("/inputs/hhv%23distillate-fuel-oil-no-2.gal/recomputed");
  });

  it("History names a part on the part's inputs and no part on the whole line's", async () => {
    const user = userEvent.setup();
    server.history = ([["input", "share"], ["input", "gwp.CO2"], ["choice", "ef_source"], ["input", "grid_region"], ["input", "ef.CO2#distillate-fuel-oil-no-2.gal"]] as const).map(([target, id], seq) => ({
      at: "2026-12-28T15:49:05.956Z", by: "Dana", target, id, side: target === "input" ? "recomputed" : null, seq, action: "edit", old_status: null, old_value: null, old_unit: null, new_status: "edited", new_value: 1, new_unit: null, reason: null,
    }));
    await open("mixed_entered");
    await user.click(screen.getByRole("button", { name: "History" }));
    const list = await screen.findByRole("list", { name: "History" });
    const names = within(list).getAllByRole("listitem").map((li) => li.textContent!.split("Edited · ")[1].split(":")[0]);
    expect(names).toEqual(["Consolidated share", "CO₂ global warming potential", "Emission factor source", "Input", "CO₂ emission factor (gal)"]);
  });

  it("on a mixed line only the part with no factor has the box, with its own Equation dropdown", async () => {
    for (const [name, hhv] of [["mixed_waiting", "—"], ["mixed_entered", "0.138"]] as const) {
      await open(name);
      const [energy, gallons] = tables("CO₂");
      expect(row(energy, 0)).not.toContain("Heat content (HHV)");
      expect(row(energy, 2).join(" ")).toContain("36.98");
      expect(row(gallons, 0)).toEqual(HEADS);
      expect(row(gallons, 2)[3]).toContain(hhv);
      expect(within(energy).queryByRole("button", { name: /heat content/i })).toBeNull();
      expect(within(gallons).getByRole("button", { name: "Actions for Site heat content (HHV)" })).toBeTruthy();
      expect(equations().map(shownIn)).toEqual(["Eq1 · Fuel × EF", "Eq2 · Fuel × HHV × EF"]);
      cleanup();
    }
  });
});
