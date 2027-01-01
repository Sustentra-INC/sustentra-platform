/* @vitest-environment jsdom */
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

// Initials show the person's full name on hover and to screen readers.

import { fullName, Initials } from "../components/Initials";
import { ProvenanceLabel } from "../components/ProvenanceLabel";

afterEach(cleanup);

const TEAM = [{ name: "Dana Lee", login: "dana@verifier.test" }];

describe("initials", () => {
  it("carry the full name on hover and as the accessible name", () => {
    render(<Initials name="Dana Lee">DL</Initials>);
    expect(screen.getByRole("img", { name: "Dana Lee" })).toHaveAttribute("title", "Dana Lee");
  });

  it("stay plain where no name is known, and never show an email", () => {
    for (const name of [undefined, "", "Reviewer", "a reviewer", "gone@acme.test"]) {
      render(<Initials name={name}>DL</Initials>);
      expect(screen.queryByRole("img")).toBeNull();
      cleanup();
    }
    expect(fullName("dana@verifier.test", TEAM)).toBe("Dana Lee");
    expect(fullName("gone@acme.test", TEAM)).toBeUndefined();
  });

  it("are named in a who-did-it label", () => {
    const { container } = render(<ProvenanceLabel source="human" action="accepted" by="DL" byName="Dana Lee" />);
    expect(container.textContent).toBe("Accepted by DL");
    expect(screen.getByRole("img", { name: "Dana Lee" })).toHaveTextContent("DL");
  });
});
