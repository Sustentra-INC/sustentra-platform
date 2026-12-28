/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../document-panel/pdfText", () => ({ pageWords: async () => [] }));

import type { TreeDocRow } from "../api/evidenceTree";
import { clearKeptEdits } from "../document-panel/useDocumentRecord";
import { S1WorkpaperApp } from "../pages/S1WorkpaperApp";

/** What is typed in an open document and not saved, on every way out of it: another document, the side menu, another
 *  engagement, signing out, and a session that ends. */

const USER = { email: "m.osei@example.com", firstName: "Mary", role: "org_member" as const, orgSlug: "acme", orgId: "ORG-1" };
const engagement = (id: string, name: string) => ({
  id, org_id: "ORG-1", name, client_name: name, reporting_period_start: "2025-01-01", reporting_period_end: "2025-12-31", status: "active",
  settings: {}, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
});
const doc = (id: string) => ({ document_id: id, file_name: `${id}.pdf`, mime_type: "application/pdf", uploaded_by: USER.email, uploaded_at: "2026-10-28T10:00:00Z", processing_status: "completed", evidence_id: `EV-${id}` });
const read = (id: string) => ({
  document_id: id, latest_run: null, reviews: [],
  extraction_result: {
    canonical_type_id: "CT-S1-FUELQTY", created_at: "2026-10-28T10:01:00Z",
    items: [{ candidate_id: `${id}-q`, evidence_id: `EV-${id}`, document_id: id, field_name: "activity_quantity", display_label: "Fuel quantity", normalized_value: "1284", unit: "therm", validation_flags: [], source_reference: { text_snippet: "1,284 therms", page_number: 1 } }],
  },
});
/** The same, with a second record. */
const split = (id: string) => {
  const one = read(id);
  const [item] = one.extraction_result.items;
  return { ...one, extraction_result: { ...one.extraction_result, items: [{ ...item, record_index: 1 }, { ...item, candidate_id: `${id}-q2`, record_index: 2, normalized_value: "999" }] } };
};
const counts = { documents: 0, values: 0, accepted: 0, to_review: 0, issues: 0, pct_accepted: 0 };
const row = (id: string): TreeDocRow => ({
  document_id: id, file_name: `${id}.pdf`, period_start: null, period_end: null, facility_id: null, facility_name: null, processing_status: "completed",
  detected_type: "Stationary fuel consumption record", also_in: [], values: 1, accepted: 0, flags: [], value_family: null, placement_from: "block:unassigned", valuesToAccept: 1,
});
const TREE = {
  blocks: { summary: [], summary_counts: counts, unassigned: [row("jan"), row("feb")], unassigned_counts: { ...counts, documents: 2 }, supporting: { scopes: [], unassigned: [] } },
  facilities: [], lines: [], set_aside: [],
};
const RECORD = {
  fuel: "Natural gas", date_kind: "period", period_start: "2024-01-03", period_end: "2024-02-01", date: null, fuel_location: null, period_location: null, date_location: null,
  quantity: { number: 1284, unit: "therm", number_location: null, unit_location: null }, quantity_second: null, other_values: [], description: null, reference: [],
};
const FIELDS = { category: "stationary", quantity_label: "Fuel quantity", quantity_second_label: null, level2: true, reference_labels: [], add_a_value: [] };

const server = { summary: [] as string[], whole: false, alone: false, record: true, signedOut: false, puts: 0, logout: 0,
  accepted: false,
  /** What the next Accept, Undo accept or decision on a value answers, once let go. */
  slow: null as { until: Promise<void>; status: number; body: unknown } | null };
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const path = String(input).replace(/^\/api\/v1/, "");
  const method = init?.method ?? "GET";
  if (path === "/auth/logout") {
    server.logout += 1;
    return json(200, {});
  }
  if (path === "/auth/me") return json(200, { email: USER.email, role: USER.role });
  if (path === "/engagements") return json(200, { items: [engagement("ENG-1", "Acme"), engagement("ENG-2", "Bolt")] });
  if (server.slow && method !== "GET" && /\/(accept|undo-accept|review|accept-all)$/.test(path)) {
    const { until, status, body } = server.slow;
    await until;
    return json(status, body);
  }
  if (path.endsWith("/accept-all/preview")) return json(200, { would_accept: 1, fields: ["jan-q"], skipped: [] });
  const record = /^\/engagements\/ENG-1\/documents\/(\w+)\/record$/.exec(path);
  if (record) {
    if (server.signedOut) return json(401, { detail: "Not authenticated" });
    if (!server.record) return json(409, { detail: "no_record_for_type" });
    if (method === "PUT") server.puts += 1;
    return json(200, { document_id: record[1], record: RECORD, accepted: server.accepted ? { by: "Casey Quinn", at: "2026-12-27T14:41:00" } : null, can_undo_accept: server.accepted, counted_in_total: [], other_records: [], quantity_gap: null, version: "1", fields: FIELDS });
  }
  const m = /^\/engagements\/(ENG-[12])(.*)$/.exec(path);
  if (m) {
    if (m[2] === "") return json(200, engagement(m[1], "Acme"));
    if (m[2] === "/documents") return json(200, { items: m[1] === "ENG-1" ? [doc("jan"), doc("feb")] : [] });
    if (m[2] === "/documents/review-state") return json(200, { engagement_id: m[1], items: m[1] === "ENG-1" ? (server.summary.length ? [split("jan"), ...(server.alone ? [] : [read("feb")])] : [read("jan"), read("feb")]) : [] });
    if (m[2].startsWith("/evidence-tree")) return json(200, { ...TREE, value_totals: { accepted: 0, to_review: 1 }, blocks: { ...TREE.blocks, summary: server.summary.map((id) => ({ ...row(id), ...(server.whole ? {} : { summary_record_indexes: [2] }) })), unassigned: server.whole ? [row("feb")] : TREE.blocks.unassigned } });
    if (m[2].startsWith("/workpaper-items")) return json(200, { items: [] });
  }
  if (/\/pages$/.test(path)) return json(200, { pages: 1 });
  return server.signedOut ? json(401, { detail: "Not authenticated" }) : json(404, { detail: "Not found." });
});

async function settle() {
  for (let i = 0; i < 12; i += 1) await act(async () => void (await new Promise((r) => setTimeout(r, 0))));
}
async function openDocument() {
  window.history.replaceState(null, "", "/?view=review&doc=jan&e=ENG-1");
  render(<S1WorkpaperApp user={USER} />);
  await settle();
}
const quantity = () => screen.findByRole<HTMLInputElement>("textbox", { name: "Fuel quantity" });
/** Something the record cannot save, so it stays unsaved. */
async function typeUnsaved() {
  await openDocument();
  fireEvent.change(await quantity(), { target: { value: "lots" } });
}
const side = (title: string) => fireEvent.click(document.querySelector<HTMLElement>(`.s1-side__item[title="${title}"]`)!);
const asked = () => screen.findByRole("dialog", { name: "Your changes aren't saved" });
const answer = async (name: string) => {
  fireEvent.click(within(await asked()).getByRole("button", { name }));
  await settle();
};
const view = () => new URLSearchParams(window.location.search).get("view");

beforeEach(() => {
  Object.assign(server, { summary: [], whole: false, alone: false, record: true, signedOut: false, puts: 0, logout: 0, accepted: false, slow: null });
  clearKeptEdits();
  window.localStorage.clear();
  vi.stubGlobal("fetch", fetchMock);
  window.matchMedia ??= ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  Element.prototype.scrollIntoView = () => undefined;
  Element.prototype.scrollTo = (() => undefined) as unknown as typeof Element.prototype.scrollTo;
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("leaving an open document with something unsaved", () => {
  it("the side menu asks first; Go back stays with the text, Close without saving leaves", async () => {
    await typeUnsaved();
    side("Dashboard");
    // It names the field and what it takes.
    expect(await asked()).toHaveTextContent("Fuel quantity: Enter a number, such as 5,130.");
    await answer("Go back");
    expect(view()).toBe("review");
    expect(await quantity()).toHaveValue("lots");
    side("Dashboard");
    await answer("Close without saving");
    expect(view()).toBe("dashboard");
  });

  it("another document asks first", async () => {
    await typeUnsaved();
    fireEvent.click(screen.getAllByRole("button", { name: /feb\.pdf/ })[0]);
    await answer("Go back");
    expect(new URLSearchParams(window.location.search).get("doc")).toBe("jan");
    fireEvent.click(screen.getAllByRole("button", { name: /feb\.pdf/ })[0]);
    await answer("Close without saving");
    expect(new URLSearchParams(window.location.search).get("doc")).toBe("feb");
    expect(await quantity()).toHaveValue("1284");
  });

  it("another engagement asks first", async () => {
    await typeUnsaved();
    fireEvent.click(screen.getByRole("button", { name: "Switch engagement" }));
    await settle();
    fireEvent.click(screen.getByRole("radio", { name: "Bolt" }));
    await answer("Go back");
    expect(new URLSearchParams(window.location.search).get("e")).toBe("ENG-1");
    expect(await quantity()).toHaveValue("lots");
  });

  it("signing out asks first", async () => {
    await typeUnsaved();
    fireEvent.click(screen.getByRole("button", { name: /Sign out/ }));
    await answer("Go back");
    expect(server.logout).toBe(0);
    expect(await quantity()).toHaveValue("lots");
  });

  it("in the review of the values one by one, a correction being typed asks too", async () => {
    server.record = false;
    await openDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Correct" }));
    const value = () => within(document.querySelector<HTMLFormElement>(".s1-xr-edit")!).getAllByRole("textbox")[0];
    fireEvent.change(value(), { target: { value: "412" } });
    side("Dashboard");
    expect(await asked()).toHaveTextContent("Save what you typed, or close without it.");
    await answer("Go back");
    expect(view()).toBe("review");
    expect(value()).toHaveValue("412");
  });
});

describe("a document split between Block 1 and a line", () => {
  it("opens with its record; one that is in Block 1 whole does not", async () => {
    server.summary = ["jan"];
    await openDocument();
    expect(await quantity()).toHaveValue("1284");
    expect(screen.queryByRole("group", { name: "Records on this document" })).toBeNull(); // the one in Block 1 shows nowhere
    cleanup();
    server.whole = true;
    await openDocument();
    expect(screen.queryByRole("textbox", { name: "Fuel quantity" })).toBeNull();
  });

  it("is where Requests goes when only its values wait for review", async () => {
    Object.assign(server, { summary: ["jan"], alone: true });
    window.history.replaceState(null, "", "/?view=requests&e=ENG-1");
    render(<S1WorkpaperApp user={USER} />);
    fireEvent.click(await screen.findByRole("button", { name: /waiting for review|Review/ }));
    await settle();
    expect(new URLSearchParams(window.location.search).get("doc")).toBe("jan");
    expect(await quantity()).toHaveValue("1284");
  });
});

describe("something sent that fails after its document was left", () => {
  const banner = async (title: string) => (await screen.findByText(title)).closest<HTMLElement>('[role="alert"]')!;
  const answers = (status: number, body: unknown) => {
    let go = () => undefined as void;
    server.slow = { until: new Promise((r) => (go = r)), status, body };
    return async () => {
      go();
      await settle();
    };
  };
  const close = async () => {
    fireEvent.click(screen.getByRole("button", { name: "Close document view" }));
    await settle();
    expect(view()).not.toBe("review");
  };

  it("Back straight after typing, the session already ended: the page says it wasn't saved", async () => {
    window.history.replaceState(null, "", "/?view=evidence&e=ENG-1");
    render(<S1WorkpaperApp user={USER} />);
    await settle();
    fireEvent.click(screen.getAllByRole("button", { name: /jan\.pdf/ })[0]);
    fireEvent.change(await quantity(), { target: { value: "1,300" } });
    server.signedOut = true;
    act(() => window.history.back());
    expect(await screen.findByText("Your last change wasn't saved.", undefined, { timeout: 3000 })).toBeInTheDocument();
  });

  it("a correction is said to be lost, by its document's name", async () => {
    server.record = false;
    await openDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Correct" }));
    const boxes = within(document.querySelector<HTMLFormElement>(".s1-xr-edit")!).getAllByRole("textbox");
    fireEvent.change(boxes[0], { target: { value: "412" } });
    fireEvent.change(boxes[boxes.length - 1], { target: { value: "Read wrong" } });
    const fail = answers(500, { detail: "Internal" });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    await close();
    await fail();
    expect(await banner("Your changes to jan.pdf weren't saved")).toHaveTextContent("Something went wrong on our side. Try again.");
  });

  it("so are an Accept, a rejection and an Accept all in the review of the values one by one", async () => {
    server.record = false;
    for (const send of [
      () => fireEvent.click(screen.getByRole("button", { name: "Accept" })),
      async () => {
        fireEvent.click(screen.getByRole("button", { name: "Reject" }));
        fireEvent.change(within(document.querySelector<HTMLFormElement>(".s1-xr-edit")!).getByRole("textbox"), { target: { value: "Not ours" } });
        fireEvent.submit(document.querySelector<HTMLFormElement>(".s1-xr-edit")!);
      },
      async () => {
        fireEvent.click(await screen.findByRole("button", { name: /^Accept all/ }));
        await settle();
        fireEvent.click(within(screen.getByRole("dialog", { name: /Accept/ })).getByRole("button", { name: /^Accept/ }));
      },
    ]) {
      server.slow = null;
      await openDocument();
      const fail = answers(500, { detail: "Internal" });
      await send();
      await settle();
      await close();
      expect(screen.queryByText("Your changes to jan.pdf weren't saved")).toBeNull();
      await fail();
      await banner("Your changes to jan.pdf weren't saved");
      cleanup();
    }
  });

  it("nothing is said twice when the document is still open", async () => {
    server.record = false;
    await openDocument();
    const fail = answers(500, { detail: "Internal" });
    fireEvent.click(await screen.findByRole("button", { name: "Accept" }));
    await fail();
    expect(screen.queryByText("Your changes to jan.pdf weren't saved")).toBeNull();
  });

  it.each([
    ["a colleague's change", 409, { detail: "record_out_of_date", fields: [] }, "The document changed. Open it and accept again."],
    ["an empty field", 422, { detail: "record_incomplete", missing: ["period_end"] }, "A required field is empty."],
  ])("an Accept refused for %s is said", async (_why, status, body, says) => {
    await openDocument();
    await quantity();
    const fail = answers(status, body);
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    await settle();
    await close();
    await fail();
    expect(await banner("jan.pdf wasn't accepted")).toHaveTextContent(says);
  });

  it("an Undo accept is said", async () => {
    server.accepted = true;
    await openDocument();
    await quantity();
    const fail = answers(409, { detail: "busy_try_again" });
    fireEvent.click(screen.getByRole("button", { name: "Undo accept" }));
    await settle();
    await close();
    await fail();
    expect(await banner("Your changes to jan.pdf weren't saved")).toHaveTextContent("The server was busy. Try again.");
  });
});

describe("a session that ends", () => {
  it("says the last change wasn't saved, and keeps nothing of it", async () => {
    await openDocument();
    fireEvent.change(await quantity(), { target: { value: "1,300" } });
    server.signedOut = true;
    expect(await screen.findByText("Your last change wasn't saved.", undefined, { timeout: 3000 })).toBeInTheDocument();
    expect(server.puts).toBe(0);
    expect(JSON.stringify({ ...window.localStorage, ...window.sessionStorage })).not.toContain("1,300");
    cleanup();
    server.signedOut = false;
    await openDocument();
    expect(await quantity()).toHaveValue("1284");
  });

  it("says so of a correction that was being saved in the review of the values one by one", async () => {
    server.record = false;
    await openDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Correct" }));
    const boxes = within(document.querySelector<HTMLFormElement>(".s1-xr-edit")!).getAllByRole("textbox");
    fireEvent.change(boxes[0], { target: { value: "412" } });
    fireEvent.change(boxes[boxes.length - 1], { target: { value: "Read wrong" } });
    server.signedOut = true;
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    expect(await screen.findByText("Your last change wasn't saved.", undefined, { timeout: 3000 })).toBeInTheDocument();
  });

  it("says nothing of it when nothing was unsaved", async () => {
    server.signedOut = true;
    await openDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Continue" })).toBeInTheDocument());
    expect(screen.queryByText("Your last change wasn't saved.")).toBeNull();
  });
});
