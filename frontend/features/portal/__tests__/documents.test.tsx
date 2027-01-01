/* @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { PortalApp } from "../PortalApp";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const eng = (id: string, name: string) => ({
  id, name, clientName: name, periodStart: "2031-01-01", periodEnd: "2031-12-31", status: "active", auditorName: "Audit", lastDoneAt: null,
});
const LINE = { id: "L1", title: "Electricity bills, Alder Mill", period: "Jan to Dec 2031", due: "2031-01-15", message: "Please send <b>all</b> bills.", files: [] };
const pdf = (name: string) => new File(["%PDF"], name, { lastModified: 1 });

let calls: { url: string; init?: RequestInit }[] = [];
let lines: Record<string, object[]>;
let upload: () => Response | Promise<Response>;
let listFails = false;
const nav = vi.fn();

beforeEach(() => {
  calls = [];
  lines = { E1: [LINE], E2: [] };
  upload = () => json({ items: [] }, 201);
  listFails = false;
  nav.mockClear();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const e = url.includes("/E2/") ? "E2" : "E1";
    if (url.endsWith("/auth/me")) return json({ email: "c@x.test" });
    if (url.endsWith("/portal/engagements")) return json({ items: [eng("E1", "Alder"), eng("E2", "Birch")] });
    if (url.endsWith("/requests")) return json({ groups: [] });
    if (url.endsWith("/inquiry")) return listFails ? json({ detail: "boom" }, 500) : json({ items: lines[e] });
    if (url.endsWith("/uploads")) return upload();
    if (url.includes("notifications")) return json({ items: [], unreadCount: 0 });
    throw new TypeError("no answer");
  }));
});
afterEach(() => {
  vi.unstubAllGlobals();
  window.sessionStorage.clear();
});

const show = (ask: string | null = null) =>
  render(<PortalApp email="c@x.test" initialEngagementId="E1" initialAskId={ask} navigate={nav} />);
const uploads = () => calls.filter((c) => c.url.endsWith("/uploads"));
const field = (i: number, name: string) => (uploads()[i].init!.body as FormData).get(name);
const pick = (files: File[]) => fireEvent.change(screen.getByTestId("document-files"), { target: { files } });
const row = () => screen.findByRole("button", { name: /Electricity bills, Alder Mill.*Jan to Dec 2031/ });

describe("documents asked for", () => {
  it("lists them with the due date as written, and uploads to the one that is open", async () => {
    upload = () => {
      lines.E1 = [{ ...LINE, files: [{ name: "power.pdf", uploadedAt: "2031-01-09T09:49:00.000Z" }] }];
      return json({ items: [{ name: "power.pdf" }] }, 201);
    };
    show();
    expect(await row()).toHaveTextContent("Due 15 Jan 2031");
    fireEvent.click(await row());
    await screen.findByRole("heading", { name: LINE.title });
    expect(screen.getByText("Please send <b>all</b> bills.")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/Missing/);
    pick([pdf("power.pdf")]);
    expect(await screen.findByText("Uploaded")).toBeInTheDocument();
    expect(field(0, "inquiry_line_id")).toBe("L1");
    // Once the list is read again the file is on it, and is still shown once.
    await waitFor(() => expect(calls.filter((c) => c.url.endsWith("/inquiry")).length).toBeGreaterThan(1));
    await new Promise((done) => setTimeout(done, 20));
    expect(screen.getAllByText("power.pdf")).toHaveLength(1);
    expect(screen.queryByRole("heading", { name: "Your files" })).toBeNull();
    expect(document.body.textContent).not.toMatch(/Missing|complete/i);
    expect(window.location.search).toContain("ask=doc%3AL1");
  });

  it("sends a general upload with no document", async () => {
    show();
    await row();
    fireEvent.change(screen.getByTestId("upload-files"), { target: { files: [pdf("other.pdf")] } });
    await waitFor(() => expect(uploads()).toHaveLength(1));
    expect(field(0, "inquiry_line_id")).toBeNull();
  });

  it("never shows a failed read as an empty list", async () => {
    listFails = true;
    show();
    expect(await screen.findByText("Couldn't load your documents.")).toBeInTheDocument();
    listFails = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await row()).toBeInTheDocument();
  });

  it("never says uploaded for a document no longer asked for, and lets the file go", async () => {
    upload = () => {
      lines.E1 = [];
      return json({ detail: "line_not_found" }, 404);
    };
    show("doc:L1");
    await screen.findByRole("heading", { name: LINE.title });
    pick([pdf("power.pdf")]);
    expect(await screen.findByText("That document is no longer asked for.")).toBeInTheDocument();
    expect(screen.queryByText("Uploaded")).toBeNull();
    fireEvent.click(screen.getAllByRole("button", { name: /^Remove .*power\.pdf/ })[0]);
    expect(screen.queryByText(/power\.pdf/)).toBeNull();
  });

  it("tells a failed upload after moving to another engagement, and keeps the file with its document", async () => {
    let fail: () => void = () => {};
    upload = () => new Promise((_, reject) => { fail = () => reject(new TypeError("offline")); });
    show("doc:L1");
    await screen.findByRole("heading", { name: LINE.title });
    pick([pdf("power.pdf")]);
    await waitFor(() => expect(uploads()).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: /Engagement/ }));
    fireEvent.click(screen.getByRole("option", { name: /Birch/ }));
    await waitFor(() => expect(window.location.search).toBe("?e=E2"));
    fail();
    const notice = await screen.findByRole("button", { name: /^Alder · Electricity bills, Alder Mill · power\.pdf: Not uploaded/ });
    upload = () => json({ items: [] }, 201);
    fireEvent.click(notice);
    await screen.findByRole("heading", { name: LINE.title });
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByText("Uploaded");
    expect(uploads()[1].url).toContain("/E1/");
    expect(field(1, "inquiry_line_id")).toBe("L1");
    expect(field(1, "client_upload_id")).toBe(field(0, "client_upload_id"));
  });

  it("keeps the upload's id over a sign-in, so the same file cannot be stored twice", async () => {
    upload = () => json({ detail: "Not authenticated" }, 401);
    const first = show("doc:L1");
    await screen.findByRole("heading", { name: LINE.title });
    pick([pdf("power.pdf")]);
    await waitFor(() => expect(nav).toHaveBeenCalled());
    expect(decodeURIComponent(nav.mock.calls[0][0])).toContain("doc");
    first.unmount();
    upload = () => json({ items: [] }, 201);
    show("doc:L1");
    await screen.findByRole("heading", { name: LINE.title });
    expect(screen.getByText(/Not uploaded/, { selector: "span[role=alert]" })).toBeInTheDocument();
    pick([pdf("power.pdf")]);
    await screen.findByText("Uploaded");
    expect(field(1, "client_upload_id")).toBe(field(0, "client_upload_id"));
  });

  it("keeps files of an earlier visit under Your files, beside one sent now under the same name", async () => {
    lines.E1 = [{ ...LINE, files: [{ name: "power.pdf", uploadedAt: "2031-01-02T09:00:00.000Z" }] }];
    upload = () => {
      lines.E1 = [{ ...LINE, files: [...(lines.E1[0] as typeof LINE & { files: object[] }).files, { name: "power.pdf", uploadedAt: "2031-01-09T09:49:00.000Z" }] }];
      return json({ items: [{ name: "power.pdf" }] }, 201);
    };
    show("doc:L1");
    await screen.findByRole("heading", { name: "Your files" });
    pick([pdf("power.pdf")]);
    await screen.findByText("Uploaded");
    await waitFor(() => expect(calls.filter((c) => c.url.endsWith("/inquiry")).length).toBeGreaterThan(1));
    await new Promise((done) => setTimeout(done, 20));
    expect(screen.getAllByText("power.pdf")).toHaveLength(2);
  });
});
