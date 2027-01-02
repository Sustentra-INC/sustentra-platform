"use client";

import { ChevronRight } from "lucide-react";
import { Fragment, useCallback, useContext, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";

import type { EvidenceTree } from "../api/evidenceTree";
import type { CalculationLine } from "../api/recalculation";
import type { Signature } from "../api/signoffs";
import { rowOfLine } from "../adapters/recalculationResultsAdapter";
import type { GasResultRow, ResultBoxKey, ResultBoxTotal, ResultLine } from "../types/verificationResults";
import { NOT_IN_SCOPE_FOR_ENGAGEMENT } from "../utils/lockedCategories";
import { rowClick } from "../utils/rowClick";
import {
  addFigures,
  DEFAULT_PREFS,
  DENOMINATORS,
  differenceOf,
  formulaOf,
  isHighlighted,
  NUMERATORS,
  percentOf,
  prefsKey,
  readPrefs,
  scope1Rows,
  writePrefs,
  type AcceptedCount,
  type Denominator,
  type Figures,
  type LineRow,
  type Numerator,
  type PagePrefs,
  type PercentColumn,
  type TablePrefs,
} from "../utils/verificationPage";
import {
  buildResultBoxes,
  examinationKey,
  formatGasTonnes,
  formatPercent,
  formatSignedGasTonnes,
  formatSignedTonnes,
  formatTonnes,
  type ResultBox,
  type ResultRow,
} from "../utils/verificationTable";
import { isExamined } from "../types/verification";
import type { VerificationStore } from "../verification/verificationStore";
import { AnchoredPopover } from "./AnchoredPopover";
import { CountedAsZeroNote } from "./CountedAsZeroNote";
import { Dropdown } from "./Dropdown";
import { ExcludesLockedNote } from "./ExcludesLockedNote";
import { IconCheck, IconLock } from "./icons";
import { NoteButton, NotesContext } from "./Notes";
import { acceptedText, SignOffContext, SignOffControl } from "./SignOff";
import { StateIndicator } from "./StateIndicator";
import {
  BOX_CRUMB,
  BoxTable,
  CalculationDrawer,
  inputsOpenByDefault,
  InputsChip,
  InputsRow,
  materialBase,
  rowIsMaterial,
  StateChip,
  useInputsOpen,
  type FindingTarget,
  type PanelHead,
  type RowExtra,
} from "./VerificationWorkspace";

/**
 * The Verification page: Summary (Inventory totals, Emissions by gas), Scopes (Scope 1 as the Supporting documents tree,
 * the two Scope 2 boxes) and the other required data (Biogenic CO₂). It shows the server's figures; Scope 1's
 * Recomputed shows only for accepted lines (utils/verificationPage). A line opens its calculation panel.
 */

type PanelTools = { registerFinding?: () => void };

export interface VerificationPageProps {
  engagementId: string;
  /** The server's rows and box totals (adapters/recalculationResultsAdapter). */
  lines: ResultLine[];
  boxTotals?: Partial<Record<ResultBoxKey, ResultBoxTotal>>;
  gasRows?: GasResultRow[];
  /** Supporting documents' tree: Scope 1's rows. */
  tree: EvidenceTree | null;
  calcLines: CalculationLine[];
  /** The materiality threshold, as a percentage (5 for 5%). */
  tolerancePct: number;
  store: VerificationStore;
  onOpenDocument?: (documentId: string) => void;
  onRegisterFinding?: (target: FindingTarget) => void;
  /** A row's calculation panel, opened on `lineKey` when a line was chosen. */
  detail?: (line: ResultLine, tools: PanelTools, lineKey?: string) => ReactNode | null;
  detailHead?: (line: ResultLine) => PanelHead | null;
  opens?: ReadonlySet<string>;
  /** What a link points at: a line (`key`) and the row its total counts in. */
  focus?: { row: string; key: string };
  focusBox?: ResultBoxKey;
  readOnly?: boolean;
  /** The inputs and open flags a row needs, by row id. */
  rowExtras?: Record<string, RowExtra>;
}

/** The open panel: the row it totals in and, for a Scope 1 line, that line. */
type Selected = { row: string; line?: string } | null;
type BoxId = ResultBoxKey | "inventory" | "gases";

const NOT_DETECTED = "Not detected";
const EMPTY = "—";

export function VerificationPage({
  engagementId,
  lines,
  boxTotals,
  gasRows,
  tree,
  calcLines,
  tolerancePct,
  store,
  onOpenDocument,
  onRegisterFinding,
  detail,
  detailHead,
  opens,
  focus,
  focusBox,
  readOnly = false,
  rowExtras,
}: VerificationPageProps) {
  const signOffs = useContext(SignOffContext);
  const userId = useContext(NotesContext)?.me.userId ?? null;
  const scope1 = useMemo(() => scope1Rows(tree, calcLines, signOffs?.states), [tree, calcLines, signOffs?.states]);
  const boxes = useMemo(
    () => buildResultBoxes(lines, (l, f) => isExamined(store.examinations[examinationKey(l, f)]), boxTotals),
    [lines, store.examinations, boxTotals]
  );
  const boxOf = (key: ResultBoxKey) => boxes.find((b) => b.key === key) as ResultBox;

  /** Where a link's line sits in Scope 1: its category and Level 2, or null when it is not a Scope 1 row. */
  const placeOf = (key: string) => {
    for (const category of scope1.categories) {
      for (const level2 of category.level2s) {
        const line = level2.lines.find((l) => l.key === key);
        if (line) return { category, level2, line };
      }
    }
    return null;
  };
  const foldIds = (key: string) => {
    const at = placeOf(key);
    return at ? [at.category.category, `${at.category.category}|${at.level2.id}`] : [];
  };
  const targetOf = (link: { row: string; key: string }): Selected => ({ row: link.row, line: link.key });

  const [selected, setSelected] = useState<Selected>(() => (focus ? targetOf(focus) : null));
  const [openBoxes, setOpenBoxes] = useState<Set<BoxId>>(() => new Set<BoxId>(["inventory", "gases", "scope1", "scope2_location", "scope2_market", ...(focusBox ? [focusBox] : [])]));
  // A category whose figure waits on an input opens by itself, so the input is seen.
  const [openRows, setOpenRows] = useState<Set<string>>(() => {
    const blocked = lines.filter((l) => l.box === "scope1" && inputsOpenByDefault(rowExtras?.[l.id], l.recomputed ?? null)).map((l) => l.id.slice(3));
    return new Set([...blocked, ...(focus ? foldIds(focus.key) : [])]);
  });
  const [seenFocus, setSeenFocus] = useState(focus?.key);
  if (focus?.key !== seenFocus) {
    setSeenFocus(focus?.key);
    if (focus) {
      setSelected(targetOf(focus));
      setOpenRows((cur) => new Set([...cur, ...foldIds(focus.key)]));
    }
  }

  const page = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (focusBox) page.current?.querySelector(`[data-box="${focusBox}"]`)?.scrollIntoView?.({ block: "start" });
  }, [focusBox]);

  const key = prefsKey(engagementId, userId);
  const [kept, setKept] = useState<{ key: string; prefs: PagePrefs }>(() => ({ key, prefs: readPrefs(key) }));
  if (kept.key !== key) setKept({ key, prefs: readPrefs(key) });
  const prefsOf = (table: string) => kept.prefs[table] ?? DEFAULT_PREFS;
  const setPrefs = (table: string, next: TablePrefs) => {
    const prefs = { ...kept.prefs, [table]: next };
    setKept({ key, prefs });
    writePrefs(key, prefs);
  };

  const toggle = <T,>(set: (update: (cur: Set<T>) => Set<T>) => void, id: T) =>
    set((cur) => {
      const next = new Set(cur);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  const box = (id: BoxId) => ({ id, open: openBoxes.has(id), onToggle: () => toggle(setOpenBoxes, id) });
  const review = (target: string, name: string) => <SignOffControl target={{ type: "verification_block", key: target }} name={name} compact />;
  const note = (target: string, name: string) => <NoteButton target={{ type: "verification_block", key: target }} name={name} />;

  /* ------------------------------------ figures ------------------------------------ */

  const s1Total: Figures = { ...scope1.figures, reported: boxOf("scope1").live?.reported ?? null };

  /** A Scope 2 box's rows and total, as the server gives them. A row not compared has no difference. */
  const scope2 = (boxKey: "scope2_location" | "scope2_market") => {
    const { live, rows } = boxOf(boxKey);
    const figuresOf = (row: ResultRow): Figures => ({
      reported: row.reported,
      recomputed: row.recomputed,
      absolute: row.difference === null ? null : Math.abs(row.difference),
    });
    const held = rows.filter((r) => !r.notReported).map(figuresOf);
    const compared = Boolean(live && live.reported !== null && live.recomputed !== null && !live.state);
    const total: Figures = {
      reported: live?.reported ?? null,
      recomputed: live?.recomputed ?? null,
      absolute: compared ? addFigures(held).absolute : null,
    };
    return { live, rows, figuresOf, total, compared };
  };

  /** Inventory totals on one Scope 2 basis: Scope 1 as its box has it, Scope 2 as the server does, unless still open. */
  const inventory = (boxKey: "scope2_location" | "scope2_market") => {
    const { live, total } = scope2(boxKey);
    const recomputed = !live || live.locked || live.partial ? null : live.recomputed;
    const two: Figures = { reported: total.reported, recomputed, absolute: recomputed === null ? null : total.absolute };
    return { one: s1Total, two, total: addFigures([s1Total, two]), live };
  };

  /* ------------------------------------- panel ------------------------------------- */

  const row = selected ? lines.find((l) => l.id === selected.row) ?? null : null;
  const lineKey = selected?.line;
  const close = useCallback(() => setSelected(null), []);
  let drawer: ReactNode = null;
  if (row) {
    const own = boxes.find((b) => b.key === row.box);
    const its = own?.rows.find((r) => r.key === row.id);
    drawer = (
      <CalculationDrawer
        drawerKey={`${row.id}|${lineKey ?? ""}`}
        line={row}
        store={store}
        onClose={close}
        onOpenDocument={onOpenDocument}
        onRegisterFinding={onRegisterFinding}
        material={own && its ? rowIsMaterial(its, tolerancePct / 100, materialBase(own)) : undefined}
        detail={detail ? (line, tools) => detail(line, tools, lineKey) : undefined}
        head={detailHead?.(row) ?? null}
        wide={opens?.has(row.id)}
        readOnly={readOnly}
        returnTo={() => page.current?.querySelector<HTMLElement>('.s1-vw-rowbtn[aria-pressed="true"]') ?? null}
      />
    );
  }

  /* ------------------------------------- boxes ------------------------------------- */

  const scopeHead = (table: string, first: string) => (
    <ScopeHead first={first} units prefs={prefsOf(table)} onChange={(next) => setPrefs(table, next)} />
  );

  const count = (of: AcceptedCount, suffix = "") => (
    <>
      <span className="s1-vp-count">
        {of.accepted} of {of.total}
        {suffix}
      </span>
      {of.total > 0 && of.accepted === of.total ? <AcceptedIcon label="Accepted" /> : null}
    </>
  );

  const lineRow = (line: LineRow) => {
    const prefs = prefsOf("scope1");
    const selectedHere = selected?.line === line.key;
    const own = line.line;
    const open = own ? () => setSelected({ row: rowOfLine(own), line: line.key }) : undefined;
    return (
      <tr key={line.key} className={`s1-vw-row s1-vp-line${selectedHere ? " is-selected" : ""}${open ? "" : " is-unreported"}`} onClick={open ? rowClick(open) : undefined}>
        <th scope="row" className="s1-vp-name s1-vp-name--3">
          <span className="s1-vw-named">
            {line.locked ? <IconLock size={16} aria-hidden /> : null}
            {open ? (
              <button className="s1-vw-rowbtn" type="button" aria-pressed={selectedHere} onClick={open}>
                {line.name}
              </button>
            ) : (
              <span>{line.name}</span>
            )}
            {line.signature ? <AcceptedIcon signature={line.signature} /> : null}
          </span>
        </th>
        {line.locked ? (
          <LockedCells prefs={prefs} />
        ) : (
          <FigureCells figures={line.figures} total={s1Total} prefs={prefs} tolerancePct={tolerancePct} />
        )}
      </tr>
    );
  };

  /** A category or Level 2 row: a click folds what is under it. */
  const foldRow = (id: string, level: 1 | 2, name: string, of: { figures: Figures; count: AcceptedCount }, locked = false) => {
    const prefs = prefsOf("scope1");
    const open = openRows.has(id);
    const flip = () => toggle(setOpenRows, id);
    return (
      <tr className={`s1-vw-row s1-vp-fold s1-vp-fold--${level}`} onClick={rowClick(flip)}>
        <th scope="row" className={`s1-vp-name s1-vp-name--${level}`}>
          <span className="s1-vw-named">
            <button className="s1-vp-foldbtn" type="button" aria-expanded={open} onClick={flip}>
              <ChevronRight className="s1-vw-ico s1-vp-chev" aria-hidden />
              {name}
            </button>
            {locked ? <IconLock size={16} aria-hidden /> : level === 1 ? count(of.count) : null}
          </span>
        </th>
        {locked ? <LockedCells prefs={prefs} /> : <FigureCells figures={of.figures} total={s1Total} prefs={prefs} tolerancePct={tolerancePct} />}
      </tr>
    );
  };

  // An input of a category that has no row here (nothing filed, nothing calculated) is still asked for.
  const homeless = Object.entries(rowExtras ?? {}).filter(([id]) => id.startsWith("s1-") && !scope1.categories.some((c) => `s1-${c.category}` === id));
  const s1Live = boxOf("scope1").live;

  const scope1Box = (
    <Box
      {...box("scope1")}
      title="Scope 1"
      after={count(scope1.count, " accepted")}
      tools={
        <>
          {review("scope1", "Scope 1")}
          {note("scope1", "Scope 1")}
        </>
      }
    >
      <div className="s1-vw-scroll">
        <table className="s1-vw-table s1-vp-table">
          {scopeHead("scope1", "Category")}
          <tbody>
            {scope1.categories.map((category) => {
              const extra = rowExtras?.[`s1-${category.category}`];
              return (
                <Fragment key={category.category}>
                  {foldRow(category.category, 1, category.name, category, category.locked)}
                  {openRows.has(category.category) ? (
                    <>
                      {extra ? <InputsRow cols={columnsOf(prefsOf("scope1"))} node={extra.node} /> : null}
                      {category.level2s.map((level2) => {
                        const id = `${category.category}|${level2.id}`;
                        return (
                          <Fragment key={id}>
                            {foldRow(id, 2, level2.name, level2, category.locked)}
                            {openRows.has(id) ? level2.lines.map(lineRow) : null}
                          </Fragment>
                        );
                      })}
                    </>
                  ) : null}
                </Fragment>
              );
            })}
            {homeless.map(([id, extra]) => (
              <InputsRow key={id} cols={columnsOf(prefsOf("scope1"))} node={extra.node} />
            ))}
            <tr className="s1-vw-total">
              <th scope="row" className="s1-vp-name">Scope 1 total</th>
              <FigureCells figures={s1Total} total={s1Total} prefs={prefsOf("scope1")} tolerancePct={tolerancePct} />
            </tr>
          </tbody>
        </table>
      </div>
      {s1Live?.excludesLocked?.length || s1Live?.notes?.length ? (
        <div className="s1-vw-box__lines">
          <ExcludesLockedNote names={s1Live.excludesLocked} />
          {s1Live.notes?.map((text) => <span key={text}>{text}</span>)}
        </div>
      ) : null}
    </Box>
  );

  const scope2Box = (boxKey: "scope2_location" | "scope2_market") => {
    const { live, rows, figuresOf, total, compared } = scope2(boxKey);
    const { title, totalLabel } = boxOf(boxKey);
    const prefs = prefsOf(boxKey);
    return (
      <Box
        {...box(boxKey)}
        title={title}
        tools={
          <>
            {review(boxKey, title)}
            {note(boxKey, title)}
          </>
        }
      >
        <div className="s1-vw-scroll">
          <table className="s1-vw-table s1-vp-table">
            {scopeHead(boxKey, "Category")}
            <tbody>
              {rows.map((r) => (
                <EnergyRow
                  key={r.key}
                  row={r}
                  selected={selected?.row === r.key && !selected.line}
                  onSelect={!r.notReported || opens?.has(r.key) ? () => setSelected({ row: r.key }) : undefined}
                  extra={rowExtras?.[r.key]}
                  figures={figuresOf(r)}
                  total={total}
                  prefs={prefs}
                  tolerancePct={tolerancePct}
                />
              ))}
              <tr className="s1-vw-total">
                <th scope="row" className="s1-vp-name">{totalLabel}</th>
                <FigureCells
                  figures={total}
                  total={total}
                  prefs={prefs}
                  tolerancePct={tolerancePct}
                  difference={compared ? undefined : null}
                />
              </tr>
            </tbody>
          </table>
        </div>
        {live ? (
          <div className="s1-vw-box__lines">
            {live.state ? <StateChip state={live.state} /> : null}
            <ExcludesLockedNote names={live.excludesLocked} />
            {live.notes?.map((text) => <span key={text}>{text}</span>)}
            <CountedAsZeroNote labels={live.countedAsZero} />
          </div>
        ) : null}
      </Box>
    );
  };

  const inventoryTable = (boxKey: "scope2_location" | "scope2_market") => {
    const table = boxKey === "scope2_location" ? "inventory_location" : "inventory_market";
    const { one, two, total, live } = inventory(boxKey);
    const prefs = prefsOf(table);
    const name = boxOf(boxKey).title;
    const caption = `Scope 1 + ${name}`;
    return (
      <>
        <div className="s1-vw-scroll">
          <table className="s1-vw-table s1-vp-table" aria-label={caption}>
            <caption className="s1-vp-caption">{caption}</caption>
            <ScopeHead first="Scope" prefs={prefs} onChange={(next) => setPrefs(table, next)} />
            <tbody>
              {(
                [
                  ["Scope 1", one],
                  [name, two],
                ] as const
              ).map(([label, figures]) => (
                <tr key={label}>
                  <th scope="row" className="s1-vp-name">{label}</th>
                  <FigureCells figures={figures} total={total} prefs={prefs} tolerancePct={tolerancePct} />
                </tr>
              ))}
              <tr className="s1-vw-total">
                <th scope="row" className="s1-vp-name">Total</th>
                <FigureCells figures={total} total={total} prefs={prefs} tolerancePct={tolerancePct} />
              </tr>
            </tbody>
          </table>
        </div>
        {live && (live.excludesLocked?.length || live.countedAsZero?.length) ? (
          <div className="s1-vw-box__lines">
            <ExcludesLockedNote names={live.excludesLocked} />
            <CountedAsZeroNote labels={live.countedAsZero} />
          </div>
        ) : null}
      </>
    );
  };

  const bio = boxOf("biogenic");
  const bioLive = bio.live;

  return (
    <div ref={page} className={`s1-vw${drawer ? " has-panel" : ""}`}>
      <div role="region" aria-label="Reported vs recomputed" className="s1-vp">
      <Section title="Summary">
        <Box {...box("inventory")} title="Inventory totals">
          {inventoryTable("scope2_location")}
          {inventoryTable("scope2_market")}
        </Box>
        <Box {...box("gases")} title="Emissions by gas" tools={note("gases", "Emissions by gas")}>
          <GasTable rows={gasRows ?? []} />
        </Box>
      </Section>
      <Section title="Scopes">
        {scope1Box}
        {scope2Box("scope2_location")}
        {scope2Box("scope2_market")}
      </Section>
      <Section title="Other required data (not added to any total)">
        <Box
          {...box("biogenic")}
          title={BOX_CRUMB.biogenic}
          tools={
            <>
              {review("biogenic", BOX_CRUMB.biogenic)}
              {note("biogenic", BOX_CRUMB.biogenic)}
            </>
          }
        >
          <BoxTable
            box={bio}
            compared={!bioLive || (bioLive.reported !== null && bioLive.recomputed !== null && !bioLive.state)}
            selectedId={selected && !selected.line ? selected.row : null}
            onSelect={(id) => setSelected({ row: id })}
            materiality={tolerancePct / 100}
            rowExtras={rowExtras}
            opens={opens}
          />
          {bioLive ? (
            <div className="s1-vw-box__lines">
              {bioLive.state ? <StateChip state={bioLive.state} /> : null}
              <ExcludesLockedNote names={bioLive.excludesLocked} />
              {bioLive.notes?.map((text) => <span key={text}>{text}</span>)}
              <CountedAsZeroNote labels={bioLive.countedAsZero} />
            </div>
          ) : null}
        </Box>
      </Section>
      </div>
      {drawer}
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="s1-vp-sectionbox" aria-label={title}>
      <h2 className="s1-vw-label">{title}</h2>
      {children}
    </section>
  );
}

function Box({ id, title, open, onToggle, after, tools, children }: {
  id: BoxId;
  title: string;
  open: boolean;
  onToggle: () => void;
  /** Beside the title, also when the box is folded. */
  after?: ReactNode;
  tools?: ReactNode;
  children: ReactNode;
}) {
  const bodyId = `s1-vp-box-${id}`;
  return (
    <div className={`s1-vw-box s1-vp-box${open ? " is-open" : ""}`} data-box={id}>
      <div className="s1-vw-box__headrow s1-vp-head">
        <h3 className="s1-vp-title">
          <button className="s1-vp-foldbtn" type="button" aria-expanded={open} aria-controls={bodyId} onClick={onToggle}>
            <ChevronRight className="s1-vw-ico s1-vp-chev" aria-hidden />
            {title}
          </button>
        </h3>
        {after}
        <span className="s1-vp-tools">{tools}</span>
      </div>
      {open ? (
        <div className="s1-vw-box__body" id={bodyId}>
          {children}
        </div>
      ) : null}
    </div>
  );
}

/** The Accepted mark; on a line, hover or focus says who accepted it and when. */
function AcceptedIcon({ signature, label }: { signature?: Signature; label?: string }) {
  const text = signature ? acceptedText(signature) : label ?? "Accepted";
  return (
    <span className="s1-vp-accepted">
      <StateIndicator
        dimension="review"
        value="accepted"
        explain={signature ? text : undefined}
        label={<IconCheck size={14} role="img" aria-label={text} />}
      />
    </span>
  );
}

const columnsOf = (prefs: TablePrefs) => prefs.columns.length + 5;

/* -------------------------------------- cells -------------------------------------- */

const empty = <span className="s1-muted">{EMPTY}</span>;

function FigureCells({
  figures,
  total,
  prefs,
  tolerancePct,
  difference,
  reportedNote,
}: {
  figures: Figures;
  total: Figures;
  prefs: TablePrefs;
  tolerancePct: number;
  /** null where the two are not compared, whatever the figures. */
  difference?: null;
  /** Said in place of a missing Reported value ("Total only"). */
  reportedNote?: string;
}) {
  const row = difference === null ? { ...figures, absolute: null } : figures;
  const shown = difference === null ? null : differenceOf(row, prefs.mode);
  return (
    <>
      <td className="s1-vw-num">{figures.reported === null ? <span className="s1-muted">{reportedNote ?? NOT_DETECTED}</span> : formatTonnes(figures.reported)}</td>
      <td className="s1-vw-num">{figures.recomputed === null ? empty : formatTonnes(figures.recomputed)}</td>
      <td className="s1-vw-num">{shown === null ? empty : prefs.mode === "net" ? formatSignedTonnes(shown) : formatTonnes(shown)}</td>
      {prefs.columns.map((column) => {
        const value = difference === null && column.num === "difference" ? null : percentOf(column, row, total, prefs.mode);
        return (
          <td key={column.id} className={`s1-vw-num${isHighlighted(column, value, tolerancePct) ? " s1-vw-red s1-vp-over" : ""}`}>
            {value === null ? empty : formatPercent(value, column.num === "difference" && prefs.mode === "net")}
          </td>
        );
      })}
      <td />
    </>
  );
}

function LockedCells({ prefs }: { prefs: TablePrefs }) {
  return (
    <td colSpan={columnsOf(prefs) - 1} className="s1-muted">
      {NOT_IN_SCOPE_FOR_ENGAGEMENT}
    </td>
  );
}

/** A Scope 2 row, as before in its name and states, with the page's columns. */
function EnergyRow({
  row,
  selected,
  onSelect,
  extra,
  ...cells
}: {
  row: ResultRow;
  selected: boolean;
  onSelect?: () => void;
  extra?: RowExtra;
  figures: Figures;
  total: Figures;
  prefs: TablePrefs;
  tolerancePct: number;
}) {
  const [inputsOpen, setInputsOpen] = useInputsOpen(inputsOpenByDefault(extra, row.recomputed));
  const stated = row.notReported && row.state;
  const name = onSelect ? (
    <button className="s1-vw-rowbtn" type="button" aria-pressed={selected} onClick={onSelect}>
      {row.activity}
      <ChevronRight className="s1-vw-ico s1-vw-rowbtn__go" aria-hidden />
    </button>
  ) : (
    <span>{row.activity}</span>
  );
  const chip = extra ? <InputsChip count={extra.count} open={inputsOpen} onToggle={() => setInputsOpen((o) => !o)} /> : null;
  const cols = columnsOf(cells.prefs);
  return (
    <>
      <tr className={`s1-vw-row${selected ? " is-selected" : ""}${row.notReported ? " is-unreported" : ""}`} onClick={onSelect ? rowClick(onSelect) : undefined}>
        <th scope="row" className="s1-vp-name">
          <span className="s1-vw-named">
            {name}
            {!row.notReported && row.state ? <StateChip state={row.state} /> : null}
            <ExcludesLockedNote names={row.line?.excludesLocked} />
            {stated ? null : chip}
          </span>
        </th>
        {stated ? (
          <td colSpan={cols - 1}>
            <span className="s1-vw-named">
              <StateChip state={row.state!} />
              {chip}
            </span>
          </td>
        ) : row.notReported ? (
          <td colSpan={cols - 1} className="s1-muted">
            Not reported
          </td>
        ) : (
          <FigureCells {...cells} difference={row.difference === null ? null : undefined} reportedNote={row.reportedNote === "Total only" ? row.reportedNote : undefined} />
        )}
      </tr>
      {extra && inputsOpen ? <InputsRow cols={cols} node={extra.node} /> : null}
    </>
  );
}

/* -------------------------------------- headers ------------------------------------- */

const MODE_LABEL = { net: "Net", absolute: "Absolute" } as const;

type Window = { kind: "difference" | "add"; anchor: HTMLElement } | { kind: "edit"; anchor: HTMLElement; id: string };

/** A table's header row, with its three windows: Difference, Edit % column and Add % column. */
function ScopeHead({ first, units = false, prefs, onChange }: { first: string; units?: boolean; prefs: TablePrefs; onChange: (next: TablePrefs) => void }) {
  const [open, setOpen] = useState<Window | null>(null);
  const close = () => setOpen(null);
  const unit = units ? <span className="s1-vw-unit"> (mtCO₂e)</span> : null;
  const editing = open?.kind === "edit" ? prefs.columns.find((c) => c.id === open.id) : undefined;
  return (
    <thead>
      <tr>
        <th>{first}</th>
        <th className="s1-vw-num">Reported{unit}</th>
        <th className="s1-vw-num">Recomputed{unit}</th>
        <th className="s1-vw-num">
          <HeadButton label="Difference" sub={`${MODE_LABEL[prefs.mode]} · mtCO₂e`} open={open?.kind === "difference"} onOpen={(anchor) => setOpen({ kind: "difference", anchor })} />
        </th>
        {prefs.columns.map((column) => (
          <th key={column.id} className="s1-vw-num">
            <HeadButton label={column.name} sub={formulaOf(column)} open={editing?.id === column.id} onOpen={(anchor) => setOpen({ kind: "edit", anchor, id: column.id })} />
          </th>
        ))}
        <th className="s1-vw-num">
          <button className="s1-linklike s1-vp-add" type="button" aria-haspopup="dialog" aria-expanded={open?.kind === "add"} onClick={(e) => setOpen({ kind: "add", anchor: e.currentTarget })}>
            + Add column
          </button>
          {open?.kind === "difference" ? (
            <AnchoredPopover anchor={open.anchor} label="Difference" onClose={close} className="s1-vp-pop">
              <div role="radiogroup" aria-label="Difference" className="s1-vp-radios" onKeyDown={moveBetweenRadios}>
                {(["net", "absolute"] as const).map((mode) => (
                  <button
                    key={mode}
                    type="button"
                    role="radio"
                    aria-checked={prefs.mode === mode}
                    className="s1-vp-radio"
                    onClick={() => {
                      onChange({ ...prefs, mode });
                      close();
                    }}
                  >
                    <span className="s1-vp-radio__dot" aria-hidden />
                    {MODE_LABEL[mode]}
                  </button>
                ))}
              </div>
            </AnchoredPopover>
          ) : null}
          {open?.kind === "edit" && editing ? (
            <AnchoredPopover anchor={open.anchor} label="Edit % column" onClose={close} className="s1-vp-pop" focusSelector="input">
              <ColumnForm
                initial={editing}
                submit="Save"
                onSubmit={(next) => {
                  onChange({ ...prefs, columns: prefs.columns.map((c) => (c.id === editing.id ? { ...next, id: c.id } : c)) });
                  close();
                }}
                onRemove={() => {
                  onChange({ ...prefs, columns: prefs.columns.filter((c) => c.id !== editing.id) });
                  close();
                }}
                onCancel={close}
              />
            </AnchoredPopover>
          ) : null}
          {open?.kind === "add" ? (
            <AnchoredPopover anchor={open.anchor} label="Add % column" onClose={close} className="s1-vp-pop" focusSelector="button">
              <ColumnForm
                initial={{ name: "", num: "difference", den: "row_reported" }}
                preset
                submit="Add"
                onSubmit={(next) => {
                  onChange({ ...prefs, columns: [...prefs.columns, { ...next, id: newId(prefs.columns) }] });
                  close();
                }}
                onCancel={close}
              />
            </AnchoredPopover>
          ) : null}
        </th>
      </tr>
    </thead>
  );
}

function newId(columns: PercentColumn[]): string {
  let n = 1;
  while (columns.some((c) => c.id === `c${n}`)) n += 1;
  return `c${n}`;
}

function moveBetweenRadios(event: KeyboardEvent<HTMLDivElement>) {
  if (!["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(event.key)) return;
  event.preventDefault();
  const radios = [...event.currentTarget.querySelectorAll<HTMLElement>('[role="radio"]')];
  const at = radios.indexOf(document.activeElement as HTMLElement);
  radios[(at + (event.key === "ArrowUp" || event.key === "ArrowLeft" ? radios.length - 1 : 1)) % radios.length]?.focus();
}

function HeadButton({ label, sub, open, onOpen }: { label: string; sub: string; open: boolean; onOpen: (anchor: HTMLElement) => void }) {
  return (
    <button className="s1-vp-headbtn" type="button" aria-haspopup="dialog" aria-expanded={open} onClick={(e) => onOpen(e.currentTarget)}>
      <span className="s1-vp-headbtn__label">
        {label} <span aria-hidden>▾</span>
      </span>
      <span className="s1-vp-headbtn__sub">{sub}</span>
    </button>
  );
}

function ColumnForm({
  initial,
  preset = false,
  submit,
  onSubmit,
  onRemove,
  onCancel,
}: {
  initial: { name: string; num: Numerator; den: Denominator };
  preset?: boolean;
  submit: "Save" | "Add";
  onSubmit: (next: { name: string; num: Numerator; den: Denominator }) => void;
  onRemove?: () => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState(initial.name);
  const [num, setNum] = useState(initial.num);
  const [den, setDen] = useState(initial.den);
  const save = (event: FormEvent) => {
    event.preventDefault();
    if (name.trim()) onSubmit({ name: name.trim(), num, den });
  };
  return (
    <form className="s1-vp-form" onSubmit={save}>
      {preset ? (
        <div className="s1-vp-field">
          <span>Preset</span>
          <button
            className="s1-button s1-button--compact"
            type="button"
            onClick={() => {
              setName("Share");
              setNum("reported");
              setDen("total_reported");
            }}
          >
            Share
          </button>
        </div>
      ) : null}
      <label className="s1-vp-field">
        <span>Name</span>
        <input className="s1-input" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} />
      </label>
      <div className="s1-vp-field">
        <span>Numerator</span>
        <Dropdown ariaLabel="Numerator" value={num} onChange={(v) => setNum(v as Numerator)} options={NUMERATORS} />
      </div>
      <div className="s1-vp-field">
        <span>Denominator</span>
        <Dropdown ariaLabel="Denominator" value={den} onChange={(v) => setDen(v as Denominator)} options={DENOMINATORS.map(({ value, label }) => ({ value, label }))} />
      </div>
      <div className="s1-vp-actions">
        <button className="s1-button s1-button--pri" type="submit" disabled={!name.trim()}>
          {submit}
        </button>
        {onRemove ? (
          <button className="s1-button" type="button" onClick={onRemove}>
            Remove column
          </button>
        ) : null}
        <button className="s1-button" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

/* -------------------------------------- by gas -------------------------------------- */

const GAS_GROUPS = ["Scope 1", "Scope 2, location-based", "Scope 2, market-based"];

/** The per-gas data points, in tonnes of each gas: the server's figures and states. */
function GasTable({ rows }: { rows: GasResultRow[] }) {
  const groups = [...GAS_GROUPS, ...rows.map((r) => r.group).filter((g, i, all) => !GAS_GROUPS.includes(g) && all.indexOf(g) === i)];
  return (
    <div className="s1-vw-scroll">
      <table className="s1-vw-table s1-vp-table">
        <thead>
          <tr>
            <th>Gas</th>
            <th className="s1-vw-num">Reported (mt)</th>
            <th className="s1-vw-num">Recomputed (mt)</th>
            <th className="s1-vw-num">Difference (mt)</th>
            <th className="s1-vw-num">% Difference</th>
          </tr>
        </thead>
        <tbody>
          {groups.map((group) => {
            const own = rows.filter((r) => r.group === group);
            if (!own.length) return null;
            return (
              <Fragment key={group}>
                <tr className="s1-vw-group">
                  <td colSpan={5}>{group}</td>
                </tr>
                {own.map((row) => (
                  <tr key={row.key} className="s1-vw-gasrow">
                    <th scope="row" className="s1-vp-name">
                      <span className="s1-vw-named">
                        <span>{row.gas}</span>
                        {/* A figure that is not in tonnes of the gas says its unit: the header says mt. */}
                        {row.unit === "t" ? null : <span className="s1-muted">{row.unit ?? "To confirm"}</span>}
                        {row.state ? <StateChip state={row.state} /> : null}
                        <ExcludesLockedNote names={row.excludesLocked} />
                      </span>
                    </th>
                    <td className="s1-vw-num">{row.reported === null ? <span className="s1-muted">{NOT_DETECTED}</span> : formatGasTonnes(row.reported)}</td>
                    <td className="s1-vw-num">{row.recomputed === null ? empty : formatGasTonnes(row.recomputed)}</td>
                    <td className="s1-vw-num">{row.difference === null ? empty : formatSignedGasTonnes(row.difference)}</td>
                    <td className="s1-vw-num">{row.pctDifference === null ? empty : formatPercent(row.pctDifference, true)}</td>
                  </tr>
                ))}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
