/* @vitest-environment jsdom */
import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import type { FacilityList, FacilityShares } from "../api/methodologyReview";
import { FacilitiesEditor, facilityAnchor } from "../components/FacilitiesEditor";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EngagementConfig, FacilityOption } from "../types/engagement";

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
    expect(saved.mock.lastCall![0].facilityDraft.facilities[0].sharePct).toBe(50);
    expect(screen.getByLabelText("Joint venture %, Kent Cannery")).toBeTruthy();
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

  it("shows the facility and its share only (Claire's sheet, row 6)", () => {
    show({}, { facilities: [{ ...CANNERY, address: "12 Dock Rd, Kent, WA 98032", gridRegion: "NWPP", accountNumbers: ["4417-2290"], meterNumbers: ["M-8823"] }] });
    for (const label of ["Street address", "Add account number", "Add meter number"]) expect(screen.queryByLabelText(label)).toBeNull();
    expect(screen.queryByText(/Grid region|4417-2290|M-8823|98032/)).toBeNull();
  });

  it("keeps the grid region field for a facility that has none, also once one is chosen, and an edit keeps what is hidden", () => {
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
    expect(screen.getAllByText("Grid region")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: /Grid region/ }));
    fireEvent.click(screen.getByRole("option", { name: "NWPP · Northwest" }));
    expect(screen.getAllByText("Grid region")).toHaveLength(1);
    fireEvent.change(screen.getAllByLabelText("Facility name")[0], { target: { value: "Kent Main" } });
    expect(JSON.parse(screen.getByRole("status").textContent!)).toEqual([{ ...CANNERY, ...hidden, name: "Kent Main", gridRegion: "NWPP" }, { ...PLANT, gridRegion: "RFCE" }]);
  });

  it("says which rows and documents could not be read", () => {
    show({ unread: 1, unread_documents: ["Old.xlsx"], blocked_by: ["Sites.xlsx"] });
    expect(screen.getByText("1 row in the company's documents could not be read.")).toBeTruthy();
    expect(screen.getByText("Old.xlsx could not be read.")).toBeTruthy();
    expect(screen.getByText("Sites.xlsx could not be read. An updated facility list can't be accepted until it is replaced or set aside.")).toBeTruthy();
  });

  it("does not offer Accept for a list over the limit, and says so", () => {
    const source = { documentId: "d", fileName: "List.xlsx", quote: "Kent" };
    show({ state: "pending", too_large: true, facilities: [{ ...CANNERY, source }] });
    expect(screen.getByText("The facility list is over the size limit, so it can't be accepted.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Accept" })).toBeNull();
  });
});

describe("facilityAnchor matches the server's key", () => {
  it("uses the id, else name-<slug> as calculation_lines.facility_anchor_id does", () => {
    expect(facilityAnchor({ facilityId: "F1", name: "x" })).toBe("F1");
    expect(facilityAnchor({ facilityId: "", name: "Kent Plant #2" })).toBe("name-kent-plant-2");
    expect(facilityAnchor({ facilityId: "", name: "日本工場" })).toBe("name-none");
  });
});
