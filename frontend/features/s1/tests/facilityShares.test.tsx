/* @vitest-environment jsdom */
import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import type { FacilityShares } from "../api/methodologyReview";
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
      onAcceptShares={onAccept}
    />
  );
}

describe("Organizational boundary: the facility share column (PRO-20)", () => {
  it("names the approach in the header; under control every share is 100 and 'Changed from' shows until accepted", () => {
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

describe("facilityAnchor matches the server's key", () => {
  it("uses the id, else name-<slug> as calculation_lines.facility_anchor_id does", () => {
    expect(facilityAnchor({ facilityId: "F1", name: "x" })).toBe("F1");
    expect(facilityAnchor({ facilityId: "", name: "Kent Plant #2" })).toBe("name-kent-plant-2");
    expect(facilityAnchor({ facilityId: "", name: "日本工場" })).toBe("name-none");
  });
});
