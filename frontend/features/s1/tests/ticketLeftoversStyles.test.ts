import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(join(__dirname, "../styles/s1-workpaper.css"), "utf8");

/** The declarations of the rule with exactly this selector list ("" when there is none). */
function rule(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return css.match(new RegExp(`(?:^|\\n)${escaped} \\{([^}]*)\\}`))?.[1] ?? "";
}

describe("PRO-61: a document's ... button looks different from a folder's", () => {
  it("has no grey chip on a document row, and keeps it while hovered or open", () => {
    expect(rule(".s1-et-doc .s1-menu .s1-button--icon")).toContain("background: transparent");
    expect(rule('.s1-et-doc .s1-menu .s1-button--icon:hover, .s1-et-doc .s1-menu .s1-button--icon[aria-expanded="true"]')).toContain("background: var(--sf-inset)");
  });
});

describe("PRO-68: the category's name stays in view while its documents scroll", () => {
  it("pins an open category's row, under menus and the document panel, without hiding a focused row", () => {
    const head = rule(".s1-et-supp .s1-et-node--d2.is-open > .s1-et-head");
    expect(head).toContain("position: sticky");
    expect(head).toContain("top: 0");
    expect(head).toContain("z-index: 1;");
    expect(head).toContain("background: var(--sf-card)");
    expect(rule(".s1-et-supp .s1-et-node--d2 > .s1-et-body :is(button, a, [tabindex])")).toContain("scroll-margin-top: var(--et-node-min-h)");
    // overflow: hidden on the card would make it the scroll container, and nothing inside could stick to the window.
    expect(css).not.toMatch(/\.s1-et-supp \{[^}]*overflow: hidden/);
  });
});

describe("PRO-52: Accept, Correct, Request and Reject share one row", () => {
  it("gives the four the same width, with no cut words", () => {
    const row = rule(".s1-xr-card .s1-xr-actions:has(> .s1-button:nth-child(4))");
    expect(row).toContain("grid-auto-flow: column");
    expect(row).toContain("grid-auto-columns: 1fr");
    expect(rule(".s1-xr-card .s1-xr-actions .s1-button")).not.toContain("ellipsis");
  });
});

describe("the calculation panel's value box stays readable in a narrow window", () => {
  it("keeps at least 8 characters, with the unit wrapping under the box", () => {
    expect(rule(".s1-cp-valuefield")).toContain("flex-wrap: wrap");
    // The later rule wins over the shared min-width: 0 above it.
    // Basis 0: the box shares the unit's line while 8 characters fit; the inherited width: 100% would always push the unit down.
    const floor = css.indexOf(".s1-cp-valuefield input { flex: 1 1 0; min-width: calc(8ch");
    expect(floor).toBeGreaterThan(css.indexOf(".s1-cp-valuefield input { min-width: 0"));
  });
});
