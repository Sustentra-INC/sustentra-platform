/* @vitest-environment jsdom */
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";

import type { EvidenceTree, TreeCounts } from "../api/evidenceTree";
import { EvidenceRequests } from "../components/EvidenceRequests";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import type { AskDraft } from "../requests/requestsStore";
import { EMPTY_LAYOUT, type RequestLayout, type RequestSources } from "../requests/requestTree";
import type { RequestThreads } from "../requests/threads";
import type { Ask } from "../types/requests";

const COUNTS: TreeCounts = { documents: 0, values: 0, accepted: 0, to_review: 0, issues: 0, pct_accepted: 0 };
const TREE: EvidenceTree = {
  blocks: {
    summary: [],
    unassigned: [],
    supporting: {
      unassigned: [],
      scopes: [
        {
          scope: "s1",
          label: "Scope 1",
          categories: [
            { category: "stationary", label: "Stationary combustion", counts: COUNTS, level2s: [{ level2: "natural-gas", label: "Natural gas", counts: COUNTS, lines: [] }] },
            { category: "mobile", label: "Mobile combustion", counts: COUNTS, level2s: [] },
          ],
        },
      ],
    },
  },
  facilities: [],
  lines: [],
  set_aside: [],
};
const SOURCES: RequestSources = { tree: TREE, methodologyGroups: [{ group: "exclusions", label: "Exclusions" }] };

/** Requests with its own asks, layout and threads, saving the way the demo store does. */
function setup(onSave?: (draft: AskDraft) => unknown) {
  const saved: AskDraft[] = [];
  const state: { layout: RequestLayout; threads: RequestThreads } = { layout: EMPTY_LAYOUT, threads: {} };
  function Page() {
    const [asks, setAsks] = useState<Ask[]>(seedAsks);
    const [layout, setLayout] = useState<RequestLayout>(EMPTY_LAYOUT);
    const [threads, setThreads] = useState<RequestThreads>({});
    return (
      <EvidenceRequests
        engagement={engagementConfig}
        asks={asks}
        coverage={{ rules: [] }}
        sources={SOURCES}
        layout={layout}
        onLayoutChange={(next) => {
          state.layout = next;
          setLayout(next);
        }}
        threads={threads}
        onThreadsChange={(next) => {
          state.threads = next;
          setThreads(next);
        }}
        onSaveAsk={(draft) => {
          saved.push(draft);
          if (onSave) return onSave(draft);
          const ask: Ask = {
            ...seedAsks[1],
            id: `ASK-NEW-${saved.length}`,
            type: draft.type,
            whatIsNeeded: draft.whatIsNeeded,
            source: { origin: draft.origin ?? "expected_item", documentId: null, itemLabel: draft.itemLabel, facilityName: null, period: null },
            raisedByName: draft.raisedByName,
            raisedByLogin: draft.raisedByLogin,
            raisedAt: new Date().toISOString(),
            history: [],
          };
          setAsks((cur) => [...cur, ask]);
          return ask;
        }}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onRaiseFollowUp={vi.fn()}
        onOpenSource={vi.fn()}
      />
    );
  }
  render(<Page />);
  return { saved, state };
}

const dialog = () => screen.getByRole("dialog", { name: "New request" });
const openNew = () => fireEvent.click(screen.getByRole("button", { name: "New request" }));
const category = () => within(dialog()).getByRole("button", { name: /^Category/ });
const pickCategory = (label: string) => {
  fireEvent.click(category());
  fireEvent.click(screen.getByRole("option", { name: label }));
};
const need = (text: string) => fireEvent.change(within(dialog()).getByRole("textbox", { name: "What is needed" }), { target: { value: text } });

describe("New request", () => {
  afterEach(() => vi.useRealTimers());

  it("has today's fields plus where it goes, with their defaults", () => {
    setup();
    openNew();
    const d = within(dialog());
    expect(dialog()).toHaveTextContent("Adds a request to the category you pick. Nothing is emailed from here.");
    expect(d.getByRole("radio", { name: "Supporting documents" })).toBeChecked();
    expect(category()).toHaveTextContent("Unassigned");
    expect(d.getByRole("textbox", { name: "What is needed" })).toHaveAttribute("placeholder", "e.g. Kent Cannery, Sep 2025: service period end date not found");
    expect(d.getByRole("button", { name: /^Request type/ })).toHaveTextContent("Clarify");
    expect(d.getByRole("button", { name: /^Raised by/ })).toHaveTextContent("M. Osei");
    expect(d.getByRole("button", { name: /Attach file/ })).toBeInTheDocument();
    expect(d.getByRole("button", { name: "Add request" })).toBeDisabled();
    fireEvent.click(category());
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Summary documents and workbook",
      "Unassigned",
      "Scope 1 › Stationary combustion",
      "Scope 1 › Stationary combustion › Natural gas",
      "Scope 1 › Stationary combustion › General",
      "Scope 1 › Mobile combustion",
      "Scope 1 › Mobile combustion › General",
    ]);
  });

  it("defaults to the folder last opened in the tree, and resets the category when the area changes", () => {
    setup();
    fireEvent.click(screen.getByRole("button", { name: "Mobile combustion" }));
    openNew();
    expect(category()).toHaveTextContent("Scope 1 › Mobile combustion");
    fireEvent.click(within(dialog()).getByRole("radio", { name: "Methodology review" }));
    expect(category()).toHaveTextContent("Unassigned");
    fireEvent.click(category());
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Unassigned", "Exclusions"]);
  });

  it("adds a not-yet-sent request to the chosen category, opens it and gives its title focus", async () => {
    vi.useFakeTimers();
    const { saved, state } = setup();
    openNew();
    pickCategory("Scope 1 › Stationary combustion › General");
    need("Kent Cannery, Oct 2025: the gas bill is missing");
    fireEvent.click(within(dialog()).getByRole("button", { name: "Add request" }));
    expect(saved[0]).toMatchObject({ origin: "expected_item", documentId: null, type: "clarify", whatIsNeeded: "Kent Cannery, Oct 2025: the gas bill is missing", raisedByLogin: "mosei" });
    expect(state.layout.moves).toEqual({ "ASK-NEW-1": "doc:general:s1:stationary" });
    expect(screen.queryByRole("dialog", { name: "New request" })).toBeNull();
    const title = screen.getByRole("button", { name: "Kent Cannery, Oct 2025: the gas bill is missing" });
    expect(title).toHaveAttribute("aria-expanded", "true");
    const row = title.closest("tr")!;
    expect(row.querySelector(".s1-req-state__label")).toHaveTextContent("Not yet sent");
    expect(row).toHaveTextContent("Stationary combustion › General");
    expect(screen.getAllByRole("tab")[0]).toHaveTextContent("Supporting documents3 open");
    await act(async () => vi.runAllTimers());
    expect(title).toHaveFocus();
  });

  it("puts the attachment on the request's first message, with no raised-on chip", () => {
    const { state } = setup();
    openNew();
    fireEvent.click(within(dialog()).getByRole("radio", { name: "Methodology review" }));
    pickCategory("Exclusions");
    need("Why are process emissions excluded?");
    const input = dialog().querySelector<HTMLInputElement>('input[type="file"]')!;
    fireEvent.change(input, { target: { files: [new File(["x"], "notes.docx")] } });
    expect(within(dialog()).getByRole("alert")).toHaveTextContent("notes.docx can't be attached.");
    fireEvent.change(input, { target: { files: [new File(["%PDF"], "kent_process_note.pdf", { type: "application/pdf" })] } });
    fireEvent.click(within(dialog()).getByRole("button", { name: "Add request" }));
    expect(state.layout.moves["ASK-NEW-1"]).toBe("mr:section:exclusions");
    expect(state.threads["ASK-NEW-1"].requestFiles?.map((f) => f.name)).toEqual(["kent_process_note.pdf"]);
    expect(screen.getAllByRole("tab")[1]).toHaveAttribute("aria-selected", "true");
    const first = within(screen.getByRole("region", { name: /^Thread:/ })).getAllByRole("listitem")[0];
    expect(within(first).getByRole("button", { name: "Download kent_process_note.pdf" })).toBeInTheDocument();
    expect(first).not.toHaveTextContent("Raised on this document");
    expect(first.closest("tr")!.previousElementSibling!.querySelector(".s1-reqtree-c-replies")).toHaveTextContent("1 · 1 file");
  });

  it("closes without saving on Cancel, Escape and the close button", () => {
    const { saved } = setup();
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
    openNew();
    need("Something");
    fireEvent.click(within(dialog()).getByRole("button", { name: "Add request" }));
    expect(await within(dialog()).findByRole("alert")).toHaveTextContent("The engagement is closed.");
    expect(within(dialog()).getByRole("textbox", { name: "What is needed" })).toHaveValue("Something");
  });
});
