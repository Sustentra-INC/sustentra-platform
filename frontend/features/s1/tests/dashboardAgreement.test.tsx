/* @vitest-environment jsdom */
/** Each Dashboard figure against the same figure on the page it opens, both drawn from the same data. */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const server = vi.hoisted(() => ({ over: {} as Record<string, (path: string) => Promise<unknown>> }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  // The demo backend answers; a test puts its own data in front of a route where it needs to.
  api: vi.fn(async (path: string, options?: never) => {
    const own = Object.entries(server.over).find(([part]) => path.includes(part));
    return own ? own[1](path) : (await import("../demo-backend")).demoApi(path, options);
  }),
}));

import { api } from "../../../lib/api";
import { BackendDashboard } from "../components/BackendDashboard";
import { BackendMethodologyReview } from "../components/BackendMethodologyReview";
import { BackendVerificationResults } from "../components/BackendVerificationResults";
import { EvidenceRequests } from "../components/EvidenceRequests";
import { EvidenceTree } from "../components/EvidenceTree";
import { EvidenceWorkspace } from "../components/EvidenceWorkspace";
import { SetupScreen } from "../components/SetupScreen";
import { SECTION_OF, type MethodologyReviewData } from "../api/methodologyReview";
import { resetDemoMethodology } from "../demo-backend/methodology";
import { engagementConfig } from "../fixtures/engagementConfig";
import { manufacturerEvidence } from "../fixtures/evidence/manufacturerEvidence";
import { seedAsks } from "../fixtures/requests/seedAsks";
import type { EngagementConfig } from "../types";
import type { Ask } from "../types/requests";
import { useVerificationStore } from "../verification/verificationStore";
import { demoTreeApi } from "./demoRequestTree";

const SOON = { timeout: 8000 };
const ENGAGEMENT: EngagementConfig = { ...engagementConfig, engagementId: "ENG-CASCADE-2025" };

beforeEach(() => {
  server.over = {};
  resetDemoMethodology();
  Element.prototype.scrollIntoView = () => {};
});

const dashboard = (engagement: EngagementConfig = ENGAGEMENT) =>
  render(<BackendDashboard engagement={engagement} evidence={manufacturerEvidence} refreshKey="" onError={() => false} />);
const card = async (name: string) => screen.findByRole("button", { name }, SOON);
const figures = (element: Element) => [...element.querySelectorAll(":scope > span")].map((e) => e.textContent);

const ask = (id: string, state: Ask["state"], source: Partial<Ask["source"]>): Ask => ({
  ...seedAsks[1],
  id,
  state,
  history: [],
  source: { ...seedAsks[1].source, documentId: undefined, fieldKey: undefined, ...source },
});

describe("the Dashboard's figures are the pages' own", () => {
  it("Engagement information: Data scope reads as Engagement setup shows it", () => {
    const engagement = { ...ENGAGEMENT, dataScope: undefined };
    const setup = render(<SetupScreen engagement={engagement} onChange={vi.fn()} inScopeFields={[]} onInScopeChange={vi.fn()} />);
    const chosen = setup.container.querySelector('[aria-labelledby="setup-datascope-label"] [aria-checked="true"], [aria-labelledby="setup-datascope-label"] [aria-pressed="true"]')!.textContent;
    setup.unmount();
    dashboard(engagement);
    expect(screen.getByRole("button", { name: "Engagement information" })).toHaveTextContent(`Data scope${chosen}`);
  });

  it("Requests: each row is the Requests page's own count, wherever a request is filed", async () => {
    // Raised on Verification with no stored category (filed under Supporting documents); one Supporting documents
    // request moved to Methodology review and one Methodology request moved to Verification.
    const asks = [
      ask("V", "requested", { origin: "calculation_line" }),
      ask("D", "requested", { origin: "review_value" }),
      ask("M", "resolved", { origin: "methodology_row", fieldKey: "box:boundary" }),
      ask("W", "withdrawn", { origin: "review_value" }),
      ask("N", "not_yet_sent", { origin: "review_value" }),
    ];
    const tree = demoTreeApi(() => ({ asks }));
    tree.reset();
    await tree.api.move("D", (await tree.api.load("methodology")).uncategorised.key);
    await tree.api.move("M", (await tree.api.load("verification")).uncategorised.key);
    server.over["/requests/tree"] = (path) => tree.api.load(path.split("tab=")[1] as "documents");

    const page = render(
      <EvidenceRequests treeApi={tree.api} engagement={ENGAGEMENT} asks={asks} coverage={{ rules: [] }} onSaveAsk={vi.fn()} onSend={vi.fn(() => 1)} onResolve={vi.fn()} onWithdraw={vi.fn()} onEdit={vi.fn()} onReopen={vi.fn()} onOpenSource={vi.fn()} />
    );
    const chip = (label: string) => [...page.container.querySelectorAll(".s1-cr-checkfilter__n")].map((n) => n.closest("button")!).find((b) => b.textContent?.includes(label))!.querySelector(".s1-cr-checkfilter__n")!.textContent!;
    const rows: Record<string, string[]> = {};
    for (const tab of ["Supporting documents", "Methodology review", "Verification"]) {
      fireEvent.click(await screen.findByRole("tab", { name: new RegExp(`^${tab}`) }, SOON));
      await waitFor(() => expect(page.container.querySelector(".s1-cr-checkfilter__n")).not.toBeNull(), SOON);
      rows[tab] = ["awaiting client", "awaiting your review", "closed"].map(chip);
    }
    page.unmount();

    dashboard();
    const requests = await card("Requests");
    for (const [label, expected] of Object.entries(rows)) {
      const row = within(requests).getByText(label).parentElement!;
      expect(figures(row), label).toEqual([label, ...expected]);
    }
  });

  it("Supporting documents: document totals per scope, Unassigned and Excluded are the page's", async () => {
    const tree = (tab: "summary" | "supporting") =>
      render(
        <EvidenceTree tab={tab} onTabChange={vi.fn()} engagement={ENGAGEMENT} reloadKey="a" facilityId={null} onFacilityChange={vi.fn()} openIds={["b:set-aside"]} onOpenIdsChange={vi.fn()} onOpenExtraction={vi.fn()} onAddToRequest={vi.fn()} onOpenSchedule={vi.fn()} onMovePlacement={vi.fn()} onCreateLine={vi.fn()} onRenameLine={vi.fn()} onDeleteLine={vi.fn()} writesEnabled />
      );
    const fold = (title: string) => screen.getByText(title, { selector: ".s1-et-title" }).closest("button")!.parentElement!.parentElement!.querySelector(".s1-et-n")!.textContent!;
    const page = tree("supporting");
    await waitFor(() => expect(page.container.querySelector(".s1-et-doc--aside")).not.toBeNull(), SOON);
    await screen.findByText("Excluded documents", {}, SOON);
    const expected = { s1: fold("Scope 1"), s2: fold("Scope 2"), excluded: page.container.querySelectorAll(".s1-et-doc--aside").length };
    page.unmount();

    dashboard();
    const evidence = await card("Supporting evidence");
    expect(figures(within(evidence).getByText("Scope 1").parentElement!)[1]).toBe(expected.s1);
    expect(figures(within(evidence).getByText("Scope 2").parentElement!)[1]).toBe(expected.s2);
    expect(within(evidence).getByText("Excluded").parentElement).toHaveTextContent(`Excluded${expected.excluded} document`);
  });

  it("Methodology review: a section is Accepted exactly when the page shows all its boxes accepted", async () => {
    const data = (await api(`/engagements/${ENGAGEMENT.engagementId}/methodology-review`)) as MethodologyReviewData;
    // Every box of "Method" accepted; the other sections left as they are.
    const ids = new Set(data.boxes!.filter((box) => SECTION_OF[box.box] === "Methods").flatMap((box) => box.fieldIds));
    const accepted = { ...data, fields: data.fields.map((f) => (ids.has(f.fieldId) ? { ...f, issue: null, decision: { ...f.decision, status: "accepted" } } : f)) };
    server.over["/methodology-review"] = async () => accepted;

    const page = render(<BackendMethodologyReview engagementId={ENGAGEMENT.engagementId} onOpenDocument={vi.fn()} />);
    await waitFor(() => expect(page.container.querySelector("[data-box]")).not.toBeNull(), SOON);
    const shown = [...page.container.querySelectorAll("[data-box]")];
    const onPage = (section: string) => {
      const own = shown.filter((e) => SECTION_OF[e.getAttribute("data-box") as keyof typeof SECTION_OF] === section);
      return own.length && own.every((e) => e.classList.contains("is-accepted")) ? "Accepted" : "Pending";
    };
    const expected = [
      ["Inventory Boundary", onPage("Inventory Boundary")],
      ["Method", onPage("Methods")],
      ["Base year and recalculation", onPage("Base year and recalculation")],
    ];
    expect(expected[1][1]).toBe("Accepted");
    expect(expected.map((e) => e[1])).toContain("Pending");
    page.unmount();

    dashboard();
    const methodology = await card("Methodology review");
    for (const [label, status] of expected) expect(figures(within(methodology).getByText(label).parentElement!), label).toEqual([label, status]);
  });

  it("Verification: each box's Reported and Recomputed are the page's", async () => {
    function Page() {
      const store = useVerificationStore();
      return <BackendVerificationResults engagement={ENGAGEMENT} store={store} onSaveInputs={vi.fn()} onError={() => false} />;
    }
    const page = render(<Page />);
    await waitFor(() => expect(page.container.querySelector(".s1-vw-tone--scope1 .s1-vw-box__figures")).not.toBeNull(), SOON);
    const boxes = ["scope1", "scope2_location", "scope2_market", "biogenic"].map((key) => page.container.querySelector(`.s1-vw-tone--${key} .s1-vw-box__figures`)?.textContent ?? null);
    page.unmount();

    dashboard();
    const titles = ["Scope 1", "Scope 2, location-based", "Scope 2, market-based", "Biogenic CO₂"];
    for (const [i, title] of titles.entries()) {
      if (boxes[i] === null) continue;
      const box = await card(title);
      for (const label of ["Reported", "Recomputed"]) {
        const value = within(box).getByText(label).parentElement!.lastElementChild!.textContent!;
        expect(boxes[i], `${title} ${label}`).toContain(`${label}${value}`);
      }
    }
    expect(boxes[0]).not.toBeNull();
  });

  it("Blocking intake: the count is Supporting documents' Blocked count", async () => {
    function Page() {
      const [openIds, setOpenIds] = useState<string[] | null>(null);
      return (
        <EvidenceWorkspace
          engagement={ENGAGEMENT}
          evidence={manufacturerEvidence}
          asks={[]}
          onSaveAsk={vi.fn()}
          onEvidenceChange={vi.fn()}
          onOpenExtraction={vi.fn()}
          onOpenUpload={vi.fn()}
          tree={{ tab: "supporting", onTabChange: vi.fn(), openIds, onOpenIdsChange: setOpenIds, onOpenSchedule: vi.fn(), onMovePlacement: vi.fn(), onCreateLine: vi.fn(), onRenameLine: vi.fn(), onDeleteLine: vi.fn(), facilityId: null, onFacilityChange: vi.fn() }}
        />
      );
    }
    const page = render(<Page />);
    await screen.findByText("Excluded documents", {}, SOON);
    const blocked = () => screen.getByRole("button", { name: /Blocked$/ }).querySelector(".s1-ws-count__n")!.textContent;
    await new Promise((r) => setTimeout(r, 50));
    const expected = blocked();
    expect(Number(expected)).toBeGreaterThan(0);
    page.unmount();
    cleanup();

    dashboard();
    const intake = await card("Blocking intake");
    expect(intake).toHaveAccessibleDescription(new RegExp(`^${expected} documents? can't be read$`));
  });
});
