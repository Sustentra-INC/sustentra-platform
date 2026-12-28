/* @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { useState } from "react";

import type { Recalculation, RecalculationReference, RecalcNeedsInput } from "../api/recalculation";
import { neededInputRows } from "../components/NeededInputs";
import type { EngagementConfig, RecalculationSettings } from "../types";
import { followInputs } from "../utils/facilityInputs";
import type { ResultLine } from "../types/verificationResults";
import { choose } from "./dropdown";

afterEach(cleanup);

const REFERENCE = {
  dataset: "EPA",
  stationary_fuels: ["Propane", "Natural Gas"],
  mobile_fuels: ["Diesel Fuel"],
  reported_data_points: [{ key: "fugitive_total", label: "Fugitive emissions", workbook_row: 30, unit: "t CO2e" }],
} as unknown as RecalculationReference;

const line = (id: string, reported: number | null): ResultLine =>
  ({ id, box: id.startsWith("s2m") ? "scope2_market" : "scope1", activity: id, facilities: [{ facilityId: "f", facility: "F", reported, recomputed: 1, steps: [] }], reported }) as unknown as ResultLine;

/** The compact lines by row, with a store that saves like the page does (the settings come back as saved). */
function Harness({ needs = [], start = {}, lines = [], saved }: { needs?: RecalcNeedsInput[]; start?: RecalculationSettings; lines?: ResultLine[]; saved: RecalculationSettings[] }) {
  const [settings, setSettings] = useState<RecalculationSettings>(start);
  const result = { needs_input: needs, gwp_set: "AR5", gwp_refrigerant_set: "AR5" } as unknown as Recalculation;
  const rows = neededInputRows({
    result,
    reference: REFERENCE,
    settings,
    lines,
    save: async (next) => {
      saved.push(next);
      setSettings(next);
      return null;
    },
  });
  return <div>{Object.entries(rows).map(([row, node]) => <section key={row} aria-label={row}>{node}</section>)}</div>;
}

describe("the inputs with no other screen", () => {
  it("a refrigerant GWP shows while asked for, stays once saved, and can be changed or cleared", async () => {
    const saved: RecalculationSettings[] = [];
    render(<Harness needs={[{ kind: "refrigerant_gwp", key: "R-410A" } as RecalcNeedsInput]} saved={saved} />);
    const field = screen.getByLabelText("GWP of R-410A");
    fireEvent.change(field, { target: { value: "2088" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0].refrigerant_gwps).toEqual({ "R-410A": { value: 2088, gwp_set: "AR5" } });
    // No longer asked for (the harness gave no ask above), it is still there with its value: change it, then clear it.
    cleanup();
    render(<Harness start={saved[0]} saved={saved} />);
    expect((screen.getByLabelText("GWP of R-410A") as HTMLInputElement).value).toBe("2088");
    fireEvent.change(screen.getByLabelText("GWP of R-410A"), { target: { value: "1924" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(saved).toHaveLength(2));
    expect(saved[1].refrigerant_gwps).toEqual({ "R-410A": { value: 1924, gwp_set: "AR5" } });
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(saved).toHaveLength(3));
    expect(saved[2].refrigerant_gwps).toEqual({});
  });

  it("steam heat content shows while asked for and stays once saved, in range only", async () => {
    const saved: RecalculationSettings[] = [];
    render(<Harness needs={[{ kind: "steam_heat_content", key: "Kent" } as RecalcNeedsInput]} saved={saved} />);
    fireEvent.change(screen.getByLabelText("Steam heat content: Kent"), { target: { value: "50" } });
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Steam heat content: Kent"), { target: { value: "1,194" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(saved[0]?.steam_heat_content).toEqual({ Kent: 1194 }));
    await waitFor(() => expect((screen.getByLabelText("Steam heat content: Kent") as HTMLInputElement).value).toBe("1194"));
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(saved[1]?.steam_heat_content).toEqual({}));
  });

  it("a field shows the value that counts after a save, and keeps what is typed and not saved", async () => {
    const field = (site: string) => screen.getByLabelText(`Steam heat content: ${site}`) as HTMLInputElement;
    // The server's answer to any save: a colleague's newer value for Boise, and Reno's stays.
    function Page() {
      const [settings, setSettings] = useState<RecalculationSettings>({ steam_heat_content: { Reno: 1150, Boise: 1000, Kent: 1100 } });
      const save = async () => {
        setSettings({ steam_heat_content: { Reno: 1160, Boise: 1050, Kent: 1100 } });
        return null;
      };
      return <div>{neededInputRows({ result: { needs_input: [], gwp_set: "AR5" } as unknown as Recalculation, reference: REFERENCE, settings, lines: [], save })["s2l-steam"]}</div>;
    }
    render(<Page />);
    fireEvent.change(field("Kent"), { target: { value: "1300" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Clear" })[0]);
    await waitFor(() => expect(field("Reno").value).toBe("1160"));
    expect(field("Boise").value).toBe("1050");
    expect(field("Kent").value).toBe("1300");
  });

  it("steam heat content of two sites with one name is saved under each site's id", async () => {
    const saved: RecalculationSettings[] = [];
    const needs = [{ kind: "steam_heat_content", key: "A", facility: "Warehouse (1)" }, { kind: "steam_heat_content", key: "B", facility: "Warehouse (2)" }] as RecalcNeedsInput[];
    render(<Harness needs={needs} saved={saved} />);
    fireEvent.change(screen.getByLabelText("Steam heat content: Warehouse (2)"), { target: { value: "1200" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[1]);
    await waitFor(() => expect(saved[0]?.steam_heat_content).toEqual({ B: 1200 }));
    // The list in another order: the value is still B's, under the name B has now.
    cleanup();
    const result = { needs_input: [], gwp_set: "AR5", facility_labels: { B: "Warehouse (1)", A: "Warehouse (2)" } } as unknown as Recalculation;
    render(<div>{neededInputRows({ result, reference: REFERENCE, settings: saved[0], lines: [], save: async () => null })["s2l-steam"]}</div>);
    expect((screen.getByLabelText("Steam heat content: Warehouse (1)") as HTMLInputElement).value).toBe("1200");
  });

  it("a page's inputs follow the server's move to the facility's id, and keep what the page changed", () => {
    const at = (steam: Record<string, number>) => ({ recalculation: { steam_heat_content: steam } });
    const page = (steam: Record<string, number>) => at(steam) as unknown as EngagementConfig;
    const [last, now] = [at({ Warehouse: 1100 }), at({ A: 1100 })];
    expect(followInputs(page({ Warehouse: 1100 }), last, now).recalculation?.steam_heat_content).toEqual({ A: 1100 });
    expect(followInputs(page({ Warehouse: 1200 }), last, now).recalculation?.steam_heat_content).toEqual({ A: 1100, Warehouse: 1200 });
  });

  it("certificates are listed once added, can be added again and removed", async () => {
    const saved: RecalculationSettings[] = [];
    render(<Harness lines={[line("s2m-electricity", 5)]} saved={saved} />);
    fireEvent.change(screen.getByLabelText("Certificate"), { target: { value: "REC report 1" } });
    fireEvent.change(screen.getByLabelText("MWh"), { target: { value: "120" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(saved[0]?.certificates).toEqual([{ label: "REC report 1", mwh: 120 }]));
    expect(screen.getByText(/REC report 1 · 120 MWh/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Certificate"), { target: { value: "REC report 2" } });
    fireEvent.change(screen.getByLabelText("MWh"), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(saved[1]?.certificates).toHaveLength(2));
    fireEvent.click(screen.getByRole("button", { name: "Remove certificate REC report 1" }));
    await waitFor(() => expect(saved[2]?.certificates).toEqual([{ label: "REC report 2", mwh: 30 }]));
  });

  it("a reported total shows while missing, stays once typed, and can be changed or cleared", async () => {
    const saved: RecalculationSettings[] = [];
    render(<Harness lines={[line("s1-fugitive", null)]} saved={saved} />);
    fireEvent.change(screen.getByLabelText("Reported: Fugitive emissions"), { target: { value: "12" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(saved[0]?.reported).toEqual({ fugitive_total: 12 }));
    fireEvent.change(screen.getByLabelText("Reported: Fugitive emissions"), { target: { value: "13" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(saved[1]?.reported).toEqual({ fugitive_total: 13 }));
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(saved[2]?.reported).toEqual({}));
    // A total a document filled is not asked for.
    cleanup();
    render(<Harness lines={[line("s1-fugitive", 40)]} saved={[]} />);
    expect(screen.queryByLabelText("Reported: Fugitive emissions")).toBeNull();
  });

  it("an EPA fuel choice shows while asked for, stays once saved, and can be changed or cleared", async () => {
    const saved: RecalculationSettings[] = [];
    const ask = { kind: "fuel_choice", key: "stationary:propane", message: "Choose the EPA fuel for 'propane'", options: ["Propane", "Natural Gas"] } as RecalcNeedsInput;
    render(<Harness needs={[ask]} saved={saved} />);
    choose(screen.getByLabelText("Choose the EPA fuel for 'propane'"), "Propane");
    await waitFor(() => expect(saved[0]?.fuel_choices).toEqual({ "stationary:propane": "Propane" }));
    cleanup();
    render(<Harness start={saved[0]} saved={saved} />);
    // Saved, no longer asked for: still there, to change or clear.
    expect(screen.getByLabelText("EPA fuel for propane").getAttribute("data-value")).toBe("Propane");
    choose(screen.getByLabelText("EPA fuel for propane"), "Natural Gas");
    await waitFor(() => expect(saved[1]?.fuel_choices).toEqual({ "stationary:propane": "Natural Gas" }));
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(saved[2]?.fuel_choices).toEqual({}));
  });

  it("is off for a role that cannot write: the lines show, no control works", () => {
    const result = { needs_input: [{ kind: "steam_heat_content", key: "Kent" }], gwp_set: "AR5" } as unknown as Recalculation;
    const rows = neededInputRows({ result, reference: REFERENCE, settings: {}, lines: [], save: async () => null, readOnly: true });
    render(<div>{rows["s2l-steam"]}</div>);
    expect((screen.getByLabelText("Steam heat content: Kent") as HTMLInputElement).disabled).toBe(true);
  });
});

describe("a refrigerant GWP that was entered and is not counted", () => {
  it("is shown whatever set it was saved under, matched ignoring case, and can be cleared", async () => {
    const saved: RecalculationSettings[] = [];
    const needs = [{ kind: "refrigerant_gwp_not_used", key: "R-402A", message: "not counted" } as RecalcNeedsInput];
    render(<Harness needs={needs} start={{ refrigerant_gwps: { "r-402a": { value: 2989, gwp_set: "AR4" } } }} saved={saved} />);
    expect((screen.getByLabelText("GWP of r-402a") as HTMLInputElement).value).toBe("2989");
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0].refrigerant_gwps).toEqual({});
  });
});
