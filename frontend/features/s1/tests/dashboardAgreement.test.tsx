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
import { SignOffContext, type SignOffContextValue } from "../components/SignOff";
import type { EvidenceTree as Tree, TreeDocRow } from "../api/evidenceTree";
import type { Recalculation } from "../api/recalculation";
import type { SignoffState, SignoffTargetType } from "../api/signoffs";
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
function Expandable({ tab }: { tab: "summary" | "supporting" }) {
  const [openIds, setOpenIds] = useState<string[] | null>(null);
  return (
    <EvidenceTree tab={tab} onTabChange={vi.fn()} engagement={ENGAGEMENT} reloadKey="a" facilityId={null} onFacilityChange={vi.fn()} openIds={openIds} onOpenIdsChange={setOpenIds} onOpenExtraction={vi.fn()} onAddToRequest={vi.fn()} onOpenSchedule={vi.fn()} onMovePlacement={vi.fn()} onCreateLine={vi.fn()} onRenameLine={vi.fn()} onDeleteLine={vi.fn()} writesEnabled />
  );
}
const figures = (element: Element) => [...element.querySelectorAll(":scope > span")].map((e) => e.textContent);

const ask = (id: string, state: Ask["state"], source: Partial<Ask["source"]>): Ask => ({
  ...seedAsks[1],
  id,
  state,
  history: [],
  source: { ...seedAsks[1].source, documentId: undefined, fieldKey: undefined, ...source },
});

const signed = (target_type: SignoffTargetType, target_key: string): SignoffState =>
  ({ target_type, target_key, role: "reviewer", signed: true, by: { name: "Mo Quinn", initials: "MQ", user_id: null }, at: "2025-01-01T00:00:00Z", stale: false, stale_reason: null, stale_parts: [] });
/** The same sign-offs for a page (through its context) and for the Dashboard (through the route). */
function signOffs(items: SignoffState[]) {
  server.over["/signoffs"] = async () => ({ items });
  const value = { states: new Map(items.map((s) => [`${s.target_type}|${s.target_key}`, s])), readOnly: null, post: vi.fn(), onState: vi.fn(), refresh: vi.fn(), onArchived: vi.fn(), onEngagementGone: vi.fn(), onForbidden: vi.fn() } as unknown as SignOffContextValue;
  return function withSignOffs(children: React.ReactNode) {
    return <SignOffContext.Provider value={value}>{children}</SignOffContext.Provider>;
  };
}
const percent = (done: number, total: number) => (total ? `${Math.round((done / total) * 100)}%` : "—");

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

  it("Summary documents and workbook: every figure on the card is the page's", async () => {
    const base = (await api(`/engagements/${ENGAGEMENT.engagementId}/evidence-tree`)) as Tree;
    const doc = (id: string, accepted: boolean): TreeDocRow =>
      ({ document_id: id, file_name: `${id}.xlsx`, processing_status: "completed", values: 0, accepted: 0, flags: [], also_in: [], accepted_by_preparer: accepted ? { by: "Mo Quinn", initials: "MQ", at: "2025-01-01T00:00:00Z" } : null }) as unknown as TreeDocRow;
    const summary = [doc("one", true), doc("two", true), doc("three", false)];
    const tree = { ...base, blocks: { ...base.blocks, summary, summary_counts: { ...base.blocks.summary_counts!, documents: summary.length }, unassigned: [doc("loose", false)], unassigned_counts: { ...base.blocks.summary_counts!, documents: 1 } } };
    server.over["/evidence-tree"] = async () => tree;
    const withSignOffs = signOffs([signed("summary_document", "one")]);

    const page = render(
      withSignOffs(<EvidenceTree tab="summary" onTabChange={vi.fn()} engagement={ENGAGEMENT} reloadKey="a" facilityId={null} onFacilityChange={vi.fn()} openIds={["b:summary", "b:unassigned", "b:set-aside"]} onOpenIdsChange={vi.fn()} onOpenExtraction={vi.fn()} onAddToRequest={vi.fn()} onOpenSchedule={vi.fn()} onMovePlacement={vi.fn()} onCreateLine={vi.fn()} onRenameLine={vi.fn()} onDeleteLine={vi.fn()} writesEnabled />)
    );
    await screen.findByText("three.xlsx", {}, SOON);
    const rows = (title: string) => [...screen.getByText(title, { selector: ".s1-et-title, .s1-et-title *" }).closest("section")!.querySelectorAll(".s1-et-doc")];
    const own = rows("Summary documents and workbook");
    const total = own.length;
    const accepted = own.filter((r) => r.textContent!.includes("Accepted by")).length;
    const reviewed = own.filter((r) => r.textContent!.includes("Reviewed by")).length;
    const unassigned = rows("Unassigned documents").length;
    const excluded = page.container.querySelectorAll(".s1-et-doc--aside").length;
    expect([total, accepted, reviewed, unassigned]).toEqual([3, 2, 1, 1]);
    page.unmount();

    dashboard();
    const summaryCard = await card("Summary documents and workbook");
    const value = (label: string) => within(summaryCard).getByText(label).parentElement!.lastElementChild!.textContent;
    const n = (count: number) => `${count} ${count === 1 ? "document" : "documents"}`;
    expect([value("Total"), value("Accepted"), value("Reviewed"), value("% Reviewed"), value("Unassigned"), value("Excluded")]).toEqual(
      [n(total), n(accepted), n(reviewed), percent(reviewed, total), n(unassigned), n(excluded)]
    );
  });

  it("Supporting evidence: Accepted is the documents whose every value the page shows accepted", async () => {
    const base = (await api(`/engagements/${ENGAGEMENT.engagementId}/evidence-tree`)) as Tree;
    const tree = structuredClone(base);
    const scope1 = tree.blocks.supporting.scopes.find((s) => s.scope === "s1")!;
    const rowsOf = (scope: typeof scope1) => scope.categories.flatMap((c) => [...c.level2s.flatMap((l) => l.lines.flatMap((x) => x.documents)), ...(c.general?.documents ?? [])]);
    // One Scope 1 document accepted in full, wherever it sits.
    const chosen = rowsOf(scope1).find((r) => r.values > 0)!.document_id;
    for (const scope of tree.blocks.supporting.scopes) for (const row of rowsOf(scope)) if (row.document_id === chosen) row.accepted = row.values;
    server.over["/evidence-tree"] = async () => tree;

    const page = render(<Expandable tab="supporting" />);
    fireEvent.click(await screen.findByRole("button", { name: "Expand all" }, SOON));
    const acceptedIn = (title: string) => {
      const section = screen.getByText(title, { selector: ".s1-et-title" }).closest("section")!;
      const open = new Map<string, boolean>();
      for (const row of section.querySelectorAll(".s1-et-doc")) {
        const shown = /(\d+) of (\d+) accepted/.exec(row.querySelector(".s1-et-doc__vals")?.textContent ?? "");
        const name = row.querySelector(".s1-et-doc__name")!.textContent!;
        open.set(name, (open.get(name) ?? false) || !shown || shown[1] !== shown[2]);
      }
      return [...open.values()].filter((o) => !o).length;
    };
    const expected = { "Scope 1": acceptedIn("Scope 1"), "Scope 2": acceptedIn("Scope 2") };
    expect(expected["Scope 1"]).toBeGreaterThan(0);
    page.unmount();

    dashboard();
    const evidence = await card("Supporting evidence");
    for (const [label, count] of Object.entries(expected))
      expect(figures(within(evidence).getByText(label).parentElement!)[2], label).toBe(`${count} ${count === 1 ? "document" : "documents"}`);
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

  it("Verification: each box's Reported, and Scope 2's Recomputed, are the page's", async () => {
    function Page() {
      const store = useVerificationStore();
      return <BackendVerificationResults engagement={ENGAGEMENT} store={store} onSaveInputs={vi.fn()} onError={() => false} />;
    }
    const page = render(<Page />);
    await waitFor(() => expect(page.container.querySelector('[data-box="scope1"] .s1-vw-total')).not.toBeNull(), SOON);
    const total = (key: string) => [...(page.container.querySelector(`[data-box="${key}"] .s1-vw-total`)?.querySelectorAll("td") ?? [])].map((c) => c.textContent);
    const boxes = ["scope1", "scope2_location", "scope2_market"].map(total);
    // Biogenic starts folded, and keeps its own columns.
    fireEvent.click(within(page.container.querySelector<HTMLElement>('[data-box="biogenic"]')!).getByRole("button", { name: "Biogenic CO₂" }));
    const biogenic = total("biogenic");
    page.unmount();

    dashboard();
    const titles = ["Scope 1", "Scope 2, location-based", "Scope 2, market-based"];
    for (const [i, title] of titles.entries()) {
      const box = await card(title);
      const value = (label: string) => within(box).getByText(label).parentElement!.lastElementChild!.textContent!;
      // The page says the number alone; the Dashboard may add the unit.
      expect(value("Reported"), `${title} Reported`).toContain(boxes[i]![0]!);
      // Scope 1's Recomputed on the page waits until every line is accepted; the Dashboard keeps the server's figure.
      if (title !== "Scope 1") expect(value("Recomputed"), `${title} Recomputed`).toContain(boxes[i]![1]!);
    }
    expect(boxes[0]![1]).toBe("—");
    const bio = await card("Biogenic CO₂");
    const bioValue = (label: string) => within(bio).getByText(label).parentElement!.lastElementChild!.textContent!;
    for (const label of ["Reported", "Recomputed"]) expect(biogenic.some((cell) => cell && bioValue(label).includes(cell)), `Biogenic ${label} ${bioValue(label)} in ${biogenic.join("|")}`).toBe(true);
  });

  it("Verification: calculation lines, % Accepted and Review status are the page's", async () => {
    const result = (await api(`/engagements/${ENGAGEMENT.engagementId}/recalculation`)) as Recalculation;
    const keys = (result.calculation_lines ?? []).map((l) => l.key);
    // Accept the mobile line and one electricity line; review Scope 1.
    const withSignOffs = signOffs([
      ...keys.filter((k) => k.startsWith("s1:mobile:")).map((k) => signed("calc_line", k)),
      signed("calc_line", keys.find((k) => k.startsWith("s2:purchased_energy:electricity:"))!),
      signed("verification_block", "scope1"),
    ]);
    function Page({ box }: { box: "scope1" | "scope2_location" }) {
      const store = useVerificationStore();
      return <BackendVerificationResults engagement={ENGAGEMENT} store={store} onSaveInputs={vi.fn()} onError={() => false} focusBox={box} />;
    }
    const expected: [string, string[]][] = [];
    for (const [box, title] of [["scope1", "Scope 1"], ["scope2_location", "Scope 2, location-based"]] as const) {
      const page = render(withSignOffs(<Page box={box} />));
      await waitFor(() => expect(page.container.querySelector(`[data-box="${box}"] tbody tr`)).not.toBeNull(), SOON);
      const section = () => page.container.querySelector(`[data-box="${box}"]`)!;
      // Scope 1's lines are under its categories and Level 2s.
      for (let folded = section().querySelector('tbody [aria-expanded="false"]'); folded; folded = section().querySelector('tbody [aria-expanded="false"]')) fireEvent.click(folded);
      // Every row of the box opens its lines; each line once, with whether the page says it is accepted.
      const lines = new Map<string, boolean>();
      for (let i = 0; i < section().querySelectorAll("tbody tr").length; i += 1) {
        const row = section().querySelectorAll("tbody tr")[i];
        if (row.classList.contains("s1-vp-fold")) continue;
        fireEvent.click(row.querySelector("button") ?? row);
        for (const line of page.container.querySelectorAll(".s1-cp-lines tr.s1-vw-row")) {
          const cells = line.querySelectorAll("td");
          lines.set(`${cells[0].textContent}|${cells[1].textContent}`, line.textContent!.includes("Accepted by"));
        }
      }
      const accepted = [...lines.values()].filter(Boolean).length;
      expect(accepted, title).toBeGreaterThan(0);
      const reviewed = section().querySelector(".s1-vw-box__headrow")!.textContent!.includes("Reviewed by");
      expected.push([title, [String(lines.size), percent(accepted, lines.size), reviewed ? "Reviewed" : "Pending"]]);
      page.unmount();
    }
    expect(expected.map((e) => e[1][2])).toEqual(["Reviewed", "Pending"]);

    dashboard();
    for (const [title, shown] of expected) {
      const box = await card(title);
      const value = (label: string) => within(box).getByText(label).parentElement!.lastElementChild!.textContent;
      expect([value("Calculation lines"), value("% Accepted"), value("Review status")], title).toEqual(shown);
    }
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
