/* @vitest-environment jsdom */
/* PRO-180: the "Choose facility" list under a document offers the facilities Methodology review shows, also while the
 * company's list still waits for its Accept. */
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
import type { EvidenceTree, TreeDocRow } from "../api/evidenceTree";
import { engagementConfig } from "../fixtures/engagementConfig";
import { manufacturerEvidence } from "../fixtures/evidence/manufacturerEvidence";
import type { EvidenceItem } from "../types";
import { applyDocumentView } from "../utils/documentView";
import { choose, optionsOf, valueOf } from "./dropdown";

const ENG = "eng-1";
const LONG = "Ridgeback Cold Storage Annex 排放 ".repeat(6).trim();
const OFFERED = [
  { facilityId: "facility-quarry", name: "Quarry Road Depot" },
  { facilityId: "facility-annex", name: LONG },
];

const item: EvidenceItem = {
  ...manufacturerEvidence[0],
  documentId: "bill",
  filename: "bill.pdf",
  disposition: "active",
  processingState: "extracted",
  relationships: [],
  notes: [],
  detectedType: "Natural gas bill",
  typeConfirmed: true,
  typeReviewBand: null,
  facilityState: "unresolved",
  facilityId: null,
  facilityName: null,
};

const row = (facilityId: string | null): TreeDocRow => ({
  document_id: "bill",
  file_name: "bill.pdf",
  period_start: null,
  period_end: null,
  facility_id: facilityId,
  facility_name: "Quarry Rd",
  processing_status: "completed",
  detected_type: "Natural gas bill",
  also_in: [],
  value_family: "stationary",
  values: 1,
  accepted: 0,
  flags: [],
});

const none = { documents: 0, values: 0, accepted: 0, to_review: 0, issues: 0, pct_accepted: 0 };
const tree = (facilityId: string | null): EvidenceTree => ({
  blocks: {
    summary_counts: none,
    unassigned_counts: none,
    summary: [],
    unassigned: [],
    supporting: { unassigned: [row(facilityId)], unassigned_counts: { ...none, documents: 1 }, scopes: [] },
  },
  facilities: [],
  vehicle_groups: [],
  lines: [],
  set_aside: [],
});

beforeEach(() => {
  mocks.byPath = {
    [`/engagements/${ENG}/evidence-tree`]: tree(null),
    [`/engagements/${ENG}/methodology-review`]: {
      fields: [],
      catalog: [],
      groups: [],
      row_groups: [],
      facility_list: { state: "pending", signature: "s", facilities: OFFERED, excluded: [] },
    },
  };
});
afterEach(cleanup);

const saved = vi.fn();
function Page() {
  const [evidence, setEvidence] = useState([item]);
  const [open, setOpen] = useState<string[] | null>(null);
  return (
    <EvidenceWorkspace
      engagement={{ ...engagementConfig, engagementId: ENG, facilities: [] }}
      evidence={evidence}
      asks={[]}
      onSaveAsk={vi.fn()}
      onEvidenceChange={(update) =>
        setEvidence((cur) => {
          const next = update(cur).map((i) => (i.facilityId ? { ...i, facilitySource: "reviewer" as const } : i));
          saved(next);
          return next;
        })
      }
      onOpenExtraction={vi.fn()}
      tree={{
        openIds: open,
        onOpenIdsChange: setOpen,
        facilityId: null,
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

const show = async () => {
  render(<Page />);
  fireEvent.click(await screen.findByRole("button", { name: "Expand all" }));
  return (await screen.findByRole("button", { name: "bill.pdf" })).closest(".s1-et-doc") as HTMLElement;
};

describe("PRO-180: choosing a facility under a document", () => {
  it("offers the list that waits for Accept, saves the choice, and lets it be changed until the server places it", async () => {
    const doc = await show();
    const picker = await within(doc).findByLabelText("Set facility");
    expect(optionsOf(picker).map((o) => o.label)).toEqual(["Quarry Road Depot", LONG]);
    choose(picker, "facility-annex");
    expect(saved.mock.lastCall?.[0][0]).toMatchObject({ facilityId: "facility-annex", facilityName: LONG, facilityState: "resolved" });
    // The row prints its own name; the choice shows in the picker, which stays.
    expect(within(doc).getByText("Quarry Rd")).toHaveClass("s1-chip");
    const again = within(doc).getByLabelText("Set facility");
    expect(valueOf(again)).toBe("facility-annex");
    choose(again, "facility-quarry");
    expect(saved.mock.lastCall?.[0][0]).toMatchObject({ facilityId: "facility-quarry" });
  });

  it("shows no picker on a document the server already placed", async () => {
    mocks.byPath[`/engagements/${ENG}/evidence-tree`] = tree("facility-quarry");
    const doc = await show();
    expect(within(doc).getByText("Quarry Rd")).toHaveClass("s1-chip");
    expect(within(doc).queryByLabelText("Set facility")).toBeNull();
    expect(within(doc).queryByText("Not yet known")).toBeNull();
  });

  it("shows a saved choice of a waiting facility, and matches nothing against the waiting list", () => {
    const facts = new Map();
    const [chosen] = applyDocumentView([item], facts, { bill: { documentId: "bill", facilityId: "facility-quarry" } }, [], null, OFFERED);
    expect(chosen).toMatchObject({ facilityState: "resolved", facilityName: "Quarry Road Depot", facilitySource: "reviewer" });
    expect(applyDocumentView([item], facts, {}, [], null, OFFERED)[0].facilityState).toBe("unresolved");
  });
});
