/* @vitest-environment jsdom */
/** PRO-125: the audit log's names, the built-in help's screen names and the engagement team's Login column. */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const server = vi.hoisted(() => ({ approach: null as string | null, fails: false, asked: [] as string[] }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => {
    server.asked.push(path);
    if (server.fails && path.endsWith("/boundary-approach")) return Promise.reject(new Error("down"));
    return Promise.resolve(path.endsWith("/boundary-approach") ? { approach: server.approach } : {});
  }),
}));

import { label } from "../../admin/AuditLog";
import { serverValueTotals, treeValueTotals } from "../api/dashboard";
import type { EvidenceTree } from "../api/evidenceTree";
import type { Recalculation } from "../api/recalculation";
import { liveResultsFromRecalculation } from "../adapters/recalculationResultsAdapter";
import { VerificationWorkspace } from "../components/VerificationWorkspace";
import { useVerificationStore } from "../verification/verificationStore";
import liveExample from "./fixtures/recalculationLive.json";
import probeExample from "./fixtures/recalculationCompareProbes.json";
import workbookExample from "./fixtures/recalculationWorkbookExample.json";
import { LIVE_BRIEF, LIVE_KB } from "../components/AssistantWidget";
import { S1Chrome } from "../components/S1Chrome";
import { engagementConfig } from "../fixtures/engagementConfig";

describe("audit log names", () => {
  it("names a known event and shows an unknown one as words, never blank", () => {
    expect(label("signoff_signed")).toBe("Signed off");
    expect(label("something_new_happened")).toBe("Something new happened");
    expect(label("constructor")).toBe("Constructor");
    expect(label("")).toBe("Unknown event");
  });
});

describe("one value count for Dashboard, Requests and Findings", () => {
  const counts = { documents: 1, values: 9, accepted: 4, to_review: 5, issues: 0, pct_accepted: 0 };
  const blocks = { summary: [], unassigned: [], unassigned_counts: counts, supporting: { scopes: [], unassigned: [], unassigned_counts: counts } };

  it("reads the server's count, not the sum of the tree's parts", () => {
    const tree = { value_totals: { accepted: 7, to_review: 2 }, blocks } as unknown as EvidenceTree;
    expect(treeValueTotals(tree)).toEqual({ accepted: 7, toReview: 2 });
    expect(serverValueTotals(tree)).toEqual({ accepted: 7, toReview: 2 });
  });

  it("has no server count for a tree without one", () => {
    expect(serverValueTotals({ blocks } as unknown as EvidenceTree)).toBeNull();
  });
});

describe("built-in help", () => {
  const help = JSON.stringify([LIVE_BRIEF, LIVE_KB]);
  const source = (file: string) => readFileSync(join(__dirname, "..", file), "utf8");

  // Each name the help uses, and where that name is drawn. A screen renamed without the help fails here.
  it.each([
    ["Supporting documents", "components/S1Chrome.tsx", 'label: "Supporting documents"'],
    ["Engagement setup", "components/S1Chrome.tsx", 'label: "Engagement setup"'],
    ["Methodology review", "components/S1Chrome.tsx", 'label: "Methodology review"'],
    ["Verification", "components/S1Chrome.tsx", 'label: "Verification"'],
    ["Findings and conclusions", "components/S1Chrome.tsx", 'label: "Findings and conclusions"'],
    ["Excluded documents", "components/EvidenceTree.tsx", 'title="Excluded documents"'],
    ["By calculation line", "components/EvidenceWorkspace.tsx", "By calculation line"],
    ["By document type", "components/EvidenceWorkspace.tsx", "By document type"],
    ["Evidence intake", "components/DashboardScreen.tsx", '>Evidence intake</span>'],
    ["Review", "components/DashboardScreen.tsx", '>Review</span>'],
    ["Assessment", "components/DashboardScreen.tsx", '>Assessment</span>'],
    ["Opinion", "components/DashboardScreen.tsx", '>Opinion</span>'],
    ["press Send", "components/EvidenceRequests.tsx", ': "Send"}'],
    ["Excel", "components/OutputScreen.tsx", "Download workpaper (Excel)"],
    ["vehicle groups", "components/SetupVehicleGroups.tsx", "Vehicle groups"],
  ])("says %s as the screen does", (name, file, drawn) => {
    expect(help).toContain(name);
    expect(source(file)).toContain(drawn);
  });

  // The Verification words are checked against what the live screen draws from saved server responses.
  it("describes a scope total in the words Verification draws", () => {
    const drawn = [liveExample, workbookExample, probeExample].map((response) => {
      const { lines, boxTotals } = liveResultsFromRecalculation(response as unknown as Recalculation);
      const Screen = () => <VerificationWorkspace lines={lines} boxTotals={boxTotals} materiality={0.05} store={useVerificationStore()} />;
      const view = render(<Screen />);
      const text = view.container.textContent ?? "";
      view.unmount();
      return text;
    }).join(" ");
    for (const word of ["above materiality", "below materiality", "agrees", "Not entered", "Incomplete", "Not in scope", "Not calculated yet"]) {
      expect(drawn, word).toContain(word);
      expect(help).toContain(word);
    }
    expect(help).not.toContain("Not reported");
  });

  it("names nothing that is gone from the screens", () => {
    for (const gone of ["Check coverage", "Extraction review", "Recalculation inputs", "Show working", "Set aside", "phase tracker", "Could not check", "tiles on Verification"]) {
      expect(help).not.toContain(gone);
    }
  });
});

describe("boundary approach in the header's Details", () => {
  const open = () => {
    server.asked.length = 0;
    render(
      <S1Chrome engagement={{ ...engagementConfig, engagementId: "ENG-1", boundaryApproach: "" }}>
        <div />
      </S1Chrome>
    );
    return () => fireEvent.click(screen.getByRole("button", { name: /Details/ }));
  };
  const value = () => screen.getByText("Boundary approach").parentElement?.textContent;

  it("is read only when the Details open, and shows the accepted approach", async () => {
    server.approach = "Operational Control";
    const show = open();
    expect(server.asked.filter((p) => p.includes("boundary-approach"))).toHaveLength(0);
    show();
    await screen.findByText("Operational Control");
  });

  it("says Not set while none is accepted", async () => {
    server.approach = null;
    open()();
    await vi.waitFor(() => expect(value()).toBe("Boundary approachNot set"));
  });

  const chrome = (current: "dashboard" | "setup", methodologyData?: unknown) => (
    <S1Chrome engagement={{ ...engagementConfig, engagementId: "ENG-1", boundaryApproach: "" }} current={current} methodologyData={methodologyData}>
      <div />
    </S1Chrome>
  );

  it("is read again when Methodology changes on the same page", async () => {
    server.approach = null;
    const view = render(chrome("dashboard", []));
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    await vi.waitFor(() => expect(value()).toBe("Boundary approachNot set"));
    server.approach = "Financial Control";
    view.rerender(chrome("dashboard", []));
    await screen.findByText("Financial Control");
  });

  it("says Couldn't load when the read fails, and reads again on a page change", async () => {
    server.fails = true;
    server.approach = "Equity Share";
    const view = render(chrome("dashboard"));
    fireEvent.click(screen.getByRole("button", { name: /Details/ }));
    await screen.findByText("Couldn't load");
    server.fails = false;
    view.rerender(chrome("setup"));
    await screen.findByText("Equity Share");
  });
});
