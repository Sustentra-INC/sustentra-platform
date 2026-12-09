/* @vitest-environment jsdom */
import { describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";

import { DashboardScreen } from "../components/DashboardScreen";
import { EvidenceWorkspace } from "../components/EvidenceWorkspace";
import { engagementConfig } from "../fixtures/engagementConfig";
import { manufacturerEvidence } from "../fixtures/evidence/manufacturerEvidence";
import { dashboardFigures, engagementActivity, type DashboardFigures } from "../utils/engagementActivity";
import { demoTreeApi } from "./demoRequestTree";

// These tests cover the coverage checks themselves: run them with coverage shown (constants/features.ts).
vi.mock("../constants/features", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../constants/features")>()),
  SHOW_COVERAGE: true,
}));

const FIGURES: DashboardFigures = {
  documents: 152,
  documentsReadable: 141,
  blockedDocuments: 1,
  documentsNeedingYou: 2,
  valuesReviewed: 41,
  valuesToReview: 67,
  requestsNotSent: 1,
  requestsAwaitingClient: 1,
  requestsResolved: 0,
  requestsRaised: 2,
  coverage: { present: 9, awaitingReview: 0, needsChoice: 0, missing: 3, obtained: 9, inScope: 12, notApplicable: 1, outOfScope: 1 },
  dataPointsCalculated: 0,
  dataPointsExamined: 0,
  findings: 0,
};

describe("dashboard: progress only", () => {
  it("shows stage cards and what needs attention, most urgent first", () => {
    const onNavigate = vi.fn();
    render(<DashboardScreen engagement={engagementConfig} figures={FIGURES} onNavigate={onNavigate} />);

    const progress = screen.getByRole("region", { name: "Engagement progress" });
    const cards = within(progress).getAllByRole("button");
    expect(cards.map((b) => b.textContent)).toEqual([
      expect.stringContaining("Evidence intake"),
      expect.stringContaining("Review"),
      expect.stringContaining("Assessment"),
      expect.stringContaining("Opinion"),
    ]);
    // Evidence intake: 9 present, 3 missing → 9/12 = 75%
    expect(cards[0]).toHaveTextContent("75%");
    expect(cards[0]).toHaveTextContent(/9 of 12 data points/);
    // Review: 41 reviewed of 108 total = 38%
    expect(cards[1]).toHaveTextContent("38%");
    expect(cards[1]).toHaveTextContent(/41/);
    // Assessment: not started
    expect(cards[2]).toHaveTextContent(/not started/);
    // Opinion: not issued
    expect(cards[3]).toHaveTextContent("Not issued");

    // blocked item is in focus card; queue shows the remaining open/waiting items
    const queueRows = screen.getAllByRole("button").filter((b) => b.className.includes("s1-queue__row"));
    expect(queueRows[0]).toHaveTextContent("documents need a type or facility");
    expect(queueRows.some((b) => b.textContent?.includes("values waiting for review"))).toBe(true);
    fireEvent.click(screen.getByText("data points missing evidence"));
    expect(onNavigate).toHaveBeenCalledWith("requests");
  });

  it("only the first unfinished stage shows In progress", () => {
    // FIGURES has intake/review/assessment all with open work — only intake should be active
    render(<DashboardScreen engagement={engagementConfig} figures={FIGURES} onNavigate={vi.fn()} />);
    const progress = screen.getByRole("region", { name: "Engagement progress" });
    const cards = within(progress).getAllByRole("button");
    expect(cards[0]).toHaveTextContent("In progress");
    expect(cards[1]).not.toHaveTextContent("In progress");
    expect(cards[2]).not.toHaveTextContent("In progress");
  });

  it("says so when nothing needs anyone", () => {
    render(
      <DashboardScreen
        engagement={engagementConfig}
        figures={{ ...FIGURES, blockedDocuments: 0, documentsNeedingYou: 0, valuesToReview: 0, requestsNotSent: 0, requestsAwaitingClient: 0, coverage: null }}
      />
    );
    expect(screen.getByText("Nothing needs you right now.")).toBeInTheDocument();
  });
});

describe("evidence: bird's-eye first", () => {
  function renderEvidence() {
    render(
      <EvidenceWorkspace
        engagement={engagementConfig}
        evidence={manufacturerEvidence}
        asks={[]}
        onSaveAsk={vi.fn()}
        onEvidenceChange={vi.fn()}
        onOpenExtraction={vi.fn()}
        onOpenUpload={vi.fn()}
      />
    );
  }

  it("opens on one summary bar per type, and a type opens to five columns", () => {
    renderEvidence();
    expect(screen.queryByRole("table")).toBeNull();
    const heads = screen.getAllByRole("button", { expanded: false });
    expect(heads.length).toBeGreaterThan(3);

    fireEvent.click(heads.find((b) => b.getAttribute("aria-label")?.startsWith("Expand Electricity bill"))!);
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Document",
      "Facility",
      "Type",
      "Status",
      "",
    ]);
    // Who uploaded a document, and when, is in its history, not on the row.
    expect(within(table).queryByText(/^Uploaded ·/)).toBeNull();
  });

  it("puts the upload behind one button", () => {
    renderEvidence();
    expect(screen.getByRole("button", { name: "Upload" })).toBeInTheDocument();
  });
});

describe("activity log", () => {
  it("lists uploads newest first, with who uploaded each file", () => {
    const log = engagementActivity({ evidence: manufacturerEvidence, values: [], asks: [], findings: [] });
    expect(log).toHaveLength(manufacturerEvidence.length);
    expect(log[0].at >= log[log.length - 1].at).toBe(true);
    expect(log[0].what).toMatch(/^uploaded /);
  });

  it("counts the figures the dashboard shows", () => {
    const figures = dashboardFigures({ evidence: manufacturerEvidence, values: [], asks: [], findings: [], coverage: null });
    expect(figures.documents).toBe(manufacturerEvidence.filter((e) => e.disposition !== "withdrawn").length);
    expect(figures.coverage).toBeNull();
  });
});

describe("requests: a request's status on one line", () => {
  it("shows the status pill and keeps every action in the row menu", async () => {
    const { EvidenceRequests } = await import("../components/EvidenceRequests");
    const { coverageRules } = await import("../fixtures/verification/coverageRules");
    const { seedAsks } = await import("../fixtures/requests/seedAsks");
    const onWithdraw = vi.fn();
    render(
      <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks: seedAsks })).api}
        engagement={engagementConfig}
        asks={seedAsks}
        coverage={{ rules: coverageRules }}
        onSaveAsk={vi.fn()}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={onWithdraw}
        onEdit={vi.fn()}
        onReopen={vi.fn()}
        onOpenSource={vi.fn()}
      />
    );
    const requested = seedAsks.find((a) => a.state === "requested")!;
    const row = screen.getByRole("button", { name: requested.source.itemLabel }).closest("tr") as HTMLElement;
    // The demo's seeded client reply is the last word: the server's status is awaiting your review.
    expect(row.querySelector(".s1-req-state__label")?.textContent).toBe("Awaiting your review");
    expect(row.querySelector(".s1-req-state__label")).toHaveAttribute("title", `Request ${requested.requestNumber}`);
    // No loose buttons: moving, Withdraw and History live in the menu; closing is in the open thread.
    expect(within(row).queryByRole("button", { name: "Resolve" })).toBeNull();
    expect(within(row).queryByRole("button", { name: "Withdraw" })).toBeNull();
    fireEvent.click(within(row).getByRole("button", { name: `Actions for ${requested.source.itemLabel}` }));
    const menu = screen.getByRole("menu");
    expect(within(menu).getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Move to…", "Withdraw", "History"]);
    fireEvent.click(within(menu).getByRole("menuitem", { name: "History" }));
    expect(screen.queryByRole("menu")).toBeNull();
  });
});

describe("coverage & requests: one page", () => {
  it("filters checks, and turns a missing check into a request", async () => {
    const { EvidenceRequests } = await import("../components/EvidenceRequests");
    const { coverageRules } = await import("../fixtures/verification/coverageRules");
    const onSaveAsk = vi.fn();
    render(
      <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks: [] })).api}
        engagement={{ ...engagementConfig, engagementTeam: [{ name: "M. Osei", login: "mosei" }], signedInLogin: "mosei" }}
        asks={[]}
        coverage={{ rules: coverageRules }}
        onSaveAsk={onSaveAsk}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onReopen={vi.fn()}
        onOpenSource={vi.fn()}
      />
    );

    // Opens on the checks missing their inputs; a filter shows another state.
    const missing = coverageRules.filter((r) => r.status === "inputs_missing");
    expect(screen.getAllByRole("button", { name: /^Request$/ })).toHaveLength(missing.length);
    fireEvent.click(screen.getByRole("button", { name: /present/ }));
    expect(screen.queryAllByRole("button", { name: /^Request$/ })).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: /present/ })); // off again: every check

    fireEvent.click(screen.getAllByRole("button", { name: /^Request$/ })[0]);
    fireEvent.click(screen.getByRole("button", { name: "Add to requests" }));
    expect(onSaveAsk).toHaveBeenCalledWith(
      expect.objectContaining({ origin: "data_point", fieldKey: missing[0].ruleId, type: "missing_document" })
    );
    expect(screen.queryByRole("button", { name: /Request by email/ })).toBeNull();
  });
});

describe("extraction review: a value the reading missed", () => {
  it("is keyed by the reviewer, counts as reviewed, and says so in its record", async () => {
    const { ExtractionReview } = await import("../components/ExtractionReview");
    const { manufacturerValues } = await import("../fixtures/extraction/manufacturerValues");
    const { useState } = await import("react");
    const first = manufacturerValues[0];
    let latest = manufacturerValues;
    function Harness() {
      const [values, setValues] = useState(manufacturerValues);
      latest = values;
      return (
        <ExtractionReview
          engagement={engagementConfig}
          values={values}
          onValuesChange={setValues}
          initialDocumentId={first.documentId}
          onSaveAsk={vi.fn()}
          onBack={vi.fn()}
          reviewerName="R. Iqbal"
          allowAddValue
        />
      );
    }
    render(<Harness />);

    fireEvent.click(screen.getByRole("button", { name: "Add a value" }));
    fireEvent.change(screen.getByPlaceholderText("e.g. Peak demand"), { target: { value: "Billing days" } });
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "28" } });
    fireEvent.change(screen.getByLabelText("Unit"), { target: { value: "days" } });
    fireEvent.click(screen.getByRole("button", { name: "Add value" }));

    const added = latest.find((v) => v.whatItIs === "Billing days");
    expect(added).toMatchObject({ documentId: first.documentId, value: "28", unit: "days", reviewState: "corrected", originalValue: null });
    expect(added?.record).toEqual([expect.objectContaining({ kind: "human", actor: "R. Iqbal", action: "added a value the reading missed" })]);
    expect(screen.getByText("entered by the reviewer")).toBeInTheDocument();
  });

  it("is not offered when the backend cannot save it", async () => {
    const { ExtractionReview } = await import("../components/ExtractionReview");
    const { manufacturerValues } = await import("../fixtures/extraction/manufacturerValues");
    render(
      <ExtractionReview engagement={engagementConfig} values={manufacturerValues} onValuesChange={vi.fn()} onSaveAsk={vi.fn()} onBack={vi.fn()} />
    );
    expect(screen.queryByRole("button", { name: "Add a value" })).toBeNull();
  });
});

describe("extraction review: one card per reading", () => {
  it("shows a figure that feeds location- and market-based as one card, reviewed together", async () => {
    const { ExtractionReview } = await import("../components/ExtractionReview");
    const { manufacturerValues } = await import("../fixtures/extraction/manufacturerValues");
    const { useState } = await import("react");
    const elec = manufacturerValues.filter((v) => v.documentId === "DOC-modesto-elec-nov");
    expect(elec.map((v) => v.scope).sort()).toEqual(["scope2_location", "scope2_market"]);
    let latest = manufacturerValues;
    function Harness() {
      const [values, setValues] = useState(manufacturerValues);
      latest = values;
      return (
        <ExtractionReview
          engagement={engagementConfig}
          values={values}
          onValuesChange={setValues}
          initialDocumentId="DOC-modesto-elec-nov"
          onSaveAsk={vi.fn()}
          onBack={vi.fn()}
        />
      );
    }
    const { container } = render(<Harness />);
    const card = () =>
      Array.from(container.querySelectorAll<HTMLElement>(".s1-xr-card")).filter((c) => elec.some((v) => v.id === c.dataset.valueId));
    expect(card()).toHaveLength(1);
    expect(card()[0].textContent).toContain("Scope 2 · location- and market-based");

    fireEvent.click(within(card()[0]).getByRole("button", { name: "Accept" }));
    expect(latest.filter((v) => v.documentId === "DOC-modesto-elec-nov").map((v) => v.reviewState)).toEqual(["accepted", "accepted"]);
    // Nothing else of this document is open, so the review moves on to the next open one.
    expect(card()).toHaveLength(0);
  });
});

describe("extraction review: compact cards", () => {
  it("opens only the selected card to its record and actions, and moves with the arrow keys", async () => {
    const { ExtractionReview } = await import("../components/ExtractionReview");
    const { manufacturerValues } = await import("../fixtures/extraction/manufacturerValues");
    const { container } = render(
      <ExtractionReview
        engagement={engagementConfig}
        values={manufacturerValues}
        onValuesChange={vi.fn()}
        initialDocumentId="DOC-modesto-elec-nov"
        onSaveAsk={vi.fn()}
        onBack={vi.fn()}
      />
    );
    const cards = () => Array.from(container.querySelectorAll<HTMLElement>(".s1-xr-card"));
    const selected = () => container.querySelector<HTMLElement>(".s1-xr-card.is-sel")!;
    expect(cards().length).toBeGreaterThan(1);
    // Actions and the record show on the selected card only.
    for (const card of cards()) {
      expect(Boolean(within(card).queryByRole("button", { name: "Accept" }))).toBe(card === selected());
    }
    const first = selected();
    fireEvent.keyDown(first, { key: "ArrowDown" });
    expect(selected()).not.toBe(first);
    expect(cards().indexOf(selected())).toBe(cards().indexOf(first) + 1);
    fireEvent.keyDown(selected(), { key: "ArrowUp" });
    expect(selected()).toBe(first);
    // The filter bar reads count over label, one column each.
    expect(within(container.querySelector(".s1-xr-filters") as HTMLElement).getAllByRole("button").map((b) => b.textContent)).toEqual([
      expect.stringMatching(/^\d+To review$/),
      expect.stringMatching(/^\d+Accepted$/),
      expect.stringMatching(/^\d+Corrected$/),
      // Every value added to requests, sent or not: "Requests", not "Requested".
      expect.stringMatching(/^\d+Requests$/),
      expect.stringMatching(/^\d+Rejected$/),
    ]);
  });
});

describe("extraction review: the document's key, pinned with the cards", () => {
  it("shows what the colours mean and switches highlight mode for the page", async () => {
    const { ExtractionReview } = await import("../components/ExtractionReview");
    const { manufacturerValues } = await import("../fixtures/extraction/manufacturerValues");
    const seen: (boolean | undefined)[] = [];
    render(
      <ExtractionReview
        engagement={engagementConfig}
        values={manufacturerValues}
        onValuesChange={vi.fn()}
        initialDocumentId="DOC-PARTIAL"
        onSaveAsk={vi.fn()}
        onBack={vi.fn()}
        allowAddValue
        drawnWhole={() => true}
        renderPage={(_id, _span, _box, _marks, pick) => {
          seen.push(pick?.highlighting);
          return <div>page</div>;
        }}
      />
    );
    const key = screen.getByRole("group", { name: "Highlights on the document" });
    expect(key.textContent).toContain("1 not found");
    expect(Array.from(key.querySelectorAll(".s1-dd-key")).map((k) => k.textContent)).toEqual(["1 not found"]);
    fireEvent.click(within(key).getByRole("button", { name: "Extract" }));
    expect(within(key).getByRole("button", { name: "Done extracting" })).toHaveAttribute("aria-pressed", "true");
    expect(seen.at(-1)).toBe(true);
  });

  it("is pinned on staging too, over an uploaded file's page, without the highlight switch", async () => {
    const { ExtractionReview } = await import("../components/ExtractionReview");
    const { reviewValuesFromFields } = await import("../adapters/reviewValueAdapter");
    const { encodeReviewCandidateToken } = await import("../adapters/fieldAdapter");
    const field = (name: string, value: string | null, region: { x: number; y: number; w: number; h: number } | null) => ({
      documentId: "DOC-UP",
      canonicalTypeId: "CT-S2-ELEC",
      fieldKey: `candidate:${name}`,
      reviewToken: encodeReviewCandidateToken({ candidate_id: name, evidence_id: "EV-UP", document_id: "DOC-UP", field_name: name, display_label: name, normalized_value: value, unit: null }),
      fieldLabel: name,
      value,
      unit: null,
      valueProperties: [],
      fieldState: value === null ? ("missing_requestable" as const) : ("populated" as const),
      snippet: null,
      snippetContext: null,
      location: region ? { kind: "page" as const, page: 1, region } : null,
      reviewStatus: "unreviewed" as const,
      correctedValue: null,
      valueOrigin: "extracted" as const,
    });
    const values = reviewValuesFromFields(
      [
        field("activity_quantity", "182.4", { x: 0.1, y: 0.4, w: 0.3, h: 0.02 }),
        field("account_number", "ACC-77", { x: 0.1, y: 0.2, w: 0.3, h: 0.02 }),
        field("service_period_end", null, null),
      ],
      [{ documentId: "DOC-UP", filename: "kent_electric_feb.pdf", format: "pdf", uploadedAt: "2026-10-20T09:00:00Z", detectedType: "Electricity bill" } as never]
    );
    const marks: number[] = [];
    const { rerender } = render(
      <ExtractionReview
        engagement={engagementConfig}
        values={values}
        onValuesChange={vi.fn()}
        initialDocumentId="DOC-UP"
        onSaveAsk={vi.fn()}
        onBack={vi.fn()}
        renderPage={(_id, _span, _box, pageMarks) => {
          marks.push(pageMarks?.length ?? 0);
          return <div>uploaded page</div>;
        }}
      />
    );
    const key = screen.getByRole("group", { name: "Highlights on the document" });
    expect(key.textContent).toContain("2 values read · 1 not found");
    // The colours are the swatches on the five state counts above the key, said once; the key adds only "not found".
    expect(Array.from(key.querySelectorAll(".s1-dd-key")).map((k) => k.textContent)).toEqual(["1 not found"]);
    expect(Array.from(document.querySelectorAll(".s1-xr-filter .s1-dd-key")).map((k) => k.textContent)).toEqual(["To review", "Accepted", "Corrected", "Requests", "Rejected"]);
    // Adding a value is not saved on staging yet: no switch to highlight a figure.
    expect(within(key).queryByRole("button")).toBeNull();
    // The page is drawn once per render, with the document's marks.
    expect(marks.at(-1)).toBe(2);

    // A file the source pane cannot draw (it shows the snippet instead) gets no key.
    rerender(
      <ExtractionReview
        engagement={engagementConfig}
        values={values}
        onValuesChange={vi.fn()}
        initialDocumentId="DOC-UP"
        onSaveAsk={vi.fn()}
        onBack={vi.fn()}
        renderPage={() => null}
      />
    );
    expect(screen.queryByRole("group", { name: "Highlights on the document" })).toBeNull();
  });

  it("is not shown for a page drawn some other way", async () => {
    const { ExtractionReview } = await import("../components/ExtractionReview");
    const { manufacturerValues } = await import("../fixtures/extraction/manufacturerValues");
    render(
      <ExtractionReview engagement={engagementConfig} values={manufacturerValues} onValuesChange={vi.fn()} onSaveAsk={vi.fn()} onBack={vi.fn()} />
    );
    expect(screen.queryByRole("group", { name: "Highlights on the document" })).toBeNull();
  });
});

describe("demo documents: the whole document, values highlighted in place", () => {
  it("draws a bill whole, marks each value read and each value not found, and picks values from the page", async () => {
    const { DemoDocument } = await import("../components/demo/DemoDocument");
    const { manufacturerValues } = await import("../fixtures/extraction/manufacturerValues");
    const elec = manufacturerValues.filter((v) => v.documentId === "DOC-modesto-elec-nov");
    const onPick = vi.fn();
    render(<DemoDocument values={elec} engagement={engagementConfig} selectedId={elec[0].id} onPick={onPick} />);

    expect(screen.getByLabelText("Page 1 of 2")).toBeInTheDocument();
    expect(screen.getByLabelText("Page 2 of 2")).toBeInTheDocument();
    // Location- and market-based read the same figure: one highlight picks both.
    const figure = screen.getByRole("button", { pressed: true });
    expect(figure).toHaveAttribute("data-ids", elec.map((v) => v.id).join(" "));
    fireEvent.click(figure);
    expect(onPick).toHaveBeenCalledWith(elec.map((v) => v.id));
  });

  it("draws the sample invoice whole too, its emissions basis included", async () => {
    const { DemoDocument } = await import("../components/demo/DemoDocument");
    const { preparedInvoiceValues } = await import("../fixtures/demo/preparedInvoice");
    render(<DemoDocument values={preparedInvoiceValues} engagement={engagementConfig} selectedId={null} onPick={vi.fn()} onAddValue={vi.fn()} />);
    expect(screen.getByText("Emissions basis (location-based)")).toBeInTheDocument();
    const highlighted = Array.from(document.querySelectorAll(".s1-dd-hl")).map((h) => h.textContent);
    expect(highlighted).toEqual(["01 Feb 2025 – 28 Feb 2025", "182,400 kWh", "1,240 kW", "0.223 kgCO2e/kWh", "40.68 tCO2e"]);
    // Its key and highlight switch, like any other demo document.
    expect(screen.getByRole("button", { name: "Extract" })).toBeInTheDocument();
  });

  it("marks a value the reading could not find where it belongs", async () => {
    const { DemoDocument } = await import("../components/demo/DemoDocument");
    const { manufacturerValues } = await import("../fixtures/extraction/manufacturerValues");
    const partial = manufacturerValues.filter((v) => v.documentId === "DOC-PARTIAL");
    render(<DemoDocument values={partial} engagement={engagementConfig} selectedId={null} onPick={vi.fn()} />);
    expect(screen.getByRole("button", { name: /Service period end date, not found/ })).toHaveClass("s1-dd-hl--missing");
    expect(screen.getByText("1 not found")).toBeInTheDocument();
  });

  it("draws a spreadsheet with every value cell highlighted", async () => {
    const { DemoDocument } = await import("../components/demo/DemoDocument");
    const { manufacturerValues } = await import("../fixtures/extraction/manufacturerValues");
    const workbook = manufacturerValues.filter((v) => v.documentId === "DOC-WORKBOOK");
    const { container } = render(<DemoDocument values={workbook} engagement={engagementConfig} selectedId={null} onPick={vi.fn()} />);
    expect(container.querySelectorAll(".s1-dd-hl")).toHaveLength(workbook.length);
  });
});

describe("evidence row menu", () => {
  it("floats above the page so no card can cut it off", () => {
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
    fireEvent.click(screen.getAllByRole("button", { expanded: false }).find((b) => b.getAttribute("aria-label")?.startsWith("Expand Electricity bill"))!);
    fireEvent.click(screen.getAllByRole("button", { name: /^Actions for / })[0]);
    const menu = screen.getByRole("menu");
    expect(menu).toHaveClass("s1-menu__panel--float");
    expect(menu.closest(".s1-ws-gr")).toBeNull();
  });
});

describe("highlight a figure the reading missed", () => {
  it("turns the page's other figures into targets and adds the one clicked, pre-filled from the page", async () => {
    const { DemoDocument } = await import("../components/demo/DemoDocument");
    const { manufacturerValues } = await import("../fixtures/extraction/manufacturerValues");
    const gas = manufacturerValues.filter((v) => v.documentId === "DOC-tualatin-gas-jan");
    const onAddValue = vi.fn();
    const { container } = render(
      <DemoDocument values={gas} engagement={engagementConfig} selectedId={null} onPick={vi.fn()} onAddValue={onAddValue} />
    );
    expect(container.querySelector(".s1-dd-fig")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Extract" }));
    fireEvent.click(container.querySelector('[data-anchor="heat-content"]')!);

    expect(screen.getByText("Add this figure as a value")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Add value" }));
    expect(onAddValue).toHaveBeenCalledWith(
      expect.objectContaining({ docAnchor: "heat-content", whatItIs: "Heat content", unit: "MMBtu", page: 1, scope: "not_placed" })
    );
  });

  it("fills in a value the reading could not find when the figure is named like it", async () => {
    const { DemoDocument } = await import("../components/demo/DemoDocument");
    const { manufacturerValues } = await import("../fixtures/extraction/manufacturerValues");
    const partial = manufacturerValues.filter((v) => v.documentId === "DOC-PARTIAL");
    const onAddValue = vi.fn();
    const { container } = render(
      <DemoDocument values={partial} engagement={engagementConfig} selectedId={null} onPick={vi.fn()} onAddValue={onAddValue} />
    );
    fireEvent.click(screen.getByRole("button", { name: "Extract" }));
    fireEvent.click(container.querySelector('[data-anchor="current-read-date"]')!);
    expect(screen.getByText("Fill in a value the reading missed")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Fill in" }));
    expect(onAddValue).toHaveBeenCalledWith(expect.objectContaining({ whatItIs: "Service period end date", value: "30 Sep 2025" }));
  });

  it("in review, a filled-in value replaces the gap, says it was not found, and the workspace hears of it", async () => {
    const { ExtractionReview } = await import("../components/ExtractionReview");
    const { manufacturerValues } = await import("../fixtures/extraction/manufacturerValues");
    const { useState } = await import("react");
    const gap = manufacturerValues.find((v) => v.documentId === "DOC-PARTIAL" && v.whatItIs === "Service period end date")!;
    let latest = manufacturerValues;
    const onValueAdded = vi.fn();
    let add: ((entry: import("../components/demo/DemoDocument").HighlightEntry) => void) | undefined;
    function Harness() {
      const [values, setValues] = useState(manufacturerValues);
      latest = values;
      return (
        <ExtractionReview
          engagement={engagementConfig}
          values={values}
          onValuesChange={setValues}
          initialDocumentId="DOC-PARTIAL"
          onSaveAsk={vi.fn()}
          onBack={vi.fn()}
          reviewerName="R. Iqbal"
          allowAddValue
          onValueAdded={onValueAdded}
          renderPage={(_id, _span, _box, _marks, pick) => {
            add = pick?.onAddValue;
            return <div>page</div>;
          }}
        />
      );
    }
    render(<Harness />);
    const { act } = await import("@testing-library/react");
    act(() => add!({ docAnchor: "current-read-date", whatItIs: "Service period end date", value: "30 Sep 2025", unit: "", scope: "not_placed", page: 1 }));

    const filled = latest.find((v) => v.id === gap.id)!;
    expect(filled).toMatchObject({ value: "30 Sep 2025", missing: false, reviewState: "corrected", originalValue: "not found", docAnchor: "current-read-date" });
    expect(filled.record.at(-1)).toMatchObject({ actor: "R. Iqbal", action: "filled in a value the reading missed", reason: "highlighted on page 1" });
    // Filled in where it was, not added beside it.
    expect(latest.filter((v) => v.documentId === "DOC-PARTIAL" && v.whatItIs === "Service period end date")).toHaveLength(1);
    expect(onValueAdded).toHaveBeenCalledWith(expect.objectContaining({ id: gap.id }), true);
  });
});
