"use client";

import { useEffect, useRef } from "react";

import type { PageMark, ValueReviewState } from "../types/review";
import { markName, markState } from "../utils/markState";
import { scrollBehavior } from "../utils/motion";

/**
 * A Word or email file in its original layout (B-9, `GET /documents/{id}/rendered`).
 *
 * The server's `html` is sanitized, and is still never put in the page: it is the `srcDoc` of an iframe that runs
 * no script (no `allow-scripts`; a CSP of `script-src 'none'` inside it as well). `allow-same-origin` lets this page
 * outline values in that document and scroll to one; with scripts off, nothing in the file can run.
 */
export interface LineMapEntry {
  line: number;
  block: number | null;
  start?: number;
  end?: number;
  reason?: string;
}

export interface RenderedDocument {
  kind: "html";
  format: "docx" | "eml";
  html: string;
  blocks: number;
  lines: number;
  truncated: boolean;
  line_map: LineMapEntry[];
}

/** The marks that sit on a line of the file, by the line they were read from. */
export function marksByLine(marks: PageMark[]): Map<number, PageMark[]> {
  const byLine = new Map<number, PageMark[]>();
  for (const mark of marks) {
    if (mark.anchor?.kind !== "line") continue;
    byLine.set(mark.anchor.line, [...(byLine.get(mark.anchor.line) ?? []), mark]);
  }
  return byLine;
}

/** Whether the selected value's line has a place in the layout; false means the lines view is the place to show it. */
export function selectedLineHasBlock(rendered: RenderedDocument, marks: PageMark[], selectedId: string | null): boolean {
  if (!selectedId) return true;
  const line = marks.find((m) => m.id === selectedId)?.anchor;
  if (line?.kind !== "line") return true;
  const entry = rendered.line_map.find((e) => e.line === line.line);
  return !entry || entry.block !== null;
}

const SANDBOX = "allow-same-origin allow-popups allow-popups-to-escape-sandbox";
const CSP = "default-src 'none'; script-src 'none'; img-src data:; style-src 'unsafe-inline'";

/** The tokens' colours, read where this page can see them: an iframe does not inherit the page's custom properties. */
function colours(): Record<ValueReviewState | "ink" | "selected" | "line", string> {
  const css = getComputedStyle(document.documentElement);
  const read = (name: string, fallback: string) => css.getPropertyValue(name).trim() || fallback;
  return {
    to_review: read("--hl-to-review", "transparent"),
    accepted: read("--hl-accepted", "transparent"),
    corrected: read("--hl-corrected", "transparent"),
    requested: read("--hl-requested", "transparent"),
    rejected: read("--state-blocking-bg", "transparent"),
    ink: read("--ink", "inherit"),
    line: read("--line-strong", "currentColor"),
    selected: read("--brand-ink", "currentColor"),
  };
}

function frameDocument(html: string): string {
  const c = colours();
  const style = `body{font:14px/1.5 -apple-system,BlinkMacSystemFont,"Helvetica Neue",Arial,sans-serif;color:${c.ink};margin:12px}
table{border-collapse:collapse}td,th{border:1px solid ${c.line};padding:4px 8px}img{max-width:100%}
mark{color:inherit;cursor:pointer;border-radius:3px;padding:0 1px}
mark[data-state=to_review]{background:${c.to_review}}mark[data-state=accepted]{background:${c.accepted}}
mark[data-state=corrected]{background:${c.corrected}}mark[data-state=requested]{background:${c.requested}}mark[data-state=rejected]{background:${c.rejected}}
mark[data-selected]{outline:2px solid ${c.selected}}`;
  return `<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${CSP}"><base target="_blank"><style>${style}</style></head><body>${html}</body></html>`;
}

/** Wraps characters [start, end) of an element's text in a mark, across the text nodes that hold them. */
function wrapRange(block: Element, start: number, end: number, make: () => HTMLElement): HTMLElement | null {
  const doc = block.ownerDocument;
  const walker = doc.createTreeWalker(block, NodeFilter.SHOW_TEXT);
  let at = 0;
  let first: HTMLElement | null = null;
  const pieces: { node: Text; from: number; to: number }[] = [];
  for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
    const length = node.data.length;
    const from = Math.max(start - at, 0);
    const to = Math.min(end - at, length);
    if (from < to) pieces.push({ node, from, to });
    at += length;
    if (at >= end) break;
  }
  for (const { node, from, to } of pieces) {
    const range = doc.createRange();
    range.setStart(node, from);
    range.setEnd(node, to);
    const mark = make();
    range.surroundContents(mark);
    first = first ?? mark;
  }
  return first;
}

/** Wraps each value's line, at the characters the line map names, in a mark; the selected value's mark is returned. */
export function outlineMarks(
  doc: Document,
  rendered: RenderedDocument,
  marks: PageMark[],
  selectedId: string | null,
  onPick: (ids: string[]) => void
): HTMLElement | null {
  doc.querySelectorAll("mark[data-ids]").forEach((m) => m.replaceWith(...Array.from(m.childNodes)));
  doc.body.normalize();
  let selectedMark: HTMLElement | null = null;
  for (const [line, lineMarks] of marksByLine(marks)) {
    const entry = rendered.line_map.find((e) => e.line === line);
    if (!entry || entry.block === null || entry.start === undefined || entry.end === undefined) continue;
    const block = doc.querySelector(`[data-b="${entry.block}"]`);
    if (!block) continue;
    const ids = lineMarks.map((m) => m.id);
    const made = wrapRange(block, entry.start, entry.end, () => {
      const mark = doc.createElement("mark");
      mark.dataset.ids = ids.join(" ");
      mark.dataset.state = markState(lineMarks);
      mark.title = markName(lineMarks);
      mark.setAttribute("aria-label", `Select ${markName(lineMarks)}`);
      if (selectedId && ids.includes(selectedId)) mark.dataset.selected = "true";
      mark.addEventListener("click", () => onPick(ids));
      return mark;
    });
    if (made && selectedId && ids.includes(selectedId)) selectedMark = made;
  }
  return selectedMark;
}

export function RenderedDocumentView({
  rendered,
  marks,
  selectedId,
  onPickAmong,
}: {
  rendered: RenderedDocument;
  marks: PageMark[];
  selectedId: string | null;
  onPickAmong?: (ids: string[]) => void;
}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const pick = useRef(onPickAmong);
  const srcDoc = frameDocument(rendered.html);

  /** Outlines every value's line where the line map puts it, and brings the selected one into view. */
  const outline = () => {
    const doc = frame.current?.contentDocument;
    if (!doc?.body) return;
    outlineMarks(doc, rendered, marks, selectedId, (ids) => pick.current?.(ids))?.scrollIntoView({ block: "center", behavior: scrollBehavior() });
  };

  useEffect(() => {
    pick.current = onPickAmong;
  });
  useEffect(outline, [marks, selectedId, rendered, srcDoc]);

  return (
    <iframe
      ref={frame}
      className="s1-cv__layout"
      title="The file in its original layout"
      sandbox={SANDBOX}
      srcDoc={srcDoc}
      onLoad={outline}
    />
  );
}
