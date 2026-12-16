import type { FacilityOption } from "../types";

/**
 * Which Setup facility a bill belongs to: a port of the backend's ``match_facility_state``
 * (backend/app/services/reviewed_evidence.py, EXT-022), so the screens and the recalculation always agree.
 * The cases in backend/tests/fixtures/facility_placement_cases.json run against both.
 *
 * Names are compared after case, punctuation and whitespace are set aside, and a leading "Company - " is
 * dropped when the company is the engagement's own. Addresses are compared word for word after the USPS
 * spellings (Road/Rd, East/E) are made the same; a unit on the bill that Setup does not have is ignored, and the
 * house number must be the same. Nothing is matched on a near miss. A name on several facilities that the
 * address does not settle, or a street two sites share, is "ambiguous": nothing is placed.
 */

/** Case folding as the backend's casefold(): JavaScript's toLowerCase plus the folds it lacks. */
export function fold(text: string): string {
  return text.normalize("NFKC").toLowerCase().replace(/ß/g, "ss").replace(/ς/g, "σ");
}

/** Python's casefold() without the NFKC step. */
export function casefold(text: string): string {
  return text.toLowerCase().replace(/ß/g, "ss").replace(/ς/g, "σ");
}

export function normText(value: string | null | undefined): string {
  return fold(value ?? "")
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .split(/\s+/)
    .filter(Boolean)
    .join(" ");
}

// USPS street-suffix, directional and unit abbreviations (Publication 28), written out -> abbreviated.
const STREET_ABBREVIATIONS: Record<string, string> = {
  alley: "aly", avenue: "ave", av: "ave", boulevard: "blvd", circle: "cir", court: "ct",
  drive: "dr", expressway: "expy", freeway: "fwy", highway: "hwy", lane: "ln", parkway: "pkwy",
  place: "pl", plaza: "plz", road: "rd", square: "sq", street: "st", terrace: "ter", trail: "trl",
  turnpike: "tpke", way: "way", mall: "mall", loop: "loop", pike: "pike", crossing: "xing",
  center: "ctr", centre: "ctr", route: "rte", suite: "ste", apartment: "apt", floor: "fl",
  room: "rm", north: "n", south: "s", east: "e", west: "w", northeast: "ne", northwest: "nw",
  southeast: "se", southwest: "sw",
};
const NOT_SUFFIXES = new Set(["ste", "apt", "fl", "rm", "n", "s", "e", "w", "ne", "nw", "se", "sw", "hwy", "rte"]);
const STREET_SUFFIXES = new Set(Object.values(STREET_ABBREVIATIONS).filter((w) => !NOT_SUFFIXES.has(w)));
const ROUTE_WORDS = new Set(["hwy", "rte"]);
const DIRECTIONS = new Set(["n", "s", "e", "w", "ne", "nw", "se", "sw"]);
const UNIT_WORDS = new Set(["ste", "apt", "unit", "rm", "fl"]);
const CORPORATE_SUFFIXES = new Set(["inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co", "company", "plc", "gmbh", "ag", "sa"]);
const NAME_SEPARATOR = /\s[-‐-―−]\s/;
const PO_BOX = /\bp\.?\s?o\.?\s*box\s*[\p{L}\p{N}_]+|\bpost\s+office\s+box\s*[\p{L}\p{N}_]+/gu;
const HOUSE_NUMBER = /^\p{Nd}+[a-z]?$/u;
const ALL_DIGITS = /^\p{Nd}+$/u;
const STARTS_WITH_DIGIT = /^\p{Nd}/u;

export function companyKey(value: string | null | undefined): string {
  const words = normText(value).split(" ").filter(Boolean);
  while (words.length && CORPORATE_SUFFIXES.has(words[words.length - 1])) words.pop();
  return words.join(" ");
}

const ATTENTION_SUFFIX = new RegExp(
  "^(?:attn|attention|accounts? payable|accounts? receivable|ap|a p|accounting|accounting dept|accounts payable dept|" +
    "billing|billing dept|billing department|finance|finance dept|remit|remittance|invoices?|c o|care of)(?: .*)?$"
);

/** Whether ``name`` is the engagement's own company, as a bill-to line prints it ("Acme Brewing Co., Accounts Payable"): the backend's _is_company. */
export function isCompany(name: string | null | undefined, company: string | null | undefined): boolean {
  const key = companyKey(company);
  if (!key) return false;
  let text = name ?? "";
  for (;;) {
    const comma = text.lastIndexOf(",");
    if (comma < 0 || !ATTENTION_SUFFIX.test(normText(text.slice(comma + 1)))) break;
    text = text.slice(0, comma);
  }
  return companyKey(text) === key;
}

/** What a bill's facility name may be called: as written, and without a leading "Company - " for the engagement's own. */
function facilityNames(name: string | null | undefined, company: string | null | undefined): Set<string> {
  const names = new Set<string>();
  if (normText(name)) names.add(normText(name));
  const key = companyKey(company);
  if (key && name) {
    const m = NAME_SEPARATOR.exec(name);
    if (m) {
      const before = name.slice(0, m.index);
      const after = name.slice(m.index + m[0].length);
      if (companyKey(before) === key && normText(after)) names.add(normText(after));
    }
  }
  return names;
}

export const GENERIC_SITE_WORDS = new Set([
  "plant", "facility", "site", "warehouse", "depot", "building", "office", "offices", "location", "mill", "store",
  "dc", "center", "centre", "campus", "yard", "branch", "factory", "farm", "station", "terminal", "hq", "headquarters",
  "north", "south", "east", "west", "main", "central", "unit", "shop", "lab", "restaurant", "clinic", "hub",
]);

/** What a Setup facility may be called on a bill: its name, and its name without the words it shares with the company at the front (never a lone generic word). */
function setupNames(facility: FacilityOption, company: string | null | undefined): Set<string> {
  const full = normText(facility.name);
  const names = new Set<string>();
  if (full) names.add(full);
  const companyWords = companyKey(company).split(" ").filter(Boolean);
  const words = full.split(" ").filter(Boolean);
  let shared = 0;
  while (shared < Math.min(words.length, companyWords.length) && words[shared] === companyWords[shared]) shared += 1;
  const rest = words.slice(shared);
  if (shared && rest.length && !(rest.length === 1 && GENERIC_SITE_WORDS.has(rest[0]))) names.add(rest.join(" "));
  return names;
}

const intersects = (a: Set<string>, b: Set<string>) => [...a].some((x) => b.has(x));

/**
 * A bill's facility name that is only a generic site word ("Plant") never places a record by itself. When it is,
 * with the company in front, exactly the full name of a Setup facility other than ``found`` (the one the address
 * placed), the name and the address point at two facilities: that other facility, else null. The backend's _generic_name_target.
 */
export function genericNameTarget(
  name: string | null | undefined,
  found: FacilityOption,
  facilities: FacilityOption[],
  company: string | null | undefined
): FacilityOption | null {
  const text = normText(name);
  const key = companyKey(company);
  if (!GENERIC_SITE_WORDS.has(text) || !key || isCompany(name, company)) return null;
  const others = facilities.filter((f) => f !== found && normText(f.name) === `${key} ${text}`);
  return others.length === 1 ? others[0] : null;
}

function segments(address: string | null | undefined, dropPoBox: boolean): string[][] {
  let text = fold(address ?? "").replace(/#/g, " unit ");
  if (dropPoBox) text = text.replace(PO_BOX, " ");
  const out: string[][] = [];
  for (const part of text.split(/[,;\n]/)) {
    const words = (part.match(/[\p{L}\p{N}_]+/gu) ?? []).map((w) => STREET_ABBREVIATIONS[w] ?? w);
    if (words.length) out.push(words);
  }
  return out;
}

const isStreetLine = (words: string[]) =>
  words.length > 0 && HOUSE_NUMBER.test(words[0]) && words.slice(2).some((w) => STREET_SUFFIXES.has(w));

interface ParsedAddress {
  full: string[][];
  street: string[] | null;
  unit: string | null;
  rest: string[];
}

function parseAddress(address: string | null | undefined): ParsedAddress {
  const parsed: ParsedAddress = { full: segments(address, false), street: null, unit: null, rest: [] };
  const segs = segments(address, true);
  const starts: [number, number][] = [];
  segs.forEach((seg, si) =>
    seg.forEach((w, wi) => {
      if (HOUSE_NUMBER.test(w) && wi + 1 < seg.length && !STARTS_WITH_DIGIT.test(seg[wi + 1])) starts.push([si, wi]);
    })
  );
  if (!starts.length) return parsed;
  const found = starts.find(([a, b]) =>
    segs[a].slice(b + 1).some((w) => ROUTE_WORDS.has(w)) || segs[a].slice(b + 2).some((w) => STREET_SUFFIXES.has(w))
  );
  if (!found) return parsed;
  const [si, wi] = found;
  const words = segs[si].slice(wi);
  let end = words.length;
  const route = words.findIndex((w, i) => i >= 1 && ROUTE_WORDS.has(w));
  const suffix = words.findIndex((w, i) => i >= 2 && STREET_SUFFIXES.has(w));
  if (route !== -1 && (suffix === -1 || route < suffix)) {
    end = route + 1 < words.length && ALL_DIGITS.test(words[route + 1]) ? route + 2 : route + 1;
  } else if (suffix !== -1) {
    end = suffix + 1;
    if (end < words.length && DIRECTIONS.has(words[end])) end += 1;
  }
  parsed.street = words.slice(0, end);
  let rest = words.slice(end);
  for (const seg of segs.slice(si + 1)) if (!isStreetLine(seg)) rest = rest.concat(seg);
  if (rest.length >= 2 && UNIT_WORDS.has(rest[0]) && [...rest[1]].length <= 4 && !/^\p{Nd}{5}$/u.test(rest[1])) {
    parsed.unit = rest[1];
    rest = rest.slice(2);
  }
  parsed.rest = rest;
  return parsed;
}

const sameWords = (a: string[], b: string[]) => a.length === b.length && a.every((w, i) => w === b[i]);

function namesAPlace(segs: string[][]): boolean {
  const words = segs.flat();
  return words.length >= 3 || words.some((w) => STARTS_WITH_DIGIT.test(w));
}

/** 0 the same (unit too), 1 the same with a unit the bill has and Setup has not, null not the same place. */
function addressRank(bill: ParsedAddress, setup: ParsedAddress): number | null {
  if (bill.full.length && bill.full.length === setup.full.length && bill.full.every((s, i) => sameWords(s, setup.full[i])) && namesAPlace(setup.full)) return 0;
  if (bill.street === null || setup.street === null || !sameWords(bill.street, setup.street)) return null;
  const [short, long] = bill.rest.length <= setup.rest.length ? [bill.rest, setup.rest] : [setup.rest, bill.rest];
  if (!sameWords(long.slice(0, short.length), short)) return null;
  if (setup.unit !== null) return bill.unit === setup.unit ? 0 : null;
  return bill.unit === null ? 0 : 1;
}

export interface FacilityMatchState {
  facility: FacilityOption | null;
  /** The name or address pointed at more than one facility and nothing settled which. */
  ambiguous: boolean;
}

export function matchFacilityState(
  name: string | null | undefined,
  address: string | null | undefined,
  facilities: FacilityOption[],
  company?: string | null
): FacilityMatchState {
  let pool = facilities;
  let narrowed = false;
  let names = facilityNames(name, company);
  if (names.size && companyKey(company) && isCompany(name, company) && !facilities.some((f) => intersects(setupNames(f, company), names))) {
    names = new Set(); // the bill's "facility" is the engagement's own company and no Setup facility carries that name: the address decides
  }
  if (names.size) {
    const named = pool.filter((f) => intersects(setupNames(f, company), names));
    if (named.length === 1) return { facility: named[0], ambiguous: false };
    if (named.length) {
      pool = named; // one name on several facilities: the address chooses among them
      narrowed = true;
    }
  }
  if (address) {
    const bill = parseAddress(address);
    const ranked: [number, FacilityOption][] = [];
    for (const f of pool) {
      if (!f.address) continue;
      const rank = addressRank(bill, parseAddress(f.address));
      if (rank !== null) ranked.push([rank, f]);
    }
    if (ranked.length) {
      const best = Math.min(...ranked.map(([r]) => r));
      const top = ranked.filter(([r]) => r === best).map(([, f]) => f);
      return top.length === 1 ? { facility: top[0], ambiguous: false } : { facility: null, ambiguous: true };
    }
  }
  return { facility: null, ambiguous: narrowed };
}

// ---- The address-conflict rule (the backend's address_conflict and _other_sites_the_address_points_at) ----

const US_STATES: Record<string, string> = {
  al: "Alabama", ak: "Alaska", az: "Arizona", ar: "Arkansas", ca: "California", co: "Colorado",
  ct: "Connecticut", de: "Delaware", dc: "District of Columbia", fl: "Florida", ga: "Georgia",
  hi: "Hawaii", id: "Idaho", il: "Illinois", in: "Indiana", ia: "Iowa", ks: "Kansas",
  ky: "Kentucky", la: "Louisiana", me: "Maine", md: "Maryland", ma: "Massachusetts",
  mi: "Michigan", mn: "Minnesota", ms: "Mississippi", mo: "Missouri", mt: "Montana",
  ne: "Nebraska", nv: "Nevada", nh: "New Hampshire", nj: "New Jersey", nm: "New Mexico",
  ny: "New York", nc: "North Carolina", nd: "North Dakota", oh: "Ohio", ok: "Oklahoma",
  or: "Oregon", pa: "Pennsylvania", ri: "Rhode Island", sc: "South Carolina", sd: "South Dakota",
  tn: "Tennessee", tx: "Texas", ut: "Utah", vt: "Vermont", va: "Virginia", wa: "Washington",
  wv: "West Virginia", wi: "Wisconsin", wy: "Wyoming",
};
const STATE_BY_NAME: Record<string, string> = Object.fromEntries(Object.entries(US_STATES).map(([code, n]) => [n.toLowerCase(), code]));
const hasOwn = (o: object, k: string) => Object.prototype.hasOwnProperty.call(o, k);
const NOT_THE_SITE = /\b(?:remit|mail|pay|send)\s+(?:payments?\s+)?to\b|\bp\.?\s?o\.?\s*box\b|\bpost\s+office\s+box\b/i;
const PO_BOX_WORDS = /\bp\.?\s?o\.?\s*box\b|\bpost\s+office\s+box\b/i;

/** The part of a printed address that can be a site: what comes before a "Remit to", "Mail to", "Pay to" or PO box. */
function servicePart(address: string | null | undefined): string {
  const text = address ?? "";
  const m = NOT_THE_SITE.exec(text);
  return m ? text.slice(0, m.index) : text;
}

/** The US state an address ends in (its two-letter code), or null: read from the last words after any ZIP code and country. */
function stateOf(address: string | null | undefined): string | null {
  const words = segments(address, false).flat();
  while (words.length && (words[words.length - 1] === "usa" || words[words.length - 1] === "us" || /^\p{Nd}{4,5}$/u.test(words[words.length - 1]))) words.pop();
  if (words.length >= 2) {
    const two = words.slice(-2).join(" ");
    if (hasOwn(STATE_BY_NAME, two)) return STATE_BY_NAME[two];
  }
  const last = words[words.length - 1];
  if (last !== undefined && hasOwn(STATE_BY_NAME, last)) return STATE_BY_NAME[last];
  return last !== undefined && hasOwn(US_STATES, last) ? last : null;
}

const NOISE = new Set([...Object.keys(US_STATES), "usa", "us"]);
const capitalize = (w: string) => (w ? w[0].toUpperCase() + w.slice(1).toLowerCase() : w);
const sameList = (a: string[], b: string[]) => a.length === b.length && a.every((w, i) => w === b[i]);

/**
 * A plain phrase ("in Virginia") when a bill's printed address is plainly not the Setup facility's: the states differ,
 * or the street differs and so does the city. Null when they agree, or when either gives too little to tell.
 */
export function addressConflict(billAddress: string | null | undefined, setupAddress: string | null | undefined): string | null {
  const billText = servicePart(billAddress);
  const setupText = servicePart(setupAddress);
  if (!billText.trim() || !setupText.trim()) return null;
  const billState = stateOf(billText);
  const setupState = stateOf(setupText);
  if (billState && setupState && billState !== setupState) return `in ${US_STATES[billState]}`;
  const bill = parseAddress(billText);
  const setup = parseAddress(setupText);
  if (bill.street === null || setup.street === null || sameList(bill.street, setup.street)) return null;
  const city = (a: ParsedAddress) => new Set(a.rest.filter((w) => !STARTS_WITH_DIGIT.test(w) && !NOISE.has(w)));
  const billCity = city(bill);
  const setupCity = city(setup);
  if (billCity.size && setupCity.size && !intersects(billCity, setupCity)) {
    return "in " + bill.rest.filter((w) => billCity.has(w)).map(capitalize).join(" ");
  }
  return null;
}

/**
 * The Setup facilities OTHER than ``found`` that a bill's printed address points at, when the bill's name placed it on
 * ``found`` and the address does not fit ``found``: the street is another facility's, or the address is a PO box with a
 * city and state that belong to another facility.
 */
export function otherSitesTheAddressPointsAt(
  address: string | null | undefined,
  found: FacilityOption,
  facilities: FacilityOption[]
): FacilityOption[] {
  const others = facilities.filter((f) => f !== found);
  const service = servicePart(address);
  if (service.trim()) {
    const bill = parseAddress(service);
    const mine = parseAddress(found.address);
    if (bill.street !== null && addressRank(bill, mine) === null) {
      const byStreet = others.filter((f) => f.address && addressRank(bill, parseAddress(f.address)) !== null);
      if (byStreet.length) return byStreet;
    }
  }
  const text = address ?? "";
  const box = PO_BOX_WORDS.exec(text);
  if (box === null) return [];
  const place = text.slice(box.index + box[0].length).replace(/^[\s#\d-]*/, "");
  const state = stateOf(place);
  if (!state || state === stateOf(found.address)) return [];
  const words = (a: string | null | undefined) =>
    new Set(segments(a, true).flat().filter((w) => !STARTS_WITH_DIGIT.test(w) && !NOISE.has(w)));
  const billCity = words(place);
  return others.filter((f) => stateOf(f.address) === state).filter((f) => {
    const theirs = words(f.address);
    return !billCity.size || !theirs.size || intersects(billCity, theirs);
  });
}

export function matchFacility(
  name: string | null | undefined,
  address: string | null | undefined,
  facilities: FacilityOption[],
  company?: string | null
): FacilityOption | null {
  return matchFacilityState(name, address, facilities, company).facility;
}
