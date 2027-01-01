/* @vitest-environment jsdom */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("../../../lib/api", async (original) => ({ ...(await original<typeof import("../../../lib/api")>()), api: vi.fn() }));

import { api } from "../../../lib/api";
import { resolveQualityFinding, type QualityCheck } from "../api/recalculation";
import { RecalculationInputs } from "../components/RecalculationInputs";
import { QualityChecksPanel, qualityIssueLines, RecordQualityFlags } from "../components/QualityChecksPanel";

const check = (over: Partial<QualityCheck>): QualityCheck => ({
  check: "Q-004", trigger: "overlap_same_source_different_document_id", severity: "warning",
  category: "purchased_electricity", facility: "Facility B", documents: ["ANNUAL", "Q1"],
  records: ["annual.pdf", "q1.docx"], message: "annual.pdf and q1.docx both cover 2025-01-01 to 2025-03-31.",
  detail: { overlap_days: 90 }, ...over,
});

const CHECKS: QualityCheck[] = [
  check({}),
  check({ check: "Q-001", trigger: "missing_month", severity: "warning", documents: ["ANNUAL"],
    message: "Facility A electricity: no bill covers Mar 2025.", detail: { missing_months: ["Mar 2025"] } }),
  check({ check: "Q-005", trigger: "cross_year_without_allocation_support", severity: "info", documents: ["DEC"],
    message: "dec.pdf runs 2024-12-15 to 2025-01-14.", detail: { share_percent: 45.2 } }),
];

describe("data quality checks", () => {
  it("lists what to look at, opened when something needs a look", () => {
    render(<QualityChecksPanel checks={CHECKS} />);
    expect(screen.getByText("2 to look at, 1 noted")).toBeTruthy();
    expect(screen.getByText(/no bill covers Mar 2025/)).toBeTruthy();
    expect(screen.getAllByText("Look at")).toHaveLength(2);
    expect(screen.getByText("Note")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Data quality checks/ }));
    expect(screen.queryByText(/no bill covers Mar 2025/)).toBeNull();
  });

  it("says when nothing was found", () => {
    render(<QualityChecksPanel checks={[]} />);
    expect(screen.getByText(/Nothing found/)).toBeTruthy();
  });

  it("gives each document a short line for the Evidence screen", () => {
    const name = (id: string) => ({ ANNUAL: "annual.pdf", Q1: "q1.docx", DEC: "dec.pdf" })[id] ?? id;
    expect(qualityIssueLines(CHECKS, "Q1", name)).toEqual(["Overlaps annual.pdf (90 days)"]);
    expect(qualityIssueLines(CHECKS, "DEC", name)).toEqual(["Crosses the reporting period"]);
    // A missing month is about bills that are not there: it shows on the results screen, not on a document.
    expect(qualityIssueLines(CHECKS, "ANNUAL", name)).toEqual(["Overlaps q1.docx (90 days)"]);
    expect(qualityIssueLines(undefined, "Q1", name)).toEqual([]);
  });

  it("PRO-180: says a bill crosses the period only when it does, never for a record wholly outside it", () => {
    const line = (trigger: string) => qualityIssueLines([check({ check: "Q-005", trigger, documents: ["D"] })], "D", (id) => id);
    expect(line("cross_year_counted_in_full")).toEqual(["Crosses the reporting period"]);
    for (const trigger of ["outside_period", "outside_period_counted", "outside_reporting_period"]) expect(line(trigger)).toEqual([]);
  });
});

describe("resolving a possible duplicate or overlap on screen", () => {
  const open = check({ check: "Q-003", trigger: "duplicate_counting_risk", id: "F-1", open: true, resolved: null, message: "bill-1.pdf and bill-2.pdf look like the same bill." });

  it("offers Not a duplicate and Separate meters, asks for a reason, and sends it", async () => {
    const onResolve = vi.fn().mockResolvedValue(undefined);
    render(<QualityChecksPanel checks={[open, CHECKS[1]]} onResolve={onResolve} />);
    // Only the duplicate finding has the buttons: a missing month has nothing to resolve.
    expect(screen.getAllByRole("button", { name: "Not a duplicate" })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Separate meters" }));
    const dialog = screen.getByRole("dialog", { name: "Separate meters" });
    const save = within(dialog).getByRole("button", { name: "Separate meters" });
    expect(save).toHaveProperty("disabled", true); // a reason is required
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: " Two meters on one site " } });
    fireEvent.click(save);
    expect(onResolve).toHaveBeenCalledWith("F-1", "separate_meters", "Two meters on one site");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("shows who resolved it, when and why, and offers Reopen", () => {
    const onResolve = vi.fn().mockResolvedValue(undefined);
    const resolved = { ...open, open: false, resolved: { by: "Ana Reyes", at: "2026-11-30T14:03:07.123Z", resolution: "not_duplicate" as const, reason: "Two meters" } };
    render(<QualityChecksPanel checks={[resolved]} initiallyOpen onResolve={onResolve} />);
    expect(screen.getByText(/Not a duplicate · Ana Reyes · .* · Two meters/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Separate meters" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Reopen" }));
    expect(onResolve).toHaveBeenCalledWith("F-1", "reopen", undefined);
  });

  it("shows the server's refusal, and offers nothing without a way to resolve", async () => {
    const onResolve = vi.fn().mockRejectedValue(new Error("One of the records was rejected."));
    const { unmount } = render(<QualityChecksPanel checks={[{ ...open, open: false, resolved: { by: "A", at: "2026-11-30T14:03:07Z", resolution: "not_duplicate", reason: "r" } }]} initiallyOpen onResolve={onResolve} />);
    fireEvent.click(screen.getByRole("button", { name: "Reopen" }));
    expect((await screen.findByRole("alert")).textContent).toBeTruthy();
    unmount();
    render(<QualityChecksPanel checks={[open]} />);
    expect(screen.queryByRole("button", { name: "Not a duplicate" })).toBeNull();
  });

  it("posts the resolution and its reason to the resolve route, and no reason on reopen", async () => {
    vi.mocked(api).mockResolvedValue({});
    await resolveQualityFinding("ENG 1", "F/1", "not_duplicate", "Two meters");
    expect(api).toHaveBeenLastCalledWith("/engagements/ENG%201/quality-findings/F%2F1/resolve", { method: "POST", body: { resolution: "not_duplicate", reason: "Two meters" } });
    await resolveQualityFinding("ENG 1", "F/1", "reopen");
    expect(api).toHaveBeenLastCalledWith("/engagements/ENG%201/quality-findings/F%2F1/resolve", { method: "POST", body: { resolution: "reopen" } });
  });

  it("shows a record's own open flags with the server's sentence and the other document, and hides a resolved one", () => {
    const onOpenDocument = vi.fn();
    const flag = { finding_id: "F-1", flag: "possible_duplicate_of" as const, other_record_key: "DOC-2:0", other_document_id: "DOC-2", other_label: "bill-2.pdf", reason: "Possible duplicate of another bill.", resolved: null, open: true };
    render(<RecordQualityFlags flags={[flag, { ...flag, finding_id: "F-2", reason: "Resolved one.", open: false }]} onOpenDocument={onOpenDocument} />);
    expect(screen.getByText(/Possible duplicate of another bill\./)).toBeTruthy();
    expect(screen.queryByText(/Resolved one\./)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "bill-2.pdf" }));
    expect(onOpenDocument).toHaveBeenCalledWith("DOC-2");
  });
});

describe("compact finding lines", () => {
  const dup = check({
    check: "Q-003", trigger: "same_document_reuploaded_with_different_file_name", severity: "warning", id: "F-9",
    title: "Same document twice", documents: ["A", "B"],
    document_refs: [{ document_id: "A", file_name: "FresnoDC_Gas_2025-07.pdf" }, { document_id: "B", file_name: "EDGE_duplicate_Fresno_gas_bill_July_copy.pdf" }],
    message: "FresnoDC_Gas_2025-07.pdf and EDGE_duplicate_Fresno_gas_bill_July_copy.pdf hold the same 1 record (same dates and amounts): the same document seems to be uploaded twice. Mark one as a duplicate in Supporting documents.",
  });

  it("shows the label and the document names on one line, and the sentence only behind Details", () => {
    const onOpenDocument = vi.fn();
    render(<QualityChecksPanel checks={[dup]} initiallyOpen onOpenDocument={onOpenDocument} />);
    expect(screen.getByText("Same document twice")).toBeTruthy();
    expect(screen.queryByText(/seems to be uploaded twice/)).toBeNull();
    const link = screen.getByRole("button", { name: "EDGE_duplicate_Fresno_gas_bill_July_copy.pdf" });
    expect(link.getAttribute("title")).toBe("EDGE_duplicate_Fresno_gas_bill_July_copy.pdf");
    fireEvent.click(link);
    expect(onOpenDocument).toHaveBeenCalledWith("B");
    fireEvent.click(screen.getByRole("button", { name: /^Details/ }));
    expect(screen.getByText(/seems to be uploaded twice/)).toBeTruthy();
  });

  it("folds more than five findings behind Show all N", () => {
    const many = Array.from({ length: 7 }, (_, i) => ({ ...dup, id: `F-${i}`, title: `Label ${i}` }));
    render(<QualityChecksPanel checks={many} initiallyOpen />);
    expect(screen.getAllByRole("button", { name: /^Details/ })).toHaveLength(5);
    fireEvent.click(screen.getByRole("button", { name: "Show all 7" }));
    expect(screen.getAllByRole("button", { name: /^Details/ })).toHaveLength(7);
  });

  it("shows a record flag as its label, the other document and Details", () => {
    const flag = { finding_id: "F-1", flag: "possible_duplicate_of" as const, other_document_id: "DOC-2", other_label: "bill-2.pdf", reason: "Long sentence here.", title: "Possible duplicate", open: true };
    render(<RecordQualityFlags flags={[flag]} onOpenDocument={vi.fn()} />);
    expect(screen.getByText(/Possible duplicate/)).toBeTruthy();
    expect(screen.queryByText(/Long sentence here/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Details/ }));
    expect(screen.getByText(/Long sentence here/)).toBeTruthy();
  });
});

const RESULT_FOR_HEADER = {
  needs_input: [{ kind: "grid_region", key: "F", message: "m" }], awaiting_review: [{ document_id: "A", record: "a.pdf", canonical_type_id: "t", fields: ["quantity"] }], excluded: [], tolerance_pct: 5, categories: {},
};

describe("finding labels by kind, and the facility cause", () => {
  it("labels the second resolution by the kind of source", () => {
    const base = check({ check: "Q-003", trigger: "duplicate_counting_risk", id: "F-1", open: true, resolved: null });
    const onResolve = vi.fn().mockResolvedValue(undefined);
    const { unmount } = render(<QualityChecksPanel checks={[{ ...base, category: "mobile_combustion" }]} initiallyOpen onResolve={onResolve} />);
    fireEvent.click(screen.getByRole("button", { name: "Separate fill-ups" }));
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "two" } });
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Separate fill-ups" }));
    expect(onResolve).toHaveBeenCalledWith("F-1", "separate_meters", "two");
    unmount();
    render(<QualityChecksPanel checks={[{ ...base, category: "fugitive_refrigerants" }]} initiallyOpen onResolve={onResolve} />);
    expect(screen.getByRole("button", { name: "Separate service entries" })).toBeTruthy();
  });

  it("names the facility cause by finding titles, with a count when several share one", async () => {
    const { causeOf } = await import("../adapters/recalculationResultsAdapter");
    const q = (title: string, message: string) => check({ title, message, documents: ["D"], category: "purchased_electricity" });
    const result = { quality_checks: [q("Same document twice", "long one"), q("Bill crosses period edge", "long two"), q("Bill crosses period edge", "long three")] };
    const out = causeOf(result as never, "purchased_electricity" as never, { flags: [] } as never, { documents: [{ document_id: "D", record: "r" }] } as never, "Facility B");
    expect(out.cause).toBe("Same document twice · Bill crosses period edge (2)");
  });

  it("lays the Recalculation inputs header out as a headline row with the factor set under it", () => {
    render(<RecalculationInputs result={RESULT_FOR_HEADER as never} reference={{ dataset: "2025 GHG Emission Factors Hub", egrid_subregions: [], reported_data_points: [], refrigerant_gwps: [], vehicle_types: [] } as never} settings={{}} saving={false} error={null} onSave={vi.fn()} />);
    const head = screen.getByRole("button", { name: /Recalculation inputs/ });
    expect(head.className).toContain("s1-rc__head--stack");
    const [headline, meta] = Array.from(head.children);
    expect(headline.className).toBe("s1-rc__headline");
    expect(headline.textContent).toContain("Recalculation inputs");
    expect(headline.textContent).toContain("1 needed");
    expect(meta.className).toContain("s1-rc__meta--under");
    expect(meta.textContent).toContain("2025 GHG Emission Factors Hub");
  });
});

describe("finding line: summary, fallback and many documents", () => {
  it("shows the summary after the title on a Missing months row, with no Review link", () => {
    const missing = check({ check: "Q-001", trigger: "missing_month", title: "Missing months", summary: "Mar, Apr", document_refs: [], message: "Facility A: no bill covers Mar 2025, Apr 2025." });
    render(<QualityChecksPanel checks={[missing]} initiallyOpen onOpenDocument={vi.fn()} />);
    expect(screen.getByText("Missing months").textContent).toContain("Mar, Apr");
    expect(screen.queryByRole("button", { name: "Review" })).toBeNull();
    const details = screen.getByRole("button", { name: "Details: Missing months" });
    expect(details.getAttribute("aria-controls")).toBeTruthy();
  });

  it("falls back to the full sentence when the finding has no title", () => {
    render(<QualityChecksPanel checks={[check({ message: "Plain old sentence from an older backend." })]} initiallyOpen />);
    expect(screen.getByText("Plain old sentence from an older backend.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Details/ })).toBeNull();
  });

  it("lists every document from a +N button, each name a link", () => {
    const onOpenDocument = vi.fn();
    const refs = ["a", "b", "c", "d"].map((id) => ({ document_id: id, file_name: `${id}.pdf` }));
    render(<QualityChecksPanel checks={[check({ title: "Overlapping bills", document_refs: refs })]} initiallyOpen onOpenDocument={onOpenDocument} />);
    expect(screen.queryByRole("button", { name: "d.pdf" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "+2" }));
    fireEvent.click(screen.getByRole("button", { name: "d.pdf" }));
    expect(onOpenDocument).toHaveBeenCalledWith("d");
  });

  it("names the facility cause by title and summary", async () => {
    const { causeOf } = await import("../adapters/recalculationResultsAdapter");
    const result = { quality_checks: [check({ title: "Missing months", summary: "Mar, Apr", category: "purchased_electricity", documents: ["D"] })] };
    const out = causeOf(result as never, "purchased_electricity" as never, { flags: [] } as never, { documents: [{ document_id: "D", record: "r" }] } as never, "Facility B");
    expect(out.cause).toBe("Missing months: Mar, Apr");
  });
});
