"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { userFacingApiError } from "../api/s1Backend";
import {
  getDocumentLocations,
  getMethodologyReview,
  isEntityRow,
  prefillMethodology,
  type MethodologyReviewData,
  type QuoteAnchor,
  type QuoteLocation,
  type SourceAt,
} from "../api/methodologyReview";
import { placeOf } from "../document-panel/highlights";
import type { PageMark, ReviewSpan, ValueReviewState } from "../types/review";
import { columnLetter } from "../utils/sourceAnchor";
import { aiStatusWords, FieldRow } from "./BackendMethodologyReview";

/**
 * A company summary document (a GHG statement, a management assertion, the inventory workbook)
 * opened on its own: the page with a highlight where each methodology fact was read, and the
 * facts beside it with Edit, Reject and Revert. The facts are Methodology review's own records:
 * every action here is the same call Methodology review makes, so a decision made on either
 * screen is the one decision. Nothing is copied.
 *
 * A quote is highlighted only where the PDF's own text holds it (the server finds it); a quote
 * that is not found on its page says so, and the page still opens where the source cites.
 */

export interface SummaryViewerProps {
  /** The page to open at (the selected quote's, or the cited one when the quote was not located). */
  page: number | null;
  /** The first box of the selected quote, or null when it has none. */
  span: ReviewSpan | null;
  marks: PageMark[];
  /** Every box of the selected quote. */
  selectedMarkIds: string[];
  /** "Quote not located on this page" when the selected quote has no highlight. */
  pageNote: string | null;
  onPickMark: (mark: PageMark) => void;
  /** Changes with the selection, so a viewer can open again at the new page. */
  viewerKey: string;
  /** A new object each time a quote is picked: a viewer that stays open shows its place again. */
  goTo?: object | null;
  /** A quote not located in a workbook: where its link says it is, to open there without a highlight. */
  place?: { sheet: string; cell: string } | null;
}

const NOT_LOCATED = "Quote not located";
const NOT_LOCATED_ON_PAGE = "Quote not located on this page";

const markId = (fieldId: string, entry: number | null, index: number) => `${fieldId}#${entry ?? ""}#${index}`;
const locKey = (fieldId: string, entry: number | null) => `${fieldId}|${entry ?? ""}`;

/** A quote's place in a file with no pages, as the content view marks it. */
function placeOfAnchor(a: QuoteAnchor): Pick<PageMark, "span" | "anchor" | "rawText"> {
  if (a.kind === "cell") return placeOf({ kind: "cell", sheet: a.sheet, cell: a.cell }, "");
  if (a.kind === "line") return { span: null, anchor: { kind: "line", line: a.line }, rawText: a.text };
  return a.column === null
    ? { span: null, anchor: { kind: "row", row: a.row }, rawText: null }
    : placeOf({ kind: "cell", cell: `${columnLetter(a.column)}${a.row}` }, "");
}

/** A waiting edit still needs Accept; an accepted edit is marked as corrected. */
export function reviewState(decision: { status?: string; edited?: boolean } | null | undefined): ValueReviewState {
  if (decision?.status === "accepted") return decision.edited === true ? "corrected" : "accepted";
  return "to_review";
}

/** What the facts of one summary document give a page: the highlights, the selection, and the panel of rows. */
export interface MethodologyFacts {
  ready: boolean;
  loadError: string | null;
  /** Methodology fields with a quote read from this document. */
  count: number;
  marks: PageMark[];
  selectedMarkIds: string[];
  span: ReviewSpan | null;
  page: number | null;
  pageNote: string | null;
  /** True once a fact was selected (a deep link, a click on a row or on its highlight). */
  hasSelection: boolean;
  viewerKey: string;
  goTo?: object | null;
  place?: { sheet: string; cell: string } | null;
  /** Selects the fact a highlight belongs to (its row scrolls into view). */
  pick: (mark: PageMark) => void;
  /** A fact's editor holds something typed that is not saved. */
  typed: boolean;
  /** The rows (or the "Read with Sustentra's AI" offer when nothing was read). */
  panel: ReactNode;
}

/** Sends a decision on a fact. `isOpen`: whether its document is still on the screen, to say there that it failed. */
export type SaveFact = (run: () => Promise<unknown>, isOpen: () => boolean) => Promise<unknown>;

export function useMethodologyFacts({
  engagementId,
  documentId,
  at,
  onError,
  onSave,
}: {
  engagementId: string;
  documentId: string;
  /** Opened from a methodology source: the field and quote to select, and the page it cites. */
  at?: { fieldId?: string; entry?: number; page?: number };
  onError?: (error: unknown) => boolean;
  onSave?: SaveFact;
}): MethodologyFacts {
  const [data, setData] = useState<MethodologyReviewData | null>(null);
  const [locations, setLocations] = useState<QuoteLocation[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sel, setSel] = useState<{ fieldId: string; entry: number | null } | null>(
    at?.fieldId ? { fieldId: at.fieldId, entry: at.entry ?? null } : null
  );
  const [citedPage, setCitedPage] = useState<number | null>(at?.page ?? null);
  const [typing, setTyping] = useState<ReadonlySet<string>>(() => new Set());
  const onTyped = useCallback((id: string, typed: boolean) => {
    setTyping((cur) => {
      if (cur.has(id) === typed) return cur;
      const next = new Set(cur);
      if (typed) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);
  const prefillRunning = useRef(false);
  const shown = useRef(false);
  useEffect(() => {
    shown.current = true;
    return () => {
      shown.current = false;
    };
  }, []);
  const onErrorRef = useRef(onError);
  useEffect(() => {
    onErrorRef.current = onError;
  });

  const load = useCallback(async () => {
    try {
      const [review, found] = await Promise.all([getMethodologyReview(engagementId), getDocumentLocations(engagementId, documentId)]);
      setData(review);
      setLocations(found.filter((l) => !isEntityRow(l.fieldId))); // entity rows are drawn nowhere (PRO-4)
      setLoadError(null);
    } catch (error) {
      if (onErrorRef.current?.(error)) return;
      setLoadError(userFacingApiError(error));
    }
  }, [engagementId, documentId]);

  useEffect(() => {
    let live = true;
    Promise.all([getMethodologyReview(engagementId), getDocumentLocations(engagementId, documentId)])
      .then(([review, found]) => {
        if (!live) return;
        setData(review);
        setLocations(found.filter((l) => !isEntityRow(l.fieldId))); // entity rows are drawn nowhere (PRO-4)
        setLoadError(null);
      })
      .catch((error: unknown) => {
        if (!live || onErrorRef.current?.(error)) return;
        setLoadError(userFacingApiError(error));
      });
    return () => {
      live = false;
    };
  }, [engagementId, documentId]);

  async function act(run: () => Promise<unknown>) {
    setBusy(true);
    setNotice(null);
    try {
      await run();
      await load();
    } catch (error) {
      if (!onError?.(error)) {
        setNotice(userFacingApiError(error));
        await load();
      }
    } finally {
      setBusy(false);
    }
  }

  async function readWithAi() {
    if (prefillRunning.current) return;
    prefillRunning.current = true;
    await act(() => prefillMethodology(engagementId));
    prefillRunning.current = false;
  }

  const records = useMemo(() => new Map((data?.fields ?? []).map((r) => [r.fieldId, r])), [data]);
  const byKey = useMemo(() => new Map((locations ?? []).map((l) => [locKey(l.fieldId, l.entry), l])), [locations]);
  const fieldIds = useMemo(() => new Set((locations ?? []).map((l) => l.fieldId)), [locations]);
  const groups = useMemo(
    () =>
      (data?.groups ?? [])
        .map((g) => ({ ...g, defs: (data?.catalog ?? []).filter((d) => d.group === g.group && fieldIds.has(d.fieldId) && records.has(d.fieldId)) }))
        .filter((g) => g.defs.length > 0),
    [data, fieldIds, records]
  );

  const marks = useMemo<PageMark[]>(() => {
    const label = new Map((data?.catalog ?? []).map((d) => [d.fieldId, d.label]));
    return (locations ?? []).flatMap((l) => {
      if (!l.located) return [];
      const common = { label: label.get(l.fieldId) ?? l.fieldId, reviewState: reviewState(records.get(l.fieldId)?.decision) };
      const boxes = l.page ? l.rects.map((r) => ({ span: { page: l.page as number, ...r } })) : [];
      return [...boxes, ...(l.anchors ?? []).map(placeOfAnchor)].map((place, i) => ({ id: markId(l.fieldId, l.entry, i), ...common, ...place }));
    });
  }, [locations, data, records]);

  const ready = Boolean(data && locations);
  // A list suggestion's own quote is its first entry's: the box's Source button names no entry.
  const selected = sel ? byKey.get(locKey(sel.fieldId, sel.entry)) ?? (sel.entry === null ? byKey.get(locKey(sel.fieldId, 0)) : undefined) : undefined;
  const selectedMarkIds = selected?.located ? marks.filter((m) => m.id.startsWith(`${selected.fieldId}#${selected.entry ?? ""}#`)).map((m) => m.id) : [];
  const firstBox = selectedMarkIds.length ? marks.find((m) => m.id === selectedMarkIds[0])?.span ?? null : null;
  const page = selected?.page ?? citedPage;
  const pageNote = sel && !selected?.located ? (page ? NOT_LOCATED_ON_PAGE : NOT_LOCATED) : null;

  function select(fieldId: string, entry: number | null, cited?: number | null) {
    setSel({ fieldId, entry });
    setCitedPage(cited ?? byKey.get(locKey(fieldId, entry))?.page ?? null);
  }

  const aiBlocker = data ? aiStatusWords(data.ai) : null;
  const panel = (
    <>
      {notice ? (
        <p className="s1-mb-notice" role="alert">
          {notice}
        </p>
      ) : null}
      {groups.length === 0 ? (
        <div className="s1-mb-confirm">
          <p className="s1-sd__note">
            No methodology facts have been read from this document yet. Sustentra&apos;s AI reads the engagement&apos;s company-prepared documents (every page of each) and suggests what they state, each with a quote. Nothing counts until it is accepted on Methodology review.
          </p>
          <span className="s1-mr-actions">
            <button type="button" className="s1-button s1-button--pri" disabled={busy || aiBlocker !== null} onClick={() => void readWithAi()}>
              {busy ? "Reading…" : "Read with Sustentra's AI"}
            </button>
            {aiBlocker ? <span className="s1-mb-ai">{aiBlocker}</span> : null}
          </span>
        </div>
      ) : (
        groups.map(({ group, label, defs }) => (
          <section key={group} className="s1-mr-card">
            <div className="s1-mr-card__head">
              <h3 className="s1-mr-card__title">{label}</h3>
            </div>
            <ul className="s1-mb-list">
              {defs.map((def) => {
                const first = (locations ?? []).find((l) => l.fieldId === def.fieldId);
                return (
                  <FieldRow
                    key={def.fieldId}
                    engagementId={engagementId}
                    def={def}
                    record={records.get(def.fieldId)!}
                    busy={busy}
                    onTyped={onTyped}
                    entitiesNamed={false}
                    onAct={(run) => void act(onSave ? () => onSave(run, () => shown.current) : run)}
                    onOpenDocument={(_id, source: SourceAt | undefined) => select(def.fieldId, source?.entry ?? first?.entry ?? null, source?.page)}
                    selected={sel?.fieldId === def.fieldId}
                    onSelect={() => {
                      if (sel?.fieldId !== def.fieldId) select(def.fieldId, first?.entry ?? null);
                    }}
                    quoteNote={(entry) => {
                      const place = byKey.get(locKey(def.fieldId, entry));
                      return place && !place.located ? (place.page ? `${NOT_LOCATED} on page ${place.page}` : NOT_LOCATED) : null;
                    }}
                  />
                );
              })}
            </ul>
          </section>
        ))
      )}
    </>
  );
  return {
    ready,
    loadError,
    typed: typing.size > 0,
    count: fieldIds.size,
    marks,
    selectedMarkIds,
    span: firstBox,
    page,
    pageNote,
    hasSelection: sel !== null,
    viewerKey: `${sel?.fieldId ?? ""}|${sel?.entry ?? ""}|${page ?? ""}`,
    goTo: sel,
    place: sel && !selected?.located ? selected?.place ?? null : null,
    pick: (mark) => {
      const [fieldId, entry] = mark.id.split("#");
      select(fieldId, entry === "" ? null : Number(entry));
      window.requestAnimationFrame(() =>
        document.querySelector<HTMLElement>(`[data-field-id="${CSS.escape(fieldId)}"]`)?.scrollIntoView?.({ block: "nearest" })
      );
    },
    panel,
  };
}

export function SummaryDocumentReview({
  engagementId,
  documentId,
  at,
  onError,
  onSave,
  onTyped,
  renderViewer,
}: {
  engagementId: string;
  documentId: string;
  at?: { fieldId?: string; entry?: number; page?: number };
  onError?: (error: unknown) => boolean;
  onSave?: SaveFact;
  /** Told whether a fact holds something typed that is not saved. */
  onTyped?: (typed: boolean) => void;
  renderViewer: (props: SummaryViewerProps) => ReactNode;
}) {
  const facts = useMethodologyFacts({ engagementId, documentId, at, onError, onSave });
  useEffect(() => {
    onTyped?.(facts.typed);
  }, [facts.typed, onTyped]);
  if (!facts.ready) {
    return (
      <section className="s1-content s1-xr s1-xr--plain">
        <p role={facts.loadError ? "alert" : "status"}>{facts.loadError ?? "Opening the document."}</p>
      </section>
    );
  }
  // The same two panes as every other document's review: the document, and its values on the right.
  return (
    <section className="s1-content s1-xr">
      <div className="s1-xr-grid">
        <aside className="s1-xr-source" aria-label="Source">
          <div className="s1-xr-src">
            <div className="s1-xr-src-body">
              <div className="s1-xr-page s1-xr-realpage">
                {renderViewer({
                  page: facts.page,
                  span: facts.span,
                  marks: facts.marks,
                  selectedMarkIds: facts.selectedMarkIds,
                  pageNote: facts.pageNote,
                  viewerKey: facts.viewerKey,
                  goTo: facts.goTo,
                  place: facts.place,
                  onPickMark: facts.pick,
                })}
              </div>
            </div>
          </div>
        </aside>
        <div className="s1-xr-values" aria-label="Methodology facts">
          {facts.panel}
        </div>
      </div>
    </section>
  );
}

/** Reads a summary document's Methodology facts for a page that also shows its reported figures. The page opens once they
 *  are read, so a deep link or the default tab can be decided; when they cannot be read the page opens without them. */
export function WithMethodologyFacts({
  engagementId,
  documentId,
  at,
  onError,
  onSave,
  children,
}: {
  engagementId: string;
  documentId: string;
  at?: { fieldId?: string; entry?: number; page?: number };
  onError?: (error: unknown) => boolean;
  onSave?: SaveFact;
  children: (facts: MethodologyFacts | undefined) => ReactNode;
}) {
  const facts = useMethodologyFacts({ engagementId, documentId, at, onError, onSave });
  if (!facts.ready && !facts.loadError) {
    return (
      <section className="s1-content s1-xr s1-xr--plain">
        <p role="status">Opening the document.</p>
      </section>
    );
  }
  return <>{children(facts.ready ? facts : undefined)}</>;
}
