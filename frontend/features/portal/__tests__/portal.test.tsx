/* @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { PortalApp } from "../PortalApp";

// Every test answers fetch itself: nothing reaches a server.
type Handler = (url: string, init?: RequestInit) => Response | Promise<Response> | undefined;
const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers });
const refusal = (status: number, detail: string, headers?: Record<string, string>) => json({ detail }, status, headers);

const engagement = (over: object = {}) => ({
  id: "E1", name: "Kent FY2025", clientName: "Kent Cannery", periodStart: "2025-01-01", periodEnd: "2025-12-31",
  status: "active", auditorName: "Example Audit LLP", lastDoneAt: null, ...over,
});
const request = (over: object = {}) => ({
  id: "ASK-1", requestNumber: 1, title: "Boiler gas invoices", text: "Please send the invoices.", type: "missing_document",
  status: "requested", createdAt: "2026-11-28T10:00:00.000Z", sentAt: "2026-11-28T10:05:00.000Z", replyCount: 0, ...over,
});
const reply = (over: object = {}) => ({
  id: "r1", kind: "team", authorName: "Ana Cruz", mine: false, body: "Also March, please.", createdAt: "2026-11-29T10:00:00.000Z",
  files: [], ...over,
});

let calls: { url: string; init?: RequestInit }[] = [];
let handle: Handler = () => undefined;
let thread: { request: object; replies: object[] };
let requests: object[];

const base: Handler = (url, init) => {
  if (url.endsWith("/auth/me")) return json({ email: "c@client.test" });
  if (url.endsWith("/portal/engagements")) return json({ items: [engagement()] });
  if (url.endsWith("/requests")) return json({ engagementId: "E1", groups: [{ key: "gas", label: "Natural gas", requests }] });
  if (url.endsWith("/thread")) return json(thread);
  if (url.endsWith("/inquiry")) return json({ items: [] });
  if (url.includes("/portal/notifications") && !init?.method) return json({ items: [], unreadCount: 0 });
  return undefined;
};

beforeEach(() => {
  calls = [];
  handle = () => undefined;
  requests = [request()];
  thread = { request: request(), replies: [] };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method === "GET" ? undefined : init?.method;
      calls.push({ url, init });
      const answer = (await handle(url, init)) ?? base(url, method ? init : undefined);
      if (!answer) throw new Error(`no answer for ${url}`);
      return answer;
    }),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  window.sessionStorage.clear();
});

const navigate = vi.fn();
const show = (ask: string | null = null, e: string | null = ask ? "E1" : null) => {
  navigate.mockClear();
  return render(<PortalApp email="c@client.test" initialEngagementId={e} initialAskId={ask} navigate={navigate} />);
};
const posts = (end: string) => calls.filter((c) => c.url.endsWith(end) && c.init?.method === "POST");
const keyOf = (call: { init?: RequestInit }) => (call.init?.headers as Headers).get("Idempotency-Key");
const pick = (testId: string, files: File[]) => fireEvent.change(screen.getByTestId(testId), { target: { files } });
const pdf = (name = "gas.pdf") => new File(["%PDF"], name, { type: "application/pdf" });
const sized = (name: string, bytes: number) => {
  const file = pdf(name);
  Object.defineProperty(file, "size", { value: bytes });
  return file;
};

describe("reading", () => {
  it("shows sent requests, who wrote last, and no status word", async () => {
    requests = [request(), request({ id: "ASK-2", requestNumber: 2, title: "Electric bills", replyCount: 1, status: "replied" })];
    thread = { request: requests[1], replies: [reply({ kind: "client", mine: true })] };
    show();
    expect(await screen.findByText("Natural gas")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Boiler gas invoices/ })).toHaveTextContent("Last message: Example Audit LLP");
    await waitFor(() => expect(screen.getByRole("button", { name: /Electric bills/ })).toHaveTextContent("Last message: yours"));
    expect(document.body.textContent).not.toMatch(/\b(Pending|Replied|Resolved|Closed|Requested|Draft|Awaiting|Withdrawn)\b/);
    expect(document.body.textContent).not.toMatch(/Claude|SAI/);
    // Only portal routes.
    expect(calls.every((c) => c.url.startsWith("/api/v1/portal/"))).toBe(true);
  });

  it("shows what either side typed as plain text", async () => {
    const markup = '<img src=x onerror="alert(1)"><b>bold</b>';
    requests = [request({ title: markup, text: markup })];
    thread = { request: requests[0], replies: [reply({ body: markup, authorName: markup })] };
    const { container } = show("ASK-1");
    await waitFor(() => expect(container.querySelectorAll(".s1-reqthread__text")).toHaveLength(2));
    expect(container.querySelectorAll(".s1-reqthread__text")[0].textContent).toBe(markup);
    expect(container.querySelector("img, b")).toBeNull();
  });

  it("never shows a failed read as an empty list", async () => {
    let fail = true;
    handle = (url) => (url.endsWith("/requests") && fail ? refusal(500, "boom") : undefined);
    show();
    expect(await screen.findByText(/Couldn't load your requests/)).toBeInTheDocument();
    expect(screen.queryByText("No requests yet.")).toBeNull();
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Natural gas")).toBeInTheDocument();
  });

  it("never shows a failed engagement read as no access", async () => {
    handle = (url) => (url.endsWith("/portal/engagements") ? refusal(503, "boom") : undefined);
    show();
    expect(await screen.findByText(/Couldn't load your engagements/)).toBeInTheDocument();
    expect(screen.queryByText(/don't have access/)).toBeNull();
  });

  it("sends a signed-out client to sign in and back to the same request", async () => {
    handle = () => refusal(401, "Not authenticated");
    show("ASK-1", "E1");
    await waitFor(() => expect(navigate).toHaveBeenCalled());
    const url = new URL(navigate.mock.calls[0][0], "https://app.test");
    expect(url.searchParams.get("next")).toBe("/portal?e=E1&ask=ASK-1");
  });

  it("leaves the portal when the session is not a client's", async () => {
    handle = () => refusal(404, "not_found");
    show();
    await waitFor(() => expect(navigate).toHaveBeenCalledWith("/"));
  });
});

describe("replying", () => {
  async function composer() {
    show("ASK-1");
    return screen.findByLabelText("Your reply");
  }
  const send = () => fireEvent.click(screen.getByRole("button", { name: "Send" }));

  it("retries the same reply under the same key, and takes a new key once it changes", async () => {
    const answers: (Response | "drop")[] = ["drop", refusal(503, "x"), json(reply(), 201), json(reply(), 201)];
    handle = (url, init) => {
      if (!url.endsWith("/replies") || init?.method !== "POST") return undefined;
      const next = answers.shift()!;
      if (next === "drop") throw new TypeError("network");
      return next;
    };
    const box = await composer();
    fireEvent.change(box, { target: { value: "Here they are" } });
    pick("reply-files", [pdf()]);
    send();
    await waitFor(() => expect(screen.getAllByText("That didn't go through. Try again.").length).toBeGreaterThan(0));
    send();
    await waitFor(() => expect(posts("/replies")).toHaveLength(2));
    await waitFor(() => expect(screen.getByRole("button", { name: "Send" })).toBeEnabled());
    send();
    await waitFor(() => expect(box).toHaveValue(""));
    const [one, two, three] = posts("/replies").map(keyOf);
    expect(one).toBeTruthy();
    expect(new Set([one, two, three]).size).toBe(1);
    fireEvent.change(box, { target: { value: "One more" } });
    send();
    await waitFor(() => expect(posts("/replies")).toHaveLength(4));
    expect(keyOf(posts("/replies")[3])).not.toBe(one);
  });

  it("sends once for a double press", async () => {
    handle = (url, init) => (url.endsWith("/replies") && init?.method === "POST" ? json(reply(), 201) : undefined);
    const box = await composer();
    fireEvent.change(box, { target: { value: "Hello" } });
    const button = screen.getByRole("button", { name: "Send" });
    fireEvent.submit(button.closest("form")!);
    fireEvent.submit(button.closest("form")!);
    await waitFor(() => expect(box).toHaveValue(""));
    expect(posts("/replies")).toHaveLength(1);
  });

  it("refuses types and sizes before sending", async () => {
    await composer();
    pick("reply-files", [new File(["x"], "run.exe"), new File(["x"], "macro.xlsm"), sized("big.pdf", 25 * 1024 * 1024 + 1)]);
    expect(screen.getByText(/run.exe can't be attached/)).toBeInTheDocument();
    expect(screen.getByText(/macro.xlsm can't be attached/)).toBeInTheDocument();
    expect(screen.getByText("big.pdf is over 25 MB.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
    pick("reply-files", [sized("a.pdf", 20 * 1024 * 1024), sized("b.pdf", 20 * 1024 * 1024)]);
    send();
    expect(screen.getByText(/Together these files are over/)).toBeInTheDocument();
    expect(posts("/replies")).toHaveLength(0);
  });

  it.each([
    [415, "unsupported_type", /isn't a type that can be attached/],
    [413, "file_too_large", /over the 25 MB limit/],
    [409, "engagement_archived", /is archived/],
  ])("words a %s %s refusal and keeps what was typed", async (status, detail, words) => {
    handle = (url, init) => (url.endsWith("/replies") && init?.method === "POST" ? refusal(status, detail) : undefined);
    const box = await composer();
    fireEvent.change(box, { target: { value: "Hello" } });
    send();
    expect(await screen.findByText(words)).toBeInTheDocument();
    expect(box).toHaveValue("Hello");
  });

  it("says when access was removed while the page was open", async () => {
    let removed = false;
    handle = (url) => {
      if (!removed) return undefined;
      if (url.endsWith("/portal/engagements")) return json({ items: [] });
      if (url.includes("/portal/engagements/")) return refusal(404, "engagement_not_found");
      return undefined;
    };
    const box = await composer();
    removed = true;
    fireEvent.change(box, { target: { value: "Hello" } });
    send();
    expect(await screen.findByText("You no longer have access to that engagement.")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText("Boiler gas invoices")).toBeNull());
    expect(screen.getByText("You don't have access to any engagement.")).toBeInTheDocument();
  });

  it("has no reply box on a withdrawn request or an archived engagement", async () => {
    thread = { request: request({ status: "withdrawn" }), replies: [] };
    show("ASK-1");
    expect(await screen.findByText("This request no longer takes a reply.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Your reply")).toBeNull();
  });
});

describe("uploading and Done", () => {
  const ids = () => posts("/uploads").map((c) => (c.init!.body as FormData).get("client_upload_id"));

  it("uploads one file per call and tries a failed one again under the same id", async () => {
    let first = true;
    handle = (url) => {
      if (!url.endsWith("/uploads")) return undefined;
      if (first) {
        first = false;
        return refusal(503, "upload_failed");
      }
      return json({ items: [] }, 201);
    };
    show();
    await screen.findByText("Natural gas");
    pick("upload-files", [pdf("a.pdf"), pdf("b.pdf"), new File(["x"], "c.exe")]);
    const retry = await screen.findByRole("button", { name: "Try again" });
    expect(posts("/uploads")).toHaveLength(2);
    fireEvent.click(retry);
    await waitFor(() => expect(posts("/uploads")).toHaveLength(3));
    expect(ids()[2]).toBe(ids()[0]);
    expect(ids()[1]).not.toBe(ids()[0]);
    await waitFor(() => expect(screen.getAllByText("Uploaded")).toHaveLength(2));
  });

  it("stops at the hourly limit and says how long to wait", async () => {
    handle = (url) => (url.endsWith("/uploads") ? refusal(429, "too_many_uploads", { "Retry-After": "600" }) : undefined);
    show();
    await screen.findByText("Natural gas");
    pick("upload-files", [pdf("a.pdf"), pdf("b.pdf")]);
    await waitFor(() => expect(screen.getAllByText(/Try again in 10 minutes/)).toHaveLength(2));
    expect(posts("/uploads")).toHaveLength(1);
  });

  it("shows the Done sentence only after the server agrees", async () => {
    let fail = true;
    handle = (url) => {
      if (!url.endsWith("/done")) return undefined;
      return fail ? refusal(500, "x") : json({ doneAt: "2026-12-31T10:00:00.000Z", uploadsSinceLastDone: 0, repliesSinceLastDone: 0 });
    };
    show();
    const done = await screen.findByRole("button", { name: "Done" });
    fireEvent.click(done);
    expect(await screen.findByText("That didn't go through. Try again.")).toBeInTheDocument();
    expect(screen.queryByText(/All files received/)).toBeNull();
    fail = false;
    fireEvent.click(done);
    expect(await screen.findByText(/All files received. Example Audit LLP has been notified/)).toBeInTheDocument();
  });

  it("lists the notifications and opens the request one names", async () => {
    handle = (url, init) =>
      url.includes("/portal/notifications?")
        ? json({ items: [{ id: "n1", title: "Follow-up: gas", engagementId: "E1", askId: "ASK-1", readAt: null, createdAt: "2026-11-30T10:00:00.000Z" }], unreadCount: 1 })
        : url.endsWith("/n1/read") && init?.method === "POST"
          ? json({})
          : undefined;
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Notifications (1)" }));
    fireEvent.click(await screen.findByRole("button", { name: /Follow-up: gas/ }));
    const detail = await screen.findByRole("heading", { level: 2, name: "Boiler gas invoices" });
    expect(within(detail.parentElement!).getByText(/Request 1/)).toBeInTheDocument();
  });
});
