/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// The page's words come from pdf.js, which needs a real browser: here every page is a scan.
vi.mock("../document-panel/pdfText", () => ({ pageWords: async () => [] }));

import { DocumentReview } from "../document-panel/DocumentPanel";
import type { RecordAnswer, RecordPair } from "../document-panel/recordClient";
import { clearKeptEdits } from "../document-panel/useDocumentRecord";

/* PRO-131: a save can exchange the two quantities' boxes while the reviewer is still typing in one. Typed key by key, as
 * the browser does it (where the cursor is), with saves in between. */

type Which = "ccf" | "therms";
const pair = (number: string | number | null, unit: string | null): RecordPair => ({ number, unit, number_location: null, unit_location: null });

/** The two quantities as the read has them, and whether the therms are in the main box. */
const server = { ccf: pair(1000, "ccf"), therms: pair(1037, "therms"), turned: false, version: 1, puts: 0, accepted: null as RecordAnswer["accepted"], turnsOnSave: false };

const answer = (): RecordAnswer => ({
  document_id: "d1",
  record: {
    fuel: "Natural gas", date_kind: "period", period_start: "2025-01-01", period_end: "2025-01-31", date: null, fuel_location: null,
    period_location: null, date_location: null, quantity: server.turned ? server.therms : server.ccf,
    quantity_second: server.turned ? server.ccf : server.therms, other_values: [], description: null, reference: [],
  },
  second_in_main: server.turned, accepted: server.accepted, can_undo_accept: false, counted_in_total: [], other_records: [], quantity_gap: null,
  version: String(server.version),
  fields: { category: "stationary", quantity_label: "Fuel quantity", quantity_second_label: "Second quantity", level2: true, reference_labels: [], add_a_value: [] },
});

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

async function respond(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const path = String(input);
  if (path.endsWith("/pages")) return json(200, { pages: 1 });
  if (!/\/record(\/|$)/.test(path)) return json(404, { detail: "Not found." });
  const body = init?.body ? JSON.parse(String(init.body)) : null;
  if (body && (body.version !== String(server.version) || (init?.method === "PUT" && Boolean(body.second_in_main) !== server.turned)))
    return json(409, { detail: "record_out_of_date", fields: [] });
  if (init?.method === "PUT") {
    // kept as the server keeps a number: a plain one, whatever commas it was sent with
    const plain = (p: RecordPair) => ({ ...p, number: p.number === null || p.number === "" ? null : Number(String(p.number).replace(/,/g, "")) });
    const [main, second] = [plain(body.quantity), plain(body.quantity_second ?? pair(null, null))];
    [server.ccf, server.therms] = server.turned ? [second, main] : [main, second];
    if (server.turnsOnSave) Object.assign(server, { turned: !server.turned, turnsOnSave: false });
    server.version += 1;
    server.puts += 1;
  } else if (path.endsWith("/accept")) server.accepted = { by: "Casey Quinn", at: "2026-12-28T10:00:00" };
  return json(200, answer());
}

beforeEach(() => {
  Object.assign(server, { ccf: pair(1000, "ccf"), therms: pair(1037, "therms"), turned: false, version: 1, puts: 0, accepted: null, turnsOnSave: false });
  clearKeptEdits();
  vi.stubGlobal("fetch", vi.fn(respond));
  Element.prototype.scrollIntoView = () => undefined; // jsdom has none
});
afterEach(async () => {
  cleanup();
  await new Promise((r) => setTimeout(r, 20));
  vi.unstubAllGlobals();
});

async function open() {
  render(
    <DocumentReview engagementId="e1" file={{ documentId: "d1", filename: "jan.pdf", format: "pdf" } as never} readings={[]} revision="r1"
      lines={[{ key: "l1", label: "Kent · Natural gas" }]} fieldReview={() => null} onGuard={() => undefined} />
  );
  await screen.findByRole("textbox", { name: "Fuel quantity" });
}

/** The boxes that hold a quantity now. */
const BOX = { number: "", unit: " unit" };
function boxOf(which: Which, part: keyof typeof BOX): HTMLInputElement {
  const main = (which === "therms") === server.turned;
  return screen.getByRole<HTMLInputElement>("textbox", { name: `${main ? "Fuel quantity" : "Second quantity"}${BOX[part]}` });
}
/** Clicks into the box and selects what is there. */
function into(which: Which, part: keyof typeof BOX) {
  const box = boxOf(which, part);
  act(() => box.focus());
  box.setSelectionRange(0, box.value.length);
}
/** One key, wherever the cursor is. */
function key(k: string) {
  const box = document.activeElement as HTMLInputElement;
  expect(box.tagName).toBe("INPUT");
  const [from, to] = [box.selectionStart!, box.selectionEnd!];
  const kept = k === "Backspace" ? box.value.slice(0, from === to ? Math.max(0, from - 1) : from) : box.value.slice(0, from) + k;
  const at = kept.length;
  fireEvent.change(box, { target: { value: kept + box.value.slice(to) } });
  box.setSelectionRange(at, at);
}
const keys = (text: string) => [...text].forEach(key);
/** Long enough for what is typed to be saved and answered. */
async function pause() {
  const before = server.puts;
  await waitFor(() => expect(server.puts).toBeGreaterThan(before), { timeout: 3000 });
  await act(() => new Promise((r) => setTimeout(r, 20)));
}
const stored = () => ({ ccf: [String(server.ccf.number), server.ccf.unit], therms: [String(server.therms.number), server.therms.unit] });

// each case with the quantity typed on in the main box, and in the second
const WHERE = [["therms", true], ["therms", false], ["ccf", false], ["ccf", true]] as const;

describe("typing across a save that exchanges the two quantities' boxes", () => {
  it.each(WHERE)("a number cleared, then typed: it stays on the %s (therms in main: %s)", async (which, turned) => {
    server.turned = turned;
    await open();
    server.turnsOnSave = true;
    into(which, "number");
    key("Backspace");
    await pause();
    keys("1040");
    await pause();
    const expected = { ccf: ["1000", "ccf"], therms: ["1037", "therms"] };
    expected[which][0] = "1040";
    expect(stored()).toEqual(expected);
    expect(document.activeElement).toBe(boxOf(which, "number"));
  });

  it.each(WHERE)("a number typed over a pause: its digits all reach the %s (therms in main: %s)", async (which, turned) => {
    server.turned = turned;
    await open();
    server.turnsOnSave = true;
    into(which, "number");
    key("1");
    await pause();
    keys("03");
    await pause();
    expect(stored()[which][0]).toBe("103");
    expect(stored()[which === "ccf" ? "therms" : "ccf"][0]).toBe(which === "ccf" ? "1037" : "1000");
  });

  it.each(WHERE)("a unit typed over a pause stays the %s unit (therms in main: %s)", async (which, turned) => {
    server.turned = turned;
    await open();
    server.turnsOnSave = true;
    into(which, "unit");
    keys("therm");
    await pause();
    key("s");
    await pause();
    expect(stored()[which][1]).toBe("therms");
    expect(stored()[which === "ccf" ? "therms" : "ccf"][1]).toBe(which === "ccf" ? "therms" : "ccf");
  });

  it("keeps the caret and the selection where they were", async () => {
    await open();
    server.turnsOnSave = true;
    into("ccf", "number");
    keys("1234");
    const box = document.activeElement as HTMLInputElement;
    box.setSelectionRange(1, 3);
    await pause();
    const now = document.activeElement as HTMLInputElement;
    expect(now).toBe(boxOf("ccf", "number"));
    expect([now.selectionStart, now.selectionEnd]).toEqual([1, 3]);
  });

  it("does not accept when the save Accept waits for exchanges the boxes: they show first", async () => {
    await open();
    server.turnsOnSave = true;
    into("ccf", "number");
    keys("1100");
    await act(async () => void fireEvent.click(screen.getByRole("button", { name: "Accept" })));
    expect(await screen.findByText("The document changed. Check the record, then accept it again.")).toBeInTheDocument();
    expect(server.accepted).toBeNull();
    expect(screen.getByRole("textbox", { name: "Fuel quantity" })).toHaveValue("1,037");
    await act(async () => void fireEvent.click(screen.getByRole("button", { name: "Accept" })));
    await waitFor(() => expect(server.accepted).not.toBeNull());
  });
});
