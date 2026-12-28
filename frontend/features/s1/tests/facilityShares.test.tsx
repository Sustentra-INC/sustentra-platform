/* @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import type { FacilityList, FacilityShares } from "../api/methodologyReview";
import { FacilitiesEditor, facilityAnchor } from "../components/FacilitiesEditor";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EngagementConfig, FacilityOption } from "../types/engagement";
import { choose, optionsOf, valueOf } from "./dropdown";

const CANNERY: FacilityOption = { facilityId: "F1", name: "Kent Cannery", sharePct: 40 };
const PLANT: FacilityOption = { facilityId: "F2", name: "Kent Plant" };

function Harness({ shares, onAccept, onSaved }: { shares?: FacilityShares; onAccept?: () => void; onSaved?: (f: FacilityOption[]) => void }) {
  const [engagement, setEngagement] = useState<EngagementConfig>({ ...engagementConfig, facilities: [CANNERY, PLANT] });
  return (
    <FacilitiesEditor
      engagement={engagement}
      onChange={(next) => {
        setEngagement(next);
        onSaved?.(next.facilities);
      }}
      shares={shares}
      onAccept={onAccept}
    />
  );
}

describe("Organizational boundary: the facility share column (PRO-20)", () => {
  it("names the approach in the header; under control a share is 0 or 100 and 'Changed from' shows until accepted", () => {
    const onAccept = vi.fn();
    render(
      <Harness
        onAccept={onAccept}
        shares={{
          approach: "Operational Control",
          state: "pending",
          rows: [
            { facilityId: "F1", sharePct: 100, changedFromPct: 40, correctedFromPct: null },
            { facilityId: "F2", sharePct: 100, changedFromPct: null, correctedFromPct: null },
          ],
        }}
      />,
    );
    expect(screen.getByText("Share (Operational Control)")).toBeTruthy();
    expect(screen.getByLabelText("Share (Operational Control), Kent Cannery").textContent).toBe("100%");
    expect(screen.getByText("Changed from 40%")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    expect(onAccept).toHaveBeenCalledTimes(1);
  });

  it("under Equity Share each share is typed on its row, and a corrected share says what it was", () => {
    const saved = vi.fn();
    render(
      <Harness
        onSaved={saved}
        shares={{
          approach: "Equity Share",
          state: "accepted",
          rows: [
            { facilityId: "F1", sharePct: 40, changedFromPct: null, correctedFromPct: 25 },
            { facilityId: "F2", sharePct: null, changedFromPct: null, correctedFromPct: null },
          ],
        }}
      />,
    );
    expect(screen.getByText("Accepted")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
    expect(screen.getByText("Corrected from 25%")).toBeTruthy();
    const plant = screen.getByLabelText("Share (Equity Share), Kent Plant") as HTMLInputElement;
    expect(plant.value).toBe("");
    fireEvent.change(plant, { target: { value: "60" } });
    expect(saved).toHaveBeenLastCalledWith([CANNERY, { ...PLANT, sharePct: 60 }]);
    fireEvent.change(plant, { target: { value: "" } });
    expect(saved.mock.lastCall?.[0][1].sharePct).toBeUndefined();
  });

  it("shows no share column outside Methodology review, and no Accept before an approach is accepted", () => {
    const { unmount } = render(<Harness />);
    expect(screen.queryByText(/^Share \(/)).toBeNull();
    unmount();
    render(<Harness onAccept={() => {}} shares={{ approach: null, state: "no_approach", rows: [] }} />);
    expect(screen.getByText("Share (%)")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
  });
});

describe("The company's facility list (PRO-121)", () => {
  const source = { documentId: "doc-1", fileName: "Facility list.xlsx", quote: "Kent Cannery" };
  const list = {
    state: "pending" as const,
    signature: "s1",
    facilities: [
      { facilityId: "facility-kent-cannery", name: "Kent Cannery", jointVenturePct: 50, source },
      { facilityId: "facility-kent-plant", name: "Kent Plant", listKey: "kent plant", source: { ...source, quote: "Kent Plant" } },
    ],
    excluded: [],
  };
  const shares: FacilityShares = { approach: "Financial Control", state: "pending", rows: [] };

  function Pending({ onAccept, onSaved }: { onAccept: (s?: unknown) => void; onSaved: (next: EngagementConfig) => void }) {
    const [engagement, setEngagement] = useState<EngagementConfig>({ ...engagementConfig, facilities: [CANNERY] });
    return (
      <FacilitiesEditor
        engagement={engagement}
        onChange={(next) => {
          setEngagement(next);
          onSaved(next);
        }}
        shares={shares}
        list={list}
        onAccept={onAccept}
      />
    );
  }

  it("shows the suggested list with its source, keeps edits as a draft, and accepts the whole list once", () => {
    const onAccept = vi.fn();
    const saved = vi.fn();
    render(<Pending onAccept={onAccept} onSaved={saved} />);
    expect(screen.getAllByRole("button", { name: "Facility list.xlsx" })).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "Remove Kent Plant" }));
    fireEvent.change(screen.getByDisplayValue("Kent Cannery"), { target: { value: "Kent Cannery 2" } });
    const next: EngagementConfig = saved.mock.lastCall![0];
    expect(next.facilities).toEqual([CANNERY]); // nothing is taken over before Accept
    expect(next.facilityDraft).toEqual({ signature: "s1", facilities: [{ facilityId: "facility-kent-cannery", name: "Kent Cannery 2", jointVenturePct: 50 }], removed: ["kent plant"] });
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    expect(onAccept).toHaveBeenCalledWith({ signature: "s1", facilities: next.facilityDraft!.facilities });
  });

  it("a facility can be added before the Accept, with no name yet and the cursor in it", () => {
    const saved = vi.fn();
    render(<Pending onAccept={() => {}} onSaved={saved} />);
    fireEvent.click(screen.getByRole("button", { name: "Add a facility" }));
    const names = screen.getAllByLabelText("Facility name") as HTMLInputElement[];
    expect(names.map((n) => n.value)).toEqual(["Kent Cannery", "Kent Plant", ""]);
    expect(document.activeElement).toBe(names[2]);
    expect(saved.mock.lastCall![0].facilityDraft).toMatchObject({ signature: "s1", removed: [], facilities: [{}, {}, { name: "", added: true }] });
  });

  it("offers 0, 100 or the joint venture's % under Financial Control", () => {
    const saved = vi.fn();
    render(<Pending onAccept={() => {}} onSaved={saved} />);
    fireEvent.click(screen.getByRole("button", { name: "Share (Financial Control), Kent Cannery" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["100%", "0%", "50% (joint venture)"]);
    fireEvent.click(screen.getByRole("option", { name: "50% (joint venture)" }));
    expect(saved.mock.lastCall![0].facilityDraft.facilities[0].controlShare).toEqual({ approach: "Financial Control", pct: 50 });
    expect(saved.mock.lastCall![0].facilityDraft.facilities[0]).not.toHaveProperty("sharePct");
    expect(screen.getByLabelText("Joint venture %, Kent Cannery")).toBeTruthy();
  });

  it.each([
    ["Operational Control", 0, undefined],
    ["Financial Control", 0, undefined],
    ["Financial Control", 40, 40],
  ])("shows 100% under %s until another share is chosen under it (%s stored)", (approach, sharePct, jointVenturePct) => {
    const saved = vi.fn();
    const old: FacilityOption = { ...CANNERY, sharePct, jointVenturePct, controlShare: { approach: "Another approach", pct: 0 } };
    render(
      <FacilitiesEditor
        engagement={{ ...engagementConfig, facilities: [old] }}
        onChange={saved}
        shares={{ approach, state: "pending", rows: [] }}
        onAccept={() => {}}
      />,
    );
    const share = screen.getByLabelText(`Share (${approach}), Kent Cannery`);
    expect(share.textContent).toBe("100%");
    fireEvent.click(share);
    fireEvent.click(screen.getByRole("option", { name: "0%" }));
    expect(saved).toHaveBeenLastCalledWith(expect.objectContaining({ facilities: [{ ...old, controlShare: { approach, pct: 0 } }] }));
  });
});

describe("An accepted company list (PRO-121)", () => {
  const accepted = { signature: "s1", at: "2026-12-27T10:00:00Z" };
  const show = (list: Partial<FacilityList>, engagement: Partial<EngagementConfig> = {}) =>
    render(
      <FacilitiesEditor
        engagement={{ ...engagementConfig, facilities: [CANNERY], facilityList: accepted, ...engagement }}
        onChange={() => {}}
        shares={{ approach: "Equity Share", state: "pending", rows: [] }}
        list={{ state: "accepted", signature: "s1", facilities: [], excluded: [], ...list }}
        onAccept={() => {}}
      />,
    );

  it.each(["accepted", "none"] as const)("names and shares stay editable, and a facility can be added or removed (documents: %s)", (state) => {
    show({ state });
    expect((screen.getByLabelText("Facility name") as HTMLInputElement).readOnly).toBe(false);
    expect((screen.getByLabelText("Share (Equity Share), Kent Cannery") as HTMLInputElement).readOnly).toBe(false);
    expect(screen.getByRole("button", { name: "Remove Kent Cannery" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add a facility" })).toBeTruthy();
  });

  it("does not show the address, account or meter numbers", () => {
    show({}, { facilities: [{ ...CANNERY, address: "12 Dock Rd, Kent, WA 98032", gridRegion: "NWPP", accountNumbers: ["4417-2290"], meterNumbers: ["M-8823"] }] });
    for (const label of ["Street address", "Add account number", "Add meter number"]) expect(screen.queryByLabelText(label)).toBeNull();
    expect(screen.queryByText(/4417-2290|M-8823|98032/)).toBeNull();
  });

  it("shows every facility's grid region, set or not, and an edit keeps what is hidden", () => {
    const hidden = { address: "12 Dock Rd", accountNumbers: ["4417-2290"], meterNumbers: ["M-8823"] };
    function Editing() {
      const [engagement, setEngagement] = useState<EngagementConfig>({ ...engagementConfig, facilities: [{ ...CANNERY, ...hidden }, { ...PLANT, gridRegion: "RFCE" }], facilityList: accepted });
      return (
        <>
          <FacilitiesEditor engagement={engagement} onChange={setEngagement} gridRegions={[{ code: "NWPP", name: "Northwest" }, { code: "RFCE", name: "East" }]} />
          <output>{JSON.stringify(engagement.facilities)}</output>
        </>
      );
    }
    render(<Editing />);
    const regions = () => screen.getAllByRole("button", { name: /Grid region/ });
    expect(regions().map((b) => b.textContent)).toEqual(["Not set", "RFCE · East"]);
    fireEvent.click(regions()[0]);
    fireEvent.click(screen.getByRole("option", { name: "NWPP · Northwest" }));
    fireEvent.click(regions()[1]); // a wrong region is corrected here
    fireEvent.click(screen.getByRole("option", { name: "NWPP · Northwest" }));
    expect(regions().map((b) => b.textContent)).toEqual(["NWPP · Northwest", "NWPP · Northwest"]);
    fireEvent.change(screen.getAllByLabelText("Facility name")[0], { target: { value: "Kent Main" } });
    expect(JSON.parse(screen.getByRole("status").textContent!)).toEqual([{ ...CANNERY, ...hidden, name: "Kent Main", gridRegion: "NWPP" }, { ...PLANT, gridRegion: "NWPP" }]);
  });

  describe("with a region chosen earlier under Recalculation inputs", () => {
    const REGIONS = [{ code: "NWPP", name: "Northwest" }, { code: "RFCE", name: "East" }];
    function Editing({ facilities }: { facilities: FacilityOption[] }) {
      const [engagement, setEngagement] = useState<EngagementConfig>({ ...engagementConfig, facilities, facilityList: accepted, recalculation: { grid_regions: { [CANNERY.name]: "NWPP" } } });
      return (
        <>
          <FacilitiesEditor engagement={engagement} onChange={setEngagement} gridRegions={REGIONS} />
          <output>{JSON.stringify(engagement.facilities)}</output>
        </>
      );
    }
    const regions = () => screen.getAllByRole("button", { name: /Grid region/ });
    const kept = () => JSON.parse(screen.getByRole("status").textContent!) as FacilityOption[];

    it("shows it while the facility has none of its own, and a region picked here is the facility's own", () => {
      render(<Editing facilities={[CANNERY, PLANT]} />);
      expect(regions().map(valueOf)).toEqual(["NWPP", ""]);
      expect(optionsOf(regions()[0]).map((o) => o.value)).toEqual(["NWPP", "RFCE"]); // "Not set" would not be true
      expect(kept()).toEqual([CANNERY, PLANT]); // showing it saves nothing
      choose(regions()[0], "RFCE");
      expect(regions().map(valueOf)).toEqual(["RFCE", ""]);
      expect(kept()).toEqual([{ ...CANNERY, gridRegion: "RFCE" }, PLANT]);
    });

    it("shows the facility's own region when the two differ", () => {
      render(<Editing facilities={[{ ...CANNERY, gridRegion: "RFCE" }]} />);
      expect(regions().map(valueOf)).toEqual(["RFCE"]);
    });

    it("goes by the facility's id, and by a name only while one facility has it", () => {
      const twins = [{ ...CANNERY, facilityId: "A", name: "Warehouse" }, { ...PLANT, facilityId: "B", name: "Warehouse" }];
      const show = (grid_regions: Record<string, string>, facilities: FacilityOption[]) => {
        cleanup();
        render(<FacilitiesEditor engagement={{ ...engagementConfig, facilities, facilityList: accepted, recalculation: { grid_regions } }} onChange={() => {}} gridRegions={REGIONS} />);
        return regions().map(valueOf);
      };
      expect(show({ B: "RFCE" }, twins)).toEqual(["", "RFCE"]);
      expect(show({ Warehouse: "NWPP", "Warehouse (1)": "NWPP" }, twins)).toEqual(["", ""]);
      expect(show({ Warehouse: "NWPP" }, twins.slice(1))).toEqual(["NWPP"]);
    });

    it("keeps it through a rename, and gives it to no other facility typed through that name", () => {
      render(<Editing facilities={[CANNERY, PLANT]} />);
      const type = (row: number, name: string) => fireEvent.change(screen.getAllByLabelText("Facility name")[row], { target: { value: name } });
      type(0, "Kent Canner");
      type(0, "Kent Main");
      for (const name of ["Kent", "Kent Cannery", "Kent Cannery Annex"]) type(1, name);
      expect(kept()).toEqual([{ ...CANNERY, name: "Kent Main", gridRegion: "NWPP" }, { ...PLANT, name: "Kent Cannery Annex" }]);
      expect(regions().map(valueOf)).toEqual(["NWPP", ""]);
    });
  });

  it("says which rows and documents could not be read", () => {
    show({
      unread: 7,
      unread_rows: [
        { file_name: "Sites.xlsx", count: 5, rows: ["* Kent plant", "As of Right Mall", "Riverside Distribution Center North, 1 Industrial Parkway"] },
        { file_name: "List.pdf", count: 1, rows: ["9 Port Way"] },
        { file_name: null, count: 1, rows: ["Reno (still counted)"] },
      ],
      unread_documents: ["Old.xlsx"],
      blocked_by: ["Sites.xlsx"],
    });
    expect(screen.getByText("5 rows in Sites.xlsx could not be read: '* Kent plant', 'As of Right Mall', 'Riverside Distribution Center North, 1 I…' and 2 more.")).toBeTruthy();
    expect(screen.getByText("1 row in List.pdf could not be read: '9 Port Way'.")).toBeTruthy();
    expect(screen.getByText("1 entry in the excluded facilities could not be read: 'Reno (still counted)'.")).toBeTruthy();
    expect(screen.getByText("Old.xlsx could not be read.")).toBeTruthy();
    expect(screen.getByText("Replace or set aside Sites.xlsx to accept the updated facility list.")).toBeTruthy();
  });
});

describe("facilityAnchor matches the server's key", () => {
  it("uses the id, else name-<slug> as calculation_lines.facility_anchor_id does", () => {
    expect(facilityAnchor({ facilityId: "F1", name: "x" })).toBe("F1");
    expect(facilityAnchor({ facilityId: "", name: "Kent Plant #2" })).toBe("name-kent-plant-2");
    expect(facilityAnchor({ facilityId: "", name: "日本工場" })).toBe("name-none");
  });
});
