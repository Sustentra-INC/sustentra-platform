/* @vitest-environment jsdom */
import { describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";

import * as lib from "../../../lib/api";
import { ApiError } from "../../../lib/api";
import { postAcceptAll, type AcceptAllPreview, type AcceptAllResult } from "../api/acceptAll";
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

type Api = {
  preview: ReturnType<typeof vi.fn<(documentId: string) => Promise<AcceptAllPreview>>>;
  accept: ReturnType<typeof vi.fn<(documentId: string, expected: number, fieldKeys?: string[]) => Promise<AcceptAllResult>>>;
};

/** A preview naming candidate ids, as the server sends it. */
const previewOf = (fields: string[], skipped: AcceptAllPreview["skipped"] = []): AcceptAllPreview => ({ would_accept: fields.length, fields, skipped, document_id: "DOC-1" });
const refused = (detail: string, extra: Record<string, unknown> = {}) => new ApiError(409, detail, { detail, ...extra }, null);

/** The document view over app-held values, as the app keeps them. */
function Screen({
  initial,
  api,
  onPersistReject,
  onValues,
  onAcceptedAll,
}: {
  initial: ReviewValue[];
  api: Api;
  onPersistReject?: (v: ReviewValue, reason: string) => Promise<void>;
  onValues?: (v: ReviewValue[]) => void;
  onAcceptedAll?: (documentId: string) => void;
}) {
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
      onPersistReject={onPersistReject}
      acceptAll={api}
      onAcceptedAll={onAcceptedAll}
      reviewerName="M. Osei"
    />
  );
}

const FOUR = () =>
  valuesOf([
    candidate("account_number", "5521-8890"),
    candidate("supplier_name", "Meridian"),
    candidate("rate_schedule", "E-19"),
    candidate("meter_number", "MTR-1", ["ai_suggested"]),
  ]);

describe("Accept all on its own endpoints", () => {
  it("counts from the preview, lists its fields, sends one POST with that count, and records each accept", async () => {
    let latest: ReviewValue[] = [];
    const onAcceptedAll = vi.fn();
    const api: Api = {
      preview: vi
        .fn()
        .mockResolvedValueOnce(previewOf(["account_number", "supplier_name", "rate_schedule"], [{ field: "meter_number", reason: "ai_reading" }]))
        .mockResolvedValue(previewOf([], [{ field: "meter_number", reason: "ai_reading" }])),
      accept: vi.fn().mockResolvedValue({ accepted: 3, accepted_fields: ["account_number", "supplier_name", "rate_schedule"], skipped: [], document_id: "DOC-1" }),
    };
    render(<Screen initial={FOUR()} api={api} onValues={(v) => (latest = v)} onAcceptedAll={onAcceptedAll} />);

    fireEvent.click(await screen.findByRole("button", { name: "Accept all (3)" }));
    expect(api.preview).toHaveBeenCalledWith("DOC-1");
    expect(screen.getByRole("button", { name: "1 value needs a look first" })).toBeInTheDocument();
    expect(screen.getByText("Left for you: 1 suggested by Sustentra's AI.")).toBeInTheDocument();
    const dialog = screen.getByRole("dialog", { name: "Accept 3 values?" });
    expect(dialog).toHaveTextContent("This accepts every remaining value in bill.pdf as read and signs them off as preparer. Values that need a look first (1) are left for you.");
    expect(within(dialog).getAllByRole("listitem")).toHaveLength(3);

    fireEvent.click(within(dialog).getByRole("button", { name: "Accept 3 values" }));
    await waitFor(() => expect(api.accept).toHaveBeenCalledWith("DOC-1", 3));
    expect(api.accept).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.queryByRole("button", { name: /^Accept all/ })).toBeNull());
    expect(onAcceptedAll).toHaveBeenCalledWith("DOC-1");
    expect(api.preview).toHaveBeenCalledTimes(2); // again after the POST: now 0

    const byName = new Map(latest.map((v) => [v.whatItIs, v]));
    expect(byName.get("meter_number")?.reviewState).toBe("to_review");
    const taken = latest.filter((v) => v.reviewState === "accepted");
    expect(taken).toHaveLength(3);
    for (const v of taken) {
      expect(v.record.at(-1)).toMatchObject({ kind: "human", actor: "M. Osei", action: "accepted as read" });
      expect(v.record.at(-1)?.batch?.id).toMatch(/^accept-all-/);
    }
    // The Activity log shows the batch as one line.
    const log = engagementActivity({ evidence: [DOC], values: latest, asks: [], findings: [] });
    expect(log.filter((e) => e.kind === "review").map((e) => `${e.who} ${e.what}`)).toEqual(["M. Osei accepted 3 values in bill.pdf (Accept all)"]);
  });

  it("PRO-89: names the service period start before its end, whatever order the server sends", async () => {
    const api: Api = {
      preview: vi.fn().mockResolvedValue(previewOf(["service_period_end", "account_number", "service_period_start"])),
      accept: vi.fn(),
    };
    const initial = valuesOf([
      candidate("service_period_start", "2025-07-01"),
      candidate("service_period_end", "2025-07-31"),
      candidate("account_number", "KGE-1"),
    ]);
    render(<Screen initial={initial} api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Accept all (3)" }));
    const rows = within(screen.getByRole("dialog")).getAllByRole("listitem").map((li) => li.firstElementChild?.textContent);
    expect(rows).toEqual(["service_period_start", "service_period_end", "account_number"]);
  });

  it("counts values as the server does: one reading feeding two data points is two values on one card", async () => {
    // Two candidates with the same figure from the same spot: one card in the list, two values in every count.
    const twins = valuesOf([
      { ...candidate("activity_quantity", "12400"), candidate_id: "q1" },
      { ...candidate("activity_quantity", "12400"), candidate_id: "q2" },
      candidate("supplier_name", "Meridian"),
    ]);
    const api: Api = {
      preview: vi.fn().mockResolvedValue(previewOf(["q1", "q2", "supplier_name"])),
      accept: vi.fn().mockResolvedValue({ accepted: 3, accepted_fields: ["q1", "q2", "supplier_name"], skipped: [], document_id: "DOC-1" }),
    };
    render(<Screen initial={twins} api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Accept all (3)" }));
    const dialog = screen.getByRole("dialog", { name: "Accept 3 values?" });
    expect(within(dialog).getAllByRole("listitem")).toHaveLength(2); // two cards listed
    fireEvent.click(within(dialog).getByRole("button", { name: "Accept 3 values" }));
    await waitFor(() => expect(api.accept).toHaveBeenCalledWith("DOC-1", 3));
  });

  it("PRO-92: says how many values Accept all leaves and why, for every reason the server gives", async () => {
    // Sky: "when accept all, only part of the data points are accepted". The server leaves a bill's values when its
    // record has no accepted dates, when the read stopped partway, or when the category is locked; the screen said
    // nothing of those, so the numbers did not add up.
    const api: Api = {
      preview: vi.fn().mockResolvedValue({
        ...previewOf(["account_number"], [
          { field: "supplier_name", reason: "date_missing" },
          { field: "rate_schedule", reason: "date_missing" },
          { field: "meter_number", reason: "partly_read" },
        ]),
        values: 4,
      }),
      accept: vi.fn(),
    };
    render(<Screen initial={FOUR()} api={api} />);
    expect(await screen.findByRole("button", { name: "Accept all (1)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "3 values need a look first" })).toBeInTheDocument();
    expect(screen.getByText("Left for you: 2 on a bill with no accepted service dates, 1 from a read that stopped partway.")).toBeInTheDocument();
  });

  it("is hidden when would_accept is 0, and the look-first line goes to the first skipped value", async () => {
    const api: Api = {
      preview: vi.fn().mockResolvedValue(previewOf([], [{ field: "supplier_name", reason: "flagged" }, { field: "account_number", reason: "already_decided" }])),
      accept: vi.fn(),
    };
    render(<Screen initial={FOUR()} api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "1 value needs a look first" }));
    expect(screen.queryByRole("button", { name: /^Accept all/ })).toBeNull();
    expect(document.querySelector(".s1-xr-card.is-sel")).toHaveTextContent("supplier_name");
  });

  it("Cancel changes nothing", async () => {
    const onValues = vi.fn();
    const api: Api = { preview: vi.fn().mockResolvedValue(previewOf(["account_number", "supplier_name"])), accept: vi.fn() };
    render(<Screen initial={FOUR()} api={api} onValues={onValues} />);
    fireEvent.click(await screen.findByRole("button", { name: "Accept all (2)" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onValues).not.toHaveBeenCalled();
    expect(api.accept).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByRole("button", { name: "Accept all (2)" })).toHaveFocus());
  });

  it("count_changed: previews again and asks again with the new number", async () => {
    const api: Api = {
      preview: vi.fn().mockResolvedValueOnce(previewOf(["account_number", "supplier_name", "rate_schedule"])).mockResolvedValue(previewOf(["account_number", "supplier_name"])),
      accept: vi.fn().mockRejectedValueOnce(refused("count_changed", { current_count: 2 })).mockResolvedValue({ accepted: 2, accepted_fields: ["account_number", "supplier_name"], skipped: [], document_id: "DOC-1" }),
    };
    render(<Screen initial={FOUR()} api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Accept all (3)" }));
    fireEvent.click(screen.getByRole("button", { name: "Accept 3 values" }));
    const again = await screen.findByRole("dialog", { name: "Accept 2 values?" });
    expect(again).toHaveTextContent("The document changed. 2 values now.");
    fireEvent.click(within(again).getByRole("button", { name: "Accept 2 values" }));
    await waitFor(() => expect(api.accept).toHaveBeenLastCalledWith("DOC-1", 2));
  });

  it("busy_try_again: retries once after a pause, then offers Try again", async () => {
    const api: Api = {
      preview: vi.fn().mockResolvedValue(previewOf(["account_number"])),
      accept: vi.fn().mockRejectedValue(refused("busy_try_again")),
    };
    render(<Screen initial={FOUR()} api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Accept all (1)" }));
    fireEvent.click(screen.getByRole("button", { name: "Accept 1 value" }));
    expect(await screen.findByText(/Someone else was saving on this document/, {}, { timeout: 3000 })).toBeInTheDocument();
    expect(api.accept).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(api.accept).toHaveBeenCalledTimes(3));
  });

  it("still being read: the button is disabled and says when it will be there", async () => {
    const api: Api = { preview: vi.fn().mockRejectedValue(refused("document_processing")), accept: vi.fn() };
    render(<Screen initial={FOUR()} api={api} />);
    expect(await screen.findByText("Still being read. Accept all is available when the read finishes.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Accept all" })).toBeDisabled();
  });

  it("set aside, a summary document or an archived engagement: no button, one line", async () => {
    const api: Api = { preview: vi.fn().mockRejectedValue(refused("engagement_archived")), accept: vi.fn() };
    render(<Screen initial={FOUR()} api={api} />);
    expect(await screen.findByText("This engagement is archived, so values can't be accepted.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Accept all/ })).toBeNull();
  });

  it("waits for a Reject still saving before it asks or accepts", async () => {
    let finishReject: () => void = () => {};
    const onPersistReject = vi.fn(() => new Promise<void>((resolve) => (finishReject = resolve)));
    const api: Api = {
      preview: vi.fn().mockResolvedValue(previewOf(["account_number", "supplier_name", "rate_schedule"])),
      accept: vi.fn().mockResolvedValue({ accepted: 2, accepted_fields: ["supplier_name", "rate_schedule"], skipped: [], document_id: "DOC-1" }),
    };
    render(<Screen initial={FOUR()} api={api} onPersistReject={onPersistReject} />);
    await screen.findByRole("button", { name: "Accept all (3)" });
    // Reject the first value; its save stays pending.
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Why is this value not used?" }), { target: { value: "Wrong account" } });
    fireEvent.click(screen.getByRole("button", { name: "Reject value" }));
    expect(onPersistReject).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Accept all (3)" }));
    fireEvent.click(screen.getByRole("button", { name: "Accept 3 values" }));
    await new Promise((r) => setTimeout(r, 50));
    expect(api.accept).not.toHaveBeenCalled();
    expect(api.preview).toHaveBeenCalledTimes(1); // the preview after the Reject waits too
    await act(async () => finishReject());
    await waitFor(() => expect(api.accept).toHaveBeenCalledTimes(1));
    expect(api.preview.mock.calls.length).toBeGreaterThanOrEqual(2);
  });
});

describe("Accept all on one calculation line's tab of a document", () => {
  const all = () =>
    valuesOf([
      candidate("account_number", "5521-8890"),
      candidate("supplier_name", "Meridian"),
      candidate("rate_schedule", "E-19"),
      candidate("meter_number", "MTR-1", ["some_warning"]),
    ]);
  const tabOf = (...names: string[]) => all().filter((v) => names.includes(v.whatItIs));
  /** The server's preview is always of the whole document. */
  const whole = previewOf(["account_number", "supplier_name", "rate_schedule"], [{ field: "meter_number", reason: "flagged" }]);

  function Tab({ values, api }: { values: ReviewValue[]; api: Api }) {
    return (
      <ExtractionReview
        engagement={engagementConfig}
        values={values}
        onValuesChange={() => {}}
        initialDocumentId="DOC-1"
        onSaveAsk={vi.fn()}
        acceptAll={{ ...api, listedOnly: true }}
        lineLabel="Diesel Fuel · Company-wide"
        reviewerName="M. Osei"
      />
    );
  }

  it("counts, confirms and sends the tab's values alone, leaving the other tab's to its own button", async () => {
    const api: Api = {
      preview: vi.fn().mockResolvedValue(whole),
      accept: vi.fn().mockResolvedValue({ accepted: 2, accepted_fields: ["account_number", "supplier_name"], skipped: [], document_id: "DOC-1" }),
    };
    const view = render(<Tab values={tabOf("account_number", "supplier_name")} api={api} />);

    fireEvent.click(await screen.findByRole("button", { name: "Accept all (2)" }));
    expect(screen.queryByRole("button", { name: /need.? a look first/ })).toBeNull(); // the flagged one is the other tab's
    const dialog = screen.getByRole("dialog", { name: "Accept 2 values?" });
    expect(within(dialog).getAllByRole("listitem")).toHaveLength(2);
    expect(dialog).toHaveTextContent("This accepts every remaining value of Diesel Fuel · Company-wide in ");
    fireEvent.click(within(dialog).getByRole("button", { name: "Accept 2 values" }));
    await waitFor(() => expect(api.accept).toHaveBeenCalledWith("DOC-1", 2, ["account_number", "supplier_name"]));
    expect(api.preview).toHaveBeenCalledWith("DOC-1");

    // The other tab, in the same open panel.
    view.rerender(<Tab values={tabOf("rate_schedule", "meter_number")} api={api} />);
    expect(await screen.findByRole("button", { name: "Accept all (1)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "1 value needs a look first" })).toBeInTheDocument();
    expect(api.accept).toHaveBeenCalledTimes(1);
  });

  it("asks again with the tab's new number when the document changed (count_changed)", async () => {
    const api: Api = {
      preview: vi.fn().mockResolvedValueOnce(whole).mockResolvedValue(previewOf(["supplier_name", "rate_schedule"])),
      accept: vi.fn().mockRejectedValueOnce(refused("count_changed", { current_count: 1 })),
    };
    render(<Tab values={tabOf("account_number", "supplier_name")} api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Accept all (2)" }));
    fireEvent.click(screen.getByRole("button", { name: "Accept 2 values" }));
    const dialog = await screen.findByRole("dialog", { name: "Accept 1 value?" });
    expect(within(dialog).getAllByRole("listitem")).toHaveLength(1);
  });

  it("puts the tab's ids in the POST", async () => {
    const sent = vi.spyOn(lib, "api").mockResolvedValue({} as never);
    await postAcceptAll("ENG-1", "DOC-1", 2, ["a", "b"]);
    expect(sent).toHaveBeenCalledWith("/engagements/ENG-1/documents/DOC-1/accept-all", { method: "POST", body: { include_flagged: false, field_keys: ["a", "b"], expected_count: 2 } });
    sent.mockRestore();
  });
});
