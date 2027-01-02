/* @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ContactAccess } from "../components/ContactAccess";
import type { ContactPortal } from "../types/engagement";

// Invite and resend send email on a real server: every call is answered here.
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const portal = (status: ContactPortal["status"]): ContactPortal => ({ status, userId: null, invitedAt: null, lastLoginAt: null });
const contact = (status: ContactPortal["status"], email = "jo@client.test") => ({
  id: "c1", name: "Jo Park", email, company: "Client", portal: portal(status),
});

let calls: string[] = [];
let savedEmail = "jo@client.test";
let answer: (method: string, url: string) => Response;

beforeEach(() => {
  calls = [];
  savedEmail = "jo@client.test";
  answer = () => json({ contactId: "c1", portal: portal("invited") }, 201);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      calls.push(`${method} ${url}`);
      if (method === "GET") return json({ id: "E1", settings: { clientContacts: [{ id: "c1", email: savedEmail }] } });
      return answer(method, url);
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

const writes = () => calls.filter((c) => !c.startsWith("GET"));

describe("portal access on Engagement setup", () => {
  it("gives access once and then offers sending again and removing", async () => {
    render(<ContactAccess engagementId="E1" contact={contact("none")} />);
    expect(screen.getByText("No portal access")).toBeInTheDocument();
    const give = screen.getByRole("button", { name: "Give access: Jo Park" });
    fireEvent.click(give);
    fireEvent.click(give);
    expect(await screen.findByText("Invite sent to jo@client.test.")).toBeInTheDocument();
    expect(writes()).toEqual(["POST /api/v1/engagements/E1/client-contacts/c1/invite"]);
    expect(screen.getByRole("button", { name: "Send invite again: Jo Park" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove access: Jo Park" })).toBeInTheDocument();
  });

  it("sends nothing while the email on screen is not the saved one", async () => {
    savedEmail = "old@client.test";
    render(<ContactAccess engagementId="E1" contact={contact("none")} />);
    fireEvent.click(screen.getByRole("button", { name: "Give access: Jo Park" }));
    expect(await screen.findByText(/email is not saved yet/)).toBeInTheDocument();
    expect(writes()).toEqual([]);
  });

  it("asks before removing access", async () => {
    answer = () => new Response(null, { status: 204 });
    render(<ContactAccess engagementId="E1" contact={contact("active")} />);
    fireEvent.click(screen.getByRole("button", { name: "Remove access: Jo Park" }));
    expect(writes()).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Remove access" }));
    await waitFor(() => expect(screen.getByText("Access removed")).toBeInTheDocument());
    expect(writes()).toEqual(["DELETE /api/v1/engagements/E1/client-contacts/c1/access"]);
  });

  it("words a refusal", async () => {
    answer = () => json({ detail: "email_is_team_user" }, 409);
    render(<ContactAccess engagementId="E1" contact={contact("none")} />);
    fireEvent.click(screen.getByRole("button", { name: "Give access: Jo Park" }));
    expect(await screen.findByText(/belongs to a team user/)).toBeInTheDocument();
    expect(screen.getByText("No portal access")).toBeInTheDocument();
  });
});
