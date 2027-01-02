/* @vitest-environment jsdom */
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";

import { EvidenceRequests } from "../components/EvidenceRequests";
import { setDemoRequests } from "../demo-backend/requestsTree";
import { setDemoReplies } from "../demo-backend/requestThreads";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import type { Ask } from "../types/requests";
import { demoTreeApi } from "./demoRequestTree";

/** PRO-196: the ··· menu by status, and the reply box's Add client response. */

const at = "2025-09-20T12:00:00Z";
const event = (kind: Ask["history"][number]["kind"]) => ({ kind, actorName: "M. Osei", actorLogin: "mosei", at });
const withState = (id: string, state: Ask["state"], kinds: Ask["history"][number]["kind"][]): Ask => ({
  ...seedAsks[1],
  id,
  state,
  whatIsNeeded: `${id} words`,
  source: { ...seedAsks[1].source, itemLabel: `${id}.pdf` },
  resolution: state === "resolved" ? { at, by: "M. Osei" } : null,
  history: kinds.map(event),
});

afterEach(() => {
  setDemoReplies(null);
  setDemoRequests([], {});
});

function page(asks: Ask[]) {
  render(
    <EvidenceRequests
      treeApi={demoTreeApi(() => ({ asks })).api}
      engagement={engagementConfig}
      asks={asks}
      coverage={{ rules: [] }}
      onSaveAsk={vi.fn()}
      onSend={vi.fn(() => 1)}
      onResolve={vi.fn()}
      onWithdraw={vi.fn()}
      onEdit={vi.fn()}
      onReopen={vi.fn()}
      onOpenSource={vi.fn()}
    />
  );
}

const menuOf = (id: string) => {
  fireEvent.click(screen.getByRole("button", { name: `Actions for ${id}.pdf` }));
  const items = within(screen.getByRole("menu")).getAllByRole("menuitem").map((m) => m.textContent);
  fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
  return items;
};
const row = (id: string) => document.querySelector(`[data-thread-for="${id}"]`)!.closest("tr") as HTMLElement;

describe("the five statuses", () => {
  const asks = [
    withState("draft", "not_yet_sent", ["raised"]),
    withState("sent", "requested", ["raised", "sent"]),
    withState("closed", "resolved", ["raised", "sent", "resolved"]),
    withState("gone", "withdrawn", ["raised", "withdrawn"]),
  ];

  it("offers Reopen only on Closed and Withdrawn", () => {
    page(asks);
    expect(menuOf("draft")).not.toContain("Reopen");
    expect(menuOf("sent")).not.toContain("Reopen");
    expect(menuOf("closed")).toContain("Reopen");
    expect(menuOf("gone")).toContain("Reopen");
  });

  it("labels each, dates each, and crosses out only Withdrawn", () => {
    page(asks);
    const label = (id: string) => row(id).querySelector(".s1-req-state__label")!.textContent;
    expect(["draft", "sent", "closed", "gone"].map(label)).toEqual(["Draft", "Sent", "Closed", "Withdrawn"]);
    expect(row("sent")).toHaveTextContent("Sent Sep 20, 2025");
    expect(row("sent")).toHaveTextContent(/Pending \d+ days?/);
    expect(row("closed")).toHaveTextContent("Closed Sep 20, 2025");
    expect(row("gone")).toHaveTextContent("Withdrawn Sep 20, 2025");
    expect(row("draft")).not.toHaveTextContent(/Pending|Sent Sep/);
    expect(row("gone")).toHaveClass("s1-req-row--withdrawn");
    expect(row("closed")).not.toHaveClass("s1-req-row--withdrawn");
  });

  it("offers Add client response on a request that is with the client, once there is something to add", () => {
    page(asks);
    fireEvent.click(row("sent").querySelector("[data-thread-for]")!);
    const thread = screen.getByRole("region", { name: "Thread: sent.pdf" });
    const add = within(thread).getByRole("button", { name: "Add client response" });
    expect(add).toBeDisabled();
    fireEvent.change(within(thread).getByRole("textbox", { name: "Reply" }), { target: { value: "Sent by post." } });
    expect(add).toBeEnabled();
  });
});
