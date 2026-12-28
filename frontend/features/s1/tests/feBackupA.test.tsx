/* @vitest-environment jsdom */
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { ApiError } from "../../../lib/api";
import { mapBackendCandidateToExtractedField, type BackendExtractionCandidateLike } from "../adapters/fieldAdapter";
import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import { reviewValuesFromFields } from "../adapters/reviewValueAdapter";
import { NEEDS_A_LOOK, type AcceptAllPreview } from "../api/acceptAll";
import { setupSaveError } from "../api/engagements";
import type { Recalculation } from "../api/recalculation";
import { CountedAsZeroNote } from "../components/CountedAsZeroNote";
import { ExtractionReview } from "../components/ExtractionReview";
import { DateMissingDot, qualityIssueLines } from "../components/QualityChecksPanel";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EvidenceItem } from "../types";
import type { ReviewValue } from "../types/review";
import { liveStatementFigures } from "../utils/outputStatement";
import liveExample from "./fixtures/recalculationLive.json";

afterEach(cleanup);

const DOC = { documentId: "DOC-1", filename: "bill.pdf", format: "pdf", uploadedAt: "2026-10-20T09:00:00Z", detectedType: "Electricity bill" } as unknown as EvidenceItem;
const candidate = (name: string, value: string | null, flags: string[] = []): BackendExtractionCandidateLike => ({
  candidate_id: name,
  evidence_id: "EV-1",
  document_id: "DOC-1",
  field_name: name,
  display_label: name,
  normalized_value: value,
  unit: null,
  validation_flags: flags,
  source_reference: { text_snippet: `${name} ${value}`, page_number: 1 },
});
const valuesOf = (cs: BackendExtractionCandidateLike[]) =>
  reviewValuesFromFields(cs.map((c) => mapBackendCandidateToExtractedField(c, "CT-S2-ELEC")), [DOC]);

describe("service period: the red dot", () => {
  it("shows the words for a record with no accepted service period, and nothing otherwise", () => {
    const { container, rerender } = render(<DateMissingDot missing />);
    expect(screen.getByText("No service period: check the bill's dates")).toHaveClass("s1-state--blocking");
    rerender(<DateMissingDot missing={false} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<DateMissingDot missing={undefined} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("no longer says a document with no service period is counted in full", () => {
    const checks = [{ check: "N-003", documents: ["d1"], detail: {} }] as never;
    expect(qualityIssueLines(checks, "d1", (id) => id)).toEqual([]);
  });
});

describe("totals that count a category as 0", () => {
  const base = liveExample as unknown as Recalculation;
  const flagged: Recalculation = {
    ...base,
    totals_counted_as_zero: {
      scope1: { includes_counted_as_zero: true, counted_as_zero: [{ source: "process_sources", label: "Process sources", reason: "not_built" }, { source: "agricultural_sources", label: "Agricultural sources", reason: "no_evidence" }] },
      scope2_location: { includes_counted_as_zero: false, counted_as_zero: [] },
      inventory_location: { includes_counted_as_zero: true, counted_as_zero: [{ source: "process_sources", label: "Process sources", reason: "not_built" }] },
    },
  };

  it("carries the server's labels on the box and inventory totals, and only where the flag is true", () => {
    const { boxTotals, inventory } = liveResultsFromRecalculation(flagged);
    expect(boxTotals.scope1?.countedAsZero).toEqual(["Process sources", "Agricultural sources"]);
    expect(boxTotals.scope2_location?.countedAsZero).toBeUndefined();
    expect(inventory.location.countedAsZero).toEqual(["Process sources"]);
    expect(inventory.market.countedAsZero).toBeUndefined();
  });

  it("reaches the Output statement's scope total rows", () => {
    const { lines, boxTotals, inventory } = liveResultsFromRecalculation(flagged);
    const statement = liveStatementFigures(lines, boxTotals, inventory, flagged.tolerance_pct);
    expect(statement.rows.find((r) => r.total && r.label.startsWith("Total Scope 1"))?.countedAsZero ?? statement.rows.filter((r) => r.total)[0].countedAsZero).toEqual(["Process sources", "Agricultural sources"]);
  });

  it("drops the browser-built 'Counted as 0' line for a total the server sent, and keeps it where the server sent nothing", () => {
    const { boxTotals } = liveResultsFromRecalculation(flagged);
    // Scope 1 and Scope 2 location carry the server's data: only its line shows.
    expect(boxTotals.scope1?.notes ?? []).not.toContainEqual(expect.stringContaining("Counted as 0"));
    expect(boxTotals.scope2_location?.notes ?? []).not.toContainEqual(expect.stringContaining("Counted as 0"));
    // With no server data at all (older backend, demo), the old line stays as the fallback.
    const { boxTotals: older } = liveResultsFromRecalculation(base);
    expect(older.scope1?.notes).toEqual([
      "Counted as 0 (not calculated yet): process sources, purchased industrial gases, agricultural sources.",
    ]);
    expect(older.scope1?.countedAsZero).toBeUndefined();
  });

  it("is worded as the ticket says", () => {
    render(<CountedAsZeroNote labels={["Process sources", "Agricultural sources"]} />);
    expect(screen.getByText("Includes categories counted as 0: Process sources, Agricultural sources")).toBeInTheDocument();
  });
});

describe("Scope 3 refusal", () => {
  it.each(["scope3_not_available", "data_scope_invalid"])("shows the server's message for %s", (code) => {
    const error = new ApiError(422, "x", { detail: { code, message: "The server's sentence." } }, null);
    expect(setupSaveError(error)).toEqual({ place: "page", message: "The server's sentence." });
  });
});

type PersistCorrect = (v: ReviewValue, next: { value: string; unit: string }, reason?: string) => Promise<void>;

function Harness({ initial, onPersistCorrect }: { initial: ReviewValue[]; onPersistCorrect: PersistCorrect }) {
  const [values, setValues] = useState(initial);
  return (
    <ExtractionReview
      engagement={engagementConfig}
      values={values}
      onValuesChange={(update) => setValues(update)}
      initialDocumentId="DOC-1"
      onSaveAsk={vi.fn()}
      reviewerName="Rae Reviewer"
      onPersistCorrect={onPersistCorrect}
    />
  );
}

describe("the Reason box on Correct", () => {
  it("is required for a value that is there, and goes to the server as the note", async () => {
    const persist = vi.fn<PersistCorrect>(() => Promise.resolve());
    render(<Harness initial={valuesOf([candidate("supplier_name", "Meridian")])} onPersistCorrect={persist} />);
    fireEvent.click(screen.getByRole("button", { name: "Correct" }));
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "Meridian Energy" } });
    expect(screen.getByRole("button", { name: "Save correction" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "  Printed on the bill  " } });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(persist).toHaveBeenCalledTimes(1));
    expect(persist.mock.calls[0][2]).toBe("Printed on the bill");
  });

  it("shows the server's 422 under the box and keeps what was typed", async () => {
    const persist = vi.fn<PersistCorrect>(() => Promise.reject(new Error("reason_required")));
    render(<Harness initial={valuesOf([candidate("supplier_name", "Meridian")])} onPersistCorrect={persist} />);
    fireEvent.click(screen.getByRole("button", { name: "Correct" }));
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "Meridian Energy" } });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Say why the value is corrected");
    expect(screen.getByLabelText(/^Reason/)).toHaveValue("x");
    expect(screen.getByLabelText("Value")).toHaveValue("Meridian Energy");
  });

  it("shows other failures as a toast, not under the Reason box, and never a raw code", async () => {
    const persist = vi.fn<PersistCorrect>(() => Promise.reject(new Error("busy_try_again")));
    render(<Harness initial={valuesOf([candidate("supplier_name", "Meridian")])} onPersistCorrect={persist} />);
    fireEvent.click(screen.getByRole("button", { name: "Correct" }));
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "Meridian Energy" } });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(screen.getByText(/Correction not saved, back as it was/)).toBeInTheDocument());
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText(/busy_try_again/)).toBeNull();
  });

  it("saves a value the reading missed without a reason", async () => {
    const persist = vi.fn<PersistCorrect>(() => Promise.resolve());
    render(<Harness initial={valuesOf([candidate("activity_quantity", null)])} onPersistCorrect={persist} />);
    fireEvent.click(screen.getByRole("button", { name: "Enter value" }));
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "1048" } });
    fireEvent.change(screen.getByLabelText("Unit"), { target: { value: "therms" } }); // a quantity has one
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(persist).toHaveBeenCalledTimes(1));
    expect(persist.mock.calls[0][2]).toBeUndefined();
  });

  it("shows note_invalid as the server sent it", async () => {
    const persist = vi.fn<PersistCorrect>(() => Promise.reject(new Error("note_invalid")));
    render(<Harness initial={valuesOf([candidate("supplier_name", "Meridian")])} onPersistCorrect={persist} />);
    fireEvent.click(screen.getByRole("button", { name: "Correct" }));
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "Meridian Energy" } });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("note_invalid");
  });
});

describe("Accept all holds a value Sustentra's AI read differently", () => {
  it("counts ai_disagrees among the values that need a look, and names what the AI read", async () => {
    expect(NEEDS_A_LOOK.has("ai_disagrees")).toBe(true);
    const preview: AcceptAllPreview = {
      would_accept: 1,
      fields: ["account_number"],
      skipped: [{ field: "meter_number", reason: "ai_disagrees", ai_alternative: { value: 6939.6, unit: "therm" } }],
      document_id: "DOC-1",
    };
    const api = { preview: vi.fn().mockResolvedValue(preview), accept: vi.fn() };
    function Screen() {
      const [values, setValues] = useState(valuesOf([candidate("account_number", "5521"), candidate("meter_number", "MTR-1", ["ai_disagrees"])]));
      return <ExtractionReview engagement={engagementConfig} values={values} onValuesChange={(u) => setValues(u)} initialDocumentId="DOC-1" onSaveAsk={vi.fn()} acceptAll={api} reviewerName="R" />;
    }
    render(<Screen />);
    expect(await screen.findByRole("button", { name: "1 value needs a look first" })).toBeInTheDocument();
    expect(screen.getByText("Left for you: Sustentra's AI read 6939.6 therm here: check it.")).toBeInTheDocument();
    expect(within(document.body).queryByText(/ai_disagrees/)).toBeNull();
  });
});
