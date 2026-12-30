"use client";

import { memo, useMemo, useRef } from "react";

import { apiPath } from "../../../lib/api";
import { BackendPageView } from "../components/BackendPageView";
import { DocumentContentView } from "../components/DocumentContentView";
import type { RecordMark } from "./highlights";
import { firstSpan } from "./highlights";
import { PageTextLayer } from "./PageTextLayer";
import type { DocumentSelection } from "./selection";

/** The file as the app shows it: its pages, or its cells or lines. */
export interface SourceFile {
  documentId: string;
  format: string;
  filename: string;
}

export const isPaged = (file: SourceFile) => file.format === "pdf" || file.format === "image";
export const isContent = (file: SourceFile) =>
  ["xlsx", "csv", "docx"].includes(file.format) || (file.format === "other" && /\.(txt|md|markdown|eml)$/i.test(file.filename));

/** What was selected in a workbook, CSV or text file: a cell, or words on a line. */
export function contentSelection(root: HTMLElement, isCsv: boolean, target: Element | null): DocumentSelection | null {
  const selected = window.getSelection();
  const words = selected && !selected.isCollapsed && selected.rangeCount ? selected.toString().trim() : "";
  const start = words ? selected!.getRangeAt(0).startContainer : null;
  const from = start ? (start.nodeType === 1 ? (start as Element) : start.parentElement) : target;
  if (!from || !root.contains(from)) return null;
  const rectOf = (el: { getBoundingClientRect: () => DOMRect }) => () => {
    const box = el.getBoundingClientRect();
    return { left: box.left, top: box.top, bottom: box.bottom };
  };
  const cell = from.closest<HTMLElement>("[data-cell]");
  if (cell) {
    const text = words || (cell.textContent ?? "").trim();
    // A click on a highlighted cell goes to its field; the words in it can still be selected.
    if (!text || (!words && cell.querySelector("[role=button]"))) return null;
    const sheet = cell.closest<HTMLElement>("[data-sheet]")?.dataset.sheet;
    return { text, location: { kind: "cell", ...(sheet && !isCsv ? { sheet } : {}), cell: cell.dataset.cell! }, rect: rectOf(cell) };
  }
  const line = from.closest<HTMLElement>("[data-line]");
  if (!line || !words) return null;
  return { text: words, location: { kind: "line", line: Number(line.dataset.line) }, rect: rectOf(selected!.getRangeAt(0).cloneRange()) };
}

/** The document on the left of the panel, with the record's highlights on it and text the reviewer can select. Drawn again
 *  only when something on it changes: a long workbook is slow to draw, and typing in the record is not. */
export const DocumentSource = memo(function DocumentSource({
  file,
  marks,
  selected,
  goTo,
  onPick,
  selecting = false,
  onSelect,
}: {
  file: SourceFile;
  marks: RecordMark[];
  /** The field circled on the document. */
  selected: string | null;
  /** A new object brings the field's highlight into view. */
  goTo: { field: string } | null;
  onPick: (field: string) => void;
  /** Text on the document is selected, or a box is drawn round it. */
  selecting?: boolean;
  /** Without it the document can be looked at only. */
  onSelect?: (selection: DocumentSelection | null) => void;
}) {
  const root = useRef<HTMLDivElement>(null);
  const selectedIds = useMemo(() => marks.filter((m) => m.field === selected).map((m) => m.id), [marks, selected]);
  // Where the field was when it was asked for: a highlight moved by an edit does not turn the page.
  const turn = useMemo(() => (goTo ? { page: firstSpan(marks, goTo.field)?.page ?? null } : null), [goTo]); // eslint-disable-line react-hooks/exhaustive-deps
  // The quantity whose number to keep in sight: the one asked for. On opening, only a marked printed total is brought into
  // view; without one the file opens where it always has.
  const reveal = useMemo(() => {
    const field = selected ?? (marks.some((m) => m.field === "quantity" && m.total) ? "quantity" : "quantity_second");
    if (field !== "quantity" && field !== "quantity_second") return undefined;
    const ids = marks.filter((m) => m.field === field && m.id.startsWith(`${field}|number`) && (selected !== null || m.total)).map((m) => m.id);
    return ids.length ? ids : undefined;
  }, [marks, selected]);
  const pick = (id: string) => {
    const field = marks.find((m) => m.id === id)?.field;
    if (field) onPick(field);
  };

  if (isPaged(file)) {
    return (
      <BackendPageView
        documentId={file.documentId}
        span={null}
        openPage={turn?.page ?? marks.find((m) => m.kind === "record" && m.span)?.span?.page ?? null}
        marks={marks}
        selectedMarkIds={selectedIds}
        goTo={turn}
        onPickMark={(mark) => pick(mark.id)}
        overlay={onSelect ? (page) => <PageTextLayer documentId={file.documentId} page={page} hasText={file.format === "pdf"} selecting={selecting} onSelect={onSelect} /> : undefined}
      />
    );
  }
  if (isContent(file)) {
    const report = (target: EventTarget | null) => {
      const found = root.current ? contentSelection(root.current, file.format === "csv", target instanceof Element ? target : null) : null;
      onSelect?.(found);
    };
    return (
      <div ref={root} className="s1-dp-content" onMouseUp={onSelect ? (e) => report(e.target) : undefined} onKeyUp={onSelect ? (e) => e.shiftKey && report(null) : undefined}>
        <DocumentContentView
          documentId={file.documentId}
          layout={file.format === "docx" || /\.eml$/i.test(file.filename)}
          marks={marks}
          selectedId={selectedIds[0] ?? null}
          selectedIds={selectedIds}
          goTo={goTo}
          reveal={reveal}
          onPickAmong={(ids) => pick(ids[0])}
          onLayoutSelect={
            onSelect
              ? (words) => onSelect(words ? { text: words.text, location: { kind: "line", line: words.line }, rect: words.rect } : null)
              : undefined
          }
        />
      </div>
    );
  }
  return (
    <div className="s1-xr-fallback">
      This file has no page view. <a href={apiPath(`/documents/${encodeURIComponent(file.documentId)}/download`)}>Download it</a> to check the value.
    </div>
  );
});
