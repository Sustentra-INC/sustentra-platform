/* @vitest-environment jsdom */
/** The Verification page's rules (PRO-197): its Scope 1 rows, what counts as recomputed, and the columns. */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { EvidenceTree } from "../api/evidenceTree";
import type { CalculationLine } from "../api/recalculation";
import type { SignoffState } from "../api/signoffs";
import { SignOffContext, type SignOffContextValue } from "../components/SignOff";
import { openScope2 } from "./scope1";
import { VerificationPage } from "../components/VerificationPage";
import {
  addFigures,
  DEFAULT_PREFS,
  differenceOf,
  isHighlighted,
  ownFigures,
  percentOf,
  prefsKey,
  readPrefs,
  scope1Rows,
} from "../utils/verificationPage";
import type { ResultLine } from "../types/verificationResults";
import { useVerificationStore } from "../verification/verificationStore";
import { choose } from "./dropdown";

type Item = { key: string; label: string };
const tree = (level2s: { category: string; categoryLabel: string; level2: string; label: string; lines: Item[] }[]) =>
  ({
    blocks: {
      supporting: {
        scopes: [
          {
            scope: "s1",
            label: "Scope 1",
            categories: [...new Set(level2s.map((l) => l.category))].map((category) => ({
              category,
              label: level2s.find((l) => l.category === category)!.categoryLabel,
              level2s: level2s.filter((l) => l.category === category).map((l) => ({ level2: l.level2, label: l.label, lines: l.lines.map((line) => ({ line })) })),
            })),
          },
        ],
      },
    },
  }) as unknown as EvidenceTree;

const calc = (key: string, reported: number | null, recomputed: number | null, over: Partial<CalculationLine> = {}) =>
  ({
    key,
    scope: "s1",
    category: "stationary",
    level2: "Natural gas",
    level2_key: "natural_gas",
    label: key,
    counts_toward: "stationary",
    reported_total_co2e_t: reported,
    results: recomputed === null ? null : { total_co2e_t: recomputed },
    ...over,
  }) as unknown as CalculationLine;

const accepted = (keys: string[], stale = false) =>
  new Map<string, SignoffState>(
    keys.map((key) => [
      `calc_line|${key}`,
      { target_type: "calc_line", target_key: key, role: "reviewer", signed: true, by: { name: "Mo Quinn", initials: "MQ", user_id: null }, at: "2026-12-30T10:00:00Z", stale, stale_reason: stale ? "values" : null, stale_parts: stale ? ["values"] : [] } as SignoffState,
    ])
  );

const TREE = tree([
  { category: "stationary", categoryLabel: "Stationary combustion", level2: "natural_gas", label: "Natural gas", lines: [{ key: "b", label: "Boiler renamed" }, { key: "a", label: "Annex" }] },
  { category: "mobile", categoryLabel: "Mobile combustion", level2: "diesel", label: "Diesel", lines: [{ key: "gone", label: "Truck with no calculation" }] },
]);

describe("Scope 1's rows", () => {
  const names = (rows: ReturnType<typeof scope1Rows>) => rows.categories.flatMap((c) => c.level2s.flatMap((l) => l.lines.map((n) => `${c.name} › ${l.name} › ${n.name}`)));
  // "x" is not in the tree; "a" says another category than the tree's; "gone" has no calculation.
  const lines = [calc("a", 10, 11, { category: "process" as CalculationLine["category"], level2: "Elsewhere" }), calc("b", 20, 22), calc("x", 5, 6, { label: "Unlisted boiler" })];

  it("are the tree's, by its names in its order, with every other line added and none twice", () => {
    const rows = scope1Rows(TREE, [...lines, calc("b", 20, 22), calc("bio", 1, 1, { category: "biogenic" })], undefined);
    expect(names(rows)).toEqual([
      "Stationary combustion › Natural gas › Boiler renamed",
      "Stationary combustion › Natural gas › Annex",
      "Stationary combustion › Natural gas › Unlisted boiler",
      "Mobile combustion › Diesel › Truck with no calculation",
    ]);
    expect(rows.count).toEqual({ accepted: 0, total: 4 });
  });

  it("sum a higher row only when every line beneath it has the figure", () => {
    const rows = scope1Rows(TREE, lines, accepted(["a", "b", "x"]));
    const [stationary, mobile] = rows.categories;
    expect(stationary!.figures).toEqual({ reported: 35, recomputed: 39, absolute: 4 });
    // The tree's line with no calculation has neither, so nothing above it has a figure.
    expect(mobile!.figures).toEqual({ reported: null, recomputed: null, absolute: null });
    expect(rows.figures.recomputed).toBeNull();
    const some = scope1Rows(TREE, [calc("a", null, 11), calc("b", 20, null)], accepted(["a", "b"])).categories[0]!;
    expect(some.figures).toEqual({ reported: null, recomputed: null, absolute: null });
  });

  it("show no recomputed figure for a line not accepted, or accepted and since changed", () => {
    for (const states of [undefined, accepted(["a", "b"], true)]) {
      const rows = scope1Rows(TREE, lines, states);
      expect(rows.categories[0]!.level2s[0]!.lines.map((l) => l.figures.recomputed)).toEqual([null, null, null]);
      expect(rows.count.accepted).toBe(0);
    }
  });
});

describe("differences and percentages", () => {
  const column = DEFAULT_PREFS.columns[0]!;
  const higher = addFigures([ownFigures(100, 110), ownFigures(100, 90)]);

  it("add the lines' absolute differences under Absolute, and the percent follows the choice", () => {
    expect(differenceOf(higher, "net")).toBe(0);
    expect(differenceOf(higher, "absolute")).toBe(20);
    expect(percentOf(column, higher, higher, "net")).toBe(0);
    expect(percentOf(column, higher, higher, "absolute")).toBeCloseTo(0.1);
  });

  it("have no percent with nothing to divide by", () => {
    expect(percentOf(column, ownFigures(0, 5), higher, "net")).toBeNull();
    expect(percentOf(column, ownFigures(null, 5), higher, "net")).toBeNull();
    expect(percentOf({ ...column, num: "reported", den: "total_recomputed" }, ownFigures(1, 1), ownFigures(1, null), "net")).toBeNull();
  });

  it("highlight only the % Difference column beyond the threshold, either way", () => {
    expect(isHighlighted(column, 0.05, 5)).toBe(false);
    expect(isHighlighted(column, -0.05, 5)).toBe(false);
    expect(isHighlighted(column, -0.0501, 5)).toBe(true);
    expect(isHighlighted({ ...column, id: "c1" }, 0.5, 5)).toBe(false);
  });

  it("leave out what cannot be read of the kept choices", () => {
    const key = prefsKey("E", "u");
    window.localStorage.setItem(key, "{not json");
    expect(readPrefs(key)).toEqual({});
    window.localStorage.setItem(key, JSON.stringify({ scope1: { mode: "absolute", columns: [{ id: "c1", name: "Share", num: "gone", den: "row_reported" }] }, other: null }));
    expect(readPrefs(key)).toEqual({ scope1: { mode: "absolute", columns: [] } });
  });
});

describe("the page", () => {
  beforeEach(() => window.localStorage.clear());

  const LINES = [calc("a", 100, 105), calc("b", 100, 80)];
  const PAGE_TREE = tree([{ category: "stationary", categoryLabel: "Stationary combustion", level2: "natural_gas", label: "Natural gas", lines: [{ key: "a", label: "Annex" }, { key: "b", label: "Boiler" }] }]);

  // The server's stationary row: the company's own category figure, 190, which is not the sum of its lines' 200.
  const COMPANY: ResultLine = { id: "s1-stationary", box: "scope1", activity: "Stationary combustion", noBoundaryShare: true, facilities: null, reported: 190, recomputed: 185 };

  function Page({ states }: { states: Map<string, SignoffState> }) {
    const store = useVerificationStore();
    const value = { states, readOnly: null, post: vi.fn(), onState: vi.fn(), refresh: vi.fn(), onArchived: vi.fn(), onEngagementGone: vi.fn(), onForbidden: vi.fn() } as unknown as SignOffContextValue;
    return (
      <SignOffContext.Provider value={value}>
        <VerificationPage engagementId="E" lines={[COMPANY]} boxTotals={{ scope1: { reported: null, recomputed: 185, material: false } }} tree={PAGE_TREE} calcLines={LINES} tolerancePct={5} store={store} />
      </SignOffContext.Provider>
    );
  }
  const box = () => document.querySelector<HTMLElement>('[data-box="scope1"]')!;
  const unfold = () => {
    fireEvent.click(within(box()).getByRole("button", { name: "Stationary combustion" }));
    fireEvent.click(within(box()).getByRole("button", { name: "Natural gas" }));
  };
  const cells = (name: string) => [...within(box()).getByText(name).closest("tr")!.querySelectorAll("td")].map((c) => c.textContent);

  it("shows the sheet's figures: — until accepted, sums once every line is, and the highlight beyond the threshold", () => {
    const view = render(<Page states={accepted(["a"])} />);
    unfold();
    expect(cells("Annex").slice(0, 4)).toEqual(["100", "105", "+5", "+5.0%"]);
    // Exactly at the threshold: not highlighted.
    expect(within(box()).getByText("Annex").closest("tr")!.querySelector(".s1-vp-over")).toBeNull();
    expect(cells("Boiler").slice(0, 4)).toEqual(["100", "—", "—", "—"]);
    expect(cells("Scope 1 total").slice(0, 3)).toEqual(["Not detected", "—", "—"]);
    expect(box().textContent).toContain("1 of 2 accepted");
    view.unmount();

    render(<Page states={accepted(["a", "b"])} />);
    unfold();
    const boiler = within(box()).getByText("Boiler").closest("tr")!;
    expect(boiler.querySelector(".s1-vp-over")!.textContent).toBe("−20.0%");
    const category = within(box()).getByRole("button", { name: "Stationary combustion" }).closest("tr")!;
    expect([...category.querySelectorAll("td")].slice(0, 4).map((c) => c.textContent)).toEqual(["190", "185", "−5", "−2.6%"]);
    // Level 2 has no figure of the company's own.
    expect(cells("Natural gas").slice(0, 2)).toEqual(["—", "185"]);
    expect(box().textContent).toContain("2 of 2 accepted");

    // Absolute adds the lines' differences (5 + 20), and the percent follows.
    fireEvent.click(within(box()).getByRole("button", { name: /^Difference/ }));
    const net = screen.getByRole("radio", { name: "Net" });
    net.focus();
    fireEvent.keyDown(net, { key: "ArrowDown" });
    expect(document.activeElement).toBe(screen.getByRole("radio", { name: "Absolute" }));
    fireEvent.click(document.activeElement as HTMLElement);
    expect([...category.querySelectorAll("td")].slice(2, 4).map((c) => c.textContent)).toEqual(["25", "13.2%"]);
  });

  it("adds, renames and removes a column, and keeps the choice after a reload", () => {
    const view = render(<Page states={accepted(["a", "b"])} />);
    const heads = () => [...box().querySelectorAll("thead th")].map((h) => h.textContent);
    fireEvent.click(within(box()).getByRole("button", { name: "+ Add column" }));
    const add = screen.getByRole("dialog", { name: "Add % column" });
    fireEvent.click(within(add).getByRole("button", { name: "Share" }));
    fireEvent.click(within(add).getByRole("button", { name: "Add" }));
    expect(heads().join()).toContain("Share");
    fireEvent.click(within(box()).getByRole("button", { name: /^Share/ }));
    const edit = screen.getByRole("dialog", { name: "Edit % column" });
    fireEvent.change(within(edit).getByLabelText("Name"), { target: { value: "Weight" } });
    choose(within(edit).getByLabelText("Denominator"), "total_recomputed");
    fireEvent.click(within(edit).getByRole("button", { name: "Save" }));
    view.unmount();

    render(<Page states={accepted(["a", "b"])} />);
    expect(heads().join()).toContain("Weight");
    expect(heads().join()).toContain("Reported ÷ scope total recomputed");
    fireEvent.click(within(box()).getByRole("button", { name: /^% Difference/ }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Remove column" }));
    cleanup();
    render(<Page states={accepted(["a", "b"])} />);
    expect(heads().join()).not.toContain("% Difference");
    expect(heads().join()).toContain("Weight");
    expect(box().querySelector(".s1-vp-over")).toBeNull();
  });

  it("opens Inventory totals and Scope 1, and the other boxes folded, folds a box from its title, and closes a panel with Escape", () => {
    render(<Scope2 reported={100} recomputed={110} />);
    const fold = (name: string) => screen.getByRole("button", { name });
    for (const name of ["Inventory totals", "Scope 1"]) expect(fold(name).getAttribute("aria-expanded"), name).toBe("true");
    for (const name of [/^Scope 2, location-based/, /^Scope 2, market-based/, /^Biogenic CO₂/]) {
      expect(screen.getAllByRole("button", { name }).find((b) => b.hasAttribute("aria-controls"))!.getAttribute("aria-expanded"), String(name)).toBe("false");
    }
    openScope2(screen.getByRole("region", { name: "Reported vs recomputed" }));

    const location = () => document.querySelector<HTMLElement>('[data-box="scope2_location"]')!;
    const row = within(location()).getByRole("button", { name: "Electricity" });
    fireEvent.click(row);
    // Beyond the threshold, the panel's difference reads as above materiality, as before.
    expect(document.querySelector(".s1-vw-panel .s1-vw-delta")!.className).toBe("s1-vw-delta"); // red; amber is "s1-vw-delta--below"
    fireEvent.keyDown(window, { key: "Escape" });
    expect(document.querySelector(".s1-vw-panel")).toBeNull();
    fireEvent.click(screen.getAllByRole("button", { name: /^Scope 2, location-based/ }).find((b) => b.hasAttribute("aria-controls"))!);
    expect(within(location()).queryByRole("button", { name: "Electricity" })).toBeNull();
  });
});

/** One Scope 2 electricity row, reported and recomputed as given. */
function Scope2({ reported, recomputed }: { reported: number; recomputed: number }) {
  const store = useVerificationStore();
  const lines: ResultLine[] = [
    { id: "s2l-electricity", box: "scope2_location", activity: "Electricity", noBoundaryShare: true, reported, recomputed, facilities: [{ facilityId: "a", facility: "Plant", reported: null, recomputed, steps: [], cause: "" }] },
  ];
  return <VerificationPage engagementId="E" lines={lines} boxTotals={{ scope2_location: { reported, recomputed, material: true } }} tree={null} calcLines={[]} tolerancePct={5} store={store} />;
}

describe("figures the rows cannot account for", () => {
  beforeEach(() => window.localStorage.clear());
  const LINES = [calc("a", 100, 105), calc("b", 100, 80)];
  const PAGE_TREE = tree([{ category: "stationary", categoryLabel: "Stationary combustion", level2: "natural_gas", label: "Natural gas", lines: [{ key: "a", label: "Annex" }, { key: "b", label: "Boiler" }] }]);
  const server = (category: string, reported: number | null, recomputed: number): ResultLine => ({ id: `s1-${category}`, box: "scope1", activity: category, noBoundaryShare: true, facilities: null, reported, recomputed });

  function Page({ total, extra = [], unread, incomplete, lines = LINES }: { total: number; extra?: ResultLine[]; unread?: boolean; incomplete?: boolean; lines?: typeof LINES }) {
    const store = useVerificationStore();
    const value = { states: accepted(["a", "b"]), unread, readOnly: null, post: vi.fn(), onState: vi.fn(), refresh: vi.fn(), onArchived: vi.fn(), onEngagementGone: vi.fn(), onForbidden: vi.fn() } as unknown as SignOffContextValue;
    return (
      <SignOffContext.Provider value={value}>
        <VerificationPage engagementId="E" lines={[server("stationary", 200, total), ...extra]} boxTotals={{ scope1: { reported: 300, recomputed: total, material: false } }} tree={incomplete ? null : PAGE_TREE} calcLines={lines} tolerancePct={5} store={store} rowsIncomplete={incomplete} opens={new Set(extra.map((l) => l.id))} />
      </SignOffContext.Provider>
    );
  }
  const box = () => document.querySelector<HTMLElement>('[data-box="scope1"]')!;
  const row = (name: string) => [...within(box()).getByText(name).closest("tr")!.querySelectorAll("td")].map((c) => c.textContent);

  it("shows — for the Scope 1 total and Inventory totals where the rows do not make up the server's total", () => {
    // The server counts 1.2 t on no row (a biogenic fuel's CH4 and N2O).
    render(<Page total={186.2} />);
    expect(row("Scope 1 total").slice(0, 4)).toEqual(["300", "—", "—", "—"]);
    expect(box().querySelector(".s1-vw-total .s1-vp-over")).toBeNull();
    const inventory = document.querySelector<HTMLElement>('[data-box="inventory"]')!;
    const scope1 = within(inventory).getAllByText("Scope 1")[0]!.closest("tr")!;
    expect([...scope1.querySelectorAll("td")].slice(1, 3).map((c) => c.textContent)).toEqual(["—", "—"]);
  });

  it("keeps a category with records on no calculation line, and opens the existing panel from its name", () => {
    render(<Page total={185} extra={[server("mobile", null, 0)]} />);
    const button = within(box()).getByRole("button", { name: "Mobile combustion" });
    expect(button.getAttribute("aria-expanded")).toBeNull();
    fireEvent.click(button);
    expect(document.querySelector(".s1-vw-panel")).not.toBeNull();
  });

  it("counts nothing as accepted until the sign-offs are read", () => {
    render(<Page total={185} unread />);
    expect(box().textContent).not.toMatch(/accepted/);
    expect(row("Scope 1 total").slice(0, 3)).toEqual(["300", "—", "—"]);
  });

  it("holds the total and the counts at — when the tree could not be read", () => {
    render(<Page total={185} incomplete />);
    expect(box().textContent).not.toMatch(/accepted/);
    expect(row("Scope 1 total").slice(0, 3)).toEqual(["300", "—", "—"]);
  });

  it("never shows an Absolute difference of 0 on the total where Reported and Recomputed differ", () => {
    const equal = ownFigures(100, 100);
    expect(differenceOf({ ...addFigures([equal]), recomputed: 150 }, "absolute")).toBeNull();
    expect(differenceOf(addFigures([equal]), "absolute")).toBe(0);
  });
});
