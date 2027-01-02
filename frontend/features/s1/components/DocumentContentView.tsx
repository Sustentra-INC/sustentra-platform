"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { api, apiPath } from "../../../lib/api";
import type { PageMark } from "../types/review";
import { isReferenceMark, markName, markState } from "../utils/markState";
import { inSight, revealCell } from "../utils/revealCell";
import { scrollBehavior } from "../utils/motion";
import { RenderedDocumentView, selectedLineHasBlock, type LayoutSelection, type RenderedDocument } from "./RenderedDocumentView";
import { columnLetter, findInLine, sameText, type OpenedPlace } from "../utils/sourceAnchor";

/**
 * A workbook, CSV, Word or text file as the parsers read it, with every extracted value
 * marked where it was read: a cell in a grid, or the words in a line. These files have no
 * page to outline a value on, so their content is drawn instead (GET /documents/{id}/content).
 *
 * Clicking a mark selects its value; a spot holding several values (a date range read as
 * both the start and the end) selects the next of them on each click. The selected value is
 * scrolled into view. With `reveal`, one of those marks' cells is kept in sight instead: on opening, and when asked again.
 */
export interface SheetContent {
  name: string | null;
  columns: number;
  /** `cells` is the text as it was read, which marks are matched on; `shown` is what to print instead, by column (a
   *  date cell, as the sheet itself prints it). */
  rows: { number: number | null; cells: (string | null)[]; shown?: Record<string, string> }[];
  /** A workbook sheet whose cells were not sent with the file: read when it is opened. */
  loaded?: false;
  /** The rows here are not all of the sheet. */
  truncated?: boolean;
}

export type DocumentContent =
  | { kind: "sheets"; sheets: SheetContent[]; truncated: boolean }
  | { kind: "lines"; lines: string[]; truncated: boolean };

/** The source link that opened the document: a new object each time one is clicked, so its place shows again; `at` when
 *  the link names a place no value or fact of the page marks (a facility's row in a list). */
export interface OpenedSource {
  at?: OpenedPlace;
}
export const OpenedSourceContext = createContext<OpenedSource | null>(null);
const SOURCE_ID = "opened-source";
// What was selected when a link opened, and whether the reviewer has picked something since: kept by the link, as a
// viewer is drawn again for another page or value.
const PICKED = new WeakMap<OpenedSource, { seen: string | null; left: boolean }>();

/** The opened link's mark beside the page's own, selected until the reviewer picks something else, on the document or
 *  beside it. `asked` is what the page has selected. */
export function useOpenedSource(given: PageMark[], asked: string | null) {
  const opened = useContext(OpenedSourceContext);
  const [, setLeft] = useState<OpenedSource | null>(null);
  const at = opened?.at;
  let state = opened && at ? PICKED.get(opened) : undefined;
  if (opened && at && !state) PICKED.set(opened, (state = { seen: asked, left: false }));
  else if (state && asked !== null && state.seen !== asked) {
    state.left = state.left || state.seen !== null;
    state.seen = asked;
  }
  const marks = useMemo<PageMark[]>(
    () => (at && (at.anchor || at.span) ? [...given, { id: SOURCE_ID, label: at.label, reviewState: "to_review", span: at.span, anchor: at.anchor, rawText: at.rawText }] : given),
    [given, at]
  );
  const on = Boolean(at) && !state?.left;
  /** A click on the document: the ids that are not the link's own. */
  const leave = (ids: string[]) => {
    const own = ids.filter((id) => id !== SOURCE_ID);
    if (own.length && state && opened) {
      state.left = true;
      setLeft(opened);
    }
    return own;
  };
  return { opened, at: on ? at : undefined, marks, selectedIds: on ? SOURCE_IDS : null, leave };
}
const SOURCE_IDS = [SOURCE_ID];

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
  place,
  reveal,
}: {
  /** A quote that is not located: the sheet and cell its link names, opened and brought into view, nothing marked. */
  place?: { sheet: string; cell: string } | null;
  /** A new object shows the selected value's sheet again and brings it into view. */
  goTo?: object | null;
  /** Workbooks and CSVs: the marks that hold the number to keep in sight, the first one first. Brought into view when the
   *  file opens and when the value is asked for again, unless one already shows. */
  reveal?: string[];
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
  const [sent, setContent] = useState<DocumentContent | null>(null);
  const [failed, setFailed] = useState(false);
  const { content, missing, read, forget } = useSheets(documentId, sent, !load);
  const link = useOpenedSource(given, askedId);
  const { opened, marks } = link;
  const selectedId = link.selectedIds ? link.selectedIds[0] : askedId;
  const selectedIds = link.selectedIds ?? askedIds;
  const onPickAmong = (ids: string[]) => {
    const own = link.leave(ids);
    if (own.length) pickGiven?.(own);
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

  // A source link or a quote has its own place to show. A row marked as a whole has no cell to single out: it is scrolled
  // to as any selected mark is.
  const wanted = useMemo(
    () => (reveal && !link.selectedIds && !place && content?.kind === "sheets" ? reveal.flatMap((id) => [...spots.values()].filter((e) => e.spot.column !== null && e.ids.includes(id)).map((e) => e.spot)) : []),
    [reveal, link.selectedIds, place, content, spots]
  );
  const wantedKey = wanted.map((spot) => spot.key).join(" ");
  // The sheet the file opened on for that number, kept when nothing else says which sheet to show.
  const [home, setHome] = useState<number | null>(null);
  // The total can arrive after the file: a reviewer who has already scrolled or clicked is left where they are.
  const [touched, setTouched] = useState(false);
  const touch = () => setTouched(true);
  if (home === null && !touched && askedId === null && wanted.length) setHome(wanted[0].sheet);
  // The selected value's sheet opens unless the reviewer picked another tab for it.
  const named = !selectedSpot && place && content?.kind === "sheets" ? content.sheets.findIndex((x) => x.name === place.sheet) : -1;
  const sheet = (sheetChoice.forId === selectedId && sheetChoice.again === again ? sheetChoice.sheet : null) ?? selectedSpot?.sheet ?? home ?? Math.max(named, 0);
  const current = content?.kind === "sheets" ? content.sheets[sheet] : undefined;
  // The row that has to show on the open sheet: the selected value's, else the quantity's, else the link's.
  const targetRow = selectedSpot?.sheet === sheet ? selectedSpot.row : (wanted.find((s) => s.sheet === sheet)?.row ?? (named === sheet ? Number(place?.cell.replace(/^[A-Z]+/i, "")) : null));
  // A sheet that could not be read is asked again each time it is opened: its tab, or a source or value on it.
  useEffect(() => {
    forget(sheet);
  }, [sheet, again, selectedId, forget]);
  useEffect(() => {
    if (current) read(sheet, targetRow);
  }, [current, sheet, targetRow, read]);
  useEffect(() => {
    if (wantedKey) return;
    selectedRef.current?.scrollIntoView({ block: "center", inline: "nearest", behavior: scrollBehavior() });
  }, [selectedSpot, content, sheet, again, place, wantedKey]);
  const grid = useRef<HTMLDivElement>(null);
  const shown = useRef(false);
  useEffect(() => {
    // With nothing selected this is the opening, done once: the reviewer's own scrolling is left alone after it.
    if (!wantedKey || (askedId === null && (shown.current || touched)) || current?.loaded === false) return;
    const cells = wanted.flatMap((spot) => {
      if (spot.sheet !== sheet) return [];
      const at = grid.current?.querySelector<HTMLElement>(`[data-cell="${columnLetter(spot.column!)}${spot.row}"]`);
      return at ? [at] : [];
    });
    // Rows still to be read hold the number: it is not shown yet.
    if (cells.length || !current?.truncated) shown.current = true;
    if (cells.length && !cells.some(inSight)) revealCell(cells[0]);
    // `wanted` is what `wantedKey` names: typing redraws the marks without moving them, and must not scroll.
  }, [sheet, again, askedId, wantedKey, current]); // eslint-disable-line react-hooks/exhaustive-deps

  const showNamed = (node: HTMLElement | null) => {
    if (node) selectedRef.current = node;
  };

  const cannotShow = (
    <div className="s1-xr-fallback">
      This file cannot be shown here.{" "}
      <a href={apiPath(`/documents/${encodeURIComponent(documentId)}/download`)}>Download it</a> to check the value.
    </div>
  );
  if (failed) return failure ? <>{failure}</> : cannotShow;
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

  if (!current) return <p className="s1-muted">The file has no content to show.</p>;
  const columns = Array.from({ length: Math.max(current.columns, 1) }, (_, i) => i);
  return (
    <div className="s1-cv" onWheel={touch} onPointerDown={touch} onTouchStart={touch} onKeyDown={touch}>
      {content.sheets.length > 1 ? (
        <SheetTabs
          names={content.sheets.map((s, i) => s.name ?? `Sheet ${i + 1}`)}
          active={sheet}
          onOpen={(i) => setSheetChoice({ forId: selectedId, again, sheet: i })}
        />
      ) : null}
      {missing(sheet) ? (
        cannotShow
      ) : current.loaded === false ? (
        <p className="s1-muted">Opening the file…</p>
      ) : (
      <div ref={grid} className="s1-cv__scroll">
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
                    const text = row.shown?.[c] ?? row.cells[c] ?? "";
                    const entry = row.number !== null ? spots.get(`s${sheet}:r${row.number}:c${c}`) : undefined;
                    return (
                      <td
                        key={c}
                        ref={named === sheet && `${columnLetter(c)}${row.number}` === place?.cell ? showNamed : undefined}
                        className={entry ? "s1-cv__cell--marked" : undefined}
                        data-cell={row.number !== null ? `${columnLetter(c)}${row.number}` : undefined}
                      >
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
      )}
      {(content.sheets.some((s) => s.truncated) ? current.truncated : content.truncated) ? <p className="s1-muted s1-cv__note">Only the start of a large file is shown.</p> : null}
    </div>
  );
}

/** The file with each sheet read since it opened. `read` fetches the open sheet's cells when they were not sent, and
 *  the rows around `row` when the sent rows stop before it. `missing` says a sheet could not be read. */
function useSheets(documentId: string, sent: DocumentContent | null, own: boolean) {
  const [more, setMore] = useState<{ of: DocumentContent | null; sheets: Record<number, SheetContent | "failed"> }>({ of: null, sheets: {} });
  const asked = useRef<{ of: DocumentContent | null; queries: Set<string> }>({ of: null, queries: new Set() });
  const failures = useRef(new Map<string, number>()); // queries that failed, with their sheet
  const content = useMemo<DocumentContent | null>(() => {
    if (sent?.kind !== "sheets" || more.of !== sent) return sent;
    return { ...sent, sheets: sent.sheets.map((s, i) => { const read = more.sheets[i]; return read && read !== "failed" ? read : s; }) };
  }, [sent, more]);
  const read = useCallback(
    (index: number, row: number | null | undefined) => {
      if (!own || sent?.kind !== "sheets" || content?.kind !== "sheets") return;
      const sheet = content.sheets[index];
      if (!sheet?.name) return;
      const last = sheet.loaded === false ? 0 : (sent.sheets[index].rows.at(-1)?.number ?? 0);
      const beyond = sheet.truncated && row && row > last && !sheet.rows.some((r) => r.number === row);
      if (sheet.loaded !== false && !beyond) return;
      const query = `sheet=${encodeURIComponent(sheet.name)}&${beyond ? `cell=A${row}` : "whole=true"}`;
      if (asked.current.of !== sent) asked.current = { of: sent, queries: new Set() };
      if (asked.current.queries.has(query)) return;
      asked.current.queries.add(query);
      const keep = (next: (was: SheetContent) => SheetContent | "failed") =>
        setMore((prev) => {
          const sheets = prev.of === sent ? prev.sheets : {};
          const was = sheets[index];
          return { of: sent, sheets: { ...sheets, [index]: next(was && was !== "failed" ? was : sent.sheets[index]) } };
        });
      api<DocumentContent>(`/documents/${encodeURIComponent(documentId)}/content?${query}`)
        .then((body) => {
          const got = body.kind === "sheets" ? body.sheets[0] : undefined;
          if (!got) throw new Error("no sheet");
          keep((was) => {
            if (!beyond) return got;
            const rows = new Map([...was.rows, ...got.rows].map((r) => [r.number, r]));
            return { ...was, columns: Math.max(was.columns, got.columns), rows: [...rows.values()].sort((a, b) => (a.number ?? 0) - (b.number ?? 0)) };
          });
        })
        .catch(() => {
          failures.current.set(query, index);
          // Rows around a source that can't be read leave the sheet as it was.
          if (!beyond) keep(() => "failed");
        });
    },
    [documentId, sent, content, own]
  );
  const forget = useCallback((index: number) => {
    for (const [query, of] of failures.current) {
      if (of !== index) continue;
      failures.current.delete(query);
      asked.current.queries.delete(query);
    }
    setMore((prev) => {
      if (prev.sheets[index] !== "failed") return prev;
      const sheets = { ...prev.sheets };
      delete sheets[index];
      return { of: prev.of, sheets };
    });
  }, []);
  const missing = (index: number) => more.of === sent && more.sheets[index] === "failed";
  return { content, missing, read, forget };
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
