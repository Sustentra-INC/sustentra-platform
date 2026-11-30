/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { useState, type ReactNode } from "react";
import { fireEvent, render, renderHook, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const responses = vi.hoisted(() => ({ byPath: {} as Record<string, unknown> }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => Promise.resolve(responses.byPath[path])),
}));

import type { CalculationLine, Recalculation, RecalculationReference } from "../api/recalculation";
import { BackendVerificationResults } from "../components/BackendVerificationResults";
import { SignOffContext, SignOffControl } from "../components/SignOff";
import { engagementConfig } from "../fixtures/engagementConfig";
import { cancel, sign, signOffOf, type Signer, type SignOffs } from "../signoff/signoffs";
import type { EngagementConfig } from "../types";
import { useVerificationStore } from "../verification/verificationStore";
import calcLines from "./fixtures/calculationLines.json";
import liveExample from "./fixtures/recalculationLive.json";

const ME: Signer = { name: "M. Osei", initials: "MO" };
const DANA: Signer = { name: "Dana Lee", initials: "DL" };
const PAGE = "methodology:page";

describe("the sign-off record", () => {
  it("keeps every sign and cancel, by whoever did it", () => {
    let all: SignOffs = sign({}, PAGE, ME, "2026-11-28T21:30:00Z");
    all = cancel(all, PAGE, DANA, "2026-11-28T21:40:00Z");
    all = sign(all, PAGE, DANA, "2026-11-28T21:45:00Z");
    expect(signOffOf(all, PAGE)).toEqual({
      current: { ...DANA, at: "2026-11-28T21:45:00Z" },
      history: [
        { action: "signed", ...ME, at: "2026-11-28T21:30:00Z" },
        { action: "cancelled", ...DANA, at: "2026-11-28T21:40:00Z" },
        { action: "signed", ...DANA, at: "2026-11-28T21:45:00Z" },
      ],
    });
    // Nothing to cancel: nothing recorded.
    expect(cancel({}, PAGE, ME)).toEqual({});
  });
});

function WithSignOffs({ children, onAll }: { children: ReactNode; onAll?: (all: SignOffs) => void }) {
  const [all, setAll] = useState<SignOffs>({});
  return (
    <SignOffContext.Provider
      value={{
        signOffs: all,
        me: ME,
        onChange: (update) =>
          setAll((cur) => {
            const next = update(cur);
            onAll?.(next);
            return next;
          }),
      }}
    >
      {children}
    </SignOffContext.Provider>
  );
}

describe("the Review button", () => {
  it("shows nothing without the app's sign-offs", () => {
    render(<SignOffControl target={PAGE} name="Methodology review" />);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("signs with initials and time, cancels after a confirm, and signs again", () => {
    let latest: SignOffs = {};
    render(
      <WithSignOffs onAll={(all) => (latest = all)}>
        <SignOffControl target={PAGE} name="Methodology review" />
      </WithSignOffs>
    );
    const review = screen.getByRole("button", { name: "Review Methodology review: sign off as reviewer" });
    expect(review).toHaveAttribute("title", "Sign off as reviewer");
    fireEvent.click(review);

    const pill = screen.getByText(/^Reviewed by MO · /);
    expect(pill).toHaveFocus();
    expect(within(pill).getByRole("tooltip")).toHaveTextContent(/^Signed off as reviewer by M\. Osei · /);

    fireEvent.click(screen.getByRole("button", { name: "Cancel sign-off on Methodology review" }));
    const confirm = screen.getByRole("group", { name: "Cancel this sign-off on Methodology review?" });
    expect(confirm).toHaveTextContent("Cancel this sign-off?");
    fireEvent.click(within(confirm).getByRole("button", { name: "Keep" }));
    expect(screen.getByText(/^Reviewed by MO/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel sign-off on Methodology review" })).toHaveFocus();

    fireEvent.click(screen.getByRole("button", { name: "Cancel sign-off on Methodology review" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel sign-off" }));
    const again = screen.getByRole("button", { name: "Review Methodology review: sign off as reviewer" });
    expect(again).toHaveFocus();
    fireEvent.click(again);
    expect(signOffOf(latest, PAGE).history.map((h) => h.action)).toEqual(["signed", "cancelled", "signed"]);
  });

  it("keeps a box's pill short: the date only, and the time in its tooltip", () => {
    render(
      <WithSignOffs>
        <SignOffControl target="verification:box:scope1" name="Scope 1" compact />
      </WithSignOffs>
    );
    fireEvent.click(screen.getByRole("button", { name: "Review Scope 1: sign off as reviewer" }));
    const pill = screen.getByText(/^Reviewed by MO/);
    expect(pill.querySelector(".s1-signoff__date")?.textContent).toMatch(/^ · [A-Z][a-z]{2} \d{1,2}$/);
    fireEvent.click(screen.getByRole("button", { name: "Cancel sign-off on Scope 1" }));
    // A tight header shows the two buttons; the group's label asks the question.
    const confirm = screen.getByRole("group", { name: "Cancel this sign-off on Scope 1?" });
    expect(confirm).not.toHaveTextContent("Cancel this sign-off?");
  });
});

describe("sign-off on Verification", () => {
  const ENGAGEMENT: EngagementConfig = { ...engagementConfig, engagementId: "ENG-1", engagementTeam: [{ name: "Dana", login: "dana" }], signedInLogin: "dana" };
  const REFERENCE: RecalculationReference = {
    dataset: "EPA GHG Emission Factors Hub 2025",
    gwp_sets: ["AR5"],
    default_gwp_set: "AR5",
    egrid_subregions: [],
    stationary_fuels: ["Natural Gas"],
    mobile_fuels: ["Diesel Fuel"],
    reported_data_points: [],
  };

  it("sits on the three scope boxes only, and signing doesn't fold the box", async () => {
    responses.byPath["/engagements/ENG-1/recalculation"] = { ...(liveExample as unknown as Recalculation), engagement_id: "ENG-1", calculation_lines: calcLines as unknown as CalculationLine[] };
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const store = renderHook(() => useVerificationStore()).result;
    render(
      <WithSignOffs>
        <BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} />
      </WithSignOffs>
    );
    const scope1 = await screen.findByRole("button", { name: "Review Scope 1: sign off as reviewer" });
    const reviews = screen.getAllByRole("button", { name: /^Review .*: sign off as reviewer$/ }).map((b) => b.getAttribute("aria-label"));
    expect(reviews).toEqual([
      "Review Scope 1: sign off as reviewer",
      "Review Scope 2, location-based: sign off as reviewer",
      "Review Scope 2, market-based: sign off as reviewer",
    ]);
    const head = scope1.closest(".s1-vw-box__headrow")!.querySelector<HTMLButtonElement>(".s1-vw-box__head")!;
    const folded = head.getAttribute("aria-expanded");
    fireEvent.click(scope1);
    expect(head.getAttribute("aria-expanded")).toBe(folded);
    expect(screen.getByRole("button", { name: "Cancel sign-off on Scope 1" })).toBeInTheDocument();
  });
});
