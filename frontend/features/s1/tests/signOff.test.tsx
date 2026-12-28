/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const responses = vi.hoisted(() => ({ byPath: {} as Record<string, unknown> }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => Promise.resolve(responses.byPath[path])),
}));

import { ApiError } from "../../../lib/api";
import type { CalculationLine, Recalculation, RecalculationReference } from "../api/recalculation";
import { signoffKey, type SignoffState, type SignoffTarget } from "../api/signoffs";
import { BackendVerificationResults } from "../components/BackendVerificationResults";
import { SignOffContext, SignOffControl, type SignOffContextValue } from "../components/SignOff";
// The demo backend answers the sign-off routes as staging does (the api() mock above is for the other screens).
import { demoApi } from "../demo-backend";
import { setDemoSignoffs } from "../demo-backend/signoffs";
import { bumpDemoPart, setDemoValues } from "../demo-backend/state";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EngagementConfig } from "../types";
import type { ReviewValue } from "../types/review";
import { useVerificationStore } from "../verification/verificationStore";
import calcLines from "./fixtures/calculationLines.json";
import liveExample from "./fixtures/recalculationLive.json";

const E = "ENG-1";
const PAGE: SignoffTarget = { type: "page", key: "methodology_review" };
const SCOPE1: SignoffTarget = { type: "verification_block", key: "scope1" };
const SOON = { timeout: 5000 };

const post = (t: SignoffTarget, action: "sign" | "cancel", engagementId = E) =>
  demoApi<SignoffState>(`/engagements/${engagementId}/signoffs`, { method: "POST", body: { target_type: t.type, target_key: t.key, action } });
const states = async () => new Map((await demoApi<{ items: SignoffState[] }>(`/engagements/${E}/signoffs`)).items.map((s) => [signoffKey(s), s]));
const code = (p: Promise<unknown>) => p.then(() => "ok", (e: ApiError) => `${e.status} ${e.detail}`);

afterEach(() => {
  setDemoSignoffs(null);
  setDemoValues(null);
});

describe("the sign-off routes (demo backend, comments-and-signoff.md)", () => {
  it("signs and cancels as add-only events; the history says what happened, in the past tense", async () => {
    const signed = await post(PAGE, "sign");
    expect(signed).toMatchObject({ target_type: "page", target_key: "methodology_review", role: "reviewer", signed: true, stale: false, stale_parts: [] });
    expect(signed.by?.initials).toMatch(/^[A-Z]{2,3}$/);
    // Two clicks: one event and one 409, with the current state in the body.
    const twice = await post(PAGE, "sign").catch((e: ApiError) => e);
    expect(twice).toMatchObject({ status: 409, detail: "already_signed", body: { current: { signed: true } } });
    expect(await post(PAGE, "cancel")).toMatchObject({ signed: false, by: null });
    expect(await code(post(PAGE, "cancel"))).toBe("409 not_signed");
    const history = await demoApi<{ items: { action: string }[] }>(`/engagements/${E}/signoffs/history?target_type=page&target_key=methodology_review`);
    expect(history.items.map((h) => h.action)).toEqual(["signed", "cancelled"]);
  });

  it("answers the contract's codes", async () => {
    expect(await code(post({ type: "page", key: "elsewhere" }, "sign"))).toBe("422 invalid_target_key");
    expect(await code(post({ type: "box" as SignoffTarget["type"], key: "x" }, "sign"))).toBe("422 invalid_target_type");
    expect(await code(post({ type: "calc_line", key: "s9:nothing:here" }, "sign"))).toBe("404 line_not_found");
    expect(await code(demoApi(`/engagements/${E}/signoffs`, { method: "POST", body: { target_type: "page", target_key: "verification", action: "approve" } }))).toBe("422 invalid_action");
  });

  it("goes stale as the contract says: the page on Methodology only, a Verification block on every part", async () => {
    await post(PAGE, "sign");
    await post(SCOPE1, "sign");
    bumpDemoPart("methodology");
    let now = await states();
    expect(now.get("page|methodology_review")).toMatchObject({ signed: true, stale: true, stale_reason: "methodology", stale_parts: ["methodology"] });
    expect(now.get("verification_block|scope1")).toMatchObject({ stale: true, stale_parts: ["methodology"] });

    // Sign again: cancel, then sign. A value accepted afterwards leaves the page alone.
    await post(PAGE, "cancel");
    await post(PAGE, "sign");
    const values = [{ id: "v1", reviewState: "to_review", value: "1" }] as unknown as ReviewValue[];
    setDemoValues(values); // the first hand-over is not a change
    setDemoValues([{ ...values[0], reviewState: "accepted" }]);
    now = await states();
    expect(now.get("page|methodology_review")).toMatchObject({ stale: false });
    expect(now.get("verification_block|scope1")!.stale_parts).toEqual(["values", "methodology"]);
  });
});

/** The app's part: the states from GET …/signoffs, the route, and the codes' consequences. */
function WithSignOffs({ children, override }: { children: ReactNode; override?: Partial<SignOffContextValue> }) {
  const [map, setMap] = useState<ReadonlyMap<string, SignoffState>>(new Map());
  const refresh = useCallback(() => void states().then(setMap), []);
  useEffect(refresh, [refresh]);
  return (
    <SignOffContext.Provider
      value={{
        states: map,
        readOnly: null,
        post: (t, action) => post(t, action),
        onState: (state) => setMap((cur) => new Map(cur).set(signoffKey(state), state)),
        refresh,
        onArchived: vi.fn(),
        onEngagementGone: vi.fn(),
        onForbidden: vi.fn(),
        ...override,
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

  it("signs with initials and time, cancels after a confirm, and signs again", async () => {
    render(
      <WithSignOffs>
        <SignOffControl target={PAGE} name="Methodology review" />
      </WithSignOffs>
    );
    const review = await screen.findByRole("button", { name: "Review Methodology review: sign off as reviewer" });
    expect(review).toHaveAttribute("title", "Sign off as reviewer");
    fireEvent.click(review);

    const pill = await screen.findByText(/^Reviewed by [A-Z]+ · /, {}, SOON);
    await waitFor(() => expect(pill).toHaveFocus());
    expect(within(pill).getByRole("tooltip")).toHaveTextContent(/^Signed off as reviewer by .+ · /);

    fireEvent.click(screen.getByRole("button", { name: "Cancel sign-off on Methodology review" }));
    const confirm = screen.getByRole("group", { name: "Cancel this sign-off on Methodology review?" });
    expect(confirm).toHaveTextContent("Cancel this sign-off?");
    fireEvent.click(within(confirm).getByRole("button", { name: "Keep" }));
    expect(screen.getByText(/^Reviewed by /)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel sign-off on Methodology review" })).toHaveFocus();

    fireEvent.click(screen.getByRole("button", { name: "Cancel sign-off on Methodology review" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel sign-off" }));
    const again = await screen.findByRole("button", { name: "Review Methodology review: sign off as reviewer" }, SOON);
    await waitFor(() => expect(again).toHaveFocus());
    fireEvent.click(again);
    await screen.findByText(/^Reviewed by /, {}, SOON);
    const history = await demoApi<{ items: { action: string }[] }>(`/engagements/${E}/signoffs/history`);
    expect(history.items.map((h) => h.action)).toEqual(["signed", "cancelled", "signed"]);
  }, 20000);

  it("says a stale sign-off needs review again, with why, and signs it again (cancel, then sign)", async () => {
    await post(PAGE, "sign");
    bumpDemoPart("methodology");
    render(
      <WithSignOffs>
        <SignOffControl target={PAGE} name="Methodology review" />
      </WithSignOffs>
    );
    const stale = await screen.findByText("Needs review again", {}, SOON);
    expect(stale).toHaveAttribute("title", "Changed since it was signed off: methodology.");
    expect(screen.getByText(/^Reviewed by /)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Sign Methodology review off again" }));
    const confirm = screen.getByRole("group", { name: "Sign Methodology review off again?" });
    expect(confirm).toHaveTextContent("Sign this off again?");
    fireEvent.click(within(confirm).getByRole("button", { name: "Sign again" }));
    // Cancel, then sign: the fresh pill, with nothing stale left.
    await waitFor(async () => {
      const history = await demoApi<{ items: { action: string }[] }>(`/engagements/${E}/signoffs/history`);
      expect(history.items).toHaveLength(3);
    }, SOON);
    expect(await screen.findByText(/^Reviewed by /, {}, SOON)).toBeInTheDocument();
    expect(screen.queryByText("Needs review again")).toBeNull();
    const history = await demoApi<{ items: { action: string }[] }>(`/engagements/${E}/signoffs/history`);
    expect(history.items.map((h) => h.action)).toEqual(["signed", "cancelled", "signed"]);
  }, 20000);

  it("shows the unsigned state and the error when the sign after the cancel fails", async () => {
    await post(PAGE, "sign");
    bumpDemoPart("methodology");
    const failing = (t: SignoffTarget, action: "sign" | "cancel") =>
      action === "sign" ? Promise.reject(new ApiError(500, "boom", null, null)) : post(t, action);
    render(
      <WithSignOffs override={{ post: failing }}>
        <SignOffControl target={PAGE} name="Methodology review" />
      </WithSignOffs>
    );
    fireEvent.click(await screen.findByRole("button", { name: "Sign Methodology review off again" }, SOON));
    fireEvent.click(within(screen.getByRole("group")).getByRole("button", { name: "Sign again" }));
    expect(await screen.findByRole("button", { name: "Review Methodology review: sign off as reviewer" }, SOON)).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("The sign-off wasn't saved. Try again.");
    expect(screen.queryByText(/^Reviewed by /)).toBeNull();
  }, 20000);

  it("takes the current state when someone signed first (409 already_signed)", async () => {
    render(
      <WithSignOffs>
        <SignOffControl target={PAGE} name="Methodology review" />
      </WithSignOffs>
    );
    const review = await screen.findByRole("button", { name: "Review Methodology review: sign off as reviewer" });
    await post(PAGE, "sign"); // meanwhile, someone else
    fireEvent.click(review);
    expect(await screen.findByText(/^Reviewed by /, {}, SOON)).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("You already signed this off.");
  }, 20000);

  it("hides Review on an archived engagement (one muted line) and for read-only staff", async () => {
    const { unmount } = render(
      <WithSignOffs override={{ readOnly: "archived" }}>
        <SignOffControl target={PAGE} name="Methodology review" />
      </WithSignOffs>
    );
    expect(screen.getByText("Archived: sign-offs can’t change.")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
    unmount();
    render(
      <WithSignOffs override={{ readOnly: "staff" }}>
        <SignOffControl target={PAGE} name="Methodology review" />
      </WithSignOffs>
    );
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("goes read-only when a sign is refused because the engagement is archived", async () => {
    const onArchived = vi.fn();
    const archived = () => Promise.reject(new ApiError(409, "engagement_archived", { detail: "engagement_archived" }, null));
    render(
      <WithSignOffs override={{ post: archived, onArchived }}>
        <SignOffControl target={PAGE} name="Methodology review" />
      </WithSignOffs>
    );
    fireEvent.click(screen.getByRole("button", { name: "Review Methodology review: sign off as reviewer" }));
    await waitFor(() => expect(onArchived).toHaveBeenCalled(), SOON);
    expect(screen.getByRole("alert")).toHaveTextContent("This engagement is archived. Sign-offs can't change.");
  });

  it("says the date and time in a box header too (PRO-79), with a short confirm", async () => {
    render(
      <WithSignOffs>
        <SignOffControl target={SCOPE1} name="Scope 1" compact />
      </WithSignOffs>
    );
    fireEvent.click(await screen.findByRole("button", { name: "Review Scope 1: sign off as reviewer" }));
    const pill = await screen.findByText(/^Reviewed by /, {}, SOON);
    expect(pill.querySelector(".s1-signoff__date")?.textContent).toMatch(/^ · .*\d{1,2}:\d{2}/);
    fireEvent.click(screen.getByRole("button", { name: "Cancel sign-off on Scope 1" }));
    // A tight header shows the two buttons; the group's label asks the question.
    const confirm = screen.getByRole("group", { name: "Cancel this sign-off on Scope 1?" });
    expect(confirm).not.toHaveTextContent("Cancel this sign-off?");
  });
});

describe("sign-off on Verification", () => {
  const ENGAGEMENT: EngagementConfig = { ...engagementConfig, engagementId: "ENG-1", engagementTeam: [{ name: "Dana", login: "dana" }], signedInLogin: "dana" };
  const REFERENCE: RecalculationReference = {
    dataset: "2025 GHG Emission Factors Hub",
    gwp_sets: ["AR5"],
    egrid_subregions: [],
    stationary_fuels: ["Natural Gas"],
    mobile_fuels: ["Diesel Fuel"],
    reported_data_points: [],
  };

  it("sits on the page, every box (biogenic too) and every calculation line, and signing doesn't fold the box", async () => {
    responses.byPath["/engagements/ENG-1/recalculation"] = { ...(liveExample as unknown as Recalculation), engagement_id: "ENG-1", calculation_lines: calcLines as unknown as CalculationLine[] };
    responses.byPath["/reference/recalculation"] = REFERENCE;
    const store = renderHook(() => useVerificationStore()).result;
    render(
      <WithSignOffs>
        <BackendVerificationResults engagement={ENGAGEMENT} store={store.current} onSaveInputs={async () => {}} onError={() => false} />
      </WithSignOffs>
    );
    const scope1 = await screen.findByRole("button", { name: "Review Scope 1: sign off as reviewer" });
    const reviewsNow = () => screen.getAllByRole("button", { name: /^Review .*: sign off as reviewer$/ }).map((b) => b.getAttribute("aria-label"));
    const reviews = reviewsNow();
    expect(reviews.slice(0, 5)).toEqual([
      "Review Verification: sign off as reviewer",
      "Review Scope 1: sign off as reviewer",
      "Review Scope 2, location-based: sign off as reviewer",
      "Review Scope 2, market-based: sign off as reviewer",
      "Review Biogenic CO₂: sign off as reviewer",
    ]);
    // One per calculation line, in the line's row (Stationary's is at the end of its line, so open Electricity's panel).
    const boxes = within(screen.getByRole("region", { name: "Reported vs recomputed" }));
    fireEvent.click(boxes.getAllByRole("button", { name: /^Scope 2.*location-based/i }).find((b) => b.hasAttribute("aria-controls"))!);
    fireEvent.click(boxes.getAllByRole("button", { name: "Electricity" })[0]);
    const lineReviews = [...document.querySelectorAll(".s1-cp-notes-col .s1-signoff__review")];
    expect(lineReviews.length).toBeGreaterThan(0);
    expect(reviewsNow().length).toBe(5 + lineReviews.length);
    const head = scope1.closest(".s1-vw-box__headrow")!.querySelector<HTMLButtonElement>(".s1-vw-box__head")!;
    const folded = head.getAttribute("aria-expanded");
    fireEvent.click(scope1);
    expect(head.getAttribute("aria-expanded")).toBe(folded);
    expect(await screen.findByRole("button", { name: "Cancel sign-off on Scope 1" }, SOON)).toBeInTheDocument();
  });
});

describe("PRO-79: several reviewers sign one thing", () => {
  const signature = (name: string, initials: string, mine: boolean, stale = false) =>
    ({ name, initials, user_id: initials, at: `2026-12-28T1${initials.length}:00:00Z`, mine, stale, stale_reason: stale ? "values" : null, stale_parts: stale ? ["values" as const] : [] });
  const state = (signatures: ReturnType<typeof signature>[]): SignoffState => ({
    target_type: "page", target_key: "verification", role: "reviewer", signed: true, by: signatures.at(-1)!, at: signatures.at(-1)!.at,
    stale: false, stale_reason: null, stale_parts: [], signatures,
  });
  const draw = (signed: SignoffState) => {
    const post = vi.fn().mockResolvedValue(signed);
    render(
      <SignOffContext.Provider value={{ states: new Map([["page|verification", signed]]), readOnly: null, post, onState: vi.fn(), refresh: vi.fn(), onArchived: vi.fn(), onEngagementGone: vi.fn(), onForbidden: vi.fn() }}>
        <SignOffControl target={{ type: "page", key: "verification" }} name="Verification" />
      </SignOffContext.Provider>
    );
    return post;
  };
  const pills = () => screen.getAllByText(/^Reviewed by [A-Z]+ · /).map((p) => p.textContent!.split(" · ")[0]);

  it("lists each reviewer in signing order under Review, with nothing to cancel for the others", () => {
    const post = draw(state([signature("Ana Reyes", "AR", false), signature("Ben Cole", "BC", false, true)]));
    expect(pills()).toEqual(["Reviewed by AR", "Reviewed by BC"]);
    expect(screen.getAllByText("Needs review again")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /Cancel sign-off|Sign .* off again/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Review Verification: sign off as reviewer" }));
    expect(post).toHaveBeenCalledWith({ type: "page", key: "verification" }, "sign");
  });

  it.each([1, 2, 5])("with %i names, one of them mine, only mine can be cancelled", (count) => {
    const names = ["AR", "BC", "CD", "DE", "EF"].slice(0, count);
    draw(state(names.map((initials, i) => signature(initials, initials, i === 0))));
    expect(pills()).toHaveLength(count);
    expect(screen.getAllByRole("button", { name: "Cancel sign-off on Verification" })).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /^Review / })).toBeNull();
  });
});
