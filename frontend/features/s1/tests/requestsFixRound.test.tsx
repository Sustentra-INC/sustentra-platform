/* @vitest-environment jsdom */
/** PRO-196 review round: sending a request again, and a request raised from a calculation line. */
import { describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";

import { EvidenceRequests } from "../components/EvidenceRequests";
import { lineTarget } from "../components/SupportingSchedule";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import { coverageRules } from "../fixtures/verification/coverageRules";
import type { Ask } from "../types/requests";
import { demoTreeApi } from "./demoRequestTree";

const SCAN = "scan_0417.pdf"; // seedAsks[0]: requested, request 1
const engagement = {
  ...engagementConfig,
  clientContacts: [
    { id: "c-dana", name: "Dana Made Up", email: "dana@example.test", company: "Made Up Co" },
    { id: "c-sam", name: "Sam Made Up", email: "sam@example.test", company: "Made Up Co" },
  ],
};
const again: Ask = {
  ...seedAsks[0],
  sentTo: [{ contactId: "c-sam", name: "Sam Made Up" }],
  sends: [
    { sentAt: "2026-11-02T10:00:00.000Z", subject: "First subject", body: "First text" },
    { sentAt: "2026-11-09T10:00:00.000Z", subject: "Second subject", body: "Second text" },
  ],
};

/** `rowSentTo`: names the server's row shows under Sent to, whatever the request itself kept. */
function draw(ask: Ask = again, { rowSentTo, contacts = engagement.clientContacts }: { rowSentTo?: string[]; contacts?: typeof engagement.clientContacts } = {}) {
  const onSend = vi.fn(() => 1);
  const api = demoTreeApi(() => ({ asks: [ask] })).api;
  const treeApi: typeof api = rowSentTo
    ? {
        ...api,
        load: async (tab) => {
          const tree = await api.load(tab);
          return JSON.parse(JSON.stringify(tree), (key, value) => (value && value.id === ask.id ? { ...value, sentTo: rowSentTo } : value));
        },
        loadNow: (tab) => JSON.parse(JSON.stringify(api.loadNow!(tab)), (key, value) => (value && value.id === ask.id ? { ...value, sentTo: rowSentTo } : value)),
      }
    : api;
  render(
    <EvidenceRequests
      treeApi={treeApi}
      engagement={{ ...engagement, clientContacts: contacts }}
      asks={[ask]}
      coverage={{ rules: coverageRules }}
      onOpenSource={vi.fn()}
      onSaveAsk={vi.fn()}
      onSend={onSend}
      onResolve={vi.fn()}
      onWithdraw={vi.fn()}
      onEdit={vi.fn()}
      onReopen={vi.fn()}
    />
  );
  return onSend;
}

describe("sending a request again", () => {
  it("pre-checks who it was last sent to and says what activity the page has seen", () => {
    const onSend = draw();
    fireEvent.click(screen.getByRole("button", { name: `Actions for ${SCAN}` }));
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Send to client" }));
    const panel = within(screen.getByRole("dialog", { name: "Send requests" }));
    expect(panel.getByRole("checkbox", { name: /Sam Made Up/ })).toBeChecked();
    expect(panel.getByRole("checkbox", { name: /Dana Made Up/ })).not.toBeChecked();
    fireEvent.click(panel.getByRole("button", { name: "Send" }));
    expect(onSend).toHaveBeenCalledWith(
      [again.id],
      expect.anything(),
      expect.objectContaining({ recipients: [{ contactId: "c-sam" }] }),
      { again: true, seenActivityAt: expect.any(String) }
    );
  });

  it("tells the server when nobody was ticked, so nobody tagged is emailed later", () => {
    const draft: Ask = { ...seedAsks[0], state: "not_yet_sent", sentTo: undefined, sends: undefined };
    const onSend = draw(draft);
    fireEvent.click(screen.getByRole("button", { name: `Actions for ${SCAN}` }));
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Send to client" }));
    const panel = within(screen.getByRole("dialog", { name: "Send requests" }));
    for (const box of panel.getAllByRole("checkbox", { name: /Made Up/ })) if ((box as HTMLInputElement).checked) fireEvent.click(box);
    fireEvent.click(panel.getByRole("button", { name: "Record as sent" }));
    expect(onSend).toHaveBeenCalledWith([draft.id], expect.anything(), undefined, { sentTo: [] });
  });

  it("names nobody in the reply box of a sent request that kept no recipients", () => {
    draw({ ...again, sentTo: undefined });
    fireEvent.click(document.querySelector(`[data-thread-for="${again.id}"]`)!);
    expect(screen.getByRole("region", { name: `Thread: ${SCAN}` })).not.toHaveTextContent("Reply to Dana");
    expect(screen.queryByLabelText("Reply to Dana")).toBeNull();
    expect(screen.queryByPlaceholderText(/Reply to Dana/)).toBeNull();
  });

  it("names in the reply box the people the row shows under Sent to", async () => {
    draw({ ...again, sentTo: undefined }, { rowSentTo: ["Sam Made Up"] });
    expect(await screen.findByRole("cell", { name: "Sam Made Up" })).toBeInTheDocument();
    fireEvent.click(document.querySelector(`[data-thread-for="${again.id}"]`)!);
    expect(within(screen.getByRole("region", { name: `Thread: ${SCAN}` })).getByRole("textbox", { name: "Reply" })).toHaveAttribute("placeholder", "Reply to Sam");
  });

  it("sends no list of who was ticked when there is nobody to tick", () => {
    const draft: Ask = { ...seedAsks[0], state: "not_yet_sent", sentTo: undefined, sends: undefined };
    const onSend = draw(draft, { contacts: [] });
    fireEvent.click(screen.getByRole("button", { name: `Actions for ${SCAN}` }));
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Send to client" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "Send requests" })).getByRole("button", { name: "Record as sent" }));
    expect(onSend).toHaveBeenCalledWith([draft.id], expect.anything());
  });

  it("shows every message sent, the first one too", () => {
    draw();
    fireEvent.click(document.querySelector(`[data-thread-for="${again.id}"]`)!);
    const thread = screen.getByRole("region", { name: `Thread: ${SCAN}` });
    expect(thread).toHaveTextContent("First subject");
    expect(thread).toHaveTextContent("First text");
    expect(thread).toHaveTextContent("Second text");
  });
});

describe("a request from a calculation line", () => {
  it("is filed under the node it is given", () => {
    const line = { key: "l1", label: "Made Up Plant", level2_label: "Natural gas", facility_id: null };
    expect(lineTarget(line, "2025", engagementConfig, "verification:stationary:natural-gas").category).toBe(
      "verification:stationary:natural-gas"
    );
  });
});

describe("deleting a category on Methodology review", () => {
  it("names the sub-tab its requests move to", async () => {
    const tree = demoTreeApi(() => ({ asks: [seedAsks[0]] }));
    tree.reset();
    await tree.api.createCategory("methodology", null, "Made up group");
    const made = (await tree.api.load("methodology")).nodes.find((n) => n.label === "Made up group")!;
    await tree.api.move(seedAsks[0].id, made.key);
    render(
      <EvidenceRequests treeApi={tree.api} engagement={engagement} asks={[seedAsks[0]]} coverage={{ rules: coverageRules }} onOpenSource={vi.fn()}
        onSaveAsk={vi.fn()} onSend={vi.fn(() => 1)} onResolve={vi.fn()}
        onWithdraw={vi.fn()} onEdit={vi.fn()} onReopen={vi.fn()} />
    );
    fireEvent.click(screen.getByRole("tab", { name: "Methodology review" }));
    fireEvent.click(await screen.findByRole("button", { name: "Actions for Made up group" }));
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Delete" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("Its request moves to Methodology review.");
    tree.reset();
  });
});
