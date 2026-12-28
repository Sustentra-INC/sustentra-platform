/* @vitest-environment jsdom */
/* PRO-98: Supporting documents is the tree only. What the By document type view had is on the tree's rows,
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
import type { CalculationLine, EvidenceTree, TreeDocRow } from "../api/evidenceTree";
import { engagementConfig } from "../fixtures/engagementConfig";
import { manufacturerEvidence } from "../fixtures/evidence/manufacturerEvidence";
import type { EvidenceItem } from "../types";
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

const changes = vi.fn();
function Page({ items, facility = null }: { items: EvidenceItem[]; facility?: string | null }) {
  const [evidence, setEvidence] = useState(items);
  const [open, setOpen] = useState<string[] | null>(null);
  return (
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
          onFacilityChange: vi.fn(),
          onOpenSchedule: vi.fn(),
          onMovePlacement: vi.fn(),
          onCreateLine: vi.fn(),
          onRenameLine: vi.fn(),
          onDeleteLine: vi.fn(),
        }}
      />
  );
}

beforeEach(() => {
  mocks.byPath = { [`/engagements/${ENG}/evidence-tree`]: TREE, [`/engagements/${ENG}/evidence-tree?facility_id=F1`]: TREE };
  changes.mockClear();
});
afterEach(cleanup);

const expandAll = async () => {
  await screen.findByRole("button", { name: "Expand all" });
  fireEvent.click(screen.getByRole("button", { name: "Expand all" }));
};
const openMenu = (name: string) => fireEvent.click(screen.getByRole("button", { name: `Actions for ${name}` }));
const pick = async (label: string) => fireEvent.click(await screen.findByRole("menuitem", { name: label }));
const items = () => [item("jan"), item("feb"), item("old", { disposition: "withdrawn" })];

describe("PRO-98: the tree only", () => {
  it("has no view switch, and a document's menu holds every action the other view had", async () => {
    render(<Page items={items()} />);
    await expandAll();
    expect(screen.queryByRole("button", { name: /By calculation line|By document type/ })).toBeNull();
    openMenu("jan.pdf");
    for (const label of ["Move to…", "Set type", "Set facility", "Add note", "Mark duplicate of…", "Mark supersedes…", "Answers request", "History", "Withdraw"]) {
      expect(await screen.findByRole("menuitem", { name: label })).toBeInTheDocument();
    }
  });

  it("shows a row's type, status and issues, and sets its type from the menu", async () => {
    render(<Page items={[item("jan", { processingState: "blocked", haltReason: "Password protected" }), item("feb")]} />);
    await expandAll();
    const jan = screen.getByRole("button", { name: "jan.pdf" }).closest(".s1-et-doc") as HTMLElement;
    expect(within(jan).getByText("Natural gas bill")).toBeInTheDocument();
    expect(within(jan).getByText("Blocked")).toBeInTheDocument();
    expect(within(jan).getByText("Password protected")).toBeInTheDocument();
    openMenu("jan.pdf");
    await pick("Set type");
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

  it("marks a duplicate from the row", async () => {
    render(<Page items={items()} />);
    await expandAll();
    openMenu("jan.pdf");
    await pick("Mark duplicate of…");
    choose(screen.getByLabelText("Mark jan.pdf as a duplicate of"), "feb");
    fireEvent.click(screen.getByRole("button", { name: "Mark" }));
    expect(screen.getByText("Duplicate of feb.pdf")).toBeInTheDocument();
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
    await screen.findByRole("button", { name: "Expand all" });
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
