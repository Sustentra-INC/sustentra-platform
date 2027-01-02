/* @vitest-environment jsdom */
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import { SetupScreen, clientContacts, materialityFromInput, unusedLogin } from "../components/SetupScreen";
import { engagementConfig } from "../fixtures/engagementConfig";
import { engagementToBackend } from "../api/engagements";
import type { EngagementConfig } from "../types";
import type { InScopeField } from "../types/scope";

// In-scope data points ships behind a flag; these tests cover it, so they force it on.
vi.mock("../constants/features", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../constants/features")>()),
  SHOW_SETUP_DATA_POINTS: true,
}));

const FIELDS: InScopeField[] = [
  { methodologyFieldId: "f1", label: "Electricity consumed", layer: "scope2", inScope: true, requirementLevel: "Core" },
] as InScopeField[];

/** Renders Setup with its own state, and reports every engagement it saves. */
function setup(start: EngagementConfig = engagementConfig, backend = false) {
  const saved: EngagementConfig[] = [];
  function Harness() {
    const [engagement, setEngagement] = useState(start);
    return (
      <SetupScreen
        engagement={engagement}
        onChange={(next) => {
          saved.push(next);
          setEngagement(next);
        }}
        backend={backend}
        inScopeFields={FIELDS}
        onInScopeChange={vi.fn()}
      />
    );
  }
  render(<Harness />);
  const last = () => saved[saved.length - 1];
  return { saved, last };
}

const card = (name: RegExp) => screen.getByRole("region", { name });
const contactRows = () => within(card(/^Client contacts/)).getAllByRole("textbox", { name: "Name" });

describe("Engagement setup: one page", () => {
  it("shows every card on one page, in order, with no tabs", () => {
    setup();
    expect(screen.queryByRole("tablist")).toBeNull();
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([
      "Engagement details",
      "Client contacts1",
      "Engagement team4",
      "In-scope data points",
    ]);
    expect(screen.getByText("Setup complete")).toBeInTheDocument();
  });

  it("lays the engagement details out in the agreed order", () => {
    setup();
    const labels = within(card(/^Engagement details/))
      .getAllByText(/./, { selector: ".s1-field-label" })
      .map((l) => l.textContent);
    expect(labels).toEqual([
      "Engagement name",
      "Company name",
      "Reporting period",
      "Regulation",
      "Methodology",
      "Assurance standard",
      "Data scope",
      "Assurance level",
      "Materiality threshold",
    ]);
  });

  it("offers only Scope 1 & 2 as the data scope, and keeps showing a scope an engagement was saved with", () => {
    const scope = () => within(screen.getByRole("radiogroup", { name: "Data scope" })).getAllByRole("radio");
    setup();
    expect(scope().map((r) => r.textContent)).toEqual(["Scope 1 & 2"]);
    expect(scope()[0]).toHaveAttribute("aria-checked", "true");
    cleanup();

    const { last } = setup({ ...engagementConfig, dataScope: "Scope 1, 2, and 3" });
    expect(scope().map((r) => r.textContent)).toEqual(["Scope 1 & 2", "Scope 1, 2, and 3"]);
    expect(scope()[1]).toHaveAttribute("aria-checked", "true");
    fireEvent.click(scope()[0]);
    expect(last().dataScope).toBe("Scope 1 & 2");
    expect(scope().map((r) => r.textContent)).toEqual(["Scope 1 & 2"]);
  });

  it("shows the regulation's short name in the field and keeps the descriptions in the menu", () => {
    setup();
    const field = within(card(/^Engagement details/)).getByRole("button", { name: /Regulation/ });
    expect(field).toHaveTextContent(/^California Senate Bill 253$/);
    fireEvent.click(field);
    expect(screen.getByText(/Climate Corporate Data Accountability Act/)).toBeInTheDocument();
  });
});

describe("Engagement setup: client contacts", () => {
  it("adds a row and focuses its Name, and keeps clientContact as the first contact", () => {
    const { last } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Add contact" }));
    expect(contactRows()).toHaveLength(2);
    expect(contactRows()[1]).toHaveFocus();
    fireEvent.change(contactRows()[1], { target: { value: "Marco Ruiz" } });
    expect(last().clientContacts?.map((c) => c.name)).toEqual(["Dana Whitfield", "Marco Ruiz"]);
    expect(last().clientContact?.name).toBe("Dana Whitfield");
    expect(screen.getByRole("heading", { name: /Client contacts2/ })).toBeInTheDocument();
  });

  it("removing the first contact makes the next one the request recipient", () => {
    const { last } = setup({
      ...engagementConfig,
      clientContacts: [engagementConfig.clientContact!, { name: "Marco Ruiz", email: "m@x.example", company: "C" }],
    });
    fireEvent.click(screen.getByRole("button", { name: "Remove Dana Whitfield" }));
    expect(last().clientContact?.name).toBe("Marco Ruiz");
    expect(last().clientContacts).toHaveLength(1);
  });

  it("keeps the last contact: its remove button is inert, with the reason as its tooltip", () => {
    const { saved } = setup();
    const remove = screen.getByRole("button", { name: "Remove Dana Whitfield" });
    expect(remove).toHaveAttribute("aria-disabled", "true");
    expect(remove).toHaveAttribute("title", "At least one contact");
    fireEvent.click(remove);
    expect(saved).toHaveLength(0);
  });

  it("says only the first contact is saved in live mode, and nothing in the demo", () => {
    setup(engagementConfig, false);
    expect(screen.getByText("Contacts added here also get access to the Requests portal.")).toBeInTheDocument();
    expect(screen.queryByText("Only the first contact is saved for now.")).toBeNull();
  });

  it("has no 'first contact only' note in live mode: every contact is saved", () => {
    setup(engagementConfig, true);
    expect(screen.queryByText("Only the first contact is saved for now.")).toBeNull();
  });

  it("reads an engagement that has only clientContact as one contact", () => {
    expect(clientContacts(engagementConfig)).toEqual([engagementConfig.clientContact]);
    expect(clientContacts({ ...engagementConfig, clientContact: undefined })).toEqual([{ name: "", email: "", company: "" }]);
  });
});

describe("Engagement setup: team", () => {
  it("edits Initial (letters only, upper case, four at most, saved as the API's initials) and Title, and keeps the login", () => {
    const { last } = setup();
    const team = card(/^Engagement team/);
    const initial = within(team).getAllByRole("textbox", { name: "Initial" })[3];
    expect(initial).toHaveValue("LC");
    fireEvent.change(initial, { target: { value: "lc.h1xy" } });
    fireEvent.change(within(team).getAllByRole("textbox", { name: "Title" })[3], { target: { value: "Associate" } });
    expect(last().engagementTeam?.[3]).toEqual({ name: "L. Chen", login: "lchen", initials: "LCHX", initialsDerived: false, title: "Associate" });
    expect(within(team).getAllByRole("textbox", { name: "Title" })[0]).toHaveValue("Engagement Manager");
  });

  it("shows and keeps the server's initials, sending them back as initials with the entry's id", () => {
    const member = { id: "a".repeat(32), name: "Dana Reyes", login: "dana@verifier.test", initials: "DRY", initialsDerived: false };
    const { last } = setup({ ...engagementConfig, engagementTeam: [member] });
    const team = card(/^Engagement team/);
    expect(within(team).getByRole("textbox", { name: "Initial" })).toHaveValue("DRY");
    fireEvent.change(within(team).getByRole("textbox", { name: "Title" }), { target: { value: "Reviewer" } });
    const sent = engagementToBackend(last()).settings.engagementTeam as Record<string, unknown>[];
    expect(sent[0]).toEqual({ ...member, title: "Reviewer" });
    expect(sent[0]).not.toHaveProperty("initial");
    // Emptied, the initials are left to the server (it derives them from the name).
    fireEvent.change(within(team).getByRole("textbox", { name: "Initial" }), { target: { value: "" } });
    expect(JSON.parse(JSON.stringify(engagementToBackend(last()).settings.engagementTeam))[0]).not.toHaveProperty("initials");
  });

  it("shows the name's initials when a member has none", () => {
    setup({ ...engagementConfig, engagementTeam: [{ name: "Dana Reyes", login: "dana@verifier.test" }] });
    expect(within(card(/^Engagement team/)).getByRole("textbox", { name: "Initial" })).toHaveValue("DR");
  });

  it("adds a member with the first unused login, so a removed member's login is never reused", () => {
    const { last } = setup({
      ...engagementConfig,
      engagementTeam: [
        { name: "A", login: "login1" },
        { name: "B", login: "login3" },
      ],
    });
    fireEvent.click(screen.getByRole("button", { name: "Add member" }));
    expect(last().engagementTeam?.map((m) => m.login)).toEqual(["login1", "login3", "login2"]);
    expect(unusedLogin([{ name: "A", login: "login2" }])).toBe("login1");
  });

  it("removes a member", () => {
    const { last } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Remove T. Brandt" }));
    expect(last().engagementTeam?.map((m) => m.login)).toEqual(["mosei", "riqbal", "lchen"]);
  });
});

describe("Engagement setup: materiality", () => {
  const field = () => screen.getByRole("textbox", { name: "Materiality threshold" });

  it("shows the stored percentage as a number and saves 7.5 as 7.5%", () => {
    const { last } = setup();
    expect(field()).toHaveValue("5");
    fireEvent.change(field(), { target: { value: "7.5" } });
    fireEvent.blur(field());
    expect(last().materialityThreshold).toBe("7.5%");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("saves on Enter, and never a half-typed number", () => {
    const { saved, last } = setup();
    fireEvent.change(field(), { target: { value: "1" } });
    fireEvent.change(field(), { target: { value: "12" } });
    expect(saved).toHaveLength(0);
    fireEvent.keyDown(field(), { key: "Enter" });
    expect(last().materialityThreshold).toBe("12%");
  });

  it.each(["", "0", "120", "-1", "abc", "1e1", "2.55555", "0.00001", "1e-8"])("rejects %j: shows the error and keeps the last valid value", (value) => {
    const { saved } = setup();
    fireEvent.change(field(), { target: { value } });
    fireEvent.blur(field());
    expect(saved).toHaveLength(0);
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a number above 0 and up to 100, with at most 4 decimals.");
    expect(field()).toHaveAttribute("aria-invalid", "true");
  });

  it("reads the input as the API does", () => {
    expect(materialityFromInput("100")).toBe("100%");
    expect(materialityFromInput(" 0.5 ")).toBe("0.5%");
    expect(materialityFromInput("100.01")).toBeNull();
    // At most 4 decimals and never an exponent: the backend refuses anything else (422 invalid_materiality).
    expect(materialityFromInput("2.5555")).toBe("2.5555%");
    expect(materialityFromInput("0.0001")).toBe("0.0001%");
    expect(materialityFromInput("2.55555")).toBeNull();
    expect(materialityFromInput("0.00001")).toBeNull();
    expect(materialityFromInput("1e-8")).toBeNull();
  });
});

describe("Engagement team columns (PRO-125: Name, Initial, Title)", () => {
  const start: EngagementConfig = { ...engagementConfig, engagementTeam: [{ name: "Ada Lee", login: "ada@acme.test", userId: "u-1" }] };
  const directory = (error: string | null) => ({ orgName: "Acme", members: [], error, canInvite: false, invite: vi.fn() });
  const open = (error: string | null, team?: EngagementConfig["engagementTeam"]) => {
    const saved: EngagementConfig[] = [];
    function Harness() {
      const [engagement, setEngagement] = useState(team ? { ...start, engagementTeam: team } : start);
      return (
        <SetupScreen
          engagement={engagement}
          teamDirectory={directory(error)}
          inScopeFields={FIELDS}
          onInScopeChange={vi.fn()}
          backend
          onChange={(next) => {
            saved.push(next);
            setEngagement(next);
          }}
        />
      );
    }
    render(<Harness />);
    return saved;
  };

  it("has no Login while members are picked, and keeps the saved login on an edit", () => {
    const saved = open(null);
    const team = within(card(/^Engagement team/));
    expect(team.queryByRole("textbox", { name: "Login" })).toBeNull();
    expect(team.queryByText("Login")).toBeNull();
    fireEvent.change(team.getByRole("textbox", { name: "Title" }), { target: { value: "Manager" } });
    expect(saved.at(-1)!.engagementTeam).toEqual([{ name: "Ada Lee", login: "ada@acme.test", userId: "u-1", title: "Manager" }]);
  });

  it("does not let a picked person's name be typed over: the row is removed and picked again", () => {
    open(null);
    expect(within(card(/^Engagement team/)).getByRole("textbox", { name: "Name" })).toHaveAttribute("readonly");
    expect(within(card(/^Engagement team/)).getByRole("button", { name: "Remove Ada Lee" })).toBeEnabled();
  });

  it("locks the name of a person picked by invitation too, who has no userId yet", () => {
    open(null, [{ name: "ivy@acme.test", login: "ivy@acme.test", email: "ivy@acme.test" }]);
    expect(within(card(/^Engagement team/)).getByRole("textbox", { name: "Name" })).toHaveAttribute("readonly");
  });

  it("keeps a picked person's name locked when the people list can't load", () => {
    open("Couldn't load your company's people. Add members by name for now.");
    expect(within(card(/^Engagement team/)).getByRole("textbox", { name: "Name" })).toHaveAttribute("readonly");
  });

  it("keeps a typed member's name editable, and their saved login", () => {
    const saved = open(null, [{ name: "M. Osei", login: "mosei" }]);
    const name = within(card(/^Engagement team/)).getByRole("textbox", { name: "Name" });
    expect(name).not.toHaveAttribute("readonly");
    fireEvent.change(name, { target: { value: "M. K. Osei" } });
    expect(saved.at(-1)!.engagementTeam).toEqual([{ name: "M. K. Osei", login: "mosei" }]);
  });

  it("has Login when the people list can't load and members are typed in", () => {
    open("Couldn't load your company's people. Add members by name for now.");
    expect(within(card(/^Engagement team/)).getByRole("textbox", { name: "Login" })).toHaveValue("ada@acme.test");
  });
});

describe("Engagement setup: a teammate picked from the list (22b)", () => {
  it("has locked initials, and one typed in by hand does not", () => {
    setup({
      ...engagementConfig,
      engagementTeam: [
        { name: "Dana Reyes", login: "dana@verifier.test", userId: "u-1", initials: "DR" },
        { name: "Sam Cole", login: "scole", initials: "SC" },
      ],
    });
    const [picked, typed] = within(card(/^Engagement team/)).getAllByRole("textbox", { name: "Initial" });
    expect(picked).toHaveAttribute("readonly");
    expect(typed).not.toHaveAttribute("readonly");
  });
});
