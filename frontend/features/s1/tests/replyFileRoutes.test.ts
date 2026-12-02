/* @vitest-environment jsdom */
import { afterEach, describe, expect, it } from "vitest";

// The demo backend registers its routes from its index; load it before one of its modules.
import { demoApi } from "../demo-backend";
import { setDemoAddedDocuments } from "../demo-backend/state";
import { setDemoRequests } from "../demo-backend/requestsTree";
import { seedAsks } from "../fixtures/requests/seedAsks";
import type { FiledAnswer, PlacementSuggestions, ThreadResponse } from "../api/requestThreads";
import { demoThreadApi, resetDemoReplies } from "./demoRequestTree";

/** The demo backend answers a reply file's routes as requests.md says staging does. */
const E = "/engagements/ENG-CASCADE-2025";
const ASK = "ASK-SEED-1";
const SEED_FILE = "modesto_electricity_aug_2025.pdf";

afterEach(() => {
  setDemoAddedDocuments([], []);
  resetDemoReplies();
});

async function seeded() {
  setDemoRequests(seedAsks, {});
  const thread = await demoApi<ThreadResponse>(`${E}/requests/${ASK}/thread`);
  const reply = thread.replies.find((r) => r.files.some((f) => f.name === SEED_FILE))!;
  const file = reply.files.find((f) => f.name === SEED_FILE)!;
  const route = `${E}/requests/${ASK}/replies/${reply.id}/files/${file.id}`;
  return { reply, file, route };
}

const code = (p: Promise<unknown>) => p.then(() => "ok", (e: { status: number; detail: string }) => `${e.status} ${e.detail}`);

describe("a reply file's routes (demo backend)", () => {
  it("knows the seeded PDF's page count", async () => {
    const { file } = await seeded();
    expect(file.pageCount).toBe(2);
  });

  it("suggests from where the request sits (no AI in the demo) and lists every valid folder_key", async () => {
    const { route } = await seeded();
    const s = await demoApi<PlacementSuggestions>(`${route}/placement-suggestions`);
    expect(s).toMatchObject({ ai_used: false, ai_pending: false });
    expect(s.folder!.path).toEqual(["Scope 2", "Purchased energy", "Electricity", "Modesto Bottling"]);
    expect(s.folders.map((f) => f.key)).toContain("block:summary");
    expect(s.folders.map((f) => f.key)).not.toContain("supporting:unassigned");
    expect(s.replace).toMatchObject({ document_id: "DOC-BLOCKED", file_name: "scan_0417.pdf" });
  });

  it("saves once: the same call again is already_saved, another call is 409 already_placed", async () => {
    const { route } = await seeded();
    const key = (await demoApi<PlacementSuggestions>(`${route}/placement-suggestions`)).folder!.key;
    const body = { folder_key: key, new_folder_label: null };
    const first = await demoApi<FiledAnswer>(`${route}/save`, { method: "POST", body });
    expect(first).toMatchObject({ action: "saved", already_saved: false, folder_key: key, document: { processing_run: null } });
    expect(await demoApi<FiledAnswer>(`${route}/save`, { method: "POST", body })).toMatchObject({ already_saved: true, document_id: first.document_id });
    expect(await code(demoApi(`${route}/replace`, { method: "POST", body: { document_id: "DOC-BLOCKED" } }))).toBe("409 already_placed");
    // The server's thread line.
    const thread = await demoApi<ThreadResponse>(`${E}/requests/${ASK}/thread`);
    expect(thread.replies.at(-1)).toMatchObject({ authorKind: "system", body: "Saved to Scope 2 › Purchased energy › Electricity › Modesto Bottling by M. Osei" });
  });

  it("refuses a folder it doesn't list, and a new folder anywhere but Summary documents", async () => {
    const { route } = await seeded();
    expect(await code(demoApi(`${route}/save`, { method: "POST", body: { folder_key: "made:up", new_folder_label: null } }))).toBe("422 invalid_folder");
    expect(await code(demoApi(`${route}/save`, { method: "POST", body: { folder_key: "purchased_energy:general", new_folder_label: "Mine" } }))).toBe("422 new_folder_not_allowed");
    const made = await demoApi<FiledAnswer>(`${route}/save`, { method: "POST", body: { folder_key: "block:summary", new_folder_label: "Client letters" } });
    expect(made).toMatchObject({ folder_path: ["Summary documents and workbook", "Client letters"], created_folder: { name: "Client letters" } });
  });

  it("replaces: the old document's accepted values are set aside; unknown and Summary documents are refused", async () => {
    const { route } = await seeded();
    expect(await code(demoApi(`${route}/replace`, { method: "POST", body: { document_id: "DOC-NOPE" } }))).toBe("404 document_not_found");
    const answer = await demoApi<FiledAnswer>(`${route}/replace`, { method: "POST", body: { document_id: "DOC-BLOCKED" } });
    expect(answer).toMatchObject({ action: "replaced", replaced_document_id: "DOC-BLOCKED", old_accepted_values_set_aside: expect.any(Number) });
    const thread = await demoApi<ThreadResponse>(`${E}/requests/${ASK}/thread`);
    expect(thread.replies.at(-1)!.body).toBe("Replaced scan_0417.pdf by M. Osei");
  });

  it("previews PDF, PNG and JPEG only (415 preview_not_available otherwise)", async () => {
    await seeded();
    const sent = await demoThreadApi().api.reply(ASK, "The table", [new File(["a,b\n1,2"], "readings.csv", { type: "text/csv" })], "key-csv");
    const csv = sent.files[0];
    expect(await code(demoApi(`${E}/requests/${ASK}/replies/${sent.id}/files/${csv.id}/preview`))).toBe("415 preview_not_available");
  });
});
