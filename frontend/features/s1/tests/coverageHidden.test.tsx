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
import { verificationLines } from "../fixtures/verification/resultsDataset";
import type { DashboardFigures } from "../utils/engagementActivity";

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
  coverage: { present: 9, missing: 3, notApplicable: 1, outOfScope: 1 },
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
        engagement={engagementConfig}
        asks={seedAsks}
        coverage={{ rules: coverageRules }}
        valuesToReview={0}
        onReview={vi.fn()}
        onSaveAsk={vi.fn()}
        onSend={vi.fn(() => 1)}
        onResolve={vi.fn()}
        onWithdraw={vi.fn()}
        onEdit={vi.fn()}
        onRaiseFollowUp={vi.fn()}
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
    // Evidence intake keeps its figure; its "missing" link is gone.
    const intake = within(screen.getByRole("region", { name: "Engagement progress" })).getAllByRole("button")[0];
    expect(intake).toHaveTextContent("75%");
    expect(intake).toHaveTextContent("9 of 12 data points");
    expect(intake).not.toHaveTextContent(/missing/);
    expect(intake.querySelector(".s1-stage-card__missing")).toBeNull();
  });

  it("leaves the in-scope data points line out of Findings and conclusions", () => {
    render(<OutputScreen engagement={engagementConfig} lines={verificationLines} figures={FIGURES} />);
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
    const data = { coverage: coverageRules } as unknown as AssistantData;
    expect(JSON.parse(runAssistantTool("lookup_reference", { topic: "coverage" }, data))).toEqual({ note: COVERAGE_HIDDEN_ANSWER });
  });
});
