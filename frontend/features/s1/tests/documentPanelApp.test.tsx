/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { openScope1 } from "./scope1";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../document-panel/pdfText", () => ({ pageWords: async () => [] }));

import type { TreeDocRow } from "../api/evidenceTree";
import { clearKeptEdits } from "../document-panel/useDocumentRecord";
import { S1WorkpaperApp } from "../pages/S1WorkpaperApp";
import calcLines from "./fixtures/calculationLines.json";
import recalculation from "./fixtures/recalculationLive.json";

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
/** The same, with a second quantity and the choice of the one that counts. */
const two = (id: string) => {
  const one = read(id);
  const [item] = one.extraction_result.items;
  return { ...one, extraction_result: { ...one.extraction_result, items: [item,
    { ...item, candidate_id: `${id}-s`, field_name: "alternate_quantity", normalized_value: "128.4", unit: "MMBtu" },
    { ...item, candidate_id: `${id}-b`, field_name: "quantity_basis", normalized_value: "primary", unit: null, validation_flags: ["two_quantities"] }] } };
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
  /** The figure the record holds, and the bill's two quantities with the choice between them. */
  quantity: 1284, two: false,
  /** Answers a call itself: held, failed or dropped. */
  hook: null as ((path: string, method: string) => Promise<Response> | null) | null,
  /** What the next Accept, Undo accept or decision on a value answers, once let go. */
  slow: null as { until: Promise<void>; status: number; body: unknown } | null };
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const path = String(input).replace(/^\/api\/v1/, "");
  const method = init?.method ?? "GET";
  const hooked = server.hook?.(path, method);
  if (hooked) return hooked;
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
    return json(200, { document_id: record[1], record: { ...RECORD, quantity: { ...RECORD.quantity, number: server.quantity }, quantity_second: server.two ? { number: 128.4, unit: "MMBtu", number_location: null, unit_location: null } : null }, accepted: server.accepted ? { by: "Casey Quinn", at: "2026-12-27T14:41:00" } : null, can_undo_accept: server.accepted, counted_in_total: [], other_records: [], quantity_gap: null, version: "1", fields: FIELDS });
  }
  const m = /^\/engagements\/(ENG-[12])(.*)$/.exec(path);
  if (m) {
    if (m[2] === "") return json(200, engagement(m[1], "Acme"));
    if (m[2] === "/documents") return json(200, { items: m[1] === "ENG-1" ? [doc("jan"), doc("feb")] : [] });
    if (m[2] === "/documents/review-state") return json(200, { engagement_id: m[1], items: m[1] === "ENG-1" ? (server.summary.length ? [split("jan"), ...(server.alone ? [] : [read("feb")])] : [server.two ? two("jan") : read("jan"), read("feb")]) : [] });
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
  Object.assign(server, { summary: [], whole: false, alone: false, record: true, signedOut: false, puts: 0, logout: 0, accepted: false, slow: null, quantity: 1284, two: false, hook: null });
  clearKeptEdits();
  fetchMock.mockClear();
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

  it("PRO-181: next document asks first, and the buttons stop at the ends of the list", async () => {
    await typeUnsaved();
    const previous = () => screen.getByRole("button", { name: "Previous document" });
    const next = () => screen.getByRole("button", { name: "Next document" });
    expect(previous()).toBeDisabled();
    fireEvent.click(next());
    await answer("Go back");
    expect(new URLSearchParams(window.location.search).get("doc")).toBe("jan");
    expect(await quantity()).toHaveValue("lots");
    fireEvent.click(next());
    await answer("Close without saving");
    expect(new URLSearchParams(window.location.search).get("doc")).toBe("feb");
    expect(next()).toBeDisabled();
    expect(previous()).toBeEnabled();
    fireEvent.click(previous());
    await settle();
    expect(new URLSearchParams(window.location.search).get("doc")).toBe("jan");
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

  it.each([
    [500, "Your last change wasn't saved", "Your changes to jan.pdf weren't saved"],
    [504, "Your last change may not have been saved.", "jan.pdf may not have saved"], // no answer: nobody knows
  ])("(%i) is said at once on another engagement's screens without the file's name, and with it on its own", async (status, nameless, named) => {
    server.record = false;
    await openDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Correct" }));
    const boxes = within(document.querySelector<HTMLFormElement>(".s1-xr-edit")!).getAllByRole("textbox");
    fireEvent.change(boxes[0], { target: { value: "412" } });
    fireEvent.change(boxes[boxes.length - 1], { target: { value: "Read wrong" } });
    const fail = answers(status, { detail: "Internal" });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    await close();
    const open = async (name: string) => {
      fireEvent.click(screen.getByRole("button", { name: "Switch engagement" }));
      await settle();
      fireEvent.click(screen.getByRole("radio", { name }));
      await settle();
    };
    await open("Bolt");
    await fail();
    expect(await banner(nameless)).toHaveTextContent(new RegExp(`^${nameless}Dismiss$`));
    expect(document.body).not.toHaveTextContent("jan.pdf");
    await open("Acme");
    expect(await banner(named)).toBeInTheDocument();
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

describe("what is said of it is what happened", () => {
  /** Holds each call `takes` names until it is let go with an answer, or dropped (no answer comes). */
  const hold = (takes: (path: string, method: string) => boolean, times = Infinity) => {
    const held: { answer: (r: Response) => void; drop: () => void }[] = [];
    server.hook = (path, method) => {
      if (!takes(path, method) || held.length >= times) return null;
      return new Promise<Response>((resolve, reject) => held.push({ answer: resolve, drop: () => reject(new TypeError("Failed to fetch")) }));
    };
    return {
      held,
      answer: async (status: number, body: unknown) => {
        held.forEach((h) => h.answer(json(status, body)));
        await settle();
      },
      drop: async () => {
        held.forEach((h) => h.drop());
        await settle();
      },
    };
  };
  const isSave = (path: string, method: string) => method === "PUT" && path.endsWith("/record");
  const isAccept = (path: string, method: string) => method === "POST" && path.endsWith("/record/accept");
  const isReview = (path: string) => path.endsWith("/review");
  const fromTheTree = async () => {
    window.history.replaceState(null, "", "/?view=evidence&e=ENG-1");
    render(<S1WorkpaperApp user={USER} />);
    await settle();
    await openRow();
  };
  const openRow = async () => {
    fireEvent.click(screen.getAllByRole("button", { name: /jan\.pdf/ })[0]);
    await settle();
  };
  /** Back in the browser: nothing is asked. */
  const back = async () => {
    act(() => window.history.back());
    await waitFor(() => expect(view()).toBe("evidence"));
    await settle();
  };
  const banner = async (title: string) => (await screen.findByText(title)).closest<HTMLElement>('[role="alert"]')!;
  const acceptPressed = async () => {
    await quantity();
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    await settle();
  };
  const correction = async () => {
    fireEvent.click(await screen.findByRole("button", { name: "Correct" }));
    const boxes = within(document.querySelector<HTMLFormElement>(".s1-xr-edit")!).getAllByRole("textbox");
    fireEvent.change(boxes[0], { target: { value: "412" } });
    fireEvent.change(boxes[boxes.length - 1], { target: { value: "Read wrong" } });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    await settle();
  };

  it("an Accept never sent, because the save before it failed, is said although the save on leaving works", async () => {
    await fromTheTree();
    fireEvent.change(await quantity(), { target: { value: "1,300" } });
    const save = hold(isSave, 1);
    await acceptPressed();
    expect(save.held).toHaveLength(1);
    await back();
    await save.answer(500, { detail: "Internal" });
    expect(await banner("jan.pdf wasn't accepted")).toHaveTextContent("Open it and accept again.");
    expect(server.puts).toBe(1);
    expect(screen.queryByText("Your changes to jan.pdf weren't saved")).toBeNull();
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/record/accept"))).toHaveLength(0);
  });

  it("the choice of the quantity to count is said when the same document is open again", async () => {
    server.two = true;
    await fromTheTree();
    const choice = hold(isReview);
    fireEvent.click(await screen.findByRole("button", { name: "128.4 MMBtu" }));
    await settle();
    await back();
    await openRow();
    await quantity();
    await choice.answer(500, { detail: "Internal" });
    expect(await banner("Your changes to jan.pdf weren't saved")).toHaveTextContent("Something went wrong on our side. Try again.");
  });

  it.each([
    ["when Accept is sent", "accept", 1284],
    ["when Accept is sent, with other figures", "accept", 1500],
    ["before Accept is sent", "read", 1284],
    ["before Accept is sent, with other figures", "read", 1500],
  ])("a document a colleague accepted %s is not said to be unaccepted", async (_when, at, theirs) => {
    await fromTheTree();
    await quantity();
    const call = hold(at === "accept" ? isAccept : (path, method) => method === "GET" && path.endsWith("/record"), 1);
    await acceptPressed();
    expect(call.held).toHaveLength(1);
    await back();
    Object.assign(server, { accepted: true, quantity: theirs });
    if (at === "accept") await call.answer(409, { detail: "record_out_of_date", fields: [] });
    else {
      const now = await fetchMock("/api/v1/engagements/ENG-1/documents/jan/record");
      await call.answer(200, await now.json());
    }
    expect(screen.queryByText("jan.pdf wasn't accepted")).toBeNull();
    const changed = screen.queryByText(/The document changed\. Open it to check\./);
    if (theirs === 1284) expect(changed).toBeNull();
    else expect(changed!.closest('[role="alert"]')).toHaveTextContent("jan.pdf");
  });

  it("an added value that was saved after Back is not said to be lost; one that was refused is", async () => {
    server.record = false;
    for (const [status, body, lost] of [[201, { review_decision_id: "r1" }, false], [409, { detail: "busy" }, true]] as const) {
      await fromTheTree();
      fireEvent.click(await screen.findByRole("button", { name: /Add a missed value|Add value|Add a value/ }));
      const form = document.querySelector<HTMLFormElement>(".s1-xr-addform")!;
      fireEvent.change(within(form).getByRole("textbox", { name: "Value" }), { target: { value: "55" } });
      const reason = within(form).getByRole("textbox", { name: /^Reason/ });
      fireEvent.change(reason, { target: { value: "Missed" } });
      const add = hold((path, method) => method === "POST" && path.endsWith("/added-values"));
      fireEvent.submit(form);
      await settle();
      expect(add.held).toHaveLength(1);
      await back();
      expect(screen.queryByText("Your changes to jan.pdf weren't saved")).toBeNull();
      await add.answer(status, body);
      if (lost) await banner("Your changes to jan.pdf weren't saved");
      else expect(screen.queryByText("Your changes to jan.pdf weren't saved")).toBeNull();
      server.hook = null;
      cleanup();
    }
  });

  it("with no answer, nothing is said to have failed: a correction, an Accept and the last save", async () => {
    const unsure = async () => expect(await banner("jan.pdf may not have saved")).toHaveTextContent("Open it and check.");
    const nothingElse = () => expect(screen.queryByText(/jan\.pdf wasn't accepted|Your changes to jan\.pdf weren't saved/)).toBeNull();
    server.record = false;
    await fromTheTree();
    let call = hold(isReview);
    await correction();
    await back();
    await call.drop();
    await unsure();
    nothingElse();
    cleanup();

    Object.assign(server, { record: true, hook: null });
    await fromTheTree();
    call = hold(isAccept);
    await acceptPressed();
    await back();
    await call.drop();
    await unsure();
    nothingElse();
    cleanup();

    server.hook = null;
    await fromTheTree();
    fireEvent.change(await quantity(), { target: { value: "1,300" } });
    call = hold(isSave);
    await back();
    expect(call.held).toHaveLength(1);
    await call.drop();
    await unsure();
    nothingElse();
  });

  it("a session that ends before a save is answered says it may not have been saved", async () => {
    server.record = false;
    await fromTheTree();
    const held: (() => void)[] = [];
    let over = false;
    server.hook = (path) => (isReview(path) ? new Promise<Response>((r) => held.push(() => r(json(200, {})))) : over ? Promise.resolve(json(401, { detail: "Not authenticated" })) : null);
    await correction();
    expect(held).toHaveLength(1);
    over = true;
    side("Dashboard");
    expect(await screen.findByText("Your last change may not have been saved.")).toBeInTheDocument();
    expect(screen.queryByText("Your last change wasn't saved.")).toBeNull();
    held.forEach((go) => go());
    await settle();
  });

  /** jan.pdf as a summary document with one fact; `figures`: it has reported figures beside it. */
  async function openFact(figures: boolean) {
    if (figures) server.summary = ["jan"];
    const def = { group_label: "x", user_added: false, field_id: "standard", group: "boundary", label: "Standard", kind: "text" };
    const suggestion = { value: "GHG Protocol", quote: "We follow the GHG Protocol.", document_id: "jan", file_name: "jan.pdf", source_reference: { page_number: 1 }, origin: "ai", model: "m", request_id: "r", suggested_at: "2026-11-01T10:00:00Z" };
    server.hook = (path, method) => {
      if (method !== "GET") return null;
      if (path.endsWith("/locations")) return Promise.resolve(json(200, { items: [{ field_id: "standard", entry: null, page: 1, located: false, rects: [] }] }));
      if (path.endsWith("/methodology-review")) return Promise.resolve(json(200, { ai: { enabled: true, reason_code: null, reason: null }, groups: [{ group: "boundary", label: "Organizational boundary" }], row_groups: [], catalog: [def], fields: [{ field_id: "standard", user_added: false, history: [], suggestion, decision: null }] }));
      return null;
    };
    window.history.replaceState(null, "", `/?view=review&doc=jan&field=standard&e=ENG-1`);
    render(<S1WorkpaperApp user={USER} />);
    await settle();
    return document.querySelector<HTMLElement>('[data-field-id="standard"]')!;
  }
  const closeDocument = async () => {
    fireEvent.click(screen.getByRole("button", { name: "Close document view" }));
    await settle();
  };

  it.each([["alone", false], ["beside its reported figures", true]])("asks before typed text in a Methodology fact is left, on a summary document %s", async (_name, figures) => {
    const fact = await openFact(figures);
    fireEvent.click(within(fact).getByRole("button", { name: "Edit: Standard" }));
    await closeDocument(); // nothing typed: nothing to ask
    expect(screen.queryByRole("dialog", { name: "Your changes aren't saved" })).toBeNull();
    expect(document.querySelector(".s1-dp")).toBeNull();
    cleanup();

    const again = await openFact(figures);
    fireEvent.click(within(again).getByRole("button", { name: "Edit: Standard" }));
    const box = () => screen.getByRole<HTMLInputElement>("textbox", { name: "Value: Standard" });
    fireEvent.change(box(), { target: { value: "ISO 14064-1" } });
    if (figures) {
      // The other tab keeps what was typed here.
      fireEvent.click(screen.getByRole("tab", { name: "Reported figures" }));
      fireEvent.click(screen.getByRole("tab", { name: /Methodology facts/ }));
      expect(box().value).toBe("ISO 14064-1");
    }
    await closeDocument();
    await answer("Go back");
    expect(box().value).toBe("ISO 14064-1");
    await closeDocument();
    await answer("Close without saving");
    expect(document.querySelector(".s1-dp")).toBeNull();
  });

  it("says that a typed Methodology fact was not saved, when Back took the document away", async () => {
    window.history.replaceState(null, "", "/?view=evidence&e=ENG-1");
    window.history.pushState(null, "", "/");
    const fact = await openFact(false);
    fireEvent.click(within(fact).getByRole("button", { name: "Reject: Standard" }));
    fireEvent.change(within(fact).getByRole("textbox"), { target: { value: "Last year's" } });
    act(() => window.history.back());
    await waitFor(() => expect(document.querySelector(".s1-dp")).toBeNull());
    expect(await banner("Your changes to jan.pdf weren't saved")).toHaveTextContent("Type it again.");
  });

  it("a decision on a Methodology fact of a summary document that fails after it was left is said", async () => {
    const def = { group_label: "x", user_added: false, field_id: "consolidation_approach", group: "boundary", label: "Consolidation approach", kind: "enum", allowed: ["Operational Control"] };
    const suggestion = { value: "Operational Control", quote: "We use operational control.", document_id: "jan", file_name: "jan.pdf", source_reference: { page_number: 1 }, origin: "ai", model: "m", request_id: "r", suggested_at: "2026-11-01T10:00:00Z" };
    const held: ((r: Response) => void)[] = [];
    server.hook = (path, method) => {
      if (method !== "GET") return path.includes("/methodology-review/") ? new Promise<Response>((r) => held.push(r)) : null;
      if (path.endsWith("/locations")) return Promise.resolve(json(200, { items: [{ field_id: "consolidation_approach", entry: null, page: 1, located: false, rects: [] }] }));
      if (path.endsWith("/methodology-review")) return Promise.resolve(json(200, { ai: { enabled: true, reason_code: null, reason: null }, groups: [{ group: "boundary", label: "Organizational boundary" }], row_groups: [], catalog: [def], fields: [{ field_id: "consolidation_approach", user_added: false, history: [], suggestion, decision: null }] }));
      return null;
    };
    window.history.replaceState(null, "", "/?view=review&doc=jan&field=consolidation_approach&e=ENG-1");
    render(<S1WorkpaperApp user={USER} />);
    await settle();
    const facts = document.querySelector<HTMLElement>('[data-field-id="consolidation_approach"]')!;
    fireEvent.click(within(facts).getByRole("button", { name: "Reject: Consolidation approach" }));
    fireEvent.change(within(facts).getByRole("textbox"), { target: { value: "Last year's" } });
    fireEvent.click(within(facts).getAllByRole("button", { name: /^Reject/ }).at(-1)!);
    await settle();
    expect(held).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Close document view" }));
    await settle();
    held.forEach((answer) => answer(json(500, { detail: "Internal" })));
    await settle();
    expect(await banner("Your changes to jan.pdf weren't saved")).toHaveTextContent("Something went wrong on our side. Try again.");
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

describe("a document opened from a calculation panel", () => {
  const ACCEPTED = { document_id: "jan", record: RECORD, accepted: { by: "Casey Quinn", at: "2026-12-27T14:41:00" }, can_undo_accept: true, counted_in_total: [], other_records: [], quantity_gap: null, version: "2", fields: FIELDS };
  const panel = () => document.querySelector(".s1-vw-panel");
  let line: HTMLElement;
  async function openOverPanel() {
    const lines = JSON.parse(JSON.stringify(calcLines).replace(/"document_id": ?"[^"]+"/g, '"document_id":"jan"'));
    let reads = 0;
    server.hook = (path) => {
      if (path === "/engagements/ENG-1/recalculation") {
        reads += 1;
        return Promise.resolve(json(200, { ...recalculation, engagement_id: "ENG-1", calculation_lines: lines }));
      }
      if (path === "/reference/recalculation") return Promise.resolve(json(200, { dataset: "Hub", gwp_sets: ["AR5"], egrid_subregions: [], stationary_fuels: [], mobile_fuels: [], reported_data_points: [] }));
      return null;
    };
    window.history.replaceState(null, "", "/?view=results&e=ENG-1");
    render(<S1WorkpaperApp user={USER} />);
    await settle();
    line = openScope1(await screen.findByRole("region", { name: "Reported vs recomputed" }), "Mobile combustion");
    await settle();
    expect(panel()).toBeTruthy();
    fireEvent.click(within(panel() as HTMLElement).getByRole("button", { name: "2025-01-01 to 2025-12-31" }));
    fireEvent.click(await screen.findByRole("button", { name: "Open in Supporting documents →" }));
    await settle();
    await quantity();
    return () => reads;
  }

  it("Escape closes the document only, and the calculation panel is as it was", async () => {
    await openOverPanel();
    expect(panel()).toBeTruthy();
    fireEvent.keyDown(document.body, { key: "Escape" });
    await settle();
    expect(document.querySelector(".s1-dp")).toBeNull();
    expect(panel()).toBeTruthy();
    expect(document.activeElement).toBe(within(panel() as HTMLElement).getByRole("button", { name: "2025-01-01 to 2025-12-31" }));
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    await settle();
    expect(panel()).toBeNull();
    expect(document.activeElement).toBe(line);
  });

  it("Back closes the document only, and leaves the calculation line open", async () => {
    await openOverPanel();
    act(() => window.history.back());
    await waitFor(() => expect(document.querySelector(".s1-dp")).toBeNull());
    expect(view()).toBe("results");
    expect(within(panel() as HTMLElement).getByRole("button", { name: "2025-01-01 to 2025-12-31" })).toBeInTheDocument();
  });

  it("asks before it closes with something unsaved, and Go back keeps both panels", async () => {
    await openOverPanel();
    fireEvent.change(await quantity(), { target: { value: "lots" } });
    fireEvent.keyDown(document.body, { key: "Escape" });
    await answer("Go back");
    expect(await quantity()).toHaveValue("lots");
    expect(panel()).toBeTruthy();
  });

  it("an Accept in the document reads the figures under it again", async () => {
    const reads = await openOverPanel();
    server.slow = { until: Promise.resolve(), status: 200, body: ACCEPTED };
    const before = reads();
    fireEvent.click(await screen.findByRole("button", { name: "Accept" }));
    await waitFor(() => expect(reads()).toBeGreaterThan(before));
    expect(panel()).toBeTruthy();
  });

  it("an Accept answered after the document was closed reads them again too", async () => {
    const reads = await openOverPanel();
    let go = () => {};
    server.slow = { until: new Promise<void>((r) => (go = r)), status: 200, body: ACCEPTED };
    fireEvent.click(await screen.findByRole("button", { name: "Accept" }));
    await settle();
    fireEvent.keyDown(document.body, { key: "Escape" });
    await settle();
    expect(document.querySelector(".s1-dp")).toBeNull();
    const before = reads();
    go();
    await waitFor(() => expect(reads()).toBeGreaterThan(before));
    expect(panel()).toBeTruthy();
  });
});
