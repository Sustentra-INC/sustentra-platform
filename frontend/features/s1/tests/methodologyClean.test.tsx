/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mock = vi.hoisted(() => ({ data: null as unknown }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((_path: string, options?: { method?: string }) => Promise.resolve(options?.method ? {} : mock.data)),
}));

import { api } from "../../../lib/api";
import { BackendMethodologyReview } from "../components/BackendMethodologyReview";

/** Methodology review with nothing found, and with values made from Setup and the supporting documents. */

const def = { group_label: "x", user_added: false };

function page(fields: Record<string, unknown>[], extraCatalog: Record<string, unknown>[] = []): Record<string, unknown> {
  return {
    ai: { enabled: true, reason_code: null, reason: null },
    groups: [
      { group: "boundary", label: "Organizational boundary" },
      { group: "scope1", label: "Scope 1 emission categories" },
      { group: "gwp", label: "GWP factors source" },
    ],
    row_groups: ["entities"],
    prefill_ran_at: "2026-12-01T10:00:00Z",
    catalog: [
      { ...def, field_id: "reporting_period", group: "boundary", label: "Reporting period", kind: "date_range" },
      { ...def, field_id: "category:scope1:stationary", group: "scope1", label: "Scope 1 Stationary Combustion", kind: "enum", allowed: ["Yes", "No", "Not detected"] },
      { ...def, field_id: "category:scope1:mobile", group: "scope1", label: "Scope 1 Mobile Combustion", kind: "enum", allowed: ["Yes", "No", "Not detected"] },
      { ...def, field_id: "gwp", group: "gwp", label: "GWP", kind: "gwp", allowed: { set: ["AR5"], horizon: ["100-year"] }, parts: [] },
      ...extraCatalog,
    ],
    fields: [
      ...fields,
    ].map((f) => ({ user_added: false, suggestion: null, decision: null, history: [], display_state: "not_detected", ...f })),
  };
}

const empty = () => page([{ field_id: "reporting_period" }, { field_id: "category:scope1:stationary" }, { field_id: "category:scope1:mobile" }, { field_id: "gwp" }]);

const known = (origin: "setup" | "evidence", value: unknown, more: Record<string, unknown> = {}) => ({
  value,
  quote: "",
  document_id: "",
  file_name: "",
  source_reference: null,
  origin,
  model: "",
  request_id: "",
  suggested_at: "2026-12-09T10:00:00Z",
  ...more,
});

async function open(data: unknown) {
  mock.data = data;
  render(<BackendMethodologyReview engagementId="e1" onOpenDocument={vi.fn()} onActivity={vi.fn()} />);
  await screen.findByText("Reporting period");
}

beforeEach(() => vi.mocked(api).mockClear());
afterEach(cleanup);

describe("Methodology review with nothing found", () => {
  it("never says Not detected, Not checked yet or Not decided yet", async () => {
    await open(empty());
    const text = document.body.textContent ?? "";
    expect(text).not.toContain("Not detected");
    expect(text).not.toContain("Not checked yet");
    expect(text).not.toContain("Not decided yet");
  });

  it("hides the zero count in the header", async () => {
    await open(empty());
    expect(screen.queryByText(/suggested, waiting for review/)).toBeNull();
  });

  it("says Nothing found yet once in each box that has no value, and keeps the rows and their Edit", async () => {
    await open(empty());
    expect(screen.getAllByText("Nothing found yet.")).toHaveLength(3); // boundary, scope 1, GWP
    const box = screen.getByRole("heading", { name: "Scope 1 emission categories" }).closest("section") as HTMLElement;
    expect(within(box).getAllByText("Nothing found yet.")).toHaveLength(1);
    expect(within(box).getByRole("button", { name: "Edit: Scope 1 Stationary Combustion" })).toBeTruthy();
    expect(within(box).getByRole("button", { name: "Edit: Scope 1 Mobile Combustion" })).toBeTruthy();
  });

  it("leaves the empty GWP row without a lone dash", async () => {
    await open(empty());
    const box = screen.getByRole("heading", { name: "GWP factors source" }).closest("section") as HTMLElement;
    expect(box.textContent).not.toContain("—");
  });

  it("shows no Review count for an entity table with no entities", async () => {
    await open(empty());
    expect(document.body.textContent).not.toMatch(/0 of 0/i);
  });
});

describe("Methodology review with values the engagement already knows", () => {
  const withKnown = () =>
    page([
      { field_id: "reporting_period", display_state: "has_value", suggestion: known("setup", { start: "2025-01-01", end: "2025-12-31", basis: "Calendar year" }, { from: "Engagement setup · Reporting period" }) },
      {
        field_id: "category:scope1:stationary",
        display_state: "has_value",
        suggestion: known("evidence", "Yes", { from: "Supporting documents", documents: [{ document_id: "d1", file_name: "Boiler fuel log.pdf" }, { document_id: "d2", file_name: "Gas bill.pdf" }], documents_total: 5 }),
      },
      { field_id: "category:scope1:mobile" },
      { field_id: "gwp" },
    ]);

  it("says where each value came from, with the documents for a category, and not with the AI marker", async () => {
    await open(withKnown());
    expect(screen.getByText("From Engagement setup")).toBeTruthy();
    expect(screen.getByText("From supporting documents")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Boiler fuel log.pdf" })).toBeTruthy();
    expect(screen.getByText(/and 3 more/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Suggested by Sustentra's AI/ })).toBeNull();
  });

  it("shows no read summary when nothing was read: values from Setup and the documents are not a read", async () => {
    await open(withKnown());
    expect(screen.queryByLabelText("Summary of the read")).toBeNull();
  });

  it("counts them as waiting for review and offers Accept on each", async () => {
    await open(withKnown());
    expect(screen.getByText("2 suggested, waiting for review")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Accept: Reporting period" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Accept: Scope 1 Stationary Combustion" })).toBeTruthy();
  });

  it("drops the line Nothing found yet from a box that has a value, and keeps it in the one that has none", async () => {
    await open(withKnown());
    const scope1 = screen.getByRole("heading", { name: "Scope 1 emission categories" }).closest("section") as HTMLElement;
    expect(within(scope1).queryByText("Nothing found yet.")).toBeNull();
    const gwp = screen.getByRole("heading", { name: "GWP factors source" }).closest("section") as HTMLElement;
    expect(within(gwp).getByText("Nothing found yet.")).toBeTruthy();
  });
});

describe("a stored Not detected", () => {
  it("shows as empty and is not offered as a choice", async () => {
    await open(page([{ field_id: "reporting_period" }, { field_id: "category:scope1:stationary", decision: { status: "accepted", value: "Not detected", by: { name: "A", login: "a" }, at: "2026-11-02T10:00:00Z" } }, { field_id: "category:scope1:mobile" }, { field_id: "gwp" }]));
    const select = screen.getByRole("button", { name: "Choose: Scope 1 Stationary Combustion" });
    expect(select.textContent).toBe("");
    expect(document.body.textContent).not.toContain("Not detected");
    fireEvent.click(select);
    expect(screen.queryByRole("option", { name: "Not detected" })).toBeNull();
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Yes", "No"]);
  });
});
