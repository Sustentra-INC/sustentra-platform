/**
 * Scrolls a viewer's own boxes so a cell of it is in sight. The page itself is never scrolled (as scrollIntoView can),
 * no focus moves, and a cell's sticky column letters and row numbers count as covering what is under them.
 */
interface Box {
  top: number;
  right: number;
  bottom: number;
  left: number;
}

/** The boxes round the cell that cut it off, nearest first, each with the part of it cells can be seen in. */
function frames(cell: HTMLElement): { el: HTMLElement; box: () => Box }[] {
  const found: { el: HTMLElement; box: () => Box }[] = [];
  for (let el = cell.parentElement; el && el !== document.body && el !== document.documentElement; el = el.parentElement) {
    const { overflowX, overflowY } = getComputedStyle(el);
    if (![overflowX, overflowY].some((o) => o === "auto" || o === "scroll" || o === "hidden" || o === "clip")) continue;
    const frame = el;
    found.push({
      el: frame,
      box: () => {
        const { top, right, bottom, left } = frame.getBoundingClientRect();
        const corner = frame.querySelector(":scope > table > thead th")?.getBoundingClientRect();
        return { top: top + (corner?.height ?? 0), right, bottom, left: left + (corner?.width ?? 0) };
      },
    });
  }
  return found;
}

/** Whether the whole cell shows (or, wider than the viewer, its start). Half a pixel of rounding is let by. */
export function inSight(cell: HTMLElement): boolean {
  return frames(cell).every(({ box }) => {
    const [at, of] = [cell.getBoundingClientRect(), box()];
    return at.top >= of.top - 0.5 && at.bottom <= of.bottom + 0.5 && at.left >= of.left - 0.5 && Math.min(at.right, at.left + of.right - of.left) <= of.right + 0.5;
  });
}

export function revealCell(cell: HTMLElement): void {
  for (const { el, box } of frames(cell)) {
    const { overflowX, overflowY } = getComputedStyle(el);
    const [at, of] = [cell.getBoundingClientRect(), box()];
    // Up and down: to the middle. Across: only as far as it takes, so the columns beside it stay where they can.
    if ((overflowY === "auto" || overflowY === "scroll") && (at.top < of.top || at.bottom > of.bottom)) el.scrollTop += (at.top + at.bottom - of.top - of.bottom) / 2;
    if (overflowX !== "auto" && overflowX !== "scroll") continue;
    if (at.left < of.left) el.scrollLeft -= of.left - at.left;
    else if (at.right > of.right) el.scrollLeft += Math.min(at.right - of.right, at.left - of.left);
  }
}
