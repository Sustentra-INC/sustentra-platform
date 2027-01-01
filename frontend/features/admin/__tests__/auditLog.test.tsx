/* @vitest-environment jsdom */
import { choose, optionsOf } from "../../s1/tests/dropdown";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { AuditLog } from "../AuditLog";

const flags = { newRequests: false };
vi.mock("../../s1/constants/features", async (actual) => ({
  ...(await actual<object>()),
  get SHOW_NEW_REQUESTS() {
    return flags.newRequests;
  },
}));

const fetchMock = vi.fn();

function page(items: object[], next_cursor: string | null) {
  return new Response(JSON.stringify({ items, next_cursor }), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

const EVENT = {
  id: "e1",
  event_type: "user_role_changed",
  created_at: "2026-10-01T12:00:00Z",
  actor: "Ann Admin",
  target: "Meg Member",
};

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

describe("AuditLog (COMP-002 contract)", () => {
  it("has no subtitle under its title", () => {
    fetchMock.mockResolvedValue(page([EVENT], null));
    render(<AuditLog orgId="o1" />);
    expect(screen.getByRole("heading", { name: "Audit log" }).parentElement?.textContent).toBe("Audit log");
  });

  it("offers the new Requests page's events in the filter only once that page is on", () => {
    fetchMock.mockImplementation(async () => page([EVENT], null));
    const offered = () => {
      const view = render(<AuditLog orgId="o1" />);
      const names = optionsOf(screen.getByRole("button", { name: /Filter by event type/ })).map((o) => o.label);
      view.unmount();
      return names.filter((n) => /^Inquiry:|^List suggested$|drafted$/.test(n));
    };
    expect(offered()).toEqual([]);
    flags.newRequests = true;
    expect(offered()).toHaveLength(10);
    flags.newRequests = false;
  });

  it("shows labelled events and loads the next page with the cursor", async () => {
    fetchMock
      .mockResolvedValueOnce(page([EVENT], "CURSOR1"))
      .mockResolvedValueOnce(page([{ ...EVENT, id: "e2", event_type: "user_invited", target: "Ivy" }], null));
    render(<AuditLog orgId="o1" />);

    await waitFor(() => expect(screen.getByText("Role changed")).toBeInTheDocument());
    expect(screen.getByText("Ann Admin")).toBeInTheDocument();
    expect(screen.getByText("Meg Member")).toBeInTheDocument();
    expect(String(fetchMock.mock.calls[0][0])).toContain("/api/v1/orgs/o1/audit-logs");

    fireEvent.click(screen.getByRole("button", { name: /load more/i }));
    await waitFor(() => expect(screen.getByText("User invited")).toBeInTheDocument());
    expect(String(fetchMock.mock.calls[1][0])).toContain("cursor=CURSOR1");
    expect(screen.queryByRole("button", { name: /load more/i })).not.toBeInTheDocument();
  });

  it("says a summary document's Accept and its undo as the Activity log does (PRO-62)", async () => {
    const meta = { target_type: "summary_document", role: "preparer" };
    const row = { ...EVENT, target: null, metadata: meta };
    fetchMock.mockResolvedValueOnce(
      page(
        [
          { ...row, id: "a", event_type: "signoff_signed" },
          { ...row, id: "b", event_type: "signoff_cancelled" },
          { ...row, id: "c", event_type: "signoff_signed", metadata: { ...meta, role: "reviewer" } },
        ],
        null,
      ),
    );
    render(<AuditLog orgId="o1" />);

    await waitFor(() => expect(screen.getByRole("cell", { name: "Document accepted" })).toBeInTheDocument());
    expect(screen.getByRole("cell", { name: "Document Accept undone" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "Signed off" })).toBeInTheDocument();
  });

  it("filters by the backend's event names", async () => {
    fetchMock.mockResolvedValue(page([], null));
    render(<AuditLog orgId="o1" />);
    await waitFor(() => expect(screen.getByText(/no events yet/i)).toBeInTheDocument());
    choose(screen.getByLabelText(/filter by event type/i), "user_deleted");
    await waitFor(() =>
      expect(String(fetchMock.mock.calls.at(-1)?.[0])).toContain("event_type=user_deleted"),
    );
  });

  it("reads review decisions in plain words", async () => {
    const types = ["review_value_accepted", "review_value_edited", "review_value_rejected", "review_value_more_evidence_requested"];
    fetchMock.mockResolvedValue(page(types.map((event_type, n) => ({ ...EVENT, id: `r${n}`, event_type })), null));
    render(<AuditLog orgId="o1" />);
    for (const label of ["Accepted a value", "Corrected a value", "Rejected a value", "Asked for more evidence"]) {
      await waitFor(() => expect(screen.getAllByText(label).length).toBeGreaterThan(0));
    }
  });

  it("reads workpaper downloads in plain words", async () => {
    const types = ["workpaper_exported", "workpaper_copy_downloaded"];
    fetchMock.mockResolvedValue(page(types.map((event_type, n) => ({ ...EVENT, id: `w${n}`, event_type })), null));
    render(<AuditLog orgId="o1" />);
    for (const label of ["Downloaded the workpaper", "Downloaded a saved workpaper"]) {
      await waitFor(() => expect(screen.getAllByText(label).length).toBeGreaterThan(0));
    }
  });
});

describe("AuditLog sign-in throttle (S-13)", () => {
  it("labels login_throttled and keeps account_locked for older rows", async () => {
    const types = ["login_throttled", "account_locked"];
    fetchMock.mockResolvedValue(page(types.map((event_type, n) => ({ ...EVENT, id: `t${n}`, event_type })), null));
    render(<AuditLog orgId="o1" />);
    await waitFor(() => expect(screen.getAllByText("Sign-in paused").length).toBeGreaterThan(0));
    expect(screen.getAllByText("Account locked").length).toBeGreaterThan(0);
  });

  it("filters by login_throttled", async () => {
    fetchMock.mockResolvedValue(page([], null));
    render(<AuditLog orgId="o1" />);
    await waitFor(() => expect(screen.getByText(/no events yet/i)).toBeInTheDocument());
    choose(screen.getByLabelText(/filter by event type/i), "login_throttled");
    await waitFor(() => expect(String(fetchMock.mock.calls.at(-1)?.[0])).toContain("event_type=login_throttled"));
  });
});
