/* @vitest-environment jsdom */
import { cleanup, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const server = vi.hoisted(() => ({ trace: null as unknown, posts: [] as { path: string; body: unknown }[] }));
vi.mock("../../../lib/api", async (importActual) => {
  const actual = await importActual<typeof import("../../../lib/api")>();
  return {
    ...actual,
    api: vi.fn(async (path: string, options?: { method?: string; body?: unknown }) => {
      if (options?.method === "POST") {
        server.posts.push({ path, body: options.body });
        return {};
      }
      return path.endsWith("/trace") ? { line_key: "k", trace: server.trace } : { items: [] };
    }),
  };
});

import type { LineTrace } from "../api/calcTrace";
import { SourceBoxContext } from "../components/calc-trace/panelEditing";
import { TraceSection } from "../components/calc-trace/TraceSection";
import { VerificationSource } from "../components/VerificationSource";
import type { TraceSource } from "../types/verificationResults";
import { useVerificationStore } from "../verification/verificationStore";
import { choose, optionsOf, shownIn } from "./dropdown";
import real from "./fixtures/stationaryPanelTraces.json";

/** Claire, 28 Dec: values are changed by clicking them, equations are templates, no Reject, sources in the Source box (PRO-162). */

type Name = keyof typeof real.traces;
const traceOf = (name: Name) => structuredClone(real.traces[name]) as unknown as LineTrace;
const shownSource = vi.fn<(source: TraceSource | null) => void>();
async function open(trace: LineTrace, props: { canDecide?: boolean; gwpSet?: string | null } = {}) {
  server.trace = trace;
  const store = renderHook(() => useVerificationStore()).result.current;
  render(
    <SourceBoxContext.Provider value={shownSource}>
      <TraceSection engagementId="E1" lineKey="k" version="1" fallback={null} canDecide={props.canDecide} stationary={{ name: "Coal", totalName: "Total", gwpSet: props.gwpSet === undefined ? "IPCC AR5" : props.gwpSet, accept: { key: "vr:calc:k", store } }} />
    </SourceBoxContext.Provider>
  );
  await screen.findByRole("region", { name: "Results" });
  await waitFor(() => expect(document.querySelector("[data-trace-state]")).toBeTruthy());
}
const step3 = () => within(screen.getByRole("region", { name: "Step 3 · Emissions by gas" }));
const rows = (name: string) => within(screen.getByRole("table", { name })).getAllByRole("row").map((r) => Array.from(r.children).map((c) => c.textContent ?? ""));
const equation = (gas: string) => step3().getByRole("button", { name: new RegExp(`^${gas} equation`) });
const last = (name: string) => rows(name)[2].at(-1);

beforeEach(() => {
  server.posts = [];
  shownSource.mockClear();
});
afterEach(cleanup);

describe("a value is changed by clicking it", () => {
  const EF = "Edit CH₄ emission factor";

  it("opens the field from the keyboard, Escape closes it with nothing sent and gives the focus back", async () => {
    const user = userEvent.setup();
    await open(traceOf("eq2"));
    const value = step3().getByTitle(EF);
    value.focus();
    await user.keyboard("{Enter}");
    const field = screen.getByLabelText<HTMLInputElement>("Value: CH₄ emission factor");
    expect(field.value).toBe("274");
    await user.clear(field);
    await user.type(field, "300");
    await user.keyboard("{Escape}");
    expect(screen.queryByLabelText("Value: CH₄ emission factor")).toBeNull();
    expect(document.activeElement).toBe(step3().getByTitle(EF));
    expect(server.posts).toEqual([]);
    // The same click filled the Source box, and left the page where the reviewer types.
    expect(shownSource).toHaveBeenLastCalledWith(expect.objectContaining({ kind: "trace", quiet: true }));
  });

  it("has no Edit in a menu from Step 2 on, and no Reject anywhere", async () => {
    const user = userEvent.setup();
    await open(traceOf("eq2"));
    expect(step3().queryByRole("button", { name: "Actions for CH₄ emission factor" })).toBeNull();
    for (const menu of screen.queryAllByRole("button", { name: /^Actions for / })) {
      await user.click(menu);
      expect(screen.queryByRole("menuitem", { name: /Reject/ })).toBeNull();
      await user.keyboard("{Escape}");
    }
    expect(screen.queryByRole("button", { name: /Reject/ })).toBeNull();
  });

  it("still loads a value rejected before, and takes it back", async () => {
    const user = userEvent.setup();
    const trace = traceOf("eq2");
    Object.assign(trace.inputs["ef.CH4"].recomputed!, { decision: { status: "rejected", value: null, reason: "Wrong table", by: "Dana", at: "2026-12-20T10:00:00Z" } });
    await open(trace);
    await user.click(step3().getByRole("button", { name: "Actions for CH₄ emission factor" }));
    await user.click(screen.getByRole("menuitem", { name: "Revert" }));
    await waitFor(() => expect(server.posts).toEqual([{ path: expect.stringContaining("/inputs/ef.CH4/recomputed"), body: { action: "revert" } }]));
  });

  it("only shows the source to someone who can't act", async () => {
    const user = userEvent.setup();
    await open(traceOf("eq2"), { canDecide: false });
    expect(step3().queryByTitle(EF)).toBeNull();
    await user.click(within(screen.getByRole("table", { name: "Step 3 · CH₄" })).getByRole("button", { name: /274/ }));
    expect(screen.queryByLabelText("Value: CH₄ emission factor")).toBeNull();
    expect(shownSource).toHaveBeenLastCalledWith(expect.objectContaining({ kind: "trace", quiet: false }));
    expect(document.querySelector(".s1-cp-srcnote")).toBeNull();
  });
});

describe("the equation of each gas is a template", () => {
  it("lists Eq1 to Eq3 for CO₂, Eq1 and Eq2 for CH₄ and N₂O", async () => {
    await open(traceOf("eq2"));
    expect(optionsOf(equation("CO2")).map((o) => [o.value, o.disabled])).toEqual([["eq_1", false], ["eq_2", false], ["eq_3", false]]);
    for (const gas of ["CH4", "N2O"]) expect(optionsOf(equation(gas)).map((o) => o.value)).toEqual(["eq_1", "eq_2"]);
  });

  it("Eq3 shows its row with an empty carbon content and no result of another equation; the other gases stay", async () => {
    await open(traceOf("eq2"));
    const [ch4, ofCo2] = [last("Results · CH₄"), last("Results · CO₂")];
    expect(ofCo2).toMatch(/\d/);
    choose(equation("CO2"), "eq_3");
    expect(shownIn(equation("CO2"))).toMatch(/^Eq3/);
    expect(rows("Step 3 · CO₂")[0].filter(Boolean)).toEqual(["Activity data (unit converted)", "Carbon content (CC)", "44/12", "Unit conversion", "Mass (mt)", "GWP", "CO₂ (mtCO₂e)"]);
    const row = rows("Step 3 · CO₂")[2];
    expect(row[1]).toMatch(/1,000/);
    expect(row[3]).toBe("—");
    expect(row[5]).toBe("44/12");
    expect(row.at(-1)).toBe("—");
    expect(last("Results · CO₂")).toBe("—");
    expect(last("Results · CH₄")).toBe(ch4);
    expect(rows(within(screen.getByRole("region", { name: "Results" })).getAllByRole("table").at(-1)!.getAttribute("aria-label")!)[2].at(-1)).toBe("—");
    expect(screen.getByText("Needs an accepted carbon content (% by mass) for this fuel.")).toBeTruthy();
    expect(server.posts).toEqual([]);
    choose(equation("CO2"), "eq_2"); // back to what the line is calculated on
    expect(last("Results · CO₂")).toBe(ofCo2);
    expect(server.posts).toEqual([]);
  });

  it("typing the carbon content saves it and puts the gas on Eq3", async () => {
    const user = userEvent.setup();
    await open(traceOf("eq2"));
    choose(equation("CO2"), "eq_3");
    await user.click(within(screen.getByRole("table", { name: "Step 3 · CO₂" })).getByRole("button", { name: /^Edit .*carbon content/i }));
    await user.type(screen.getByLabelText(/^Value: .*carbon content/i), "75");
    await user.type(screen.getByLabelText(/^Reason: .*carbon content/i), "Lab report");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(server.posts).toHaveLength(2));
    expect(server.posts[0]).toEqual({ path: expect.stringContaining("/inputs/cc/recomputed"), body: expect.objectContaining({ action: "edit", value: 75, unit: "% by mass" }) });
    expect(server.posts[1]).toEqual({ path: expect.stringContaining("/choices/equation%3ACO2"), body: { action: "choose", option_id: "eq_3", reason: "Lab report" } });
  });

  it("a fuel measured in energy shows the template and says why it can't be used", async () => {
    await open(traceOf("added"));
    choose(equation("CO2"), "eq_3");
    expect(last("Step 3 · CO₂")).toBe("—");
    expect(screen.getByText(/the fuel must be measured in mass/)).toBeTruthy();
    expect(within(screen.getByRole("table", { name: "Step 3 · CO₂" })).queryByRole("button", { name: /carbon content/i })).toBeNull();
  });
});

describe("the GWP set", () => {
  it("is a dropdown on the engagement's accepted set; another can't be picked on a line", async () => {
    await open(traceOf("eq2"));
    const field = step3().getByRole("button", { name: "GWP set" });
    expect(shownIn(field)).toBe("IPCC AR5");
    expect(optionsOf(field).filter((o) => !o.disabled).map((o) => o.label)).toEqual(["IPCC AR5"]);
  });
  it("is empty while none is accepted", async () => {
    await open(traceOf("waiting_gwp"), { gwpSet: null });
    expect(shownIn(step3().getByRole("button", { name: "GWP set" }))).toBe("—");
  });
});

describe("the Source box", () => {
  it("names the document, page and words of a value, with the way to it", async () => {
    const user = userEvent.setup();
    const go = vi.fn();
    const name = `${"a-very-long-supplier-name-".repeat(6)}.pdf`;
    render(<VerificationSource source={{ kind: "trace", side: "recomputed", open: go, source: { kind: "document", document_id: "D", file_name: name, page: 4, quote: "1,000 short tons" } }} onOpenDocument={() => {}} />);
    expect(document.body.textContent).toContain(name);
    expect(document.body.textContent).toMatch(/4/);
    expect(document.body.textContent).toContain("1,000 short tons");
    await user.click(screen.getByRole("button", { name: "Open in Supporting documents →" }));
    expect(go).toHaveBeenCalledTimes(1);
  });
  it("names the sheet and cell of a workbook value, and says when there is no source", () => {
    const view = render(<VerificationSource source={{ kind: "trace", side: "company", source: { kind: "workbook_cell", file_name: "Inventory.xlsx", sheet: "Stationary (2)", cell: "C5" } }} onOpenDocument={() => {}} />);
    expect(document.body.textContent).toMatch(/cell C5.*Inventory\.xlsx.*Stationary \(2\)/);
    view.rerender(<VerificationSource source={{ kind: "trace", side: "recomputed", source: undefined }} onOpenDocument={() => {}} />);
    expect(document.body.textContent).toContain("Not available");
  });
});
