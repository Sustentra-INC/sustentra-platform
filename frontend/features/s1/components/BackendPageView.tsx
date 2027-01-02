"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

import { useOpenedSource } from "./DocumentContentView";
import { Dropdown } from "./Dropdown";
import type { AddableField, AddedEntry } from "./ExtractionReview";

import { api, apiPath } from "../../../lib/api";
import { useUnitBox } from "../hooks/useUnitBox";
import type { PageMark, ReviewSpan } from "../types/review";
import { isReferenceMark, markName, markState } from "../utils/markState";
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
/** One list for every render, so the marks are only worked out again when they change. */
const NO_MARKS: PageMark[] = [];

export function BackendPageView({
  documentId,
  span: askedSpan,
  marks: given = NO_MARKS,
  onPickMark: pickGiven,
  openPage: askedPage,
  selectedMarkIds: askedIds,
  pageNote,
  highlighting = false,
  onAddValue,
  fields,
  goTo,
  overlay,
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
  /** Highlight mode: drag a box over the page to add the figure under it (B-1). */
  highlighting?: boolean;
  /** Saves the value with its box; answers when the server has it. */
  onAddValue?: (entry: AddedEntry) => Promise<void> | void;
  /** The fields of the document's type the figure can be saved as. */
  fields?: AddableField[];
  /** A new object turns to its page (when it names one) and brings the selected highlight into view, keeping the zoom. */
  goTo?: { page: number | null } | null;
  /** Drawn over the page image and its highlights: the text a reviewer can select. */
  overlay?: (page: number) => ReactNode;
}) {
  const link = useOpenedSource(given, askedIds?.join("|") ?? (askedSpan ? boxKey(askedSpan) : null));
  const marks = link.marks;
  const span = link.at ? link.at.span : askedSpan;
  const openPage = link.at?.page ?? askedPage;
  const selectedMarkIds = link.selectedIds ?? askedIds;
  const onPickMark = pickGiven || link.at
    ? (mark: PageMark) => {
        if (link.leave([mark.id]).length) pickGiven?.(mark);
      }
    : undefined;
  const [pages, setPages] = useState<number | null>(null);
  const [page, setPage] = useState(span?.page ?? openPage ?? 1);
  const [failed, setFailed] = useState(false);
  const [zoom, setZoom] = useState(0);
  const mark = useRef<HTMLElement | null>(null);
  const [went, setWent] = useState(goTo);
  if (went !== goTo) {
    setWent(goTo);
    if (goTo?.page) setPage(goTo.page);
  }
  useEffect(() => {
    if (goTo) mark.current?.scrollIntoView({ block: "center", inline: "nearest", behavior: scrollBehavior() });
  }, [goTo]);
  const sheet = useRef<HTMLDivElement>(null);
  // The box being drawn, then the box drawn, as fractions of the page image.
  const [drag, setDrag] = useState<{ x: number; y: number; x2: number; y2: number } | null>(null);
  const [drawn, setDrawn] = useState<{ page: number; x: number; y: number; width: number; height: number } | null>(null);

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

  const drawing = highlighting && Boolean(onAddValue) && Boolean(fields?.length);
  const at = (event: { clientX: number; clientY: number }) => {
    const box = sheet.current?.getBoundingClientRect();
    if (!box || !box.width || !box.height) return null;
    const clamp = (n: number) => Math.min(1, Math.max(0, n));
    return { x: clamp((event.clientX - box.left) / box.width), y: clamp((event.clientY - box.top) / box.height) };
  };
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
      {drawing && drawn && fields && onAddValue ? (
        <PageAddForm
          fields={fields}
          onCancel={() => setDrawn(null)}
          onAdd={(entry) =>
            Promise.resolve(onAddValue({ ...entry, page: drawn.page, place: { kind: "page", page: drawn.page, region: { x: drawn.x, y: drawn.y, width: drawn.width, height: drawn.height } } })).then(() => setDrawn(null))
          }
        />
      ) : null}
      {pageNote ? (
        <p className="s1-mb-notlocated s1-pv__note" role="status">
          {pageNote}
        </p>
      ) : null}
      <div className="s1-pv__page">
        <div className="s1-pv__sheet" ref={sheet} style={{ width: `${ZOOM_STEPS[zoom]}%` }}>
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
                className={`s1-pv__box s1-pv__box--${isReferenceMark(group) ? "reference" : markState(group)}${selected ? " is-sel" : ""}`}
                style={place(first.span)}
                title={name}
                aria-label={`Select ${name}`}
                aria-current={selected || undefined}
                onClick={() => onPickMark?.(first)}
              />
            );
          })}
          {overlay?.(page)}
          {drawing ? (
            <div
              className="s1-pv__draw"
              data-testid="highlight-layer"
              onPointerDown={(e) => {
                const p = at(e);
                if (!p) return;
                e.currentTarget.setPointerCapture?.(e.pointerId);
                setDrawn(null);
                setDrag({ x: p.x, y: p.y, x2: p.x, y2: p.y });
              }}
              onPointerMove={(e) => {
                const p = at(e);
                if (p && drag) setDrag({ ...drag, x2: p.x, y2: p.y });
              }}
              onPointerUp={(e) => {
                const p = at(e);
                if (!drag || !p) return setDrag(null);
                const box = { x: Math.min(drag.x, p.x), y: Math.min(drag.y, p.y), width: Math.abs(p.x - drag.x), height: Math.abs(p.y - drag.y) };
                setDrag(null);
                if (box.width > 0.002 && box.height > 0.002) setDrawn({ page, ...box });
              }}
            />
          ) : null}
          {drag ? (
            <div className="s1-pv__drawn" style={{ left: `${Math.min(drag.x, drag.x2) * 100}%`, top: `${Math.min(drag.y, drag.y2) * 100}%`, width: `${Math.abs(drag.x2 - drag.x) * 100}%`, height: `${Math.abs(drag.y2 - drag.y) * 100}%` }} />
          ) : null}
          {drawn && drawn.page === page ? (
            <div className="s1-pv__drawn" style={{ left: `${drawn.x * 100}%`, top: `${drawn.y * 100}%`, width: `${drawn.width * 100}%`, height: `${drawn.height * 100}%` }} />
          ) : null}
          {/* The selected value has no highlight of its own here (its document was withdrawn, or
              the page is not interactive): its place is still shown. */}
          {onThisPage && !boxes.some((group) => boxKey(group[0].span) === selectedKey) ? (
            <div ref={keepMark} className="s1-pv__box s1-pv__box--alone is-sel" style={place(span)} aria-label="The extracted value" />
          ) : null}
        </div>
      </div>
      {!span && !pageNote && !selectedMarkIds ? <p className="s1-muted s1-pv__note">The value&rsquo;s position was not recorded; check it on the page.</p> : null}
    </div>
  );
}

/** The figure under a drawn box: which field it is, its value and unit. */
function PageAddForm({
  fields,
  onAdd,
  onCancel,
}: {
  fields: AddableField[];
  onAdd: (entry: AddedEntry) => Promise<void>;
  onCancel: () => void;
}) {
  const [fieldName, setFieldName] = useState(fields[0]?.fieldName ?? "");
  const [value, setValue] = useState("");
  const { unit, setUnit, missing: unitMissing, fieldPicked } = useUnitBox(fields.find((f) => f.fieldName === fieldName));
  const [newRecord, setNewRecord] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const replaces = !newRecord && Boolean(fields.find((f) => f.fieldName === fieldName)?.hasValue);
  return (
    <form
      className="s1-pv__addform"
      onSubmit={(e) => {
        e.preventDefault();
        if (!fieldName || !value.trim() || unitMissing || (replaces && !note.trim()) || busy) return;
        setBusy(true);
        setProblem(null);
        onAdd({
          whatItIs: fields.find((f) => f.fieldName === fieldName)?.label ?? fieldName,
          value: value.trim(),
          unit: unit.trim(),
          page: 1,
          fieldName,
          newRecord,
          ...(note.trim() ? { note: note.trim() } : {}),
        })
          .catch((error: unknown) => setProblem(error instanceof Error ? error.message : "The value wasn't saved."))
          .finally(() => setBusy(false));
      }}
    >
      <div>
        <span id="pageadd-what">What it is</span>
        <Dropdown
          value={fieldName}
          onChange={(next) => {
            setFieldName(next);
            fieldPicked(fields.find((f) => f.fieldName === next));
          }}
          options={fields.map((f) => ({ value: f.fieldName, label: f.label }))}
          labelId="pageadd-what"
        />
      </div>
      <div>
        <span id="pageadd-record">Record</span>
        <Dropdown
          value={newRecord ? "new" : "this"}
          onChange={(v) => setNewRecord(v === "new")}
          options={[
            { value: "this", label: "This record" },
            { value: "new", label: "A new record" },
          ]}
          labelId="pageadd-record"
        />
      </div>
      <label>
        <span>Value</span>
        <input className="s1-input" value={value} onChange={(e) => setValue(e.target.value)} />
      </label>
      <label>
        <span>Unit</span>
        <input className="s1-input" value={unit} onChange={(e) => setUnit(e.target.value)} />
      </label>
      <label>
        <span>Reason{replaces ? "" : " (optional)"}</span>
        <input className="s1-input" value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} />
      </label>
      <button className="s1-button s1-button--pri s1-button--compact" type="submit" disabled={!value.trim() || unitMissing || (replaces && !note.trim()) || busy}>
        Add value
      </button>
      <button className="s1-linklike" type="button" onClick={onCancel}>
        Cancel
      </button>
      {problem ? (
        <p className="s1-field-error" role="alert">
          {problem}
        </p>
      ) : null}
    </form>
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
