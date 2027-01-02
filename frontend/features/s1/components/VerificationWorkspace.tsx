"use client";

import { CountedAsZeroNote } from "./CountedAsZeroNote";
import { ExcludesLockedNote } from "./ExcludesLockedNote";
import { ProvenanceLabel } from "./ProvenanceLabel";
import {
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  BookOpen,
  Check,
  ChevronRight,
  ClipboardCheck,
  FileSpreadsheet,
  FileText,
  Files,
  Flag,
  Flame,
  FlaskConical,
  Info,
  Leaf,
  Maximize2,
  Minimize2,
  Receipt,
  X,
  Zap,
  type LucideIcon,
} from "lucide-react";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent, type ReactNode, type RefObject } from "react";

import { isExamined as examinedOn, type Examination } from "../types/verification";
import type {
  CalcCell,
  CalcStep,
  FacilityResult,
  GasResultRow,
  ResultBoxKey,
  ResultBoxTotal,
  ResultLine,
  ResultState,
  SourceRef,
  TraceSource,
} from "../types/verificationResults";
import {
  buildResultBoxes,
  consolidatedShare,
  differs,
  examinationKey,
  facilityRecomputed,
  facilityReported,
  formatGasTonnes,
  formatPercent,
  formatSignedGasTonnes,
  formatSignedTonnes,
  formatTonnes,
  formatWholePercent,
  lineRecomputed,
  lineReported,
  type ResultBox,
  type ResultRow,
} from "../utils/verificationTable";
import type { VerificationStore } from "../verification/verificationStore";
import { InfoTip } from "./InfoTip";
import { NoteButton } from "./Notes";
import { rowClick } from "../utils/rowClick";
import { SignOffControl } from "./SignOff";
import { VerificationSource } from "./VerificationSource";
import { SourceBoxContext } from "./calc-trace/panelEditing";

/**
 * Verification results. The four boxes (Reported vs recomputed) fill the page and fold
 * to a summary line each; a row opens a panel from the right with its Calculation by
 * facility and, beside it, the Source of an underlined input. Esc or × closes it.
 */

const BOX_ICON: Record<ResultBoxKey, LucideIcon> = {
  scope1: Flame,
  scope2_location: Zap,
  scope2_market: Receipt,
  biogenic: Leaf,
};

/** What a finding is registered against: its data point, how Output lists it, and the difference to prefill. */
export interface FindingTarget {
  dataPointId: string;
  label: string;
  /** The magnitude to start from ("+25 tCO₂e (+2.0%)"); null when nothing is compared. */
  delta: string | null;
}

/** What a line's panel header carries beside its figures. */
export interface PanelHead {
  tools: ReactNode;
  /** Where the reported total was read, when a document gave it. */
  reportedFrom: string | null;
}

const BOX_CRUMB: Record<ResultBoxKey, string> = {
  scope1: "Scope 1",
  scope2_location: "Scope 2, location-based",
  scope2_market: "Scope 2, market-based",
  biogenic: "Biogenic CO₂",
};

export function VerificationWorkspace({
  lines,
  store,
  boxTotals,
  gasRows,
  onOpenDocument,
  onRegisterFinding,
  materiality,
  detail,
  detailHead,
  opens,
  focus,
  focusBox,
  readOnly = false,
  rowExtras,
}: {
  /** A role that cannot record an examination: its button is not shown. */
  readOnly?: boolean;
  /** Live results: what stands in a line's panel header beside its figures. */
  detailHead?: (line: ResultLine) => PanelHead | null;
  /** Live results: the rows whose panel has something to show although nothing is reported or recalculated yet. */
  opens?: ReadonlySet<string>;
  /** Live results: the row a link opens (`key` is what the link points at, so another link opens again). */
  focus?: { row: string; key: string };
  /** The box a Dashboard link points at: unfolded and in view when the page opens. */
  focusBox?: ResultBoxKey;
  /** A compact line under a row's name (an input or open flag that row needs). */
  rowExtras?: Record<string, RowExtra>;
  /** Live results: what a line's drawer shows in place of its facility table; null keeps the table. */
  detail?: (line: ResultLine, tools: { registerFinding?: () => void }) => ReactNode | null;
  lines: ResultLine[];
  store: VerificationStore;
  /** Live results: each box's own reported and recalculated totals, with their state. */
  boxTotals?: Partial<Record<ResultBoxKey, ResultBoxTotal>>;
  /** Live results: the per-gas data points, in a fold of their own under the boxes. */
  gasRows?: GasResultRow[];
  /** Live results: open a reviewed record's document (in Extraction review). */
  onOpenDocument?: (documentId: string) => void;
  /** Live results: each calculation card offers Register finding for its line. */
  onRegisterFinding?: (target: FindingTarget) => void;
  /**
   * Live results: the materiality tolerance as a fraction (0.05). A % material turns red only
   * above it (strictly, as the backend), amber at or below it; the demo reds every difference.
   */
  materiality?: number;
}) {
  const [selectedId, setSelectedId] = useState<string | null>(focus?.row ?? null);
  const [source, setSource] = useState<SourceRef | null>(null);
  const panelSize = usePanelSize();
  const panelRef = useRef<HTMLElement | null>(null);
  const [openBoxes, setOpenBoxes] = useState<Set<ResultBoxKey>>(() => {
    const linked = lines.find((l) => l.id === focus?.row)?.box;
    return new Set<ResultBoxKey>(["scope1", ...(linked ? [linked] : []), ...(focusBox ? [focusBox] : [])]);
  });
  const isExamined = (lineId: string, facilityId: string) =>
    examinedOn(store.examinations[examinationKey(lineId, facilityId)]);
  const boxes = useMemo(
    () =>
      buildResultBoxes(
        lines,
        (lineId, facilityId) => examinedOn(store.examinations[examinationKey(lineId, facilityId)]),
        boxTotals
      ),
    [lines, store.examinations, boxTotals]
  );
  const selected = lines.find((line) => line.id === selectedId) ?? null;
  // Live results: the panel's difference takes the tone of the line's row in its box.
  const selectedBox = selected ? boxes.find((b) => b.key === selected.box) : undefined;
  const selectedRow = selectedBox?.rows.find((r) => r.key === selected?.id);
  const selectedMaterial = selectedBox && selectedRow ? rowIsMaterial(selectedRow, materiality, materialBase(selectedBox)) : undefined;

  const select = (id: string) => {
    const line = lines.find((l) => l.id === id);
    if (line) setOpenBoxes((cur) => (cur.has(line.box) ? cur : new Set(cur).add(line.box)));
    if (id === selectedId) return;
    setSelectedId(id);
    setSource(null);
  };
  const [seenFocus, setSeenFocus] = useState(focus?.key);
  if (focus?.key !== seenFocus) {
    setSeenFocus(focus?.key);
    if (focus) select(focus.row);
  }
  const boxesRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (focusBox) boxesRef.current?.querySelector(`.s1-vw-tone--${focusBox}`)?.scrollIntoView?.({ block: "start" });
  }, [focusBox]);
  const close = useCallback(() => {
    // The keyboard goes back to the row the panel was opened from, unless it is already somewhere else on the page.
    const at = document.activeElement;
    if (!at || at === document.body || panelRef.current?.contains(at)) boxesRef.current?.querySelector<HTMLElement>('.s1-vw-rowbtn[aria-pressed="true"]')?.focus();
    setSelectedId(null);
    setSource(null);
  }, []);
  const toggleBox = (key: ResultBoxKey) =>
    setOpenBoxes((cur) => {
      const next = new Set(cur);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  useEffect(() => {
    if (!selectedId) return;
    const onKey = (event: KeyboardEvent) => {
      // A dialog over the panel takes its own Escape: Register finding stops it on the document
      // before it reaches this window listener. The check below only covers dialogs that do not.
      // A document open over this panel (.s1-dp) takes Escape first as well.
      if (event.key === "Escape" && !event.defaultPrevented && !document.querySelector('[aria-modal="true"], .s1-dp')) close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedId, close]);

  // A value of a line's working fills the Source box; one opened to be edited leaves the panel as it is.
  const { setMaximized } = panelSize;
  const sourcePane = useRef<HTMLElement | null>(null);
  const showSource = useCallback(
    (next: TraceSource | null) => {
      if (next && !next.quiet) setMaximized(false);
      setSource(next);
      const box = sourcePane.current?.getBoundingClientRect();
      return Boolean(box && box.height > 0 && box.top >= 0 && box.top + SOURCE_READ_HEIGHT <= window.innerHeight);
    },
    [setMaximized]
  );

  // On narrow screens Source stacks under Calculation: bring an opened document into view.
  useEffect(() => {
    if (source && !(source.kind === "trace" && source.quiet)) sourcePane.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  }, [source]);

  return (
    <div className={`s1-vw${selected ? " has-panel" : ""}`}>
      <section ref={boxesRef} className="s1-vw-boxes" aria-label="Reported vs recomputed">
        {boxes.map((box) => (
          <BoxPanel
            key={box.key}
            box={box}
            open={openBoxes.has(box.key)}
            onToggle={() => toggleBox(box.key)}
            selectedId={selectedId}
            onSelect={select}
            materiality={materiality}
            rowExtras={rowExtras}
            opens={opens}
          />
        ))}
        {gasRows?.length ? <GasPanel rows={gasRows} /> : null}
      </section>
      {selected ? (
        <aside
          ref={panelRef}
          className={`s1-vw-panel${WIDE_ROWS.has(selected.id) || opens?.has(selected.id) ? " s1-vw-panel--wide" : ""}${panelSize.maximized ? " is-maximized" : ""}`}
          aria-label={`${BOX_CRUMB[selected.box]} · ${selected.activity}`}
          style={panelSize.width === null ? undefined : ({ "--vw-panel-w": `${panelSize.width}px` } as CSSProperties)}
        >
          <PanelResizer
            panel={panelRef}
            width={panelSize.width}
            maximized={panelSize.maximized}
            onResize={(next) => {
              panelSize.setMaximized(false);
              panelSize.setWidth(next);
            }}
          />
          <div className="s1-vw-panel__scroll">
          <div className="s1-vw-panel__grid">
            <section className="s1-vw-pane" aria-label="Calculation">
              <SourceBoxContext.Provider value={showSource}>
              <CalculationPane
                key={selected.id}
                line={selected}
                store={store}
                isExamined={isExamined}
                source={source}
                // The Source pane is folded while maximized: opening a source brings it back.
                onOpenSource={(next) => {
                  panelSize.setMaximized(false);
                  setSource(next);
                }}
                maximized={panelSize.maximized}
                onToggleMaximized={() => panelSize.setMaximized(!panelSize.maximized)}
                onClose={close}
                onRegisterFinding={onRegisterFinding}
                material={selectedMaterial}
                detail={detail}
                head={detailHead?.(selected) ?? null}
                readOnly={readOnly}
              />
              </SourceBoxContext.Provider>
            </section>
            <section ref={sourcePane} className="s1-vw-pane s1-vw-pane--source" aria-label="Source">
              <h2 className="s1-vw-pane__title">Source</h2>
              <VerificationSource source={source} onOpenDocument={onOpenDocument} />
            </section>
          </div>
          </div>
        </aside>
      ) : null}
    </div>
  );
}

/** V3: Stationary and Mobile combustion (and any row with calculation lines, so their sign-off and notes show) open wider, with Source under the calculation until both fit side by side. */
const WIDE_ROWS: ReadonlySet<string> = new Set(["s1-stationary", "s1-mobile"]);

/* ============================== the panel's width ============================== */

/** The panel's narrowest width, in px (30rem at the 16px root); its widest is the whole content area. */
const PANEL_MIN_PX = 480;
const PANEL_KEY_STEP_PX = 24;
const PANEL_KEY_STEP_BIG_PX = 96;
const PANEL_WIDTH_KEY = "s1.verification.panelWidth";
const PANEL_MAXIMIZED_KEY = "s1.verification.panelMaximized";

function readSession(key: string): string | null {
  try {
    return typeof window === "undefined" ? null : window.sessionStorage.getItem(key);
  } catch {
    return null;
  }
}
function writeSession(key: string, value: string | null) {
  try {
    if (value === null) window.sessionStorage.removeItem(key);
    else window.sessionStorage.setItem(key, value);
  } catch {
    /* storage unavailable: the width lasts until the page reloads */
  }
}

/** The panel's resizable width (kept for the session) and its maximized state. null width is the default. */
function usePanelSize() {
  const [width, setWidthState] = useState<number | null>(() => {
    const saved = Number(readSession(PANEL_WIDTH_KEY));
    return Number.isFinite(saved) && saved >= PANEL_MIN_PX ? saved : null;
  });
  const [maximized, setMaximizedState] = useState(() => readSession(PANEL_MAXIMIZED_KEY) === "1");
  const setWidth = useCallback((next: number | null) => {
    setWidthState(next);
    writeSession(PANEL_WIDTH_KEY, next === null ? null : String(Math.round(next)));
  }, []);
  const setMaximized = useCallback((next: boolean) => {
    setMaximizedState(next);
    writeSession(PANEL_MAXIMIZED_KEY, next ? "1" : null);
  }, []);
  return { width, setWidth, maximized, setMaximized };
}

/** The drag handle on the panel's left edge: pull it (or use the arrow keys) to make the panel wider or narrower. */
function PanelResizer({
  panel,
  width,
  maximized,
  onResize,
}: {
  panel: RefObject<HTMLElement | null>;
  width: number | null;
  maximized: boolean;
  onResize: (next: number) => void;
}) {
  const limits = () => {
    // The panel's own max-width (the whole content area, set in CSS) is its widest.
    const max = (panel.current && parseFloat(getComputedStyle(panel.current).maxWidth)) || window.innerWidth;
    return { min: Math.min(PANEL_MIN_PX, max), max };
  };
  const current = () => (maximized || width === null ? panel.current?.getBoundingClientRect().width ?? PANEL_MIN_PX : width);
  const clamp = (value: number) => {
    const { min, max } = limits();
    return Math.min(max, Math.max(min, value));
  };
  const [dragging, setDragging] = useState(false);
  const onPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    setDragging(true);
  };
  const onPointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (dragging) onResize(clamp(window.innerWidth - event.clientX));
  };
  const stop = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    setDragging(false);
  };
  const onKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const step = event.shiftKey ? PANEL_KEY_STEP_BIG_PX : PANEL_KEY_STEP_PX;
    // The panel grows to the left: Left widens it, Right narrows it.
    const next =
      event.key === "ArrowLeft" ? current() + step : event.key === "ArrowRight" ? current() - step : event.key === "Home" ? limits().min : event.key === "End" ? limits().max : null;
    if (next === null) return;
    event.preventDefault();
    onResize(clamp(next));
  };
  return (
    <div
      className={`s1-vw-resizer${dragging ? " is-dragging" : ""}`}
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize calculation panel"
      aria-valuemin={PANEL_MIN_PX}
      aria-valuenow={maximized || width === null ? undefined : Math.round(width)}
      tabIndex={0}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={stop}
      onPointerCancel={stop}
      onKeyDown={onKeyDown}
    />
  );
}

/* ================================== boxes ================================== */

/** A difference as a badge: an arrow and the signed tonnes, or a quiet 0. */
function Delta({ value, suffix = "", material }: { value: number | null; suffix?: string; material?: boolean }) {
  if (value === null) return null;
  if (!differs(value)) return <span className="s1-vw-delta s1-vw-delta--zero">0{suffix}</span>;
  const Arrow = value > 0 ? ArrowUpRight : ArrowDownRight;
  // Live results: below materiality the chip is amber (to review), above it red, as the pill.
  return (
    <span className={`s1-vw-delta${material === false ? " s1-vw-delta--below" : ""}`}>
      <Arrow className="s1-vw-ico" aria-hidden />
      {formatSignedTonnes(value)}
      {suffix}
    </span>
  );
}

/**
 * The colour of a % material or a difference. The demo reds any difference; live results red
 * one only above materiality (`material`), amber at or below it, as the backend judges it
 * (strictly above the tolerance) and as Output and the page's ⓘ say.
 */
function materialTone(difference: number | null, material: boolean | undefined): string {
  if (!differs(difference)) return "";
  if (material === undefined) return " s1-vw-red";
  return material ? " s1-vw-red" : " s1-vw-amber";
}

/**
 * Live results: whether a row's difference is material, judged exactly as Output judges it:
 * the difference over its box's reported total (`base`), strictly above the tolerance, as the
 * backend judges a total. (Not % difference × share: that product can land one float step
 * above the tolerance where the quotient does not.) A reported 0 the evidence does not match,
 * the row's or its box's, is material (the backend's reported_zero). undefined in the demo.
 */
function rowIsMaterial(row: ResultRow, materiality: number | undefined, base: number): boolean | undefined {
  if (materiality === undefined || row.difference === null) return materiality === undefined ? undefined : false;
  if (row.reported === 0 || base === 0) return differs(row.difference);
  return Math.abs(row.difference / base) > materiality;
}

/** Live results: the base a row's materiality is judged on: the box's reported total, else its rows'. */
function materialBase(box: ResultBox): number {
  return box.live?.reported ?? box.rows.filter((r) => !r.notReported).reduce((sum, r) => sum + (r.reported ?? 0), 0);
}

/** Live results: the pill says in words what its colour says (design standard §4). */
function livePillText(pct: number, difference: number, material: boolean): string {
  if (!differs(difference)) return `${formatPercent(pct, true)} · agrees`;
  return `${formatPercent(pct, true)} · ${material ? "above" : "below"} materiality`;
}

function BoxPanel({
  box,
  open,
  onToggle,
  selectedId,
  onSelect,
  materiality,
  rowExtras,
  opens,
}: {
  opens?: ReadonlySet<string>;
  rowExtras?: Record<string, RowExtra>;
  box: ResultBox;
  open: boolean;
  onToggle: () => void;
  selectedId: string | null;
  onSelect: (id: string) => void;
  /** Live results: the tolerance as a fraction (0.05), for each row's % material colour. */
  materiality?: number;
}) {
  const Icon = BOX_ICON[box.key];
  const { totals, live } = box;
  const reportedRows = box.rows.filter((r) => !r.notReported);
  const differing = reportedRows.filter((r) => differs(r.difference)).length;
  const bodyId = `s1-vw-box-${box.key}`;
  // Live results: the box compares only when both totals are there and nothing holds it open.
  const compared = !live || (live.reported !== null && live.recomputed !== null && !live.state);
  const recomputedLines = reportedRows.reduce((n, r) => n + (r.line?.calculatedLines ?? (r.notTested ? 0 : 1)), 0);
  const differingLines = reportedRows.some((r) => r.line?.countsSites) ? 0 : reportedRows.reduce((n, r) => n + (r.line?.differingLines ?? (differs(r.difference) ? 1 : 0)), 0);
  // Live: red only where the backend finds the total beyond tolerance; a reported 0 has no %.
  const boxMaterial = live ? Boolean(live.material) : undefined;
  const pctShown = !live || totals.pctDifference !== null;
  const pillTone = !differs(totals.difference)
    ? " s1-vw-pill--agrees"
    : boxMaterial === false
      ? " s1-vw-pill--open"
      : " s1-vw-pill--differs";
  return (
    <div className={`s1-vw-box s1-vw-tone--${box.key}${open ? " is-open" : ""}`}>
      <div className="s1-vw-box__headrow">
        <button
          className={`s1-vw-box__head${live ? " s1-vw-box__head--live" : ""}`}
          type="button"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={onToggle}
        >
          <ChevronRight className="s1-vw-ico s1-vw-box__chev" aria-hidden />
          <span className="s1-vw-box__icon">
            <Icon className="s1-vw-ico" aria-hidden />
          </span>
          <span className="s1-vw-box__name">
            <span className="s1-vw-box__title">{box.title}</span>
            <span className="s1-vw-box__sub">
              {box.key === "biogenic"
                ? "Outside scopes · not added to any total"
                : live
                  ? `${recomputedLines} recomputed ${recomputedLines === 1 ? "line" : "lines"}${differingLines ? ` · ${differingLines} differ` : ""}`
                  : `${reportedRows.length} reported ${reportedRows.length === 1 ? "line" : "lines"} · ${
                      differing ? `${differing} differ` : "all agree"
                    }`}
            </span>
          </span>
          <span className={`s1-vw-box__figures${live ? " s1-vw-box__figures--live" : ""}`}>
            <span className="s1-vw-fig">
              <span className="s1-vw-fig__label">Reported</span>
              <span className="s1-vw-fig__value">
                {live?.reported === null ? <span className="s1-muted">Not entered</span> : formatTonnes(totals.reported)}
              </span>
            </span>
            <ArrowRight className="s1-vw-ico s1-vw-fig__arrow" aria-hidden />
            <span className="s1-vw-fig">
              <span className="s1-vw-fig__label">Recomputed</span>
              <span className="s1-vw-fig__value">
                {live?.recomputed === null ? <span className="s1-muted">Not available</span> : formatTonnes(totals.recomputed)}
              </span>
            </span>
            {compared ? (
              <>
                <Delta value={totals.difference} material={boxMaterial} />
                <span className={`s1-vw-pill${pillTone}`}>
                  {!live
                    ? `${formatPercent(totals.pctMaterial, true)} material`
                    : pctShown
                      ? livePillText(totals.pctMaterial, totals.difference, Boolean(boxMaterial))
                      : differs(totals.difference)
                        ? "Above materiality"
                        : "Agrees"}
                </span>
              </>
            ) : (
              // In the difference and pill columns. No ⓘ inside the header button: the reason sits under the table.
              <span className="s1-vw-box__state">
                {live?.state ? <span className={`s1-state s1-state--${live.state.tone}`}>{live.state.label}</span> : null}
              </span>
            )}
            {live?.locked ? null : (
              <span className="s1-vw-box__meta">
                <ClipboardCheck className="s1-vw-ico" aria-hidden />
                {totals.examined}/{totals.facilities}
              </span>
            )}
          </span>
        </button>
        <SignOffControl target={{ type: "verification_block", key: box.key }} name={box.title} compact />
        <NoteButton target={{ type: "verification_block", key: box.key }} name={box.title} />
      </div>
      {open ? (
        <div className="s1-vw-box__body" id={bodyId}>
          <BoxTable box={box} compared={compared} selectedId={selectedId} onSelect={onSelect} materiality={materiality} rowExtras={rowExtras} opens={opens} />
          <div className="s1-vw-box__lines">
            {live ? (
              <>
                {live.state ? <StateChip state={live.state} /> : null}
                <ExcludesLockedNote names={live.excludesLocked} />
                {live.notes?.map((note) => <span key={note}>{note}</span>)}
                <CountedAsZeroNote labels={live.countedAsZero} />
              </>
            ) : (
              <span>Coverage: {formatWholePercent(totals.share)}</span>
            )}
            {compared && pctShown ? (
              <span>
                Total % material:{" "}
                <span className={materialTone(totals.difference, boxMaterial).trim() || undefined}>
                  {formatPercent(totals.pctMaterial, true)}
                </span>
              </span>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}

/**
 * A state the numbers cannot say (live results): its word always, its reason behind the ⓘ.
 * A click on the ⓘ stays here: it never selects the row it sits in.
 */
/** A row's needed-input lines (inputs, open duplicate flags): how many there are, whether the category cannot be calculated without them, and the lines. */
export interface RowExtra {
  count: number;
  /** An input the recalculation needs before this category has any figure. */
  blocking: boolean;
  node: ReactNode;
}

/** The lines open by themselves only when the category has no figure without the input. */
export function inputsOpenByDefault(extra: RowExtra | undefined, recomputed: number | null): boolean {
  return Boolean(extra?.blocking) && recomputed === null;
}

/** The fold's open state: it starts at the default and follows it when the default changes (an input answered or newly open). */
function useInputsOpen(byDefault: boolean) {
  const [state, setState] = useState({ open: byDefault, byDefault });
  if (state.byDefault !== byDefault) setState({ open: byDefault, byDefault });
  const open = state.byDefault !== byDefault ? byDefault : state.open;
  return [open, (update: (o: boolean) => boolean) => setState((s) => ({ ...s, open: update(s.open) }))] as const;
}

/** The one small chip a row carries for its needed-input lines; the lines open under the row. */
function InputsChip({ count, open, onToggle }: { count: number; open: boolean; onToggle: () => void }) {
  return (
    <button
      className={`s1-state${count ? " s1-state--open" : ""} s1-vw-inputs-chip`}
      type="button"
      aria-expanded={open}
      onClick={(event) => {
        event.stopPropagation();
        onToggle();
      }}
    >
      {count ? `${count} ${count === 1 ? "input" : "inputs"} needed` : "Inputs"}
      <ChevronRight className={`s1-vw-ico s1-vw-inputs-chip__chev${open ? " is-open" : ""}`} aria-hidden />
    </button>
  );
}

/** The lines, in place under the row, across the whole table width. */
function InputsRow({ cols, node }: { cols: number; node: ReactNode }) {
  return (
    <tr className="s1-vw-inputs-row">
      <td colSpan={cols}>{node}</td>
    </tr>
  );
}

function StateChip({ state }: { state: ResultState }) {
  return (
    <span className="s1-vw-state" onClick={(event) => event.stopPropagation()}>
      <span className={`s1-state s1-state--${state.tone}`}>{state.label}</span>
      {state.detail ? <InfoTip label={state.label}>{state.detail}</InfoTip> : null}
    </span>
  );
}

function BoxTable({
  box,
  compared,
  selectedId,
  onSelect,
  materiality,
  rowExtras,
  opens,
}: {
  opens?: ReadonlySet<string>;
  rowExtras?: Record<string, RowExtra>;
  box: ResultBox;
  /** Whether the totals compare (always in the demo; live, only with both totals and nothing open). */
  compared: boolean;
  selectedId: string | null;
  onSelect: (id: string) => void;
  materiality?: number;
}) {
  const scope1 = box.key === "scope1";
  const { totals, live } = box;
  const span = scope1 ? 2 : 1;
  return (
    <div className="s1-vw-scroll">
      <table className="s1-vw-table">
        <thead>
          <tr>
            {scope1 ? (
              <>
                <th>Category</th>
                <th>Activity</th>
              </>
            ) : (
              <th>Data point</th>
            )}
            <th className="s1-vw-num">
              Reported <span className="s1-vw-unit">(tCO₂e)</span>
            </th>
            <th className="s1-vw-num">
              Recomputed <span className="s1-vw-unit">(tCO₂e)</span>
            </th>
            <th className="s1-vw-num">Difference</th>
            <th className="s1-vw-num">% Difference</th>
            <th className="s1-vw-num">% Material</th>
            <th className="s1-vw-num">Share</th>
            <th className="s1-vw-num s1-vw-examined">Examined</th>
          </tr>
        </thead>
        <tbody>
          {box.rows.map((row) =>
            row.notReported ? (
              <UnreportedRow
                key={row.key}
                row={row}
                scope1={scope1}
                extra={rowExtras?.[row.key]}
                selected={row.key === selectedId}
                onSelect={opens?.has(row.key) ? onSelect : undefined}
              />
            ) : (
              <ReportedRow
                key={row.key}
                row={row}
                scope1={scope1}
                selected={row.key === selectedId}
                onSelect={onSelect}
                materiality={materiality}
                base={materialBase(box)}
                extra={rowExtras?.[row.key]}
              />
            )
          )}
          {live ? (
            <tr className="s1-vw-total">
              <td colSpan={span}>{box.totalLabel}</td>
              <td className="s1-vw-num">{live.reported === null ? <span className="s1-muted">Not entered</span> : formatTonnes(live.reported)}</td>
              <td className="s1-vw-num">
                {live.recomputed === null ? <span className="s1-muted">Not available</span> : formatTonnes(live.recomputed)}
              </td>
              {compared ? (
                <>
                  <td className="s1-vw-num">
                    <Delta value={totals.difference} material={Boolean(live.material)} />
                  </td>
                  <td className="s1-vw-num">{totals.pctDifference === null ? "" : formatPercent(totals.pctDifference, true)}</td>
                  {/* A reported 0 has no % material: the backend calls any difference from it material. */}
                  <td className={`s1-vw-num${materialTone(totals.difference, Boolean(live.material))}`}>
                    {totals.pctDifference !== null
                      ? formatPercent(totals.pctMaterial, true)
                      : differs(totals.difference)
                        ? "Above materiality"
                        : ""}
                  </td>
                </>
              ) : (
                <td colSpan={3} />
              )}
              {/* The live share of a row is of the reported total, so the rows need not add up to 100%. */}
              <td />
              <td className="s1-vw-num s1-vw-examined">
                {totals.examined} of {totals.facilities}
              </td>
            </tr>
          ) : (
            <tr className="s1-vw-total">
              <td colSpan={span}>{box.totalLabel}</td>
              <td className="s1-vw-num">{formatTonnes(totals.reported)}</td>
              <td className="s1-vw-num">{formatTonnes(totals.recomputed)}</td>
              <td className="s1-vw-num">
                <Delta value={totals.difference} />
              </td>
              <td className="s1-vw-num">{totals.pctDifference === null ? "" : formatPercent(totals.pctDifference, true)}</td>
              <td className={`s1-vw-num${differs(totals.difference) ? " s1-vw-red" : ""}`}>
                {formatPercent(totals.pctMaterial, true)}
              </td>
              <td className="s1-vw-num">{formatPercent(totals.share)}</td>
              <td className="s1-vw-num s1-vw-examined">
                {totals.examined} of {totals.facilities}
              </td>
            </tr>
          )}
          {box.normalizedMaterial !== null ? (
            <tr className="s1-vw-normalized">
              <td colSpan={span}>Normalized</td>
              <td colSpan={4} />
              <td className="s1-vw-num">{formatPercent(box.normalizedMaterial, true)}</td>
              <td className="s1-vw-num">100.0%</td>
              <td className="s1-vw-examined" />
            </tr>
          ) : null}
        </tbody>
      </table>
    </div>
  );
}

function ReportedRow({
  row,
  scope1,
  selected,
  onSelect,
  materiality,
  base = 0,
  extra,
}: {
  extra?: RowExtra;
  row: ResultRow;
  scope1: boolean;
  selected: boolean;
  onSelect: (id: string) => void;
  /** Live results: a row's % material is red only above it (strictly, as the backend). */
  materiality?: number;
  /** Live results: the box's reported total, the base a row's materiality is judged on (as on Output). */
  base?: number;
}) {
  const select = () => onSelect(row.key);
  // Open by default only when the category has no figure without the input.
  const [inputsOpen, setInputsOpen] = useInputsOpen(inputsOpenByDefault(extra, row.recomputed));
  const rowMaterial = rowIsMaterial(row, materiality, base);
  const name = (
    <button className="s1-vw-rowbtn" type="button" aria-pressed={selected} onClick={select}>
      {row.activity}
      <ChevronRight className="s1-vw-ico s1-vw-rowbtn__go" aria-hidden />
    </button>
  );
  const allExamined = row.facilities > 0 && row.examined === row.facilities;
  // Live results: the state sits beside the name, so the number columns stay numbers.
  const named =
    row.state || row.line?.excludesLocked?.length || extra ? (
      <span className="s1-vw-named">
        {name}
        {row.state ? <StateChip state={row.state} /> : null}
        <ExcludesLockedNote names={row.line?.excludesLocked} />
        {extra ? <InputsChip count={extra.count} open={inputsOpen} onToggle={() => setInputsOpen((o) => !o)} /> : null}
      </span>
    ) : (
      name
    );
  return (
    <>
    <tr className={`s1-vw-row${selected ? " is-selected" : ""}${differs(row.difference) ? " is-different" : ""}`} onClick={rowClick(select)}>
      {scope1 ? (
        <>
          <td className="s1-vw-category">
            {row.categoryLabel ? (
              <span className={`s1-vw-cat s1-vw-cat--${row.categoryLabel.split(" ")[0].toLowerCase()}`}>{row.categoryLabel}</span>
            ) : null}
          </td>
          <td className="s1-vw-name">{named}</td>
        </>
      ) : (
        <td className="s1-vw-name">{named}</td>
      )}
      <td className="s1-vw-num">
        {row.reported !== null ? formatTonnes(row.reported) : row.reportedNote ? <span className="s1-muted">{row.reportedNote}</span> : ""}
      </td>
      {row.notTested ? (
        <>
          <td className="s1-vw-num s1-muted">not tested</td>
          <td colSpan={3} />
        </>
      ) : (
        <>
          <td className="s1-vw-num">{row.recomputed === null ? "" : formatTonnes(row.recomputed)}</td>
          <td className="s1-vw-num">
            <Delta value={row.difference} material={rowMaterial} />
          </td>
          <td className="s1-vw-num">{row.pctDifference === null ? "" : formatPercent(row.pctDifference, true)}</td>
          <td className={`s1-vw-num${materialTone(row.difference, rowMaterial)}`}>
            {row.pctMaterial !== null
              ? formatPercent(row.pctMaterial, true)
              : // Live: against a reported 0 (the row's or its box's) there is no %, and it is material, as Output says.
                rowMaterial
                ? "Above materiality"
                : ""}
          </td>
        </>
      )}
      <td className="s1-vw-num">
        {row.share === null ? (
          ""
        ) : (
          <span className="s1-vw-share">
            <span>{formatPercent(row.share)}</span>
            <span className="s1-vw-share__bar" style={{ width: `${Math.min(100, row.share * 100)}%` }} aria-hidden />
          </span>
        )}
      </td>
      <td className={`s1-vw-num s1-vw-examined${allExamined ? " is-done" : ""}`}>
        {allExamined ? <Check className="s1-vw-ico" aria-hidden /> : null}
        {row.examined} of {row.facilities}
      </td>
    </tr>
    {extra && inputsOpen ? <InputsRow cols={scope1 ? 9 : 8} node={extra.node} /> : null}
    </>
  );
}

function UnreportedRow({
  row,
  scope1,
  extra,
  selected,
  onSelect,
}: {
  row: ResultRow;
  scope1: boolean;
  extra?: RowExtra;
  selected: boolean;
  /** Given when the row's panel has lines to show. */
  onSelect?: (id: string) => void;
}) {
  const label = scope1 ? row.categoryLabel : row.activity;
  const select = onSelect ? () => onSelect(row.key) : undefined;
  const name = select ? (
    <button className="s1-vw-rowbtn" type="button" aria-pressed={selected} onClick={select}>
      {label}
      <ChevronRight className="s1-vw-ico s1-vw-rowbtn__go" aria-hidden />
    </button>
  ) : (
    label
  );
  const [inputsOpen, setInputsOpen] = useInputsOpen(inputsOpenByDefault(extra, null));
  // Live results: a row with nothing reported and nothing recalculated says why instead.
  if (row.state) {
    return (
      <>
        <tr className={`s1-vw-row is-unreported is-stated${select ? " is-openable" : ""}${selected ? " is-selected" : ""}`} onClick={select ? rowClick(select) : undefined}>
          <td className={scope1 ? "s1-vw-category" : undefined}>{name}</td>
          <td colSpan={scope1 ? 8 : 7}>
            <span className="s1-vw-named">
              <StateChip state={row.state} />
              {extra ? <InputsChip count={extra.count} open={inputsOpen} onToggle={() => setInputsOpen((o) => !o)} /> : null}
            </span>
          </td>
        </tr>
        {extra && inputsOpen ? <InputsRow cols={scope1 ? 9 : 8} node={extra.node} /> : null}
      </>
    );
  }
  return (
    <tr className="s1-vw-row is-unreported">
      {scope1 ? (
        <>
          <td className="s1-vw-category">{row.categoryLabel}</td>
          <td className="s1-vw-name">Not reported</td>
          <td colSpan={7} />
        </>
      ) : (
        <>
          <td>{row.activity}</td>
          <td className="s1-vw-num">Not reported</td>
          <td colSpan={6} />
        </>
      )}
    </tr>
  );
}

const GAS_GROUPS = ["Scope 1", "Scope 2, location-based", "Scope 2, market-based"];

/**
 * Live results: the per-gas data points (workbook rows 23-37, Required), in tonnes of each
 * gas. The boxes are in CO₂e by activity, so these fold on their own, closed at first.
 */
function GasPanel({ rows }: { rows: GasResultRow[] }) {
  const [open, setOpen] = useState(false);
  const entered = rows.filter((r) => r.reported !== null).length;
  const differing = rows.filter((r) => r.state?.tone === "blocking").length;
  const groups = [...GAS_GROUPS, ...rows.map((r) => r.group).filter((g) => !GAS_GROUPS.includes(g))];
  return (
    <div className={`s1-vw-box s1-vw-gases${open ? " is-open" : ""}`}>
      <div className="s1-vw-box__headrow">
        <button
          className="s1-vw-box__head s1-vw-box__head--live"
          type="button"
          aria-expanded={open}
          aria-controls="s1-vw-box-gases"
          onClick={() => setOpen(!open)}
        >
          <ChevronRight className="s1-vw-ico s1-vw-box__chev" aria-hidden />
          <span className="s1-vw-box__icon">
            <FlaskConical className="s1-vw-ico" aria-hidden />
          </span>
          <span className="s1-vw-box__name">
            <span className="s1-vw-box__title">By gas</span>
            <span className="s1-vw-box__sub">Required data points, in tonnes of each gas</span>
          </span>
          <span className="s1-vw-box__figures">
            <span className="s1-vw-box__meta s1-vw-box__count">
              {entered} of {rows.length} reported values entered
              {differing ? <span className="s1-state s1-state--blocking">{differing} exceed</span> : null}
            </span>
          </span>
        </button>
        <NoteButton target={{ type: "verification_block", key: "gases" }} name="By gas" />
      </div>
      {open ? (
        <div className="s1-vw-box__body" id="s1-vw-box-gases">
          <div className="s1-vw-scroll">
            <table className="s1-vw-table">
              <thead>
                <tr>
                  <th>Data point</th>
                  <th>Unit</th>
                  <th className="s1-vw-num">Reported</th>
                  <th className="s1-vw-num">Recomputed</th>
                  <th className="s1-vw-num">Difference</th>
                  <th className="s1-vw-num">% Difference</th>
                  <th>State</th>
                </tr>
              </thead>
              <tbody>
                {groups.map((group) => {
                  const own = rows.filter((r) => r.group === group);
                  if (!own.length) return null;
                  return (
                    <Fragment key={group}>
                      <tr className="s1-vw-group">
                        <td colSpan={7}>{group}</td>
                      </tr>
                      {own.map((row) => (
                        <tr key={row.key} className="s1-vw-gasrow">
                          <td>{row.gas}</td>
                          <td>{row.unit ?? <span className="s1-muted">To confirm</span>}</td>
                          <td className="s1-vw-num">
                            {row.reported === null ? <span className="s1-muted">Not entered</span> : formatGasTonnes(row.reported)}
                          </td>
                          <td className="s1-vw-num">{row.recomputed === null ? "" : formatGasTonnes(row.recomputed)}</td>
                          <td className="s1-vw-num">{row.difference === null ? "" : formatSignedGasTonnes(row.difference)}</td>
                          <td className="s1-vw-num">{row.pctDifference === null ? "" : formatPercent(row.pctDifference, true)}</td>
                          <td>
                            {row.state ? <StateChip state={row.state} /> : null}
                            <ExcludesLockedNote names={row.excludesLocked} />
                          </td>
                        </tr>
                      ))}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}
    </div>
  );
}

/* ============================ calculation panel ============================ */

function nameColumn(line: ResultLine): string {
  if (line.box !== "scope1") return "Data point";
  return line.category === "Fugitive emissions" ? "Refrigerant" : "Fuel";
}

/** After the facility's consolidated share, like the line it adds up to. */
function facilityDifference(line: ResultLine, facility: FacilityResult): number | null {
  const reported = facilityReported(line, facility);
  const recomputed = facilityRecomputed(line, facility);
  return recomputed === null || reported === null ? null : recomputed - reported;
}

/** Scope 1 and 2 lines consolidate each facility by its share; biogenic CO₂ does not. */
function hasShare(line: ResultLine): boolean {
  // Live results apply no boundary share: no Consolidated share column (see consolidatedShare).
  return line.box !== "biogenic" && !line.noBoundaryShare;
}

function CalculationPane({
  line,
  store,
  isExamined,
  source,
  onOpenSource,
  maximized,
  onToggleMaximized,
  onClose,
  onRegisterFinding,
  material,
  detail,
  head,
  readOnly,
}: {
  readOnly: boolean;
  head: PanelHead | null;
  maximized: boolean;
  onToggleMaximized: () => void;
  detail?: (line: ResultLine, tools: { registerFinding?: () => void }) => ReactNode | null;
  line: ResultLine;
  store: VerificationStore;
  isExamined: (lineId: string, facilityId: string) => boolean;
  source: SourceRef | null;
  onOpenSource: (source: SourceRef) => void;
  onClose: () => void;
  onRegisterFinding?: (target: FindingTarget) => void;
  /** Live results: whether the line's difference is above materiality (undefined in the demo). */
  material?: boolean;
}) {
  const facilities = line.facilities ?? [];
  // The facility that explains the difference opens first; with none, the first one.
  const [openId, setOpenId] = useState<string | null>(
    () => (facilities.find((f) => differs(facilityDifference(line, f))) ?? facilities[0])?.facilityId ?? null
  );
  // Live results: a line's reported value may be missing ("Not entered", or reported as a total only).
  const ownReported = lineReported(line);
  const reportedNote = ownReported === null && line.reported !== undefined ? line.reportedNote ?? "Not entered" : null;
  const reported = ownReported ?? 0;
  const recomputed = lineRecomputed(line);
  // A live line still partial is not compared, here as in its row.
  const difference = recomputed === null || reportedNote || line.inconclusive ? null : recomputed - reported;
  const crumbs = [BOX_CRUMB[line.box], line.category, line.activity].filter(Boolean) as string[];
  const Icon = BOX_ICON[line.box];
  const share = hasShare(line);
  const columns = share ? 6 : 5;
  // A finding is about the line (the data point), whichever facility's card it is raised from.
  const registerFinding = onRegisterFinding
    ? () =>
        onRegisterFinding({
          dataPointId: `vr:${line.id}`,
          label: crumbs.join(" · "),
          delta:
            difference === null
              ? null
              : `${formatSignedTonnes(difference)} tCO₂e${reported ? ` (${formatPercent(difference / reported, true)})` : ""}`,
        })
    : undefined;
  const custom = detail?.(line, { registerFinding }) ?? null;

  return (
    <div className="s1-vw-calc">
      <header className={`s1-vw-calc__head s1-vw-tone--${line.box}`}>
        <span className="s1-vw-box__icon">
          <Icon className="s1-vw-ico" aria-hidden />
        </span>
        <div className="s1-vw-calc__title">
          <h2 className="s1-vw-crumb">
            {crumbs.map((crumb, i) => (
              <Fragment key={crumb}>
                {i ? <span className="s1-vw-crumb__sep"> › </span> : null}
                {crumb}
              </Fragment>
            ))}
          </h2>
          <p className="s1-vw-summary">
            <span>
              Reported <strong>{reportedNote ?? formatTonnes(reported)}</strong>
              {head?.reportedFrom ? <span className="s1-muted"> · {head.reportedFrom}</span> : null}
            </span>
            <span>
              Recomputed <strong>{recomputed === null ? (detail ? "Not calculated" : "not tested") : formatTonnes(recomputed)}</strong>
            </span>
            {difference === null ? null : (
              <span>
                Difference{" "}
                <strong className={materialTone(difference, material).trim() || undefined}>{formatSignedTonnes(difference)}</strong>
              </span>
            )}
          </p>
        </div>
        <div className="s1-vw-calc__tools">
          {head?.tools}
          <button
            className="s1-button s1-button--icon s1-vw-maximize"
            type="button"
            aria-label={maximized ? "Restore calculation size" : "Maximize calculation"}
            aria-pressed={maximized}
            onClick={onToggleMaximized}
          >
            {maximized ? <Minimize2 className="s1-vw-ico" aria-hidden /> : <Maximize2 className="s1-vw-ico" aria-hidden />}
          </button>
          <button className="s1-button s1-button--icon" type="button" aria-label="Close calculation" onClick={onClose}>
            <X className="s1-vw-ico" aria-hidden />
          </button>
        </div>
      </header>
      {custom ? (
        <>
          {custom}
          {registerFinding && line.id !== "s1-stationary" ? (
            <div className="s1-vw-actions">
              <button className="s1-button s1-vw-action" type="button" onClick={registerFinding}>
                <Flag className="s1-vw-ico" aria-hidden />
                Register finding
              </button>
            </div>
          ) : null}
        </>
      ) : (
      <div className="s1-vw-scroll">
        <table className="s1-vw-table s1-vw-facilities">
          <thead>
            <tr>
              <th>{nameColumn(line)}</th>
              <th>Facility</th>
              {share ? <th className="s1-vw-num">Consolidated share</th> : null}
              <th className="s1-vw-num">
                Reported <span className="s1-vw-unit">(tCO₂e)</span>
              </th>
              <th className="s1-vw-num">
                Recomputed <span className="s1-vw-unit">(tCO₂e)</span>
              </th>
              <th className="s1-vw-num">Difference</th>
            </tr>
          </thead>
          <tbody>
            {facilities.map((facility) => {
              const open = facility.facilityId === openId;
              const diff = facilityDifference(line, facility);
              const facReported = facilityReported(line, facility);
              const facRecomputed = facilityRecomputed(line, facility);
              const examined = isExamined(line.id, facility.facilityId);
              return (
                <Fragment key={facility.facilityId}>
                  <tr
                    className={`s1-vw-row${differs(diff) ? " is-different" : ""}${open ? " is-open" : ""}`}
                    onClick={rowClick(() => setOpenId(open ? null : facility.facilityId))}
                  >
                    <td>{facility.activity ?? line.activity}</td>
                    <td>
                      <button
                        className="s1-vw-rowbtn s1-vw-facility"
                        type="button"
                        aria-expanded={open}
                        onClick={(event) => {
                          event.stopPropagation();
                          setOpenId(open ? null : facility.facilityId);
                        }}
                      >
                        <ChevronRight className="s1-vw-ico s1-vw-caret" aria-hidden />
                        {facility.facility}
                        {examined ? (
                          <span className="s1-vw-examined-tag" title="Examined">
                            <ClipboardCheck className="s1-vw-ico" aria-label="Examined" />
                          </span>
                        ) : null}
                      </button>
                    </td>
                    {share ? <td className="s1-vw-num">{formatWholePercent(consolidatedShare(line, facility) ?? 1)}</td> : null}
                    <td className="s1-vw-num">{facReported === null ? "" : formatTonnes(facReported)}</td>
                    <td className="s1-vw-num">{facRecomputed === null ? "not tested" : formatTonnes(facRecomputed)}</td>
                    <td className="s1-vw-num">
                      <Delta value={diff} />
                    </td>
                  </tr>
                  {open ? (
                    <tr className="s1-vw-cardrow">
                      <td colSpan={columns}>
                        <CalculationCard
                          line={line}
                          facility={facility}
                          examination={store.examinations[examinationKey(line.id, facility.facilityId)]}
                          examined={examined}
                          store={store}
                          source={source}
                          onOpenSource={onOpenSource}
                          onRegisterFinding={registerFinding}
                          readOnly={readOnly}
                        />
                      </td>
                    </tr>
                  ) : null}
                </Fragment>
              );
            })}
            <tr className="s1-vw-total">
              <td>{line.activity}</td>
              <td>Total</td>
              {share ? <td /> : null}
              <td className="s1-vw-num">{reportedNote ? <span className="s1-muted">{reportedNote}</span> : formatTonnes(reported)}</td>
              <td className="s1-vw-num">{recomputed === null ? "" : formatTonnes(recomputed)}</td>
              <td className="s1-vw-num">
                <Delta value={difference} material={material} />
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      )}
    </div>
  );
}

/** What a value's source takes of the box, in px (its title, kind, file and words): less than this on screen can't be read. */
const SOURCE_READ_HEIGHT = 240;

const SOURCE_ICON: Record<SourceRef["kind"], LucideIcon> = {
  trace: FileText,
  workbook: FileSpreadsheet,
  records: Files,
  document: FileText,
  reference: BookOpen,
  basis: Info,
  evidence: Files,
};

function Cell({
  cell,
  source,
  onOpenSource,
}: {
  cell: CalcCell;
  source: SourceRef | null;
  onOpenSource: (source: SourceRef) => void;
}) {
  if (!cell.source) return <>{cell.text}</>;
  const target = cell.source;
  const Icon = SOURCE_ICON[target.kind];
  return (
    <button
      className={`s1-vw-input${target === source ? " is-active" : ""}`}
      type="button"
      aria-pressed={target === source}
      onClick={() => onOpenSource(target)}
    >
      <Icon className="s1-vw-ico" aria-hidden />
      {cell.text}
    </button>
  );
}

function StepRow({
  step,
  difference,
  className,
  source,
  onOpenSource,
}: {
  step: CalcStep;
  /** Shown beside Recomputed on the row the panel's total is taken from. */
  difference: number | null;
  className?: string;
  source: SourceRef | null;
  onOpenSource: (source: SourceRef) => void;
}) {
  return (
    <tr className={className ?? (step.total ? "s1-vw-steps__total" : undefined)}>
      <td>{step.step}</td>
      <td>
        {step.how.map((cell, i) => (
          <Cell key={i} cell={cell} source={source} onOpenSource={onOpenSource} />
        ))}
      </td>
      <td className="s1-vw-num">{step.reported ? <Cell cell={step.reported} source={source} onOpenSource={onOpenSource} /> : null}</td>
      <td className="s1-vw-num">
        {step.recomputed ? <Cell cell={step.recomputed} source={source} onOpenSource={onOpenSource} /> : null}
        {differs(difference) ? <span className="s1-vw-red"> ({formatSignedTonnes(difference ?? 0)})</span> : null}
      </td>
    </tr>
  );
}

/**
 * The card's last row, after Total: the facility's total times its consolidated share.
 * The facility's row in the panel, and so the panel's Total, take their values from it.
 */
function consolidatedStep(line: ResultLine, facility: FacilityResult): CalcStep | null {
  const share = consolidatedShare(line, facility);
  if (share === null) return null;
  const reported = facilityReported(line, facility);
  const recomputed = facilityRecomputed(line, facility);
  return {
    step: "Consolidated",
    how: [{ text: `Total × ${formatWholePercent(share)} consolidated share` }],
    reported: reported === null ? null : { text: `${formatTonnes(reported)} tCO₂e` },
    recomputed: recomputed === null ? null : { text: `${formatTonnes(recomputed)} tCO₂e` },
    total: true,
  };
}

function CalculationCard({
  line,
  facility,
  examination,
  examined,
  store,
  source,
  onOpenSource,
  onRegisterFinding,
  readOnly,
}: {
  readOnly: boolean;
  line: ResultLine;
  facility: FacilityResult;
  examination: Examination | undefined;
  examined: boolean;
  store: VerificationStore;
  source: SourceRef | null;
  onOpenSource: (source: SourceRef) => void;
  /** Live results: register a finding on the card's line. */
  onRegisterFinding?: () => void;
}) {
  const [box, setBox] = useState<"examination" | null>(null);
  const key = examinationKey(line.id, facility.facilityId);
  const title = `${facility.facility} · ${line.activity}`;
  const difference = facilityDifference(line, facility);
  const consolidated = consolidatedStep(line, facility);
  return (
    <div className="s1-vw-card">
      <h3 className="s1-vw-card__title">{title}</h3>
      {facility.steps.length ? (
        <div className="s1-vw-scroll">
          <table className="s1-vw-steps">
            <thead>
              <tr>
                <th>Step</th>
                <th>How</th>
                <th className="s1-vw-num">Reported</th>
                <th className="s1-vw-num">Recomputed</th>
              </tr>
            </thead>
            <tbody>
              {facility.steps.map((step, i) => (
                <StepRow
                  key={i}
                  step={step}
                  difference={step.total && !consolidated ? difference : null}
                  source={source}
                  onOpenSource={onOpenSource}
                />
              ))}
              {consolidated ? (
                <StepRow
                  step={consolidated}
                  difference={difference}
                  className="s1-vw-steps__total s1-vw-steps__share"
                  source={source}
                  onOpenSource={onOpenSource}
                />
              ) : null}
            </tbody>
          </table>
        </div>
      ) : null}
      <div className="s1-vw-actions">
        {readOnly ? null : (
          <button
            className={`s1-button s1-vw-action${examined ? " is-done" : ""}`}
            type="button"
            aria-expanded={box === "examination"}
            onClick={() => setBox(box === "examination" ? null : "examination")}
          >
            <ClipboardCheck className="s1-vw-ico" aria-hidden />
            Record examination
          </button>
        )}
        <NoteButton target={{ type: "data_point", key }} name={title} />
        {onRegisterFinding ? (
          <button className="s1-button s1-vw-action" type="button" onClick={onRegisterFinding}>
            <Flag className="s1-vw-ico" aria-hidden />
            Register finding
          </button>
        ) : null}
        {examined && examination?.examinedBy ? (
          <span className="s1-vw-examined-by">
            <ProvenanceLabel source="human" action="examined" by={examination.examinedBy} at={examination.examinedAt} />
          </span>
        ) : null}
      </div>
      {box === "examination" ? (
        <RecordExamination
          title={title}
          examination={examined ? examination : undefined}
          onCancel={() => setBox(null)}
          onSave={() => {
            store.recordExamination(key);
            setBox(null);
          }}
          onClear={() => {
            store.clearExamination(key);
            setBox(null);
          }}
        />
      ) : null}
    </div>
  );
}

export function RecordExamination({
  title,
  examination,
  onCancel,
  onSave,
  onClear,
}: {
  title: string;
  /** The stored examination, when the facility row is already examined. */
  examination: Examination | undefined;
  onCancel: () => void;
  onSave: () => void;
  onClear: () => void;
}) {
  return (
    <div className="s1-vw-box-form" role="group" aria-label={`Record examination · ${title}`}>
      <div className="s1-vw-label">Record examination · {title}</div>
      {examination?.examinedBy ? (
        <p className="s1-vw-stored">
          <ProvenanceLabel source="human" action="examined" by={examination.examinedBy} at={examination.examinedAt} />
        </p>
      ) : null}
      <div className="s1-vw-form-actions">
        {examination?.examinedBy ? (
          <button className="s1-linklike s1-vw-clear" type="button" onClick={onClear}>
            Clear examination
          </button>
        ) : null}
        <button className="s1-button" type="button" onClick={onCancel}>
          Cancel
        </button>
        <button className="s1-button s1-button--pri" type="button" onClick={onSave}>
          Save
        </button>
      </div>
    </div>
  );
}
