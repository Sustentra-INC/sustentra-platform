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
import { buildTree } from "../demo-backend/evidenceTree";
import { setDemoAddedDocuments } from "../demo-backend/state";
import { EvidenceTree } from "../components/EvidenceTree";
import { valueCountsOfDocuments } from "../api/evidenceTree";
import { EvidenceWorkspace } from "../components/EvidenceWorkspace";
import { engagementConfig } from "../fixtures/engagementConfig";
import { manufacturerEvidence } from "../fixtures/evidence/manufacturerEvidence";
import { REPLY_FILE_DOCUMENTS } from "../fixtures/requests/replyFileDocuments";
import { bannerArrivals, markReplaced, requestArrivals, type RequestArrival } from "../requests/arrivals";
import { saveTargets, suggestFolder } from "../requests/fileTargets";
import type { RequestThreads } from "../requests/threads";
import type { EvidenceItem } from "../types/evidence";
import type { ReviewValue } from "../types/review";

const SEED_FILE = "modesto_electricity_aug_2025.pdf";
const NEW_ID = "DOC-REQ-1";
const OLD_ID = "DOC-BLOCKED";
const MODESTO_ELECTRIC = "Scope 2 › Purchased energy › Electricity › Modesto Bottling";
const fixture = REPLY_FILE_DOCUMENTS[SEED_FILE];

/** The seeded client reply, its file replacing scan_0417.pdf (live mode: not filed yet). */
function replacedThreads(filed = true): RequestThreads {
  // The demo's seeded client reply's file (the replies are the server's; the page keeps what was done with the file).
  const fileId = "FILE-SEED-1";
  return {
    "ASK-SEED-1": {
      messages: [],
      fileActions: {
        [fileId]: { kind: "replaced", filed, documentId: NEW_ID, fileName: SEED_FILE, oldFile: "scan_0417.pdf", oldDocumentId: OLD_ID, path: MODESTO_ELECTRIC, at: "2025-09-17T10:20:00Z", by: "M. Osei" },
      },
    },
  };
}

const values = (state: ReviewValue["reviewState"] = "to_review") => fixture.values(NEW_ID, SEED_FILE).map((v) => ({ ...v, reviewState: state }));

afterEach(() => setDemoAddedDocuments([], []));

describe("documents that arrived from requests", () => {
  it("are worked out from the threads' file actions, with the values still waiting", () => {
    const [a] = requestArrivals(replacedThreads(), values());
    expect(a).toMatchObject({ documentId: NEW_ID, fileName: SEED_FILE, kind: "replaced", oldFile: "scan_0417.pdf", oldDocumentId: OLD_ID, path: MODESTO_ELECTRIC, values: 2, waiting: 2, by: "M. Osei" });
    // Counted as the document view's cards: the kWh feeding both Scope 2 figures is one card.
    // Accepted or corrected values no longer wait.
    const some = values().map((v, i) => (i === 0 ? { ...v, reviewState: "accepted" as const } : i === 1 ? { ...v, reviewState: "corrected" as const } : v));
    expect(requestArrivals(replacedThreads(), some)[0].waiting).toBe(1);
    // Live mode doesn't send the folder yet: the path doesn't claim one.
    expect(requestArrivals(replacedThreads(false), values())[0].path).toBe("Supporting documents");
  });

  it("live: every number comes from the Supporting documents tree's counts (S-02)", () => {
    const tree = {
      blocks: {
        summary: [],
        unassigned: [{ document_id: NEW_ID, values: 6, valuesToAccept: 4 }],
        supporting: { scopes: [], unassigned: [{ document_id: OLD_ID, values: 9, valuesToAccept: 0 }] },
      },
    } as unknown as Parameters<typeof valueCountsOfDocuments>[0];
    const counts = valueCountsOfDocuments(tree);
    const [a] = requestArrivals(replacedThreads(), values(), counts);
    expect(a).toMatchObject({ values: 6, waiting: 4, oldValues: 9 });
    // A document the tree doesn't count yet waits for nothing (the banner doesn't guess).
    expect(requestArrivals(replacedThreads(), values(), new Map())[0]).toMatchObject({ values: 0, waiting: 0 });
  });

  it("show the banner until dismissed, and again only when a new document arrives", () => {
    const one = requestArrivals(replacedThreads(), values());
    expect(bannerArrivals(one, [])).toHaveLength(1);
    expect(bannerArrivals(one, [NEW_ID])).toEqual([]);
    const another: RequestArrival = { ...one[0], documentId: "DOC-REQ-2", kind: "saved", oldDocumentId: null, oldFile: null };
    // A new arrival brings the banner back, with every document still waiting.
    expect(bannerArrivals([another, ...one], [NEW_ID]).map((a) => a.documentId)).toEqual(["DOC-REQ-2", NEW_ID]);
    // Nothing waiting: no banner, dismissed or not.
    expect(bannerArrivals(requestArrivals(replacedThreads(), values("accepted")), [])).toEqual([]);
  });

  it("leave the replaced document read-only, kept on record", () => {
    const old: ReviewValue = { ...values()[0], id: "old-1", documentId: OLD_ID };
    const [kept, other] = markReplaced([old, values()[0]], replacedThreads());
    expect(kept).toMatchObject({ withdrawn: true, withdrawnReason: `Superseded by ${SEED_FILE}. Kept on record.` });
    expect(other.withdrawn).toBeFalsy();
  });
});

describe("General folders on Supporting documents", () => {
  it("sit under every emission category of the demo tree, and hold what is placed there", () => {
    const tree = buildTree(null);
    const categories = tree.blocks.supporting.scopes.flatMap((s) => s.categories.map((c) => ({ s, c })));
    // The contract's shape (S-03): "<category>:general", the server's label, and whether it feeds the calculation.
    expect(categories.every(({ c }) => c.general?.key === `${c.category}:general`)).toBe(true);
    expect(categories[0].c.general).toMatchObject({ label: "General", kind: "general", feedsCalculation: false });

    const doc = { ...manufacturerEvidence[0], relationships: [], documentId: NEW_ID, filename: SEED_FILE, ...fixture.item, fromRequestId: "ASK-SEED-1", requestPlacement: "purchased_energy:general" } as EvidenceItem;
    setDemoAddedDocuments([doc], values());
    const purchased = buildTree(null).blocks.supporting.scopes.find((s) => s.scope === "s2")!.categories.find((c) => c.category === "purchased_energy")!;
    expect(purchased.general!.documents.map((d) => d.file_name)).toEqual([SEED_FILE]);
    expect(purchased.general!.counts.documents).toBe(1);
    // The category counts what its General folder holds.
    expect(purchased.counts.documents).toBe(categories.find(({ c }) => c.category === "purchased_energy")!.c.counts.documents + 1);
  });

  it("are folders a reply file can be saved to, and the suggestion for a category with no lines", () => {
    const targets = saveTargets(buildTree(null));
    expect(targets.map((t) => t.path.join(" › "))).toContain("Scope 1 › Process emissions › General");
    expect(targets.find((t) => t.path.join(" › ") === "Scope 2 › Purchased energy › General")!.key).toBe("purchased_energy:general");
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

  it("a demo saved before S-03 still finds its General folder documents (older key read as the server's)", () => {
    const doc = { ...manufacturerEvidence[0], relationships: [], documentId: NEW_ID, filename: SEED_FILE, ...fixture.item, fromRequestId: "ASK-SEED-1", requestPlacement: "general:s2:purchased_energy" } as EvidenceItem;
    setDemoAddedDocuments([doc], values());
    const purchased = buildTree(null).blocks.supporting.scopes.find((s) => s.scope === "s2")!.categories.find((c) => c.category === "purchased_energy")!;
    expect(purchased.general!.documents.map((d) => d.file_name)).toEqual([SEED_FILE]);
  });
});

/* ------------------------------- the screen ------------------------------- */

function demoTree() {
  const added = { ...manufacturerEvidence[0], relationships: [{ kind: "supersedes" as const, otherDocumentId: OLD_ID }], documentId: NEW_ID, filename: SEED_FILE, ...fixture.item, fromRequestId: "ASK-SEED-1" } as EvidenceItem;
  setDemoAddedDocuments([added], values());
  return buildTree(null);
}

function renderTree(arrivals: RequestArrival[], onOpenExtraction = vi.fn()) {
  render(
    <EvidenceTree
      engagement={engagementConfig}
      reloadKey="a"
      facilityId={null}
      onFacilityChange={vi.fn()}
      openIds={null}
      onOpenIdsChange={vi.fn()}
      onOpenExtraction={onOpenExtraction}
      onOpenSchedule={vi.fn()}
      onMovePlacement={vi.fn().mockResolvedValue(undefined)}
      onCreateLine={vi.fn().mockResolvedValue(undefined)}
      onRenameLine={vi.fn().mockResolvedValue(undefined)}
      onDeleteLine={vi.fn().mockResolvedValue(0)}
      writesEnabled
      arrivals={arrivals}
    />
  );
}

describe("Supporting documents after a save or replace (artboard 6)", () => {
  beforeEach(() => {
    mocks.tree = demoTree();
  });

  it("puts a red dot after every folder above the new document, and marks its row", async () => {
    const tree = mocks.tree as ReturnType<typeof buildTree>;
    const lineKey = tree.lines.find((l) => l.category === "purchased_energy" && l.facility_id === "facility-modesto")!.key;
    const open = vi.fn();
    render(
      <EvidenceTree
        engagement={engagementConfig}
        reloadKey="a"
        facilityId={null}
        onFacilityChange={vi.fn()}
        openIds={["b:supporting", "scope:s2", "cat:s2:purchased_energy", "l2:purchased_energy:electricity", `line:${lineKey}`, "general:s2:purchased_energy"]}
        onOpenIdsChange={vi.fn()}
        onOpenExtraction={open}
        onOpenSchedule={vi.fn()}
        onMovePlacement={vi.fn().mockResolvedValue(undefined)}
        onCreateLine={vi.fn().mockResolvedValue(undefined)}
        onRenameLine={vi.fn().mockResolvedValue(undefined)}
        onDeleteLine={vi.fn().mockResolvedValue(0)}
        writesEnabled
        arrivals={requestArrivals(replacedThreads(), values())}
      />
    );
    await screen.findByText(SEED_FILE);
    const dotted = screen.getAllByRole("img", { name: /values waiting/ }).map((d) => d.parentElement!.textContent!.trim());
    // Staging's Evidence tabs (PR 1) have no visible "Supporting evidence" header, so the dots start at the scope.
    expect(dotted).toEqual(["Scope 2", "Purchased energy", "Electricity", "Modesto Bottling"]);

    const row = screen.getByText(SEED_FILE).closest(".s1-et-doc")!;
    expect(row).toHaveClass("s1-et-doc--new");
    expect(within(row as HTMLElement).getByText("New from request")).toBeInTheDocument();
    expect(row.textContent).toMatch(/Saved by M\. Osei · /);
    expect(within(row as HTMLElement).getByText("2 values to accept")).toBeInTheDocument();
    fireEvent.click(within(row as HTMLElement).getByRole("button", { name: "Review values" }));
    expect(open).toHaveBeenCalledWith(NEW_ID);

    // The replaced document right under it: struck through, read-only, kept on record.
    const old = row.nextElementSibling as HTMLElement;
    expect(old).toHaveClass("s1-et-doc--superseded");
    expect(within(old).getByText("scan_0417.pdf")).toHaveClass("s1-arrival__old");
    expect(within(old).getByText("Superseded")).toBeInTheDocument();
    expect(within(old).getByText("kept on record")).toBeInTheDocument();
    expect(within(old).getByText("0 values")).toBeInTheDocument();
    // An empty General folder shows like any empty folder.
    expect(screen.getByText("No documents in this folder yet.")).toBeInTheDocument();
  });

  it("returns the row to normal and clears the dots once every value is accepted or corrected", async () => {
    renderTree(requestArrivals(replacedThreads(), values("accepted")));
    expect(await screen.findByText("Supporting evidence")).toBeInTheDocument();
    expect(screen.queryAllByRole("img", { name: /values waiting/ })).toHaveLength(0);
    expect(screen.queryByText("New from request")).toBeNull();
  });

  it("shows the banner under the header in both views; Dismiss reports the documents it was dismissed for", async () => {
    const dismiss = vi.fn();
    const open = vi.fn();
    const evidence = manufacturerEvidence.map((d) => (d.documentId === OLD_ID ? { ...d, relationships: [{ kind: "superseded_by" as const, otherDocumentId: NEW_ID }] } : d));
    const added = { ...manufacturerEvidence[0], relationships: [], documentId: NEW_ID, filename: SEED_FILE, ...fixture.item, fromRequestId: "ASK-SEED-1" } as EvidenceItem;
    render(
      <EvidenceWorkspace
        engagement={engagementConfig}
        evidence={[added, ...evidence]}
        asks={[]}
        onSaveAsk={vi.fn()}
        onEvidenceChange={vi.fn()}
        onOpenExtraction={open}
        arrivals={requestArrivals(replacedThreads(), values())}
        onDismissArrivals={dismiss}
      />
    );
    const banner = screen.getByRole("region", { name: "Documents from requests" });
    expect(banner).toHaveTextContent("1 document arrived from requests. Its values are waiting for you to accept.");
    expect(banner).toHaveTextContent(`${SEED_FILE} replaced scan_0417.pdf in Electricity › Modesto Bottling · Review`);
    fireEvent.click(within(banner).getByRole("button", { name: "Review" }));
    expect(open).toHaveBeenCalledWith(NEW_ID);
    fireEvent.click(within(banner).getByRole("button", { name: "Dismiss" }));
    expect(dismiss).toHaveBeenCalledWith([NEW_ID]);

    // The replaced document no longer counts in the total.
    expect(screen.getByText(`${manufacturerEvidence.filter((d) => d.disposition === "active").length} documents`)).toBeInTheDocument();

    // By document type: the group carries the dot; the new row and the replaced one under it.
    fireEvent.click(screen.getByRole("button", { name: "Expand Electricity bill" }));
    const row = screen.getAllByText(SEED_FILE).map((el) => el.closest("tr")).find(Boolean)!;
    expect(row).toHaveClass("s1-ws-row--new");
    expect(within(row).getByText("2 values to accept")).toBeInTheDocument();
    const old = row.nextElementSibling as HTMLElement;
    expect(old).toHaveClass("s1-ws-row--superseded");
    expect(within(old).getByText("Superseded")).toBeInTheDocument();
    // It shows once, under the new document, not in its own row as well.
    expect(screen.getAllByText("scan_0417.pdf").filter((el) => el.closest("tr"))).toHaveLength(1);
  });

  it("keeps the banner hidden once dismissed for these documents", () => {
    render(
      <EvidenceWorkspace
        engagement={engagementConfig}
        evidence={manufacturerEvidence}
        asks={[]}
        onSaveAsk={vi.fn()}
        onEvidenceChange={vi.fn()}
        onOpenExtraction={vi.fn()}
        arrivals={requestArrivals(replacedThreads(), values())}
        arrivalsDismissed={[NEW_ID]}
      />
    );
    expect(screen.queryByRole("region", { name: "Documents from requests" })).toBeNull();
  });
});
