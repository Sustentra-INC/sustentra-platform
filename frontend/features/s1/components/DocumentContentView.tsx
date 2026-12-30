"use client";

import { createContext, useContext, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { api, apiPath } from "../../../lib/api";
import { placeOf } from "../document-panel/highlights";
import type { PageMark } from "../types/review";
import { isReferenceMark, markName, markState } from "../utils/markState";
import { scrollBehavior } from "../utils/motion";
import { RenderedDocumentView, selectedLineHasBlock, type LayoutSelection, type RenderedDocument } from "./RenderedDocumentView";
import { columnLetter, findTokens, lineParts, sameText } from "../utils/sourceAnchor";

/**
 * A workbook, CSV, Word or text file as the parsers read it, with every extracted value
 * marked where it was read: a cell in a grid, or the words in a line. These files have no
 * page to outline a value on, so their content is drawn instead (GET /documents/{id}/content).
 *
 * Clicking a mark selects its value; a spot holding several values (a date range read as
 * both the start and the end) selects the next of them on each click. The selected value is
 * scrolled into view.
 */
export interface SheetContent {
  name: string | null;
  columns: number;
  rows: { number: number | null; cells: (string | null)[] }[];
}

export type DocumentContent =
  | { kind: "sheets"; sheets: SheetContent[]; truncated: boolean }
  | { kind: "lines"; lines: string[]; truncated: boolean };

/** The source link that opened the document: a new object each time one is clicked, so its sheet shows again; `cell` when
 *  the link names a cell that no value or fact of the page marks (a facility's row in a list). */
export interface OpenedSource {
  cell?: { sheet?: string; cell: string; label: string };
}
export const OpenedSourceContext = createContext<OpenedSource | null>(null);
const SOURCE_ID = "opened-source";

/** A mark resolved to its spot in the content. */
interface Spot {
  key: string;
  sheet: number;
  row: number | null; // sheets: the row number; lines: the 1-based line
  column: number | null; // sheets: 0-based column; null marks the whole row
  range: [number, number] | null; // lines: the characters, or null for the whole line
}

/** Where each mark sits in the content; marks whose spot is not in it are left out. */
export function placeMarks(content: DocumentContent, marks: PageMark[]): Map<string, { spot: Spot; ids: string[] }> {
  const spots = new Map<string, { spot: Spot; ids: string[] }>();
  const add = (spot: Spot, id: string) => {
    const at = spots.get(spot.key);
    if (at) at.ids.push(id);
    else spots.set(spot.key, { spot, ids: [id] });
  };
  for (const mark of marks) {
    const anchor = mark.anchor;
    if (!anchor) continue;
    if (content.kind === "sheets" && anchor.kind === "cell") {
      const sheet = content.sheets.findIndex((s) => s.name === anchor.sheet);
      if (sheet < 0) continue;
      add({ key: `s${sheet}:r${anchor.row}:c${anchor.column}`, sheet, row: anchor.row, column: anchor.column, range: null }, mark.id);
    } else if (content.kind === "sheets" && anchor.kind === "row") {
      const row = content.sheets[0]?.rows.find((r) => r.number === anchor.row);
      if (!row) continue;
      // The column the extractor recorded; else the one cell whose text is the value (never a
      // cell that merely contains it, like "0" inside a date); else the whole row.
      const column = anchor.column ?? onlyCell(row.cells, mark.rawText);
      add(
        column >= 0
          ? { key: `s0:r${anchor.row}:c${column}`, sheet: 0, row: anchor.row, column, range: null }
          : { key: `s0:r${anchor.row}`, sheet: 0, row: anchor.row, column: null, range: null },
        mark.id
      );
    } else if (content.kind === "lines" && anchor.kind === "line") {
      const text = content.lines[anchor.line - 1];
      if (text === undefined) continue;
      const range = findInLine(text, mark.rawText, anchor.part);
      add(
        { key: range ? `l${anchor.line}:${range[0]}-${range[1]}` : `l${anchor.line}`, sheet: 0, row: anchor.line, column: null, range },
        mark.id
      );
    }
  }
  return spots;
}

export function DocumentContentView({
  documentId,
  marks: given,
  selectedId: askedId,
  onPickAmong: pickGiven,
  load,
  failure,
  layout = false,
  selectedIds: askedIds,
  onLayoutSelect,
  goTo,
}: {
  /** A new object shows the selected value's sheet again and brings it into view. */
  goTo?: object | null;
  documentId: string;
  /** A Word or email file: its original layout is offered (B-9), with the lines as the other view. */
  layout?: boolean;
  /** Another route's content in the same shape (a reply file's), in place of the document's own. */
  load?: () => Promise<DocumentContent>;
  /** What to show when the content can't be read, in place of the download link of the document. */
  failure?: ReactNode;
  marks: PageMark[];
  selectedId: string | null;
  /** Every highlight of the selected field (a number and its unit), in place of `selectedId`. */
  selectedIds?: string[];
  onPickAmong?: (ids: string[]) => void;
  /** The layout view: words were selected on a line (null: the selection is gone). */
  onLayoutSelect?: (selection: LayoutSelection | null) => void;
}) {
  const [content, setContent] = useState<DocumentContent | null>(null);
  const [failed, setFailed] = useState(false);
  const opened = useContext(OpenedSourceContext);
  // The source's cell stays selected until the reviewer picks something else, on the document or beside it.
  const [source, setSource] = useState<{ of: OpenedSource | null; seen: string | null; left: boolean }>({ of: opened, seen: askedId, left: false });
  if (source.of !== opened) setSource({ of: opened, seen: askedId, left: false });
  else if (askedId !== null && source.seen !== askedId) setSource({ of: opened, seen: askedId, left: source.left || source.seen !== null });
  const cell = opened?.cell;
  const marks = useMemo<PageMark[]>(
    () =>
      cell
        ? [...given, { id: SOURCE_ID, label: cell.label, reviewState: "to_review", ...placeOf({ kind: "cell", sheet: cell.sheet, cell: cell.cell }, "") }]
        : given,
    [given, cell]
  );
  const onSource = Boolean(cell) && !source.left;
  const selectedId = onSource ? SOURCE_ID : askedId;
  const selectedIds = useMemo(() => (onSource ? [SOURCE_ID] : askedIds), [onSource, askedIds]);
  const onPickAmong = (ids: string[]) => {
    const own = ids.filter((id) => id !== SOURCE_ID);
    if (!own.length) return;
    setSource((s) => ({ ...s, left: true }));
    pickGiven?.(own);
  };
  const again = goTo ?? opened;
  // A sheet tab the reviewer opened; forgotten as soon as another value is selected or a source is clicked, so the
  // selected value's own sheet always opens.
  const [sheetChoice, setSheetChoice] = useState<{ forId: string | null; again: object | null; sheet: number | null }>({
    forId: selectedId,
    again,
    sheet: null,
  });
  if (sheetChoice.forId !== selectedId || sheetChoice.again !== again) setSheetChoice({ forId: selectedId, again, sheet: null });
  const selectedRef = useRef<HTMLElement | null>(null);
  // B-9: the file in its original layout. null while it loads; "failed" falls back to the lines view without a word.
  const [rendered, setRendered] = useState<RenderedDocument | "failed" | null>(null);
  const [viewChoice, setViewChoice] = useState<"layout" | "lines" | null>(null);

  useEffect(() => {
    let live = true;
    (load ? load() : api<DocumentContent>(`/documents/${encodeURIComponent(documentId)}/content`))
      .then((body) => {
        if (live) setContent(body);
      })
      .catch(() => {
        if (live) setFailed(true);
      });
    return () => {
      live = false;
    };
    // `load` is the caller's: a new one is a new route, which comes with a new document id.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [documentId]);

  useEffect(() => {
    if (!layout) return;
    let live = true;
    api<RenderedDocument>(`/documents/${encodeURIComponent(documentId)}/rendered`)
      .then((body) => {
        if (live) setRendered(body && body.kind === "html" && typeof body.html === "string" ? body : "failed");
      })
      .catch(() => {
        if (live) setRendered("failed");
      });
    return () => {
      live = false;
    };
  }, [documentId, layout]);

  const spots = useMemo(
    () => (content ? placeMarks(content, marks) : new Map<string, { spot: Spot; ids: string[] }>()),
    [content, marks]
  );
  const selectedSpot = useMemo(() => {
    for (const entry of spots.values()) if (selectedId && entry.ids.includes(selectedId)) return entry.spot;
    return null;
  }, [spots, selectedId]);
  // A spot holding several values shows the most urgent state, and names each value with its own.
  const marksOf = (ids: string[]) => ids.flatMap((id) => marks.filter((m) => m.id === id));
  const stateOf = (ids: string[]) => (isReferenceMark(marksOf(ids)) ? "reference" : markState(marksOf(ids)));
  const labelOf = (ids: string[]) => markName(marksOf(ids));

  // The selected value's sheet opens unless the reviewer picked another tab for it.
  const sheet = (sheetChoice.forId === selectedId && sheetChoice.again === again ? sheetChoice.sheet : null) ?? selectedSpot?.sheet ?? 0;
  useEffect(() => {
    selectedRef.current?.scrollIntoView({ block: "center", inline: "nearest", behavior: scrollBehavior() });
  }, [selectedSpot, content, sheet, again]);

  if (failed && failure) return <>{failure}</>;
  if (failed) {
    return (
      <div className="s1-xr-fallback">
        This file cannot be shown here.{" "}
        <a href={apiPath(`/documents/${encodeURIComponent(documentId)}/download`)}>Download it</a> to check the value.
      </div>
    );
  }
  if (!content) return <p className="s1-muted">Opening the file…</p>;

  const isSelected = (ids: string[]) => (selectedIds ? ids.some((id) => selectedIds.includes(id)) : selectedId !== null && ids.includes(selectedId));
  const markRef = (ids: string[]) =>
    isSelected(ids)
      ? (node: HTMLElement | null) => {
          selectedRef.current = node;
        }
      : undefined;

  // The layout shows unless the lines were picked, or the selected value's line has no place in it (a header or footer, or
  // text the converter reshaped): that value is shown in the lines view.
  const layoutAvailable = layout && rendered !== null && rendered !== "failed";
  const layoutOn = layoutAvailable && viewChoice !== "lines" && selectedLineHasBlock(rendered as RenderedDocument, marks, selectedId);
  const viewTabs = layoutAvailable ? (
    <div className="s1-cv__tabs" role="tablist" aria-label="View">
      {(["layout", "lines"] as const).map((v) => (
        <button
          key={v}
          type="button"
          role="tab"
          aria-selected={(v === "layout") === layoutOn}
          className={`s1-cv__tab${(v === "layout") === layoutOn ? " s1-cv__tab--on" : ""}`}
          onClick={() => setViewChoice(v)}
        >
          {v === "layout" ? "Layout" : "Lines"}
        </button>
      ))}
    </div>
  ) : null;

  if (content.kind === "lines" && layoutOn) {
    return (
      <div className="s1-cv">
        {viewTabs}
        <RenderedDocumentView rendered={rendered as RenderedDocument} marks={marks} selectedId={selectedId} selectedIds={selectedIds} onPickAmong={onPickAmong} onSelect={onLayoutSelect} />
      </div>
    );
  }

  if (content.kind === "lines") {
    return (
      <div className="s1-cv">
        {viewTabs}
        <ol className="s1-cv__lines">
          {content.lines.map((text, index) => {
            const line = index + 1;
            const here = Array.from(spots.values()).filter((e) => e.spot.row === line);
            // A value whose text is not on the line (a masked card number) is marked beside the
            // line, so the values that are on the line keep their own marks.
            const whole = here.find((e) => e.spot.range === null);
            const ranged = here.filter((e) => e.spot.range !== null).sort((a, b) => a.spot.range![0] - b.spot.range![0]);
            return (
              <li key={line} className="s1-cv__line" data-line={line}>
                {whole ? (
                  <button
                    type="button"
                    ref={markRef(whole.ids)}
                    className={`${markClass(stateOf(whole.ids), isSelected(whole.ids))} s1-cv__linemark`}
                    title={labelOf(whole.ids)}
                    aria-label={`Select ${labelOf(whole.ids)}`}
                    onClick={() => onPickAmong?.(whole.ids)}
                  >
                    •
                  </button>
                ) : (
                  <span className="s1-cv__linemark" aria-hidden />
                )}
                <span className="s1-cv__text">
                  {segments(text, ranged).map((part, i) =>
                    part.entry ? (
                      <TextMark
                        key={i}
                        markRef={markRef(part.entry.ids)}
                        className={markClass(stateOf(part.entry.ids), isSelected(part.entry.ids))}
                        title={labelOf(part.entry.ids)}
                        aria-label={`Select ${labelOf(part.entry.ids)}`}
                        onPick={() => onPickAmong?.(part.entry!.ids)}
                      >
                        {part.text}
                      </TextMark>
                    ) : (
                      <span key={i}>{part.text}</span>
                    )
                  )}
                </span>
              </li>
            );
          })}
        </ol>
        {content.truncated ? <p className="s1-muted s1-cv__note">Only the start of a long file is shown.</p> : null}
      </div>
    );
  }

  const current = content.sheets[sheet];
  if (!current) return <p className="s1-muted">The file has no content to show.</p>;
  const columns = Array.from({ length: Math.max(current.columns, 1) }, (_, i) => i);
  return (
    <div className="s1-cv">
      {content.sheets.length > 1 ? (
        <SheetTabs
          names={content.sheets.map((s, i) => s.name ?? `Sheet ${i + 1}`)}
          active={sheet}
          onOpen={(i) => setSheetChoice({ forId: selectedId, again, sheet: i })}
        />
      ) : null}
      <div className="s1-cv__scroll">
        <table className="s1-cv__grid" data-sheet={current.name ?? ""}>
          <thead>
            <tr>
              <th className="s1-cv__corner" />
              {columns.map((c) => (
                <th key={c} scope="col" className="s1-cv__colhead">
                  {columnLetter(c)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {current.rows.map((row, r) => {
              const rowSpot = row.number !== null ? spots.get(`s${sheet}:r${row.number}`) : undefined;
              return (
                <tr key={`${row.number ?? "x"}-${r}`}>
                  <th scope="row" className="s1-cv__rowhead">
                    {rowSpot ? (
                      <button
                        type="button"
                        ref={markRef(rowSpot.ids)}
                        className={markClass(stateOf(rowSpot.ids), isSelected(rowSpot.ids))}
                        title={labelOf(rowSpot.ids)}
                        aria-label={`Select ${labelOf(rowSpot.ids)}`}
                        onClick={() => onPickAmong?.(rowSpot.ids)}
                      >
                        {row.number}
                      </button>
                    ) : (
                      row.number
                    )}
                  </th>
                  {columns.map((c) => {
                    const text = row.cells[c] ?? "";
                    const entry = row.number !== null ? spots.get(`s${sheet}:r${row.number}:c${c}`) : undefined;
                    return (
                      <td key={c} className={entry ? "s1-cv__cell--marked" : undefined} data-cell={row.number !== null ? `${columnLetter(c)}${row.number}` : undefined}>
                        {entry ? (
                          <TextMark
                            markRef={markRef(entry.ids)}
                            className={markClass(stateOf(entry.ids), isSelected(entry.ids))}
                            title={labelOf(entry.ids)}
                            aria-label={`Select ${labelOf(entry.ids)}`}
                            onPick={() => onPickAmong?.(entry.ids)}
                          >
                            {text}
                          </TextMark>
                        ) : (
                          text
                        )}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {content.truncated ? <p className="s1-muted s1-cv__note">Only the start of a large file is shown.</p> : null}
    </div>
  );
}

/** The sheets of a workbook, in one row that scrolls: by trackpad, by the wheel, and by the arrow keys, which open the
 *  sheet they move to. The open sheet's tab is kept in view. */
function SheetTabs({ names, active, onOpen }: { names: string[]; active: number; onOpen: (sheet: number) => void }) {
  const row = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const list = row.current;
    const tab = list?.children[active] as HTMLElement | undefined;
    if (!list || !tab) return;
    const [outer, inner] = [list.getBoundingClientRect(), tab.getBoundingClientRect()];
    if (inner.left < outer.left) list.scrollLeft -= outer.left - inner.left;
    else if (inner.right > outer.right) list.scrollLeft += inner.right - outer.right;
  }, [active, names.length]);
  // A mouse wheel turns up and down only: over the tabs it moves along them. (Not React's onWheel, which cannot stop the
  // page scrolling.)
  useEffect(() => {
    const list = row.current;
    if (!list) return;
    const onWheel = (e: WheelEvent) => {
      if (Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
      const before = list.scrollLeft;
      list.scrollLeft += e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY;
      if (list.scrollLeft !== before) e.preventDefault();
    };
    list.addEventListener("wheel", onWheel, { passive: false });
    return () => list.removeEventListener("wheel", onWheel);
  }, []);
  const onKeyDown = (e: KeyboardEvent) => {
    const to = { ArrowRight: active + 1, ArrowLeft: active - 1, Home: 0, End: names.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    const next = Math.max(0, Math.min(names.length - 1, to));
    onOpen(next);
    (row.current?.children[next] as HTMLElement | undefined)?.focus({ preventScroll: true });
  };
  return (
    <div ref={row} className="s1-cv__tabs" role="tablist" aria-label="Sheets" onKeyDown={onKeyDown}>
      {names.map((name, i) => (
        <button
          key={i}
          type="button"
          role="tab"
          aria-selected={i === active}
          tabIndex={i === active ? 0 : -1}
          className={`s1-cv__tab${i === active ? " s1-cv__tab--on" : ""}`}
          onClick={() => onOpen(i)}
        >
          {name}
        </button>
      ))}
    </div>
  );
}

/** The one cell whose whole text is the value, or -1 (none, or more than one). */
function onlyCell(cells: (string | null)[], rawText: string | null | undefined): number {
  const matches = cells.flatMap((cell, i) => (cell !== null && sameText(cell, rawText) ? [i] : []));
  return matches.length === 1 ? matches[0] : -1;
}

/**
 * Where a value sits in its line. The extractor says which part of the line it read (parts
 * split on tabs, 2+ spaces or pipes): the value is looked for in that part, and the whole part
 * is marked if its words differ. Without a part, a label's word is skipped: the value comes
 * after the last tab, else after a ":" or "=", else it is the last match ("kWh" in "Total kWh
 * Used: 96,000 kWh" is the unit, not the label).
 */
function findInLine(text: string, rawText: string | null | undefined, part?: number): [number, number] | null {
  const span = part !== undefined ? lineParts(text).get(part) : undefined;
  if (span) {
    const inPart = findTokens(text.slice(span[0], span[1]), rawText);
    const pick = inPart[inPart.length - 1];
    return pick ? [pick[0] + span[0], pick[1] + span[0]] : span;
  }
  const found = findTokens(text, rawText);
  if (!found.length) return null;
  const tab = text.lastIndexOf("\t");
  const label = tab >= 0 ? tab : Math.max(text.indexOf(":"), text.indexOf("="));
  return found.find(([start]) => label >= 0 && start > label) ?? found[found.length - 1];
}

/** A highlight on words of the file. Not a button element, whose text a browser will not let the reviewer select. */
function TextMark({ markRef, className, title, onPick, children, ...rest }: { markRef?: (node: HTMLElement | null) => void; className: string; title: string; "aria-label": string; onPick: () => void; children: ReactNode }) {
  return (
    <span
      role="button"
      tabIndex={0}
      ref={markRef}
      className={className}
      title={title}
      aria-label={rest["aria-label"]}
      onMouseDown={(e) => {
        // The browser would move the focus here, and drop a selection that starts at the first letter. The keyboard still
        // reaches it.
        const mark = e.currentTarget;
        mark.removeAttribute("tabindex");
        setTimeout(() => mark.setAttribute("tabindex", "0"));
      }}
      onClick={() => {
        // The end of a drag over the words is a selection, not a click on them.
        if (!window.getSelection()?.toString().trim()) onPick();
      }}
      onKeyDown={(e: KeyboardEvent) => {
        if (e.key !== "Enter" && e.key !== " ") return;
        e.preventDefault();
        onPick();
      }}
    >
      {children}
    </span>
  );
}

function markClass(state: PageMark["reviewState"] | "reference", selected: boolean): string {
  return `s1-cv__mark s1-cv__mark--${state}${selected ? " s1-cv__mark--selected" : ""}`;
}

/** A line cut into plain text and marked ranges. Overlapping marks become one mark holding
 *  all their values, so each stays selectable from the document. */
function segments(
  text: string,
  ranged: { spot: Spot; ids: string[] }[]
): { text: string; entry: { spot: Spot; ids: string[] } | null }[] {
  const merged: { start: number; end: number; entry: { spot: Spot; ids: string[] } }[] = [];
  for (const entry of ranged) {
    const [start, end] = entry.spot.range!;
    const last = merged[merged.length - 1];
    if (last && start < last.end) {
      last.end = Math.max(last.end, end);
      last.entry = { spot: last.entry.spot, ids: [...last.entry.ids, ...entry.ids] };
    } else {
      merged.push({ start, end, entry });
    }
  }
  const parts: { text: string; entry: { spot: Spot; ids: string[] } | null }[] = [];
  let at = 0;
  for (const { start, end, entry } of merged) {
    if (start > at) parts.push({ text: text.slice(at, start), entry: null });
    parts.push({ text: text.slice(start, end), entry });
    at = end;
  }
  if (at < text.length) parts.push({ text: text.slice(at), entry: null });
  return parts;
}
