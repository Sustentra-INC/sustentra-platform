/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const mock = vi.hoisted(() => ({ data: null as unknown }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((_path: string, options?: { method?: string }) =>
    Promise.resolve(options?.method ? { box: "boundary", label: "Organizational boundary", accepted: [], skipped: [], fields: [] } : mock.data)),
}));

import { api } from "../../../lib/api";
import { BackendMethodologyReview } from "../components/BackendMethodologyReview";
import { engagementConfig } from "../fixtures/engagementConfig";

/** 28 Dec: any change of the facility list clears the Organizational boundary box's accept, and its Accept covers the list. */

const LABEL = "Organizational boundary";
const FACILITIES = [{ facilityId: "F1", name: "Kent Cannery" }];

function page(state: "accepted" | "pending") {
  return {
    ai: { enabled: true, reason_code: null, reason: null },
    groups: [{ group: "boundary", label: LABEL }],
    row_groups: [],
    boxes: [{ box: "boundary", label: LABEL, field_ids: ["consolidation_approach"], row_groups: [], shown: true, notes_key: "boundary", request_key: "box:boundary" }],
    unplaced_notes: [],
    catalog: [{ field_id: "consolidation_approach", group: "boundary", group_label: LABEL, box: "boundary", label: "Organizational boundary approach", kind: "text", user_added: false, required: true }],
    fields: [{ field_id: "consolidation_approach", shown: true, suggestion: null, history: [], decision: { status: "accepted", value: "Operational Control", by: { name: "M", login: "m" }, at: "2026-12-28T10:00:00Z" } }],
    facility_shares: { approach: "Operational Control", state, rows: [{ facility_id: "F1", share_pct: 100, changed_from_pct: null, corrected_from_pct: null }] },
  };
}

async function open(state: "accepted" | "pending") {
  mock.data = page(state);
  render(<BackendMethodologyReview engagementId="e1" onOpenDocument={vi.fn()} facilities={{ engagement: { ...engagementConfig, facilities: FACILITIES }, onChange: vi.fn() }} />);
  return screen.findByRole("region", { name: LABEL });
}

afterEach(cleanup);

describe("the Organizational boundary box and its facility list", () => {
  it("is accepted while the list is", async () => {
    const card = await open("accepted");
    expect(within(card).getByRole("button", { name: `Undo accept: ${LABEL}` })).toBeEnabled();
    expect(card).toHaveClass("is-accepted");
  });

  it("is back on Accept once the list changed, and sends the list with the Accept", async () => {
    const card = await open("pending");
    expect(card).not.toHaveClass("is-accepted");
    fireEvent.click(within(card).getByRole("button", { name: `Accept: ${LABEL}` }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/engagements/e1/methodology-review/boxes/boundary/accept", { method: "POST", body: { signature: "", facilities: FACILITIES } }));
  });
});
