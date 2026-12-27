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
      return { line_key: "k", trace: server.trace };
    }
    return { items: [] };
  }),
}));

import { ApiError } from "../../../lib/api";
import type { LineTrace, TraceInputRow } from "../api/calcTrace";
import type { CalculationLine } from "../api/recalculation";
import { CalculationPanels } from "../components/CalculationPanels";
import { NotesContext, type NotesContextValue } from "../components/Notes";
import { StationaryFallback } from "../components/calc-trace/StationaryFallback";
import type { StationaryExtras } from "../components/calc-trace/StationaryTrace";
import { TraceSection } from "../components/calc-trace/TraceSection";
import { READ_ONLY_TEXT } from "../components/calc-trace/TraceActions";
import { periodText } from "../components/calc-trace/format";
import { useVerificationStore } from "../verification/verificationStore";
import real from "./fixtures/stationaryPanelTraces.json";

/*
 * What the backend serves for a stationary line (backend/tests/services/calc_trace helpers), at a 60% share with a company
 * figure of 46,000 MMBtu: `added` is 40,000 + 5,000; `credit` is 40,000 and a record of −5,000; `waiting` has no accepted
 * source or GWP set; `wood` has biogenic CO₂. `lines` are recalculation lines, `zero` one whose records add up to 0.
 */
type Name = keyof typeof real.traces;
const traceOf = (name: Name) => structuredClone(real.traces[name]) as unknown as LineTrace;
const lineOf = (name: keyof typeof real.lines) => structuredClone(real.lines[name]) as unknown as CalculationLine;
const rowsOf = (t: LineTrace) => t.inputs["activity.total"].rows!;

function extras(): StationaryExtras {
  const store = renderHook(() => useVerificationStore()).result.current;
  return { name: "Natural gas · Kansas City Plant", gwpSet: "IPCC AR5", accept: { key: "vr:calc:k", store } };
}
async function open(trace: LineTrace, props: { canDecide?: boolean } = {}) {
  server.trace = trace;
  render(<TraceSection engagementId="E1" lineKey="k" version="1" fallback={<p>Summary</p>} stationary={extras()} {...props} />);
  await waitFor(() => expect(document.querySelector("[data-trace-state]")).toBeTruthy());
}
/** The text of a table's cells, row by row, without the operators' screen-reader names. */
const grid = (name: string | RegExp) => within(screen.getByRole("table", { name })).getAllByRole("row").map((r) => Array.from(r.children).map((c) => c.textContent));
const step1 = () => within(screen.getByRole("table", { name: "Step 1 · Activity data" }));
const RESULT_ROW = ["Mass (mt)", "mtCO₂e", "", "Consolidated share (%)", "", "Mass (mt) (share-adjusted)", "", "mtCO₂e (share-adjusted)"];

const FEB = "Operator of 02/01/25 · FEB.pdf";
const JAN = "Operator of 01/01/25 – 01/31/25 · JAN.pdf";
async function switchFeb(user: ReturnType<typeof userEvent.setup>, from = "+", to = "−") {
  await user.click(screen.getByRole("button", { name: `${FEB}: ${from}` }));
  await user.type(screen.getByLabelText(`Reason: ${FEB}`), "It is a credit memo");
  await user.click(screen.getByRole("button", { name: `Use ${to}` }));
}

beforeEach(() => Object.assign(server, { trace: null, gets: 0, posts: [], postError: null, after: null }));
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
    expect(step1().getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Period / Date", "Operator", "Company values", "Recomputed (accepted values)"]);
    const [, jan, feb, total] = grid("Step 1 · Activity data");
    expect(jan.slice(0, 3)).toEqual(["01/01/25 – 01/31/25", "+", "not reported"]);
    expect(jan[3]).toBe("40,000.00 MMBtu");
    expect(feb.slice(0, 2)).toEqual(["02/01/25", "+"]);
    expect(total[2]).toContain("46,000.00 MMBtu");
    expect(total[3]).toContain("45,000.00 MMBtu (−1,000.00)");
  });

  it("shows a credit as − and its size, and the total with it subtracted", async () => {
    await open(traceOf("credit"));
    const [, , feb, total] = grid("Step 1 · Activity data");
    expect(feb[1]).toBe("−");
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
    expect(rows.slice(1, 51).map((r) => r[1])).toEqual(Array.from({ length: 50 }, (_, i) => (i % 2 ? "−" : "+")));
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
    expect(rows[1]).toEqual(["01/01/25 – 01/31/25", "+", "not reported", "40,000 MMBtu"]);
    expect(rows[2]).toEqual(["02/01/25", "−", "not reported", "5,000 MMBtu"]);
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
    expect(grid("Step 1 · Activity data").slice(1, 3).map((r) => r[1])).toEqual(["+", "−"]);
    cleanup();
    const user = userEvent.setup();
    server.postError = new ApiError(403, "no", null, null);
    await open(traceOf("added"));
    await switchFeb(user);
    expect(await screen.findByText(new RegExp(READ_ONLY_TEXT))).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Operator of/ })).toBeNull();
    expect(grid("Step 1 · Activity data")[2][1]).toBe("+");
  });

  it("is not offered where subtracting the record would leave the line at 0 or less", async () => {
    await open(traceOf("added")); // 45,000 − 2 × 40,000
    expect(screen.queryByRole("button", { name: `${JAN}: +` })).toBeNull();
    expect(step1().getByTitle("Can't be changed: the accepted records would add up to 0 or less").textContent).toBe("+");
    expect(screen.getByRole("button", { name: `${FEB}: +` })).toBeTruthy();
  });
});

describe("Results (PRO-112)", () => {
  it("shows mass and mtCO₂e, the share, both share-adjusted, for the company and recomputed", async () => {
    await open(traceOf("added"));
    const [head, company, recomputed] = grid("Results · CO₂");
    expect(head.slice(1)).toEqual(RESULT_ROW);
    expect(company).toEqual(["Company", "2,440.76 mt", "2,440.76 mtCO₂e", "×", "60%", "=", "1,464.46 mt", "", "1,464.46 mtCO₂e"]);
    expect(recomputed).toEqual(["Recomputed", "2,387.7 mt", "2,387.7 mtCO₂e", "×", "60%", "=", "1,432.62 mt (−31.84)", "", "1,432.62 mtCO₂e (−31.84)"]);
  });

  it("adds the three share-adjusted figures to the Total, named from the line, with no Gases added box", async () => {
    await open(traceOf("added"));
    const [, company, recomputed] = grid("Total mtCO₂e of Kansas City Plant / Natural gas / Scope 1");
    expect(company).toEqual(["Company", "1,464.456 mtCO₂e", "+", "0.7728 mtCO₂e", "+", "0.7314 mtCO₂e", "=", "1,465.96 mtCO₂e"]);
    expect(recomputed).toEqual(["Recomputed", "1,432.62 mtCO₂e", "+", "0.756 mtCO₂e", "+", "0.7155 mtCO₂e", "=", "1,434.09 mtCO₂e (−31.87)"]);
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
    expect(company).toEqual(["Company", "—", "+", "—", "+", "—", "=", "—"]);
    expect(recomputed).toEqual(["Recomputed", "—", "+", "—", "+", "—", "=", "—"]);
  });

  it("shows no company figure on a line the company reported nothing for, and biogenic CO₂ apart", async () => {
    await open(traceOf("wood"));
    expect(grid("Results · CO₂")[1]).toEqual(["Company", "—", "—", "×", "—", "=", "—", "", "—"]);
    expect(grid("Biogenic CO₂ (mt) (share-adjusted)")[2]).toEqual(["Recomputed", "1,640 mt", "×", "50%", "=", "820 mt"]);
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

describe("a line whose records add up to 0 or less", () => {
  it("does not take the page down: its records show, everything after them is empty", async () => {
    server.trace = null; // the server has no working for it
    const store = renderHook(() => useVerificationStore()).result.current;
    render(<CalculationPanels engagementId="E1" lines={[lineOf("zero")]} comparisons={[]} gwpSet="IPCC AR5" settings={{}} onSave={async () => null} store={store} />);
    const row = screen.getByRole("button", { name: "Kansas City Plant · MMBtu" });
    expect(Array.from(row.closest("tr")!.children).slice(3).map((c) => c.textContent)).toEqual(["—", "—"]);
    fireEvent.click(row);
    await waitFor(() => expect(server.gets).toBe(1));
    expect(grid("Step 1 · Activity data")[1].slice(0, 2)).toEqual(["01/01/25 – 01/31/25", "+"]);
    expect(grid("Results · CO₂")[2]).toEqual(["Recomputed", "—", "—", "×", "100%", "=", "—", "", "—"]);
    expect(grid("Total")[2].at(-1)).toBe("—");
  });
});
