/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

// 28b: the company's reported total is on the last line of every calculation panel, not one worked out from its activity.

import type { LineTrace } from "../api/calcTrace";
import { TracePanel } from "../components/calc-trace/TracePanel";

afterEach(cleanup);

const operation = (sum: number, total: number) => ({
  terms: [
    { op: null, operand: { column: "sum", value: sum, unit: "t CO2e" } },
    { op: "×", operand: { column: "share", value: 1 } },
  ],
  result: { column: "total", value: total, unit: "t CO2e", difference: total - 7.65, differs: true },
});

const TRACE = {
  line_key: "k",
  panel: "mobile",
  state: "complete",
  choices: [],
  inputs: {},
  steps: [
    {
      id: "results",
      title: "Results",
      blocks: [
        {
          id: "results.total",
          label: "Line total",
          columns: [
            { key: "sum", label: "Sum", unit: "t CO2e" },
            { key: "share", label: "Share" },
            { key: "total", label: "Total", unit: "t CO2e", is_result: true, display: { dp: 2 } },
          ],
          company: operation(7.65, 7.65),
          recomputed: operation(1140, 1140),
        },
      ],
    },
  ],
} as unknown as LineTrace;

const rows = () => within(screen.getByRole("table")).getAllByRole("row").slice(1).map((r) => r.textContent);

describe("the last line of a calculation panel", () => {
  it("reads the reported total, and the difference from it", () => {
    render(<TracePanel trace={TRACE} reported={{ total: 1134, difference: 6 }} />);
    const [company, recomputed] = rows();
    expect(company).toMatch(/1,134/);
    expect(company).not.toContain("7.65");
    expect(recomputed).toMatch(/1,140.*\(\+6/);
  });

  it("says Not entered, with no difference, where none was reported", () => {
    render(<TracePanel trace={TRACE} reported={{ total: null, difference: null }} />);
    const [company, recomputed] = rows();
    expect(company).toContain("Not entered");
    expect(company).not.toContain("7.65");
    expect(recomputed).not.toContain("(");
  });

  it("keeps the company's working where it adds up to the reported total", () => {
    render(<TracePanel trace={TRACE} reported={{ total: 7.65, difference: 1132.35 }} />);
    expect(rows()[0]).toContain("7.65");
    expect(rows()[0]).not.toContain("—");
  });
});

// No accepted evidence and no company activity: nothing is worked, and the reported total still ends the panel.
describe("a line with nothing worked", () => {
  const empty = { ...TRACE, steps: [{ ...TRACE.steps[0], blocks: [{ ...TRACE.steps[0].blocks[0], company: undefined, recomputed: undefined }] }] } as unknown as LineTrace;
  const none = { ...TRACE, state: "blocked", steps: [] } as unknown as LineTrace;

  it.each(["mobile", "electricity", "steam", "fugitive"] as const)("shows the reported total on a %s panel", (panel) => {
    for (const trace of [empty, none]) {
      render(<TracePanel trace={{ ...trace, panel } as LineTrace} reported={{ total: 1134, difference: null }} />);
      const [company, recomputed] = rows();
      expect(company).toMatch(/Company1,134/);
      expect(recomputed).toContain("Not calculated.");
      cleanup();
    }
  });
});
