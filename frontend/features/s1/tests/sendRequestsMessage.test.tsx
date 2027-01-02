/* @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { ApiError } from "../../../lib/api";
import { requestActionMessage, sendRequests } from "../api/requests";
import { EvidenceRequests } from "../components/EvidenceRequests";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import { coverageRules } from "../fixtures/verification/coverageRules";
import { sendLine, sendWarning, type SendOutcome } from "../requests/sendOutcome";
import { demoTreeApi } from "./demoRequestTree";

afterEach(cleanup);

const fetchMock = vi.fn();
beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

const recipient = (name: string, status: "queued" | "no_address" = "queued") => ({
  contact_id: name,
  name,
  kind: "message" as const,
  status,
  portal_access: false,
});

describe("sendRequests posts the message", () => {
  it("sends subject, body and recipients by contact id, and nothing else about who or when", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(new Response(JSON.stringify({ requestNumber: 1, sentAt: "x", askIds: ["A"], asks: [] }))));
    await sendRequests("ENG-1", ["A"], undefined, { subject: "S", body: "B", recipients: [{ contactId: "c1" }] });
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(JSON.parse(init.body as string)).toEqual({ askIds: ["A"], subject: "S", body: "B", recipients: [{ contactId: "c1" }] });
  });
});

describe("what a send says", () => {
  it("says emailed only for a request whose email was queued", () => {
    const outcome: SendOutcome = {
      requestNumber: 3,
      emailsQueued: 1,
      emailResults: [
        { ask_id: "A", queued: true, reason: null, recipients: [recipient("Dana Whitfield")] },
        { ask_id: "B", queued: false, reason: "no_address", recipients: [recipient("Lee Park", "no_address")] },
      ],
    };
    expect(sendLine(outcome)).toBe("Request 3 emailed to Dana Whitfield. Not emailed: no email address");
  });

  it("says Recorded when nothing was queued, or there is no email answer at all", () => {
    expect(sendLine({ requestNumber: 4, emailsQueued: 0, emailResults: [{ ask_id: "A", queued: false, reason: "no_recipients", recipients: [] }] })).toBe(
      "Recorded as request 4"
    );
    expect(sendLine(5)).toBe("Recorded as request 5");
  });

  it("shows the server's warning as sent", () => {
    expect(sendWarning({ requestNumber: 1, warning: "1 request(s) have nobody to notify" })).toBe("1 request(s) have nobody to notify");
    expect(sendWarning({ requestNumber: 1, warning: null })).toBeNull();
  });
});

describe("a send the server refuses", () => {
  const refuse = (status: number, code: string, retryAfter: number | null = null) =>
    requestActionMessage(new ApiError(status, code, { detail: code }, retryAfter), "send");

  it("names each code", () => {
    expect(refuse(422, "recipients_required")).toBe("Choose who to send the message to.");
    expect(refuse(422, "unknown_recipient")).toBe("A recipient isn't one of this engagement's client contacts.");
    expect(refuse(422, "too_many_recipients")).toBe("Send to at most 10 recipients.");
  });

  it("says how long to wait after too many emails", () => {
    expect(refuse(429, "too_many_emails", 600)).toBe("You have sent a lot of messages to clients in the last hour. Try again in 10 minutes.");
    expect(refuse(429, "too_many_emails", 30)).toBe("You have sent a lot of messages to clients in the last hour. Try again in 1 minute.");
  });
});

describe("the send window", () => {
  const withContacts = {
    ...engagementConfig,
    clientContacts: [
      { id: "c1", name: "Dana Whitfield", email: "dana@client.test", company: "Client" },
      { id: "c2", name: "Lee Park", email: "lee@client.test", company: "Client" },
    ],
  };

  function open(onSend = vi.fn(() => 1), engagement: typeof withContacts = withContacts) {
    render(
      <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks: seedAsks })).api}
        engagement={engagement}
        asks={seedAsks}
        coverage={{ rules: coverageRules }}
        onOpenSource={vi.fn()}
        onSaveAsk={vi.fn()}
        onSend={onSend}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onReopen={vi.fn()}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Send (1)" }));
    return { panel: screen.getByRole("dialog", { name: "Send requests" }), onSend };
  }

  it("picks Setup client contacts, with the first chosen, and sends their ids with the message", async () => {
    const { panel, onSend } = open();
    expect(within(panel).queryByText(/does not email/i)).toBeNull();
    const to = within(panel).getByRole("group", { name: "To" });
    expect(within(to).getByRole("checkbox", { name: /Dana Whitfield/ })).toBeChecked();
    fireEvent.click(within(to).getByRole("checkbox", { name: /Lee Park/ }));
    fireEvent.click(within(panel).getByRole("button", { name: "Send" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    const call = onSend.mock.calls[0] as unknown as [string[], unknown, { subject: string; body: string; recipients: unknown[] }];
    expect(call[2].recipients).toEqual([{ contactId: "c1" }, { contactId: "c2" }]);
    expect(call[2].subject).toContain(engagementConfig.clientName);
    expect(screen.getByText("Recorded as request 1")).toBeInTheDocument();
  });

  it("records as sent, with no email, when nobody is ticked", async () => {
    const { panel, onSend } = open();
    fireEvent.click(within(panel).getByRole("checkbox", { name: /Dana Whitfield/ }));
    fireEvent.click(within(panel).getByRole("button", { name: "Record as sent" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect((onSend.mock.calls[0] as unknown[])[2]).toBeUndefined(); // no message: nothing is emailed
  });

  it("reads Record as sent, not Send, when Setup has no client contacts", async () => {
    const { panel, onSend } = open(vi.fn(() => 1), { ...withContacts, clientContacts: [] });
    expect(within(panel).queryByRole("button", { name: "Send" })).toBeNull();
    fireEvent.click(within(panel).getByRole("button", { name: "Record as sent" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect((onSend.mock.calls[0] as unknown[])[2]).toBeUndefined(); // no message: nothing is emailed
  });

  it("records without emailing after Open in mail, even with a contact ticked", async () => {
    const { panel, onSend } = open();
    const mail = within(panel).getByRole("link", { name: "Open in mail" });
    mail.addEventListener("click", (e) => e.preventDefault());
    fireEvent.click(mail);
    fireEvent.click(within(panel).getByRole("button", { name: "Record as sent" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect((onSend.mock.calls[0] as unknown[])[2]).toBeUndefined(); // no message: nothing is emailed
  });
});
