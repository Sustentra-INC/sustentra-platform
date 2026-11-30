/* @vitest-environment jsdom */
import { describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useEffect, useState } from "react";

import { mapBackendCandidateToExtractedField, type BackendExtractionCandidateLike } from "../adapters/fieldAdapter";
import { reviewValuesFromFields } from "../adapters/reviewValueAdapter";
import { ExtractionReview } from "../components/ExtractionReview";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EvidenceItem } from "../types";
import type { ReviewValue } from "../types/review";
import { engagementActivity } from "../utils/engagementActivity";

const DOC = {
  documentId: "DOC-1",
  filename: "bill.pdf",
  format: "pdf",
  uploadedAt: "2026-10-20T09:00:00Z",
  uploadedBy: { name: "Client" },
  detectedType: "Electricity bill",
} as unknown as EvidenceItem;

const candidate = (name: string, value: string, flags: string[] = []): BackendExtractionCandidateLike => ({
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

/** The document view over app-held values, as the app keeps them. */
function Screen({ initial, onPersistAccept, onValues }: { initial: ReviewValue[]; onPersistAccept?: (v: ReviewValue) => Promise<void>; onValues?: (v: ReviewValue[]) => void }) {
  const [values, setValues] = useState(initial);
  return (
    <ExtractionReview
      engagement={engagementConfig}
      values={values}
      onValuesChange={(update) =>
        setValues((cur) => {
          const next = update(cur);
          onValues?.(next);
          return next;
        })
      }
      initialDocumentId="DOC-1"
      onSaveAsk={vi.fn()}
      onBack={vi.fn()}
      onPersistAccept={onPersistAccept}
      reviewerName="M. Osei"
    />
  );
}

describe("Accept all on a document", () => {
  it("counts what it can take, confirms, and accepts each exactly as one Accept does", () => {
    let latest: ReviewValue[] = [];
    const initial = valuesOf([
      candidate("account_number", "5521-8890"),
      candidate("supplier_name", "Meridian"),
      candidate("rate_schedule", "E-19"),
      candidate("meter_number", "MTR-1", ["ai_suggested"]),
    ]);
    render(<Screen initial={initial} onValues={(v) => (latest = v)} />);

    const button = screen.getByRole("button", { name: "Accept all (3)" });
    expect(screen.getByRole("button", { name: "1 value needs a look first" })).toBeInTheDocument();
    fireEvent.click(button);
    const dialog = screen.getByRole("dialog", { name: "Accept 3 values?" });
    expect(dialog).toHaveTextContent("This accepts every remaining value in bill.pdf as read and signs them off as preparer. Values that need a look first (1) are left for you.");
    expect(within(dialog).getAllByRole("listitem")).toHaveLength(3);

    fireEvent.click(within(dialog).getByRole("button", { name: "Accept 3 values" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByRole("button", { name: /^Accept all/ })).toBeNull();

    const byName = new Map(latest.map((v) => [v.whatItIs, v]));
    expect(byName.get("meter_number")?.reviewState).toBe("to_review");
    const taken = latest.filter((v) => v.reviewState === "accepted");
    expect(taken).toHaveLength(3);
    for (const v of taken) {
      expect(v.record.at(-1)).toMatchObject({ kind: "human", actor: "M. Osei", action: "accepted as read" });
      expect(v.record.at(-1)?.batch?.id).toMatch(/^accept-all-/);
    }

    // The Activity log shows the batch as one line, counted in cards.
    const log = engagementActivity({ evidence: [DOC], values: latest, asks: [], findings: [] });
    expect(log.filter((e) => e.kind === "review").map((e) => `${e.who} ${e.what}`)).toEqual(["M. Osei accepted 3 values in bill.pdf (Accept all)"]);
  });

  it("is hidden when nothing is left to take, and the look-first line goes to the first flagged value", () => {
    render(<Screen initial={valuesOf([candidate("account_number", "1", ["ai_suggested"]), candidate("meter_number", "2", ["ai_suggested"])])} />);
    expect(screen.queryByRole("button", { name: /^Accept all/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "2 values need a look first" }));
    expect(document.querySelector(".s1-xr-card.is-sel")).toHaveTextContent("account_number");
  });

  it("Cancel changes nothing", async () => {
    const onValues = vi.fn();
    render(<Screen initial={valuesOf([candidate("account_number", "1"), candidate("supplier_name", "2")])} onValues={onValues} />);
    fireEvent.click(screen.getByRole("button", { name: "Accept all (2)" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onValues).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByRole("button", { name: "Accept all (2)" })).toHaveFocus());
  });

  it("live mode saves one at a time with progress, and stops at the first error", async () => {
    let latest: ReviewValue[] = [];
    const saves: string[] = [];
    let fail: (e: Error) => void = () => {};
    let pass: () => void = () => {};
    const onPersistAccept = vi.fn(
      (v: ReviewValue) =>
        new Promise<void>((resolve, reject) => {
          saves.push(v.whatItIs);
          pass = resolve;
          fail = reject;
        })
    );
    render(
      <Screen
        initial={valuesOf([candidate("account_number", "1"), candidate("supplier_name", "2"), candidate("rate_schedule", "3")])}
        onPersistAccept={onPersistAccept}
        onValues={(v) => (latest = v)}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Accept all (3)" }));
    fireEvent.click(screen.getByRole("button", { name: "Accept 3 values" }));
    expect(screen.getByRole("button", { name: "Accepting 1 of 3…" })).toBeDisabled();
    expect(saves).toHaveLength(1);

    await act(async () => pass());
    expect(latest.filter((v) => v.reviewState === "accepted")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Accepting 2 of 3…" })).toBeInTheDocument();
    expect(saves).toHaveLength(2);

    await act(async () => fail(new Error("The server is not reachable.")));
    expect(saves).toHaveLength(2);
    expect(latest.filter((v) => v.reviewState === "accepted")).toHaveLength(1);
    expect(screen.getByText("Stopped after 1 value of 3. The server is not reachable.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Accept all (2)" })).toBeEnabled();
  });

  it("live mode holds the queued cards: their own Reject waits, and a card decided elsewhere mid-run is skipped", async () => {
    let pass: () => void = () => {};
    const saves: string[] = [];
    const onPersistAccept = vi.fn(
      (v: ReviewValue) =>
        new Promise<void>((resolve) => {
          saves.push(v.whatItIs);
          pass = resolve;
        })
    );
    // What the page holds, and a way to change it from outside (another tab, a reload).
    const page: { latest: ReviewValue[]; setOutside: (update: (cur: ReviewValue[]) => ReviewValue[]) => void } = {
      latest: [],
      setOutside: () => {},
    };
    function Live() {
      const [values, setValues] = useState(
        valuesOf([candidate("account_number", "1"), candidate("supplier_name", "2"), candidate("rate_schedule", "3")])
      );
      useEffect(() => {
        page.setOutside = setValues;
        page.latest = values;
      }, [values]);
      return (
        <ExtractionReview
          engagement={engagementConfig}
          values={values}
          onValuesChange={(update) => setValues((cur) => update(cur))}
          initialDocumentId="DOC-1"
          onSaveAsk={vi.fn()}
          onBack={vi.fn()}
          onPersistAccept={onPersistAccept}
          onPersistReject={vi.fn(() => Promise.resolve())}
          reviewerName="M. Osei"
        />
      );
    }
    render(<Live />);
    fireEvent.click(screen.getByRole("button", { name: "Accept all (3)" }));
    fireEvent.click(screen.getByRole("button", { name: "Accept 3 values" }));
    expect(saves).toEqual(["account_number"]);

    // While the run is on, every queued card's own actions wait (they are disabled, as during a save).
    for (const button of screen.getAllByRole("button", { name: "Reject" })) expect(button).toBeDisabled();

    // A queued card is decided elsewhere (another tab, a reload) before its turn: the run leaves it.
    act(() =>
      page.setOutside((cur) =>
        cur.map((v) => (v.whatItIs === "rate_schedule" ? { ...v, reviewState: "rejected" as const } : v))
      )
    );
    await act(async () => pass());
    expect(saves).toEqual(["account_number", "supplier_name"]);
    await act(async () => pass());
    expect(saves).toEqual(["account_number", "supplier_name"]);
    expect(page.latest.find((v) => v.whatItIs === "rate_schedule")?.reviewState).toBe("rejected");
    expect(page.latest.filter((v) => v.reviewState === "accepted")).toHaveLength(2);
    expect(screen.getByText("Accepted 2 values from this document")).toBeInTheDocument();
    // The run is over: the remaining card's actions are back.
    await waitFor(() => expect(screen.queryByRole("button", { name: /^Accepting/ })).toBeNull());
  });
});
