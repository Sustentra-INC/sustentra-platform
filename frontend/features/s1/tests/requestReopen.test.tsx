/* @vitest-environment jsdom */
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";

import { ApiError } from "../../../lib/api";
import { EvidenceRequests } from "../components/EvidenceRequests";
import { demoApi } from "../demo-backend";
import { demoActivity, setDemoActivitySources } from "../demo-backend/activity";
import { demoTreeRequest, setDemoRequests } from "../demo-backend/requestsTree";
import { setDemoReplies } from "../demo-backend/requestThreads";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import { coverageRules } from "../fixtures/verification/coverageRules";
import { whoActed } from "../requests/whoActed";
import type { Ask } from "../types/requests";
import { demoTreeApi } from "./demoRequestTree";

/** S-18b: Reopen a closed request in one click, as live and the demo answer it (requests.md, POST …/reopen). */

const SCAN = "scan_0417.pdf";
const ENG = "/engagements/ENG-CASCADE-2025";
const RESOLVED_AT = "2026-12-02T10:00:00.000Z";
const resolved: Ask = {
  ...seedAsks[0],
  state: "resolved",
  resolution: { at: RESOLVED_AT, by: "M. Osei", link: null, note: null },
  history: [...seedAsks[0].history, { kind: "resolved", actorName: "M. Osei", actorLogin: "mosei", at: RESOLVED_AT }],
};
const reopenedFrom = (ask: Ask): Ask => ({
  ...ask,
  state: "requested",
  resolution: null,
  history: [...ask.history, { kind: "reopened", actorName: "M. Osei", actorLogin: "mosei", at: new Date().toISOString() }],
});

function deferred() {
  let resolve!: () => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<void>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const refusal = (sentence: string, status = 409) => Object.assign(new Error(sentence), { status });

afterEach(() => {
  setDemoReplies(null);
  setDemoRequests([], {});
  setDemoActivitySources(null);
});

/** Requests whose asks follow the reopen, as the app's stores do: `answer` settles the click and may reopen the request. */
function renderReopening(answer: (reopenIt: () => void) => Promise<void>, start: Ask = resolved) {
  function Harness() {
    const [asks, setAsks] = useState<Ask[]>([start, seedAsks[1]]);
    const reopenIt = () => setAsks((cur) => cur.map((a) => (a.id === start.id ? reopenedFrom(a) : a)));
    return (
      <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks })).api}
        engagement={engagementConfig}
        asks={asks}
        coverage={{ rules: coverageRules }}
        onOpenSource={vi.fn()}
        onSaveAsk={vi.fn()}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onReopen={() => answer(reopenIt)}
        serverRecordsActor
      />
    );
  }
  return render(<Harness />);
}

const rowStatus = () =>
  document.querySelector(`[data-thread-for="${resolved.id}"]`)?.closest("tr")?.querySelector(".s1-req-state__label")?.textContent ?? "";
const thread = () => screen.getByRole("region", { name: `Thread: ${SCAN}` });
function openThread() {
  fireEvent.click(document.querySelector(`[data-thread-for="${resolved.id}"]`)!);
  return thread();
}

describe("Reopen on a closed request", () => {
  it("shows Awaiting client at once, the toast once the server agrees, then the server's status", async () => {
    setDemoReplies(null); // the seeded client reply on this request, written before the reopen
    const saving = deferred();
    const answer = vi.fn((reopenIt: () => void) => saving.promise.then(reopenIt));
    renderReopening(answer);
    expect(rowStatus()).toBe("Closed");
    fireEvent.click(within(openThread()).getByRole("button", { name: "Reopen" }));

    // One click, no dialog: open before the answer, and no toast yet.
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(answer).toHaveBeenCalledTimes(1);
    expect(rowStatus()).toBe("Awaiting client");
    expect(within(thread()).getByRole("button", { name: "Close request" })).toBeInTheDocument();
    expect(screen.queryByText("Status changed.")).toBeNull();

    await act(async () => saving.resolve());
    expect(screen.getByText("Status changed.").closest("[aria-live=polite]")).toBeInTheDocument();
    // The server's status: the client's reply came before the reopen, so it does not count again.
    expect(rowStatus()).toBe("Awaiting client");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("puts Closed back and says the server's sentence where Reopen was, with no toast (withdrawn)", async () => {
    const sentence = "Request 1 is withdrawn and can't be reopened. Add a new request instead.";
    renderReopening(() => Promise.reject(refusal(sentence)));
    fireEvent.click(within(openThread()).getByRole("button", { name: "Reopen" }));
    await act(async () => {});
    expect(rowStatus()).toBe("Closed");
    const t = within(thread());
    expect(t.getByRole("alert")).toHaveTextContent(sentence);
    expect(t.getByRole("button", { name: "Reopen" })).toBeEnabled();
    expect(screen.queryByText("Status changed.")).toBeNull();
  });

  it.each([
    "Request 1 can't be reopened: this Methodology row already has an open request. Resolve or withdraw that one first.",
    "That Methodology row is not on this engagement.",
  ])("shows %s as it is", async (sentence) => {
    renderReopening(() => Promise.reject(refusal(sentence, sentence.startsWith("That") ? 404 : 409)));
    fireEvent.click(within(openThread()).getByRole("button", { name: "Reopen" }));
    await act(async () => {});
    expect(within(thread()).getByRole("alert")).toHaveTextContent(sentence);
    expect(rowStatus()).toBe("Closed");
  });

  it("counts \"already open\" (409) as done: the toast, and the server's status after the re-read", async () => {
    // Someone else reopened it first: the store reads the request again (open), and the click's answer is the 409.
    renderReopening((reopenIt) => {
      reopenIt();
      return Promise.reject(refusal("Request 1 is already open."));
    });
    fireEvent.click(within(openThread()).getByRole("button", { name: "Reopen" }));
    await act(async () => {});
    expect(screen.getByText("Status changed.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(rowStatus()).toBe("Awaiting client");
  });

  it("offers no Reopen on a withdrawn request, and Raise follow-up nowhere", () => {
    renderReopening(() => Promise.resolve(), { ...seedAsks[0], state: "withdrawn", withdrawReason: "Duplicate" });
    const t = within(openThread());
    expect(t.queryByRole("button", { name: "Reopen" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: `Actions for ${SCAN}` }));
    expect(screen.queryByText("Raise follow-up")).toBeNull();
  });

  it("has no Raise follow-up in a resolved request's row menu", () => {
    renderReopening(() => Promise.resolve());
    fireEvent.click(screen.getByRole("button", { name: `Actions for ${SCAN}` }));
    expect(within(screen.getByRole("menu")).queryByRole("menuitem", { name: "Raise follow-up" })).toBeNull();
  });

  it("names who reopened it on the row", () => {
    const reopened = reopenedFrom(resolved);
    expect(whoActed(reopened)?.label).toBe("Reopened by M. Osei");
    // Sent again later would be odd, but the latest step still wins.
    expect(whoActed({ ...reopened, history: [...reopened.history, { kind: "sent", actorName: "R. Iqbal", actorLogin: "riqbal", at: "2099-01-01T00:00:00.000Z" }] })?.label).toBe("Sent by R. Iqbal");
  });
});

describe("the demo backend's reopen route (requests.md)", () => {
  const reopen = (askId = resolved.id) => demoApi<Ask>(`${ENG}/requests/${askId}/reopen`, { method: "POST" });
  const sentence = async (run: Promise<unknown>) => {
    try {
      await run;
    } catch (error) {
      return { status: (error as ApiError).status, text: (error as ApiError).message };
    }
    throw new Error("expected a refusal");
  };

  it("answers 200 with the request requested, its resolution cleared and a reopened event (resolved stays)", async () => {
    setDemoRequests([resolved], {});
    const answer = await reopen();
    expect(answer.state).toBe("requested");
    expect(answer.resolution).toBeNull();
    expect(answer.requestNumber).toBe(resolved.requestNumber);
    expect(answer.history.map((h) => h.kind)).toEqual([...resolved.history.map((h) => h.kind), "reopened"]);
    expect(answer.history.at(-1)).toMatchObject({ kind: "reopened", actorName: "M. Osei" });
  });

  it("refuses with the server's sentences: already open, not sent yet, withdrawn", async () => {
    setDemoRequests([seedAsks[0], seedAsks[1], { ...seedAsks[0], id: "ASK-W", state: "withdrawn" }], {});
    expect(await sentence(reopen(seedAsks[0].id))).toEqual({ status: 409, text: "Request 1 is already open." });
    expect(await sentence(reopen(seedAsks[1].id))).toEqual({
      status: 409,
      text: "The request for 'kent_gas_sep_2025.pdf' hasn't been sent yet, so there is nothing to reopen.",
    });
    expect(await sentence(reopen("ASK-W"))).toEqual({ status: 409, text: "Request 1 is withdrawn and can't be reopened. Add a new request instead." });
    expect((await sentence(reopen("ASK-NONE"))).status).toBe(404);
  });

  it("works the status out after a reopen: a client reply counts only if written after it", () => {
    setDemoReplies(null); // the seeded client reply (2025-09-16) on ASK-SEED-1
    const status = () => demoTreeRequest("ENG-CASCADE-2025", resolved.id)?.status;
    // Before any reopen the client's reply makes it awaiting review.
    setDemoRequests([seedAsks[0]], {});
    expect(status()).toBe("awaiting_review");
    // Reopened after that reply: awaiting the client.
    const reopened = reopenedFrom(resolved);
    setDemoRequests([reopened], {});
    expect(status()).toBe("awaiting_client");
    // A client reply after the reopen counts again.
    const at = reopened.history.at(-1)!.at;
    setDemoReplies({
      replies: {
        [resolved.id]: [
          { id: "R-LATER", askId: resolved.id, authorUserId: "c", authorName: "Dana", authorKind: "client", body: "Here it is.",
            createdAt: new Date(Date.parse(at) + 1000).toISOString(), editedAt: null, deleted: false, deletedAt: null, files: [] },
        ],
      },
    });
    expect(status()).toBe("awaiting_review");
  });

  it("writes a request_reopened event to the activity log", () => {
    setDemoActivitySources({ evidence: [], values: [], asks: [reopenedFrom(resolved)], findings: [], intents: [], evidenceEvents: [], methodology: [] });
    const event = demoActivity("ENG-CASCADE-2025").find((e) => e.event_type === "request_reopened");
    expect(event).toBeTruthy();
  });
});
