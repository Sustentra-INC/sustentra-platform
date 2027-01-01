/* @vitest-environment jsdom */
import { cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const server = vi.hoisted(() => ({
  trace: null as unknown,
  gets: 0,
  posts: [] as { path: string; body: unknown }[],
  postError: null as unknown,
  /** The trace the server answers with after a POST succeeds. */
  after: null as unknown,
  /** The line's decisions, on the trace response. */
  decisions: undefined as unknown,
}));
vi.mock("../../../lib/api", async (importActual) => ({
  ...(await importActual<typeof import("../../../lib/api")>()),
  api: vi.fn(async (path: string, options?: { method?: string; body?: unknown }) => {
    if (options?.method === "POST") {
      server.posts.push({ path, body: options.body });
      if (server.postError) throw server.postError;
      if (server.after) server.trace = server.after;
      return {};
    }
    if (path.endsWith("/trace")) {
      server.gets += 1;
      return { line_key: "k", trace: server.trace, decisions: server.decisions };
    }
    return { items: [] };
  }),
}));

import { ApiError } from "../../../lib/api";
import type { LineTrace, TraceInputRow } from "../api/calcTrace";
import type { CalculationLine } from "../api/recalculation";
import { CalculationPanels, panelIds } from "../components/CalculationPanels";
import { NotesContext, type NotesContextValue } from "../components/Notes";
import { StationaryFallback } from "../components/calc-trace/StationaryFallback";
import type { StationaryExtras } from "../components/calc-trace/StationaryTrace";
import { TraceSection } from "../components/calc-trace/TraceSection";
import { READ_ONLY_TEXT } from "../components/calc-trace/TraceActions";
import { periodText } from "../components/calc-trace/format";
import { optionsOf, shownIn } from "./dropdown";
import { useVerificationStore } from "../verification/verificationStore";
import real from "./fixtures/stationaryPanelTraces.json";

/*
 * What the backend serves for a stationary line (backend/tests/services/calc_trace helpers), at a 60% share with a company
 * figure of 46,000 MMBtu: `added` is 40,000 + 5,000; `credit` is 40,000 and a record of −5,000; `waiting` has no accepted
 * source or GWP set (`waiting_no_company`: nor a company figure); `wood` has biogenic CO₂; `one` is one record of 5,000,
 * `one_credit` the same with −; `mixed` is 750 MMBtu and 1,000 ccf; `eq2` and `eq3` are coal; `therms` is 650,000 therms. `lines` are recalculation lines, `zero` one whose records add up to 0.
 */
type Name = keyof typeof real.traces;
const traceOf = (name: Name) => structuredClone(real.traces[name]) as unknown as LineTrace;
const lineOf = (name: keyof typeof real.lines) => structuredClone(real.lines[name]) as unknown as CalculationLine;
const rowsOf = (t: LineTrace) => t.inputs["activity.total"].rows!;

function extras(reported?: StationaryExtras["reported"]): StationaryExtras {
  const store = renderHook(() => useVerificationStore()).result.current;
  return { name: "Natural gas · Kansas City Plant", totalName: "Total mtCO₂e of Kansas City Plant / Natural Gas / Scope 1", gwpSet: "IPCC AR5", accept: { key: "vr:calc:k", store }, reported };
}
async function open(trace: LineTrace, props: { canDecide?: boolean } = {}, reported?: StationaryExtras["reported"]) {
  server.trace = trace;
  render(<TraceSection engagementId="E1" lineKey="k" version="1" fallback={<p>Summary</p>} stationary={extras(reported)} {...props} />);
  await waitFor(() => expect(document.querySelector("[data-trace-state]")).toBeTruthy());
}
/** The text of a table's cells, row by row, without the operators' screen-reader names. */
const grid = (name: string | RegExp) => within(screen.getByRole("table", { name })).getAllByRole("row").map((r) => Array.from(r.children).map((c) => c.textContent));
const step1 = () => within(screen.getByRole("table", { name: "Step 1 · Activity data" }));
const RESULT_ROW = ["Mass (mt)", "mtCO₂e", "", "Consolidated share (%)", "", "Mass (mt) (share-adjusted)", "", "mtCO₂e (share-adjusted)"];

const FEB = "Operator of 02/01/25 · FEB.pdf";
async function switchFeb(user: ReturnType<typeof userEvent.setup>, from = "+", to = "−") {
  await user.click(screen.getByRole("button", { name: `${FEB}: ${from}` }));
  await user.type(screen.getByLabelText(`Reason: ${FEB}`), "It is a credit memo");
  await user.click(screen.getByRole("button", { name: `Use ${to}` }));
}

beforeEach(() => Object.assign(server, { trace: null, gets: 0, posts: [], postError: null, after: null, decisions: undefined }));
afterEach(cleanup);

describe("gas order (PRO-108)", () => {
  it("is CO₂, CH₄, N₂O in Step 3, Results and the Total", async () => {
    await open(traceOf("added"));
    const names = (section: string) => within(screen.getByRole("region", { name: section })).getAllByRole("table").map((t) => t.getAttribute("aria-label"));
    expect(names("Step 3 · Emissions by gas")).toEqual(["Step 3 · CO₂", "Step 3 · CH₄", "Step 3 · N₂O"]);
    expect(names("Results").slice(0, 3)).toEqual(["Results · CO₂", "Results · CH₄", "Results · N₂O"]);
    expect(grid(/^Total mtCO₂e of/)[0].filter(Boolean)).toEqual(["CO₂ (mtCO₂e) (share-adjusted)", "CH₄ (mtCO₂e) (share-adjusted)", "N₂O (mtCO₂e) (share-adjusted)", "Total (mtCO₂e)"]);
  });

  it("is the same on the summary shown while the working loads", () => {
    render(<StationaryFallback line={lineOf("credit")} extras={extras()} />);
    const names = screen.getAllByRole("table").map((t) => t.getAttribute("aria-label"));
    expect(names.filter((n) => n?.startsWith("Step 3"))).toEqual(["Step 3 · CO₂", "Step 3 · CH₄", "Step 3 · N₂O"]);
    expect(names.filter((n) => n?.startsWith("Results"))).toEqual(["Results · CO₂", "Results · CH₄", "Results · N₂O"]);
    expect(grid("Total")[0].filter(Boolean)).toEqual(["CO₂ (mtCO₂e) (share-adjusted)", "CH₄ (mtCO₂e) (share-adjusted)", "N₂O (mtCO₂e) (share-adjusted)", "Total (mtCO₂e)"]);
  });
});

describe("Step 1 (PRO-112)", () => {
  it("heads the records Period / Date and gives each its date or range and its operator", async () => {
    await open(traceOf("added"));
    expect(step1().getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Period / Date", "Company values", "Operator", "Recomputed (accepted values)"]);
    const [, jan, feb, total] = grid("Step 1 · Activity data");
    expect(jan.slice(0, 3)).toEqual(["01/01/25 – 01/31/25", "not reported", "+"]);
    expect(jan[3]).toBe("40,000.00 MMBtu");
    expect([feb[0], feb[2]]).toEqual(["02/01/25", "+"]);
    expect(total[1]).toContain("46,000.00 MMBtu");
    expect(total[3]).toContain("45,000.00 MMBtu (−1,000.00)");
  });

  it("shows a credit as − and its size, and the total with it subtracted", async () => {
    await open(traceOf("credit"));
    const [, , feb, total] = grid("Step 1 · Activity data");
    expect(feb[2]).toBe("−");
    expect(feb[3]).toBe("5,000.00 MMBtu");
    expect(total[3]).toContain("35,000.00 MMBtu");
  });

  it("leaves the period of a record with no date empty, and still names the record for its switch", async () => {
    const t = traceOf("added");
    delete rowsOf(t)[1].period;
    rowsOf(t)[1].date_missing = true;
    await open(t);
    expect(grid("Step 1 · Activity data")[2][0]).toBe("—");
    expect(screen.getByRole("button", { name: "Operator of FEB.pdf: +" })).toBeTruthy();
  });

  it("always shows the Total: with one record and with fifty", async () => {
    const one = traceOf("added");
    one.inputs["activity.total"].rows = rowsOf(one).slice(0, 1);
    await open(one);
    expect(grid("Step 1 · Activity data").map((r) => r[0])).toEqual(["Period / Date", "01/01/25 – 01/31/25", "Total"]);
    cleanup();
    const fifty = traceOf("added");
    fifty.inputs["activity.total"].rows = Array.from({ length: 50 }, (_, i): TraceInputRow => ({ ...structuredClone(rowsOf(fifty)[0]), id: `D${i}/D${i}:1`, label: `D${i}.pdf`, operator: i % 2 ? "−" : "+" }));
    await open(fifty);
    const rows = grid("Step 1 · Activity data");
    expect(rows).toHaveLength(52);
    expect(rows.slice(1, 51).map((r) => r[2])).toEqual(Array.from({ length: 50 }, (_, i) => (i % 2 ? "−" : "+")));
    expect(rows[51][0]).toBe("Total");
  });

  it("writes the summary's dates as the trace does", () => {
    expect(periodText("2025-03-05", "2025-03-05")).toBe("03/05/25");
    expect(periodText("2025-03-05", "2025-04-04")).toBe("03/05/25 – 04/04/25");
    expect(periodText("2025-04-04", "2025-03-05")).toBe("03/05/25 – 04/04/25");
    expect(periodText("2025-03-05", null)).toBe("03/05/25");
    expect(periodText(null, null)).toBeNull();
    expect(periodText("x", "y")).toBeNull();
    render(<StationaryFallback line={lineOf("credit")} extras={extras()} />);
    const rows = grid("Step 1 · Activity data");
    expect(rows[1]).toEqual(["01/01/25 – 01/31/25", "not reported", "+", "40,000.00 MMBtu"]);
    expect(rows[2]).toEqual(["02/01/25", "not reported", "−", "5,000.00 MMBtu"]);
  });
});

describe("switching a record's operator (PRO-112)", () => {
  it("asks for a reason, posts it, and shows the operator and the figures the server gives back", async () => {
    const user = userEvent.setup();
    const after = traceOf("credit");
    rowsOf(after)[1].recomputed!.value = 5000; // a switch leaves the accepted value as it is
    server.after = after;
    await open(traceOf("added"));
    await user.click(screen.getByRole("button", { name: `${FEB}: +` }));
    expect((screen.getByRole("button", { name: "Use −" }) as HTMLButtonElement).disabled).toBe(true);
    await user.type(screen.getByLabelText(`Reason: ${FEB}`), "It is a credit memo");
    await user.click(screen.getByRole("button", { name: "Use −" }));
    expect(server.posts).toEqual([
      { path: "/engagements/E1/calculation-lines/k/inputs/activity.total/FEB/FEB%3A1%3Aactivity_quantity/operator", body: { action: "edit", value: "−", reason: "It is a credit memo" } },
    ]);
    expect(await screen.findByRole("button", { name: `${FEB}: −` })).toBeTruthy();
    expect(screen.queryByLabelText(`Reason: ${FEB}`)).toBeNull();
    const rows = grid("Step 1 · Activity data");
    expect(rows[3][3]).toContain("35,000.00 MMBtu");
    expect(grid(/^Total mtCO₂e of/)[2].at(-1)).toContain("1,115.40 mtCO₂e");
  });

  it("switches back to +", async () => {
    const user = userEvent.setup();
    await open(traceOf("credit"));
    await switchFeb(user, "−", "+");
    expect(server.posts[0].body).toEqual({ action: "edit", value: "+", reason: "It is a credit memo" });
  });

  it("works from the keyboard, and gives the focus back when it is cancelled", async () => {
    const user = userEvent.setup();
    await open(traceOf("added"));
    const feb = screen.getByRole("button", { name: `${FEB}: +` });
    feb.focus();
    await user.keyboard("{Enter}");
    expect(feb.getAttribute("aria-expanded")).toBe("true");
    expect(document.activeElement).toBe(screen.getByLabelText(`Reason: ${FEB}`));
    await user.keyboard("{Escape}");
    expect(screen.queryByLabelText(`Reason: ${FEB}`)).toBeNull();
    expect(document.activeElement).toBe(feb);
    expect(server.posts).toHaveLength(0);
  });

  it.each([
    ["refused (422)", new ApiError(422, "Say why the operator is changed: a reason is required.", null, null), /a reason is required/],
    ["failed", new Error("offline"), /^Not saved\./],
  ])("says so beside the record when the save is %s, and keeps the operator and the reason", async (_, error, text) => {
    const user = userEvent.setup();
    server.postError = error;
    await open(traceOf("added"));
    await switchFeb(user);
    expect((await screen.findByRole("alert")).textContent).toMatch(text);
    expect((screen.getByLabelText(`Reason: ${FEB}`) as HTMLInputElement).value).toBe("It is a credit memo");
    expect(screen.getByRole("button", { name: `${FEB}: +` })).toBeTruthy();
    expect(server.gets).toBe(1);
  });

  it("gives the server's sentence when the working cannot take the switch (409), and the operator stays", async () => {
    const user = userEvent.setup();
    const detail = "Not applied: the activity total is decided.";
    server.postError = new ApiError(409, detail, { detail, code: "total_decided" }, null);
    await open(traceOf("added"));
    await switchFeb(user);
    expect(await screen.findByText(new RegExp(detail))).toBeTruthy();
    expect(screen.getByRole("button", { name: `${FEB}: +` })).toBeTruthy();
  });

  it("is plain text for a role that can only read, and once the server answers 403", async () => {
    await open(traceOf("credit"), { canDecide: false });
    expect(screen.queryByRole("button", { name: /^Operator of/ })).toBeNull();
    expect(grid("Step 1 · Activity data").slice(1, 3).map((r) => r[2])).toEqual(["+", "−"]);
    cleanup();
    const user = userEvent.setup();
    server.postError = new ApiError(403, "no", null, null);
    await open(traceOf("added"));
    await switchFeb(user);
    expect(await screen.findByText(new RegExp(READ_ONLY_TEXT))).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Operator of/ })).toBeNull();
    expect(grid("Step 1 · Activity data")[2][2]).toBe("+");
  });

  it("is offered on every record, also where the line then adds up to 0 or less, and can be switched back", async () => {
    const user = userEvent.setup();
    server.after = traceOf("one_credit");
    await open(traceOf("one")); // one record of 5,000
    const name = "Operator of 02/01/25 – 02/28/25 · FEB.pdf";
    await user.click(screen.getByRole("button", { name: `${name}: +` }));
    await user.type(screen.getByLabelText(`Reason: ${name}`), "It is a credit memo");
    await user.click(screen.getByRole("button", { name: "Use −" }));
    expect(await screen.findByRole("button", { name: `${name}: −` })).toBeTruthy();
    expect(grid("Step 1 · Activity data").at(-1)).toEqual(["Total", "not reported", "=", "−5,000.00 MMBtu"]);
    expect(grid(/^Total mtCO₂e of/)[2].at(-1)).toBe("−265.57 mtCO₂e");
    expect(document.querySelector("[title*='0 or less']")).toBeNull();
  });
});

describe("the panel as Claire's sheet has it", () => {
  const step3 = () => within(screen.getByRole("region", { name: "Step 3 · Emissions by gas" }));
  const buttons = (name: string) => screen.getAllByLabelText(name).filter((e) => e.tagName === "BUTTON");

  it("shows a difference on outputs only: none on an input of any step (A10)", async () => {
    await open(traceOf("added"), {}, { total: 1500, difference: -65.9145 });
    const withDiff = (name: string | RegExp) => {
      const [head, , recomputed] = grid(name);
      return head.filter((_, i) => / \([+−]/.test(recomputed[i] ?? ""));
    };
    expect(grid("Step 1 · Activity data").slice(1, 3).every((r) => !r[3]!.includes("("))).toBe(true);
    expect(withDiff("Step 2 · Conversion")).toEqual(["Activity data (unit converted)"]);
    expect(withDiff("Step 3 · CO₂")).toEqual(["Mass (mt)", "CO₂ (mtCO₂e)"]);
    expect(withDiff("Results · CO₂")).toEqual(["Mass (mt) (share-adjusted)", "mtCO₂e (share-adjusted)"]);
    expect(withDiff(/^Total mtCO₂e of/)).toEqual(["Total (mtCO₂e)"]);
  });

  it("names the method, the equations and the conversions in the sheet's words (rows 5, 10, 12, 20)", async () => {
    await open(traceOf("therms"));
    expect(within(screen.getByRole("region", { name: "Calculation method" })).getByText("EPA stationary combustion guidance (2023)")).toBeTruthy();
    expect(grid("Step 2 · Conversion")[1][3]).toBe("therms → mmBtu · × 0.1");
    expect(optionsOf(buttons("Unit conversion")[0]).map((o) => o.label)).toContain("therms → mmBtu · × 0.1");
    expect(optionsOf(buttons("CO2 equation")[0]).map((o) => o.label)).toEqual(["Eq1 · Fuel × EF", "Eq2 · Fuel × HHV × EF", "Eq3 · Fuel × CC × 44/12"]);
    expect(optionsOf(buttons("CH4 equation")[0]).map((o) => o.label)).toEqual(["Eq1 · Fuel × EF", "Eq2 · Fuel × HHV × EF"]);
    expect(step3().queryByText(/^Options:/)).toBeNull();
    expect(step3().queryByText("Heat content source")).toBeNull();
    const conversion = (name: string) => step3().getByRole("button", { name });
    const three = ["kg → mt · × 0.001", "g → mt · × 0.000001", "short tons → mt · × 0.907185"];
    expect(optionsOf(conversion("Unit conversion · CO₂")).map((o) => o.label)).toEqual(three);
    expect(shownIn(conversion("Unit conversion · CO₂"))).toBe(three[0]);
    expect(shownIn(conversion("Unit conversion · CH₄"))).toBe(three[1]);
    // A GWP is a plain number (row 22).
    expect(grid("Step 3 · CH₄")[2][9]).toBe("28");
  });

  it("writes Eq3 as the sheet does: carbon content × 44/12 × short tons to mt", async () => {
    await open(traceOf("eq3"));
    const [head, , recomputed] = grid("Step 3 · CO₂");
    expect(head.filter(Boolean)).toEqual(["Activity data (unit converted)", "Carbon content (CC)", "44/12", "Unit conversion", "Mass (mt)", "GWP", "CO₂ (mtCO₂e)"]);
    expect(recomputed.slice(1)).toEqual(["1,000 short ton", "×", "75 %", "×", "44/12", "×", "short tons → mt · × 0.907185", "=", "2,494.76 mt", "×", "1", "=", "2,494.76 mtCO₂e"]);
  });

  it("keeps Step 3's columns on a line waiting for a source, with the values it has", async () => {
    await open(traceOf("waiting_no_company"));
    const [head, company, recomputed] = grid("Step 3 · CO₂");
    expect(head.filter(Boolean)).toEqual(["Activity data (unit converted)", "Emission factor", "Unit conversion", "Mass (mt)", "GWP", "CO₂ (mtCO₂e)"]);
    expect(company.slice(1)).toEqual(["—", "×", "—", "×", "—", "=", "—", "×", "—", "=", "—"]);
    expect(recomputed.slice(1)).toEqual(["45,000.00 MMBtu", "×", "—", "×", "kg → mt · × 0.001", "=", "—", "×", "—", "=", "—"]);
  });

  it("shows Steps 1 and 3 of a line that mixes units: one table per unit", async () => {
    await open(traceOf("mixed"));
    const tables = (name: string) => screen.getAllByRole("table", { name }).map((t) => within(t).getAllByRole("row").map((r) => Array.from(r.children).map((c) => c.textContent)));
    expect(tables("Step 1 · Activity data").map((t) => t.slice(1))).toEqual([
      [["01/01/25 – 01/31/25", "not reported", "+", "750.00 MMBtu"], ["Total", "not reported", "=", "750.00 MMBtu"]],
      [["02/01/25 – 02/28/25", "not reported", "+", "1,000.00 ccf"], ["Total", "not reported", "=", "1,000.00 ccf"]],
    ]);
    expect(tables("Step 3 · CO₂").map((t) => [t[2][1], t[2].at(-1)])).toEqual([["750 MMBtu", "39.80 mtCO₂e"], ["100,000 scf", "5.44 mtCO₂e"]]);
    expect(step3().getAllByText("Equation")).toHaveLength(3); // one choice per gas, for both
  });

  it("offers an edit on the GWP and the consolidated share, with no unit on the GWP (PRO-114)", async () => {
    const user = userEvent.setup();
    await open(traceOf("added"));
    await user.click(within(screen.getByRole("table", { name: "Step 3 · CH₄" })).getAllByRole("button", { name: "28" }).at(-1)!);
    const field = screen.getByLabelText("Value: CH₄ global warming potential");
    await user.clear(field);
    await user.type(field, "30");
    await user.type(screen.getByLabelText("Reason: CH₄ global warming potential"), "Fossil methane");
    expect(step3().queryByText(/t CO₂e\/t/)).toBeNull();
    await user.click(screen.getByRole("button", { name: /^Save/ }));
    await waitFor(() => expect(server.posts).toHaveLength(1));
    expect(server.posts[0]).toMatchObject({ path: "/engagements/E1/calculation-lines/k/inputs/gwp.CH4/recomputed", body: { action: "edit", value: 30, reason: "Fossil methane" } });
    expect(within(screen.getByRole("table", { name: "Results · CO₂" })).getAllByRole("button", { name: "60%" }).at(-1)!.getAttribute("aria-expanded")).toBe("false");
    expect(document.querySelector('[title^="Edit "]')).toBeNull();
  });

  it("has one Notes icon per box, and keeps a gas's own notes reachable while it has some (A8)", async () => {
    const t = traceOf("added");
    const gasKey = t.steps.flatMap((s) => s.blocks).find((b) => b.id === "emissions.CO2")!.notes_key!;
    server.trace = t;
    const counts = new Map([[`calc_box|${gasKey}`, 1]]);
    const notes = { api: {}, counts, me: { userId: null, isAdmin: false }, onChanged: () => {} } as unknown as NotesContextValue;
    render(
      <NotesContext.Provider value={notes}>
        <TraceSection engagementId="E1" lineKey="k" version="1" fallback={null} stationary={extras()} />
      </NotesContext.Provider>
    );
    await screen.findByRole("region", { name: "Results" });
    const names = screen.getAllByRole("button", { name: /[Nn]otes? / }).map((b) => b.getAttribute("aria-label"));
    expect(names).toHaveLength(7); // five boxes, the gas that has a note, and the line's own at the foot
    for (const box of ["Calculation method", "Step 1", "Step 2", "Step 3", "Results"]) expect(names.filter((n) => n!.endsWith(` ${box}`))).toHaveLength(1);
    expect(names.filter((n) => n!.endsWith("Step 3 · CO₂"))).toHaveLength(1);
  });
});

describe("Results (PRO-112)", () => {
  it("shows mass and mtCO₂e, the share, both share-adjusted, for the company and recomputed", async () => {
    await open(traceOf("added"));
    const [head, company, recomputed] = grid("Results · CO₂");
    expect(head.slice(1)).toEqual(RESULT_ROW);
    expect(company).toEqual(["Company", "2,440.76 mt", "2,440.76 mtCO₂e", "×", "60%", "=", "1,464.46 mt", "", "1,464.46 mtCO₂e"]);
    expect(recomputed).toEqual(["Recomputed", "2,387.70 mt", "2,387.70 mtCO₂e", "×", "60%", "=", "1,432.62 mt (−31.84)", "", "1,432.62 mtCO₂e (−31.84)"]);
  });

  it("adds the three share-adjusted figures to the Total, named from the line, with no Gases added box", async () => {
    await open(traceOf("added"), {}, { total: 1465.9602, difference: -31.8687 });
    const [, company, recomputed] = grid("Total mtCO₂e of Kansas City Plant / Natural gas / Scope 1");
    expect(company).toEqual(["Company", "1,464.46 mtCO₂e", "+", "0.77 mtCO₂e", "+", "0.73 mtCO₂e", "=", "1,465.96 mtCO₂e"]);
    expect(recomputed).toEqual(["Recomputed", "1,432.62 mtCO₂e", "+", "0.76 mtCO₂e", "+", "0.72 mtCO₂e", "=", "1,434.09 mtCO₂e (−31.87)"]);
    expect(screen.queryByText("Gases added")).toBeNull();
  });

  it("keeps every column of a line waiting for a source, empty and never 0", async () => {
    await open(traceOf("waiting"));
    for (const gas of ["CO₂", "CH₄", "N₂O"]) {
      const [head, company, recomputed] = grid(`Results · ${gas}`);
      expect(head.slice(1)).toEqual(RESULT_ROW);
      expect(company).toEqual(["Company", "—", "—", "×", "100%", "=", "—", "", "—"]);
      expect(recomputed).toEqual(["Recomputed", "—", "—", "×", "100%", "=", "—", "", "—"]);
    }
    const [, company, recomputed] = grid(/^Total mtCO₂e of/);
    expect(company).toEqual(["Company", "—", "+", "—", "+", "—", "=", "Not entered"]);
    expect(recomputed).toEqual(["Recomputed", "—", "+", "—", "+", "—", "=", "—"]);
  });

  it("shows no company figure on a line the company reported nothing for, and no biogenic CO₂ row", async () => {
    await open(traceOf("wood"));
    expect(grid("Results · CO₂")[1]).toEqual(["Company", "—", "—", "×", "—", "=", "—", "", "—"]);
    expect(screen.getByRole("region", { name: "Results" }).textContent).not.toMatch(/biogenic (CO₂|mass)/i);
    // The CO₂ still counts 0: its Step 3 stops at the mass, and the Total is CH₄ and N₂O.
    expect(grid("Step 3 · CO₂")[0].at(-1)).toBe("Mass (mt)");
    expect(grid("Results · CO₂")[2].at(-1)).toBe("0.00 mtCO₂e");
    expect(grid(/^Total mtCO₂e of/)[2].filter((c) => c?.includes("mtCO₂e"))).toEqual(["0.00 mtCO₂e", "1.76 mtCO₂e", "8.35 mtCO₂e", "10.11 mtCO₂e"]);
  });

  it("gives biogenic CO₂ no GWP and no CO₂e on the summary either, as the working does", () => {
    const line = lineOf("credit");
    Object.assign(line.step3!.gases.find((g) => g.gas === "CO2")!, { biogenic: true, co2e_t: 0 });
    render(<StationaryFallback line={line} extras={extras()} />);
    expect(grid("Step 3 · CO₂")[0].at(-1)).toBe("Mass (mt)");
    expect(grid("Step 3 · CH₄")[0].at(-1)).toBe("CH₄ (mtCO₂e)");
  });

  it("keeps the notes left on the old Gases added box reachable, and shows no button without any", async () => {
    const t = traceOf("added");
    const sum = t.steps.flatMap((s) => s.blocks).find((b) => b.id === "results.sum")!;
    sum.notes_key = "k|results.sum";
    server.trace = t;
    const notes = (n: number) => ({ api: {}, counts: new Map(n ? [["calc_box|k|results.sum", n]] : []), me: { userId: null, isAdmin: false }, onChanged: () => {} }) as unknown as NotesContextValue;
    const screenWith = (n: number) => (
      <NotesContext.Provider value={notes(n)}>
        <TraceSection engagementId="E1" lineKey="k" version="1" fallback={null} stationary={extras()} />
      </NotesContext.Provider>
    );
    render(screenWith(2));
    expect(await screen.findByRole("button", { name: "2 notes on Results · gases added" })).toBeTruthy();
    cleanup();
    render(screenWith(0));
    await screen.findByRole("region", { name: "Results" });
    expect(screen.queryByRole("button", { name: /gases added/ })).toBeNull();
  });
});

describe("the company total of the last line is the one the company reported", () => {
  /** The line's row, and the last line of its panel, for a reported total of the line. */
  async function both(reported: number | null, trace: LineTrace | null = traceOf("shared")) {
    server.trace = trace;
    const line = lineOf("shared");
    const ours = line.results!.total_co2e_t!;
    Object.assign(line, { reported_total_co2e_t: reported, difference_t: reported === null ? null : ours - reported, difference_pct_of_base: null });
    const store = renderHook(() => useVerificationStore()).result.current;
    render(<CalculationPanels only={["stationary"]} engagementId="E1" lines={[line]} comparisons={[]} gwpSet="IPCC AR5" gwpSetName="IPCC AR5" settings={{}} onSave={async () => null} store={store} />);
    if (trace) await waitFor(() => expect(document.querySelector("[data-trace-state]")).toBeTruthy());
    else await waitFor(() => expect(server.gets).toBe(1));
    const row = Array.from(document.querySelector("tr.s1-vw-row")!.children).slice(2).map((c) => c.textContent);
    return { row, panel: grid(trace ? /^Total mtCO₂e of/ : "Total").slice(1) };
  }

  it.each([["the working", true], ["the summary shown while it loads", false]])("gives the row's company total and difference on %s, whatever the typed activity works out to", async (_, working) => {
    // The typed 46,000 MMBtu works out to 2,443.27.
    const { row, panel } = await both(1134, working ? traceOf("shared") : null);
    expect(row).toEqual(["1,134.0", "1,434.1", "+300.1"]);
    // Its gases are not the parts of 1,134, so none is shown as adding up to it.
    expect(panel[0]).toEqual(["Company", "—", "+", "—", "+", "—", "=", "1,134.00 mtCO₂e"]);
    expect(panel[1].at(-1)).toBe("1,434.09 mtCO₂e (+300.09)");
  });

  it.each([["the working", true], ["the summary", false]])("shows what the row shows where the workbook gives no total, on %s, and no difference", async (_, working) => {
    const { row, panel } = await both(null, working ? traceOf("shared") : null);
    expect(row).toEqual(["Not entered", "1,434.1", "—"]);
    expect(panel[0]).toEqual(["Company", "—", "+", "—", "+", "—", "=", "Not entered"]);
    expect(panel[1].at(-1)).toBe("1,434.09 mtCO₂e");
  });

  it("keeps a reported 0 a 0, and says no difference where there is none", async () => {
    expect((await both(0)).panel[0].at(-1)).toBe("0.00 mtCO₂e");
    cleanup();
    expect((await both(1434.0915)).panel.map((r) => r.at(-1))).toEqual(["1,434.09 mtCO₂e", "1,434.09 mtCO₂e"]);
  });

  it("takes the difference from the figure on screen while the row still has the one before a decision", async () => {
    await open(traceOf("credit"), {}, { total: 1134, difference: 300.09 });
    expect(grid(/^Total mtCO₂e of/)[2].at(-1)).toBe("1,115.40 mtCO₂e (−18.60)");
  });

  it("gives no difference where the row gives none: a line that is not in the total", async () => {
    await open(traceOf("net"), {}, { total: 2500, difference: null });
    expect(grid(/^Total mtCO₂e of/).slice(1).map((r) => r.at(-1)).join()).not.toContain("(");
  });
});

describe("a line whose records add up to 0 or less", () => {
  it("does not take the page down: its records show, everything after them is empty", async () => {
    server.trace = null; // the server has no working for it
    const store = renderHook(() => useVerificationStore()).result.current;
    render(<CalculationPanels only={["stationary"]} engagementId="E1" lines={[lineOf("zero")]} comparisons={[]} gwpSet="IPCC AR5" gwpSetName="IPCC AR5" settings={{}} onSave={async () => null} store={store} />);
    const row = screen.getByRole("button", { name: "Kansas City Plant · MMBtu" });
    expect(Array.from(row.closest("tr")!.children).slice(3).map((c) => c.textContent)).toEqual(["—", "—"]);
    await waitFor(() => expect(server.gets).toBe(1));
    expect(grid("Step 1 · Activity data")[1].slice(0, 3)).toEqual(["01/01/25 – 01/31/25", "not reported", "+"]);
    expect(grid("Results · CO₂")[2]).toEqual(["Recomputed", "—", "—", "×", "100%", "=", "—", "", "—"]);
    expect(grid("Total")[2].at(-1)).toBe("—");
  });
});

describe("what the review of 27 December found", () => {
  const editRow = async (user: ReturnType<typeof userEvent.setup>, label: string, value: string) => {
    await user.click(screen.getByRole("button", { name: `Actions for ${label}` }));
    await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
    const field = screen.getByLabelText(`Value: ${label}`) as HTMLInputElement;
    const opened = field.value;
    await user.clear(field);
    await user.type(field, value);
    await user.type(screen.getByLabelText(`Reason: ${label}`), "Read again");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(server.posts).toHaveLength(1));
    return opened;
  };
  const summary = (name: keyof typeof real.lines) => render(<StationaryFallback line={lineOf(name)} extras={extras()} />);

  it("keeps every share-adjusted figure when a share is typed on a line with a company figure, the company at its own share", async () => {
    await open(traceOf("shared"), {}, { total: 2500, difference: -1065.9085 });
    for (const [gas, company, recomputed] of [["CO₂", "2,440.76", "1,432.62"], ["CH₄", "1.29", "0.76"], ["N₂O", "1.22", "0.72"]]) {
      const rows = grid(`Results · ${gas}`);
      expect([rows[1][4], rows[1].at(-1)]).toEqual(["100%", `${company} mtCO₂e`]);
      expect(rows[2][4]).toContain("60%");
      expect(rows[2].at(-1)).toContain(`${recomputed} mtCO₂e (−`);
    }
    expect(grid(/^Total mtCO₂e of/).slice(1).map((r) => r.at(-1))).toEqual(["2,500.00 mtCO₂e", "1,434.09 mtCO₂e (−1,065.91)"]);
  });

  it("links each company figure of the working to the workbook cell it was read from", async () => {
    const trace = structuredClone(traceOf("added")) as LineTrace;
    const cell = (at: string) => ({ kind: "workbook_cell", document_id: "WB-1", file_name: "inventory.xlsx", sheet: "Calc", cell: at });
    const co2 = trace.steps.flatMap((s) => s.blocks).find((b) => b.id === "emissions.CO2")!;
    co2.company = {
      terms: [
        { op: null, operand: { column: "activity", value: null } },
        { op: "×", operand: { column: "ef", value: 35.06, unit: "kg/MMBtu", source: cell("D5") } },
        { op: "×", operand: { column: "conversion", value: null } },
      ],
      result: { column: "mass", value: null },
    } as never;
    await open(trace);
    const theirs = grid("Step 3 · CO₂")[1];
    expect(theirs.join()).toContain("35.06 kg/MMBtu");
    expect(theirs.join()).not.toMatch(/53\.06/); // never our factor in the company's row
    await userEvent.setup().click(screen.getByRole("button", { name: "35.06 kg/MMBtu" }));
    expect(document.body.textContent).toMatch(/cell D5.*inventory\.xlsx.*Sheet: Calc/);
  });

  it("puts a workbook record beside the bill for its own period, and one with no such bill on its own row", async () => {
    const trace = traceOf("added");
    const [bill] = rowsOf(trace);
    const record = (n: number, value: number, period: object | undefined, row_id?: string) => ({
      id: `activity.record.${n}`, level: "line" as const, step: "activity", label: `Record ${n}`, status: "suggested" as const, value: null, unit: null, period, row_id,
      suggestion: { value, unit: "therm", source: { kind: "workbook_cell" as const, document_id: "WB", sheet: "Fuel", cell: `C${n}` } },
    }) as NonNullable<LineTrace["company_values"]>[number];
    trace.company_values = [
      record(1, 200, { text: "Dec 2031", start: "2031-12-01", end: "2031-12-31" }),
      record(2, 85, { text: "x" }, bill.id),
      record(3, 7, { text: "Week 3" }),
      record(4, 9, undefined),
    ];
    await open(trace);
    const table = screen.getByRole("table", { name: "Step 1 · Activity data" });
    const cells = within(table).getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell").map((c) => c.textContent ?? ""));
    expect(cells[0][0]).toBe(bill.period);
    expect(cells[0][1]).toContain("85");
    const own = (value: string) => cells.find((c) => c[1].startsWith(value))!;
    expect([own("200")[0], own("200")[3]]).toEqual(["12/01/31 – 12/31/31", "—"]);
    expect(own("7")[0]).toBe("Week 3");
    expect(own("9")[0]).toBe("—");
    expect(cells.filter((c) => c[1].startsWith("200"))).toHaveLength(1);
  });

/** Step 3 with the company's working as the server fills it: the workbook's heat content is a term of each gas. */
  const withHeat = (chosen: "eq_1" | "eq_2", said: number | null = 1030) => {
    const trace = traceOf("added");
    const cell = { kind: "workbook_cell" as const, document_id: "WB", file_name: "a.xlsx", sheet: "Calc", cell: "E2" };
    for (const gas of ["CO2", "CH4", "N2O"]) {
      const block = trace.steps.flatMap((s) => s.blocks).find((b) => b.id === `emissions.${gas}`)!;
      const terms = [
        { op: null, operand: { column: "activity", value: null } },
        { op: "×", operand: { column: "hhv", value: said, unit: "Btu/scf", source: said === null ? undefined : cell } },
        { op: "×", operand: { column: "ef", value: null } },
        { op: "×", operand: { column: "conversion", value: null } },
      ];
      if (said !== null) block.company = { terms, result: { column: "mass", value: null } } as never;
      if (chosen === "eq_2") block.recomputed!.terms.splice(1, 0, { op: "×", operand: { column: "hhv", value: 0.001026, unit: "MMBtu/scf", input_id: "hhv" } } as never);
      trace.choices.find((c) => c.id === `equation:${gas}`)!.chosen = chosen;
    }
    const heat = (id: string, status: string, value: number) => ({
      id, level: "line", step: "emissions", label: id, status, value: status === "suggested" ? null : value, unit: "Btu/scf", source: cell, suggestion: { value, unit: "Btu/scf", source: cell },
    }) as unknown as NonNullable<LineTrace["company_values"]>[number];
    return { trace, heat };
  };
  const step3 = () => within(screen.getByRole("region", { name: "Step 3 · Emissions by gas" }));
  const heatCell = (gas: string) => {
    const table = step3().getByRole("table", { name: `Step 3 · ${gas}` });
    const at = within(table).getAllByRole("columnheader").findIndex((h) => h.textContent === "Heat content (HHV)");
    return at < 0 ? null : (within(table).getAllByRole("row")[1].children[at] as HTMLElement);
  };

  it.each(["eq_1", "eq_2"] as const)("takes the workbook's heat content on its own Heat content (HHV) field, once (%s)", async (chosen) => {
    const { trace, heat } = withHeat(chosen);
    trace.company_values = [heat("hhv.1", "suggested", 1030)];
    await open(structuredClone(trace));
    expect(step3().queryByRole("group", { name: "Company value hhv.1" })).toBeNull(); // nothing waits for it
    cleanup();
    trace.choices.find((c) => c.id === "equation:CO2")!.company_awaits = "hhv.1";
    await open(structuredClone(trace));
    expect(document.body.textContent).not.toContain("Workbook heat content");
    const moves = () => within(within(heatCell("CO₂")!).getByRole("group", { name: "Company value hhv.1" })).getAllByRole("button").map((b) => b.textContent);
    expect(within(heatCell("CO₂")!).getAllByRole("button", { name: /1,?030.* Btu\/scf/ })).toHaveLength(1);
    expect(heatCell("CO₂")!.textContent).toContain("Suggested");
    expect(moves()).toEqual(["Accept", "Edit"]); // no Reject (Claire, 28 Dec)
    expect(step3().getAllByRole("group", { name: "Company value hhv.1" })).toHaveLength(1); // not once per gas
    // No new words in the recomputed cell while the line waits.
    expect(within(step3().getByRole("table", { name: "Step 3 · CO₂" })).queryByText("Awaiting review")).toBeNull();
    cleanup();
    delete trace.choices.find((c) => c.id === "equation:CO2")!.company_awaits;
    trace.company_values = [heat("hhv.1", "accepted", 1030)];
    await open(structuredClone(trace));
    expect(moves()).toEqual(["Edit", "Revert"]);
  });

  it("shows each heat content once where the workbook's records state different ones", async () => {
    const { trace, heat } = withHeat("eq_1");
    for (const b of trace.steps.flatMap((s) => s.blocks)) for (const t of b.company?.terms ?? []) if (t.operand.column === "hhv") t.operand.value = null;
    trace.company_values = [heat("hhv.1", "accepted", 1030), heat("hhv.2", "accepted", 1040)];
    await open(trace);
    expect(within(heatCell("CO₂")!).getAllByRole("button", { name: /Btu\/scf/ }).map((b) => b.textContent)).toEqual(["1030 Btu/scf", "1040 Btu/scf"]);
    expect(heatCell("CO₂")!.textContent).not.toContain("—");
  });

  it("adds no words beside a default the company's workbook gave", async () => {
    const trace = traceOf("added");
    trace.choices.find((c) => c.id === "equation:CO2")!.chosen_by = "company";
    await open(trace);
    expect(within(screen.getByRole("region", { name: "Step 3 · Emissions by gas" })).queryByText("From the workbook")).toBeNull();
  });

  it("says Edited on a typed share once, not once per gas", async () => {
    await open(traceOf("shared"));
    expect(within(screen.getByRole("region", { name: "Results" })).getAllByText("Edited")).toHaveLength(1);
  });

  it("says a line that adds up to 0 or less is not counted, on the working, its summary and in the list with the company's figure", async () => {
    const sentence = "Not counted: the accepted records add up to 0 or less.";
    server.trace = traceOf("net");
    const store = renderHook(() => useVerificationStore()).result.current;
    render(<CalculationPanels only={["stationary"]} engagementId="E1" lines={[lineOf("net")]} comparisons={[]} gwpSet="IPCC AR5" gwpSetName="IPCC AR5" settings={{}} onSave={async () => null} store={store} />);
    const row = screen.getByRole("button", { name: "Kansas City Plant · MMBtu" });
    expect(Array.from(row.closest("tr")!.children).slice(2).map((c) => c.textContent)).toEqual(["2,500.0", "—", "—"]);
    expect(screen.getByText(sentence)).toBeTruthy(); // the summary, before the working arrives
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
    // Once at the top, and once more under the Total's heading, where the negative total is.
    expect(screen.getAllByText(sentence)).toHaveLength(2);
    const results = within(screen.getByRole("region", { name: "Results" }));
    expect(results.getByText(sentence).previousElementSibling?.textContent).toBe("Total mtCO₂e of Kansas City Plant / Natural gas / Scope 1");
    expect(results.getByText(sentence).nextElementSibling?.querySelector("table")?.getAttribute("aria-label")).toMatch(/^Total mtCO₂e of/);
    cleanup();
    await open(traceOf("credit"));
    expect(screen.queryByText(sentence)).toBeNull();
  });

  it("opens a subtracted record with its size and saves it subtracted; an added one stays added", async () => {
    const user = userEvent.setup();
    await open(traceOf("credit"));
    expect(await editRow(user, "Activity data · FEB.pdf", "4,800")).toBe("5000");
    expect(server.posts[0].body).toMatchObject({ action: "edit", value: -4800 });
    cleanup();
    server.posts = [];
    await open(traceOf("added"));
    expect(await editRow(user, "Activity data · FEB.pdf", "4,800")).toBe("5000");
    expect(server.posts[0].body).toMatchObject({ action: "edit", value: 4800 });
  });

  it("names the GWP set as the sheet does, in a dropdown, and shows a dash while none is accepted", async () => {
    await open(traceOf("added"));
    const step3 = () => screen.getByRole("region", { name: "Step 3 · Emissions by gas" });
    expect(shownIn(within(step3()).getByRole("button", { name: "GWP set" }))).toBe("IPCC AR5");
    cleanup();
    server.trace = traceOf("waiting_gwp");
    render(<TraceSection engagementId="E1" lineKey="k" version="1" fallback={null} stationary={{ ...extras(), gwpSet: null }} />);
    await screen.findByRole("region", { name: "Results" });
    expect(step3().textContent).toMatch(/GWP set ?—/);
    expect(optionsOf(within(step3()).getByRole("button", { name: "GWP set" })).map((o) => o.label)).toEqual(["IPCC AR6", "IPCC AR5", "IPCC AR4"]);
    expect(document.body.textContent).not.toMatch(/whole engagement/);
  });

  it("shows — for a facility with no share, never null%", () => {
    summary("unmapped");
    expect(grid("Results · CO₂")[2]).toEqual(["Recomputed", "10.612 mt", "10.61 mtCO₂e", "×", "—", "=", "—", "", "—"]);
    expect(document.body.textContent).not.toMatch(/null|undefined|NaN/);
    cleanup();
    summary("unmapped_company"); // the summary's company figures are worked on our factors: never shown as the company's
    expect(grid("Results · CO₂")[1][2]).toBe("—");
    expect(grid("Total").slice(1).map((r) => r.at(-1))).toEqual(["Not entered", "—"]);
  });

  it("shows one conversion per unit in Step 2 of a line that mixes units, on the working and on its summary", async () => {
    const rows = () => screen.getAllByRole("table", { name: "Step 2 · Conversion" }).map((t) => Array.from(within(t).getAllByRole("row")[2].children).map((c) => c.textContent).slice(1));
    const both = [
      ["750 MMBtu", "×", "No conversion · × 1", "=", "750.00 MMBtu"],
      ["1,000 ccf", "×", "CCF → scf · × 100", "=", "100,000.00 scf"],
    ];
    await open(traceOf("mixed"));
    expect(rows()).toEqual(both);
    expect(within(screen.getByRole("region", { name: "Step 2 · Conversion" })).queryByRole("button", { name: /^(Actions|Unit conversion)/ })).toBeNull();
    cleanup();
    summary("mixed");
    expect(rows()).toEqual(both);
  });

  it("never says not reported beside a company figure typed in Setup on a line that mixes units", async () => {
    server.trace = traceOf("mixed");
    const total = () => grid("Step 1 · Activity data").find((r) => r[0] === "Total")![1];
    render(<TraceSection engagementId="E1" lineKey="k" version="1" fallback={null} stationary={{ ...extras(), companySource: "typed" }} />);
    await screen.findByRole("region", { name: "Results" });
    const first = within(screen.getAllByRole("table", { name: "Step 1 · Activity data" })[0]).getAllByRole("row").at(-1)!;
    expect(first.children[1].textContent?.trim()).toBe("Typed on Verification");
    cleanup();
    render(<StationaryFallback line={lineOf("mixed")} extras={{ ...extras(), companySource: "typed" }} />);
    expect(total()).toBe("—");
  });

  it.each([["no_factor", "whole"], ["no_factor_mixed", "part"], ["no_factor_no_share", "whole"]] as const)("says a figure is not available, and why, where the accepted source has no factor (%s)", async (name, missing) => {
    const line = lineOf(name);
    const noFactor = line.failed_runs!.filter((f) => f.no_factor);
    const reason = /^Not available: .*has no per-gallon factor for Distillate Fuel Oil No\. 2/;
    server.trace = traceOf(name);
    render(<TraceSection engagementId="E1" lineKey="k" version="1" fallback={null} stationary={{ ...extras(), noFactor }} />);
    await screen.findByRole("region", { name: "Results" });
    const check = () => {
      expect(screen.getByText(reason)).toBeTruthy();
      expect(screen.queryByText(/Awaiting review/)).toBeNull();
      const results = within(screen.getByRole("region", { name: "Results" }));
      expect(results.getAllByText("Not available").length).toBeGreaterThan(0);
      if (missing === "whole") {
        for (const gas of ["CO₂", "CH₄", "N₂O"]) expect(grid(`Step 3 · ${gas}`)[2].at(-1)).toBe("—"); // its row stays, empty
        expect(document.body.textContent).not.toMatch(/\b0(\.0+)? (MMBtu|mt)|No conversion/);
      } else {
        expect(document.body.textContent).toContain("36.98 mt"); // the part that was worked stays
        const table = results.getAllByRole("table").at(-1)!;
        expect(within(table).getAllByRole("row").at(-1)!.lastElementChild!.textContent).toBe("Not available");
      }
    };
    check();
    cleanup();
    render(<StationaryFallback line={line} extras={{ ...extras(), noFactor }} />);
    check();
    expect(grid("Step 1 · Activity data").at(-1)!.at(-1)).toBe("—"); // never the other records' sum
  });

  /** The line as the page shows it, opened: first its summary, then (`working`) what the server answers for its working. */
  async function openLine(name: keyof typeof real.lines, trace: LineTrace | null) {
    server.trace = trace;
    const store = renderHook(() => useVerificationStore()).result.current;
    render(<CalculationPanels only={panelIds([lineOf(name)])} engagementId="E1" lines={[lineOf(name)]} comparisons={[]} gwpSet="IPCC AR5" gwpSetName="IPCC AR5" settings={{}} onSave={async () => null} store={store} />);
    expect(screen.getByRole("button", { name: /^(Kansas City|Chicago) Plant/ }).getAttribute("aria-expanded")).toBe("true"); // the panel opens on it
  }

  it("lists the record the source has no factor for, with no total and no difference, on the working as on its summary", async () => {
    const rows = [
      ["01/01/25 – 01/31/25", "not reported", "+", "1,000.00 gal"],
      ["02/01/25 – 02/28/25", "not reported", "+", "100.00 MMBtu"],
    ];
    const check = () => {
      const table = grid("Step 1 · Activity data").slice(1);
      expect(table.slice(0, -1)).toEqual(rows);
      const total = table.at(-1)!;
      expect([total[1]?.startsWith("500.00 MMBtu"), total.at(-1)]).toEqual([true, "—"]);
    };
    await openLine("no_factor_mixed_company", traceOf("no_factor_mixed_company"));
    expect(document.querySelector('[data-trace-state="summary"]')).toBeTruthy();
    check();
    await waitFor(() => expect(document.querySelector('[data-trace-state="partial"]')).toBeTruthy());
    check();
    // A line every record of which was worked has each record once, and its total.
    cleanup();
    await openLine("net", traceOf("net"));
    await waitFor(() => expect(document.querySelector('[data-trace-state="complete"]')).toBeTruthy());
    expect(grid("Step 1 · Activity data").slice(1).map((r) => r[0])).toEqual(["01/01/25 – 01/31/25", "02/01/25", "Total"]);
    expect(grid("Step 1 · Activity data").at(-1)!.at(-1)).toMatch(/^−4,000\.00 MMBtu/);
  });

  it("does not compare the worked part of a line with the company's whole figure, on the working or its summary", async () => {
    const check = (theirs: string[]) => {
      expect(grid("Step 2 · Conversion").slice(1).map((r) => r.at(-1))).toEqual([theirs[0], "100.00 MMBtu"]);
      expect(grid("Step 3 · CO₂").slice(1).map((r) => r.at(-1))).toEqual([theirs[1], "7.40 mtCO₂e"]);
      expect(grid("Step 3 · CO₂")[2].join()).toContain("7.396 mt,");
      expect(document.body.textContent).not.toMatch(/\([+−][\d,.]+\)/);
      expect(grid(/^Total/).at(-1)!.at(-1)).toBe("Not available");
    };
    await openLine("no_factor_mixed_company", traceOf("no_factor_mixed_company"));
    check(["—", "—"]); // the summary: nothing worked on our factors under the company's name
    await waitFor(() => expect(document.querySelector('[data-trace-state="partial"]')).toBeTruthy());
    check(["500.00 MMBtu", "36.98 mtCO₂e"]);
  });

  it("lists the records of a line of which nothing could be calculated, on the working as on its summary", async () => {
    const check = () => expect(grid("Step 1 · Activity data").slice(1)).toEqual([["01/01/25 – 01/31/25", "not reported", "+", "1,000.00 gal"], ["Total", "not reported", "=", "—"]]);
    await openLine("no_factor", traceOf("no_factor"));
    check();
    await waitFor(() => expect(document.querySelector('[data-trace-state="blocked"]')).toBeTruthy());
    check();
    expect(grid("Step 2 · Conversion")[2]).toEqual(["Recomputed", "—", "×", "—", "=", "—"]);
  });

  it.each(["electricity", "steam", "fugitive"] as const)("shows an empty share, and a real 0%%, on a line at 0 or less of another type (%s)", async (type) => {
    for (const [name, share] of [[`${type}_no_share`, "—"], [`${type}_zero_share`, "0%"]] as const) {
      await openLine(name, null);
      const row = screen.getByRole("button", { name: /^Chicago Plant/ }).closest("tr")!;
      expect(row.children[2].textContent).toBe(share);
      await waitFor(() => expect(server.gets).toBeGreaterThan(0));
      if (share === "—") expect(document.body.textContent).not.toMatch(/\b0%/);
      cleanup();
    }
  });

  it("draws no share and no 0 for a line that is not counted at a facility with no share, before and after its working is asked for", async () => {
    const check = () => {
      expect(screen.getByText("Not counted: the accepted records add up to 0 or less.")).toBeTruthy();
      expect(grid("Step 1 · Activity data").slice(1).map((r) => r.at(-1))).toEqual(["4,000.00 MMBtu", "5,000.00 MMBtu", "−1,000.00 MMBtu"]);
      for (const gas of ["CO₂", "CH₄", "N₂O"]) expect(grid(`Results · ${gas}`)[2]).toEqual(["Recomputed", "—", "—", "×", "—", "=", "—", "", "—"]);
      expect(grid("Total")[2].at(-1)).toBe("—");
      expect(document.body.textContent).not.toMatch(/\d%|\b0\.00\b|null|NaN/);
    };
    await openLine("net_unmapped", null); // the server has no working for it, so its summary stays
    check();
    await waitFor(() => expect(server.gets).toBeGreaterThan(0));
    await new Promise((done) => setTimeout(done, 0));
    check();
  });

  it("says why the source has no factor in the note and in the list, not on the emission factor source button", async () => {
    server.trace = traceOf("no_factor");
    render(<TraceSection engagementId="E1" lineKey="k" version="1" fallback={null} stationary={{ ...extras(), noFactor: lineOf("no_factor").failed_runs }} />);
    const button = await screen.findByRole("button", { name: "Emission factor source" });
    expect(button.textContent).toBe("40 CFR Part 98 Subpart C (Tables C-1 and C-2)");
    fireEvent.click(button);
    expect(screen.getByRole("option", { selected: true }).textContent).toMatch(/has no per-gallon factor/);
  });

  it("does not take a GWP before a set is accepted, and says what it waits for", async () => {
    await open(traceOf("waiting_gwp"));
    expect(screen.queryByRole("button", { name: /^Actions for .*warming potential/ })).toBeNull();
    const cell = within(screen.getByRole("table", { name: "Step 3 · CH₄" })).getByTitle(/accept the GWP set there to calculate CO₂e/);
    expect(cell.textContent).toBe("—");
    // The share-adjusted mass needs no GWP.
    expect(grid("Results · CO₂")[2]).toEqual(["Recomputed", "2,387.70 mt", "—", "×", "100%", "=", "2,387.70 mt (−53.06)", "", "—"]);
  });

  it("says which GWP set changed on a GWP that was typed before, with no unit, also where the number is the same", async () => {
    server.decisions = lineOf("stale").decisions;
    await open(traceOf("stale"));
    const notes = screen.getAllByRole("status").map((n) => n.textContent).filter((t) => t?.includes("not applied"));
    expect(notes).toHaveLength(2); // CO₂, where 1 stayed 1, and CH₄
    for (const n of notes) expect(n).toBe("Your edit was not applied: the GWP set changed from IPCC AR5 to IPCC AR6 after this GWP was entered, so the set's own GWP is used. Enter it again to use it.");
    expect(document.body.textContent).not.toMatch(/t CO₂e\/t/);
  });

  it("says a typed GWP that another set put out of use was not applied, and does not mark the set's own number as edited", async () => {
    const decided = { status: "edited", by: "Dana", at: "2026-12-29T10:00:00.000Z", value: 30, reason: "Lab" };
    const line = (inUse: boolean) => {
      const trace = traceOf("added");
      trace.inputs["gwp.CH4"].recomputed = { ...trace.inputs["gwp.CH4"].recomputed!, decision: decided } as never;
      server.decisions = { applied: [], not_applied: inUse ? [] : [{ target: "input", id: "gwp.CH4", side: "recomputed", status: "edited", reason: "stale", message: "Not applied: the GWP set changed.", entered: { value: 30, unit: "t CO2e/t" } }] };
      return trace;
    };
    const marks = () => within(screen.getByRole("table", { name: "Step 3 · CH₄" })).queryAllByText("Edited").length;
    await open(line(true));
    expect(marks()).toBe(1);
    cleanup();
    await open(line(false));
    expect(marks()).toBe(0);
    expect(screen.getByText("Your edit was not applied: the GWP set changed.")).toBeTruthy();
    expect(screen.getByRole("button", { name: /^Actions for .*CH₄.*(GWP|warming)/i })).toBeTruthy(); // Revert stays
  });

  it("says a share that was not applied once, on the first gas", async () => {
    server.decisions = { applied: [], not_applied: [{ target: "input", id: "share", side: "recomputed", status: "edited", reason: "stale", automatic_then: { value: 50, unit: "%" }, automatic_now: { value: 60, unit: "%" } }] };
    await open(traceOf("added"));
    expect(screen.getAllByText(/it wasn't applied/)).toHaveLength(1);
    expect(within(screen.getByRole("table", { name: "Results · CO₂" })).getByText(/it wasn't applied/)).toBeTruthy();
  });

  it("does not contradict the working on the summary: the typed share is not the company's, and a switched record is subtracted", () => {
    summary("shared");
    const [, company, recomputed] = grid("Results · CO₂");
    expect([company[4], recomputed[4]]).toEqual(["—", "60%"]);
    cleanup();
    summary("net");
    expect(grid("Step 1 · Activity data").slice(1).map((r) => r.slice(2))).toEqual([["+", "5,000.00 MMBtu"], ["−", "9,000.00 MMBtu"], ["=", "−4,000.00 MMBtu"]]);
  });

  it("writes the summary's figures as the working writes them", async () => {
    // Every cell the summary fills reads as the working's; what the summary does not have (a difference, a name,
    // the company's share-adjusted mass a mass is aligned to) is left out.
    const cells = () => screen.getAllByRole("table").flatMap((t) => within(t).getAllByRole("row").slice(1).flatMap((r) => Array.from(r.children).map((c, i) => [`${t.getAttribute("aria-label")!.replace(/^Total.*/, "Total")}|${r.children[0].textContent}|${i}`, (c.textContent ?? "").replace(/ \([+−][\d,.]+\)$/, "").replace(/ Typed on Verification$/, "").replace(/0+ mt$/, " mt")] as const)));
    summary("credit");
    const own = new Map(cells());
    cleanup();
    await open(traceOf("credit"));
    const different = cells().filter(([key, text]) => own.get(key) !== undefined && own.get(key) !== "—" && own.get(key) !== text);
    expect(different).toEqual([]);
  });

  it("writes a column's two figures with the same decimals, and one minus sign", async () => {
    const decimals = (text: string | null) => (text ?? "").match(/^[−\d,]+(?:\.(\d+))?/)?.[1]?.length ?? 0;
    for (const name of ["net", "eq2_company", "added"] as const) {
      await open(traceOf(name));
      for (const table of ["Step 3 · CO₂", "Step 3 · CH₄", "Step 3 · N₂O", "Results · CO₂", "Results · CH₄", "Results · N₂O", /^Total mtCO₂e of/]) {
        const [head, company, recomputed] = grid(table);
        head.forEach((h, i) => {
          if (/Mass|mtCO₂e/.test(h ?? "") && ![company[i], recomputed[i]].includes("—") && company[i] !== "Not entered") expect([name, h, decimals(recomputed[i])]).toEqual([name, h, decimals(company[i])]);
        });
      }
      expect(document.body.textContent).not.toMatch(/(^|[\s(])-\d/);
      cleanup();
    }
  });
});

describe("what no test caught before", () => {
  it("says on the input why a decision was not applied", async () => {
    server.decisions = { applied: [], not_applied: [{ target: "input", id: "ef.CO2", side: "recomputed", status: "edited", reason: "blocked", message: "Not applied: the emission factor source is not accepted." }] };
    await open(traceOf("added"));
    expect(within(screen.getByRole("table", { name: "Step 3 · CO₂" })).getByText("Your edit was not applied: the emission factor source is not accepted.")).toBeTruthy();
  });

  it("lets only the mass conversion the factor needs be picked", async () => {
    await open(traceOf("added"));
    const pickable = (gas: string) => optionsOf(screen.getByRole("button", { name: `Unit conversion · ${gas}` })).filter((o) => !o.disabled).map((o) => o.label);
    expect(pickable("CO₂")).toEqual(["kg → mt · × 0.001"]);
    expect(pickable("CH₄")).toEqual(["g → mt · × 0.000001"]);
  });

  it("has no operator button on a line whose records cannot be decided", async () => {
    await open(traceOf("mixed"));
    expect(screen.queryByRole("button", { name: /^Operator of/ })).toBeNull();
    expect(screen.getAllByRole("table", { name: "Step 1 · Activity data" })).toHaveLength(2);
  });

  it("builds the Total from the share-adjusted figure of each gas", async () => {
    await open(traceOf("shared"));
    const total = grid(/^Total mtCO₂e of/);
    ["CO₂", "CH₄", "N₂O"].forEach((gas, i) => {
      const result = grid(`Results · ${gas}`);
      expect(total[2][1 + 2 * i]).toBe(result[2].at(-1)!.replace(/ \(.*/, ""));
    });
  });

  it("shows a typed Step 2 factor as typed, not the dropdown's own", async () => {
    const t = traceOf("therms");
    const input = t.inputs.unit_conversion;
    input.recomputed = { ...input.recomputed!, value: 0.11, decision: { status: "edited", by: "Dana", at: "2026-12-27T10:00:00Z", reason: "Meter certificate" } } as typeof input.recomputed;
    const op = t.steps.flatMap((s) => s.blocks).find((b) => b.id === "conversion")!.recomputed!;
    op.terms.find((x) => x.operand.input_id === "unit_conversion")!.operand.value = 0.11;
    await open(t);
    expect(within(screen.getByRole("table", { name: "Step 2 · Conversion" })).queryByRole("button", { name: "Unit conversion" })).toBeNull();
    expect(grid("Step 2 · Conversion")[2][3]).toContain("0.11");
    expect(grid("Step 2 · Conversion")[2][3]).toContain("Edited");
  });
});
