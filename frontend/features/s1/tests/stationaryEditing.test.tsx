/* @vitest-environment jsdom */
import { cleanup, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const server = vi.hoisted(() => ({ trace: null as unknown, posts: [] as { path: string; body: unknown }[], reads: 0, fail: "", refusal: "" }));
vi.mock("../../../lib/api", async (importActual) => {
  const actual = await importActual<typeof import("../../../lib/api")>();
  return {
    ...actual,
    api: vi.fn(async (path: string, options?: { method?: string; body?: unknown }) => {
      if (options?.method === "POST") {
        server.posts.push({ path, body: options.body });
        if (server.refusal) throw new actual.ApiError(422, server.refusal, { detail: server.refusal }, null);
        if (server.fail && path.includes(server.fail)) throw new actual.ApiError(500, "boom", null, null);
        return {};
      }
      if (path.endsWith("/trace")) server.reads += 1;
      return path.endsWith("/trace") ? { line_key: "k", trace: server.trace } : { items: [] };
    }),
  };
});

import type { LineTrace } from "../api/calcTrace";
import { SourceBoxContext } from "../components/calc-trace/panelEditing";
import { besideField } from "../components/calc-trace/TraceSourceNote";
import { TraceSection } from "../components/calc-trace/TraceSection";
import { VerificationSource } from "../components/VerificationSource";
import type { TraceSource } from "../types/verificationResults";
import { useVerificationStore } from "../verification/verificationStore";
import { choose, optionsOf, shownIn } from "./dropdown";
import real from "./fixtures/stationaryPanelTraces.json";

/** Claire, 28 Dec: values are changed by clicking them, equations are templates, no Reject, sources in the Source box (PRO-162). */

type Name = keyof typeof real.traces;
const traceOf = (name: Name) => structuredClone(real.traces[name]) as unknown as LineTrace;
const shownSource = vi.fn<(source: TraceSource | null) => boolean>(() => false);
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
  server.fail = "";
  server.refusal = "";
  shownSource.mockClear();
});
afterEach(cleanup);

/** The button a value of Step 3 is: named by the value itself. */
const EF = /^274 g/;
const valueOf = (value: RegExp) => step3().getByRole("button", { name: value });

describe("a value is changed by clicking it", () => {

  it("opens the field from the keyboard, Escape closes it with nothing sent and gives the focus back", async () => {
    const user = userEvent.setup();
    await open(traceOf("eq2"));
    const value = valueOf(EF);
    value.focus();
    await user.keyboard("{Enter}");
    const field = screen.getByLabelText<HTMLInputElement>("Value: CH₄ emission factor");
    expect(field.value).toBe("274");
    await user.clear(field);
    await user.type(field, "300");
    await user.keyboard("{Escape}");
    expect(screen.queryByLabelText("Value: CH₄ emission factor")).toBeNull();
    expect(document.activeElement).toBe(valueOf(EF));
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
    await user.click(within(screen.getByRole("table", { name: "Step 3 · CO₂" })).getByRole("button", { name: /^carbon content/i }));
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

describe("the source of a value while it is edited", () => {
  const beside = () => document.querySelector(".s1-cp-pop");

  it("stands beside the field when the box is off screen, and takes neither the focus nor what is typed", async () => {
    const user = userEvent.setup();
    await open(traceOf("eq2"));
    await user.click(valueOf(EF));
    const field = screen.getByLabelText<HTMLInputElement>("Value: CH₄ emission factor");
    expect(beside()?.textContent).toMatch(/Citation: \S/);
    expect(document.activeElement).toBe(field);
    await user.clear(field);
    await user.type(field, "300");
    await user.click(beside()!);
    window.dispatchEvent(new Event("scroll"));
    expect(document.activeElement).toBe(field);
    expect(field.value).toBe("300");
    expect(beside()).toBeTruthy();
    await user.keyboard("{Escape}");
    expect(beside()).toBeNull();
  });

  it("is placed on every opening, not only the first", async () => {
    const user = userEvent.setup();
    await open(traceOf("eq2"));
    for (const title of [EF, /^40 g/, EF]) {
      await user.click(valueOf(title));
      expect((beside() as HTMLElement).style.top).not.toBe("");
      await user.keyboard("{Escape}");
    }
  });

  it("is said once: not beside the field too when the box is on screen", async () => {
    const user = userEvent.setup();
    await open(traceOf("eq2"));
    shownSource.mockReturnValueOnce(true);
    await user.click(valueOf(EF));
    expect(screen.getByLabelText("Value: CH₄ emission factor")).toBeTruthy();
    expect(beside()).toBeNull();
  });

  it("goes under the field, over the value at the foot of the window, and never past its edges", () => {
    const rect = (left: number, top: number, width: number, height: number) => new DOMRect(left, top, width, height);
    const [pop, view] = [{ width: 300, height: 100 }, { width: 1280, height: 900 }];
    expect(besideField(rect(500, 440, 400, 130), rect(500, 420, 400, 150), pop, view)).toEqual({ top: 574, left: 500 });
    expect(besideField(rect(1100, 740, 100, 140), rect(1100, 720, 100, 160), pop, view)).toEqual({ top: 616, left: 976 });
  });

  it("a value the line does not have empties the box: the last number's source is not its own", async () => {
    const user = userEvent.setup();
    await open(traceOf("eq2"));
    choose(equation("CO2"), "eq_3");
    await user.click(valueOf(EF));
    await user.keyboard("{Escape}");
    await user.click(within(screen.getByRole("table", { name: "Step 3 · CO₂" })).getByRole("button", { name: /^carbon content/i }));
    expect(shownSource).toHaveBeenLastCalledWith(null);
    expect(beside()).toBeNull();
  });
});

describe("what is on screen is what is saved and signed", () => {
  async function typeCarbon(user: ReturnType<typeof userEvent.setup>, value: string) {
    choose(equation("CO2"), "eq_3");
    await user.click(within(screen.getByRole("table", { name: "Step 3 · CO₂" })).getByRole("button", { name: /^carbon content/i }));
    await user.type(screen.getByLabelText(/^Value: .*carbon content/i), value);
    await user.type(screen.getByLabelText(/^Reason: .*carbon content/i), "Lab report");
  }

  it("gives the usual save error when only the equation was not saved, and reads the line again", async () => {
    const user = userEvent.setup();
    await open(traceOf("eq2"));
    const reads = server.reads;
    server.fail = "/choices/";
    await typeCarbon(user, "75");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/^Not saved\. /);
    expect(document.body.textContent).not.toMatch(/was saved|was not changed/);
    await waitFor(() => expect(server.reads).toBeGreaterThan(reads));
  });

  it("can't be accepted while an equation it is not calculated on is shown", async () => {
    await open(traceOf("eq2"));
    const accept = () => screen.getByRole<HTMLButtonElement>("button", { name: "Accept Coal" });
    expect(accept().disabled).toBe(false);
    choose(equation("CO2"), "eq_3");
    expect(accept().disabled).toBe(true);
    expect(accept().title).toBe("");
    choose(equation("CO2"), "eq_2");
    expect(accept().disabled).toBe(false);
  });

  it("writes 44/12 in both rows, and the activity with the decimals of the calculated row", async () => {
    await open(traceOf("eq2"));
    const activity = rows("Step 3 · CO₂")[2][1];
    choose(equation("CO2"), "eq_3");
    expect(rows("Step 3 · CO₂")[1][5]).toBe("44/12");
    expect(rows("Step 3 · CO₂")[2][5]).toBe("44/12");
    expect(rows("Step 3 · CO₂")[2][1]).toBe(activity);
  });

  it("stops a negative value in the field", async () => {
    const user = userEvent.setup();
    await open(traceOf("eq2"));
    await typeCarbon(user, "-5");
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Save" }).disabled).toBe(true);
    expect(screen.getByText("Enter a number")).toBeTruthy();
  });

  it("says beside the field why the server refuses a carbon content of 0, and keeps it open", async () => {
    const user = userEvent.setup();
    server.refusal = "'Carbon content (recomputed)': enter a number above 0."; // the server's own sentence
    await open(traceOf("eq2"));
    await typeCarbon(user, "0");
    await user.click(screen.getByRole("button", { name: "Save" }));
    const field = screen.getByLabelText<HTMLInputElement>(/^Value: .*carbon content/i);
    expect((await within(field.closest("form")!).findByRole("alert")).textContent).toBe(server.refusal);
    expect(field.value).toBe("0");
  });
});

describe("Step 2's conversion", () => {
  it("keeps a typed factor possible beside its dropdown", async () => {
    const user = userEvent.setup();
    await open(traceOf("eq2"));
    const step2 = within(screen.getByRole("region", { name: "Step 2 · Conversion" }));
    await user.click(step2.getByRole("button", { name: "Actions for Unit conversion" }));
    await user.click(screen.getByRole("menuitem", { name: "Edit" }));
    const field = screen.getByLabelText("Value: Unit conversion");
    await user.clear(field);
    await user.type(field, "1.02");
    await user.type(screen.getByLabelText("Reason: Unit conversion"), "Supplier's own factor");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(server.posts).toEqual([{ path: expect.stringContaining("/inputs/unit_conversion/recomputed"), body: expect.objectContaining({ action: "edit", value: 1.02 }) }]));
  });
});

describe("a very small factor", () => {
  it("opens as a plain decimal, and can be saved as it is", async () => {
    const user = userEvent.setup();
    const trace = traceOf("eq2");
    trace.inputs["ef.CH4"].recomputed!.value = 1e-7;
    for (const b of trace.steps.flatMap((s) => s.blocks)) for (const term of b.recomputed?.terms ?? []) if (term.operand.input_id === "ef.CH4") term.operand.value = 1e-7;
    await open(trace);
    await user.click(within(screen.getByRole("table", { name: "Step 3 · CH₄" })).getByRole("button", { name: /^0\.0000001 / }));
    expect(screen.getByLabelText<HTMLInputElement>("Value: CH₄ emission factor").value).toBe("0.0000001");
    await user.type(screen.getByLabelText("Reason: CH₄ emission factor"), "Checked");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(server.posts[0]?.body).toMatchObject({ action: "edit", value: 1e-7 }));
  });
});

describe("the GWP set", () => {
  const set = (more: Partial<LineTrace["choices"][number]> = {}) => ({ id: "gwp_set", label: "GWP set", chosen: "AR5", chosen_by: "default", options: ["AR6", "AR5", "AR4"].map((id) => ({ id, label: `IPCC ${id}`, available: true })), ...more }) as LineTrace["choices"][number];

  it("is picked for the line, every gas at once, in one click with no reason asked", async () => {
    const trace = traceOf("eq2");
    trace.choices.push(set());
    await open(trace);
    const field = step3().getByRole("button", { name: "GWP set" });
    expect(shownIn(field)).toBe("IPCC AR5");
    expect(optionsOf(field).map((o) => [o.label, o.disabled])).toEqual([["IPCC AR6", false], ["IPCC AR5", false], ["IPCC AR4", false]]);
    choose(field, "AR6");
    await waitFor(() => expect(server.posts).toEqual([{ path: expect.stringContaining("/choices/gwp_set"), body: { action: "choose", option_id: "AR6" } }]));
    expect(screen.queryByLabelText(/^Reason:/)).toBeNull();
  });

  it("a line's own set can be taken back", async () => {
    const user = userEvent.setup();
    const trace = traceOf("eq2");
    trace.choices.push(set({ chosen: "AR6", chosen_by: "reviewer", decision: { status: "edited", value: "AR6", by: "Dana", at: "2026-12-20T10:00:00Z", reason: "x" } as never }));
    await open(trace);
    await user.click(step3().getByRole("button", { name: "Revert: GWP set" }));
    await waitFor(() => expect(server.posts).toEqual([{ path: expect.stringContaining("/choices/gwp_set"), body: { action: "revert" } }]));
  });

  it("shows the accepted set where the working carries no choice of it", async () => {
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
