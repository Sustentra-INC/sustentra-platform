/* @vitest-environment jsdom */
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { ApiError } from "../../../lib/api";
import { EvidenceRequests, type ReplyFileFiled, type RequestThreadApi } from "../components/EvidenceRequests";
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
    expect(line.documents.find((d) => d.document_id === "DOC-REQ-1")).toMatchObject({ file_name: SEED_FILE, values: 3, accepted: 0 });
    // Counted as values, as the server counts them: the kWh feeding both Scope 2 figures is two values on one card.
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

/** Requests on the demo tree, with the seeded client reply; Save to and Replace go to the demo backend's routes. */
function setup(threads: RequestThreads = {}, adjust?: (api: RequestThreadApi) => RequestThreadApi) {
  const filed: ReplyFileFiled[] = [];
  const onResolve = vi.fn();
  const base = demoThreadApi();
  const thread = { ...base, api: adjust ? adjust(base.api) : base.api };
  function Page() {
    const [t, setT] = useState<RequestThreads>(threads);
    return (
      <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks: seedAsks, threads: t })).api}
        threadApi={thread.api}
        engagement={engagementConfig}
        asks={seedAsks}
        coverage={{ rules: [] }}
        threads={t}
        onThreadsChange={setT}
        onReplyFileFiled={(f) => {
          filed.push(f);
        }}
        onSaveAsk={vi.fn()}
        onSend={vi.fn(() => 1)}
        onResolve={onResolve}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onReopen={vi.fn()}
        onOpenSource={vi.fn()}
      />
    );
  }
  render(<Page />);
  fireEvent.click(document.querySelector('[data-thread-for="ASK-SEED-1"]')!);
  return { filed, calls: thread.filed, onResolve };
}

const SOON = { timeout: 5000 };
const thread = () => screen.getByRole("region", { name: /^Thread: scan_0417/ });
const fileRow = (name: string) => within(thread()).getByRole("button", { name: `Download ${name}` }).closest(".s1-reqthread__file") as HTMLElement;
const popover = (name: string) => screen.getByRole("dialog", { name });
/** A popover once the suggestions have loaded (its first choice is the suggestion). */
const loadedPopover = async (name: string) => {
  await waitFor(() => expect(within(popover(name)).getAllByRole("radio").length).toBeGreaterThan(0), SOON);
  return popover(name);
};
const openSave = async () => {
  fireEvent.click(within(fileRow(SEED_FILE)).getByRole("button", { name: `Save ${SEED_FILE} to Supporting documents` }));
  return loadedPopover("Save to Supporting documents");
};

describe("reply file actions", () => {
  it("offers Preview, Download, Save to and Replace on a reply file, and not on the raised-on chip", () => {
    setup();
    expect(within(fileRow(SEED_FILE)).getAllByRole("button").map((b) => b.textContent?.trim())).toEqual(["Preview", "Download", "Save to…", "Replace…"]);
    expect(within(thread().querySelector(".s1-reqthread__raised") as HTMLElement).getAllByRole("button")).toHaveLength(1);
  });

  it("saves to the server's suggested folder: the row says where, the server adds the thread's line, closing asks what answered it", async () => {
    const { filed, calls, onResolve } = setup();
    const pop = await openSave();
    expect(pop).toHaveTextContent(`${SEED_FILE} will be added as a new document.`);
    expect(pop).toHaveTextContent("Values in this file wait for acceptance on Supporting documents.");
    const suggested = within(pop).getAllByRole("radio")[0];
    expect(suggested).toHaveAttribute("aria-checked", "true");
    // Rule-based in the demo (ai_used false): plain "Suggested folder", no AI label.
    expect(suggested).toHaveTextContent("Suggested folderScope 2 › Purchased energy › Electricity › Modesto Bottling");
    expect(pop).not.toHaveTextContent("Sustentra's AI");
    // No new folder except under Summary documents and workbook.
    expect(within(pop).queryByRole("button", { name: "New folder here" })).toBeNull();
    fireEvent.click(within(pop).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(fileRow(SEED_FILE)).toHaveTextContent("Saved to Scope 2 › Purchased energy › Electricity › Modesto Bottling"), SOON);
    expect(calls[0]).toMatchObject({ path: expect.stringMatching(/\/files\/[^/]+\/save$/), body: { folder_key: expect.stringContaining("electricity"), new_folder_label: null } });
    expect(filed[0]).toMatchObject({ askId: "ASK-SEED-1", answer: { action: "saved", already_saved: false } });
    expect(within(fileRow(SEED_FILE)).getByRole("button", { name: /^Save / })).toBeDisabled();
    expect(within(fileRow(SEED_FILE)).getByRole("button", { name: /^Replace / })).toBeDisabled();
    // The thread's line is the server's, once.
    await waitFor(() => expect(thread()).toHaveTextContent("Saved to Scope 2 › Purchased energy › Electricity › Modesto Bottling by M. Osei"), SOON);
    expect(thread().textContent!.match(/by M\. Osei/g)).toHaveLength(1);
    // Saving leaves the status alone; closing is a person's choice.
    expect(document.querySelector('[data-thread-for="ASK-SEED-1"]')!.closest("tr")!.querySelector(".s1-req-state__label")).toHaveTextContent("Response received");
    // The Close request dialog offers the saved file as what answered it.
    fireEvent.click(within(thread()).getByRole("button", { name: "Close request" }));
    const dialog = screen.getByRole("dialog", { name: "Close request" });
    const link = (within(dialog).getByLabelText(/What answered it/) as HTMLInputElement).value;
    fireEvent.click(within(dialog).getByRole("button", { name: "Close request" }));
    await waitFor(() => expect(onResolve).toHaveBeenCalledWith("ASK-SEED-1", { link: link || null, note: null }), SOON);
  }, 20000);

  it("makes a new folder only under Summary documents and workbook, and sends its name", async () => {
    const { calls } = setup();
    const pop = await openSave();
    fireEvent.click(within(pop).getByRole("radio", { name: "Summary documents and workbook" }));
    fireEvent.click(within(pop).getByRole("button", { name: "New folder here" }));
    expect(within(pop).getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.change(within(pop).getByRole("textbox", { name: "New folder name" }), { target: { value: "Client letters" } });
    fireEvent.click(within(pop).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(fileRow(SEED_FILE)).toHaveTextContent("Saved to Summary documents and workbook › Client letters"), SOON);
    expect(calls[0].body).toEqual({ folder_key: "block:summary", new_folder_label: "Client letters" });
  }, 20000);

  it("replaces the document the request was raised on: the row says what was set aside", async () => {
    const { calls } = setup();
    fireEvent.click(within(fileRow(SEED_FILE)).getByRole("button", { name: `Replace a document with ${SEED_FILE}` }));
    const pop = await loadedPopover("Replace an existing document");
    expect(within(pop).getAllByRole("radio")[0]).toHaveTextContent("Suggested documentPDFscan_0417.pdfElectricity › Modesto Bottling");
    expect(pop).toHaveTextContent("scan_0417.pdf stays on record as a superseded version.");
    fireEvent.click(within(pop).getByRole("button", { name: "Replace" }));
    await waitFor(() => expect(fileRow(SEED_FILE)).toHaveTextContent(/^.*Replaced scan_0417\.pdf/), SOON);
    expect(calls[0].body).toEqual({ document_id: "DOC-BLOCKED" });
    await waitFor(() => expect(thread()).toHaveTextContent("Replaced scan_0417.pdf by M. Osei"), SOON);
  }, 20000);

  it("says a file already placed elsewhere can't be saved again (409 already_placed)", async () => {
    setup();
    const askId = "ASK-SEED-1";
    const seeded = (await demoThreadApi().api.load(askId)).replies.find((r) => r.files.some((f) => f.name === SEED_FILE))!;
    const f = seeded.files.find((x) => x.name === SEED_FILE)!;
    const pop = await openSave();
    // Placed in another way meanwhile (another tab, another person).
    await demoThreadApi().api.replace(askId, seeded.id, f.id, "DOC-BLOCKED");
    fireEvent.click(within(pop).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/already/i), SOON);
  }, 20000);

  it("says Sustentra's AI is still reading, asks again, then labels its suggestion as AI work", async () => {
    let asked = 0;
    setup({}, (api) => ({
      ...api,
      suggestions: async (...args) => {
        asked += 1;
        const answer = await api.suggestions(...args);
        return asked === 1 ? { ...answer, ai_pending: true } : { ...answer, ai_used: true, folder: answer.folder && { ...answer.folder, reason: "Sustentra's AI read the file as a Modesto electricity bill." } };
      },
    }));
    const pop = await openSave();
    expect(pop).toHaveTextContent("Sustentra’s AI is still reading this file. The suggestion will appear in a moment.");
    expect(within(pop).getAllByRole("radio")[0]).toHaveTextContent(/^Suggested folder/);
    await waitFor(() => expect(within(pop).getAllByRole("radio")[0]).toHaveTextContent(/^Suggested by Sustentra’s AI/), SOON);
    expect(pop).not.toHaveTextContent("still reading");
    expect(asked).toBe(2);
  }, 20000);

  it("closes a popover on Escape without saving", async () => {
    const { calls } = setup();
    const pop = await openSave();
    fireEvent.keyDown(pop, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Save to Supporting documents" })).toBeNull();
    expect(calls).toHaveLength(0);
  });

  it("previews a file in a side panel with the server's page count, and gives focus back on Escape", async () => {
    setup();
    const preview = within(fileRow(SEED_FILE)).getByRole("button", { name: `Preview ${SEED_FILE}` });
    fireEvent.click(preview);
    const panel = screen.getByRole("dialog", { name: `Preview ${SEED_FILE}` });
    expect(panel).toHaveTextContent("From Dana Whitfield");
    expect(panel).toHaveTextContent("· 2 pages");
    expect(panel).toHaveTextContent("Not saved to Supporting documents yet");
    expect(fileRow(SEED_FILE)).toHaveClass("is-selected");
    fireEvent.keyDown(panel, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: `Preview ${SEED_FILE}` })).toBeNull();
    await act(async () => new Promise<void>((r) => requestAnimationFrame(() => r())));
    expect(preview).toHaveFocus();
  });

  it("shows a CSV, Excel, Word or email file as its content when the file has no preview (B-5)", async () => {
    let asked: string[] = [];
    setup({}, (api) => ({
      ...api,
      preview: () => Promise.reject(new ApiError(415, "preview_not_available", { detail: "preview_not_available" }, null)),
      content: async (...args) => {
        asked = args;
        return { kind: "sheets", sheets: [{ name: "Jan", columns: 2, rows: [{ number: 1, cells: ["Litres", "120"] }] }], truncated: false };
      },
    }));
    fireEvent.click(within(fileRow(SEED_FILE)).getByRole("button", { name: `Preview ${SEED_FILE}` }));
    const panel = screen.getByRole("dialog", { name: `Preview ${SEED_FILE}` });
    await waitFor(() => expect(within(panel).getByText("Litres")).toBeInTheDocument(), SOON);
    expect(within(panel).getByText("120")).toBeInTheDocument();
    expect(asked[0]).toBe("ASK-SEED-1");
    expect(within(panel).queryByText(/Preview isn.t available/)).toBeNull();
  });

  it("says the preview could not be loaded when the content cannot be read", async () => {
    setup({}, (api) => ({
      ...api,
      preview: () => Promise.reject(new ApiError(415, "preview_not_available", { detail: "preview_not_available" }, null)),
      content: () => Promise.reject(new ApiError(422, "unreadable", { detail: "unreadable" }, null)),
    }));
    fireEvent.click(within(fileRow(SEED_FILE)).getByRole("button", { name: `Preview ${SEED_FILE}` }));
    const panel = screen.getByRole("dialog", { name: `Preview ${SEED_FILE}` });
    await waitFor(() => expect(within(panel).getByRole("alert")).toHaveTextContent("The preview couldn’t be loaded."), SOON);
  });
});

describe("a file already placed, as the server says it", () => {
  const rows = () => within(thread()).getAllByRole("button", { name: `Download ${SEED_FILE}` }).map((b) => b.closest(".s1-reqthread__file") as HTMLElement);
  const button = (row: HTMLElement, verb: "Save" | "Replace") => within(row).getByRole("button", { name: new RegExp(`^${verb} `) });

  it("stays off after a reload, in the thread and the preview, and only for the placed one of two files with one name", async () => {
    const { api } = demoThreadApi();
    const askId = "ASK-SEED-1";
    const seeded = (await api.load(askId)).replies.find((r) => r.files.some((f) => f.name === SEED_FILE))!;
    const first = seeded.files.find((f) => f.name === SEED_FILE)!;
    await api.reply(askId, "Again.", [new File(["%PDF-1.4 other"], SEED_FILE, { type: "application/pdf" })], "same-name");
    // Placed by someone else: the page has nothing of its own about it.
    await api.replace(askId, seeded.id, first.id, "DOC-BLOCKED");
    setup();
    await waitFor(() => expect(rows()).toHaveLength(2), SOON);
    const [placed, other] = rows();
    await waitFor(() => expect(button(placed, "Save")).toBeDisabled(), SOON);
    expect(button(placed, "Replace")).toBeDisabled();
    expect(placed).toHaveTextContent("Replaced scan_0417.pdf");
    await waitFor(() => expect(button(other, "Save")).toBeEnabled(), SOON);
    expect(button(other, "Replace")).toBeEnabled();
    expect(other).not.toHaveTextContent("Replaced");
    // The thread's own line is there once.
    expect(thread().textContent!.match(/Replaced scan_0417\.pdf by /g)).toHaveLength(1);

    fireEvent.click(within(placed).getByRole("button", { name: `Preview ${SEED_FILE}` }));
    const panel = screen.getByRole("dialog", { name: `Preview ${SEED_FILE}` });
    expect(panel).toHaveTextContent("Replaced scan_0417.pdf");
    expect(panel).not.toHaveTextContent("Not saved to Supporting documents yet");
    expect(within(panel).getByRole("button", { name: /Save to…/ })).toBeDisabled();
    expect(within(panel).getByRole("button", { name: /Replace…/ })).toBeDisabled();
  }, 20000);
});

describe("a refused Save to or Replace", () => {
  const refusing = (code: string) => (api: RequestThreadApi): RequestThreadApi => ({
    ...api,
    save: () => Promise.reject(new ApiError(409, code, { detail: code }, null)),
    replace: () => Promise.reject(new ApiError(409, code, { detail: code }, null)),
  });

  it("says why inside the Save to window only, until something else is picked or it is closed", async () => {
    setup({}, refusing("folder_exists"));
    let pop = await openSave();
    const refuse = async () => {
      fireEvent.click(within(pop).getByRole("button", { name: "Save" }));
      await waitFor(() => expect(within(pop).getByRole("alert")).toBeInTheDocument(), SOON);
      // One alert on the page: the window's, not the top banner's too.
      expect(screen.getAllByRole("alert")).toHaveLength(1);
    };
    await refuse();
    fireEvent.click(within(pop).getByRole("radio", { name: "Summary documents and workbook" }));
    expect(screen.queryByRole("alert")).toBeNull();
    await refuse();
    fireEvent.click(within(pop).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alert")).toBeNull();
    pop = await openSave();
    expect(screen.queryByRole("alert")).toBeNull();
  }, 20000);

  it("says why inside the Replace window only, until another document is picked", async () => {
    setup({}, refusing("kind_mismatch"));
    fireEvent.click(within(fileRow(SEED_FILE)).getByRole("button", { name: `Replace a document with ${SEED_FILE}` }));
    const pop = await loadedPopover("Replace an existing document");
    fireEvent.click(within(pop).getByRole("button", { name: "Replace" }));
    await waitFor(() => expect(within(pop).getByRole("alert")).toBeInTheDocument(), SOON);
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    fireEvent.click(within(pop).getAllByRole("radio")[1]);
    expect(screen.queryByRole("alert")).toBeNull();
  }, 20000);

  it("says it in the page's banner when the window was closed before the answer", async () => {
    let refuse = () => {};
    setup({}, (api) => ({
      ...api,
      save: () => new Promise((_, reject) => {
        refuse = () => reject(new ApiError(409, "folder_exists", { detail: "folder_exists" }, null));
      }),
    }));
    const pop = await openSave();
    fireEvent.click(within(pop).getByRole("button", { name: "Save" }));
    fireEvent.keyDown(pop, { key: "Escape" });
    await act(async () => refuse());
    expect(await screen.findByRole("alert")).toHaveClass("s1-system-banner");
  }, 20000);
});
