"use client";

import { useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";

import { pageWords, type PageWord } from "./pdfText";
import type { DocumentSelection } from "./selection";

interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** The words whose middle is in a box, in reading order. */
export function wordsIn(words: PageWord[], box: Box): string {
  return words
    .filter((w) => {
      const [cx, cy] = [w.x + w.width / 2, w.y + w.size / 2];
      return cx >= box.x && cx <= box.x + box.width && cy >= box.y && cy <= box.y + box.height;
    })
    .sort((a, b) => (Math.abs(a.y - b.y) < Math.min(a.size, b.size) / 2 ? a.x - b.x : a.y - b.y))
    .map((w) => w.text)
    .join(" ");
}

/**
 * Lies over a page's picture and its highlights. On words, dragging selects them as text; anywhere else (a scan has no
 * words) dragging draws a box. Either way the reviewer's selection goes to `onSelect` with its place on the page.
 */
export function PageTextLayer({ documentId, page, hasText, selecting, onSelect }: { documentId: string; page: number; hasText: boolean; /** Something is selected: a drawn box shows until it is used or let go. */ selecting: boolean; onSelect: (selection: DocumentSelection | null) => void }) {
  const layer = useRef<HTMLDivElement>(null);
  const boxed = useRef<HTMLDivElement>(null);
  const [read, setRead] = useState<{ page: number; words: PageWord[] } | null>(null);
  const [drag, setDrag] = useState<{ x: number; y: number; x2: number; y2: number } | null>(null);
  const [drawn, setDrawn] = useState<{ page: number; box: Box } | null>(null);
  const words = useMemo(() => (read?.page === page ? read.words : []), [read, page]);

  useEffect(() => {
    if (!hasText) return;
    let live = true;
    void pageWords(documentId, page).then((found) => {
      if (live) setRead({ page, words: found });
    });
    return () => {
      live = false;
    };
  }, [documentId, page, hasText]);

  // Each run of words is stretched to the width it has on the page, so what is selected is what is seen. The sizes are
  // shares of the page, so once is enough: zooming keeps them.
  useLayoutEffect(() => {
    const sheet = layer.current;
    if (!sheet || !words.length) return;
    const fit = () => {
      const { width, height } = sheet.getBoundingClientRect();
      if (!width || !height) return false; // the picture is still loading
      const runs = Array.from(sheet.querySelectorAll<HTMLElement>(".s1-dp-word"));
      const natural = runs.map((run) => run.offsetWidth);
      runs.forEach((run, i) => {
        if (natural[i]) run.style.transform = `scaleX(${(words[i].width * width) / natural[i]})`;
      });
      return true;
    };
    if (fit() || typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(() => {
      if (fit()) watch.disconnect();
    });
    watch.observe(sheet);
    return () => watch.disconnect();
  }, [words]);

  /** The words selected as text on this page, as one box round them. */
  function textSelection(): DocumentSelection | null {
    const selected = window.getSelection();
    const sheet = layer.current;
    if (!selected || selected.isCollapsed || !selected.rangeCount || !sheet || !selected.toString().trim()) return null;
    const range = selected.getRangeAt(0);
    if (!sheet.contains(range.commonAncestorContainer)) return null;
    const frame = sheet.getBoundingClientRect();
    const rects = Array.from(range.getClientRects()).filter((r) => r.width > 1 && r.height > 1);
    if (!rects.length || !frame.width || !frame.height) return null;
    const clamp = (n: number) => Math.min(1, Math.max(0, n));
    const [left, top] = [clamp((Math.min(...rects.map((r) => r.left)) - frame.left) / frame.width), clamp((Math.min(...rects.map((r) => r.top)) - frame.top) / frame.height)];
    const [right, bottom] = [clamp((Math.max(...rects.map((r) => r.right)) - frame.left) / frame.width), clamp((Math.max(...rects.map((r) => r.bottom)) - frame.top) / frame.height)];
    if (right <= left || bottom <= top) return null;
    return {
      text: selected.toString(),
      location: { kind: "page", page, region: { x: left, y: top, width: right - left, height: bottom - top } },
      rect: () => {
        const box = range.getBoundingClientRect();
        return { left: box.left, top: box.top, bottom: box.bottom };
      },
    };
  }

  const at = (e: { clientX: number; clientY: number }) => {
    const frame = layer.current?.getBoundingClientRect();
    if (!frame?.width || !frame.height) return null;
    return { x: Math.min(1, Math.max(0, (e.clientX - frame.left) / frame.width)), y: Math.min(1, Math.max(0, (e.clientY - frame.top) / frame.height)) };
  };

  /** A plain click goes to the highlight under it. */
  function clickThrough(e: ReactPointerEvent) {
    const under = document.elementsFromPoint?.(e.clientX, e.clientY).find((el) => el.classList.contains("s1-pv__box"));
    if (under instanceof HTMLElement) under.click();
  }

  const shown = drag
    ? { x: Math.min(drag.x, drag.x2), y: Math.min(drag.y, drag.y2), width: Math.abs(drag.x2 - drag.x), height: Math.abs(drag.y2 - drag.y) }
    : selecting && drawn?.page === page
      ? drawn.box
      : null;

  return (
    <div
      ref={layer}
      className="s1-dp-text"
      data-testid="page-text"
      onPointerDown={(e) => {
        if (e.button !== 0) return;
        setDrawn(null);
        onSelect(null);
        if (e.target !== layer.current) return; // on a word: the browser selects text
        const p = at(e);
        if (!p) return;
        e.preventDefault();
        window.getSelection()?.removeAllRanges();
        layer.current?.setPointerCapture?.(e.pointerId);
        setDrag({ x: p.x, y: p.y, x2: p.x, y2: p.y });
      }}
      onPointerMove={(e) => {
        const p = drag ? at(e) : null;
        if (p && drag) setDrag({ ...drag, x2: p.x, y2: p.y });
      }}
      onPointerCancel={() => setDrag(null)}
      onPointerUp={(e) => {
        if (!drag) {
          const selected = textSelection();
          if (selected) onSelect(selected);
          else clickThrough(e);
          return;
        }
        const p = at(e) ?? { x: drag.x2, y: drag.y2 };
        const box = { x: Math.min(drag.x, p.x), y: Math.min(drag.y, p.y), width: Math.abs(p.x - drag.x), height: Math.abs(p.y - drag.y) };
        setDrag(null);
        if (box.width < 0.004 || box.height < 0.004) {
          clickThrough(e);
          return;
        }
        setDrawn({ page, box });
        onSelect({
          text: wordsIn(words, box),
          location: { kind: "page", page, region: box },
          rect: () => {
            const r = boxed.current?.getBoundingClientRect();
            return r ? { left: r.left, top: r.top, bottom: r.bottom } : null;
          },
        });
      }}
      onKeyUp={() => {
        const selected = textSelection();
        if (selected) onSelect(selected);
      }}
    >
      {words.map((w, i) => (
        <span key={i} className="s1-dp-word" style={{ left: `${w.x * 100}%`, top: `${w.y * 100}%`, fontSize: `${w.size * 100}cqh` }}>
          {w.text}
        </span>
      ))}
      {shown ? (
        <div
          ref={boxed}
          className="s1-pv__drawn"
          style={{ left: `${shown.x * 100}%`, top: `${shown.y * 100}%`, width: `${shown.width * 100}%`, height: `${shown.height * 100}%` }}
        />
      ) : null}
    </div>
  );
}
