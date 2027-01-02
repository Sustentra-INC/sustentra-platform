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
  CATEGORY_NAMES,
  DEFAULT_PREFS,
  DENOMINATORS,
  differenceOf,
  formulaOf,
  isHighlighted,
  NUMERATORS,
  percentOf,
  prefsKey,
  readPrefs,
  sameTonnes,
  scope1Rows,
  sumAll,
  withCategories,
  writePrefs,
  type AcceptedCount,
  type CategoryRow,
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
  formatPercent,
  formatSignedTonnes,
  formatTonnes,
  type ResultBox,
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
  BoxPanel,
  CalculationDrawer,
  GasPanel,
  inputsOpenByDefault,
  InputsRow,
  materialBase,
  rowIsMaterial,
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
  /** The tree could not be read and none is held: Scope 1's rows are the lines alone and may not be all of them. */
  rowsIncomplete?: boolean;
  /** The tree's last read failed and the rows are the one before: counts and its "not in scope" show —. */
  treeOld?: boolean;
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
  rowsIncomplete = false,
  treeOld = false,
}: VerificationPageProps) {
  const signOffs = useContext(SignOffContext);
  const userId = useContext(NotesContext)?.me.userId ?? null;
  // Sign-offs not read (still loading, or the read failed): nothing is known to be accepted, and nothing is counted.
  const states = signOffs?.unread ? undefined : signOffs?.states;
  const countsUnknown = Boolean(signOffs?.unread) || rowsIncomplete || treeOld;
  const scope1 = useMemo(() => scope1Rows(tree, calcLines, states, treeOld), [tree, calcLines, states, treeOld]);
  /** The server's row for a Scope 1 category: the company's category figure, and the panel of its records. */
  const serverRow = (category: string) => lines.find((l) => l.id === `s1-${category}`);
  const hasPanel = (l: ResultLine) => l.facilities !== null || Boolean(opens?.has(l.id));
  const categories = withCategories(
    scope1.categories,
    // Only the sheet's four categories: a row with no tree category of its own (agricultural) has no figure to reach.
    lines.filter((l) => l.box === "scope1" && l.id.slice(3) in CATEGORY_NAMES && (hasPanel(l) || l.reported !== null)).map((l) => l.id.slice(3))
  );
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
  const [openBoxes, setOpenBoxes] = useState<Set<BoxId>>(() => {
    const linked = lines.find((l) => l.id === focus?.row)?.box;
    return new Set<BoxId>(["inventory", "scope1", ...(linked ? [linked] : []), ...(focusBox ? [focusBox] : [])]);
  });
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
      const linked = lines.find((l) => l.id === focus.row)?.box;
      if (linked) setOpenBoxes((cur) => new Set([...cur, linked]));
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

  /** Whether rows add up to what the server counted: where they do not, no short total is shown. */
  const accounts = (sum: number | null, server: ResultLine["recomputed"]) => sum === null || (server !== undefined && server !== null && sameTonnes(sum, server));
  const s1Live = boxOf("scope1").live;
  const s1Sum = rowsIncomplete || (s1Live && !accounts(scope1.figures.recomputed, s1Live.recomputed)) ? null : scope1.figures.recomputed;
  // The server calls its total incomplete: it is shown and not compared (the note under the table says why).
  const s1Partial = Boolean(s1Live?.partial || s1Live?.state?.label === "Incomplete");
  // A category with the company's figure and no line has no differences of its own to add.
  const unlined = categories.some((c) => !c.locked && c.count.total === 0 && Boolean(serverRow(c.category)?.reported));
  const s1Total: Figures = {
    reported: s1Live?.reported ?? null,
    recomputed: s1Sum,
    absolute: s1Sum === null || unlined ? null : scope1.figures.absolute,
    ...(s1Partial ? { partial: true } : {}),
  };
  const s1Notes = [...(s1Live?.notes ?? [])];
  if (s1Partial) {
    const why = s1Live?.state?.detail;
    if (why) s1Notes.push(why);
    if (s1Live?.state?.label !== "Incomplete" && s1Live?.partialNote && !s1Notes.includes(s1Live.partialNote)) s1Notes.push(s1Live.partialNote);
  }

  /** A category's figures: Reported is the company's own for the category; Recomputed its lines', when they are all it counts. */
  const categoryFigures = (category: CategoryRow): Figures => {
    const server = serverRow(category.category);
    const recomputed = server && !accounts(category.figures.recomputed, server.recomputed) ? null : category.figures.recomputed;
    return { reported: server?.reported ?? null, recomputed, absolute: recomputed === null ? null : category.figures.absolute, ...(server?.inconclusive ? { partial: true } : {}) };
  };

  /** Inventory totals on one Scope 2 basis: Scope 1 as its box has it, Scope 2 as the server does, unless still open. */
  const inventory = (boxKey: "scope2_location" | "scope2_market") => {
    const { live, rows } = boxOf(boxKey);
    const recomputed = !live || live.locked || live.partial ? null : live.recomputed;
    const compared = Boolean(live && live.reported !== null && recomputed !== null && !live.state);
    // Every reported row's difference, or none: a row without one (a total-only basis) would leave the sum short.
    const apart = rows.filter((r) => !r.notReported).map((r) => (r.difference === null ? null : Math.abs(r.difference)));
    const absolute = compared ? sumAll(apart) : null;
    const two: Figures = { reported: live?.reported ?? null, recomputed, absolute };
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
        // The sheet's near-full width is for a Scope 1 line; Scope 2's and Biogenic's panels keep theirs.
        most={row.box === "scope1"}
        readOnly={readOnly}
        returnTo={() => page.current?.querySelector<HTMLElement>('.s1-vw-rowbtn[aria-pressed="true"]') ?? null}
      />
    );
  }

  /* ------------------------------------- boxes ------------------------------------- */

  const scopeHead = (table: string, first: string) => (
    <ScopeHead first={first} units prefs={prefsOf(table)} onChange={(next) => setPrefs(table, next)} />
  );

  const count = (of: AcceptedCount, suffix = "") =>
    countsUnknown ? (
      <span className="s1-vp-count">{EMPTY}</span>
    ) : (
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
            {line.locked && !line.unknown ? <IconLock size={16} aria-hidden /> : null}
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
        {line.unknown ? (
          <UnknownCells prefs={prefs} />
        ) : line.locked ? (
          <LockedCells prefs={prefs} />
        ) : (
          <FigureCells figures={line.figures} total={s1Total} prefs={prefs} tolerancePct={tolerancePct} />
        )}
      </tr>
    );
  };

  /** A category or Level 2 row: a click folds what is under it. */
  const foldRow = (id: string, level: 1 | 2, name: string, of: { figures: Figures; count: AcceptedCount }, locked = false, panel?: ResultLine, unknown = false) => {
    const prefs = prefsOf("scope1");
    const open = openRows.has(id);
    const flip = () => toggle(setOpenRows, id);
    // A category with no calculation line opens its panel from its name: its records on no line are listed there.
    const show = panel ? () => setSelected({ row: panel.id }) : undefined;
    const pressed = panel !== undefined && selected?.row === panel.id && !selected.line;
    return (
      <tr className={`s1-vw-row s1-vp-fold s1-vp-fold--${level}${pressed ? " is-selected" : ""}`} onClick={rowClick(show ?? flip)}>
        <th scope="row" className={`s1-vp-name s1-vp-name--${level}`}>
          <span className="s1-vw-named">
            {show ? (
              <button className="s1-vw-rowbtn" type="button" aria-pressed={pressed} onClick={show}>
                {name}
              </button>
            ) : (
              <button className="s1-vp-foldbtn" type="button" aria-expanded={open} onClick={flip}>
                <ChevronRight className="s1-vw-ico s1-vp-chev" aria-hidden />
                {name}
              </button>
            )}
            {locked && !unknown ? <IconLock size={16} aria-hidden /> : level === 1 ? count(of.count) : null}
          </span>
        </th>
        {unknown ? (
          <UnknownCells prefs={prefs} />
        ) : locked ? (
          <LockedCells prefs={prefs} />
        ) : (
          // Level 2 has no figure of the company's own: never a sum of its lines'.
          <FigureCells figures={level === 2 ? { ...of.figures, reported: null, absolute: null } : of.figures} total={s1Total} prefs={prefs} tolerancePct={tolerancePct} reportedNote={level === 2 ? EMPTY : undefined} />
        )}
      </tr>
    );
  };

  // An input of a category that has no row here (nothing filed, nothing calculated) is still asked for.
  const homeless = Object.entries(rowExtras ?? {}).filter(([id]) => id.startsWith("s1-") && !categories.some((c) => `s1-${c.category}` === id));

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
            {categories.map((category) => {
              const extra = rowExtras?.[`s1-${category.category}`];
              const server = serverRow(category.category);
              const noLine = !category.level2s.some((l) => l.lines.some((n) => n.line));
              const panel = !category.locked && noLine && server && hasPanel(server) ? server : undefined;
              return (
                <Fragment key={category.category}>
                  {foldRow(category.category, 1, category.name, { figures: categoryFigures(category), count: category.count }, category.locked, panel, category.unknown)}
                  {panel || openRows.has(category.category) ? (
                    <>
                      {extra ? <InputsRow cols={columnsOf(prefsOf("scope1"))} node={extra.node} /> : null}
                      {category.level2s.map((level2) => {
                        const id = `${category.category}|${level2.id}`;
                        return (
                          <Fragment key={id}>
                            {foldRow(id, 2, level2.name, level2, category.locked, undefined, category.unknown)}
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
      {s1Live?.excludesLocked?.length || s1Notes.length || s1Live?.countedAsZero?.length ? (
        <div className="s1-vw-box__lines">
          <ExcludesLockedNote names={s1Live?.excludesLocked} />
          {s1Notes.map((text) => <span key={text}>{text}</span>)}
          <CountedAsZeroNote labels={s1Live?.countedAsZero} />
        </div>
      ) : null}
    </Box>
  );

  /** Scope 2 and Biogenic CO₂: the boxes as they were, until the sheet says otherwise. */
  const energyBox = (key: "scope2_location" | "scope2_market" | "biogenic") => (
    <BoxPanel
      box={boxOf(key)}
      open={openBoxes.has(key)}
      onToggle={() => toggle(setOpenBoxes, key as BoxId)}
      selectedId={selected?.row ?? null}
      onSelect={(id) => setSelected({ row: id })}
      materiality={tolerancePct / 100}
      rowExtras={rowExtras}
      opens={opens}
    />
  );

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

  return (
    <div ref={page} className={`s1-vw${drawer ? " has-panel" : ""}`}>
      <div role="region" aria-label="Reported vs recomputed" className="s1-vp">
      <Section title="Summary">
        <Box {...box("inventory")} title="Inventory totals">
          {inventoryTable("scope2_location")}
          {inventoryTable("scope2_market")}
        </Box>
        {gasRows?.length ? <GasPanel rows={gasRows} /> : null}
      </Section>
      <Section title="Scopes">
        {scope1Box}
        {energyBox("scope2_location")}
        {energyBox("scope2_market")}
      </Section>
      <Section title="Other required data (not added to any total)">{energyBox("biogenic")}</Section>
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

/** A row whose "not in scope" came from a tree that has since failed to re-read. */
function UnknownCells({ prefs }: { prefs: TablePrefs }) {
  return (
    <>
      {Array.from({ length: columnsOf(prefs) - 2 }, (_, i) => (
        <td key={i} className="s1-vw-num">
          {empty}
        </td>
      ))}
      <td />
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
