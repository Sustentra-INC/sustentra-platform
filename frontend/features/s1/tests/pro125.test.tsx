/* @vitest-environment jsdom */
/** PRO-125: the audit log's names, the built-in help's screen names and the engagement team's Login column. */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const server = vi.hoisted(() => ({ approach: null as string | null, asked: [] as string[] }));
vi.mock("../../../lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../lib/api")>()),
  api: vi.fn((path: string) => {
    server.asked.push(path);
    return Promise.resolve(path.endsWith("/boundary-approach") ? { approach: server.approach } : {});
  }),
}));

import { label } from "../../admin/AuditLog";
import { serverValueTotals, treeValueTotals } from "../api/dashboard";
import type { EvidenceTree } from "../api/evidenceTree";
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
  it("names no screen that is gone", () => {
    const source = readFileSync(join(__dirname, "../components/AssistantWidget.tsx"), "utf8");
    for (const gone of ["Check coverage", "Extraction review", "Recalculation inputs", "Show working"]) {
      expect(source).not.toContain(gone);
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
});
