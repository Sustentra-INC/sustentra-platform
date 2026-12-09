/* @vitest-environment jsdom */
import { afterEach, describe, expect, it } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";

import type { TraceChoice } from "../api/calcTrace";
import { ChoicePills } from "../components/calc-trace/ChoicePills";

afterEach(cleanup);

const choice = (extra: Partial<TraceChoice>): TraceChoice => ({
  id: "ef_source",
  label: "Emission factor source",
  options: [
    { id: "epa_ghg_hub_2025", label: "EPA GHG Emission Factors Hub 2025", available: true, required_inputs: [] },
    { id: "other", label: "Another source", available: true, required_inputs: [] },
  ],
  chosen: "epa_ghg_hub_2025",
  chosen_by: "default",
  ...extra,
});

describe("a value that follows Methodology (depends_on)", () => {
  it("draws the chosen option in the Methodology purple, with From Methodology on hover", () => {
    render(<ChoicePills choice={choice({ depends_on: ["ef_source"] })} />);
    const chosen = screen.getByText("EPA GHG Emission Factors Hub 2025");
    expect(chosen).toHaveClass("s1-meth-dep");
    expect(chosen).toHaveAttribute("title", "From Methodology");
    expect(screen.getByText("Another source")).not.toHaveClass("s1-meth-dep");
  });

  it("draws nothing purple for a choice without it", () => {
    render(<ChoicePills choice={choice({})} />);
    expect(screen.getByText("EPA GHG Emission Factors Hub 2025")).not.toHaveClass("s1-meth-dep");
    expect(screen.getByText("EPA GHG Emission Factors Hub 2025")).not.toHaveAttribute("title");
  });

  it("shows the heat content source already on the bill (chosen_by default) as the chosen option, like any other choice", () => {
    render(
      <ChoicePills
        choice={choice({
          id: "hhv_source",
          label: "Heat content source",
          options: [
            { id: "default", label: "The source's typical heat content", available: true, required_inputs: [] },
            { id: "bill", label: "The bills' heat contents", available: true, required_inputs: [] },
          ],
          chosen: "bill",
          chosen_by: "default",
        })}
      />
    );
    expect(screen.getByText("The bills' heat contents")).toHaveAttribute("aria-current", "true");
    expect(screen.getByText("The source's typical heat content")).not.toHaveAttribute("aria-current");
  });
});
