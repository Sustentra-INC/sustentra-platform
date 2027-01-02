// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";

import { placeHoverText } from "../utils/placeHoverText";

const rect = (left: number, top: number, width: number, height: number) => ({ left, top, width, height, right: left + width, bottom: top + height }) as DOMRect;

/** A mark inside a 500 × 300 box that scrolls, with its text under it. jsdom lays nothing out, so the rects are given. */
function markAt(left: number) {
  document.body.innerHTML = `<div style="overflow-x: auto; overflow-y: auto"><span tabindex="0"><span role="tooltip">Accepted by</span></span></div>`;
  const box = document.querySelector("div")!;
  const mark = box.querySelector<HTMLElement>("span")!;
  const tip = mark.querySelector<HTMLElement>("[role=tooltip]")!;
  box.getBoundingClientRect = () => rect(0, 0, 500, 300);
  mark.getBoundingClientRect = () => rect(left, 100, 100, 20);
  tip.getBoundingClientRect = () => (tip.style.position === "fixed" ? rect(0, 0, 200, 40) : rect(left, 124, 200, 40));
  return { mark, tip };
}

describe("placeHoverText", () => {
  afterEach(() => vi.restoreAllMocks());
  const page = () => {
    vi.spyOn(document.documentElement, "clientWidth", "get").mockReturnValue(1000);
    vi.spyOn(document.documentElement, "clientHeight", "get").mockReturnValue(800);
  };

  it("leaves text that fits where the stylesheet puts it", () => {
    page();
    const { mark, tip } = markAt(50);
    placeHoverText(mark);
    expect(tip.getAttribute("style")).toBeNull();
  });

  it("draws text a box would cut off over the page, above the mark and ending where the mark ends", () => {
    page();
    const { mark, tip } = markAt(390);
    placeHoverText(mark);
    expect(tip.style.position).toBe("fixed");
    expect(tip.style.left).toBe("290px");
    expect(tip.style.top).toBe("56px");
  });
});
