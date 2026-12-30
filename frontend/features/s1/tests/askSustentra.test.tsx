/* @vitest-environment jsdom */
import { readFileSync } from "node:fs";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { ApiError } from "../../../lib/api";

import { askErrorMessage, askSustentra, historyOf, type AskAnswer } from "../api/assistantAsk";
import { ServerAnswer } from "../assistant/ServerAnswer";
import { AssistantWidget } from "../components/AssistantWidget";

beforeAll(() => {
  Element.prototype.scrollTo = () => {};
});
afterEach(cleanup);
const fetchMock = vi.fn();
beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());
const reply = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  fetchMock.mockImplementation(() => Promise.resolve(new Response(JSON.stringify(body), { status, headers })));
const sent = (n: number) => {
  const [url, init] = fetchMock.mock.calls[n];
  return { url: url as string, body: JSON.parse((init as RequestInit).body as string) };
};

const CITATIONS = [
  { ref: "doc:D0#p1", kind: "document" as const, label: "gas-bill-0.pdf, p. 1", document_id: "D0", page: 1 },
  { ref: "calc:check:7f", kind: "calculation" as const, label: "Quality check" },
];
const ANSWER: AskAnswer = {
  status: "answered",
  answer: "No bill covers Mar 2025 [calc:check:7f].\nKent's last bill ends 2025-02-15 [doc:D0#p1]. <b>bold</b> **not bold** [made:up] [3]",
  citations: CITATIONS,
  draft_request: {
    title: "Gas bill for March",
    body: "Please send the natural gas bill for March 2025.",
    type: "missing_document",
    category: "root:documents",
    recipients: [{ id: "c1", name: "Dana Ortiz", email: "dana@client.example" }],
    client_contacts: ["c1"],
  },
  tools_used: ["get_recalculation"],
};

describe("the ask route", () => {
  it("posts the question and the last turns within the server's limits", async () => {
    reply(ANSWER);
    const turns = Array.from({ length: 14 }, (_, i) => ({ role: i % 2 ? ("assistant" as const) : ("user" as const), text: `t${i}`.padEnd(4100, "x") }));
    await askSustentra("ENG 1", "Which months?", turns);
    const { url, body } = sent(0);
    expect(url).toBe("/api/v1/engagements/ENG%201/assistant/ask");
    expect(body.question).toBe("Which months?");
    expect(body.history).toHaveLength(12);
    expect(body.history.every((t: { text: string }) => t.text.length === 4000)).toBe(true);
    expect(historyOf([])).toEqual([]);
  });

  it("shows the server's sentence for each refusal, and never a model or vendor", () => {
    const refuse = (status: number, code: string, detail: string) => askErrorMessage(new ApiError(status, detail, { detail, code }, null));
    expect(refuse(429, "ask_busy", "Sustentra's AI is still answering your last question.")).toBe("Sustentra's AI is still answering your last question.");
    expect(refuse(503, "ai_off", "Sustentra's AI is switched off.")).toBe("Sustentra's AI is switched off.");
    expect(refuse(409, "ai_limit_reached", "The monthly limit on Sustentra's AI is reached.")).toBe("The monthly limit on Sustentra's AI is reached.");
    expect(refuse(504, "ask_timeout", "That took too long.")).toBe("That took too long.");
    expect(refuse(502, "ai_unavailable", "Claude could not be reached.")).toBe("Sustentra's AI couldn't answer just now. Try again.");
    expect(refuse(500, "x", "Request failed (500)")).toBe("Sustentra's AI couldn't answer just now. Try again.");
    expect(askErrorMessage(new Error("offline"))).toContain("Check your connection");
  });
});

describe("the answer", () => {
  it("is plain text with a chip for each cited ref, and no raw token, markup or Markdown", () => {
    const onOpen = vi.fn();
    const { container } = render(<ServerAnswer text={ANSWER.answer} citations={CITATIONS} onOpen={onOpen} />);
    expect(screen.getByRole("button", { name: /Quality check/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /gas-bill-0.pdf, p. 1/ }));
    expect(onOpen).toHaveBeenCalledWith(CITATIONS[0]);
    const text = container.textContent ?? "";
    expect(text).not.toContain("[calc:check:7f]");
    expect(text).not.toContain("[doc:D0#p1]");
    expect(text).not.toContain("[made:up]"); // a ref with no citation is dropped
    expect(text).toContain("<b>bold</b> **not bold**"); // shown as typed
    expect(container.querySelector("b, strong")).toBeNull();
    expect(text).toContain("[3]");
  });
});

describe("punctuation after a chip", () => {
  it("drops a sentence mark left alone on its own line, and keeps one that ends a sentence", () => {
    const citation = { ref: "doc:D0", kind: "document", label: "bill.pdf" } as never;
    const { container } = render(<ServerAnswer text={"The bill is missing [doc:D0]\n.\nIt ends here."} citations={[citation]} onOpen={vi.fn()} />);
    expect(container.textContent).toBe("The bill is missing bill.pdf\n\nIt ends here.");
    cleanup();
    const again = render(<ServerAnswer text="See [doc:D0]. Then act." citations={[citation]} onOpen={vi.fn()} />);
    expect(again.container.textContent).toBe("See bill.pdf. Then act.");
  });
});

describe("chips in the line of text", () => {
  it("keeps the mark that follows a chip with it, so none is left alone on a line", () => {
    const citation = { ref: "doc:D0", kind: "document" as const, label: "bill.pdf" };
    const { container } = render(<ServerAnswer text={"See [doc:D0]: it is missing."} citations={[citation]} onOpen={vi.fn()} />);
    const together = screen.getByRole("button", { name: /bill.pdf/ }).parentElement as HTMLElement;
    expect(together).toHaveClass("s1-ai__cite");
    expect(together.textContent).toBe("bill.pdf:");
    expect(container.textContent).toBe("See bill.pdf: it is missing.");
  });

  it("lays the answer out as running text, not one row per part, and shortens a long name", () => {
    const css = readFileSync("features/s1/styles/s1-workpaper.css", "utf8");
    const rule = (selector: string) => css.match(new RegExp(`^${selector.replace(/\./g, "\\.")} \\{([^}]*)\\}`, "m"))?.[1] ?? "";
    expect(rule(".s1-ai__plain")).toContain("display: block");
    expect(rule(".s1-ai__cite")).toContain("white-space: nowrap");
    expect(rule(".s1-ai__ref span")).toContain("text-overflow: ellipsis");
    expect(css.indexOf(".s1-ai__plain {")).toBeGreaterThan(css.indexOf(".s1-ai__answer {"));
  });
});

describe("the panel on the real engagement", () => {
  const open = (extra: Partial<React.ComponentProps<typeof AssistantWidget>> = {}) => {
    const server = { engagementId: "ENG-1", onOpenCitation: vi.fn(), onDraft: vi.fn() };
    render(<AssistantWidget page="requests" live open server={server} {...extra} />);
    return server;
  };
  const ask = (q: string) => {
    fireEvent.change(screen.getByLabelText("Ask the assistant"), { target: { value: q } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
  };

  it("answers with chips, and offers the draft as a new request form", async () => {
    reply(ANSWER);
    const server = open();
    ask("Which months are missing?");
    const chip = await screen.findByRole("button", { name: /Quality check/ });
    fireEvent.click(chip);
    expect(server.onOpenCitation).toHaveBeenCalledWith(CITATIONS[1]);
    fireEvent.click(screen.getByRole("button", { name: "New request" }));
    expect(server.onDraft).toHaveBeenCalledWith(ANSWER.draft_request);
    expect(sent(0).url).toBe("/api/v1/engagements/ENG-1/assistant/ask");
  });

  it("asks nobody to check sources under a general answer, which has none", async () => {
    reply({ ...ANSWER, status: "general", answer: "Scope 2 is bought energy.", citations: [], draft_request: null });
    open();
    ask("What is Scope 2?");
    await screen.findByText("Scope 2 is bought energy.");
    await waitFor(() => expect(screen.queryByText(/check the linked sources/)).not.toBeInTheDocument());
  });

  it("sends the earlier turns with the next question", async () => {
    reply({ ...ANSWER, draft_request: null });
    open();
    ask("First?");
    await screen.findByRole("button", { name: /Quality check/ });
    ask("And then?");
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(sent(1).body.history.map((t: { role: string }) => t.role)).toEqual(["user", "assistant"]);
  });

  it("shows the server's sentence when it refuses", async () => {
    const sentence = "Sustentra's AI is still answering your last question.";
    reply({ detail: sentence, code: "ask_busy" }, 429, { "Retry-After": "5" });
    open();
    ask("Again?");
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText(sentence)).toBeInTheDocument();
  });
});

describe("the draft request", () => {
  it("is sent with the contacts it names, as the usual create does (client_contacts)", async () => {
    const { requestBodyFromDraft } = await import("../api/requests");
    const body = requestBodyFromDraft("ASK-1", {
      origin: "requests_tab",
      itemLabel: "Gas bill for March",
      facilityName: null,
      period: null,
      type: "missing_document",
      whatIsNeeded: "Please send the natural gas bill for March 2025.",
      raisedByName: "A",
      raisedByLogin: "a",
      category: "root:documents",
      clientContacts: ["c1"],
    });
    expect(body).toMatchObject({ category: "root:documents", client_contacts: ["c1"], source: { origin: "requests_tab", itemLabel: "Gas bill for March" } });
  });
});

describe("a draft opens as a prefilled New request", () => {
  it("fills What is needed and the type, and adds it through the usual create with its title and contacts", async () => {
    const { EvidenceRequests } = await import("../components/EvidenceRequests");
    const { demoTreeApi } = await import("./demoRequestTree");
    const { engagementConfig } = await import("../fixtures/engagementConfig");
    const { seedAsks } = await import("../fixtures/requests/seedAsks");
    const onSaveAsk = vi.fn().mockResolvedValue(undefined);
    const onOpened = vi.fn();
    render(
      <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks: seedAsks })).api}
        engagement={engagementConfig}
        asks={seedAsks}
        coverage={{ rules: [] }}
        onOpenSource={vi.fn()}
        onSaveAsk={onSaveAsk}
        requestDraft={ANSWER.draft_request}
        onRequestDraftOpened={onOpened}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onReopen={vi.fn()}
      />
    );
    const dialog = await screen.findByRole("dialog", { name: "New request" });
    expect(onOpened).toHaveBeenCalledTimes(1);
    expect(within(dialog).getByLabelText("What is needed")).toHaveValue("Please send the natural gas bill for March 2025.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Add request" }));
    await waitFor(() => expect(onSaveAsk).toHaveBeenCalledTimes(1));
    expect(onSaveAsk.mock.calls[0][0]).toMatchObject({ itemLabel: "Gas bill for March", type: "missing_document", clientContacts: ["c1"], origin: "requests_tab" });
  });
});
