/* @vitest-environment jsdom */
import { useState } from "react";
import { act, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { ApiError } from "../../../lib/api";
import { createRequestWithFiles, requestActionMessage, requestBodyFromDraft, RequestActionError, type CreatedWithFiles } from "../api/requests";
import type { Reply, ThreadResponse } from "../api/requestThreads";
import { EvidenceRequests } from "../components/EvidenceRequests";
import { demoApi } from "../demo-backend";
import { setDemoRequests } from "../demo-backend/requestsTree";
import { demoThread } from "../demo-backend/requestThreads";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import { useBackendRequestsStore } from "../requests/backendRequestsStore";
import { withoutOpening, type AskDraft, type AttachedFiles } from "../requests/requestsStore";
import type { Ask } from "../types/requests";
import { demoThreadApi, demoTreeApi, resetDemoReplies } from "./demoRequestTree";

/** S-20 Part B: a New request carries its files (DA-2): one multipart create, shown as the request's opening message. */

const E = engagementConfig.engagementId;
const ENG = `/engagements/${E}`;
const SOON = { timeout: 5000 };
const pdf = (name = "kent_process_note.pdf", bytes: BlobPart = "%PDF-1.4 demo") => new File([bytes], name, { type: "application/pdf" });
const draft: AskDraft = {
  origin: "requests_tab", documentId: null, fieldKey: null, itemLabel: "Why are process emissions excluded?", facilityName: null, period: null,
  type: "clarify", whatIsNeeded: "Why are process emissions excluded?", raisedByName: "M. Osei", raisedByLogin: "mosei",
};

beforeEach(() => {
  resetDemoReplies();
  setDemoRequests(seedAsks, {});
});
afterEach(() => {
  vi.unstubAllGlobals();
  setDemoRequests([], {});
});

/* ------------------------------------------------------------------ the route, as sent */

describe("the create call (requests.md, Files on create)", () => {
  function stubFetch(status = 201, answer: unknown = { ...seedAsks[1], openingReply: null }) {
    const calls: { url: string; init: RequestInit }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init: RequestInit) => {
        calls.push({ url, init });
        return new Response(JSON.stringify(answer), { status, headers: { "Content-Type": "application/json" } });
      })
    );
    return calls;
  }

  it("with files: multipart, the JSON body as `payload`, each file as a `files` part, the key as a header, no Content-Type by hand", async () => {
    const calls = stubFetch();
    const body = requestBodyFromDraft("ASK-1", draft);
    await createRequestWithFiles(E, body, [pdf("a.pdf"), pdf("b.pdf")], "key-1");
    const { url, init } = calls[0];
    expect(url).toBe(`/api/v1${ENG}/requests`);
    expect(init.method).toBe("POST");
    const form = init.body as FormData;
    expect(form).toBeInstanceOf(FormData);
    expect([...form.keys()]).toEqual(["payload", "files", "files"]);
    expect(JSON.parse(form.get("payload") as string)).toEqual(body);
    expect((form.getAll("files") as File[]).map((f) => f.name)).toEqual(["a.pdf", "b.pdf"]);
    const headers = new Headers(init.headers);
    expect(headers.get("Idempotency-Key")).toBe("key-1");
    expect(headers.has("Content-Type")).toBe(false);
  });

  it("the live store: with files the multipart create (opening message dropped from the ask); with none the plain JSON create", async () => {
    const opening = { id: "MSG-1", opening: true } as Reply;
    const calls = stubFetch(201, { ...seedAsks[1], id: "ASK-X", openingReply: opening });
    const { result } = renderHook(() => useBackendRequestsStore({ engagementId: E }));
    let made: Ask | undefined;
    await act(async () => {
      made = await result.current.saveAsk(draft, { files: [pdf()], idempotencyKey: "key-2" });
    });
    expect(calls[0].init.body).toBeInstanceOf(FormData);
    expect(new Headers(calls[0].init.headers).get("Idempotency-Key")).toBe("key-2");
    expect(made).not.toHaveProperty("openingReply");
    await act(async () => {
      await result.current.saveAsk({ ...draft, whatIsNeeded: "Another" });
    });
    expect(typeof calls[1].init.body).toBe("string");
    expect(new Headers(calls[1].init.headers).get("Content-Type")).toBe("application/json");
    expect(new Headers(calls[1].init.headers).has("Idempotency-Key")).toBe(false);
    expect(JSON.parse(calls[1].init.body as string)).toMatchObject({ whatIsNeeded: "Another", type: "clarify" });
  });

  it("strips the opening message from the request it answers", () => {
    const created = { ...seedAsks[1], openingReply: { id: "MSG-1" } } as unknown as CreatedWithFiles;
    expect(withoutOpening(created)).toEqual(seedAsks[1]);
  });
});

/* ------------------------------------------------------------------ the dialog */

/** Requests over the demo tree, with New request's save given by the test. */
function setupDialog(onSave: (d: AskDraft, attached?: AttachedFiles) => Promise<unknown>) {
  const calls: { draft: AskDraft; attached?: AttachedFiles }[] = [];
  function Page() {
    const [asks] = useState<Ask[]>(seedAsks);
    return (
      <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks })).api}
        engagement={engagementConfig}
        asks={asks}
        coverage={{ rules: [] }}
        onSaveAsk={(d, attached) => {
          calls.push({ draft: d, attached });
          return onSave(d, attached);
        }}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onReopen={vi.fn()}
        onOpenSource={vi.fn()}
      />
    );
  }
  render(<Page />);
  return calls;
}
const dialog = () => screen.getByRole("dialog", { name: "New request" });
async function fillNew(files: File[]) {
  await waitFor(() => expect(document.querySelectorAll("tr.s1-req-row").length).toBeGreaterThan(0), SOON);
  fireEvent.click(screen.getByRole("button", { name: "New request" }));
  fireEvent.change(within(dialog()).getByRole("textbox", { name: "What is needed" }), { target: { value: "Why are process emissions excluded?" } });
  fireEvent.change(dialog().querySelector<HTMLInputElement>('input[type="file"]')!, { target: { files } });
}
const add = () => act(async () => fireEvent.click(within(dialog()).getByRole("button", { name: "Add request" })));
const refusal = (status: number, code: string) => new RequestActionError(requestActionMessage(new ApiError(status, code, { detail: code }, null), "create"), status);

describe("New request with files", () => {
  it("reuses the submit's Idempotency-Key when the same submit is tried again after no answer", async () => {
    let fail = true;
    const calls = setupDialog(() => (fail ? Promise.reject(new RequestActionError("The change wasn't saved. Check your connection and try again.", null)) : new Promise(() => undefined)));
    await fillNew([pdf()]);
    await add();
    expect(within(dialog()).getByRole("alert")).toHaveTextContent("Check your connection");
    fail = false;
    await add();
    expect(calls).toHaveLength(2);
    expect(calls[1].attached?.idempotencyKey).toBe(calls[0].attached?.idempotencyKey);
    expect(calls[1].attached?.files.map((f) => f.name)).toEqual(["kent_process_note.pdf"]);
  });

  it("uses a new key once the server has refused the submit (nothing was stored)", async () => {
    const calls = setupDialog(() => Promise.reject(refusal(422, "empty_file")));
    await fillNew([pdf()]);
    await add();
    await add();
    expect(calls[1].attached?.idempotencyKey).not.toBe(calls[0].attached?.idempotencyKey);
  });

  const SENTENCES: [number, string, string][] = [
    [413, "file_too_large", "A file, or the files together, are over the 25 MB limit. Remove it or attach a smaller one."],
    [415, "unsupported_type", "A file isn't a type that can be attached, or its content doesn't match its name. Use a PDF, Excel, CSV, PNG or JPG file."],
    [422, "too_many_files", "Attach at most 10 files to one request."],
    [422, "empty_file", "A file is empty. Remove it, or attach it again."],
    [422, "invalid_file_name", "A file has no extension or a name that can't be saved. Rename it and attach it again."],
    [409, "request_already_open", "This Methodology row already has an open request, so nothing was added. Add the file as a reply to that request once it is sent."],
    [409, "idempotency_key_reused", "This submit was already used for another request, so nothing was added. Click Add request again."],
  ];
  it.each(SENTENCES)("shows %i %s in the dialog, keeping the text and the files", async (status, code, sentence) => {
    expect(requestActionMessage(new ApiError(status, code, { detail: code }, null), "create")).toBe(sentence);
    setupDialog(() => Promise.reject(refusal(status, code)));
    await fillNew([pdf()]);
    await add();
    const d = within(dialog());
    expect(d.getByRole("alert")).toHaveTextContent(sentence);
    expect(dialog()).toHaveTextContent("kent_process_note.pdf");
    expect(d.getByRole("textbox", { name: "What is needed" })).toHaveValue("Why are process emissions excluded?");
    expect(d.getByRole("button", { name: "Add request" })).toBeEnabled();
  });
});

/* ------------------------------------------------------------------ the demo backend's route */

function createForm(body: object, files: File[], key: string | null) {
  const form = new FormData();
  form.append("payload", JSON.stringify(body));
  for (const f of files) form.append("files", f, f.name);
  return demoApi<CreatedWithFiles>(`${ENG}/requests`, { method: "POST", body: form, ...(key ? { headers: { "Idempotency-Key": key } } : {}) });
}
const code = (p: Promise<unknown>) => p.then(() => "ok", (e: ApiError) => `${e.status} ${e.detail}`);

describe("the demo backend's create with files (requests.md, DA-2)", () => {
  it("answers the request plus its opening message; the thread lists it first, not counted; a repeat is the same", async () => {
    const body = requestBodyFromDraft("ASK-NEWFILE", draft);
    const made = await createForm(body, [pdf()], "key-a");
    expect(made).toMatchObject({ id: "ASK-NEWFILE", state: "not_yet_sent", whatIsNeeded: draft.whatIsNeeded });
    expect(made.openingReply).toMatchObject({ askId: "ASK-NEWFILE", opening: true, authorKind: "team", body: "", deleted: false });
    expect(made.openingReply.files.map((f) => f.name)).toEqual(["kent_process_note.pdf"]);
    // The same key again: the same request and opening message, nothing new.
    const again = await createForm(body, [pdf()], "key-a");
    expect(again.openingReply.id).toBe(made.openingReply.id);
    // The app keeps the request; the thread then lists the opening message first, and the tree doesn't count it.
    setDemoRequests([...seedAsks, withoutOpening(made)], {});
    const thread: ThreadResponse = demoThread(E, "ASK-NEWFILE");
    expect(thread.replies.map((r) => r.id)).toEqual([made.openingReply.id]);
    expect(thread.ask).toMatchObject({ replyCount: 0, fileCount: 0, status: "draft" });
    // Its file is served while the request is a draft.
    const file = made.openingReply.files[0];
    const one = `${ENG}/requests/ASK-NEWFILE/replies/${made.openingReply.id}/files/${file.id}`;
    expect(await demoApi<Blob>(`${one}/preview`)).toBeInstanceOf(Blob);
    expect(await demoApi<Blob>(`${one}/download`)).toBeInstanceOf(Blob);
    // Not placeable, not deletable.
    expect(await code(demoApi(`${one}/placement-suggestions`))).toBe("409 opening_file_not_placeable");
    expect(await code(demoApi(`${one}/save`, { method: "POST", body: { folder_key: "block:summary", new_folder_label: null } }))).toBe("409 opening_file_not_placeable");
    expect(await code(demoApi(`${one}/replace`, { method: "POST", body: { document_id: "x" } }))).toBe("409 opening_file_not_placeable");
    expect(await code(demoApi(`${ENG}/requests/ASK-NEWFILE/replies/${made.openingReply.id}`, { method: "DELETE" }))).toBe("409 opening_files_locked");
  });

  it("refuses a key used for another request or for a reply", async () => {
    await createForm(requestBodyFromDraft("ASK-K1", draft), [pdf()], "key-b");
    expect(await code(createForm(requestBodyFromDraft("ASK-K2", draft), [pdf()], "key-b"))).toBe("409 idempotency_key_reused");
    const reply = new FormData();
    reply.append("body", "Here");
    expect(await code(demoApi(`${ENG}/requests/${seedAsks[0].id}/replies`, { method: "POST", body: reply, headers: { "Idempotency-Key": "key-b" } }))).toBe(
      "409 idempotency_key_reused"
    );
  });

  it("answers the contract's file errors, and stores nothing", async () => {
    const body = (id: string) => requestBodyFromDraft(id, draft);
    expect(await code(createForm(body("ASK-E1"), Array.from({ length: 11 }, (_, i) => pdf(`f${i}.pdf`)), "k1"))).toBe("422 too_many_files");
    expect(await code(createForm(body("ASK-E2"), [pdf("empty.pdf", "")], "k2"))).toBe("422 empty_file");
    expect(await code(createForm(body("ASK-E3"), [pdf("noextension")], "k3"))).toBe("422 invalid_file_name");
    expect(await code(createForm(body("ASK-E4"), [pdf("notes.docx")], "k4"))).toBe("415 unsupported_type");
    expect(await code(createForm(body("ASK-E5"), [pdf("big.pdf", new Uint8Array(26 * 1024 * 1024))], "k5"))).toBe("413 file_too_large");
    const form = new FormData();
    form.append("payload", JSON.stringify(body("ASK-E6")));
    form.append("note", "x");
    expect(await code(demoApi(`${ENG}/requests`, { method: "POST", body: form }))).toBe("422 unknown_form_field");
    expect(await code(demoApi(`${ENG}/requests`, { method: "POST", body: new FormData() }))).toBe("422 payload_required");
    for (const id of ["ASK-E1", "ASK-E2", "ASK-E3", "ASK-E4", "ASK-E5"]) {
      setDemoRequests([...seedAsks, { ...seedAsks[1], id }], {});
      expect(demoThread(E, id).replies).toEqual([]);
    }
  });

  it("refuses files for a Methodology row that already has an open request (409 request_already_open)", async () => {
    const open: Ask = { ...seedAsks[1], id: "ASK-METH-boundary", source: { ...seedAsks[1].source, origin: "methodology_row", fieldKey: "boundary" } };
    setDemoRequests([...seedAsks, open], {});
    const body = { ...requestBodyFromDraft("ignored", draft), source: { ...requestBodyFromDraft("ignored", draft).source, origin: "methodology_row", fieldKey: "boundary" } };
    expect(await code(createForm(body, [pdf()], "k-meth"))).toBe("409 request_already_open");
  });
});

/* ------------------------------------------------------------------ the thread */

describe("the opening message in the thread", () => {
  it("shows at the top on the request itself: Preview and Download, no delete, no Save to or Replace, not in Replies", async () => {
    const made = await createForm(requestBodyFromDraft("ASK-OPEN", draft), [pdf()], "key-open");
    const ask = withoutOpening(made);
    const asks = [...seedAsks, ask];
    const threads = demoThreadApi();
    render(
      <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks })).api}
        threadApi={threads.api}
        myUserId="demo-user-mosei"
        engagement={engagementConfig}
        asks={asks}
        coverage={{ rules: [] }}
        onSaveAsk={vi.fn()}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onReopen={vi.fn()}
        onOpenSource={vi.fn()}
      />
    );
    const title = await screen.findByRole("button", { name: draft.whatIsNeeded }, SOON);
    const row = title.closest("tr")!;
    expect(row.querySelector(".s1-reqtree-c-replies")).toHaveTextContent(/^1$/);
    fireEvent.click(title);
    const t = screen.getByRole("region", { name: `Thread: ${draft.itemLabel}` });
    const items = within(t).getAllByRole("listitem");
    // One entry: the request, carrying its file. The opening message is not a second entry.
    expect(items).toHaveLength(1);
    const first = within(items[0]);
    expect(items[0]).toHaveTextContent(draft.whatIsNeeded);
    const fileRow = items[0].querySelector(".s1-reqthread__file") as HTMLElement;
    expect(within(fileRow).getAllByRole("button").map((b) => b.textContent?.trim())).toEqual(["Preview", "Download"]);
    expect(first.queryByRole("button", { name: "Delete" })).toBeNull();
    fireEvent.click(within(fileRow).getByRole("button", { name: "Preview kent_process_note.pdf" }));
    expect(await screen.findByRole("dialog", { name: "Preview kent_process_note.pdf" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Save to/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Replace/ })).toBeNull();
  });
});
