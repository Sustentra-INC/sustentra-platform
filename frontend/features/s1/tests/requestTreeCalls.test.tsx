/* @vitest-environment jsdom */
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { awaitingReviewCount, type StatusCounts } from "../api/requestTree";
import { EvidenceRequests } from "../components/EvidenceRequests";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import type { RequestTab } from "../requests/requestTree";
import type { Ask } from "../types/requests";
import { demoTreeApi } from "./demoRequestTree";

/** S-19: one GET …/requests/tree where one is enough; the counts stay what three calls summed. */

// The seeded requests sit on Supporting documents; one more on each of the other sub-tabs.
const ASKS: Ask[] = [
  ...seedAsks,
  { ...seedAsks[0], id: "ASK-METH-1", category: "root:methodology" } as Ask,
  { ...seedAsks[1], id: "ASK-VER-1", category: "root:verification" } as Ask,
];
const TABS: RequestTab[] = ["documents", "methodology", "verification"];

afterEach(() => demoTreeApi(() => ({ asks: [] })).reset());

const treeCalls = (calls: { path: string }[]) => calls.filter((c) => c.path.includes("/requests/tree?tab="));

describe("Requests reads one sub-tab's tree at a time", () => {
  it("opens with one tree call, takes the strip's counts from its tabCounts, and reads another sub-tab when it opens", async () => {
    const tree = demoTreeApi(() => ({ asks: ASKS }));
    // The server's path (answers arrive later), not the demo's at-once trees.
    const treeApi = { ...tree.api, loadNow: undefined };
    const perTab = Object.fromEntries(await Promise.all(TABS.map(async (t) => [t, (await tree.api.load(t)).openCount] as const)));
    tree.calls.length = 0;

    render(
      <EvidenceRequests
        treeApi={treeApi}
        engagement={engagementConfig}
        asks={ASKS}
        coverage={{ rules: [] }}
        onOpenSource={vi.fn()}
        onSaveAsk={vi.fn()}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onRaiseFollowUp={vi.fn()}
      />
    );
    const tab = (label: string) => screen.getByRole("tab", { name: new RegExp(`^${label}`) });
    await waitFor(() => expect(tab("Verification")).toHaveTextContent(`${perTab.verification} open`));
    expect(treeCalls(tree.calls).map((c) => c.path)).toEqual(["/engagements/ENG-CASCADE-2025/requests/tree?tab=documents"]);
    // Every sub-tab's count as its own tree gives it, the unread two from the open one's tabCounts.
    expect(tab("Supporting documents")).toHaveTextContent(`${perTab.documents} open`);
    expect(tab("Methodology review")).toHaveTextContent(`${perTab.methodology} open`);
    expect(perTab.methodology).toBeGreaterThan(0);

    await act(async () => {
      fireEvent.click(tab("Methodology review"));
    });
    await waitFor(() => expect(treeCalls(tree.calls)).toHaveLength(2));
    expect(treeCalls(tree.calls)[1].path).toMatch(/tab=methodology$/);
    // Back to a sub-tab already read: no call.
    await act(async () => {
      fireEvent.click(tab("Supporting documents"));
    });
    expect(treeCalls(tree.calls)).toHaveLength(2);
  });

  it("gives the Dashboard and the badge from one answer what the three calls summed (demo data)", async () => {
    const tree = demoTreeApi(() => ({ asks: ASKS }));
    const three = await Promise.all(TABS.map((t) => tree.api.load(t)));
    const one = await tree.api.load("documents");
    const sum = (list: { statusCounts?: StatusCounts | null }[], status: keyof StatusCounts) =>
      list.reduce((n, t) => n + (t.statusCounts?.[status] ?? 0), 0);
    for (const status of ["draft", "awaiting_client", "awaiting_review", "closed"] as const) {
      expect(sum(Object.values(one.tabCounts ?? {}), status)).toBe(sum(three, status));
    }
    expect(sum(three, "draft") + sum(three, "awaiting_client")).toBeGreaterThan(0);
    // The sidebar badge: awaiting review across the three sub-tabs, from the one answer.
    expect(awaitingReviewCount(one)).toBe(sum(three, "awaiting_review"));
  });
});
