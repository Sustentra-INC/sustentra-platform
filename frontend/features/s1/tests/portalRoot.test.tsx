/* @vitest-environment jsdom */
import { useState } from "react";
import { describe, expect, it } from "vitest";
import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import { AnchoredPopover } from "../components/AnchoredPopover";
import { Dropdown } from "../components/Dropdown";
import { portalRoot } from "../components/portalRoot";

/** S-20b: floating surfaces render inside the app (.s1-app), so they keep its tokens, font and colour. */

function Popover() {
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  return (
    <>
      <button type="button" onClick={(e) => setAnchor(e.currentTarget)}>
        Open
      </button>
      {anchor ? (
        <AnchoredPopover anchor={anchor} label="Notes · Item" onClose={() => setAnchor(null)} className="s1-notepop">
          <span className="s1-muted">Team only.</span>
        </AnchoredPopover>
      ) : null}
    </>
  );
}

describe("portalRoot", () => {
  it("is the app when it is on the page, else the body", () => {
    expect(portalRoot()).toBe(document.body);
    const app = document.createElement("main");
    app.className = "s1-app";
    document.body.append(app);
    expect(portalRoot()).toBe(app);
    app.remove();
  });

  it("puts the anchored popover (Notes, Save to, Replace) and a Dropdown panel inside .s1-app", () => {
    render(
      <main className="s1-app">
        <Popover />
        <Dropdown value="a" onChange={() => undefined} ariaLabel="Pick" options={[{ value: "a", label: "A" }, { value: "b", label: "B" }]} />
      </main>
    );
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    expect(screen.getByRole("dialog", { name: "Notes · Item" }).closest(".s1-app")).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Pick/ }));
    expect(screen.getByRole("option", { name: "B" }).closest(".s1-app")).not.toBeNull();
  });
});
