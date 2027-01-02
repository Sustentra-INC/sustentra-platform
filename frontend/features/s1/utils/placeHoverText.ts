/**
 * Hover text sits under its mark. Where that would cut it off (a table's or box's edge, the window's) or lay it over
 * the sign-off's own buttons, it is drawn over the page instead: above the mark, its right edge on the mark's.
 */
export function placeHoverText(mark: HTMLElement) {
  const tip = mark.querySelector<HTMLElement>(":scope > [role=tooltip]");
  if (!tip) return;
  tip.removeAttribute("style");
  const text = tip.getBoundingClientRect();
  if (!text.width || !obstructed(mark, tip, text)) return;

  const at = mark.getBoundingClientRect();
  const gap = text.top - at.bottom;
  // Placed at the corner first: its size there, and where "0, 0" really is inside the panel it belongs to.
  Object.assign(tip.style, { position: "fixed", left: "0", top: "0" });
  const corner = tip.getBoundingClientRect();
  const left = Math.max(0, Math.min(at.right - corner.width, document.documentElement.clientWidth - corner.width));
  const above = at.top - gap - corner.height;
  Object.assign(tip.style, { left: `${left - corner.left}px`, top: `${(above >= 0 ? above : at.bottom + gap) - corner.top}px` });
}

function obstructed(mark: HTMLElement, tip: HTMLElement, text: DOMRect): boolean {
  if (text.left < 0 || text.top < 0 || text.right > document.documentElement.clientWidth || text.bottom > document.documentElement.clientHeight) return true;
  for (let box: HTMLElement | null = mark; box && box !== document.body; box = box.parentElement) {
    const { overflowX, overflowY } = getComputedStyle(box);
    if (overflowX === "visible" && overflowY === "visible") continue;
    const edge = box.getBoundingClientRect();
    if (text.left < edge.left || text.right > edge.right || text.top < edge.top || text.bottom > edge.bottom) return true;
  }
  const buttons = mark.closest(".s1-cp-signoff, .s1-signoff")?.querySelectorAll("button") ?? [];
  const over = [...buttons].some((button) => {
    const b = button.getBoundingClientRect();
    return b.left < text.right && b.right > text.left && b.top < text.bottom && b.bottom > text.top;
  });
  if (over) return true;
  // Something drawn on top of it (a pinned column, a later heading). Edges' middles: its rounded corners are not hit.
  const [midX, midY] = [(text.left + text.right) / 2, (text.top + text.bottom) / 2];
  return [
    [midX, text.top + 1],
    [midX, text.bottom - 1],
    [text.left + 1, midY],
    [text.right - 1, midY],
  ].some(([x, y]) => {
    const top = document.elementFromPoint?.(x, y);
    return Boolean(top && !tip.contains(top));
  });
}

const watched = new WeakSet<HTMLElement>();

/** Places the text when its mark is pointed at or focused, and keeps it there while the page scrolls under it. */
export function showHoverText(mark: HTMLElement) {
  placeHoverText(mark);
  if (watched.has(mark)) return;
  watched.add(mark);
  const again = () => {
    if (mark.isConnected && (mark.matches(":hover") || mark.matches(":focus"))) return placeHoverText(mark);
    watched.delete(mark);
    window.removeEventListener("scroll", again, true);
    window.removeEventListener("resize", again);
  };
  window.addEventListener("scroll", again, true);
  window.addEventListener("resize", again);
}
