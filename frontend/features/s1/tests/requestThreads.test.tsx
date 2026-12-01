/* @vitest-environment jsdom */
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, within, waitFor } from "@testing-library/react";

import { EvidenceRequests } from "../components/EvidenceRequests";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import { askStatus } from "../requests/requestTree";
import {
  attachProblem,
  fileMeta,
  newReply,
  replyCounts,
  SEED_THREADS,
  type RequestThread,
  type RequestThreads,
  type ThreadMessage,
} from "../requests/threads";
import type { Ask } from "../types/requests";
import { demoTreeApi } from "./demoRequestTree";

const [SCAN, KENT] = seedAsks; // requested (with the seeded client reply) and not yet sent
const team = (at: string, internal = false): ThreadMessage => ({
  id: `m-${at}`,
  author: { name: "M. Osei", initials: "MO", role: "team", title: "Engagement Manager" },
  at,
  text: "Thanks",
  internal,
  files: [],
});
const resolved: Ask = { ...SCAN, state: "resolved", resolution: { at: "2025-09-20T10:00:00Z", by: "M. Osei" } };

describe("request threads: status and counts", () => {
  it("waits on the team once the client writes last, and on the client once the team replies", () => {
    const seeded = SEED_THREADS[SCAN.id];
    expect(askStatus(SCAN)).toBe("awaiting_client");
    expect(askStatus(SCAN, seeded)).toBe("awaiting_review");
    expect(askStatus(SCAN, { ...seeded, messages: [...seeded.messages, team("2025-09-17T09:00:00Z", true)] })).toBe("awaiting_review");
    expect(askStatus(SCAN, { ...seeded, messages: [...seeded.messages, team("2025-09-17T09:00:00Z")] })).toBe("awaiting_client");
  });

  it("closes, reopens to the client, and closes again on the thread", () => {
    expect(askStatus(resolved, { messages: [] })).toBe("closed");
    const reopened: RequestThread = { messages: [], reopenedAt: "2025-09-21T10:00:00Z" };
    expect(askStatus(resolved, reopened)).toBe("awaiting_client");
    expect(askStatus(resolved, { ...reopened, closedAt: "2025-09-22T10:00:00Z", closedBy: "M. Osei" })).toBe("closed");
  });

  it("counts the request and every visible message, not notes; files on them; and spots a new client reply", () => {
    const seeded = SEED_THREADS[SCAN.id];
    expect(replyCounts(undefined)).toEqual({ replies: 1, files: 0 });
    expect(replyCounts(seeded)).toEqual({ replies: 2, files: 1 });
    expect(replyCounts({ messages: [...seeded.messages, team("2025-09-17T09:00:00Z", true)] })).toEqual({ replies: 2, files: 1 });
    expect(newReply(seeded)).toEqual({ files: true });
    expect(newReply({ ...seeded, seenAt: "2025-09-17T00:00:00Z" })).toBeNull();
  });

  it("takes PDF, Excel, CSV, PNG and JPG files up to 25 MB, and words their size", () => {
    expect(attachProblem({ name: "bill.pdf", size: 1000 })).toBeNull();
    expect(attachProblem({ name: "sheet.XLS", size: 1000 })).toBeNull();
    expect(attachProblem({ name: "notes.docx", size: 1000 })).toBe("notes.docx can't be attached. Use a PDF, Excel, CSV, PNG or JPG file.");
    expect(attachProblem({ name: "scan.jpg", size: 26 * 1024 * 1024 })).toBe("scan.jpg is over 25 MB.");
    expect(fileMeta({ name: "modesto_gas_aug_2025.pdf", size: 290_816 })).toBe("PDF · 284 KB");
  });
});

/** Requests with its own thread state, as the app keeps it. */
function setup(asks: Ask[] = seedAsks, initial: RequestThreads = SEED_THREADS, onResolve = vi.fn(), resolveWithNote = false) {
  const states: RequestThreads[] = [];
  function Page() {
    const [threads, setThreads] = useState<RequestThreads>(initial);
    return (
      <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks: asks, threads: threads })).api}
        engagement={engagementConfig}
        asks={asks}
        coverage={{ rules: [] }}
        threads={threads}
        onThreadsChange={(next) => {
          states.push(next);
          setThreads(next);
        }}
        onSaveAsk={vi.fn()}
        onSend={vi.fn(() => 1)}
        onResolve={onResolve}
        resolveWithNote={resolveWithNote}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onRaiseFollowUp={vi.fn()}
        onOpenSource={vi.fn()}
      />
    );
  }
  render(<Page />);
  return { last: () => states[states.length - 1] };
}

const row = (file: string) => [...document.querySelectorAll("tr.s1-req-row")].find((r) => r.textContent?.includes(file)) as HTMLElement;
const thread = (file: string) => screen.getByRole("region", { name: `Thread: ${file}` });
const openThread = (file: string) => fireEvent.click(row(file).querySelector("[data-thread-for]")!);
const reply = (file: string, text: string, internal = false) => {
  const t = within(thread(file));
  fireEvent.change(t.getByRole("textbox", { name: "Reply" }), { target: { value: text } });
  if (internal) fireEvent.click(t.getByRole("checkbox", { name: "Internal note" }));
  fireEvent.click(t.getByRole("button", { name: internal ? "Add note" : "Send reply" }));
};

describe("Requests: the open request", () => {
  it("shows the seeded client reply as waiting on the team, with a new reply with file", () => {
    setup();
    const scan = row("scan_0417.pdf");
    expect(scan.querySelector(".s1-req-state__label")).toHaveTextContent("Awaiting your review");
    expect(scan).toHaveTextContent("New reply with file");
    // The server's replyCount: replies only (the request itself is not one); its files.
    expect(scan.querySelector(".s1-reqtree-c-replies")).toHaveTextContent("1 · 1 file");
  });

  it("opens in place with the request, the client's reply and its file, and reads the reply", () => {
    const { last } = setup();
    openThread("scan_0417.pdf");
    const t = within(thread("scan_0417.pdf"));
    const messages = t.getAllByRole("listitem");
    expect(messages).toHaveLength(2);
    expect(messages[0]).toHaveTextContent("M. OseiEngagement Manager");
    expect(within(messages[0]).getByRole("button", { name: "scan_0417.pdf" })).toBeInTheDocument();
    expect(messages[0]).toHaveTextContent("Raised on this document");
    expect(within(messages[1]).getByText("Client")).toBeInTheDocument();
    expect(messages[1]).toHaveTextContent("Cascade Provisions Co.");
    expect(messages[1]).toHaveTextContent("modesto_electricity_aug_2025.pdfPDF · 3 KB");
    expect(t.getByRole("button", { name: "Download modesto_electricity_aug_2025.pdf" })).toBeInTheDocument();
    expect(t.getByRole("textbox", { name: "Reply" })).toHaveAttribute("placeholder", "Reply to Dana, or write an internal note");
    expect(t.getByRole("button", { name: /Send reply/ })).toBeDisabled();
    expect(last()[SCAN.id].seenAt).toBeTruthy();
    expect(row("scan_0417.pdf")).not.toHaveTextContent("New reply");
  });

  it("keeps one request open, and closes it on Escape or a second click", () => {
    setup();
    openThread("scan_0417.pdf");
    openThread("kent_gas_sep_2025.pdf");
    expect(screen.getAllByRole("region", { name: /^Thread:/ })).toHaveLength(1);
    fireEvent.keyDown(within(thread("kent_gas_sep_2025.pdf")).getByRole("textbox", { name: "Reply" }), { key: "Escape" });
    expect(screen.queryByRole("region", { name: /^Thread:/ })).toBeNull();
    openThread("scan_0417.pdf");
    openThread("scan_0417.pdf");
    expect(screen.queryByRole("region", { name: /^Thread:/ })).toBeNull();
  });

  it("adds an internal note on amber without changing the status or the replies", () => {
    const { last } = setup();
    openThread("scan_0417.pdf");
    reply("scan_0417.pdf", "Check it against July.", true);
    const note = within(thread("scan_0417.pdf")).getAllByRole("listitem")[2];
    expect(note).toHaveClass("is-internal");
    expect(note).toHaveTextContent("Internal note · client can’t see");
    expect(last()[SCAN.id].messages.at(-1)).toMatchObject({ internal: true, text: "Check it against July." });
    expect(row("scan_0417.pdf").querySelector(".s1-req-state__label")).toHaveTextContent("Awaiting your review");
    // An internal note is not a reply the client sees.
    expect(row("scan_0417.pdf").querySelector(".s1-reqtree-c-replies")).toHaveTextContent("1 · 1 file");
  });

  it("sends a reply with a file: the client is waited on again and Replies counts it", () => {
    setup();
    openThread("scan_0417.pdf");
    const t = within(thread("scan_0417.pdf"));
    const input = thread("scan_0417.pdf").querySelector<HTMLInputElement>('input[type="file"]')!;
    fireEvent.change(input, { target: { files: [new File(["x"], "notes.docx")] } });
    expect(t.getByRole("alert")).toHaveTextContent("notes.docx can't be attached.");
    fireEvent.change(input, { target: { files: [new File(["%PDF"], "july_bill.pdf", { type: "application/pdf" })] } });
    expect(t.getByRole("list", { name: "Files to send" })).toHaveTextContent("july_bill.pdf");
    expect(t.getByRole("button", { name: /Send reply/ })).toBeEnabled();
    reply("scan_0417.pdf", "Thanks Dana. Could you send July too?");
    expect(row("scan_0417.pdf").querySelector(".s1-req-state__label")).toHaveTextContent("Awaiting client");
    expect(row("scan_0417.pdf").querySelector(".s1-reqtree-c-replies")).toHaveTextContent("2 · 2 files");
    expect(within(thread("scan_0417.pdf")).getByRole("button", { name: "Download july_bill.pdf" })).toBeInTheDocument();
  });

  it("only takes internal notes on a request not yet sent", () => {
    setup();
    openThread("kent_gas_sep_2025.pdf");
    const t = within(thread("kent_gas_sep_2025.pdf"));
    const box = t.getByRole("checkbox", { name: "Internal note" });
    expect(box).toBeChecked();
    expect(box).toBeDisabled();
    expect(t.getByText("Send the request to the client first to reply to them.")).toBeInTheDocument();
    // A note is added, not sent.
    expect(t.getByRole("button", { name: "Add note" })).toBeInTheDocument();
    expect(t.queryByRole("button", { name: /Send reply/ })).toBeNull();
    expect(t.queryByRole("button", { name: "Close request" })).toBeNull();
  });

  it("closes like Mark resolved, shows who closed it, and reopens to the client", () => {
    const onResolve = vi.fn();
    setup(seedAsks, SEED_THREADS, onResolve);
    openThread("scan_0417.pdf");
    fireEvent.click(within(thread("scan_0417.pdf")).getByRole("button", { name: "Close request" }));
    expect(onResolve).toHaveBeenCalledWith(SCAN.id, { link: null, note: null });
  });

  it("live mode: Close asks what answered it and sends the link and note with the resolve (staging's Mark resolved)", async () => {
    const onResolve = vi.fn();
    setup(seedAsks, SEED_THREADS, onResolve, true);
    openThread("scan_0417.pdf");
    fireEvent.click(within(thread("scan_0417.pdf")).getByRole("button", { name: "Close request" }));
    expect(onResolve).not.toHaveBeenCalled();
    fireEvent.change(screen.getByRole("textbox", { name: /What answered it/ }), { target: { value: "  re-sent scan, page 2 " } });
    fireEvent.change(screen.getByRole("textbox", { name: /Note/ }), { target: { value: "Client confirmed by phone" } });
    fireEvent.click(screen.getByRole("button", { name: "Mark resolved" }));
    await waitFor(() => expect(onResolve).toHaveBeenCalledWith(SCAN.id, { link: "re-sent scan, page 2", note: "Client confirmed by phone" }));
  });

  it("shows a closed request's closer and reopens it", () => {
    const { last } = setup([resolved, KENT], {});
    openThread("scan_0417.pdf");
    const t = within(thread("scan_0417.pdf"));
    expect(t.queryByRole("textbox", { name: "Reply" })).toBeNull();
    expect(t.getByText(/^Closed by M\. Osei · /)).toBeInTheDocument();
    fireEvent.click(t.getByRole("button", { name: "Reopen" }));
    expect(last()[SCAN.id].reopenedAt).toBeTruthy();
    expect(row("scan_0417.pdf").querySelector(".s1-req-state__label")).toHaveTextContent("Awaiting client");
    expect(within(thread("scan_0417.pdf")).getByRole("textbox", { name: "Reply" })).toBeInTheDocument();
    // Closing a reopened request is the thread's own close.
    fireEvent.click(within(thread("scan_0417.pdf")).getByRole("button", { name: "Close request" }));
    expect(last()[SCAN.id].closedAt).toBeTruthy();
    expect(row("scan_0417.pdf").querySelector(".s1-req-state__label")).toHaveTextContent("Closed");
  });
});
