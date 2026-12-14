import { GAS_METERS } from "../fixtures/ai/claudeReadings";

/**
 * The figures a demo document prints, worked out in one place so the drawn page
 * (components/demo/DemoDocument.tsx) and the values read from it (fixtures/extraction)
 * always agree: every highlight on the page has a value card, and the card says what the
 * page says. A figure is named by its `anchor`, the spot on the drawn page.
 */

export interface Fact {
  anchor: string;
  whatItIs: string;
  value: string;
  unit: string;
  /** The page of the document the figure is on. */
  page: number;
}

export function seed(text: string): number {
  let h = 2166136261;
  for (const ch of text) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
  return Math.abs(h);
}

export function num(text: string | undefined): number | null {
  if (!text) return null;
  const n = Number(text.replace(/[^0-9.]/g, ""));
  return Number.isFinite(n) && n > 0 ? n : null;
}

export const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function periodOf(period: string): { start: string; end: string; days: number; month: number; year: number } {
  const match = /([A-Z][a-z]{2})\s+(\d{4})/.exec(period);
  const month = match ? Math.max(0, MONTHS.indexOf(match[1])) : 0;
  const year = match ? Number(match[2]) : 2025;
  const days = new Date(year, month + 1, 0).getDate();
  const name = MONTHS[month];
  return { start: `01 ${name} ${year}`, end: `${days} ${name} ${year}`, days, month, year };
}

export function fmt(n: number, digits = 0): string {
  return n.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

const pad = (n: number, width: number) => String(n).padStart(width, "0");

/* ============================== utility bill ============================== */

export interface BillModel {
  kind: "electricity" | "gas";
  unit: string;
  qty: number;
  demandKw: number;
  rate: number;
  period: ReturnType<typeof periodOf>;
  meter: string;
  account: string;
  invoice: string;
  statementDate: string;
  previous: number;
  current: number;
  readUnit: string;
  energy: number;
  demandCharge: number;
  fixed: number;
  tax: number;
  total: number;
}

/** What a bill prints, from the document's id and the usage (and demand) its values read. */
export function billModel(o: { documentId: string; kind: "electricity" | "gas"; facilityId: string | null; period: string; qty: number | null; demandKw: number | null }): BillModel {
  const { kind } = o;
  const s = seed(o.documentId);
  const period = periodOf(o.period);
  const unit = kind === "electricity" ? "kWh" : "therms";
  const qty = o.qty ?? (kind === "electricity" ? 380000 + (s % 90000) : 22000 + (s % 9000));
  const rate = kind === "electricity" ? 0.112 : 1.18;
  const energy = qty * rate;
  const demandKw = o.demandKw ?? Math.round(qty / 410);
  const demandCharge = kind === "electricity" ? demandKw * 6.25 : 0;
  const fixed = kind === "electricity" ? 1845.75 : 312.4;
  const tax = (energy + demandCharge + fixed) * 0.031;
  const previous = 1_000_000 + (s % 400_000);
  const gasMeter = o.facilityId ? GAS_METERS[o.facilityId] : undefined;
  return {
    kind,
    unit,
    qty,
    demandKw,
    rate,
    period,
    meter: kind === "electricity" || !gasMeter ? `${kind === "electricity" ? "E" : "G"}${pad(s % 9000, 4)}` : gasMeter,
    account: String(4400000 + (s % 99999)),
    invoice: `${kind === "electricity" ? "E" : "G"}-${period.year}-${pad(period.month + 1, 2)}-${pad(s % 90000, 5)}`,
    statementDate: `${pad(5 + (s % 9), 2)} ${MONTHS[(period.month + 1) % 12]} ${period.month === 11 ? period.year + 1 : period.year}`,
    previous,
    current: previous + (kind === "electricity" ? qty : qty * 0.97),
    readUnit: kind === "electricity" ? "kWh" : "ccf",
    energy,
    demandCharge,
    fixed,
    tax,
    total: energy + demandCharge + fixed + tax,
  };
}

const usd = (n: number): Pick<Fact, "value" | "unit"> => ({ value: fmt(n, 2), unit: "USD" });

export function billFacts(b: BillModel, address: string): Fact[] {
  const e = b.kind === "electricity";
  const f = (anchor: string, whatItIs: string, value: string, unit = "", page = 1): Fact => ({ anchor, whatItIs, value, unit, page });
  return [
    f("invoice-number", "Invoice number", b.invoice),
    f("statement-date", "Statement date", b.statementDate),
    f("account-number", "Account number", b.account),
    f("service-address", "Service address", address),
    f("service-period-start", "Service period start date", b.period.start),
    f("service-period-end", "Service period end date", b.period.end),
    f("billing-days", "Billing days", String(b.period.days), "days"),
    f("meter-number", "Meter number", b.meter),
    f("previous-read-date", "Previous read date", b.period.start),
    f("previous-read", "Previous meter read", fmt(b.previous), b.readUnit),
    f("current-read-date", "Current read date", b.period.end),
    f("current-read", "Current meter read", fmt(b.current), b.readUnit),
    f("multiplier", "Meter multiplier", "1.000"),
    ...(e
      ? [f("peak-demand", "Peak demand", fmt(b.demandKw), "kW"), f("power-factor", "Power factor", "0.96")]
      : [f("therm-factor", "Therm factor", "1.037"), f("heat-content", "Heat content", fmt(b.qty / 10, 1), "MMBtu")]),
    { anchor: "energy-charge", whatItIs: e ? "Energy charge" : "Gas supply charge", ...usd(b.energy), page: 1 },
    ...(e ? [{ anchor: "demand-charge", whatItIs: "Demand charge", ...usd(b.demandCharge), page: 1 }] : []),
    { anchor: "basic-charge", whatItIs: "Basic service charge", ...usd(b.fixed), page: 1 },
    { anchor: "taxes", whatItIs: "Taxes", ...usd(b.tax), page: 1 },
    { anchor: "amount-due", whatItIs: "Amount due", ...usd(b.total), page: 1 },
  ];
}

/* ============================== fleet fuel card ============================== */

export function fleetIds(documentId: string): { statement: string; card: string } {
  const s = seed(documentId);
  return { statement: `FC-${pad(s % 90000, 5)}`, card: `•••• ${1000 + (s % 9000)}` };
}

export function fleetFacts(documentId: string, period: string, address: string, fuelGal: string, has: (whatItIs: string) => boolean): Fact[] {
  const ids = fleetIds(documentId);
  const out: Fact[] = [
    { anchor: "statement-number", whatItIs: "Statement number", value: ids.statement, unit: "", page: 1 },
    { anchor: "card-address", whatItIs: "Card holder address", value: address, unit: "", page: 1 },
    { anchor: "card-number", whatItIs: "Card number", value: ids.card, unit: "", page: 1 },
  ];
  if (!has("Statement period")) out.push({ anchor: "statement-period", whatItIs: "Statement period", value: period, unit: "", page: 1 });
  if (!has("Vehicle type")) out.push({ anchor: "vehicle-type", whatItIs: "Vehicle type", value: "Ford Transit 250 cargo van", unit: "", page: 1 });
  if (!has("Model year")) out.push({ anchor: "model-year", whatItIs: "Model year", value: "2021", unit: "", page: 1 });
  if (!has("Distance driven")) {
    out.push({ anchor: "distance", whatItIs: "Distance driven", value: "14,500", unit: "mi", page: 1 });
    out.push({ anchor: "odometer-change", whatItIs: "Odometer change", value: "14,500", unit: "mi", page: 2 });
  }
  if (!has("Transactions total")) out.push({ anchor: "transactions-total", whatItIs: "Transactions total", value: fuelGal, unit: "gal", page: 2 });
  return out;
}

/* ============================== refrigerant ticket ============================== */

export function ticketIds(documentId: string): { ticket: string; cert: string } {
  const s = seed(documentId);
  return { ticket: `CRS-${pad(s % 90000, 5)}`, cert: `608-${pad(s % 900000, 6)}` };
}

export const TICKET_DATE = "14 Nov 2025";
export const TICKET_TECH = "J. Alvarez";

export function ticketFacts(documentId: string, address: string, hasRecovered: boolean): Fact[] {
  const ids = ticketIds(documentId);
  const f = (anchor: string, whatItIs: string, value: string, unit = ""): Fact => ({ anchor, whatItIs, value, unit, page: 1 });
  return [
    f("ticket-number", "Ticket number", ids.ticket),
    f("service-date", "Service date", TICKET_DATE),
    f("service-address", "Service address", address),
    f("technician", "Technician", TICKET_TECH),
    f("technician-cert", "Technician certificate number", ids.cert),
    ...(hasRecovered ? [] : [f("rtu3-recovered", "R-404A recovered on service", "0", "kg")]),
    f("wic1-added", "R-404A added on service (WIC-1)", "0", "kg"),
    f("wic1-recovered", "R-404A recovered on service (WIC-1)", "0", "kg"),
  ];
}

/* ============================== propane delivery ============================== */

export const PROPANE_BRAND = "Evergreen Propane Supply";

export interface PropaneModel {
  ticket: string;
  account: string;
  date: string;
  price: number;
  gal: number;
  total: number;
}

export function propaneModel(documentId: string, period: string, gal: number | null): PropaneModel {
  const s = seed(documentId);
  const p = periodOf(period);
  const g = gal ?? 1500 + (s % 1200);
  const price = 2.1 + (s % 45) / 100;
  return {
    ticket: `PD-${pad(s % 90000, 5)}`,
    account: `P-${pad(s % 900000, 6)}`,
    date: `${pad(3 + (s % 24), 2)} ${MONTHS[p.month]} ${p.year}`,
    price,
    gal: g,
    total: g * price,
  };
}

export function propaneFacts(m: PropaneModel, address: string, hasFuelType: boolean): Fact[] {
  const f = (anchor: string, whatItIs: string, value: string, unit = ""): Fact => ({ anchor, whatItIs, value, unit, page: 1 });
  return [
    f("ticket-number", "Delivery ticket number", m.ticket),
    f("account-number", "Account number", m.account),
    f("delivery-date", "Delivery date", m.date),
    f("service-address", "Delivery address", address),
    ...(hasFuelType ? [] : [f("fuel-type", "Fuel type", "Propane")]),
    f("price-per-gallon", "Price per gallon", fmt(m.price, 3), "USD/gal"),
    f("amount-due", "Amount due", fmt(m.total, 2), "USD"),
  ];
}

/* ================================ meter photo ================================ */

export const PHOTO_TAKEN = "31 Dec 2025, 07:42";

export function meterId(documentId: string): string {
  return `E${pad(seed(documentId) % 9000, 4)}`;
}

export function photoFacts(documentId: string): Fact[] {
  return [
    { anchor: "meter-id", whatItIs: "Meter number", value: meterId(documentId), unit: "", page: 1 },
    { anchor: "photo-taken", whatItIs: "Photo taken", value: PHOTO_TAKEN, unit: "", page: 1 },
  ];
}

/* ============================== inventory workbook ============================== */

/** The workbook's rows as DemoDocument draws them, with the cells the demo reads. */
export const WORKBOOK_CELLS: { cell: string; whatItIs: string; value: string; unit: string; section: "general" | "scope1" | "scope2" }[] = [
  { cell: "B4", whatItIs: "Reporting year", value: "2025", unit: "", section: "general" },
  { cell: "B5", whatItIs: "GWP set", value: "IPCC AR5", unit: "", section: "general" },
  { cell: "C8", whatItIs: "Natural gas · quantity", value: "1,221,600", unit: "therms", section: "scope1" },
  { cell: "D8", whatItIs: "Natural gas · emissions", value: "9,561", unit: "tCO₂e", section: "scope1" },
  { cell: "C9", whatItIs: "Propane · quantity", value: "18,900", unit: "gal", section: "scope1" },
  { cell: "D9", whatItIs: "Propane · emissions", value: "115", unit: "tCO₂e", section: "scope1" },
  { cell: "C10", whatItIs: "Diesel · quantity", value: "468,000", unit: "gal", section: "scope1" },
  { cell: "D10", whatItIs: "Diesel · emissions", value: "4,617", unit: "tCO₂e", section: "scope1" },
  { cell: "C11", whatItIs: "R-404A · quantity", value: "601", unit: "kg", section: "scope1" },
  { cell: "D11", whatItIs: "R-404A · emissions", value: "2,366", unit: "tCO₂e", section: "scope1" },
  { cell: "C17", whatItIs: "Electricity Tualatin · quantity", value: "5,140,000", unit: "kWh", section: "scope2" },
  { cell: "D17", whatItIs: "Electricity Tualatin · emissions", value: "1,830", unit: "tCO₂e", section: "scope2" },
  { cell: "C18", whatItIs: "Electricity Kent · quantity", value: "6,220,000", unit: "kWh", section: "scope2" },
  { cell: "D18", whatItIs: "Electricity Kent · emissions", value: "2,213", unit: "tCO₂e", section: "scope2" },
  { cell: "C19", whatItIs: "Electricity Modesto · quantity", value: "7,310,000", unit: "kWh", section: "scope2" },
  { cell: "D19", whatItIs: "Electricity Modesto · emissions", value: "2,132", unit: "tCO₂e", section: "scope2" },
  { cell: "B23", whatItIs: "Prepared by", value: "Dana Whitfield", unit: "", section: "general" },
];

/* ================================ factor list ================================ */

/** The factor list's rows: source, the factor as printed (value, unit), the unit-less text where it is a GWP. */
export const FACTOR_ROWS: { source: string; whatItIs: string; value: string; unit: string }[] = [
  { source: "Natural gas", whatItIs: "Emission factor · Natural gas", value: "53.06", unit: "kg CO₂/MMBtu" },
  { source: "Propane", whatItIs: "Emission factor · Propane", value: "62.87", unit: "kg CO₂/MMBtu" },
  { source: "Diesel (mobile)", whatItIs: "Emission factor · Diesel", value: "10.21", unit: "kg CO₂/gal" },
  { source: "Grid electricity · CAMX", whatItIs: "Emission factor · CAMX grid", value: "0.197", unit: "kgCO₂e/kWh" },
  { source: "R-404A", whatItIs: "Global warming potential · R-404A", value: "GWP 3,943", unit: "" },
];

/* ================================ boundary letter ================================ */

export const LETTER_DATE = "18 Feb 2026";
export const LETTER_SIGNER = "Dana Whitfield";

export const LETTER_FACTS: Fact[] = [
  { anchor: "letter-date", whatItIs: "Statement date", value: LETTER_DATE, unit: "", page: 1 },
  { anchor: "letter-signer", whatItIs: "Signed by", value: LETTER_SIGNER, unit: "", page: 1 },
];
