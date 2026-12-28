// @vitest-environment jsdom
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DocumentRecord, RecordAnswer, RecordFields, RecordPair } from "../document-panel/recordClient";
import type { RecordForm } from "../document-panel/recordForm";
import { clearKeptEdits, useDocumentRecord } from "../document-panel/useDocumentRecord";

/* PRO-131: the server can change which of a bill's two quantities is in the main box while the panel stays open. Every
 * number typed here says which quantity it is of (ccf 1xxx, therms 2xxx), so a figure in the wrong one shows. */

const pair = (number: number | string | null, unit: string): RecordPair => ({ number, unit, number_location: null, unit_location: null });
const fields = { level2: false, quantity: "Activity quantity" } as unknown as RecordFields;

/** The two quantities as the read has them, and which of them the server shows in the main box. */
const server = { ccf: 1000 as number | string | null, therms: 2000 as number | string | null, swapped: false, version: 1, accepted: null as RecordAnswer["accepted"],
  /** The next save or Accept changes what counts: its answer has them the other way round. */
  swapsOnWrite: false };

function answer(): RecordAnswer {
  const [ccf, therms] = [pair(server.ccf, "ccf"), pair(server.therms, "therms")];
  const record: DocumentRecord = {
    fuel: null, date_kind: "period", period_start: "2025-01-01", period_end: "2025-01-31", date: null, fuel_location: null,
    period_location: null, date_location: null, quantity: server.swapped ? therms : ccf, quantity_second: server.swapped ? ccf : therms,
    other_values: [], description: null, reference: [],
  };
  return {
    document_id: "d1", record, second_in_main: server.swapped, accepted: server.accepted, can_undo_accept: Boolean(server.accepted),
    counted_in_total: [], other_records: [], quantity_gap: null, version: String(server.version), fields,
  };
}

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

async function respond(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const body = init?.body ? JSON.parse(String(init.body)) : null;
  const stale = json(409, { detail: "record_out_of_date", fields: [] });
  if (body && body.version !== String(server.version)) return stale;
  if (init?.method === "PUT") {
    if (Boolean(body.second_in_main) !== server.swapped) return stale;
    const [main, second] = [body.quantity.number, body.quantity_second?.number ?? null];
    [server.ccf, server.therms] = server.swapped ? [second, main] : [main, second];
    server.accepted = null;
    server.version += 1;
  } else if (String(input).endsWith("/accept")) {
    server.accepted = { by: "Casey Quinn", at: `2026-12-28T10:00:${server.version}` };
    server.version += 1;
  }
  if (body && server.swapsOnWrite) Object.assign(server, { swapped: !server.swapped, swapsOnWrite: false, version: server.version + 1 });
  return json(200, answer());
}

beforeEach(() => {
  Object.assign(server, { ccf: 1000, therms: 2000, swapped: false, version: 1, accepted: null, swapsOnWrite: false });
  vi.stubGlobal("fetch", vi.fn(respond));
});
afterEach(() => {
  clearKeptEdits();
  vi.unstubAllGlobals();
});

const figure = (value: unknown) => Number(String(value ?? "").replace(/,/g, ""));
/** [ccf, therms] as the open page's boxes hold them. */
function inTheBoxes(form: RecordForm): [number, number] {
  const [main, second] = [figure(form.quantity.number), figure(form.second?.number)];
  return form.secondInMain ? [second, main] : [main, second];
}
const typeIn = (box: "quantity" | "second", number: number) => (form: RecordForm): RecordForm =>
  ({ ...form, [box]: { ...form[box]!, number: String(number) } });

async function open() {
  const view = renderHook(() => useDocumentRecord({ engagementId: "e1", documentId: "d1", readings: [], revision: "1" }));
  await waitFor(() => expect(view.result.current.form).not.toBeNull());
  return view;
}

describe("the two quantities change places while the panel is open", () => {
  it("keeps a figure typed and not saved on its quantity through Use the changed record, Undo and Accept", async () => {
    server.swapped = true;
    const { result } = await open();
    act(() => result.current.change(typeIn("quantity", 2111), "quantity.number"));
    Object.assign(server, { swapped: false, therms: 2222, version: 2 });
    await act(async () => void (await result.current.flush()));
    expect(result.current.notice?.kind).toBe("conflict");
    await act(async () => result.current.takeTheirs());
    expect(inTheBoxes(result.current.form!)).toEqual([1000, 2222]);
    act(() => result.current.undo());
    expect(inTheBoxes(result.current.form!)).toEqual([1000, 2111]);
    await act(async () => void (await result.current.accept()));
    expect([figure(server.ccf), figure(server.therms)]).toEqual([1000, 2111]);
  });

  it("turns the boxes with its own save, so a correction without closing the panel lands on the quantity typed on", async () => {
    const { result } = await open();
    server.swapsOnWrite = true; // a second quantity added: it counts from now on, and is in the main box
    act(() => result.current.change(typeIn("second", 2103), "second.number"));
    await act(async () => void (await result.current.flush()));
    expect([figure(result.current.form!.quantity.number), figure(result.current.form!.second?.number)]).toEqual([2103, 1000]);
    act(() => result.current.change(typeIn("second", 1100), "second.number"));
    await act(async () => void (await result.current.flush()));
    expect([figure(server.ccf), figure(server.therms)]).toEqual([1100, 2103]);
    act(() => result.current.undo());
    expect(inTheBoxes(result.current.form!)).toEqual([1000, 2103]);
  });

  it("keeps each figure on the quantity it was typed on, whatever is done and however often they change places", async () => {
    let seed = 7;
    const rng = (n: number) => (seed = (seed * 48271) % 2147483647) % n;
    for (let run = 0; run < 25; run += 1) {
      clearKeptEdits();
      Object.assign(server, { ccf: 1000, therms: 2000, swapped: false, version: 1, accepted: null, swapsOnWrite: false });
      const { result, unmount } = await open();
      const typed = { ccf: new Set([1000]), therms: new Set([2000]) };
      const done: string[] = [];
      let n = 0;
      for (let step = 0; step < 30; step += 1) {
        const move = ["type", "type", "save", "undo", "redo", "swap", "swaps on write", "swaps on write", "colleague", "accept", "choose"][rng(11)];
        done.push(move);
        const record = () => result.current;
        if (move === "type") {
          const box = rng(2) ? "quantity" : "second";
          const ccf = (box === "quantity") !== Boolean(record().form!.secondInMain);
          const number = (ccf ? 1000 : 2000) + (n += 1);
          typed[ccf ? "ccf" : "therms"].add(number);
          act(() => record().change(typeIn(box, number), `${box}.number`));
        } else if (move === "undo") act(() => record().undo());
        else if (move === "redo") act(() => record().redo());
        else if (move === "swap") Object.assign(server, { swapped: !server.swapped, version: server.version + 1 });
        else if (move === "swaps on write") server.swapsOnWrite = true;
        else if (move === "colleague") {
          const which = rng(2) ? "ccf" : "therms";
          const number = (which === "ccf" ? 1000 : 2000) + (n += 1);
          typed[which].add(number);
          Object.assign(server, { [which]: number, accepted: null, version: server.version + 1 });
        } else if (move === "save") await act(async () => void (await record().flush()));
        else if (move === "accept") await act(async () => void (await record().accept()));
        else await act(async () => (rng(2) ? record().keepMine() : record().takeTheirs()));
        await act(async () => {}); // whatever was sent is answered
        const where = `run ${run}: ${done.join(" ")}`;
        const [ccf, therms] = inTheBoxes(record().form!);
        expect(typed.ccf.has(ccf) && typed.therms.has(therms), `${where}: boxes ccf ${ccf}, therms ${therms}`).toBe(true);
        expect(typed.ccf.has(figure(server.ccf)) && typed.therms.has(figure(server.therms)), `${where}: saved ${server.ccf}, ${server.therms}`).toBe(true);
      }
      unmount();
      await act(async () => {});
    }
  }, 60_000);
});
