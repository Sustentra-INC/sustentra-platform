/* @vitest-environment jsdom */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { GlossaryPage } from "../components/GlossaryPage";

describe("Glossary", () => {
  it("goes from its title to the tabs, with no introduction", () => {
    render(<GlossaryPage onBack={() => {}} />);
    expect(screen.queryByText(/The words are the contract/)).toBeNull();
    expect(screen.getByRole("tablist", { name: "Glossary section" })).toBeTruthy();
  });
});
