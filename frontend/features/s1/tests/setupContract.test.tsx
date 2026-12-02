/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../../../lib/api";
// The demo backend registers its routes from its index; load it before one of its modules.
import { demoApi } from "../demo-backend";
import { DEMO_ORG_ID } from "../demo-backend/engagement";
import { setDemoEngagement } from "../demo-backend/state";
import {
  adoptSavedEntries,
  engagementFromBackend,
  engagementToBackend,
  setupSaveError,
  setupSavePayload,
  type BackendEngagement,
} from "../api/engagements";
import { SetupScreen } from "../components/SetupScreen";
import type { SetupSaveInfo } from "../components/SetupSaveStatus";
import type { TeamDirectory } from "../components/TeamMemberPicker";
import { engagementConfig } from "../fixtures/engagementConfig";
import type { EngagementConfig } from "../types";

const ROW: BackendEngagement = {
  id: "ENG-1",
  org_id: "org-1",
  name: "FY2025 Acme",
  client_name: "Acme",
  reporting_period_start: "2025-01-01",
  reporting_period_end: "2025-12-31",
  status: "active",
  settings: {
    facilities: [],
    regulation: "California Senate Bill 253",
    futureKey: { kept: true },
    evidenceLines: [{ key: "x" }],
    requestCategories: [{ id: "cat-1" }],
    materialityThreshold: "7.5%",
    materialityThresholdPct: 7.5,
    clientContact: { name: "Dana Ortiz", email: "dana@acme.com", company: "Acme" },
    clientContacts: [{ id: "a".repeat(32), name: "Dana Ortiz", email: "dana@acme.com", company: "Acme", title: "Controller", phone: "555-0100" }],
    engagementTeam: [{ id: "b".repeat(32), name: "Claire Quinn", initials: "CQ", initialsDerived: true, title: "Reviewer", login: "claire@acme.com" }],
  },
  created_at: "2026-11-01T10:00:00Z",
  updated_at: "2026-11-20T10:00:00Z",
};

describe("Setup on the contract: what a save sends", () => {
  it("sends the complete settings of the last answer with the edit applied, entries with their ids", () => {
    const config = engagementFromBackend(ROW);
    expect(config.materialityThreshold).toBe("7.5%");
    expect(config.clientContacts?.[0].id).toBe("a".repeat(32));
    const edited: EngagementConfig = {
      ...config,
      clientContacts: [...config.clientContacts!, { name: "Marco Ruiz", email: "marco@acme.com", company: "Acme", title: "CFO", phone: "555-0101" }],
    };
    const { settings } = engagementToBackend(edited, ROW.settings);
    // A key the page doesn't know goes back as it came; server-owned and derived keys are left to the server.
    expect(settings.futureKey).toEqual({ kept: true });
    expect(settings).not.toHaveProperty("evidenceLines");
    expect(settings).not.toHaveProperty("requestCategories");
    expect(settings).not.toHaveProperty("materialityThresholdPct");
    expect(settings.clientContacts).toEqual([
      ROW.settings.clientContacts && (ROW.settings.clientContacts as unknown[])[0],
      { name: "Marco Ruiz", email: "marco@acme.com", company: "Acme", title: "CFO", phone: "555-0101" },
    ]);
    expect(settings.clientContact).toEqual({ name: "Dana Ortiz", email: "dana@acme.com", company: "Acme" });
    expect((settings.engagementTeam as { id: string }[])[0].id).toBe("b".repeat(32));
  });

  it("keeps a new contact without a name or email on the page and says why", () => {
    const config = engagementFromBackend(ROW);
    const typing = { ...config, clientContacts: [...config.clientContacts!, { name: "Marco", email: "", company: "" }] };
    expect((engagementToBackend(typing, ROW.settings).settings.clientContacts as unknown[]).length).toBe(1);
    expect(setupSavePayload(typing, config).problems.contacts).toBe("A new contact needs a name and an email.");
    // A blank row just added is not a problem yet.
    const blank = { ...config, clientContacts: [...config.clientContacts!, { name: "", email: "", company: "" }] };
    expect(setupSavePayload(blank, config).problems).toEqual({});
  });

  it("takes the ids the server gave new entries while newer edits wait", () => {
    const local: EngagementConfig = {
      ...engagementFromBackend(ROW),
      clientContacts: [{ name: "Dana Ortiz", email: "Dana@acme.com ", company: "Acme" }],
      engagementTeam: [{ name: "Claire Quinn", login: "claire@acme.com", title: "Reviewer typing" }],
    };
    const adopted = adoptSavedEntries(local, ROW);
    expect(adopted.clientContacts?.[0]).toMatchObject({ id: "a".repeat(32), email: "Dana@acme.com " });
    expect(adopted.engagementTeam?.[0]).toMatchObject({ id: "b".repeat(32), initials: "CQ", initialsDerived: true, title: "Reviewer typing" });
  });

  it("reads a refused save's code as a message and the place it shows", () => {
    const refused = (detail: unknown) => new ApiError(422, typeof detail === "string" ? detail : "x", { detail }, null);
    expect(setupSaveError(refused("invalid_materiality"))?.place).toBe("materiality");
    expect(setupSaveError(refused("contact_email_duplicate"))).toEqual({ place: "contact-email", message: "Another contact already has this email." });
    expect(setupSaveError(refused("team_user_not_in_org"))?.place).toBe("team");
    expect(setupSaveError(refused("settings_too_large"))?.place).toBe("page");
    expect(setupSaveError(refused("reporting_period_end must not be before reporting_period_start"))?.place).toBe("period");
    expect(setupSaveError(new ApiError(409, "x", {}, null))).toBeNull();
  });
});

describe("the demo backend answers Setup's routes as staging does", () => {
  it("GET one engagement in its read view, PATCH gives ids and initials, refuses with the same codes", async () => {
    setDemoEngagement(engagementConfig);
    const row = await demoApi<BackendEngagement>(`/engagements/${engagementConfig.engagementId}`);
    const contacts = row.settings.clientContacts as { id: string }[];
    expect(contacts[0].id).toMatch(/^[0-9a-f]{32}$/);
    expect(row.settings.materialityThresholdPct).toBe(5);
    expect((row.settings.engagementTeam as { id: string; initials: string }[]).every((m) => m.id && m.initials)).toBe(true);

    const config = engagementFromBackend(row);
    const added: EngagementConfig = {
      ...config,
      clientContacts: [...config.clientContacts!, { name: "Ana Lee", email: "ana@cascade.test", company: "Cascade", title: "Controller", phone: "555-0102" }],
      engagementTeam: [...config.engagementTeam!, { name: "Priya Natarajan", login: "priya.natarajan@cascade-assurance.test" }],
      materialityThreshold: "7.5%",
    };
    const saved = await demoApi<BackendEngagement>(`/engagements/${config.engagementId}`, { method: "PATCH", body: engagementToBackend(added, row.settings) });
    const back = engagementFromBackend(saved);
    expect(back.clientContacts?.at(-1)).toMatchObject({ name: "Ana Lee", title: "Controller", phone: "555-0102" });
    expect(back.clientContacts?.at(-1)?.id).toMatch(/^[0-9a-f]{32}$/);
    expect(back.engagementTeam?.at(-1)).toMatchObject({ initials: "PN", initialsDerived: true });
    expect(back.materialityThreshold).toBe("7.5%");

    const bad = { ...back, clientContacts: [...back.clientContacts!, { name: "Dup", email: "ANA@cascade.test", company: "" }] };
    await expect(demoApi(`/engagements/${config.engagementId}`, { method: "PATCH", body: engagementToBackend(bad, saved.settings) })).rejects.toMatchObject({ status: 422, detail: "contact_email_duplicate" });
    await expect(demoApi("/engagements/nope")).rejects.toMatchObject({ status: 404 });
    setDemoEngagement(engagementConfig);
  });

  it("answers the member directory, searched with q", async () => {
    const all = await demoApi<{ items: { name: string }[] }>(`/orgs/${DEMO_ORG_ID}/members`);
    expect(all.items.length).toBeGreaterThan(1);
    const some = await demoApi<{ items: { name: string }[] }>(`/orgs/${DEMO_ORG_ID}/members?q=priya`);
    expect(some.items.map((m) => m.name)).toEqual(["Priya Natarajan"]);
  });
});

function Harness({ save, readOnly, directory, initial = engagementConfig, onChange = vi.fn() }: {
  save?: SetupSaveInfo;
  readOnly?: boolean;
  directory?: TeamDirectory;
  initial?: EngagementConfig;
  onChange?: (next: EngagementConfig) => void;
}) {
  const [engagement, setEngagement] = useState(initial);
  return (
    <SetupScreen
      engagement={engagement}
      onChange={(next) => {
        setEngagement(next);
        onChange(next);
      }}
      inScopeFields={[]}
      onInScopeChange={vi.fn()}
      save={save}
      readOnly={readOnly}
      teamDirectory={directory}
    />
  );
}

const info = (over: Partial<SetupSaveInfo> = {}): SetupSaveInfo => ({ state: "idle", savedAt: null, problems: {}, message: null, onSaveNow: vi.fn(), ...over });

describe("Engagement setup on the contract", () => {
  it("edits a contact's title and phone on the row's second line", () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    fireEvent.change(screen.getAllByLabelText("Title")[0], { target: { value: "Controller" } });
    fireEvent.change(screen.getAllByLabelText("Phone")[0], { target: { value: "555-0100" } });
    expect(onChange.mock.calls.at(-1)?.[0].clientContacts[0]).toMatchObject({ title: "Controller", phone: "555-0100" });
  });

  it("stops adding contacts at 25", () => {
    const many = Array.from({ length: 25 }, (_, i) => ({ name: `C ${i}`, email: `c${i}@x.test`, company: "X" }));
    const onChange = vi.fn();
    render(<Harness initial={{ ...engagementConfig, clientContacts: many, clientContact: many[0] }} onChange={onChange} />);
    const add = screen.getByRole("button", { name: "Add contact" });
    expect(add).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(add);
    expect(onChange).not.toHaveBeenCalled();
  });

  it("shows a refused save's message under the field it is about, on the row last edited, with no Retry", () => {
    const two = [engagementConfig.clientContact!, { name: "Marco", email: "marco@x.test", company: "X" }];
    const { rerender } = render(<Harness initial={{ ...engagementConfig, clientContacts: two }} />);
    fireEvent.change(screen.getAllByLabelText("Email")[1], { target: { value: "dana@x.test" } });
    const error = { place: "contact-email" as const, message: "Another contact already has this email." };
    rerender(<Harness initial={{ ...engagementConfig, clientContacts: two }} save={info({ state: "error", message: error.message, error, canRetry: false })} />);
    const rows = document.querySelectorAll(".s1-people__row.s1-people__row--contact");
    expect(within(rows[1] as HTMLElement).getByRole("alert")).toHaveTextContent("Another contact already has this email.");
    expect(within(rows[0] as HTMLElement).queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("removing the middle of three contacts keeps the others' rows: keyed by id, not by place", () => {
    const three = [
      { id: "1".repeat(32), name: "Dana", email: "dana@x.test", company: "X" },
      { id: "2".repeat(32), name: "Marco", email: "marco@x.test", company: "X" },
      { name: "Ines", email: "ines@x.test", company: "X" }, // not saved yet: a temporary key
    ];
    render(<Harness initial={{ ...engagementConfig, clientContacts: three, clientContact: three[0] }} />);
    const before = [...document.querySelectorAll(".s1-people__row.s1-people__row--contact")];
    const inesField = screen.getAllByLabelText("Name")[2];
    inesField.focus();
    fireEvent.click(screen.getByRole("button", { name: "Remove Marco" }));
    const after = [...document.querySelectorAll(".s1-people__row.s1-people__row--contact")];
    expect(after).toHaveLength(2);
    expect(after[0]).toBe(before[0]);
    expect(after[1]).toBe(before[2]); // the same element moved up, so its focus and state came with it
    expect(screen.getAllByLabelText("Name").map((el) => (el as HTMLInputElement).value).slice(0, 2)).toEqual(["Dana", "Ines"]);
    expect(document.activeElement).toBe(inesField);
  });

  it("is read-only for Sustentra staff: every field disabled, one line says so", () => {
    render(<Harness readOnly save={info()} />);
    expect(screen.getByText("Sustentra staff can view Engagement setup but not change it.")).toBeInTheDocument();
    expect(screen.getAllByLabelText("Name")[0]).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add contact" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
  });

  it("adds members by typing when the directory can't be read, and says why", () => {
    const directory: TeamDirectory = { orgName: "", members: [], error: "Couldn't load your company's people. Add members by name for now.", canInvite: false, invite: vi.fn() };
    render(<Harness directory={directory} />);
    expect(screen.getByRole("button", { name: "Add member" })).toBeInTheDocument();
    expect(screen.getByText("Couldn't load your company's people. Add members by name for now.")).toBeInTheDocument();
  });
});
