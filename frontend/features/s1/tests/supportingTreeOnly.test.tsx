/* @vitest-environment jsdom */
/* PRO-98 and PRO-77: Supporting documents is the tree only. What the By document type view had is on the tree's rows,
 * and a calculation line is signed off once its values are all reviewed. */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ byPath: {} as Record<string, unknown> }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => Promise.resolve(mocks.byPath[path] ?? {})),
}));

import { EvidenceWorkspace } from "../components/EvidenceWorkspace";
import { SignOffContext, type SignOffContextValue } from "../components/SignOff";
import { signoffKey, type SignoffState } from "../api/signoffs";
import { requestRowsOf, type CalculationLine, type EvidenceTree, type TreeDocRow } from "../api/evidenceTree";
import { engagementConfig } from "../fixtures/engagementConfig";
import { manufacturerEvidence } from "../fixtures/evidence/manufacturerEvidence";
import type { EvidenceItem } from "../types";
import { decisionFromEdit } from "../utils/documentView";
import { choose } from "./dropdown";

const ENG = "eng-1";

const item = (documentId: string, over: Partial<EvidenceItem> = {}): EvidenceItem => ({
  ...manufacturerEvidence[0],
  documentId,
  filename: `${documentId}.pdf`,
  disposition: "active",
  processingState: "extracted",
  heldReason: undefined,
  unreadPages: undefined,
  reading: undefined,
  relationships: [],
  notes: [],
  arrivedSinceLastVisit: false,
  detectedType: "Natural gas bill",
  typeConfirmed: true,
  typeReviewBand: null,
  facilityState: "resolved",
  facilityId: "F1",
  facilityName: "Kent",
  periodState: "resolved",
  periodStart: "2025-01-01",
  periodEnd: "2025-01-31",
  fieldsExpectedDisplay: null,
  ...over,
});

const row = (id: string): TreeDocRow => ({
  document_id: id,
  file_name: `${id}.pdf`,
  period_start: "2025-01-01",
  period_end: "2025-01-31",
  facility_id: "F1",
  facility_name: "Kent",
  processing_status: "completed",
  detected_type: "Natural gas bill",
  also_in: [],
  value_family: "stationary",
  values: 4,
  accepted: 4,
  flags: [],
});

const counts = (documents: number, accepted: number, values: number) => ({
  documents,
  values,
  accepted,
  to_review: values - accepted,
  issues: 0,
  pct_accepted: values ? Math.floor((accepted / values) * 100) : 0,
});

const line = (key: string, label: string): CalculationLine => ({
  key,
  scope: "s1",
  category: "stationary",
  level2: "natural-gas",
  level2_label: "Natural gas",
  anchor_kind: "facility",
  anchor_id: "F1",
  label,
  facility_id: "F1",
  created_by_user: false,
});
const DONE = line("s1:stationary:natural-gas:done", "Done line");
const OPEN = line("s1:stationary:natural-gas:open", "Open line");
const EMPTY = line("s1:stationary:natural-gas:empty", "Empty line");

const TREE: EvidenceTree = {
  blocks: {
    summary_counts: counts(0, 0, 0),
    unassigned_counts: counts(0, 0, 0),
    summary: [],
    unassigned: [],
    supporting: {
      unassigned: [],
      unassigned_counts: counts(0, 0, 0),
      scopes: [
        { scope: "s2", label: "Scope 2", counts: counts(1, 0, 0), categories: [] },
        {
          scope: "s1",
          label: "Scope 1",
          counts: counts(2, 6, 8),
          categories: [
            {
              category: "stationary",
              label: "Stationary combustion",
              counts: counts(2, 6, 8),
              level2s: [
                {
                  level2: "natural-gas",
                  label: "Natural gas",
                  counts: counts(2, 6, 8),
                  lines: [
                    { line: DONE, counts: counts(1, 4, 4), documents: [row("jan")] },
                    { line: OPEN, counts: counts(1, 2, 4), documents: [row("feb")] },
                    { line: EMPTY, counts: counts(0, 0, 0), documents: [] },
                  ],
                },
              ],
            },
          ],
        },
      ],
    },
  },
  facilities: [{ facility_id: "F1", name: "Kent" }],
  vehicle_groups: [],
  lines: [DONE, OPEN, EMPTY],
  set_aside: [{ document_id: "old", file_name: "old.pdf", reason: "withdrawn" }],
};

const ENGAGEMENT = { ...engagementConfig, engagementId: ENG, facilities: [{ facilityId: "F1", name: "Kent" }] };

const post = vi.fn();
function signOffs(states: SignoffState[] = []): SignOffContextValue {
  return {
    states: new Map(states.map((s) => [signoffKey(s), s])),
    readOnly: null,
    post,
    onState: vi.fn(),
    refresh: vi.fn(),
    onArchived: vi.fn(),
    onEngagementGone: vi.fn(),
    onForbidden: vi.fn(),
  };
}

const changes = vi.fn();
const onFacility = vi.fn();
function Page({ items, states, facility: chosen = null }: { items: EvidenceItem[]; states?: SignoffState[]; facility?: string | null }) {
  const [evidence, setEvidence] = useState(items);
  const [facility, setFacility] = useState<string | null>(chosen);
  const [open, setOpen] = useState<string[] | null>(null);
  return (
    <SignOffContext.Provider value={signOffs(states)}>
      <EvidenceWorkspace
        engagement={ENGAGEMENT}
        evidence={evidence}
        asks={[]}
        onSaveAsk={vi.fn()}
        onEvidenceChange={(update) =>
          setEvidence((cur) => {
            const next = update(cur);
            changes(next);
            return next;
          })
        }
        onOpenExtraction={vi.fn()}
        typeOptions={["Natural gas bill", "Electricity bill"]}
        tree={{
          openIds: open,
          onOpenIdsChange: setOpen,
          facilityId: facility,
          onFacilityChange: (next: string | null) => {
            onFacility(next);
            setFacility(next);
          },
          onOpenSchedule: vi.fn(),
          onMovePlacement: vi.fn(),
          onCreateLine: vi.fn(),
          onRenameLine: vi.fn(),
          onDeleteLine: vi.fn(),
        }}
      />
    </SignOffContext.Provider>
  );
}

beforeEach(() => {
  mocks.byPath = { [`/engagements/${ENG}/evidence-tree`]: TREE, [`/engagements/${ENG}/evidence-tree?facility_id=F1`]: TREE };
  changes.mockClear();
  post.mockReset();
  onFacility.mockClear();
});
afterEach(cleanup);

const expandAll = async () => {
  await screen.findByRole("button", { name: "Expand all" });
  fireEvent.click(screen.getByRole("button", { name: "Expand all" }));
};
const openMenu = (name: string) => fireEvent.click(screen.getByRole("button", { name: `Actions for ${name}` }));
const pick = async (label: string) => fireEvent.click(await screen.findByRole("menuitem", { name: label }));
const lineHead = (label: string) => screen.getByRole("button", { name: label }).closest(".s1-et-head") as HTMLElement;
const items = () => [item("jan"), item("feb"), item("old", { disposition: "withdrawn" })];

describe("PRO-98: the tree only", () => {
  it("has no view switch, and a document's menu holds the five actions", async () => {
    render(<Page items={items()} />);
    await expandAll();
    expect(screen.queryByRole("button", { name: /By calculation line|By document type/ })).toBeNull();
    openMenu("jan.pdf");
    await screen.findByRole("menu");
    expect(screen.getAllByRole("menuitem").map((entry) => entry.textContent)).toEqual(["Add note", "Move to…", "Mark duplicate of…", "History", "Withdraw"]);
  });

  it("shows a row's type, status and issues, and sets a type still to be decided on the row", async () => {
    render(<Page items={[item("jan", { processingState: "blocked", haltReason: "Password protected", typeConfirmed: false, typeReviewBand: "needs_review" }), item("feb")]} />);
    await expandAll();
    const jan = screen.getByRole("button", { name: "jan.pdf" }).closest(".s1-et-doc") as HTMLElement;
    expect(within(jan).getByText("Natural gas bill")).toBeInTheDocument();
    expect(within(jan).getByText("Blocked")).toBeInTheDocument();
    expect(within(jan).getByText("Password protected")).toBeInTheDocument();
    choose(within(jan).getByLabelText("Set document type"), "Electricity bill");
    expect(within(jan).getByText("Electricity bill")).toBeInTheDocument();
  });

  it("adds a note under the row, and History lists it", async () => {
    render(<Page items={items()} />);
    await expandAll();
    openMenu("jan.pdf");
    await pick("Add note");
    fireEvent.change(screen.getByLabelText("Note on jan.pdf"), { target: { value: "Checked the meter" } });
    fireEvent.click(screen.getByRole("button", { name: "Save note" }));
    fireEvent.click(screen.getByRole("button", { name: "1 note" }));
    expect(screen.getByText("History")).toBeInTheDocument();
    expect(screen.getByText("Checked the meter")).toBeInTheDocument();
  });

  it("marks a duplicate through the menu and saves the relationship on that document only", async () => {
    const before = items();
    render(<Page items={before} />);
    await expandAll();
    openMenu("jan.pdf");
    await pick("Mark duplicate of…");
    choose(screen.getByLabelText("Mark jan.pdf as a duplicate of"), "feb");
    fireEvent.click(screen.getByRole("button", { name: "Mark" }));
    expect(screen.getByText("Duplicate of feb.pdf")).toBeInTheDocument();
    expect(changes).toHaveBeenCalledTimes(1);
    const after = changes.mock.calls[0][0] as EvidenceItem[];
    const saved = after.flatMap((next, at) => decisionFromEdit(before[at], next) ?? []);
    expect(saved).toEqual([{ documentId: "jan", relationships: [{ kind: "duplicate", otherDocumentId: "feb" }] }]);
  });

  it("withdraws from a row after a yes, and reinstates from Excluded documents", async () => {
    render(<Page items={items()} />);
    await expandAll();
    openMenu("jan.pdf");
    await pick("Withdraw");
    fireEvent.click(screen.getByRole("button", { name: "Withdraw" }));
    expect(changes.mock.lastCall?.[0].find((i: EvidenceItem) => i.documentId === "jan").disposition).toBe("withdrawn");
    openMenu("old.pdf");
    expect(await screen.findByRole("menuitem", { name: "History" })).toBeInTheDocument();
    await pick("Reinstate document");
    expect(changes.mock.lastCall?.[0].find((i: EvidenceItem) => i.documentId === "old").disposition).toBe("active");
  });

  it("filters the tree by the page's counts, and back", async () => {
    render(<Page items={[item("jan"), item("feb", { arrivedSinceLastVisit: true })]} />);
    await expandAll();
    const group = screen.getByRole("group", { name: "Show only" });
    const arrived = within(group).getByRole("button", { name: /New since last visit/ });
    fireEvent.click(arrived);
    expect(screen.getByRole("button", { name: "feb.pdf" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "jan.pdf" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Done line" })).toBeNull();
    expect(screen.queryByText("Scope 2")).toBeNull();
    fireEvent.click(arrived);
    expect(screen.getByRole("button", { name: "jan.pdf" })).toBeInTheDocument();
    fireEvent.click(within(group).getByRole("button", { name: /Blocked/ }));
    expect(screen.getByText("No files match Blocked.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear filter" }));
    expect(screen.getByRole("button", { name: "jan.pdf" })).toBeInTheDocument();
  });

  it("still filters by the facility states a facility choice has no name for", async () => {
    render(<Page items={[item("jan"), item("feb", { facilityState: "not_facility_scoped", facilityId: null, facilityName: null })]} />);
    await expandAll();
    choose(screen.getByLabelText("Facility"), "none");
    expect(screen.getByRole("button", { name: "feb.pdf" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "jan.pdf" })).toBeNull();
  });

  it("gives a long name in full on hover", async () => {
    render(<Page items={items()} />);
    await expandAll();
    expect(screen.getByRole("button", { name: "jan.pdf" })).toHaveAttribute("title", "jan.pdf");
  });
});

describe("PRO-77: sign-off on a calculation line's evidence", () => {
  const signed = (key: string, stale: boolean): SignoffState => ({
    target_type: "evidence_line",
    target_key: key,
    role: "reviewer",
    signed: true,
    by: { name: "Mia Osei", initials: "MO", user_id: null },
    at: "2026-12-27T12:00:00Z",
    stale,
    stale_reason: stale ? "values" : null,
    stale_parts: stale ? ["values"] : [],
  });

  it("offers Review only on a line that has values with none left to review", async () => {
    post.mockResolvedValue(signed(DONE.key, false));
    render(<Page items={items()} />);
    await expandAll();
    expect(within(lineHead("Done line")).getByRole("button", { name: /sign off as reviewer/ })).toBeInTheDocument();
    for (const label of ["Open line", "Empty line"]) expect(within(lineHead(label)).queryByRole("button", { name: /sign off/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /sign off as reviewer/ }));
    expect(post).toHaveBeenCalledWith({ type: "evidence_line", key: DONE.key }, "sign");
  });

  it("does not read the calculation panel's sign-off as the evidence's", async () => {
    render(<Page items={items()} states={[{ ...signed(DONE.key, false), target_type: "calc_line" }]} />);
    await expandAll();
    expect(within(lineHead("Done line")).queryByText(/Reviewed by/)).toBeNull();
  });

  it("keeps a stale sign-off on show, without Sign again while values wait", async () => {
    render(<Page items={items()} states={[signed(OPEN.key, true), signed(DONE.key, true)]} />);
    await expandAll();
    expect(within(lineHead("Open line")).getByText(/Reviewed by MO/)).toBeInTheDocument();
    expect(within(lineHead("Open line")).getByText("Needs review again")).toBeInTheDocument();
    expect(within(lineHead("Open line")).queryByRole("button", { name: /off again/ })).toBeNull();
    expect(within(lineHead("Done line")).getByRole("button", { name: /off again/ })).toBeInTheDocument();
  });

  it("offers no new sign-off under a facility filter, whose counts are part of the line's", async () => {
    render(<Page items={items()} facility="F1" />);
    await expandAll();
    expect(screen.queryByRole("button", { name: /sign off as reviewer/ })).toBeNull();
  });
});

const inTree = (change: (tree: EvidenceTree) => void) => {
  const tree = structuredClone(TREE);
  change(tree);
  return tree;
};
const serve = (tree: EvidenceTree, filtered: EvidenceTree = tree) => {
  mocks.byPath = { [`/engagements/${ENG}/evidence-tree`]: tree, [`/engagements/${ENG}/evidence-tree?facility_id=F1`]: filtered };
};
const lineOf = (tree: EvidenceTree, index: number) => tree.blocks.supporting.scopes[1].categories[0].level2s[0].lines[index];
const count = (name: RegExp) => within(screen.getByRole("group", { name: "Show only" })).getByRole("button", { name });

describe("PRO-98 review: the list's counts, filters and folders", () => {
  const uploads = (documents: TreeDocRow[]) =>
    inTree((tree) => {
      tree.blocks.supporting.client_uploads = {
        key: "supporting:client_uploads", label: "Uploaded by client", kind: "client_uploads", feedsCalculation: false,
        counts: counts(documents.length, 0, 0), documents, supersededDocuments: [],
      };
    });

  it("lists what the client uploaded in the server's folder, only while it holds files", async () => {
    serve(uploads([row("portal")]));
    const view = render(<Page items={[item("portal", { processingState: "blocked" })]} />);
    await expandAll();
    expect(screen.getByRole("button", { name: /Uploaded by client/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "portal.pdf" })).toBeInTheDocument();
    expect(requestRowsOf(uploads([row("portal")])).rows.has("portal")).toBe(true);
    fireEvent.click(count(/Blocked/));
    expect(screen.getByRole("button", { name: "portal.pdf" })).toBeInTheDocument();
    view.unmount();
    serve(uploads([]));
    render(<Page items={items()} />);
    await expandAll();
    expect(screen.queryByText("Uploaded by client")).toBeNull();
  });

  it("leaves the Summary tab as it is under a facility state filter", async () => {
    serve(inTree((tree) => void (tree.blocks.summary = [row("book")])));
    render(<Page items={[item("book"), item("jan", { facilityState: "not_facility_scoped", facilityId: null })]} />);
    await expandAll();
    choose(screen.getByLabelText("Facility"), "multiple");
    fireEvent.click(screen.getByRole("tab", { name: /Summary documents/ }));
    expect(screen.getByRole("button", { name: "book.pdf" })).toBeInTheDocument();
    expect(screen.queryByText(/No files match/)).toBeNull();
  });

  it("counts neither excluded documents nor another facility's", async () => {
    const all = inTree((tree) => void (tree.set_aside = [{ document_id: "dup", file_name: "dup.pdf", reason: "duplicate" }]));
    const one = inTree((tree) => {
      tree.set_aside = [];
      lineOf(tree, 1).documents = [];
    });
    serve(all, one);
    const arrived = { arrivedSinceLastVisit: true };
    const view = render(<Page items={[item("jan", arrived), item("feb", arrived), item("dup", arrived)]} />);
    await screen.findByRole("button", { name: "Expand all" });
    await vi.waitFor(() => expect(count(/New since last visit/)).toHaveTextContent(/^2/));
    view.unmount();
    render(<Page items={[item("jan", arrived), item("feb", { ...arrived, processingState: "blocked" })]} facility="F1" />);
    await screen.findByRole("button", { name: "Expand all" });
    await vi.waitFor(() => expect(count(/New since last visit/)).toHaveTextContent(/^1/));
    expect(count(/Blocked/)).toHaveTextContent(/^0/);
    fireEvent.click(count(/Blocked/));
    expect(screen.getByText("No files match Kent + Blocked.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear filter" }));
    expect(onFacility).toHaveBeenLastCalledWith(null);
    expect(screen.queryByText(/No files match/)).toBeNull();
  });

  it("keeps one title and one colour key on the filtered card, which the tab alone does not draw (PRO-170)", async () => {
    render(<Page items={[item("jan", { arrivedSinceLastVisit: true }), item("feb")]} />);
    await screen.findByRole("button", { name: "Expand all" });
    expect(screen.queryByRole("heading", { name: "Supporting evidence" })).toBeNull();
    expect(document.querySelectorAll(".s1-et-supp__legend")).toHaveLength(1);
    fireEvent.click(count(/New since last visit/));
    expect(screen.getAllByRole("heading", { name: "Supporting evidence" })).toHaveLength(1);
    expect(document.querySelectorAll(".s1-et-supp__legend")).toHaveLength(1);
    expect(document.querySelector(".s1-et-bar__meta")).toBeNull();
  });

  it("puts the folds back when a count's filter is cleared", async () => {
    render(<Page items={[item("jan", { arrivedSinceLastVisit: true }), item("feb")]} />);
    await screen.findByRole("button", { name: "Expand all" });
    fireEvent.click(screen.getByRole("button", { name: "Collapse all" }));
    fireEvent.click(count(/New since last visit/));
    expect(screen.getByRole("button", { name: "jan.pdf" })).toBeInTheDocument();
    fireEvent.click(count(/New since last visit/));
    expect(screen.queryByRole("button", { name: "jan.pdf" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Done line" })).toBeNull();
  });

  it("opens History from the menu however often it is chosen", async () => {
    render(<Page items={items()} />);
    await expandAll();
    for (let i = 0; i < 2; i += 1) {
      openMenu("jan.pdf");
      await pick("History");
    }
    expect(screen.getByText("History")).toBeInTheDocument();
  });

  it("keeps a half-typed note while History and Mark open on another row", async () => {
    render(<Page items={items()} />);
    await expandAll();
    openMenu("jan.pdf");
    await pick("Add note");
    fireEvent.change(screen.getByLabelText("Note on jan.pdf"), { target: { value: "half" } });
    openMenu("feb.pdf");
    await pick("History");
    openMenu("feb.pdf");
    await pick("Mark duplicate of…");
    expect(screen.getByLabelText("Note on jan.pdf")).toHaveValue("half");
  });

  it("offers no sign-off while a value needs more evidence", async () => {
    serve(inTree((tree) => void (lineOf(tree, 0).needsEvidence = 1)));
    render(<Page items={items()} />);
    await expandAll();
    expect(screen.queryByRole("button", { name: /sign off as reviewer/ })).toBeNull();
  });
});
