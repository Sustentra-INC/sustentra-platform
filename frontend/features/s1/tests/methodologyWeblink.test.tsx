/* @vitest-environment jsdom */
import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { linkedValue } from "../components/BackendMethodologyReview";
import type { CatalogField } from "../api/methodologyReview";

const def = { fieldId: "calculation:process", group: "calculation", groupLabel: "x", label: "Process-specific calculations", kind: "text", userAdded: false, link: true } as CatalogField;

describe("Process-specific calculations weblink", () => {
  it("draws a set http(s) link as an anchor that opens in a new tab", () => {
    const { container } = render(<span>{linkedValue(def, { text: "Boiler model", url: "https://example.org/b" }, "Boiler model")}</span>);
    const a = container.querySelector("a");
    expect(a?.getAttribute("href")).toBe("https://example.org/b");
    expect(a?.getAttribute("target")).toBe("_blank");
    expect(a?.getAttribute("rel")).toBe("noopener noreferrer");
    expect(container.textContent).toContain("Boiler model");
  });

  it("draws anything that is not an http(s) address, or no link, as plain text", () => {
    for (const url of ["javascript:alert(1)", "data:text/html,x", "example.org", ""]) {
      const { container } = render(<span>{linkedValue(def, { text: "Boiler model", url }, "Boiler model")}</span>);
      expect(container.querySelector("a")).toBeNull();
      expect(container.textContent).toBe("Boiler model");
    }
  });
});
