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

async function openWith(data: unknown, facilities: unknown[] = FACILITIES) {
  mock.data = data;
  const onChange = vi.fn();
  const onRefused = vi.fn();
  const shown = (list: unknown[]) => (
    <BackendMethodologyReview engagementId="e1" onOpenDocument={vi.fn()} facilities={{ engagement: { ...engagementConfig, facilities: list as never }, onChange, onRefused }} />
  );
  const view = render(shown(facilities));
  const card = await screen.findByRole("region", { name: LABEL });
  return { card, onChange, onRefused, change: (list: unknown[]) => view.rerender(shown(list)) };
}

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

  it("goes back to Accept when every facility was removed, and sends the empty list", async () => {
    const data = page("pending");
    const { card } = await openWith({ ...data, facility_shares: { ...data.facility_shares, rows: [], emptied: true } }, []);
    expect(card).not.toHaveClass("is-accepted");
    fireEvent.click(within(card).getByRole("button", { name: `Accept: ${LABEL}` }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/engagements/e1/methodology-review/boxes/boundary/accept", { method: "POST", body: { signature: "", facilities: [] } }));
  });

  it("stops being green as soon as the list is changed, before the save starts", async () => {
    const { card, onChange, change } = await openWith(page("accepted"));
    fireEvent.change(within(card).getByDisplayValue("Kent Cannery"), { target: { value: "Kent Works" } });
    change(onChange.mock.lastCall![0].facilities);
    expect(card).not.toHaveClass("is-accepted");
    expect(within(card).getByRole("button", { name: `Accept: ${LABEL}` })).toBeEnabled();
  });

  it("reads the list again on the first refused Accept, so it shows the names that are there now", async () => {
    const { card, onRefused } = await openWith(page("pending"));
    vi.mocked(api).mockImplementationOnce(() => Promise.resolve({ box: "boundary", label: LABEL, accepted: ["consolidation_approach"], skipped: [], fields: [], list_refused: "The facility list changed." }));
    fireEvent.click(within(card).getByRole("button", { name: `Accept: ${LABEL}` }));
    await waitFor(() => expect(onRefused).toHaveBeenCalled());
  });

  it("reads the engagement again after Undo accept, so the list given back is shown", async () => {
    const { card, onRefused } = await openWith(page("accepted"));
    fireEvent.click(within(card).getByRole("button", { name: `Undo accept: ${LABEL}` }));
    await waitFor(() => expect(onRefused).toHaveBeenCalled());
  });
});
