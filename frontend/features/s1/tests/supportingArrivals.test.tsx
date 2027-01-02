/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ tree: null as unknown }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn(() => Promise.resolve(mocks.tree)),
}));

// The demo backend registers its routes from its index; load it before one of its modules.
import "../demo-backend";
import { demoArrivals, arrivalRoutes } from "../demo-backend/arrivals";
import { buildTree } from "../demo-backend/evidenceTree";
import { setDemoAddedDocuments, setDemoArrivalsDismissedAt, setDemoFromRequests } from "../demo-backend/state";
import { EvidenceTree } from "../components/EvidenceTree";
import { ArrivalBanner } from "../components/RequestArrivals";
import { requestRowsOf, type EvidenceTree as TreeData } from "../api/evidenceTree";
import type { ArrivalsResponse } from "../api/arrivals";
import { EvidenceWorkspace } from "../components/EvidenceWorkspace";
import { engagementConfig } from "../fixtures/engagementConfig";
import { manufacturerEvidence } from "../fixtures/evidence/manufacturerEvidence";
import { REPLY_FILE_DOCUMENTS } from "../fixtures/requests/replyFileDocuments";
import { saveTargets, suggestFolder } from "../requests/fileTargets";
import type { EvidenceItem } from "../types/evidence";
import type { ReviewValue } from "../types/review";

const SEED_FILE = "modesto_electricity_aug_2025.pdf";
const NEW_ID = "DOC-REQ-1";
const OLD_ID = "DOC-BLOCKED";
const MODESTO_ELECTRIC = ["Scope 2", "Purchased energy", "Electricity", "Modesto Bottling"];
const fixture = REPLY_FILE_DOCUMENTS[SEED_FILE];
const AT = "2025-09-17T10:20:00.000Z";

const values = (state: ReviewValue["reviewState"] = "to_review") => fixture.values(NEW_ID, SEED_FILE).map((v) => ({ ...v, reviewState: state }));

/** The seeded reply's file replaced scan_0417.pdf (the demo backend's record of it: the tree's `fromRequest`). */
function replaced(state: ReviewValue["reviewState"] = "to_review", listedUntilOpened = true) {
  const added = { ...manufacturerEvidence[0], relationships: [{ kind: "supersedes" as const, otherDocumentId: OLD_ID }], documentId: NEW_ID, filename: SEED_FILE, ...fixture.item, fromRequestId: "ASK-SEED-1" } as EvidenceItem;
  setDemoAddedDocuments([added], values(state));
  setDemoFromRequests(
    new Map([
      [NEW_ID, { by: "M. Osei", at: AT, action: "replaced" as const, askId: "ASK-SEED-1", replyId: "MSG-SEED-1", fileId: "FILE-SEED-1", replacedDocumentId: OLD_ID, listedUntilOpened, fileName: SEED_FILE, folderPath: MODESTO_ELECTRIC, byUserId: "demo-user-mosei" }],
    ])
  );
  return buildTree(null);
}

afterEach(() => {
  setDemoAddedDocuments([], []);
  setDemoFromRequests(new Map());
  setDemoArrivalsDismissedAt(null);
});

const electricLine = (tree: TreeData) =>
  tree.blocks.supporting.scopes.flatMap((s) => s.categories).flatMap((c) => c.level2s).flatMap((l) => l.lines).find((n) => n.line.category === "purchased_energy" && n.line.facility_id === "facility-modesto" && n.line.level2 === "electricity")!;

describe("the demo tree's fields for documents from requests (requests.md, evidence-tree additions)", () => {
  it("gives the row fromRequest and valuesToAccept, and rolls pendingFromRequests up every level", () => {
    const tree = replaced();
    const line = electricLine(tree);
    expect(line.documents.find((d) => d.document_id === NEW_ID)).toMatchObject({ valuesToAccept: 3, fromRequest: { by: "M. Osei", at: AT, action: "replaced", askId: "ASK-SEED-1", replacedDocumentId: OLD_ID } });
    const s2 = tree.blocks.supporting.scopes.find((s) => s.scope === "s2")!;
    const purchased = s2.categories.find((c) => c.category === "purchased_energy")!;
    const electricity = purchased.level2s.find((l) => l.level2 === "electricity")!;
    expect([line.pendingFromRequests, electricity.pendingFromRequests, purchased.pendingFromRequests, s2.pendingFromRequests, tree.blocks.supporting.pendingFromRequests]).toEqual([3, 3, 3, 3, 3]);
    expect(tree.facilities.find((f) => f.facility_id === "facility-modesto")!.pendingFromRequests).toBe(3);
    expect(tree.blocks.summary_pendingFromRequests).toBe(0);
    expect(tree.blocks.supporting.scopes.find((s) => s.scope === "s1")!.pendingFromRequests).toBe(0);
  });

  it("keeps the replaced document on record where it sat, and names what replaced it", () => {
    const tree = replaced();
    expect(electricLine(tree).supersededDocuments).toEqual([expect.objectContaining({ document_id: OLD_ID, file_name: "scan_0417.pdf", superseded: true, supersededBy: { document_id: NEW_ID, file_name: SEED_FILE } })]);
    expect(tree.set_aside.find((d) => d.document_id === OLD_ID)).toMatchObject({ superseded_by: { document_id: NEW_ID, file_name: SEED_FILE } });
  });

  it("clears once every value is accepted or corrected", () => {
    const tree = replaced("accepted");
    const line = electricLine(tree);
    expect(line.documents.find((d) => d.document_id === NEW_ID)!.valuesToAccept).toBe(0);
    expect(line.pendingFromRequests).toBe(0);
  });
});

describe("the demo's arrivals and dismiss routes (requests.md)", () => {
  it("lists a document from a request, newest first", () => {
    replaced();
    const answer = demoArrivals(null);
    expect(answer).toMatchObject({ count: 1, dismissed_at: null });
    expect(answer.arrivals[0]).toMatchObject({ document_id: NEW_ID, file_name: SEED_FILE, action: "replaced", folder_path: MODESTO_ELECTRIC, by: "M. Osei", at: AT, values_to_accept: 3, reading: false, ask_id: "ASK-SEED-1" });
    // After `since`: nothing older.
    expect(demoArrivals("2025-09-18T00:00:00.000Z").count).toBe(0);
  });

  it("hides the banner after Dismiss, not the dots; and keeps listing accepted values nobody has opened", () => {
    replaced();
    const dismiss = arrivalRoutes.find((r) => r.method === "POST" && r.path.test("/engagements/ENG/evidence/arrivals/dismiss"))!;
    const { dismissed_at } = dismiss.handle({ params: { id: "ENG" }, query: new URLSearchParams(), body: null, headers: new Headers() }) as { dismissed_at: string };
    expect(demoArrivals(null)).toEqual({ arrivals: [], count: 0, dismissed_at, opened_document_ids: [] });
    expect(electricLine(buildTree(null)).pendingFromRequests).toBe(3);
    setDemoArrivalsDismissedAt(null);
    replaced("accepted");
    expect(demoArrivals(null).arrivals.map((a) => [a.document_id, a.values_to_accept])).toEqual([[NEW_ID, 0]]);
  });

  it("refuses a since it can't read (422 invalid_since)", () => {
    const get = arrivalRoutes.find((r) => r.method === "GET")!;
    expect(() => get.handle({ params: { id: "ENG" }, query: new URLSearchParams("since=nope"), body: null, headers: new Headers() })).toThrow("invalid_since");
  });
});

describe("Unassigned folders on Supporting documents", () => {
  it("sit under every emission category of the demo tree, and hold what is placed there", () => {
    const tree = buildTree(null);
    const categories = tree.blocks.supporting.scopes.flatMap((s) => s.categories.map((c) => ({ s, c })));
    // The contract's shape (S-03): "<category>:general", the server's label, and whether it feeds the calculation.
    expect(categories.every(({ c }) => c.general?.key === `${c.category}:general`)).toBe(true);
    expect(categories[0].c.general).toMatchObject({ label: "Unassigned", kind: "general", feedsCalculation: false });

    const doc = { ...manufacturerEvidence[0], relationships: [], documentId: NEW_ID, filename: SEED_FILE, ...fixture.item, fromRequestId: "ASK-SEED-1", requestPlacement: "purchased_energy:general" } as EvidenceItem;
    setDemoAddedDocuments([doc], values());
    const purchased = buildTree(null).blocks.supporting.scopes.find((s) => s.scope === "s2")!.categories.find((c) => c.category === "purchased_energy")!;
    expect(purchased.general!.documents.map((d) => d.file_name)).toEqual([SEED_FILE]);
    expect(purchased.general!.counts.documents).toBe(1);
    // The category counts what its Unassigned folder holds.
    expect(purchased.counts.documents).toBe(categories.find(({ c }) => c.category === "purchased_energy")!.c.counts.documents + 1);
  });

  it("are folders a reply file can be saved to, and the suggestion for a category with no lines", () => {
    const targets = saveTargets(buildTree(null));
    expect(targets.map((t) => t.path.join(" › "))).toContain("Scope 1 › Process emissions › Unassigned");
    expect(targets.find((t) => t.path.join(" › ") === "Scope 2 › Purchased energy › Unassigned")!.key).toBe("purchased_energy:general");
    expect(suggestFolder(targets, { path: ["Scope 1", "Process emissions"] }, "Process emissions", "", "permit.pdf")!.target.key).toBe("process:general");
  });

  it("take a move by the folder's key on the demo's placements route", async () => {
    const { demoApi } = await import("../demo-backend");
    const before = buildTree(null);
    const row = before.blocks.unassigned[0];
    await demoApi(`/engagements/${engagementConfig.engagementId}/documents/${row.document_id}/placements`, { method: "POST", body: { from: row.placement_from ?? "block:unassigned", to: "process:general" } });
    const process = buildTree(null).blocks.supporting.scopes.flatMap((s) => s.categories).find((c) => c.category === "process")!;
    expect(process.general!.documents.map((d) => d.document_id)).toEqual([row.document_id]);
    // Back where it was, for the other tests.
    const { saveDemoDecision } = await import("../demo-backend/state");
    saveDemoDecision({ documentId: row.document_id } as Parameters<typeof saveDemoDecision>[0]);
  });

  it("a demo saved before S-03 still finds its Unassigned folder documents (older key read as the server's)", () => {
    const doc = { ...manufacturerEvidence[0], relationships: [], documentId: NEW_ID, filename: SEED_FILE, ...fixture.item, fromRequestId: "ASK-SEED-1", requestPlacement: "general:s2:purchased_energy" } as EvidenceItem;
    setDemoAddedDocuments([doc], values());
    const purchased = buildTree(null).blocks.supporting.scopes.find((s) => s.scope === "s2")!.categories.find((c) => c.category === "purchased_energy")!;
    expect(purchased.general!.documents.map((d) => d.file_name)).toEqual([SEED_FILE]);
  });
});

/* ------------------------------- the screen ------------------------------- */

function renderTree(openIds: string[] | null, onOpenExtraction = vi.fn(), openedArrivals: string[] = []) {
  render(
    <EvidenceTree
      engagement={engagementConfig}
      reloadKey="a"
      facilityId={null}
      onFacilityChange={vi.fn()}
      openIds={openIds}
      onOpenIdsChange={vi.fn()}
      onOpenExtraction={onOpenExtraction}
      openedArrivals={openedArrivals}
      onAddToRequest={vi.fn()}
      onOpenSchedule={vi.fn()}
      onMovePlacement={vi.fn().mockResolvedValue(undefined)}
      onCreateLine={vi.fn().mockResolvedValue(undefined)}
      onRenameLine={vi.fn().mockResolvedValue(undefined)}
      onDeleteLine={vi.fn().mockResolvedValue(0)}
      writesEnabled
    />
  );
}

describe("Supporting documents after a save or replace (artboard 6), from the tree's fields", () => {
  beforeEach(() => {
    mocks.tree = replaced();
  });

  it("puts the red dot on the new document's own line only, and marks the row from its fields", async () => {
    const tree = mocks.tree as TreeData;
    const lineKey = electricLine(tree).line.key;
    const open = vi.fn();
    renderTree(["b:supporting", "scope:s2", "cat:s2:purchased_energy", "l2:purchased_energy:electricity", `line:${lineKey}`, "general:s2:purchased_energy"], open);
    await screen.findByText(SEED_FILE);
    // No dot on a facility, fuel, category or scope.
    expect(screen.queryAllByRole("img", { name: /values waiting/ })).toHaveLength(0);

    const row = screen.getByText(SEED_FILE).closest(".s1-et-doc")!;
    expect(row).toHaveClass("s1-et-doc--new");
    expect(within(row as HTMLElement).getByText("New from request")).toBeInTheDocument();
    expect(row.textContent).toMatch(/Saved by M\. Osei · /);
    expect(within(row as HTMLElement).getByText("3 values to accept")).toBeInTheDocument();
    fireEvent.click(within(row as HTMLElement).getByRole("button", { name: "Review values" }));
    expect(open).toHaveBeenCalledWith(NEW_ID);

    // The tree's superseded row, right under the document that replaced it: struck through, read-only.
    const old = row.nextElementSibling as HTMLElement;
    expect(old).toHaveClass("s1-et-doc--superseded");
    expect(within(old).getByText("scan_0417.pdf")).toHaveClass("s1-arrival__old");
    expect(within(old).getByText("Superseded")).toBeInTheDocument();
    expect(within(old).getByText("kept on record")).toBeInTheDocument();
    expect(screen.queryByText("No documents in this folder yet.")).toBeNull();
  });

  it("drops the red dot from a document this user has opened; its values can still be reviewed", async () => {
    renderTree(["b:supporting", "scope:s2", "cat:s2:purchased_energy", "l2:purchased_energy:electricity", `line:${electricLine(mocks.tree as TreeData).line.key}`], vi.fn(), [NEW_ID]);
    const row = (await screen.findByText(SEED_FILE)).closest(".s1-et-doc") as HTMLElement;
    expect(within(row).queryByText("New from request")).toBeNull();
    expect(within(row).getByText("3 values to accept")).toBeInTheDocument();
  });

  const openFolders = (tree: TreeData) => ["b:supporting", "scope:s2", "cat:s2:purchased_energy", "l2:purchased_energy:electricity", `line:${electricLine(tree).line.key}`];

  it("marks a document nobody has opened even with nothing to accept, with no values to accept or Review values", async () => {
    mocks.tree = replaced("accepted");
    renderTree(openFolders(mocks.tree as TreeData));
    const row = (await screen.findByText(SEED_FILE)).closest(".s1-et-doc") as HTMLElement;
    expect(row).toHaveClass("s1-et-doc--new");
    expect(within(row).getByText("New from request")).toBeInTheDocument();
    expect(within(row).queryByText(/to accept/)).toBeNull();
    expect(within(row).queryByRole("button", { name: "Review values" })).toBeNull();
    expect(row.querySelector(".s1-et-doc__vals")).not.toBeNull();
  });

  it("leaves a document saved before the mark as it was: listed and marked only while values wait", async () => {
    mocks.tree = replaced("accepted", false);
    expect(demoArrivals(null).count).toBe(0);
    renderTree(openFolders(mocks.tree as TreeData));
    const row = (await screen.findByText(SEED_FILE)).closest(".s1-et-doc") as HTMLElement;
    expect(row).not.toHaveClass("s1-et-doc--new");
    expect(within(row).queryByText("New from request")).toBeNull();
    replaced("to_review", false);
    expect(demoArrivals(null).count).toBe(1);
  });

  it("returns the row to normal once it has been opened and nothing waits", async () => {
    mocks.tree = replaced("accepted");
    renderTree(openFolders(mocks.tree as TreeData), vi.fn(), [NEW_ID]);
    const row = (await screen.findByText(SEED_FILE)).closest(".s1-et-doc") as HTMLElement;
    expect(row).not.toHaveClass("s1-et-doc--new");
    expect(within(row).queryByText("New from request")).toBeNull();
    expect(screen.getByRole("region", { name: "Supporting evidence" })).toBeInTheDocument();
    expect(screen.queryAllByRole("img", { name: /values waiting/ })).toHaveLength(0);
  });
});

describe("the banner and the By document type rows", () => {
  const arrivals = (over: Partial<ArrivalsResponse["arrivals"][number]> = {}): ArrivalsResponse => ({
    arrivals: [
      { document_id: NEW_ID, file_name: SEED_FILE, action: "replaced", replaced_document: null, folder_path: MODESTO_ELECTRIC, by: "M. Osei", by_user_id: "u", at: AT, values_to_accept: 3, reading: false, ask_id: "ASK-SEED-1", reply_id: "r", file_id: "f", ...over },
    ],
    count: 1,
    dismissed_at: null,
  });
  const evidence = () => {
    const old = manufacturerEvidence.map((d) => (d.documentId === OLD_ID ? { ...d, relationships: [{ kind: "superseded_by" as const, otherDocumentId: NEW_ID }] } : d));
    const added = { ...manufacturerEvidence[0], relationships: [], documentId: NEW_ID, filename: SEED_FILE, ...fixture.item, fromRequestId: "ASK-SEED-1" } as EvidenceItem;
    return [added, ...old];
  };

  it("draws the server's arrivals: Review opens the document, Dismiss asks the server", async () => {
    const dismiss = vi.fn();
    const open = vi.fn();
    render(
      <EvidenceWorkspace
        engagement={engagementConfig}
        evidence={evidence()}
        asks={[]}
        onSaveAsk={vi.fn()}
        onEvidenceChange={vi.fn()}
        onOpenExtraction={open}
        arrivals={arrivals()}
        requestRows={requestRowsOf(replaced())}
        onDismissArrivals={dismiss}
      />
    );
    const banner = screen.getByRole("region", { name: "Documents from requests" });
    expect(banner).toHaveTextContent("1 document arrived from requests. Its values are waiting for you to accept.");
    // The replaced file's name comes from the tree's superseded row.
    expect(banner).toHaveTextContent(`${SEED_FILE} replaced scan_0417.pdf in Electricity › Modesto Bottling · Review`);
    fireEvent.click(within(banner).getByRole("button", { name: "Review" }));
    expect(open).toHaveBeenCalledWith(NEW_ID);
    fireEvent.click(within(banner).getByRole("button", { name: "Dismiss" }));
    expect(dismiss).toHaveBeenCalledTimes(1);

    // The replaced document no longer counts in the total.
    expect(screen.getByText(`${manufacturerEvidence.filter((d) => d.disposition === "active").length} documents`)).toBeInTheDocument();

    // By document type: the group carries the dot; the new row and the tree's superseded row under it.
    fireEvent.click(screen.getByRole("button", { name: "Expand Electricity bill" }));
    const row = screen.getAllByText(SEED_FILE).map((el) => el.closest("tr")).find(Boolean)!;
    expect(row).toHaveClass("s1-ws-row--new");
    expect(within(row).getByText("3 values to accept")).toBeInTheDocument();
    const old = row.nextElementSibling as HTMLElement;
    expect(old).toHaveClass("s1-ws-row--superseded");
    expect(within(old).getByText("Superseded")).toBeInTheDocument();
    expect(screen.getAllByText("scan_0417.pdf").filter((el) => el.closest("tr"))).toHaveLength(1);
  });

  it("says a document still being read is being read, with no Review until its read is done", () => {
    render(
      <EvidenceWorkspace
        engagement={engagementConfig}
        evidence={evidence()}
        asks={[]}
        onSaveAsk={vi.fn()}
        onEvidenceChange={vi.fn()}
        onOpenExtraction={vi.fn()}
        arrivals={arrivals({ reading: true, values_to_accept: null })}
        requestRows={requestRowsOf(replaced())}
      />
    );
    const banner = screen.getByRole("region", { name: "Documents from requests" });
    expect(banner).toHaveTextContent(`${SEED_FILE} is being read`);
    expect(within(banner).queryByRole("button", { name: "Review" })).toBeNull();
  });

  it("says values are waiting only when that is true of every document listed", () => {
    const one = arrivals().arrivals[0];
    const other = { ...one, document_id: "DOC-PHOTO", file_name: "meter_photo.png", action: "saved" as const };
    const banner = (list: ArrivalsResponse["arrivals"]) => {
      const { unmount } = render(
        <ArrivalBanner arrivals={list} count={list.length} replacedFile={() => null} onReview={vi.fn()} onDismiss={vi.fn()} />
      );
      const title = screen.getByRole("region", { name: "Documents from requests" }).querySelector(".s1-arrivals__title")!.textContent;
      unmount();
      return title;
    };
    expect(banner([{ ...one, values_to_accept: 0 }])).toBe("1 document arrived from requests.");
    expect(banner([one, { ...other, values_to_accept: 0 }])).toBe("2 documents arrived from requests.");
    expect(banner([one, other])).toBe("2 documents arrived from requests. Their values are waiting for you to accept.");
    expect(banner([{ ...one, reading: true, values_to_accept: null }])).toBe("1 document arrived from requests. Its values are waiting for you to accept.");
  });

  it("keeps the usual status on a By document type row with nothing to accept", () => {
    render(
      <EvidenceWorkspace
        engagement={engagementConfig}
        evidence={evidence()}
        asks={[]}
        onSaveAsk={vi.fn()}
        onEvidenceChange={vi.fn()}
        onOpenExtraction={vi.fn()}
        arrivals={{ ...arrivals({ values_to_accept: 0 }), opened_document_ids: [] }}
        requestRows={requestRowsOf(replaced("accepted"))}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Expand Electricity bill" }));
    const row = screen.getAllByText(SEED_FILE).map((el) => el.closest("tr")).find(Boolean)!;
    expect(row).toHaveClass("s1-ws-row--new");
    expect(within(row).getByText("New from request")).toBeInTheDocument();
    expect(within(row).queryByText(/to accept/)).toBeNull();
    expect(within(row).queryByRole("button", { name: "Review values" })).toBeNull();
    expect(row.querySelector(".s1-state:not(.s1-state--blocking)")).not.toBeNull();
  });

  it("shows no banner when the server lists no arrivals (dismissed, or nothing waits)", () => {
    render(
      <EvidenceWorkspace
        engagement={engagementConfig}
        evidence={manufacturerEvidence}
        asks={[]}
        onSaveAsk={vi.fn()}
        onEvidenceChange={vi.fn()}
        onOpenExtraction={vi.fn()}
        arrivals={{ arrivals: [], count: 0, dismissed_at: AT }}
      />
    );
    expect(screen.queryByRole("region", { name: "Documents from requests" })).toBeNull();
  });
});
