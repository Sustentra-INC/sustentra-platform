/* @vitest-environment jsdom */
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { EvidenceRequests } from "../components/EvidenceRequests";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import type { AskDraft, AttachedFiles } from "../requests/requestsStore";
import type { RequestThreads } from "../requests/threads";
import type { Ask } from "../types/requests";
import { demoTreeApi } from "./demoRequestTree";

/** Each change re-reads the three sub-tabs through the demo backend's latency. */
const SOON = { timeout: 5000 };

beforeEach(() => demoTreeApi(() => ({ asks: [] })).reset());

/** Requests over the demo backend's tree, with its own asks and threads, saving the way the demo store does. */
function setup(onSave?: (draft: AskDraft, attached?: AttachedFiles) => unknown) {
  const saved: AskDraft[] = [];
  const attachments: (AttachedFiles | undefined)[] = [];
  const state: { threads: RequestThreads; asks: Ask[] } = { threads: {}, asks: seedAsks };
  const tree = demoTreeApi(() => ({ asks: state.asks, threads: state.threads }));
  function Page() {
    const [asks, setAsks] = useState<Ask[]>(seedAsks);
    const [threads, setThreads] = useState<RequestThreads>({});
    state.asks = asks;
    state.threads = threads;
    return (
      <EvidenceRequests
        treeApi={tree.api}
        engagement={engagementConfig}
        asks={asks}
        coverage={{ rules: [] }}
        threads={threads}
        onThreadsChange={(next) => {
          state.threads = next;
          setThreads(next);
        }}
        onSaveAsk={(draft, attached) => {
          saved.push(draft);
          attachments.push(attached);
          if (onSave) return onSave(draft, attached);
          const ask: Ask = {
            ...seedAsks[1],
            id: `ASK-NEW-${saved.length}`,
            type: draft.type,
            whatIsNeeded: draft.whatIsNeeded,
            source: { origin: draft.origin ?? "requests_tab", documentId: null, itemLabel: draft.itemLabel, facilityName: null, period: null },
            category: draft.category ?? null,
            raisedByName: draft.raisedByName,
            raisedByLogin: draft.raisedByLogin,
            raisedAt: new Date().toISOString(),
            state: "not_yet_sent",
            requestNumber: null,
            history: [],
          };
          setAsks((cur) => [...cur, ask]);
          return ask;
        }}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onReopen={vi.fn()}
        onOpenSource={vi.fn()}
      />
    );
  }
  render(<Page />);
  return { saved, attachments, state };
}

const loaded = () => waitFor(() => expect(document.querySelectorAll("tr.s1-req-row").length).toBeGreaterThan(0), SOON);
const dialog = () => screen.getByRole("dialog", { name: "New request" });
const openNew = () => fireEvent.click(screen.getByRole("button", { name: "New request" }));
const category = () => within(dialog()).getByRole("button", { name: /^Category/ });
const pickCategory = (label: string) => {
  fireEvent.click(category());
  fireEvent.click(screen.getByRole("option", { name: label }));
};
const need = (text: string) => fireEvent.change(within(dialog()).getByRole("textbox", { name: "What is needed" }), { target: { value: text } });

describe("New request", () => {
  it("has today's fields plus where it goes; its categories are the server's nodes, none locked", async () => {
    setup();
    await loaded();
    openNew();
    const d = within(dialog());
    expect(d.getByRole("radio", { name: "Supporting documents" })).toBeChecked();
    expect(category()).toHaveTextContent("Unassigned supporting evidence");
    expect(d.getByRole("button", { name: /^Request type/ })).toHaveTextContent("Clarify");
    expect(d.getByRole("button", { name: "Add request" })).toBeDisabled();
    fireEvent.click(category());
    const options = screen.getAllByRole("option").map((o) => o.textContent);
    expect(options.slice(0, 4)).toEqual([
      "Summary documents and workbook",
      "Scope 1 › Stationary combustion",
      "Scope 1 › Stationary combustion › Natural gas",
      "Scope 1 › Stationary combustion › Propane",
    ]);
    // The unidentified documents come last, as on the Supporting documents tab.
    expect(options.at(-1)).toBe("Unassigned documents");
    expect(options.some((o) => o?.includes("Process emissions"))).toBe(false);
  });

  it("defaults to the folder last opened in the tree, and resets the category when the area changes", async () => {
    setup();
    await loaded();
    fireEvent.click(screen.getByRole("button", { name: "Mobile combustion" }));
    openNew();
    expect(category()).toHaveTextContent("Scope 1 › Mobile combustion");
    fireEvent.click(within(dialog()).getByRole("radio", { name: "Methodology review" }));
    await waitFor(() => expect(category()).not.toHaveTextContent("Unassigned"), SOON);
  });

  it("adds a not-yet-sent request with the picked node's key, and the tree lists it there", async () => {
    const { saved } = setup();
    await loaded();
    openNew();
    pickCategory("Scope 1 › Stationary combustion › Unassigned");
    need("Kent Cannery, Oct 2025: the gas bill is missing");
    fireEvent.click(within(dialog()).getByRole("button", { name: "Add request" }));
    expect(saved[0]).toMatchObject({
      origin: "requests_tab",
      itemLabel: "Kent Cannery, Oct 2025: the gas bill is missing",
      category: "stationary:general",
      documentId: null,
      type: "clarify",
    });
    expect(screen.queryByRole("dialog", { name: "New request" })).toBeNull();
    const title = await screen.findByRole("button", { name: "Kent Cannery, Oct 2025: the gas bill is missing" }, SOON);
    const row = title.closest("tr")!;
    expect(row.querySelector(".s1-req-state__label")).toHaveTextContent("Draft");
      });

  it("sends the attachment with the request (DA-2), in live and the demo alike; the page keeps no copy of it", async () => {
    const { attachments, state } = setup();
    await loaded();
    openNew();
    fireEvent.click(within(dialog()).getByRole("radio", { name: "Methodology review" }));
    await waitFor(() => expect(category()).not.toHaveTextContent("Unassigned"), SOON);
    need("Why are process emissions excluded?");
    expect(dialog()).toHaveTextContent("Attachment (optional)");
    const input = dialog().querySelector<HTMLInputElement>('input[type="file"]')!;
    fireEvent.change(input, { target: { files: [new File(["%PDF"], "kent_process_note.pdf", { type: "application/pdf" })] } });
    fireEvent.click(within(dialog()).getByRole("button", { name: "Add request" }));
    expect(attachments[0]?.files.map((f) => f.name)).toEqual(["kent_process_note.pdf"]);
    expect(attachments[0]?.idempotencyKey).toMatch(/^[A-Za-z0-9._:-]{1,128}$/);
    await waitFor(() => expect(screen.getAllByRole("tab")[1]).toHaveAttribute("aria-selected", "true"), SOON);
    expect(state.threads["ASK-NEW-1"]).toBeUndefined();
  });

  it("creates with no file as before: nothing attached, no key", async () => {
    const { attachments } = setup();
    await loaded();
    openNew();
    need("Kent Cannery, Oct 2025: the gas bill is missing");
    fireEvent.click(within(dialog()).getByRole("button", { name: "Add request" }));
    expect(attachments).toEqual([undefined]);
  });

  it("closes without saving on Cancel, Escape and the close button", async () => {
    const { saved } = setup();
    await loaded();
    for (const close of [
      () => fireEvent.click(within(dialog()).getByRole("button", { name: "Cancel" })),
      () => fireEvent.keyDown(window, { key: "Escape" }),
      () => fireEvent.click(within(dialog()).getByRole("button", { name: "Close" })),
    ]) {
      openNew();
      need("Not this one");
      close();
      expect(screen.queryByRole("dialog", { name: "New request" })).toBeNull();
    }
    expect(saved).toHaveLength(0);
  });

  it("stays open with the reason and the text when the save fails", async () => {
    setup(() => Promise.reject(new Error("The engagement is closed.")));
    await loaded();
    openNew();
    need("Something");
    fireEvent.click(within(dialog()).getByRole("button", { name: "Add request" }));
    expect(await within(dialog()).findByRole("alert")).toHaveTextContent("The engagement is closed.");
    expect(within(dialog()).getByRole("textbox", { name: "What is needed" })).toHaveValue("Something");
  });
});
