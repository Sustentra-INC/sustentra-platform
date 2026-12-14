/* @vitest-environment jsdom */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { useEffect, useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { MethodologyReview } from "../components/MethodologyReview";
import { initialMethodologyReview } from "../fixtures/methodology/methodologyReview";
import type { MethodologyState } from "../types/methodology";
import { boxVisible, setApproach, setShare } from "../utils/methodologyReview";

let latest: MethodologyState = initialMethodologyReview();

function Harness({ start = initialMethodologyReview(), onOpenDocument }: { start?: MethodologyState; onOpenDocument?: (id: string) => void }) {
  const [state, setState] = useState<MethodologyState>(start);
  useEffect(() => {
    latest = state;
  }, [state]);
  return <MethodologyReview state={state} onChange={setState} verifier="M. Osei" onOpenDocument={onOpenDocument} />;
}

/** The shared Dropdown is a button that opens a listbox: read, list and choose through it. */
const dropdowns = (scope: ReturnType<typeof within>): HTMLElement[] => scope.getAllByRole("button").filter((b: HTMLElement) => b.getAttribute("aria-haspopup") === "listbox");
const ddText = (el: HTMLElement) => el.textContent;
const ddOptions = (el: HTMLElement) => {
  fireEvent.click(el);
  const labels = screen.getAllByRole("option").map((o) => o.textContent);
  fireEvent.keyDown(el, { key: "Escape" });
  return labels;
};
const choose = (el: HTMLElement, label: string) => {
  fireEvent.click(el);
  fireEvent.click(screen.getByRole("option", { name: label }));
};
const approachDd = () => within(box(T.approach)).getByRole("button", { name: "Organizational boundary approach" });

const box = (title: string) => screen.getByRole("group", { name: title });
const maybeBox = (title: string) => screen.queryByRole("group", { name: title });
const T = {
  period: "Reporting period",
  approach: "Organizational boundary approach",
  facilities: "Facilities in the organizational boundary",
  excluded: "Regions or specific facilities excluded from organizational boundary",
  acquisitions: "Acquisitions and divestitures",
  leased: "Treatment of leased space",
  gases: "Gases covered, and gases declared absent",
  scopes: "Scopes covered",
  s1: "Scope 1 categories included in reporting boundary",
  loc: "Scope 2 Location-Based categories included in reporting boundary",
  mkt: "Scope 2 Market-Based categories included in reporting boundary",
  instruments: "Scope 2 instrument types (market-based)",
  bio: "Biogenic emissions included in reporting boundary",
  exclusions: "Exclusions",
  ef1: "Emission factors source: Scope 1",
  ef2: "Emission factors source: Scope 2",
  gwp: "GWP source",
  calc: "Calculation methodology",
};

describe("Methodology review: the sheet's layout", () => {
  it("has the three sections in the sheet's order, and the boxes under each", () => {
    render(<Harness />);
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual(["Inventory Boundary", "Methods", "Base year and recalculation"]);
    const order = screen.getAllByRole("group").map((g) => g.getAttribute("aria-label"));
    expect(order).toEqual([
      T.period, T.approach, T.facilities, T.excluded, T.gases, T.scopes, T.s1, T.loc, T.mkt, T.instruments, T.bio, T.exclusions,
      T.ef1, T.ef2, T.gwp, T.calc, "Base year and recalculation",
    ]);
  });

  it("drops what the sheet does not have: entities, per-row Accept and Edit, Identified by, status columns, Add value", () => {
    render(<Harness />);
    expect(screen.queryByText("Entity")).toBeNull();
    expect(screen.queryByText(/Identified by/)).toBeNull();
    expect(screen.queryByRole("button", { name: /^Edit/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Add value/ })).toBeNull();
    expect(screen.queryByText("Flag")).toBeNull();
    // Accept is per box: one for each, none per row.
    expect(screen.getAllByRole("button", { name: "Accept" })).toHaveLength(screen.getAllByRole("group").length);
  });

  it("gives every box Source, Add to request, History and Accept, and every line a Revert icon", () => {
    render(<Harness />);
    for (const title of Object.values(T).filter((t) => t !== T.acquisitions && t !== T.leased)) {
      const b = within(box(title));
      for (const name of ["Source", "Add to request", "History", "Accept"]) expect(b.getByRole("button", { name })).toBeTruthy();
    }
    expect(within(box(T.s1)).getAllByRole("button", { name: /^Revert/ })).toHaveLength(4);
    expect(within(box(T.gases)).getAllByRole("button", { name: /^Revert/ })).toHaveLength(7);
  });

  it("opens the document a box was read from with Source", () => {
    const open = vi.fn();
    render(<Harness onOpenDocument={open} />);
    fireEvent.click(within(box(T.approach)).getByRole("button", { name: "Source" }));
    expect(open).toHaveBeenCalledWith(expect.any(String));
  });
});

describe("Methodology review: what shows, and when", () => {
  it("shows Not detected for a must-appear row the documents are silent on", () => {
    render(<Harness />);
    expect(within(box("Base year and recalculation")).getByLabelText("Base year")).toHaveProperty("placeholder", "Not detected");
    expect(within(box(T.exclusions)).getByLabelText("Sources excluded based on the materiality threshold")).toHaveProperty("placeholder", "Not detected");
  });

  it("hides the only-if-a-value rows when there is none, and shows them when there is", () => {
    const { unmount } = render(<Harness />);
    for (const t of [T.acquisitions, T.leased]) expect(maybeBox(t)).toBeNull();
    expect(screen.queryByLabelText("Estimation method for missing data")).toBeNull();
    expect(screen.queryByLabelText("Restatement disclosed, with reason")).toBeNull();
    expect(within(box(T.calc)).getByText("Source records")).toBeTruthy();
    unmount();

    const start = initialMethodologyReview();
    start.values.acquisitions = "Acquired Modesto Bottling in 2024.";
    start.values["base:restatement"] = "2023 restated for a corrected factor.";
    start.values["calc:estimation"] = "Prior-month average.";
    start.values["calc:sources"] = { selected: [], other: "" };
    start.present["calc:sources"] = false;
    render(<Harness start={start} />);
    expect(maybeBox(T.acquisitions)).toBeTruthy();
    expect(screen.getByLabelText("Restatement disclosed, with reason")).toBeTruthy();
    expect(screen.getByLabelText("Estimation method for missing data")).toBeTruthy();
    expect(screen.queryByText("Source records")).toBeNull();
  });

  it("shows a scope's category box only while that scope is selected", () => {
    render(<Harness />);
    const scopes = within(box(T.scopes));
    fireEvent.click(scopes.getByRole("checkbox", { name: "Scope 1" }));
    expect(maybeBox(T.s1)).toBeNull();
    fireEvent.click(scopes.getByRole("checkbox", { name: "Scope 2 location-based" }));
    expect(maybeBox(T.loc)).toBeNull();
    expect(maybeBox(T.mkt)).toBeTruthy();
    fireEvent.click(scopes.getByRole("checkbox", { name: "Scope 2 market-based" }));
    expect(maybeBox(T.mkt)).toBeNull();
    // The instrument types follow the market-based number.
    expect(maybeBox(T.instruments)).toBeNull();
    fireEvent.click(scopes.getByRole("checkbox", { name: "Scope 1" }));
    expect(maybeBox(T.s1)).toBeTruthy();
    expect(boxVisible(latest, "market")).toBe(false);
  });

  it("lists one line per gas with its status, and Yes/No per category", () => {
    render(<Harness />);
    const gases = within(box(T.gases));
    expect(dropdowns(gases)).toHaveLength(7);
    expect(ddOptions(dropdowns(gases)[0])).toEqual(["Included", "Declared absent", "Not mentioned"]);
    expect(dropdowns(within(box(T.bio)))).toHaveLength(2);
    expect(dropdowns(within(box(T.loc)))).toHaveLength(4);
  });
});

describe("Methodology review: facilities in the boundary", () => {
  const share = (name: string) => within(box(T.facilities)).getByRole("button", { name: new RegExp(`for ${name}$`) });

  it("names the approach in the Share header, and Stockton's share is 0 under Operational Control", () => {
    render(<Harness />);
    expect(within(box(T.facilities)).getByText("Share (Operational Control)")).toBeTruthy();
    expect(ddText(share("Stockton Cold Storage JV"))).toBe("0");
    expect(ddText(share("Kent Cannery"))).toBe("100");
  });

  it("follows the approach: Financial Control allows the JV's percent, Equity Share is a number from 0 to 100", () => {
    render(<Harness />);
    choose(approachDd(), "Financial Control");
    const facilities = within(box(T.facilities));
    expect(facilities.getByText("Share (Financial Control)")).toBeTruthy();
    expect(ddText(share("Stockton Cold Storage JV"))).toBe("50");
    expect(ddOptions(share("Stockton Cold Storage JV"))).toEqual(["0", "50", "100"]);
    expect(ddOptions(share("Kent Cannery"))).toEqual(["0", "100"]);
    // Only the share that changed says so.
    expect(facilities.getAllByText("Changed from 0%")).toHaveLength(1);
    choose(approachDd(), "Equity Share");
    const input = facilities.getByRole("spinbutton", { name: /for Stockton Cold Storage JV$/ }) as HTMLInputElement;
    expect(input.value).toBe("50");
    fireEvent.change(input, { target: { value: "40" } });
    fireEvent.blur(input);
    expect(latest.facilities.find((f) => f.id === "f-stockton")?.shares["Equity Share"]).toBe(40);
  });

  it("refuses a share the approach does not allow", () => {
    const s = initialMethodologyReview();
    const who = { by: "M. Osei", at: "2026-12-13T10:00:00Z" };
    expect(setShare(s, "f-kent", 60, who)).toBe(s);
    expect(setShare(s, "f-kent", 0, who).facilities.find((f) => f.id === "f-kent")?.shares["Operational Control"]).toBe(0);
    const equity = setApproach(s, "Equity Share", who);
    expect(setShare(equity, "f-kent", 120, who)).toBe(equity);
  });

  it("shows Changed from until the list is accepted, then Accepted and Corrected from for an edited share", () => {
    render(<Harness />);
    choose(approachDd(), "Financial Control");
    expect(within(box(T.facilities)).getByText("Changed from 0%")).toBeTruthy();
    choose(share("Kent Cannery"), "0");
    fireEvent.click(within(box(T.facilities)).getByRole("button", { name: "Accept" }));
    const facilities = within(box(T.facilities));
    expect(facilities.queryByText(/Changed from/)).toBeNull();
    expect(facilities.getByRole("button", { name: "Accepted" })).toBeTruthy();
    expect(facilities.getByText("Corrected from 100%")).toBeTruthy();
  });

  it("reverting the approach brings the shares back and clears Changed from", () => {
    render(<Harness />);
    choose(approachDd(), "Equity Share");
    expect(within(box(T.facilities)).getByText("Changed from 0%")).toBeTruthy();
    fireEvent.click(within(box(T.approach)).getByRole("button", { name: /^Revert/ }));
    expect(within(box(T.facilities)).getByText("Share (Operational Control)")).toBeTruthy();
    expect(ddText(share("Stockton Cold Storage JV"))).toBe("0");
    expect(within(box(T.facilities)).getByText("Changed from 50%")).toBeTruthy();
    // Going Equity -> Operational -> back leaves the facility labelled with what it was.
    expect(latest.values.approach).toBe("Operational Control");
  });

  it("gives every facility row a Revert for its share and its name", () => {
    render(<Harness />);
    const revert = (name: string) => within(box(T.facilities)).getByRole("button", { name: `Revert facility ${name}` }) as HTMLButtonElement;
    expect(revert("Kent Cannery").disabled).toBe(true);
    choose(share("Kent Cannery"), "0");
    expect(revert("Kent Cannery").disabled).toBe(false);
    fireEvent.click(revert("Kent Cannery"));
    expect(ddText(share("Kent Cannery"))).toBe("100");
    const name = within(box(T.facilities)).getAllByRole("textbox", { name: "Facility" })[1];
    fireEvent.change(name, { target: { value: "Kent No. 2" } });
    fireEvent.blur(name);
    fireEvent.click(revert("Kent No. 2"));
    expect(latest.facilities[1].name).toBe("Kent Cannery");
    // Revert goes back one edit at a time: 100 -> 80 -> 60, Revert gives 80.
    choose(approachDd(), "Equity Share");
    const input = within(box(T.facilities)).getByRole("spinbutton", { name: /for Modesto Bottling$/ });
    fireEvent.change(input, { target: { value: "80" } });
    fireEvent.blur(input);
    fireEvent.change(input, { target: { value: "60" } });
    fireEvent.blur(input);
    fireEvent.click(revert("Modesto Bottling"));
    expect((input as HTMLInputElement).value).toBe("80");
  });

  it("edits a facility's name and adds a facility", () => {
    render(<Harness />);
    const names = within(box(T.facilities)).getAllByRole("textbox", { name: "Facility" });
    fireEvent.change(names[1], { target: { value: "Kent Cannery No. 2" } });
    fireEvent.blur(names[1]);
    expect(latest.facilities[1].name).toBe("Kent Cannery No. 2");
    fireEvent.click(within(box(T.facilities)).getByRole("button", { name: "+ Add facility" }));
    expect(latest.facilities).toHaveLength(5);
  });
});

describe("Methodology review: accepting, editing, reverting", () => {
  it("an edit after Accept clears the acceptance, and History records it with name and time", () => {
    render(<Harness />);
    const exclusions = () => within(box(T.excluded));
    fireEvent.click(exclusions().getByRole("button", { name: "Accept" }));
    expect(exclusions().getByRole("button", { name: "Accepted" })).toBeTruthy();
    const text = exclusions().getByLabelText(T.excluded);
    fireEvent.change(text, { target: { value: "Stockton and Tualatin." } });
    fireEvent.blur(text);
    expect(exclusions().getByRole("button", { name: "Accept" })).toBeTruthy();
    fireEvent.click(exclusions().getByRole("button", { name: "History" }));
    const items = exclusions().getAllByRole("listitem").map((li) => li.textContent);
    expect(items[0]).toMatch(/^M\. Osei · .* · accepted /);
    expect(items[1]).toMatch(/^M\. Osei · .* · changed /);
  });

  it("Revert returns a line to its previous value", () => {
    render(<Harness />);
    const stationary = within(box(T.s1)).getByRole("button", { name: "Stationary Combustion" });
    const revert = within(box(T.s1)).getByRole("button", { name: "Revert Stationary Combustion" });
    expect((revert as HTMLButtonElement).disabled).toBe(true);
    choose(stationary, "No");
    expect(ddText(stationary)).toBe("No");
    fireEvent.click(revert);
    expect(ddText(stationary)).toBe("Yes");
  });

  it("Add to request is on every box and the reporting period edits in place", () => {
    render(<Harness />);
    const period = within(box(T.period));
    fireEvent.change(period.getByLabelText("End date"), { target: { value: "2025-11-30" } });
    expect(latest.values.period).toEqual({ start: "2025-01-01", end: "2025-11-30" });
  });
});

describe("Methodology review: emission factors and GWP", () => {
  it("shows Database and Issue, with an issue row in a red box and Resolve on it", () => {
    render(<Harness />);
    const ef2 = within(box(T.ef2));
    expect(ef2.getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Database", "Issue"]);
    expect(ef2.getAllByText("Mismatch")).toHaveLength(2);
    expect(ef2.getAllByRole("button", { name: "Resolve" })).toHaveLength(2);
    expect(within(box(T.ef1)).queryByRole("button", { name: "Resolve" })).toBeNull();
    // Only the row is red, not the whole box.
    expect(ef2.getAllByRole("row").filter((r) => r.className.includes("is-flagged"))).toHaveLength(2);
    expect(box(T.ef2).className).not.toContain("has-issue");
  });

  it("keeps Accept unavailable while a line has an issue, and available once each is resolved", () => {
    render(<Harness />);
    const accept = () => within(box(T.ef2)).getByRole("button", { name: "Accept" }) as HTMLButtonElement;
    expect(accept().disabled).toBe(true);
    for (const resolve of within(box(T.ef2)).getAllByRole("button", { name: "Resolve" })) fireEvent.click(resolve);
    expect(within(box(T.ef2)).getAllByRole("row").filter((r) => r.className.includes("is-flagged"))).toHaveLength(0);
    expect(accept().disabled).toBe(false);
  });

  it("adds an empty row with + Add source under each scope's list", () => {
    render(<Harness />);
    expect(within(box(T.ef1)).getAllByRole("textbox", { name: "Database" })).toHaveLength(1);
    fireEvent.click(within(box(T.ef1)).getByRole("button", { name: "+ Add source" }));
    const rows = within(box(T.ef1)).getAllByRole("textbox", { name: "Database" }) as HTMLInputElement[];
    expect(rows).toHaveLength(2);
    expect(rows[1].value).toBe("");
    expect(within(box(T.ef2)).getAllByRole("textbox", { name: "Database" })).toHaveLength(4);
  });

  it("lists the assessment report and time horizon from the sheet's options", () => {
    render(<Harness />);
    const gwp = within(box(T.gwp));
    expect(gwp.getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Assessment report", "Time horizon", "Issue"]);
    const horizon = gwp.getByRole("button", { name: "Time horizon" });
    expect(ddOptions(horizon)).toEqual(["20-year", "100-year", "500-year"]);
    choose(horizon, "20-year");
    expect(latest.gwp[0].horizon).toBe("20-year");
  });
});
