import type { AutomaticFigure, LineTrace, TraceColumn, TraceOperand } from "../../api/calcTrace";

/** Significant digits for a column that gives no display hint: enough to read, never the full float. */
const DEFAULT_SIG = 7;

type Display = TraceColumn["display"];

const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n));

/** Decimal places a number is shown with, from the column's hint (dp wins; sig is relative to the value). */
export function decimalsFor(value: number, display?: Display): number {
  if (display?.dp !== undefined) return clamp(Math.trunc(display.dp), 0, 20);
  const sig = clamp(Math.trunc(display?.sig ?? DEFAULT_SIG), 1, 21);
  if (!Number.isFinite(value)) return 0;
  // A zero has no magnitude: it keeps the precision a small value would have, so 0 beside 0.6 reads 0.6.
  if (value === 0) return sig - 1;
  return clamp(sig - 1 - Math.floor(Math.log10(Math.abs(value))), 0, 20);
}

/**
 * A number to the column's precision. A `dp` column always shows its fixed decimals ("1.00"); a `sig`
 * column shows what its significant digits need, without trailing zeros.
 */
export function formatNumber(value: number, display?: Display, digits?: number): string {
  if (!Number.isFinite(value)) return "—";
  const places = digits ?? decimalsFor(value, display);
  const fixed = display?.dp !== undefined;
  const rounded = Number(value.toFixed(places));
  const text = Math.abs(rounded).toLocaleString("en-US", {
    minimumFractionDigits: fixed ? places : 0,
    maximumFractionDigits: places,
  });
  return rounded < 0 ? `−${text}` : text; // the minus sign the operators and the differences are written with
}

/**
 * The display of a column whose two cells are read against each other: both with the decimals the longer one needs
 * ("2,440.76" over "1,857.10"). A column with its own fixed decimals keeps them.
 */
export function alignedDisplay(display: Display, ...values: unknown[]): Display {
  if (display?.dp !== undefined) return display;
  const numbers = values.filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  if (numbers.length < 2) return display;
  return { dp: Math.max(...numbers.map((v) => (formatNumber(v, display).split(".")[1] ?? "").length)) };
}

/** A consolidated share as the panel writes it: "60%", or "—" for a facility with none entered yet. */
export function shareText(pct: number | null | undefined): string {
  return pct === null || pct === undefined ? "—" : `${formatNumber(pct, { sig: 6 })}%`;
}

/** "t CO2e" reads "t CO₂e"; the wire carries plain ASCII. */
export function prettyUnit(unit: string | undefined): string {
  return (unit ?? "").replace(/CO2/g, "CO₂").replace(/CH4/g, "CH₄").replace(/N2O/g, "N₂O").replace(/_/g, " ");
}

/** "2025-01-31" as "01/31/25"; null when it is not a date. */
function shortDate(iso: string | null | undefined): string | null {
  const part = /^\d{2}(\d{2})-(\d{2})-(\d{2})/.exec(iso ?? "");
  return part ? `${part[2]}/${part[3]}/${part[1]}` : null;
}

/** A record's Period / Date as the trace writes it: "MM/DD/YY", or "MM/DD/YY – MM/DD/YY"; null when it has no date. */
export function periodText(start: string | null | undefined, end: string | null | undefined): string | null {
  const [from, to] = start && end && start > end ? [end, start] : [start, end];
  const [first, last] = [shortDate(from), shortDate(to)];
  return first && last && first !== last ? `${first} – ${last}` : (first ?? last);
}

const isNumber = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

/** A value as it is typed: never "1e-7", which the field does not take. */
export const plainNumber = (value: number | string): string => (typeof value === "number" ? value.toLocaleString("en-US", { useGrouping: false, maximumFractionDigits: 20 }) : value);

/** The text of one operand: "53.06 kg/MMBtu", "100%", a string value as given, or null when it has no value. */
export function operandText(operand: Pick<TraceOperand, "value" | "unit" | "column">, column?: TraceColumn): string | null {
  const { value } = operand;
  if (value === null || value === undefined) return null;
  if (typeof value === "string") return value;
  if (!isNumber(value)) return "—";
  // A fraction shown as a percentage: the consolidated share, and any column declared in "%" (a screening factor).
  if ((column?.key === "share" || column?.unit === "%") && !operand.unit) return `${formatNumber(value * 100, { sig: 6 })}%`;
  // The column's own unit is printed as the server asks (display_unit); any other unit as it is.
  const unit = column?.display_unit && operand.unit === column.unit ? column.display_unit : prettyUnit(operand.unit);
  return `${formatNumber(value, column?.display)}${unit ? ` ${unit}` : ""}`;
}

/**
 * "+344.9" or "−30" for a difference between two sides that are shown differently; null when the two
 * displayed strings are the same ("1.00" against "1.00"), or the difference rounds to nothing at the
 * precision of the larger side (so 0 against 0.6 shows 0.6, not a rounded 1 or 0).
 */
export function differenceText(difference: number | null | undefined, value: unknown, display?: Display): string | null {
  if (!isNumber(difference)) return null;
  let digits: number;
  if (isNumber(value)) {
    const other = value - difference;
    if (formatNumber(value, display) === formatNumber(other, display)) return null;
    digits = decimalsFor(Math.max(Math.abs(value), Math.abs(other)), display);
  } else {
    digits = decimalsFor(Math.abs(difference), display);
  }
  const rounded = Number(difference.toFixed(digits));
  if (rounded === 0) return null;
  return `${rounded > 0 ? "+" : "−"}${formatNumber(Math.abs(rounded), display, digits)}`;
}

/** A decision's figure (kept in the line's own unit) in the unit the panel shows that input in (`as_printed`, PRO-161). */
export function asShown<U extends string | null | undefined>(trace: LineTrace, id: string, value: number | string, unit: U): [number | string, U | string] {
  const [base, ...rest] = id.split("/")[0].split("#");
  const as = trace.as_printed?.[["activity.total", ...rest].join("#")];
  if (!as || typeof value !== "number") return [value, unit];
  const stored = trace.inputs?.[["unit_conversion", ...rest].join("#")]?.recomputed;
  const own = stored?.unit?.split("/")[0];
  if (!own || typeof stored?.value !== "number" || !stored.value) return [value, unit];
  const per = as.factor / stored.value; // the table's rate, without a factor a reviewer typed
  if (base === "activity.total" && unit === own) return [tidy(value / per), as.unit];
  if (base === "unit_conversion" && unit === `${own}/${own}`) return [tidy(value * per), `${own}/${as.unit_id}`];
  return [value, unit];
}
const tidy = (n: number) => Number(n.toPrecision(12));

export function figureAsShown(trace: LineTrace, id: string, figure: AutomaticFigure | undefined): AutomaticFigure | undefined {
  if (!figure || typeof figure === "string" || typeof figure.value !== "number") return figure;
  const [value, unit] = asShown(trace, id, figure.value, figure.unit);
  return { ...figure, value, unit } as AutomaticFigure;
}
