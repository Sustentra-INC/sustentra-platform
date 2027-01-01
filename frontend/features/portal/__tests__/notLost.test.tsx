/* @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { PortalApp } from "../PortalApp";
import { ContactAccess } from "../../s1/components/ContactAccess";
const json = (b: unknown, s = 200, h = {}) => new Response(JSON.stringify(b), { status: s, headers: h });
const eng = (id: string, name: string) => ({ id, name, clientName: name, periodStart: "2025-01-01", periodEnd: "2025-12-31", status: "active", auditorName: "Audit", lastDoneAt: null });
const req = (id: string, t: string) => ({ id, requestNumber: 1, title: t, text: "t", type: "missing_document", status: "requested", createdAt: "2026-11-28T10:00:00.000Z", sentAt: "2026-11-28T10:05:00.000Z", replyCount: 0 });
/* eslint-disable @typescript-eslint/no-explicit-any */
let calls: any[] = []; let over: any; let engs: any[];
beforeEach(() => { calls = []; over = () => undefined; engs = [eng("E1", "Kent"), eng("E2", "Dover")];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: any) => { calls.push({ url, init }); const o = await over(url, init); if (o) return o;
    if (url.endsWith("/auth/me")) return json({ email: "c@x.t" });
    if (url.endsWith("/portal/engagements")) return json({ items: engs });
    const e = url.includes("/E1/") ? "E1" : "E2";
    if (url.endsWith("/requests")) return json({ groups: [{ key: "g", label: "Gas", requests: [req("ASK-1", e + " one"), req("ASK-2", e + " two")] }] });
    if (url.endsWith("/inquiry")) return json({ items: [] });
    if (url.endsWith("/thread")) return json({ request: req(url.includes("ASK-1") ? "ASK-1" : "ASK-2", e), replies: [] });
    if (url.includes("notifications")) return json({ items: [], unreadCount: 0 }); throw new TypeError("net"); })); });
afterEach(() => {
  vi.unstubAllGlobals();
  window.sessionStorage.clear();
});
const nav = vi.fn();
beforeEach(() => nav.mockClear());
const show = (e: string | null = null, a: string | null = null) => render(<PortalApp email="c@x.t" initialEngagementId={e} initialAskId={a} navigate={nav} />);
describe("nothing typed or sent is lost (review of piece 1)", () => {
  it("A draft kept when switching request and back", async () => {
    show("E1", "ASK-1"); fireEvent.change(await screen.findByLabelText("Your reply"), { target: { value: "long draft" } });
    fireEvent.click(screen.getByRole("button", { name: /E1 two/ })); await screen.findByLabelText("Your reply");
    fireEvent.click(screen.getByRole("button", { name: /E1 one/ }));
    expect(await screen.findByLabelText("Your reply")).toHaveValue("long draft");
  });
  it("B failed send after switching is told to the client", async () => {
    let fail: any; over = (u: string) => u.endsWith("/replies") ? new Promise((_, r) => { fail = () => r(new TypeError("timeout")); }) : undefined;
    show("E1", "ASK-1"); fireEvent.change(await screen.findByLabelText("Your reply"), { target: { value: "with files" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" })); await waitFor(() => expect(fail).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: /E1 two/ })); await screen.findByLabelText("Your reply");
    await act(async () => { fail(); }); await new Promise((r) => setTimeout(r, 50));

    // Shown on its own request, and on the screen the client is on, leading back to the reply.
    expect(screen.getByRole("button", { name: /E1 one.*Missing document.*That didn't go through/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^E1 one: That didn't go through/ })); const b = await screen.findByLabelText("Your reply");

    expect((b as any).value === "with files" || /didn't go through/.test(document.body.textContent!)).toBe(true);
  });
  it("C upload failing after engagement switch is told", async () => {
    let fail: any; over = (u: string) => u.endsWith("/uploads") ? new Promise((_, r) => { fail = () => r(new TypeError("x")); }) : undefined;
    show("E1"); await screen.findByText("E1 one");
    fireEvent.change(screen.getByTestId("upload-files"), { target: { files: [new File(["%PDF"], "a.pdf")] } }); await waitFor(() => expect(fail).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: /Engagement/ }));
    fireEvent.click((await screen.findAllByRole("option")).find((o) => /Dover/.test(o.textContent!))!); await screen.findByText("E2 one");
    await act(async () => { fail(); }); await new Promise((r) => setTimeout(r, 50));
    expect(document.body.textContent).toMatch(/Not uploaded/);
  });
  it("D default engagement: sign-in link keeps the engagement", async () => {
    let out = false; over = () => out ? json({ detail: "Not authenticated" }, 401) : undefined;
    show(); fireEvent.click(await screen.findByRole("button", { name: /E1 one/ })); const b = await screen.findByLabelText("Your reply");
    out = true; fireEvent.change(b, { target: { value: "x" } }); fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(nav).toHaveBeenCalled());
    expect(decodeURIComponent(nav.mock.calls[0][0])).toContain("e=E1");
  });
  it("E default engagement revoked: other engagement's same-id request is not opened", async () => {
    let gone = false; over = (u: string) => gone && u.includes("/E1/") ? json({ detail: "engagement_not_found" }, 404) : undefined;
    show(); fireEvent.click(await screen.findByRole("button", { name: /E1 one/ })); const b = await screen.findByLabelText("Your reply");
    gone = true; engs = [eng("E2", "Dover")]; fireEvent.change(b, { target: { value: "x" } }); fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("E2 one"); await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByLabelText("Your reply")).toBeNull();
  });
  it("F Done with a failed upload does not say all received", async () => {
    over = (u: string) => u.endsWith("/uploads") ? json({ detail: "upload_failed" }, 503) : u.endsWith("/done") ? json({ doneAt: "2026-12-31T10:00:00Z" }) : undefined;
    show("E1"); await screen.findByText("E1 one"); fireEvent.change(screen.getByTestId("upload-files"), { target: { files: [new File(["%PDF"], "a.pdf")] } });
    await screen.findByText(/Not uploaded/); fireEvent.click(screen.getByRole("button", { name: "Done" })); await new Promise((r) => setTimeout(r, 80));
    expect(document.body.textContent).not.toMatch(/All files received/);
  });
  it("G setup note does not stay under another contact", async () => {
    const c = (id: string, email: string) => ({ id, name: id, email, company: "", portal: { status: "none" as const, userId: null, invitedAt: null, lastLoginAt: null } });
    over = (u: string, i: any) => i?.method === "POST" ? json({ portal: { status: "invited" } }, 201) : json({ settings: { clientContacts: [{ id: "c1", email: "a@x.t" }] } });
    const r = render(<ContactAccess engagementId="E1" contact={c("c1", "a@x.t")} />); fireEvent.click(screen.getByRole("button", { name: /Give/ })); await screen.findByText(/Invite sent/);
    r.rerender(<ContactAccess engagementId="E2" contact={c("c9", "b@x.t")} />); expect(screen.queryByText(/Invite sent/)).toBeNull();
  });

  const replies = () => calls.filter((c) => c.url.endsWith("/replies"));
  const key = (c: any) => (c.init.headers as Headers).get("Idempotency-Key");
  const type = async (value: string) => fireEvent.change(await screen.findByLabelText("Your reply"), { target: { value } });
  const send = () => fireEvent.click(screen.getByRole("button", { name: "Send" }));
  const warns = () => {
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  };
  const reply = (more: object) => ({ id: "r", kind: "client", authorName: "Me", mine: true, body: "ok", createdAt: "2026-11-29T10:00:00.000Z", files: [], ...more });

  it("sends the same words under the same key after an unclear failure, even retyped", async () => {
    over = (u: string) => (u.endsWith("/replies") ? Promise.reject(new TypeError("offline")) : undefined);
    show("E1", "ASK-1");
    await type("here it is");
    send();
    await waitFor(() => expect(replies()).toHaveLength(1));
    await waitFor(() => expect(screen.getByRole("button", { name: "Send" })).toBeEnabled());
    await type("");
    await type("here it is");
    send();
    await waitFor(() => expect(replies()).toHaveLength(2));
    expect(key(replies()[1])).toBe(key(replies()[0]));
  });

  it("warns before leaving with a draft, and not otherwise", async () => {
    show("E1", "ASK-1");
    await screen.findByLabelText("Your reply");
    expect(warns()).toBe(false);
    await type("half written");
    expect(warns()).toBe(true);
    await type("");
    expect(warns()).toBe(false);
  });

  it("keeps the text over a sign-in in this tab only, and clears it on sign-out", async () => {
    let out = false;
    over = (u: string) => (out && u.endsWith("/replies") ? json({ detail: "Not authenticated" }, 401) : u.endsWith("/logout") ? json({}) : undefined);
    const first = show("E1", "ASK-1");
    await type("kept words");
    fireEvent.change(screen.getByTestId("reply-files"), { target: { files: [new File(["%PDF"], "a.pdf")] } });
    out = true;
    send();
    await waitFor(() => expect(nav).toHaveBeenCalled());
    expect(warns()).toBe(false);
    expect(nav.mock.calls[0][0]).not.toMatch(/kept/);
    first.unmount();
    out = false;
    show("E1", "ASK-1");
    expect(await screen.findByLabelText("Your reply")).toHaveValue("kept words");
    expect(screen.getByText("Attach your files again.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Sign out" })[1]); // it asks first: there is a draft
    await waitFor(() => expect(nav).toHaveBeenCalledTimes(2));
    expect(window.sessionStorage.length).toBe(0);
  });

  it("does not show one client's draft to another in the same tab", async () => {
    const first = show("E1", "ASK-1");
    await type("private");
    first.unmount();
    render(<PortalApp email="other@x.t" initialEngagementId="E1" initialAskId="ASK-1" navigate={nav} />);
    expect(await screen.findByLabelText("Your reply")).toHaveValue("");
  });

  it("does not open a request named without its engagement", async () => {
    show(null, "ASK-1");
    await screen.findByText("E1 one");
    expect(screen.queryByLabelText("Your reply")).toBeNull();
  });

  it("calls only another person's message theirs", async () => {
    over = (u: string) =>
      u.endsWith("/requests")
        ? json({ groups: [{ key: "g", label: "Gas", requests: [{ ...req("ASK-1", "Shared"), replyCount: 1 }] }] })
        : u.endsWith("/thread")
          ? json({ request: req("ASK-1", "Shared"), replies: [reply({ authorName: "Sam Colleague", mine: false })] })
          : undefined;
    show("E1");
    expect(await screen.findByText("Last message: Sam Colleague")).toBeInTheDocument();
    expect(screen.queryByText("Last message: yours")).toBeNull();
  });

  it("reads only that conversation again after a reply", async () => {
    over = (u: string) => (u.endsWith("/replies") ? json(reply({}), 201) : undefined);
    show("E1", "ASK-1");
    await type("ok");
    const before = calls.length;
    send();
    await screen.findByText("Last message: yours");
    await waitFor(() => expect(calls.slice(before).map((c) => c.url.replace(/.*(requests|auth)\//, ""))).toEqual(["me", "ASK-1/replies", "ASK-1/thread"]));
  });

  it("fails one preview page without spoiling the rest", async () => {
    over = (u: string) =>
      u.endsWith("/thread")
        ? json({ request: req("ASK-1", "Shared"), replies: [reply({ files: [{ id: "f", name: "long.pdf", type: "application/pdf", size: 10, pageCount: 3 }] })] })
        : undefined;
    show("E1", "ASK-1");
    fireEvent.click(await screen.findByRole("button", { name: "Preview long.pdf" }));
    fireEvent.error(screen.getByAltText("long.pdf 2"));
    expect(screen.getByAltText("long.pdf 1")).toBeInTheDocument();
    expect(screen.getByAltText("long.pdf 3")).toBeInTheDocument();
    expect(screen.getAllByText("That file couldn't be opened. Try again.")).toHaveLength(1);
  });

  const refuse = (code: string, status: number) => (u: string) => (u.endsWith("/replies") ? json({ detail: code }, status) : undefined);
  const signOut = () => fireEvent.click(screen.getAllByRole("button", { name: "Sign out" })[0]);

  it("lets a reply that can never be sent be dismissed, and stops warning", async () => {
    over = refuse("request_withdrawn", 409);
    show("E1", "ASK-1");
    await type("too late");
    send();
    await waitFor(() => expect(replies()).toHaveLength(1));
    fireEvent.click(await screen.findByRole("button", { name: /E1 two/ }));
    fireEvent.click(await screen.findByRole("button", { name: /^Remove E1 one/ }));
    expect(screen.queryByRole("button", { name: /^E1 one:/ })).toBeNull();
    expect(warns()).toBe(false);
  });

  it("offers the same when access to the engagement is removed", async () => {
    over = (u: string) => {
      if (!u.endsWith("/replies")) return undefined;
      engs = [eng("E2", "Dover")];
      return json({ detail: "engagement_not_found" }, 404);
    };
    show("E1", "ASK-1");
    await type("no way in");
    send();
    fireEvent.click(await screen.findByRole("button", { name: /^Remove Kent · E1 one/ }));
    expect(warns()).toBe(false);
  });

  it("forgets the typed text when a team user's session has replaced the client's", async () => {
    over = refuse("not_found", 404);
    show("E1", "ASK-1");
    await type("client words");
    send();
    await waitFor(() => expect(nav).toHaveBeenCalledWith("/"));
    expect(window.sessionStorage.length).toBe(0);
    expect(warns()).toBe(false);
  });

  it("sends nothing once someone else is signed in", async () => {
    over = (u: string) => (u.endsWith("/auth/me") ? json({ email: "someone@else.t" }) : undefined);
    show("E1", "ASK-1");
    await type("mine only");
    send();
    await waitFor(() => expect(nav).toHaveBeenCalledWith("/portal"));
    fireEvent.change(screen.getByTestId("upload-files"), { target: { files: [new File(["%PDF"], "a.pdf")] } });
    await new Promise((r) => setTimeout(r, 30));
    expect(calls.filter((c) => c.init?.method === "POST")).toHaveLength(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("asks before signing out over unsent work, and not otherwise", async () => {
    over = (u: string) => (u.endsWith("/logout") ? json({}) : undefined);
    show("E1", "ASK-1");
    await type("unsent");
    signOut();
    expect(screen.getByRole("dialog")).toHaveTextContent("What you haven't sent will be lost.");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByLabelText("Your reply")).toHaveValue("unsent");
    expect(calls.some((c) => c.url.endsWith("/logout"))).toBe(false);
    await type("");
    signOut();
    await waitFor(() => expect(nav).toHaveBeenCalled());
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("reads the list again for a notification on an engagement given since the page loaded", async () => {
    engs = [eng("E1", "Kent")];
    over = (u: string) =>
      u.includes("notifications")
        ? json({ items: [{ id: "n", title: "New work", engagementId: "E2", askId: "ASK-2", readAt: "x", createdAt: "2026-11-30T10:00:00.000Z" }], unreadCount: 0 })
        : undefined;
    show("E1", "ASK-1");
    await screen.findByRole("heading", { name: "E1 one" });
    engs = [eng("E1", "Kent"), eng("E2", "Dover")];
    fireEvent.click(screen.getByRole("button", { name: "Notifications" }));
    fireEvent.click(await screen.findByRole("button", { name: /New work/ }));
    expect(await screen.findByRole("heading", { name: "E2 two" })).toBeInTheDocument();
    expect(screen.queryByText("You no longer have access to that engagement.")).toBeNull();
    expect(calls.some((c) => c.url.includes("/E1/requests/ASK-2"))).toBe(false);
  });
});
