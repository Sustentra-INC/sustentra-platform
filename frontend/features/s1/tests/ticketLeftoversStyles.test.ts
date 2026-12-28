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
