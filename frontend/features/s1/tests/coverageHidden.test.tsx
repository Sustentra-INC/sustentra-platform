/* @vitest-environment jsdom */
import { describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { render, screen, within } from "@testing-library/react";

import { ASSISTANT_TOOLS, TOOL_NAMES } from "../assistant/spec";
import { runAssistantTool, type AssistantData } from "../assistant/tools";
import { respond } from "../components/AssistantWidget";
import { DashboardScreen } from "../components/DashboardScreen";
import { EvidenceRequests } from "../components/EvidenceRequests";
import { OutputScreen } from "../components/OutputScreen";
import { COVERAGE_HIDDEN_ANSWER, SHOW_COVERAGE } from "../constants/features";
import { engagementConfig } from "../fixtures/engagementConfig";
import { seedAsks } from "../fixtures/requests/seedAsks";
import { coverageRules } from "../fixtures/verification/coverageRules";
import type { DashboardFigures } from "../utils/engagementActivity";
import { liveStatementFigures } from "../utils/outputStatement";
import { demoTreeApi } from "./demoRequestTree";

const FIGURES: DashboardFigures = {
  documents: 152,
  documentsReadable: 141,
  blockedDocuments: 0,
  documentsNeedingYou: 0,
  valuesReviewed: 41,
  valuesToReview: 0,
  requestsNotSent: 1,
  requestsAwaitingClient: 1,
  requestsResolved: 0,
  requestsRaised: 2,
  coverage: { present: 9, awaitingReview: 0, needsChoice: 0, missing: 3, obtained: 9, inScope: 12, notApplicable: 1, outOfScope: 1 },
  dataPointsCalculated: 0,
  dataPointsExamined: 0,
  findings: 0,
};

describe("coverage checks are hidden (SHOW_COVERAGE is false)", () => {
  it("ships with coverage hidden", () => {
    expect(SHOW_COVERAGE).toBe(false);
  });

  it("shows only the requests on Requests, with every raised request still listed", () => {
    render(
      <EvidenceRequests
        treeApi={demoTreeApi(() => ({ asks: seedAsks })).api}
        engagement={engagementConfig}
        asks={seedAsks}
        coverage={{ rules: coverageRules }}
        onSaveAsk={vi.fn()}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onReopen={vi.fn()}
        onOpenSource={vi.fn()}
      />
    );
    expect(screen.queryByText("What can be checked")).toBeNull();
    expect(screen.queryByRole("button", { name: /Missing/ })).toBeNull();
    expect(document.querySelector(".s1-cr-checks, .s1-cr-rule")).toBeNull();
    for (const ask of seedAsks.filter((a) => a.state !== "withdrawn")) {
      expect(screen.getByRole("button", { name: ask.source.itemLabel })).toBeInTheDocument();
    }
  });

  it("leaves the missing-evidence item out of the Dashboard, and nothing links into coverage", () => {
    const onNavigate = vi.fn();
    render(<DashboardScreen engagement={engagementConfig} figures={FIGURES} onNavigate={onNavigate} />);
    expect(screen.queryByText(/missing evidence/)).toBeNull();
    expect(screen.queryByRole("button", { name: "View coverage" })).toBeNull();
    // The focus card falls through to the next item: the request not sent yet.
    expect(screen.getByRole("button", { name: "Send requests" })).toBeInTheDocument();
    // Evidence intake counts documents (141 readable of 152), not coverage checks; no "missing" link.
    const intake = within(screen.getByRole("region", { name: "Engagement progress" })).getAllByRole("button")[0];
    expect(intake).toHaveTextContent("93%");
    expect(intake).toHaveTextContent("141 of 152 documents");
    expect(intake).not.toHaveTextContent(/data points|missing/);
    expect(intake.querySelector(".s1-stage-card__missing")).toBeNull();
  });

  it("sets the Evidence intake pill on the same documents basis as the card", () => {
    // Every document read and nothing waiting on anyone: only a coverage check is missing its inputs.
    const settled: DashboardFigures = {
      ...FIGURES,
      documentsReadable: FIGURES.documents,
      requestsNotSent: 0,
      requestsAwaitingClient: 0,
      requestsRaised: 0,
    };
    render(<DashboardScreen engagement={engagementConfig} figures={settled} onNavigate={vi.fn()} />);
    const intake = within(screen.getByRole("region", { name: "Engagement progress" })).getAllByRole("button")[0];
    expect(intake).toHaveTextContent("100%");
    expect(intake).toHaveTextContent("152 of 152 documents");
    expect(within(intake).getByText("Done")).toBeInTheDocument();
  });

  it("leaves the in-scope data points line out of Findings and conclusions", () => {
    const nothing = { reported: null, recomputed: null, partial: false };
    const statement = liveStatementFigures([], {}, { location: nothing, market: nothing }, 5);
    render(
      <OutputScreen
        engagement={engagementConfig}
        figures={FIGURES}
        live={{ statement, exportHref: "#", gwpBasis: "AR5 · 100-year", efSources: [], findings: [], basisLines: [] }}
      />
    );
    expect(screen.getByText(/source documents/)).toBeInTheDocument();
    expect(screen.queryByText(/in-scope data/)).toBeNull();
  });

  it("gives the assistant no coverage tool, and the built-in help says it is not available yet", async () => {
    expect(TOOL_NAMES.has("get_coverage")).toBe(false);
    expect(ASSISTANT_TOOLS.map((t) => t.name)).not.toContain("get_coverage");
    const reference = ASSISTANT_TOOLS.find((t) => t.name === "lookup_reference");
    expect(reference?.description).not.toMatch(/coverage/);
    expect(respond("What is still missing?", "requests")).toBe(COVERAGE_HIDDEN_ANSWER);
    expect(respond("What does coverage mean?", "dashboard", true)).toBe(COVERAGE_HIDDEN_ANSWER);
    expect(respond("Explain materiality", "dashboard")).not.toMatch(/coverage/i);
    const workflow = JSON.parse(runAssistantTool("lookup_reference", { topic: "sustentra_workflow" }, {} as AssistantData));
    expect(workflow.text).toContain("Requests (what to ask the client for)");
    expect(workflow.text).not.toMatch(/can be checked/);
    const requests = JSON.parse(runAssistantTool("lookup_reference", { topic: "requests" }, {} as AssistantData));
    expect(requests.text).toContain("raised from a document or a value, sent together");
    expect(requests.text).not.toMatch(/check/);
    const data = { coverage: coverageRules } as unknown as AssistantData;
    expect(JSON.parse(runAssistantTool("lookup_reference", { topic: "coverage" }, data))).toEqual({ note: COVERAGE_HIDDEN_ANSWER });
  });
});
