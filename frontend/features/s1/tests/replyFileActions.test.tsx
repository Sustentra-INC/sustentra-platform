/* @vitest-environment jsdom */
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";

import { EvidenceRequests, type ReplyFileSave } from "../components/EvidenceRequests";
// The demo backend registers its routes from its index; load it before one of its modules.
import "../demo-backend";
import { buildTree } from "../demo-backend/evidenceTree";
import { setDemoAddedDocuments } from "../demo-backend/state";
import { engagementConfig } from "../fixtures/engagementConfig";
import { manufacturerEvidence } from "../fixtures/evidence/manufacturerEvidence";
import { seedAsks } from "../fixtures/requests/seedAsks";
import { REPLY_FILE_DOCUMENTS } from "../fixtures/requests/replyFileDocuments";
import { matchScore, replaceCandidates, saveTargets, suggestFolder, suggestReplacement } from "../requests/fileTargets";
import { requestTreeView } from "../api/requestTree";
import type { RequestThreads } from "../requests/threads";
import type { EvidenceItem } from "../types/evidence";
import { demoThreadApi, demoTreeApi, resetDemoReplies } from "./demoRequestTree";

const SEED_FILE = "modesto_electricity_aug_2025.pdf";
/** The request's node on the Requests tree, by its labels. */
const ELECTRIC = { path: ["Scope 2", "Purchased energy", "Electricity"] };

afterEach(() => {
  setDemoAddedDocuments([], []);
  resetDemoReplies();
});

describe("where a reply file can go (the demo's Supporting documents tree)", () => {
  const tree = buildTree(null);
  const targets = saveTargets(tree);

  it("lists every folder as a path, Summary first and Unassigned last", () => {
    expect(targets[0].path).toEqual(["Summary documents and workbook"]);
    expect(targets.at(-1)!.path).toEqual(["Unassigned supporting evidence"]);
    expect(targets.map((t) => t.path.join(" › "))).toContain("Scope 2 › Purchased energy › Electricity › Modesto Bottling");
  });

  it("suggests the request's category refined by the facility the file names, and says why", () => {
    const s = suggestFolder(targets, ELECTRIC, "Purchased energy › Electricity", seedAsks[0].whatIsNeeded, SEED_FILE)!;
    expect(s.target.path).toEqual(["Scope 2", "Purchased energy", "Electricity", "Modesto Bottling"]);
    expect(s.reason).toBe("The request sits under Purchased energy › Electricity. The file name points to Modesto Bottling, Aug 2025.");
    // Without a category, the facility still picks a folder.
    expect(suggestFolder(targets, { path: [] }, "", "", "kent_gas_oct_2025.pdf")!.reason).toBe(
      "The request has no category yet. The file name points to Kent Cannery, Oct 2025."
    );
  });

  it("suggests the document the request was raised on, else the closest by facility, period and kind", () => {
    const candidates = replaceCandidates(tree);
    const raised = suggestReplacement(candidates, "DOC-BLOCKED", SEED_FILE)!;
    expect(raised.doc.fileName).toBe("scan_0417.pdf");
    expect(raised.reason).toBe("This request was raised on scan_0417.pdf, and both files cover the same facility.");
    const closest = suggestReplacement(candidates, null, SEED_FILE)!;
    expect(closest.doc.fileName).toBe("modesto_electric_aug_2025.pdf");
    expect(closest.reason).toBe("modesto_electric_aug_2025.pdf is the closest match: both files cover the same facility and period.");
    expect(matchScore(closest.doc, SEED_FILE)).toBe(5);
  });
});

describe("the demo adds a saved file as a document", () => {
  const item = (over: Partial<EvidenceItem>): EvidenceItem => ({ ...manufacturerEvidence[0], relationships: [], ...over }) as EvidenceItem;

  it("files the seeded file with its values in the chosen folder, and sets the replaced one aside", () => {
    const fixture = REPLY_FILE_DOCUMENTS[SEED_FILE];
    const target = saveTargets(buildTree(null)).find((t) => t.path.join(" › ") === "Scope 2 › Purchased energy › Electricity › Modesto Bottling")!;
    const doc = item({
      documentId: "DOC-REQ-1",
      filename: SEED_FILE,
      ...fixture.item,
      fromRequestId: "ASK-SEED-1",
      requestPlacement: target.key,
      relationships: [{ kind: "supersedes", otherDocumentId: "DOC-BLOCKED" }],
    });
    setDemoAddedDocuments([doc], fixture.values("DOC-REQ-1", SEED_FILE));
    const tree = buildTree(null);
    const line = tree.blocks.supporting.scopes.flatMap((s) => s.categories).flatMap((c) => c.level2s).flatMap((l) => l.lines).find((l) => l.line.key === target.key)!;
    expect(line.documents.find((d) => d.document_id === "DOC-REQ-1")).toMatchObject({ file_name: SEED_FILE, values: 2, accepted: 0 });
    // Counted as cards, like "2 values to accept" and Accept all: the kWh feeding both Scope 2 figures is one.
    expect(tree.set_aside.find((d) => d.document_id === "DOC-BLOCKED")?.reason).toBe(`Superseded by ${SEED_FILE}.`);
  });
});

describe("a request whose document was replaced follows its answer", () => {
  it("sits on the node of the document that replaced it (the demo backend's tree)", async () => {
    const fixture = REPLY_FILE_DOCUMENTS[SEED_FILE];
    const target = saveTargets(buildTree(null)).find((t) => t.path.join(" › ") === "Scope 1 › Stationary combustion › Natural gas › Kent Cannery")!;
    setDemoAddedDocuments(
      [
        {
          ...manufacturerEvidence[0],
          documentId: "DOC-REQ-1",
          filename: SEED_FILE,
          ...fixture.item,
          fromRequestId: "ASK-SEED-1",
          requestPlacement: target.key,
          relationships: [{ kind: "supersedes", otherDocumentId: "DOC-BLOCKED" }],
        } as EvidenceItem,
      ],
      fixture.values("DOC-REQ-1", SEED_FILE)
    );
    const threads = { "ASK-SEED-1": { messages: [], answer: { fileName: SEED_FILE, documentId: "DOC-REQ-1" } } };
    const docs = await demoTreeApi(() => ({ asks: [seedAsks[0]], threads })).api.load("documents");
    expect(requestTreeView({ documents: docs }).placement.get("ASK-SEED-1")).toBe("stationary:natural-gas");
    setDemoAddedDocuments([], []);
  });
});

/** Requests on the demo tree, with the seeded client reply. */
function setup(answer: { documentId: string; filed: boolean } = { documentId: "DOC-REQ-1", filed: true }, threads: RequestThreads = {}) {
  const saves: ReplyFileSave[] = [];
  const onResolve = vi.fn();
  const sources = { tree: buildTree(null) };
  function Page() {
    const [t, setT] = useState<RequestThreads>(threads);
    return (
      <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks: seedAsks, threads: t })).api}
        threadApi={demoThreadApi().api}
        allowInternalNotes
        engagement={engagementConfig}
        asks={seedAsks}
        coverage={{ rules: [] }}
        sources={sources}
        threads={t}
        onThreadsChange={setT}
        onSaveReplyFile={(save) => {
          saves.push(save);
          return answer;
        }}
        onSaveAsk={vi.fn()}
        onSend={vi.fn(() => 1)}
        onResolve={onResolve}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onRaiseFollowUp={vi.fn()}
        onOpenSource={vi.fn()}
      />
    );
  }
  render(<Page />);
  fireEvent.click(document.querySelector('[data-thread-for="ASK-SEED-1"]')!);
  return { saves, onResolve };
}

const thread = () => screen.getByRole("region", { name: /^Thread: scan_0417/ });
const fileRow = (name: string) => within(thread()).getByRole("button", { name: `Download ${name}` }).closest(".s1-reqthread__file") as HTMLElement;
const popover = (name: string) => screen.getByRole("dialog", { name });

describe("reply file actions", () => {
  it("offers Preview, Download, Save to and Replace on a reply file, and not on the raised-on chip or a note's file", () => {
    setup(undefined, {
      "ASK-SEED-1": {
        messages: [
          {
            id: "note",
            author: { name: "M. Osei", initials: "MO", role: "team", title: "Engagement Manager" },
            at: "2025-09-17T10:00:00Z",
            text: "Our notes",
            internal: true,
            files: [{ id: "F-NOTE", name: "working_notes.pdf", type: "application/pdf", size: 1000, url: null }],
          },
        ],
      },
    });
    expect(within(fileRow(SEED_FILE)).getAllByRole("button").map((b) => b.textContent?.trim())).toEqual(["Preview", "Download", "Save to…", "Replace…"]);
    expect(within(fileRow("working_notes.pdf")).getAllByRole("button").map((b) => b.textContent?.trim())).toEqual(["Download"]);
    expect(within(thread().querySelector(".s1-reqthread__raised") as HTMLElement).getAllByRole("button")).toHaveLength(1);
  });

  it("saves to the suggested folder: the row and the thread say where, and closing records the answer", () => {
    const { saves, onResolve } = setup();
    fireEvent.click(within(fileRow(SEED_FILE)).getByRole("button", { name: `Save ${SEED_FILE} to Supporting documents` }));
    const pop = popover("Save to Supporting documents");
    expect(pop).toHaveTextContent(`${SEED_FILE} will be added as a new document.`);
    expect(pop).toHaveTextContent("Values in this file wait for acceptance on Supporting documents.");
    const suggested = within(pop).getAllByRole("radio")[0];
    expect(suggested).toHaveAttribute("aria-checked", "true");
    expect(suggested).toHaveTextContent("Suggested folderScope 2 › Purchased energy › Electricity › Modesto Bottling");
    fireEvent.click(within(pop).getByRole("button", { name: "Save" }));
    expect(saves[0]).toMatchObject({ askId: "ASK-SEED-1", target: expect.stringContaining("electricity"), replaces: null });
    expect(fileRow(SEED_FILE)).toHaveTextContent("Saved to Scope 2 › Purchased energy › Electricity › Modesto Bottling");
    expect(within(fileRow(SEED_FILE)).getByRole("button", { name: /^Save / })).toBeDisabled();
    expect(within(fileRow(SEED_FILE)).getByRole("button", { name: /^Replace / })).toBeDisabled();
    expect(thread()).toHaveTextContent(`${SEED_FILE} saved to Scope 2 › Purchased energy › Electricity › Modesto Bottling by M. Osei`);
    // Saving leaves the status alone; closing is a person's choice.
    expect(document.querySelector('[data-thread-for="ASK-SEED-1"]')!.closest("tr")!.querySelector(".s1-req-state__label")).toHaveTextContent("Awaiting your review");
    // Close request: one dialog, "What answered it" filled with the saved file.
    fireEvent.click(within(thread()).getByRole("button", { name: "Close request" }));
    const close = screen.getByRole("dialog", { name: "Close request" });
    expect(within(close).getByRole("textbox", { name: /What answered it/ })).toHaveValue(SEED_FILE);
    fireEvent.click(within(close).getByRole("button", { name: "Close request" }));
    expect(onResolve).toHaveBeenCalledWith("ASK-SEED-1", { link: SEED_FILE, note: null });
  });

  it("replaces the document the request was raised on, set aside as superseded", () => {
    const { saves } = setup();
    fireEvent.click(within(fileRow(SEED_FILE)).getByRole("button", { name: `Replace a document with ${SEED_FILE}` }));
    const pop = popover("Replace an existing document");
    expect(within(pop).getAllByRole("radio")[0]).toHaveTextContent("scan_0417.pdf");
    expect(pop).toHaveTextContent("scan_0417.pdf stays on record as a superseded version.");
    fireEvent.click(within(pop).getByRole("button", { name: "Replace" }));
    expect(saves[0]).toMatchObject({ replaces: { documentId: "DOC-BLOCKED", fileName: "scan_0417.pdf" } });
    expect(fileRow(SEED_FILE)).toHaveTextContent("Replaced scan_0417.pdf");
    expect(thread()).toHaveTextContent(`${SEED_FILE} replaced scan_0417.pdf by M. Osei`);
  });

  it("says a live upload is filed once it's read, not where it was saved", () => {
    setup({ documentId: "DOC-LIVE", filed: false });
    fireEvent.click(within(fileRow(SEED_FILE)).getByRole("button", { name: /^Save / }));
    fireEvent.click(within(popover("Save to Supporting documents")).getByRole("button", { name: "Save" }));
    expect(fileRow(SEED_FILE)).toHaveTextContent("Uploaded. It'll be filed once it's read.");
    expect(fileRow(SEED_FILE)).not.toHaveTextContent("Saved to");
  });

  it("closes a popover on Escape without saving", () => {
    const { saves } = setup();
    fireEvent.click(within(fileRow(SEED_FILE)).getByRole("button", { name: /^Save / }));
    fireEvent.keyDown(popover("Save to Supporting documents"), { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Save to Supporting documents" })).toBeNull();
    expect(saves).toHaveLength(0);
  });

  it("previews a file in a side panel, says who sent it, and gives focus back on Escape", async () => {
    setup();
    const preview = within(fileRow(SEED_FILE)).getByRole("button", { name: `Preview ${SEED_FILE}` });
    fireEvent.click(preview);
    const panel = screen.getByRole("dialog", { name: `Preview ${SEED_FILE}` });
    expect(panel).toHaveTextContent("From Dana Whitfield");
    expect(panel).toHaveTextContent("Not saved to Supporting documents yet");
    expect(fileRow(SEED_FILE)).toHaveClass("is-selected");
    fireEvent.keyDown(panel, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: `Preview ${SEED_FILE}` })).toBeNull();
    await act(async () => new Promise<void>((r) => requestAnimationFrame(() => r())));
    expect(preview).toHaveFocus();
  });
});
