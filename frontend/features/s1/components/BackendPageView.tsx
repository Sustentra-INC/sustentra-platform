"use client";

import { useEffect, useRef, useState } from "react";

import { api, apiPath } from "../../../lib/api";
import type { PageMark, ReviewSpan } from "../types/review";
import { markName, markState } from "../utils/markState";
import { scrollBehavior } from "../utils/motion";

/**
 * The uploaded document's page as an image, every value read from it highlighted where the
 * extractor recorded it, by review state, like the demo's documents. Opens at the selected
 * value's page; the reviewer can page through the rest. Works the same in every browser (a
 * framed PDF cannot be drawn over).
 *
 * Clicking a highlight selects its value, so the reviewer can go from the document to the
 * value as well as back. The selected value's highlight gets the accent ring.
 */
export function BackendPageView({
  documentId,
  span,
  marks = [],
  onPickMark,
  openPage,
  selectedMarkIds,
  pageNote,
}: {
  documentId: string;
  span: ReviewSpan | null;
  marks?: PageMark[];
  onPickMark?: (mark: PageMark) => void;
  /** Open at this page when the selection has no box of its own (its quote was not located). */
  openPage?: number | null;
  /** Every box of the selected value (a quote can run over several lines); the first is scrolled into view. */
  selectedMarkIds?: string[];
  /** A line under the page bar for the page being shown, such as "Quote not located on this page". */
  pageNote?: string | null;
}) {
  const [pages, setPages] = useState<number | null>(null);
  const [page, setPage] = useState(span?.page ?? openPage ?? 1);
  const [failed, setFailed] = useState(false);
  const [zoom, setZoom] = useState(0);
  const mark = useRef<HTMLElement | null>(null);

  useEffect(() => {
    let live = true;
    api<{ pages: number }>(`/documents/${encodeURIComponent(documentId)}/pages`)
      .then((body) => {
        if (live) setPages(body.pages);
      })
      .catch(() => {
        if (live) setFailed(true);
      });
    return () => {
      live = false;
    };
  }, [documentId]);

  const onThisPage = span && span.page === page;
  const boxes = onPickMark ? boxesOnPage(marks, page) : [];
  const selectedKey = onThisPage ? boxKey(span) : null;
  const keepMark = (node: HTMLElement | null) => {
    mark.current = node;
  };
  const src = apiPath(`/documents/${encodeURIComponent(documentId)}/pages/${page}/image`);

  if (failed) {
    return (
      <div className="s1-xr-fallback">
        This file has no page view. <a href={apiPath(`/documents/${encodeURIComponent(documentId)}/download`)}>Download it</a>{" "}
        to check the value.
      </div>
    );
  }

  return (
    <div className="s1-pv">
      <div className="s1-pv__bar">
        <button
          className="s1-button s1-button--compact"
          type="button"
          aria-label="Previous page"
          disabled={page <= 1}
          onClick={() => setPage((p) => Math.max(1, p - 1))}
        >
          ‹
        </button>
        <span className="s1-num s1-muted">
          page {page} of {pages ?? "…"}
        </span>
        <button
          className="s1-button s1-button--compact"
          type="button"
          aria-label="Next page"
          disabled={pages !== null && page >= pages}
          onClick={() => setPage((p) => (pages ? Math.min(pages, p + 1) : p + 1))}
        >
          ›
        </button>
        {span && !onThisPage ? (
          <button className="s1-linklike" type="button" onClick={() => setPage(span.page)}>
            Go to the value (page {span.page})
          </button>
        ) : null}
        {pages !== null && pages > 2 ? (
          <label className="s1-pv__goto">
            Go to page
            <input
              className="s1-input"
              type="number"
              min={1}
              max={pages}
              defaultValue={page}
              key={page}
              onKeyDown={(e) => {
                if (e.key !== "Enter") return;
                const n = Number((e.target as HTMLInputElement).value);
                if (Number.isInteger(n) && n >= 1 && n <= pages) setPage(n);
              }}
            />
          </label>
        ) : null}
        <span className="s1-pv__zoom" role="group" aria-label="Zoom">
          <button
            className="s1-button s1-button--compact"
            type="button"
            aria-label="Zoom out"
            disabled={zoom <= 0}
            onClick={() => setZoom((z) => Math.max(0, z - 1))}
          >
            −
          </button>
          <span className="s1-num s1-muted">{ZOOM_STEPS[zoom]}%</span>
          <button
            className="s1-button s1-button--compact"
            type="button"
            aria-label="Zoom in"
            disabled={zoom >= ZOOM_STEPS.length - 1}
            onClick={() => setZoom((z) => Math.min(ZOOM_STEPS.length - 1, z + 1))}
          >
            +
          </button>
        </span>
        <a
          className="s1-linklike s1-pv__open"
          href={apiPath(`/documents/${encodeURIComponent(documentId)}/preview`)}
          target="_blank"
          rel="noreferrer"
        >
          Open original
        </a>
      </div>
      {valuePages(marks).length > 1 ? (
        <div className="s1-pv__pages" role="group" aria-label="Pages with values">
          <span>Values on</span>
          {valuePages(marks).map((n) => (
            <button
              key={n}
              className={`s1-ws-factab${n === page ? " is-on" : ""}`}
              type="button"
              aria-pressed={n === page}
              onClick={() => setPage(n)}
            >
              p.{n}
            </button>
          ))}
        </div>
      ) : null}
      {pageNote ? (
        <p className="s1-mb-notlocated s1-pv__note" role="status">
          {pageNote}
        </p>
      ) : null}
      <div className="s1-pv__page">
        <div className="s1-pv__sheet" style={{ width: `${ZOOM_STEPS[zoom]}%` }}>
          {/* eslint-disable-next-line @next/next/no-img-element -- an authenticated API image, not a static asset */}
          <img
            className="s1-pv__img"
            src={src}
            alt={`Page ${page} of the uploaded document`}
            onLoad={() => mark.current?.scrollIntoView({ block: "center", behavior: scrollBehavior() })}
          />
          {boxes.map((group) => {
            const [first] = group;
            // Every value on the box, each with its state; the box shows the most urgent one.
            const name = markName(group);
            const selected = selectedMarkIds ? group.some((m) => selectedMarkIds.includes(m.id)) : boxKey(first.span) === selectedKey;
            return (
              <button
                key={first.id}
                ref={selected ? keepMark : undefined}
                type="button"
                className={`s1-pv__box s1-pv__box--${markState(group)}${selected ? " is-sel" : ""}`}
                style={place(first.span)}
                title={name}
                aria-label={`Select ${name}`}
                aria-current={selected || undefined}
                onClick={() => onPickMark?.(first)}
              />
            );
          })}
          {/* The selected value has no highlight of its own here (its document was withdrawn, or
              the page is not interactive): its place is still shown. */}
          {onThisPage && !boxes.some((group) => boxKey(group[0].span) === selectedKey) ? (
            <div ref={keepMark} className="s1-pv__box s1-pv__box--alone is-sel" style={place(span)} aria-label="The extracted value" />
          ) : null}
        </div>
      </div>
      {!span && !pageNote ? <p className="s1-muted s1-pv__note">The value&rsquo;s position was not recorded; check it on the page.</p> : null}
    </div>
  );
}

/** Page widths on offer, as a share of the pane. The page image is drawn at about 144 dpi, so it
 *  stays sharp up to 250%. */
const ZOOM_STEPS = [100, 150, 200, 250];

/** A box's place on the page, as percentages of the page image. */
function place(span: ReviewSpan): { left: string; top: string; width: string; height: string } {
  return { left: `${span.x * 100}%`, top: `${span.y * 100}%`, width: `${span.w * 100}%`, height: `${span.h * 100}%` };
}

/** One key per position on the page: values read from the same line share it. */
function boxKey(span: ReviewSpan): string {
  return [span.x, span.y, span.w, span.h].map((n) => n.toFixed(3)).join("|");
}

/** The values on one page, one box per position: values read from the same line (an amount
 *  and its unit) share a box, so the box is drawn once and a click selects the first of them
 *  (clicking again moves to the next). */
function boxesOnPage(marks: PageMark[], page: number): (PageMark & { span: ReviewSpan })[][] {
  const groups = new Map<string, (PageMark & { span: ReviewSpan })[]>();
  for (const m of marks) {
    const span = m.span;
    if (!span || span.page !== page) continue;
    const key = boxKey(span);
    groups.set(key, [...(groups.get(key) ?? []), { ...m, span }]);
  }
  return Array.from(groups.values());
}

/** The pages that hold at least one value read from the document, in order. */
function valuePages(marks: PageMark[] | undefined): number[] {
  const pages = new Set<number>();
  for (const mark of marks ?? []) if (mark.span?.page) pages.add(mark.span.page);
  return [...pages].sort((a, b) => a - b);
}
