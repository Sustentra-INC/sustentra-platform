/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

// Flag 98: "Accepted by" on Methodology facts shows the person's initials, as records and value cards do.

import { FieldRow, SignerTeamContext } from "../components/BackendMethodologyReview";
import type { CatalogField, MethodologyRecord } from "../api/methodologyReview";
import { said } from "./said";

afterEach(cleanup);

const TEAM = [
  { name: "Tara Hill", login: "tara@acme.test", initials: "TXH" },
  { name: "Sam Park", login: "sam@acme.test" },
] as never;

const def = { fieldId: "consolidation_approach", group: "boundary", label: "Consolidation approach", kind: "enum", allowed: ["Operational Control"] } as unknown as CatalogField;

function show(by: { name: string; login: string }, layout: "list" | "table" = "list", status = "accepted") {
  const record = { fieldId: def.fieldId, suggestion: null, decision: { status, value: "Operational Control", by, at: "2026-11-02T10:00:00Z" }, history: [] } as unknown as MethodologyRecord;
  const row = (r: MethodologyRecord, at: "list" | "table") => <FieldRow layout={at} engagementId="e1" def={def} record={r} busy={false} entitiesNamed={false} onAct={vi.fn()} onOpenDocument={vi.fn()} />;
  render(
    <SignerTeamContext.Provider value={TEAM}>
      {layout === "list" ? <ul>{row(record, layout)}</ul> : <table>{row(record, layout)}</table>}
    </SignerTeamContext.Provider>
  );
}

describe("who accepted a Methodology fact", () => {
  it.each([
    ["a member with initials in Setup", { name: "Tara Hill", login: "tara@acme.test" }, "TXH"],
    ["a member without them", { name: "Sam Park", login: "sam@acme.test" }, "SP"],
    ["a removed member", { name: "Gone Person", login: "gone.person@acme.test" }, "GP"],
    ["a removed member with a blank name", { name: "", login: "gone.person@acme.test" }, "a reviewer"],
  ])("shows initials for %s", (_case, by, initials) => {
    show(by);
    expect(screen.getByText(said(new RegExp(`^Accepted by ${initials}\\b`)))).toBeInTheDocument();
    if (by.name) expect(screen.queryByText(new RegExp(by.name))).toBeNull();
    cleanup();
    show(by, "table", "edited"); // the Methodology review page: who is in the "Edited" mark's tooltip
    expect(screen.getByText("Edited")).toHaveAttribute("title", expect.stringContaining(`Edited by ${by.name || initials} ·`)); // hover text: the name in full
  });
});

// Item 39: a text fact whose quote is the value itself is said once, and keeps its page link.
describe("a fact and its quote", () => {
  const text = { fieldId: "exclusion:boundary", group: "boundary", label: "Boundary exclusions", kind: "text" } as unknown as CatalogField;
  const draw = (quote: string) => {
    const record = { fieldId: text.fieldId, decision: null, history: [], suggestion: { value: "Leased offices are excluded.", quote, document_id: "d1", file_name: "Plan.pdf", source_reference: { page_number: 3 }, origin: "rules" } } as unknown as MethodologyRecord;
    render(<ul><FieldRow layout="list" engagementId="e1" def={text} record={record} busy={false} entitiesNamed={false} onAct={vi.fn()} onOpenDocument={vi.fn()} /></ul>);
  };

  it("shows the sentence once with its page link when the quote is the value", () => {
    draw("Leased offices  are excluded.");
    expect(screen.getAllByText("Leased offices are excluded.")).toHaveLength(1);
    expect(screen.getByRole("button", { name: /Plan\.pdf/ })).toBeInTheDocument();
  });

  it("keeps a quote that says more than the value", () => {
    draw("Leased offices are excluded. Vehicles are included.");
    expect(screen.getByText("Leased offices are excluded. Vehicles are included.")).toBeInTheDocument();
  });
});

// PRO-172: a Revert moves a decision's `by` to whoever reverted; the document side panel says who accepted.
describe("the side panel after a Revert", () => {
  const bob = { name: "Bob Byrne", login: "bob@acme.test" };
  const reverted = { action: "revert", by: bob, at: "2026-11-04T08:00:00Z" };
  const draw = (accepted?: object) => {
    const record = { fieldId: def.fieldId, suggestion: null, decision: { status: "accepted", value: "Operational Control", by: bob, at: reverted.at, ...(accepted ? { accepted } : {}) }, history: [reverted] } as unknown as MethodologyRecord;
    render(<ul><FieldRow layout="list" engagementId="e1" def={def} record={record} busy={false} entitiesNamed={false} onAct={vi.fn()} onOpenDocument={vi.fn()} /></ul>);
  };

  it("names who accepted", () => {
    draw({ by: { name: "Alice Ng", login: "alice@acme.test" }, at: "2026-11-02T10:00:00Z" });
    expect(screen.getByText(said(/^Accepted by AN ·/))).toBeInTheDocument();
    expect(screen.queryByText(said(/BB/))).toBeNull();
  });

  it("names nobody where no Accept was kept", () => {
    draw();
    expect(screen.getByText(said(/^Accepted by a reviewer$/))).toBeInTheDocument();
  });
});
