/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { FacilityShares } from "../api/methodologyReview";
import { FacilitiesEditor } from "../components/FacilitiesEditor";
import type { EngagementConfig } from "../types";

afterEach(cleanup);

const facilities = [{ facilityId: "F1", name: "Larkspur Cannery" }, { facilityId: "F2", name: "Larkspur Plant" }];
const row = (facilityId: string, sharePct: number | null) => ({ facilityId, sharePct, changedFromPct: null, correctedFromPct: null });
const equity: FacilityShares = { approach: "Equity Share", state: "pending", rows: [row("F1", 40), row("F2", null)], carried: { F1: 40 } };

const changes = vi.fn();
function Editor({ shares = equity }: { shares?: FacilityShares }) {
  const [engagement, setEngagement] = useState({ facilities } as unknown as EngagementConfig);
  return (
    <FacilitiesEditor
      engagement={engagement}
      shares={shares}
      onChange={(next) => {
        changes(next.facilities);
        setEngagement(next);
      }}
    />
  );
}

const box = (name: string) => screen.getByRole("spinbutton", { name: `Share (Equity Share), ${name}` });

describe("a carried share shows in the facility's share box (PRO-4)", () => {
  it("shows the carried % as the value and leaves a facility with no share empty", () => {
    render(<Editor />);
    expect(box("Larkspur Cannery")).toHaveValue(40);
    expect(box("Larkspur Plant")).toHaveValue(null);
  });

  it("is replaced by what the reviewer types, also after emptying the box", () => {
    render(<Editor />);
    const input = box("Larkspur Cannery");
    fireEvent.change(input, { target: { value: "" } });
    expect(input).toHaveValue(null); // empty while the reviewer is in the box
    fireEvent.change(input, { target: { value: "55" } });
    expect(input).toHaveValue(55);
    expect(changes).toHaveBeenLastCalledWith([expect.objectContaining({ facilityId: "F1", sharePct: 55 }), facilities[1]]);
  });

  it("shows again on leaving an emptied box, because it still counts", () => {
    render(<Editor />);
    const input = box("Larkspur Cannery");
    fireEvent.change(input, { target: { value: "" } });
    fireEvent.blur(input);
    expect(input).toHaveValue(40);
  });

  it("does not show under a control approach", () => {
    render(<Editor shares={{ approach: "Operational Control", state: "pending", rows: [row("F1", 100), row("F2", 100)], carried: {} }} />);
    expect(screen.queryByDisplayValue("40")).toBeNull();
    expect(screen.queryByText("40%")).toBeNull();
  });
});
