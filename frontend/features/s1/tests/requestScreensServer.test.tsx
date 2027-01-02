/* @vitest-environment jsdom */
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState, type ComponentProps } from "react";

import { AddToRequestsModal, type AddToRequestsTarget } from "../components/AddToRequestsModal";
import { EvidenceRequests } from "../components/EvidenceRequests";
import { EvidenceWorkspace } from "../components/EvidenceWorkspace";
import { ExtractionReview } from "../components/ExtractionReview";
import { engagementConfig } from "../fixtures/engagementConfig";
import { manufacturerEvidence } from "../fixtures/evidence/manufacturerEvidence";
import { manufacturerValues } from "../fixtures/extraction/manufacturerValues";
import { seedAsks } from "../fixtures/requests/seedAsks";
import { requestWords } from "../requests/requestText";
import { coverageRules } from "../fixtures/verification/coverageRules";
import { andThen, problemText, settle } from "../requests/maybePromise";
import { whoActed } from "../requests/whoActed";
import type { Ask } from "../types/requests";
import type { ReviewValue } from "../types/review";
import { demoTreeApi } from "./demoRequestTree";

// These tests cover the coverage checks themselves: run them with coverage shown (constants/features.ts).
vi.mock("../constants/features", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../constants/features")>()),
  SHOW_COVERAGE: true,
}));

/**
 * The request screens wait for the server when a callback answers late, say what went wrong when
 * it fails, and (when the server records the signed-in user) stop asking who raised a request.
 * With plain callbacks nothing changes: see requestScreensFixtureParity.test.tsx.
 */

const NOT_SAVED = "That change wasn't saved";
const SCAN = "scan_0417.pdf"; // seedAsks[0]: requested, request 1
const KENT = "kent_gas_sep_2025.pdf"; // seedAsks[1]: not yet sent

afterEach(() => vi.useRealTimers());

function deferred<T = void>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function renderRequests(props: Partial<ComponentProps<typeof EvidenceRequests>> = {}, asks: Ask[] = seedAsks) {
  const handlers = {
    onSaveAsk: vi.fn(),
    onSend: vi.fn(() => 1),
    onResolve: vi.fn(),
    onWithdraw: vi.fn(),
    onEdit: vi.fn(),
    onReopen: vi.fn(),
  };
  const view = render(
    <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks: asks })).api}
      engagement={engagementConfig}
      asks={asks}
      coverage={{ rules: coverageRules }}
      onOpenSource={vi.fn()}
      {...handlers}
      {...props}
    />
  );
  return { ...handlers, ...view };
}

const rowOf = (label: string) => screen.getByRole("button", { name: `Actions for ${label}` }).closest("tr") as HTMLElement;
const openBox = () => document.querySelector(".s1-req-box") as HTMLElement | null;

/** A second request that is out, so two rows can have a box open one after the other. */
const SECOND = "second_scan.pdf";
const secondRequested: Ask = {
  ...seedAsks[0],
  id: "ASK-SEED-4",
  requestNumber: 2,
  source: { ...seedAsks[0].source, documentId: "DOC-SECOND", itemLabel: SECOND },
};
/** A second request that is not yet sent. */
const OCTOBER = "kent_gas_oct_2025.pdf";
const secondUnsent: Ask = {
  ...seedAsks[1],
  id: "ASK-SEED-3",
  source: { ...seedAsks[1].source, documentId: "DOC-OCT", itemLabel: OCTOBER },
};

/** A row's ⋯ menu item. */
function rowAction(label: string, item: string) {
  fireEvent.click(within(rowOf(label)).getByRole("button", { name: `Actions for ${label}` }));
  fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: item }));
}

/** Opens a request's thread and its "Close request" dialog, and gives the dialog's "Close request" button. */
function openResolve(label = SCAN) {
  fireEvent.click(rowOf(label).querySelector("[data-thread-for]")!);
  fireEvent.click(within(screen.getByRole("region", { name: `Thread: ${label}` })).getByRole("button", { name: "Close request" }));
  return within(screen.getByRole("dialog", { name: "Close request" })).getByRole("button", { name: "Close request" });
}

/** The status in a request's row (found by its thread button: an open thread has its own button with the file's name). */
const ROW_IDS: Record<string, string> = { [SCAN]: "ASK-SEED-1", [SECOND]: "ASK-SEED-4" };
const rowStatus = (label: string) =>
  document.querySelector(`[data-thread-for="${ROW_IDS[label]}"]`)?.closest("tr")?.querySelector(".s1-req-state")?.textContent ?? "";

/** Requests whose asks follow the close, as the app's stores do: `answer` settles the click, and may close the request. */
function renderClosing(answer: (closeIt: () => void) => Promise<void>) {
  function Harness() {
    const [asks, setAsks] = useState<Ask[]>(seedAsks);
    const closeIt = () =>
      setAsks((cur) => cur.map((a) => (a.id === "ASK-SEED-1" ? { ...a, state: "resolved", resolution: { at: "2026-12-02T10:00:00Z", by: "M. Osei" } } : a)));
    return (
      <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks })).api}
        engagement={engagementConfig}
        asks={asks}
        coverage={{ rules: coverageRules }}
        onOpenSource={vi.fn()}
        onSaveAsk={vi.fn()}
        onSend={vi.fn(() => 1)}
        onResolve={() => answer(closeIt)}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onReopen={vi.fn()}
      />
    );
  }
  return render(<Harness />);
}

function openWithdraw(reason: string, label = SCAN) {
  rowAction(label, "Withdraw");
  fireEvent.change(within(openBox()!).getByLabelText("Reason (required)"), { target: { value: reason } });
  return within(openBox()!).getByRole("button", { name: "Withdraw" });
}

function openSend(label = KENT) {
  rowAction(label, "Send to client");
  return screen.getByRole("dialog", { name: "Send requests" });
}

// These render the real app or a whole screen: about 1-2 s alone, but over the 5 s default when the
// full suite runs on a loaded machine. A longer limit for this file only; a hang still fails.
vi.setConfig({ testTimeout: 30_000 });
/** "Edit what is needed" from the row menu, then a new text saved. */
function editText(text: string, label = KENT) {
  rowAction(label, "Edit what is needed");
  const input = screen.getByRole("textbox", { name: "What is needed" });
  fireEvent.change(input, { target: { value: text } });
  fireEvent.click(within(input.parentElement!).getByRole("button", { name: "Save" }));
}

describe("settle, andThen and problemText", () => {
  it("settle runs onDone at once for a plain value", () => {
    const done = vi.fn();
    const failed = vi.fn();
    settle(() => 7, done, failed);
    expect(done).toHaveBeenCalledWith(7);
    expect(failed).not.toHaveBeenCalled();
  });

  it("settle waits for a promise, and sends a rejection or a throw to onError", async () => {
    const done = vi.fn();
    const failed = vi.fn();
    const later = deferred<number>();
    settle(() => later.promise, done, failed);
    expect(done).not.toHaveBeenCalled();
    later.resolve(3);
    await later.promise;
    expect(done).toHaveBeenCalledWith(3);

    const boom = new Error("no");
    const rejected = Promise.reject(boom);
    settle(() => rejected, done, failed);
    await rejected.catch(() => undefined);
    expect(failed).toHaveBeenCalledWith(boom);

    const thrown = new Error("thrown");
    settle(
      () => {
        throw thrown;
      },
      done,
      failed
    );
    expect(failed).toHaveBeenLastCalledWith(thrown);
    expect(done).toHaveBeenCalledTimes(1);
  });

  it("andThen stays synchronous for a plain value and chains a promise", async () => {
    expect(andThen(2, (n) => n + 1)).toBe(3);
    await expect(andThen(Promise.resolve(2), (n) => n + 1)).resolves.toBe(3);
    await expect(andThen(Promise.reject(new Error("x")), (n: number) => n + 1)).rejects.toThrow("x");
  });

  it("problemText gives an error's own sentence, else a plain one", () => {
    expect(problemText(new Error("Request 3 is already withdrawn."))).toBe("Request 3 is already withdrawn.");
    expect(problemText(new Error(""))).toBe("That change wasn't saved. Try again.");
    expect(problemText("boom")).toBe("That change wasn't saved. Try again.");
    expect(problemText(undefined)).toBe("That change wasn't saved. Try again.");
  });
});

describe("fixture timing is unchanged", () => {
  it("resolves at once with plain callbacks: the dialog closes, the pop-up shows with no await and goes by itself, no alert", () => {
    vi.useFakeTimers();
    const view = renderRequests();
    fireEvent.click(openResolve());

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByText("Status changed.")).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(2400));
    expect(screen.queryByText("Status changed.")).toBeNull();
    expect(view.onResolve).toHaveBeenCalledTimes(1);
    expect(view.onResolve).toHaveBeenCalledWith("ASK-SEED-1", { link: null, note: null });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("withdraws, sends and edits at once with plain callbacks", () => {
    const view = renderRequests();
    fireEvent.click(openWithdraw("found on the next bill"));
    expect(document.querySelector(".s1-toast")).toHaveTextContent("Withdrawn");
    expect(openBox()).toBeNull();
    expect(view.onWithdraw).toHaveBeenCalledWith("ASK-SEED-1", "found on the next bill");

    editText("Please re-send the Kent bill.");
    expect(view.onEdit).toHaveBeenCalledWith("ASK-SEED-2", "Please re-send the Kent bill.");

    const panel = openSend();
    fireEvent.click(within(panel).getByRole("button", { name: "Record as sent" }));
    expect(view.onSend).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Recorded as request 1")).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Send requests" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("sending what is not yet sent", () => {
  it("sends every not-yet-sent request in the sub-tab from one button, and one from its row", () => {
    const view = renderRequests({}, [seedAsks[0], seedAsks[1], secondUnsent]);
    fireEvent.click(screen.getByRole("button", { name: "Send (2)" }));
    const panel = screen.getByRole("dialog", { name: "Send requests" });
    expect(panel).toHaveTextContent("Send 2 requests to Dana Whitfield");
    fireEvent.click(within(panel).getByRole("button", { name: "Record as sent" }));
    expect(view.onSend).toHaveBeenCalledWith(expect.arrayContaining(["ASK-SEED-2", "ASK-SEED-3"]), expect.anything());

    view.unmount();
    renderRequests({}, [seedAsks[0], seedAsks[1], secondUnsent]);
    expect(openSend(OCTOBER)).toHaveTextContent("Send 1 request to Dana Whitfield");
  });

  it("says Message copied only when the copy worked", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    const original = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    try {
      renderRequests({}, [seedAsks[0], seedAsks[1]]);
      fireEvent.click(screen.getByRole("button", { name: "Send (1)" }));
      const copy = within(screen.getByRole("dialog", { name: "Send requests" })).getByRole("button", { name: "Copy message" });
      await act(async () => fireEvent.click(copy));
      expect(writeText).toHaveBeenCalledTimes(1);
      expect(screen.getByText("Message copied")).toBeInTheDocument();

      cleanup();
      writeText.mockImplementation(() => Promise.reject(new Error("denied")));
      renderRequests({}, [seedAsks[0], seedAsks[1]]);
      fireEvent.click(screen.getByRole("button", { name: "Send (1)" }));
      await act(async () => fireEvent.click(within(screen.getByRole("dialog", { name: "Send requests" })).getByRole("button", { name: "Copy message" })));
      expect(writeText).toHaveBeenCalledTimes(2);
      expect(screen.queryByText("Message copied")).toBeNull();
    } finally {
      if (original) Object.defineProperty(navigator, "clipboard", original);
      else delete (navigator as { clipboard?: unknown }).clipboard;
    }
  });

  it("sends only the ticked not-yet-sent requests together, and every one again once none is ticked", () => {
    const third: Ask = { ...secondUnsent, id: "ASK-SEED-5", source: { ...secondUnsent.source, itemLabel: "third_unsent.pdf" } };
    const view = renderRequests({}, [seedAsks[0], seedAsks[1], secondUnsent, third]);
    // Only a request not yet sent can be ticked.
    expect(screen.queryByRole("checkbox", { name: `Select ${SCAN}` })).toBeNull();
    fireEvent.click(screen.getByRole("checkbox", { name: `Select ${KENT}` }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select third_unsent.pdf" }));
    fireEvent.click(screen.getByRole("button", { name: "Send (2)" }));
    const panel = screen.getByRole("dialog", { name: "Send requests" });
    expect(panel).toHaveTextContent("Send 2 requests to Dana Whitfield");
    fireEvent.click(within(panel).getByRole("button", { name: "Record as sent" }));
    expect(view.onSend).toHaveBeenCalledTimes(1);
    expect(view.onSend).toHaveBeenCalledWith(expect.arrayContaining(["ASK-SEED-2", "ASK-SEED-5"]), expect.anything());
    expect(view.onSend).not.toHaveBeenCalledWith(expect.arrayContaining(["ASK-SEED-3"]), expect.anything());

    fireEvent.click(screen.getByRole("checkbox", { name: `Select ${KENT}` }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select third_unsent.pdf" }));
    expect(screen.getByRole("button", { name: "Send (3)" })).toBeEnabled();
  });
});

describe("the Add to requests window: who raised it", () => {
  const target: AddToRequestsTarget = {
    origin: "workspace_document",
    documentId: "DOC-PARTIAL",
    itemLabel: KENT,
    facilityName: "Kent Cannery",
    period: "Sep 2025",
    headerLine: "header",
    defaultType: "clarify",
    prefill: "Please confirm.",
  };

  it("asks who raised it without the prop, and uses the person picked", () => {
    const onAdd = vi.fn();
    render(<AddToRequestsModal target={target} engagement={engagementConfig} onCancel={vi.fn()} onAdd={onAdd} />);
    fireEvent.change(screen.getByLabelText("Raised by"), { target: { value: "riqbal" } });
    fireEvent.click(screen.getByRole("button", { name: "Add to requests" }));
    expect(onAdd).toHaveBeenCalledWith(expect.objectContaining({ raisedByName: "R. Iqbal", raisedByLogin: "riqbal" }));
  });

  it("does not ask with serverRecordsActor, and sends the signed-in person", () => {
    const onAdd = vi.fn();
    render(<AddToRequestsModal target={target} engagement={engagementConfig} onCancel={vi.fn()} onAdd={onAdd} serverRecordsActor />);
    expect(screen.queryByText("Raised by")).toBeNull();
    // The type is filled without being shown.
    expect(screen.queryByText("Request type")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add to requests" }));
    expect(onAdd).toHaveBeenCalledWith(expect.objectContaining({ raisedByName: "M. Osei", raisedByLogin: "mosei" }));
  });

  it("uses the signed-in name when the engagement has one and no team", () => {
    const onAdd = vi.fn();
    const alone = { ...engagementConfig, engagementTeam: [], signedInLogin: "cng", signedInName: "Claire Ng" };
    render(<AddToRequestsModal target={target} engagement={alone} onCancel={vi.fn()} onAdd={onAdd} serverRecordsActor />);
    fireEvent.click(screen.getByRole("button", { name: "Add to requests" }));
    expect(onAdd).toHaveBeenCalledWith(expect.objectContaining({ raisedByName: "Claire Ng", raisedByLogin: "cng" }));
  });

  it("cannot be closed while the save is on its way, and can again once it has failed", async () => {
    const saving = deferred<unknown>();
    const onCancel = vi.fn();
    render(<AddToRequestsModal target={target} engagement={engagementConfig} onCancel={onCancel} onAdd={() => saving.promise} />);
    fireEvent.click(screen.getByRole("button", { name: "Add to requests" }));

    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    fireEvent.pointerDown(document.body);
    expect(onCancel).not.toHaveBeenCalled();

    await act(async () => saving.reject(new Error("Nope.")));
    expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    fireEvent.pointerDown(document.body);
    expect(onCancel).toHaveBeenCalledTimes(3);
  });

  it("opens at its button with the screen not dimmed, says what it is about, and gives the button back its focus", () => {
    const onAdd = vi.fn();
    const button = document.body.appendChild(document.createElement("button"));
    function Harness() {
      const [open, setOpen] = useState(true);
      return open ? (
        <AddToRequestsModal target={{ ...target, about: `${KENT} · Natural gas`, prefill: `${KENT}: ` }} anchor={button} engagement={engagementConfig} onCancel={() => setOpen(false)} onAdd={onAdd} serverRecordsActor />
      ) : null;
    }
    render(<Harness />);
    const window_ = screen.getByRole("dialog", { name: "Add to requests" });
    expect(window_).not.toHaveAttribute("aria-modal");
    expect(window_).toHaveTextContent("Saves a draft in Requests. Nothing is sent to the client yet");
    expect(window_).toHaveTextContent(`About${KENT} · Natural gas`);
    for (const gone of ["Item", "Facility", "Period", "Request type"]) expect(within(window_).queryByText(gone)).toBeNull();
    const need = within(window_).getByLabelText("What is needed");
    expect(need).toHaveValue(`${KENT}: `);
    expect(need).toBeRequired();
    expect(need).toHaveFocus();
    fireEvent.keyDown(need, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(button).toHaveFocus();
    button.remove();
  });

  it("waits for the save: the button is off while it is pending, and the window stays after a failure", async () => {
    const saving = deferred<unknown>();
    const onAdd = vi.fn(() => saving.promise);
    render(<AddToRequestsModal target={target} engagement={engagementConfig} onCancel={vi.fn()} onAdd={onAdd} serverRecordsActor />);
    fireEvent.change(screen.getByLabelText("What is needed"), { target: { value: "Send the September bill." } });
    const add = screen.getByRole("button", { name: "Add to requests" });
    fireEvent.click(add);
    expect(add).toBeDisabled();
    fireEvent.submit(add.closest("form")!);
    expect(onAdd).toHaveBeenCalledTimes(1);

    await act(async () => saving.reject(new Error("This engagement is archived, so its requests can't change.")));
    expect(screen.getByRole("alert")).toHaveTextContent("This engagement is archived, so its requests can't change.");
    expect(screen.getByLabelText("What is needed")).toHaveValue("Send the September bill.");
    expect(add).toBeEnabled();

    fireEvent.change(screen.getByLabelText("What is needed"), { target: { value: "  " } });
    expect(add).toBeDisabled();
  });
});

describe("Coverage & requests waits for the server", () => {
  it("closes from the dialog: Closed at once in the row and the thread, then the pop-up once the server agrees", async () => {
    const saving = deferred();
    const answer = vi.fn((closeIt: () => void) => saving.promise.then(closeIt));
    renderClosing(answer);
    expect(rowStatus(SCAN)).toContain("Response received");
    fireEvent.click(openResolve());

    // The dialog is gone, one call, and the status reads Closed before the answer; the Close button is gone, so it can't send twice.
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(answer).toHaveBeenCalledTimes(1);
    expect(rowStatus(SCAN)).toContain("Closed");
    const thread = screen.getByRole("region", { name: `Thread: ${SCAN}` });
    expect(thread).toHaveTextContent("Closed");
    expect(within(thread).queryByRole("button", { name: "Close request" })).toBeNull();
    expect(screen.queryByText("Status changed.")).toBeNull();

    await act(async () => saving.resolve());
    expect(screen.getByText("Status changed.").closest("[aria-live=polite]")).toBeInTheDocument();
    expect(rowStatus(SCAN)).toContain("Closed");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("puts the status back and says why when a close is refused, with no pop-up", async () => {
    const saving = deferred();
    renderClosing(() => saving.promise);
    fireEvent.click(openResolve());
    expect(rowStatus(SCAN)).toContain("Closed");

    await act(async () => saving.reject(new Error("Try again in a moment.")));
    expect(screen.getByRole("alert")).toHaveTextContent("Try again in a moment.");
    expect(rowStatus(SCAN)).toContain("Response received");
    expect(within(screen.getByRole("region", { name: `Thread: ${SCAN}` })).getByRole("button", { name: "Close request" })).toBeEnabled();
    expect(screen.queryByText("Status changed.")).toBeNull();
  });

  it("counts already closed (409) as done: Closed, the pop-up, no alert", async () => {
    const saving = deferred();
    // The store reads the requests again on a 409 (backendRequestsStore), so the request comes back closed.
    renderClosing((closeIt) =>
      saving.promise.then(() => {
        closeIt();
        throw Object.assign(new Error('"scan_0417.pdf" can\'t be closed: it is already closed.'), { status: 409 });
      })
    );
    fireEvent.click(openResolve());

    await act(async () => saving.resolve());
    expect(rowStatus(SCAN)).toContain("Closed");
    expect(screen.getByText("Status changed.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says why a withdraw failed, keeps the box open, and lets the person try again", async () => {
    const saving = deferred();
    const onWithdraw = vi.fn(() => saving.promise);
    renderRequests({ onWithdraw });
    const confirm = openWithdraw("sent in error");
    fireEvent.click(confirm);
    expect(confirm).toBeDisabled();

    await act(async () => saving.reject(new Error("Request 3 is already withdrawn.")));

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(NOT_SAVED);
    expect(alert).toHaveTextContent("Request 3 is already withdrawn.");
    expect(openBox()).not.toBeNull();
    expect(confirm).toBeEnabled();
    expect(document.querySelector(".s1-toast")).toBeNull();

    onWithdraw.mockResolvedValueOnce(undefined);
    fireEvent.click(confirm);
    // Starting the change again clears the message.
    expect(screen.queryByRole("alert")).toBeNull();
    await waitFor(() => expect(openBox()).toBeNull());
    expect(document.querySelector(".s1-toast")).toHaveTextContent("Withdrawn");
  });

  it("does not close another request when an earlier close answers late", async () => {
    const first = deferred();
    const onResolve = vi.fn(() => first.promise);
    renderRequests({ onResolve }, [seedAsks[0], secondRequested]);
    fireEvent.click(openResolve(SCAN));
    expect(onResolve).toHaveBeenCalledTimes(1);

    // The person moves on to the other request while the first is on its way.
    fireEvent.click(rowOf(SECOND).querySelector("[data-thread-for]")!);
    const second = within(screen.getByRole("region", { name: `Thread: ${SECOND}` })).getByRole("button", { name: "Close request" });
    expect(rowStatus(SECOND)).toContain("Sent");

    await act(async () => first.resolve());
    // The first close's answer leaves the second request open, its Close request still there.
    expect(screen.getByRole("region", { name: `Thread: ${SECOND}` })).toBeInTheDocument();
    expect(second).toBeEnabled();
    expect(rowStatus(SECOND)).toContain("Sent");
    expect(screen.getByText("Status changed.")).toBeInTheDocument();
    expect(onResolve).toHaveBeenCalledTimes(1);
  });

  it("does not close the withdraw box of another request when an earlier withdraw answers late", async () => {
    const first = deferred();
    const onWithdraw = vi.fn(() => first.promise);
    renderRequests({ onWithdraw }, [seedAsks[0], secondRequested]);
    fireEvent.click(openWithdraw("sent in error", SCAN));
    expect(onWithdraw).toHaveBeenCalledTimes(1);

    openWithdraw("also sent in error", SECOND);
    expect(openBox()).not.toBeNull();

    await act(async () => first.resolve());
    expect(openBox()).not.toBeNull();
    expect(within(openBox()!).getByLabelText("Reason (required)")).toHaveValue("also sent in error");
    expect(document.querySelector(".s1-toast")).toHaveTextContent("Withdrawn");
  });

  it("keeps the saved text and says why when an edit fails", async () => {
    const saving = deferred();
    const onEdit = vi.fn(() => saving.promise);
    renderRequests({ onEdit });
    const original = seedAsks[1].whatIsNeeded;
    editText("Something else entirely.");
    expect(onEdit).toHaveBeenCalledWith("ASK-SEED-2", "Something else entirely.");

    await act(async () => saving.reject(new Error("Request 3 was already sent, so its text can't change.")));
    expect(screen.getByText(requestWords(original, [seedAsks[1].source.itemLabel]))).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Request 3 was already sent, so its text can't change.");
  });

  it("does not save an edit that changed nothing", () => {
    const view = renderRequests();
    editText(seedAsks[1].whatIsNeeded);
    expect(view.onEdit).not.toHaveBeenCalled();
  });

  it("keeps the send panel open with the reason when marking sent fails, and sends on a second try", async () => {
    const sending = deferred<number>();
    const onSend = vi.fn(() => sending.promise);
    renderRequests({ onSend });
    const panel = openSend();
    const markSent = within(panel).getByRole("button", { name: "Record as sent" });
    fireEvent.click(markSent);
    expect(markSent).toBeDisabled();

    await act(async () => sending.reject(new Error("Request 3 was already sent.")));

    expect(screen.getByRole("dialog", { name: "Send requests" })).toBe(panel);
    expect(within(panel).getByRole("alert")).toHaveTextContent("Request 3 was already sent.");
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(markSent).toBeEnabled();
    expect(screen.queryByText(/^Recorded as request/)).toBeNull();

    onSend.mockResolvedValueOnce(4);
    fireEvent.click(markSent);
    expect(within(panel).queryByRole("alert")).toBeNull();
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Send requests" })).toBeNull());
    expect(screen.getByText("Recorded as request 4")).toBeInTheDocument();
  });

  it("does not close a send window opened since when an earlier send answers late", async () => {
    const sending = deferred<number>();
    const onSend = vi.fn(() => sending.promise);
    renderRequests({ onSend }, [seedAsks[0], seedAsks[1], secondUnsent]);
    const first = openSend(KENT);
    fireEvent.click(within(first).getByRole("button", { name: "Record as sent" }));
    expect(onSend).toHaveBeenCalledTimes(1);

    // Close that window and open one for the other request.
    fireEvent.click(first.parentElement!);
    openSend(OCTOBER);

    await act(async () => sending.resolve(7));
    expect(screen.getByRole("dialog", { name: "Send requests" })).toBeInTheDocument();
    // The first send did go through, and the toast says which request it became.
    expect(screen.getByText("Recorded as request 7")).toBeInTheDocument();
  });

  it("does not carry a send failure into the next time the panel opens", async () => {
    renderRequests({ onSend: vi.fn(() => Promise.reject(new Error("Nope."))) });
    const panel = openSend();
    fireEvent.click(within(panel).getByRole("button", { name: "Record as sent" }));
    await waitFor(() => expect(within(panel).getByRole("alert")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("dialog", { name: "Send requests" }).parentElement!);
    expect(screen.queryByRole("dialog", { name: "Send requests" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Send (1)" }));
    expect(within(screen.getByRole("dialog", { name: "Send requests" })).queryByRole("alert")).toBeNull();
  });

  describe("adding a request from a check that is missing its inputs", () => {
    const addFromCheck = () => {
      fireEvent.click(screen.getAllByRole("button", { name: /^Request$/ })[0]);
      return screen.getByRole("dialog", { name: "Add to requests" });
    };

    it("closes the window and says so only once the server has saved it", async () => {
      const saving = deferred();
      const onSaveAsk = vi.fn(() => saving.promise);
      renderRequests({ onSaveAsk }, []);
      const modal = addFromCheck();
      fireEvent.click(within(modal).getByRole("button", { name: "Add to requests" }));
      expect(onSaveAsk).toHaveBeenCalledTimes(1);
      expect(screen.getByRole("dialog", { name: "Add to requests" })).toBe(modal);
      expect(screen.queryByText("Added to requests")).toBeNull();

      await act(async () => saving.resolve());
      expect(screen.queryByRole("dialog", { name: "Add to requests" })).toBeNull();
      expect(screen.getByText("Added to requests")).toBeInTheDocument();
    });

    it("stays open, and is not submitted twice, when it is closed while the save is on its way", async () => {
      const saving = deferred();
      const onSaveAsk = vi.fn(() => saving.promise);
      renderRequests({ onSaveAsk }, []);
      const modal = addFromCheck();
      fireEvent.click(within(modal).getByRole("button", { name: "Add to requests" }));

      fireEvent.click(within(modal).getByRole("button", { name: "Cancel" }));
      fireEvent.keyDown(window, { key: "Escape" });
      fireEvent.click(modal.parentElement!);
      expect(screen.getByRole("dialog", { name: "Add to requests" })).toBe(modal);
      fireEvent.submit(within(modal).getByRole("button", { name: "Add to requests" }).closest("form")!);
      expect(onSaveAsk).toHaveBeenCalledTimes(1);

      await act(async () => saving.resolve());
      expect(screen.queryByRole("dialog", { name: "Add to requests" })).toBeNull();
      expect(screen.getByText("Added to requests")).toBeInTheDocument();
    });

    it("does not close, or toast over, a window opened since an earlier save was started", async () => {
      const saving = deferred();
      const onSaveAsk = vi.fn(() => saving.promise);
      renderRequests({ onSaveAsk }, []);
      const modal = addFromCheck();
      fireEvent.click(within(modal).getByRole("button", { name: "Add to requests" }));

      // The window cannot be closed by hand now, so the next check is asked for from behind it.
      fireEvent.click(screen.getAllByRole("button", { name: /^Request$/ })[1]);
      fireEvent.change(within(modal).getByLabelText("What is needed"), { target: { value: "Typed for the second check." } });

      await act(async () => saving.resolve());
      expect(screen.getByRole("dialog", { name: "Add to requests" })).toBeInTheDocument();
      expect(within(modal).getByLabelText("What is needed")).toHaveValue("Typed for the second check.");
      expect(screen.queryByText("Added to requests")).toBeNull();
      expect(onSaveAsk).toHaveBeenCalledTimes(1);
    });

    it("stays open with the message and the typed text when the save fails", async () => {
      renderRequests({ onSaveAsk: vi.fn(() => Promise.reject(new Error("This request was already added. The list now shows it."))) }, []);
      const modal = addFromCheck();
      fireEvent.change(within(modal).getByLabelText("What is needed"), { target: { value: "Our own words." } });
      fireEvent.click(within(modal).getByRole("button", { name: "Add to requests" }));

      expect(await within(modal).findByRole("alert")).toHaveTextContent("This request was already added. The list now shows it.");
      expect(screen.getByRole("dialog", { name: "Add to requests" })).toBe(modal);
      expect(within(modal).getByLabelText("What is needed")).toHaveValue("Our own words.");
      expect(within(modal).getByRole("button", { name: "Add to requests" })).toBeEnabled();
      expect(screen.queryByText("Added to requests")).toBeNull();
    });

    it("does not ask who raised it with serverRecordsActor", () => {
      renderRequests({ serverRecordsActor: true }, []);
      expect(within(addFromCheck()).queryByText("Raised by")).toBeNull();
    });
  });
});

describe("Coverage & requests: who acted", () => {
  const resolvedBy = (at: string): Ask => ({
    ...seedAsks[0],
    state: "resolved",
    resolution: { at, by: "Claire Ng" },
    history: [...seedAsks[0].history, { kind: "resolved", actorName: "Claire Ng", actorLogin: "cng", at }],
  });
  const note = () => rowOf(SCAN).querySelector(".s1-req-last__by") as HTMLElement | null;

  it("says who took the latest step and when, with serverRecordsActor", () => {
    renderRequests({ serverRecordsActor: true }, [resolvedBy("2026-10-28T16:04:00.000Z")]);
    // The step's time is the date above it, so it is not said again.
    expect(note()?.textContent).toMatch(/^Resolved by Claire Ng/);
    // Said once, under Last activity: the Status column holds the chip alone.
    expect(rowOf(SCAN).querySelector(".s1-req-state__note")).toBeNull();
  });

  it("says nothing of the kind without it", () => {
    renderRequests({}, [resolvedBy("2026-10-28T16:04:00.000Z")]);
    expect(note()?.textContent).toMatch(/^Raised by /);
    expect(screen.queryByText(/Resolved by/)).toBeNull();
  });

  it("puts the line before the link the request was answered by", () => {
    const ask = resolvedBy("2026-10-28T16:04:00.000Z");
    renderRequests({ serverRecordsActor: true }, [{ ...ask, resolution: { at: ask.resolution!.at, by: "Claire Ng", link: "the re-sent file" } }]);
    const notes = Array.from(rowOf(SCAN).querySelectorAll(".s1-req-state__note")).map((n) => n.textContent ?? "");
    expect(notes).toEqual(["answered by the re-sent file"]);
    expect(note()?.textContent).toMatch(/^Resolved by Claire Ng/);
  });

  it("shows the year only when it is not this year", () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 9, 28, 12, 0));

    const thisYear = renderRequests({ serverRecordsActor: true }, [resolvedBy(new Date(2026, 9, 28, 10, 4).toISOString())]);
    expect(note()?.textContent).toMatch(/^Resolved by Claire Ng/);
    const date = () => rowOf(SCAN).querySelector(".s1-reqtree-c-last > span:first-child")?.textContent ?? "";
    expect(date()).not.toContain("2026");
    thisYear.unmount();

    renderRequests({ serverRecordsActor: true }, [resolvedBy(new Date(2025, 11, 30, 10, 4).toISOString())]);
    expect(date()).toContain("2025");
  });

  it("says who raised a request that is not yet sent, and who sent one that is out", () => {
    renderRequests({ serverRecordsActor: true });
    expect(rowOf(KENT).querySelector(".s1-req-last__by")?.textContent).toMatch(/^Raised by M\. Osei/);
    expect(rowOf(SCAN).querySelector(".s1-req-last__by")?.textContent).toMatch(/^Sent by M\. Osei/);
  });
});

describe("whoActed", () => {
  const base = seedAsks[1];

  it("names who raised a request that is not yet sent", () => {
    expect(whoActed(base)).toEqual({ label: "Raised by M. Osei", at: "2025-09-15T09:40:00Z" });
  });

  it("names who sent a request that is out, from its sent event", () => {
    expect(whoActed(seedAsks[0])).toEqual({ label: "Sent by M. Osei", at: "2025-09-14T17:02:00Z" });
  });

  it("takes the last event of the step when there are several", () => {
    const ask: Ask = {
      ...base,
      state: "withdrawn",
      history: [
        ...base.history,
        { kind: "withdrawn", actorName: "A. First", actorLogin: "a", at: "2026-01-01T00:00:00Z" },
        { kind: "edited", actorName: "B. Other", actorLogin: "b", at: "2026-01-02T00:00:00Z" },
        { kind: "withdrawn", actorName: "C. Last", actorLogin: "c", at: "2026-01-03T00:00:00Z" },
      ],
    };
    expect(whoActed(ask)).toEqual({ label: "Withdrawn by C. Last", at: "2026-01-03T00:00:00Z" });
  });

  it("falls back to the resolution for a resolved request with no resolved event", () => {
    const ask: Ask = {
      ...seedAsks[0],
      state: "resolved",
      resolution: { at: "2025-10-01T08:00:00Z", by: "M. Osei" },
    };
    expect(whoActed(ask)).toEqual({ label: "Resolved by M. Osei", at: "2025-10-01T08:00:00Z" });
  });

  it("falls back to who raised it for a request with no raised event", () => {
    expect(whoActed({ ...base, history: [] })).toEqual({ label: "Raised by M. Osei", at: "2025-09-15T09:40:00Z" });
  });

  it("is null when the record names no one", () => {
    expect(whoActed({ ...seedAsks[0], history: [] })).toBeNull();
    expect(whoActed({ ...seedAsks[0], state: "withdrawn", history: [] })).toBeNull();
    expect(whoActed({ ...seedAsks[0], state: "resolved", history: [], resolution: null })).toBeNull();
    expect(whoActed({ ...base, raisedByName: "", history: [] })).toBeNull();
  });

  it("has no time when the record has none", () => {
    const ask: Ask = { ...seedAsks[0], state: "resolved", history: [], resolution: { at: "", by: "M. Osei" } };
    expect(whoActed(ask)).toEqual({ label: "Resolved by M. Osei", at: null });
  });
});

describe("Evidence waits for the server", () => {
  const bill = manufacturerEvidence.find((e) => e.detectedType === "Electricity bill" && e.disposition === "active")!;
  const answered: Ask = {
    ...seedAsks[0],
    id: "ASK-EVIDENCE",
    requestNumber: 4,
    source: { ...seedAsks[0].source, documentId: bill.documentId, itemLabel: bill.filename },
  };

  function renderEvidence(props: Partial<ComponentProps<typeof EvidenceWorkspace>> = {}, asks: Ask[] = []) {
    render(
      <EvidenceWorkspace
        engagement={engagementConfig}
        evidence={manufacturerEvidence}
        asks={asks}
        onSaveAsk={vi.fn()}
        onEvidenceChange={vi.fn()}
        onOpenExtraction={vi.fn()}
        {...props}
      />
    );
    fireEvent.click(screen.getAllByRole("button", { expanded: false }).find((b) => b.getAttribute("aria-label")?.startsWith("Expand Electricity bill"))!);
  }

  const otherBill = manufacturerEvidence.find((e) => e.detectedType === "Electricity bill" && e.disposition === "active" && e !== bill)!;

  const menuAction = (name: string, filename = bill.filename) => {
    // Add to request is a button on the row; everything else is in its menu.
    if (name === "Add to requests") return fireEvent.click(screen.getByRole("button", { name: `Add to request for ${filename}` }));
    fireEvent.click(screen.getByRole("button", { name: `Actions for ${filename}` }));
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name }));
  };

  it("says why a request could not be resolved, and does not toast that it was", async () => {
    const onAuditIntent = vi.fn();
    const onResolveAsk = vi.fn(() => Promise.reject(new Error("Request 4 is already resolved.")));
    renderEvidence({ onResolveAsk, onAuditIntent }, [answered]);
    menuAction("Answers request");

    expect(onResolveAsk).toHaveBeenCalledWith("ASK-EVIDENCE");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(NOT_SAVED);
    expect(alert).toHaveTextContent("Request 4 is already resolved.");
    expect(screen.queryByText("Status changed.")).toBeNull();
    expect(onAuditIntent).not.toHaveBeenCalled();
  });

  it("toasts and records the resolve once the server has answered", async () => {
    const saving = deferred();
    const onAuditIntent = vi.fn();
    renderEvidence({ onResolveAsk: vi.fn(() => saving.promise), onAuditIntent }, [answered]);
    menuAction("Answers request");
    expect(screen.queryByText("Status changed.")).toBeNull();
    expect(onAuditIntent).not.toHaveBeenCalled();

    await act(async () => saving.resolve());
    expect(screen.getByText("Status changed.")).toBeInTheDocument();
    expect(onAuditIntent).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("toasts at once when the callback answers at once", () => {
    const onResolveAsk = vi.fn();
    renderEvidence({ onResolveAsk }, [answered]);
    menuAction("Answers request");
    expect(screen.getByText("Status changed.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("clears an earlier failure when the next try starts", async () => {
    const onResolveAsk = vi.fn().mockRejectedValueOnce(new Error("Try later.")).mockResolvedValueOnce(undefined);
    renderEvidence({ onResolveAsk }, [answered]);
    menuAction("Answers request");
    expect(await screen.findByRole("alert")).toHaveTextContent("Try later.");
    menuAction("Answers request");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(await screen.findByText("Status changed.")).toBeInTheDocument();
  });

  it("keeps the Add to requests window open with the message when the save fails", async () => {
    renderEvidence({ onSaveAsk: vi.fn(() => Promise.reject(new Error("Your role can view requests but not change them."))) });
    menuAction("Add to requests");
    const modal = screen.getByRole("dialog", { name: "Add to requests" });
    fireEvent.change(within(modal).getByLabelText("What is needed"), { target: { value: "Please send the March bill." } });
    fireEvent.click(within(modal).getByRole("button", { name: "Add to requests" }));

    expect(await within(modal).findByRole("alert")).toHaveTextContent("Your role can view requests but not change them.");
    expect(screen.getByRole("dialog", { name: "Add to requests" })).toBe(modal);
    expect(screen.queryByText("Added to requests")).toBeNull();
  });

  it("cannot close the Add to requests window while the save is on its way", async () => {
    const saving = deferred();
    const onSaveAsk = vi.fn(() => saving.promise);
    renderEvidence({ onSaveAsk });
    menuAction("Add to requests");
    const modal = screen.getByRole("dialog", { name: "Add to requests" });
    fireEvent.change(within(modal).getByLabelText("What is needed"), { target: { value: "Please send the March bill." } });
    fireEvent.click(within(modal).getByRole("button", { name: "Add to requests" }));

    fireEvent.click(within(modal).getByRole("button", { name: "Cancel" }));
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.click(modal.parentElement!);
    expect(screen.getByRole("dialog", { name: "Add to requests" })).toBe(modal);
    await act(async () => saving.resolve());
    expect(screen.queryByRole("dialog", { name: "Add to requests" })).toBeNull();
  });

  it("does not close, or toast over, a window opened since an earlier save was started", async () => {
    const saving = deferred();
    renderEvidence({ onSaveAsk: vi.fn(() => saving.promise) });
    menuAction("Add to requests");
    const modal = screen.getByRole("dialog", { name: "Add to requests" });
    fireEvent.change(within(modal).getByLabelText("What is needed"), { target: { value: "Please send the March bill." } });
    fireEvent.click(within(modal).getByRole("button", { name: "Add to requests" }));

    // The window cannot be closed by hand now, so the next file's is asked for from behind it.
    menuAction("Add to requests", otherBill.filename);
    fireEvent.change(within(modal).getByLabelText("What is needed"), { target: { value: "Typed for the second file." } });

    await act(async () => saving.resolve());
    expect(screen.getByRole("dialog", { name: "Add to requests" })).toBeInTheDocument();
    expect(within(modal).getByLabelText("What is needed")).toHaveValue("Typed for the second file.");
    expect(screen.queryByText("Added to requests")).toBeNull();
  });

  it("closes the Add to requests window and toasts once the server has saved it, without asking who raised it", async () => {
    const saving = deferred();
    const onSaveAsk = vi.fn(() => saving.promise);
    renderEvidence({ onSaveAsk, serverRecordsActor: true });
    menuAction("Add to requests");
    const modal = screen.getByRole("dialog", { name: "Add to requests" });
    expect(within(modal).queryByText("Raised by")).toBeNull();
    fireEvent.change(within(modal).getByLabelText("What is needed"), { target: { value: "Please send the March bill." } });
    fireEvent.click(within(modal).getByRole("button", { name: "Add to requests" }));
    expect(screen.getByRole("dialog", { name: "Add to requests" })).toBe(modal);

    await act(async () => saving.resolve());
    expect(screen.queryByRole("dialog", { name: "Add to requests" })).toBeNull();
    expect(screen.getByText("Added to requests")).toBeInTheDocument();
  });
});

describe("Extraction review waits for the server", () => {
  const DOC = "DOC-modesto-elec-nov";
  const raised = (over: Partial<Ask> = {}): Ask => ({
    ...seedAsks[1],
    id: "ASK-SERVER-1",
    source: { origin: "review_value", documentId: DOC, fieldKey: null, itemLabel: "Electricity bill", facilityName: null, period: null },
    ...over,
  });

  function renderReview(onSaveAsk: ComponentProps<typeof ExtractionReview>["onSaveAsk"], serverRecordsActor = false, documentId = DOC) {
    const live: { values: ReviewValue[] } = { values: manufacturerValues };
    function Harness() {
      const [values, setValues] = useState(manufacturerValues);
      live.values = values;
      return (
        <ExtractionReview
          engagement={engagementConfig}
          values={values}
          onValuesChange={setValues}
          initialDocumentId={documentId}
          onSaveAsk={onSaveAsk}
          serverRecordsActor={serverRecordsActor}
          reviewerName="Thanishque"
        />
      );
    }
    const { container } = render(<Harness />);
    const card = () => container.querySelector<HTMLElement>(".s1-xr-card.is-sel")!;
    return {
      live,
      chip: () => card().querySelector(".s1-xr-badge")?.textContent,
      lines: () => Array.from(card().querySelectorAll(".s1-xr-rec__act")).map((n) => n.textContent),
      states: () => live.values.filter((v) => v.documentId === documentId).map((v) => v.reviewState),
      stateOf: (valueId: string) => live.values.find((v) => v.id === valueId)!.reviewState,
      cards: () => Array.from(container.querySelectorAll<HTMLElement>(".s1-xr-card")),
      selected: card,
      openWindow: () => {
        fireEvent.click(within(card()).getByRole("button", { name: "Request" }));
        return screen.getByRole("dialog", { name: "Add to requests" });
      },
    };
  }

  it("leaves the card alone, and the window open with the reason, when the save fails", async () => {
    const view = renderReview(() => Promise.reject(new Error("This engagement is archived, so its requests can't change.")));
    const before = view.states();
    expect(before.every((s) => s === "to_review")).toBe(true);
    const chipBefore = view.chip();

    const modal = view.openWindow();
    fireEvent.click(within(modal).getByRole("button", { name: "Add to requests" }));

    expect(await within(modal).findByRole("alert")).toHaveTextContent("This engagement is archived, so its requests can't change.");
    expect(screen.getByRole("dialog", { name: "Add to requests" })).toBe(modal);
    expect(view.chip()).toBe(chipBefore);
    expect(view.states()).toEqual(before);
    expect(screen.queryByText("Added to requests")).toBeNull();
  });

  it("turns the values requested only after the save has gone through", async () => {
    const saving = deferred<Ask>();
    const view = renderReview(() => saving.promise);
    const modal = view.openWindow();
    fireEvent.click(within(modal).getByRole("button", { name: "Add to requests" }));
    expect(view.states().every((s) => s === "to_review")).toBe(true);
    expect(screen.getByRole("dialog", { name: "Add to requests" })).toBe(modal);

    await act(async () => saving.resolve(raised()));
    expect(view.states().every((s) => s === "requested")).toBe(true);
    expect(screen.queryByRole("dialog", { name: "Add to requests" })).toBeNull();
    expect(screen.getByText("Added to requests")).toBeInTheDocument();
  });

  it("cannot close the window while the save is on its way", async () => {
    const saving = deferred<Ask>();
    const view = renderReview(() => saving.promise);
    const modal = view.openWindow();
    fireEvent.click(within(modal).getByRole("button", { name: "Add to requests" }));

    fireEvent.click(within(modal).getByRole("button", { name: "Cancel" }));
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.click(modal.parentElement!);
    expect(screen.getByRole("dialog", { name: "Add to requests" })).toBe(modal);

    await act(async () => saving.resolve(raised()));
    expect(screen.queryByRole("dialog", { name: "Add to requests" })).toBeNull();
  });

  it("marks the first card requested but leaves a window opened since alone, when its save answers late", async () => {
    const GAS = "DOC-PARTIAL";
    const saving = deferred<Ask>();
    const view = renderReview(() => saving.promise, false, GAS);
    const firstId = view.selected().dataset.valueId!;
    const modal = view.openWindow();
    fireEvent.click(within(modal).getByRole("button", { name: "Add to requests" }));

    // The window cannot be closed by hand now, so another card's is asked for from behind it.
    const other = view.cards().find((card) => card.dataset.valueId !== firstId && card.classList.contains("s1-xr-card--to_review") && !card.classList.contains("s1-xr-card--withdrawn"))!;
    const otherId = other.dataset.valueId!;
    fireEvent.click(other);
    fireEvent.click(within(view.selected()).getByRole("button", { name: "Request" }));
    fireEvent.change(within(modal).getByLabelText("What is needed"), { target: { value: "Typed for the other card." } });

    await act(async () => saving.resolve(raised({ source: { ...raised().source, documentId: GAS, fieldKey: firstId } })));
    expect(view.stateOf(firstId)).toBe("requested");
    expect(view.stateOf(otherId)).toBe("to_review");
    expect(screen.getByRole("dialog", { name: "Add to requests" })).toBeInTheDocument();
    expect(within(modal).getByLabelText("What is needed")).toHaveValue("Typed for the other card.");
    expect(screen.queryByText("Added to requests")).toBeNull();
  });

  it("names the person and the time the server recorded, with serverRecordsActor", async () => {
    const ask = raised({ raisedByName: "Claire Ng", raisedAt: "2026-10-28T16:04:00.000Z" });
    const view = renderReview(() => Promise.resolve(ask), true);
    const modal = view.openWindow();
    expect(within(modal).queryByText("Raised by")).toBeNull();
    fireEvent.click(within(modal).getByRole("button", { name: "Add to requests" }));

    await waitFor(() => expect(view.lines()).toContain("CN · added to requests"));
    expect(view.live.values.find((v) => v.documentId === DOC)!.record.at(-1)).toMatchObject({
      actor: "Claire Ng",
      at: "2026-10-28T16:04:00.000Z",
      action: "added to requests",
      askId: "ASK-SERVER-1",
    });
  });

  it("names the reviewer, as before, without serverRecordsActor", () => {
    const view = renderReview(() => raised({ raisedByName: "Claire Ng" }));
    const modal = view.openWindow();
    expect(within(modal).getByLabelText("Raised by")).toBeInTheDocument();
    fireEvent.click(within(modal).getByRole("button", { name: "Add to requests" }));
    expect(view.lines()).toContain("T · added to requests");
  });
});
