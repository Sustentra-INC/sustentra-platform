/* @vitest-environment jsdom */
/* PRO-98 review: a row's action changes the screen before it is saved, so the tree is read again once the save answers. */
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { BackendDocumentLike } from "../adapters/evidenceAdapter";
import { S1WorkpaperApp } from "../pages/S1WorkpaperApp";
import { treeOfDocuments } from "./treeOfDocuments";

const USER = { email: "m.osei@example.com", firstName: "Mary", role: "org_member" as const, orgSlug: "acme" };
const ENGAGEMENT = {
  id: "ENG-1", org_id: "ORG-1", name: "FY2025 inventory", client_name: "Acme Foods", reporting_period_start: "2025-01-01",
  reporting_period_end: "2025-12-31", status: "active", settings: {}, created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z",
};
const STORED: BackendDocumentLike = {
  document_id: "DOC-1", file_name: "gas_jan.pdf", mime_type: "application/pdf", uploaded_by: "m.osei@example.com",
  uploaded_at: "2026-10-28T10:00:00Z", processing_status: "completed",
};

const OTHER: BackendDocumentLike = { ...STORED, document_id: "DOC-2", file_name: "gas_feb.pdf" };

/** What the server holds: the withdrawal reaches the tree only once its save has answered. */
let withdrawn = false;
let answer: () => void = () => undefined;
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const path = String(input).replace(/^\/api\/v1/, "");
  if (path === "/auth/me") return json(200, { email: USER.email, role: USER.role });
  if (path === "/engagements") return json(200, { items: [ENGAGEMENT] });
  if (path === "/engagements/ENG-1/documents") return json(200, { items: [STORED, OTHER] });
  if (path === "/engagements/ENG-1/processing-runs") return json(200, { engagement_id: "ENG-1", items: [] });
  if (path === "/engagements/ENG-1/workpaper-items") return json(200, { items: [] });
  if (path.startsWith("/engagements/ENG-1/workpaper-items/") && init?.method === "PUT") {
    const payload = JSON.parse(String(init.body)).payload;
    return new Promise<Response>((resolve) => {
      answer = () => {
        withdrawn = true;
        resolve(json(200, { payload }));
      };
    });
  }
  if (path.startsWith("/engagements/ENG-1/evidence-tree")) return json(200, treeOfDocuments(withdrawn ? [OTHER] : [STORED, OTHER]));
  if (path === "/engagements/ENG-1/documents/review-state") return json(200, { engagement_id: "ENG-1", items: [] });
  return json(404, { detail: "Not found." });
});

const settle = async () => {
  for (let i = 0; i < 12; i += 1) await act(async () => void (await new Promise((done) => setTimeout(done, 0))));
};

beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

it("reads the tree again when a row's Withdraw is saved after the first read", { timeout: 30_000 }, async () => {
  render(<S1WorkpaperApp user={USER} />);
  await settle();
  fireEvent.click(document.querySelector('.s1-side__item[title="Supporting documents"]') as HTMLElement);
  await settle();
  if (!screen.queryByRole("button", { name: "gas_jan.pdf" })) fireEvent.click(screen.getByRole("button", { name: "Expand all" }));
  fireEvent.click(screen.getByRole("button", { name: "Actions for gas_jan.pdf" }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Withdraw" }));
  fireEvent.click(screen.getByRole("button", { name: "Withdraw" }));
  await settle();
  expect(screen.getByRole("button", { name: "gas_jan.pdf" })).toBeInTheDocument(); // read before the save answered
  await act(async () => answer());
  await settle();
  expect(screen.queryByRole("button", { name: "gas_jan.pdf" })).toBeNull();
});
