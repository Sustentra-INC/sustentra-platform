/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SignOffContext } from "../components/SignOff";

const mocks = vi.hoisted(() => ({ byPath: {} as Record<string, unknown>, calls: [] as { path: string; options?: { method?: string; body?: unknown } }[] }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string, options?: { method?: string; body?: unknown }) => {
    mocks.calls.push({ path, options });
    const value = mocks.byPath[path];
    return value instanceof Error ? Promise.reject(value) : Promise.resolve(value ?? {});
  }),
}));

import { ApiError } from "../../../lib/api";
import { isGeneralKey, type CalculationLine, type ScheduleHistoryEntry, type EvidenceTree as TreeData, type LineSchedule, type TreeDocRow } from "../api/evidenceTree";
import { engagementFromBackend, engagementToBackend } from "../api/engagements";
import { EvidenceTabs, EvidenceTree, type EvidenceTreeProps } from "../components/EvidenceTree";
import { EvidenceWorkspace } from "../components/EvidenceWorkspace";
import { AssignTaskProvider } from "../../tasks/AssignTaskContext";
import { SupportingSchedule } from "../components/SupportingSchedule";
import { resultsViewForLine, scheduleViewForLine } from "../pages/lineLinks";
import { engagementConfig } from "../fixtures/engagementConfig";
import { manufacturerEvidence } from "../fixtures/evidence/manufacturerEvidence";
import type { EngagementConfig } from "../types";
import { choose as pickOption, optionsOf } from "./dropdown";

const ENG = "eng-1";
const TREE_PATH = `/engagements/${ENG}/evidence-tree`;

const doc = (id: string, over: Partial<TreeDocRow> = {}): TreeDocRow => ({
  document_id: id,
  file_name: `${id}.pdf`,
  period_start: "2025-01-01",
  period_end: "2025-01-31",
  facility_id: "FAC-KC01",
  facility_name: "Kent",
  processing_status: "completed",
  detected_type: "Natural gas bill",
  also_in: [],
  value_family: "stationary",
  values: 4,
  accepted: 2,
  flags: [],
  ...over,
});

const counts = (documents: number, accepted: number, values: number) => ({
  documents,
  values,
  accepted,
  to_review: values - accepted,
  issues: 0,
  pct_accepted: values ? Math.floor((accepted / values) * 100) : 0,
});

const line = (key: string, label: string, over: Partial<CalculationLine> = {}): CalculationLine => ({
  key,
  scope: "s1",
  category: "stationary",
  level2: "natural-gas",
  level2_label: "Natural gas",
  anchor_kind: "facility",
  anchor_id: key.split(":")[3].toUpperCase(),
  label,
  facility_id: null,
  created_by_user: false,
  ...over,
});

const KENT = line("s1:stationary:natural-gas:fac-kc01", "Kent", { family: "stationary" });
const PLANT = line("s1:stationary:natural-gas:fac-pl02", "Plant 2", { created_by_user: true, family: "stationary", created_by_name: "Jane Park", created_at: "2025-11-04T12:00:00Z" });
const ELEC = line("s2:purchased_energy:electricity:fac-kc01", "Kent", { scope: "s2", category: "purchased_energy", level2: "electricity", level2_label: "Electricity", family: "electricity" });

const TREE: TreeData = {
  blocks: {
    summary_counts: counts(1, 0, 0),
    unassigned_counts: counts(1, 0, 0),
    summary: [doc("workbook", { file_name: "GHG workbook.xlsx", detected_type: "Inventory workbook", values: 0, accepted: 0 })],
    unassigned: [doc("scan", { file_name: "scan-001.pdf", processing_status: "failed", detected_type: null, facility_id: null, facility_name: null, values: 0, accepted: 0 })],
    supporting: {
      scopes: [
        {
          scope: "s1",
          label: "Scope 1",
          counts: counts(3, 4, 12),
          categories: [
            {
              category: "stationary",
              label: "Stationary combustion",
              counts: counts(3, 4, 12),
              level2s: [
                {
                  level2: "natural-gas",
                  label: "Natural gas",
                  counts: counts(3, 4, 12),
                  lines: [
                    { line: KENT, counts: counts(2, 3, 8), documents: [doc("jan", { also_in: [ELEC.key] }), doc("feb", { facility_id: "FAC-PL02", facility_name: "Plant 2" })] },
                    { line: PLANT, counts: counts(1, 1, 4), documents: [doc("mar", { facility_id: "FAC-PL02", facility_name: "Plant 2" })] },
                  ],
                },
              ],
            },
          ],
        },
        {
          scope: "s2",
          label: "Scope 2",
          counts: counts(1, 0, 4),
          categories: [
            {
              category: "purchased_energy",
              label: "Purchased energy",
              counts: counts(1, 0, 4),
              level2s: [{ level2: "electricity", label: "Electricity", counts: counts(1, 0, 4), lines: [{ line: ELEC, counts: counts(1, 0, 4), documents: [doc("jan", { also_in: [KENT.key] })] }] }],
            },
          ],
        },
      ],
      unassigned: [],
    },
  },
  facilities: [
    { facility_id: "FAC-KC01", name: "Kent" },
    { facility_id: "FAC-PL02", name: "Plant 2" },
  ],
  vehicle_groups: [{ anchor_id: "vg-fleet-a", label: "Fleet A (diesel)", fuel: "Diesel" }],
  lines: [KENT, PLANT, ELEC],
  set_aside: [{ document_id: "old", file_name: "old-bill.pdf", reason: "Replaced by a newer bill" }],
};

const ENGAGEMENT: EngagementConfig = {
  ...engagementConfig,
  engagementId: ENG,
  facilities: [
    { facilityId: "FAC-KC01", name: "Kent" },
    { facilityId: "FAC-PL02", name: "Plant 2" },
    { facilityId: "FAC-NW03", name: "North works" },
  ],
  evidenceLines: [{ key: PLANT.key, scope: "s1", category: "stationary", level2_label: "Natural gas", anchor_kind: "facility", anchor_id: "FAC-PL02", label: "Plant 2" }],
};

function Harness({ tab: firstTab = "supporting", ...over }: Partial<EvidenceTreeProps> = {}) {
  const [open, setOpen] = useState<string[] | null>(null);
  const [tab, setTab] = useState(firstTab);
  return (
    <>
      <EvidenceTabs tab={tab} onTabChange={setTab} />
    <EvidenceTree
      tab={tab}
      onTabChange={setTab}
      engagement={ENGAGEMENT}
      reloadKey="a"
      facilityId={null}
      onFacilityChange={vi.fn()}
      openIds={open}
      onOpenIdsChange={setOpen}
      onOpenExtraction={vi.fn()}
      onAddToRequest={vi.fn()}
      onOpenSchedule={vi.fn()}
      onMovePlacement={vi.fn().mockResolvedValue(undefined)}
      onCreateLine={vi.fn().mockResolvedValue(undefined)}
      onRenameLine={vi.fn().mockResolvedValue(undefined)}
      onDeleteLine={vi.fn().mockResolvedValue(0)}
      writesEnabled
      {...over}
    />
    </>
  );
}

beforeEach(() => {
  mocks.byPath = { [TREE_PATH]: TREE };
  mocks.calls = [];
});

const expandAll = async () => {
  await screen.findByRole("button", { name: "Expand all" });
  fireEvent.click(screen.getByRole("button", { name: "Expand all" }));
};

describe("the Evidence tree", () => {
  it("closes everything and opens it again with arrows pointing the way they fold", async () => {
    render(<Harness />);
    await expandAll();
    const open = () => [...document.querySelectorAll("[aria-expanded]")].map((el) => el.getAttribute("aria-expanded"));
    // React numbers the icon masks anew on each draw.
    const rows = () => document.querySelector('[role="tabpanel"]')!.innerHTML.replace(/m_r_\w+_/g, "mask");
    const before = [open(), rows()];
    fireEvent.click(screen.getByRole("button", { name: "Collapse all" }));
    expect(screen.queryByText("Stationary combustion")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Expand all" }));
    expect([open(), rows()]).toEqual(before);
    // The top arrow starts at the top edge: "M8 8" points up, away from the middle; "M8 4" points down, into it.
    const drawn = (name: string) => screen.getByRole("button", { name }).querySelector("path")!.getAttribute("d");
    expect(drawn("Expand all")).toBe("M8 8l4-4 4 4M8 16l4 4 4-4");
    expect(drawn("Collapse all")).toBe("M8 4l4 4 4-4M8 20l4-4 4 4");
  });

  it("shows the three blocks, the scopes, document counts and % accepted", async () => {
    render(<Harness />);
    // two tabs; Supporting evidence is selected, with Block 2 above its scopes
    expect(await screen.findByRole("tab", { name: "Summary documents and workbook" })).toHaveAttribute("aria-selected", "false");
    expect(screen.getByRole("tab", { name: "Supporting evidence" })).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByText("Company-level methodology and calculation documents")).toBeNull();
    expect(screen.getByText("Unassigned documents")).toBeInTheDocument();
    expect(screen.getByText("System could not identify these")).toBeInTheDocument();
    expect(screen.getByText("Scope 1")).toBeInTheDocument();
    expect(screen.getByText("Scope 2")).toBeInTheDocument();
    await expandAll();
    const category = screen.getByText("Stationary combustion").closest("section") as HTMLElement;
    const head = category.querySelector(".s1-et-head") as HTMLElement;
    expect(within(head).getByText("3 documents")).toBeInTheDocument();
    expect(within(head).getByText("33% accepted")).toBeInTheDocument();
    expect(screen.getAllByText("1 document").length).toBeGreaterThan(0);
    expect(screen.getByText("Added by J. Park \u00b7 Nov 4")).toBeInTheDocument();
    expect(screen.queryByText(/Also in /)).toBeNull();
    expect(screen.getByText("Excluded documents")).toBeInTheDocument();
  });

  it("says why an exact copy is set aside, with the original's name opening that document", async () => {
    const original = "FresnoDC_Gas_2025-07.pdf";
    mocks.byPath = {
      [TREE_PATH]: {
        ...TREE,
        set_aside: [
          {
            document_id: "copy",
            file_name: "EDGE_duplicate_Fresno_gas_bill_July_copy.pdf",
            reason: "duplicate",
            reason_text: `Exact copy of ${original}`,
            duplicate_of: { document_id: "orig", file_name: original, exact: true },
          },
          { document_id: "old", file_name: "old-bill.pdf", reason: "withdrawn" },
        ],
      },
    };
    const onOpenExtraction = vi.fn();
    render(<Harness onOpenExtraction={onOpenExtraction} />);
    const title = await screen.findByText("Excluded documents");
    await expandAll();
    const section = title.closest("section") as HTMLElement;
    expect(within(section).getByText("Exact copy of", { exact: false })).toBeInTheDocument();
    expect(within(section).getByText("withdrawn")).toBeInTheDocument(); // no reason_text: the reason as before
    fireEvent.click(within(section).getByRole("button", { name: original }));
    expect(onOpenExtraction).toHaveBeenCalledWith("orig");
  });

  it("shows Excluded documents with None yet when nothing is excluded", async () => {
    mocks.byPath = { [TREE_PATH]: { ...TREE, set_aside: [] } };
    render(<Harness />);
    const title = await screen.findByText("Excluded documents");
    await expandAll();
    expect(within(title.closest("section") as HTMLElement).getByText("None yet")).toBeInTheDocument();
  });

  it("draws no bar segment for a zero count, so an empty row shows no coloured stubs", async () => {
    render(<Harness />);
    await screen.findByRole("button", { name: "Expand all" });
    const bars = Array.from(document.querySelectorAll(".s1-et-bar-track"));
    expect(bars.length).toBeGreaterThan(0);
    for (const bar of bars) {
      for (const seg of Array.from(bar.querySelectorAll(".s1-ws-gr__seg")) as HTMLElement[]) {
        expect(Number(seg.style.flexGrow)).toBeGreaterThan(0);
      }
    }
    // Purchased energy has 0 accepted values and no issues: only its to-review segment may exist.
    const energy = screen.getByText("Purchased energy").closest("section") as HTMLElement;
    expect(energy.querySelector(".s1-et-bar-track .s1-ws-gr__seg--open")).not.toBeNull();
    expect(energy.querySelector(".s1-et-bar-track .s1-ws-gr__seg--resolved")).toBeNull();
    expect(energy.querySelector(".s1-et-bar-track .s1-ws-gr__seg--blocking")).toBeNull();
  });

  it("opens a document from its row, for the line the row sits on", async () => {
    const onOpenExtraction = vi.fn();
    render(<Harness onOpenExtraction={onOpenExtraction} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "scan-001.pdf" }));
    expect(onOpenExtraction).toHaveBeenCalledWith("scan", undefined);
  });

  it("opens a line's supporting schedule from its icon", async () => {
    const onOpenSchedule = vi.fn();
    render(<Harness onOpenSchedule={onOpenSchedule} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "Open data point review for Natural gas · Kent" }));
    expect(onOpenSchedule).toHaveBeenCalledWith(KENT.key);
  });

  it("draws the Move and New fuel dialogs as it always has", async () => {
    // Generated ids depend on test order; swap them for a fixed placeholder before snapshotting.
    const stable = (node: Element | null) => {
      const copy = node!.cloneNode(true) as Element;
      for (const el of [copy, ...Array.from(copy.querySelectorAll("*"))]) {
        for (const attr of Array.from(el.attributes)) {
          if (/_r_[a-z0-9]+_/.test(attr.value)) el.setAttribute(attr.name, attr.value.replace(/_r_[a-z0-9]+_/g, "ID"));
        }
      }
      return copy;
    };
    render(<Harness />);
    await expandAll();
    const row = screen.getByRole("button", { name: "feb.pdf" }).closest(".s1-et-doc") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Actions for feb.pdf" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Move to…" }));
    const move = screen.getByRole("dialog", { name: "Move to…" });
    expect(stable(move.closest(".s1-modal-scrim"))).toMatchSnapshot("move dialog");
    fireEvent.click(within(move).getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getAllByRole("button", { name: "New fuel" })[0]);
    expect(stable(screen.getByRole("dialog", { name: "New fuel" }).closest(".s1-modal-scrim"))).toMatchSnapshot("new fuel dialog");
  });

  it("asks before a move that changes a calculation, then saves it once", async () => {
    const onMovePlacement = vi.fn().mockResolvedValue(undefined);
    render(<Harness onMovePlacement={onMovePlacement} />);
    await expandAll();
    const row = screen.getByRole("button", { name: "feb.pdf" }).closest(".s1-et-doc") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Actions for feb.pdf" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Move to…" }));
    const dialog = screen.getByRole("dialog", { name: "Move to…" });
    pickOption(within(dialog).getByLabelText("Move to"), PLANT.key);
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    expect(screen.getByRole("alert")).toHaveTextContent("4 values move from Natural gas · Kent to Natural gas · Plant 2. Both lines' calculations change.");
    expect(onMovePlacement).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirm move" }));
    await waitFor(() => expect(onMovePlacement).toHaveBeenCalledWith("feb", { from: KENT.key, to: PLANT.key }));
  });

  it("shows the server's General folders: their label, the no-calculation hint, and moves into one by its key (S-03)", async () => {
    const withGeneral = structuredClone(TREE);
    const [s1, s2] = withGeneral.blocks.supporting.scopes;
    s1.categories[0].general = { key: "stationary:general", label: "Other stationary", kind: "general", feedsCalculation: false, counts: counts(1, 0, 0), documents: [doc("loose", { values: 0, accepted: 0 })] };
    s2.categories[0].general = { key: "purchased_energy:general", label: "Unassigned", kind: "general", feedsCalculation: true, counts: counts(1, 0, 0), documents: [doc("heat", { values: 0, accepted: 0 })] };
    mocks.byPath = { [TREE_PATH]: withGeneral };
    const onMovePlacement = vi.fn().mockResolvedValue(undefined);
    render(<Harness onMovePlacement={onMovePlacement} />);
    await expandAll();
    const stationary = screen.getByText("Other stationary").closest(".s1-et-head") as HTMLElement;
    expect(within(stationary).getByText("Doesn't feed the calculation")).toBeInTheDocument();
    const purchased = screen.getAllByText("Unassigned").map((el) => el.closest(".s1-et-head") as HTMLElement).find(Boolean)!;
    expect(within(purchased).queryByText("Doesn't feed the calculation")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Actions for scan-001.pdf" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Move to…" }));
    const dialog = screen.getByRole("dialog", { name: "Move to…" });
    expect(optionsOf(within(dialog).getByLabelText("Move to"))).toContainEqual(expect.objectContaining({ value: "stationary:general", label: "Scope 1 › Stationary combustion › Other stationary" }));
    pickOption(within(dialog).getByLabelText("Move to"), "stationary:general");
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    await waitFor(() => expect(onMovePlacement).toHaveBeenCalledWith("scan", { from: "block:unassigned", to: "stationary:general" }));
  });

  it("shows a category's Unassigned folder only while it holds documents, and keeps it as a place to move to (PRO-122)", async () => {
    const empty = structuredClone(TREE);
    empty.blocks.supporting.scopes[0].categories[0].general = { key: "stationary:general", label: "Unassigned", kind: "general", feedsCalculation: false, counts: counts(0, 0, 0), documents: [] };
    mocks.byPath = { [TREE_PATH]: empty };
    render(<Harness />);
    await expandAll();
    expect(screen.queryByText("Unassigned")).toBeNull();
    expect(screen.queryByText("No documents in this folder yet.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Actions for scan-001.pdf" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Move to…" }));
    const dialog = screen.getByRole("dialog", { name: "Move to…" });
    expect(optionsOf(within(dialog).getByLabelText("Move to"))).toContainEqual(expect.objectContaining({ value: "stationary:general", label: "Scope 1 › Stationary combustion › Unassigned" }));
  });

  it("shows contractual documents under the instrument type, with no Level 3 and no new line (PRO-122)", async () => {
    const PPA = line("s2:contractual:ppas:company", "Company-wide", { scope: "s2", category: "contractual", level2: "ppas", level2_label: "PPAs", anchor_kind: "company", anchor_id: "company", created_by_user: true });
    const tree = structuredClone(TREE);
    tree.lines.push(PPA);
    tree.blocks.supporting.scopes[1].categories.push({
      category: "contractual", label: "Contractual instruments", counts: counts(1, 0, 0),
      level2s: [{ level2: "ppas", label: "PPAs", counts: counts(1, 0, 0), lines: [{ line: PPA, counts: counts(1, 0, 0), documents: [doc("ppa", { values: 0, accepted: 0 })] }] }],
    });
    mocks.byPath = { [TREE_PATH]: tree };
    const onOpenSchedule = vi.fn();
    render(<Harness onOpenSchedule={onOpenSchedule} />);
    await expandAll();
    expect(screen.getByRole("button", { name: "ppa.pdf" })).toBeInTheDocument();
    expect(screen.queryByText("Company-wide")).toBeNull();
    expect(screen.queryByRole("button", { name: "New calculation line in PPAs" })).toBeNull();
    expect(screen.getByRole("button", { name: "New calculation line in Natural gas" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open data point review for PPAs" }));
    expect(onOpenSchedule).toHaveBeenCalledWith(PPA.key);
    fireEvent.click(screen.getByRole("button", { name: "Actions for scan-001.pdf" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Move to…" }));
    const dialog = screen.getByRole("dialog", { name: "Move to…" });
    expect(optionsOf(within(dialog).getByLabelText("Move to"))).toContainEqual(expect.objectContaining({ value: PPA.key, label: "PPAs" }));
  });

  it("offers the reviewer sign-off on a company-wide contractual line once its values are accepted (PRO-77)", async () => {
    const PPA = line("s2:contractual:ppas:company", "Company-wide", { scope: "s2", category: "contractual", level2: "ppas", level2_label: "PPAs", anchor_kind: "company", anchor_id: "company", created_by_user: true });
    const tree = structuredClone(TREE);
    tree.lines.push(PPA);
    tree.blocks.supporting.scopes[1].categories.push({
      category: "contractual", label: "Contractual instruments", counts: counts(1, 2, 2),
      level2s: [{ level2: "ppas", label: "PPAs", counts: counts(1, 2, 2), lines: [{ line: PPA, counts: counts(1, 2, 2), documents: [doc("ppa", { values: 2, accepted: 2 })] }] }],
    });
    mocks.byPath = { [TREE_PATH]: tree };
    const post = vi.fn().mockResolvedValue({ target_type: "evidence_line", target_key: PPA.key, signed: true });
    render(
      <SignOffContext.Provider value={{ states: new Map(), readOnly: null, post, onState: vi.fn(), refresh: vi.fn(), onArchived: vi.fn(), onEngagementGone: vi.fn(), onForbidden: vi.fn() }}>
        <Harness />
      </SignOffContext.Provider>
    );
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "Review PPAs: sign off as reviewer" }));
    expect(post).toHaveBeenCalledWith({ type: "evidence_line", key: PPA.key }, "sign");
  });

  it("keeps the Level 3 row of a contractual line that sits on a facility (PRO-122)", async () => {
    const onSite = line("s2:contractual:ppas:fac-kc01", "Kent solar", { scope: "s2", category: "contractual", level2: "ppas", level2_label: "PPAs" });
    const tree = structuredClone(TREE);
    tree.lines.push(onSite);
    tree.blocks.supporting.scopes[1].categories.push({
      category: "contractual", label: "Contractual instruments", counts: counts(1, 0, 0),
      level2s: [{ level2: "ppas", label: "PPAs", counts: counts(1, 0, 0), lines: [{ line: onSite, counts: counts(1, 0, 0), documents: [doc("ppa", { values: 0, accepted: 0 })] }] }],
    });
    mocks.byPath = { [TREE_PATH]: tree };
    render(<Harness />);
    await expandAll();
    expect(screen.getByText("Kent solar")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open data point review for PPAs · Kent solar" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New calculation line in PPAs" })).toBeNull();
  });

  it("offers no New fuel in a locked category, and still offers it in the others", async () => {
    const locked = structuredClone(TREE);
    locked.blocks.supporting.scopes[0].categories[0].locked = true;
    mocks.byPath = { [TREE_PATH]: TREE };
    const { unmount } = render(<Harness />);
    await expandAll();
    const before = screen.getAllByRole("button", { name: "New fuel" }).length;
    const open = (label: string) => within(screen.getByText(label).closest("section") as HTMLElement).queryAllByRole("button", { name: "New fuel" });
    expect(open("Stationary combustion")).toHaveLength(1);
    unmount();
    mocks.byPath = { [TREE_PATH]: locked };
    render(<Harness />);
    await expandAll();
    expect(open("Stationary combustion")).toHaveLength(0);
    expect(screen.queryAllByRole("button", { name: "New fuel" })).toHaveLength(before - 1);
  });

  it("names each category's own Level 2 on its add button and window (flag 43)", async () => {
    mocks.byPath = { [TREE_PATH]: TREE };
    render(<Harness />);
    await expandAll();
    const category = screen.getByText("Purchased energy").closest("section") as HTMLElement;
    fireEvent.click(within(category).getByRole("button", { name: "New energy type" }));
    const dialog = screen.getByRole("dialog", { name: "New energy type" });
    expect(within(dialog).getByLabelText("Energy type name")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Add energy type" })).toBeInTheDocument();
  });

  it("says a locked category is not in scope: no counts, no bar, no 0%, no review on its lines (S-04)", async () => {
    const locked = structuredClone(TREE);
    locked.blocks.supporting.scopes[0].categories[0].locked = true;
    mocks.byPath = { [TREE_PATH]: locked };
    render(<Harness />);
    await expandAll();
    const head = screen.getByText("Stationary combustion").closest(".s1-et-head") as HTMLElement;
    expect(within(head).getByText("Not in scope for this engagement")).toBeInTheDocument();
    expect(within(head).queryByText(/% accepted/)).toBeNull();
    expect(within(head).queryByText(/documents?$/)).toBeNull();
    // Under it, its fuel and lines show no count, bar or % (the category's row says it), and no review.
    const fuel = screen.getByText("Natural gas").closest(".s1-et-head") as HTMLElement;
    expect(within(fuel).queryByText(/% accepted/)).toBeNull();
    expect(within(fuel).queryByText(/documents?$/)).toBeNull();
    const kent = screen.getAllByText(KENT.label).map((el) => el.closest(".s1-et-head")).find(Boolean) as HTMLElement;
    expect(within(kent).queryByText(/documents?$/)).toBeNull();
    expect(kent.querySelector(".s1-et-bar-track")).toBeNull();
    expect(screen.queryByRole("button", { name: /^Open data point review for Natural gas/ })).toBeNull();
    // A category in scope is as before.
    const purchased = screen.getByText("Purchased energy").closest(".s1-et-head") as HTMLElement;
    expect(within(purchased).getByText(/% accepted/)).toBeInTheDocument();
  });

  it("moves between blocks without asking", async () => {
    const onMovePlacement = vi.fn().mockResolvedValue(undefined);
    render(<Harness onMovePlacement={onMovePlacement} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "Actions for scan-001.pdf" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Move to…" }));
    const dialog = screen.getByRole("dialog", { name: "Move to…" });
    pickOption(within(dialog).getByLabelText("Move to"), "supporting:unassigned");
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    await waitFor(() => expect(onMovePlacement).toHaveBeenCalledWith("scan", { from: "block:unassigned", to: "supporting:unassigned" }));
  });

  it("adds a calculation line through the server action", async () => {
    const onCreateLine = vi.fn().mockResolvedValue(undefined);
    render(<Harness onCreateLine={onCreateLine} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "New calculation line in Natural gas" }));
    const dialog = screen.getByRole("dialog", { name: "New calculation line in Natural gas" });
    pickOption(within(dialog).getByLabelText("Calculation line"), "FAC-NW03");
    fireEvent.click(within(dialog).getByRole("button", { name: "Add line" }));
    await waitFor(() =>
      expect(onCreateLine).toHaveBeenCalledWith({
        scope: "s1", category: "stationary", level2_label: "Natural gas", anchor_kind: "facility", anchor_id: "FAC-NW03", label: "North works",
      })
    );
  });

  it("PRO-55: with no facility list, the window's button opens Methodology review and says so", async () => {
    const onOpenMethodology = vi.fn();
    render(<Harness engagement={{ ...ENGAGEMENT, facilities: [] }} onOpenMethodology={onOpenMethodology} />);
    await expandAll();
    const category = screen.getByText("Purchased energy").closest("section") as HTMLElement;
    fireEvent.click(within(category).getByRole("button", { name: "New energy type" }));
    const dialog = screen.getByRole("dialog", { name: "New energy type" });
    expect(dialog).toHaveTextContent("Accept the company's facility list in Methodology review first");
    expect(within(dialog).queryByRole("button", { name: "Open Engagement setup" })).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Open Methodology review" }));
    expect(onOpenMethodology).toHaveBeenCalledTimes(1);
  });

  it("shows the server's message when a line is refused", async () => {
    const onCreateLine = vi.fn().mockRejectedValue(new ApiError(422, "The system already creates this line.", null, null));
    render(<Harness onCreateLine={onCreateLine} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "New calculation line in Natural gas" }));
    const dialog = screen.getByRole("dialog", { name: "New calculation line in Natural gas" });
    pickOption(within(dialog).getByLabelText("Calculation line"), "FAC-NW03");
    fireEvent.click(within(dialog).getByRole("button", { name: "Add line" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("The system already creates this line.");
  });

  it("deletes only a reviewer's own line, and says its documents move to Unassigned", async () => {
    const onDeleteLine = vi.fn().mockResolvedValue(2);
    render(<Harness onDeleteLine={onDeleteLine} />);
    await expandAll();
    // The system line has no menu; the reviewer's line has Rename and Delete.
    expect(screen.queryByRole("button", { name: "Actions for Natural gas · Kent" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Actions for Natural gas · Plant 2" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent(/Its \d+ documents? moves? to Unassigned supporting evidence|No documents are on this line/);
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete line" }));
    await waitFor(() => expect(onDeleteLine).toHaveBeenCalledWith(expect.objectContaining({ key: PLANT.key })));
  });

  it("renames a reviewer's own line", async () => {
    const onRenameLine = vi.fn().mockResolvedValue(undefined);
    render(<Harness onRenameLine={onRenameLine} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "Actions for Natural gas · Plant 2" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Rename" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Line name"), { target: { value: "Plant 2 boilers" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Rename" }));
    await waitFor(() => expect(onRenameLine).toHaveBeenCalledWith(expect.objectContaining({ key: PLANT.key }), "Plant 2 boilers"));
  });

  it("filters by facility through the server, which recounts, and opens the matches", async () => {
    const filteredTree: TreeData = {
      ...TREE,
      blocks: {
        summary: [],
        unassigned: [],
        supporting: {
          scopes: [{ ...TREE.blocks.supporting.scopes[0], counts: counts(1, 1, 4), categories: [{ ...TREE.blocks.supporting.scopes[0].categories[0], counts: counts(1, 1, 4), level2s: [{ ...TREE.blocks.supporting.scopes[0].categories[0].level2s[0], counts: counts(1, 1, 4), lines: [{ line: PLANT, counts: counts(1, 1, 4), documents: [doc("mar")] }] }] }] }],
          unassigned: [],
        },
      },
      set_aside: [],
    };
    mocks.byPath = { [TREE_PATH]: TREE, [`${TREE_PATH}?facility_id=FAC-PL02`]: filteredTree };
    const ids: string[][] = [];
    function Filtered() {
      const [facility, setFacility] = useState<string | null>(null);
      const [open, setOpen] = useState<string[] | null>(null);
      return <Harness facilityId={facility} onFacilityChange={setFacility} openIds={open} onOpenIdsChange={(n) => { ids.push(n); setOpen(n); }} />;
    }
    render(<Filtered />);
    await screen.findByRole("button", { name: "Expand all" });
    // Open the Dropdown and select a facility option
    fireEvent.click(screen.getByLabelText("Facility"));
    fireEvent.click(screen.getByRole("option", { name: "Plant 2" }));
    expect(await screen.findByRole("button", { name: "mar.pdf" })).toBeInTheDocument();
    expect(mocks.calls.some((c) => c.path === `${TREE_PATH}?facility_id=FAC-PL02`)).toBe(true);
    expect(screen.queryByRole("button", { name: "feb.pdf" })).toBeNull();
    expect(screen.queryByText("Scope 2")).toBeNull();
    expect(screen.queryByText("Company-level methodology and calculation documents")).toBeNull();
    // The counts are the server's, and a row can still be closed while the filter is on.
    expect(screen.getAllByText("25% accepted").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Scope 1" }));
    expect(screen.getByRole("button", { name: "Scope 1" })).toHaveAttribute("aria-expanded", "false");
  });

  it("names the documents a delete moves from the whole tree, not the facility-filtered one", async () => {
    const whole: TreeData = JSON.parse(JSON.stringify(TREE));
    for (const scope of whole.blocks.supporting.scopes) {
      for (const category of scope.categories) {
        for (const l2 of category.level2s) {
          for (const node of l2.lines) if (node.line.key === PLANT.key) node.counts = counts(7, 7, 28);
        }
      }
    }
    const filtered: TreeData = JSON.parse(JSON.stringify(whole));
    for (const scope of filtered.blocks.supporting.scopes) {
      for (const category of scope.categories) {
        for (const l2 of category.level2s) {
          for (const node of l2.lines) if (node.line.key === PLANT.key) node.counts = counts(1, 1, 4);
        }
      }
    }
    mocks.byPath = { [TREE_PATH]: whole, [`${TREE_PATH}?facility_id=FAC-PL02`]: filtered };
    function Filtered() {
      const [facility, setFacility] = useState<string | null>("FAC-PL02");
      return <Harness facilityId={facility} onFacilityChange={setFacility} />;
    }
    render(<Filtered />);
    await expandAll();
    fireEvent.click(await screen.findByRole("button", { name: "Actions for Natural gas · Plant 2" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete" }));
    expect(await screen.findByText(/Its 7 documents move to Unassigned supporting evidence/)).toBeInTheDocument();
  });

  it("moves a row whose line was deleted, sending its placement as from and asking nothing", async () => {
    const DEAD = "s1:stationary:natural-gas:fac-gone";
    const orphan = doc("orph", { flags: ["unknown_line"], placement_from: DEAD });
    mocks.byPath = { [TREE_PATH]: { ...TREE, blocks: { ...TREE.blocks, supporting: { ...TREE.blocks.supporting, unassigned: [orphan] } } } };
    const onMovePlacement = vi.fn().mockResolvedValue(undefined);
    render(<Harness onMovePlacement={onMovePlacement} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "Actions for orph.pdf" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Move to…" }));
    const dialog = screen.getByRole("dialog", { name: "Move to…" });
    expect(dialog).toHaveTextContent("from Unassigned supporting evidence (its line was deleted)");
    expect(dialog.textContent).not.toContain(DEAD);
    // Where it sits now is not offered as a destination.
    expect(within(dialog).queryByRole("option", { name: "Unassigned supporting evidence" })).toBeNull();
    pickOption(within(dialog).getByLabelText("Move to"), KENT.key);
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    expect(screen.getByRole("alert")).toHaveTextContent("4 values move to Natural gas · Kent. Its calculation changes.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirm move" }));
    await waitFor(() => expect(onMovePlacement).toHaveBeenCalledWith("orph", { from: DEAD, to: KENT.key }));
  });

  it("offers Company-wide, the facilities and a typed name for a new mobile line, never vehicle groups", async () => {
    const tree: TreeData = {
      ...TREE,
      blocks: { ...TREE.blocks, supporting: { ...TREE.blocks.supporting, scopes: [{ scope: "s1", label: "Scope 1", counts: counts(0, 0, 0), categories: [{ category: "mobile", label: "Mobile combustion", counts: counts(0, 0, 0), level2s: [] }] }] } },
      lines: [],
    };
    mocks.byPath = { [TREE_PATH]: tree };
    const onCreateLine = vi.fn().mockResolvedValue(undefined);
    render(<Harness onCreateLine={onCreateLine} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "New fuel" }));
    const dialog = screen.getByRole("dialog", { name: "New fuel" });
    fireEvent.change(within(dialog).getByLabelText("Fuel name"), { target: { value: "Biodiesel" } });
    pickOption(within(dialog).getByLabelText("Calculation line"), "custom");
    expect(within(dialog).getByRole("button", { name: "Add fuel" })).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Line name"), { target: { value: "Delivery trucks" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add fuel" }));
    await waitFor(() =>
      expect(onCreateLine).toHaveBeenCalledWith({
        scope: "s1", category: "mobile", level2_label: "Biodiesel", anchor_kind: "custom", anchor_id: "", label: "Delivery trucks",
      })
    );
  });

  it("asks before suggesting the calculation lines again, and can be told not now", async () => {
    mocks.byPath = { [TREE_PATH]: { ...TREE, line_suggestion: { state: "ask" } } as TreeData };
    render(<Harness />);
    const dialog = await screen.findByRole("dialog", { name: "Suggest calculation lines" });
    expect(dialog).toHaveTextContent("New summary documents were added. Do you want Sustentra's AI to suggest the calculation lines again?");
    fireEvent.click(within(dialog).getByRole("button", { name: "Not now" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("closes a window on Escape and puts the cursor in its first field", async () => {
    render(<Harness />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "Actions for Natural gas · Plant 2" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Rename" }));
    expect(screen.getByLabelText("Line name")).toHaveFocus();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("hands an ended session to the app instead of showing a message", async () => {
    const ended = new ApiError(401, "Session ended.", null, null);
    const onError = vi.fn().mockReturnValue(true);
    render(<Harness onError={onError} onDeleteLine={vi.fn().mockRejectedValue(ended)} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "Actions for Natural gas · Plant 2" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete line" }));
    await waitFor(() => expect(onError).toHaveBeenCalledWith(ended));
    expect(screen.queryByText(/Not deleted/)).toBeNull();
  });

  it("remembers what is open across a visit elsewhere", async () => {
    const ids: string[][] = [];
    const { unmount } = render(<Harness onOpenIdsChange={(next) => ids.push(next)} openIds={null} />);
    await screen.findByText("Scope 1");
    fireEvent.click(screen.getByRole("button", { name: "Scope 1" }));
    const saved = ids[ids.length - 1];
    expect(saved).not.toContain("scope:s1");
    unmount();
    render(<Harness openIds={saved} onOpenIdsChange={vi.fn()} />);
    await screen.findByText("Scope 1");
    expect(screen.getByRole("button", { name: "Scope 1" })).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("button", { name: "Scope 2" })).toHaveAttribute("aria-expanded", "true");
  });

  it("says what went wrong when the tree does not load, and can try again", async () => {
    mocks.byPath = { [TREE_PATH]: new ApiError(500, "The evidence service is not answering.", null, null) };
    render(<Harness />);
    expect(await screen.findByRole("alert")).toHaveTextContent("The evidence service is not answering.");
    mocks.byPath = { [TREE_PATH]: TREE };
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("tab", { name: "Supporting evidence" })).toBeInTheDocument();
  });
});

describe("the two tabs", () => {
  const tab = (name: string) => screen.getByRole("tab", { name });

  it("renders the two tabs with a tabpanel, and switches with the arrow keys, Home and End", async () => {
    render(<Harness />);
    await screen.findByRole("button", { name: "Expand all" });
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Summary documents and workbook", "Supporting evidence"]);
    expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", tab("Supporting evidence").id);
    expect(tab("Supporting evidence")).toHaveAttribute("tabindex", "0");
    expect(tab("Summary documents and workbook")).toHaveAttribute("tabindex", "-1");
    fireEvent.keyDown(tab("Supporting evidence"), { key: "ArrowLeft" });
    expect(tab("Summary documents and workbook")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Company-level methodology and calculation documents")).toBeInTheDocument();
    expect(screen.queryByText("Scope 1")).toBeNull();
    fireEvent.keyDown(tab("Summary documents and workbook"), { key: "ArrowRight" });
    expect(tab("Supporting evidence")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Scope 1")).toBeInTheDocument();
    fireEvent.keyDown(tab("Supporting evidence"), { key: "Home" });
    expect(tab("Summary documents and workbook")).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(tab("Summary documents and workbook"), { key: "End" });
    expect(tab("Supporting evidence")).toHaveAttribute("aria-selected", "true");
  });

  it("shows Block 2, Unassigned documents, on both tabs", async () => {
    render(<Harness />);
    await screen.findByRole("button", { name: "Expand all" });
    expect(screen.getByText("Unassigned documents")).toBeInTheDocument();
    fireEvent.click(tab("Summary documents and workbook"));
    expect(screen.getByText("Unassigned documents")).toBeInTheDocument();
    expect(screen.getByText("Company-level methodology and calculation documents")).toBeInTheDocument();
  });

  it("shows the facility filter on Supporting evidence only, and never filters Block 1", async () => {
    mocks.byPath = { [TREE_PATH]: TREE, [`${TREE_PATH}?facility_id=FAC-PL02`]: TREE };
    function Filtered() {
      const [facility, setFacility] = useState<string | null>("FAC-PL02");
      return <Harness facilityId={facility} onFacilityChange={setFacility} />;
    }
    render(<Filtered />);
    expect(await screen.findByLabelText("Facility")).toBeInTheDocument();
    expect(mocks.calls.some((c) => c.path === `${TREE_PATH}?facility_id=FAC-PL02`)).toBe(true);
    mocks.calls = [];
    fireEvent.click(tab("Summary documents and workbook"));
    await screen.findByText("Company-level methodology and calculation documents");
    expect(screen.queryByLabelText("Facility")).toBeNull();
    // the filter stays set for the other tab, but the Block 1 tree is asked for whole
    await waitFor(() => expect(mocks.calls.some((c) => c.path === TREE_PATH)).toBe(true));
    expect(mocks.calls.some((c) => c.path.includes("facility_id"))).toBe(false);
    // back on Supporting evidence the filter applies again, from what is already loaded: no second fetch, no flicker
    const treeCalls = () => mocks.calls.filter((c) => c.path.startsWith(TREE_PATH)).length;
    const before = treeCalls();
    fireEvent.click(tab("Supporting evidence"));
    expect(screen.getByLabelText("Facility")).toHaveTextContent("Plant 2");
    expect(screen.getByText("Scope 1")).toBeInTheDocument();
    await act(async () => undefined);
    expect(treeCalls()).toBe(before);
  });

  it("comes back to the tab it was left on after a visit to a document", async () => {
    function App() {
      const [tabId, setTabId] = useState<"summary" | "supporting">("supporting");
      const [visiting, setVisiting] = useState(false);
      return visiting ? (
        <button type="button" onClick={() => setVisiting(false)}>Back to evidence</button>
      ) : (
        <>
        <EvidenceTabs tab={tabId} onTabChange={setTabId} />
        <EvidenceTree
          engagement={ENGAGEMENT}
          reloadKey="a"
          facilityId={null}
          onFacilityChange={vi.fn()}
          tab={tabId}
          onTabChange={setTabId}
          openIds={null}
          onOpenIdsChange={vi.fn()}
          onOpenExtraction={() => setVisiting(true)}
          onAddToRequest={vi.fn()}
          onOpenSchedule={vi.fn()}
          onMovePlacement={vi.fn().mockResolvedValue(undefined)}
          onCreateLine={vi.fn().mockResolvedValue(undefined)}
          onRenameLine={vi.fn().mockResolvedValue(undefined)}
          onDeleteLine={vi.fn().mockResolvedValue(0)}
          writesEnabled
        />
        </>
      );
    }
    render(<App />);
    await screen.findByRole("button", { name: "Expand all" });
    fireEvent.click(tab("Summary documents and workbook"));
    fireEvent.click(await screen.findByRole("button", { name: "GHG workbook.xlsx" }));
    fireEvent.click(screen.getByRole("button", { name: "Back to evidence" }));
    await screen.findByRole("button", { name: "Expand all" });
    expect(tab("Summary documents and workbook")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("button", { name: "GHG workbook.xlsx" })).toBeInTheDocument();
  });
});

describe("the blocks match the design", () => {
  const head = (title: string) => (screen.getAllByText(title).find((el) => el.closest("section"))!.closest("section") as HTMLElement).querySelector(".s1-et-head") as HTMLElement;

  it("shows Block 1 and Block 2 with a document count and no bar or percent", async () => {
    render(<Harness tab="summary" />);
    await screen.findByRole("button", { name: "Expand all" });
    for (const title of ["Summary documents and workbook", "Unassigned documents"]) {
      const h = head(title);
      expect(within(h).getByText("1 document")).toBeInTheDocument();
      expect(h.querySelector(".s1-et-bar-track")).toBeNull();
      expect(h.textContent).not.toMatch(/%/);
    }
    expect(screen.getByText("Company-level methodology and calculation documents")).toBeInTheDocument();
    // Source evidence still shows its bar.
    fireEvent.click(screen.getByRole("tab", { name: "Supporting evidence" }));
    expect(head("Stationary combustion").querySelector(".s1-et-bar-track")).not.toBeNull();
  });

  it("says what each Unassigned group holds, as plain text and not a state chip", async () => {
    const tree: TreeData = { ...TREE, blocks: { ...TREE.blocks, supporting: { ...TREE.blocks.supporting, unassigned: [doc("parked", { values: 0, accepted: 0 })], unassigned_counts: counts(1, 0, 0) } } };
    mocks.byPath = { [TREE_PATH]: tree };
    render(<Harness />);
    const note = await screen.findByText("Not yet on a calculation line");
    expect(note).toHaveClass("s1-et-sub");
    expect(note).not.toHaveClass("s1-chip");
    expect(screen.getByText("System could not identify these")).toHaveClass("s1-et-sub");
    expect(head("Unassigned supporting evidence").querySelector(".s1-et-bar-track")).not.toBeNull();
  });

  it("PRO-178: a document on several lines, or with rows on different facilities, has no explanatory text under it", async () => {
    const note = "The rows of this document are on different facilities (Harbor Works, Mill Road). Each row is placed by its own facility name.";
    const tree: TreeData = {
      ...TREE,
      blocks: {
        ...TREE.blocks,
        supporting: {
          ...TREE.blocks.supporting,
          scopes: TREE.blocks.supporting.scopes.map((sc) => ({
            ...sc,
            categories: sc.categories.map((c) => ({
              ...c,
              level2s: c.level2s.map((l2) => ({
                ...l2,
                lines: l2.lines.map((l) =>
                  l.line.key === KENT.key ? { ...l, documents: [doc("jan", { also_in: [PLANT.key], facility_id: null, facility_name: "Harbor Works, Mill Road", facility_note: note })] } : l
                ),
              })),
            })),
          })),
        },
      },
    };
    mocks.byPath = { [TREE_PATH]: tree };
    render(<Harness />);
    await expandAll();
    expect(screen.getByText("Harbor Works, Mill Road")).toHaveClass("s1-chip");
    expect(screen.queryByText(note)).toBeNull();
    expect(screen.queryByText(/Also in /)).toBeNull();
  });

  it("shows empty states and no bars for an empty engagement", async () => {
    const empty: TreeData = {
      blocks: {
        summary_counts: counts(0, 0, 0),
        unassigned_counts: counts(0, 0, 0),
        summary: [],
        unassigned: [],
        supporting: { scopes: [], unassigned: [], unassigned_counts: counts(0, 0, 0) },
      },
      facilities: [],
      vehicle_groups: [],
      lines: [],
      set_aside: [],
    };
    mocks.byPath = { [TREE_PATH]: empty };
    render(<Harness tab="summary" />);
    await screen.findByRole("button", { name: "Expand all" });
    fireEvent.click(screen.getByRole("button", { name: "Expand all" }));
    expect(screen.getByText("No summary documents yet.")).toBeInTheDocument();
    expect(screen.getAllByText("Nothing here.").length).toBe(1); // Block 2 shows on this tab too
    fireEvent.click(screen.getByRole("tab", { name: "Supporting evidence" }));
    expect(screen.getAllByText("Nothing here.").length).toBe(2);
    expect(screen.getByText("Not yet on a calculation line")).toBeInTheDocument();
  });

  const NOTE = /Upload the company's facility list, then accept it on Methodology review\./;
  const noFacilities: TreeData = {
    blocks: {
      summary_counts: counts(0, 0, 0),
      unassigned_counts: counts(0, 0, 0),
      summary: [],
      unassigned: [],
      supporting: { scopes: [], unassigned: [], unassigned_counts: counts(0, 0, 0) },
    },
    facilities: [],
    vehicle_groups: [],
    lines: [],
    set_aside: [],
  };

  it("says why there are no lines when the engagement has no facilities, and opens Methodology review", async () => {
    mocks.byPath = { [TREE_PATH]: noFacilities };
    const onOpenMethodology = vi.fn();
    render(<Harness onOpenMethodology={onOpenMethodology} />);
    const note = await screen.findByText(NOTE);
    // Helper text: the small, regular-weight text style of the other empty states, not a state chip.
    expect(note).toHaveClass("s1-et-none");
    expect(note).not.toHaveClass("s1-chip");
    fireEvent.click(within(note).getByRole("button", { name: "Open Methodology review" }));
    expect(onOpenMethodology).toHaveBeenCalledTimes(1);
  });

  it("shows the note without a button when the page cannot open Methodology review", async () => {
    mocks.byPath = { [TREE_PATH]: noFacilities };
    render(<Harness />);
    expect(await screen.findByText(NOTE)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open Methodology review" })).toBeNull();
  });

  it("hides the note once there is one facility, including a non-ASCII or CJK name", async () => {
    for (const name of ["Kent", "Müller Käserei – Zürich", "東京工場"]) {
      mocks.byPath = { [TREE_PATH]: { ...noFacilities, facilities: [{ facility_id: "FAC-1", name }] } };
      const { unmount } = render(<Harness />);
      await screen.findByText("Summary documents and workbook");
      expect(screen.queryByText(NOTE)).toBeNull();
      unmount();
    }
  });

  it("does not show the note when the engagement has facilities", async () => {
    mocks.byPath = { [TREE_PATH]: { ...TREE } };
    render(<Harness />);
    await screen.findByText("Summary documents and workbook");
    expect(screen.queryByText(NOTE)).toBeNull();
  });
});

describe("the move confirm says what changes", () => {
  async function openMove(file: string) {
    await expandAll();
    const row = screen.getAllByRole("button", { name: file })[0].closest(".s1-et-doc") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: `Actions for ${file}` }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Move to…" }));
    return screen.getByRole("dialog", { name: "Move to…" });
  }
  const choose = (dialog: HTMLElement, to: string) => pickOption(within(dialog).getByLabelText("Move to"), to);

  it("counts one value in the singular and names the one line that changes", async () => {
    const one: TreeData = JSON.parse(JSON.stringify(TREE));
    one.blocks.supporting.unassigned = [doc("parked", { file_name: "parked.pdf", values: 1, accepted: 0 })];
    one.blocks.supporting.unassigned_counts = counts(1, 0, 1);
    mocks.byPath = { [TREE_PATH]: one };
    render(<Harness />);
    const dialog = await openMove("parked.pdf");
    choose(dialog, KENT.key);
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    expect(screen.getByRole("alert")).toHaveTextContent("1 value moves to Natural gas · Kent. Its calculation changes.");
  });

  it("warns, and still allows the move, when the target line calculates another family", async () => {
    const onMovePlacement = vi.fn().mockResolvedValue(undefined);
    render(<Harness onMovePlacement={onMovePlacement} />);
    const dialog = await openMove("feb.pdf");
    expect(within(dialog).queryByRole("status")).toBeNull();
    choose(dialog, ELEC.key);
    expect(within(dialog).getByRole("status")).toHaveTextContent(
      "These values won't count on this line, because it calculates electricity. They will show as not placed."
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirm move" }));
    await waitFor(() => expect(onMovePlacement).toHaveBeenCalledWith("feb", { from: KENT.key, to: ELEC.key }));
  });

  it("does not warn for a target of the same family, a block, or a row with no known family", async () => {
    render(<Harness />);
    const dialog = await openMove("feb.pdf");
    choose(dialog, PLANT.key);
    expect(within(dialog).queryByRole("status")).toBeNull();
    choose(dialog, "supporting:unassigned");
    expect(within(dialog).queryByRole("status")).toBeNull();
  });

  it("says a summary document's values do not feed a line", async () => {
    render(<Harness tab="summary" />);
    const dialog = await openMove("GHG workbook.xlsx");
    choose(dialog, KENT.key);
    expect(within(dialog).getByRole("status")).toHaveTextContent("Summary documents are reference only. Moving it onto this line makes any values it holds count");
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    expect(screen.getByRole("alert")).toHaveTextContent("This changes the calculation for Natural gas · Kent.");
  });

  describe("a line that holds a document type reads the document again as that type", () => {
    const READ_AS = "Stationary fuel consumption record";
    const reading = (l: CalculationLine, over: Partial<CalculationLine> = {}) => ({ ...l, read_as_id: "CT-S1-FUELQTY", read_as: READ_AS, ...over });
    const withReads: TreeData = { ...TREE, lines: [reading(KENT), reading(PLANT), reading(ELEC, { read_as_id: "CT-S2-ELEC", read_as: "Purchased electricity record" })] };

    it("tells the reviewer a summary document is read again, its values start unreviewed and the earlier reading stays", async () => {
      mocks.byPath = { [TREE_PATH]: withReads };
      render(<Harness tab="summary" />);
      const dialog = await openMove("GHG workbook.xlsx");
      choose(dialog, KENT.key);
      expect(within(dialog).getByRole("status")).toHaveTextContent(`The document will be read again as ${READ_AS}.`);
      expect(within(dialog).getByRole("status")).toHaveTextContent("start unreviewed");
      expect(within(dialog).getByRole("status")).toHaveTextContent("the earlier reading stays in the record");
      expect(within(dialog).getByRole("status")).not.toHaveTextContent("changes no calculation");
    });

    it("says the same for a bill of another kind, and nothing for a line of its own type, a block, or a return to Block 1", async () => {
      // the bills' type is named as the server names it: the line's own type
      const named: TreeData = JSON.parse(JSON.stringify(withReads));
      for (const scope of named.blocks.supporting.scopes) for (const c of scope.categories) for (const l2 of c.level2s) for (const n of l2.lines) for (const d of n.documents) d.detected_type = READ_AS;
      mocks.byPath = { [TREE_PATH]: named };
      render(<Harness />);
      const dialog = await openMove("feb.pdf");
      choose(dialog, ELEC.key);
      expect(within(dialog).getByRole("status")).toHaveTextContent("The document will be read again as Purchased electricity record.");
      // the document's type is the Natural gas bill the tree names; a line of the same type needs no new read
      choose(dialog, PLANT.key);
      expect(within(dialog).queryByRole("status")).toBeNull();
      choose(dialog, "block:summary");
      expect(within(dialog).getByRole("status")).toHaveTextContent("stops its values counting in any calculation");
    });

    it("says nothing about a re-read for a line no extractor feeds", async () => {
      const process = line("s1:process:x:fac-kc01", "Kiln", { category: "process", level2: "x", level2_label: "Kiln", family: null, read_as_id: null, read_as: null });
      mocks.byPath = { [TREE_PATH]: { ...TREE, lines: [...TREE.lines, process] } };
      render(<Harness tab="summary" />);
      const dialog = await openMove("GHG workbook.xlsx");
      choose(dialog, process.key);
      expect(within(dialog).getByRole("status")).not.toHaveTextContent("read again");
    });
  });

  it("shows Re-reading as <type>… on the row while it reads, and the error and Try again when it fails", async () => {
    const onRetryReread = vi.fn();
    const rereads = {
      feb: { typeId: "CT-S1-FUELQTY", typeName: "Stationary fuel consumption record", status: "reading" as const },
      mar: { typeId: "CT-S1-FUELQTY", typeName: "Stationary fuel consumption record", status: "failed" as const, message: "The file could not be read." },
    };
    render(<Harness rereads={rereads} onRetryReread={onRetryReread} />);
    await expandAll();
    expect(screen.getByText("Re-reading as Stationary fuel consumption record…")).toBeInTheDocument();
    const failed = screen.getByText(/Couldn't re-read as Stationary fuel consumption record\. The file could not be read\./);
    expect(failed.closest("[role=alert]")).toBeInTheDocument();
    expect(screen.getByText("mar.pdf")).toBeInTheDocument(); // the document stays visible
    fireEvent.click(within(failed.closest("[role=alert]") as HTMLElement).getByRole("button", { name: "Try again" }));
    expect(onRetryReread).toHaveBeenCalledWith("mar", "CT-S1-FUELQTY", "Stationary fuel consumption record");
  });

  it("shows a re-read the server kept after a reload: pending, and failed with its reason, each with Try again", async () => {
    const onRetryReread = vi.fn();
    const kept = (d: TreeDocRow, status: "pending" | "failed", error: string | null): TreeDocRow => ({
      ...d, reread: { canonical_type_id: "CT-S1-FUELQTY", type_name: "Stationary fuel consumption record", status, error },
    });
    const tree: TreeData = JSON.parse(JSON.stringify(TREE));
    const [feb, jan] = [tree.blocks.supporting.scopes[0].categories[0].level2s[0].lines[0].documents[1], tree.blocks.supporting.scopes[0].categories[0].level2s[0].lines[0].documents[0]];
    Object.assign(feb, kept(feb, "failed", "The file could not be read. 工作簿"));
    Object.assign(jan, kept(jan, "pending", null));
    mocks.byPath = { [TREE_PATH]: tree };
    render(<Harness onRetryReread={onRetryReread} />);
    await expandAll();
    const failed = screen.getByText(/Couldn't re-read as Stationary fuel consumption record\. The file could not be read\. 工作簿/);
    fireEvent.click(within(failed.closest("[role=alert]") as HTMLElement).getByRole("button", { name: "Try again" }));
    expect(onRetryReread).toHaveBeenCalledWith("feb", "CT-S1-FUELQTY", "Stationary fuel consumption record");
    const pending = screen.getAllByText(/Re-reading as Stationary fuel consumption record…/)[0];
    fireEvent.click(within(pending.closest("[role=status]") as HTMLElement).getByRole("button", { name: "Try again" }));
    expect(onRetryReread).toHaveBeenCalledWith("jan", "CT-S1-FUELQTY", "Stationary fuel consumption record");
  });

  it("a document on other lines too asks which to do, with the safe choice focused, and sends the choice", async () => {
    const READ_AS = "Purchased electricity record";
    const tree: TreeData = JSON.parse(JSON.stringify(TREE));
    tree.lines = tree.lines.map((l) => (l.key === ELEC.key ? { ...l, read_as_id: "CT-S2-ELEC", read_as: READ_AS } : l));
    for (const scope of tree.blocks.supporting.scopes) for (const c of scope.categories) for (const l2 of c.level2s) for (const n of l2.lines) for (const d of n.documents) d.detected_type = "Stationary fuel consumption record";
    // "mar" sits on Plant 2 and also on Kent gas
    tree.blocks.supporting.scopes[0].categories[0].level2s[0].lines[1].documents[0].also_in = [KENT.key];
    mocks.byPath = { [TREE_PATH]: tree };
    const onMovePlacement = vi.fn().mockResolvedValue(undefined);
    render(<Harness onMovePlacement={onMovePlacement} />);
    const dialog = await openMove("mar.pdf");
    choose(dialog, ELEC.key);
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    expect(within(dialog).getByRole("alert")).toHaveTextContent(`mar.pdf is also on Natural gas · Kent. Re-reading it as ${READ_AS} takes it off those lines.`);
    const safe = within(dialog).getByRole("button", { name: "Move without re-reading" });
    expect(safe).toHaveFocus();
    fireEvent.click(safe);
    await waitFor(() => expect(onMovePlacement).toHaveBeenCalledWith("mar", { from: PLANT.key, to: ELEC.key }, "move_only"));
  });

  it("sends reread when the reviewer chooses Re-read and move, and nothing extra for a document on one line", async () => {
    const tree: TreeData = JSON.parse(JSON.stringify(TREE));
    tree.lines = tree.lines.map((l) => (l.key === ELEC.key ? { ...l, read_as_id: "CT-S2-ELEC", read_as: "Purchased electricity record" } : l));
    for (const scope of tree.blocks.supporting.scopes) for (const c of scope.categories) for (const l2 of c.level2s) for (const n of l2.lines) for (const d of n.documents) d.detected_type = "Stationary fuel consumption record";
    tree.blocks.supporting.scopes[0].categories[0].level2s[0].lines[1].documents[0].also_in = [KENT.key];
    mocks.byPath = { [TREE_PATH]: tree };
    const onMovePlacement = vi.fn().mockResolvedValue(undefined);
    render(<Harness onMovePlacement={onMovePlacement} />);
    let dialog = await openMove("mar.pdf");
    choose(dialog, ELEC.key);
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Re-read and move" }));
    await waitFor(() => expect(onMovePlacement).toHaveBeenCalledWith("mar", { from: PLANT.key, to: ELEC.key }, "reread"));
    cleanup();
    onMovePlacement.mockClear();
    render(<Harness onMovePlacement={onMovePlacement} />);
    dialog = await openMove("feb.pdf"); // on one line only
    choose(dialog, ELEC.key);
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    expect(within(dialog).queryByRole("button", { name: "Move without re-reading" })).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirm move" }));
    await waitFor(() => expect(onMovePlacement).toHaveBeenCalledWith("feb", { from: KENT.key, to: ELEC.key }));
  });

  it("says why when the target line is one no calculation reads, with non-ASCII names", async () => {
    const odd = line("s1:fugitive:r-404a:fac-zh", "Müller Käserei – Zürich 東京", { category: "fugitive", level2: "r-404a", level2_label: "R-404A", family: null });
    const tree: TreeData = { ...TREE, lines: [...TREE.lines, odd] };
    mocks.byPath = { [TREE_PATH]: tree };
    render(<Harness />);
    const dialog = await openMove("feb.pdf");
    choose(dialog, odd.key);
    expect(within(dialog).getByRole("status")).toHaveTextContent("because no calculation reads this kind of line");
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    expect(screen.getByRole("alert")).toHaveTextContent("4 values move from Natural gas · Kent to R-404A · Müller Käserei – Zürich 東京.");
  });

  it("counts only the row's own placement for a document on several lines", async () => {
    // "jan" sits on Kent gas (4 values) and on Kent electricity; this row is the gas placement.
    render(<Harness />);
    const dialog = await openMove("jan.pdf");
    choose(dialog, PLANT.key);
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    expect(screen.getByRole("alert")).toHaveTextContent("4 values move from Natural gas · Kent to Natural gas · Plant 2.");
    // The line it is already on is not offered, so a document is never put twice on one line.
    const options = optionsOf(within(dialog).getByLabelText("Move to")).map((o) => o.value);
    expect(options).not.toContain(KENT.key);
  });

  it("shows the server's sentence when the document was already moved elsewhere, and loads the tree again", async () => {
    const stale = new ApiError(409, "This document was already moved from there. Reload Evidence to see where it is now.", null, null);
    const onMovePlacement = vi.fn().mockRejectedValue(stale);
    render(<Harness onMovePlacement={onMovePlacement} />);
    const dialog = await openMove("feb.pdf");
    choose(dialog, PLANT.key);
    const loads = () => mocks.calls.filter((c) => c.path === TREE_PATH).length;
    const before = loads();
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirm move" }));
    expect(await within(dialog).findByText(/This document was already moved from there/)).toBeInTheDocument();
    expect(onMovePlacement).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(loads()).toBeGreaterThan(before));
  });

  it("makes no extra tree request before a move", async () => {
    const onMovePlacement = vi.fn().mockResolvedValue(undefined);
    render(<Harness onMovePlacement={onMovePlacement} />);
    const dialog = await openMove("feb.pdf");
    choose(dialog, "supporting:unassigned");
    const before = mocks.calls.filter((c) => c.path === TREE_PATH).length;
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    fireEvent.click(await within(dialog).findByRole("button", { name: "Confirm move" }));
    await waitFor(() => expect(onMovePlacement).toHaveBeenCalled());
    expect(mocks.calls.filter((c) => c.path === TREE_PATH).length).toBeLessThanOrEqual(before + 1); // the reload after the move only
  });

  it("keeps a window open on Escape while its request is running", async () => {
    let finish: () => void = () => undefined;
    const onDeleteLine = vi.fn().mockReturnValue(new Promise<number>((resolve) => { finish = () => resolve(1); }));
    render(<Harness onDeleteLine={onDeleteLine} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "Actions for Natural gas · Plant 2" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete line" }));
    await waitFor(() => expect(onDeleteLine).toHaveBeenCalled());
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    finish();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

describe("the evidenceLines setting", () => {
  it("is never sent with an engagement save: the lines are changed only by the Evidence actions", () => {
    expect(engagementToBackend(ENGAGEMENT).settings).not.toHaveProperty("evidenceLines");
  });

  it("is still read when the engagement loads, and a Setup save leaves it out", () => {
    const row = {
      id: ENG, org_id: "o", name: "FY", client_name: "Acme", reporting_period_start: "2025-01-01", reporting_period_end: "2025-12-31",
      status: "active" as const, settings: { evidenceLines: ENGAGEMENT.evidenceLines }, created_at: "", updated_at: "",
    };
    const loaded = engagementFromBackend(row);
    expect(loaded.evidenceLines).toEqual(ENGAGEMENT.evidenceLines);
    const edited = { ...loaded, regulation: "CSRD" };
    expect(engagementToBackend(edited).settings).not.toHaveProperty("evidenceLines");
    expect(engagementToBackend(edited).settings.regulation).toBe("CSRD");
  });
});

describe("Evidence in fixture mode", () => {
  it("keeps today's grouping by document type when no tree is given", () => {
    render(
      <EvidenceWorkspace
        engagement={engagementConfig}
        evidence={manufacturerEvidence}
        asks={[]}
        onSaveAsk={vi.fn()}
        onEvidenceChange={vi.fn()}
        onOpenExtraction={vi.fn()}
      />
    );
    expect(screen.getByText("Client-prepared documents")).toBeInTheDocument();
    expect(screen.queryByText("Supporting evidence")).toBeNull();
    expect(mocks.calls).toHaveLength(0);
  });
});

/* =============================== supporting schedule =============================== */

const entry = (over: Partial<ScheduleHistoryEntry> = {}): ScheduleHistoryEntry => ({
  action: "accepted", actor_name: "M. Osei", at: "2025-03-02T10:00:00Z", field: "Activity quantity", value: "120", unit: "therm",
  file_name: "jan.pdf", page: 2, count: 1, ...over,
});

const SCHEDULE: LineSchedule = {
  line: KENT,
  reporting_period: { start: "2025-01-01", end: "2025-12-31" },
  coverage: [
    { month: "2025-01", status: "counted", quantity: 120, unit: "therm", document_ids: ["jan"] },
    { month: "2025-02", status: "counted_in_part", quantity: 40, unit: "therm", document_ids: ["feb"] },
    { month: "2025-03", status: "not_reviewed", quantity: null, unit: null, document_ids: ["mar", "jan"] },
    { month: "2025-04", status: "no_document", quantity: null, unit: null, document_ids: [] },
  ],
  identifiers: [],
  values: [],
  rows: [
    {
      record_key: "k1",
      accepted: true,
      decision: "accepted",
      date: { start: "2025-01-01", end: "2025-01-31", days: 31, label: "Service period" },
      activity_quantity: { value: 120, unit: "therm" },
      cells: {},
      saved_by: { name: "M. Osei", at: "2025-03-02T10:00:00Z" },
      document_id: "jan",
      file_name: "jan.pdf",
      page: 2,
      candidate_id: "cand-1",
    },
    {
      record_key: "k2",
      accepted: false,
      decision: "not_reviewed",
      date: { start: "2025-02-01", end: "2025-02-28", days: 28, label: "Service period" },
      activity_quantity: { value: 99, unit: "therm" },
      cells: { heat_content: { value: 1.03, unit: "MMBtu/Mcf" } },
      saved_by: null,
      document_id: "feb",
      file_name: "feb.pdf",
      page: 1,
      candidate_id: "cand-2",
    },
    {
      record_key: "k3",
      accepted: false,
      decision: "rejected",
      date: { start: "2025-03-05", end: "2025-03-05", days: 1, label: "Service date" },
      activity_quantity: { value: 5, unit: "therm" },
      cells: {},
      saved_by: null,
      document_id: "mar",
      file_name: "mar.pdf",
      page: null,
      candidate_id: null,
    },
  ],
  columns: [
    { key: "date", label: "Date", unit_in_cells: true },
    { key: "activity_quantity", label: "Activity quantity", unit_in_cells: true },
    { key: "heat_content", label: "Heat content (HHV)", unit_in_cells: true },
  ],
  activity_quantity_note: "Activity quantity: fuel quantity combusted",
  identifier_groups: [
    {
      label: "Account number",
      values: [{ value: "88-1", documents: [{ document_id: "jan", file_name: "jan.pdf" }] }],
      not_found: [],
      documents_with: 11,
      documents_total: 11,
    },
    {
      label: "Meter number",
      values: [
        { value: "M-7", documents: [{ document_id: "jan", file_name: "jan.pdf" }] },
        { value: "M-8", documents: [{ document_id: "feb", file_name: "feb.pdf" }] },
      ],
      not_found: [{ document_id: "mar", file_name: "mar.pdf" }],
      documents_with: 2,
      documents_total: 3,
    },
    {
      label: "Facility",
      values: [{ value: "Kent", documents: [{ document_id: "jan", file_name: "jan.pdf" }] }],
      not_found: [],
      documents_with: 3,
      documents_total: 3,
      matched_by: ["Service address in Methodology review"],
    },
  ],
  history: [entry()],
};
const SCHEDULE_PATH = `/engagements/${ENG}/calculation-lines/${encodeURIComponent(KENT.key)}/schedule`;

function renderSchedule(over: Partial<React.ComponentProps<typeof SupportingSchedule>> = {}) {
  const props = { onBack: vi.fn(), onOpenDocument: vi.fn(), onOpenCalculationLine: vi.fn(), ...over };
  render(<SupportingSchedule engagementId={ENG} lineKey={KENT.key} {...props} />);
  return props;
}

describe("the data point review", () => {
  beforeEach(() => {
    mocks.byPath = { [SCHEDULE_PATH]: SCHEDULE };
  });

  it("renders the breadcrumb, title, accepted values and history, and no coverage or identifiers", async () => {
    renderSchedule();
    expect(await screen.findByRole("heading", { name: "Kent · Natural gas" })).toBeInTheDocument();
    expect(screen.getByText("Data point review")).toBeInTheDocument();
    expect(screen.queryByText(/supporting schedule|bucket/i)).toBeNull();
    expect(screen.getByText("Reporting year 2025")).toBeInTheDocument();
    const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(crumbs).toHaveTextContent("Supporting documents/Scope 1/Stationary combustion/Natural gas/Kent");
    // Claire dropped Coverage and Source identifiers (PRO-64).
    expect(screen.queryByRole("heading", { name: /^Coverage/ })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Source identifiers" })).toBeNull();
    expect(screen.queryByRole("group", { name: /Coverage by month/ })).toBeNull();
    // The heading names the fuel: the Level 2 label as it is.
    expect(screen.getByRole("heading", { name: "Accepted values: Natural gas" })).toBeInTheDocument();
    // The sheet's name for it, not the server's "fuel quantity combusted" (document review, C43).
    expect(screen.getByText("Activity quantity: Fuel quantity")).toBeInTheDocument();
    const history = screen.getByRole("region", { name: "Line history" });
    const [event] = within(history).getAllByRole("listitem");
    expect(event).toHaveTextContent("M. Osei accepted Activity quantity 120 therm from jan.pdf, page 2");
    expect(within(event).getByText("M. Osei").tagName).toBe("STRONG");
  });

  it("shows the Level 2 label as it is, even when it ends in a number", async () => {
    mocks.byPath = { [SCHEDULE_PATH]: { ...SCHEDULE, line: { ...SCHEDULE.line, level2_label: "Distillate Fuel Oil No. 2" } } };
    renderSchedule();
    expect(await screen.findByRole("heading", { name: "Accepted values: Distillate Fuel Oil No. 2" })).toBeInTheDocument();
  });

  it("shows accepted values only, in the sheet's columns, with units and MM/DD/YY dates; unreviewed and rejected values are absent", async () => {
    renderSchedule();
    await screen.findByRole("heading", { name: "Kent · Natural gas" });
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Period / Date", "Activity quantity", "Source", "Accepted by"]);
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(2); // header + the one accepted value
    const jan = rows[1];
    expect(within(jan).getAllByRole("cell")[0]).toHaveTextContent("01/01/25 – 01/31/25");
    expect(within(jan).getAllByRole("cell")[1]).toHaveTextContent("120 therm");
    expect(jan).not.toHaveTextContent("days");
    // Who accepted it is behind the clock, never a name or an email written in the table. To screen readers and on
    // hover the person is named in full.
    expect(within(jan).getByRole("img", { name: /^Accepted by M\. Osei · 03\/02\/25, / })).toBeInTheDocument();
    // The unreviewed (Feb) and rejected (Mar) values are not on the page at all.
    expect(within(table).queryByText(/99 therm/)).toBeNull();
    expect(within(table).queryByText(/1\.03 MMBtu/)).toBeNull();
    expect(within(table).queryByText(/03\/05\/25/)).toBeNull();
    expect(table).not.toHaveTextContent("Not reviewed");
    expect(table).not.toHaveTextContent("Rejected");
    expect(within(table).queryByRole("textbox")).toBeNull();
  });

  it("counts the documents still waiting for review and links to Evidence", async () => {
    const onOpenEvidence = vi.fn();
    renderSchedule({ onOpenEvidence });
    await screen.findByRole("heading", { name: "Kent · Natural gas" });
    // feb is unreviewed; mar is rejected (decided), so one document waits.
    const notice = screen.getByRole("status");
    expect(notice).toHaveTextContent("1 document on this line has values not yet reviewed");
    fireEvent.click(within(notice).getByRole("button", { name: "Review in Supporting documents" }));
    expect(onOpenEvidence).toHaveBeenCalled();
  });

  it("says how many documents wait, in the plural, and shows no notice when none do", async () => {
    const [a, b] = SCHEDULE.rows;
    const more = (key: string, doc: string, decision: "not_reviewed" | "needs_more_evidence") => ({ ...b, record_key: key, document_id: doc, decision });
    mocks.byPath = { [SCHEDULE_PATH]: { ...SCHEDULE, rows: [a, more("x1", "d1", "not_reviewed"), more("x2", "d1", "needs_more_evidence"), more("x3", "d2", "not_reviewed"), more("x4", "d3", "not_reviewed")] } };
    const first = renderSchedule();
    expect(first.onBack).toBeDefined();
    await screen.findByRole("heading", { name: "Kent · Natural gas" });
    expect(screen.getByRole("status")).toHaveTextContent("3 documents on this line have values not yet reviewed");
    cleanup();
    mocks.byPath = { [SCHEDULE_PATH]: { ...SCHEDULE, rows: [a] } };
    renderSchedule();
    await screen.findByRole("heading", { name: "Kent · Natural gas" });
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("shows a corrected value with its corrected value", async () => {
    const [a] = SCHEDULE.rows;
    mocks.byPath = { [SCHEDULE_PATH]: { ...SCHEDULE, rows: [{ ...a, decision: "edited", activity_quantity: { value: 130, unit: "therm" } }] } };
    renderSchedule();
    await screen.findByRole("heading", { name: "Kent · Natural gas" });
    const [, row] = within(screen.getByRole("table")).getAllByRole("row");
    expect(row).toHaveTextContent("130 therm");
  });

  it("shows the empty state when no document has an accepted value yet", async () => {
    mocks.byPath = { [SCHEDULE_PATH]: { ...SCHEDULE, rows: SCHEDULE.rows.slice(1) } };
    renderSchedule();
    expect(await screen.findByText("No accepted values on this line yet.")).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("shows the server's numbers as given, and every other value in one column by its name", async () => {
    const one = SCHEDULE.rows[0];
    mocks.byPath = {
      [SCHEDULE_PATH]: {
        ...SCHEDULE,
        columns: [
          ...SCHEDULE.columns,
          { key: "model_year", label: "Model year", unit_in_cells: false },
          { key: "vehicle_type", label: "Vehicle type", unit_in_cells: false },
        ],
        rows: [
          {
            ...one,
            decision: "edited",
            cells: { model_year: { value: 2019 }, heat_content: { value: 1.0312345, unit: "MMBtu/Mcf" }, vehicle_type: { value: "Van" } },
          },
        ],
      },
    };
    renderSchedule();
    await screen.findByRole("heading", { name: "Kent · Natural gas" });
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Period / Date", "Activity quantity", "Other values", "Source", "Accepted by"]);
    const [, row] = within(table).getAllByRole("row");
    expect(within(row).getAllByRole("cell")[2]).toHaveTextContent("Heat content (HHV): 1.0312345 MMBtu/McfModel year: 2019Vehicle type: Van");
    expect(row).not.toHaveTextContent("2,019");
  });

  it("opens the document at the value from the Source icon", async () => {
    const props = renderSchedule();
    fireEvent.click(await screen.findByRole("button", { name: "Open jan.pdf" }));
    expect(props.onOpenDocument).toHaveBeenCalledWith("jan", "candidate:cand-1");
  });

  it("goes back to Evidence and to the calculation line through its callbacks", async () => {
    const props = renderSchedule();
    fireEvent.click(await screen.findByRole("button", { name: "Open calculation line" }));
    expect(props.onOpenCalculationLine).toHaveBeenCalledWith(KENT.key);
    fireEvent.click(screen.getAllByRole("button", { name: /Back to supporting documents|^Supporting documents$/i })[0]);
    expect(props.onBack).toHaveBeenCalled();
  });

  it("says what a row is waiting on, and disables the calculation link, with the reason, when the line is not calculated", async () => {
    const [first, second, third] = SCHEDULE.rows;
    mocks.byPath = {
      [SCHEDULE_PATH]: {
        ...SCHEDULE,
        calculated: false,
        coverage: [
          { month: "2025-03", status: "not_reviewed", quantity: null, unit: null, document_ids: ["mar"], waiting_on: ["Fuel type"] },
        ],
        rows: [
          { ...first, accepted: false, decision: "awaiting_other_fields", waiting_on: ["Fuel type"] },
          second,
          third,
        ],
      },
    };
    const props = renderSchedule();
    await screen.findByRole("heading", { name: "Kent · Natural gas" });
    expect(screen.getByText("Not calculated yet: values on this line are waiting for review.")).toBeInTheDocument();
    const link = screen.getByRole("button", { name: "Open calculation line" });
    expect(link).toBeDisabled();
    expect(link).toHaveAccessibleDescription("Not calculated yet: values on this line are waiting for review.");
    fireEvent.click(link);
    expect(props.onOpenCalculationLine).not.toHaveBeenCalled();
  });

  it("uses neutral copy for an empty line that is not calculated, and when every field is decided", async () => {
    mocks.byPath = { [SCHEDULE_PATH]: { ...SCHEDULE, calculated: false, rows: [], coverage: [], values: [] } };
    const { unmount } = render(<SupportingSchedule engagementId={ENG} lineKey={KENT.key} onBack={vi.fn()} onOpenDocument={vi.fn()} onOpenCalculationLine={vi.fn()} />);
    expect(await screen.findByText("No calculation for this line yet.")).toBeInTheDocument();
    expect(screen.queryByText(/waiting for review/)).toBeNull();
    unmount();
    const [first] = SCHEDULE.rows;
    mocks.byPath = {
      [SCHEDULE_PATH]: { ...SCHEDULE, calculated: false, rows: [{ ...first, accepted: false, decision: "awaiting_other_fields", rejected_fields: ["Fuel type"], waiting_on: [] }] },
    };
    renderSchedule();
    // Every field is decided, so nothing is waiting: neutral copy, and the accepted values still show, flagged as not counted.
    expect(await screen.findByText("No calculation for this line yet.")).toBeInTheDocument();
    expect(screen.queryByText(/waiting for review/)).toBeNull();
    expect(screen.queryByText(/Waiting on/)).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
    expect(within(screen.getByRole("table")).getAllByRole("row")[1]).toHaveTextContent("Not counted — Fuel type rejected");
  });

  it("shows a row with a rejected sibling field as not counted, and does not hide its accepted values", async () => {
    const [a, b] = SCHEDULE.rows;
    mocks.byPath = { [SCHEDULE_PATH]: { ...SCHEDULE, rows: [a, { ...b, accepted: false, decision: "awaiting_other_fields", rejected_fields: ["Heat content"], waiting_on: [] }] } };
    renderSchedule();
    await screen.findByRole("heading", { name: "Kent · Natural gas" });
    const rows = within(screen.getByRole("table")).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(rows[1]).not.toHaveTextContent("Not counted");
    expect(rows[2]).toHaveTextContent("99 therm");
    expect(rows[2]).toHaveTextContent("Not counted — Heat content rejected");
  });

  it("keeps the sections in the spec's DOM order: header, values, history", async () => {
    const { container } = render(<SupportingSchedule engagementId={ENG} lineKey={KENT.key} onBack={vi.fn()} onOpenDocument={vi.fn()} onOpenCalculationLine={vi.fn()} />);
    await screen.findByRole("heading", { name: "Kent · Natural gas" });
    const order = [...container.querySelectorAll("header.s1-sch-head, section[aria-label], details.s1-sch-history")].map((e) => e.getAttribute("aria-label") ?? e.tagName.toLowerCase());
    expect(order).toEqual(["header", "Accepted values", "Line history", "details"]);
    // Siblings, not wrapped in a band: the side-by-side look at wide widths is CSS grid only, so the
    // reading and keyboard order stay the DOM order above.
    expect(container.querySelector(".s1-sch-top")).toBeNull();
  });

  it("lists an accepted value whose record still waits on a field, as Not counted yet", async () => {
    const [first] = SCHEDULE.rows;
    mocks.byPath = {
      [SCHEDULE_PATH]: { ...SCHEDULE, calculated: false, rows: [{ ...first, accepted: false, decision: "awaiting_other_fields", waiting_on: ["Fuel type"] }] },
    };
    renderSchedule();
    await screen.findByRole("heading", { name: "Kent · Natural gas" });
    expect(screen.queryByText("No accepted values on this line yet.")).toBeNull();
    const row = within(screen.getByRole("table")).getAllByRole("row")[1];
    expect(row).toHaveTextContent("Not counted yet — waiting on Fuel type");
    expect(within(row).getByRole("button", { name: `Open ${first.file_name}` })).toBeInTheDocument();
  });

  it("still offers the calculation link, with a plain reason, on a line with 0 values", async () => {
    mocks.byPath = { [SCHEDULE_PATH]: { ...SCHEDULE, calculated: false, rows: [], values: [], coverage: [], history: [] } };
    renderSchedule();
    const link = await screen.findByRole("button", { name: "Open calculation line" });
    expect(link).toBeDisabled();
    expect(screen.getByText("No calculation for this line yet.")).toBeInTheDocument();
    expect(screen.getByText("No accepted values on this line yet.")).toBeInTheDocument();
  });

  it("keeps non-ASCII line names in the title and breadcrumb, and a two-year period readable", async () => {
    const muller = { ...KENT, label: "Müller Fabrik", level2_label: "Erdgas" };
    mocks.byPath = {
      [SCHEDULE_PATH]: {
        ...SCHEDULE,
        line: muller,
        reporting_period: { start: "2024-07-01", end: "2025-06-30" },
        rows: [{ ...SCHEDULE.rows[0], date: { start: "2024-12-17", end: "2025-01-16", days: 31, label: "Service period" } }],
      },
    };
    renderSchedule();
    expect(await screen.findByRole("heading", { name: "Müller Fabrik · Erdgas" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Breadcrumb" })).toHaveTextContent("Supporting documents/Scope 1/Stationary combustion/Erdgas/Müller Fabrik");
    expect(screen.getByText("Reporting year 2024 to 2025")).toBeInTheDocument();
    expect(screen.getByRole("table")).toHaveTextContent("12/17/24 – 01/16/25");
  });

  it("writes history times as MM/DD/YY, HH:MM", async () => {
    mocks.byPath = { [SCHEDULE_PATH]: { ...SCHEDULE, history: [entry({ at: "2025-11-04T09:12:00", actor_name: "J. Park", action: "added", value: "55,700" }), entry({ at: "not a date", actor_name: "Odd" })] } };
    renderSchedule();
    fireEvent.click(await screen.findByText(/Line history/));
    expect(screen.getByText("11/04/25, 09:12")).toBeInTheDocument();
    expect(screen.getByText("not a date")).toBeInTheDocument();
  });

  it("shows the same local day in Accepted by and in the line history for a timestamp near midnight UTC", async () => {
    const at = "2025-03-02T23:30:00Z";
    mocks.byPath = { [SCHEDULE_PATH]: { ...SCHEDULE, rows: [{ ...SCHEDULE.rows[0], saved_by: { name: "Zoë Ångström", at } }], history: [entry({ at, actor_name: "Zoë Ångström" })] } };
    renderSchedule();
    const d = new Date(at);
    const day = `${String(d.getMonth() + 1).padStart(2, "0")}/${String(d.getDate()).padStart(2, "0")}/25`;
    expect(await screen.findByRole("img", { name: new RegExp(`^Accepted by Zoë Ångström · ${day}, `) })).toBeInTheDocument();
    fireEvent.click(screen.getByText(/Line history/));
    expect(screen.getByText(new RegExp(`^${day}, \\d{2}:\\d{2}$`))).toBeInTheDocument();
  });

  it("words every kind of history entry from its fields, with who and when", async () => {
    mocks.byPath = {
      [SCHEDULE_PATH]: {
        ...SCHEDULE,
        history: [
          entry({ action: "added", actor_name: "J. Park", value: "55,700", file_name: "kent_gas_nov_2025.pdf", page: 2 }),
          entry({ action: "corrected", actor_name: "Zoë Ångström", field: "Heat content (HHV)", value: "1.04", unit: "MMBtu/Mcf" }),
          entry({ action: "rejected", actor_name: null, field: "Meter number", value: "M-4471", unit: null, page: null }),
          entry({ action: "asked_for_more_evidence", field: "Meter number", value: null, unit: null, file_name: null, page: null }),
          entry({ action: "accepted", actor_name: "K. Lee", count: 9, field: null, value: null, unit: null, file_name: null, page: null }),
          entry({ action: "extracted", actor_name: "System", at: null, field: null, value: null, unit: null, file_name: null, page: null, count: 11, documents: 12 }),
        ],
      },
    };
    renderSchedule();
    fireEvent.click(await screen.findByText(/Line history/));
    const text = document.querySelector(".s1-sch-history")!.textContent!;
    expect(text).toContain("J. Park added Activity quantity 55,700 therm from kent_gas_nov_2025.pdf, page 2");
    expect(text).toContain("Zoë Ångström corrected Heat content (HHV) 1.04 MMBtu/Mcf from jan.pdf, page 2");
    expect(text).toContain("A reviewer rejected Meter number M-4471 from jan.pdf");
    expect(text).toContain("M. Osei asked for more evidence on Meter number");
    expect(text).toContain("K. Lee accepted 9 values");
    expect(text).toContain("System extracted 11 values from 12 documents placed in this line");
  });

  it("shows an empty state, and says when only the latest entries are listed", async () => {
    mocks.byPath = { [SCHEDULE_PATH]: { ...SCHEDULE, history: [], history_total: 0 } };
    const { unmount } = render(<SupportingSchedule engagementId={ENG} lineKey={KENT.key} onBack={vi.fn()} onOpenDocument={vi.fn()} onOpenCalculationLine={vi.fn()} />);
    fireEvent.click(await screen.findByRole("heading", { name: "Line history" }));
    expect(document.querySelector(".s1-sch-hist__count")).toHaveTextContent(/^0$/);
    expect(screen.getByText("Nothing has happened on this line yet.")).toBeInTheDocument();
    expect(screen.queryByText(/System extracted/)).toBeNull();
    unmount();
    mocks.byPath = { [SCHEDULE_PATH]: { ...SCHEDULE, history: Array.from({ length: 200 }, (_, i) => entry({ at: `2025-03-02T10:${String(i % 60).padStart(2, "0")}:00Z` })), history_total: 250 } };
    renderSchedule();
    fireEvent.click(await screen.findByRole("heading", { name: "Line history" }));
    expect(document.querySelector(".s1-sch-hist__count")).toHaveTextContent(/^250$/);
    expect(screen.getByText("Showing the latest 200")).toBeInTheDocument();
    expect(document.querySelectorAll(".s1-sch-history li")).toHaveLength(200);
  });

  it("puts the back link first, left-aligned, above the title block and the calculation button", async () => {
    const { container } = render(<SupportingSchedule engagementId={ENG} lineKey={KENT.key} onBack={vi.fn()} onOpenDocument={vi.fn()} onOpenCalculationLine={vi.fn()} />);
    await screen.findByRole("heading", { name: "Kent · Natural gas" });
    const section = container.querySelector(".s1-sch") as HTMLElement;
    const back = within(section).getByRole("button", { name: /Back to supporting documents/i });
    expect(section.firstElementChild).toBe(back);
    expect(container.querySelector(".s1-sch-head")?.contains(back)).toBe(false);
  });

  it("shows a plain loading line, not placeholder rows, while the schedule loads", () => {
    mocks.byPath = { [SCHEDULE_PATH]: new Promise(() => undefined) as unknown as LineSchedule };
    render(<SupportingSchedule engagementId={ENG} lineKey={KENT.key} onBack={vi.fn()} onOpenDocument={vi.fn()} onOpenCalculationLine={vi.fn()} />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading the data point review.");
    expect(screen.queryByText("Loading row")).toBeNull();
  });

  it("opens each value at its own source: the quantity and every extra column carry their candidate and page", async () => {
    const [first] = SCHEDULE.rows;
    mocks.byPath = {
      [SCHEDULE_PATH]: {
        ...SCHEDULE,
        rows: [
          {
            ...first,
            activity_quantity: { value: 120, unit: "therm", candidate_id: "cand-qty", page: 2 },
            cells: {
              heat_content: { value: 1.03, unit: "MMBtu/Mcf", candidate_id: "cand-heat", page: 4 },
              meter_number: { value: "M-4471", candidate_id: "cand-meter", page: 1 },
            },
          },
        ],
        columns: [...SCHEDULE.columns, { key: "meter_number", label: "Meter number", unit_in_cells: false }],
      },
    };
    const props = renderSchedule();
    fireEvent.click(await screen.findByRole("button", { name: "Other values Heat content (HHV): 1.03 MMBtu/Mcf: open jan.pdf" }));
    expect(props.onOpenDocument).toHaveBeenLastCalledWith("jan", "candidate:cand-heat");
    fireEvent.click(screen.getByRole("button", { name: "Other values Meter number: M-4471: open jan.pdf" }));
    expect(props.onOpenDocument).toHaveBeenLastCalledWith("jan", "candidate:cand-meter");
    fireEvent.click(screen.getByRole("button", { name: "Activity quantity 120 therm: open jan.pdf" }));
    expect(props.onOpenDocument).toHaveBeenLastCalledWith("jan", "candidate:cand-qty");
  });

  it("opens the document with no highlight when a value has no reading behind it", async () => {
    const [first] = SCHEDULE.rows;
    mocks.byPath = {
      [SCHEDULE_PATH]: {
        ...SCHEDULE,
        rows: [{ ...first, page: null, candidate_id: null, activity_quantity: { value: 120, unit: "therm" }, cells: { heat_content: { value: 1.03, unit: "MMBtu/Mcf", candidate_id: null, page: null } } }],
      },
    };
    const props = renderSchedule();
    fireEvent.click(await screen.findByRole("button", { name: "Other values Heat content (HHV): 1.03 MMBtu/Mcf: open jan.pdf" }));
    expect(props.onOpenDocument).toHaveBeenCalledWith("jan", undefined);
  });

  it("keeps non-ASCII file names on the Source icon", async () => {
    const [first] = SCHEDULE.rows;
    const name = "Müller Käserei – Zürich 2025.xlsx";
    mocks.byPath = { [SCHEDULE_PATH]: { ...SCHEDULE, rows: [{ ...first, file_name: name }] } };
    renderSchedule();
    expect(await screen.findByRole("button", { name: `Open ${name}` })).toHaveAttribute("title", name);
  });

  it("round-trips a line key with : . - between results and the schedule", async () => {
    const key = "s1:stationary:natural-gas:fac-k.c-01";
    const encoded = `/engagements/${ENG}/calculation-lines/${encodeURIComponent(key)}/schedule`;
    mocks.byPath = { [encoded]: { ...SCHEDULE, line: { ...KENT, key } } };
    const onOpenCalculationLine = vi.fn();
    render(<SupportingSchedule engagementId={ENG} lineKey={key} onBack={vi.fn()} onOpenDocument={vi.fn()} onOpenCalculationLine={onOpenCalculationLine} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open calculation line" }));
    const results = resultsViewForLine(onOpenCalculationLine.mock.calls[0][0]);
    expect(results.lineKey).toBe(key);
    expect(scheduleViewForLine(results.lineKey).lineKey).toBe(key);
    expect(mocks.calls.some((c) => c.path === encoded)).toBe(true);
  });

  it("shows the load error, not an empty schedule, when the v2 fields are missing", async () => {
    const old: Partial<LineSchedule> = { ...SCHEDULE };
    delete old.rows;
    mocks.byPath = { [SCHEDULE_PATH]: old as LineSchedule };
    renderSchedule();
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't load this data point review");
    expect(screen.queryByText("No accepted values on this line yet.")).toBeNull();
  });

  it("says what went wrong when the schedule does not load", async () => {
    mocks.byPath = { [SCHEDULE_PATH]: new ApiError(404, "That calculation line does not exist.", null, null) };
    renderSchedule();
    expect(await screen.findByRole("alert")).toHaveTextContent("That calculation line does not exist.");
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});


/* =============================== row actions =============================== */

describe("row actions on documents and the data point review", () => {
  beforeEach(() => {
    mocks.byPath = { [TREE_PATH]: TREE, [SCHEDULE_PATH]: SCHEDULE };
  });

  const inAssign = (children: React.ReactNode) => (
    <AssignTaskProvider orgId="org-1" engagementId={ENG}>
      {children}
    </AssignTaskProvider>
  );

  it("has an Add to request button on a document, and a menu with Assign to and no Open", async () => {
    render(inAssign(<Harness />));
    await expandAll();
    const row = screen.getByRole("button", { name: "feb.pdf" }).closest(".s1-et-doc") as HTMLElement;
    expect(within(row).getByRole("button", { name: "Add to request for feb.pdf" })).toBeInTheDocument();
    fireEvent.click(within(row).getByRole("button", { name: "Actions for feb.pdf" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Assign to…" }));
    const window = await screen.findByRole("dialog", { name: "Assign to…" });
    expect(window).toHaveTextContent("feb.pdf");
    expect(screen.getByLabelText("Task")).toHaveValue("Review feb.pdf");
  });

  it("offers no Assign to where assigning is not available, and no View in requests for a document in none", async () => {
    render(<Harness />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "Actions for feb.pdf" }));
    await screen.findByRole("menuitem", { name: "Move to…" });
    expect(screen.queryByRole("menuitem", { name: /Open|Assign|View in requests/ })).toBeNull();
  });

  it("says in the tree menu that a document is already in a request", async () => {
    const onOpenRequests = vi.fn();
    render(<Harness hasRequest={(id) => id === "feb"} onOpenRequests={onOpenRequests} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "Actions for feb.pdf" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "View in requests" }));
    expect(onOpenRequests).toHaveBeenCalled();
  });

  it("disables Add to request where nothing can be written", async () => {
    render(<Harness writesEnabled={false} />);
    await expandAll();
    expect(screen.getByRole("button", { name: "Add to request for feb.pdf" })).toBeDisabled();
  });

  it("opens the Add to requests window from a tree document row", async () => {
    render(
      <EvidenceWorkspace
        engagement={{ ...engagementConfig, engagementId: ENG }}
        evidence={[{ ...manufacturerEvidence[0], documentId: "feb", filename: "feb.pdf", disposition: "active" }]}
        asks={[]}
        onSaveAsk={vi.fn()}
        onEvidenceChange={vi.fn()}
        onOpenExtraction={vi.fn()}
        tree={{
          openIds: ["b:supporting", "scope:s1", "cat:s1:stationary", "l2:stationary:natural-gas", `line:${KENT.key}`],
          onOpenIdsChange: vi.fn(),
          facilityId: null,
          onFacilityChange: vi.fn(),
          onOpenSchedule: vi.fn(),
          onMovePlacement: vi.fn(),
          onCreateLine: vi.fn(),
          onRenameLine: vi.fn(),
          onDeleteLine: vi.fn(),
        }}
      />,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Add to request for feb.pdf" }));
    expect(await screen.findByRole("dialog", { name: "Add to requests" })).toHaveTextContent("feb.pdf");
  });

  it("has the button on a document row of the plain table, and Assign to in its menu but no Open", async () => {
    // a few documents: all 160 make every query by role walk 5,000 elements, several seconds on a CI runner
    const few = manufacturerEvidence.filter((item) => item.disposition !== "withdrawn").slice(0, 4);
    const view = render(
      inAssign(
        <EvidenceWorkspace
          engagement={{ ...engagementConfig, engagementId: ENG }}
          evidence={few}
          asks={[]}
          onSaveAsk={vi.fn()}
          onEvidenceChange={vi.fn()}
          onOpenExtraction={vi.fn()}
        />,
      ),
    );
    for (const head of view.container.querySelectorAll(".s1-ws-gr__toggle")) fireEvent.click(head);
    const first = few[0];
    fireEvent.click(screen.getAllByRole("button", { name: `Actions for ${first.filename}` })[0]);
    await screen.findByRole("menuitem", { name: "Assign to…" });
    expect(screen.queryByRole("menuitem", { name: /^Open|Add to request/ })).toBeNull();
    fireEvent.click(screen.getAllByRole("button", { name: `Add to request for ${first.filename}` })[0]);
    expect(await screen.findByRole("dialog", { name: "Add to requests" })).toHaveTextContent(first.filename);
  });

  it("PRO-81: shows the page counts above the tree, each one filtering it", async () => {
    render(
      <EvidenceWorkspace
        engagement={{ ...engagementConfig, engagementId: ENG }}
        evidence={manufacturerEvidence}
        asks={[]}
        onSaveAsk={vi.fn()}
        onEvidenceChange={vi.fn()}
        onOpenExtraction={vi.fn()}
        tree={{
          tab: "summary",
          onTabChange: vi.fn(),
          openIds: null,
          onOpenIdsChange: vi.fn(),
          facilityId: null,
          onFacilityChange: vi.fn(),
          onOpenSchedule: vi.fn(),
          onMovePlacement: vi.fn(),
          onCreateLine: vi.fn(),
          onRenameLine: vi.fn(),
          onDeleteLine: vi.fn(),
        }}
      />,
    );
    const counts = screen.getByRole("group", { name: "Show only" });
    expect(counts).toHaveTextContent("To review");
    expect(counts).toHaveTextContent("New since last visit");
    expect(counts).toHaveTextContent("Blocked");
    expect(within(counts).getAllByRole("button")).toHaveLength(3);
  });

  it("asks from the data point review for its line, in place of Assign to", async () => {
    const onSaveAsk = vi.fn();
    render(
      inAssign(
        <SupportingSchedule
          engagementId={ENG}
          lineKey={KENT.key}
          engagement={{ ...engagementConfig, engagementId: ENG }}
          onSaveAsk={onSaveAsk}
          serverRecordsActor
          onBack={vi.fn()}
          onOpenDocument={vi.fn()}
          onOpenCalculationLine={vi.fn()}
        />,
      ),
    );
    await screen.findByRole("heading", { name: "Kent · Natural gas" });
    expect(screen.getByRole("button", { name: "Open calculation line" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Assign to…" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add to request" }));
    const dialog = await screen.findByRole("dialog", { name: "Add to requests" });
    // The title is the person's own sentence: nothing is added until it is written (R1).
    expect(within(dialog).getByLabelText("What is needed")).toHaveValue("");
    fireEvent.change(within(dialog).getByLabelText("What is needed"), { target: { value: "Please send the March bill." } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add to requests" }));
    expect(onSaveAsk).toHaveBeenCalledWith(expect.objectContaining({ origin: "calculation_line", lineKey: KENT.key, itemLabel: "Kent · Natural gas", whatIsNeeded: "Please send the March bill." }));
    expect(await screen.findByText("Added to requests · not yet sent")).toBeInTheDocument();
  });
});

describe("Block 1 folders", () => {
  const FOLDER_TREE: TreeData = {
    ...TREE,
    blocks: {
      ...TREE.blocks,
      summary: [
        doc("workbook", { file_name: "GHG workbook.xlsx", values: 0, accepted: 0, folder_id: "fld-1" }),
        doc("loose", { file_name: "Facility list.xlsx", values: 0, accepted: 0, folder_id: null }),
      ],
      summary_folders: [
        { folder_id: "fld-1", name: "Données 排放", documents: 1 },
        { folder_id: "fld-2", name: "Empty one", documents: 0 },
      ],
    },
  };
  const withFolders = (over: Partial<EvidenceTreeProps> = {}) => ({
    onCreateFolder: vi.fn().mockResolvedValue(undefined),
    onRenameFolder: vi.fn().mockResolvedValue(undefined),
    onDeleteFolder: vi.fn().mockResolvedValue(1),
    onSetDocumentFolder: vi.fn().mockResolvedValue(undefined),
    ...over,
  });

  it("shows folders with their documents and the loose documents at the top level, and an empty folder says so", async () => {
    mocks.byPath = { [TREE_PATH]: FOLDER_TREE };
    render(<Harness tab="summary" {...withFolders()} />);
    await expandAll();
    const folder = screen.getByText("Données 排放").closest("section") as HTMLElement;
    expect(within(folder).getByText("GHG workbook.xlsx")).toBeInTheDocument();
    expect(within(folder).queryByText("Facility list.xlsx")).toBeNull();
    // in no folder, so it comes before the first folder and cannot read as part of one (PRO-67)
    expect(screen.getByText("Facility list.xlsx").compareDocumentPosition(folder) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(screen.getByText("Empty one").closest("section") as HTMLElement).getByText("This folder is empty.")).toBeInTheDocument();
  });

  it("creates a folder with a non-ASCII name", async () => {
    mocks.byPath = { [TREE_PATH]: FOLDER_TREE };
    const props = withFolders();
    render(<Harness tab="summary" {...props} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "New folder" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Folder name"), { target: { value: "  Ünïcode 表 🌱 " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create folder" }));
    await waitFor(() => expect(props.onCreateFolder).toHaveBeenCalledWith("Ünïcode 表 🌱"));
  });

  it("shows the server's sentence when a folder name is refused, and keeps the window open", async () => {
    mocks.byPath = { [TREE_PATH]: FOLDER_TREE };
    const props = withFolders({ onCreateFolder: vi.fn().mockRejectedValue(new ApiError(409, "A folder with that name already exists. Use another name.", {}, null)) });
    render(<Harness tab="summary" {...props} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "New folder" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Folder name"), { target: { value: "Données 排放" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create folder" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("already exists");
  });

  it("deleting a non-empty folder says its documents are kept and move to the top of Block 1", async () => {
    mocks.byPath = { [TREE_PATH]: FOLDER_TREE };
    const props = withFolders();
    render(<Harness tab="summary" {...props} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "Actions for folder Données 排放" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("Its 1 document is not deleted. It moves to the top of Summary documents and workbook.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete folder" }));
    await waitFor(() => expect(props.onDeleteFolder).toHaveBeenCalledWith(expect.objectContaining({ folder_id: "fld-1" })));
  });

  it("renames a folder", async () => {
    mocks.byPath = { [TREE_PATH]: FOLDER_TREE };
    const props = withFolders();
    render(<Harness tab="summary" {...props} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "Actions for folder Empty one" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Rename" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Folder name"), { target: { value: "Nouveau" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Rename" }));
    await waitFor(() => expect(props.onRenameFolder).toHaveBeenCalledWith(expect.objectContaining({ folder_id: "fld-2" }), "Nouveau"));
  });

  it("moves a document into a folder and back out to the top of Block 1", async () => {
    mocks.byPath = { [TREE_PATH]: FOLDER_TREE };
    const props = withFolders();
    render(<Harness tab="summary" {...props} />);
    await expandAll();
    fireEvent.click(screen.getByRole("button", { name: "Actions for Facility list.xlsx" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Move to folder…" }));
    let dialog = screen.getByRole("dialog");
    pickOption(within(dialog).getByLabelText("Folder"), "fld-2");
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    await waitFor(() => expect(props.onSetDocumentFolder).toHaveBeenCalledWith("loose", "fld-2"));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Actions for GHG workbook.xlsx" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Move to folder…" }));
    dialog = screen.getByRole("dialog");
    // PRO-67: the block is named by its plain name.
    expect(optionsOf(within(dialog).getByLabelText("Folder"))).toContainEqual(expect.objectContaining({ value: "", label: "Summary documents and workbook" }));
    pickOption(within(dialog).getByLabelText("Folder"), "");
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    await waitFor(() => expect(props.onSetDocumentFolder).toHaveBeenCalledWith("workbook", null));
  });

  it("stays flat, with no folder controls, on a server that sends no folders", async () => {
    render(<Harness tab="summary" {...withFolders()} />);
    await expandAll();
    expect(screen.queryByRole("button", { name: "New folder" })).toBeNull();
    expect(screen.getByText("GHG workbook.xlsx")).toBeInTheDocument();
  });
});

describe("a summary document's row label", () => {
  const METHODOLOGY_PATH = `/engagements/${ENG}/methodology-review`;
  const field = (field_id: string, documentId: string | null, evidence: string[] = []) => ({
    field_id,
    suggestion: documentId ? { value: "Yes", quote: "q", document_id: documentId, file_name: "x", source_reference: null, evidence: evidence.map((d) => ({ label: "l", quote: "q", document_id: d, file_name: "x" })), origin: "ai", model: "m", request_id: "r", suggested_at: "t" } : null,
    decision: null,
    history: [],
  });
  const workbookRow = async () => {
    await expandAll();
    return (await screen.findByText("GHG workbook.xlsx")).closest(".s1-et-doc") as HTMLElement;
  };
  const methodology = (fields: unknown[]) => ({ fields, catalog: [], groups: [], row_groups: [], ai: { enabled: true, reason_code: null, reason: null } });

  it("puts Accept on each summary document's row, when the server says who accepted it (PRO-62)", async () => {
    mocks.byPath[METHODOLOGY_PATH] = methodology([]);
    const tree = structuredClone(TREE);
    tree.blocks.summary = tree.blocks.summary.map((d) => ({ ...d, accepted_by_preparer: null }));
    mocks.byPath[TREE_PATH] = tree;
    render(
      <SignOffContext.Provider value={{ states: new Map(), readOnly: null, post: vi.fn(), onState: vi.fn(), refresh: vi.fn(), onArchived: vi.fn(), onEngagementGone: vi.fn(), onForbidden: vi.fn() }}>
        <Harness tab="summary" />
      </SignOffContext.Provider>
    );
    const row = await workbookRow();
    expect(within(row).getByRole("button", { name: "Accept GHG workbook.xlsx" })).toBeInTheDocument();
    expect(row).toHaveClass("s1-et-doc--checked");
  });

  it("says how many facts were read, and opens Methodology review", async () => {
    mocks.byPath[METHODOLOGY_PATH] = methodology([
      field("a", "workbook"),
      field("b", "other", ["workbook", "workbook"]),
      field("c", "other"),
      field("d", null),
    ]);
    const open = vi.fn();
    render(<Harness tab="summary" onOpenMethodology={open} />);
    const row = await workbookRow();
    await waitFor(() => expect(row).toHaveTextContent("2 facts read · Open"));
    fireEvent.click(within(row).getByRole("button", { name: "Open Methodology review for GHG workbook.xlsx" }));
    expect(open).toHaveBeenCalledTimes(1);
  });

  it("says 1 fact for one, and Not read yet with no Read link when there are none (PRO-58)", async () => {
    mocks.byPath[METHODOLOGY_PATH] = methodology([field("a", "workbook")]);
    const { unmount } = render(<Harness tab="summary" onOpenMethodology={vi.fn()} />);
    const row = await workbookRow();
    await waitFor(() => expect(row).toHaveTextContent("1 fact read · Open"));
    unmount();
    cleanup();
    mocks.byPath[METHODOLOGY_PATH] = methodology([field("a", "another-doc")]);
    render(<Harness tab="summary" onOpenMethodology={vi.fn()} />);
    const again = await workbookRow();
    await waitFor(() => expect(again).toHaveTextContent("Not read yet"));
    expect(again).not.toHaveTextContent("Not read yet ·");
    expect(within(again).queryByRole("button", { name: /^Read / })).toBeNull();
  });

  it("keeps the old wording when the read facts cannot be loaded, and never for a document with values", async () => {
    mocks.byPath[METHODOLOGY_PATH] = new ApiError(500, "down", null, null);
    render(<Harness tab="summary" onOpenMethodology={vi.fn()} />);
    const row = await workbookRow();
    await waitFor(() => expect(mocks.calls.some((c) => c.path === METHODOLOGY_PATH)).toBe(true));
    expect(row).toHaveTextContent("No values yet");
    expect(row).not.toHaveTextContent("Not read yet");
  });
});

describe("General folder keys", () => {
  it("knows the API's <category>:general as well as the demo's general:<scope>:<category>, and never a line", () => {
    expect(isGeneralKey("stationary:general")).toBe(true);
    expect(isGeneralKey("general:s1:stationary")).toBe(true);
    expect(isGeneralKey("s1:stationary:natural-gas:facility:fac-kc01")).toBe(false);
    expect(isGeneralKey("block:summary")).toBe(false);
  });
});

describe("PRO-163: a click anywhere on a row opens it", () => {
  it("folds from anywhere on the row's line, once, and not from its actions", async () => {
    render(<Harness />);
    const title = await screen.findByText("Scope 1");
    const toggle = title.closest("button")!;
    const head = toggle.closest(".s1-et-head") as HTMLElement;
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(head.querySelector(".s1-et-n")!); // "3 documents"
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(head);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(head.querySelector(".s1-et-actions")!); // the blank column is the row too
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
  });

  it("opens a document from anywhere on its row, not from a button in it", async () => {
    const onOpenExtraction = vi.fn();
    render(<Harness onOpenExtraction={onOpenExtraction} />);
    await expandAll();
    const row = (await screen.findByRole("button", { name: "mar.pdf" })).closest(".s1-et-doc") as HTMLElement;
    fireEvent.click(row.querySelector(".s1-et-doc__vals")!);
    expect(onOpenExtraction).toHaveBeenCalledWith("mar", PLANT.key);
    onOpenExtraction.mockClear();
    fireEvent.click(within(row).getByRole("button", { name: "Add to request for mar.pdf" }));
    fireEvent.click(within(row).getByRole("button", { name: "Actions for mar.pdf" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Move to…" })); // a menu drawn from the row
    expect(onOpenExtraction).not.toHaveBeenCalled();
  });

  it("opens a document from its blank space and plain text, but not with the click that closes a menu", async () => {
    const onOpenExtraction = vi.fn();
    render(<Harness onOpenExtraction={onOpenExtraction} />);
    await expandAll();
    const row = (await screen.findByRole("button", { name: "mar.pdf" })).closest(".s1-et-doc") as HTMLElement;
    fireEvent.click(row.querySelector(".s1-et-actions")!);
    expect(onOpenExtraction).toHaveBeenCalledTimes(1);
    onOpenExtraction.mockClear();
    fireEvent.click(within(row).getByRole("button", { name: "Actions for mar.pdf" }));
    const text = row.querySelector(".s1-et-doc__vals")!;
    fireEvent.pointerDown(text);
    fireEvent.click(text);
    expect(onOpenExtraction).not.toHaveBeenCalled();
    expect(screen.queryByRole("menu")).toBeNull(); // that click only closed it
    fireEvent.pointerDown(text);
    fireEvent.click(text);
    expect(onOpenExtraction).toHaveBeenCalledTimes(1);
  });
});
